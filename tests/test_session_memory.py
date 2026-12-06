import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from tide.core.settings import DEFAULTS
from tide.sessions.session_context import SessionContext, chunks, identify
from tide.sessions.session_memory import attach, analysis_messages, entry, stamp
from tide.sessions.user_understanding import build


class SessionMemoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.home = self.root / 'host'
        self.home.mkdir()
        self.memory = SessionContext(self.root / 'tide-context')
        self.time = '2026-11-10T10:00:00+00:00'

    def source(self, agent='Codex', sid='one'):
        return identify({'id': 'session-' + sid, 'sessionId': sid, 'source': agent,
                         'title': 'Research', 'cwd': str(self.root / 'project'), 'updated': self.time,
                         'messages': [
                             {'role': 'user', 'text': 'I want to compare model routing methods. ' * 500,
                              'timestamp': '2026-11-09T10:00:00+00:00', 'sourceMessageId': 'original-1'},
                             {'role': 'assistant', 'text': 'Detailed explanation. ' * 500,
                              'timestamp': '2026-11-09T11:00:00+00:00', 'sourceMessageId': 'original-2'}]})

    def database(self, version=1, sid='one', text='User is researching model routing.', at=None, generated=None):
        path = self.home / ('memories_1.sqlite' if version == 1 else 'memories_v2_1.sqlite')
        with closing(sqlite3.connect(path)) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS stage1_outputs (thread_id TEXT PRIMARY KEY, rollout_summary TEXT, '
                       'source_updated_at INTEGER, generated_at INTEGER)')
            db.execute('INSERT OR REPLACE INTO stage1_outputs VALUES (?,?,?,?)',
                       (sid, text, stamp(at or self.time), stamp(generated or self.time)))
        return path

    def load(self, source=None):
        source = source or self.source()
        return attach([source], {source['source']: self.home / 'sessions'})[0]

    @staticmethod
    def model(prompt, schema, stage):
        payload = json.loads(prompt.split('\n')[-1])
        return {'chunks': [{'chunkId': c['chunkId'], 'observations': [
            {'kind': 'interest', 'subject': 'Model routing', 'text': 'Compare routing mechanisms.',
             'keywords': ['model routing'], 'level': 'unknown', 'searchEligible': True,
             'searchPlan': {'domain': 'LLM', 'topic': 'model routing', 'focus': ''}, 'action': None,
             'evidence': [{'messageId': c['messages'][0]['messageId']}]}]} for c in payload['chunks']]}, 'test'

    def test_v1_v2_selection_by_source_coverage_then_generation_not_version(self):
        self.database(1, text='Newer v1', at='2026-11-11T00:00:00Z')
        self.database(2, text='Older v2', generated='2026-11-12T00:00:00Z')
        source = self.load()
        self.assertEqual(source['memoryInputs'][0]['text'], 'Newer v1')
        self.assertEqual(len(source['memoryInputs']), 1)
        self.database(2, text='New v2', at='2026-11-11T00:00:00Z', generated='2026-11-12T00:00:00Z')
        self.assertEqual(self.load()['memoryInputs'][0]['text'], 'New v2')

    def test_all_hosts_missing_memory_preserve_raw(self):
        for agent in ('Codex', 'TraeX', 'Trae', 'Cursor'):
            source = self.source(agent)
            loaded = self.load(source)
            self.assertNotIn('memoryInputs', loaded)
            self.assertEqual(chunks(source), chunks(loaded))

    def test_cli_summary_reduces_input_and_reuses_across_execution_hosts(self):
        self.database()
        for agent in ('Codex', 'TraeX'):
            source = self.load(self.source(agent))
            self.assertEqual(source['messages'], self.source(agent)['messages'])
            self.assertEqual(source['contextVersion'], self.source(agent)['contextVersion'])
            self.assertLess(len(chunks(source)), len(chunks(self.source(agent))))
            report = self.memory.analyze([source], DEFAULTS, self.model)
            self.assertEqual(report['errors'], [])
            self.assertEqual(report['calls'], 1)
            obs = self.memory.cached(source, DEFAULTS)['observations'][0]
            self.assertEqual(obs['evidence'][0]['role'], 'summary')
            self.assertEqual(obs['evidence'][0]['provenance']['agent'], agent)
            self.assertTrue(obs['derivedFromMemory'])
            no_call = lambda *a, **k: self.fail('cached memory was analyzed again')
            self.assertEqual(self.memory.analyze([source], {**DEFAULTS, 'provider': 'traex'}, no_call)['calls'], 0)
            product = build(self.memory, [source], DEFAULTS, 'scope')
            self.assertEqual(product['items'][0]['supportCount'], 1)
            view = self.memory.view(source, DEFAULTS)
            self.assertEqual(view['messages'][0]['role'], 'summary')
            self.assertIn('provenance', view['messages'][0])

    def test_new_messages_unknown_timestamps_and_boundary_are_kept(self):
        self.database()
        source = self.source()
        tail = [{'role': 'user', 'text': 'Cancel routing; study bird navigation instead.', 'timestamp': self.time},
                {'role': 'user', 'text': 'An undated correction.', 'timestamp': ''},
                {'role': 'user', 'text': 'Latest request.', 'timestamp': '2026-11-11T00:00:00Z'}]
        source = identify({**source, 'messages': source['messages'] + tail})
        loaded = self.load(source)
        texts = [m['text'] for m in analysis_messages(loaded)]
        for m in tail: self.assertIn(m['text'], texts)
        self.assertNotIn(source['messages'][0]['text'], texts)

    def test_summary_chunk_survives_append_and_update_invalidates_only_summary(self):
        self.database()
        source = self.load()
        self.memory.analyze([source], DEFAULTS, self.model)
        old = chunks(source)[0]['chunkId']
        new = self.load(identify({**self.source(), 'messages': self.source()['messages'] + [
            {'role': 'user', 'text': 'New topic.', 'timestamp': '2026-11-11T00:00:00Z'}]}))
        self.assertEqual(chunks(new)[0]['chunkId'], old)
        self.assertEqual(self.memory.analyze([new], DEFAULTS, self.model)['analyzed'], 1)
        self.database(text='User now studies bird navigation.')
        self.assertNotEqual(chunks(self.load())[0]['chunkId'], old)

    def test_corrupt_database_markdown_fallback_and_unknown_coverage(self):
        (self.home / 'memories_1.sqlite').write_bytes(b'not a database')
        folder = self.home / 'memories/rollout_summaries'
        folder.mkdir(parents=True)
        path = folder / 'session.md'
        path.write_text('thread_id: one\nupdated_at: unknown\ncwd: ' + str(self.root / 'project') +
                        '\n\nUser studies models.', encoding='utf-8')
        source = self.load()
        self.assertEqual(len(analysis_messages(source)), len(source['messages']) + 1)
        self.assertEqual(source['memoryInputs'][0]['provenance']['path'], str(path))
        path.write_text('thread_id: other\n\nWrong session')
        self.assertNotIn('memoryInputs', self.load())

    def test_symlink_and_project_mismatch_are_not_read(self):
        folder = self.home / 'memories/rollout_summaries'
        folder.mkdir(parents=True)
        outside = self.root / 'outside.md'
        outside.write_text('thread_id: one\n\nExternal data')
        (folder / 'link.md').symlink_to(outside)
        (folder / 'wrong.md').write_text('thread_id: one\ncwd: /different-project\n\nWrong context')
        self.assertNotIn('memoryInputs', self.load())

    def test_desktop_per_message_coverage_does_not_use_summary_wall_clock(self):
        root = self.root / 'desktop-memory'
        folder = root / 'projects/project/20261110'
        folder.mkdir(parents=True)
        (folder / 'session_memory_one.jsonl').write_text(json.dumps({
            'intent': 'Compare model routing methods', 'message_id': 'original-1',
            'message_summary_time': '2099-01-01 00:00:00'}) + '\nmalformed\n')
        source = attach([self.source('Trae')], {'Trae': None}, [root])[0]
        messages = analysis_messages(source)
        self.assertEqual([m['role'] for m in messages], ['summary', 'assistant'])
        self.assertEqual(messages[0]['position'], 0)
        self.assertEqual(messages[0]['provenance']['originalMessageId'], 'original-1')
        self.assertEqual(messages[0]['timestamp'], '2026-11-09T10:00:00+00:00')

    def test_desktop_topics_fallback_keeps_raw_and_latest_snapshot(self):
        root = self.root / 'desktop-memory'
        folder = root / 'projects/project/20261110'
        folder.mkdir(parents=True)
        (folder / 'topics.md').write_text('[session_id: one | topic_summary_time: 2026-11-10 10:00:00]First\n'
                                        '[session_id: one | topic_summary_time: 2026-11-10 11:00:00]Second\n'
                                        '[session_id: other | topic_summary_time: 2026-11-10 12:00:00]Other')
        source = attach([self.source('Trae')], {'Trae': None}, [root])[0]
        self.assertEqual(source['memoryInputs'][0]['text'], 'Second')
        self.assertEqual(len(analysis_messages(source)), 3)

    def test_evidence_cannot_cross_sessions_or_invent_source_metadata(self):
        self.database()
        source = self.load()
        chunk = chunks(source)[0]
        raw, _ = self.model('\n' + json.dumps({'chunks': [chunk]}), {}, '')
        obs = raw['chunks'][0]['observations']
        obs[0]['evidence'][0]['provenance'] = {'kind': 'raw_session'}
        checked = self.memory.validate(obs, chunk, source)
        self.assertEqual(checked[0]['evidence'][0]['provenance']['kind'], 'codex_memory_v1')
        obs[0]['evidence'][0]['messageId'] = 'another-session'
        with self.assertRaises(ValueError): self.memory.validate(obs, chunk, source)

    def test_many_summaries_share_one_call_and_empty_results_are_cached(self):
        sources = []
        for i in range(8):
            self.database(sid=str(i))
            sources.append(self.source(sid=str(i)))
        sources = attach(sources, {'Codex': self.home / 'sessions'})
        calls = []
        def empty(prompt, schema, stage):
            cs = json.loads(prompt.split('\n')[-1])['chunks']; calls.append(len(cs))
            return {'chunks': [{'chunkId': c['chunkId'], 'observations': []} for c in cs]}, 'test'
        self.memory.analyze(sources, DEFAULTS, empty, max_calls=1)
        self.assertEqual(calls, [8])
        self.assertEqual(self.memory.analyze(sources, DEFAULTS, self.model)['calls'], 0)

    def test_persisted_provenance_can_be_removed_without_touching_raw_archive(self):
        raw = self.memory.ingest(self.source())
        self.database()
        source = self.load(raw)
        self.memory.save_memory_inputs([source])
        reloaded = SessionContext(self.memory.directory).source(source['id'])
        self.assertEqual(reloaded['memoryInputs'], source['memoryInputs'])
        self.assertEqual(reloaded['messages'], raw['messages'])
        (self.home / 'memories_1.sqlite').unlink()
        self.memory.save_memory_inputs([self.load(raw)])
        self.assertNotIn('memoryInputs', self.memory.source(raw['id']))

    def test_summary_only_discovery_is_scoped_and_never_claims_complete_transcript(self):
        from tide.sessions.session_store import SessionStore
        from tide.sessions.session_scope import allowed
        self.database()
        roots = {'Codex': self.home / 'sessions'}
        store = SessionStore(roots, directory=self.memory.directory)
        result = store.scan(10)
        self.assertEqual(len(result['sessions']), 1)
        source = next(iter(store.details.values()))
        self.assertTrue(source['memoryOnly'])
        self.assertEqual(source['messages'], [])
        self.assertEqual(self.memory.analyze([source], DEFAULTS, self.model)['errors'], [])
        self.assertFalse(self.memory.cached(source, DEFAULTS)['coverage']['complete'])
        req = {'project': str(self.root), 'history': 'project'}
        restricted = SessionStore(roots, accept=lambda s: allowed(s, req, DEFAULTS))
        self.assertEqual(restricted.scan(10)['sessions'], [])
        excluded = str(self.root / 'private')
        class Config:
            def get(self): return {**DEFAULTS, 'excludedProjects': [excluded]}
        self.assertEqual(SessionStore(roots, settings=Config()).scan(10)['sessions'], [])

    def test_desktop_memory_without_readable_desktop_database(self):
        from tide.sessions.session_store import SessionStore
        root = self.root / 'desktop-memory'
        folder = root / 'projects/project/20261110'
        folder.mkdir(parents=True)
        (folder / 'session_memory_one.jsonl').write_text(json.dumps({'intent': 'User studies navigation', 'message_id': 'one'}))
        with patch('tide.sessions.session_memory.desktop_locations', return_value=[root]), \
                patch('tide.sessions.trae_sessions.collect_desktop', return_value=([], {'source': 'Trae'})):
            store = SessionStore({'Trae': None}, directory=self.memory.directory)
            self.assertEqual(len(store.scan(10)['sessions']), 1)
            source = next(iter(store.details.values()))
            self.assertEqual(source['memoryInputs'][0]['provenance']['kind'], 'trae_session_memory')
            self.assertEqual(source['cwd'], '')

    def test_remote_session_cannot_pick_up_local_summary_even_with_same_id(self):
        self.database()
        source = self.load({**self.source(), 'remote': True})
        self.assertNotIn('memoryInputs', source)

    def test_corrupt_schema_is_optional_and_active_wal_updates_are_visible(self):
        path = self.database()
        with closing(sqlite3.connect(path)) as db, db:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute("UPDATE stage1_outputs SET rollout_summary='Fresh summary'")
            db.commit()
            self.assertEqual(self.load()['memoryInputs'][0]['text'], 'Fresh summary')
            db.execute('ALTER TABLE stage1_outputs RENAME TO unsupported_format')
        self.assertNotIn('memoryInputs', self.load())

    def test_internal_session_cannot_reappear_through_summary_only_discovery(self):
        from tide.sessions.session_store import SessionStore
        self.database()
        raw = self.home / 'sessions'
        raw.mkdir()
        (raw / 'one.jsonl').write_text(json.dumps({'type': 'session_meta', 'payload': {
            'id': 'one', 'cwd': '/tmp/tide-internal-generation'}}))
        self.assertEqual(SessionStore({'Codex': raw}).scan(10)['sessions'], [])

    def test_summary_task_evidence_is_deliverable_without_forged_user_quote(self):
        from tide.todos.todo_generation import apply_events
        from tide.todos.todo_store import ready_items
        self.database(text='User explicitly requested a benchmark report; it remains open.')
        source = self.load()
        m = {**analysis_messages(source)[0], 'id': analysis_messages(source)[0]['messageId']}
        now = stamp(self.time) + 1
        event = {'targetId': '', 'subject': 'Benchmark report', 'title': 'Write benchmark report',
                 'summary': 'User requested a benchmark report.', 'nextStep': 'Run the existing benchmark.',
                 'status': 'open', 'certainty': 'confirmed', 'kind': 'intent', 'condition': '', 'notBefore': '',
                 'evidence': [{'messageId': m['id'], 'quote': m['text']}]}
        state = {}
        self.assertEqual(apply_events(state, {'scope': 's', 'request': {}}, source, [m], [event], now), (1, 0))
        item = next(iter(state['todos'].values()))
        self.assertFalse(item['userIntent'])
        self.assertTrue(item['summaryIntent'])
        self.assertEqual(item['intentEvidence'][0]['role'], 'summary')
        item['checkedAt'] = now
        self.assertEqual(len(ready_items(state, 's', now)), 1)
        event.update(status='done', kind='resolved', targetId=item['id'])
        self.assertEqual(apply_events(state, {'scope': 's', 'request': {}}, source, [m], [event], now+1), (1, 0))
        self.assertEqual(item['certainty'], 'reported')


if __name__ == '__main__': unittest.main()
