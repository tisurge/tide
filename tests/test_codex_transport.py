"""Real subprocess regressions for slow CLI startup, input integrity and cleanup."""
import hashlib
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from tide.core.providers import CallTimeout, ModelClient


STUB = '''import hashlib,json,sys,time
from pathlib import Path
time.sleep(float(sys.argv[1]))
data=sys.stdin.buffer.read()
out=Path(sys.argv[sys.argv.index('--output-last-message')+1])
out.write_text(json.dumps({'bytes':len(data),'sha256':hashlib.sha256(data).hexdigest()}))
print(json.dumps({'type':'turn.completed','usage':{'output_tokens':1}}))
'''


class CodexTransportTests(unittest.TestCase):
    backend = 'codex'
    def invoke(self, prompt, delay=1.1, seconds=8, cancel=False):
        real_popen = subprocess.Popen
        processes, workspaces = [], []
        stop = threading.Event()
        timer = None
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            script = root/'reader.py'
            script.write_text(STUB, encoding='utf-8')
            def spawn(args, **kwargs):
                process = real_popen([sys.executable, str(script), str(delay), *args[1:]], **kwargs)
                processes.append(process)
                workspaces.append(Path(kwargs['cwd']))
                return process
            try:
                with patch.dict(os.environ, {'TIDE_MODEL_SLOTS_DIR':str(root/'slots')}), \
                        patch('tide.core.providers.STOP', stop), \
                        patch('tide.core.providers.'+self.backend+'_executable', return_value=sys.executable), \
                        patch('tide.core.providers.subprocess.Popen', side_effect=spawn):
                    if cancel:
                        timer = threading.Timer(.7, stop.set)
                        timer.start()
                    return getattr(ModelClient({'model':'fixture'}), '_'+self.backend)(prompt, {}, seconds=seconds)
            finally:
                if timer:
                    timer.cancel()
                    timer.join()
                self.assertTrue(processes)
                self.assertTrue(all(p.poll() is not None for p in processes), 'CLI child survived transport completion')
                self.assertTrue(all(not p.exists() for p in workspaces), 'Private prompt workspace survived cleanup')

    def test_slow_reader_receives_large_unicode_prompt_and_eof(self):
        # Larger than the normal pipe buffer; startup exceeds the .5 s poll.
        prompt = ('\u03bb\U0001f642\r\n'*16000)+'end\n'
        raw, _, usage = self.invoke(prompt)
        data = prompt.encode('utf-8')
        self.assertEqual(raw, {'bytes':len(data),'sha256':hashlib.sha256(data).hexdigest()})
        self.assertEqual(usage, {'output_tokens':1})

    def test_deadline_still_terminates_a_cli_that_never_reads(self):
        started = time.monotonic()
        with self.assertRaises(CallTimeout):
            self.invoke('x'*60000, delay=30, seconds=.8)
        self.assertLess(time.monotonic()-started, 5)

    def test_cancellation_still_terminates_a_cli_that_never_reads(self):
        with self.assertRaisesRegex(RuntimeError, 'stopped'):
            self.invoke('x'*60000, delay=30, cancel=True)

    def test_sandboxed_cli_hanging_in_post_turn_teardown_still_delivers_streamed_json(self):
        hanging_stub = '''import json,sys,time
_ = sys.stdin.buffer.read()
print(json.dumps({'type':'item.completed','item':{'id':'item_1','type':'agent_message','text':json.dumps({'ok':True})}}), flush=True)
print(json.dumps({'type':'turn.completed','usage':{'output_tokens':12}}), flush=True)
time.sleep(30)
'''
        real_popen = subprocess.Popen
        processes = []
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            script = root/'hanging.py'
            script.write_text(hanging_stub, encoding='utf-8')
            def spawn(args, **kwargs):
                p = real_popen([sys.executable, str(script), *args[1:]], **kwargs)
                processes.append(p)
                return p
            started = time.monotonic()
            with patch.dict(os.environ, {'TIDE_MODEL_SLOTS_DIR':str(root/'slots')}), \
                    patch('tide.core.providers.'+self.backend+'_executable', return_value=sys.executable), \
                    patch('tide.core.providers.subprocess.Popen', side_effect=spawn):
                raw, _, usage = getattr(ModelClient({'model':'fixture'}), '_'+self.backend)('prompt', {}, seconds=10)
            elapsed = time.monotonic() - started
            self.assertEqual(raw, {'ok': True})
            self.assertEqual(usage, {'output_tokens': 12})
            self.assertLess(elapsed, 6)
            self.assertTrue(all(p.poll() is not None for p in processes))


class TraeXTransportTests(CodexTransportTests):
    backend = 'traex'


class StructuredJsonParseTests(unittest.TestCase):
    def test_parse_structured_json_unwraps_single_fenced_or_prose_wrapped_object_and_rejects_ambiguous(self):
        from tide.core.providers import _parse_structured_json
        self.assertEqual(_parse_structured_json('\ufeff  {"ok": true}  '), {'ok': True})
        self.assertEqual(_parse_structured_json('Here is the result:\n```json\n{"chunks": [1, 2]}\n```\n'), {'chunks': [1, 2]})
        self.assertEqual(_parse_structured_json('Analysis complete: {"verdict": "accept", "score": 9} done.'), {'verdict': 'accept', 'score': 9})
        with self.assertRaises(ValueError):
            _parse_structured_json('{"a": 1} and {"b": 2}')
        with self.assertRaises(ValueError):
            _parse_structured_json('{"truncated": [1, 2')


if __name__ == '__main__':
    unittest.main()
