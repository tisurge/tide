"""Shared detached process launch and job ledger updates for bounded workers."""
from collections.abc import Mapping
import json
import os
import re
import subprocess
import sys
import time
import threading
import signal
from contextlib import contextmanager
from pathlib import Path
from tide.core.job_state import recover
from tide.core.settings import SettingsStore, read_json, LockBusyError

_SPAWNED_JOBS = set()
_FOREIGN_JOBS = set()


def record_spawned_job(job_id):
    if job_id:
        _SPAWNED_JOBS.add(job_id)
        _FOREIGN_JOBS.discard(job_id)


def record_observed_job(job, state=None):
    """Mark an already-active ledger job as foreign unless started by this process."""
    if not isinstance(job, dict):
        return
    job_id = job.get('id')
    if not job_id or job.get('status') not in ('queued', 'running') or job_id in _SPAWNED_JOBS:
        return
    if state and _SPAWNED_JOBS:
        known = set(_SPAWNED_JOBS)
        entries = [*state.get('jobHistory', []), *state.get('jobs', {}).values(), *state.get('todoJobs', {}).values()]
        for _ in range(8):
            before = len(known)
            known.update(j['id'] for j in entries if isinstance(j, dict) and j.get('id') and j.get('predecessorId') in known)
            known.update(j['continuationId'] for j in entries if isinstance(j, dict) and j.get('id') in known and j.get('continuationId'))
            if len(known) == before:
                break
        if job_id in known:
            _SPAWNED_JOBS.add(job_id)
            _FOREIGN_JOBS.discard(job_id)
            return
    _FOREIGN_JOBS.add(job_id)


def is_foreign_job(job_id):
    return bool(job_id) and job_id in _FOREIGN_JOBS and job_id not in _SPAWNED_JOBS


def reset_job_ownership():
    _SPAWNED_JOBS.clear()
    _FOREIGN_JOBS.clear()


@contextmanager
def worker_execution(store, command, job_id):
    """Record bootstrap/termination separately from later stale-job detection."""
    from tide.core.job_state import failure_details, published_count
    from tide.core.ledger import set_worker_mode
    from tide.core.providers import reset_models
    previous_worker_mode = set_worker_mode(True)
    reset_models()
    registry = JobRegistry(store, 'todoJobs' if command == '_todo-worker' else 'jobs',
                           'todos' if command == '_todo-worker' else 'refill')
    try:
        registry.update(job_id, expected='queued', workerBootedAt=time.time(), pid=os.getpid())
    except LockBusyError:
        pass
    handlers = {}
    stopped = []
    def terminate(number, _frame):
        from tide.core.providers import stop_models
        stopped.append(number)
        stop_models()
        raise SystemExit(128+number)
    if threading.current_thread() is threading.main_thread():
        for number in (signal.SIGTERM, signal.SIGINT):
            handlers[number] = signal.signal(number, terminate)
        if hasattr(signal, 'SIGHUP'):
            # Detached work is not tied to the invoking terminal's hangup.
            handlers[signal.SIGHUP] = signal.signal(signal.SIGHUP, signal.SIG_IGN)
    try:
        yield
    except BaseException as error:
        details = failure_details(error, 'worker')
        if stopped:
            details['failure'].update(reason='termination_signal', signal=stopped[-1])
        try:
            with store.transaction() as state:
                job = next((j for j in state.get(registry.field, {}).values() if j['id'] == job_id), None)
                if job and job.get('pid') in (None, os.getpid()) and job['status'] in ('queued', 'running'):
                    produced = published_count(job) if registry.kind == 'refill' else job.get('accepted', 0)
                    job.update(status='partial' if produced else 'failed', finishedAt=time.time(),
                               stopReason='worker_interrupted', retryAt=time.time()+60, **details)
        except LockBusyError:
            pass
        raise
    finally:
        for number, handler in handlers.items():
            signal.signal(number, handler)
        set_worker_mode(previous_worker_mode)


class DaemonUnavailableError(OSError):
    """Raised when delegate-only worker launch finds no reachable local Tide daemon."""


def _daemon_record(settings_directory):
    from tide.core.processes import alive
    info = read_json(Path(settings_directory)/'.web-server.json', {})
    if not isinstance(info, dict):
        return None
    pid, port = info.get('pid'), info.get('port')
    if (type(pid) is int and pid > 0 and pid != os.getpid()
            and type(port) is int and 1 <= port <= 65535 and alive(pid)):
        return {'pid': pid, 'port': port}
    return None


def daemon_available(settings_directory):
    """Fast local check whether a Tide Web daemon is alive to adopt detached workers."""
    return _daemon_record(settings_directory) is not None


# CLI, path and configured API key environment variables forwarded for local daemon delegation.
_DELEGATED_ENV_KEYS = (
    'CODEX_APP_RUNTIME_CLI_PATH',
    'CODEX_HOME',
    'TRAE_HOME',
    'TRAECLI_HOME',
    'TRAE_USER_DATA_DIR',
    'CLAUDE_CONFIG_DIR',
    'CURSOR_CONFIG_DIR',
    'TIDE_API_KEY',
    'PATH',
)
_FORBIDDEN_DELEGATED_ENV_PREFIXES = ('PYTHON', 'LD_', 'DYLD_', 'TIDE_JOB_')
_ENV_NAME_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_]{0,79}$')


def _valid_api_key_env(cfg):
    if not isinstance(cfg, dict):
        return ''
    key_env = cfg.get('keyEnv')
    if (isinstance(key_env, str) and _ENV_NAME_RE.fullmatch(key_env)
            and not key_env.startswith(_FORBIDDEN_DELEGATED_ENV_PREFIXES)):
        return key_env
    return ''


def _allowlisted_env(raw, *, extra_keys=()):
    if not isinstance(raw, Mapping):
        return {}
    allowed = set(_DELEGATED_ENV_KEYS)
    for name in extra_keys:
        if (isinstance(name, str) and _ENV_NAME_RE.fullmatch(name)
                and not name.startswith(_FORBIDDEN_DELEGATED_ENV_PREFIXES)):
            allowed.add(name)
    return {
        k: v for k, v in raw.items()
        if k in allowed and isinstance(v, str) and v and '\x00' not in v
    }


def _delegate_worker_to_daemon(store, command, job_id):
    """Ask a running local Tide Web server to spawn the worker outside short-lived host shells."""
    from types import SimpleNamespace
    from urllib.request import ProxyHandler, Request, build_opener
    daemon = _daemon_record(store.settings_directory)
    if daemon is None:
        return None
    port = daemon['port']
    key_env = _valid_api_key_env(SettingsStore(store.settings_directory).get())
    forwarded_env = _allowlisted_env(os.environ, extra_keys=(key_env,) if key_env else ())
    body_obj = {'command': command, 'jobId': job_id}
    if forwarded_env:
        body_obj['env'] = forwarded_env
    payload = json.dumps(body_obj).encode('utf-8')
    req = Request(
        f'http://127.0.0.1:{port}/api/feed/spawn-worker',
        data=payload,
        headers={'Content-Type': 'application/json', 'X-Tide-Local': '1'},
        method='POST',
    )
    try:
        with build_opener(ProxyHandler({})).open(req, timeout=0.35) as resp:
            if resp.status != 200:
                return None
            body = json.loads(resp.read().decode('utf-8'))
            child_pid = body.get('pid') if isinstance(body, dict) else None
            if type(child_pid) is int and child_pid > 0:
                record_observed_job({'id': job_id, 'status': 'queued'})
                return SimpleNamespace(pid=child_pid, delegated=True)
    except Exception:
        return None
    return None


def launch_worker(store, command, job_id, *, allow_delegate=True, delegate_only=False, extra_env=None):
    if allow_delegate or delegate_only:
        delegated = _delegate_worker_to_daemon(store, command, job_id)
        if delegated is not None:
            return delegated
        if delegate_only:
            raise DaemonUnavailableError('Local Tide daemon is not reachable for zero-wait delegation.')
    args = [sys.executable, '-B', str(Path(__file__).resolve().parents[1]/'skill_cli.py'),
            '--data-dir', str(store.directory), '--settings-dir', str(store.settings_directory), command, '--job', job_id]
    options = {'start_new_session': True} if os.name != 'nt' else {
        'creationflags': subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP}
    cfg = SettingsStore(store.settings_directory).get()
    key_env = _valid_api_key_env(cfg)
    child_env = {
        **os.environ,
        **_allowlisted_env(extra_env, extra_keys=(key_env,) if key_env else ()),
        'PYTHONUTF8': '1',
        'TIDE_JOB_BUDGET_DIR': str(store.directory/'model-budget'/job_id),
        'TIDE_JOB_CALL_LIMIT': str(cfg['generation']['maxCallsPerJob']),
    }
    child = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, cwd=store.directory, close_fds=True,
                             env=child_env, **options)
    if os.name != 'nt':
        # Reap exited children in long-lived daemons so they never remain POSIX zombies.
        threading.Thread(target=child.wait, name=f'tide-reap-{child.pid}', daemon=True).start()
    record_spawned_job(job_id)
    return child

class JobRegistry:
    def __init__(self, store, field='jobs', kind=None):
        self.store = store
        self.field = field
        self.kind = kind if kind is not None else ('todos' if field == 'todoJobs' else 'refill')

    def touch_heartbeat(self, job_id):
        """Renew liveness lock-free directly in SQLite WAL."""
        jobs = self.store.get_jobs(self.kind) if hasattr(self.store, 'get_jobs') else self.store.state().get(self.field, {})
        pair = next(((key, j) for key, j in jobs.items() if j['id'] == job_id), None)
        if not pair or pair[1]['status'] not in ('queued', 'running'):
            return None
        key, job = pair
        usage = read_json(self.store.directory / 'model-budget' / job_id / 'calls.json', {})
        reqs = usage['attempts'] if type(usage.get('attempts')) is int else None
        req_limit = usage.get('limit') if reqs is not None else None
        if hasattr(self.store, 'touch_heartbeat'):
            self.store.touch_heartbeat(
                self.kind, job_id,
                heartbeat_at=time.time(),
                heartbeat_mono=time.monotonic(),
                model_requests=reqs,
                model_request_limit=req_limit,
            )
        return job.get('scope', key), job

    def recover(self, state, now):
        jobs = state.setdefault(self.field, {})
        recover(jobs, self.kind, now)
        return jobs

    def update(self, job_id, expected=None, **fields):
        # Heartbeat-only renewals update SQLite WAL lock-free without contending on state_lock.
        if not fields and expected is None:
            return self.touch_heartbeat(job_id)
        if hasattr(self.store, 'save_job') and hasattr(self.store, 'get_jobs'):
            from tide.core.ledger import state_lock
            with state_lock(self.store.directory):
                jobs = self.store.get_jobs(self.kind)
                pair = next(((key, j) for key, j in jobs.items() if j['id'] == job_id), None)
                if not pair or pair[1]['status'] not in ('queued', 'running'):
                    return None
                key, job = pair
                if expected and job['status'] != expected:
                    return None
                res = self.update_in_transaction({self.field: jobs}, job_id, expected, **fields)
                if res is not None:
                    self.store.save_job(self.kind, key, job)
                return res
        with self.store.transaction() as state:
            return self.update_in_transaction(state, job_id, expected, **fields)

    def update_in_transaction(self, state, job_id, expected=None, **fields):
        now = time.time()
        pair = next(((key, j) for key, j in state.get(self.field, {}).items() if j['id'] == job_id), None)
        if not pair or pair[1]['status'] not in ('queued', 'running'):
            return None
        key, job = pair
        if expected and job['status'] != expected:
            return None
        if self.kind == 'refill' and ('generated' in fields or fields.get('status') in ('completed', 'partial', 'failed')):
            from tide.core.job_state import published_count
            fields['generated'] = max(fields.get('generated', 0), published_count(job))
            if fields.get('status') == 'failed' and fields['generated']:
                fields['status'] = 'partial'
        job.update(fields, heartbeatAt=now, heartbeatMonotonic=time.monotonic())
        if fields.get('status') == 'completed':
            job.pop('error', None)
            job.pop('failure', None)
        usage = read_json(self.store.directory / 'model-budget' / job_id / 'calls.json', {})
        if type(usage.get('attempts')) is int:
            job.update(modelRequests=usage['attempts'], modelRequestLimit=usage.get('limit'))
        return job.get('scope', key), job


class WorkerHeartbeat:
    """A bounded worker renews its claim; losing the claim stops its model transport."""
    def __init__(self, renew, interval):
        self.renew, self.interval = renew, interval
        self.stopped = threading.Event()

    def __enter__(self):
        def run():
            transient_errors = 0
            while not self.stopped.wait(self.interval):
                if self.stopped.is_set():
                    return
                try:
                    renewed = self.renew()
                    transient_errors = 0
                except (LockBusyError, OSError, ValueError):
                    # A competing short save or transient filesystem race does not revoke this worker's claim.
                    transient_errors += 1
                    if transient_errors <= 6:
                        continue
                    renewed = False
                if self.stopped.is_set():
                    return
                if not renewed:
                    from tide.core.providers import stop_models
                    self.stopped.set()
                    stop_models()
                    return
        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()
        return self.stopped

    def __exit__(self, *_):
        self.stopped.set()
        if getattr(self, 'thread', None) is not None and threading.current_thread() is not self.thread:
            self.thread.join(timeout=1)
