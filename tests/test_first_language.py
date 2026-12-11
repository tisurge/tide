"""Resolve initial job language from original prose, without slowing cache hits."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from tide.app.application import Application
from tide.core.settings import write_json


class FirstLanguageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.sessions = self.root/'sessions'
        self.sessions.mkdir()
        self.app = Application(self.root/'data')
        self.raw = {'history':'all', 'sources':['Codex'], 'locale':'en-US'}

    def history(self, chinese=True):
        texts = (['帮我理解这篇论文使用了什么方法', '我们应该怎样改善这个项目的设计', '再详细解释一下这里为什么这样实现'] if chinese else
                 ['Please explain the method used in this research paper.',
                  'How could we improve the design of this project?',
                  'Could you explain why this implementation works this way?'])
        rows = [{'type':'session_meta', 'payload':{'id':'original', 'cwd':str(self.root/'project')}}]
        rows += [{'type':'response_item','payload':{'type':'message','role':'user',
                   'content':[{'type':'input_text','text':text}]}} for text in texts]
        path = self.sessions/'session.jsonl'
        path.write_text('\n'.join(json.dumps(row, ensure_ascii=False) for row in rows))
        return path

    def test_first_request_uses_real_session_parser_before_enqueue_for_each_host(self):
        path = self.history(); original = path.read_bytes()
        for host in ('codex','trae','traex'):
            app = Application(self.root/host)
            with patch('tide.sessions.session_store.ROOTS', {'Codex':self.sessions}), \
                 patch('tide.core.providers.ModelClient.__call__', side_effect=AssertionError('model')):
                with patch.object(app.feed, 'show', return_value={'cards':[]}) as show:
                    app.recommend({**self.raw,'agent':host})
                self.assertEqual(show.call_args.args[0]['language'], 'zh-CN')
            self.assertNotIn('帮我', (app.directory/'language-state.json').read_text())
        self.assertEqual(path.read_bytes(), original)

    def test_english_history_overrides_chinese_terminal(self):
        self.history(False)
        with patch('tide.sessions.session_store.ROOTS', {'Codex':self.sessions}):
            self.assertEqual(self.app.delivery_request({**self.raw,'locale':'zh-CN'})['language'], 'en')

    def test_background_request_remembers_chat_language_for_same_host_and_project(self):
        raw = {**self.raw, 'history': 'off', 'agent': 'codex', 'locale': 'en-US'}
        self.app.delivery_request({**raw, 'conversationLanguage': 'zh-CN'})
        self.app.delivery_request({**raw, 'language': 'en'})
        reopened = Application(self.app.directory)
        self.assertEqual(reopened.delivery_request(raw)['language'], 'zh-CN')
        self.assertEqual(reopened.delivery_request({**raw, 'agent': 'traex'})['language'], 'en')
        self.assertEqual(reopened.delivery_request({**raw, 'project': str(self.root/'other')})['language'], 'en')

    def test_scope_exclusions_are_respected(self):
        self.history()
        requests = [{**self.raw,'sources':['TraeX']}, {**self.raw,'history':'off'},
                    {**self.raw,'history':'project','project':str(self.root/'other')}]
        with patch('tide.sessions.session_store.ROOTS', {'Codex':self.sessions}):
            for raw in requests:
                self.assertEqual(self.app.delivery_request(raw)['language'], 'en')
            self.app.settings.set('excludedProjects', [str(self.root/'project')])
            self.assertEqual(self.app.delivery_request(self.raw)['language'], 'en')
        self.assertFalse((self.app.directory/'language-state.json').exists())

    def test_explicit_language_current_prose_and_read_only_skip_scan(self):
        with patch('tide.sessions.session_store.SessionStore.scan', side_effect=AssertionError('scan')):
            self.assertEqual(self.app.delivery_request({**self.raw,'language':'zh-CN'})['language'], 'zh-CN')
            self.assertEqual(self.app.delivery_request({**self.raw,'userMessage':'推荐一些值得了解的新东西'})['language'], 'zh-CN')
            self.assertEqual(self.app.delivery_request(self.raw, refill=False)['language'], 'en')
            self.app.settings.set('defaults.language','zh-CN')
            self.assertEqual(self.app.delivery_request(self.raw)['language'],'zh-CN')

    def test_cached_stock_existing_jobs_and_receipts_never_scan_or_change_language(self):
        for idx, data in enumerate([{'cards':[{'id':'existing'}]}, {'cards':[], 'jobs':{'scope':{'id':'j1','status':'running'}}},
                     {'cards':[], 'deliveries':{'retry':{'result':{'language':'zh-CN'}}}}]):
            app = Application(self.root/f'cached-{idx}')
            app.feed.save(data)
            with patch('tide.sessions.session_store.SessionStore.scan', side_effect=AssertionError('scan')):
                resolved = app.delivery_request(self.raw, 'retry')
                self.assertEqual(resolved['language'], 'zh-CN' if 'deliveries' in data else 'en')
