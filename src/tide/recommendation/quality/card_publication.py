"""Local validation and atomic publication of a prepared evidence envelope."""
import time
from datetime import datetime, timezone
from tide.core.feed_policy import BATCH_ID
from tide.core.settings import SettingsStore, read_json, write_json
from tide.core.ledger import state_lock
from tide.recommendation.reading.small_tasks import validate_task
from tide.recommendation.rules.candidate_rules import rank_candidates
from tide.recommendation.reading.card_presentation import card_display, recommendation_class

def publish(store, batch_id, raw, preference_policy=None, preference_assessments=None, evidence_assessments=None, require_reviews=False):
    if not BATCH_ID.fullmatch(batch_id): raise ValueError('Invalid batch ID.')
    batch = read_json(store.directory/'batches'/(batch_id+'.json'), None)
    if not isinstance(batch, dict): raise ValueError('Preparation record not found. Run prepare again.')
    if not isinstance(raw, dict) or not isinstance(raw.get('candidates'), list):
        raise ValueError('Input requires a candidates array.')
    raw = {**raw, 'candidates': raw['candidates'][:40]}
    from tide.recommendation.quality.preference_policy import seal, digest, current_policy, refresh, content, compatible, card_excluded
    from tide.core.reading_policy import VALUE_BASES, VERSION as EDITORIAL_VERSION
    if preference_policy is None:
        cfg=SettingsStore(store.settings_directory).get()
        preference_policy=refresh(store,batch['cacheScope'],batch['sessions'],cfg,None,batch.get('requestCriteria',{}))
    assessments = preference_assessments or {}
    req_criteria = batch.get('requestCriteria') or {}
    req_types = req_criteria.get('types')
    allow_tasks = req_types is None or 'artifact' in req_types
    allow_knowledge = req_types is None or 'knowledge' in req_types
    clean, keys, scores, rejected = [], [], {}, {}
    for value in raw['candidates']:
        if not isinstance(value, dict): continue
        is_task = value.get('task') is not None
        if batch['mode'] == 'tasks' and not is_task or batch['mode'] == 'learn' and is_task:
            rejected['wrong_mode'] = rejected.get('wrong_mode', 0)+1
            continue
        if (is_task and not allow_tasks) or (not is_task and not allow_knowledge):
            rejected['wrong_type'] = rejected.get('wrong_type', 0)+1
            continue
        if require_reviews:
            editorial = value.get('editorialReview')
            if (not isinstance(editorial, dict)
                    or editorial.get('version') != EDITORIAL_VERSION
                    or editorial.get('priority') not in ('standout', 'useful')
                    or editorial.get('valueBasis') not in VALUE_BASES
                    or editorial.get('valueBasis') == 'routine_detail'
                    or not isinstance(editorial.get('topic'), str) or not editorial['topic'].strip()
                    or not isinstance(editorial.get('concept'), str) or not editorial['concept'].strip()):
                rejected['unreviewed_editorial'] = rejected.get('unreviewed_editorial', 0) + 1
                continue
        key = digest(value)
        if require_reviews and value.get('task') is None:
            if not (value.get('externalReferences') or value.get('webReferences')) or key not in (evidence_assessments or {}):
                rejected['unreviewed_evidence'] = rejected.get('unreviewed_evidence', 0) + 1
                continue
        assessment = assessments.get(key)
        if assessment and assessment.get('blocked'):
            rejected['preference_conflict'] = rejected.get('preference_conflict', 0)+1
            continue
        if assessment: scores[len(clean)] = assessment['score']
        keys.append(key)
        clean.append(value)
    with state_lock(store.directory):
        state = store.state()
        cards = state['cards']
        configured_prefs = SettingsStore(store.settings_directory).get()['recommendationPreferences']
        active_policy = current_policy(state, batch.get('cacheScope'), configured_prefs)
        if active_policy and not compatible(preference_policy, active_policy):
            from tide.recommendation.quality.preference_policy import PolicyChanged
            raise PolicyChanged('The preference version changed before publication; candidates were not saved.')
        if batch.get('jobId') and not any(j.get('id') == batch['jobId'] and j.get('status') == 'running'
                                         for j in state.get('jobs', {}).values()):
            raise ValueError('The preparation job is no longer valid. Results were not added to stock.')
        previous = [t for t in cards if t.get('batchId') == batch_id]
        if previous:
            return {'cards': previous, 'reused': True, 'rejections': {}}
        if preference_policy:
            batch['preferencePolicy'] = preference_policy
            batch['preferenceChecks'] = [{'title': c.get('title'), 'assessment': assessments.get(digest(c))}
                                         for c in raw['candidates'] if isinstance(c, dict)]
            write_json(store.directory/'batches'/(batch_id+'.json'), batch)
        diagnostics, indices = {}, {}
        understanding_obj = batch.get('understanding') if isinstance(batch.get('understanding'), dict) else {}
        known_understanding = list(understanding_obj.get('items', []))
        synth_obj = understanding_obj.get('synthesis') if isinstance(understanding_obj.get('synthesis'), dict) else {}
        for synth_group in ('themes', 'workflows', 'activeProjects'):
            for row in synth_obj.get(synth_group) or ():
                if isinstance(row, dict) and isinstance(row.get('id'), str) and row['id']:
                    known_understanding.append({'id': row['id']})
        ranked = rank_candidates({'candidates': clean}, batch['sessions'], store.past(cards), limit=max(batch['limit'], len(clean)),
                                 materials=batch['materials'], require_external_links=True, diagnostics=diagnostics,
                                 preference_scores=scores, input_indices=indices,
                                 understanding=known_understanding)
        accepted = []
        criteria_outer = batch.get('requestCriteria') or {}
        now_pub = time.time()
        explicit_topic_req = bool(criteria_outer.get('topics'))
        target_lang = criteria_outer.get('language') or 'zh-CN'
        from tide.recommendation.rules.diversity import (
            TOPIC_STOCK_CAP, TOPIC_FAMILY_CAP, topic_key, topic_family,
            ready_topic_counts as _ready_topic_counts,
            ready_topic_family_counts as _ready_topic_family_counts,
        )
        ready_topic_counts = _ready_topic_counts(
            cards, cache_scope=batch.get('cacheScope'), language=target_lang, now=now_pub,
        )
        ready_family_counts = _ready_topic_family_counts(
            cards, cache_scope=batch.get('cacheScope'), language=target_lang, now=now_pub,
        )
        from tide.sources.skill_discovery import installed_skill_names, is_skill_installed
        installed_skills = installed_skill_names(criteria_outer.get('project') or batch.get('project'))
        for topic in ranked:
            if len(accepted) >= batch['limit']:
                break
            # Titles identify final cards, but assessments and task fields belong
            # to the exact candidate that survived validation and deduplication.
            index = indices[topic['id']]
            value, key = clean[index], keys[index]
            ed_topic_key = ''
            ed_family_key = ''
            if value.get('editorialReview'):
                from tide.recommendation.quality.editorial import same_concept
                topic['editorialReview'] = value['editorialReview']
                if any(same_concept(topic, old) for old in [*cards, *accepted]):
                    rejected['duplicate_concept'] = rejected.get('duplicate_concept', 0)+1
                    continue
                ed_topic_key = topic_key(value['editorialReview'].get('topic'))
                ed_family_key = topic_family(value['editorialReview'].get('topic'))
                if not explicit_topic_req and (
                    (ed_topic_key and ready_topic_counts.get(ed_topic_key, 0) >= TOPIC_STOCK_CAP)
                    or (ed_family_key and ready_family_counts.get(ed_family_key, 0) >= TOPIC_FAMILY_CAP)
                ):
                    rejected['duplicate_topic_stock'] = rejected.get('duplicate_topic_stock', 0) + 1
                    continue
            criteria = criteria_outer
            if card_excluded(topic, criteria, configured_prefs):
                rejected['preference_conflict'] = rejected.get('preference_conflict', 0)+1
                continue
            if value.get('task') is not None:
                task = validate_task(
                    value['task'], topic['references'], topic['externalReferences'], batch['sessions'],
                    language=criteria.get('language') or 'zh-CN',
                )
                if task is None:
                    rejected['invalid_task'] = rejected.get('invalid_task', 0)+1
                    continue
                topic['task'] = task
                topic['taskPolicyVersion'] = batch.get('taskPolicyVersion', 0)
            hours = value.get('expiresInHours', 240)
            if type(hours) is float and hours.is_integer():
                hours = int(hours)
            lifetime = min(336, max(1, hours)) if type(hours) is int else 240
            topic.update(batchId=batch_id, createdAt=datetime.now(timezone.utc).isoformat(),
                         cacheScope=batch.get('cacheScope'), validUntil=time.time()+lifetime*3600)
            session_map = {s['id']: s for s in batch['sessions']}
            topic['contextDependencies'] = {r['session_id']: session_map[r['session_id']].get('contextVersion')
                                            for r in topic.get('references', []) if r['session_id'] in session_map}
            topic['understandingVersion'] = batch.get('understanding', {}).get('version')
            material_by_id = {m['id']: m for m in batch['materials']}
            from tide.sources.provenance import methods, VERSION
            from tide.sources.source_identity import (
                explicit_cjk_request, explicit_howto_request, explicit_skill_request,
                is_cjk_card_prose, is_cjk_material, is_skill_recommendation, low_quality_source_reason,
            )
            if (criteria.get('language') or 'zh-CN') == 'en' and not explicit_cjk_request(criteria):
                if is_cjk_card_prose(topic) or any(
                    not r.get('seed')
                    and methods(material_by_id.get(r.get('web_id'), r)) != ['supplied']
                    and is_cjk_material(r)
                    for r in topic.get('externalReferences', [])
                ):
                    rejected['source_language_mismatch'] = rejected.get('source_language_mismatch', 0) + 1
                    continue
            if value.get('task') is None and not explicit_howto_request(criteria) and any(
                not r.get('seed')
                and methods(material_by_id.get(r.get('web_id'), r)) != ['supplied']
                and low_quality_source_reason(r)
                for r in topic.get('externalReferences', [])
            ):
                rejected['low_quality_source'] = rejected.get('low_quality_source', 0) + 1
                continue
            skill_mat = next(
                (material_by_id[r['web_id']] for r in topic.get('externalReferences', [])
                 if r.get('web_id') in material_by_id and is_skill_recommendation(material_by_id[r['web_id']])),
                None,
            )
            if skill_mat is not None or is_skill_recommendation(topic):
                raw_meta = (skill_mat.get('skillMeta') if isinstance(skill_mat, dict) and isinstance(skill_mat.get('skillMeta'), dict) else topic.get('skillMeta')) or {}
                tail_slug = str(raw_meta.get('id') or '').rsplit('/', 1)[-1]
                if (is_skill_installed(raw_meta.get('name', ''), raw_meta.get('skillId', '') or tail_slug, raw_meta.get('source', ''), installed_skills)
                        or (tail_slug and is_skill_installed(tail_slug, '', '', installed_skills))):
                    rejected['already_installed_skill'] = rejected.get('already_installed_skill', 0) + 1
                    continue
                if not explicit_skill_request(criteria) and any(is_skill_recommendation(prev) for prev in accepted):
                    rejected['skill_quota'] = rejected.get('skill_quota', 0) + 1
                    continue
                topic['isSkillRecommendation'] = True
                if skill_mat is not None and isinstance(skill_mat.get('skillMeta'), dict):
                    topic['skillMeta'] = dict(skill_mat['skillMeta'])
                if card_excluded(topic, criteria, configured_prefs):
                    rejected['preference_conflict'] = rejected.get('preference_conflict', 0)+1
                    continue
            topic['acquisition'] = sorted({method for r in topic.get('externalReferences', [])
                for method in methods(material_by_id.get(r['web_id'], {}))})
            topic['sourcePolicyVersion'] = VERSION
            topic['recommendationClass'] = recommendation_class(topic)
            topic['language'] = criteria.get('language') or 'zh-CN'
            topic['requestCriteria'] = criteria
            topic['baseScope'] = batch.get('baseScope', batch.get('cacheScope'))
            topic['generationPolicy']={'version':preference_policy['version'], 'configKey':preference_policy.get('configKey'), 'contentKey':digest(content(topic))}
            if key in assessments: seal(topic, assessments[key])
            if key in (evidence_assessments or {}):
                from tide.recommendation.quality.evidence_quality import content_key
                topic['evidenceSupport'] = {**evidence_assessments[key], 'contentKey': content_key(topic)}
            topic['presentation'] = card_display(topic)
            accepted.append(topic)
            if ed_topic_key:
                ready_topic_counts[ed_topic_key] = ready_topic_counts.get(ed_topic_key, 0) + 1
            if ed_family_key:
                ready_family_counts[ed_family_key] = ready_family_counts.get(ed_family_key, 0) + 1
        if not accepted:
            return {'cards': [], 'rejections': {**diagnostics.get('rejections', {}), **rejected},
                    'message': 'No candidates passed validation. Do not display or execute rejected candidates.'}
        cards += accepted
        state['cards'] = cards
        # Publication and its receipt must commit together. A worker may exit
        # before returning this batch or recording optional activity events.
        job = next((j for j in state.get('jobs', {}).values()
                    if j.get('id') == batch.get('jobId')), None)
        if job is not None:
            from tide.core.job_state import published_count
            job['published'] = published_count(job) + len(accepted)
            elapsed = round(max(0, time.time()-job.get('startedAt', job['createdAt'])), 3)
            job.setdefault('firstPublishedSeconds', elapsed)
            if job['published'] >= job.get('request', {}).get('count', 5):
                job.setdefault('batchPublishedSeconds', elapsed)
        store.save(state)
    try:
        from tide.sources.source_stats import SourceStats
        materials={m['id']:m for m in batch['materials']}
        SourceStats(store.settings_directory).record(materials,{
            'pool':list(materials),'planned':list(materials),
            'accepted':[r['web_id'] for c in accepted for r in c.get('externalReferences',[])]})
    except (OSError,ValueError): pass  # Metrics must not undo a committed publication.
    return {'cards': accepted, 'rejections': {**diagnostics.get('rejections', {}), **rejected}}
