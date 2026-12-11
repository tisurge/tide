"""Refill queue identity, single-flight policy and strictly out-of-lock worker launches."""
import uuid

from tide.core.feed_policy import GENERATION_CONCURRENCY, SHARD_SIZE
from tide.core.job_history import archive, summarize_calls
from tide.core.job_registry import DaemonUnavailableError, JobRegistry, record_observed_job, record_spawned_job
from tide.core.job_state import RETRY_SECONDS, published_count
from tide.core.ledger import state_lock
from tide.core.settings import DEFAULT_STOCK_TARGET, SettingsStore


class RefillQueue:
    def __init__(self, store):
        self.store = store
        self.registry = JobRegistry(store)

    @staticmethod
    def public(job):
        if not job:
            return {'status': 'idle'}
        out = {k: v for k, v in job.items() if k not in ('request', 'pendingRequest')}
        if isinstance(out.get('calls'), list):
            out['calls'] = summarize_calls(out['calls'])
        out['generated'] = published_count(job)
        return out

    @staticmethod
    def key(scope, request):
        kinds = sorted(set(request.get('types', ['knowledge', 'artifact', 'todo'])) - {'todo'})
        return scope if kinds == ['artifact', 'knowledge'] else scope + ':' + ','.join(kinds)

    @staticmethod
    def in_cooldown(old, request, now, channel):
        old_channels = set((old.get('channels') or [old.get('channel', 'skill')]) if old else ())
        return bool(
            old and old['status'] != 'completed' and channel in old_channels
            and old.get('request', {}).get('execution') == request.get('execution')
            and now < old.get('retryAt', 0)
            and old.get('request', {}).get('currentContext') == request.get('currentContext')
        )

    def prepare_enqueue(self, state, scope, request, now, count, *, channel='skill', persist=True, continuation=False):
        """Prepare (and optionally persist) a refill job claim inside state_lock without spawning."""
        if channel not in ('skill', 'web'):
            raise ValueError('Invalid delivery channel.')
        jobs = self.registry.recover(state, now)
        key = self.key(scope, request)
        old = jobs.get(key)
        if old and old['status'] in ('queued', 'running'):
            record_observed_job(old, state)
            channels = list(dict.fromkeys([*(old.get('channels') or [old.get('channel', 'skill')]), channel]))
            old['channels'] = channels
            if old.get('refreshOnly') and count < old.get('target', DEFAULT_STOCK_TARGET):
                old['refreshOnly'] = False
            pending = old.get('pendingRequest', {})
            if (pending.get('currentContext') == request.get('currentContext')
                    and pending.get('count', 0) > request.get('count', 5)):
                request = {**request, 'count': pending['count']}
            if (old.get('request', {}).get('currentContext') != request.get('currentContext')
                    or request.get('count', 5) > old.get('target', DEFAULT_STOCK_TARGET)):
                old['pendingRequest'] = request
                old['pendingChannel'] = channel
            else:
                old.pop('pendingRequest', None)
                old.pop('pendingChannel', None)
            return self.public(old), None
        old_channels = set((old.get('channels') or [old.get('channel', 'skill')]) if old else ())
        if not continuation and self.in_cooldown(old, request, now, channel):
            return self.public(old), None
        target = max(request.get('count', 5), SettingsStore(self.store.settings_directory).get()['generation']['stockTarget'])
        refresh_only = count >= target and request.get('history', 'project') != 'off'
        if (refresh_only and old and channel in old_channels and now - old.get('createdAt', 0) < 300
                and old.get('request', {}).get('currentContext') == request.get('currentContext')):
            return {'status': 'stocked', 'available': count, 'target': target}, None
        if count >= target and not refresh_only:
            return {'status': 'stocked', 'available': count, 'target': target}, None
        job = {
            'id': uuid.uuid4().hex, 'status': 'queued', 'createdAt': now, 'heartbeatAt': now,
            'count': max(0, target - count), 'target': target, 'batchSize': SHARD_SIZE,
            'concurrency': GENERATION_CONCURRENCY, 'published': 0,
            'channel': channel, 'channels': [channel],
            'request': request, 'scope': scope, 'pid': None, 'refreshOnly': refresh_only,
        }
        if old and old.get('status') == 'failed' and old.get('error'):
            job['previousError'] = old['error']
        old_id = old.get('id') if isinstance(old, dict) else None
        old_was_in_history = bool(
            old_id and any(isinstance(r, dict) and r.get('id') == old_id for r in state.get('jobHistory', []))
        )
        archive(state, old, 'refill')
        jobs[key] = job
        if persist:
            self.store.save(state)
        claim = {
            'key': key,
            'job_id': job['id'],
            'old': old,
            'old_was_in_history': old_was_in_history,
            'count': count,
            'target': target,
            'now': now,
        }
        return self.public(job), claim

    @staticmethod
    def _delivery_job(status):
        return (
            {k: v for k, v in status.items() if k not in ('calls', 'timeline', 'activity', 'waveDiagnostics')}
            if isinstance(status, dict) else status
        )

    def rollback_prepared(self, claim, *, receipt_id=None):
        """Undo an unlaunched queued claim under a short lock when delegation is skipped/unavailable."""
        key, job_id, old = claim['key'], claim['job_id'], claim['old']
        stocked = {'status': 'stocked', 'available': claim['count'], 'target': claim['target']}
        with state_lock(self.store.directory):
            state = self.store.state()
            jobs = state.setdefault('jobs', {})
            cur = jobs.get(key)
            changed = False
            if cur and cur.get('id') == job_id and cur.get('status') == 'queued' and not cur.get('pid'):
                if old is None:
                    jobs.pop(key, None)
                else:
                    jobs[key] = old
                history = state.get('jobHistory')
                if isinstance(history, list) and old is not None and not claim.get('old_was_in_history'):
                    old_id = old.get('id')
                    for idx in range(len(history) - 1, -1, -1):
                        if isinstance(history[idx], dict) and history[idx].get('id') == old_id:
                            del history[idx]
                            break
                changed = True
            if receipt_id and receipt_id in state.get('deliveries', {}):
                receipt_res = state['deliveries'][receipt_id].get('result')
                if isinstance(receipt_res, dict) and receipt_res.get('refill', {}).get('id') == job_id:
                    receipt_res['refill'] = self._delivery_job(stocked)
                    changed = True
            if changed:
                self.store.save(state)
        return stocked

    def launch_prepared(self, claim, launch, *, receipt_id=None):
        """Spawn/delegate a previously persisted claim outside state_lock, then record its pid."""
        key, job_id = claim['key'], claim['job_id']
        try:
            child = launch(job_id)
        except DaemonUnavailableError:
            return self.rollback_prepared(claim, receipt_id=receipt_id)
        except OSError:
            with state_lock(self.store.directory):
                state = self.store.state()
                cur = state.get('jobs', {}).get(key)
                if cur and cur.get('id') == job_id and cur.get('status') in ('queued', 'running'):
                    cur.update(
                        status='failed', finishedAt=claim['now'], retryAt=claim['now'] + RETRY_SECONDS,
                        stopReason='generation_error',
                        error='Could not start the background Python process; cached delivery is unaffected.',
                    )
                    out = self.public(cur)
                    for row in state.get('jobHistory', []):
                        if isinstance(row, dict) and row.get('continuationId') == job_id:
                            row['continuationStatus'] = 'failed'
                    if receipt_id and receipt_id in state.get('deliveries', {}):
                        receipt_res = state['deliveries'][receipt_id].get('result')
                        if isinstance(receipt_res, dict):
                            receipt_res['refill'] = self._delivery_job(out)
                    self.store.save(state)
                    return out
                return self.public(cur)
        if not getattr(child, 'delegated', False):
            record_spawned_job(job_id)
        with state_lock(self.store.directory):
            state = self.store.state()
            cur = state.get('jobs', {}).get(key)
            if cur and cur.get('id') == job_id:
                cur['pid'] = child.pid
                out = self.public(cur)
                if receipt_id and receipt_id in state.get('deliveries', {}):
                    receipt_res = state['deliveries'][receipt_id].get('result')
                    if isinstance(receipt_res, dict):
                        receipt_res['refill'] = self._delivery_job(out)
                self.store.save(state)
                return out
            return self.public(cur)
