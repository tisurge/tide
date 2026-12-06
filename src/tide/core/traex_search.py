"""Bounded TraeX stdio search transport, consuming original WebSearch output.

Exec JSON omits search results in TraeX 0.214.1. App-server's raw response items
retain them. Only a literal WebSearch call with unmodified output is accepted.
"""
import json
from contextlib import ExitStack
import os
import queue
import re
import signal
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from tide.core.clients import traex_home
from tide.core.transport_diagnostics import ErrorTail, TransportError

DISABLED_TOOLS = ('Bash', 'Read', 'Write', 'Edit', 'MultiEdit', 'Glob', 'Grep',
                  'Agent', 'Task', 'Skill', 'WebFetch', 'NotebookEdit', 'CloseAgent',
                  'CronCreate', 'CronDelete', 'CronList', 'EnterPlanMode', 'ExitPlanMode',
                  'Monitor', 'SendMessage', 'TaskOutput', 'TaskStop', 'AskUserQuestion')
DISABLED_FEATURES = ('apps', 'plugins', 'hooks', 'memories', 'shell_tool', 'unified_exec',
                     'multi_agent', 'multi_agent_v2', 'computer_use', 'browser_use',
                     'browser_use_external', 'in_app_browser', 'image_generation',
                     'skill_search', 'tool_suggest')
SEARCH_INSTRUCTIONS = '''You are a public search worker. Only public web search is permitted.
Prefer the native web_search tool when it is available. Use its query argument;
num and lr are optional. Otherwise call WebSearch directly, or use exactly this
code-mode call with a JSON object containing one query:
text(await tools.WebSearch({"query":"your query"}));
For multiple queries, repeat that literal expression separately. Do not use loops,
array mapping or result transformations to batch queries, even if the task suggests batching.
Do not add other JavaScript, comments, alter results, write a plan, access files, or call other tools.
Issue the bounded search queries promptly without multi-round follow-up searches or extended deliberation.
After searching, return ONLY the requested source quality JSON object (raw JSON or a single ```json fenced block, with no prose before or after). The program verifies it against original tool output.
'''


def literal_query(item):
    if item.get('type') == 'function_call' and item.get('name') in ('WebSearch', 'web_search'):
        raw = item.get('arguments', '')
    elif item.get('type') == 'custom_tool_call' and item.get('name') == 'exec':
        match = re.fullmatch(r'\s*text\(\s*await tools\.(?:WebSearch|web_search)\((\{.*\})\)\s*\);?\s*',
                             item.get('input', ''), re.S)
        if not match:
            return None
        raw = match[1]
    else:
        return None
    try:
        args = json.loads(raw)
        allowed = {'query', 'num', 'lr'}
        if (isinstance(args, dict) and 'query' in args and not set(args)-allowed and isinstance(args['query'], str)
                and ('num' not in args or type(args['num']) is int and 1 <= args['num'] <= 20)
                and ('lr' not in args or isinstance(args['lr'], str) and len(args['lr']) <= 80)
                and 0 < len(args['query']) <= 2000):
            return args['query']
    except (ValueError, TypeError):
        pass
    return None


def search_expression(code):
    """Parse one literal WebSearch expression without evaluating JavaScript."""
    prefix = re.match(r'\s*(?:await\s+)?tools\.(?:WebSearch|web_search)\(\s*', code)
    if not prefix:
        return None
    literal = code[prefix.end():]
    # JavaScript permits unquoted object keys. Only fixed allowed keys are normalized;
    # values still pass JSON decoding, including embedded quotes/braces.
    try:
        args, orig_end = json.JSONDecoder().raw_decode(literal)
    except ValueError:
        shifts = []
        def _norm(match):
            if match.group(0).startswith('"'):
                return match.group(0)
            shifts.append(match.start(2))
            return f'{match[1]}"{match[2]}"{match[3]}'
        normalized = re.sub(r'"(?:\\.|[^"\\])*"|([\{,]\s*)(query|num|lr)(\s*:)', _norm, literal)
        try:
            args, end = json.JSONDecoder().raw_decode(normalized)
        except ValueError:
            return None
        used = sum(1 for idx, pos in enumerate(shifts) if pos + 2 * idx < end)
        orig_end = end - 2 * used
    query = literal_query({'type':'function_call', 'name':'WebSearch', 'arguments':json.dumps(args)})
    rest = literal[orig_end:]
    suffix = re.match(r'\s*\)', rest)
    return (query, rest[suffix.end():]) if query and suffix else None


def literal_queries(item):
    """Recognize identity-only result forwarding, never arbitrary JavaScript."""
    if item.get('type') != 'custom_tool_call' or item.get('name') != 'exec':
        query = literal_query(item)
        return [query] if query else []
    code, queries = item.get('input', ''), []
    if not isinstance(code, str):
        return []
    code = re.sub(r'(?m)^\s*//[^\n]*\n?', '', code)
    names = r'[A-Za-z_$][A-Za-z0-9_$]*'
    variables, printed = [], []
    while code.strip():
        direct = re.match(r'\s*text\(\s*(?=await\s)', code)
        if direct:
            parsed = search_expression(code[direct.end():])
            if not parsed or len(queries) >= 6:
                return []
            query, rest = parsed
            suffix = re.match(r'\s*\)\s*;?', rest)
            if not suffix:
                return []
            queries.append(query)
            code = rest[suffix.end():]
            continue
        parallel = re.match(r'\s*(?:const|let)\s*\[('+names+r'(?:\s*,\s*'+names+r')*)\]\s*=\s*await\s+Promise\.all\(\[\s*', code)
        assigned = re.match(r'\s*(?:const|let)\s+('+names+r')\s*=\s*(?=await\s)', code)
        if parallel or assigned:
            binding = parallel or assigned
            bound = [v.strip() for v in binding[1].split(',')]
            if len(set(bound)) != len(bound) or set(bound) & set(variables) or len(queries) + len(bound) > 6:
                return []
            code = code[binding.end():]
            for index in range(len(bound)):
                parsed = search_expression(code)
                if not parsed:
                    return []
                query, code = parsed
                queries.append(query)
                if index < len(bound)-1:
                    comma = re.match(r'\s*,\s*', code)
                    if not comma:
                        return []
                    code = code[comma.end():]
            end = re.match(r'\s*\]\s*\)\s*;?' if parallel else r'\s*;?', code)
            if not end:
                return []
            variables.extend(bound)
            code = code[end.end():]
            continue
        output = re.match(r'\s*text\(\s*(?:('+names+r')|JSON\.stringify\(\s*('+names+r')\s*\))\s*\)\s*;?', code)
        if output:
            var_name = output[1] or output[2]
            if var_name not in variables:
                return []
            printed.append(var_name)
            code = code[output.end():]
            continue
        return []
    if variables and sorted(printed) != sorted(variables):
        return []
    return queries


def tool_results(output, query):
    blocks = output if isinstance(output, list) else [{'type':'input_text', 'text':output}]
    for block in blocks:
        if not isinstance(block, dict) or block.get('type') not in ('input_text', 'text'):
            continue
        raw = block.get('text', '')
        try:
            data = json.loads(raw)
            raw = data.get('result', '') if isinstance(data, dict) else ''
        except (ValueError, TypeError):
            pass
        if not isinstance(raw, str):
            continue
        if raw.strip() == 'No web search results found for: '+query:
            return []
        header = re.match(r'Web search results for "(.*?)" \((\d+) results?\):', raw, re.S)
        if not header or header[1] != query:
            continue
        results = []
        for found in re.finditer(r'(?m)^\[(\d+)\] ([^\n]+)\n\s+URL: (https?://\S+)\n\s+(?:Description|Snippet): (.*?)(?=\n\[\d+\] |\Z)', raw[header.end():], re.S):
            url = found[3]
            try:
                parsed = urlsplit(url)
                if not parsed.hostname or parsed.username or parsed.password:
                    continue
            except ValueError:
                continue
            results.append({'type':'text_result', 'title':found[2][:1000], 'url':url,
                            'snippet':found[4].strip()[:12000]})
        if len(results) == int(header[2]):
            return results
    return None


class SearchEvidence:
    def __init__(self):
        self.calls, self.executed, self.outputs, self.usage = {}, {}, {}, {}
        self.final = None

    def accept(self, event):
        params = event.get('params') or {}
        item = params.get('item') or {}
        method = event.get('method')
        if method == 'item/completed' and item.get('type') == 'agentMessage':
            self.final = item.get('text')
        if method == 'rawResponseItem/completed':
            if item.get('type') == 'message' and item.get('role') == 'assistant':
                text = ''.join(c.get('text', '') for c in item.get('content', []) if isinstance(c, dict) and c.get('type') in ('output_text', 'text'))
                if text: self.final = text
            queries = literal_queries(item)
            call_id = item.get('call_id')
            if queries and isinstance(call_id, str):
                self.calls[call_id] = queries
            if item.get('type') in ('custom_tool_call_output', 'function_call_output') and isinstance(call_id, str):
                self.outputs[call_id] = item.get('output')
        if method == 'item/completed' and item.get('type') == 'webSearch' and (item.get('action') or {}).get('type') == 'search':
            self.executed[item['id']] = item.get('query') or item['action'].get('query')
        if method == 'thread/tokenUsage/updated':
            total = (params.get('tokenUsage') or {}).get('total') or {}
            self.usage = {target:total[source] for source,target in
                          (('inputTokens','input_tokens'), ('cachedInputTokens','cached_input_tokens'),
                           ('outputTokens','output_tokens'), ('reasoningOutputTokens','reasoning_output_tokens'))
                          if isinstance(total.get(source), (int, float))}

    def result(self):
        results, queries, verified = [], [], set()
        searches = ((call_id, query) for call_id, values in self.calls.items()
                    for query in ([values] if isinstance(values, str) else values))
        for call_id, query in searches:
            matched = {key for key, actual in self.executed.items()
                       if query == actual and (key == call_id or ':'+call_id+':' in key)}
            # A runtime lacking the code-mode alias can reject that literal call
            # before a native search succeeds. This is not a search/result; all
            # actual webSearch events must still be verified below.
            if not matched and any(
                err in str(self.outputs.get(call_id))
                for err in ('TypeError: tools.WebSearch is not a function',
                            'TypeError: tools.web_search is not a function')
            ):
                continue
            rows = tool_results(self.outputs.get(call_id), query)
            if not matched or rows is None:
                raise RuntimeError('TraeX returned incomplete WebSearch evidence. Retry this search later.')
            verified.update(matched)
            results.extend(rows)
            queries.append(query)
        if verified != set(self.executed):
            raise RuntimeError('TraeX returned unverifiable WebSearch evidence. Retry this search later.')
        if not queries:
            raise RuntimeError('TraeX did not return verifiable WebSearch output. Model-generated links were not substituted.')
        try:
            final = (self.final or '{}').strip()
            fenced = re.fullmatch(r'```(?:json)?\s*(\{.*\})\s*```', final, re.S)
            quality = json.loads(fenced[1] if fenced else final)
        except ValueError:
            raise RuntimeError('TraeX did not return valid source quality JSON.') from None
        return {'results':results, 'searchCount':len(queries), 'queries':queries, 'quality':quality}


def search(executable, model, prompt, seconds, stop, timeout_error, prefer_auto=True):
    with tempfile.TemporaryDirectory(prefix='tide-internal-') as tmp:
        (Path(tmp)/'resources').mkdir(mode=0o700)
        # Keep login in its original runtime directory. Do not copy credentials or
        # load user hooks/MCP/skills/config into a background discovery worker.
        env = {**os.environ, 'TRAECLI_HOME':str(traex_home()), 'TRAE_HOME':str(Path(tmp)/'resources')}
        # App-server initializes SQLite before thread/start's ephemeral flag is
        # applied. Keep that writable state beside this search, not beside the
        # user's login/session databases (which desktop tools may only read).
        args = [executable, 'app-server', '--stdio',
                '-c', 'sqlite_home='+json.dumps(str(Path(tmp)/'state'))]
        for feature in DISABLED_FEATURES:
            args += ['--disable', feature]
        events, sends = queue.Queue(maxsize=256), queue.Queue(maxsize=64)
        finished = threading.Event()
        deadline = time.monotonic()+seconds
        def enqueue(value):
            while not finished.is_set() and not stop.is_set():
                try:
                    events.put(value, timeout=.1)
                    return
                except queue.Full:
                    pass
        def enqueue_send(value):
            while not finished.is_set() and not stop.is_set():
                if time.monotonic() >= deadline:
                    raise timeout_error(f'TraeX call exceeded {seconds} seconds.')
                try:
                    sends.put(value, timeout=.1)
                    return
                except queue.Full:
                    pass
        with ExitStack() as streams:
            process = subprocess.Popen(args, cwd=tmp, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                       stderr=subprocess.PIPE, start_new_session=os.name != 'nt')
            errors = ErrorTail(process.stderr)
            streams.callback(process.stderr.close)
            phase = 'initialize'
            def failure(reason=None, rpc_code=None):
                code = process.poll()
                if code is not None:
                    errors.thread.join(timeout=.2)
                reason = reason or errors.reason()
                detail = {'provider':'traex', 'phase':phase, 'requestedModel':model,
                          'reason':reason, 'exitCode':code}
                if type(rpc_code) is int:
                    detail['rpcCode'] = rpc_code
                return TransportError(
                    f'TraeX search failed during {phase}: {reason} (exit code {code}).', **detail)
            def read():
                total = 0
                try:
                    while not finished.is_set():
                        line = process.stdout.readline(2*1024*1024+1)
                        if not line:
                            break
                        total += len(line)
                        if len(line) > 2*1024*1024 or total > 32*1024*1024:
                            enqueue(RuntimeError('TraeX search output exceeded its size limit.'))
                            return
                        try:
                            value = json.loads(line)
                        except ValueError:
                            continue
                        if isinstance(value, dict):
                            enqueue(value)
                except (OSError, ValueError):
                    pass
                finally:
                    enqueue('process_eof')
            def write():
                try:
                    while not finished.is_set():
                        try:
                            value = sends.get(timeout=.1)
                        except queue.Empty:
                            continue
                        process.stdin.write((json.dumps(value, ensure_ascii=False)+'\n').encode())
                        process.stdin.flush()
                except (OSError, ValueError):
                    enqueue(RuntimeError('TraeX search input failed.'))
            reader, writer = threading.Thread(target=read, daemon=True), threading.Thread(target=write, daemon=True)
            reader.start(); writer.start()
            def send(method, params, ident=None):
                enqueue_send({'method':method, 'params':params, **({'id':ident} if ident is not None else {})})
            evidence, thread_id = SearchEvidence(), None
            fallback_model = model
            selection = {'requested':'auto' if prefer_auto else model, 'selected':model}
            auto_selected = False
            catalog_cursors = set()
            def start_thread():
                cfg = {'web_search':'live', 'model_reasoning_effort':'low',
                       '__trae_session_disabled_tool_names':[{'name':name, 'namespace':None} for name in DISABLED_TOOLS]}
                send('thread/start', {'cwd':tmp, 'ephemeral':True, 'experimentalRawEvents':True,
                                     'approvalPolicy':'never', 'sandbox':'read-only', 'config':cfg,
                                     'baseInstructions':SEARCH_INSTRUCTIONS, **({'model':model} if model else {})}, 2)
            try:
                send('initialize', {'clientInfo':{'name':'tide', 'version':'1'}, 'capabilities':{'experimentalApi':True}}, 1)
                while True:
                    if stop.is_set():
                        raise RuntimeError('The TraeX request was stopped.')
                    if time.monotonic() >= deadline:
                        raise timeout_error(f'TraeX call exceeded {seconds} seconds.')
                    try:
                        event = events.get(timeout=.1)
                    except queue.Empty:
                        continue
                    if isinstance(event, Exception):
                        raise event
                    if event == 'process_eof':
                        try:
                            process.wait(timeout=.2)
                        except subprocess.TimeoutExpired:
                            pass
                        raise failure()
                    if event.get('error'):
                        upstream = event['error']
                        # Classify only; upstream messages can include private payloads.
                        text = str(upstream.get('message', '')).lower() if isinstance(upstream, dict) else ''
                        reason = ('model_unavailable' if re.search(
                            r'metadata could not be resolved|model_not_found|unknown model|model.*(?:not supported|unavailable)', text)
                            else 'setup_rejected')
                        if event.get('id') == 4:
                            selection['fallbackReason'] = 'auto_catalog_unavailable'
                            phase = 'thread/start'
                            start_thread()
                            continue
                        if (event.get('id') == 2 and reason == 'model_unavailable'
                                and auto_selected):
                            model = fallback_model
                            auto_selected = False
                            selection.update(selected=model, fallbackReason='auto_unavailable')
                            start_thread()
                            continue
                        raise failure(reason, upstream.get('code') if isinstance(upstream, dict) else None)
                    if event.get('method') and 'id' in event:
                        # This client never grants approvals or implements task tools.
                        enqueue_send({'id':event['id'], 'error':{'code':-32601, 'message':'Tide search does not allow this request.'}})
                        continue
                    if event.get('id') == 1:
                        send('initialized', {})
                        if prefer_auto:
                            phase = 'model/list'
                            send('model/list', {'includeHidden':False}, 4)
                        else:
                            phase = 'thread/start'
                            start_thread()
                    if event.get('id') == 4:
                        catalog = event.get('result', {}).get('data', [])
                        auto = next((r.get('model') or r.get('id') for r in catalog if isinstance(r, dict)
                                     and any(str(r.get(k, '')).lower() == 'auto' for k in ('model','id','displayName'))), None)
                        if auto:
                            model = auto
                            auto_selected = True
                            selection['selected'] = model
                        else:
                            cursor = event.get('result', {}).get('nextCursor')
                            if cursor and cursor not in catalog_cursors and len(catalog_cursors) < 20:
                                catalog_cursors.add(cursor)
                                send('model/list', {'includeHidden':False, 'cursor':cursor}, 4)
                                continue
                            selection['fallbackReason'] = 'auto_not_in_catalog'
                        phase = 'thread/start'
                        start_thread()
                    if event.get('id') == 2:
                        phase = 'turn/start'
                        thread_id = event.get('result', {}).get('thread', {}).get('id')
                        if not thread_id:
                            raise RuntimeError('TraeX returned no search thread.')
                        send('turn/start', {'threadId':thread_id, 'input':[{'type':'text',
                                              'text':prompt+'\n'+SEARCH_INSTRUCTIONS, 'text_elements':[]}]}, 3)
                    params = event.get('params') or {}
                    if thread_id and params.get('threadId') == thread_id:
                        evidence.accept(event)
                        if event.get('method') == 'turn/completed':
                            if (params.get('turn') or {}).get('status') != 'completed':
                                raise failure('turn_failed')
                            return {**evidence.result(), 'modelSelection':selection}, model or 'TraeX default model', evidence.usage
            finally:
                finished.set()
                if process.poll() is None:
                    try:
                        os.killpg(process.pid, signal.SIGTERM) if os.name != 'nt' else process.terminate()
                        process.wait(timeout=3)
                    except (ProcessLookupError, subprocess.TimeoutExpired):
                        if process.poll() is None:
                            os.killpg(process.pid, signal.SIGKILL) if os.name != 'nt' else process.kill()
                            process.wait()
                reader.join(timeout=2); writer.join(timeout=2)
                errors.thread.join(timeout=2)
                process.stdin.close(); process.stdout.close()
