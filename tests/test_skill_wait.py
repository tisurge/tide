"""Cold-start waiting must not slow cached delivery or break delivery receipts."""
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tide.app.application import Application
from tide.core.settings import write_json
from tide.app.skill_display import display_result


class WaitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.app = Application(Path(self.tmp.name))
        self.raw = {'project': self.tmp.name, 'history': 'off', 'external': 'off',
                    'types': ['knowledge'], 'language': 'en'}

    def seed(self, count=1):
        state = self.app.feed.state()
        for _ in range(count):
            index = len(state['cards']) + 1
            state['cards'].append({'id': 'idea-'+f'{index:024x}', 'title': str(index)*30, 'category': str(index),
                'createdAt': '2026-10-19T00:00:00Z', 'presentation': 'A first result',
                'cacheScope': self.app.feed.scope(self.app.request(self.raw)),
                'validUntil': time.time()+3600, 'externalReferences': []})
        self.app.feed.save(state)

    def test_warm_cache_never_polls_or_sleeps(self):
        self.seed()
        with patch.object(self.app.feed, 'launch', return_value=SimpleNamespace(pid=os.getpid())), \
             patch.object(self.app.feed, 'status', side_effect=AssertionError('warm poll')), \
             patch('time.sleep', side_effect=AssertionError('warm sleep')):
            result = self.app.recommend_wait(self.raw, 'warm', progress=lambda _: self.fail('warm progress'))
        self.assertEqual(len(result['cards']), 1)
        self.assertEqual(self.app.recommend(self.raw, 'warm', False)['cards'], result['cards'])

    def test_empty_receipt_resumes_and_delivers_only_once(self):
        progress = []
        def replenish(_):
            # Four cards must stay unconsumed until the requested fifth arrives.
            self.assertEqual(len(self.app.feed.state()['exposures']), 0)
            self.seed(4 if not self.app.feed.state()['cards'] else 1)
        with patch.object(self.app.feed, 'launch', return_value=SimpleNamespace(pid=os.getpid())) as launch, \
             patch('time.sleep', side_effect=replenish) as sleep:
            result = self.app.recommend_wait(self.raw, 'cold', progress=progress.append)
        self.assertEqual(len(result['cards']), 5)
        self.assertEqual(sleep.call_count, 2)
        self.assertEqual(launch.call_count, 1)
        self.assertEqual(len(progress), 1)
        self.assertEqual(progress[0]['waitStatus'], 'preparing')
        self.assertEqual(progress[0]['waitAvailable'], 0)
        self.assertEqual(progress[0]['waitThreshold'], 5)
        retry = self.app.recommend_wait(self.raw, 'cold')
        self.assertEqual(retry['cards'], result['cards'])
        self.assertEqual(retry['refill']['id'], result['refill']['id'])
        self.assertEqual(retry['refill']['status'], 'queued')
        self.assertEqual(len(self.app.feed.state()['exposures']), 5)

    def test_other_process_fulfils_receipt_while_original_caller_is_waiting(self):
        other = Application(Path(self.tmp.name))
        delivered = []
        def finish_elsewhere(_):
            if delivered:
                self.fail('the fulfilled receipt should return without waiting for new inventory')
            self.seed(5)
            delivered.extend(other.recommend_wait(self.raw, 'shared-cold')['cards'])
        with patch.object(self.app.feed, 'launch', return_value=SimpleNamespace(pid=os.getpid())), \
             patch('time.sleep', side_effect=finish_elsewhere):
            received = self.app.recommend_wait(self.raw, 'shared-cold')
        self.assertEqual(received['cards'], delivered)
        self.assertTrue(received['reused'])
        self.assertEqual(len(self.app.feed.state()['exposures']), 5)

    def test_explicit_minimum_applies_to_partially_stocked_cache(self):
        self.seed(1)
        with patch.object(self.app.feed, 'launch', return_value=SimpleNamespace(pid=os.getpid())), \
             patch('time.sleep', side_effect=lambda _: self.seed(2)) as wait:
            received = self.app.recommend_wait(self.raw, 'warm-minimum', min_ready=3)
        self.assertEqual(len(received['cards']), 3)
        wait.assert_called_once()

    def test_exhausted_offline_input_ends_without_starting_identical_jobs(self):
        def exhausted(_):
            if launches.call_count != 1:
                self.fail('restarted identical input')
            current = next(iter(self.app.feed.state()['jobs'].values()))
            self.app.feed.job_update(current['id'], status='failed', stopReason='sample_empty', retryAt=0)
        with patch.object(self.app.feed, 'launch', return_value=SimpleNamespace(pid=os.getpid())) as launches, \
             patch('time.sleep', side_effect=exhausted):
            result = self.app.recommend_wait(self.raw, 'finite-input')
        self.assertEqual(result['waitStatus'], 'finished')
        launches.assert_called_once()

    def test_cold_delivery_replenishes_stock_after_producer_finishes(self):
        self.app.settings.set('generation', {'stockTarget':1, 'maxCallsPerJob':10, 'maxWaves':1})
        self.raw['count'] = 1
        def finish(_):
            self.seed()
            job = next(iter(self.app.feed.state()['jobs'].values()))
            self.app.feed.job_update(job['id'], status='completed', generated=1)
        with patch.object(self.app.feed, 'launch', return_value=SimpleNamespace(pid=os.getpid())) as launch, \
             patch('time.sleep', side_effect=finish):
            result = self.app.recommend_wait(self.raw, 'cold-reserve')
        self.assertEqual(len(result['cards']), 1)
        self.assertEqual(launch.call_count, 2)
        self.assertEqual(result['refill']['status'], 'queued')
        self.assertEqual(result['refill']['id'], self.app.jobs()['active'][0]['id'])
        self.assertEqual(self.app.recommend(self.raw, 'cold-reserve', False)['refill'], result['refill'])

    def test_short_lock_contention_does_not_end_cold_wait(self):
        from tide.core.settings import LockBusyError
        original=self.app.feed.status
        attempts=[]
        def status(request, **kwargs):
            attempts.append(1)
            if len(attempts)==1:raise LockBusyError('busy')
            self.seed(5)
            return original(request, **kwargs)
        with patch.object(self.app.feed,'launch',return_value=SimpleNamespace(pid=os.getpid())) as launch, \
             patch.object(self.app.feed,'status',side_effect=status), patch('time.sleep'):
            result=self.app.recommend_wait(self.raw,'busy-once')
        self.assertEqual(len(result['cards']),5)
        self.assertEqual(launch.call_count,1)
        self.assertEqual(len(self.app.feed.state()['exposures']),5)

    def test_stopped_below_explicit_minimum_preserves_cards(self):
        def stop(_):
            self.seed(4)
            state = self.app.feed.state()
            for job in state['jobs'].values():
                job.update(status='partial', error='fixture exhausted')
            self.app.feed.save(state)
        with patch.object(self.app.feed, 'launch', return_value=SimpleNamespace(pid=os.getpid())), \
             patch('time.sleep', side_effect=stop):
            result = self.app.recommend_wait(self.raw, min_ready=5)
        self.assertEqual(result['cards'], [])
        self.assertEqual(result['waitAvailable'], 4)
        self.assertIn('4/5', display_result(result)['display'])
        self.assertEqual(len(self.app.feed.state()['exposures']), 0)

    def test_old_preset_receipt_does_not_satisfy_wait(self):
        state=self.app.feed.state()
        scope=self.app.feed.scope(self.app.request(self.raw))
        state.setdefault('deliveries',{})['preset-retry']={
            'scope':scope,
            'result':{'cards':[{'id':'starter-1','title':'Legacy preset'}],'starterTopics':True,'requestId':'preset-retry'},
        }
        self.app.feed.save(state)
        with patch.object(self.app.feed,'launch',return_value=SimpleNamespace(pid=os.getpid())), \
             patch('time.sleep',side_effect=lambda _:self.seed(5)):
            result=self.app.recommend_wait(self.raw,'preset-retry')
        self.assertEqual(len(result['cards']),5)
        self.assertFalse(result.get('starterTopics'))
        self.assertNotIn('starter-1',{c['id'] for c in result['cards']})

    def test_partial_wave_cooldown_is_polled_until_fifth_card_arrives(self):
        ticks=[]
        def advance(_):
            ticks.append(1)
            state=self.app.feed.state()
            if len(ticks)==1:
                for job in state['jobs'].values():
                    job.update(status='partial',stopReason='wave_limit',retryAt=time.time()+60)
                self.app.feed.save(state);self.seed(4)
            elif len(ticks)==2:
                self.assertFalse(state.get('exposures'))
                for job in state['jobs'].values():job['retryAt']=0
                self.app.feed.save(state)
            elif len(ticks)==3:self.seed(1)
            else:self.fail('Did not deliver immediately at five cards')
        with patch.object(self.app.feed,'launch',return_value=SimpleNamespace(pid=os.getpid())) as launch, \
             patch('time.sleep',side_effect=advance):
            result=self.app.recommend_wait(self.raw)
        self.assertEqual(len(result['cards']),5)
        self.assertEqual(launch.call_count,2)
        self.assertEqual(len(ticks),3)

    def test_display_footer_is_localized_and_only_present_with_cards(self):
        for language,ending in [('en','Invoke Tide again for another batch.'),('zh-CN','想换一批，再调用 Tide。')]:
            result={'language':language,'requestId':'footer','cards':[{'id':'one','kind':'knowledge','presentation':'Content'}]}
            self.assertTrue(display_result(result)['display'].endswith(ending))
            self.assertNotIn(ending,display_result({**result,'cards':[]})['display'])

    def test_empty_failure_never_claims_existing_cards_and_localizes_todo_reason(self):
        result = {'language':'en','requestId':'failed','cards':[],
                  'waitStatus':'finished','waitThreshold':5,'waitAvailable':0,
                  'todoRefresh':{'status':'partial'}}
        display = display_result(result)['display']
        self.assertIn('Preparation is incomplete.', display)
        self.assertNotIn('remain available', display)
        self.assertNotRegex(display, '[\u3400-\u9fff]')
        reason = 'The selected model is unavailable for this Codex CLI or account. Update Codex or select a model supported by this account.'
        result['todoRefresh']['analysisErrors'] = [reason]
        self.assertIn(reason,display_result(result)['display'])
        display = display_result({**result,'language':'zh-CN'})['display']
        self.assertIn('当前 Codex CLI 或账号无法使用所选模型',display)
        self.assertNotIn('selected model',display)

    def test_wait_uses_configured_count_and_per_request_override(self):
        self.app.settings.set('defaults.count', 8)
        for override, expected in (({},8), ({'count':3},3)):
            with self.subTest(override=override):
                self.app.feed.save({'cards':[]})
                progress=[]
                with patch.object(self.app.feed,'launch',return_value=SimpleNamespace(pid=os.getpid())), \
                     patch('time.sleep',side_effect=lambda _:self.seed(expected)):
                    result=self.app.recommend_wait({**self.raw,**override},progress=progress.append)
                self.assertEqual(progress[0]['waitThreshold'],expected)
                self.assertEqual(len(result['cards']),expected)

    def test_partial_understanding_failure_is_localized_without_hiding_cards(self):
        result={'language':'zh-CN','requestId':'partial-understanding',
                'cards':[{'id':'real-card','kind':'knowledge','presentation':'已通过质检的推荐'}],
                'todoRefresh':{'status':'partial','analysisErrors':['Invalid task state in session understanding.']}}
        rendered=display_result(result)
        self.assertIn('待办列表可能尚不完整',rendered['display'])
        self.assertNotIn('Invalid task state',rendered['display'])
        self.assertEqual(rendered['choices'][0]['id'],'real-card')
        self.assertIn('Invalid task state',display_result({**result,'language':'en'})['display'])
        result['todoRefresh']['analysisErrors'] = ['TraeX did not return a valid structured result.']
        self.assertIn('TraeX 未返回有效的结构化结果',display_result(result)['display'])
        self.assertIn('TraeX did not return a valid structured result',display_result({**result,'language':'en'})['display'])

    def test_threshold_is_checked_inside_delivery_lock(self):
        self.seed(9)
        result = self.app.feed.show(self.app.request(self.raw), refill=False, minimum_ready=10)
        self.assertFalse(result['cards'])
        self.assertEqual(len(self.app.feed.state()['exposures']), 0)
        self.seed()
        result = self.app.feed.show(self.app.request(self.raw), limit=2,
                                   refill=False, minimum_ready=10)
        self.assertEqual(len(result['cards']), 2)
        self.assertEqual(result['remaining'], 8)

    def test_no_refill_does_not_wait(self):
        with patch.object(self.app.feed, 'status', side_effect=AssertionError('poll')):
            result = self.app.recommend_wait(self.raw, refill=False)
        self.assertFalse(result['cards'])

    def test_timeout_then_resume_same_request(self):
        with patch.object(self.app.feed, 'launch', return_value=SimpleNamespace(pid=os.getpid())):
            result = self.app.recommend_wait(self.raw, 'timeout', timeout=0.01)
        self.assertEqual(result['waitStatus'], 'timeout')
        self.assertIn('Timed out', display_result(result)['display'])
        self.seed()
        result = self.app.recommend_wait(self.raw, 'timeout')
        self.assertEqual(len(result['cards']), 1)

    def test_wait_timeout_delivers_partial_batch_once(self):
        with patch.object(self.app.feed, 'launch', return_value=SimpleNamespace(pid=os.getpid())):
            result = self.app.recommend_wait(self.raw, 'partial', timeout=.1, progress=lambda _: self.seed(2))
        self.assertEqual(len(result['cards']), 2)
        self.assertTrue(result['waitedForStock'])
        self.assertEqual(self.app.recommend_wait(self.raw, 'partial')['cards'], result['cards'])
        self.assertEqual(len(self.app.feed.state()['exposures']), 2)

    def test_terminal_failure_stops_without_sleep(self):
        with patch.object(self.app.feed, 'launch', side_effect=OSError('fixture failure')), \
             patch('time.sleep', side_effect=AssertionError('sleep')):
            result = self.app.recommend_wait(self.raw)
        self.assertEqual(result['waitStatus'], 'finished')
        self.assertEqual(result['refill']['status'], 'failed')
        self.assertIn('Background refill:', display_result(result)['display'])

    def test_wait_does_not_count_todos_excluded_from_delivery(self):
        for raw in (self.raw,{**self.raw,'types':['knowledge','todo']},
                    {**self.raw,'history':'all','mode':'learn','types':['knowledge','todo']}):
            with self.subTest(raw=raw):
                status={'available':0,'refill':{'status':'failed'},
                        'todos':{'actionable':8,'refresh':{'status':'running'}}}
                with patch.object(self.app.feed,'show',return_value={'cards':[],'requestId':'empty'}), \
                     patch.object(self.app.feed,'status',return_value=status), \
                     patch('time.sleep',side_effect=AssertionError('unexpected wait')):
                    result=self.app.recommend_wait(raw)
                self.assertEqual(result['waitAvailable'],0)

    def test_todo_only_wait_can_reach_explicit_multiple_item_threshold(self):
        raw={**self.raw,'types':['todo'],'history':'all','count':3}
        empty={'cards':[],'requestId':'todos'}
        ready={'cards':[{'id':str(i)} for i in range(3)],'requestId':'todos'}
        status={'available':0,'refill':{'status':'idle'},
                'todos':{'actionable':3,'refresh':{'status':'completed'}}}
        with patch.object(self.app.feed,'show',side_effect=[empty,ready]) as show, \
             patch.object(self.app.feed,'status',return_value=status), \
             patch('time.sleep',side_effect=AssertionError('ready todos must return')):
            result=self.app.recommend_wait(raw,min_ready=3)
        self.assertEqual(len(result['cards']),3)
        self.assertEqual(show.call_args.kwargs['minimum_ready'],3)

    def test_warmup_waits_for_ten_without_consuming_cards_and_surfaces_background_refresh(self):
        ticks = []
        progress = []

        def advance(_):
            ticks.append(len(ticks))
            self.seed(4 if len(ticks) == 1 else 6)

        with patch('tide.app.diagnostics.cli_capabilities', return_value={'installed': True, 'compatible': True, 'missingFlags': []}), \
             patch.object(self.app.feed, 'launch', return_value=SimpleNamespace(pid=os.getpid())) as launch, \
             patch('time.sleep', side_effect=advance):
            warmed = self.app.warmup(self.raw, progress=progress.append)
        self.assertEqual(warmed['status'], 'ready')
        self.assertEqual(warmed['available'], 10)
        self.assertEqual(warmed['readyTarget'], 10)
        self.assertEqual(warmed['stockTarget'], 100)
        self.assertTrue(warmed['backgroundRunning'])
        self.assertEqual(launch.call_count, 1)
        self.assertEqual([item['available'] for item in progress], [0, 4])
        # Warmup must never consume cards or create delivery receipts.
        self.assertEqual(self.app.feed.state().get('exposures', []), [])
        self.assertEqual(self.app.feed.state().get('deliveries', {}), {})
        with patch.object(self.app.feed, 'launch', return_value=SimpleNamespace(pid=os.getpid())):
            first_batch = self.app.recommend(self.raw)
            second_batch = self.app.recommend(self.raw)
        self.assertEqual(len(first_batch['cards']), 5)
        self.assertEqual(first_batch['remaining'], 5)
        self.assertEqual(len(second_batch['cards']), 5)
        self.assertEqual(second_batch['remaining'], 0)
        first_display = display_result(first_batch)['display']
        second_display = display_result(second_batch)['display']
        self.assertIn('Background refresh is queued (5 unread in reserve, target 100).', first_display)
        self.assertIn('Background refresh is queued (0 unread in reserve, target 100).', second_display)
        self.assertTrue(first_display.endswith('Invoke Tide again for another batch.'))
        zh_display = display_result({**first_batch, 'language': 'zh-CN'})['display']
        self.assertIn('后台刷新已排队（当前待读余量 5 条，目标 100 条）。', zh_display)
        self.assertTrue(zh_display.endswith('想换一批，再调用 Tide。'))

    def test_warmup_skips_when_provider_unavailable_or_already_stocked(self):
        with patch('tide.app.diagnostics.cli_capabilities', return_value={'installed': False, 'compatible': False, 'missingFlags': []}), \
             patch.object(self.app.feed, 'launch', side_effect=AssertionError('must not launch')):
            skipped = self.app.warmup(self.raw)
        self.assertEqual(skipped['status'], 'skipped')
        self.assertEqual(skipped['reason'], 'provider_unavailable')
        self.seed(12)
        with patch.object(self.app.feed, 'launch', side_effect=AssertionError('already warm')):
            already = self.app.warmup(self.raw)
        self.assertEqual(already['status'], 'ready')
        self.assertEqual(already['available'], 12)
        self.assertFalse(already['backgroundRunning'])

    def test_warmup_cli_keep_alive_emits_warmed_marker_and_holds_background_job(self):
        import io
        import json
        from contextlib import redirect_stdout, redirect_stderr
        from tide.app import skill_cli
        req = self.app.request({'project': self.tmp.name, 'history': 'off', 'external': 'off', 'language': 'zh-CN'})
        scope = self.app.feed.scope(req)
        now = time.time()
        cards = [{'id': f'idea-{i:024x}', 'title': str(i)*30, 'category': str(i),
                  'createdAt': '2026-10-19T00:00:00Z', 'presentation': 'A first result',
                  'cacheScope': scope, 'validUntil': now+3600, 'externalReferences': []}
                 for i in range(1, 11)]
        state = {'cards': cards, 'jobs': {self.app.feed.job_key(scope, req): {
            'id': 'job-1', 'status': 'running', 'target': 100, 'pid': os.getpid(), 'createdAt': now, 'heartbeatAt': now}}}
        self.app.feed.save(state)
        held = []
        out, err = io.StringIO(), io.StringIO()
        with patch('tide.core.host_runtime.hold_delivery_jobs', side_effect=lambda _, d: held.append(d['status'])), \
             redirect_stdout(out), redirect_stderr(err):
            rc = skill_cli.main(['--data-dir', str(self.app.feed.directory),
                                 '--settings-dir', str(self.app.directory),
                                 'warmup', '--project', self.tmp.name, '--history', 'off', '--external', 'off',
                                 '--language', 'zh-CN', '--localized-status', '--keep-alive'])
        self.assertEqual(rc, 0)
        payload = json.loads(out.getvalue())
        self.assertIn('已准备好首批 10 条个性化推荐', payload['summary'])
        self.assertIn('补充至 100 条', payload['summary'])
        self.assertIn('TIDE_WARMED:', err.getvalue())
        self.assertEqual(held, ['ready'])

    def test_display_background_refresh_variants_and_idle_silence(self):
        cards = [{'id': 'one', 'kind': 'knowledge', 'presentation': 'Card body'}]
        en_running = display_result({'language': 'en', 'requestId': 'r1', 'cards': cards,
                                     'remaining': 12, 'refill': {'status': 'running', 'target': 100}})['display']
        self.assertIn('Background refresh is preparing more recommendations (12 unread in reserve, target 100).', en_running)
        self.assertTrue(en_running.endswith('Invoke Tide again for another batch.'))
        zh_refresh = display_result({'language': 'zh-CN', 'requestId': 'r2', 'cards': cards,
                                     'remaining': 100, 'refill': {'status': 'running', 'target': 100, 'refreshOnly': True}})['display']
        self.assertIn('后台正在结合近期新会话刷新推荐（当前待读余量 100 条）。', zh_refresh)
        zh_todo = display_result({'language': 'zh-CN', 'requestId': 'r3', 'cards': cards,
                                  'refill': {'status': 'stocked'}, 'todoRefresh': {'status': 'queued'}})['display']
        self.assertIn('待办同步已排队。', zh_todo)
        idle = display_result({'language': 'zh-CN', 'requestId': 'r4', 'cards': cards,
                               'remaining': 40, 'refill': {'status': 'stocked', 'target': 100}})['display']
        self.assertNotIn('后台正在', idle)

    def test_warmup_staggers_todo_worker_until_initial_cards_arrive_on_cold_start(self):
        events = []
        raw = {'project': self.tmp.name, 'history': 'all', 'external': 'off'}
        req = self.app.delivery_request(raw, refill=True)
        scope = self.app.feed.scope(req)
        ticks = []

        def seed_scope(count):
            state = self.app.feed.state()
            base = len(state['cards'])
            now = time.time()
            state['cards'] += [
                {'id': f'idea-{base+i:024x}', 'title': f'Cold card {base+i}', 'category': str(base+i),
                 'createdAt': '2026-10-19T00:00:00Z', 'presentation': 'A first result',
                 'cacheScope': scope, 'validUntil': now+3600, 'externalReferences': []}
                for i in range(1, count+1)
            ]
            self.app.feed.save(state)

        def advance(_):
            ticks.append(len(ticks))
            seed_scope(4 if len(ticks) == 1 else 6)

        with patch('tide.app.diagnostics.cli_capabilities', return_value={'installed': True, 'compatible': True, 'missingFlags': []}), \
             patch.object(self.app.feed, 'launch', side_effect=lambda _: events.append(('refill', len(ticks))) or SimpleNamespace(pid=os.getpid())), \
             patch.object(self.app.todos, 'launch', side_effect=lambda _: events.append(('todo', len(ticks))) or SimpleNamespace(pid=os.getpid())), \
             patch('time.sleep', side_effect=advance):
            warmed = self.app.warmup(raw)
        self.assertEqual(warmed['status'], 'ready')
        # Refill starts at tick 0; todo refresh waits until >= 4 cards are available (tick 1).
        self.assertEqual(events, [('refill', 0), ('todo', 1)])

    def test_cold_start_wait_emits_stage_and_graded_completion_notice(self):
        progress = []
        def step(_):
            if len(progress) == 1:
                self.seed(5)
        with patch.object(self.app.feed, 'launch', return_value=SimpleNamespace(pid=os.getpid())), \
             patch('time.sleep', side_effect=step):
            result = self.app.recommend_wait(self.raw, 'cold-notice', progress=progress.append)
        self.assertTrue(progress)
        self.assertTrue(progress[0]['coldStart'])
        self.assertIn('waitStage', progress[0])
        self.assertTrue(result.get('coldStart'))
        self.assertTrue(result.get('waitedForStock'))
        en_text = display_result({**result, 'language': 'en', 'remaining': 0, 'refill': {'status': 'running', 'target': 100}})['display']
        zh_text = display_result({**result, 'language': 'zh-CN', 'remaining': 0, 'refill': {'status': 'running', 'target': 100}})['display']
        self.assertIn('Initial cold start is complete', en_text)
        self.assertIn('return instantly from cache', en_text)
        self.assertIn('首次冷启动已完成', zh_text)
        self.assertIn('直接从本地缓存秒出', zh_text)


if __name__ == '__main__':
    unittest.main()
