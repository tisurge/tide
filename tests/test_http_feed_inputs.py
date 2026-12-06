"""HTTP accepts the same bounded supplied evidence as the installed CLI."""
import json
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import tide.web.server as server
from tide.app.application import Application


class HttpFeedInputTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.app=Application(Path(self.tmp.name))
        self.app.settings.update({'sources':[],'external':False,'autoGenerate':False})
        for name,value in (('APPLICATION',self.app),('RECOMMENDATIONS',SimpleNamespace(directory=self.app.directory)),
                           ('sync_cache_epoch',lambda:None)):
            p=patch.object(server,name,value);p.start();self.addCleanup(p.stop)
        self.http,self.port=server.bind_server(0,auto_port=True)
        self.thread=threading.Thread(target=self.http.serve_forever,daemon=True);self.thread.start()
        self.addCleanup(self.close)

    def close(self):
        self.http.shutdown();self.http.server_close();self.thread.join()

    def post(self,body,path='/api/feed/recommend'):
        connection=HTTPConnection('127.0.0.1',self.port,timeout=5)
        connection.request('POST',path,body=body,
                           headers={'Content-Type':'application/json','X-Tide-Local':'1'})
        response=connection.getresponse();data=json.loads(response.read());connection.close()
        return response.status,data

    def test_task_handoff_rejects_knowledge_cards_before_recording_a_start(self):
        card_id = 'idea-' + 'a'*24
        card = {'id':card_id, 'title':'A reading card', 'hook':'A reading excerpt.', 'language':'en'}
        with self.app.feed.transaction() as state:
            state['cards'].append(card)
        body = json.dumps({'id':card_id})
        before = self.app.feed.revision()
        status, data = self.post(body, '/api/feed/handoff')
        self.assertEqual(status, 400)
        self.assertIn('topic explanation', data['error'])
        self.assertEqual(self.app.feed.revision(), before)
        self.assertFalse((self.app.feed.directory/'tasks'/card_id).exists())
        with self.app.feed.transaction() as state:
            state['cards'][0]['task'] = {'purpose':'fun', 'deliverable':'A paper model'}
        status, data = self.post(body, '/api/feed/handoff')
        self.assertEqual(status, 200)
        self.assertIn('A paper model', data['prompt'])
        self.assertEqual(self.app.feed.state()['behavior'][card_id]['selection']['value'], 'started')

    def test_large_cli_sized_evidence_replays_same_receipt_without_model(self):
        request={'project':str(self.app.directory),'history':'off','external':'off','language':'en',
                 'types':['knowledge'],'materials':{'materials':[{'title':'A permitted excerpt',
                 'source':'Publisher','url':'https://example.org/source','text':'A real excerpt. '*7200}]}}
        body=json.dumps({'request':request,'requestId':'large-input','refill':False}).encode()
        self.assertGreater(len(body),32000)
        with patch('tide.core.providers.ModelClient.__call__',side_effect=AssertionError('cached HTTP made model calls')):
            first=self.app.recommend(request,'large-input',False)
            status,second=self.post(body)
        self.assertEqual(status,200)
        self.assertEqual(second['cards'],first['cards']);self.assertTrue(second['reused'])
        self.assertEqual(second['refill']['status'],'disabled')

    def test_non_boolean_refill_does_not_consume_stock_or_start_work(self):
        before = self.app.feed.revision()
        with patch.object(self.app.feed, 'launch', side_effect=AssertionError('unexpected launch')):
            status, data = self.post(json.dumps({'request': {'history':'off'}, 'refill':'false'}))
        self.assertEqual(status, 400)
        self.assertIn('refill', data['error'])
        self.assertEqual(self.app.feed.revision(), before)

    def test_conflicting_receipt_is_distinct_from_transient_or_malformed_requests(self):
        body = {'request': {'history':'off', 'count':1}, 'requestId':'retry-id', 'refill':False}
        self.assertEqual(self.post(json.dumps(body))[0], 200)
        body['request']['count'] = 2
        status, data = self.post(json.dumps(body))
        self.assertEqual((status, data.get('code')), (409, 'receipt_conflict'))
        before = self.app.feed.revision()
        for invalid in ('', False, 0, []):
            status, data = self.post(json.dumps({**body, 'requestId':invalid}))
            self.assertEqual(status, 400)
            self.assertIn('request ID', data['error'])
        self.assertEqual(self.app.feed.revision(), before)

    def test_session_details_follow_settings_changes_without_a_rescan(self):
        self.app.settings.set('sources', ['Codex'])
        store = SimpleNamespace(lock=threading.Lock(), details={'session-one': {
            'id':'session-one', 'source':'Codex', 'cwd':str(self.app.directory/'private/project')}})
        def status():
            connection = HTTPConnection('127.0.0.1', self.port, timeout=5)
            connection.request('GET', '/api/sessions/session-one', headers={'X-Tide-Local':'1'})
            response = connection.getresponse()
            response.read()
            connection.close()
            return response.status
        with patch.object(server, 'STORE', store):
            self.assertEqual(status(), 200)
            self.app.settings.set('excludedProjects', [str(self.app.directory/'private')])
            self.assertEqual(status(), 404)

    def test_oversized_body_remains_bounded_and_does_not_mutate_state(self):
        before=self.app.feed.revision()
        status,result=self.post(b' '*(server.MAX_FEED_REQUEST+1))
        self.assertEqual(status,400);self.assertIn('error',result)
        self.assertEqual(self.app.feed.revision(),before)

    def test_post_query_string_and_lock_busy_return_expected_http_statuses(self):
        from tide.core.settings import LockBusyError
        conn = HTTPConnection('127.0.0.1', self.port, timeout=5)
        conn.request('POST', '/api/feed/status?cacheBust=1', json.dumps({'request': {'history': 'off'}}),
                     {'Content-Type': 'application/json', 'X-Tide-Local': '1'})
        resp = conn.getresponse()
        data = json.loads(resp.read())
        conn.close()
        self.assertEqual(resp.status, 200, data)

        conn = HTTPConnection('127.0.0.1', self.port, timeout=5)
        conn.request('POST', '/api/sources/discovered?x=1', 'x' * 2100,
                     {'Content-Type': 'application/json', 'X-Tide-Local': '1'})
        resp = conn.getresponse()
        resp.read()
        conn.close()
        self.assertEqual(resp.status, 413)

        with patch.object(self.app, 'status', side_effect=LockBusyError('Another Tide process is saving.')):
            conn = HTTPConnection('127.0.0.1', self.port, timeout=5)
            conn.request('POST', '/api/feed/status', json.dumps({'request': {'history': 'off'}}),
                         {'Content-Type': 'application/json', 'X-Tide-Local': '1'})
            resp = conn.getresponse()
            busy_body = json.loads(resp.read())
            conn.close()
        self.assertEqual((resp.status, busy_body.get('code')), (409, 'busy'))
