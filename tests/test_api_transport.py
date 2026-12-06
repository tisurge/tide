"""Exercise the API adapter over real loopback HTTP, without external credentials."""
import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from tide.core.providers import ModelClient
from tide.core.settings import DEFAULTS


class APITransportTests(unittest.TestCase):
    def test_wire_contract_capability_variants_and_error_boundaries(self):
        received=[]
        mode={'value':'ok'}

        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args): pass

            def do_POST(self):
                received.append((self.path,self.headers.get('Authorization'),
                                 json.loads(self.rfile.read(int(self.headers['Content-Length'])))))
                variant=mode['value']
                if variant=='redirect':
                    self.send_response(307)
                    self.send_header('Location','/should-not-follow')
                    self.end_headers()
                    return
                if variant.startswith('error-'):
                    self.send_response(int(variant.split('-')[1]));self.end_headers()
                    self.wfile.write(b'PRIVATE-UPSTREAM-PROMPT')
                    return
                self.send_response(200);self.end_headers()
                self.wfile.write(json.dumps({'choices':[{'finish_reason':'stop',
                    'message':{'content':'[]' if variant=='array' else '{"ready":true}'}}]}).encode())

        server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        self.addCleanup(server.server_close);self.addCleanup(server.shutdown)
        schema={'type':'object','properties':{'ready':{'type':'boolean'}},
                'required':['ready'],'additionalProperties':False}
        with tempfile.TemporaryDirectory() as folder,patch.dict(os.environ,{
            'TIDE_WIRE_TEST_KEY':'fixture-only','NO_PROXY':'127.0.0.1',
            'no_proxy':'127.0.0.1','TIDE_MODEL_SLOTS_DIR':str(Path(folder)/'slots'),
            'TIDE_JOB_BUDGET_DIR':str(Path(folder)/'budget'),'TIDE_JOB_CALL_LIMIT':'20'}):
            cfg={**DEFAULTS,'provider':'api','model':'fixture','keyEnv':'TIDE_WIRE_TEST_KEY',
                 'baseUrl':f'http://127.0.0.1:{server.server_port}/v1','apiMaxTokens':512}
            for token,structured in [('max_completion_tokens',True),('max_tokens',False),('omit',False)]:
                client=ModelClient({**cfg,'apiTokenParameter':token,'structuredOutput':structured,
                                    'apiReasoningEffort':structured})
                self.assertEqual(client('Authored fixture',schema)[0],{'ready':True})
                path,authorization,body=received[-1]
                self.assertEqual(path,'/v1/chat/completions')
                self.assertEqual(authorization,'Bearer fixture-only')
                self.assertEqual('response_format' in body,structured)
                self.assertEqual('reasoning_effort' in body,structured)
                if structured:self.assertTrue(body['response_format']['json_schema']['strict'])
                for field in ('max_tokens','max_completion_tokens'):
                    self.assertEqual(body.get(field),512 if field==token else None)
            for variant in ('redirect','error-400','error-401','error-403','error-429','error-503','array'):
                mode['value']=variant;before=len(received)
                with self.assertRaises(RuntimeError) as error:client('Authored fixture',schema)
                self.assertNotIn('PRIVATE-UPSTREAM-PROMPT',str(error.exception))
                self.assertEqual(len(received),before+1)
                if variant.startswith('error-'):
                    from tide.app.localization import text
                    localized=text(str(error.exception),'zh-CN')
                    status=variant.split('-')[1]
                    hints={'400':'模型、参数或结构化输出不兼容，可检查设置中的结构化输出开关',
                           '401':'API Key 无效','403':'服务拒绝访问','429':'额度或频率受限','503':'服务暂时不可用'}
                    self.assertEqual(localized,f'模型 API 返回 HTTP {status}：{hints[status]}。')
