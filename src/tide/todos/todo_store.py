"""Durable session-backed work items, separate from disposable recommendation cards.

Shares the SQLite WAL ledger so delivery receipts and todo exposure are atomic.
All foreground reads are local and lock-free; session reading and inference live in todo_generation.
"""
import copy
import os
import time
import uuid
from pathlib import Path

from tide.core.job_history import archive
from tide.core.job_registry import JobRegistry, WorkerHeartbeat, launch_worker, record_observed_job, record_spawned_job
from tide.core.job_state import recover
from tide.core.ledger import LedgerStore, state_lock
from tide.core.recommendation_intent import affinity
from tide.core.settings import SettingsStore
from tide.recommendation.quality.preference_policy import current_policy, score, todo_preference_allowed
from tide.recommendation.reading.behavior_feedback import rank, record_selection, signal
from tide.todos.todo_projection import (
    delivered_snapshot, has_cjk_prose, key as query_view_key, needs_language_projection, projected, view_key,
)
from tide.todos.todo_rules import (
    FRESH_SECONDS, IN_PROGRESS_MAX_AGE_SECONDS, IN_PROGRESS_SESSION_ADVANCE_SECONDS,
    MAX_ACTIVE_AGE_SECONDS, REFRESH_SECONDS, REPEAT_SECONDS, STATUSES, TERMINAL,
    defer_until, is_low_value_todo, is_standing_rule_todo, presentation, todo_scope, view,
)


def _session_latest_event_at(state, scope):
    latest = {}
    for item in state.get('todos', {}).values():
        if not isinstance(item, dict) or item.get('scope') != scope:
            continue
        at = max(float(item.get('eventAt') or 0), float(item.get('sourceLatestAt') or 0))
        if at <= 0:
            continue
        for src in item.get('sources', []):
            sid = src.get('id') if isinstance(src, dict) else ''
            if sid and at > latest.get(sid, 0):
                latest[sid] = at
    return latest


def _superseded_mid_session_in_progress(item, session_latest):
    """True for an old in_progress snapshot whose own session continued >= 2h later without revisiting it."""
    if item.get('status') != 'in_progress' or item.get('userOverrideAt'):
        return False
    event_at = float(item.get('eventAt') or 0)
    if event_at <= 0:
        return False
    latest = max(
        [
            float(item.get('sourceLatestAt') or 0),
            *(session_latest.get(s.get('id', ''), 0) for s in item.get('sources', []) if isinstance(s, dict)),
        ],
        default=0.0,
    )
    return latest - event_at >= IN_PROGRESS_SESSION_ADVANCE_SECONDS


def resolve_todo_view(item, request, configured, *, include_closed=False, for_recommendation=True):
    """Authoritative todo visibility, preference exclusion, and language/topic projection."""
    req = request or {}
    if for_recommendation and item.get('recommendationSuppressed') and not item.get('userOverrideAt'):
        return None
    if not todo_preference_allowed(item, req, configured, check_suppressed=for_recommendation):
        return None
    has_filter = any(req.get(k) for k in ('topics', 'excludeTopics', 'userMessage'))
    target_req = req if has_filter else {'language': req.get('language', 'zh-CN')}
    query = query_view_key(target_req)
    lookup_key = query or view_key(target_req)
    shown = item
    if query or needs_language_projection(item, target_req):
        variant = item.get('views', {}).get(lookup_key)
        if variant and variant.get('version') == item['version']:
            if not variant.get('matches'):
                return None
            shown = projected(item, target_req)
            if shown is None:
                return None
        elif not include_closed:
            if req.get('topics') or req.get('userMessage') or needs_language_projection(item, target_req):
                return None
    if not todo_preference_allowed(item, req, configured, projected_item=shown, check_suppressed=for_recommendation):
        return None
    return shown


def is_replayable_todo(item, expected_version, now, request, cfg):
    """Authoritative receipt-replay gate for a previously delivered todo card."""
    if not isinstance(item, dict) or item.get('version') != expected_version:
        return False
    if item.get('request') and todo_scope(item['request'], cfg) != item.get('scope'):
        return False
    if (item.get('status') not in ('open', 'in_progress', 'snoozed')
            or (item.get('status') == 'in_progress' and item.get('userOverrideAt'))
            or item.get('certainty') != 'confirmed'
            or item.get('notBefore', 0) > now
            or now - item.get('checkedAt', 0) > FRESH_SECONDS):
        return False
    return resolve_todo_view(item, request, cfg['recommendationPreferences']) is not None


def visible_web_todos(state, request, cfg):
    """Authoritative list of shown todos projected for Web display."""
    cfg_prefs = cfg['recommendationPreferences']
    lang_req = {'language': request.get('language', 'zh-CN')}
    lang_vkey = view_key(lang_req)
    results = []
    for item in state.get('todos', {}).values():
        shown_at = max(float(item.get('webShownAt') or 0), float(item.get('lastShown') or 0))
        if not shown_at:
            continue
        if item.get('request') and todo_scope(item['request'], cfg) != item.get('scope'):
            continue
        if not todo_preference_allowed(item, request, cfg_prefs):
            continue
        existing_view = item.get('views', {}).get(lang_vkey)
        if existing_view and existing_view.get('version') == item.get('version') and not existing_view.get('matches'):
            continue
        localized = projected(item, lang_req)
        if localized is not None:
            if lang_req['language'] == 'zh-CN' and not has_cjk_prose(localized):
                shown = delivered_snapshot(item, channel='web', language='zh-CN') or localized
            else:
                shown = localized
        else:
            shown = delivered_snapshot(item, channel='web', language=lang_req['language'])
            if shown is None:
                continue
        if not todo_preference_allowed(item, request, cfg_prefs, projected_item=shown):
            continue
        results.append((shown_at, item, shown))
    return results


def ready_items(state, scope, now, request=None, configured=None):
    policy = (
        current_policy(state, scope, configured)
        if configured is not None
        else state.get('preferencePolicies', {}).get(scope)
    )
    session_latest = _session_latest_event_at(state, scope)
    result = []
    for item in state.get('todos', {}).values():
        max_age = (
            IN_PROGRESS_MAX_AGE_SECONDS
            if item.get('status') == 'in_progress' and not item.get('userOverrideAt')
            else MAX_ACTIVE_AGE_SECONDS
        )
        if (item['scope'] != scope or item['status'] not in ('open', 'in_progress', 'snoozed')
                or (item['status'] == 'in_progress' and item.get('userOverrideAt'))
                or item.get('certainty') != 'confirmed' or not (item.get('userIntent') or item.get('summaryIntent'))
                or now - item.get('checkedAt', 0) > FRESH_SECONDS
                or (item.get('eventAt', 0) > 0 and not item.get('userOverrideAt') and now - item['eventAt'] > max_age)
                or (not item.get('userOverrideAt') and is_low_value_todo(item))
                or _superseded_mid_session_in_progress(item, session_latest)
                or item.get('notBefore', 0) > now or not item.get('presentation')):
            continue
        if item.get('shownVersion') == item['version'] and now - item.get('lastShown', 0) < REPEAT_SECONDS:
            continue
        candidate = item
        if (item.get('sources')
                and not any(tok in item['presentation'] for tok in ('本地 ', 'Local ', '远程 ', 'Remote '))):
            candidate = {**item, 'presentation': presentation(item)}
        shown = resolve_todo_view(candidate, request, configured)
        if shown is None:
            continue
        result.append(shown)
    result = sorted(
        result,
        key=lambda i: (-score(i, policy), i.get('lastShown', 0), -max(i.get('eventAt', 0), i.get('userOverrideAt', 0))),
    )
    ranked = rank(result, state, lambda c: score(c, policy) + affinity(c, request or {}, {}))
    seen_titles = set()
    deduped = []
    for item in ranked:
        dedup_key = (item.get('project', ''), ''.join(str(item.get('title', '')).lower().split()))
        if dedup_key[1] and dedup_key in seen_titles:
            continue
        if dedup_key[1]:
            seen_titles.add(dedup_key)
        deduped.append(item)
    return deduped


class TodoStore(LedgerStore):
    @property
    def registry(self):
        return JobRegistry(self, 'todoJobs', 'todos')

    def _jobs(self, state, now):
        return self.registry.recover(state, now)

    def scope(self, request):
        return todo_scope(request, SettingsStore(self.settings_directory).get())

    def launch(self, job_id):
        return launch_worker(self, '_todo-worker', job_id)

    def prepare_enqueue(self, state, request, now, force=False, *, persist=True):
        """Prepare (and optionally persist) a todo worker claim inside state_lock without spawning."""
        if request.get('history', 'project') == 'off':
            return {'status': 'disabled'}, None
        scope = self.scope(request)
        jobs = self._jobs(state, now)
        old = jobs.get(scope)
        if old and old['status'] in ('queued', 'running'):
            record_observed_job(old, state)
            return self.public_job(old), None
        if (old and not force
                and old['request'].get('execution') == request.get('execution')
                and query_view_key(old['request']) == query_view_key(request)
                and now < old.get('retryAt', 0)):
            return self.public_job(old), None
        job = {
            'id': uuid.uuid4().hex, 'status': 'queued', 'createdAt': now, 'pid': None,
            'request': request, 'scope': scope,
        }
        archive(state, old, 'todos')
        jobs[scope] = job
        if persist:
            self.save(state)
        return self.public_job(job), {'scope': scope, 'job_id': job['id'], 'now': now}

    def launch_prepared(self, claim, launch=None, *, receipt_id=None):
        """Spawn a previously persisted todo worker claim outside state_lock."""
        scope, job_id = claim['scope'], claim['job_id']
        strip_job = lambda j: (
            {k: v for k, v in j.items() if k not in ('calls', 'timeline', 'activity', 'waveDiagnostics')}
            if isinstance(j, dict) else j
        )
        try:
            child = (launch or self.launch)(job_id)
        except OSError:
            with self.transaction() as state:
                cur = state.get('todoJobs', {}).get(scope)
                if cur and cur.get('id') == job_id and cur.get('status') in ('queued', 'running'):
                    cur.update(
                        status='failed', finishedAt=claim['now'], retryAt=claim['now'] + 60,
                        error='The background todo update could not start. Other cards remain available.',
                    )
                out = self.public_job(cur)
                if receipt_id and receipt_id in state.get('deliveries', {}):
                    receipt_res = state['deliveries'][receipt_id].get('result')
                    if isinstance(receipt_res, dict):
                        receipt_res['todoRefresh'] = strip_job(out)
                return out
        if not getattr(child, 'delegated', False):
            record_spawned_job(job_id)
        with self.transaction() as state:
            cur = state.get('todoJobs', {}).get(scope)
            if cur and cur.get('id') == job_id:
                cur['pid'] = child.pid
            out = self.public_job(cur)
            if receipt_id and receipt_id in state.get('deliveries', {}):
                receipt_res = state['deliveries'][receipt_id].get('result')
                if isinstance(receipt_res, dict):
                    receipt_res['todoRefresh'] = strip_job(out)
            return out

    @staticmethod
    def public_job(job):
        if not job:
            return {'status': 'idle'}
        public = {k: v for k, v in job.items() if k not in ('request', 'scope')}
        recover({'job': public}, 'todos')
        return public

    def refresh(self, request, launch=None):
        with self.transaction() as state:
            public, claim = self.prepare_enqueue(state, request, time.time(), force=True, persist=False)
        if claim is not None:
            return self.launch_prepared(claim, launch=launch)
        return public

    def listing(self, request, include_closed=False):
        scope = self.scope(request)
        now = time.time()
        state = self.state()
        has_active = any(
            isinstance(j, dict) and j.get('status') in ('queued', 'running')
            for j in state.get('todoJobs', {}).values()
        )
        if has_active:
            probe = {
                'todoJobs': copy.deepcopy(state.get('todoJobs', {})),
                'jobHistory': list(state.get('jobHistory', [])),
            }
            self._jobs(probe, now)
            status_of = lambda s: {k: j.get('status') for k, j in s.get('todoJobs', {}).items() if isinstance(j, dict)}
            if status_of(probe) != status_of(state):
                with self.transaction() as state:
                    self._jobs(state, now)
            else:
                state['todoJobs'] = probe['todoJobs']
        cfg_prefs = SettingsStore(self.settings_directory).get()['recommendationPreferences']
        session_latest = _session_latest_event_at(state, scope)
        raw_items = [
            i for i in state.get('todos', {}).values()
            if i['scope'] == scope
            and (include_closed or (
                i['status'] not in TERMINAL
                and (i.get('userOverrideAt') or not is_low_value_todo(i))
                and not _superseded_mid_session_in_progress(i, session_latest)
            ))
        ]
        items = []
        for item in raw_items:
            shown = resolve_todo_view(item, request, cfg_prefs, include_closed=include_closed, for_recommendation=False)
            if shown is not None:
                items.append(shown)
        return {
            'items': sorted(items, key=lambda i: -i['updatedAt']),
            'refresh': self.public_job(state.get('todoJobs', {}).get(scope)),
            'coverage': state.get('todoCoverage', {}).get(scope, {}),
        }

    def get(self, item_id):
        item = self.get_todos().get(item_id)
        if not item:
            raise ValueError('Task not found.')
        cfg = SettingsStore(self.settings_directory).get()
        if item.get('request') and todo_scope(item['request'], cfg) != item['scope']:
            raise ValueError('Task source permissions changed. Refresh tasks within the current scope.')
        return item

    def feedback(self, item_id, value, until=None):
        mapping = {
            'done': 'done', 'cancel': 'cancelled', 'dismissed': 'cancelled',
            'later': 'snoozed', 'resume': 'open', 'started': 'in_progress',
        }
        if value not in mapping:
            raise ValueError('Task feedback supports done, cancel, later, resume and started.')
        until = defer_until(until)
        if until is not None and (value != 'later' or until <= time.time()):
            raise ValueError('The defer-until time must be in the future.')
        with state_lock(self.directory):
            self.get(item_id)
            state = self.state()
            item = state['todos'][item_id]
            now = time.time()
            item.update(
                status=mapping[value],
                notBefore=(until or now + 86400) if value == 'later' else 0,
                userOverrideAt=now, updatedAt=now, version=item['version'] + 1,
            )
            if value == 'resume':
                item.update(checkedAt=now, certainty='confirmed', userIntent=True)
            if value in ('started', 'done'):
                signal(state, item_id, 'outcome', value, now)
            item.setdefault('events', []).append({'kind': 'feedback', 'value': value, 'at': now})
            self.save(state)
            return item

    def start(self, item_id, *, agent=None, project=None, channel=None):
        if channel not in (None, 'skill', 'web'):
            raise ValueError('channel must be skill or web')
        item = self.get(item_id)
        if item['status'] in TERMINAL:
            raise ValueError('This task is closed. Explicitly resume it before continuing.')
        record_selection(self, item_id, 'started', agent=agent, project=project or item.get('project'))
        cfg = SettingsStore(self.settings_directory).get()
        snap = delivered_snapshot(item, channel=channel)
        if snap is not None:
            shown = snap
            lang = shown.get('language') or cfg.get('defaults', {}).get('language') or 'zh-CN'
        else:
            lang = (
                item.get('language') or item.get('webDeliveredLanguage')
                or item.get('deliveredLanguage') or cfg.get('defaults', {}).get('language') or 'zh-CN'
            )
            shown = item
            if lang in ('en', 'zh-CN'):
                localized = projected(item, {'language': lang})
                if localized is not None:
                    shown = localized
        english = lang == 'en'
        workspace = shown.get('project', '')
        return {
            'item': shown, 'workspace': workspace, 'projectExists': bool(workspace) and Path(workspace).is_dir(),
            'sources': shown['sources'], 'nextStep': shown['nextStep'], 'status': 'ready',
            'selectionRef': f'[tide-card:{item_id}]',
            'next': (
                'Check the latest progress in the original project before continuing. This command has not executed or completed the task.'
                if english else '在原项目核对最新进展，再继续下一步。此命令没有执行任务，也没有把待办标为完成。'
            ),
        }

    def run_job(self, job_id, model=None, collector=None):
        with state_lock(self.directory):
            state = self.state()
            self._jobs(state, time.time())
            job = next((j for j in state.get('todoJobs', {}).values() if j['id'] == job_id), None)
            if not job or job['status'] != 'queued':
                self.save(state)
                return
            now_start = time.time()
            job.update(
                status='running', pid=os.getpid(), startedAt=now_start,
                heartbeatAt=now_start, heartbeatMonotonic=time.monotonic(), stage='analyzing',
            )
            self.save(state)
        registry = JobRegistry(self, 'todoJobs', 'todos')
        heartbeat = WorkerHeartbeat(lambda: registry.update(job_id), 2)
        stopped = heartbeat.__enter__()
        result = {}
        try:
            from tide.core.generation_budget import reserve
            from tide.todos.todo_generation import update
            reserve(self, 'todo:' + job_id, 'todos')
            evidence_error = ''
            for attempt in range(2):
                try:
                    result = update(
                        self,
                        {**job, 'evidenceRetry': bool(attempt), 'evidenceError': evidence_error},
                        model=model, collector=collector,
                    )
                    break
                except ValueError as error:
                    if attempt or 'Todo evidence failed validation' not in str(error):
                        raise
                    evidence_error = 'Previous validation errors: ' + (
                        str(error).partition('Retry this chunk later. ')[2]
                        or str(error).partition('。 ')[2]
                        or 'invalid_event_fields'
                    )
                    if stopped.wait(2):
                        return
                    with state_lock(self.directory):
                        state = self.state()
                        current = state.get('todoJobs', {}).get(job['scope'])
                        if not current or current['id'] != job_id or current['status'] != 'running':
                            if model is None:
                                from tide.core.providers import stop_models
                                stop_models()
                            return
                        current['recoveryAttempts'] = 1
                        current['lastValidationError'] = str(error)
                        self.save(state)

            if model is None and collector is None:
                prefs_mid = SettingsStore(self.settings_directory).get()['recommendationPreferences']
                for _ in range(2):
                    more_work = result.get('unanalyzedPending', result.get('pending', 0))
                    if not more_work or result.get('readErrors') or not result.get('calls') or stopped.is_set():
                        break
                    if len(ready_items(self.state(), job['scope'], time.time(), job['request'], prefs_mid)) >= 2:
                        break
                    with state_lock(self.directory):
                        state = self.state()
                        current = state.get('todoJobs', {}).get(job['scope'])
                        if current and current['id'] == job_id and current['status'] == 'running':
                            current.update(
                                calls=result.get('calls', 0), accepted=result.get('accepted', 0),
                                rejected=result.get('rejected', 0), sessions=result.get('sessions', 0),
                            )
                            self.save(state)
                    extra = update(self, job, model=None, collector=None)
                    result = {
                        **extra,
                        'calls': result.get('calls', 0) + extra.get('calls', 0),
                        'accepted': result.get('accepted', 0) + extra.get('accepted', 0),
                        'rejected': result.get('rejected', 0) + extra.get('rejected', 0),
                    }
            status = 'partial' if result.get('pending') or result.get('readErrors') else 'completed'
        except Exception as error:
            result = {
                **result,
                'error': str(error)[:200] if isinstance(error, (RuntimeError, ValueError)) else 'The todo update failed. Existing records are preserved; retry later.',
            }
            status = 'partial' if result.get('accepted', 0) else 'failed'
        finally:
            heartbeat.__exit__()
        with state_lock(self.directory):
            state = self.state()
            current = state.get('todoJobs', {}).get(job['scope'])
            if not current or current['id'] != job_id or current['status'] != 'running':
                return
            if status == 'failed' and current.get('accepted', 0):
                status = 'partial'
            now_done = time.time()
            prefs = SettingsStore(self.settings_directory).get()['recommendationPreferences']
            stocked_partial = (
                status == 'partial' and not result.get('readErrors')
                and not result.get('error')
                and len(ready_items(state, job['scope'], now_done, job['request'], prefs)) >= 2
            )
            exhausted_partial = (
                status == 'partial' and not result.get('readErrors')
                and not result.get('error')
                and result.get('unanalyzedPending') == 0
                and not result.get('activeSessionsSkipped')
            )
            cooldown = REFRESH_SECONDS if (status == 'completed' or stocked_partial or exhausted_partial) else 60
            current.update(
                result, status=status, finishedAt=now_done, heartbeatAt=now_done,
                retryAt=now_done + cooldown,
            )
            self.save(state)
