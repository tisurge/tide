"""Permanent architectural, cross-entrypoint consistency, and non-blocking guard tests."""
import json
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tide.app.application import Application
from tide.app.web_feed import WebFeedService
from tide.core import ledger as ledger_mod
from tide.core.feed_policy import LOW_WATER, STOCK_CAP
from tide.core.feed_request import normalize_request
from tide.core.ledger import state_lock as real_state_lock
from tide.todos.todo_rules import todo_scope


REPO_ROOT = Path(__file__).resolve().parent.parent


def _card(index, scope, base_scope, *, title=None, delivered_at=0, now=None):
    now = time.time() if now is None else now
    cid = f'idea-{index:024x}'
    title = title or f'Architecture guard card {index}'
    return {
        'id': cid,
        'title': title,
        'hook': f'Hook for {title}.',
        'why': 'Guard fixture.',
        'category': 'Engineering',
        'kind': 'knowledge',
        'language': 'en',
        'presentation': f'{title}\n\nHook for {title}.',
        'createdAt': f'2026-11-28T00:{index // 60:02d}:{index % 60:02d}Z',
        'deliveredAt': delivered_at,
        'validUntil': now + 7200,
        'cacheScope': scope,
        'baseScope': base_scope,
        'references': [],
        'externalReferences': [
            {'web_id': f'w-{index}', 'title': f'Source {index}', 'url': f'https://example.org/{index}', 'source': 'Example'}
        ],
    }


class ArchitectureLayerGuardTests(unittest.TestCase):
    def test_unidirectional_layers_and_no_legacy_package(self):
        scripts_dir = str(REPO_ROOT / 'scripts')
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
        import check_architecture

        src_root = REPO_ROOT / 'src'
        self.assertEqual(check_architecture.import_cycles(src_root), [])
        self.assertEqual(check_architecture.layer_violations(src_root), [])
        self.assertFalse((REPO_ROOT / 'src' / 'tide' / 'recommendation' / 'legacy').exists())
        from tide.app.installation import LAUNCHER
        self.assertIn('from tide.cli import main', LAUNCHER)
        self.assertNotIn('from tide.app.cli import main', LAUNCHER)


class CrossEntrypointConsistencyGuardTests(unittest.TestCase):
    def test_card_visibility_exclusion_and_61st_surfaced_card_mutations(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = Application(root)
            app.settings.update({
                'sources': [],
                'external': False,
                'autoGenerate': False,
                'recommendationPreferences': {'prefer': [], 'less': [], 'exclude': ['blocked-topic']},
            })
            req = normalize_request({'language': 'en', 'history': 'off', 'external': 'off'}, app.settings.get())
            scope = app.feed.scope(req)
            base_scope = app.feed.base_scope(req)
            now = time.time()

            # 60 normal older cards + 5 newer cards matching global exclusion.
            cards = [
                _card(i, scope, base_scope, delivered_at=now - 1000 + i, now=now)
                for i in range(1, 61)
            ]
            for j in range(61, 66):
                cards.append(
                    _card(
                        j, scope, base_scope,
                        title=f'Deep dive into blocked-topic number {j}',
                        delivered_at=now - 100 + j, now=now,
                    )
                )
            app.feed.save({'cards': cards})

            web = WebFeedService(app)
            web_ids = [t['id'] for t in web.public({'language': 'en'})['topics']]
            dash_ids = [c['id'] for c in app.history(limit=100)['cards']]

            cli_out = subprocess.run(
                [sys.executable, 'skill_cli.py', '--settings-dir', str(root), '--data-dir', str(app.feed.directory), 'list', '--limit', '30'],
                capture_output=True, text=True, timeout=15, cwd=str(REPO_ROOT),
            )
            self.assertEqual(cli_out.returncode, 0, cli_out.stderr)
            cli_ids = [c['id'] for c in json.loads(cli_out.stdout)['cards']]

            expected_visible = [f'idea-{i:024x}' for i in range(60, 0, -1)]
            self.assertEqual(web_ids, expected_visible)
            self.assertEqual(dash_ids, expected_visible)
            self.assertEqual(cli_ids, expected_visible[:30])

            # Card #1 sits past raw index 60 before preference exclusion, yet surfaces at #60:
            # feedback, rating, and handoff must all succeed consistently.
            surfaced_id = f'idea-{1:024x}'
            web.feedback(surfaced_id, 'saved', {'language': 'en'})
            self.assertEqual(app.feed.get_card(surfaced_id)['feedback'], 'saved')
            web.rate(surfaced_id, 'useful')
            self.assertEqual(app.feed.state()['web']['ratings'][surfaced_id]['value'], 'useful')
            handoff = web.handoff(surfaced_id)
            self.assertIn('prompt', handoff)

    def test_todo_exclusion_and_suppression_consistency_across_entrypoints(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = Application(root)
            app.settings.update({
                'sources': [],
                'external': False,
                'autoGenerate': False,
                'recommendationPreferences': {'prefer': [], 'less': [], 'exclude': ['forbidden-vendor']},
            })
            cfg = app.settings.get()
            raw_req = {'language': 'en', 'types': ['todo'], 'history': 'project', 'project': str(root), 'external': 'off'}
            req = app.request(raw_req)
            scope = todo_scope(req, cfg)
            now = time.time()
            from tide.recommendation.quality.preference_policy import digest
            cfg_key = digest(cfg['recommendationPreferences'])

            def _make_todo(tid, title, *, suppressed=False, shown_at=0):
                return {
                    'id': tid,
                    'title': title,
                    'summary': f'Summary for {title}.',
                    'nextStep': f'Next step for {title}.',
                    'sources': [],
                    'project': str(root),
                    'request': req,
                    'scope': scope,
                    'status': 'open',
                    'version': 1,
                    'certainty': 'confirmed',
                    'userIntent': True,
                    'checkedAt': now,
                    'updatedAt': now,
                    'createdAt': '2026-11-28T00:00:00Z',
                    'presentation': title,
                    'preferenceConfigKey': cfg_key,
                    'recommendationSuppressed': suppressed,
                    **({'lastShown': shown_at} if shown_at else {}),
                }

            todos = {
                'todo-ok': _make_todo('todo-ok', 'Finish benchmark report'),
                'todo-excluded': _make_todo('todo-excluded', 'Audit forbidden-vendor billing', shown_at=now - 10),
                'todo-suppressed': _make_todo('todo-suppressed', 'Reconcile local scratch notes', suppressed=True, shown_at=now - 20),
            }
            app.feed.save({'cards': [], 'todos': todos})

            first = app.recommend(raw_req, request_id='todo-consistency', refill=False)
            self.assertEqual([c['id'] for c in first['cards']], ['todo-ok'])

            replay = app.recommend(raw_req, request_id='todo-consistency', refill=False)
            self.assertEqual([c['id'] for c in replay['cards']], ['todo-ok'])

            web_todo_ids = [t['id'] for t in WebFeedService(app).public({'language': 'en'})['topics'] if t.get('todo')]
            self.assertEqual(web_todo_ids, ['todo-ok'])

            # Listing preserves open suppressed tasks while still obeying explicit exclude preferences.
            listing_ids = [t['id'] for t in app.todos.listing(req)['items']]
            self.assertIn('todo-ok', listing_ids)
            self.assertIn('todo-suppressed', listing_ids)
            self.assertNotIn('todo-excluded', listing_ids)
            self.assertEqual(app.todos.get('todo-excluded')['status'], 'open')


class NonBlockingLockAndWalGuardTests(unittest.TestCase):
    def test_worker_launches_never_execute_inside_state_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = Application(root)
            app.settings.update({'sources': ['Codex'], 'external': False, 'autoGenerate': False})
            req = app.request({'language': 'en', 'history': 'project', 'project': str(root), 'external': 'off', 'types': ['knowledge', 'todo']})
            scope = app.feed.scope(req)
            base_scope = app.feed.base_scope(req)
            now = time.time()
            app.feed.save({'cards': [_card(1, scope, base_scope, now=now)]})

            lock_depth = [0]
            depths_at_launch = []

            @contextmanager
            def tracked_lock(*args, **kwargs):
                lock_depth[0] += 1
                try:
                    with real_state_lock(*args, **kwargs):
                        yield
                finally:
                    lock_depth[0] -= 1

            def fake_launch(_cmd):
                depths_at_launch.append(lock_depth[0])
                return SimpleNamespace(pid=999991)

            from tide.feed.refill_continuation import continue_refill
            with patch.object(ledger_mod, 'state_lock', tracked_lock), \
                 patch('tide.feed.skill_cache.state_lock', tracked_lock), \
                 patch('tide.feed.refill_queue.state_lock', tracked_lock), \
                 patch('tide.feed.refill_continuation.state_lock', tracked_lock), \
                 patch('tide.todos.todo_store.state_lock', tracked_lock), \
                 patch('tide.core.job_registry.daemon_available', return_value=False), \
                 patch('tide.todos.todo_store.launch_worker', side_effect=fake_launch):
                app.feed.show(req, limit=1, refill=True, launch=fake_launch, todo_launch=fake_launch)
                # Clear the first job so refill() and continue_refill() both genuinely spawn workers.
                app.feed.clear_fields(('jobs', 'todoJobs'))
                job = app.feed.refill(req, launch=fake_launch)
                app.feed.job_update(job['id'], status='completed', generated=1)
                continue_refill(app.feed, job['id'], scope, req, launch=fake_launch)
                app.todos.refresh(req, launch=fake_launch)

            self.assertGreaterEqual(len(depths_at_launch), 3, f'Expected >=3 worker launches, got {depths_at_launch}')
            self.assertTrue(all(d == 0 for d in depths_at_launch), f'Worker launched inside state_lock: {depths_at_launch}')

    def test_high_reserve_show_without_daemon_performs_zero_rollback_writes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = Application(root)
            app.settings.update({'sources': [], 'external': False, 'autoGenerate': False})
            req = app.request({'language': 'en', 'history': 'off', 'external': 'off', 'types': ['knowledge']})
            scope = app.feed.scope(req)
            base_scope = app.feed.base_scope(req)
            now = time.time()

            # Enough stock to stay >= keep_alive_watermark (75) after delivering 1 card, but < STOCK_CAP (100).
            stock_count = 85
            app.feed.save({'cards': [_card(i, scope, base_scope, now=now) for i in range(1, stock_count + 1)]})
            rev_before = app.feed.revision()

            with patch('tide.core.job_registry.daemon_available', return_value=False):
                result = app.feed.show(req, limit=1, request_id='high-reserve-guard', refill=True, defer_high_stock_refill=True)

            self.assertEqual(len(result['cards']), 1)
            self.assertEqual(result['refill'].get('status'), 'stocked')
            # Exactly one ledger revision bump (the delivery itself), zero job-create + rollback writes.
            self.assertEqual(app.feed.revision(), rev_before + 1)
            self.assertEqual(app.feed.get_jobs('refill'), {})

    def test_cross_process_wal_mutations_visible_on_cached_parent_connection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = Application(root)
            app.settings.update({'sources': [], 'external': False, 'autoGenerate': False})
            req = app.request({'language': 'en', 'history': 'off', 'external': 'off', 'types': ['knowledge', 'todo']})
            scope = app.feed.scope(req)
            base_scope = app.feed.base_scope(req)
            now = time.time()
            card = _card(7, scope, base_scope, delivered_at=now, now=now)
            todo = {
                'id': 'todo-wal-guard', 'title': 'Check WAL visibility', 'summary': 'Verify WAL',
                'nextStep': 'Complete task', 'sources': [], 'project': str(root), 'request': req,
                'scope': todo_scope(req, app.settings.get()), 'status': 'open', 'version': 1,
                'certainty': 'confirmed', 'userIntent': True, 'checkedAt': now, 'updatedAt': now,
                'createdAt': '2026-11-28T00:00:00Z', 'presentation': 'Check WAL visibility',
            }
            app.feed.save({'cards': [card], 'todos': {todo['id']: todo}})

            # Warm parent's pooled SQLite connection BEFORE subprocess writes.
            self.assertEqual(app.feed.get_card(card['id']).get('feedback', ''), '')
            self.assertEqual(app.todos.get(todo['id'])['status'], 'open')

            r1 = subprocess.run(
                [sys.executable, 'cli.py', '--data-dir', str(root), 'feedback', card['id'], 'liked'],
                capture_output=True, text=True, timeout=15, cwd=str(REPO_ROOT),
            )
            self.assertEqual(r1.returncode, 0, r1.stderr)
            r2 = subprocess.run(
                [sys.executable, 'skill_cli.py', '--settings-dir', str(root), '--data-dir', str(app.feed.directory), 'feedback', todo['id'], 'done'],
                capture_output=True, text=True, timeout=15, cwd=str(REPO_ROOT),
            )
            self.assertEqual(r2.returncode, 0, r2.stderr)

            # Existing pooled parent connection must immediately observe both cross-process commits.
            self.assertEqual(app.feed.get_card(card['id'])['feedback'], 'saved')
            self.assertEqual(app.todos.get(todo['id'])['status'], 'done')


if __name__ == '__main__':
    unittest.main()
