"""Detect a known command-scoped host runtime; never change its permissions."""
import sys
from pathlib import PurePosixPath


def loaded_images():
    if sys.platform != 'darwin':
        return []
    import ctypes
    try:
        dyld = ctypes.CDLL(None)
        dyld._dyld_image_count.restype = ctypes.c_uint32
        dyld._dyld_get_image_name.argtypes = [ctypes.c_uint32]
        dyld._dyld_get_image_name.restype = ctypes.c_char_p
        return [(dyld._dyld_get_image_name(i) or b'').decode('utf-8', errors='replace')
                for i in range(dyld._dyld_image_count())]
    except (AttributeError, OSError):
        return []


def command_scoped_sandbox():
    # TRAE_SANDBOX_NEW_PERMISSION is also present in host commands; it is NOT
    # evidence of isolation. Inspect the loaded executor, not that environment flag.
    return any((PurePosixPath(p).name == 'libsandbox.dylib' and '/sandbox/' in p)
               or ('/.sandbox_exec/' in p and any(part.startswith('.sboxcache_') for part in PurePosixPath(p).parts))
               for p in loaded_images())


def generation_command(values):
    command = values[0] if values else ''
    return ('--no-refill' not in values and command in ('show', 'refill', 'warmup', '_worker', '_todo-worker')
            or command == 'todos' and '--refresh' in values)


HOST_REQUIRED = {
    'error': 'Tide background preparation requires a persistent host command. This command sandbox cannot provide the required CLI runtime access.',
    'code': 'host_execution_required',
    'retry': 'Run the same command through the host execution tool using its normal permission or approval mechanism. Do not change sandbox rules or disable protections.',
}


def owned_delivery_jobs(delivery):
    """Return active job IDs in delivery that were not started by another process."""
    from tide.core.job_registry import is_foreign_job
    from tide.core.job_state import ACTIVE
    if not isinstance(delivery, dict):
        return set()
    return {job['id'] for name in ('refill', 'todoRefresh')
            if (job := delivery.get(name, {})).get('id')
            and job.get('status') in ACTIVE
            and not is_foreign_job(job['id'])}


def hold_delivery_jobs(store, delivery):
    """Keep a command-scoped host alive after delivery, without starting work.

    Follow only this delivery's owned jobs and their bounded continuations. A terminal
    worker can still be saving its successor, so wait for its process to exit.
    Worker liveness and cache cancellation remain authoritative; elapsed job
    time never stops healthy work.
    """
    import time
    import os
    from pathlib import Path
    from tide.core.job_state import ACTIVE, expiry_reason
    from tide.core.processes import alive
    from tide.core.settings import LockBusyError
    from tide.core.feed_policy import MAX_CONTINUATIONS

    def running(pid):
        if not pid:
            return False
        if os.name == 'posix':
            # show owns its initial workers. Reap their completed processes so
            # a zombie PID cannot keep the desktop command alive after exit.
            try:
                if os.waitpid(pid, os.WNOHANG)[0]:
                    return False
            except ChildProcessError:
                pass  # An existing job or successor belongs to another parent.
        return alive(pid)

    tracked = owned_delivery_jobs(delivery)
    polls = 0
    while tracked:
        try:
            state = store.state()
        except LockBusyError:
            time.sleep(.2)
            continue
        jobs = [*state.get('jobs', {}).values(), *state.get('todoJobs', {}).values()]
        history = state.get('jobHistory', [])
        # Several short continuations may have completed between two reads.
        for _ in range(MAX_CONTINUATIONS + 1):
            tracked.update(j['id'] for j in [*history, *jobs]
                           if j.get('predecessorId') in tracked)
            tracked.update(j['continuationId'] for j in history
                           if j.get('id') in tracked and j.get('continuationId'))
        now = time.time()

        def _terminal_grace(job):
            if job.get('continuationId'):
                return False
            finished_at = job.get('finishedAt')
            if type(finished_at) in (int, float) and (now - finished_at) > 15:
                return False
            return running(job.get('pid'))

        pending = [j for j in jobs if j.get('id') in tracked and (
            j.get('status') in ACTIVE and not expiry_reason(j, now)
               and (not j.get('pid') or running(j['pid']))
            or (j.get('status') in ('completed', 'partial') or j.get('status') == 'failed' and (j.get('pendingRequest') or j.get('stopReason') == 'stock_changed'))
               and _terminal_grace(j))]
        if not pending:
            return
        polls += 1
        time.sleep(.25 if polls <= 4 else 2)
