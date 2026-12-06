"""Skill hosts survive detached jobs without becoming global configuration."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tide.app.application import Application
from tide.core.clients import execution_context, execution_settings
from tide.core.providers import ModelClient
from tide.core.settings import SettingsStore, write_json
from tide.core.feed_request import receipt_key

ROOT = Path(__file__).resolve().parents[1]


class ExecutionContextTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.app = Application(self.root)
        self.app.settings.update({'provider':'codex', 'model':'codex-only', 'searchModel':'codex-search'})
        self.raw = {'history':'off', 'external':'off', 'language':'en', 'types':['knowledge']}

    def test_host_wins_over_installed_clients_without_changing_sources_or_settings(self):
        before = self.app.settings.get()
        with patch('shutil.which', return_value='/both/installed'):
            for agent, backend in [('codex','codex'), ('trae','traex'), ('traex','traex')]:
                request = self.app.request({**self.raw, 'agent':agent})
                cfg = execution_settings(before, request)
                self.assertEqual(cfg['provider'], backend)
                self.assertEqual(cfg['sources'], before['sources'])
                self.assertIsNone(request['sources'])
                self.assertEqual(cfg['model'], 'codex-only' if backend == 'codex' else '')
                self.assertEqual(cfg['searchModel'], 'codex-search' if backend == 'codex' else '')
        self.assertEqual(self.app.settings.get(), before)

    def test_unknown_host_and_forged_persisted_context_are_rejected(self):
        for raw in ({'agent':'cursor'}, {'execution':{'agent':'trae','provider':'codex'}},
                    {'execution':{}}, {'execution':'traex'}):
            with self.assertRaises(ValueError): self.app.request(raw)

    def test_no_host_preserves_explicit_api_configuration(self):
        self.app.settings.update({'provider':'api'})
        cfg = self.app.settings.get()
        self.assertEqual(execution_settings(cfg, self.app.request(self.raw)), cfg)
        self.assertEqual(execution_settings(cfg, self.app.request({'agent':'trae'}))['provider'], 'traex')

    def test_stock_and_delivery_identity_are_shared_across_hosts(self):
        requests = [self.app.request({**self.raw, 'agent':host}) for host in ('codex','trae','traex')]
        self.assertEqual(len({self.app.feed.scope(r) for r in requests}), 1)
        self.assertEqual(len({receipt_key(r, 5) for r in requests}), 1)

    def test_codex_stock_is_served_in_traex_without_regeneration_or_duplicate_delivery(self):
        from tide.recommendation.quality.evidence_quality import content_key
        scope = self.app.feed.scope(self.app.request(self.raw))
        cards = []
        for i, title in enumerate(('Ocean tides', 'Bread fermentation', 'Bird navigation', 'Camera exposure')):
            card = {'id':'idea-'+f'{i+1:024x}', 'title':title, 'hook':title+' explained with concrete examples.',
                    'category':str(i), 'direction':'自由探索', 'references':[], 'language':'en',
                    'createdAt':'2026-11-11T00:00:00Z', 'cacheScope':scope, 'validUntil':time.time()+3600,
                    'presentation':title, 'externalReferences':[{'web_id':'web-'+str(i),
                        'url':'https://example.org/'+str(i), 'title':title, 'source':'fixture', 'seed':False}]}
            card['evidenceSupport'] = {'version':1,'reason':'Verified fixture','contentKey':content_key(card)}
            cards.append(card)
        state = self.app.feed.state(); state['cards'] = cards; self.app.feed.save(state)
        with patch.object(ModelClient, '__call__', side_effect=AssertionError('Unexpected generation')), \
                patch.object(ModelClient, 'require_cli', side_effect=AssertionError('Unexpected prerequisite probe')), \
                patch('tide.sessions.session_store.SessionStore.scan', side_effect=AssertionError('Unexpected scan')):
            first = self.app.recommend({**self.raw,'count':2,'agent':'codex'}, 'same-receipt', refill=False)
            replay = self.app.recommend({**self.raw,'count':2,'agent':'traex'}, 'same-receipt', refill=False)
            second = self.app.recommend({**self.raw,'count':2,'agent':'traex'}, refill=False)
            self.assertEqual(first['cards'], replay['cards'])
            self.assertEqual(len(first['cards']), 2)
            self.assertEqual(len(second['cards']), 2)
            self.assertFalse({c['id'] for c in first['cards']} & {c['id'] for c in second['cards']})
            chosen = first['cards'][0]['id']
            self.assertEqual(self.app.get(chosen)['id'], chosen)
            self.app.feedback(chosen, 'liked')
            self.assertEqual(self.app.get(chosen)['feedback'], 'saved')

    def test_active_job_keeps_original_host_but_failed_backend_does_not_block_new_host(self):
        launch = lambda _: SimpleNamespace(pid=os.getpid())
        codex = self.app.request({**self.raw, 'agent':'codex'})
        trae = self.app.request({**self.raw, 'agent':'trae'})
        first = self.app.feed.refill(codex, launch=launch)
        second = self.app.feed.refill(trae, launch=launch)
        self.assertEqual(first['id'], second['id'])
        state = self.app.feed.state()
        job = next(iter(state['jobs'].values()))
        self.assertEqual(job['request']['execution']['agent'], 'codex')
        job.update(status='failed', retryAt=time.time()+300)
        self.app.feed.save(state)
        third = self.app.feed.refill(trae, launch=launch)
        self.assertNotEqual(first['id'], third['id'])
        self.assertEqual(next(iter(self.app.feed.state()['jobs'].values()))['request']['execution']['agent'], 'trae')

    def test_missing_traex_never_falls_back_to_codex(self):
        cfg = execution_settings(self.app.settings.get(), self.app.request({'agent':'trae'}))
        with patch('tide.core.providers.traex_executable', return_value=None), \
                patch('tide.core.providers.codex_executable', side_effect=AssertionError('Codex fallback')):
            with self.assertRaisesRegex(RuntimeError, 'TraeX CLI was not found'):
                ModelClient(cfg)._generate_cli('test', {})

    def test_missing_traex_stops_workers_before_scanning_and_reaches_display(self):
        from tide.app.skill_display import display_result
        request = self.app.request({**self.raw, 'agent':'trae', 'history':'all'})
        launch = lambda _: SimpleNamespace(pid=os.getpid())
        refill = self.app.feed.refill(request, launch=launch)
        todo = self.app.todos.refresh(request, launch=launch)
        with patch('tide.core.providers.traex_executable', return_value=None), \
                patch('tide.sessions.session_store.SessionStore.scan', side_effect=AssertionError('Unexpected scan')):
            self.app.feed.run_job(refill['id'])
            self.app.todos.run_job(todo['id'])
        state = self.app.feed.state()
        for key, display_key in [('jobs','refill'), ('todoJobs','todoRefresh')]:
            job = next(iter(state[key].values()))
            self.assertEqual(job['status'], 'failed')
            self.assertIn('traex login', job['error'])
            for language, expected in [('en','Generating new recommendations requires TraeX'),
                                       ('zh-CN','生成新推荐需要先安装 TraeX')]:
                rendered = display_result({'cards':[], 'requestId':'missing', 'language':language,
                                           display_key:job})['display']
                self.assertIn(expected, rendered)
                self.assertIn('traex login', rendered)

    def test_invalid_configured_traex_path_is_not_reported_as_missing_installation(self):
        cfg = {**self.app.settings.get(), 'provider':'traex', 'traexExecutable':'/missing/traex'}
        with self.assertRaisesRegex(RuntimeError, 'configured TraeX CLI'):
            ModelClient(cfg).require_cli()

    def test_cli_context_is_saved_for_both_detached_job_types(self):
        from tide.app.skill_cli import main
        with patch('tide.feed.skill_cache.FeedStore.launch', return_value=SimpleNamespace(pid=os.getpid())), \
                patch('tide.todos.todo_store.TodoStore.launch', return_value=SimpleNamespace(pid=os.getpid())), \
                patch('sys.stdout'):
            self.assertEqual(main(['--settings-dir',str(self.root),'--data-dir',str(self.root/'skill'),'show','--agent','trae',
                                   '--format','json','--wait','0']), 0)
            self.assertEqual(main(['--settings-dir',str(self.root),'--data-dir',str(self.root/'skill'),'todos','--refresh','--agent','trae']), 0)
        for field in ('jobs','todoJobs'):
            jobs = self.app.feed.state()[field]
            self.assertTrue(jobs)
            for job in jobs.values():
                self.assertEqual(job['request']['execution'], {'agent':'trae','provider':'traex'})

    def test_detached_worker_uses_saved_host_after_settings_change(self):
        # A real separate process claims the actual ledger job. Only the external
        # model transport is a fixture; the request, worker and settings are real.
        request = self.app.request({**self.raw,'agent':'trae'})
        queued = self.app.feed.refill(request, launch=lambda _: SimpleNamespace(pid=os.getpid()))
        self.app.settings.update({'provider':'api', 'model':'api-only'})
        program = '''
import json,sys
from pathlib import Path
from unittest.mock import patch
from tide.app.application import Application
from tide.core.clients import execution_settings
from tide.core.providers import ModelClient
app=Application(Path(sys.argv[1]))
def generate(store,job,scope):
    cfg=execution_settings(app.settings.get(),job['request'])
    with patch.object(ModelClient,'_traex',return_value=({'host':'traex'},'fixture',{})), patch.object(ModelClient,'_codex',side_effect=AssertionError('wrong host')):
        raw,_,_=ModelClient(cfg)._generate_cli('probe',{})
    (app.directory/'executed.json').write_text(json.dumps({'provider':cfg['provider'],'model':cfg['model'],'raw':raw}))
    return {'generated':0,'error':'fixture complete'}
app.feed.run_job(sys.argv[2],generator=generate)
'''
        env = {**os.environ, 'PYTHONPATH':str(ROOT/'src'), 'PYTHONDONTWRITEBYTECODE':'1'}
        result = subprocess.run([sys.executable,'-B','-c',program,str(self.root),queued['id']],
                                env=env, capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        observed = json.loads((self.root/'executed.json').read_text())
        self.assertEqual(observed, {'provider':'traex','model':'','raw':{'host':'traex'}})
        self.assertEqual(self.app.settings.get()['provider'], 'api')

    def test_new_adapter_does_not_require_pipeline_changes(self):
        from tide.core.clients import AGENT_BACKENDS, CLI_BACKENDS
        with patch.dict(AGENT_BACKENDS, {'future':'future'}), \
                patch.dict(CLI_BACKENDS, {'future':{'method':'_future', 'require_each_search':False}}), \
                patch.object(ModelClient, '_future', create=True, return_value=({'ok':True},'future-model',{})):
            cfg = execution_settings(self.app.settings.get(), {'execution':execution_context('future')})
            self.assertEqual(ModelClient(cfg)._generate_cli('prompt', {})[1], 'future-model')

    def test_host_switch_reuses_legacy_understanding_without_model_call(self):
        from tide.sessions.session_context import SessionContext, identify, chunks, digest, ANALYSIS_VERSION, PROMPT, SCHEMA
        memory = SessionContext(self.root/'session-context')
        source = identify({'id':'session-fixture','source':'Codex','title':'Fixture',
                           'messages':[{'role':'user','text':'I enjoy learning about ocean tides.'}]})
        cfg = self.app.settings.get()
        old = digest([ANALYSIS_VERSION, PROMPT, SCHEMA,
                      {k:cfg.get(k) for k in ('provider','model','baseUrl','reasoningEffort','recommendationPreferences')}])
        # A fully analyzed empty observation set is valid and must not be retried.
        with memory.db() as db:
            for chunk in chunks(source):
                db.execute('INSERT INTO analyses VALUES (?,?)', (old+chunk['chunkId'], '[]'))
            db.execute('INSERT INTO understood_work VALUES (?,?)',
                       (old+'work', json.dumps({'namespace':old,'sessionId':source['id'],'updated':'2026-11-11'})))
            for name, date in (('newer','2026-11-12'), ('older','2026-11-10')):
                db.execute('INSERT INTO understood_work VALUES (?,?)',
                           (old+name, json.dumps({'namespace':old,'sessionId':source['id'],'updated':'2026-11-11'})))
                db.execute('INSERT INTO understood_work VALUES (?,?)',
                           (memory.namespace(cfg)+name, json.dumps({'namespace':memory.namespace(cfg),
                            'sessionId':source['id'],'updated':date})))
        for host in ('trae','codex','traex'):
            selected = execution_settings(cfg, self.app.request({'agent':host}))
            def forbidden(*args, **kwargs):
                self.fail('Host switch repeated a completed model call')
            report = memory.analyze([source], selected, forbidden)
            self.assertEqual(report['calls'], 0)
            self.assertTrue(memory.cached(source, selected)['coverage']['complete'])
        with memory.db() as db:
            promoted = json.loads(db.execute('SELECT data FROM understood_work WHERE key=?',
                                             (memory.namespace(cfg)+'work',)).fetchone()[0])
            for name, expected in (('newer','2026-11-12'), ('older','2026-11-11')):
                row = json.loads(db.execute('SELECT data FROM understood_work WHERE key=?',
                                            (memory.namespace(cfg)+name,)).fetchone()[0])
                self.assertEqual(row['updated'], expected)
        self.assertEqual(promoted['namespace'], memory.namespace(cfg))


if __name__ == '__main__':
    unittest.main()
