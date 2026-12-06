"""Comprehensive boundary and invariant regression tests across Tide subsystems."""
import io
import json
import os
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tide.app.application import Application
from tide.app import skill_cli
from tide.core.host_runtime import hold_delivery_jobs
from tide.core.job_registry import JobRegistry, WorkerHeartbeat
from tide.core.settings import SettingsStore, write_json
from tide.recommendation.reading.behavior_feedback import rank
from tide.core.cache_control import CONFIRM, GROUPS
from tide.feed.refill_worker import run_job as run_refill_job
from tide.app.web_feed import WebFeedService as SharedRecommendationStore
from tide.recommendation.quality import editorial
from tide.recommendation.quality.preference_policy import (
    card_excluded, digest, matches_excluded, todo_excluded,
)
from tide.recommendation.reading.card_presentation import card_display
from tide.sessions.remote_sessions import RemoteSessionStore
from tide.sessions.session_context import SessionContext, chunks, identify
from tide.sessions.session_scope import excluded_project
from tide.sources.material_quality import attach_to_cards
from tide.sources.source_identity import is_cjk_card_prose
from tide.todos.todo_generation import apply_events, fingerprint
from tide.todos.todo_projection import key as todo_view_key
from tide.todos.todo_store import TodoStore, ready_items
from tide.todos.todo_views import prepare as prepare_todo_views


def _stamp(offset=0):
    return datetime.fromtimestamp(time.time() + offset, timezone.utc).isoformat()


def _todo_event(message, status='open', subject='Finish quarterly export', title='Finish quarterly export',
                summary='The CSV exporter still needs cursor pagination.', next_step='Add pagination to export_rows.'):
    return {
        'targetId': '', 'subject': subject, 'title': title, 'summary': summary,
        'nextStep': next_step, 'status': status, 'certainty': 'confirmed',
        'kind': 'intent' if status == 'open' else 'progress',
        'condition': '', 'notBefore': '',
        'evidence': [{'messageId': message['id'], 'quote': message['text']}],
    }


class BoundaryInvariantTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.settings_dir = self.root / 'settings'
        self.state_dir = self.root / 'state'
        self.project = self.root / 'project'
        self.project.mkdir()

    def test_todo_views_projects_in_progress_rejects_cjk_in_en_and_rechecks_on_exclusion_change(self):
        store = TodoStore(self.state_dir, self.settings_dir)
        SettingsStore(self.settings_dir).set('defaults.language', 'en')
        req = {'project': str(self.project), 'history': 'project', 'external': 'off', 'mode': 'auto',
               'sources': ['Codex'], 'language': 'en'}
        scope = store.scope(req)
        now = time.time()
        source = {
            'id': 'session-inprog', 'sessionId': '00000000-0000-0000-0000-000000000001',
            'source': 'Codex', 'title': 'Export pipeline', 'cwd': str(self.project),
            'project': self.project.name, 'updated': _stamp(-600), 'limited': False,
            'messages': [
                {'role': 'user', 'text': 'We still need to add cursor pagination to the CSV exporter.', 'timestamp': _stamp(-600)},
                {'role': 'user', 'text': 'Also refactor the auth middleware retry loop before release.', 'timestamp': _stamp(-500)},
            ],
        }
        msgs = [{**m, 'id': fingerprint(m)} for m in source['messages']]
        state = {'cards': []}
        apply_events(state, {'scope': scope, 'request': req}, source, msgs, [
            _todo_event(msgs[0], status='in_progress', subject='CSV pagination', title='补齐导出分页',
                        summary='导出模块还缺游标分页逻辑。', next_step='实现分页并补单测。'),
            _todo_event(msgs[1], status='in_progress', subject='Auth retry loop', title='重构认证重试',
                        summary='认证中间件需要退避重试。', next_step='补齐退避参数。'),
        ], now)
        todos = list(state['todos'].values())
        todos[0]['checkedAt'] = now
        todos[1]['checkedAt'] = now
        # User explicitly took ownership of the second in_progress todo.
        todos[1]['userOverrideAt'] = now
        job = {'id': 'j-view', 'scope': scope, 'status': 'running', 'request': req}
        state['todoJobs'] = {scope: job}
        store.save(state)

        seen_ids = []

        def cjk_leaking_model(prompt, schema, stage):
            payload = json.loads(prompt.split('\n')[-1])
            seen_ids.extend(row['id'] for row in payload['items'])
            return {'items': [{
                'id': payload['items'][0]['id'], 'matches': True,
                'title': '未翻译的中文标题', 'summary': '这里泄露了中文摘要内容。', 'nextStep': '继续处理中文下一步。',
            }]}, 'fake'

        self.assertEqual(prepare_todo_views(store, job, cjk_leaking_model), 1)
        # Only the un-overridden in_progress item should be projected; CJK output must be rejected for en.
        self.assertEqual(seen_ids, [todos[0]['id']])
        self.assertEqual(ready_items(store.state(), scope, now, req), [])

        def clean_en_model(prompt, schema, stage):
            payload = json.loads(prompt.split('\n')[-1])
            return {'items': [{
                'id': payload['items'][0]['id'], 'matches': True,
                'title': 'Add cursor pagination to CSV export',
                'summary': 'The exporter still stops after the first page.',
                'nextStep': 'Wire cursor pagination into export_rows and add tests.',
            }]}, 'fake'

        self.assertEqual(prepare_todo_views(store, job, clean_en_model), 1)
        ready = ready_items(store.state(), scope, now, req)
        self.assertEqual(len(ready), 1)
        self.assertEqual(ready[0]['title'], 'Add cursor pagination to CSV export')

        # Adding a configured exclusion must re-evaluate cached views even if item version did not change.
        SettingsStore(self.settings_dir).preference('exclude', 'pagination')
        calls = []

        def reeval_model(prompt, schema, stage):
            calls.append(1)
            payload = json.loads(prompt.split('\n')[-1])
            return {'items': [{
                'id': payload['items'][0]['id'], 'matches': True,
                'title': 'Add cursor pagination to CSV export',
                'summary': 'The exporter still stops after the first page.',
                'nextStep': 'Wire cursor pagination into export_rows and add tests.',
            }]}, 'fake'

        self.assertEqual(prepare_todo_views(store, job, reeval_model), 1)
        self.assertEqual(len(calls), 1)
        # Literal exclusion safety net flips matches to False even when the model says True.
        saved_view = store.state()['todos'][todos[0]['id']]['views'][todo_view_key(req)]
        self.assertFalse(saved_view['matches'])
        self.assertEqual(ready_items(store.state(), scope, now, req), [])

    def test_todo_listing_honors_filters_and_cli_explicit_project_dot(self):
        store = TodoStore(self.state_dir, self.settings_dir)
        SettingsStore(self.settings_dir).set('defaults.language', 'zh-CN')
        base_req = {'project': str(self.project), 'history': 'project', 'external': 'off', 'mode': 'auto',
                    'sources': ['Codex'], 'language': 'zh-CN'}
        scope = store.scope(base_req)
        now = time.time()
        src = {
            'id': 'session-filter', 'sessionId': '00000000-0000-0000-0000-000000000002',
            'source': 'Codex', 'title': 'Mixed tasks', 'cwd': str(self.project),
            'project': self.project.name, 'updated': _stamp(-600), 'limited': False,
            'messages': [
                {'role': 'user', 'text': 'We should benchmark the crypto arbitrage bot tomorrow.', 'timestamp': _stamp(-600)},
                {'role': 'user', 'text': 'Finish SQLite WAL vacuum tooling next week.', 'timestamp': _stamp(-500)},
            ],
        }
        msgs = [{**m, 'id': fingerprint(m)} for m in src['messages']]
        state = {'cards': []}
        apply_events(state, {'scope': scope, 'request': base_req}, src, msgs, [
            _todo_event(msgs[0], subject='Crypto arbitrage bot', title='Crypto arbitrage bot'),
            _todo_event(msgs[1], subject='SQLite WAL vacuum', title='SQLite WAL vacuum'),
        ], now)
        t_crypto, t_sql = list(state['todos'].values())
        en_req = {**base_req, 'language': 'en'}
        t_crypto.setdefault('views', {})[todo_view_key(en_req)] = {
            'version': t_crypto['version'], 'matches': False,
            'title': 'Crypto arbitrage bot', 'summary': 's', 'nextStep': 'n', 'presentation': 'p',
        }
        store.save(state)

        # Listing with excludeTopics must filter matching todo.
        listed_excl = store.listing({**base_req, 'excludeTopics': ['crypto']})['items']
        self.assertEqual([i['id'] for i in listed_excl], [t_sql['id']])

        # Listing in English must NOT fall back to raw item when a view explicitly says matches=False.
        listed_en = store.listing(en_req)['items']
        self.assertEqual([i['id'] for i in listed_en], [t_sql['id']])

        # Explicit `todos --project .` must override defaults.project rather than falling back.
        other_proj = self.root / 'other-default-project'
        other_proj.mkdir()
        SettingsStore(self.settings_dir).set('defaults.project', str(other_proj))
        out = io.StringIO()
        old_cwd = os.getcwd()
        try:
            os.chdir(self.project)
            with redirect_stdout(out):
                rc = skill_cli.main(['--data-dir', str(self.state_dir), '--settings-dir', str(self.settings_dir),
                                     'todos', '--project', '.', '--history', 'project', '--source', 'Codex'])
        finally:
            os.chdir(old_cwd)
        self.assertEqual(rc, 0)
        parsed = json.loads(out.getvalue())
        self.assertEqual(len(parsed['items']), 2)

    def test_active_session_does_not_mutate_todos_or_leak_into_listing(self):
        store = TodoStore(self.state_dir, self.settings_dir)
        SettingsStore(self.settings_dir).set('defaults.language', 'zh-CN')
        req = {'project': str(self.project), 'history': 'project', 'external': 'off', 'mode': 'auto', 'sources': ['Codex']}
        active_src = identify({
            'id': 'session-active-live', 'sessionId': '00000000-0000-0000-0000-000000000003',
            'source': 'Codex', 'title': 'Live work', 'cwd': str(self.project),
            'project': self.project.name, 'updated': _stamp(0), 'limited': False,
            'messages': [{'role': 'user', 'text': 'Still editing this migration script right now.', 'timestamp': _stamp(0)}],
        })
        # Pre-seed a cached partial observation via real SessionContext.analyze as if an earlier chunk was analyzed before the session went active again.
        memory = SessionContext(self.settings_dir / 'session-context')
        cfg = SettingsStore(self.settings_dir).get()
        msg = active_src['messages'][0]

        def seed_model(prompt, schema, stage):
            payload = json.loads(prompt.split('\n')[-1])
            return {'chunks': [{
                'chunkId': payload['chunks'][0]['chunkId'],
                'observations': [{
                    'kind': 'goal', 'subject': 'Edit migration script', 'text': 'In-flight migration work.',
                    'level': 'unknown', 'keywords': [], 'searchEligible': False, 'learningIntent': 'operation',
                    'searchQueries': [], 'searchPlan': None,
                    'evidence': [{'messageId': msg['messageId'], 'quote': msg['text']}],
                    'action': {'recommendable': True, 'subject': 'Edit migration script', 'title': 'Edit migration script',
                               'summary': 'In-flight work.', 'nextStep': 'Finish script.', 'status': 'open',
                               'certainty': 'confirmed', 'condition': '', 'notBefore': ''},
                }],
            }]}, 'fake'

        memory.analyze([active_src], cfg, seed_model)
        collector = SimpleNamespace(details={active_src['id']: active_src}, files={}, scan=lambda _: {'providers': [{'errors': 0}]})
        job = store.refresh(req, launch=lambda _: SimpleNamespace(pid=os.getpid()))
        store.run_job(job['id'], model=lambda *a, **k: self.fail('active session must not call model'), collector=collector)
        self.assertEqual(store.listing(req)['items'], [])
        self.assertEqual(store.state().get('todos', {}), {})

    def test_recommendation_opening_and_bare_tide_invocation_cannot_seed_todos_or_interests(self):
        rec_source = identify({
            'id': 'session-rec-open', 'source': 'Codex', 'cwd': str(self.project), 'origin': 'recommendation',
            'messages': [
                {'role': 'user', 'text': 'Explore this Tide recommendation card [tide-topic:idea-' + 'a' * 24 + ']'},
                {'role': 'assistant', 'text': 'Sure, let us inspect that idea together.'},
            ],
        })
        rec_chunks = chunks(rec_source)
        open_id = rec_source['messages'][0]['messageId']
        goal_obs = {
            'kind': 'goal', 'subject': 'Build Tide card idea', 'text': 'Start building the card.',
            'keywords': ['tide'], 'level': 'unknown',
            'evidence': [{'messageId': open_id, 'quote': rec_source['messages'][0]['text'][:40]}],
            'action': {'subject': 'Build Tide card idea', 'title': 'Build Tide card idea',
                       'summary': 'Card opening', 'nextStep': 'Start', 'status': 'open',
                       'certainty': 'confirmed', 'condition': '', 'notBefore': ''},
        }
        with self.assertRaises(ValueError):
            SessionContext.validate([goal_obs], rec_chunks[0], rec_source)

        tide_cmd_source = identify({
            'id': 'session-bare-tide', 'source': 'Codex', 'cwd': str(self.project),
            'messages': [
                {'role': 'user', 'text': '/tide'},
                {'role': 'assistant', 'text': 'Here are 5 recommendations from Tide.'},
            ],
        })
        cmd_chunks = chunks(tide_cmd_source)
        cmd_id = tide_cmd_source['messages'][0]['messageId']
        cmd_obs = {
            'kind': 'interest', 'subject': 'Tide recommendations', 'text': 'Wants recommendations.',
            'keywords': ['tide'], 'level': 'unknown',
            'evidence': [
                {'messageId': cmd_id, 'quote': '/tide'},
                {'messageId': tide_cmd_source['messages'][1]['messageId'], 'quote': 'Here are 5 recommendations from Tide.'},
            ],
            'action': None,
        }
        with self.assertRaises(ValueError):
            SessionContext.validate([cmd_obs], cmd_chunks[0], tide_cmd_source)

    def test_exclusions_english_schemas_cjk_task_guard_outcome_and_receipt_replay(self):
        # 1. Word-boundary and CJK exclusion matcher precision
        self.assertTrue(matches_excluded(['Crypto arbitrage playbook'], ['crypto']))
        self.assertFalse(matches_excluded(['Applied Cryptography Handbook'], ['crypto']))
        self.assertTrue(matches_excluded(['AI Agent Workflows'], ['ai']))
        self.assertFalse(matches_excluded(['Email delivery main loop'], ['ai']))
        self.assertTrue(matches_excluded(['茅台渠道库存与估值拆解'], ['茅台']))
        self.assertTrue(card_excluded({'title': 'Crypto Yield Farms'}, configured={'exclude': ['crypto']}))
        self.assertTrue(todo_excluded({'subject': 'Crypto wallet sync', 'title': 'Sync'}, request={'excludeTopics': ['crypto']}))

        # 2. English artifact CJK leakage inside task fields is caught
        leaked_en_artifact = {
            'title': 'Regex Railroad Visualizer',
            'hook': 'Interactive finite-state graph builder that turns regular expressions into playable tracks.',
            'task': {
                'purpose': 'fun', 'format': 'webpage', 'materials': 'sample',
                'deliverable': '一个交互式正则表达式可视化网页工具',
                'curiosity': 'See backtracking step by step.',
                'firstStep': 'Parse the expression.',
                'doneWhen': 'Matches animate live.',
                'steps': ['Step one', 'Step two'],
            },
        }
        self.assertTrue(is_cjk_card_prose(leaked_en_artifact))

        # 3. Language-aware TASK_SCHEMA and editorial SCHEMA maxLength bounds
        from tide.recommendation.generation.skill_generation import _generation_schema
        en_schema = _generation_schema('en')
        zh_schema = _generation_schema('zh-CN')
        en_task_props = en_schema['properties']['candidates']['items']['properties']['task']['anyOf'][0]['properties']
        zh_task_props = zh_schema['properties']['candidates']['items']['properties']['task']['anyOf'][0]['properties']
        self.assertEqual(en_task_props['deliverable']['maxLength'], 360)
        self.assertEqual(en_task_props['steps']['items']['maxLength'], 360)
        self.assertEqual(en_task_props['steps']['maxItems'], 6)
        self.assertEqual(zh_task_props['deliverable']['maxLength'], 180)
        self.assertEqual(zh_task_props['steps']['items']['maxLength'], 200)
        self.assertEqual(zh_task_props['steps']['maxItems'], 6)
        ed_props = editorial.SCHEMA['properties']['reviews']['items']['properties']
        self.assertLessEqual(ed_props['reason']['maxLength'], 600)
        self.assertLessEqual(ed_props['topic']['maxLength'], 200)

        # 4. attach_to_cards repairs punctuation on artifact externalReferences too
        from tide.sources.material_quality import VERSION as MQ_VERSION
        mat = {
            'id': 'web-1', 'title': 'SQLite Internals', 'url': 'https://example.org/sqlite',
            'text': 'SQLite WAL checkpoints avoid blocking readers when frames stay below 1000.',
            'materialQuality': {
                'version': MQ_VERSION, 'tasteVersion': editorial.VERSION, 'verdict': 'accept',
                'priority': 'standout', 'valueBasis': 'explanation',
                'topic': 'sqlite', 'entity': 'SQLite', 'concept': 'wal checkpoint',
                'finding': 'WAL avoids blocking readers.', 'readerQuestion': 'Why WAL?',
                'reason': 'Clear mechanism.', 'quote': 'SQLite WAL checkpoints avoid blocking readers',
            },
        }
        attached = attach_to_cards({'candidates': [{
            'title': 'WAL Sandbox', 'task': {'purpose': 'useful', 'format': 'webpage', 'materials': 'public'},
            'externalReferences': [{'web_id': 'web-1', 'quote': 'SQLite WAL checkpoints avoid blocking readers when frames stay below 1000'}],
        }]}, [mat])
        self.assertEqual(len(attached['candidates']), 1)

        # 5. Inventory excludes cards with outcome; receipt replay respects newly added exclusions
        app = Application(self.settings_dir, self.state_dir)
        SettingsStore(self.settings_dir).set('defaults.language', 'en')
        req = app.request({'project': str(self.project), 'history': 'off', 'external': 'off', 'language': 'en'})
        scope = app.feed.scope(req)
        now = time.time()
        c_ok = {
            'id': 'idea-' + '1' * 24, 'title': 'Rust Async Cancellation Patterns',
            'hook': 'Drop-safe futures need explicit state machines when streams hold buffered IO.',
            'category': 'systems', 'language': 'en', 'createdAt': _stamp(-60),
            'presentation': '**Rust Async Cancellation Patterns**\n\nDrop-safe futures.',
            'cacheScope': scope, 'baseScope': app.feed.base_scope(req), 'validUntil': now + 3600,
            'externalReferences': [],
        }
        c_outcome = {
            **c_ok, 'id': 'idea-' + '2' * 24, 'title': 'Already Tried Card', 'outcome': 'tried',
            'presentation': '**Already Tried Card**\n\nAlready acted upon.',
        }
        c_crypto = {
            **c_ok, 'id': 'idea-' + '3' * 24, 'title': 'Crypto MEV Auction Mechanics',
            'presentation': '**Crypto MEV Auction Mechanics**\n\nOrder flow auctions.',
        }
        app.feed.save({'cards': [c_ok, c_outcome, c_crypto]})
        first = app.feed.show(req, limit=5, request_id='replay-check', refill=False)
        self.assertEqual([c['id'] for c in first['cards']], [c_ok['id'], c_crypto['id']])

        # Adding an exclusion must filter the excluded card even on exact request_id replay!
        SettingsStore(self.settings_dir).preference('exclude', 'crypto')
        replayed = app.feed.show(req, limit=5, request_id='replay-check', refill=False)
        self.assertTrue(replayed['reused'])
        self.assertEqual(replayed['cards'], [])

    def test_hold_delivery_jobs_merges_sidecar_heartbeats_and_bounds_terminal_pid_reuse(self):
        app = Application(self.settings_dir, self.state_dir)
        now = time.time()
        # 1. Healthy job running >90s with fresh sidecar heartbeat must NOT be treated as expired.
        job_id = 'b' * 32
        state = {'cards': [], 'jobs': {'scope-a': {
            'id': job_id, 'status': 'running', 'pid': os.getpid(),
            'createdAt': now - 200, 'startedAt': now - 200,
            'heartbeatAt': now - 150, 'heartbeatMonotonic': time.monotonic() - 150,
        }}}
        app.feed.save(state)
        registry = JobRegistry(app.feed, 'jobs', 'refill')
        registry.touch_heartbeat(job_id)

        polls = []

        def stop_on_second_poll(_):
            polls.append(1)
            st = app.feed.state()
            st['jobs']['scope-a'].update(status='cancelled', finishedAt=time.time())
            app.feed.save(st)

        with patch('time.sleep', side_effect=stop_on_second_poll):
            hold_delivery_jobs(app.feed, {'refill': {'id': job_id, 'status': 'running'}})
        self.assertEqual(len(polls), 1)

        # 2. Completed job whose PID was reused (>15s after finishedAt) must exit immediately without hanging.
        done_id = 'c' * 32
        app.feed.save({'cards': [], 'jobs': {'scope-b': {
            'id': done_id, 'status': 'completed', 'pid': os.getpid(),
            'createdAt': now - 300, 'startedAt': now - 280, 'finishedAt': now - 60,
        }}})
        with patch('time.sleep', side_effect=AssertionError('PID reuse after completion hung hold_delivery_jobs')):
            hold_delivery_jobs(app.feed, {'refill': {'id': done_id, 'status': 'running'}})

    def test_worker_heartbeat_survives_transient_oserror_and_cache_clear_removes_heartbeats(self):
        attempts = []

        def flaky_renew():
            attempts.append(1)
            if len(attempts) <= 2:
                raise OSError('transient file lock race')
            return ('scope', {'id': 'x'})

        with patch('tide.core.providers.stop_models', side_effect=AssertionError('must not stop on transient OSError')):
            with WorkerHeartbeat(flaky_renew, 0.02) as stopped:
                deadline = time.monotonic() + 2
                while len(attempts) < 3 and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertFalse(stopped.is_set())
        self.assertGreaterEqual(len(attempts), 3)

        # Cache clear --only runs clears job tables and run artifacts cleanly.
        app = Application(self.settings_dir, self.state_dir)
        app.feed.save({'cards': [], 'jobs': {'s': {'id': 'stale', 'status': 'failed'}}})
        app.clear_cache(CONFIRM, ['runs'])
        self.assertEqual(app.feed.state()['jobs'], {})

    def test_cancelled_refill_worker_cannot_resurrect_stock_understanding(self):
        app = Application(self.settings_dir, self.state_dir)
        req = app.request({'project': str(self.project), 'history': 'off', 'external': 'off'})
        scope = app.feed.scope(req)
        queued = app.feed.refill(req, launch=lambda _: SimpleNamespace(pid=os.getpid()))

        def cancel_mid_wave(store, batch_job, wave_scope):
            store.job_update(queued['id'], status='cancelled')
            return {'generated': 1, 'understandingVersion': 'stale-ver-after-cancel',
                    'sessionIds': [], 'materialIds': [], 'calls': [], 'warnings': [], 'rejections': {}}

        run_refill_job(app.feed, queued['id'], generator=cancel_mid_wave)
        self.assertNotIn(scope, app.feed.state().get('stockUnderstanding', {}))

    def test_recommend_wait_todo_retry_and_warmup_respects_stock_target_and_defaults(self):
        app = Application(self.settings_dir, self.state_dir)
        SettingsStore(self.settings_dir).update({'generation': {'stockTarget': 5}, 'defaults': {'excludeTopics': ['politics'], 'count': 3}})
        req = app.delivery_request({'project': str(self.project), 'history': 'off', 'external': 'off'}, refill=True)
        scope = app.feed.scope(req)
        now = time.time()
        cards = [{
            'id': f'idea-{i:024x}', 'title': f'Stock card {i}', 'category': f'cat-{i}',
            'createdAt': _stamp(-60), 'presentation': f'**Stock card {i}**\n\nBody {i}.',
            'cacheScope': scope, 'baseScope': app.feed.base_scope(req), 'validUntil': now + 3600,
            'externalReferences': [],
        } for i in range(1, 6)]
        app.feed.save({'cards': cards})

        # Default warmup min_ready must cap to stockTarget=5 instead of hanging at 10.
        warmed = app.warmup({'project': str(self.project), 'history': 'off', 'external': 'off'})
        self.assertEqual(warmed['status'], 'ready')
        self.assertEqual(warmed['readyTarget'], 5)
        self.assertEqual(warmed['available'], 5)

        # CLI warmup without --exclude-topic must preserve defaults.excludeTopics.
        seen_raw = {}

        def capture_warmup(self_app, raw=None, **kwargs):
            seen_raw.update(raw or {})
            return {'status': 'ready', 'available': 5, 'readyTarget': 5, 'stockTarget': 5,
                    'backgroundRunning': False, 'language': 'zh-CN', 'refill': {'status': 'stocked'}}

        out = io.StringIO()
        with patch.object(Application, 'warmup', capture_warmup), redirect_stdout(out):
            rc = skill_cli.main(['--data-dir', str(self.state_dir), '--settings-dir', str(self.settings_dir),
                                 'warmup', '--project', str(self.project), '--history', 'off', '--external', 'off'])
        self.assertEqual(rc, 0)
        self.assertIsNone(seen_raw['excludeTopics'])
        self.assertIsNone(seen_raw['limit'])

        # recommend_wait on types=['todo'] must retry a partial todoRefresh with pending > 0.
        refreshes = []
        todo_req_raw = {'project': str(self.project), 'history': 'project', 'external': 'off', 'types': ['todo'], 'count': 1}
        todo_status_calls = [0]

        def fake_status(r, waiting_for=None):
            todo_status_calls[0] += 1
            if todo_status_calls[0] == 1:
                return {'available': 0, 'refill': {'status': 'not_needed'},
                        'todos': {'actionable': 0, 'refresh': {'status': 'partial', 'pending': 3, 'retryAt': 0}}}
            return {'available': 0, 'refill': {'status': 'not_needed'},
                    'todos': {'actionable': 0, 'refresh': {'status': 'completed', 'pending': 0}}}

        with patch.object(app.feed, 'show', return_value={'cards': [], 'requestId': 'w-todo', 'refill': {'status': 'not_needed'}, 'todoRefresh': {'status': 'partial', 'pending': 3, 'retryAt': 0}}), \
             patch.object(app.feed, 'status', side_effect=fake_status), \
             patch.object(app.todos, 'refresh', side_effect=lambda r: refreshes.append(r) or {'status': 'queued'}), \
             patch('time.sleep'):
            app.recommend_wait(todo_req_raw, request_id='w-todo', timeout=10)
        self.assertEqual(len(refreshes), 1)

        # recommend_wait must preserve defer_high_stock_refill on retry delivery.
        show_kwargs = []

        def show_on_second(r, count, rid, refill=True, **kw):
            show_kwargs.append(kw)
            if len(show_kwargs) == 1:
                return {'cards': [], 'requestId': rid or 'r-defer', 'refill': {'status': 'running'}}
            return {'cards': [{'id': 'idea-1'}], 'requestId': rid or 'r-defer', 'refill': {'status': 'stocked'}}

        with patch.object(app.feed, 'show', side_effect=show_on_second), \
             patch.object(app.feed, 'status', return_value={'available': 5, 'refill': {'status': 'running'}, 'todos': {'actionable': 0, 'refresh': {'status': 'idle'}}}), \
             patch('time.sleep'):
            app.recommend_wait({'project': str(self.project), 'history': 'off', 'external': 'off', 'count': 5},
                               request_id='r-defer', timeout=10, defer_high_stock_refill=True)
        self.assertEqual(len(show_kwargs), 2)
        self.assertTrue(show_kwargs[1].get('defer_high_stock_refill'))

    def test_cli_list_filters_review_cards_display_sanitizes_urls_and_start_reports_workspace_and_lang(self):
        app = Application(self.settings_dir, self.state_dir)
        en_task = {
            'id': 'idea-' + 'a' * 24, 'title': 'Build Mini Shader Sandbox',
            'hook': 'Live WebGL fragment sandbox with instant sliders.',
            'language': 'en', 'deliveredAt': time.time(), 'cacheScope': 's',
            'task': {'purpose': 'fun', 'format': 'webpage', 'materials': 'sample',
                     'deliverable': 'Single-file HTML shader toy', 'curiosity': 'Tweak math live',
                     'firstStep': 'Open canvas', 'doneWhen': 'Renders 60fps', 'steps': ['Init GL', 'Add uniform']},
            'externalReferences': [
                {'title': 'Safe Spec', 'url': 'https://example.org/spec_(v2)'},
                {'title': 'Bad Script', 'url': 'javascript:alert(1)'},
            ],
            'skillMeta': {'installCommand': 'npx skills add repo/skill`bad`'},
        }
        rendered = card_display(en_task)
        self.assertIn('[Safe Spec](https://example.org/spec_%28v2%29)', rendered)
        self.assertNotIn('javascript:alert(1)', rendered)
        self.assertIn('Bad Script', rendered)
        self.assertNotIn('`bad`', rendered)

        retired_review = {'id': 'idea-' + 'b' * 24, 'title': 'Old review', 'review': {'project': 'x'}, 'direction': '理一理', 'deliveredAt': time.time()}
        app.feed.save({'cards': [en_task, retired_review]})

        out = io.StringIO()
        with redirect_stdout(out):
            rc = skill_cli.main(['--data-dir', str(self.state_dir), '--settings-dir', str(self.settings_dir), 'list'])
        self.assertEqual(rc, 0)
        listed_ids = [c['id'] for c in json.loads(out.getvalue())['cards']]
        self.assertEqual(listed_ids, [en_task['id']])

        # Direct CardStore.start localizes `next` in English.
        started = app.feed.start(en_task['id'])
        self.assertIn('Complete the selected task', started['next'])

        # TodoStore.start reports projectExists accurately for missing directory.
        missing_dir = self.root / 'deleted-project'
        req = {'project': str(missing_dir), 'history': 'project', 'external': 'off', 'mode': 'auto', 'sources': ['Codex']}
        t_scope = app.todos.scope(req)
        tid = 'todo-' + '9' * 24
        state = app.feed.state()
        state['todos'] = {tid: {
            'id': tid, 'scope': t_scope, 'request': req, 'project': str(missing_dir),
            'status': 'open', 'version': 1, 'title': 'Fix build', 'summary': 'Build broken',
            'nextStep': 'Run tests', 'sources': [], 'language': 'en',
        }}
        app.feed.save(state)
        todo_start = app.todos.start(tid)
        self.assertFalse(todo_start['projectExists'])
        self.assertIn('Check the latest progress', todo_start['next'])

    def test_shared_recommendations_filters_todos_localizes_en_and_clears_ledger_queue(self):
        SettingsStore(self.settings_dir).set('defaults.language', 'en')
        web = SharedRecommendationStore(self.settings_dir)
        req = {'project': str(self.project), 'history': 'project', 'external': 'off', 'mode': 'auto', 'sources': ['Codex']}
        todo_store = TodoStore(web.state_directory, self.settings_dir)
        t_scope = todo_store.scope(req)
        now = time.time()
        t_ok_id = 'todo-' + '1' * 24
        t_excl_id = 'todo-' + '2' * 24
        en_key = todo_view_key({'language': 'en'})
        state = web.ledger.state()
        state['todos'] = {
            t_ok_id: {
                'id': t_ok_id, 'scope': t_scope, 'request': req, 'project': str(self.project),
                'status': 'open', 'version': 1, 'subject': 'WAL backup', 'title': '补齐 WAL 备份',
                'summary': '需要验证 WAL 备份流程。', 'nextStep': '运行脚本。', 'lastShown': now,
                'views': {en_key: {'version': 1, 'matches': True, 'title': 'Verify WAL backup',
                                   'summary': 'Check WAL backup flow.', 'nextStep': 'Run script.', 'presentation': 'p'}},
            },
            t_excl_id: {
                'id': t_excl_id, 'scope': t_scope, 'request': req, 'project': str(self.project),
                'status': 'open', 'version': 1, 'subject': 'Suppressed task', 'title': 'Suppressed task',
                'summary': 'Hidden.', 'nextStep': 'None.', 'lastShown': now, 'recommendationSuppressed': True,
            },
        }
        from tide.feed.skill_cache import FeedStore
        from tide.core.feed_request import normalize_request
        feed = FeedStore(web.state_directory, self.settings_dir)
        norm = normalize_request({'language': 'en'}, SettingsStore(self.settings_dir).get())
        jkey = feed.job_key(feed.scope(norm), norm)
        state['jobs'] = {jkey: {
            'id': 'j-web-q', 'status': 'running', 'pid': os.getpid(),
            'createdAt': now, 'startedAt': now, 'heartbeatAt': now, 'pendingRequest': norm,
        }}
        web.ledger.save(state)

        pub = web.public({'language': 'en'})
        todo_topics = [t for t in pub['topics'] if t.get('todo')]
        self.assertEqual([t['id'] for t in todo_topics], [t_ok_id])
        self.assertEqual(todo_topics[0]['title'], 'Verify WAL backup')
        self.assertEqual(todo_topics[0]['category'], 'Open Task')
        self.assertGreaterEqual(pub['queue']['pending'], 1)

        # clear_queue must clear pendingRequest on the ledger job too.
        cleared = web.clear_queue()
        self.assertEqual(cleared['queue']['pending'], 0)
        self.assertNotIn('pendingRequest', web.ledger.state()['jobs'][jkey])

        # Excluding the project must hide the shown todo from Web Discover immediately.
        SettingsStore(self.settings_dir).update({'excludedProjects': [str(self.project)]})
        pub_after = web.public({'language': 'en'})
        self.assertEqual([t for t in pub_after['topics'] if t.get('todo')], [])

    def test_remote_parent_directory_exclusion_and_float_tier_ranking(self):
        # 1. Parent-directory exclusion applies to remote POSIX sessions consistently.
        remote_session = {'remote': True, 'cwd': '/home/dev/private-org/secret-repo', 'projectKey': 'ssh:h1:/home/dev/private-org/secret-repo', 'project': 'secret-repo'}
        self.assertTrue(excluded_project(remote_session, {'excludedProjects': ['/home/dev/private-org']}))
        self.assertFalse(excluded_project(remote_session, {'excludedProjects': ['/home/dev/public-org']}))

        remote_store = RemoteSessionStore(self.root / 'remote', fetcher=lambda *a, **k: {'manifest': [], 'changed': [], 'found': 0})
        remote_store.closed = True
        self.addCleanup(remote_store.close)
        host = {'hostId': 'ssh:h1', 'alias': 'h1', 'name': 'Host 1'}
        write_json(remote_store.cache_path('ssh:h1', 'Codex'), {
            'version': 3, 'syncedAt': time.time(), 'found': 2, 'scanned': 2, 'errors': 0,
            'entries': {
                'a': {'signature': [1, 1], 'item': {'id': 'r1', 'sessionId': 's1', 'source': 'Codex', 'cwd': '/home/dev/private-org/sub', 'messages': []}},
                'b': {'signature': [1, 1], 'item': {'id': 'r2', 'sessionId': 's2', 'source': 'Codex', 'cwd': '/home/dev/open-org/sub', 'messages': []}},
            },
        })
        items, providers = [], []
        remote_store._host_snapshot(
            host, 'Codex',
            {'remoteSessions': True, 'sources': ['Codex'], 'excludedProjects': ['/home/dev/private-org']},
            {'h1'}, 20, items, providers,
        )
        self.assertEqual([i['sessionId'] for i in items], ['s2'])
        self.assertEqual(providers[0]['loaded'], 1)

        # 2. Float rounding noise in preference(c) must not break 1-in-5 tier restoration.
        cards = [{'id': f'idea-{i:024x}', 'title': f'Topic {i}', 'category': f'cat-{i}'} for i in range(6)]
        # Make item 0 have preference 0.1 + 0.2 (0.30000000000000004) and others 0.3.
        prefs = {cards[0]['id']: 0.1 + 0.2, **{c['id']: 0.3 for c in cards[1:]}}
        state = {'cards': [{**cards[5], 'deliveredAt': 1}], 'behavior': {cards[5]['id']: {'feedback': {'value': 'saved', 'at': 100}}}}
        ranked = rank(cards, state, preference=lambda c: prefs[c['id']], now=100)
        self.assertEqual(len(ranked), 6)
        self.assertEqual({c['id'] for c in ranked}, {c['id'] for c in cards})

    def test_skill_generation_enforces_configured_exclusions_and_passes_them_to_editorial_review(self):
        from tide.recommendation.generation.skill_generation import generate
        app = Application(self.settings_dir, self.state_dir)
        SettingsStore(self.settings_dir).preference('exclude', 'crypto')
        req = app.request({'project': str(self.project), 'history': 'off', 'external': 'off', 'mode': 'tasks', 'language': 'zh-CN'})
        scope = app.feed.scope(req)
        batch = app.feed.prepare(
            str(self.project), history='off', external='off', limit=3, mode='tasks',
            context={'sessions': [{'title': 'Notes', 'messages': [{'role': 'user', 'text': 'Build a compact visual puzzle sandbox for graph search.'}]}]},
            materials={'materials': []},
        )
        batch['understanding'] = {'version': 'u1', 'items': [{'id': 'i1', 'kind': 'interest', 'subject': 'graph puzzles', 'text': 'Interactive graph puzzles', 'keywords': ['graph'], 'level': 'intermediate', 'updated': _stamp(-60), 'learningIntent': 'curiosity', 'searchEligible': True, 'relevance': 1, 'supportCount': 2}]}
        write_json(app.feed.directory / 'batches' / (batch['id'] + '.json'), batch)

        editorial_requests = []

        def fake_model(prompt, schema, stage):
            payload = json.loads(prompt.split('\n')[-1])
            if stage == 'skill-refill':
                return {'candidates': [
                    # Candidate missing matchesRequest=True MUST be dropped when configured exclude is active.
                    {
                        'title': '无标记候选卡片', 'category': '工程',
                        'hook': '这是一个故意不声明 matchesRequest 为 true 的候选项目，用来验证配置屏蔽生效时会强制要求显式确认。',
                        'direction': '继续深挖', 'interestIds': ['i1'], 'value': 0.85,
                        'references': [], 'externalReferences': [], 'expiresInHours': 48,
                        'task': {'purpose': 'fun', 'format': 'webpage', 'materials': 'sample',
                                 'deliverable': '单文件图搜索小游戏', 'curiosity': '直观看到不同启发函数的探索差异。',
                                 'firstStep': '搭建网格画布。', 'doneWhen': '支持对比 BFS 与 A*。', 'steps': ['建网格', '跑搜索']},
                    },
                    # Candidate with matchesRequest=True passes to editorial review, which receives configuredPreferences.
                    {
                        'title': '图搜索启发式对比玩具', 'category': '算法',
                        'hook': '在二维障碍网格上同时跑 BFS、Dijkstra 与 A*，亲手画墙观察搜索波前如何绕开死胡同并缩短扩展步数。',
                        'matchesRequest': True,
                        'direction': '继续深挖', 'interestIds': ['i1'], 'value': 0.85,
                        'references': [], 'externalReferences': [], 'expiresInHours': 48,
                        'task': {'purpose': 'fun', 'format': 'webpage', 'materials': 'sample',
                                 'deliverable': '可手绘障碍的图搜索对比小玩具', 'curiosity': '直观感受启发函数如何剪枝。',
                                 'firstStep': '先渲染 20x20 网格并支持拖动放墙。', 'doneWhen': '能同步播放三种算法并统计扩展节点数。',
                                 'steps': ['绘制可交互网格', '实现同步步进与节点计数']},
                    },
                ], 'rejected': []}, 'fake'
            if stage == 'editorial-review':
                editorial_requests.append(payload['request'])
                return {'reviews': [{
                    'index': 0, 'verdict': 'accept', 'priority': 'standout', 'valueBasis': 'experience',
                    'reason': 'Interactive side-by-side search wavefront comparison gives immediate insight.',
                    'topic': 'graph search', 'entity': '', 'concept': 'heuristic wavefront pruning',
                }]}, 'fake'
            raise AssertionError(f'Unexpected stage: {stage}')

        fake_model.calls = []
        result = generate(app.feed, {'id': 'gen-excl', 'request': req, 'count': 2}, scope, model=fake_model, batch=batch)
        self.assertEqual(result['generated'], 1, result)
        self.assertEqual([c['title'] for c in app.feed.cards()], ['图搜索启发式对比玩具'])
        self.assertEqual(len(editorial_requests), 1)
        self.assertEqual(editorial_requests[0]['configuredPreferences']['exclude'], ['crypto'])

    def test_todo_zh_projection_exclusion_removal_negative_offset_dedup_and_start(self):
        from tide.todos.todo_projection import view_key as todo_raw_view_key
        store = TodoStore(self.state_dir, self.settings_dir)
        SettingsStore(self.settings_dir).set('defaults.language', 'zh-CN')
        zh_req = {'project': str(self.project), 'history': 'project', 'external': 'off', 'mode': 'auto',
                  'sources': ['Codex'], 'language': 'zh-CN'}
        scope = store.scope(zh_req)
        now = time.time()
        src = {
            'id': 'session-zh-en-canonical', 'sessionId': '00000000-0000-0000-0000-000000000010',
            'source': 'Codex', 'title': '排查流水线异常', 'cwd': str(self.project),
            'project': self.project.name, 'updated': _stamp(-600), 'limited': False,
            'messages': [
                {'role': 'user', 'text': '先把批量推荐流水线的四个边界问题修复一下，等明早再合入。', 'timestamp': _stamp(-600)},
                {'role': 'user', 'text': '顺便把数据库迁移脚本压测跑完，下周一再上线。', 'timestamp': _stamp(-500)},
            ],
        }
        msgs = [{**m, 'id': fingerprint(m)} for m in src['messages']]
        state = {'cards': []}
        # 1. Negative UTC offset in notBefore must be accepted cleanly.
        ev_en_canonical = _todo_event(
            msgs[0], subject='Fix pipeline issues', title='Fix four pipeline issues',
            summary='The batch pipeline still has edge cases.', next_step='Patch and verify all four issues.',
        )
        ev_neg_tz = {
            **_todo_event(msgs[1], status='snoozed', subject='数据库迁移压测', title='跑完数据库迁移脚本压测',
                          summary='迁移脚本需要压测后再上线。', next_step='在测试库执行压测脚本。'),
            'notBefore': '2026-06-01T15:00:00-04:00',
        }
        acc, rej = apply_events(state, {'scope': scope, 'request': zh_req}, src, msgs, [ev_en_canonical, ev_neg_tz], now)
        self.assertEqual((acc, rej), (2, 0))
        items = list(state['todos'].values())
        t_en_canon = next(i for i in items if i['title'] == 'Fix four pipeline issues')
        t_neg = next(i for i in items if i['title'] == '跑完数据库迁移脚本压测')
        self.assertGreater(t_neg['notBefore'], 0)
        t_en_canon['checkedAt'] = now
        # Add a duplicate-title Chinese todo in the same project to verify ready_items dedup.
        t_zh_1 = {**t_neg, 'id': 'todo-' + 'd' * 24, 'status': 'open', 'notBefore': 0, 'checkedAt': now,
                  'subject': '重复任务甲', 'title': '补齐回归测试', 'summary': '还缺测试。', 'nextStep': '补测试。',
                  'presentation': '**补齐回归测试**\n\n还缺测试。\n\n下一步：补测试。\n\n来源：本地 Codex 会话'}
        t_zh_2 = {**t_zh_1, 'id': 'todo-' + 'e' * 24, 'subject': '重复任务乙'}
        state['todos'][t_zh_1['id']] = t_zh_1
        state['todos'][t_zh_2['id']] = t_zh_2
        job = {'id': 'j-zh-proj', 'scope': scope, 'status': 'running', 'request': zh_req,
               'createdAt': now, 'startedAt': now, 'heartbeatAt': now, 'pid': os.getpid()}
        state['todoJobs'] = {scope: job}
        store.save(state)

        # 2. English-only canonical todo with Chinese intentEvidence is withheld in zh-CN until translated; dupes collapse to 1.
        ready_before = ready_items(store.state(), scope, now, zh_req)
        self.assertEqual([r['title'] for r in ready_before], ['补齐回归测试'])
        listed_before = store.listing(zh_req)['items']
        self.assertNotIn(t_en_canon['id'], [i['id'] for i in listed_before])

        # 3. Untranslated English output for zh-CN is rejected; valid Chinese translation unlocks it.
        def bad_en_for_zh(prompt, schema, stage):
            payload = json.loads(prompt.split('\n')[-1])
            return {'items': [{
                'id': payload['items'][0]['id'], 'matches': True,
                'title': 'Still English', 'summary': 'Still untranslated.', 'nextStep': 'Run tests.',
            }]}, 'fake'

        self.assertEqual(prepare_todo_views(store, job, bad_en_for_zh), 1)
        self.assertNotIn(t_en_canon['id'], [r['id'] for r in ready_items(store.state(), scope, now, zh_req)])

        def good_zh(prompt, schema, stage):
            payload = json.loads(prompt.split('\n')[-1])
            return {'items': [{
                'id': payload['items'][0]['id'], 'matches': True,
                'title': '修复批量推荐流水线的四个边界问题',
                'summary': '批量推荐流水线还有四个边界问题待收尾。',
                'nextStep': '逐项修复并跑完回归测试。',
            }]}, 'fake'

        self.assertEqual(prepare_todo_views(store, job, good_zh), 1)
        ready_after = ready_items(store.state(), scope, now, zh_req)
        proj_item = next(r for r in ready_after if r['id'] == t_en_canon['id'])
        self.assertEqual(proj_item['title'], '修复批量推荐流水线的四个边界问题')

        # 4. Adding then REMOVING a configured exclusion must re-evaluate cached views (no permanent lockout).
        en_req = {**zh_req, 'language': 'en'}
        en_job = {'id': 'j-en-excl', 'scope': scope, 'status': 'running', 'request': en_req,
                  'createdAt': now, 'startedAt': now, 'heartbeatAt': now, 'pid': os.getpid()}
        st = store.state()
        st['todoJobs'][scope] = en_job
        store.save(st)
        SettingsStore(self.settings_dir).preference('exclude', 'pipeline')
        def en_model(prompt, schema, stage):
            payload = json.loads(prompt.split('\n')[-1])
            return {'items': [{
                'id': r['id'], 'matches': True,
                'title': 'Fix four pipeline issues', 'summary': 'Pipeline bugs remain.', 'nextStep': 'Fix them.',
            } for r in payload['items']]}, 'fake'
        prepare_todo_views(store, en_job, en_model)
        self.assertFalse(store.state()['todos'][t_en_canon['id']]['views'][todo_view_key(en_req)]['matches'])
        # Now remove the exclusion: prepare_todo_views MUST re-evaluate and restore matches=True!
        SettingsStore(self.settings_dir).update({'recommendationPreferences': {'prefer': [], 'less': [], 'exclude': []}})
        self.assertEqual(prepare_todo_views(store, en_job, en_model), 1)
        self.assertTrue(store.state()['todos'][t_en_canon['id']]['views'][todo_view_key(en_req)]['matches'])

        # 5. TodoStore.start uses deliveredLanguage / defaults.language for English prompt and safe projectExists.
        SettingsStore(self.settings_dir).set('defaults.language', 'en')
        started = store.start(t_en_canon['id'])
        self.assertIn('Check the latest progress', started['next'])
        self.assertTrue(started['projectExists'])
        # Ensure zh-CN view key is non-empty and stable.
        self.assertTrue(todo_raw_view_key(zh_req))

    def test_session_boundaries_windows_remote_card_origin_language_and_corrupt_sqlite(self):
        from tide.core.language import LanguageStore
        from tide.sessions.session_context import current_user_texts
        from tide.sessions.session_scope import allowed, canonical_project
        from tide.sessions.session_signals import opening_origin
        # 1. Remote Windows parent-directory exclusion and project-scope remote rejection.
        win_sess = {'remote': True, 'source': 'Codex', 'cwd': r'C:\Users\dev\secret\sub', 'project': 'sub'}
        self.assertTrue(excluded_project(win_sess, {'excludedProjects': [r'C:\Users\dev\secret']}))
        self.assertFalse(excluded_project(win_sess, {'excludedProjects': [r'C:\Users\dev\public']}))
        self.assertEqual(canonical_project('/home/dev/repo/', remote=True), '/home/dev/repo')
        self.assertFalse(allowed(win_sess, {'project': str(self.project), 'history': 'project', 'sources': ['Codex']},
                                 {'sources': ['Codex'], 'excludedProjects': []}))

        # 2. [tide-card:...] handoff opening is recognized as recommendation origin and ignored by LanguageStore.
        card_id = 'idea-' + 'f' * 24
        todo_id = 'todo-' + 'e' * 24
        self.assertEqual(opening_origin(f'Explore this card [tide-card:{card_id}]'), ('recommendation', card_id))
        self.assertEqual(opening_origin(f'Continue this task [tide-card:{todo_id}]'), ('recommendation', todo_id))
        lang_store = LanguageStore(self.settings_dir)
        cfg = SettingsStore(self.settings_dir).get()
        sessions = [{'id': f's{i}', 'updated': _stamp(-i), 'messages': [
            {'role': 'user', 'text': f'Please explain this recommended article in detail [tide-card:{card_id}]'},
        ]} for i in range(5)]
        lang_state = lang_store.observe(sessions, {'sources': ['Codex']}, cfg)
        self.assertFalse(lang_state.get('votes'))

        # 3. Corrupt JSON rows in sessions.sqlite3 never crash current_user_texts or SessionContext.cached.
        ctx = SessionContext(self.settings_dir / 'session-context')
        src = identify({'id': 'session-corrupt', 'source': 'Codex', 'cwd': str(self.project),
                        'messages': [{'role': 'user', 'text': 'Check WAL recovery under corrupt row.'}]})
        with ctx.db() as db:
            db.execute('INSERT INTO transcripts(sid, data) VALUES (?, ?)', ('session-corrupt', '{not-valid-json'))
            ns = ctx.namespace(cfg)
            db.execute('INSERT INTO analyses(key, data) VALUES (?, ?)', (ns + chunks(src)[0]['chunkId'], '{bad'))
        self.assertEqual(current_user_texts(ctx.directory, {'session-corrupt': src['contextVersion']}), {})
        cached = ctx.cached(src, cfg)
        self.assertEqual(cached['observations'], [])
        self.assertEqual(cached['coverage']['analyzed'], 0)

    def test_expanded_exclusions_urlsplit_type_skill_and_unqualified_task_refs(self):
        from tide.recommendation.quality.card_publication import publish
        from tide.recommendation.reading.card_presentation import card_type_label
        from tide.recommendation.rules.diversity import publisher
        from tide.sources.material_quality import VERSION as MQ_VERSION
        from tide.sources.source_identity import is_skill_recommendation
        # 1. Multi-word separator matching and expanded card/todo exclusion fields.
        self.assertTrue(matches_excluded(['A guide to machine-learning compilers'], ['machine learning']))
        self.assertTrue(matches_excluded(['fast_machine_learning pipelines'], ['machine learning']))
        self.assertTrue(card_excluded({'title': 'Generic Tool', 'hook': 'Tracks crypto order books'}, configured={'exclude': ['crypto']}))
        self.assertTrue(card_excluded({'title': 'Generic Tool', 'task': {'deliverable': 'Build a crypto tracker'}}, configured={'exclude': ['crypto']}))
        self.assertTrue(card_excluded({'title': 'Generic Tool', 'skillMeta': {'name': 'crypto-alerts'}}, configured={'exclude': ['crypto']}))
        self.assertTrue(todo_excluded({'subject': 'Sync', 'title': 'Sync', 'summary': 'Deploy crypto bot', 'nextStep': 'Run'}, configured={'exclude': ['crypto']}))

        # 2. Malformed URLs never raise ValueError in urlsplit helpers.
        bad_url = 'http://[::1'
        self.assertFalse(is_skill_recommendation({'externalReferences': [{'url': bad_url}]}))
        self.assertEqual(card_type_label({'externalReferences': [{'url': bad_url}]}, 'en'), 'Reading')
        self.assertEqual(publisher({'url': bad_url, 'source': 'rss'}), 'rss')

        # 3. attach_to_cards drops unqualified low_value refs on public tasks.
        bad_mat = {
            'id': 'web-bad', 'title': 'Low Value Post', 'url': 'https://example.org/low',
            'text': 'Routine update note with no depth.',
            'materialQuality': {
                'version': MQ_VERSION, 'tasteVersion': editorial.VERSION, 'verdict': 'low_value',
                'priority': 'useful', 'valueBasis': 'routine_detail',
                'topic': 'misc', 'entity': '', 'concept': 'misc',
                'finding': 'None', 'readerQuestion': 'None', 'reason': 'Routine.', 'quote': 'Routine update',
            },
        }
        dropped = attach_to_cards({'candidates': [{
            'title': 'Public Task On Bad Source',
            'task': {'purpose': 'useful', 'format': 'webpage', 'materials': 'public'},
            'externalReferences': [{'web_id': 'web-bad', 'quote': 'Routine update'}],
        }]}, [bad_mat])
        self.assertEqual(dropped['candidates'], [])

        # 4. card_publication enforces requestCriteria.types and rejects already-installed skills.
        app = Application(self.settings_dir, self.state_dir)
        SettingsStore(self.settings_dir).set('defaults.language', 'en')
        batch_id = 'batch-' + 'a' * 24
        (app.feed.directory / 'batches').mkdir(parents=True, exist_ok=True)
        skill_mat = {
            'id': 'web-skill', 'title': 'Installed Skill', 'url': 'https://skills.sh/org/repo/my-installed-skill',
            'text': 'Concrete CLI workflow automation skill for testing.', 'discoveryMethods': ['search'],
            'skillMeta': {'id': 'org/repo/my-installed-skill', 'name': 'my-installed-skill', 'skillId': 'my-installed-skill',
                          'installCommand': 'npx skills add https://github.com/org/repo --skill my-installed-skill'},
        }
        write_json(app.feed.directory / 'batches' / (batch_id + '.json'), {
            'id': batch_id, 'mode': 'auto', 'limit': 5, 'project': str(self.project),
            'cacheScope': 'scope-pub', 'baseScope': 'scope-pub', 'sessions': [], 'materials': [skill_mat],
            'requestCriteria': {'language': 'en', 'types': ['knowledge'], 'project': str(self.project)},
        })
        (self.project / '.agents' / 'skills' / 'my-installed-skill').mkdir(parents=True)
        (self.project / '.agents' / 'skills' / 'my-installed-skill' / 'SKILL.md').write_text(
            '---\nname: my-installed-skill\ndescription: Already installed\n---\n', encoding='utf-8')
        res = publish(app.feed, batch_id, {'candidates': [
            {
                'title': 'Forbidden Artifact In Knowledge Only Request', 'category': 'tools',
                'hook': 'Interactive sandbox that should be rejected by types filter.', 'direction': '自由探索',
                'value': 0.9, 'references': [], 'externalReferences': [],
                'task': {'purpose': 'fun', 'format': 'webpage', 'materials': 'sample',
                         'deliverable': 'demo.html', 'curiosity': 'test', 'firstStep': 'init', 'doneWhen': 'runs', 'steps': ['a', 'b']},
            },
            {
                'title': 'Already Installed Skill Card', 'category': 'tools',
                'hook': 'Concrete CLI workflow automation skill for testing.', 'direction': '连接新发现',
                'value': 0.9, 'references': [],
                'externalReferences': [{'web_id': 'web-skill', 'quote': 'Concrete CLI workflow automation skill for testing.'}],
            },
        ]})
        self.assertEqual(res['cards'], [])
        self.assertEqual(res['rejections'].get('wrong_type'), 1)
        self.assertEqual(res['rejections'].get('already_installed_skill'), 1)

    def test_feed_normalization_strict_replay_web_exclusions_and_display_resilience(self):
        from tide.app.skill_display import display_result, warmup_summary
        from tide.recommendation.reading.behavior_feedback import timestamp as bf_timestamp
        app = Application(self.settings_dir)
        SettingsStore(self.settings_dir).set('defaults.language', 'en')
        raw_req = {'project': str(self.project), 'history': 'off', 'external': 'off', 'type': 'knowledge'}
        norm_req = app.request(raw_req)
        scope = app.feed.scope(norm_req)
        now = time.time()
        c_live = {
            'id': 'idea-' + 'a' * 24, 'title': 'SQLite Write-Ahead Log Internals',
            'hook': 'How frame indices keep readers isolated from concurrent writers.',
            'category': 'databases', 'language': 'en', 'createdAt': _stamp(-60),
            'presentation': '**SQLite Write-Ahead Log Internals**\n\nHow frame indices work.',
            'cacheScope': scope, 'baseScope': app.feed.base_scope(norm_req), 'validUntil': now + 3600,
            'externalReferences': [{'web_id': 'w1', 'title': 'SQLite Docs', 'url': 'https://sqlite.org/wal.html'}],
        }
        from tide.recommendation.reading.small_tasks import TASK_POLICY_VERSION
        c_task = {
            **c_live, 'id': 'idea-' + 'b' * 24, 'title': 'Build a Mini WAL Inspector',
            'task': {'purpose': 'useful', 'format': 'webpage', 'materials': 'sample',
                     'deliverable': 'index.html', 'curiosity': 'see frames', 'firstStep': 'parse header',
                     'doneWhen': 'shows frames', 'steps': ['parse', 'render']},
            'taskPolicyVersion': TASK_POLICY_VERSION,
        }
        app.feed.save({'cards': [c_live, c_task]})

        # 1. Direct FeedStore.show honors un-normalized `type='knowledge'` and `defaults.language='en'`.
        first = app.feed.show(raw_req, limit=5, request_id='norm-replay', refill=False)
        self.assertEqual(first['language'], 'en')
        self.assertEqual([c['id'] for c in first['cards']], [c_live['id']])

        # 2. Receipt replay must reject expired cards and cards that gained an outcome or were deleted.
        st = app.feed.state()
        st['cards'][0]['validUntil'] = now - 10
        app.feed.save(st)
        self.assertEqual(app.feed.show(raw_req, limit=5, request_id='norm-replay', refill=False)['cards'], [])
        st['cards'][0]['validUntil'] = now + 3600
        st['cards'][0]['outcome'] = 'tried'
        app.feed.save(st)
        self.assertEqual(app.feed.show(raw_req, limit=5, request_id='norm-replay', refill=False)['cards'], [])
        st['cards'] = []
        app.feed.save(st)
        self.assertEqual(app.feed.show(raw_req, limit=5, request_id='norm-replay', refill=False)['cards'], [])

        # 3. Web SharedRecommendationStore.public filters excluded non-todo topics and prevents wrong-language todo leaks.
        c_delivered = {**c_live, 'deliveredAt': now - 30}
        c_excluded = {**c_live, 'id': 'idea-' + 'c' * 24, 'title': 'Crypto Arbitrage Notes', 'deliveredAt': now - 20}
        t_zh_shown = {
            'id': 'todo-' + '9' * 24, 'scope': app.todos.scope(norm_req), 'request': norm_req,
            'project': str(self.project), 'status': 'open', 'certainty': 'confirmed', 'version': 1,
            'title': '整理中文周报', 'summary': '周报草稿未完成。', 'nextStep': '补齐本周进展。',
            'presentation': '**整理中文周报**\n\n周报草稿未完成。', 'lastShown': now - 10,
            'deliveredLanguage': 'zh-CN',
            'deliveredView': {'title': '整理中文周报', 'summary': '周报草稿未完成。', 'nextStep': '补齐本周进展。', 'presentation': '**整理中文周报**'},
        }
        app.feed.save({'cards': [c_delivered, c_excluded], 'todos': {t_zh_shown['id']: t_zh_shown}})
        SettingsStore(self.settings_dir).preference('exclude', 'crypto')
        web = SharedRecommendationStore(self.settings_dir, settings=app.settings)
        pub_en = web.public({'language': 'en'})
        ids_en = [t['id'] for t in pub_en['topics']]
        self.assertIn(c_delivered['id'], ids_en)
        self.assertNotIn(c_excluded['id'], ids_en)
        self.assertNotIn(t_zh_shown['id'], ids_en)

        # 4. warmup_summary timeout wording, display_result resilience, and naive UTC timestamp.
        self.assertIn('timed out', warmup_summary({'status': 'timeout', 'available': 3, 'readyTarget': 10, 'stockTarget': 100, 'backgroundRunning': True}, localized=False))
        self.assertIn('超时', warmup_summary({'status': 'timeout', 'language': 'zh-CN', 'available': 3, 'readyTarget': 10, 'stockTarget': 100, 'backgroundRunning': True}, localized=True))
        disp = display_result({'language': 'en', 'cards': [{'id': 'idea-' + '7' * 24, 'title': 'Fallback Card', 'hook': 'Works cleanly.'}]})
        self.assertIn('Fallback Card', disp['display'])
        self.assertEqual(disp['requestId'], '')
        self.assertEqual(bf_timestamp('2026-01-01T00:00:00'), bf_timestamp('2026-01-01T00:00:00Z'))


if __name__ == '__main__':
    unittest.main()
