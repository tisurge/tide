"""Bounded session/public evidence envelopes for generation and manual editorial input."""
from concurrent.futures import TimeoutError as FuturesTimeoutError
import hashlib
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from tide.core.feed_policy import BATCH_ID
from tide.core.feed_request import cache_scope
from tide.core.settings import SettingsStore, read_json, write_json
from tide.core.ledger import state_lock
from tide.sessions.session_store import SessionStore, ROOTS
from tide.sessions.session_context import SessionContext, identify
from tide.sessions.session_selection import select_sessions
from tide.sessions.supplied_inputs import context_sources, imported_materials
from tide.sources.discovery import DiscoveryStore
from tide.sources.article_text import ArticleStore
import json
from tide.recommendation.reading.small_tasks import TASK_POLICY_VERSION, TASK_RULES

class UnderstandingUnavailable(RuntimeError):
    """A resumable analysis failure, not evidence of absent user interests."""
    def __init__(self, message, retry_at=0):
        super().__init__(message)
        self.retry_at = retry_at


def _check_stopped():
    from tide.core.providers import STOP
    if STOP.is_set():
        raise RuntimeError('Refill cancelled.')

def prepare(store, project, history='project', external='cached', limit=3, mode='auto',
            context=None, materials=None, sources=None, roots=None, discovery=None, analysis_model=None, session_limit=4, exclude_session_ids=(), reserve_inputs=False, exclude_material_ids=(), understanding_executor=None, execution=None, intent=None):
    from tide.core.clients import execution_settings
    cfg = execution_settings(SettingsStore(store.settings_directory).get(), {'execution': execution}, store.settings_directory)
    project = Path(project).expanduser().resolve()
    from tide.sessions.session_scope import allowed, permitted_sources
    scope_request={'project':str(project),'history':history,'sources':sources}
    cfg['sources'] = permitted_sources(scope_request,cfg)
    records, warnings = store.cards(), []
    sessions = context_sources(context or {})
    sessions = [identify({**s, 'id': 'session-current-'+hashlib.sha256(
        (str(project)+':'+s['id']).encode()).hexdigest()[:24]}) for s in sessions]
    memory = SessionContext(store.settings_directory/'session-context')
    understanding_report = None
    context_sources_all = list(sessions)
    scanned_providers = []
    selection_restarted = False
    cold_bootstrap = bool((intent or {}).get('_skipUnscreenedCache'))
    scan_limit = 24 if cold_bootstrap else 120
    if history != 'off':
        selected_roots = {k: v for k, v in (ROOTS if roots is None else roots).items() if k in cfg['sources']}
        if selected_roots:
            from tide.sessions.remote_sessions import RemoteSessionStore
            remote = RemoteSessionStore(store.settings_directory) if cfg.get('remoteSessions') else None
            collector = SessionStore(selected_roots, remote=remote, settings=SettingsStore(store.settings_directory), directory=memory.directory, accept=lambda s:allowed(s,scope_request,cfg))
            scan = collector.scan(scan_limit)
            scanned_providers = scan['providers']
            if any(p.get('errors') for p in scan['providers']):
                warnings.append('Some local sessions could not be read and were skipped. Other permitted material is still used.')
            for provider in scan['providers']:
                if provider.get('emptyOrUnsupported'):
                    warnings.append(f"{provider['source']}: {provider['emptyOrUnsupported']} session files contain no supported conversation messages; this does not mean there is no history.")
            items = [s for s in collector.details.values() if allowed(s,scope_request,cfg)]
            context_sources_all += items
            if not reserve_inputs:
                recent = [r['session_id'] for t in records[-12:] for r in t.get('references', [])]
                excluded = set(exclude_session_ids)
                candidates = [s for s in items if s['id'] not in excluded]
                chosen = select_sessions(candidates, cfg, recent_ids=recent, per_project=session_limit)[:max(0, session_limit-len(sessions))]
                if not chosen and excluded and len(sessions) < session_limit:
                    # A sampling pass is not a permanent exclusion: one session can
                    # support multiple distinct topics. Restart only after exhausting
                    # eligible unseen sessions; source/privacy filters still apply.
                    chosen = select_sessions(items, cfg, recent_ids=recent, per_project=session_limit)[:session_limit-len(sessions)]
                    selection_restarted = bool(chosen)
                sessions += chosen
        if not context_sources_all:
            warnings.append('No recent sessions are available in the permitted scope. Use current conversation excerpts or independent public discovery; do not infer interests from missing history.')
    if context_sources_all:
        from tide.recommendation.reading.behavior_feedback import observe
        with state_lock(store.directory):
            observed = store.state()
            if observe(observed, context_sources_all):
                store.save(observed)
        from tide.core.language import LanguageStore
        LanguageStore(store.settings_directory).observe(context_sources_all,
            {'project':str(project),'history':history,'sources':sources},cfg)
    from tide.sessions.user_understanding import build, profiles as interest_profiles
    from tide.sources.material_quality import cached_ready
    scope = cache_scope(project, cfg, history, external, mode, sources)
    product = build(memory, context_sources_all, cfg, scope)
    corpus = discovery or DiscoveryStore(store.settings_directory, request=intent)
    early_explore_executor = None
    early_explore_future = None
    early_load_future = None
    batch_id = 'batch-' + uuid.uuid4().hex[:24]
    picked = []
    try:
        if context_sources_all and analysis_model is not None:
            analysis_sources = sorted(context_sources_all, key=lambda s:s.get('updated',''), reverse=True)
            cold = not product['items']
            def update_understanding(on_batch=None):
                # First usable interests need small independent results, not a large
                # multi-session response. Keep the same call budget and chunk IDs;
                # later refills reuse those results and cover the remaining history.
                from tide.core.providers import understanding_limits
                call_budget = 2 if cold_bootstrap else (3 if cold else 2)
                report = memory.analyze(analysis_sources, cfg, analysis_model, max_calls=call_budget,
                                        on_batch=on_batch, **understanding_limits(cfg, cold))
                built = build(memory, context_sources_all, cfg, scope)
                if (not cold and not cold_bootstrap and callable(analysis_model)
                        and understanding_executor is not None
                        and not (intent or {}).get('topics') and not (intent or {}).get('userMessage')):
                    from tide.sessions.user_synthesis import refresh as refresh_synthesis
                    from tide.sources.skill_discovery import installed_skill_names
                    refresh_synthesis(
                        store.settings_directory, scope, built, analysis_model,
                        installed_skills=installed_skill_names(project),
                    )
                return report, built
            if product['items'] and understanding_executor is not None:
                pending = getattr(store, '_understanding_future', None)
                if pending is None or pending.done():
                    if pending is not None:
                        try: pending.result()
                        except (ValueError, RuntimeError): warnings.append('Some new conversation analysis is pending; saved interests remain available.')
                    store._understanding_future = understanding_executor.submit(update_understanding)
                    store._background_analysis_models = [*getattr(store, '_background_analysis_models', []), analysis_model]
            elif understanding_executor is not None and reserve_inputs:
                from threading import Event
                from concurrent.futures import ThreadPoolExecutor
                if (cold and cold_bootstrap and external == 'refresh' and cfg['external']
                        and bool((intent or {}).get('_prioritizeSearch'))
                        and hasattr(corpus, 'discover_open')
                        and not (intent or {}).get('topics')
                        and not (intent or {}).get('userMessage')
                        and not cached_ready((corpus.cached() or {}).get('items', []), store.settings_directory)):
                    early_explore_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='tide-early-explore')
                    early_explore_future = early_explore_executor.submit(corpus.discover_open)
                elif (cold and external == 'refresh' and cfg['external']
                        and not bool((intent or {}).get('_prioritizeSearch'))
                        and not bool((intent or {}).get('_lowStockFast'))
                        and hasattr(corpus, 'load')
                        and not (intent or {}).get('topics')
                        and not (intent or {}).get('userMessage')):
                    early_explore_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='tide-early-load')
                    early_load_future = early_explore_executor.submit(corpus.load)
                pending = getattr(store, '_understanding_future', None)
                understanding_ready = Event()
                completed = []
                min_batches = 1 if cold_bootstrap else 2
                def understood(_):
                    completed.append(True)
                    # On cold empty bootstrap, start targeted search as soon as the
                    # first verified interest profile lands while remaining chunks finish.
                    if len(completed) >= min_batches and interest_profiles(build(memory, context_sources_all, cfg, scope)):
                        understanding_ready.set()
                if pending is None:
                    pending = understanding_executor.submit(update_understanding, understood)
                    store._understanding_future = pending
                    store._background_analysis_models = [*getattr(store, '_background_analysis_models', []), analysis_model]
                pending.add_done_callback(lambda _: understanding_ready.set())
                while not understanding_ready.is_set():
                    _check_stopped()
                    understanding_ready.wait(0.2)
                if pending.done():
                    try:
                        understanding_report, product = pending.result()
                    finally:
                        store._understanding_future = None
                else:
                    product = build(memory, context_sources_all, cfg, scope)
            else:
                understanding_report, product = update_understanding()
            # If the initial cold sample hit only operational turns while unanalyzed
            # history remains, probe one more bounded slice before falling back to
            # unpersonalized open exploration.
            if (cold and external != 'off' and product['items'] and not interest_profiles(product)
                    and not any((intent or {}).get(k) for k in ('userMessage', 'currentContext', 'topics'))
                    and (understanding_report is None or not understanding_report.get('errors'))):
                cov_now = memory.coverage(context_sources_all, cfg)
                if cov_now['chunks'] > cov_now['analyzed']:
                    from tide.core.providers import understanding_limits
                    extra_report = memory.analyze(analysis_sources, cfg, analysis_model, max_calls=2,
                                                  **understanding_limits(cfg, False))
                    if understanding_report is not None:
                        understanding_report = {
                            **understanding_report,
                            'calls': understanding_report.get('calls', 0) + extra_report.get('calls', 0),
                            'analyzed': understanding_report.get('analyzed', 0) + extra_report.get('analyzed', 0),
                            'pending': extra_report.get('pending', 0),
                            'errors': [*understanding_report.get('errors', []), *extra_report.get('errors', [])][:4],
                        }
                    else:
                        understanding_report = extra_report
                    product = build(memory, context_sources_all, cfg, scope)
        # Automated recommendations consume the shared product, not randomly paired
        # conversations. Manual prepare retains excerpts for explicit editorial work.
        if reserve_inputs:
            sessions = []
        # Bound serialized evidence across sessions, including per-message metadata.
        # Smaller views keep verified quotations and recent corrections; the full
        # transcript and incremental understanding remain in the shared archive.
        originals, view_budget = sessions, 6000
        while True:
            sessions = [memory.view(s, cfg, budget=view_budget, purpose=mode) for s in originals]
            if len(json.dumps(sessions, ensure_ascii=False)) <= 36000 or view_budget <= 800: break
            view_budget = max(800, view_budget*3//4)
        coverage = memory.coverage(context_sources_all, cfg)
        coverage.update(scanLimitPerSource=scan_limit, providers=scanned_providers,
                        scanLimited=any(p.get('found', 0) > p.get('scanned', 0) for p in scanned_providers))
        scope = cache_scope(project, cfg, history, external, mode, sources)
        with state_lock(store.directory):
            path = store.directory/'context-state.json'
            context_state = read_json(path, {})
            revisions = context_state.setdefault('revisions', {})
            revisions.update({s['id']: s.get('contextVersion') for s in context_sources_all if s.get('contextVersion')})
            context_state.setdefault('coverage', {})[scope] = {**coverage, 'checkedAt': time.time(),
                                                             'analysis': understanding_report}
            write_json(path, context_state)
        usable_intent = any((intent or {}).get(k) for k in ('userMessage', 'currentContext', 'topics'))
        if (not usable_intent and not product['items'] and understanding_report is not None
                and (understanding_report.get('errors') or
                     (understanding_report.get('analyzed') == 0 and coverage['chunks'] > coverage['analyzed']))):
            # Failed understanding is not evidence that the user has no interests.
            # Keep partial progress for retry instead of silently substituting RSS.
            reason = next(iter(understanding_report.get('errors', [])), 'Unfinished conversation chunks are waiting for retry.')
            raise UnderstandingUnavailable('Recent conversation analysis could not finish: '+reason,
                                           understanding_report.get('retryAt', 0))
        if (not usable_intent and not context_sources_all and not product['items']
                and not any(p.get('loaded') or p.get('excluded') for p in scanned_providers)
                and any(p.get('errors') or p.get('emptyOrUnsupported') for p in scanned_providers)):
            raise RuntimeError('Conversation files were found but no usable history could be read. Check session compatibility; this is not an empty-interest profile.')
        from tide.core.recommendation_intent import overlay
        product = overlay(product, intent or {})
        # Hard topic requests must focus retrieval and sampling too. Keep the full
        # understanding product for writing/preferences, without spending search
        # or candidate slots on unrelated historical interests.
        from tide.recommendation.quality.preference_policy import excluded_terms, matches_excluded
        from tide.sessions.user_synthesis import cached as cached_synthesis, filter_synthesis
        from tide.sessions.user_understanding import synthesized_interests
        excludes = excluded_terms(intent, cfg['recommendationPreferences'])
        requested_topics = [str(t).strip().casefold() for t in (intent or {}).get('topics', []) if isinstance(t, str) and t.strip()]
        saved_synthesis = cached_synthesis(store.settings_directory, scope) if history != 'off' else {}
        if saved_synthesis:
            product = {**product, 'synthesis': saved_synthesis}
        if requested_topics:
            selection_items = [row for row in product['items'] if row.get('transient')
                               and str(row.get('text', '')).strip().casefold() in requested_topics]
            skill_product = {**product, 'items': selection_items, 'synthesis': {}}
            selection_context = selection_items
        else:
            selection_items = [row for row in product['items']
                               if not (excludes and matches_excluded((row.get('subject'), *(row.get('keywords') or ())), excludes))]
            filtered_synth = filter_synthesis(
                saved_synthesis,
                exclude_fn=(lambda fields: matches_excluded(fields, excludes)) if excludes else None,
            ) if saved_synthesis else {}
            skill_product = {**product, 'items': selection_items, 'synthesis': filtered_synth}
            synth_rows = synthesized_interests({'synthesis': filtered_synth}) if filtered_synth else []
            now_iso = datetime.now(timezone.utc).isoformat()
            prefer_rows = [
                {'kind': 'interest', 'subject': term, 'keywords': [term], 'searchEligible': True,
                 'supportCount': 3, 'updated': now_iso}
                for term in (cfg.get('recommendationPreferences', {}).get('prefer') or ())
                if isinstance(term, str) and term.strip()
                and not (excludes and matches_excluded((term,), excludes))
            ]
            selection_context = [*prefer_rows, *(synth_rows if synth_rows else []), *selection_items]
        from tide.sources.provenance import merge_materials
        supplied = [{**m, 'discoveryMethods':['supplied']} for m in imported_materials(materials or {})]
        from urllib.parse import urlsplit
        blocked = [d for d, value in cfg['sourcePreferences'].items() if value in ('disabled','removed')]
        from tide.sources.content_selection import VERSION, SCREENING_POLICY, usable
        from tide.sources.provenance import methods, subscription_allowance
        from tide.sources.source_identity import (
            explicit_cjk_request,
            explicit_howto_request,
            explicit_skill_request,
            is_cjk_material,
            is_skill_recommendation,
            is_unsupported_language_material,
            low_quality_source_reason,
            needs_live_quality_verification,
        )
        from tide.sources.skill_discovery import (
            is_meta_installer_skill,
            is_unmentioned_platform_skill,
            profile_platform_tokens,
        )
        explicit_skill_req = explicit_skill_request(intent)
        explicit_howto_req = explicit_howto_request(intent)
        platform_tokens = profile_platform_tokens(skill_product)
        english_only = (
            (intent or {}).get('language') == 'en'
            and materials is None
            and not explicit_cjk_request(intent)
        )
        cached = read_json(store.settings_directory/'content-index.json', {})
        namespace = [cfg.get(k) for k in ('provider','model','baseUrl','reasoningEffort')]
        def eligible(items, *, include_subscriptions=False):
            reused = []
            for material in items:
                try:
                    host = (urlsplit(str(material.get('url', '') or '')).hostname or '').lower().removeprefix('www.')
                except ValueError:
                    host = ''
                if any(host == d or host.endswith('.'+d) for d in blocked): continue
                if methods(material) != ['supplied'] and not material.get('seed'):
                    if english_only and is_cjk_material(material):
                        continue
                    if is_unsupported_language_material(material):
                        continue
                    if not explicit_howto_req and low_quality_source_reason(material):
                        continue
                    if (not explicit_howto_req and 'materialQuality' in material
                            and needs_live_quality_verification(material)):
                        # Do not trust low-effort search-worker self-approval on gray-zone doc paths,
                        # bare menu titles, or mixed UGC snippets; enrich live page & screen independently.
                        material = {k: v for k, v in material.items() if k != 'materialQuality'}
                mq = material.get('materialQuality') if isinstance(material.get('materialQuality'), dict) else {}
                sm = material.get('skillMeta') if isinstance(material.get('skillMeta'), dict) else {}
                if not explicit_skill_req and is_skill_recommendation(material) and methods(material) != ['supplied']:
                    if is_meta_installer_skill(sm.get('name', ''), sm.get('skillId', ''), sm.get('id', '')):
                        continue
                    if is_unmentioned_platform_skill(
                        sm.get('id', ''), sm.get('source', ''), sm.get('skillId', ''), sm.get('name', ''), platform_tokens
                    ):
                        continue
                if excludes and methods(material) != ['supplied'] and matches_excluded(
                    (material.get('title'), mq.get('topic'), mq.get('entity'), mq.get('concept'), mq.get('finding'),
                     sm.get('name'), sm.get('description')),
                    excludes,
                ):
                    continue
                if methods(material) == ['subscription'] and ((intent or {}).get('_excludeSubscriptions')
                        or (intent or {}).get('_prioritizeSearch') and not include_subscriptions): continue
                key = hashlib.sha256(json.dumps([VERSION,namespace,material.get('title'),material.get('text')],ensure_ascii=False).encode()).hexdigest()
                prior = cached.get(material['id'], {})
                if prior.get('key') == key and prior.get('screeningPolicy') == SCREENING_POLICY:
                    material = {**material, **prior.get('evidence', {}), 'content':prior.get('content', {})}
                    if not usable(material): continue
                reused.append(material)
            return reused
        from tide.recommendation.generation.material_pool import MaterialPool
        cached_deferred = 0
        used_ready_cache = False
        sample_limit = min(16, max(12, limit * 2 + 4)) if (cold_bootstrap and not materials) else min(24, max(8, limit*3))
        from tide.recommendation.rules.diversity import (
            TOPIC_STOCK_CAP, TOPIC_FAMILY_CAP,
            topic_key as _topic_key, topic_family as _topic_family,
            ready_topic_counts as _ready_topic_counts,
            ready_topic_family_counts as _ready_topic_family_counts,
            saturated_topics as _saturated_topics,
            saturated_topic_families as _saturated_topic_families,
            topic_matches_saturated as _topic_matches_saturated,
        )
        base_scope = cache_scope(project, cfg, history, external, mode, sources)
        from tide.core.feed_request import query_key
        intent_dict = intent if isinstance(intent, dict) else {}
        raw_lang = intent_dict.get('language')
        if raw_lang == 'auto':
            from tide.core.language import locale_language
            target_language = locale_language(intent_dict.get('locale'))
        else:
            target_language = raw_lang or 'zh-CN'
        scope_query = query_key({**intent_dict, 'language': target_language})
        batch_scope = (
            base_scope if scope_query == {'language': 'zh-CN', 'topics': [], 'excludeTopics': []}
            else hashlib.sha256(json.dumps([base_scope, scope_query], sort_keys=True).encode()).hexdigest()[:24]
        )
        past = store.past(records)
        from tide.sources.source_identity import explicit_skill_request as _explicit_skill_req
        explicit_topic_req = bool(intent_dict.get('topics'))
        take_topic_opts = {
            'explicit_topic': explicit_topic_req,
            'cache_scope': batch_scope,
            'target_language': target_language,
            'allow_multiple_skills': _explicit_skill_req(intent_dict),
        }
        stock_saturated_topics = [] if explicit_topic_req else _saturated_topics(
            records, cache_scope=batch_scope, language=target_language,
        )
        stock_saturated_families = [] if explicit_topic_req else _saturated_topic_families(
            records, cache_scope=batch_scope, language=target_language,
        )
        stock_saturated = sorted(set(stock_saturated_topics) | set(stock_saturated_families))
        targeted = False
        explored = False
        explored_items = []
        if external != 'off' and cfg['external']:
            # When the next slot needs search, reuse cached feeds and defer the network
            # refresh so a slow publisher does not delay first delivery.
            first_batch = bool((intent or {}).get('_prioritizeSearch'))
            low_stock_fast = (bool((intent or {}).get('_lowStockFast'))
                              and reserve_inputs and analysis_model is not None
                              and not (intent or {}).get('topics')
                              and not (intent or {}).get('userMessage'))
            fresh_interest_checked = None
            def _has_fresh_unsearched_interest():
                nonlocal fresh_interest_checked
                if fresh_interest_checked is not None:
                    return fresh_interest_checked
                fresh_interest_checked = False
                if not hasattr(corpus, 'query_status'):
                    return False
                from tide.sources.social_discovery import build_query_guard, connection_queries
                now_ts = time.time()
                fresh_items = []
                for item in selection_items:
                    stamp = str(item.get('updated') or '')
                    try:
                        dt = datetime.fromisoformat(stamp.replace('Z', '+00:00'))
                        if dt.tzinfo is None:
                            dt = dt.replace(tzinfo=timezone.utc)
                        age_seconds = now_ts - dt.timestamp()
                    except ValueError:
                        age_seconds = 999999
                    if item.get('transient') or 0 <= age_seconds < 7200:
                        fresh_items.append(item)
                fresh_profiles = (interest_profiles({'privateTerms': product.get('privateTerms', []), 'items': fresh_items})
                                  if fresh_items else [])
                if fresh_profiles:
                    guard = build_query_guard(store.settings_directory, cfg, context_sources_all, fresh_profiles, discovery=corpus)
                    fresh_queries = connection_queries(fresh_profiles[:2], limit=2, guard=guard, latin_required=english_only)
                    if fresh_queries and corpus.query_status(fresh_queries).get('misses'):
                        fresh_interest_checked = True
                return fresh_interest_checked
            if low_stock_fast and _has_fresh_unsearched_interest():
                low_stock_fast = False
            if low_stock_fast:
                cached_loaded = corpus.cached()
                # Even when the very next delivery slot needs search, later slots
                # in this wave may use RSS. Keep smaller search-first waves focused.
                cached_candidates = eligible(merge_materials([*cached_loaded.get('items', []), *supplied]),
                                             include_subscriptions=subscription_allowance(limit) > 0)
                hydrated = ArticleStore(store.settings_directory).enrich(cached_candidates, limit=0)
                ready = cached_ready(hydrated, store.settings_directory)
                pool = MaterialPool(store.settings_directory)
                if ready:
                    picked = pool.take(ready, past, selection_context, batch_id, limit if first_batch else sample_limit,
                                       exclude_ids=exclude_material_ids, prefer_ready_subscriptions=True, **take_topic_opts)
                if not picked and not (intent or {}).get('_materialReserve') and not (intent or {}).get('_skipUnscreenedCache'):
                    # On depletion, start with locally available evidence while the remainder
                    # goes through discovery. Every raw excerpt still goes through screen().
                    # One missing card still needs alternative sources if review rejects the first.
                    picked = pool.take(hydrated, past, selection_context, batch_id, min(4, max(3, limit)),
                                       exclude_ids=exclude_material_ids, prefer_ready_subscriptions=True, **take_topic_opts)
                if picked:
                    loaded = cached_loaded
                    used_ready_cache = True
            from tide.sources.skill_discovery import explicit_skill_request, is_skill_recommendation, skill_cooldown_active
            explicit_skill = explicit_skill_request(intent)
            def _has_ready_skill():
                now_check = time.time()
                return any(
                    is_skill_recommendation(c) and not c.get('deliveredAt')
                    and not c.get('feedback') and not c.get('outcome')
                    and c.get('validUntil', 0) > now_check
                    and c.get('language', 'zh-CN') == target_language
                    and (c.get('cacheScope') == batch_scope or c.get('baseScope') == base_scope)
                    for c in records
                )
            if not picked:
                if early_load_future is not None:
                    try:
                        loaded = early_load_future.result() or {}
                    finally:
                        early_load_future = None
                        if early_explore_future is None and early_explore_executor is not None:
                            early_explore_executor.shutdown(wait=False)
                            early_explore_executor = None
                else:
                    loaded = corpus.load() if external == 'refresh' and not first_batch else corpus.cached()
                supplied = merge_materials([*loaded.get('items', []), *supplied])
                # Reuse approved excerpts before new network work. limit=0 hydrates
                # cached page bodies only; quality still requires the current fingerprint.
                if not (intent or {}).get('_lowStockFast') and not explicit_skill and reserve_inputs and analysis_model is not None:
                    if first_batch:
                        existing = eligible(supplied)
                        ready = cached_ready(ArticleStore(store.settings_directory).enrich(existing, limit=0), store.settings_directory)
                        if ready and (not exclude_material_ids or len(ready) >= limit):
                            picked = MaterialPool(store.settings_directory).take(ready, past, selection_context,
                                batch_id, sample_limit, reserve=True, exclude_ids=exclude_material_ids, **take_topic_opts)
                            cached_deferred = len(existing)-len(ready) if picked else 0
                    elif not explicit_topic_req and not (intent or {}).get('userMessage') and not _has_fresh_unsearched_interest():
                        existing = eligible(supplied)
                        ready = cached_ready(ArticleStore(store.settings_directory).enrich(existing, limit=0), store.settings_directory)
                        if len(ready) >= limit:
                            pool = MaterialPool(store.settings_directory)
                            candidate_picked = pool.take(ready, past, selection_context,
                                batch_id, sample_limit, reserve=True, exclude_ids=exclude_material_ids, **take_topic_opts)
                            has_non_sub = any(methods(m) != ['subscription'] for m in candidate_picked)
                            if len(candidate_picked) >= limit and (has_non_sub or subscription_allowance(limit) >= limit):
                                picked = candidate_picked
                                used_ready_cache = True
                                cached_deferred = len(existing) - len(ready)
                            elif candidate_picked:
                                pool.finish(candidate_picked, batch_id, failed=True)
            else:
                supplied = merge_materials([*loaded.get('items', []), *supplied])
            targeted = bool(picked)
            if not picked and analysis_model is not None and product['items'] and (hasattr(corpus,'search_connections') or getattr(corpus,'has_skills',False)):
                _check_stopped()
                from concurrent.futures import ThreadPoolExecutor
                from tide.sources.social_discovery import build_query_guard, connection_queries, connection_terms, TARGETED_QUERY_LIMIT
                from tide.sessions.user_understanding import cooled_single_session_ids
                demote_ids, skip_ids = (
                    cooled_single_session_ids(skill_product, records, store.state())
                    if not requested_topics else (set(), set())
                )
                profiles=interest_profiles(skill_product, cooled_ids=demote_ids, skip_ids=skip_ids)
                guard=build_query_guard(store.settings_directory, cfg, context_sources_all, profiles, discovery=corpus)
                if hasattr(corpus, 'query_status'):
                    # Rotate already-cached sub-queries on multi-term themes so subsequent
                    # refills explore the theme's next concrete publicTerm instead of stalling.
                    rotated_profiles = []
                    for p in profiles:
                        s_queries = list(p.get('searchQueries') or [])
                        if len(s_queries) >= 2 and not p.get('searchPlan'):
                            sanitized_pairs = [(raw_q, guard.search_phrase(raw_q)) for raw_q in s_queries]
                            hits = set(corpus.query_status([sq for _, sq in sanitized_pairs if sq]).get('hits', ()))
                            if hits:
                                unsearched = [raw_q for raw_q, sq in sanitized_pairs if not sq or sq not in hits]
                                searched_q = [raw_q for raw_q, sq in sanitized_pairs if sq and sq in hits]
                                if unsearched:
                                    p = {**p, 'searchQueries': [*unsearched, *searched_q]}
                        rotated_profiles.append(p)
                    profiles = rotated_profiles
                    def searched(p):
                        q=connection_queries([p],limit=1,guard=guard,latin_required=english_only)
                        profile_blob = ' '.join([
                            str(p.get('theme') or ''), str(p.get('subject') or ''),
                            *(str(k) for k in (p.get('keywords') or ())),
                        ])
                        is_saturated = bool(stock_saturated) and _topic_matches_saturated(profile_blob, stock_saturated)
                        return (is_saturated, bool(q and corpus.query_status(q).get('hits')))
                    profiles.sort(key=searched)
                queries=connection_queries(profiles,limit=TARGETED_QUERY_LIMIT,guard=guard,latin_required=english_only) if hasattr(corpus,'search_connections') else []
                terms=connection_terms(profiles,limit=TARGETED_QUERY_LIMIT,guard=guard,latin_required=True) if hasattr(corpus,'search_connections') else []
                want_skills = False
                if getattr(corpus, 'has_skills', False) and external == 'refresh' and cfg['external'] and (mode != 'tasks' or explicit_skill):
                    if explicit_skill:
                        want_skills = True
                    elif not _has_ready_skill() and not skill_cooldown_active(store.state().get('exposures', [])):
                        want_skills = True
                targeted = bool(queries or terms or want_skills)
                explored_items = []
                with ThreadPoolExecutor(max_workers=4) as searches:
                    targeted_jobs = [searches.submit(corpus.search_connections,queries)] if queries else []
                    if terms and getattr(corpus,'has_keywords',False):
                        targeted_jobs.append(searches.submit(corpus.search_keywords,terms))
                    if want_skills:
                        targeted_jobs.append(searches.submit(
                            corpus.search_skills,
                            skill_product,
                            project=project,
                            guard=guard,
                            past=store.past(records),
                            explicit=explicit_skill,
                            limit=3 if explicit_skill else 2,
                        ))
                    explore_future = None
                    # Cold delivery must not postpone the open tech discovery branch
                    # until every interest candidate has been fetched and reviewed.
                    # Steady-state refills with active user interests stay focused on
                    # targeted interest/keyword/skill retrieval unless targeted supply
                    # actually runs dry.
                    open_due = (
                        hasattr(corpus, 'discover_open')
                        and not (intent or {}).get('topics')
                        and not (intent or {}).get('userMessage')
                        and first_batch
                    )
                    if open_due:
                        if early_explore_future is not None:
                            explore_future = early_explore_future
                            early_explore_future = None
                        elif cold_bootstrap:
                            if early_explore_executor is None:
                                early_explore_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='tide-early-explore')
                            explore_future = early_explore_executor.submit(corpus.discover_open)
                        else:
                            explore_future = searches.submit(corpus.discover_open)
                        explored = True
                    for future in targeted_jobs:
                        try: supplied.extend((future.result() or {}).get('items',[]))
                        except Exception: warnings.append('Some personalized sources were unavailable; remaining material is still used.')
                    if explore_future is not None:
                        # On cold bootstrap, once personalized search has already yielded enough
                        # eligible candidates for the first batch, bound the wait on optional
                        # open tech discovery so its tail latency does not stall first cards.
                        targeted_ready = [
                            m for m in eligible(supplied)
                            if methods(m) != ['subscription']
                        ]
                        wait_cap = 8.0 if (cold_bootstrap and len(targeted_ready) >= max(1, limit)) else None
                        try:
                            explored_items = (explore_future.result(timeout=wait_cap) or {}).get('items', [])
                        except (TimeoutError, FuturesTimeoutError):
                            pass
                        except Exception:
                            warnings.append('Public exploration is unavailable; saved material is still used.')
                supplied=merge_materials(supplied)
            else:
                explored_items = []
                if (picked and not low_stock_fast and analysis_model is not None and product['items']
                        and getattr(corpus, 'has_skills', False) and external == 'refresh' and cfg['external']
                        and (mode != 'tasks' or explicit_skill)
                        and not any(is_skill_recommendation(m) for m in picked)):
                    if explicit_skill or (not _has_ready_skill() and not skill_cooldown_active(store.state().get('exposures', []))):
                        from tide.sources.social_discovery import build_query_guard
                        profiles = interest_profiles(skill_product)
                        guard = build_query_guard(store.settings_directory, cfg, context_sources_all, profiles, discovery=corpus)
                        try:
                            skill_found = corpus.search_skills(
                                skill_product,
                                project=project,
                                guard=guard,
                                past=past,
                                explicit=explicit_skill,
                                limit=3 if explicit_skill else 2,
                            ) or {}
                            skill_candidates = eligible(skill_found.get('items') or [])
                            if skill_candidates:
                                supplied = merge_materials([*supplied, *skill_candidates])
                                picked_ids = {m['id'] for m in picked}
                                skill_take = MaterialPool(store.settings_directory).take(
                                    [m for m in skill_candidates if m['id'] not in picked_ids],
                                    past, selection_context, batch_id,
                                    2 if explicit_skill else 1,
                                    reserve=reserve_inputs, exclude_ids=exclude_material_ids, **take_topic_opts,
                                )
                                if skill_take:
                                    overflow = max(0, len(picked) + len(skill_take) - sample_limit)
                                    if overflow:
                                        displaced = picked[-overflow:]
                                        MaterialPool(store.settings_directory).finish(displaced, batch_id, failed=True)
                                        picked = picked[:-overflow]
                                    picked = [*skill_take, *picked]
                        except Exception:
                            warnings.append('Public skill discovery is unavailable; saved material is still used.')
            if not targeted and external == 'refresh' and hasattr(corpus, 'discover_open'):
                # First use without history still needs search supply; an RSS-only
                # backlog cannot satisfy the subscription delivery budget.
                try:
                    opened = (early_explore_future.result() if early_explore_future is not None else corpus.discover_open()) or {}
                    early_explore_future = None
                    supplied = merge_materials([*supplied, *opened.get('items', [])])
                    warnings += opened.get('errors', [])
                except Exception:
                    warnings.append('Public exploration is unavailable; saved material is still used.')
            warnings += loaded.get('errors', [])
            if loaded.get('stale'):
                warnings.append('Some public material comes from older caches and must not be described as current news.')
        supplied = eligible(supplied)
        search_retry_at = 0
        if not picked:
            picked = MaterialPool(store.settings_directory).take(supplied, past, selection_context, batch_id, sample_limit, reserve=reserve_inputs, exclude_ids=exclude_material_ids, **take_topic_opts)
            if explored_items and len(picked) < max(limit, 8):
                extra_open = eligible(explored_items)
                supplied = merge_materials([*supplied, *extra_open])
                picked_ids = {m['id'] for m in picked}
                picked += MaterialPool(store.settings_directory).take(
                    [m for m in extra_open if m['id'] not in picked_ids], past, selection_context, batch_id,
                    max(0, sample_limit-len(picked)), reserve=reserve_inputs, exclude_ids=exclude_material_ids, **take_topic_opts)
        def needs_search():
            # A partial cache batch goes straight to writers. The worker prepares its
            # remaining search inputs in parallel, under the same job budget.
            return not used_ready_cache and not any(methods(material) != ['subscription'] for material in picked)
        if (needs_search() and targeted and not explored and external == 'refresh' and hasattr(corpus, 'discover_open')
                and not (intent or {}).get('topics') and not (intent or {}).get('userMessage')):
            _check_stopped()
            # Exhausted interest-search results are not exhausted public supply.
            # Reuse the bounded, cached exploration search rather than spin empty
            # writers or wait for another history scan. Hard requests stay focused.
            try:
                opened = corpus.discover_open()
                extra = eligible(opened.get('items', []))
                supplied = merge_materials([*supplied, *extra])
                picked_ids = {m['id'] for m in picked}
                picked += MaterialPool(store.settings_directory).take(
                    [m for m in extra if m['id'] not in picked_ids], past, selection_context, batch_id,
                    max(0,min(24,max(8,limit*3))-len(picked)), reserve=reserve_inputs, exclude_ids=exclude_material_ids, **take_topic_opts)
                warnings += opened.get('errors', [])
            except Exception:
                warnings.append('Public exploration is unavailable; saved material is still used.')
        if (needs_search() and external == 'refresh' and cfg['external'] and hasattr(corpus, 'replenish_open')
                and not (intent or {}).get('topics') and not (intent or {}).get('userMessage')):
            _check_stopped()
            # Subscription leftovers cannot stand in for exhausted search supply. A bounded
            # new discovery pass must precede a claim that this run has no supply.
            try:
                opened = corpus.replenish_open()
                search_retry_at = opened.get('searchRetryAt', 0)
                extra = eligible(opened.get('items', []))
                supplied = merge_materials([*supplied, *extra])
                picked_ids = {m['id'] for m in picked}
                picked += MaterialPool(store.settings_directory).take(
                    [m for m in extra if m['id'] not in picked_ids], past, selection_context, batch_id,
                    max(0,min(24,max(8,limit*3))-len(picked)), reserve=reserve_inputs, exclude_ids=exclude_material_ids, **take_topic_opts)
                warnings += opened.get('errors', [])
            except Exception:
                warnings.append('Additional public exploration is unavailable; saved material is still used.')
        quality_decisions = []
        quality_violations = []
        deferred_count = cached_deferred
        sampled_count = len(picked)+cached_deferred
        # Do not fetch unrelated siblings before handing already-approved work to
        # the writer on the initial cold pass (or when enough ready items exist).
        # Follow-up pipelined preparations enrich and screen the remaining batch.
        if reserve_inputs and (intent or {}).get('_prioritizeSearch'):
            hydrated_picked = ArticleStore(store.settings_directory).enrich(picked, limit=0)
            ready = cached_ready(hydrated_picked, store.settings_directory)
            if ready and (not exclude_material_ids or len(ready) >= limit):
                ids = {m['id'] for m in ready}
                deferred = [m for m in picked if m['id'] not in ids]
                MaterialPool(store.settings_directory).finish(deferred, batch_id, failed=True)
                deferred_count += len(deferred)
                picked = ready
        article_retries = {}
        if external == 'refresh':
            _check_stopped()
            from tide.sources.material_quality import qualified, repair_source_quote
            from tide.sources.source_identity import is_unversioned_arxiv_url
            # Qualified excerpts already contain verified support; preserve them,
            # except unversioned arXiv search snippets which verify live title/abstract
            # so v1->v2 renames cannot publish stale snippet copy under a live v2 link.
            articles = ArticleStore(store.settings_directory)
            enrich_cap = min(max(14, limit * 2), len(picked)) if cold_bootstrap else len(picked)
            to_enrich = [
                m for m in picked
                if not qualified(m)
                or (m.get('evidenceType') == 'search-snippet' and is_unversioned_arxiv_url(m.get('url', '')))
            ]
            enriched = {m['id']: m for m in articles.enrich(to_enrich, limit=enrich_cap)}
            articles.raise_if_network_unavailable()
            article_retries = articles.retry_at
            repaired_picked = []
            rejected_low_quality = []
            for m in picked:
                m = enriched.get(m['id'], m)
                if (not explicit_howto_req and methods(m) != ['supplied'] and not m.get('seed')
                        and low_quality_source_reason({'url': m.get('url', ''), 'title': m.get('liveTitle') or m.get('title', '')})):
                    rejected_low_quality.append({'id': m['id'], 'reason': 'no_substance'})
                    continue
                mq = m.get('materialQuality')
                if isinstance(mq, dict) and isinstance(mq.get('quote'), str) and mq.get('quote').strip():
                    fixed_quote = repair_source_quote(mq['quote'], m)
                    if fixed_quote != mq['quote']:
                        m = {**m, 'materialQuality': {**mq, 'quote': fixed_quote}}
                repaired_picked.append(m)
            if rejected_low_quality and reserve_inputs:
                MaterialPool(store.settings_directory).finish([], batch_id, rejected=rejected_low_quality)
            picked = repaired_picked
        partial_discovery_ready = False
        if reserve_inputs and picked and analysis_model is not None:
            from tide.sources.material_quality import screen, qualified
            # First delivery consumes already-qualified work immediately. Other
            # samples stay available for later preparation, without rejection or
            # another model task holding these sources on the critical path.
            if (intent or {}).get('_prioritizeSearch'):
                ready = [m for m in picked if qualified(m) or (
                    m.get('materialQuality', {}).get('pendingEvidence') and
                    qualified({**m, 'materialQuality':{**m['materialQuality'], 'verdict':'accept'}}))]
                if ready and (not exclude_material_ids or len(ready) >= limit):
                    ready_ids = {m['id'] for m in ready}
                    deferred = [m for m in picked if m['id'] not in ready_ids]
                    MaterialPool(store.settings_directory).finish(deferred, batch_id, failed=True)
                    deferred_count += len(deferred)
                    if deferred and len(ready) < limit:
                        partial_discovery_ready = True
                    picked = ready
            original = picked
            try:
                picked, quality_decisions = screen(
                    picked, analysis_model, store.settings_directory,
                    max_retries=1, group_size=4 if cold_bootstrap else 5,
                    violations_out=quality_violations)
            except BaseException:
                MaterialPool(store.settings_directory).finish(original, batch_id, failed=True)
                picked = []
                raise
            kept_ids = {m['id'] for m in picked}
            unreviewed = {r['id'] for r in quality_decisions if r['verdict']=='unreviewed'}
            MaterialPool(store.settings_directory).finish([m for m in original if m['id'] in unreviewed], batch_id, failed=True)
            deferred_count += len(unreviewed)
            if unreviewed:
                warnings.append('Some source quality decisions were incomplete; unreviewed material remains pending.')
            # Explicit source rejections are durable; selection alone is not rejection.
            MaterialPool(store.settings_directory).finish([m for m in original if m['id'] not in kept_ids | unreviewed], batch_id,
                rejected=[{'id':r['id'], 'reason':'no_substance' if r['verdict']=='low_value' else 'insufficient'}
                          for r in quality_decisions if r['verdict'] in ('low_value','insufficient_evidence')],
                retry_at=article_retries)
        if picked and materials is None:
            import re
            from tide.sources.source_identity import is_paper_item, methods as source_methods
            paper_query_blob = ' '.join([*(intent or {}).get('topics', ()), str((intent or {}).get('userMessage') or '')])
            explicit_paper = bool(re.search(r'\b(?:papers?|arxiv|preprints?|research)\b|论文|文献|预印本', paper_query_blob, re.I))
            if not explicit_paper:
                non_papers = [m for m in picked if not is_paper_item(m) or source_methods(m) == ['supplied']]
                papers = [m for m in picked if is_paper_item(m) and source_methods(m) != ['supplied']]
                post_paper_cap = max(1, min(len(non_papers), max(2, limit // 2))) if non_papers else max(2, (limit + 1) // 2)
                if len(papers) > post_paper_cap:
                    excess_papers = papers[post_paper_cap:]
                    excess_ids = {m['id'] for m in excess_papers}
                    if reserve_inputs:
                        MaterialPool(store.settings_directory).finish(excess_papers, batch_id, failed=True)
                        deferred_count += len(excess_papers)
                    picked = [m for m in picked if m['id'] not in excess_ids]
        # Release newly screened materials whose assigned canonical topic is already
        # saturated in ready stock before paying for writer + editorial review calls.
        if picked and not explicit_topic_req and stock_saturated:
            live_topic_counts = _ready_topic_counts(records, cache_scope=batch_scope, language=target_language)
            live_family_counts = _ready_topic_family_counts(records, cache_scope=batch_scope, language=target_language)
            kept_by_topic, topic_deferred = [], []
            for m in picked:
                if methods(m) == ['supplied']:
                    kept_by_topic.append(m)
                    continue
                mq_topic = _topic_key((m.get('materialQuality') or {}).get('topic'))
                mq_fam = _topic_family(mq_topic) if mq_topic else ''
                if mq_topic and (live_topic_counts.get(mq_topic, 0) >= TOPIC_STOCK_CAP
                                 or (mq_fam and live_family_counts.get(mq_fam, 0) >= TOPIC_FAMILY_CAP)
                                 or _topic_matches_saturated(mq_topic, stock_saturated_topics)):
                    topic_deferred.append(m)
                    continue
                kept_by_topic.append(m)
            if topic_deferred:
                if reserve_inputs:
                    MaterialPool(store.settings_directory).finish(topic_deferred, batch_id, failed=True)
                deferred_count += len(topic_deferred)
                picked = kept_by_topic
        # A reserve wave already screens more excerpts than it needs to write.
        # Keep a small surplus approved and unleased for the next shortage.
        if reserve_inputs and not used_ready_cache and analysis_model is not None:
            reserve_count = min((intent or {}).get('_materialReserve', 0), max(0, len(picked) - limit - 2))
            if reserve_count:
                MaterialPool(store.settings_directory).finish(picked[-reserve_count:], batch_id, failed=True)
                deferred_count += reserve_count
                picked = picked[:-reserve_count]
        if not picked:
            warnings.append("No public excerpts are available in this batch. Saved interests may still support original project ideas.")
        from tide.recommendation.quality.preference_policy import collect
        preference_policy = collect(context_sources_all, store.settings_directory, cfg)
        batch = {'id': batch_id, 'createdAt': datetime.now(timezone.utc).isoformat(), 'project': str(project),
                 'cacheScope': batch_scope, 'baseScope': base_scope,
                 'limit': limit, 'mode': mode, 'sessions': sessions, 'materials': picked, 'poolOwner':batch_id,
                 'sessionCoverage': coverage, 'sessionAnalysis': understanding_report, 'preferencePolicy': preference_policy,
                 'materialQualityDecisions': quality_decisions,
                 **({'qualityViolations': quality_violations} if quality_violations else {}),
                 **({'saturatedTopics': stock_saturated} if stock_saturated else {}),
                 'screenedMaterialIds': [r['id'] for r in quality_decisions if r['verdict'] in ('low_value','insufficient_evidence','unreviewed')],
                 'understanding': product, 'supply': {'partialReadyCache': used_ready_cache and len(picked) < limit, 'partialDiscoveryReady': partial_discovery_ready and len(picked) < limit, 'sampled': sampled_count, 'qualified': len(picked), 'deferred': deferred_count, 'searchRetryAt':search_retry_at, 'tried': len(set(exclude_material_ids)),
                     'cached': len(supplied), 'understandingPending': coverage['chunks']-coverage['analyzed']},
                 'sessionSelectionRestarted': selection_restarted,
                 'taskPolicyVersion': TASK_POLICY_VERSION}
        store.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        write_json(store.directory/'batches'/(batch_id+'.json'), batch)
        # Only disposable preparation envelopes, never saved recommendations or source files.
        batches = sorted((store.directory/'batches').glob('batch-*.json'), key=lambda p: p.stat().st_mtime, reverse=True)
        for path in batches[30:]:
            if BATCH_ID.fullmatch(path.stem): path.unlink(missing_ok=True)
        from tide.sources.material_quality import excerpt
        # Always retain prior hands-on build cards alongside the last 30 recent cards
        # so dedicated mode=tasks shards never forget earlier builds once stock exceeds 30.
        recent_past = list(reversed(records[-30:]))
        recent_past_ids = {t.get('id') for t in recent_past if t.get('id')}
        earlier_tasks = [t for t in reversed(records[:-30]) if t.get('task') and t.get('id') not in recent_past_ids][:24]
        past_rows = []
        for t in [*recent_past, *earlier_tasks]:
            row = {k: t.get(k, '') for k in ('id', 'title', 'direction', 'feedback', 'outcome', 'deferred')}
            if t.get('task'):
                row['kind'] = 'task'
            if isinstance(t.get('editorialReview'), dict):
                for k in ('topic', 'concept'):
                    if t['editorialReview'].get(k):
                        row[k] = t['editorialReview'][k]
            past_rows.append(row)
        return {**batch, 'materials': [{**m, 'text': excerpt(m)} for m in picked],
                'past': past_rows, 'warnings': warnings,
                'taskRules': TASK_RULES,
                'next': 'Select topics with the current assistant, then validate and save with publish. No additional model or task execution was started.'}
    except BaseException:
        if reserve_inputs and picked:
            try:
                from tide.recommendation.generation.material_pool import MaterialPool
                MaterialPool(store.settings_directory).finish(picked, batch_id, failed=True)
            except Exception:
                pass
        raise
    finally:
        if early_explore_executor is not None:
            early_explore_executor.shutdown(wait=False)
