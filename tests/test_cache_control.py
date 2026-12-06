import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from tide.app.application import Application
from tide.core.settings import write_json,read_json
from tide.core.cache_control import CONFIRM,clear,activity,paused,resume

class CacheControlTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)/'tide';self.app=Application(self.root)
        write_json(self.root/'profiles.json',{'private':'derived only'})
        write_json(self.root/'settings.json',{'focus':'keep'})
        state=self.app.feed.state()
        state.update(cards=[{'id':'unread'},{'id':'read','deliveredAt':1,'feedback':'saved'}],
                     exposures=[{'id':'read'}],deliveries={'receipt':{'result':{'cards':[]}}},
                     todos={'manual':{'id':'todo-manual','userOverrideAt':1,'checkedAt':10,'status':'done'},'derived':{'id':'todo-derived'}},
                     sessionAvailability={'scope':{'count':0}},budgetReservations={'prior':{}},feedbackEvents=[{'id':'read','kind':'kept','channel':'selection'}])
        self.app.feed.save(state)
        self.original=Path(self.tmp.name)/'original-session.jsonl';self.original.write_text('private original')

    def test_confirmation_and_dry_run_do_not_clear(self):
        before=(self.app.feed.path).read_bytes()
        self.assertTrue(self.app.cache_preview()['requiresConfirmation'])
        with self.assertRaises(ValueError):self.app.clear_cache()
        self.assertEqual(before,self.app.feed.path.read_bytes())
        self.assertTrue((self.root/'profiles.json').exists())

    def test_clear_all_removes_every_cache_and_history_but_preserves_originals(self):
        from tide.core.cache_control import FILES, FOLDERS
        before=(self.root/'settings.json').read_bytes()
        for root in (self.root,self.app.feed.directory):
            for name in FILES:write_json(root/name, {'old': True})
            for name in FOLDERS:
                (root/name).mkdir(exist_ok=True);(root/name/'derived').write_text('cached')
        backup=self.root.parent/'tide-cache-backup-fixture';backup.mkdir()
        write_json(backup/'manifest.json', {'state':str(self.app.feed.path)})
        (backup/'sensitive-copy').write_text('cache')
        unrelated=self.root.parent/'tide-cache-backup-other';unrelated.mkdir()
        write_json(unrelated/'manifest.json', {'state':'/another-install/skill-history.json'})
        (self.root/'skill/tasks').mkdir();(self.root/'skill/tasks/result.txt').write_text('user work')
        write_json(self.root/'skill-history.json',{'legacy':'remove'})
        write_json(self.root/'recommendations.json',{'legacy':'remove'})
        state = self.app.feed.state()
        state['web'] = {'generatedAt': '2026-01-01T00:00:00Z', 'model': 'm', 'sourceCount': 3, 'meta': {'k': 1}, 'ratings': {'r': {'value': 'useful'}}}
        self.app.feed.save(state)
        result=self.app.clear_cache(CONFIRM)
        self.assertTrue(result['cleared']);self.assertNotIn('backup',result)
        self.assertEqual(before,(self.root/'settings.json').read_bytes())
        self.assertEqual(self.original.read_text(),'private original')
        self.assertEqual((self.root/'skill/tasks/result.txt').read_text(),'user work')
        self.assertFalse((self.root/'profiles.json').exists())
        self.assertFalse((self.root/'skill-history.json').exists())
        self.assertFalse((self.root/'recommendations.json').exists())
        self.assertNotIn('web', self.app.feed.state())
        from tide.app.web_feed import WebFeedService
        self.assertEqual(self.app.feed.state()['cards'], [])
        self.assertEqual(self.app.cache_preview()['cachePaths'],[])
        self.assertFalse(backup.exists());self.assertTrue(unrelated.exists())
        self.assertEqual(WebFeedService(self.app).public()['topics'],[])
        self.assertEqual(self.app.history()['cards'],[])
        # Reopening the application must not resurrect legacy caches.
        reopened=Application(self.root)
        self.assertEqual(reopened.history()['cards'],[])
        self.assertTrue(paused(self.root));resume(self.root);self.assertFalse(paused(self.root))

    def test_web_rebuild_after_clear_does_not_create_an_empty_analysis_database(self):
        from tide.web.web_runtime import WebRuntime
        runtime=WebRuntime(self.root)
        try:
            self.app.clear_cache(CONFIRM)
            runtime.sync_cache_epoch()
            self.assertFalse((self.root/'session-context').exists())
            self.assertEqual(self.app.cache_preview()['cachePaths'],[])
        finally:runtime.close()

    def test_partial_clear_preserves_unselected_data_and_validates_selection(self):
        write_json(self.root/'discoveries.json',{'items':[1]})
        state=self.app.feed.state()
        self.app.clear_cache(CONFIRM,['sources'])
        self.assertFalse((self.root/'discoveries.json').exists())
        self.assertTrue((self.root/'profiles.json').exists())
        self.assertEqual(self.app.feed.state()['cards'],state['cards'])
        for groups in ([],['unknown'],'sources',['all','sources']):
            with self.assertRaises(ValueError):self.app.clear_cache(CONFIRM,groups)
        self.app.clear_cache(CONFIRM,['recommendations'])
        state=self.app.feed.state()
        for key in ('todos','deliveries','exposures','feedbackEvents','starterShown','behavior'):
            self.assertNotIn(key,state)
        self.assertEqual(state['cards'],[])
        self.assertIn('budgetReservations',state)
        self.assertTrue((self.root/'profiles.json').exists())

    def test_session_reset_discards_observed_availability_without_deleting_cards(self):
        cards=self.app.feed.state()['cards']
        self.app.clear_cache(CONFIRM,['sessions'])
        state=self.app.feed.state()
        self.assertNotIn('sessionAvailability',state)
        self.assertEqual(state['cards'],cards)
        self.assertEqual(self.original.read_text(),'private original')

    def test_clear_reenters_bootstrap_on_next_refill(self):
        from types import SimpleNamespace
        state = self.app.feed.state()
        for card in state['cards'] + state['exposures']:
            card['title'] = 'Previously delivered card'
        self.app.feed.save(state)
        self.app.clear_cache(CONFIRM)
        resume(self.root)
        request = self.app.request({'project':str(self.root),'history':'off','types':['knowledge']})
        job = self.app.feed.refill(request, launch=lambda _:SimpleNamespace(pid=os.getpid()))
        seen = []
        def generate(store, batch, scope):
            seen.append(batch['bootstrap'])
            return {'generated':0,'error':'fixture has no sources'}
        self.app.feed.run_job(job['id'], generator=generate)
        self.assertEqual(seen, [True])
        self.assertEqual(self.original.read_text(), 'private original')

    def test_live_activity_aborts_before_deleting_and_releases(self):
        with activity(self.root):
            with self.assertRaisesRegex(ValueError,'no caches were removed'):clear(self.app,CONFIRM,timeout=0)
        self.assertTrue((self.root/'profiles.json').exists())
        self.assertFalse(paused(self.root))
        self.assertTrue(clear(self.app,CONFIRM)['cleared'])

    def test_symlink_targets_refused(self):
        (self.root/'discoveries.json').symlink_to(self.original)
        with self.assertRaisesRegex(ValueError,'symlink'):self.app.clear_cache(CONFIRM)
        self.assertEqual(self.original.read_text(),'private original')

    def test_session_directories_refused(self):
        self.app.directory=Path.home()/'.codex/sessions'
        with self.assertRaisesRegex(ValueError,'session'):self.app.clear_cache(CONFIRM)

    def test_late_worker_cache_is_included(self):
        from tide.core.cache_control import control
        ready=threading.Event()
        def produce():
            import time
            with activity(self.root):
                ready.set()
                while not control(self.root).get('clearing'):time.sleep(.01)
                write_json(self.root/'content-index.json', {'late':True})
        worker=threading.Thread(target=produce);worker.start();ready.wait(2)
        result=clear(self.app,CONFIRM);worker.join(2)
        self.assertFalse((self.root/'content-index.json').exists())
        self.assertTrue(result['cleared'])

    def test_http_confirmation_and_clear(self):
        import tide.web.server as server
        from http.client import HTTPConnection
        with patch.object(server,'APPLICATION',self.app), \
             patch.object(server,'RECOMMENDATIONS',type('Store',(),{'directory':self.root})()), \
             patch.object(server,'sync_cache_epoch'):
            http=server.ThreadingHTTPServer(('127.0.0.1',0),server.Handler)
            worker=threading.Thread(target=http.serve_forever);worker.start()
            try:
                def request(method,path,body=None):
                    conn=HTTPConnection('127.0.0.1',http.server_port)
                    conn.request(method,path,json.dumps(body) if body is not None else None,{'X-Tide-Local':'1'})
                    response=conn.getresponse();data=json.loads(response.read());conn.close()
                    return response.status,data
                self.assertEqual(request('GET','/api/cache')[0],200)
                self.assertEqual(request('POST','/api/cache/clear',{})[0],409)
                self.assertTrue((self.root/'profiles.json').exists())
                status,result=request('POST','/api/cache/clear',{'confirmation':CONFIRM})
                self.assertEqual(status,200);self.assertTrue(result['cleared'])
                self.assertEqual(self.original.read_text(),'private original')
            finally:http.shutdown();http.server_close();worker.join()

    def test_noninteractive_cli_requires_explicit_confirmation(self):
        script=Path(__file__).resolve().parents[1]/'cli.py'
        run=subprocess.run([sys.executable,str(script),'--data-dir',str(self.root),'cache','clear'],input='',text=True,capture_output=True)
        self.assertEqual(run.returncode,1,run.stderr)
        self.assertIn('nothing was cleared',run.stdout)
        self.assertTrue((self.root/'profiles.json').exists())
        run=subprocess.run([sys.executable,str(script),'--data-dir',str(self.root),'cache','clear','--yes'],text=True,capture_output=True)
        self.assertEqual(run.returncode,0,run.stderr)
        self.assertTrue(json.loads(run.stdout)['cleared'])

    def test_concurrent_activity_threads_share_single_process_lease(self):
        from tide.core import cache_control
        barrier=threading.Barrier(16)
        errors=[]
        writes=[]
        real_write=cache_control.write_json
        def counting_write(path,value):
            writes.append((str(path),dict(value.get('leases',{}))))
            return real_write(path,value)
        def worker():
            try:
                barrier.wait(5)
                with activity(self.root):
                    barrier.wait(5)
            except Exception as exc:
                errors.append(exc)
        with patch.object(cache_control,'write_json',side_effect=counting_write):
            threads=[threading.Thread(target=worker) for _ in range(16)]
            for t in threads:t.start()
            for t in threads:t.join(5)
        self.assertEqual(errors,[])
        self.assertEqual(len(writes),2)
        self.assertEqual(len(writes[0][1]),1)
        self.assertEqual(writes[1][1],{})
