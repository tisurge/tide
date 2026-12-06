import json
import os
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from tide.app.application import Application
from tide.core.run_activity import Activity, ObservedModel, ObservedDiscovery
from tide.app.skill_display import display_result


class RunActivityTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.app=Application(Path(self.tmp.name))
        request=self.app.request({'project':self.tmp.name,'history':'off','external':'off'})
        self.job=self.app.feed.refill(request,lambda _:SimpleNamespace(pid=os.getpid()))
        self.app.feed.job_update(self.job['id'],status='running')
        self.activity=Activity(self.app.feed,self.job['id'])

    def test_parallel_calls_are_observed_and_payloads_are_not_saved(self):
        barrier=threading.Barrier(3);release=threading.Event()
        def model(*args,**kwargs):
            barrier.wait();release.wait(5);return {'candidates':[]},'fixture'
        observer=ObservedModel(model,self.activity)
        with ThreadPoolExecutor(max_workers=2) as pool:
            tasks=[pool.submit(observer,'PRIVATE PROMPT',{},'card-'+str(i)) for i in range(2)]
            barrier.wait(5)
            rows=self.app.jobs()['active'][0]['activity']
            self.assertEqual(len(rows),2);self.assertTrue(all(r['status']=='running' for r in rows))
            release.set()
            for task in tasks:self.assertEqual(task.result()[1],'fixture')
        self.app.feed.job_update(self.job['id'],status='completed',finishedAt=time.time())
        archived=self.app.jobs()['history'][0]
        self.assertTrue(all(r['status']=='completed' for r in archived['activity']))
        self.assertNotIn('PRIVATE PROMPT',json.dumps(archived))
        self.assertFalse(any(r['lane']=='publish' for r in archived['activity']))

    def test_session_understanding_has_its_own_lane(self):
        observer=ObservedModel(lambda *args,**kwargs: ({},'fixture'),self.activity)
        observer('private',{},stage='session-understanding')
        row=self.app.jobs()['active'][0]['activity'][0]
        self.assertEqual(row['lane'],'understand')
        self.assertEqual(row['status'],'completed')

    def test_busy_activity_log_does_not_discard_model_results(self):
        from tide.core.settings import LockBusyError
        observer=ObservedModel(lambda *a,**k:({'candidates':[{'title':'Result'}]},'fixture'),self.activity)
        with patch('tide.core.run_activity.state_lock',side_effect=LockBusyError('busy')):
            result=observer('private',{},stage='card-1')
        self.assertEqual(result[0]['candidates'][0]['title'],'Result')
        self.assertEqual(self.activity.local.lanes,())
        observer('private',{},stage='card-2')
        self.assertEqual(self.app.jobs()['active'][0]['activity'][0]['label'],'card-2')

    def test_failure_and_cancel_do_not_manufacture_completion(self):
        def fail(*args,**kwargs):raise ValueError('PRIVATE PROVIDER PAYLOAD')
        with self.assertRaises(ValueError):ObservedModel(fail,self.activity)('x',{},'profile')
        row=self.app.jobs()['active'][0]['activity'][0]
        self.assertEqual(row['status'],'failed');self.assertNotIn('PRIVATE',json.dumps(row))
        self.assertEqual(row['failureCode'], 'invalid_result')
        with self.activity.operation('write','card-2'):
            self.app.cancel_job(self.job['id'])
        rows=self.app.jobs()['history'][0]['activity']
        self.assertEqual(rows[-1]['status'],'running')  # UI marks unfinished operations as interrupted.
        self.activity.published([{'id':'fake','title':'must not appear'}])
        self.assertEqual(rows,self.app.jobs()['history'][0]['activity'])

    def test_nested_search_does_not_inflate_concurrency(self):
        with self.activity.operation('collect','search_connections'):
            with self.activity.operation('collect','web-search'):
                self.assertEqual(len(self.app.jobs()['active'][0]['activity']),1)
        self.assertEqual(len(self.app.jobs()['active'][0]['activity']),1)

    def test_bounded_events_cannot_manufacture_publication(self):
        for i in range(85):
            with self.activity.operation('collect','load'):pass
        self.activity.published([{'id':'card-id','title':'A persisted card'}])
        rows=self.app.jobs()['active'][0]['activity']
        self.assertEqual(len(rows),80)
        timeline=next(j for j in self.app.feed.state()['jobs'].values() if j['id']==self.job['id'])['timeline']
        self.assertEqual(len(timeline),86)
        self.assertTrue(all('finishedAt' in row for row in timeline.values()))
        self.assertNotIn('title', str(timeline))
        self.assertEqual(rows[-1]['cardId'],'card-id')
        self.assertEqual(rows[-1]['title'],'A persisted card')
        self.assertEqual(rows[-1]['status'],'completed')
        self.assertEqual(self.app.jobs()['active'][0]['generated'],0)
        status=self.app.status({'project':self.tmp.name,'history':'off','external':'off'})
        self.assertEqual(status['refill']['generated'],0)
        self.activity.record(rows[-1])
        self.assertEqual(self.app.jobs()['active'][0]['generated'],0)
        self.assertNotIn('firstPublishedSeconds', self.app.jobs()['active'][0])
        self.assertNotIn('batchPublishedSeconds', self.app.jobs()['active'][0])
        self.activity.published([{'id':str(i),'title':'Persisted'} for i in range(4)])
        job=self.app.jobs()['active'][0]
        self.assertEqual(job['generated'],0)
        self.assertNotIn('batchPublishedSeconds',job)

    def test_discovery_keeps_return_and_attribute_contract(self):
        discovery=SimpleNamespace(load=lambda:{'items':[]},has_keywords=True)
        proxy=ObservedDiscovery(discovery,self.activity)
        self.assertTrue(proxy.has_keywords)
        self.assertEqual(proxy.load(),{'items':[]})
        self.assertEqual(self.app.jobs()['active'][0]['activity'][0]['lane'],'collect')

    def test_display_result_never_injects_preset_topics(self):
        for language in ('en', 'zh-CN'):
            result = {'requestId': 'test', 'cards': [], 'language': language, 'refill': {'status': 'running'}}
            self.assertNotIn('`tide`', display_result(result)['display'])
