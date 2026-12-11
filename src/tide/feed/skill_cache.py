"""Cache-only delivery facade over independent inventory, job and editorial services."""
import copy
import hashlib
import json
import threading
import time
import uuid
from pathlib import Path

from tide.core import job_registry
from tide.core.feed_policy import (
    GENERATION_CONCURRENCY, LOW_WATER, MAX_REFILL_BATCHES, REFILL_SIZE, SHARD_SIZE,
    STOCK_CAP, keep_alive_watermark, validate_request_id,
)
from tide.core.feed_request import ReceiptConflict, cache_scope, normalize_request, query_key, receipt_key
from tide.core.job_registry import launch_worker, record_observed_job
from tide.core.job_state import RETRY_SECONDS
from tide.core.ledger import state_lock
from tide.core.settings import SettingsStore, read_json
from tide.feed.card_store import CardStore
from tide.feed.feed_inventory import (
    ExposureIndex, article_key, balanced_inventory, delivery_balance, exposure,
    inventory, is_replayable_card, personalized_balance, recommendation_class,
)


def _strip_job(job):
    return (
        {k: v for k, v in job.items() if k not in ('calls', 'timeline', 'activity', 'waveDiagnostics')}
        if isinstance(job, dict) else job
    )


class FeedStore(CardStore):
    def __init__(self, directory, settings_directory):
        super().__init__(directory, settings_directory)
        self._queue = None

    @property
    def queue(self):
        if self._queue is None:
            from tide.feed.refill_queue import RefillQueue
            self._queue = RefillQueue(self)
        return self._queue

    _inventory = inventory

    @staticmethod
    def public_job(job):
        from tide.feed.refill_queue import RefillQueue
        return RefillQueue.public(job)

    @staticmethod
    def job_key(scope, request):
        from tide.feed.refill_queue import RefillQueue
        return RefillQueue.key(scope, request)

    def _jobs(self, state, now):
        return self.queue.registry.recover(state, now)

    def launch(self, job_id):
        return launch_worker(self, '_worker', job_id)

    def job_update(self, job_id, expected=None, **fields):
        return self.queue.registry.update(job_id, expected, **fields)

    def run_job(self, job_id, generator=None):
        from tide.feed.refill_worker import run_job
        return run_job(self, job_id, generator)

    def prepare(self, *args, **kwargs):
        from tide.recommendation.generation.evidence_preparation import prepare
        return prepare(self, *args, **kwargs)

    def publish(self, *args, **kwargs):
        from tide.recommendation.quality.card_publication import publish
        return publish(self, *args, **kwargs)

    def job_inventory(self, state, scope, job, *, balance=True):
        """Return the tightest per-channel available card list for a running job."""
        request = job['request']
        now = time.time()
        if getattr(self._inventory, '__func__', self._inventory) is inventory:
            live = state.get('jobs', {}).get(self.job_key(scope, request), job)
            if not isinstance(live, dict) or live.get('id') != job.get('id'):
                live = job
            channels = live.get('channels') or [live.get('channel', job.get('channel', 'skill'))]
            per_channel = [
                inventory(self, state, scope, now, request, balance=balance, channel=ch, count_only=True)
                for ch in channels
            ]
            return min(per_channel, key=len)
        return self._inventory(state, scope, now, request, balance=balance)

    def base_scope(self, request):
        cfg = SettingsStore(self.settings_directory).get()
        return cache_scope(
            request['project'], cfg, request.get('history', 'project'),
            request.get('external', 'cached'), request.get('mode', 'auto'), request.get('sources'),
        )

    def scope(self, request):
        cfg = SettingsStore(self.settings_directory).get()
        base = cache_scope(
            request['project'], cfg, request.get('history', 'project'),
            request.get('external', 'cached'), request.get('mode', 'auto'), request.get('sources'),
        )
        query = query_key(normalize_request(request, cfg))
        if query == {'language': 'zh-CN', 'topics': [], 'excludeTopics': []}:
            return base
        return hashlib.sha256(json.dumps([base, query], sort_keys=True).encode()).hexdigest()[:24]

    def show(self, request, limit=5, request_id=None, refill=True, launch=None, todo_launch=None,
             resume_empty=False, minimum_ready=0, *, channel='skill', defer_high_stock_refill=False):
        from tide.recommendation.quality.preference_policy import current_policy
        from tide.recommendation.reading.card_presentation import card_view_tags, clean_cached_presentation
        from tide.sources.source_identity import explicit_skill_request, is_skill_recommendation, skill_cooldown_active
        from tide.todos.todo_rules import TODO_PACE_BATCHES, TODO_PACE_SECONDS
        from tide.todos.todo_store import TodoStore, is_replayable_todo, ready_items, view

        if channel not in ('skill', 'web'):
            raise ValueError('Invalid delivery channel.')
        request = {**request, 'project': str(Path(request['project']).expanduser().resolve())}
        if type(limit) is not int or not 1 <= limit <= 20:
            raise ValueError('Card count must be between 1 and 20.')
        cfg = SettingsStore(self.settings_directory).get()
        normalized = normalize_request({**request, 'count': limit}, cfg)
        working = {**request, **normalized}
        scope, now = self.scope(working), time.time()
        base_fp = receipt_key(normalized, limit)
        raw_legacy_fp = receipt_key(normalized, limit, canonical=False)
        fingerprint = f'web:{base_fp}' if channel == 'web' else base_fp
        legacy_fp = f'web:{raw_legacy_fp}' if channel == 'web' else raw_legacy_fp
        validate_request_id(request_id)
        if request_id is None:
            request_id = uuid.uuid4().hex

        refill_claim = None
        high_reserve_delegate = None
        todo_claim = None
        todos = TodoStore(self.directory, self.settings_directory)

        with state_lock(self.directory):
            state = self.state()
            receipts = state.setdefault('deliveries', {})
            if request_id in receipts:
                receipt = receipts[request_id]
                stored_key = receipt.get('requestKey', fingerprint)
                if receipt['scope'] != scope or stored_key not in (fingerprint, legacy_fp):
                    raise ReceiptConflict('A request ID cannot be reused with different criteria. Use a new ID for a new request.')
                if stored_key != fingerprint:
                    receipt['requestKey'] = fingerprint
                    self.save(state)
                result = {**receipt['result'], 'reused': True}
                replay_policy = current_policy(state, scope, cfg['recommendationPreferences'])
                ledger_cards = {c['id']: c for c in state.get('cards', []) if isinstance(c, dict) and c.get('id')}

                def _replay_card_ok(card):
                    if card.get('kind') == 'todo':
                        return is_replayable_todo(state.get('todos', {}).get(card['todoId']), card['todoVersion'], now, working, cfg)
                    return is_replayable_card(ledger_cards.get(card.get('id')), now, normalized, replay_policy, cfg['recommendationPreferences'])

                result['cards'] = [
                    {**c, 'presentation': clean_cached_presentation(c['presentation'])}
                    if isinstance(c.get('presentation'), str) else c
                    for c in result['cards'] if _replay_card_ok(c)
                ]
                result['cacheHit'] = bool(result['cards'])
                if result.get('starterTopics') and resume_empty:
                    pass
                elif result['cards'] or receipt['result']['cards'] or not resume_empty:
                    return result

            ready = self._inventory(state, scope, now, working, channel=channel)
            kinds = working.get('types', ['knowledge', 'artifact', 'todo'])
            ready = [c for c in ready if ('artifact' if c.get('task') else 'knowledge') in kinds]
            todo_ready = (
                ready_items(state, todos.scope(working), now, working, cfg['recommendationPreferences'])
                if working.get('history', 'project') != 'off' and working.get('mode', 'auto') != 'learn' and 'todo' in kinds
                else []
            )
            if channel == 'web':
                todo_ready = [
                    t for t in todo_ready
                    if not (t.get('webShownAt') and (
                        t.get('webShownVersion') is None or t.get('webShownVersion') == t.get('version')
                    ))
                ]
            if kinds == ['todo']:
                selected_todo = todo_ready[:limit]
            else:
                todo_paced = False
                if todo_ready and channel != 'web' and len(ready) >= minimum_ready:
                    latest_todo_shown = max(
                        (float(t.get('lastShown') or 0) for t in state.get('todos', {}).values() if isinstance(t, dict)),
                        default=0.0,
                    )
                    if latest_todo_shown > 0 and (now - latest_todo_shown) < TODO_PACE_SECONDS:
                        batches_since_todo = sum(
                            1 for r in receipts.values()
                            if isinstance(r, dict)
                            and (r.get('request') or {}).get('channel') != 'web'
                            and float(r.get('deliveredAt') or 0) > latest_todo_shown
                            and any(c.get('kind') != 'todo' for c in (r.get('result') or {}).get('cards', ()))
                        )
                        if batches_since_todo < TODO_PACE_BATCHES:
                            todo_paced = True
                selected_todo = [] if todo_paced else todo_ready[:1]

            slots = max(0, limit - len(selected_todo))
            selected = ready[:slots]
            if (slots >= 3 and len(ready) > slots and 'artifact' in kinds and 'knowledge' in kinds
                    and not any(c.get('task') for c in selected)):
                block_skill_swap = (
                    not explicit_skill_request(working)
                    and (skill_cooldown_active(state.get('exposures', []))
                         or any(is_skill_recommendation(c) for c in selected[:slots - 1]))
                )
                top_artifact = next(
                    (c for c in ready[slots:] if c.get('task') and (not block_skill_swap or not is_skill_recommendation(c))),
                    None,
                )
                if top_artifact is not None:
                    selected = [*selected[:slots - 1], top_artifact]
            if len(ready) + len(selected_todo) < minimum_ready:
                selected, selected_todo = [], []

            for card in selected:
                if channel == 'web':
                    card['webShownAt'] = now
                else:
                    card['deliveredAt'] = now
                    entry = exposure(card, now)
                    if personalized_balance(state, scope, working):
                        entry.update(balanceScope=scope, recommendationClass=recommendation_class(card))
                    state.setdefault('exposures', []).append(entry)

            views = [
                {
                    **{k: c[k] for k in ('id', 'title', 'createdAt')},
                    'presentation': clean_cached_presentation(c['presentation']) if isinstance(c.get('presentation'), str) else c.get('presentation', ''),
                    **card_view_tags(c),
                    **({'isSkillRecommendation': True} if c.get('isSkillRecommendation') else {}),
                    **({'skillMeta': dict(c['skillMeta'])} if isinstance(c.get('skillMeta'), dict) else {}),
                    'kind': 'task' if c.get('task') else 'knowledge',
                }
                for c in selected
            ]
            touched_todos = []
            for item in selected_todo:
                stored_todo = state['todos'][item['id']]
                if channel == 'web':
                    stored_todo.update(
                        webShownAt=now,
                        webShownVersion=item['version'],
                        webDeliveredLanguage=working.get('language', 'zh-CN'),
                        webDeliveredView={k: item[k] for k in ('title', 'summary', 'nextStep', 'presentation')},
                    )
                else:
                    stored_todo.update(
                        lastShown=now,
                        shownVersion=item['version'],
                        deliveredLanguage=working.get('language', 'zh-CN'),
                        deliveredView={k: item[k] for k in ('title', 'summary', 'nextStep', 'presentation')},
                    )
                touched_todos.append(stored_todo)
                views.append(view(item))

            remaining = len(ready) - len(selected)
            result = {
                'cards': views, 'remaining': remaining, 'requestId': request_id,
                'language': working.get('language', 'zh-CN'), 'cacheHit': bool(views),
                'refill': {'status': 'not_needed'},
            }
            if not views:
                result['message'] = 'No valid unseen cards are available. Check preparation status; do not repeat old cards or generate on the serving path.'
            receipt_req = {'project': working.get('project', '')}
            if channel == 'web':
                receipt_req['channel'] = 'web'
            if isinstance(working.get('execution'), dict):
                receipt_req['execution'] = {k: v for k, v in working['execution'].items() if k in ('host', 'agent', 'provider')}
            delivery_record = {
                'scope': scope, 'requestKey': fingerprint, 'deliveredAt': now,
                'request': receipt_req, 'result': result,
            }
            receipts[request_id] = delivery_record

            target = max(working.get('count', 5), cfg['generation']['stockTarget'])
            watermark = keep_alive_watermark(target)
            high_reserve = bool(defer_high_stock_refill and views and remaining >= watermark)
            jobs_mutated = False
            before_jobs = (
                copy.deepcopy(state.get('jobs', {})),
                copy.deepcopy(state.get('todoJobs', {})),
            )
            if refill and any(k in kinds for k in ('knowledge', 'artifact')):
                if high_reserve:
                    jobs = self._jobs(state, now)
                    old_job = jobs.get(self.job_key(scope, working))
                    if old_job and old_job.get('status') in ('queued', 'running'):
                        record_observed_job(old_job, state)
                        enqueued = self.public_job(old_job)
                    else:
                        enqueued = {'status': 'stocked', 'available': remaining, 'target': target}
                        if (launch is None and remaining < target
                                and not self.queue.in_cooldown(old_job, working, now, channel)):
                            high_reserve_delegate = (scope, working, remaining, channel, request_id)
                else:
                    enqueued, refill_claim = self.queue.prepare_enqueue(
                        state, scope, working, now, remaining, channel=channel, persist=False,
                    )
                result['refill'] = _strip_job(enqueued)
            elif not refill and resume_empty:
                # Finish an existing wait without restarting a stopped or cancelled worker.
                result['refill'] = _strip_job(self.public_job(state.get('jobs', {}).get(self.job_key(scope, working))))
                if 'todo' in kinds and working.get('mode', 'auto') != 'learn':
                    result['todoRefresh'] = _strip_job(todos.public_job(state.get('todoJobs', {}).get(todos.scope(working))))
            elif not refill:
                result['refill'] = {'status': 'disabled'}

            if refill and 'todo' in kinds and working.get('mode', 'auto') != 'learn':
                refill_running = result.get('refill', {}).get('status') in ('queued', 'running')
                defer_todo_on_active_refill = (
                    high_reserve or (
                        kinds != ['todo'] and todo_launch is None and refill_running
                        and ((not views and remaining == 0) or len(todo_ready) >= 2)
                    )
                )
                if defer_todo_on_active_refill:
                    todo_jobs = todos._jobs(state, now)
                    old_todo = todo_jobs.get(todos.scope(working))
                    if old_todo and old_todo.get('status') in ('queued', 'running'):
                        record_observed_job(old_todo, state)
                        todo_status = todos.public_job(old_todo)
                    elif old_todo and now < old_todo.get('retryAt', 0):
                        todo_status = todos.public_job(old_todo)
                    else:
                        todo_status = {'status': 'idle'}
                else:
                    todo_status, todo_claim = todos.prepare_enqueue(state, working, now, persist=False)
                result['todoRefresh'] = _strip_job(todo_status)

            after_jobs = (state.get('jobs', {}), state.get('todoJobs', {}))
            jobs_mutated = (
                refill_claim is not None
                or todo_claim is not None
                or before_jobs != after_jobs
            )
            if jobs_mutated:
                self.save(state)
            else:
                self.mark_delivered(
                    selected,
                    delivery_key=request_id,
                    delivery_record=delivery_record,
                    exposures=state.get('exposures', []),
                    todos=touched_todos,
                )

        if high_reserve_delegate is not None:
            d_scope, d_working, d_remaining, d_channel, d_req_id = high_reserve_delegate
            delegated_result = {}
            cancel_before_claim = threading.Event()
            claimed_in_db = threading.Event()

            def _try_high_reserve_delegate():
                try:
                    if cancel_before_claim.is_set() or not job_registry.daemon_available(self.settings_directory):
                        return
                    with state_lock(self.directory):
                        if cancel_before_claim.is_set():
                            return
                        st = self.state()
                        enq, claim = self.queue.prepare_enqueue(
                            st, d_scope, d_working, time.time(), d_remaining, channel=d_channel, persist=False,
                        )
                        if claim is None:
                            return
                        record_observed_job({'id': claim['job_id'], 'status': 'queued'})
                        self.save(st)
                        claimed_in_db.set()
                    delegated_result['refill'] = _strip_job(
                        self.queue.launch_prepared(
                            claim,
                            lambda jid: launch_worker(self, '_worker', jid, delegate_only=True),
                            receipt_id=d_req_id,
                        )
                    )
                except Exception:
                    return

            probe_thread = threading.Thread(target=_try_high_reserve_delegate, daemon=True)
            probe_thread.start()
            probe_thread.join(timeout=0.08)
            cancel_before_claim.set()
            if claimed_in_db.is_set() and probe_thread.is_alive():
                # Finish delegating or rolling back a claim already persisted to SQLite.
                probe_thread.join(timeout=0.5)
            if 'refill' in delegated_result:
                result['refill'] = delegated_result['refill']
        if refill_claim is not None:
            result['refill'] = _strip_job(
                self.queue.launch_prepared(refill_claim, launch or self.launch, receipt_id=request_id)
            )
        if todo_claim is not None:
            result['todoRefresh'] = _strip_job(
                todos.launch_prepared(todo_claim, todo_launch, receipt_id=request_id)
            )
        return result

    def refill(self, request, launch=None, *, channel='skill'):
        request = {**request, 'project': str(Path(request['project']).expanduser().resolve())}
        scope, now = self.scope(request), time.time()
        with state_lock(self.directory):
            state = self.state()
            if getattr(self._inventory, '__func__', self._inventory) is inventory:
                count = len(inventory(self, state, scope, now, request, channel=channel, count_only=True))
            else:
                count = len(self._inventory(state, scope, now, request))
            result, claim = self.queue.prepare_enqueue(state, scope, request, now, count, channel=channel, persist=False)
            self.save(state)
        if claim is not None:
            return self.queue.launch_prepared(claim, launch or self.launch)
        return result

    def status(self, request, waiting_for=None, *, channel='skill'):
        from tide.core.generation_budget import public as budget
        from tide.todos.todo_store import TodoStore, ready_items

        scope, now = self.scope(request), time.time()
        todos = TodoStore(self.directory, self.settings_directory)
        cfg = SettingsStore(self.settings_directory).get()
        state = self.state()
        has_active = any(
            isinstance(j, dict) and j.get('status') in ('queued', 'running')
            for group in ('jobs', 'todoJobs')
            for j in state.get(group, {}).values()
        )
        if has_active:
            probe = {
                'jobs': copy.deepcopy(state.get('jobs', {})),
                'todoJobs': copy.deepcopy(state.get('todoJobs', {})),
                'jobHistory': list(state.get('jobHistory', [])),
            }
            self._jobs(probe, now)
            todos._jobs(probe, now)
            status_snapshot = lambda s: (
                {k: j.get('status') for k, j in s.get('jobs', {}).items() if isinstance(j, dict)},
                {k: j.get('status') for k, j in s.get('todoJobs', {}).items() if isinstance(j, dict)},
            )
            if status_snapshot(probe) != status_snapshot(state):
                with state_lock(self.directory):
                    state = self.state()
                    before_status = status_snapshot(state)
                    self._jobs(state, now)
                    todos._jobs(state, now)
                    if before_status != status_snapshot(state):
                        self.save(state)
            else:
                state['jobs'] = probe['jobs']
                state['todoJobs'] = probe['todoJobs']
        jobs = state.get('jobs', {})
        if getattr(self._inventory, '__func__', self._inventory) is inventory:
            balanced, unbalanced = inventory(self, state, scope, now, request, channel=channel, return_pair=True, count_only=True)
        else:
            balanced = self._inventory(state, scope, now, request)
            unbalanced = self._inventory(state, scope, now, request, balance=False)
        count, stored = len(balanced), len(unbalanced)
        generated = [c for c in state['cards'] if not c.get('starter') and c.get('cacheScope') == scope]
        consumed_field = 'webShownAt' if channel == 'web' else 'deliveredAt'
        inventory_summary = {
            'available': count, 'freshAvailable': count, 'eligibleStored': stored,
            'heldForBalance': max(0, stored - count),
            'generated': len(generated), 'consumed': sum(bool(c.get(consumed_field)) for c in generated),
        }
        todo_scope = todos.scope(request)
        target = max(request.get('count', 5), cfg['generation']['stockTarget'])
        receipt = state.get('deliveries', {}).get(waiting_for, {}).get('result', {})
        todo_ready_all = ready_items(state, todo_scope, now, request, cfg['recommendationPreferences'])
        if channel == 'web':
            todo_ready_all = [
                t for t in todo_ready_all
                if not (t.get('webShownAt') and (
                    t.get('webShownVersion') is None or t.get('webShownVersion') == t.get('version')
                ))
            ]
        return {
            **({'receiptReady': bool(receipt.get('cards')) and not receipt.get('starterTopics')} if waiting_for else {}),
            'budget': budget(state, cfg), 'available': count, 'inventory': inventory_summary,
            'lowWater': target, 'capacity': target,
            'delivered': len(state.get('exposures', [])),
            'recommendationBalance': {**delivery_balance(state, scope), 'policy': 'subscription_max_one_in_five'},
            'refill': {**self.public_job(jobs.get(self.job_key(scope, request))), 'available': count},
            'sessionCoverage': read_json(self.directory / 'context-state.json', {}).get('coverage', {}).get(self.base_scope(request)),
            'todos': {
                'actionable': len(todo_ready_all),
                'freshActionable': len(todo_ready_all),
                'refresh': todos.public_job(state.get('todoJobs', {}).get(todo_scope)),
            },
        }
