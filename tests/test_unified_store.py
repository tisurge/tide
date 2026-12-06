"""Tests for the unified SQLite WAL ledger and single-authority Web/Skill service."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tide.app.application import Application
from tide.app.web_feed import WebFeedService
from tide.core.cache_control import CONFIRM


class UnifiedStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.card = {
            'id': 'idea-' + 'a' * 24,
            'title': 'A preserved card',
            'hook': 'An explanation.',
            'why': 'Verified discovery.',
            'category': 'science',
            'references': [],
            'externalReferences': [],
            'createdAt': '2026-10-19T00:00:00Z',
            'deliveredAt': 1000,
            'feedback': 'saved',
        }
        self.app = Application(self.root)
        self.app.feed.save({
            'cards': [self.card],
            'web': {
                'ratings': {self.card['id']: {'value': 'useful'}},
                'readingLevels': {self.card['id']: 'familiar'},
            },
        })

    def test_public_reports_available_without_delivering(self):
        web = WebFeedService(self.app)
        before = web.ledger.state()
        with patch('tide.feed.skill_cache.FeedStore._inventory', return_value=[self.card] * 14):
            result = web.public()
        self.assertEqual(result['available'], 14)
        after = web.ledger.state()
        self.assertEqual(after['cards'], before['cards'])
        self.assertEqual(after.get('exposures'), before.get('exposures'))

    def test_web_and_skill_mutations_share_one_authority(self):
        web = WebFeedService(self.app)
        self.app.feedback(self.card['id'], 'dismissed')
        self.assertEqual(web.public()['topics'][0]['feedback'], 'dismissed')
        web.feedback(self.card['id'], 'saved')
        self.assertEqual(self.app.get(self.card['id'])['feedback'], 'saved')
        self.assertEqual(web.public()['topics'][0]['rating']['value'], 'useful')
        web.handoff(self.card['id'], 'introductory')
        self.assertEqual(self.app.feed.state()['web']['readingLevels'][self.card['id']], 'introductory')

    def test_stream_publishes_reset_and_clears_todo_history(self):
        web = WebFeedService(self.app)
        state = self.app.feed.state()
        state['todos'] = {
            'todo-one': {
                'id': 'todo-one', 'title': 'Retained todo', 'summary': 'Keep history',
                'status': 'done', 'userOverrideAt': 1, 'lastShown': 1,
            },
        }
        self.app.feed.save(state)
        before, _ = web.wait_for_change(-1, timeout=0)
        self.app.clear_cache(CONFIRM)
        after, result = web.wait_for_change(before, timeout=0)
        self.assertGreater(after, before)
        self.assertEqual(result['topics'], [])
        self.assertEqual(self.app.history()['todos'], [])

    def test_corrupt_ledger_raises_clean_error_on_read(self):
        self.app.feed.path.write_text('{broken')
        with self.assertRaises(ValueError):
            self.app.feed.state()

    def test_partial_bootstrap_schema_self_heals_on_read_and_write(self):
        import sqlite3
        from tide.core.ledger import _SCHEMA_STATEMENTS
        partial_root = self.root / 'partial-bootstrap'
        app = Application(partial_root)
        app.feed.directory.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(app.feed.path))
        # Simulate crash immediately after creating only the cards table (before meta/schema_version).
        conn.execute(_SCHEMA_STATEMENTS[1])
        conn.commit()
        conn.close()
        self.assertEqual(app.feed.state()['cards'], [])
        app.feed.save({'cards': [self.card]})
        self.assertEqual([c['id'] for c in app.feed.state()['cards']], [self.card['id']])

    def test_snapshot_save_preserves_newer_lock_free_heartbeat_and_allows_explicit_rewind(self):
        self.app.feed.save({
            'cards': [],
            'jobs': {'scope-a': {'id': 'job-1', 'status': 'running', 'createdAt': 10.0, 'heartbeatAt': 10.0}},
        })
        self.app.feed.touch_heartbeat('refill', 'job-1', heartbeat_at=20.0, heartbeat_mono=20.0)
        snap = self.app.feed.state()
        self.assertEqual(snap['jobs']['scope-a']['heartbeatAt'], 20.0)
        # Worker advances heartbeat lock-free while another writer holds an older snapshot.
        self.app.feed.touch_heartbeat('refill', 'job-1', heartbeat_at=30.0, heartbeat_mono=30.0)
        snap['cards'] = [self.card]
        self.app.feed.save(snap)
        self.assertEqual(self.app.feed.state()['jobs']['scope-a']['heartbeatAt'], 30.0)
        # Explicit backwards rewind (e.g. stale-job simulation) still takes effect.
        rewound = self.app.feed.state()
        rewound['jobs']['scope-a']['heartbeatAt'] = 1.0
        self.app.feed.save(rewound)
        self.assertEqual(self.app.feed.state()['jobs']['scope-a']['heartbeatAt'], 1.0)

    def test_stream_does_not_cache_stale_feedback_under_newer_revision(self):
        self.card['feedback'] = ''
        self.app.feed.save({'cards': [self.card]})
        web = WebFeedService(self.app)
        orig_visible = web.ledger.state
        mutated = {'done': False}

        def state_with_interleaved_write():
            snap = orig_visible()
            if not mutated['done']:
                mutated['done'] = True
                # Another entrypoint marks the card saved after this snapshot was read.
                self.app.feedback(self.card['id'], 'liked')
            return snap

        with patch.object(web.ledger, 'state', side_effect=state_with_interleaved_write):
            rev1, first = web.wait_for_change(-1, timeout=0)
        self.assertEqual(first['topics'][0]['feedback'], '')
        # Next SSE poll must not return cached empty feedback under the newer revision.
        rev2, second = web.wait_for_change(rev1, timeout=0)
        self.assertGreater(rev2, rev1)
        self.assertEqual(second['topics'][0]['feedback'], 'saved')

    def test_job_update_uses_targeted_single_row_write_and_excludes_review_cards(self):
        review_card = {**self.card, 'id': 'idea-' + 'b' * 24, 'review': True, 'deliveredAt': 0, 'validUntil': 9999999999}
        self.app.feed.save({
            'cards': [self.card, review_card],
            'jobs': {'scope-a': {'id': 'job-1', 'status': 'queued', 'createdAt': 10.0, 'scope': 'scope-a'}},
        })
        with patch.object(self.app.feed, 'save', side_effect=AssertionError('full save should not run on job_update')):
            updated = self.app.feed.job_update('job-1', expected='queued', status='running', stage='preparing')
        self.assertIsNotNone(updated)
        self.assertEqual(self.app.feed.state()['jobs']['scope-a']['status'], 'running')
        web = WebFeedService(self.app)
        self.assertIsNone(web._visible_card(review_card['id']))
        from tide.feed.feed_inventory import inventory
        req = self.app.request({'project': str(self.root), 'history': 'off'})
        inv = inventory(self.app.feed, self.app.feed.state(), self.app.feed.scope(req), 100.0, req)
        self.assertNotIn(review_card['id'], [c['id'] for c in inv])

    def test_rollback_prepared_cleans_archived_old_job_even_when_history_is_full(self):
        import time as _time
        from tide.core.job_history import HISTORY_LIMIT
        from tide.core.job_registry import DaemonUnavailableError
        req = self.app.request({'project': str(self.root), 'history': 'off', 'external': 'off'})
        scope = self.app.feed.scope(req)
        key = self.app.feed.job_key(scope, req)
        now = _time.time()
        old_job = {'id': 'old-job-id', 'status': 'completed', 'createdAt': now - 600, 'finishedAt': now - 590, 'request': req}
        full_history = [{'id': f'hist-{i}', 'kind': 'refill', 'createdAt': now - 1000 + i} for i in range(HISTORY_LIMIT)]
        state = {'cards': [], 'jobs': {key: old_job}, 'jobHistory': full_history}
        self.app.feed.save(state)
        _, claim = self.app.feed.queue.prepare_enqueue(state, scope, req, now, 0)
        self.assertIsNotNone(claim)
        out = self.app.feed.queue.launch_prepared(claim, lambda _: (_ for _ in ()).throw(DaemonUnavailableError('offline')))
        self.assertEqual(out['status'], 'stocked')
        after = self.app.feed.state()
        self.assertEqual(after['jobs'][key]['id'], 'old-job-id')
        self.assertNotIn('old-job-id', [r['id'] for r in after.get('jobHistory', [])])

    def test_web_runtime_observe_engagement_passes_ledger_sources_for_archived_stats(self):
        from tide.web.web_runtime import WebRuntime
        card_with_ref = {
            **self.card,
            'externalReferences': [{'web_id': 'art-archived-1', 'source': 'Nature', 'title': 'T', 'url': 'https://example.org/a'}],
        }
        self.app.feed.save({'cards': [card_with_ref]})
        runtime = WebRuntime(self.root)
        try:
            with patch.object(runtime.recommendations, 'observe_sessions', return_value={card_with_ref['id']: ['art-archived-1']}), \
                 patch.object(runtime.stats, 'mark') as mark_mock:
                runtime.sessions.details = {'s1': {'id': 's1', 'source': 'Codex'}}
                runtime.observe_engagement(runtime.recommendations.settings.get())
            mark_mock.assert_called_once_with(['art-archived-1'], 'engaged', {'art-archived-1': 'Nature'})
        finally:
            runtime.close()


if __name__ == '__main__':
    unittest.main()
