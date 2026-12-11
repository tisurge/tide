"""Headless continuation must be real, bounded, single-flight and cancellable."""
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from tide.app.application import Application
from tide.core.settings import write_json
from tide.feed.refill_continuation import continue_refill, MAX_CONTINUATIONS


class ContinuationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.app=Application(Path(self.tmp.name));self.store=self.app.feed
        self.request=self.app.request({'project':self.tmp.name,'history':'off','types':['knowledge']})
        self.scope=self.store.scope(self.request)
        self.launched=[]
        def launch(ident):
            self.launched.append(ident);return SimpleNamespace(pid=os.getpid())
        self.launch=launch
        self.job=self.store.refill(self.request,launch=self.launch)

    def finish(self, **fields):
        state=self.store.state();job=state['jobs'][self.store.job_key(self.scope,self.request)]
        job.update(status='partial',stopReason='wave_limit',generated=20,available=20,
                   finishedAt=time.time(),retryAt=time.time()+60,**fields)
        self.store.save(state)

    def resume(self):
        return continue_refill(self.store,self.job['id'],self.scope,self.request,self.launch)

    def test_productive_wave_limit_launches_successor_without_web_or_new_invocation(self):
        self.finish()
        next_job=self.resume()
        self.assertNotEqual(next_job['id'],self.job['id'])
        self.assertEqual(len(self.launched),2)
        state=self.store.state()
        self.assertEqual(state['jobHistory'][-1]['continuationId'],next_job['id'])
        self.assertEqual(next(iter(state['jobs'].values()))['continuationCount'],1)
        self.assertIsNone(self.resume());self.assertEqual(len(self.launched),2)

    def test_productive_empty_sample_schedules_one_successor_after_cooldown(self):
        self.finish()
        state = self.store.state()
        job = next(iter(state['jobs'].values()))
        job['stopReason'] = 'sample_empty'
        self.store.save(state)
        successor = self.resume()
        self.assertEqual(successor['notBefore'], job['retryAt'])
        self.assertEqual(successor['continuationCount'], 1)
        self.assertIsNone(self.resume())
        self.assertEqual(len(self.launched), 2)

    def test_cancelled_cooldown_never_calls_generator(self):
        from unittest.mock import MagicMock
        self.store.job_update(self.job['id'], notBefore=time.time() + 60)
        heartbeat = MagicMock()
        stopped = heartbeat.__enter__.return_value
        stopped.wait.return_value = True
        with patch('tide.feed.refill_worker.WorkerHeartbeat', return_value=heartbeat):
            self.store.run_job(self.job['id'], generator=lambda *args: self.fail('called during cooldown'))
        self.assertGreater(stopped.wait.call_args.args[0], 0)

    def test_newly_queued_retry_reports_previous_failure(self):
        from tide.app.skill_display import display_result
        self.store.job_update(self.job['id'], status='failed', error='Sign in to resume.', retryAt=0)
        job = self.store.refill(self.request, launch=self.launch)
        self.assertNotEqual(job['id'], self.job['id'])
        rendered = display_result({'language': 'en', 'refill': job})['display']
        self.assertIn('queued', rendered)
        self.assertIn('Sign in to resume.', rendered)

    def test_empty_error_cancelled_and_exhausted_chain_do_not_spin(self):
        for change in ({'stopReason':'sample_empty','generated':0},{'stopReason':'generation_error'},
                       {'status':'cancelled'},{'generated':0},{'continuationCount':MAX_CONTINUATIONS}):
            self.finish()
            state=self.store.state();next(iter(state['jobs'].values())).update(change);self.store.save(state)
            self.assertIsNone(self.resume())
        self.assertEqual(len(self.launched),1)

    def test_article_proxy_failure_ends_job_without_more_model_waves(self):
        from tide.sources.article_text import ArticleNetworkError
        calls = []
        def generate(*args):
            calls.append(True)
            raise ArticleNetworkError('proxy_required')
        self.store.run_job(self.job['id'], generator=generate)
        job = next(iter(self.store.state()['jobs'].values()))
        self.assertEqual(len(calls), 1)
        self.assertEqual(job['status'], 'failed')
        self.assertEqual(job['failure']['reason'], 'proxy_required')
        self.assertIn('proxy', job['error'])
        self.assertIsNone(self.resume())
        self.assertEqual(len(self.launched), 1)

    def test_failure_of_previous_context_still_runs_new_requested_context(self):
        pending = {**self.request, 'currentContext': 'Stellar evolution'}
        waiting = self.store.refill(pending, launch=self.launch)
        self.assertEqual(waiting['id'], self.job['id'])
        self.store.job_update(self.job['id'], status='failed', stopReason='generation_error', generated=0)
        result = self.resume()
        self.assertNotEqual(result['id'], self.job['id'])
        self.assertEqual(len(self.launched), 2)
        next_job = next(iter(self.store.state()['jobs'].values()))
        self.assertEqual(next_job['request'], pending)
        self.assertIsNone(self.resume())

    def test_larger_delivery_during_small_refill_gets_its_requested_reserve(self):
        state = self.store.state()
        next(iter(state['jobs'].values()))['target'] = 1
        self.store.save(state)
        larger = {**self.request, 'count': 8}
        self.store.refill(larger, launch=self.launch)
        for count in (4, 1):
            self.store.refill({**self.request, 'count': count}, launch=self.launch)
        self.store.job_update(self.job['id'], status='completed', available=1, generated=1)
        self.assertNotEqual(self.resume()['id'], self.job['id'])
        self.assertEqual(next(iter(self.store.state()['jobs'].values()))['request']['count'], 8)

    def test_consumption_during_worker_shutdown_is_visible_to_the_successor(self):
        from unittest.mock import MagicMock
        ready = [{}] * 100
        heartbeat = MagicMock()
        heartbeat.__exit__.side_effect = lambda *args: ready.clear()
        with patch('tide.feed.refill_worker.WorkerHeartbeat', return_value=heartbeat), patch.object(
                self.store, '_inventory', side_effect=lambda *a, **kw: list(ready)):
            self.store.run_job(self.job['id'], generator=lambda *a: self.fail('already stocked'))
        old = next(iter(self.store.state()['jobs'].values()))
        self.assertEqual((old['stopReason'], old['available']), ('stock_changed', 0))
        self.assertNotEqual(self.resume()['id'], self.job['id'])

    def test_full_inventory_does_not_launch_extra_generation(self):
        self.finish()
        with patch.object(self.store,'_inventory',return_value=[{}]*100):self.assertIsNone(self.resume())

    def test_empty_recovery_waits_for_fresh_search_instead_of_spending_retries_on_cache(self):
        from unittest.mock import MagicMock
        now=[time.time()]; waits=[]; ready=[]; attempts=[]
        def wait(delay):
            waits.append(delay);now[0]+=delay;return False
        stop=SimpleNamespace(wait=wait)
        heartbeat=MagicMock();heartbeat.__enter__.return_value=stop
        def generate(*args):
            attempts.append(now[0])
            if len(attempts)==1:
                return {'generated':0,'shortfallCode':'batch_empty',
                        'supply':{'searchRetryAt':now[0]+55}}
            ready.extend([{}]*100)
            return {'generated':100}
        with patch('tide.feed.refill_worker.WorkerHeartbeat',return_value=heartbeat), patch(
                'tide.feed.refill_worker.time.time',side_effect=lambda:now[0]), patch.object(
                self.store,'_inventory',side_effect=lambda *a,**kw:list(ready)):
            self.store.run_job(self.job['id'],generator=generate)
        self.assertEqual(waits,[55])
        self.assertEqual(attempts[1]-attempts[0],55)
        self.assertEqual(next(iter(self.store.state()['jobs'].values()))['status'],'completed')

    def test_spawn_failure_is_recorded_without_claiming_continuation_started(self):
        self.finish()
        def failure(_):raise OSError('fixture')
        result=continue_refill(self.store,self.job['id'],self.scope,self.request,failure)
        self.assertEqual(result['status'],'failed')
        self.assertEqual(self.store.state()['jobHistory'][-1]['continuationStatus'],'failed')

    def test_ui_only_promises_continuation_with_a_real_successor(self):
        import subprocess
        import shutil
        if not shutil.which('node'): self.skipTest('Node is a development dependency')
        script = Path(__file__).resolve().parents[1]/'src/tide/web/static/run-flow.js'
        js = """
        const fs=require('fs'),vm=require('vm'),assert=require('assert');
        const context={window:{},document:{querySelector:()=>null},setInterval:()=>{}};
        vm.runInNewContext(fs.readFileSync(process.argv[1],'utf8'),context);
        const outcome=context.window.tideRunFlow.outcome;
        const old={status:'partial',stopReason:'wave_limit',generated:35};
        assert(!outcome(old,'en').state.includes('resume'));
        assert(outcome(old,'en').state.includes('35'));
        assert(outcome({...old,continuationId:'real',continuationStatus:'queued'},'en').state.includes('continued'));
        assert(!outcome({...old,continuationId:'failed',continuationStatus:'failed'},'en').state.includes('continued'));
        assert(outcome({status:'partial',stopReason:'sample_empty'},'en').detail.includes('does not mean all material'));
        """
        subprocess.run(['node','-e',js,str(script)],check=True,capture_output=True,text=True)
