import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError

from tide.app.application import Application
from tide.core.settings import write_json
from tide.feed.skill_cache import FeedStore


class ApplicationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.app=Application(self.root)
        self.app.settings.set('defaults.language','zh-CN')

    def seed(self, request, n=8):
        from tide.recommendation.reading.small_tasks import TASK_POLICY_VERSION
        resolved=self.app.request(request)
        cards=[{'id':'idea-'+f'{i:024x}', 'title':f'Unique fixture {i}', 'category':str(i),
                'createdAt':'2026-10-19T00:00:00Z','presentation':f'Content {i}',
                'cacheScope':self.app.feed.scope(resolved),'validUntil':time.time()+3600,
                'externalReferences':[], **({'task':{'purpose':'fun'},'taskPolicyVersion':TASK_POLICY_VERSION} if i%2 else {})}
               for i in range(n)]
        # Distinct source URLs prevent this fixture relying on similar title tokens.
        for i,c in enumerate(cards): c['title']=str(i)*30
        self.app.feed.save({'cards':cards})
        return cards

    def test_defaults_and_override_do_not_persist(self):
        self.app.settings.set('defaults.count',3)
        request={'history':'off','external':'off','project':str(self.root)}
        self.seed(request)
        result=self.app.recommend(request,refill=False)
        self.assertEqual(len(result['cards']),3)
        result=self.app.recommend({**request,'count':2},refill=False)
        self.assertEqual(len(result['cards']),2)
        self.assertEqual(self.app.settings.get()['defaults']['count'],3)

    def test_type_filter_and_request_id_mismatch(self):
        request={'history':'off','external':'off','project':str(self.root)}
        self.seed(request)
        result=self.app.recommend({**request,'types':['artifact'],'count':2},'once',False)
        self.assertEqual(len(result['cards']),2)
        self.assertTrue(all(c['kind']=='task' for c in result['cards']))
        self.assertEqual(self.app.recommend({**request,'types':['artifact'],'count':2},'once',False)['cards'],result['cards'])
        with self.assertRaises(ValueError):self.app.recommend({**request,'types':['knowledge'],'count':2},'once',False)
        with self.assertRaises(ValueError):self.app.recommend({**request,'types':['artifact'],'count':3},'once',False)

    def test_retry_keeps_auto_language_after_background_session_observation(self):
        from unittest.mock import patch
        request={'history':'off','external':'off','project':str(self.root)}
        self.app.settings.set('defaults.language','auto')
        self.seed({**request,'language':'en'})
        with patch('tide.core.language.LanguageStore.resolve',return_value={'language':'en'}):
            first=self.app.recommend(request,'auto-language',False)
        self.assertEqual(len(first['cards']),5)
        with patch('tide.core.language.LanguageStore.resolve',return_value={'language':'zh-CN'}):
            restarted=Application(self.root)
            for method in (restarted.recommend,restarted.recommend_wait):
                replay=method(request,'auto-language',False)
                self.assertEqual(replay['cards'],first['cards'])
                self.assertEqual(replay['language'],'en')
            self.assertEqual(restarted.request(request)['language'],'zh-CN')
            with self.assertRaises(ValueError):
                restarted.recommend({**request,'language':'zh-CN'},'auto-language',False)
            with self.assertRaises(ValueError):
                restarted.recommend({**request,'count':3},'auto-language',False)

    def test_type_inventory_drives_status_and_job_independently(self):
        from types import SimpleNamespace
        request={'history':'off','external':'off','project':str(self.root)}
        self.seed(request,60)
        knowledge=self.app.request({**request,'types':['knowledge']})
        artifact=self.app.request({**request,'types':['artifact']})
        self.assertEqual(self.app.feed.status(artifact)['available'],30)
        launched=[]
        def launch(job_id):
            launched.append(job_id); return SimpleNamespace(pid=os.getpid())
        one=self.app.feed.refill(knowledge,launch)
        two=self.app.feed.refill(artifact,launch)
        again=self.app.feed.refill(artifact,launch)
        self.assertNotEqual(one['id'],two['id'])
        self.assertEqual(two['id'],again['id'])
        self.assertEqual(len(launched),2)

    def test_unrelated_or_wrong_language_stock_is_not_served(self):
        request={'history':'off','external':'off','project':str(self.root)}
        self.seed(request)
        for patch in ({'topics':['astronomy']},{'excludeTopics':['work']},{'language':'en'}):
            result=self.app.recommend({**request,**patch},refill=False)
            self.assertEqual(result['cards'],[])
        self.assertEqual(len(self.app.recommend(request,refill=False)['cards']),5)

    def test_http_and_cli_share_config_with_conflict_detection(self):
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0)); port=sock.getsockname()[1]
        log=open(self.root/'tide.web.server.log','w'); self.addCleanup(log.close)
        process=subprocess.Popen([sys.executable,'cli.py','--no-browser','--port',str(port),'--data-dir',str(self.root)],stdout=log,stderr=log)
        def stop():
            process.terminate()
            try: process.wait(timeout=10)
            except subprocess.TimeoutExpired: process.kill(); process.wait()
        self.addCleanup(stop)
        url=f'http://127.0.0.1:{port}/api/config'
        def request(body=None):
            data=None if body is None else json.dumps(body).encode()
            req=Request(url,data=data,headers={'X-Tide-Local':'1','Content-Type':'application/json'})
            with urlopen(req,timeout=3) as response:return json.load(response)['settings']
        deadline=time.monotonic()+10
        while True:
            try: initial=request(); break
            except OSError:
                if time.monotonic()>deadline: self.fail((self.root/'tide.web.server.log').read_text())
                time.sleep(.05)
        with urlopen(Request(url,headers={'X-Tide-Local':'1'}),timeout=3) as response:
            self.assertEqual(json.load(response)['settings']['revision'],initial['revision'])
        updated=request({'defaults':{'count':3},'expectedRevision':initial['revision']})
        self.assertEqual(self.app.settings.get()['defaults']['count'],3)
        env={**os.environ,'TIDE_DATA_DIR':str(self.root)}
        out=subprocess.run([sys.executable,'cli.py','config','set','defaults.language','en'],env=env,capture_output=True,text=True,check=True)
        self.assertEqual(json.loads(out.stdout)['defaults']['count'],3)
        self.assertEqual(request()['defaults']['language'],'en')
        with self.assertRaises(HTTPError) as caught: request({'defaults':{'count':9},'expectedRevision':updated['revision']})
        self.assertEqual(caught.exception.code,409)
        self.assertEqual(request()['defaults']['count'],3)

        raw={'history':'off','external':'off','project':str(self.root),'language':'zh-CN','count':3}
        self.seed(raw)
        def post(path,body):
            req=Request(f'http://127.0.0.1:{port}'+path,data=json.dumps(body).encode(),
                        headers={'X-Tide-Local':'1','Content-Type':'application/json'})
            with urlopen(req,timeout=3) as response:return json.load(response)
        from types import SimpleNamespace
        job=self.app.feed.refill(self.app.request(raw),lambda _:SimpleNamespace(pid=os.getpid()))
        self.assertIn(job['id'],[r['id'] for r in post('/api/feed/jobs',{})['active']])
        self.assertEqual(post('/api/feed/jobs/cancel',{'id':job['id']})['status'],'cancelled')
        self.assertIn(job['id'],[r['id'] for r in post('/api/feed/jobs',{})['history']])
        self.assertEqual(len(post('/api/feed/pipeline',{})['stages']),6)
        self.assertEqual(post('/api/feed/pipeline',{'dataset':'ledger:cards'})['total'],8)
        reading=post('/api/feed/pipeline',{'dataset':'ledger:cards','path':[0],'reading':True})
        self.assertIn('title',reading['record'])
        with urlopen(f'http://127.0.0.1:{port}/disclosure.css') as response:
            self.assertIn(b'details>summary',response.read())
        with self.assertRaises(HTTPError):post('/api/feed/pipeline',{'dataset':'../settings.json'})
        delivery=post('/api/feed/recommend',{'request':raw,'requestId':'cross-channel','refill':False})
        self.assertEqual(len(delivery['cards']),3)
        args=[sys.executable,'skill_cli.py','--settings-dir',str(self.root),'--data-dir',str(self.root/'skill'),'show','--project',str(self.root),
              '--history','off','--external','off','--language','zh-CN','--count','3','--request-id','cross-channel','--no-refill']
        retry=json.loads(subprocess.run(args,capture_output=True,text=True,check=True).stdout)
        self.assertTrue(retry['reused']);self.assertEqual(retry['cards'],delivery['cards'])
        card_id=delivery['cards'][0]['id']
        post('/api/inspirations/feedback',{'id':card_id,'value':'saved'})
        self.assertEqual(self.app.get(card_id)['feedback'],'saved')
        self.app.feedback(card_id,'clear')
        with urlopen(Request(f'http://127.0.0.1:{port}/api/inspirations',headers={'X-Tide-Local':'1'})) as response:public=json.load(response)
        self.assertEqual(next(c for c in public['topics'] if c['id']==card_id)['feedback'],'')
        self.assertEqual(len(self.app.feed.state()['deliveries']),1)

    def test_unified_cli_forwards_prepare_and_publish_subcommands(self):
        prepared = subprocess.run(
            [sys.executable, 'cli.py', '--data-dir', str(self.root), 'prepare', '--history', 'off', '--external', 'off'],
            capture_output=True, text=True, check=True,
        )
        batch = json.loads(prepared.stdout)
        self.assertTrue(batch['id'].startswith('batch-'))
        candidates_file = self.root/'empty-candidates.json'
        candidates_file.write_text('{"candidates":[]}', encoding='utf-8')
        published = subprocess.run(
            [sys.executable, 'cli.py', '--data-dir', str(self.root), 'publish', '--batch', batch['id'], '--input', str(candidates_file)],
            capture_output=True, text=True, check=True,
        )
        self.assertEqual(json.loads(published.stdout)['cards'], [])

if __name__=='__main__':unittest.main()
