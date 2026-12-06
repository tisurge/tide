"""Worker liveness and terminal recovery rules shared by refill and todo jobs."""
import time
import sqlite3
from tide.core.processes import alive

ACTIVE = ('queued', 'running')
START_SECONDS = 30
RETRY_SECONDS = 60


def failure_details(error, stage):
    """Keep a useful failure location without prompts, credentials or local paths."""
    trace = error.__traceback__
    location = {}
    while trace:
        module = trace.tb_frame.f_globals.get('__name__', '')
        if module.startswith('tide.'):
            location = {'module': module, 'function': trace.tb_frame.f_code.co_name,
                        'line': trace.tb_lineno}
        trace = trace.tb_next
    diagnostic = {}
    if isinstance(getattr(error, 'diagnostic', None), dict):
        diagnostic.update(error.diagnostic)
    if isinstance(error, sqlite3.Error):
        # SQLite's numeric result is useful without disclosing SQL, row values
        # or paths from its exception text. Older Python releases lack it.
        code = getattr(error, 'sqlite_errorcode', None)
        if isinstance(code, int): diagnostic['sqliteCode'] = code
    if isinstance(error, sqlite3.OperationalError) and (
            (getattr(error, 'sqlite_errorcode', 0) & 255) in (5, 6)
            or str(error).lower() in ('database is locked', 'database table is locked')):
        message = 'The local cache is busy with another Tide task. Existing results are preserved; preparation can retry.'
        diagnostic['reason'] = 'cache_busy'
    elif isinstance(error, PermissionError):
        message = 'Tide could not access a required local file. Check its file permissions and retry.'
    elif isinstance(error, TimeoutError):
        message = 'Preparation timed out. Existing cards are preserved; a later attempt can retry.'
    elif isinstance(error, (ValueError, RuntimeError)):
        message = str(error)[:300]
    else:
        message = 'Preparation encountered an internal error. The failure location is saved in task diagnostics; existing cards are preserved.'
    return {'error': message, 'failure': {'stage': stage, 'exceptionType': type(error).__name__, **location, **diagnostic}}


def published_count(job):
    """Publication is visible before a whole wave completes; retain legacy evidence."""
    return max(job.get('generated', 0), job.get('published', 0), job.get('waveGenerated', 0),
               0 if 'published' in job else
               len({row.get('cardId', row.get('id')) for row in job.get('activity', [])
                    if row.get('lane') == 'publish' and row.get('status') == 'completed'}))


def expiry_reason(job, now=None):
    if job.get('status') not in ACTIVE:
        return None
    now = time.time() if now is None else now
    created = job.get('createdAt', 0)
    boot_origin = (max(created, job.get('workerBootedAt', 0))
                   if job.get('workerBootedAt') and job.get('pid') and alive(job['pid'])
                   else created)
    if not job.get('startedAt') and now-boot_origin >= START_SECONDS:
        return 'worker_not_started'
    if job.get('pid') and not alive(job['pid']):
        return 'worker_exited'
    heartbeat_age = now-job.get('heartbeatAt', now)
    monotonic = job.get('heartbeatMonotonic')
    # Monotonic time excludes system sleep on supported local runtimes. Wall
    # timestamps remain for display and legacy records. A reboot is also caught
    # by the process check above (or an invalid monotonic stamp below).
    if monotonic is not None and 0 <= monotonic <= time.monotonic():
        heartbeat_age = time.monotonic()-monotonic
    if job.get('heartbeatAt') and heartbeat_age > 90:
        return 'heartbeat_expired'
    return None


def expired(job, now=None):
    return expiry_reason(job, now) is not None


def recover(jobs, kind, now=None):
    """Persist this result in the caller's ledger transaction; never relaunch here."""
    now = time.time() if now is None else now
    changed = False
    for job in jobs.values():
        reason = expiry_reason(job, now)
        if not reason:
            continue
        produced = published_count(job) if kind == 'refill' else job.get('accepted', 0)
        job.update(status='partial' if produced else 'failed', finishedAt=now,
                   recoveredAt=now, lastAliveAt=job.get('heartbeatAt', job['createdAt']),
                   failure={'stage':'worker', 'reason':reason},
                   stopReason='worker_interrupted',
                   retryAt=now+RETRY_SECONDS,
                   error=('The background worker exited or timed out. Saved results are preserved; refill can retry after the cooldown.' if kind == 'refill'
                          else 'The todo worker exited or timed out. Existing items are preserved; refresh can retry after the cooldown.'))
        changed = True
    return changed
