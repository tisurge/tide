"""Release regressions: readiness, privacy, transport, process budgets and durable reads."""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from tide.app.application import Application
from tide.app.diagnostics import doctor, support_report
from tide.core.settings import DEFAULTS, SettingsStore, write_json
from tide.core.providers import ModelClient
from tide.core.capacity import reserve_call, process_slot
from tide.core.ledger import LedgerStore
from tide.sources.social_discovery import QueryGuard

ROOT=Path(__file__).resolve().parents[1]

class ReleaseReadinessTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)

    def test_doctor_separates_runtime_config_and_provider(self):
        with patch('tide.app.diagnostics.codex_executable',return_value=None):
            r=doctor(self.root,self.root/'skill')
            self.assertTrue(r['cacheReady']);self.assertEqual(r['generationReady'],'unavailable')
            self.assertEqual(r['modelCalls'],0)
            (self.root/'settings.json').write_text('{broken',encoding='utf-8')
            r=doctor(self.root,self.root/'skill')
            self.assertFalse(r['ok']);self.assertFalse(r['configurationReady'])
            self.assertTrue(doctor(self.root,self.root/'skill',runtime_only=True)['ok'])

    def test_live_probe_requires_explicit_flag_and_checks_actual_response(self):
        SettingsStore(self.root).update({'provider':'api','model':'fixture','keyEnv':'TIDE_PROBE_KEY'})
        with patch.dict(os.environ,{'TIDE_PROBE_KEY':'not-a-real-key'}),patch.object(ModelClient,'__call__',return_value=({'ready':True},'fixture')) as model:
            self.assertEqual(doctor(self.root,self.root/'skill')['generationReady'],'not_verified')
            model.assert_not_called()
            self.assertEqual(doctor(self.root,self.root/'skill',connect=True)['generationReady'],'verified')
            self.assertEqual(model.call_count,1)

    def test_support_export_never_includes_free_form_input_or_errors(self):
        secret='SENSITIVE-PRIVATE-MARKER'
        SettingsStore(self.root).update({'model':secret,'focus':secret,'excludedProjects':[secret]})
        from tide.core.ledger import LedgerStore
        LedgerStore(self.root/'skill', self.root).save({'cards':[{'id':secret,'title':secret}],
            'jobs':{'private':{'status':'failed','error':secret,'request':{'project':secret}}},'deliveries':{}})
        result=support_report(self.root,self.root/'skill')
        self.assertNotIn(secret,json.dumps(result));self.assertNotIn(str(self.root),json.dumps(result))
        self.assertEqual(result['cards'],1);self.assertEqual(result['jobCounts']['failed'],1)

    def test_vocabulary_is_portable_and_private_names_still_win(self):
        with patch('builtins.open',side_effect=AssertionError('No OS dictionary reads')):
            guard=QueryGuard(names=['secret-project'])
            for text in ('medieval manuscript conservation','model routing','distributed tracing','leaf surface structure'):
                self.assertEqual(guard.keyword(text),text)
            self.assertEqual(guard.keyword('secret project routing'),'')
            self.assertEqual(guard.keyword('inventedcompany routing'),'')

    def test_api_parameters_can_be_omitted_without_disabling_validation(self):
        class Response:
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def read(self,*args):return b'{"choices":[{"finish_reason":"stop","message":{"content":"{}"}}]}'
        requests=[]
        class Opener:
            def open(self,request,**kwargs):requests.append(json.loads(request.data));return Response()
        with patch.dict(os.environ,{'TIDE_TEST_KEY':'fixture','TIDE_MODEL_SLOTS_DIR':str(self.root/'slots')}),patch('tide.core.providers.build_opener',return_value=Opener()):
            for token in ('max_tokens','omit'):
                cfg={**DEFAULTS,'provider':'api','model':'fixture','keyEnv':'TIDE_TEST_KEY',
                     'apiReasoningEffort':False,'apiTokenParameter':token,'structuredOutput':False}
                self.assertEqual(ModelClient(cfg)._api('fixture',{} )[0],{})
        for body in requests:
            self.assertNotIn('reasoning_effort',body);self.assertNotIn('response_format',body)
            self.assertNotIn('max_completion_tokens',body)
        self.assertEqual(requests[0]['max_tokens'],6000);self.assertNotIn('max_tokens',requests[1])

    def test_codex_defaults_to_luna_across_stages_and_search(self):
        commands=[]
        def process(args,**kwargs):
            commands.append(args)
            Path(args[args.index('--output-last-message')+1]).write_text('{"reviews":[]}',encoding='utf-8')
            events = [
                {'type':'item.completed','item':{'type':'web_search','action':{'type':'search','queries':['fixture']},'results':[]}},
                {'type':'turn.completed','usage':{'output_tokens':4}},
            ]
            return SimpleNamespace(returncode=0,communicate=lambda **_:('\n'.join(json.dumps(e) for e in events),''))
        with patch.dict(os.environ,{'CODEX_HOME':str(self.root),'TIDE_MODEL_SLOTS_DIR':str(self.root/'slots')}),patch('tide.core.providers.codex_executable',return_value='codex'),patch('tide.core.providers.subprocess.Popen',side_effect=process):
            (self.root/'config.toml').write_text('model = "host-model"',encoding='utf-8')
            client=ModelClient(DEFAULTS)
            for stage in ('session-understanding','generating','material-quality','editorial-review'):
                _,model=client('fixture',{},stage)
                self.assertEqual(model,'gpt-6-luna')
                self.assertEqual(client.calls[-1]['usage']['output_tokens'],4)
            report=client.search_public(['model routing'])
            self.assertTrue(report['workers'])
            self.assertTrue(all(w['status']=='completed' and w['model']=='gpt-6-luna' for w in report['workers']))
            for args in commands:
                self.assertEqual(args[args.index('--model')+1],'gpt-6-luna')
            explicit=ModelClient({**DEFAULTS,'model':'chosen-model','searchModel':'chosen-search'})
            self.assertEqual(explicit('fixture',{})[1],'chosen-model')
            explicit.search_public(['model routing'])
            self.assertEqual(commands[-1][commands[-1].index('--model')+1],'chosen-search')
            self.assertEqual(DEFAULTS['model'],'')

    def test_luna_default_is_scoped_to_codex_when_switching_hosts(self):
        from tide.core.clients import execution_settings, execution_context
        for host in ('codex','trae','traex'):
            cfg=execution_settings({**DEFAULTS,'provider':'traex','model':'trae-model'},
                                   {'execution':execution_context(host)})
            client=ModelClient(cfg)
            self.assertEqual(client.settings['model'],'gpt-6-luna' if host=='codex' else 'trae-model')
        self.assertEqual(ModelClient({**DEFAULTS,'provider':'traex'}).settings['model'],'')
        self.assertEqual(ModelClient({**DEFAULTS,'provider':'api','model':'api-model'}).settings['model'],'api-model')

    def test_status_does_not_rewrite_unchanged_ledger(self):
        app=Application(self.root);req=app.request({'history':'off'})
        app.feed.save({'cards':[],'exposures':[]})
        before=app.feed.path.stat().st_mtime_ns
        for _ in range(3):app.feed.status(req);app.jobs()
        self.assertEqual(app.feed.path.stat().st_mtime_ns,before)

    def test_cached_ledger_invalidates_after_atomic_external_write(self):
        store=LedgerStore(self.root/'skill',self.root)
        store.save({'cards':[{'id':'a'}]})
        first=store.state();first['cards'].clear()
        self.assertEqual(store.state()['cards'][0]['id'],'a')
        store.save({'cards':[{'id':'b'}]})
        self.assertEqual(store.state()['cards'][0]['id'],'b')

    def test_budget_is_atomic_across_processes_and_corruption_fails_closed(self):
        env={**os.environ,'TIDE_JOB_BUDGET_DIR':str(self.root/'budget'),'TIDE_JOB_CALL_LIMIT':'3'}
        code='from tide.core.capacity import reserve_call\ntry: reserve_call(); print("accepted")\nexcept RuntimeError: print("limited")'
        processes=[subprocess.Popen([sys.executable,'-c',code],env=env,stdout=subprocess.PIPE,text=True) for _ in range(7)]
        results=[p.communicate(timeout=15)[0].strip() for p in processes]
        self.assertEqual(results.count('accepted'),3)
        (self.root/'budget/calls.json').write_text('{broken',encoding='utf-8')
        with patch.dict(os.environ,env),self.assertRaises(RuntimeError):reserve_call()

    def test_process_slot_blocks_competitor_and_releases_after_exit(self):
        with process_slot(threading.Event(),self.root/'slots',capacity=1):
            with self.assertRaisesRegex(RuntimeError,'capacity'):
                with process_slot(threading.Event(),self.root/'slots',capacity=1,timeout=.05):pass
        with process_slot(threading.Event(),self.root/'slots',capacity=1,timeout=.05):pass

    def test_process_slot_is_released_when_owner_is_terminated(self):
        directory=self.root/'slots'
        code='import sys,threading,time\nfrom tide.core.capacity import process_slot\nwith process_slot(threading.Event(),sys.argv[1],capacity=1):\n print("ready",flush=True)\n time.sleep(30)'
        child=subprocess.Popen([sys.executable,'-c',code,str(directory)],stdout=subprocess.PIPE,text=True)
        try:
            self.assertEqual(child.stdout.readline().strip(),'ready')
            with self.assertRaises(RuntimeError):
                with process_slot(threading.Event(),directory,capacity=1,timeout=.05):pass
        finally:
            child.terminate();child.wait(timeout=5);child.stdout.close()
        with process_slot(threading.Event(),directory,capacity=1,timeout=.2):pass

    def test_heartbeat_recovery_preserves_published_results_and_request_usage(self):
        from tide.core.job_state import recover
        app=Application(self.root)
        job=app.feed.refill(app.request({'history':'off'}),lambda _:SimpleNamespace(pid=os.getpid()))
        write_json(app.feed.directory/'model-budget'/job['id']/'calls.json',{'attempts':3,'limit':40})
        app.feed.job_update(job['id'])
        self.assertEqual(app.jobs()['active'][0]['modelRequests'],3)
        expired={'id':'old','createdAt':time.time()-100,'heartbeatAt':time.time()-95,
                 'status':'running','pid':os.getpid(),'published':1}
        self.assertTrue(recover({'old':expired},'refill'))
        self.assertEqual(expired['status'],'partial')

    def test_light_profile_job_uses_small_target(self):
        app=Application(self.root)
        app.settings.update({'generation':{'stockTarget':5,'maxWaves':2,'maxCallsPerJob':40}})
        result=app.feed.refill(app.request({'history':'off','count':3}),lambda _:SimpleNamespace(pid=os.getpid()))
        self.assertEqual(result['target'],5)
        self.assertEqual(app.settings.get()['generation']['maxCallsPerJob'],40)

    def test_light_profile_does_not_launch_when_target_is_already_stocked(self):
        app=Application(self.root)
        app.settings.update({'generation':{'stockTarget':5}})
        request=app.request({'history':'off','count':5})
        with patch.object(app.feed,'_inventory',return_value=[{}]*5),patch.object(app.feed,'launch') as launch:
            self.assertEqual(app.feed.refill(request)['status'],'stocked')
            launch.assert_not_called()

    def test_first_ready_is_opt_in_and_replay_is_idempotent(self):
        from test_skill_wait import WaitTests
        fixture=WaitTests();fixture.setUp();self.addCleanup(fixture.doCleanups)
        with patch.object(fixture.app.feed,'launch',return_value=SimpleNamespace(pid=os.getpid())),patch('time.sleep',side_effect=lambda _:fixture.seed(1)):
            result=fixture.app.recommend_wait(fixture.raw,'first-ready',min_ready=1)
        self.assertEqual(len(result['cards']),1)
        replay=fixture.app.recommend_wait(fixture.raw,'first-ready',min_ready=1)
        self.assertEqual(result['cards'],replay['cards'])
        self.assertEqual(len(fixture.app.feed.state()['exposures']),1)

    def test_carbon_rack_stylesheet_loads_last_and_overrides_card_cover_tones(self):
        static_dir=Path(__file__).resolve().parents[1]/'src/tide/web/static'
        for name in ('index.html','dashboard.html'):
            html=(static_dir/name).read_text(encoding='utf-8')
            links=[m.group(1) for m in __import__('re').finditer(r'<link[^>]+rel="stylesheet"[^>]+href="([^"]+)"',html)]
            self.assertTrue(links and links[-1].endswith('carbon-rack.css'),f'{name} must load carbon-rack.css last: {links}')
        css=(static_dir/'carbon-rack.css').read_text(encoding='utf-8')
        for selector in ('.inspiration-card.connect','.inspiration-card.explore','.mixer-details','.settings-nav button'):
            self.assertIn(selector,css)
