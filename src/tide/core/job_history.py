"""Bounded job history and cooperative cancellation, shared by every entry point."""
import copy
import time
from tide.core.ledger import state_lock
from tide.core.settings import write_json
from tide.core.job_state import ACTIVE, published_count

HISTORY_LIMIT = 500


def summarize_calls(calls):
    if not isinstance(calls, list):
        return calls
    summaries = [{k: v for k, v in c.items() if k in (
        'stage', 'model', 'startedAt', 'seconds', 'status', 'queuedSeconds', 'executionSeconds', 'failure')}
        for c in calls if isinstance(c, dict)]
    for original, summary in zip((c for c in calls if isinstance(c, dict)), summaries):
        if isinstance(original.get('workers'), list):
            summary['workers'] = [{k: v for k, v in worker.items() if k in (
                'channel', 'status', 'seconds', 'model', 'modelSelection', 'failure')}
                for worker in original['workers'] if isinstance(worker, dict)]
    return summaries


def public(job, kind):
    fields = ('id', 'status', 'createdAt', 'startedAt', 'finishedAt', 'heartbeatAt',
              'generated', 'target', 'available', 'storedAvailable', 'heldForBalance', 'waves', 'rounds', 'error', 'stage',
              'accepted', 'rejected', 'pending', 'readErrors', 'sessions',
              'activity', 'activityUpdatedAt', 'recoveryAttempts', 'waveGenerated', 'rejections',
              'productionPhase', 'firstBatchTarget', 'waveDiagnostics',
              'refreshOnly', 'stopReason', 'retryAt', 'message', 'supply',
              'continuationId', 'continuationStatus', 'continuationCount', 'predecessorId',
              'modelRequests', 'modelRequestLimit', 'firstPublishedSeconds', 'batchPublishedSeconds',
              'failure', 'recoveredAt', 'lastAliveAt', 'timeline', 'model', 'workerBootedAt')
    result = {key: job[key] for key in fields if key in job}
    if kind == 'refill':
        result['generated'] = published_count(job)
    request = job.get('request', {})
    result.update(kind=kind, project=request.get('project', ''), history=request.get('history', 'project'),
                  language=request.get('language', ''), types=request.get('types', []))
    calls = job.get('calls')
    if isinstance(request.get('execution'), dict):
        result['execution'] = {k:v for k,v in request['execution'].items() if k in ('agent','provider')}
    if isinstance(calls, list):
        result['calls'] = summarize_calls(calls)
    result['modelCalls'] = len(calls) if isinstance(calls, list) else calls
    end = job.get('lastAliveAt') if job.get('recoveredAt') else job.get('finishedAt', time.time())
    result['durationSeconds'] = max(0, round((end or job['createdAt'])-job.get('startedAt', job['createdAt'])))
    if job.get('recoveredAt'):
        result['durationEstimated'] = True
    return result


def archive(state, job, kind):
    if not job: return
    history = state.setdefault('jobHistory', [])
    history[:] = [row for row in history if row['id'] != job['id']]
    history.append(public(job, kind))
    history.sort(key=lambda row: row['createdAt'])
    del history[:-HISTORY_LIMIT]


def listing(feed, todos, limit=100):
    if type(limit) is not int or not 1 <= limit <= HISTORY_LIMIT:
        raise ValueError('Job history limit must be between 1 and 500.')
    now = time.time()
    state = feed.state()
    has_active = any(
        isinstance(j, dict) and j.get('status') in ACTIVE
        for group in ('jobs', 'todoJobs')
        for j in state.get(group, {}).values()
    )
    if has_active:
        probe = {
            'jobs': copy.deepcopy(state.get('jobs', {})),
            'todoJobs': copy.deepcopy(state.get('todoJobs', {})),
            'jobHistory': list(state.get('jobHistory', [])),
        }
        feed._jobs(probe, now)
        todos._jobs(probe, now)
        status_snapshot = lambda s: (
            {k: j.get('status') for k, j in s.get('jobs', {}).items() if isinstance(j, dict)},
            {k: j.get('status') for k, j in s.get('todoJobs', {}).items() if isinstance(j, dict)},
        )
        if status_snapshot(probe) != status_snapshot(state):
            with state_lock(feed.directory):
                state = feed.state()
                before = status_snapshot(state)
                feed._jobs(state, now)
                todos._jobs(state, now)
                if before != status_snapshot(state):
                    feed.save(state)
        else:
            state['jobs'] = probe['jobs']
            state['todoJobs'] = probe['todoJobs']
            state['jobHistory'] = probe['jobHistory']
    rows = {row['id']: row for row in state.get('jobHistory', [])}
    for key, kind in (('jobs', 'refill'), ('todoJobs', 'todos')):
        for job in state.get(key, {}).values(): rows[job['id']] = public(job, kind)
    ordered = sorted(rows.values(), key=lambda row: row['createdAt'], reverse=True)
    return {'active': [row for row in ordered if row['status'] in ACTIVE],
            'history': [row for row in ordered if row['status'] not in ACTIVE][:limit],
            'retention': HISTORY_LIMIT}


def cancel(feed, job_id):
    if not isinstance(job_id, str) or not job_id: raise ValueError('A job ID is required.')
    with state_lock(feed.directory):
        state = feed.state()
        for key, kind in (('jobs', 'refill'), ('todoJobs', 'todos')):
            for job in state.get(key, {}).values():
                if job['id'] != job_id: continue
                if job['status'] in ACTIVE:
                    job.update(status='cancelled', finishedAt=time.time(), retryAt=time.time()+60,
                               stage='cancelled', stopReason='cancelled')
                    feed.save(state)
                return public(job, kind)
        for row in state.get('jobHistory', []):
            if row['id'] == job_id: return row
    raise ValueError('Job not found.')
