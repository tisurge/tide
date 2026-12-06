"""Bounded public-search workers using the configured explicit model transport."""
import time
import threading
from tide.core.capacity import BudgetExhaustedError
from tide.core.clients import CLI_BACKENDS
from tide.core.providers import ModelClient, STOP, MODEL_SLOTS, note_rate_limit

SEARCH_SECONDS = 120

# A refill process owns this short-lived circuit breaker. It changes scheduling,
# never verdicts. A new process starts fresh and expired lanes are probed again.
_LANE_HEALTH = {}
_HEALTH_LOCK = threading.Lock()


def lane_key(transport, task):
    return (transport.settings['provider'], transport.settings.get('searchModel') or transport.settings.get('model'), task['channel'])


def lane_due(transport, task, now):
    # Explicit site requests must never be silently widened or skipped.
    if task['channel'] == 'web' or any('site:' in q for q in task.get('queries', [])): return True
    with _HEALTH_LOCK:
        return _LANE_HEALTH.get(lane_key(transport, task), {}).get('retryAt', 0) <= now


def observe_lane(transport, task, report, now):
    if task['channel'] == 'web': return
    with _HEALTH_LOCK:
        key = lane_key(transport, task)
        row = _LANE_HEALTH.get(key, {})
        # Pending evidence is useful supply. Never penalize a lane merely for
        # strict editorial rejections or a difficult topic with valid results.
        empty = report['status'] != 'completed' or not report.get('laneMatchedCount')
        failures = row.get('empty', 0)+1 if empty else 0
        backoff = min(3600, 600 * (3 ** (failures - 2))) if failures >= 2 else 0
        _LANE_HEALTH[key] = {'empty':failures, 'retryAt':now+backoff if backoff else 0}


def search_public(transport, queries):
    """Return tool search results, never the model's rewritten answer."""
    if STOP.is_set():
        raise RuntimeError('The service has stopped; no further searches will start.')
    if transport.settings['provider'] not in CLI_BACKENDS:
        raise RuntimeError('Public web search requires local Codex or TraeX mode. RSS remains available.')
    from tide.sources.search_policy import tasks, prompt, filter_results, worker_slot, VERSION
    from tide.sources.material_quality import SCHEMA, search_decisions
    from concurrent.futures import ThreadPoolExecutor
    plan = tasks(queries)
    schema = SCHEMA
    started=time.monotonic()
    started_at=time.time()
    def run(task):
        explicit_search = bool(transport.settings.get('searchModel'))
        client=ModelClient({**transport.settings,
                            'model':transport.settings.get('searchModel') or transport.settings.get('model'),
                            '_explicitModel':explicit_search or bool(transport.settings.get('_explicitModel')),
                            'reasoningEffort':'low'})
        begin=time.monotonic()
        begin_at=time.time()
        if not lane_due(transport, task, begin_at):
            return {'channel':task['channel'], 'status':'backoff', 'startedAt':begin_at,
                    'seconds':0, 'results':[], 'queries':[], 'requestedQueries':task.get('queries',[]), 'searchCount':0}

        if transport.settings['provider'] == 'traex':
            lane_seconds = (min(SEARCH_SECONDS, 45)
                            if task['channel'] in ('x', 'reddit')
                            and not any('site:' in q for q in task.get('queries', []))
                            else min(SEARCH_SECONDS, 90))
        else:
            lane_seconds = SEARCH_SECONDS
        try:
            # Acquire process-local model concurrency before taking a cross-process search slot.
            with MODEL_SLOTS.slot(STOP), worker_slot(STOP):
                queued=round(time.monotonic()-begin,3)
                result,model,usage=client._generate_cli(prompt(task),schema,search=True,seconds=lane_seconds)
            if (CLI_BACKENDS[transport.settings['provider']]['require_each_search'] and task['mode'] == 'targeted'
                    and result.get('searchCount', 0) < len(task['queries'])):
                raise RuntimeError('The selected agent did not complete every requested search. Retry this group later.')
            lane_results,rejected=filter_results(result.get('results',[]), task['channel'])
            selected,decisions=search_decisions(result.get('results',[]), result.get('quality'))
            kept,_=filter_results(selected, task['channel'])
            reviews = ((result.get('quality') or {}).get('reviews') or []) if isinstance(result.get('quality'), dict) else []
            report = {'channel':task['channel'],'status':'completed','startedAt':begin_at,'queuedSeconds':queued,'seconds':round(time.monotonic()-begin,2),
                    'model':model,'usage':usage,'returnedCount':len(result.get('results',[])),'laneMatchedCount':len(lane_results),'qualityDecisions':decisions,'unverifiedDecisions':max(0, len(reviews)-len(decisions)),'qualifiedCount':sum(r['verdict']=='accept' for r in decisions),'queryLimit':task['limit'],'results':kept,'queries':result.get('queries',[]),
                    'searchCount':result.get('searchCount',0),'offLaneResultsSkipped':rejected,'requestedQueries':task.get('queries',[])}
            if result.get('modelSelection'):
                report['modelSelection'] = result['modelSelection']
            observe_lane(transport, task, report, time.time())
            return report
        except BudgetExhaustedError:
            raise
        except (RuntimeError, OSError, ValueError) as error:
            note_rate_limit(error)
            from tide.core.job_state import failure_details
            report = {'channel':task['channel'],'status':'failed','startedAt':begin_at,'seconds':round(time.monotonic()-begin,2),
                    'results':[],'queries':[],'requestedQueries':task.get('queries',[]),'searchCount':0,'error':str(error)}
            report['failure'] = failure_details(error, 'search')['failure']
            if not STOP.is_set():
                observe_lane(transport, task, report, time.time())
            return report
    # Dispatch the full-web lane first so high-yield public pages never wait
    # behind X/Reddit workers when shared search slots are contended; restore
    # the canonical plan order for reporting and diagnostics.
    indexed_plan = sorted(enumerate(plan), key=lambda pair: (pair[1].get('channel') != 'web', pair[0]))
    with ThreadPoolExecutor(max_workers=transport.settings.get('searchConcurrency',6)) as pool:
        executed = list(pool.map(lambda pair: (pair[0], run(pair[1])), indexed_plan))
    reports = [report for _, report in sorted(executed, key=lambda pair: pair[0])]
    from tide.sources.source_identity import article_key
    results = {}
    for report in reports:
        for r in report['results']:
            if not r.get('url'):
                continue
            key = article_key(r['url'])
            prev = results.get(key)
            if prev is None:
                results[key] = r
            else:
                prev_acc = (prev.get('materialQuality') or {}).get('verdict') == 'accept'
                cur_acc = (r.get('materialQuality') or {}).get('verdict') == 'accept'
                if (cur_acc and not prev_acc) or (cur_acc == prev_acc and len(r.get('snippet', '')) > len(prev.get('snippet', ''))):
                    results[key] = r
    def _query_completed(q):
        workers_for_q = [w for w in reports if q in w.get('requestedQueries', [])]
        if not any(w['status'] == 'completed' for w in workers_for_q):
            return False
        if 'site:' in q:
            return not any(w['status'] not in ('completed', 'backoff') for w in workers_for_q)
        web_workers = [w for w in workers_for_q if w.get('channel') == 'web']
        if web_workers and any(w['status'] == 'completed' and (w.get('laneMatchedCount') or 0) > 0 for w in web_workers):
            return not any(w['status'] not in ('completed', 'backoff') for w in web_workers)
        return not any(w['status'] not in ('completed', 'backoff') for w in workers_for_q)

    completed_queries = list(dict.fromkeys(
        q for r in reports if r['status'] == 'completed'
        for q in r.get('requestedQueries', [])
        if _query_completed(q)
    ))
    report={'results':list(results.values()),'queries':[q for r in reports for q in r['queries']],
            'searchCount':sum(r['searchCount'] for r in reports),'policyVersion':VERSION,
            'workers':[{k:v for k,v in r.items() if k!='results'} for r in reports],
            'completedQueries':completed_queries}
    usage = {}
    for worker in reports:
        for key, value in worker.get('usage', {}).items():
            if isinstance(value, (int, float)):
                usage[key] = usage.get(key, 0) + value
    report['usage'] = usage
    transport.calls.append({'stage':'social-search','model':transport.settings.get('searchModel') or transport.settings.get('model'),
                       'startedAt':started_at,'seconds':round(time.monotonic()-started,1),'workers':report['workers'],'usage':usage})
    return report
