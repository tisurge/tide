"""Thin Web feed projection and interaction service directly over Application + SQLite WAL."""
import copy
import json
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from tide.core.cache_control import control
from tide.core.feed_request import normalize_request
from tide.core.generation_budget import public as budget_public
from tide.core.language import LanguageStore
from tide.core.ledger import state_lock
from tide.feed.card_store import visible_history_cards
from tide.feed.feed_inventory import inventory as real_inventory
from tide.recommendation.quality.preference_policy import card_excluded
from tide.recommendation.reading.behavior_feedback import observe as observe_behavior, signal
from tide.recommendation.reading.engagement import card_engagement, session_engagement, summary as engagement_summary
from tide.recommendation.reading.handoff import build_topic_handoff
from tide.todos.todo_store import visible_web_todos

RATING_VALUES = ('useful', 'notUseful')
RATING_REASONS = ('不相关', '太浅', '看过了', '猜错了我', '其他')
NOTE_LIMIT = 80
MAX_QUEUED = 4
STREAM_CACHE_TTL = 5.0


def external_ids(card):
    if not isinstance(card, dict):
        return []
    return [r['web_id'] for r in card.get('externalReferences', []) if isinstance(r, dict) and r.get('web_id')]


class WebFeedService:
    """Single-source-of-truth Web projection over the unified SQLite WAL ledger."""

    def __init__(self, application, settings=None):
        if isinstance(application, (str, Path)):
            from tide.app.application import Application
            application = Application(application)
        self.app = application
        self.directory = application.directory
        self.state_directory = application.feed.directory
        self.settings = settings or application.settings
        self.ledger = application.feed
        self.path = self.ledger.path
        self.instance = uuid.uuid4().hex
        self.changed = threading.Condition(threading.RLock())
        self._revision = 0
        self._stream_cache = {}
        self._stream_signatures = {}
        self._tls = threading.local()

    def save(self, state):
        return self.ledger.save(state)

    def notify(self):
        with self.changed:
            self._revision += 1
            self._stream_cache.clear()
            self.changed.notify_all()

    def busy(self):
        jobs = self.ledger.get_jobs('refill')
        return any(isinstance(j, dict) and j.get('status') in ('queued', 'running') for j in jobs.values())

    def card_refs(self, topic_id):
        card = self.ledger.get_card(topic_id)
        if card is None:
            return None
        return list(card.get('externalReferences', []))

    def card_external_ids(self, topic_id):
        return external_ids(self.ledger.get_card(topic_id))

    def card_external_sources(self, topic_id):
        card = self.ledger.get_card(topic_id)
        if not isinstance(card, dict):
            return {}
        return {
            r['web_id']: r['source']
            for r in card.get('externalReferences', [])
            if isinstance(r, dict) and r.get('web_id') and r.get('source')
        }

    def _visible_card(self, topic_id):
        card = self.ledger.get_card(topic_id)
        if card is None or card.get('review') or not (card.get('deliveredAt') or card.get('webShownAt')):
            return None
        return card

    def _source_signature(self):
        parts = [self.ledger.revision()]
        for path in (
            self.directory / 'settings.json',
            self.directory / '.cache-control.json',
            self.directory / 'language-state.json',
            self.state_directory / 'context-state.json',
        ):
            try:
                st = path.stat()
                parts.append((st.st_ino, st.st_mtime_ns, st.st_size))
            except OSError:
                parts.append((0, 0, 0))
        return tuple(parts)

    def wait_for_change(self, revision, timeout=10, request=None):
        req_key = json.dumps(request or {}, sort_keys=True, ensure_ascii=False)
        with self.changed:
            cached_pre = self._stream_cache.get(req_key)
            wait_limit = min(timeout, 0.5)
            if cached_pre is not None and cached_pre.get('next_expiry') is not None:
                remaining = cached_pre['next_expiry'] - time.time()
                wait_limit = max(0.01, min(wait_limit, remaining))
            self.changed.wait_for(lambda: self._revision != revision, timeout=wait_limit)
            cur_rev = self._revision
        sig = self._source_signature()
        now_wall = time.time()
        now_mono = time.monotonic()
        utc_day = datetime.fromtimestamp(now_wall, timezone.utc).date().isoformat()
        with self.changed:
            cached = self._stream_cache.get(req_key)
            if (cached is not None
                    and cur_rev == revision
                    and cached['sig'] == sig
                    and cached['revision'] == cur_rev
                    and not cached['has_active_job']
                    and cached['utc_day'] == utc_day
                    and (now_mono - cached['cached_mono']) < STREAM_CACHE_TTL
                    and (cached['next_expiry'] is None or now_wall < cached['next_expiry'])):
                return cur_rev, {**cached['result'], 'revision': cur_rev}

        self._tls.read_sig = None
        result = self.public(request)
        read_sig = getattr(self._tls, 'read_sig', None) or sig
        post_sig = self._source_signature()
        post_wall = time.time()
        post_mono = time.monotonic()
        has_active_job = (result.get('job') or {}).get('status') in ('queued', 'running')
        payload_sig = json.dumps({k: v for k, v in result.items() if k != 'revision'}, sort_keys=True)
        # Cache only if no external writer modified the ledger or metadata during/after our snapshot read.
        cacheable = (post_sig == read_sig) and not has_active_job
        next_exp = self.ledger.next_expiry(post_wall, channel='web') if cacheable else None
        with self.changed:
            if payload_sig != self._stream_signatures.get(req_key):
                self._stream_signatures[req_key] = payload_sig
                self._revision += 1
            result['revision'] = self._revision
            if cacheable:
                if len(self._stream_cache) > 16:
                    self._stream_cache.clear()
                self._stream_cache[req_key] = {
                    'sig': post_sig,
                    'revision': self._revision,
                    'result': result,
                    'utc_day': datetime.fromtimestamp(post_wall, timezone.utc).date().isoformat(),
                    'cached_mono': post_mono,
                    'has_active_job': False,
                    'next_expiry': next_exp,
                }
            else:
                self._stream_cache.pop(req_key, None)
            return self._revision, result

    def public(self, raw=None):
        now = time.time()
        raw = raw or {}
        read_sig = self._source_signature()
        self._tls.read_sig = read_sig
        cfg = self.settings.get()
        lang = LanguageStore(self.directory).resolve(raw, cfg)['language']
        request = normalize_request({**raw, 'language': lang}, cfg)
        scope = self.ledger.scope(request)

        # Lock-free read first; only acquire state_lock if an expired active job requires terminal recovery.
        state = self.ledger.state()
        jobs_map = state.get('jobs', {})
        if any(isinstance(j, dict) and j.get('status') in ('queued', 'running') for j in jobs_map.values()):
            probe = {'jobs': copy.deepcopy(jobs_map), 'jobHistory': list(state.get('jobHistory', []))}
            before = {k: j.get('status') for k, j in jobs_map.items() if isinstance(j, dict)}
            self.ledger._jobs(probe, now)
            after = {k: j.get('status') for k, j in probe['jobs'].items() if isinstance(j, dict)}
            if before != after:
                with state_lock(self.state_directory):
                    state = self.ledger.state()
                    before_locked = {k: j.get('status') for k, j in state.get('jobs', {}).items() if isinstance(j, dict)}
                    self.ledger._jobs(state, now)
                    after_locked = {k: j.get('status') for k, j in state.get('jobs', {}).items() if isinstance(j, dict)}
                    if before_locked != after_locked:
                        self.ledger.save(state)
                    self._tls.read_sig = self._source_signature()
            else:
                state['jobs'] = probe['jobs']

        job = state.get('jobs', {}).get(self.ledger.job_key(scope, request))
        web_meta = state.get('web') if isinstance(state.get('web'), dict) else {}
        ratings = web_meta.get('ratings', {}) if isinstance(web_meta.get('ratings'), dict) else {}
        engaged = web_meta.get('engagement', {}) if isinstance(web_meta.get('engagement'), dict) else {}
        cfg_prefs = cfg['recommendationPreferences']

        # Project directly from the single snapshot so cards, feedback, ratings and availability stay atomic.
        visible = visible_history_cards(state, predicate=lambda c: not card_excluded(c, request, cfg_prefs))
        windowed = visible[:60] + [c for c in visible[60:] if c.get('feedback') == 'saved']

        def _format_topic(card):
            eng = card_engagement(engaged.get(card['id'], {}))
            return {
                **{k: v for k, v in card.items() if k != 'contextSources'},
                'handoffUrl': '',
                'feedback': card.get('feedback', ''),
                'rating': ratings.get(card['id']) or None,
                'engagement': eng,
                'engagementText': engagement_summary(eng),
            }

        topics = [_format_topic(c) for c in windowed]
        todo_category = 'Open Task' if request.get('language') == 'en' else '未完成的事'
        for shown_at, item, shown in visible_web_todos(state, request, cfg):
            topics.append({
                **shown,
                'todo': True,
                'hook': shown['summary'],
                'why': '',
                'category': todo_category,
                'direction': '继续深挖',
                'references': [],
                'externalReferences': [],
                'feedback': 'dismissed' if item['status'] in ('done', 'cancelled', 'superseded') else '',
                'handoffUrl': '',
                'createdAt': datetime.fromtimestamp(shown_at, timezone.utc).isoformat(),
            })

        queue = {'pending': 0, 'batch': 0, 'cards': 0, 'limit': MAX_QUEUED}
        if job:
            status = job['status']
            job_payload = {
                **self.ledger.public_job(job),
                'status': (
                    'running' if status in ('queued', 'running')
                    else 'error' if status == 'failed'
                    else 'done' if status == 'completed'
                    else status
                ),
                'message': job.get('error') or (
                    'Background preparation is running. Existing cards remain available.'
                    if status in ('queued', 'running')
                    else 'Background preparation has finished.'
                ),
            }
            if status in ('queued', 'running') and job.get('pendingRequest'):
                queue['pending'] = 1
        else:
            job_payload = {'status': 'idle', 'message': ''}

        if getattr(self.ledger._inventory, '__func__', self.ledger._inventory) is real_inventory:
            available = len(real_inventory(self.ledger, state, scope, now, request, channel='web', count_only=True))
        else:
            available = len(self.ledger._inventory(state, scope, now, request, channel='web'))

        return {
            'revision': self._revision,
            'instance': self.instance,
            'topics': topics,
            'generatedAt': web_meta.get('generatedAt', ''),
            'model': (job or {}).get('model') or web_meta.get('model', ''),
            'job': job_payload,
            'sourceCount': web_meta.get('sourceCount', 0),
            'meta': copy.deepcopy(web_meta.get('meta', {})),
            'queue': queue,
            'budget': budget_public(state, cfg),
            'available': available,
            'cacheResets': control(self.directory).get('resets', {}),
        }

    def feedback(self, topic_id, value, raw=None):
        if value not in ('dismissed', 'known', 'saved', 'opened', ''):
            raise ValueError('Invalid topic feedback')
        with state_lock(self.state_directory):
            card = self._visible_card(topic_id)
            if card is None:
                raise ValueError('Invalid topic feedback')
            if value != 'opened' or card.get('feedback') != 'saved':
                state = self.ledger.state()
                target = next((c for c in reversed(state['cards']) if c.get('id') == topic_id), None)
                if target is None:
                    raise ValueError('Invalid topic feedback')
                target['feedback'] = value
                for exp in state.get('exposures', []):
                    if exp.get('id') == topic_id:
                        exp['feedback'] = value
                channel = 'selection' if value == 'opened' else 'feedback'
                signal(state, topic_id, channel, value)
                self.ledger.update_card_and_kv(
                    target,
                    {
                        'exposures': state.get('exposures', []),
                        'behavior': state.get('behavior', {}),
                        'feedbackEvents': state.get('feedbackEvents', []),
                    },
                )
        self.notify()
        return self.public(raw)

    def rate(self, topic_id, value, reasons=None, note=''):
        reasons = [] if reasons is None else reasons
        if value not in (*RATING_VALUES, '') or not isinstance(reasons, list) or not isinstance(note, str):
            raise ValueError('Invalid rating')
        with state_lock(self.state_directory):
            card = self._visible_card(topic_id)
            if card is None:
                raise ValueError('This topic no longer exists. Refresh the page.')
            state = self.ledger.state()
            web = state.setdefault('web', {})
            ratings = web.setdefault('ratings', {})
            if not value:
                ratings.pop(topic_id, None)
            else:
                picked = [r for r in RATING_REASONS if r in reasons] if value == 'notUseful' else []
                text = ' '.join(note.split())[:NOTE_LIMIT] if value == 'notUseful' else ''
                ratings[topic_id] = {
                    'value': value,
                    'reasons': picked,
                    **({'note': text} if text else {}),
                    'at': datetime.now(timezone.utc).isoformat(),
                }
            signal(state, topic_id, 'rating', value)
            self.ledger.update_card_and_kv(
                card,
                {
                    'web': web,
                    'behavior': state.get('behavior', {}),
                    'feedbackEvents': state.get('feedbackEvents', []),
                },
            )
            ids = external_ids(card)
        self.notify()
        return ids

    def handoff(self, topic_id, reading_level=None):
        with state_lock(self.state_directory):
            card = self._visible_card(topic_id)
            if card is None:
                raise ValueError('This topic no longer exists. Refresh the page.')
            web = self.ledger.get_kv('web', {})
            if not isinstance(web, dict):
                web = {}
            reading_levels = web.get('readingLevels', {})
            result, updated_levels, changed = build_topic_handoff(
                card, reading_levels, self.directory, self.settings.get(), reading_level=reading_level,
            )
            if changed:
                web['readingLevels'] = updated_levels
                self.ledger.update_card_and_kv(card, {'web': web})
        if changed:
            self.notify()
        return result

    def clear_queue(self, raw=None):
        with state_lock(self.state_directory):
            state = self.ledger.state()
            changed = False
            for job in state.get('jobs', {}).values():
                if isinstance(job, dict) and job.get('pendingRequest'):
                    job.pop('pendingRequest', None)
                    changed = True
            if changed:
                self.ledger.save(state)
        self.notify()
        return self.public(raw)

    def observe_sessions(self, sessions, cfg=None):
        """Fold handed-off and Skill-selected sessions into engagement; returns {topic_id: external_ids}."""
        if not sessions:
            return {}
        cfg = cfg or self.settings.get()
        permitted = []
        for item in sessions:
            if item.get('source') not in cfg.get('sources', []):
                continue
            excluded = cfg.get('excludedProjects', [])
            if (item.get('projectKey') or item.get('cwd') or item.get('project')) in excluded or item.get('cwd') in excluded:
                continue
            permitted.append(item)
        if not permitted:
            return {}

        snapshot = self.ledger.state()
        if not observe_behavior(snapshot, permitted):
            return {}

        engaged = {}
        with state_lock(self.state_directory):
            state = self.ledger.state()
            before_eng = copy.deepcopy(state.get('web', {}).get('engagement', {}))
            if observe_behavior(state, permitted):
                self.ledger.save(state)
                after_eng = state.get('web', {}).get('engagement', {})
                cards_by_id = {c['id']: c for c in state.get('cards', []) if isinstance(c, dict) and c.get('id')}
                for cid, rows in after_eng.items():
                    if rows != before_eng.get(cid):
                        if any(r.get('level') in ('engaged', 'deep') for r in rows.values() if isinstance(r, dict)):
                            engaged[cid] = external_ids(cards_by_id.get(cid))
        if engaged:
            self.notify()
        return engaged
