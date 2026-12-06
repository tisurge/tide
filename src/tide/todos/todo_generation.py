"""Shared-understanding consumption and task reconciliation in a detached worker."""
import hashlib
import json
import time
from datetime import datetime
from pathlib import Path

from tide.core.ledger import state_lock
from tide.sessions.session_store import SessionStore, ROOTS
from tide.sessions.session_context import identify, chunks
from tide.core.settings import SettingsStore, write_json
from tide.core.providers import ModelClient, understanding_limits
from tide.core.clients import execution_settings
from tide.todos.todo_rules import todo_scope, presentation, defer_until, TERMINAL, STATUSES

MAX_CALLS = 4
QUIET_SECONDS = 90


def fingerprint(message):
    fields = [message.get(k,'') for k in ('role','text','timestamp')]
    if 'offset' in message:
        fields += [message.get('position'), message['offset']]
    return hashlib.sha256(json.dumps(fields, ensure_ascii=False).encode()).hexdigest()[:24]


def transcript_messages(source):
    # Use the same lossless fragmentation as understanding; even a single long
    # pasted user message cannot exceed a model call or hide its final request.
    full = source if source.get('contextVersion') else identify(source)
    return [m for chunk in chunks(full) for m in chunk['messages']]


def timestamp(value, default=0):
    try:
        dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if dt.tzinfo is None:
            from datetime import timezone
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except (ValueError, TypeError, AttributeError):
        return default


from tide.sessions.session_scope import allowed, permitted_sources, canonical_project


def apply_events(state, job, source, messages, events, now, diagnostics=None):
    """Resolve quotes locally and reject fabricated IDs/evidence before any mutation."""
    lookup = {m['id']:m for m in messages}
    items = state.setdefault('todos', {})
    accepted = rejected = 0
    for event in events:
        try:
            if event['status'] not in STATUSES or event['certainty'] not in ('confirmed','possible','reported'): raise ValueError
            if any(not isinstance(event[k], str) or len(event[k]) > 400 for k in ('subject','title','summary','nextStep','condition','notBefore','targetId')): raise ValueError
            if not event['subject'].strip() or not event['title'].strip(): raise ValueError
            if event['status'] not in TERMINAL and not event['nextStep'].strip(): raise ValueError
            evidence = []
            for ref in event['evidence']:
                if ref['messageId'] not in lookup: raise ValueError('unknown_message_id')
                m = lookup[ref['messageId']]; quote = ref['quote']
                if not isinstance(quote, str) or not 1 <= len(quote) <= 300 or quote not in m['text']: raise ValueError('quote_not_verbatim')
                if len(quote)<10 and quote != m['text'].strip(): raise ValueError('short_quote_not_whole_message')
                evidence.append({'sessionId':source['id'], 'messageId':m['id'], 'role':m['role'],
                                 **({'provenance':m['provenance']} if 'provenance' in m else {}),
                                 'quote':quote, 'timestamp':m.get('timestamp','')})
            if not evidence: raise ValueError
            raw_cwd = str(source.get('cwd') or '').strip()
            if not raw_cwd: raise ValueError('missing_cwd')
            project = canonical_project(raw_cwd, remote=bool(source.get('remote')))
            target = event['targetId']
            if target:
                if target not in items: raise ValueError('unknown_target_id')
                item = items[target]
                if item['scope'] != job['scope'] or canonical_project(item['project'], remote=bool(source.get('remote'))) != project:
                    raise ValueError
            else:
                key = json.dumps([job['scope'], project, ''.join(event['subject'].lower().split())], ensure_ascii=False)
                target = 'todo-'+hashlib.sha256(key.encode()).hexdigest()[:24]
                item = items.get(target)
            user_intent = any(e['role'] == 'user' for e in evidence)
            summary_intent = any(e['role'] == 'summary' and e.get('provenance') for e in evidence)
            if user_intent and all(len(e['quote'])<10 for e in evidence if e['role']=='user'):
                if not any(e['role']=='assistant' and len(e['quote'])>=10 for e in evidence): raise ValueError('short_confirmation_missing_proposal')
            if not item and not (user_intent or summary_intent) and event['status'] not in TERMINAL: raise ValueError('missing_user_intent')
            at = max(timestamp(e['timestamp'], 0 if e['role'] == 'summary' else timestamp(source.get('updated'), now)) for e in evidence)
            if item and (at < item.get('eventAt',0) or at <= item.get('userOverrideAt',0)):
                # Keep preference visibility key synced even when userOverrideAt protects status/timing.
                if 'preferenceConfigKey' in job:
                    if item.get('preferenceConfigKey') != job['preferenceConfigKey']:
                        item.pop('views', None)
                    item['preferenceConfigKey'] = job['preferenceConfigKey']
                continue
            if item and item['status'] in TERMINAL and event['status'] not in TERMINAL:
                if not user_intent or event['kind'] != 'intent' or at <= item.get('eventAt',0): continue
            due = defer_until(event['notBefore']) if event['notBefore'] else 0
            status = event['status']
            if status == 'snoozed' and not due: status = 'waiting'
            if item and item.get('userOverrideAt') and item['status'] == 'snoozed' and item.get('notBefore',0)>now and status not in TERMINAL:
                status, due = 'snoozed', item['notBefore']
            certainty = event['certainty']
            if summary_intent and not user_intent and status in TERMINAL:
                certainty = 'reported'
            if user_intent and not source.get('limited') and status in ('open', 'in_progress') and event['kind'] == 'intent':
                certainty = 'confirmed'
            if source.get('limited') and status not in TERMINAL: certainty = 'possible'
            if status not in TERMINAL and not (user_intent or summary_intent or (item and item.get('userIntent'))): certainty = 'possible'
            record = {'kind':event['kind'], 'status':status, 'at':at, 'evidence':evidence}
            event_key = hashlib.sha256(json.dumps(record, sort_keys=True).encode()).hexdigest()
            if item and event_key in item.get('eventKeys',[]):
                if item.get('certainty') != certainty:
                    item['certainty'] = certainty
                    item['version'] += 1
                # Reanalysis after a preference change must update visibility even
                # when the underlying task event is unchanged. Do not resurface it.
                if 'preferenceConfigKey' in job:
                    if item.get('preferenceConfigKey') != job['preferenceConfigKey']: item.pop('views', None)
                    item['preferenceConfigKey'] = job['preferenceConfigKey']
                    item['recommendationSuppressed'] = event.get('recommendable') is False
                continue
            if not item:
                item = {'id':target,'scope':job['scope'],'request':job['request'],'project':project,
                        'subject':event['subject'],'createdAt':datetime.fromtimestamp(now).astimezone().isoformat(),
                        'version':1,'sources':[],'events':[],'eventKeys':[],'checkedAt':0}
                items[target] = item
            elif (item['status'] != status or item.get('certainty') != certainty
                  or item.get('notBefore',0) != due or item.get('condition','') != event['condition']
                  or (event['kind'] == 'progress' and item['nextStep'] != event['nextStep'])):
                item['version'] += 1
            item.update(title=event['title'], summary=event['summary'], nextStep=event['nextStep'],
                        status=status, certainty=certainty, condition=event['condition'], notBefore=due,
                        eventAt=at, updatedAt=now, userIntent=user_intent or item.get('userIntent',False),
                        summaryIntent=summary_intent or item.get('summaryIntent', False))
            if (user_intent or summary_intent) and not item.get('intentEvidence'):
                item['intentEvidence']=[e for e in evidence if e['role'] in ('user', 'summary')]
            origin = {k:source.get(k,'') for k in ('id','sessionId','title','source','cwd')}
            if source.get('remote'):
                origin['remote'] = True
            if source.get('hostName'):
                origin['hostName'] = str(source.get('hostName'))[:100]
            item['sources'] = list({s['id']:s for s in [*item['sources'],origin]}.values())
            item['events'] = [*item['events'],record][-40:]
            item['eventKeys'] = [*item['eventKeys'],event_key][-120:]
            item['recommendationSuppressed'] = event.get('recommendable') is False
            if 'preferenceConfigKey' in job:
                if item.get('preferenceConfigKey') != job['preferenceConfigKey']: item.pop('views', None)
                item['preferenceConfigKey'] = job['preferenceConfigKey']
            item['presentation'] = presentation(item)
            accepted += 1
        except (KeyError, ValueError, TypeError) as error:
            rejected += 1
            if diagnostics is not None:
                code = str(error) if isinstance(error, ValueError) and str(error) else 'invalid_event_fields'
                diagnostics.append(code)
    return accepted, rejected


def update(store, job, model=None, collector=None):
    """Consume shared understanding; extract interests and tasks in the same call."""
    from tide.sessions.session_context import SessionContext
    from tide.sessions.user_understanding import build
    from tide.recommendation.quality.preference_policy import digest, refresh
    cfg = execution_settings(SettingsStore(store.settings_directory).get(), job['request'], store.settings_directory)
    if todo_scope(job['request'], cfg) != job['scope']: raise ValueError('The scope changed')
    if model is None:
        ModelClient(cfg).require_cli()
    roots = {s:r for s,r in ROOTS.items() if s in permitted_sources(job['request'],cfg)
             and job['request'].get('history','project')!='off'}
    memory = SessionContext(store.settings_directory/'session-context')
    collector = collector or (SessionStore(roots, directory=memory.directory,
        accept=lambda s: allowed(s, job['request'], cfg)) if roots else None)
    scan = collector.scan(120) if collector else {'providers':[]}
    read_errors = sum(p.get('errors',0) for p in scan['providers'])
    sources = [identify(s) if not s.get('contextVersion') else s
               for s in (collector.details.values() if collector else [])
               if s.get('cwd') and allowed(s,job['request'],cfg)]
    sources.sort(key=lambda s:s.get('updated',''), reverse=True)
    if sources:
        from tide.recommendation.reading.behavior_feedback import observe
        with state_lock(store.directory):
            observed = store.state()
            if observe(observed, sources):
                store.save(observed)
    active = {s['id'] for s in sources if time.time()-timestamp(s.get('updated')) < QUIET_SECONDS}
    model = model or ModelClient(cfg)
    with memory.db() as db:
        cold = not db.execute('SELECT 1 FROM analyses LIMIT 1').fetchone()
    quiet_sources = [s for s in sources if s['id'] not in active]
    existing_open_sids = {
        ref.get('id')
        for item in store.state().get('todos', {}).values()
        if item.get('scope') == job['scope'] and item.get('status') in ('open', 'in_progress', 'snoozed')
        for ref in item.get('sources', []) if isinstance(ref, dict) and ref.get('id')
    }
    now_pre = time.time()
    priority_sources, recent_incomplete = [], []
    if MAX_CALLS >= 2:
        for s in quiet_sources:
            age_seconds = now_pre - timestamp(s.get('updated'), 0)
            if age_seconds > 21 * 86400:
                continue
            cached_pre = memory.cached(s, cfg)
            cov_pre = cached_pre['coverage']
            if cov_pre['complete']:
                continue
            has_open_obs = (
                s['id'] in existing_open_sids
                or any(isinstance(o.get('action'), dict) and o['action'].get('status') in ('open', 'in_progress', 'snoozed')
                       for o in cached_pre['observations'])
            )
            if has_open_obs:
                priority_sources.append(s)
            elif (age_seconds <= 14 * 86400 and not cov_pre.get('sourceLimited')
                  and int(cov_pre.get('analyzed', 0) or 0) < int(cov_pre.get('chunks', 0) or 0)):
                recent_incomplete.append(s)
    priority_sources.extend(recent_incomplete[:6])
    limits = understanding_limits(cfg, cold)
    if priority_sources:
        ns_prio = memory.namespace(cfg)
        assistant_keys = [
            ns_prio + c['chunkId']
            for s in priority_sources
            for c in chunks(s)
            if not any(m['role'] in ('user', 'summary') for m in c['messages'])
        ]
        if assistant_keys:
            with memory.db() as db:
                db.executemany(
                    'DELETE FROM analysis_attempts WHERE key=? AND attempts<=4',
                    [(k,) for k in assistant_keys],
                )
        prio_budget = min(MAX_CALLS - 1, max(1, MAX_CALLS // 2))
        prio_report = memory.analyze(priority_sources, cfg, model, max_calls=prio_budget, **limits)
        rest_budget = max(0, MAX_CALLS - prio_report['calls'])
        if rest_budget > 0:
            rest_report = memory.analyze(quiet_sources, cfg, model, max_calls=rest_budget, **limits)
            report = {
                'calls': prio_report['calls'] + rest_report['calls'],
                'errors': [*prio_report['errors'], *rest_report['errors']][:6],
            }
        else:
            report = prio_report
    else:
        report = memory.analyze(quiet_sources, cfg, model, max_calls=MAX_CALLS, **limits)
    # Also publish the same reusable product under the recommendation scope.
    from tide.core.feed_request import cache_scope
    req = job['request']
    scope = cache_scope(req['project'],cfg,req.get('history','project'),req.get('external','cached'),req.get('mode','auto'),req.get('sources'))
    build(memory,sources,cfg,scope)
    job = {**job, 'preferenceConfigKey':digest(cfg['recommendationPreferences'])}
    accepted = rejected = 0
    checked, complete_sources, pending = set(), set(), 0
    rejected_subjects = {}
    dirty = set(getattr(collector, 'changing_ids', ()))
    for source in sources:
        entry = getattr(collector, 'files', {}).get(source['id'])
        if not entry: continue
        try:
            stat = entry[0].stat()
            if (stat.st_mtime_ns, stat.st_size) != entry[1]: dirty.add(source['id'])
        except OSError: dirty.add(source['id'])
    with state_lock(store.directory):
        if store.scope(job['request']) != job['scope']: raise ValueError('The scope changed')
        state = store.state()
        current = state.get('todoJobs',{}).get(job['scope'])
        if not current or current['id'] != job['id'] or current['status'] != 'running':
            raise ValueError('The job is no longer active')
        unanalyzed_pending = 0
        source_limited_count = 0
        source_latest_map = {}
        from tide.sessions.snapshots import lexical_tokens
        for source in reversed(sources):
            raw_cwd = str(source.get('cwd') or '').strip()
            if not raw_cwd:
                continue
            project_resolved = canonical_project(raw_cwd, remote=bool(source.get('remote')))
            if source['id'] in dirty or source['id'] in active:
                pending += 1
                if source['id'] in dirty:
                    unanalyzed_pending += 1
                continue
            cached = memory.cached(source,cfg)
            cov = cached['coverage']
            if cov.get('sourceLimited'):
                source_limited_count += 1
            session_complete = cov['complete'] and source['id'] not in active
            if not session_complete:
                pending += 1
                if source['id'] not in active and int(cov.get('analyzed', 0) or 0) < int(cov.get('chunks', 0) or 0):
                    unanalyzed_pending += 1
            session_rejected = 0
            from tide.sessions.session_memory import analysis_messages
            messages = [{**m, 'id':m['messageId']} for m in analysis_messages(source)]
            source_latest = max(
                [timestamp(source.get('updated'), 0), *(timestamp(m.get('timestamp'), 0) for m in messages)],
                default=0,
            )
            if source_latest > 0:
                source_latest_map[source['id']] = max(source_latest_map.get(source['id'], 0), source_latest)
            observations = cached['observations']
            for o in observations:
                action = o.get('action')
                if not isinstance(action,dict): continue
                status = action.get('status')
                subj_norm = ''.join(str(action.get('subject', '')).lower().split())
                title_norm = ''.join(str(action.get('title', '')).lower().split())
                existing = next((i for i in state.get('todos',{}).values()
                    if i['scope']==job['scope'] and canonical_project(i['project'], remote=bool(source.get('remote')))==project_resolved
                    and ''.join(i['subject'].lower().split())==subj_norm), None)
                if not existing and title_norm:
                    existing = next((i for i in state.get('todos',{}).values()
                        if i['scope']==job['scope'] and canonical_project(i['project'], remote=bool(source.get('remote')))==project_resolved
                        and ''.join(i.get('title','').lower().split())==title_norm
                        and (i['status'] not in TERMINAL or any(s.get('id') == source['id'] for s in i.get('sources', [])))), None)
                if not existing and status in TERMINAL:
                    # Reconcile paraphrased terminal closures against open todos from the same session
                    # ONLY when core task identity matches cleanly without conflicting target tokens
                    # (e.g. never close "desktop login timeout" when "mobile login timeout" is resolved).
                    import re as _re
                    _en_status_words = frozenset({
                        'fix', 'fixed', 'fixing', 'resolve', 'resolved', 'resolving',
                        'done', 'complete', 'completed', 'finish', 'finished',
                        'close', 'closed', 'cancel', 'cancelled', 'canceled',
                        'merge', 'merged', 'ship', 'shipped', 'patch', 'patched',
                        'update', 'updated', 'address', 'addressed', 'handle', 'handled',
                        'bug', 'issue', 'task', 'todo', 'item', 'work', 'error', 'problem',
                        'superseded', 'obsolete', 'already', 'confirmed', 'confirm',
                    })
                    _zh_status_re = _re.compile(
                        r'(?:已修复|已解决|已完成|已关闭|已合并|已取消|已处理|已确认|修复|解决|完成|关闭|合并|取消|处理|问题|任务|待办|故障|缺陷)'
                    )
                    def _todo_identity_tokens(subj, title_text):
                        for raw_text in (subj, title_text):
                            cleaned = _zh_status_re.sub(' ', str(raw_text or ''))
                            toks = {t for t in lexical_tokens(cleaned) if t not in _en_status_words}
                            if len(toks) >= 2:
                                return toks
                        cleaned = _zh_status_re.sub(' ', f"{subj or ''} {title_text or ''}")
                        return {t for t in lexical_tokens(cleaned) if t not in _en_status_words}

                    msg_lookup = {m['id']: m for m in messages}
                    obs_at = max(
                        (timestamp(msg_lookup.get(e.get('messageId'), {}).get('timestamp'), source_latest)
                         for e in (o.get('evidence') or ()) if isinstance(e, dict)),
                        default=source_latest,
                    )
                    term_toks = _todo_identity_tokens(action.get('subject', ''), action.get('title', ''))
                    matches = []
                    if len(term_toks) >= 2:
                        for cand in state.get('todos', {}).values():
                            if (cand['scope'] != job['scope']
                                    or cand['status'] in TERMINAL
                                    or canonical_project(cand['project'], remote=bool(source.get('remote'))) != project_resolved
                                    or not any(s.get('id') == source['id'] for s in cand.get('sources', []))):
                                continue
                            if obs_at and cand.get('eventAt', 0) and obs_at < cand['eventAt']:
                                continue
                            cand_toks = _todo_identity_tokens(cand.get('subject', ''), cand.get('title', ''))
                            if len(cand_toks) < 2:
                                continue
                            # Never merge if both sides carry unmatched distinguishing tokens
                            # (e.g. desktop vs mobile, v1 vs v2, frontend vs backend).
                            if (term_toks - cand_toks) and (cand_toks - term_toks):
                                continue
                            shared = len(term_toks & cand_toks)
                            jaccard = shared / max(1, len(term_toks | cand_toks))
                            if shared >= 2 and jaccard >= 0.7:
                                matches.append(cand)
                    if len(matches) == 1:
                        existing = matches[0]
                event = {**action,'targetId':existing['id'] if existing else '',
                         'kind': 'resolved' if status=='done' else 'cancelled' if status in ('cancelled','superseded')
                         else 'intent' if o['kind']=='goal' else 'progress',
                         'evidence':o['evidence'],
                         # This model flag represents configured exclusions only.
                         # With no exclusion, a stray false must not hide real work;
                         # inferred session preferences are enforced by policy below.
                         'recommendable':action.get('recommendable',True) if cfg['recommendationPreferences']['exclude'] else True}
                a,r = apply_events(state,job,source,messages,[event],time.time())
                accepted += a; rejected += r; session_rejected += r
                if r and subj_norm:
                    rejected_subjects.setdefault(source['id'], set()).add(subj_norm)
            if session_complete:
                complete_sources.add(source['id'])
                if not session_rejected:
                    checked.add(source['id'])
            state.setdefault('todoScans',{}).setdefault(job['scope'],{})[source['id']] = {
                'version':memory.namespace(cfg), 'checkedAt':time.time(),
                'complete':source['id'] in checked, 'contextVersion':source['contextVersion']}
        now_checked = time.time()
        for item in state.get('todos',{}).values():
            if item['scope']==job['scope']:
                latest_for_item = max(
                    (source_latest_map.get(s.get('id', ''), 0) for s in item.get('sources', []) if isinstance(s, dict)),
                    default=0,
                )
                if latest_for_item > item.get('sourceLatestAt', 0):
                    item['sourceLatestAt'] = latest_for_item
                subj_norm = ''.join(str(item.get('subject', '')).lower().split())
                verified = (
                    not read_errors
                    and bool(item.get('sources'))
                    and all(
                        s['id'] in complete_sources and subj_norm not in rejected_subjects.get(s['id'], ())
                        for s in item['sources']
                    )
                )
                if verified:
                    item['checkedAt'] = now_checked
                elif item.get('userOverrideAt', 0) > item.get('sourceLatestAt', 0):
                    pass
                else:
                    item['checkedAt'] = 0
        state.setdefault('todoCoverage',{})[job['scope']] = {'sessions':len(sources),'pending':pending,
            'unanalyzedPending':unanalyzed_pending,'sourceLimited':source_limited_count,
            'readErrors':read_errors,'activeSessionsSkipped':len(active),'checkedAt':time.time(),
            'note':'Tasks consume shared session understanding. Pending or active sources are not marked fully checked.'}
        store.save(state)
    from tide.todos.todo_views import prepare as prepare_views
    calls = report['calls'] + prepare_views(store,job,model)
    refresh(store,job['scope'],sources,cfg,model,job['request'],job,todos=True)
    return {'calls':calls,'accepted':accepted,'rejected':rejected,'pending':pending,
            'unanalyzedPending':unanalyzed_pending,'sourceLimited':source_limited_count,
            'activeSessionsSkipped':len(active),
            'readErrors':read_errors,'sessions':len(sources),'analysisErrors':report['errors']}
