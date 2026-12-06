import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

from tide.app.skill_cli import main
from tide.core.host_runtime import command_scoped_sandbox, hold_delivery_jobs
from tide.core.job_state import recover
from tide.core.job_history import public


class HostRuntimeTests(unittest.TestCase):
    @unittest.skipUnless(os.name == 'posix', 'POSIX child reaping')
    def test_finished_child_is_reaped_before_background_wait_ends(self):
        child = subprocess.Popen([sys.executable, '-c', 'pass'])
        self.addCleanup(child.wait)
        # Observe exit without reaping, including macOS (which lacks waitid).
        deadline = time.monotonic()+5
        while time.monotonic() < deadline:
            state = subprocess.check_output(['ps', '-o', 'stat=', '-p', str(child.pid)], text=True)
            if 'Z' in state: break
            time.sleep(.01)
        else: self.fail('child did not finish')
        job = {'id':'done', 'createdAt':time.time(), 'status':'completed', 'pid':child.pid}
        store = Mock()
        store.state.return_value = {'jobs':{'scope':job}}
        with patch('time.sleep', side_effect=AssertionError('finished child held command')):
            hold_delivery_jobs(store, {'refill':{**job, 'status':'running'}})
        with self.assertRaises(ProcessLookupError): os.kill(child.pid, 0)
        child.wait()

    def test_delivery_is_flushed_before_desktop_job_wait(self):
        from tide.app.application import Application
        class Output(io.StringIO):
            flushed = False
            def flush(self): self.flushed = True
        with tempfile.TemporaryDirectory() as tmp:
            output = Output()
            result = {'cards': [], 'refill': {'id': 'test', 'status': 'running'}}
            def hold(store, delivery):
                self.assertTrue(output.flushed)
                self.assertEqual(json.loads(output.getvalue()), result)
                self.assertIs(delivery, result)
            with patch.object(Application, 'recommend', return_value=result) as recommend, \
                    patch('tide.core.host_runtime.hold_delivery_jobs', side_effect=hold) as wait, \
                    patch('sys.stdout', output), patch('sys.stderr', io.StringIO()):
                self.assertEqual(main(['--settings-dir', tmp, 'show', '--agent', 'trae',
                                       '--wait', '0', '--keep-alive']), 0)
            recommend.assert_called_once()
            wait.assert_called_once()

    def test_keep_alive_follows_successor_after_terminal_publication(self):
        now = time.time()
        job = {'id':'first', 'createdAt':now, 'startedAt':now, 'heartbeatAt':now,
               'status':'running', 'pid':os.getpid()}
        successor = {**job, 'id':'second', 'predecessorId':'first'}
        store = Mock()
        store.state.side_effect = [
            {'jobs':{'scope':job}},
            {'jobs':{'scope':{**job, 'status':'partial'}}},
            {'jobs':{'scope':successor}},
            {'jobs':{'scope':{**successor, 'status':'cancelled'}}},
        ]
        with patch('time.sleep') as sleep:
            hold_delivery_jobs(store, {'refill':job})
        self.assertEqual(sleep.call_count, 3)

    def test_keep_alive_exits_for_dead_workers_and_ignores_other_jobs(self):
        job = {'id':'dead', 'createdAt':time.time(), 'startedAt':time.time(),
               'status':'running', 'pid':12345}
        store = Mock()
        store.state.return_value = {'jobs':{'scope':job}, 'todoJobs':{
            'unrelated':{**job, 'id':'other', 'pid':os.getpid()}}}
        with patch('tide.core.job_state.alive', return_value=False), patch('time.sleep') as sleep:
            hold_delivery_jobs(store, {'refill':job})
        sleep.assert_not_called()

    def test_keep_alive_has_no_total_time_limit(self):
        now=time.time()
        job={'id':'old','createdAt':now-86400,'startedAt':now-86400,
             'heartbeatAt':now,'status':'running','pid':os.getpid()}
        store=Mock()
        store.state.side_effect=[{'jobs':{'scope':job}},
                                 {'jobs':{'scope':{**job,'status':'partial'}}},
                                 {'jobs':{'scope':{**job,'status':'cancelled'}}}]
        # Advance the monitor's own clock past the former four-hour ceiling.
        with patch('time.monotonic',side_effect=[0,86400,172800,259200]), patch('time.sleep') as sleep:
            hold_delivery_jobs(store,{'refill':job})
        self.assertEqual(sleep.call_count,2)

    def test_keep_alive_does_not_hold_cached_only_delivery(self):
        store = Mock()
        hold_delivery_jobs(store, {'refill':{'status':'disabled'}})
        store.state.assert_not_called()

    def test_keep_alive_skips_foreign_running_workers_on_warm_show(self):
        from tide.app.application import Application
        from tide.core.settings import write_json
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = Application(root)
            scope = app.feed.scope(app.request({'project': str(root), 'agent': 'trae', 'language': 'zh-CN'}))
            todo_scope = app.todos.scope(app.request({'project': str(root), 'agent': 'trae', 'language': 'zh-CN'}))
            now = time.time()
            from tide.recommendation.quality.evidence_quality import content_key
            cards = []
            for i in range(1, 12):
                title = f'Distinct card topic {i}'
                card = {
                    'id': f'idea-{i:024x}',
                    'title': title,
                    'hook': f'{title} explains a concrete mechanism and example.',
                    'why': 'Verified discovery.',
                    'category': str(i % 4),
                    'direction': '自由探索',
                    'references': [],
                    'externalReferences': [{'web_id': f'web-{i}', 'url': f'https://example.org/article/{i}',
                                            'title': title, 'source': 'fixture', 'seed': False}],
                    'presentation': f'{title}\n\nBody {i}',
                    'createdAt': '2026-11-22T00:00:00Z',
                    'cacheScope': scope,
                    'validUntil': now + 3600,
                    'recommendationGeneration': 1,
                    'evidenceSupport': {'version': 1, 'reason': 'Verified upstream fixture.'},
                }
                card['evidenceSupport']['contentKey'] = content_key(card)
                cards.append(card)
            foreign_refill = {
                'id': 'foreignrefill001',
                'status': 'running',
                'createdAt': now - 30,
                'startedAt': now - 29,
                'heartbeatAt': now,
                'pid': os.getpid(),
                'target': 100,
                'count': 90,
                'published': 11,
                'scope': scope,
                'request': {'project': str(root), 'execution': {'agent': 'trae', 'provider': 'traex'}},
            }
            foreign_todo = {
                'id': 'foreigntodo0001',
                'status': 'running',
                'createdAt': now - 20,
                'startedAt': now - 19,
                'heartbeatAt': now,
                'pid': os.getpid(),
                'scope': todo_scope,
                'request': {'project': str(root), 'execution': {'agent': 'trae', 'provider': 'traex'}},
            }
            state = app.feed.state()
            state.update(cards=cards, exposures=[], jobs={scope: foreign_refill}, todoJobs={todo_scope: foreign_todo})
            app.feed.save(state)
            stdout, stderr = io.StringIO(), io.StringIO()
            with patch('tide.core.host_runtime.hold_delivery_jobs') as wait, \
                    patch('sys.stdout', stdout), patch('sys.stderr', stderr):
                rc = main(['--data-dir', str(root/'skill'), '--settings-dir', str(root),
                           'show', '--project', str(root), '--agent', 'trae',
                           '--format', 'display', '--localized-status', '--wait', '1200',
                           '--conversation-language', 'zh-CN', '--keep-alive'])
            self.assertEqual(rc, 0, stderr.getvalue())
            wait.assert_not_called()
            self.assertEqual(stderr.getvalue(), '')
            payload = json.loads(stdout.getvalue())
            self.assertEqual(len(payload['choices']), 5)

    def test_keep_alive_holds_only_spawned_job_and_ignores_foreign_job(self):
        from tide.core.job_registry import record_observed_job, record_spawned_job, reset_job_ownership
        reset_job_ownership()
        self.addCleanup(reset_job_ownership)
        now = time.time()
        foreign = {'id': 'foreign-refill', 'createdAt': now, 'startedAt': now,
                   'heartbeatAt': now, 'status': 'running', 'pid': os.getpid()}
        spawned = {'id': 'spawned-todo', 'createdAt': now, 'startedAt': now,
                   'heartbeatAt': now, 'status': 'running', 'pid': os.getpid()}
        record_observed_job(foreign)
        record_spawned_job(spawned['id'])
        store = Mock()
        store.state.side_effect = [
            {'jobs': {'scope': foreign}, 'todoJobs': {'todo': spawned}},
            {'jobs': {'scope': foreign}, 'todoJobs': {'todo': {**spawned, 'status': 'completed', 'pid': None}}},
        ]
        with patch('time.sleep') as sleep:
            hold_delivery_jobs(store, {'refill': foreign, 'todoRefresh': spawned})
        self.assertEqual(sleep.call_count, 1)

    def test_permission_environment_alone_does_not_identify_sandbox(self):
        with patch.dict(os.environ, {'TRAE_SANDBOX_NEW_PERMISSION':'1'}), \
                patch('tide.core.host_runtime.loaded_images', return_value=[]):
            self.assertFalse(command_scoped_sandbox())
        with patch('tide.core.host_runtime.loaded_images', return_value=[
            '/Applications/Trae CN.app/Contents/Resources/app/modules/sandbox/unified/libsandbox.dylib']):
            self.assertTrue(command_scoped_sandbox())
        with patch('tide.core.host_runtime.loaded_images', return_value=[
            '/private/tmp/.sboxcache_501/vm_Trae/.sandbox_exec/usr/bin/python3',
            '/usr/lib/system/libsystem_sandbox.dylib']):
            self.assertTrue(command_scoped_sandbox())

    def test_sandbox_marker_does_not_block_normal_runtime(self):
        with tempfile.TemporaryDirectory() as tmp, \
                patch('tide.core.host_runtime.command_scoped_sandbox', return_value=True), \
                patch('tide.app.skill_cli._main',return_value=0) as execute:
            root=Path(tmp)/'not-created'
            args=['--settings-dir',str(root),'show','--agent','trae']
            self.assertEqual(main(args),0)
            execute.assert_called_once_with(args)

    def test_runtime_failure_is_not_converted_to_host_switch_request(self):
        with tempfile.TemporaryDirectory() as tmp, \
                patch('tide.app.skill_cli._main',return_value=1) as execute:
            args=['--settings-dir',tmp,'show','--agent','trae']
            self.assertEqual(main(args),1)
            execute.assert_called_once_with(args)

    def test_unusable_state_directory_reports_actual_failure_before_execution(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/'private-state-path'
            root.write_text('existing file')
            output=io.StringIO()
            with patch('sys.stderr',output), patch('tide.app.skill_cli._main') as execute:
                self.assertEqual(main(['--settings-dir',str(root),'show','--agent','trae']),1)
            execute.assert_not_called()
            failure=json.loads(output.getvalue())
            self.assertEqual(failure['code'],'local_state_unavailable')
            self.assertEqual(failure['operation'],'activity_lease')
            self.assertIsInstance(failure['errno'],int)
            self.assertNotIn(str(root),output.getvalue())
            self.assertEqual(root.read_text(),'existing file')

    def test_recovery_reports_observation_time_not_invented_runtime(self):
        job={'id':'a','createdAt':100,'startedAt':101,'heartbeatAt':120,
             'status':'running','pid':1000,'generated':6,'request':{'execution':{'agent':'trae','provider':'traex'}}}
        with patch('tide.core.job_state.alive',return_value=False):recover({'a':job},'refill',600)
        view=public(job,'refill')
        self.assertEqual(view['durationSeconds'],19)
        self.assertEqual(view['recoveredAt'],600)
        self.assertEqual(view['failure']['reason'],'worker_exited')
        self.assertTrue(view['durationEstimated'])
        self.assertEqual(view['execution']['provider'],'traex')

    def test_archived_search_keeps_model_selection_without_query_text(self):
        job={'id':'a','createdAt':100,'status':'completed','calls':[{
            'stage':'social-search','workers':[{'channel':'web','model':'fixture',
              'modelSelection':{'requested':'auto','selected':'fixture','fallbackReason':'auto_not_in_catalog'},
              'queries':['PRIVATE USER CONTEXT']}]}]}
        view=public(job,'refill')
        self.assertEqual(view['calls'][0]['workers'][0]['modelSelection']['selected'],'fixture')
        self.assertNotIn('PRIVATE',json.dumps(view))

    def test_keep_alive_skips_todo_respawn_when_foreign_refill_running_and_todos_ready(self):
        from tide.app.application import Application
        from tide.core.settings import write_json
        from tide.recommendation.quality.evidence_quality import content_key
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = Application(root)
            req = app.request({'project': str(root), 'agent': 'trae', 'language': 'zh-CN'})
            scope = app.feed.scope(req)
            todo_scope = app.todos.scope(req)
            now = time.time()
            cards = []
            for i in range(1, 12):
                title = f'Ready topic {i}'
                card = {
                    'id': f'idea-{i:024x}',
                    'title': title,
                    'hook': f'{title} explains a concrete mechanism.',
                    'why': 'Verified discovery.',
                    'category': str(i % 4),
                    'direction': '自由探索',
                    'references': [],
                    'externalReferences': [{'web_id': f'web-{i}', 'url': f'https://example.org/a/{i}',
                                            'title': title, 'source': 'fixture', 'seed': False}],
                    'presentation': f'{title}\n\nBody {i}',
                    'createdAt': '2026-11-22T00:00:00Z',
                    'cacheScope': scope,
                    'validUntil': now + 3600,
                    'recommendationGeneration': 1,
                    'evidenceSupport': {'version': 1, 'reason': 'Verified fixture.'},
                }
                card['evidenceSupport']['contentKey'] = content_key(card)
                cards.append(card)
            todos = {
                f'todo-{i}': {
                    'id': f'todo-{i}', 'scope': todo_scope, 'status': 'open',
                    'certainty': 'confirmed', 'userIntent': True, 'recommendationGeneration': 1,
                    'title': f'Actionable task {i}', 'summary': f'Summary {i}',
                    'nextStep': f'Step {i}', 'presentation': f'Actionable task {i}\n\nSummary {i}',
                    'project': str(root), 'sources': [], 'request': req,
                    'createdAt': '2026-11-22T00:00:00Z',
                    'updatedAt': now - i, 'checkedAt': now, 'version': 1,
                }
                for i in (1, 2)
            }
            foreign_refill = {
                'id': 'foreignrefill002', 'status': 'running',
                'createdAt': now - 30, 'startedAt': now - 29, 'heartbeatAt': now,
                'pid': os.getpid(), 'target': 100, 'count': 90, 'published': 11,
                'scope': scope, 'request': {'project': str(root), 'execution': {'agent': 'trae', 'provider': 'traex'}},
            }
            expired_partial_todo = {
                'id': 'oldtodo0002', 'status': 'partial',
                'createdAt': now - 300, 'startedAt': now - 299, 'finishedAt': now - 120,
                'retryAt': now - 60, 'scope': todo_scope, 'request': req,
            }
            state = app.feed.state()
            state.update(cards=cards, todos=todos, exposures=[],
                         jobs={scope: foreign_refill}, todoJobs={todo_scope: expired_partial_todo})
            app.feed.save(state)
            stdout, stderr = io.StringIO(), io.StringIO()
            with patch('tide.core.host_runtime.hold_delivery_jobs') as wait, \
                    patch('sys.stdout', stdout), patch('sys.stderr', stderr):
                rc = main(['--data-dir', str(root/'skill'), '--settings-dir', str(root),
                           'show', '--project', str(root), '--agent', 'trae',
                           '--format', 'display', '--localized-status', '--wait', '1200',
                           '--conversation-language', 'zh-CN', '--keep-alive'])
            self.assertEqual(rc, 0, stderr.getvalue())
            wait.assert_not_called()
            self.assertEqual(stderr.getvalue(), '')
            payload = json.loads(stdout.getvalue())
            self.assertEqual(len(payload['choices']), 5)

    def test_keep_alive_exits_immediately_when_high_stock_remains_on_warm_show(self):
        from types import SimpleNamespace
        from tide.app.application import Application
        from tide.core.job_registry import record_observed_job
        from tide.core.settings import write_json
        from tide.core.feed_policy import KEEP_ALIVE_WATERMARK
        from tide.recommendation.quality.evidence_quality import content_key
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = Application(root)
            req = app.request({'project': str(root), 'agent': 'trae', 'language': 'zh-CN'})
            scope = app.feed.scope(req)
            now = time.time()
            def build_cards(total):
                out = []
                for i in range(1, total + 1):
                    title = f'High reserve card {i}'
                    card = {
                        'id': f'idea-{i:024x}',
                        'title': title,
                        'hook': f'{title} explains a concrete mechanism.',
                        'why': 'Verified fixture.',
                        'category': str(i % 4),
                        'direction': '自由探索',
                        'references': [],
                        'externalReferences': [{'web_id': f'web-hr-{i}', 'url': f'https://example.org/hr/{i}',
                                                'title': title, 'source': f'pub{i % 6}.org', 'seed': False}],
                        'presentation': f'{title}\n\nBody {i}',
                        'createdAt': '2026-11-22T00:00:00Z',
                        'cacheScope': scope,
                        'validUntil': now + 3600,
                        'recommendationGeneration': 1,
                        'evidenceSupport': {'version': 1, 'reason': 'Verified fixture.'},
                    }
                    card['evidenceSupport']['contentKey'] = content_key(card)
                    out.append(card)
                return out

            # 1) Above 75% watermark without a local daemon: instant exit, no Popen.
            state = app.feed.state()
            state.update(cards=build_cards(KEEP_ALIVE_WATERMARK + 10), exposures=[], jobs={}, todoJobs={})
            app.feed.save(state)
            stdout, stderr = io.StringIO(), io.StringIO()
            with patch('tide.core.host_runtime.hold_delivery_jobs') as wait, \
                    patch('tide.core.job_registry.subprocess.Popen', side_effect=AssertionError('should not spawn on high stock')), \
                    patch('sys.stdout', stdout), patch('sys.stderr', stderr):
                rc = main(['--data-dir', str(root/'skill'), '--settings-dir', str(root),
                           'show', '--project', str(root), '--agent', 'trae',
                           '--format', 'display', '--localized-status', '--wait', '1200',
                           '--conversation-language', 'zh-CN', '--keep-alive'])
            self.assertEqual(rc, 0, stderr.getvalue())
            wait.assert_not_called()
            payload = json.loads(stdout.getvalue())
            self.assertEqual(len(payload['choices']), 5)

            # 2) Above 75% watermark (e.g. 95 remaining) WITH a live local daemon: delegates refill AND exits immediately!
            state = app.feed.state()
            state.update(cards=build_cards(100), exposures=[], jobs={}, todoJobs={}, deliveries={})
            app.feed.save(state)
            def fake_delegate(store, command, job_id):
                record_observed_job({'id': job_id, 'status': 'queued'})
                return SimpleNamespace(pid=99999, delegated=True)
            stdout2, stderr2 = io.StringIO(), io.StringIO()
            with patch('tide.core.job_registry.daemon_available', return_value=True), \
                    patch('tide.core.job_registry._delegate_worker_to_daemon', side_effect=fake_delegate) as delegated, \
                    patch('tide.core.host_runtime.hold_delivery_jobs') as wait2, \
                    patch('tide.core.job_registry.subprocess.Popen', side_effect=AssertionError('daemon should adopt worker')), \
                    patch('sys.stdout', stdout2), patch('sys.stderr', stderr2):
                rc2 = main(['--data-dir', str(root/'skill'), '--settings-dir', str(root),
                            'show', '--project', str(root), '--agent', 'trae',
                            '--format', 'display', '--localized-status', '--wait', '1200',
                            '--conversation-language', 'zh-CN', '--keep-alive'])
            self.assertEqual(rc2, 0, stderr2.getvalue())
            delegated.assert_called_once()
            wait2.assert_not_called()
            payload2 = json.loads(stdout2.getvalue())
            self.assertEqual(len(payload2['choices']), 5)
            saved_job = app.feed.state()['jobs'][scope]
            self.assertEqual((saved_job['status'], saved_job['count'], saved_job['pid']), ('queued', 5, 99999))

            # 3) Below 75% watermark (e.g. 60 remaining, long before 24): starts replenishment even without a daemon!
            state = app.feed.state()
            state.update(cards=build_cards(65), exposures=[], jobs={}, todoJobs={}, deliveries={})
            app.feed.save(state)
            launched = []
            res3 = app.feed.show(
                req, defer_high_stock_refill=True,
                launch=lambda jid: (launched.append(jid), SimpleNamespace(pid=88888))[1],
                todo_launch=lambda _: SimpleNamespace(pid=88889),
            )
            self.assertEqual(res3['remaining'], 60)
            self.assertEqual(len(launched), 1)
            self.assertEqual(res3['refill']['status'], 'queued')
