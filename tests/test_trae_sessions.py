"""Desktop cache parsing and selected-client handoff contracts."""
import json
import os
from pathlib import Path
import shlex
import sqlite3
import tempfile
import subprocess
import sys
import unittest
from contextlib import closing
from unittest.mock import patch

from tide.core.handoff import handoff_pack
from tide.core.settings import SettingsStore
from tide.sessions.session_context import SessionContext
from tide.sessions.session_store import SessionStore
from tide.sessions.trae_sessions import collect_desktop, desktop_session, desktop_roots


class TraeDesktopTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.desktop = self.root/'Trae CN'
        self.path = self.desktop/'User/workspaceStorage/workspace/state.vscdb'
        self.path.parent.mkdir(parents=True)
        (self.path.parent/'workspace.json').write_text(json.dumps({'folder':self.root.as_uri()}))
        self.session = {'sessionId':'desktop-1','title':'Database indexing','updatedAt':1794000000000,
                        'messages':[{'role':'user','content':'Explain how indexes improve queries.', 'timestamp':1793999990000,
                                     'modelInfo':{'ak':'credential-must-never-leak','display_model_name':'Fixture'}},
                                    {'role':'assistant','content':'Indexes avoid full scans.',
                                     'agentTaskContent':{'proposalReasoningContent':'private reasoning', 'params':{'secret':'tool output'}}}],
                        'hasMore':True}
        self.write([self.session])

    def write(self, sessions):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS ItemTable (key TEXT PRIMARY KEY, value TEXT)')
            db.execute('INSERT OR REPLACE INTO ItemTable VALUES (?,?)',
                       ('memento/icube-ai-agent-storage',json.dumps({'list':sessions})))

    def test_real_sqlite_read_preserves_messages_and_redacts_unrelated_fields(self):
        before = self.path.read_bytes()
        items, provider = collect_desktop(24,[self.desktop])
        self.assertEqual(self.path.read_bytes(),before)
        self.assertEqual(len(items),1)
        item=items[0]
        self.assertEqual(item['source'],'Trae')
        self.assertEqual(item['cwd'],str(self.root))
        self.assertEqual(item['messageCount'],2)
        self.assertEqual(item['updated'],'2026-11-06T21:20:00+00:00')
        self.assertTrue(item['limited'])
        self.assertEqual(provider['status'],'partial')
        self.assertEqual(item['historyCoverage'],'desktop_cache')
        for private in ('credential-must-never-leak','private reasoning','tool output'):
            self.assertNotIn(private,json.dumps(item))

    def test_multiple_sessions_are_archived_and_source_switch_prevents_reads(self):
        self.write([self.session,{**self.session,'sessionId':'desktop-2','title':'Other'}])
        cfg=SettingsStore(self.root/'data');cfg.update({'sources':['Trae']})
        store=SessionStore(roots={'Trae':self.desktop},settings=cfg,directory=self.root/'context')
        result=store.scan(24)
        self.assertEqual(len(result['sessions']),2)
        context=SessionContext(self.root/'context')
        for row in result['sessions']:
            archived=context.source(row['id'])
            self.assertEqual(len(archived['messages']),2)
            self.assertTrue(archived['contextVersion'])
        cfg.update({'sources':[]})
        with patch('tide.sessions.trae_sessions.collect_desktop',side_effect=AssertionError('disabled read')):
            self.assertEqual(store.scan(24)['sessions'],[])

    def test_bad_database_and_empty_cache_report_coverage_without_inventing_messages(self):
        self.path.write_bytes(b'encrypted database fixture')
        items,p=collect_desktop(24,[self.desktop])
        self.assertEqual(items,[])
        self.assertEqual(p['errors'],1)
        self.assertEqual(p['status'],'unavailable')
        self.assertIsNone(desktop_session({'sessionId':'empty','messages':[]},''))
        self.assertIsNone(desktop_session({'sessionId':'bad','messages':'x'},''))

    def test_recent_empty_workspaces_do_not_hide_real_sessions_and_limit_is_by_session(self):
        self.write([self.session,{**self.session,'sessionId':'second'}])
        empty=self.desktop/'User/workspaceStorage/new/state.vscdb';empty.parent.mkdir()
        with closing(sqlite3.connect(empty)) as db, db:db.execute('CREATE TABLE ItemTable (key TEXT,value TEXT)')
        items,p=collect_desktop(1,[self.desktop])
        self.assertEqual(len(items),1)
        self.assertEqual(p['scanned'],2)
        self.assertTrue(p['sessionHasMore'])

    @unittest.skipIf(os.name=='nt','symlink permission depends on Windows host')
    def test_symlinked_workspace_is_not_read(self):
        outside=self.root/'other';self.path.parent.rename(outside)
        self.path.parent.symlink_to(outside,target_is_directory=True)
        self.assertEqual(collect_desktop(24,[self.desktop])[0],[])

    def test_remote_desktop_uses_the_same_reader_and_incremental_manifest(self):
        from tide.sessions.remote_sessions import reader_program
        env={**os.environ,'TRAE_USER_DATA_DIR':str(self.desktop)}
        def read(known):
            result=subprocess.run([sys.executable,'-c',reader_program()],input=json.dumps({'source':'Trae','limit':24,'known':known}),
                                  text=True,capture_output=True,env=env,timeout=15)
            self.assertEqual(result.returncode,0,result.stderr)
            return json.loads(result.stdout.split('TIDE_REMOTE_V1 ')[-1])
        result=read({})
        self.assertEqual(result['changed'][0]['item']['source'],'Trae')
        known={row['name']:row['signature'] for row in result['manifest']}
        self.assertEqual(read(known)['changed'],[])

    def test_custom_desktop_location(self):
        with patch.dict(os.environ,{'TRAE_USER_DATA_DIR':str(self.desktop)}):
            self.assertEqual(desktop_roots(),[self.desktop])

    def test_stale_snapshot_cannot_replace_newer_archive_and_coverage_stays_partial(self):
        context = SessionContext(self.root/'context')
        old = desktop_session(self.session, str(self.root))
        newer = {**old, 'updated':'2026-11-11T00:00:00+00:00'}
        saved = context.ingest(newer)
        self.assertEqual(context.ingest(old)['updated'], newer['updated'])
        self.assertEqual(context.source(saved['id'])['updated'], newer['updated'])
        cfg = SettingsStore(self.root/'data').get()
        cached = context.cached(saved, cfg)
        self.assertFalse(cached['coverage']['complete'])
        self.assertTrue(cached['coverage']['sourceLimited'])

    @unittest.skipIf(os.name=='nt','symlink permission depends on Windows host')
    def test_workspace_metadata_cannot_follow_a_symlink(self):
        from tide.sessions.trae_sessions import desktop_workspace
        metadata = self.path.parent/'workspace.json'
        metadata.unlink()
        other = self.root/'outside.json'
        other.write_text(json.dumps({'folder':'file:///private/project'}))
        metadata.symlink_to(other)
        self.assertEqual(desktop_workspace(self.path), '')


class ClientHandoffTests(unittest.TestCase):
    def test_web_followup_is_portable_text_not_agent_routing(self):
        for provider in ('codex', 'traex', 'api'):
            pack = handoff_pack("Explain this\n$(no command)", '/work folder', {'provider':provider})
            self.assertEqual(pack['prompt'], "Explain this\n$(no command)")
            self.assertEqual(pack['path'], '/work folder')
            self.assertEqual(pack['url'], '')
            self.assertNotIn('command', pack)
            self.assertNotIn('client', pack)

    def test_web_has_no_agent_selection_even_with_legacy_settings(self):
        from tide.core.settings import validate_settings
        self.assertNotIn('handoffClient', validate_settings({'handoffClient':'traex'}))
