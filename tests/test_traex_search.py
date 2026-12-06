"""Raw tool provenance and real subprocess lifecycle for TraeX search."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import closing
from unittest.mock import patch

from tide.core.providers import CallTimeout
from tide.core.traex_search import SearchEvidence, search, tool_results, literal_queries


STUB = r'''import json,sys,time
from pathlib import Path
mode=sys.argv[1]
if mode=='hang':time.sleep(30)
if mode=='panic':
 sys.stderr.write('private credential XYZ '+('x'*40000)+' fatal runtime error: test panic\n');sys.stderr.flush();sys.exit(7)
def out(v):print(json.dumps(v),flush=True)
for line in sys.stdin:
 e=json.loads(line);method=e.get('method')
 if method=='initialize':out({'id':1,'result':{}})
 if method=='model/list':
  if mode=='paged-auto' and not e['params'].get('cursor'):
   out({'id':4,'result':{'data':[], 'nextCursor':'next'}});continue
  name='router-auto' if mode in ('alias-rejected','paged-auto') else 'auto'
  out({'id':4,'result':{'data':[{'id':name,'model':name,'displayName':'Auto'}] if mode in ('auto','auto-rejected','alias-rejected','paged-auto') else []}})
 if method=='thread/start':
  if mode in ('auto-rejected','alias-rejected') and e['params']['model'] in ('auto','router-auto'):
   out({'id':2,'error':{'code':-32600,'message':'model metadata could not be resolved PRIVATE PAYLOAD'}});continue
  assert e['params']['ephemeral'] is True
  assert e['params']['config']['__trae_session_disabled_tool_names']
  assert 'Bash' in [v['name'] for v in e['params']['config']['__trae_session_disabled_tool_names']]
  assert e['params']['approvalPolicy']=='never'
  out({'id':2,'result':{'thread':{'id':'thread'}}})
 if method=='turn/start':
  assert 'Unicode end \u03bb' in e['params']['input'][0]['text']
  if mode=='oversize':print('x'*2100000,flush=True);time.sleep(30)
  if mode=='burst-rpc':
   for idx in range(25):
    out({'id':100+idx,'method':'item/toolCallApproval','params':{'threadId':'thread'}})
  def event(method,item):out({'method':method,'params':{'threadId':'thread','item':item}})
  event('rawResponseItem/completed',{'type':'custom_tool_call','name':'exec','call_id':'call1','input':'text(await tools.WebSearch({"query":"python"}));'})
  event('item/completed',{'type':'webSearch','id':'nested:call1:one','query':'python','action':{'type':'search','query':'python'}})
  event('rawResponseItem/completed',{'type':'custom_tool_call_output','call_id':'call1','output':[{'type':'input_text','text':json.dumps({'result':'Web search results for "python" (1 results):\n\n[1] Python\n    URL: https://python.org/\n    Snippet: Language documentation.'})}]})
  out({'method':'thread/tokenUsage/updated','params':{'threadId':'thread','tokenUsage':{'total':{'inputTokens':11,'outputTokens':2}}}})
  out({'method':'turn/completed','params':{'threadId':'thread','turn':{'status':'completed'}}})
'''


class SearchProvenanceTests(unittest.TestCase):
    def evidence(self, code='text(await tools.WebSearch({"query":"python"}));', executed=True):
        e=SearchEvidence()
        def event(method,item):e.accept({'method':method,'params':{'item':item}})
        event('rawResponseItem/completed',{'type':'custom_tool_call','name':'exec','call_id':'a','input':code})
        if executed:event('item/completed',{'type':'webSearch','id':'nested:a:b','query':'python','action':{'type':'search'}})
        event('rawResponseItem/completed',{'type':'custom_tool_call_output','call_id':'a','output':json.dumps({'result':'Web search results for "python" (1 results):\n\n[1] Python\n    URL: https://python.org/\n    Snippet: Real result.'})})
        return e

    def test_only_executed_literal_search_output_is_accepted(self):
        self.assertEqual(self.evidence().result()['results'][0]['url'],'https://python.org/')
        with self.assertRaises(RuntimeError):self.evidence(executed=False).result()
        with self.assertRaises(RuntimeError):self.evidence(code='const r=await tools.WebSearch({"query":"python"});r.result="fake";text(r);').result()

    def test_quality_json_fence_preserves_strict_payload(self):
        evidence=self.evidence()
        evidence.final='```json\n{"reviews":[]}\n```'
        self.assertEqual(evidence.result()['quality'],{'reviews':[]})
        evidence.final='The answer is {"reviews":[]}'
        with self.assertRaises(RuntimeError):evidence.result()

    def test_assistant_prose_and_unmatched_tool_output_are_not_evidence(self):
        evidence=SearchEvidence()
        evidence.accept({'method':'rawResponseItem/completed','params':{'item':{'type':'message','role':'assistant','content':'https://python.org/'}}})
        with self.assertRaises(RuntimeError):evidence.result()
        self.assertIsNone(tool_results('Web search results for "other" (0 results):','python'))
        self.assertEqual(tool_results('Web search results for "python" (0 results):','python'),[])
        self.assertIsNone(tool_results('Web search results for "python" (2 results):\n\n[1] Python\n    URL: https://python.org/\n    Snippet: Only one.','python'))

    def test_one_successful_query_cannot_hide_an_incomplete_or_unverifiable_search(self):
        for missing in ('output', 'execution', 'literal'):
            evidence = self.evidence()
            evidence.calls['second'] = 'another query'
            evidence.executed['second'] = 'another query'
            evidence.outputs['second'] = 'Web search results for "another query" (0 results):'
            if missing == 'output': evidence.outputs.pop('second')
            if missing == 'execution': evidence.executed.pop('second')
            if missing == 'literal': evidence.calls.pop('second')
            with self.subTest(missing=missing), self.assertRaises(RuntimeError): evidence.result()

    def test_native_search_and_empty_results_are_verified_by_call_id(self):
        evidence = SearchEvidence()
        for index, query in enumerate(('python', 'no matching results')):
            call = str(index)
            for method, item in [
                ('rawResponseItem/completed', {'type':'function_call','name':'web_search',
                 'arguments':json.dumps({'query':query,'num':5,'lr':'lang_en'}),'call_id':call}),
                ('item/completed', {'type':'webSearch','id':call,'query':query,'action':{'type':'search'}}),
                ('rawResponseItem/completed', {'type':'function_call_output','call_id':call,
                 'output': 'No web search results found for: '+query if index else
                 'Web search results for "python" (1 results):\n\n[1] Python\n    URL: https://python.org/\n    Snippet: Language documentation.'})]:
                evidence.accept({'method':method,'params':{'item':item}})
        self.assertEqual(evidence.result()['searchCount'], 2)
        self.assertEqual(len(evidence.result()['results']), 1)
        evidence.outputs['1'] = 'No web search results found for: someone else'
        with self.assertRaises(RuntimeError): evidence.result()

    def test_description_before_snippet_is_original_tool_evidence(self):
        raw = 'Web search results for "python" (1 results):\n\n[1] Python\n    URL: https://python.org/\n    Description: Official language.\n    Snippet: Documentation.'
        rows = tool_results(raw, 'python')
        self.assertEqual(len(rows), 1)
        self.assertIn('Official language.', rows[0]['snippet'])
        self.assertIn('Documentation.', rows[0]['snippet'])

    def test_batched_literal_searches_retain_each_nested_tool_result(self):
        evidence = SearchEvidence()
        code = '\n'.join('text(await tools.WebSearch('+json.dumps({'query':q})+'));' for q in ('python','birds','tides'))
        evidence.accept({'method':'rawResponseItem/completed','params':{'item':{
            'type':'custom_tool_call','name':'exec','input':code,'call_id':'batch'}}})
        outputs = []
        for query in ('python','birds','tides'):
            evidence.accept({'method':'item/completed','params':{'item':{
                'type':'webSearch','id':'nested:batch:'+query,'query':query,'action':{'type':'search'}}}})
            outputs.append({'type':'input_text','text':json.dumps({'result':
                f'Web search results for "{query}" (1 results):\n\n[1] {query}\n    URL: https://example.org/{query}\n    Snippet: Original tool output.'})})
        evidence.outputs['batch'] = outputs
        result = evidence.result()
        self.assertEqual(result['searchCount'], 3)
        self.assertEqual(len(result['results']), 3)
        for altered in (code+'text("fake");', 'const x=1;'+code, code.replace('await tools.', 'await untrusted.')):
            self.assertEqual(literal_queries({'type':'custom_tool_call','name':'exec','input':altered}), [])
        evidence.outputs['batch'] = outputs[:-1]
        with self.assertRaises(RuntimeError): evidence.result()

    def test_parallel_and_assigned_results_allow_no_transformation(self):
        parallel = '''const [r1, r2] = await Promise.all([
          tools.WebSearch({query: "bird navigation"}),
          tools.WebSearch({"query": "tide mechanics"})
        ]); text(r1); text(r2);'''
        item = lambda code: {'type':'custom_tool_call','name':'exec','input':code}
        self.assertEqual(literal_queries(item(parallel)), ['bird navigation','tide mechanics'])
        self.assertEqual(literal_queries(item('const r = await tools.WebSearch({query:"birds"}); text(r);')), ['birds'])
        for code in (parallel.replace('text(r1)', 'r1.result="fake"; text(r1)'),
                     parallel.replace('text(r2);',''), parallel+'text("fake");',
                     parallel.replace('text(r2)', 'text(r1)'),
                     parallel.replace('tools.WebSearch({query: "bird navigation"})', 'tools.Bash({command:"bad"})')):
            self.assertEqual(literal_queries(item(code)), [])

    def test_json_serialization_preserves_original_search_evidence(self):
        code='const result = await tools.WebSearch({"query":"python"}); text(JSON.stringify(result));'
        evidence=self.evidence(code=code)
        self.assertEqual(evidence.result()['results'][0]['url'],'https://python.org/')
        for code in (code.replace('JSON.stringify(result)', 'JSON.stringify(result.result="fake")'),
                     code.replace('text(JSON.stringify(result))', 'result.result="fake"; text(JSON.stringify(result))'),
                     code.replace('JSON.stringify(result)', 'JSON.stringify(result, () => "fake")')):
            self.assertEqual(literal_queries({'type':'custom_tool_call','name':'exec','input':code}),[])

    def test_missing_code_alias_does_not_discard_a_verified_native_search(self):
        evidence = self.evidence()
        evidence.calls['failed-alias'] = 'another query'
        evidence.outputs['failed-alias'] = [{'type':'input_text', 'text':'Script error:\nTypeError: tools.WebSearch is not a function'}]
        self.assertEqual(evidence.result()['searchCount'], 1)
        # An execution event is never excused by an error-looking string.
        evidence.executed['failed-alias'] = 'another query'
        with self.assertRaises(RuntimeError): evidence.result()


class SearchProcessTests(unittest.TestCase):
    def invoke(self, mode='success', cancel=False):
        real_popen=subprocess.Popen;processes=[];directories=[];stop=threading.Event()
        with tempfile.TemporaryDirectory() as tmp:
            script=Path(tmp)/'server.py';script.write_text(STUB)
            def spawn(args,**kwargs):
                self.assertEqual(args[1:3],['app-server','--stdio'])
                self.assertTrue(Path(kwargs['env']['TRAE_HOME']).is_dir())
                self.assertNotEqual(kwargs['env']['TRAE_HOME'],kwargs['env']['TRAECLI_HOME'])
                state_arg=next(a for a in args if a.startswith('sqlite_home='))
                state=Path(json.loads(state_arg.split('=',1)[1]))
                self.assertEqual(state.parent,Path(kwargs['cwd']))
                self.assertFalse(state.is_relative_to(Path(kwargs['env']['TRAECLI_HOME'])))
                # Exercise app-server's eager state creation and its cleanup on
                # success, failure and cancellation, before any thread exists.
                state.mkdir()
                import sqlite3
                with closing(sqlite3.connect(state/'state.sqlite')) as db, db:
                    db.execute('CREATE TABLE startup (id INTEGER)')
                p=real_popen([sys.executable,str(script),mode],**kwargs)
                processes.append(p);directories.append(kwargs['cwd']);return p
            timer=threading.Timer(.3,stop.set) if cancel else None
            try:
                if timer:timer.start()
                with patch('tide.core.traex_search.subprocess.Popen',side_effect=spawn):
                    return search(sys.executable,'fixture',('x'*90000)+'Unicode end \u03bb',.8 if mode=='hang' else 5,stop,CallTimeout)
            finally:
                if timer:timer.cancel();timer.join()
                self.assertTrue(processes)
                self.assertTrue(all(p.poll() is not None for p in processes))
                self.assertTrue(all(not Path(d).exists() for d in directories))

    def test_large_prompt_and_token_usage(self):
        result,model,usage=self.invoke()
        self.assertEqual(result['searchCount'],1)
        self.assertEqual(model,'fixture')
        self.assertEqual(usage,{'input_tokens':11,'output_tokens':2})
        self.assertEqual(result['modelSelection'], {'requested':'auto','selected':'fixture','fallbackReason':'auto_not_in_catalog'})

    def test_auto_catalog_selection_and_explicit_unavailable_fallback(self):
        result,model,_=self.invoke('auto')
        self.assertEqual(model,'auto')
        self.assertNotIn('fallbackReason',result['modelSelection'])
        result,model,_=self.invoke('auto-rejected')
        self.assertEqual(model,'fixture')
        self.assertEqual(result['modelSelection']['fallbackReason'],'auto_unavailable')

    def test_auto_alias_and_paginated_catalog(self):
        _,model,_=self.invoke('paged-auto')
        self.assertEqual(model,'router-auto')
        result,model,_=self.invoke('alias-rejected')
        self.assertEqual(model,'fixture')
        self.assertEqual(result['modelSelection']['fallbackReason'],'auto_unavailable')

    def test_early_exit_retains_code_and_safe_reason_without_stderr_payload(self):
        with self.assertRaises(RuntimeError) as caught:self.invoke('panic')
        error=caught.exception
        self.assertEqual(error.diagnostic['exitCode'],7)
        self.assertEqual(error.diagnostic['reason'],'runtime_panic')
        self.assertEqual(error.diagnostic['phase'],'initialize')
        self.assertNotIn('XYZ',str(error))
        self.assertNotIn('PRIVATE',json.dumps(error.diagnostic))

    def test_timeout_kills_child_that_never_reads(self):
        with self.assertRaises(CallTimeout):self.invoke('hang')

    def test_cancellation_kills_child(self):
        with self.assertRaisesRegex(RuntimeError,'stopped'):self.invoke('hang',cancel=True)

    def test_output_bound_kills_child(self):
        with self.assertRaisesRegex(RuntimeError,'size limit'):self.invoke('oversize')

    def test_bursty_rpc_requests_do_not_overflow_send_queue(self):
        result, _, _ = self.invoke('burst-rpc')
        self.assertEqual(result['searchCount'], 1)

    def test_sequential_bindings_comments_and_optional_search_args_are_verified(self):
        seq = '''// Search two public queries without transformation
const r1 = await tools.WebSearch({query: "ocean circulation", num: 5});
const r2 = await tools.WebSearch({"query": "tide harmonics", "lr": "lang_en"});
text(r1);
text(r2);'''
        item = lambda code: {'type': 'custom_tool_call', 'name': 'exec', 'input': code}
        self.assertEqual(literal_queries(item(seq)), ['ocean circulation', 'tide harmonics'])
        self.assertEqual(literal_queries({'type': 'function_call', 'name': 'WebSearch',
                                          'arguments': json.dumps({'query': 'kelp forest', 'num': 4, 'lr': 'lang_en'})}),
                         ['kelp forest'])
        for bad in (seq.replace('text(r2);', ''), seq + '\nconst x = 1;', seq.replace('text(r1);', 'text(r2);')):
            self.assertEqual(literal_queries(item(bad)), [])

    def test_snake_case_tools_web_search_code_mode_expressions_are_verified(self):
        item = lambda code: {'type': 'custom_tool_call', 'name': 'exec', 'input': code}
        single = 'text(await tools.web_search({"query":"SQLite WAL concurrency benchmark"}));\n'
        self.assertEqual(literal_queries(item(single)), ['SQLite WAL concurrency benchmark'])
        parallel = '''const [a, b] = await Promise.all([
          tools.web_search({query: "raft lease read"}),
          tools.web_search({"query": "mvcc compaction"})
        ]);
        text(a); text(b);'''
        self.assertEqual(literal_queries(item(parallel)), ['raft lease read', 'mvcc compaction'])
        ev = SearchEvidence()
        ev.accept({'method': 'rawResponseItem/completed', 'params': {'item': {
            'type': 'custom_tool_call', 'name': 'exec', 'call_id': 'c1', 'input': single,
        }}})
        ev.accept({'method': 'item/completed', 'params': {'item': {
            'type': 'webSearch', 'id': 'nested:c1:0',
            'query': 'SQLite WAL concurrency benchmark', 'action': {'type': 'search'},
        }}})
        ev.accept({'method': 'rawResponseItem/completed', 'params': {'item': {
            'type': 'custom_tool_call_output', 'call_id': 'c1',
            'output': json.dumps({'result': 'Web search results for "SQLite WAL concurrency benchmark" (1 results):\n\n[1] SQLite WAL\n    URL: https://sqlite.org/wal.html\n    Snippet: Write-Ahead Logging.'}),
        }}})
        res = ev.result()
        self.assertEqual(res['queries'], ['SQLite WAL concurrency benchmark'])
        self.assertEqual(res['searchCount'], 1)
        self.assertEqual(res['results'][0]['url'], 'https://sqlite.org/wal.html')
        # Missing code-mode snake_case alias does not block a verified native search.
        ev.calls['failed-snake'] = ['unused']
        ev.outputs['failed-snake'] = [{'type': 'input_text', 'text': 'Script error:\nTypeError: tools.web_search is not a function'}]
        self.assertEqual(ev.result()['queries'], ['SQLite WAL concurrency benchmark'])
