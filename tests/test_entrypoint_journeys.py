from contextlib import closing
"""Cross-entrypoint regressions using real CLI processes and persistent stores."""
import json
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

from tide.app.application import Application
from tide.core.settings import write_json
from tide.todos.todo_views import key as todo_view_key


class EntrypointJourneys(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.app = Application(self.root)
        self.app.settings.set('defaults.language', 'zh-CN')
        self.request = {'project': str(self.root), 'history': 'project', 'external': 'off',
                        'sources': ['Codex', 'Cursor'], 'language': 'en', 'types': ['todo']}

    def cli(self, *args):
        result = subprocess.run([sys.executable, 'skill_cli.py', '--settings-dir', str(self.root),
                                 '--data-dir', str(self.root/'skill'), *args],
                                text=True, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def seed_todo(self):
        request = self.app.request(self.request)
        item = {'id': 'todo-fixture', 'title': '核对实验结果', 'summary': '报告还需要核对。',
                'nextStep': '在原项目检查测量。', 'sources': [], 'project': str(self.root),
                'request': request, 'scope': self.app.todos.scope(request), 'status': 'open',
                'version': 1, 'certainty': 'confirmed', 'userIntent': True,
                'checkedAt': time.time(), 'updatedAt': time.time(), 'createdAt': '2026-10-20T00:00:00Z',
                'presentation': '核对实验结果', 'views': {todo_view_key(request): {
                    'version': 1, 'matches': True, 'title': 'Check the experiment report',
                    'summary': 'The report needs a final check.', 'nextStep': 'Check the measurements.',
                    'presentation': 'Check the experiment report. Check the measurements.'}}}
        state = self.app.feed.state()
        state['todos'] = {item['id']: item}
        self.app.feed.save(state)
        return item

    def test_delivered_english_todo_cli_selection_handoff_and_completion(self):
        item = self.seed_todo()
        delivered = self.app.recommend(self.request, 'todo-journey', refill=False)
        selected = self.cli('get', item['id'])
        self.assertEqual(selected['title'], 'Check the experiment report')
        self.assertEqual(selected['language'], 'en')
        self.assertEqual(self.app.feed.state()['behavior'][item['id']]['selection']['value'], 'selected')
        started = self.cli('start', item['id'])
        self.assertEqual(started['nextStep'], 'Check the measurements.')
        self.assertEqual(started['workspace'], str(self.root))
        self.assertEqual(self.app.todos.get(item['id'])['title'], item['title'])
        self.assertIn('Respond in clear English', self.app.handoff(item['id'])['prompt'])
        self.cli('feedback', item['id'], 'done')
        self.assertEqual(self.app.todos.get(item['id'])['status'], 'done')
        self.assertTrue(delivered['cards'])
        self.assertEqual(self.app.recommend(self.request, 'todo-journey', False)['cards'], [])
        with self.assertRaises(ValueError):
            self.app.start(item['id'])

    def test_cli_and_application_share_timezone_validation_without_partial_writes(self):
        item = self.seed_todo()
        future = datetime.fromtimestamp(time.time()+7200, timezone.utc).isoformat()
        deferred = self.cli('feedback', item['id'], 'later', '--until', future)
        self.assertAlmostEqual(deferred['notBefore'], datetime.fromisoformat(future).timestamp())
        self.app.feedback(item['id'], 'resume')
        deferred = self.app.feedback(item['id'], 'later', future)
        before = self.app.feed.path.read_bytes()
        for invalid in ('2030-01-01T12:00:00', 'invalid', True, float('nan'), float('inf'), 10**400, [], {}):
            with self.subTest(until=invalid), self.assertRaises(ValueError):
                self.app.feedback(item['id'], 'later', invalid)
            self.assertEqual(self.app.feed.path.read_bytes(), before)
        self.assertEqual(self.app.todos.get(item['id'])['notBefore'], deferred['notBefore'])

    def test_retry_accepts_equivalent_filter_sets_and_rejects_changed_constraints(self):
        request = {**self.request, 'types': ['knowledge', 'artifact'], 'topics': ['stars', 'physics'],
                   'excludeTopics': ['work', 'software']}
        normalized = self.app.request(request)
        card = {'id': 'idea-'+'a'*24, 'title': 'Why stars shine', 'category': 'astronomy',
                'presentation': 'A sourced explanation.', 'createdAt': '2026-10-20T00:00:00Z',
                'validUntil': time.time()+3600, 'cacheScope': self.app.feed.scope(normalized)}
        self.app.feed.save({'cards': [card]})
        first = self.app.recommend(request, 'ordered-filters', False)
        retried = self.app.recommend({**request, 'types': ['artifact', 'knowledge', 'knowledge'],
                                     'sources': ['Cursor', 'Codex', 'Codex'],
                                     'topics': ['physics', 'stars'], 'excludeTopics': ['software', 'work']},
                                    'ordered-filters', False)
        self.assertTrue(first['cards'])
        self.assertTrue(retried['reused'])
        self.assertEqual(retried['cards'], first['cards'])
        self.assertEqual(len(self.app.feed.state()['exposures']), 1)
        with self.assertRaises(ValueError):
            self.app.recommend({**request, 'topics': ['biology']}, 'ordered-filters', False)

    def test_external_delivery_survives_unrelated_broken_session_archive(self):
        request = {**self.request, 'history': 'off', 'types': ['knowledge']}
        archive = self.root/'session-context'
        archive.mkdir()
        (archive/'sessions.sqlite3').write_bytes(b'broken derived cache')
        card = {'id': 'idea-'+'b'*24, 'title': 'Distant galaxies', 'category': 'astronomy',
                'presentation': 'A public-source card.', 'createdAt': '2026-10-20T00:00:00Z',
                'validUntil': time.time()+3600, 'cacheScope': self.app.feed.scope(self.app.request(request))}
        self.app.feed.save({'cards': [card]})
        self.assertEqual(self.app.recommend(request, refill=False)['cards'][0]['id'], card['id'])

    def test_cli_status_observes_the_exact_supplied_material_scope(self):
        materials = {'materials':[{'title':'Mirror coating', 'source':'Sample', 'text':'A supplied excerpt.',
                                   'url':'https://example.org/mirror'}]}
        file = self.root/'materials.json'
        file.write_text(json.dumps(materials))
        raw = {'project':str(self.root), 'history':'off', 'external':'off', 'language':'en',
               'types':['knowledge'], 'count':2, 'materials':materials}
        scope = self.app.feed.scope(self.app.request(raw))
        card = {'id':'idea-'+'7'*24, 'title':'Mirror coatings', 'category':'optics', 'presentation':'Cached.',
                'createdAt':'2026-10-20T00:00:00Z', 'validUntil':time.time()+3600, 'cacheScope':scope}
        self.app.feed.save({'cards':[card]})
        args = ('--project',str(self.root),'--history','off','--external','off','--language','en','--type','knowledge','--count','2')
        self.assertEqual(self.cli('status', *args)['available'], 0)
        self.assertEqual(self.cli('status', *args, '--materials-file',str(file))['available'], 1)
        self.assertFalse(self.app.jobs()['active'])
        self.assertFalse(self.app.feed.state().get('exposures'))

    def test_existing_order_sensitive_receipt_replays_and_upgrades(self):
        import hashlib
        request = {**self.request, 'types': ['knowledge', 'artifact'], 'sources': ['Cursor', 'Codex']}
        normalized = self.app.request(request)
        first = self.app.recommend(request, 'legacy-order', False)
        state = self.app.feed.state()
        old_key = hashlib.sha256(json.dumps(normalized, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        state['deliveries']['legacy-order']['requestKey'] = old_key
        self.app.feed.save(state)
        self.assertTrue(self.app.recommend(request, 'legacy-order', False)['reused'])
        retried = self.app.recommend({**request, 'types': ['artifact', 'knowledge'],
                                     'sources': ['Codex', 'Cursor']}, 'legacy-order', False)
        self.assertEqual(retried['cards'], first['cards'])

    def test_changed_session_revision_blocks_stale_cards_with_large_unrelated_archive(self):
        request = {**self.request, 'types': ['knowledge']}
        archive = self.root/'session-context'
        archive.mkdir()
        with closing(sqlite3.connect(archive/'sessions.sqlite3')) as db, db:
            db.execute('CREATE TABLE revisions(sid TEXT PRIMARY KEY,version TEXT)')
            db.executemany('INSERT INTO revisions VALUES (?,?)', ((str(i), 'v') for i in range(10000)))
            db.execute('INSERT INTO revisions VALUES (?,?)', ('session-current', 'new'))
        card = {'id': 'idea-'+'c'*24, 'title': 'Continue the experiment', 'category': 'science',
                'presentation': 'Old next step.', 'createdAt': '2026-10-20T00:00:00Z',
                'validUntil': time.time()+3600, 'cacheScope': self.app.feed.scope(self.app.request(request)),
                'references': [{'session_id': 'session-current'}], 'contextDependencies': {'session-current': 'old'}}
        self.app.feed.save({'cards': [card]})
        self.assertEqual(self.app.recommend(request, refill=False)['cards'], [])
        self.assertEqual(self.app.feed.state()['exposures'], [])
        card['contextDependencies']['session-current'] = 'new'
        self.app.feed.save({'cards': [card]})
        self.assertEqual(self.app.recommend(request, refill=False)['cards'][0]['id'], card['id'])
        self.app.feed.save({'cards': [card]})
        (archive/'sessions.sqlite3').write_bytes(b'broken required revision cache')
        with self.assertRaises(ValueError):
            self.app.recommend(request, refill=False)
        self.assertEqual(self.app.feed.state().get('exposures', []), [])

    def test_invalid_request_cannot_change_language_evidence(self):
        self.app.settings.set('defaults.language', 'auto')
        for invalid in ({'count': 0}, {'sources': 'Codex'}, {'external': ''}, {'mode': False}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.app.request({**invalid, 'userMessage': 'Please show me something interesting to explore.'})
            self.assertFalse((self.root/'language-state.json').exists())

    def test_existing_language_evidence_and_canonical_source_identity(self):
        self.app.settings.set('defaults.language', 'auto')
        request = {'sources': ['Cursor', 'Codex']}
        for msg in ('请帮我推荐值得了解的知识', '我想看看最近值得关注的技术文章', '给我推荐几个有意思的小项目'):
            self.app.language({**request, 'userMessage': msg})
        self.assertEqual(self.app.language({**request, 'locale': 'en-US'})['language'], 'zh-CN')
        self.assertEqual(self.app.language({'sources': ['Codex', 'Cursor', 'Codex'], 'locale': 'en-US'})['language'], 'zh-CN')

    def test_malformed_card_id_is_a_validation_error(self):
        for invalid in (None, 1, {}, [], ''):
            for operation in (self.app.get, self.app.start, lambda cid: self.app.feedback(cid, 'liked')):
                with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                    operation(invalid)


if __name__ == '__main__':
    unittest.main()
