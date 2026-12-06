"""Crash-released process capacity and durable per-job request ceilings."""
import functools
import os
import time
from contextlib import contextmanager
from pathlib import Path
from tide.core.settings import file_lock, write_json


@contextmanager
def process_slot(stop, directory=None, capacity=12, timeout=180):
    root = Path(directory or os.environ.get('TIDE_MODEL_SLOTS_DIR') or Path.home()/'.cache/tide/model-workers')
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    deadline = time.monotonic()+timeout
    stream = None
    while stream is None:
        if stop.is_set(): raise RuntimeError('Model request cancelled while waiting for shared capacity.')
        for index in range(capacity):
            candidate = (root/f'{index}.lock').open('a+b')
            if not candidate.tell(): candidate.write(b'0'); candidate.flush()
            candidate.seek(0)
            try:
                if os.name == 'nt':
                    import msvcrt
                    msvcrt.locking(candidate.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(candidate.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                stream = candidate
                break
            except OSError:
                candidate.close()
        if stream is None:
            if time.monotonic() >= deadline: raise RuntimeError('Shared model capacity is busy; retry later.')
            stop.wait(.05)
    try:
        yield
    finally:
        if os.name == 'nt':
            stream.seek(0); msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
        stream.close()


class BudgetExhaustedError(RuntimeError):
    """Per-job model request ceiling reached; existing cards are preserved."""


def remaining_calls():
    """Return remaining calls for the current job budget, or None when unbounded."""
    directory = os.environ.get('TIDE_JOB_BUDGET_DIR')
    if not directory:
        return None
    try:
        limit = int(os.environ.get('TIDE_JOB_CALL_LIMIT', '300'))
        if limit < 1:
            return 0
    except (ValueError, TypeError):
        return 0
    path = Path(directory) / 'calls.json'
    if not path.exists():
        return limit
    import json
    try:
        used = json.loads(path.read_text(encoding='utf-8')).get('attempts', 0)
        if type(used) is not int or used < 0:
            return 0
    except (ValueError, KeyError, TypeError, OSError):
        return 0
    return max(0, limit - used)


def reserve_call():
    directory = os.environ.get('TIDE_JOB_BUDGET_DIR')
    if not directory: return
    root = Path(directory)
    try:
        limit = int(os.environ.get('TIDE_JOB_CALL_LIMIT', '300'))
        if limit < 1:
            raise ValueError
    except (ValueError, TypeError):
        raise RuntimeError('Invalid job call limit configuration; no model request was sent.') from None
    with file_lock(root):
        path = root/'calls.json'
        # Corrupt usage must never silently reset the allowance.
        if path.exists():
            import json
            try:
                used = json.loads(path.read_text(encoding='utf-8'))['attempts']
                if type(used) is not int or used < 0: raise ValueError()
            except (ValueError, KeyError, TypeError):
                raise RuntimeError('Job usage record is invalid; no model request was sent.') from None
        else: used = 0
        if used >= limit: raise BudgetExhaustedError('Model request budget exhausted; existing cards are preserved.')
        write_json(path, {'attempts': used+1, 'limit': limit})


def bounded_transport(function):
    @functools.wraps(function)
    def call(self, *args, **kwargs):
        with process_slot(self._stop):
            reserve_call()
            return function(self, *args, **kwargs)
    return call
