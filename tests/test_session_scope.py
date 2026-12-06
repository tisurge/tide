"""Common permissions across knowledge, todo and review preparation."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tide.app.application import Application
from tide.sessions.session_scope import allowed, permitted_sources
from tide.core.settings import DEFAULTS


class SessionScopeTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.app=Application(self.root/'data')
        self.request={'project':str(self.root/'project'),'history':'project','external':'off','language':'en'}
        self.source={'id':'session-test','source':'Codex','title':'A report task','project':'project',
            'cwd':str(self.root/'project'),'updated':'2026-10-20T00:00:00Z',
            'messages':[{'role':'user','text':'Please finish the measurements and save them in the report.'}]}

    def test_none_empty_and_subset_sources_have_distinct_meanings(self):
        self.assertEqual(permitted_sources({},DEFAULTS),DEFAULTS['sources'])
        self.assertEqual(permitted_sources({'sources':[]},DEFAULTS),[])
        self.assertEqual(permitted_sources({'sources':['Codex','Codex']},DEFAULTS),['Codex'])
        self.assertFalse(allowed(self.source,{**self.request,'sources':[]},DEFAULTS))
        self.assertFalse(allowed(self.source,{**self.request,'history':'off'},DEFAULTS))
        self.assertTrue(allowed(self.source,self.request,DEFAULTS))

    def test_descendants_and_project_keys_are_excluded_in_every_scope(self):
        source={**self.source,'cwd':str(self.root/'project'/'nested'),'projectKey':'machine-project'}
        for excluded in (str(self.root/'project'),'machine-project','project'):
            cfg={**DEFAULTS,'excludedProjects':[excluded]}
            for history in ('project','all'):
                with self.subTest(excluded=excluded,history=history):
                    self.assertFalse(allowed(source,{**self.request,'history':history},cfg))
        self.assertFalse(allowed({**source,'cwd':str(self.root/'sibling')},self.request,DEFAULTS))

    def test_todo_empty_sources_collects_no_history_or_model_input(self):
        request=self.app.request({**self.request,'types':['todo'],'sources':[]})
        job=self.app.todos.refresh(request,lambda _:SimpleNamespace(pid=os.getpid()))
        collector=SimpleNamespace(details={self.source['id']:self.source},scan=lambda n:{'providers':[]})
        model=lambda *a,**kw:self.fail('empty sources reached model')
        self.app.todos.run_job(job['id'],model=model,collector=collector)
        state=self.app.feed.state()
        self.assertEqual(state.get('todos',{}),{})
        current=next(iter(state['todoJobs'].values()))
        self.assertEqual(current['sessions'],0)
        self.assertEqual(current['calls'],0)


    def test_knowledge_empty_sources_does_not_construct_session_collector(self):
        with patch('tide.sessions.session_store.SessionStore',side_effect=AssertionError('session scan')):
            batch=self.app.feed.prepare(self.root/'project',history='project',external='off',sources=[])
        self.assertEqual(batch['sessions'],[])

    def test_empty_root_mapping_is_not_replaced_with_default_client_directories(self):
        from tide.sessions.session_store import SessionStore
        with patch('tide.sessions.session_store.session_files',side_effect=AssertionError('scanned default history')), \
             patch('tide.sessions.session_store.codex_home',side_effect=AssertionError('read disabled Codex index')):
            collector=SessionStore({})
            self.assertEqual(collector.scan(120)['sessions'],[])
            self.assertEqual(collector.roots,{})

    def test_remote_collection_uses_the_same_source_subset(self):
        from tide.sessions.session_store import SessionStore
        remote=SimpleNamespace(snapshot=lambda cfg,n:{'items':[],'providers':[]})
        seen=[]
        def snapshot(cfg,n):seen.append(cfg['sources']);return {'items':[],'providers':[]}
        remote.snapshot=snapshot
        with patch('tide.sessions.session_store.codex_home',side_effect=AssertionError('read disabled Codex index')):
            collector=SessionStore({'Claude Code':self.root/'missing'},remote,self.app.settings)
            collector.scan(120)
        self.assertEqual(seen,[['Claude Code']])

    def test_local_session_collection_excludes_descendants_and_preserves_explicit_context(self):
        sessions=self.root/'codex';sessions.mkdir()
        def write(name,cwd):
            p=sessions/('rollout-'+name+'.jsonl')
            rows=[{'type':'session_meta','payload':{'id':name,'cwd':str(cwd)}},
                  {'type':'response_item','payload':{'type':'message','role':'user','content':[
                      {'type':'input_text','text':'Please investigate the measurements and explain the remaining questions.'}]}},
                  {'type':'response_item','payload':{'type':'message','role':'assistant','content':[
                      {'type':'output_text','text':'The next step is to inspect the experiment report.'}]}}]
            p.write_text('\n'.join(json.dumps(r) for r in rows))
        write('permitted',self.root/'project');write('excluded',self.root/'project'/'private')
        self.app.settings.set('excludedProjects',[str(self.root/'project'/'private')])
        batch=self.app.feed.prepare(self.root/'project',history='project',external='off',roots={'Codex':sessions},sources=['Codex'])
        self.assertEqual(len(batch['sessions']),1)
        self.assertNotIn('excluded',json.dumps(batch['sessions']))
        from tide.sessions.session_store import SessionStore
        live = SessionStore({'Codex': sessions}, settings=self.app.settings, directory=self.root/'archive')
        self.assertEqual(len(live.scan(10)['sessions']), 1)
        self.app.settings.set('excludedProjects', [])
        self.assertEqual(len(live.scan(10)['sessions']), 2)
        # Current imported evidence is separately supplied, even with local history off.
        batch=self.app.feed.prepare(self.root/'project',history='off',external='off',sources=[],context={'sessions':[{'messages':self.source['messages']}]})
        self.assertEqual(len(batch['sessions']),1)


if __name__=='__main__':unittest.main()
