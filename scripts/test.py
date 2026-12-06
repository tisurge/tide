#!/usr/bin/env python3
"""Run focused or complete Tide regression tests from the source checkout."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path
root = Path(__file__).resolve().parents[1]
paths = [str(root/'src'), str(root/'tests')]
env = {**os.environ, 'PYTHONPATH': os.pathsep.join(paths), **({'TMPDIR': '/tmp'} if sys.platform == 'darwin' else {})}
# Subprocess fixtures place fake CLIs on PATH; never inherit a real desktop CLI
# that would bypass those fixtures and send test prompts to a live model.
env.pop('CODEX_APP_RUNTIME_CLI_PATH', None)
args = sys.argv[1:] or ['discover', '-s', 'tests', '-q']
with tempfile.TemporaryDirectory(prefix='tide-tests-') as temporary:
    # Simulated transports must not compete with a user's live model requests
    # or another test run. Capacity tests still share locks within this suite.
    env['TIDE_DATA_DIR'] = str(Path(temporary)/'data')
    env['TIDE_MODEL_SLOTS_DIR'] = str(Path(temporary)/'model-slots')
    raise SystemExit(subprocess.call([sys.executable, '-m', 'unittest', *args], cwd=root, env=env))
