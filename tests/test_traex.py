"""TraeX parity: real process boundaries, configuration, discovery and histories."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from tide.app.diagnostics import doctor
from tide.app.installation import default_skills
from tide.core.clients import trae_home, traex_home, traex_executable
from tide.core.providers import ModelClient, detect_provider
from tide.core.settings import SettingsStore, validate_settings
from tide.sessions.remote_sessions import reader_program, REMOTE_SOURCES
from tide.sessions.session_parser import parse_session
from tide.sessions.session_store import SessionStore


def transcript(sid='test-thread', cwd='/project'):
    rows = [
        {'type':'session_meta', 'payload':{'id':sid, 'cwd':cwd, 'originator':'traex-tui'}},
        {'type':'turn_context', 'payload':{'model':'fixture'}},
        {'type':'response_item', 'payload':{'type':'message','role':'user','content':[{'type':'input_text','text':'Investigate how database indexing affects query latency.'}]}},
        {'type':'response_item', 'payload':{'type':'message','role':'assistant','channel':'analysis','content':[{'type':'output_text','text':'private reasoning'}]}},
        {'type':'response_item', 'payload':{'type':'message','role':'assistant','channel':'final','content':[{'type':'output_text','text':'Compare indexed and unindexed queries.'}]}},
        {'type':'event_msg','payload':{'type':'agent_message','message':'duplicate legacy reply'}},
    ]
    return '\n'.join(json.dumps(row) for row in rows).encode()


class TraeXTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='tide-traex-test-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_client_home_overrides_are_distinct(self):
        with patch.dict(os.environ, {'TRAE_HOME':str(self.root/'resources'), 'TRAECLI_HOME':str(self.root/'runtime')}):
            self.assertEqual(trae_home(), self.root/'resources')
            self.assertEqual(traex_home(), self.root/'runtime')
        with patch.dict(os.environ, {'TRAE_HOME':str(self.root)}, clear=True):
            self.assertEqual(traex_home(), self.root/'cli')

    def test_executable_prefers_traex_and_never_editor_launcher(self):
        with patch('shutil.which', side_effect=lambda name: '/bin/'+name if name in ('traex','traecli','trae') else None) as which:
            self.assertEqual(traex_executable({}), '/bin/traex')
            self.assertNotIn(unittest.mock.call('trae'), which.call_args_list)
        with patch('shutil.which', side_effect=lambda name: '/bin/'+name if name == 'trae' else None):
            self.assertIsNone(traex_executable({}))
        with patch('shutil.which', return_value=None) as which:
            self.assertIsNone(traex_executable({'traexExecutable':'/missing/custom'}))
            which.assert_called_once_with('/missing/custom')

    def test_first_run_works_without_codex_and_preserves_explicit_provider(self):
        with patch('shutil.which', side_effect=lambda name: '/bin/traex' if name == 'traex' else None):
            store = SettingsStore(self.root)
            self.assertEqual(store.get()['provider'], 'traex')
            store.update({'provider':'codex'})
            self.assertEqual(store.get()['provider'], 'codex')
        self.assertEqual(validate_settings({'provider':'traex'})['provider'], 'traex')
        for value in ('bad\x00path', 123, 'x'*2049):
            with self.assertRaises(ValueError): validate_settings({'traexExecutable':value})

    def test_upgrade_offers_new_sources_once_then_respects_opt_out(self):
        cfg = validate_settings({'sources':['Codex'], 'offeredSources':['Codex','Claude Code','Cursor']})
        self.assertEqual(cfg['sources'], ['Codex','Trae','TraeX'])
        cfg['sources'] = ['Codex']
        self.assertEqual(validate_settings(cfg)['sources'], ['Codex'])

    def test_shared_skill_destination_honors_trae_home_without_cli_runtime_copy(self):
        with patch.dict(os.environ, {'TRAE_HOME':str(self.root/'trae'), 'TRAECLI_HOME':str(self.root/'runtime')}):
            destinations = default_skills()
        self.assertIn(self.root/'trae/skills/tide', destinations)
        self.assertNotIn(self.root/'runtime/skills/tide', destinations)

    def test_native_import_preserves_identity_and_removes_private_and_duplicate_text(self):
        item = parse_session(io.BytesIO(transcript()))
        self.assertEqual(item['source'], 'TraeX')
        self.assertEqual(item['model'], 'fixture')
        self.assertEqual(item['messageCount'], 2)
        self.assertNotIn('private reasoning', json.dumps(item))
        self.assertNotIn('duplicate legacy reply', json.dumps(item))
        codex = parse_session(io.BytesIO(transcript()), 'Codex')
        self.assertNotEqual(item['id'], codex['id'])
        self.assertIsNone(parse_session(io.BytesIO(transcript(cwd='/tmp/tide-internal-test'))))

    def test_mutation_journal_preserves_real_turns_through_compaction(self):
        def message(text, mid, created, kind='user.text', role='user', channel=None):
            return {'type':'message','id':mid,'role':role,'channel':channel,
                    'content':[{'type':'input_text','text':text}],
                    'internal_chat_message_metadata_passthrough':{'create_time':created,
                        'turn_id':'turn', 'content_item_kinds':[kind]}}
        first = message('Compare supervised fine tuning and reinforcement learning.', 'original', 1794326400)
        newer = message('How does reward design affect generalization?', 'newer', 1794412800)
        rows = [{'type':'session_meta','payload':{'id':'journal','originator':'traex-tui','cwd':'/project'}}]
        for operation, items in [('append',[first, message('Hidden reasoning','reason',1794326401,role='assistant',channel='analysis')]),
                                 ('replace',[{**first,'id':'rewritten'}, message('Fabricated hobby summary','summary',1794412801,'compaction.summary')]),
                                 ('append',[newer, message('Goal reminder','goal',1794412802,'goal.internal_context')])]:
            rows.append({'type':'history_mutation','timestamp':'2026-11-11T12:00:00Z',
                         'payload':{'operation':operation,'items':items}})
        data = '\n'.join(map(json.dumps,rows)).encode()
        parsed = parse_session(io.BytesIO(data), complete=True)
        self.assertEqual(parsed['source'],'TraeX')
        self.assertEqual(parsed['messageCount'],2)
        self.assertEqual([m['text'] for m in parsed['messages']], [first['content'][0]['text'],newer['content'][0]['text']])
        self.assertNotEqual(parsed['messages'][0]['timestamp'], rows[1]['timestamp'])
        self.assertEqual(parse_session(io.BytesIO(data),'Codex')['messages'],parsed['messages'])
        self.assertEqual(parse_session(io.BytesIO(data),updated='2030-01-01T00:00:00Z')['updated'],
                         parsed['messages'][-1]['timestamp'])
        # Snapshot-only exports still recover evidenced user turns.
        snapshot = '\n'.join(map(json.dumps,[rows[0],rows[2]])).encode()
        self.assertEqual(parse_session(io.BytesIO(snapshot))['messageCount'],1)

    def test_empty_format_is_visible_and_not_confused_with_excluded_sessions(self):
        root = self.root/'sessions'; root.mkdir()
        (root/'unknown.jsonl').write_text(json.dumps({'type':'future_format','payload':{'text':'unrecognized'}}))
        (root/'internal.jsonl').write_bytes(transcript(cwd='/tmp/tide-internal-test'))
        store = SessionStore(roots={'TraeX':root})
        for _ in range(2):
            status = store.scan(120)['providers'][0]
            self.assertEqual((status['found'],status['loaded'],status['errors']), (2,0,0))
            self.assertEqual((status['emptyOrUnsupported'],status['excluded']), (1,1))

    def test_remote_empty_parse_is_retried_after_format_upgrade(self):
        from tide.sessions.remote_sessions import current
        from tide.sessions.remote_reader import SNAPSHOT_FORMAT
        self.assertFalse(current({'item':None,'signature':[1,2]}))
        self.assertTrue(current({'item':None,'signature':[1,2],'format':SNAPSHOT_FORMAT}))

    def test_local_index_titles_full_context_source_scope_and_symlink_exclusion(self):
        sessions = self.root/'cli/sessions'; sessions.mkdir(parents=True)
        path = sessions/'rollout-test.jsonl'; path.write_bytes(transcript())
        (sessions.parent/'session_index.jsonl').write_text(json.dumps({'id':'test-thread','thread_name':'Index title'})+'\n')
        outside = self.root/'outside.jsonl'; outside.write_bytes(transcript('outside'))
        if os.name != 'nt': (sessions/'linked.jsonl').symlink_to(outside)
        cfg = SettingsStore(self.root/'data')
        cfg.update({'sources':['TraeX']})
        store = SessionStore(roots={'TraeX':sessions}, settings=cfg, directory=self.root/'data')
        result = store.scan(24)
        self.assertEqual(len(result['sessions']), 1)
        self.assertEqual(result['sessions'][0]['title'], 'Index title')
        self.assertEqual(len(store.details[result['sessions'][0]['id']]['messages']), 2)
        cfg.update({'sources':[]})
        with patch('tide.sessions.session_store.session_files', side_effect=AssertionError('Disabled source read')):
            self.assertEqual(store.scan(24)['sessions'], [])

    def test_remote_reader_uses_traex_runtime_and_source(self):
        sessions = self.root/'runtime/sessions'; sessions.mkdir(parents=True)
        (sessions/'rollout-test.jsonl').write_bytes(transcript())
        env = {**os.environ, 'TRAECLI_HOME':str(sessions.parent), 'CODEX_HOME':str(self.root/'absent')}
        result = subprocess.run([sys.executable,'-c',reader_program()], input=json.dumps({'source':'TraeX'}),
                                capture_output=True, text=True, env=env, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout.split('TIDE_REMOTE_V1 ')[-1])
        self.assertEqual(payload['changed'][0]['item']['source'], 'TraeX')
        self.assertIn('TraeX', REMOTE_SOURCES)

    def test_generation_and_search_dispatch_do_not_call_codex(self):
        client = ModelClient(validate_settings({'provider':'traex'}))
        with patch.object(client,'_traex',return_value=({'ok':True},'traex-model',{})) as run, \
                patch.object(client,'_codex',side_effect=AssertionError('Unexpected Codex')):
            self.assertEqual(client('prompt',{},'topics')[0], {'ok':True})
            client._generate_cli('search',{},search=True)
            self.assertTrue(run.call_args.kwargs['search'])
        self.assertEqual(client.calls[0]['model'], 'traex-model')

    def test_doctor_checks_selected_backend_and_keeps_probe_explicit(self):
        store = SettingsStore(self.root); store.update({'provider':'traex'})
        with patch('tide.app.diagnostics.cli_capabilities', return_value={'installed':True,'compatible':True}) as check, \
                patch('tide.app.diagnostics.ModelClient') as client:
            result = doctor(self.root,self.root)
            self.assertEqual(result['provider'], 'traex')
            self.assertEqual(result['generationReady'], 'not_verified')
            self.assertEqual(result['searchReady'], 'not_verified')
            check.assert_called_once_with(store.get(), 'traex')
            client.assert_not_called()

    def test_detection_exposes_both_clients_without_persisting_auth(self):
        with patch('tide.core.providers.codex_executable',return_value=None), \
                patch('tide.core.providers.traex_executable',return_value='/bin/traex'), \
                patch('tide.core.providers.subprocess.run',return_value=subprocess.CompletedProcess([],0)) as run:
            result = detect_provider(validate_settings({'provider':'traex'}))
            self.assertTrue(result['traexLoggedIn'])
            self.assertFalse(result['codexInstalled'])
            self.assertEqual(run.call_args.args[0], ['/bin/traex','login','status'])

    def test_incomplete_search_group_is_not_recorded_as_completed(self):
        from tide.sources.search_workers import search_public
        client = ModelClient(validate_settings({'provider':'traex'}))
        with patch.object(ModelClient, '_traex', return_value=({'results':[], 'searchCount':1,
                          'queries':['site:example.org topic one']}, 'fixture', {})):
            report = search_public(client, ['site:example.org topic one', 'site:example.org topic two'])
        self.assertEqual(report['completedQueries'], [])
        self.assertEqual(report['workers'][0]['status'], 'failed')
