"""Bounded, payload-free observations of actual background operations."""
from contextlib import contextmanager
import time
import threading
import uuid
from tide.core.ledger import state_lock
from tide.core.settings import write_json, LockBusyError


class Activity:
    def __init__(self, store, job_id):
        self.store, self.job_id = store, job_id
        self.local = threading.local()

    def record(self, event):
        try:
            self._record(event)
        except LockBusyError:
            # Observability is optional; contention while recording a progress
            # event must not discard a model result or stop useful production.
            pass

    def _record(self, event):
        with state_lock(self.store.directory):
            state = self.store.state()
            job = next((j for j in state.get('jobs', {}).values() if j['id'] == self.job_id), None)
            if not job or job['status'] not in ('queued', 'running'):
                return
            rows = job.setdefault('activity', [])
            old = next((r for r in rows if r['id'] == event['id']), None)
            if old is None:
                rows.append(event)
            else:
                old.update(event)
            # Preserve timing evidence beyond the small UI tail, without prompts
            # or source bodies. One job is already bounded by its call budget.
            if event.get('status') != 'running':
                timeline = job.setdefault('timeline', {})
                timeline[event['id']] = {k:v for k,v in event.items() if k in (
                    'id','lane','label','status','startedAt','finishedAt','failureCode','failure','accepted')}
            # Keep live operations, plus a bounded tail of completed operations.
            ended = [r for r in rows if r['status'] != 'running'][-80:]
            job['activity'] = sorted([r for r in rows if r['status'] == 'running'] + ended,
                                     key=lambda r: r['startedAt'])
            job['activityUpdatedAt'] = time.time()
            self.store.save(state)

    @contextmanager
    def operation(self, lane, label):
        lanes = getattr(self.local, 'lanes', ())
        if lane in lanes:
            yield {}  # A nested search call is one operation, not extra concurrency.
            return
        self.local.lanes = (*lanes, lane)
        event = dict(id=uuid.uuid4().hex, lane=lane, label=label, status='running', startedAt=time.time())
        try:
            self.record(event.copy())
            yield event
        except BaseException as error:
            from tide.core.providers import CallTimeout
            from tide.core.job_state import failure_details
            event['failure'] = failure_details(error, label)['failure']
            # Record useful categories without persisting provider payloads or prompts.
            event['failureCode'] = ('model_timeout' if isinstance(error, CallTimeout) else
                                    'invalid_result' if isinstance(error, ValueError) else 'operation_failed')
            self.record({**event, 'status':'failed', 'finishedAt':time.time()})
            raise
        else:
            self.record({**event, 'status':'completed', 'finishedAt':time.time()})
        finally:
            self.local.lanes = lanes

    def published(self, cards):
        # Called only after checked_publish returns durable cards.
        # Record all cards from a batch in a single ledger transaction instead of 2*N writes.
        if not cards:
            return
        now = time.time()
        events = [{
            'id': uuid.uuid4().hex,
            'lane': 'publish',
            'label': 'card-published',
            'status': 'completed',
            'startedAt': now,
            'finishedAt': now,
            'title': str(card.get('title', ''))[:160],
            'cardId': card['id'],
        } for card in cards]
        try:
            with state_lock(self.store.directory):
                state = self.store.state()
                job = next((j for j in state.get('jobs', {}).values() if j['id'] == self.job_id), None)
                if not job or job['status'] not in ('queued', 'running'):
                    return
                rows = job.setdefault('activity', [])
                timeline = job.setdefault('timeline', {})
                for event in events:
                    rows.append(event)
                    timeline[event['id']] = {k: v for k, v in event.items() if k in (
                        'id', 'lane', 'label', 'status', 'startedAt', 'finishedAt', 'failureCode', 'failure', 'accepted')}
                ended = [r for r in rows if r['status'] != 'running'][-80:]
                job['activity'] = sorted([r for r in rows if r['status'] == 'running'] + ended,
                                         key=lambda r: r['startedAt'])
                job['activityUpdatedAt'] = now
                self.store.save(state)
        except LockBusyError:
            pass


class ObservedModel:
    def __init__(self, model, activity):
        self.model, self.activity = model, activity

    def __getattr__(self, name):
        return getattr(self.model, name)

    def __call__(self, *args, **kwargs):
        stage = kwargs.get('stage', args[2] if len(args) > 2 else 'model')
        lane = ('understand' if 'profile' in stage or stage.startswith('session-understanding') or stage == 'user-synthesis' else 'validate' if 'preference' in stage or stage in ('artifact-value','evidence-support','editorial-review')
                else 'write' if stage.startswith('card-') or stage == 'skill-refill' else 'select')
        with self.activity.operation(lane, stage):
            return self.model(*args, **kwargs)

    def search_public(self, *args, **kwargs):
        with self.activity.operation('collect', 'web-search'):
            return self.model.search_public(*args, **kwargs)


class ObservedDiscovery:
    def __init__(self, discovery, activity):
        self.discovery, self.activity = discovery, activity

    def __getattr__(self, name):
        value = getattr(self.discovery, name)
        if name not in ('load', 'search_keywords', 'search_connections', 'refresh_public'):
            return value
        def observed(*args, **kwargs):
            with self.activity.operation('collect', name):
                return value(*args, **kwargs)
        return observed
