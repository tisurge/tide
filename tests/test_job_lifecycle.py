"""Recovery must agree across persisted state, observers and real worker exits."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tide.app.application import Application
from tide.core.job_state import expired, recover
from tide.core.settings import write_json
from tide.app.web_feed import WebFeedService as SharedRecommendationStore
from test_skill import CONTEXT, MATERIALS


class JobLifecycleTests(unittest.TestCase):
    def test_preparation_failure_counts_attempted_wave(self):
        job=self.app.feed.refill(self.request,self.launch)
        def fail(store,*args):
            store._background_analysis_models.append(SimpleNamespace(calls=[
                {'stage':'session-understanding-bootstrap','status':'timeout','startedAt':1,'seconds':60}]))
            raise RuntimeError('preparation failed')
        self.app.feed.run_job(job['id'],generator=fail)
        result=self.app.feed.status(self.request)['refill']
        self.assertEqual(result['status'],'failed')
        self.assertEqual(result['waves'],1)
        self.assertEqual(result['generated'],0)
        self.assertEqual(result['calls'][0]['status'],'timeout')

    def test_transient_understanding_failure_can_recover_in_the_same_job(self):
        job=self.app.feed.refill(self.request,self.launch)
        attempts=[]
        def generate(*args):
            attempts.append(True)
            if len(attempts)==1:
                return {'generated':0,'understandingRetry':True,'error':'analysis timed out',
                        'supply':{'understandingRetryAt':time.time()+120},
                        'failure':{'stage':'prepare','exceptionType':'UnderstandingUnavailable'}}
            return {'generated':1}
        with patch('tide.feed.refill_worker.WorkerHeartbeat') as heartbeat, \
             patch.object(self.app.feed,'_inventory',side_effect=lambda *a,**kw:[{}]*job['target'] if len(attempts)>1 else []):
            heartbeat.return_value.__enter__.return_value.wait.return_value=False
            self.app.feed.run_job(job['id'],generator=generate)
            result=self.app.feed.status(self.request)['refill']
            self.assertGreater(heartbeat.return_value.__enter__.return_value.wait.call_args.args[0],110)
        self.assertEqual(len(attempts),2)
        self.assertEqual(result['status'],'completed')
        self.assertEqual(result['stopReason'],'stock_filled')
        self.assertEqual(result['waves'],2)
        self.assertFalse(result.get('error'))
        self.assertFalse(result.get('failure'))

    def test_understanding_failure_retries_are_bounded_and_keep_diagnostics(self):
        job=self.app.feed.refill(self.request,self.launch)
        attempts=[]
        def fail(*args):
            attempts.append(True)
            return {'generated':0,'understandingRetry':True,'error':'analysis timed out'}
        with patch('tide.feed.refill_worker.WorkerHeartbeat') as heartbeat:
            heartbeat.return_value.__enter__.return_value.wait.return_value=False
            self.app.feed.run_job(job['id'],generator=fail)
        result=self.app.feed.status(self.request)['refill']
        self.assertEqual(len(attempts),3)
        self.assertEqual(result['waves'],3)
        self.assertEqual(result['status'],'failed')
        self.assertEqual(result['stopReason'],'generation_error')
        self.assertIn('analysis timed out',result['error'])

    def test_committed_cards_survive_failure_before_generator_returns(self):
        from test_skill import candidate
        from test_editorial import approved
        from tide.recommendation.quality.editorial import review
        from tide.core.run_activity import Activity
        request=self.app.request({'project':str(self.root),'history':'off','external':'off',
                                  'language':'zh-CN','count':1})
        job=self.app.feed.refill(request,self.launch)
        def generate(store,claim,scope):
            batch=store.prepare(self.root,history='off',external='off',context=CONTEXT,materials=MATERIALS)
            batch.update(jobId=job['id'],cacheScope=scope)
            write_json(store.directory/'batches'/(batch['id']+'.json'),batch)
            raw=review({'candidates':[candidate(batch)]},
                       lambda prompt,*a,**k:(approved(json.loads(prompt.split('\n')[-1])),'fixture'),[],[])
            result=store.publish(batch['id'],raw)
            self.assertEqual(len(result['cards']),1,result)
            persisted=next(iter(store.state()['jobs'].values()))
            self.assertEqual(persisted.get('published'),1)
            self.assertGreaterEqual(persisted['batchPublishedSeconds'],persisted['firstPublishedSeconds'])
            # Neither retrying a committed batch nor duplicate observer events
            # may count the same card twice.
            self.assertTrue(store.publish(batch['id'],raw)['reused'])
            for _ in range(2):Activity(store,job['id']).published(result['cards'])
            self.assertEqual(store.status(request)['refill']['generated'],1)
            raise OSError('failure after publication, before generator return')
        self.app.feed.run_job(job['id'],generator=generate)
        persisted=next(iter(self.app.feed.state()['jobs'].values()))
        self.assertEqual(persisted['status'],'partial',persisted)
        self.assertEqual(persisted['generated'],1)
        self.assertEqual(persisted['published'],1)
        self.assertEqual(len(self.app.feed.cards()),1)
        self.assertEqual(self.app.status(request)['refill']['generated'],1)
        self.assertEqual(self.app.jobs()['history'][0]['generated'],1)

    def test_long_running_worker_can_publish_and_finish_in_a_detached_process(self):
        # Exercise an actual detached process and ledger. Only the job's birth
        # timestamps are aged; heartbeat, publication and recovery run normally.
        code='''import json,os,sys,time
from types import SimpleNamespace
from tide.app.application import Application
from tide.core.settings import write_json
from test_skill import CONTEXT,MATERIALS,candidate
from test_editorial import approved
from tide.recommendation.quality.editorial import review
app=Application(sys.argv[1])
store=app.feed
request=app.request({'project':sys.argv[1],'history':'off','external':'off','language':'zh-CN'})
job=store.refill(request,lambda _:SimpleNamespace(pid=os.getpid()))
store.job_update(job['id'],target=1)
def generate(store,job,scope):
 with store.transaction() as state:
  current=state['jobs'][scope]
  current.update(createdAt=time.time()-8*3600,startedAt=time.time()-8*3600)
 assert store.status(request)['refill']['status']=='running'
 assert store.job_update(job['id'],message='healthy after eight hours')
 batch=store.prepare(sys.argv[1],history='off',external='off',context=CONTEXT,materials=MATERIALS)
 batch.update(jobId=job['id'],jobDeadline=time.time()-7*3600,cacheScope=scope)
 write_json(store.directory/'batches'/(batch['id']+'.json'),batch)
 raw=review({'candidates':[candidate(batch)]},
  lambda prompt,*a,**k:(approved(json.loads(prompt.split('\\n')[-1])),'fixture'),[],[])
 result=store.publish(batch['id'],raw)
 assert len(result['cards'])==1,result
 assert store._inventory(store.state(),scope,time.time(),request),result['cards']
 return {'generated':1}
store.run_job(job['id'],generator=generate)
assert store.status(request)['refill']['status']=='completed',store.status(request)['refill']
'''
        environment={**os.environ,'PYTHONPATH':os.pathsep.join(sys.path)}
        options={'start_new_session':True} if os.name!='nt' else {}
        process=subprocess.run([sys.executable,'-c',code,str(self.root)],
                               env=environment,capture_output=True,timeout=20,**options)
        self.assertEqual(process.returncode,0,process.stderr.decode())
        job=next(iter(self.app.feed.state()['jobs'].values()))
        self.assertEqual(job['status'],'completed')
        self.assertEqual(job['generated'],1)
        self.assertEqual(len(self.app.feed.cards()),1)
        self.assertGreater(job['finishedAt']-job['createdAt'],7*3600)

    def test_long_running_todo_can_renew_and_complete(self):
        job=self.app.todos.refresh(self.request,self.launch)
        state=self.app.feed.state()
        current=next(iter(state['todoJobs'].values()))
        current.update(createdAt=time.time()-86400,startedAt=time.time()-86400,
                       heartbeatAt=time.time(),status='running')
        self.app.feed.save(state)
        self.assertEqual(self.app.todos.listing(self.request)['refresh']['status'],'running')
        from tide.core.job_registry import JobRegistry
        registry=JobRegistry(self.app.feed,'todoJobs','todos')
        self.assertIsNotNone(registry.update(job['id']))
        self.assertIsNotNone(registry.update(job['id'],status='completed'))

    def test_sleep_does_not_expire_a_live_monotonic_heartbeat(self):
        job={'status':'running','createdAt':100,'startedAt':101,'heartbeatAt':120,
             'heartbeatMonotonic':50,'pid':os.getpid()}
        with patch('tide.core.job_state.time.monotonic',return_value=55):
            self.assertFalse(expired(job,1100))
        with patch('tide.core.job_state.time.monotonic',return_value=150):
            self.assertTrue(expired(job,1100))

    def test_heartbeat_survives_transient_lock_contention(self):
        from tide.core.job_registry import WorkerHeartbeat
        from tide.core.settings import LockBusyError
        import threading
        renewed=threading.Event()
        attempts=[]
        def renew():
            attempts.append(1)
            if len(attempts)==1:raise LockBusyError('busy')
            renewed.set()
            return True
        with WorkerHeartbeat(renew,.01):
            self.assertTrue(renewed.wait(2))

    def test_heartbeat_only_update_uses_sidecar_not_ledger_rewrite(self):
        from tide.core.job_registry import JobRegistry
        job = self.app.feed.refill(self.request, self.launch)
        registry = JobRegistry(self.app.feed, 'jobs', 'refill')
        registry.update(job['id'], status='running', pid=os.getpid(), startedAt=time.time())
        before_rev = self.app.feed.revision()
        self.assertIsNotNone(registry.update(job['id']))
        # Lock-free SQLite heartbeat updates the job row directly without bumping ledger revision.
        self.assertEqual(self.app.feed.revision(), before_rev)
        with self.app.feed.transaction() as state:
            jobs = registry.recover(state, time.time())
            current = next(j for j in jobs.values() if j['id'] == job['id'])
            self.assertGreater(current['heartbeatAt'], 0)
            self.assertEqual(current['status'], 'running')

    def test_losing_claim_interrupts_the_workers_retry_wait(self):
        from tide.core.job_registry import WorkerHeartbeat
        with patch('tide.core.providers.stop_models') as stop:
            with WorkerHeartbeat(lambda: False, .01) as stopped:
                self.assertTrue(stopped.wait(1))
            stop.assert_called_once()

    def test_duplicate_worker_process_cannot_replace_the_active_owner(self):
        for store, command in ((self.app.feed, '_worker'), (self.app.todos, '_todo-worker')):
            with self.subTest(command=command):
                if command == '_worker':
                    job = store.refill(self.request, self.launch)
                else:
                    job = store.refresh(self.request, self.launch)
                from tide.core.job_registry import JobRegistry
                field = 'jobs' if command == '_worker' else 'todoJobs'
                JobRegistry(store, field).update(job['id'], status='running', pid=os.getpid(), startedAt=time.time())
                subprocess.run([sys.executable, '-m', 'tide.skill_cli', '--data-dir', str(store.directory),
                                '--settings-dir', str(store.settings_directory), command, '--job', job['id']],
                               check=True, capture_output=True, timeout=10)
                self.assertEqual(next(j['pid'] for j in store.state()[field].values() if j['id'] == job['id']), os.getpid())
                self.assertIn(job['id'], {j['id'] for j in self.app.jobs()['active']})

    @unittest.skipIf(os.name == 'nt', 'POSIX signal delivery')
    def test_worker_signal_retains_saved_progress_and_cause(self):
        code='''import os,signal,sys
from types import SimpleNamespace
from tide.app.application import Application
from tide.core.job_registry import worker_execution
app=Application(sys.argv[1])
request=app.request({'history':'off','external':'off','types':['knowledge']})
job=app.feed.refill(request,lambda _:SimpleNamespace(pid=os.getpid()))
with worker_execution(app.feed,'_worker',job['id']):
 app.feed.job_update(job['id'],status='running',generated=6)
 os.kill(os.getpid(),signal.SIGTERM)
'''
        process=subprocess.run([sys.executable,'-c',code,str(self.root)],capture_output=True,timeout=10)
        self.assertEqual(process.returncode,143,process.stderr.decode())
        job=next(iter(self.app.feed.state()['jobs'].values()))
        self.assertEqual(job['status'],'partial')
        self.assertEqual(job['generated'],6)
        self.assertEqual(job['failure']['reason'],'termination_signal')
        self.assertEqual(job['failure']['signal'],15)
        self.assertIn('workerBootedAt',job)

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.app=Application(self.root)
        self.request=self.app.request({'project':str(self.root),'history':'project','external':'off','language':'en'})
        self.launch=lambda _:SimpleNamespace(pid=os.getpid())

    def expire(self, kind, **progress):
        store=self.app.feed if kind=='refill' else self.app.todos
        job=store.refill(self.request,self.launch) if kind=='refill' else store.refresh(self.request,self.launch)
        state=self.app.feed.state();group='jobs' if kind=='refill' else 'todoJobs'
        current=next(j for j in state[group].values() if j['id']==job['id'])
        current.update(status='running',startedAt=time.time()-7200,createdAt=time.time()-7200,
                       heartbeatAt=time.time()-120,**progress)
        current.pop('heartbeatMonotonic',None)
        self.app.feed.save(state)
        return current

    def test_partial_progress_and_failure_agree_and_are_persisted(self):
        for kind in ('refill','todos'):
            for progress,expected in (({},'failed'),({'generated':3} if kind=='refill' else {'accepted':2},'partial')):
                with self.subTest(kind=kind,progress=progress):
                    job=self.expire(kind,**progress)
                    if kind=='refill':observed=self.app.status(self.request)['refill']
                    else:observed=self.app.todos.listing(self.request)['refresh']
                    self.assertEqual(observed['status'],expected)
                    state=self.app.feed.state();group='jobs' if kind=='refill' else 'todoJobs'
                    persisted=next(j for j in state[group].values() if j['id']==job['id'])
                    self.assertEqual(persisted['status'],expected)
                    self.assertGreater(persisted['retryAt'],time.time())
                    self.assertEqual(next(j for j in self.app.jobs()['history'] if j['id']==job['id'])['status'],expected)

    def test_uncertain_heartbeat_does_not_restart_live_worker(self):
        job={'id':'live','status':'running','createdAt':time.time(),'heartbeatAt':0,'pid':os.getpid()}
        self.assertFalse(expired(job))
        self.assertFalse(recover({'live':job},'refill'))
        self.assertEqual(job['status'],'running')

    def test_recovery_waits_for_process_exit_and_keeps_durable_progress(self):
        process=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)'],
                                 stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        try:
            job=self.app.feed.refill(self.request,lambda _:process)
            self.assertEqual(self.app.status(self.request)['refill']['status'],'queued')
            state=self.app.feed.state();current=next(iter(state['jobs'].values()))
            current.update(status='running',waveGenerated=2)
            self.app.feed.save(state)
            process.terminate();process.wait(timeout=5)
            self.assertEqual(self.app.status(self.request)['refill']['status'],'partial')
            self.assertEqual(self.app.feed.refill(self.request,self.launch)['id'],job['id'])
            state=self.app.feed.state();next(iter(state['jobs'].values()))['retryAt']=0
            self.app.feed.save(state)
            self.assertNotEqual(self.app.feed.refill(self.request,self.launch)['id'],job['id'])
            self.assertEqual(next(j for j in self.app.jobs()['history'] if j['id']==job['id'])['status'],'partial')
        finally:
            if process.poll() is None:process.terminate();process.wait(timeout=5)

    def test_web_projection_persists_recovery(self):
        self.expire('refill',generated=2)
        web=SharedRecommendationStore(self.root)
        self.assertEqual(web.public(self.request)['job']['status'],'partial')
        self.assertEqual(next(iter(self.app.feed.state()['jobs'].values()))['status'],'partial')

    def test_expired_todo_cannot_be_claimed_or_written_by_late_worker(self):
        job=self.expire('todos')
        self.app.todos.run_job(job['id'],model=lambda *a,**k:self.fail('expired job called model'))
        self.assertEqual(next(iter(self.app.feed.state()['todoJobs'].values()))['status'],'failed')

    def test_todo_failure_after_durable_updates_retains_partial_status(self):
        job=self.app.todos.refresh(self.request,self.launch)
        def update(*args,**kwargs):
            state=self.app.feed.state();current=next(iter(state['todoJobs'].values()))
            current['accepted']=2;self.app.feed.save(state)
            raise RuntimeError('upstream transport failed after earlier updates')
        with patch('tide.todos.todo_generation.update',side_effect=update):self.app.todos.run_job(job['id'])
        current=next(iter(self.app.feed.state()['todoJobs'].values()))
        self.assertEqual(current['status'],'partial')
        self.assertEqual(current['accepted'],2)

    def test_terminal_recovery_is_idempotent(self):
        job={'id':'late','status':'running','createdAt':0,'generated':3}
        self.assertTrue(recover({'late':job},'refill',2000))
        before=json.dumps(job)
        self.assertFalse(recover({'late':job},'refill',3000))
        self.assertEqual(json.dumps(job),before)

    def test_publication_receipt_preserves_progress_before_round_counter_is_updated(self):
        job={'id':'late','status':'running','createdAt':0,'activity':[
            {'lane':'publish','status':'completed','cardId':'saved-card'}]}
        self.assertTrue(recover({'late':job},'refill',2000))
        self.assertEqual(job['status'],'partial')

    def test_heartbeat_exit_does_not_poison_global_stop_event(self):
        import threading
        from tide.core import providers
        from tide.core.job_registry import WorkerHeartbeat
        providers.reset_models()
        in_renew = threading.Event()
        release_renew = threading.Event()
        def slow_renew():
            in_renew.set()
            release_renew.wait(2)
            return None
        heartbeat = WorkerHeartbeat(slow_renew, .01)
        heartbeat.__enter__()
        try:
            self.assertTrue(in_renew.wait(2))
            exited = threading.Thread(target=heartbeat.__exit__)
            exited.start()
            time.sleep(.05)
            release_renew.set()
            exited.join(timeout=2)
            self.assertFalse(providers.STOP.is_set())
        finally:
            release_renew.set()
            heartbeat.__exit__()
            providers.reset_models()

    def test_worker_boot_timestamp_extends_startup_grace_for_live_process(self):
        now = time.time()
        booting = {'id':'booting','status':'queued','createdAt':now-45,'workerBootedAt':now-5,'pid':os.getpid()}
        self.assertFalse(expired(booting, now))
        stalled = {'id':'stalled','status':'queued','createdAt':now-70,'workerBootedAt':now-35,'pid':os.getpid()}
        self.assertTrue(expired(stalled, now))

    def test_ledger_save_invalidates_snapshot_and_handles_malformed_delivery_receipt(self):
        state = self.app.feed.state()
        self.app.feed.save({**state, 'deliveries': {'ok': {'scope': 's', 'result': {'cards': []}}}})
        self.assertIn('ok', self.app.feed.state().get('deliveries', {}))
        self.app.feed.save({'cards': [], 'deliveries': {'corrupt': {'scope': 's'}}})
        self.assertEqual(self.app.feed.state()['cards'], [])
        with self.assertRaises(ValueError):
            self.app.feed.save({'cards': [], 'deliveries': []})

    def test_invalid_job_call_limit_env_raises_clean_runtime_error(self):
        from tide.core.capacity import reserve_call
        with patch.dict(os.environ, {'TIDE_JOB_BUDGET_DIR': str(self.root/'budget'), 'TIDE_JOB_CALL_LIMIT': 'not-an-int'}):
            with self.assertRaises(RuntimeError):
                reserve_call()
        with patch.dict(os.environ, {'TIDE_JOB_BUDGET_DIR': str(self.root/'budget'), 'TIDE_JOB_CALL_LIMIT': '0'}):
            with self.assertRaises(RuntimeError):
                reserve_call()

    def test_budget_exhaustion_stops_cleanly_as_budget_reached_without_generation_error(self):
        from tide.core.capacity import BudgetExhaustedError, reserve_call, remaining_calls
        from tide.feed.refill_worker import run_job
        from tide.feed.refill_continuation import continue_refill
        budget_dir = self.root / 'job-budget'
        with patch.dict(os.environ, {'TIDE_JOB_BUDGET_DIR': str(budget_dir), 'TIDE_JOB_CALL_LIMIT': '4'}):
            self.assertEqual(remaining_calls(), 4)
            reserve_call()
            reserve_call()
            self.assertEqual(remaining_calls(), 2)
            # Pre-wave guard stops cleanly before launching a doomed wave when <3 calls remain.
            req = self.app.request({'project': str(self.root), 'history': 'off', 'types': ['knowledge']})
            scope = self.app.feed.scope(req)
            job = self.app.feed.refill(req, launch=lambda _: SimpleNamespace(pid=os.getpid()))
            calls_seen = []
            run_job(self.app.feed, job['id'], generator=lambda *a, **kw: calls_seen.append(1) or {'generated': 0})
            self.assertEqual(calls_seen, [])
            done = self.app.feed.state()['jobs'][self.app.feed.job_key(scope, req)]
            self.assertEqual(done['stopReason'], 'budget_reached')
            self.assertIsNone(continue_refill(self.app.feed, job['id'], scope, req, launch=lambda _: SimpleNamespace(pid=os.getpid())))

            # Direct BudgetExhaustedError raised mid-wave also records budget_reached (not generation_error).
            reserve_call()
            reserve_call()
            self.assertEqual(remaining_calls(), 0)
            with self.assertRaises(BudgetExhaustedError):
                reserve_call()

        budget_dir2 = self.root / 'job-budget-2'
        with patch.dict(os.environ, {'TIDE_JOB_BUDGET_DIR': str(budget_dir2), 'TIDE_JOB_CALL_LIMIT': '10'}):
            req2 = self.app.request({'project': str(self.root), 'history': 'off', 'types': ['knowledge'], 'currentContext': 'mid-wave'})
            scope2 = self.app.feed.scope(req2)
            job2 = self.app.feed.refill(req2, launch=lambda _: SimpleNamespace(pid=os.getpid()))
            def boom_budget(*a, **kw):
                raise BudgetExhaustedError('Model request budget exhausted; existing cards are preserved.')
            run_job(self.app.feed, job2['id'], generator=boom_budget)
            done2 = self.app.feed.state()['jobs'][self.app.feed.job_key(scope2, req2)]
            self.assertEqual(done2['stopReason'], 'budget_reached')
            self.assertNotIn('failure', done2)


if __name__=='__main__':unittest.main()
