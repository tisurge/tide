"""Automatic refill is bounded independently of manual delivery and refill."""
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tide.app.application import Application
from tide.core.generation_budget import reserve
from tide.core.settings import write_json


class AutomaticRefillTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.app=Application(Path(self.tmp.name))
        self.app.settings.update({'autoGenerate':True,
            'defaults':{'language':'en','history':'off','types':['knowledge']}})
        self.raw={'project':self.tmp.name,'history':'off','external':'off','types':['knowledge'],'language':'en'}
        self.launch=lambda _:SimpleNamespace(pid=os.getpid())

    def finish(self, job_id, age=90):
        state=self.app.feed.state()
        for group in ('jobs','todoJobs'):
            for job in state.get(group,{}).values():
                if job['id']==job_id:job.update(status='partial',createdAt=time.time()-age,retryAt=0)
        self.app.feed.save(state)

    def test_fresh_web_runtime_observes_and_runs_without_setup_save(self):
        from tide.web.web_runtime import WebRuntime, ENGAGEMENT_MINUTES
        from unittest.mock import Mock
        runtime=object.__new__(WebRuntime)
        runtime.recommendations=SimpleNamespace(settings=self.app.settings)
        runtime.sessions=Mock()
        runtime.observe_engagement=Mock()
        runtime.generate_from_history=Mock()
        self.assertFalse(self.app.settings.get()['onboarded'])
        runtime.background_tick(ENGAGEMENT_MINUTES)
        runtime.sessions.scan.assert_called_once_with(120)
        runtime.observe_engagement.assert_called_once()
        runtime.generate_from_history.assert_called_once_with(automatic=True)
        self.app.settings.set('autoGenerate',False)
        runtime.generate_from_history.reset_mock()
        runtime.background_tick(ENGAGEMENT_MINUTES)
        runtime.generate_from_history.assert_not_called()

    def test_understock_bypasses_interest_cadence_but_preserves_retry_cooldown(self):
        first=self.app.automatic_refill(self.raw,self.launch)
        state=self.app.feed.state()
        state['jobs'][self.app.feed.job_key(self.app.feed.scope(self.app.request(self.raw)),self.app.request(self.raw))].update(
            status='partial',retryAt=time.time()+60)
        self.app.feed.save(state)
        restarted=Application(self.app.directory)
        self.assertEqual(restarted.automatic_refill(self.raw,self.launch)['id'],first['id'])
        self.finish(first['id'])
        again=restarted.automatic_refill(self.raw,self.launch)
        self.assertNotEqual(first['id'],again['id'])
        self.assertFalse(again['refreshOnly'])

    def test_full_stock_interest_checks_keep_the_existing_cadence(self):
        raw={**self.raw,'history':'all'}
        request=self.app.request(raw)
        first=self.app.automatic_refill(raw,self.launch)
        self.finish(first['id'])
        with patch.object(self.app.feed,'_inventory',return_value=[{}]*100):
            self.assertEqual(self.app.automatic_refill(raw,self.launch)['reason'],'automatic_interval')

    def test_due_auto_resumes_once_after_thirty_minutes_and_does_not_deliver(self):
        first=self.app.automatic_refill(self.raw,self.launch);self.finish(first['id'],1801)
        again=self.app.automatic_refill(self.raw,self.launch)
        self.assertNotEqual(first['id'],again['id'])
        self.assertEqual(self.app.automatic_refill(self.raw,self.launch)['reason'],'active_job')
        self.assertEqual(self.app.feed.state().get('deliveries',{}),{})

    def test_disabled_paused_and_daily_budget_prevent_launch(self):
        launch=lambda _:self.fail('automatic job started')
        self.app.settings.set('autoGenerate',False)
        self.assertEqual(self.app.automatic_refill(self.raw,launch)['reason'],'automatic_disabled')
        self.app.settings.update({'autoGenerate':True,'dailyLimit':1})
        reserve(self.app.feed,'already-used','cards')
        self.assertEqual(self.app.automatic_refill(self.raw,launch)['reason'],'daily_limit')
        write_json(self.app.directory/'.cache-control.json',{'paused':True})
        self.assertEqual(self.app.automatic_refill(self.raw,launch)['reason'],'cache_paused')
        self.assertTrue(self.app.cache_preview())

    def test_ready_stock_below_target_launches_without_crossing_low_water(self):
        request=self.app.request(self.raw)
        cards=[{'id':'idea-'+f'{i:024x}','title':str(i)*30,'category':str(i),
            'createdAt':'2026-10-20T00:00:00Z','presentation':'A valid cached card.',
            'cacheScope':self.app.feed.scope(request),'validUntil':time.time()+3600} for i in range(25)]
        self.app.feed.save({'cards':cards})
        result=self.app.automatic_refill(self.raw,self.launch)
        self.assertEqual(result['status'],'queued');self.assertEqual(result['target'],100)
        self.assertFalse(result['refreshOnly'])
        self.app.recommend({**self.raw,'count':1},refill=False)
        self.assertEqual(self.app.automatic_refill(self.raw,self.launch)['reason'],'active_job')

    def test_todo_only_and_mixed_requests_use_the_correct_workers(self):
        request={**self.raw,'history':'project','types':['todo']}
        result=self.app.automatic_refill(request,lambda _:self.fail('todo launched card worker'),self.launch)
        self.assertEqual(result['todoRefresh']['status'],'queued')
        self.assertEqual(self.app.feed.state()['jobs'],{})
        self.finish(result['todoRefresh']['id'],1801)
        result=self.app.automatic_refill({**request,'types':['knowledge','todo']},self.launch,self.launch)
        self.assertEqual(result['status'],'queued')
        self.assertEqual(result['todoRefresh']['status'],'queued')

    def test_server_automatic_route_uses_shared_scheduler(self):
        import tide.web.server as server
        with patch.object(server,'APPLICATION',self.app),patch.object(server,'RECOMMENDATIONS') as web, \
             patch.object(self.app,'automatic_refill') as scheduled:
            server.generate_from_history(automatic=True,request=self.raw)
            scheduled.assert_called_once_with(self.raw)
            web.public.assert_called_once_with(self.raw)


if __name__=='__main__':unittest.main()
