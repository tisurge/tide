"""Persistent local sampling: unused is not rejected, and failures release leases."""
import hashlib
import json
import math
import re
import time
from collections import Counter

from tide.core.settings import file_lock, read_json, write_json
from tide.core.text import lexical_tokens as tokens, tokens as title_tokens
from tide.recommendation.rules.diversity import publisher
from tide.sources.provenance import article_key

VERSION = 1


def fingerprint(item):
    return hashlib.sha256(json.dumps([VERSION, item.get('title'), item.get('text')],
                                    ensure_ascii=False).encode()).hexdigest()


def interest_terms(context):
    """Reuse bilingual aliases from understanding; no extra translation call."""
    from tide.sources.social_discovery import is_generic_phrase
    from tide.sessions.user_understanding import search_eligible
    interests = []
    for row in context:
        if row.get('kind') and not search_eligible(row):
            continue
        words = row.get('keywords') or row.get('understanding', {}).get('keywords', [])
        if not words:
            words = [row.get('subject') or row.get('title', '')]
        specific_words = [w for w in words if not is_generic_phrase(w)]
        chosen_words = specific_words or [w for w in words if isinstance(w, str) and w.strip()]
        phrases = []
        for word in chosen_words:
            ts = tokens(word)
            variants = [
                part for part in (
                    {t for t in ts if re.search(r'[\u4e00-\u9fff]', t)},
                    {t for t in ts if not re.search(r'[\u4e00-\u9fff]', t)},
                ) if part
            ]
            if variants:
                phrases.append(variants)
        if phrases:
            interests.append(phrases)
    return interests


def relevance(item, interests):
    return max(affinities(item, interests), default=0)


def affinities(item, interests):
    quality = item.get('materialQuality') or {}
    quality_text = ' '.join(str(quality.get(k, '')) for k in ('topic', 'entity', 'concept', 'finding', 'readerQuestion')) if isinstance(quality, dict) else ''
    words = tokens(item.get('title', '') + ' ' + item.get('text', '')[:1800] + ' ' + quality_text)
    return [
        sum(max(len(words & alias) / len(alias) for alias in phrase) for phrase in interest) / len(interest)
        for interest in interests
    ]


class MaterialPool:
    def __init__(self, directory):
        self.directory = directory
        self.path = directory / 'material-pool.json'

    def take(self, items, past, context, owner, limit, now=None, reserve=True, exclude_ids=(), prefer_ready_subscriptions=False,
             *, explicit_topic=False, cache_scope=None, target_language=None, topic_cap=2, allow_multiple_skills=False):
        from tide.recommendation.quality.editorial import same_concept
        from tide.recommendation.rules.diversity import (
            TOPIC_FAMILY_CAP, ready_topic_counts, ready_topic_family_counts,
            topic_family, topic_key, topic_matches_saturated,
        )
        from tide.sessions.user_understanding import relevance as interest_relevance
        from tide.sources.material_quality import qualified, same_question
        from tide.sources.provenance import merge_materials, methods, pure_subscription, subscription_allowance
        from tide.sources.source_identity import SKILL_DELIVERY_WINDOW, is_paper_item, is_skill_recommendation

        now = time.time() if now is None else now
        used = {article_key(r['url']) for c in past for r in c.get('externalReferences', []) if r.get('url')}
        weighted, interest_ids = [], []
        for row in context:
            support = max(1, int(row.get('supportCount', 1) or 1))
            recurrence = 1.0 + (0.35 * min(1.0, math.log2(support) / 4.0) if support >= 2 else 0.0)
            weight = (.2 + .8 * interest_relevance(row, now)) * recurrence
            if row.get('synthesized'):
                group_id = str(row.get('id') or '') or hashlib.sha256(str(row.get('subject', '')).encode()).hexdigest()[:16]
                raw_terms = [*(row.get('keywords') or ()), row.get('subject', '')]
                for term in dict.fromkeys(str(t).strip() for t in raw_terms if isinstance(t, str) and str(t).strip()):
                    for interest in interest_terms([{'keywords': [term]}]):
                        weighted.append((interest, weight))
                        interest_ids.append(group_id)
                continue
            for interest in interest_terms([row]):
                weighted.append((interest, weight))
                interest_ids.append(
                    hashlib.sha256(json.dumps([[sorted(alias) for alias in phrase] for phrase in interest]).encode()).hexdigest()[:16]
                )
        interests = [interest for interest, _ in weighted]
        recent = Counter(publisher(r) for c in past[:24] for r in c.get('externalReferences', []) if publisher(r))
        context_key = hashlib.sha256(json.dumps(
            [{k: s.get(k) for k in ('kind', 'subject', 'text', 'keywords', 'title', 'understanding', 'searchEligible')} for s in context],
            sort_keys=True, ensure_ascii=False,
        ).encode()).hexdigest()

        with file_lock(self.directory, '.material-pool.lock'):
            state = read_json(self.path, {})
            unique = {}
            ready_knowledge = [
                c for c in past
                if isinstance(c, dict) and not c.get('deliveredAt') and not c.get('task')
                and c.get('validUntil', 0) > now and not c.get('feedback') and not c.get('outcome')
                and (cache_scope is None or c.get('cacheScope') == cache_scope)
                and (target_language is None or c.get('language', 'zh-CN') == target_language)
            ]
            subscription_stock = sum(
                pure_subscription(c) for c in past
                if not c.get('deliveredAt') and c.get('validUntil', 0) > now and not c.get('feedback')
                and (cache_scope is None or c.get('cacheScope') == cache_scope)
                and (target_language is None or c.get('language', 'zh-CN') == target_language)
            )
            subscription_leases = sum(row.get('subscription', False) for row in state.values() if row.get('leaseUntil', 0) > now)
            total_sub_window = max(limit, len(ready_knowledge) + limit)
            subscription_budget = min(limit, max(0, max(1, subscription_allowance(total_sub_window)) - subscription_stock - subscription_leases))
            skill_stock = sum(1 for c in ready_knowledge if is_skill_recommendation(c))
            skill_leases = sum(row.get('isSkill', False) for row in state.values() if row.get('leaseUntil', 0) > now)
            skill_cap = limit if allow_multiple_skills else max(
                0,
                max(1, (len(ready_knowledge) + limit) // SKILL_DELIVERY_WINDOW) - skill_stock - skill_leases,
            )
            for item in merge_materials(items):
                if not item.get('id') or not item.get('text') or not item.get('url') or item['id'] in exclude_ids:
                    continue
                key = article_key(item['url'])
                if key in used:
                    continue
                digest = fingerprint(item)
                row = state.get(key, {})
                if row.get('leaseUntil', 0) > now or row.get('status') == 'used':
                    continue
                if row.get('fingerprint') != digest:
                    row = {}
                if row.get('status') == 'awaiting_evidence' and row.get('retryAfter', 0) > now:
                    continue
                rejected_ctx = row.get('rejectedContext') or row.get('context')
                if row.get('status') == 'rejected' and (row.get('reason') != 'unrelated' or rejected_ctx == context_key):
                    continue
                candidate = {**item, 'poolKey': key, 'poolFingerprint': digest, 'poolContext': context_key}
                unique.setdefault(key, (candidate, row))

            selected, domains = [], Counter(
                row['publisher'] for row in state.values()
                if row.get('publisher') and row.get('leaseUntil', 0) > now
            )
            relevance_scores, topics = {}, {}
            for key, pair in unique.items():
                scores = [s * weight for s, (_, weight) in zip(affinities(pair[0], interests), weighted)]
                relevance_scores[key] = max(scores, default=0)
                topics[key] = interest_ids[scores.index(max(scores))] if any(scores) else ''
            if prefer_ready_subscriptions and interests:
                unique = {
                    key: pair for key, pair in unique.items()
                    if methods(pair[0]) != ['subscription'] or relevance_scores[key] > 0
                }
            topic_counts = Counter(
                row['interest'] for row in state.values()
                if row.get('interest') and row.get('leaseUntil', 0) > now
            )
            stock_topic_counts = (
                Counter() if (explicit_topic or not topic_cap)
                else ready_topic_counts(past, cache_scope=cache_scope, language=target_language, now=now)
            )
            stock_family_counts = (
                Counter() if (explicit_topic or not topic_cap)
                else ready_topic_family_counts(past, cache_scope=cache_scope, language=target_language, now=now)
            )
            other_leased_topic_counts = Counter(
                row['qualityTopic'] for row in state.values()
                if row.get('qualityTopic') and row.get('leaseUntil', 0) > now and row.get('owner') != owner
            )
            other_leased_family_counts = Counter(
                topic_family(row['qualityTopic']) for row in state.values()
                if row.get('qualityTopic') and row.get('leaseUntil', 0) > now and row.get('owner') != owner and topic_family(row['qualityTopic'])
            )
            batch_topic_counts = Counter()
            batch_family_counts = Counter()
            saturated_stock_set = {t for t, c in stock_topic_counts.items() if c >= topic_cap}
            saturated_family_set = {f for f, c in stock_family_counts.items() if c >= TOPIC_FAMILY_CAP}
            saturated_text_set = saturated_stock_set | saturated_family_set

            def _item_topic_saturated(item, row=None):
                if explicit_topic or not topic_cap or methods(item) == ['supplied']:
                    return False
                mq_topic = topic_key((item.get('materialQuality') or {}).get('topic')) or (
                    topic_key((row or {}).get('qualityTopic')) if isinstance(row, dict) else ''
                )
                if not mq_topic:
                    return False
                if stock_topic_counts.get(mq_topic, 0) + other_leased_topic_counts.get(mq_topic, 0) >= topic_cap:
                    return True
                mq_fam = topic_family(mq_topic)
                if mq_fam and stock_family_counts.get(mq_fam, 0) + other_leased_family_counts.get(mq_fam, 0) >= TOPIC_FAMILY_CAP:
                    return True
                return topic_matches_saturated(mq_topic, saturated_stock_set)

            ready_paper_ratio = (
                sum(1 for c in ready_knowledge if is_paper_item(c)) / len(ready_knowledge)
                if len(ready_knowledge) >= 6 else 0.0
            )
            paper_heavy = ready_paper_ratio >= 0.25
            has_non_paper = any(
                not is_paper_item(item)
                and (methods(item) != ['subscription'] or subscription_budget > 0)
                and not _item_topic_saturated(item, _row)
                for item, _row in unique.values()
            )
            if ready_paper_ratio >= 0.32 and has_non_paper:
                paper_cap = 0
            elif paper_heavy:
                paper_cap = max(1, limit // 5)
            else:
                paper_cap = max(1, (limit + 2) // 3)
            paper_selected = 0
            skill_selected = 0
            title_tok_cache = {k: title_tokens(pair[0].get('title', '')) for k, pair in unique.items()}
            selected_title_toks = []

            def _near_duplicate_title(toks):
                if len(toks) < 4:
                    return False
                for prev in selected_title_toks:
                    if len(prev) < 4:
                        continue
                    overlap = len(toks & prev)
                    if overlap >= 4 and overlap / min(len(toks), len(prev)) >= 0.72:
                        return True
                return False

            while unique and len(selected) < limit:
                eligible = [
                    key for key, (item, row) in unique.items()
                    if (methods(item) != ['subscription'] or subscription_budget > 0)
                    and (methods(item) == ['supplied'] or not is_paper_item(item) or paper_selected < paper_cap)
                    and (allow_multiple_skills or methods(item) == ['supplied'] or not is_skill_recommendation(item) or skill_selected < skill_cap)
                    and not _item_topic_saturated(item, row)
                ]
                if not eligible and not selected:
                    eligible = [
                        key for key, (item, row) in unique.items()
                        if (methods(item) != ['subscription'] or subscription_budget > 0)
                        and (allow_multiple_skills or methods(item) == ['supplied'] or not is_skill_recommendation(item) or skill_selected < skill_cap)
                        and not _item_topic_saturated(item, row)
                    ]
                if not eligible:
                    break
                need_subscription_seed = (
                    subscription_budget > 0
                    and subscription_stock == 0
                    and not any(methods(m) == ['subscription'] for m in selected)
                    and len(selected) >= max(1, limit - subscription_budget)
                )
                if need_subscription_seed:
                    sub_eligible = [
                        k for k in eligible
                        if methods(unique[k][0]) == ['subscription']
                        and (not interests or relevance_scores[k] > 0)
                    ]
                    if sub_eligible:
                        eligible = sub_eligible

                def score(pair):
                    item, row = pair
                    source = publisher(item)
                    quality = item.get('materialQuality') or {}
                    basis_bonus = .04 if quality.get('valueBasis') in ('discovery', 'explanation', 'industrial_lesson') else 0
                    value = ((.32 if quality.get('priority') == 'standout' else .15) + basis_bonus) if qualified(item) else 0
                    repeated = sum(same_question(quality, m.get('materialQuality') or {}) for m in selected)
                    repeated += .25 * min(4, sum(same_question(quality, c.get('editorialReview') or {}) for c in past[:24]))
                    concept_repeat = (
                        any(same_concept({'editorialReview': quality}, {'editorialReview': m.get('materialQuality') or {}}) for m in selected)
                        or any(same_concept({'editorialReview': quality}, c) for c in past[:48])
                    )
                    interest_fit = relevance_scores[item['poolKey']] / (1 + .35 * topic_counts[topics[item['poolKey']]])
                    if prefer_ready_subscriptions and methods(item) == ['subscription']:
                        interest_fit *= 1.25
                    item_is_paper = is_paper_item(item) and methods(item) != ['supplied']
                    paper_fatigue = ((.35 if paper_heavy else 0.0) + .22 * paper_selected) if item_is_paper else 0.0
                    under_paper_cap = not (item_is_paper and paper_selected >= paper_cap)
                    mq_topic_here = topic_key(quality.get('topic')) or topic_key(row.get('qualityTopic'))
                    mq_fam_here = topic_family(mq_topic_here) if mq_topic_here else ''
                    batch_topic_over = (
                        not explicit_topic and bool(topic_cap) and bool(mq_topic_here)
                        and methods(item) != ['supplied']
                        and (
                            stock_topic_counts.get(mq_topic_here, 0) + other_leased_topic_counts.get(mq_topic_here, 0) + batch_topic_counts.get(mq_topic_here, 0) >= topic_cap
                            or (bool(mq_fam_here) and stock_family_counts.get(mq_fam_here, 0) + other_leased_family_counts.get(mq_fam_here, 0) + batch_family_counts.get(mq_fam_here, 0) >= TOPIC_FAMILY_CAP)
                        )
                    )
                    unscreened_saturated = (
                        not explicit_topic and bool(saturated_text_set)
                        and methods(item) != ['supplied']
                        and not mq_topic_here
                        and topic_matches_saturated(f"{item.get('title', '')} {item.get('text', '')[:300]}", saturated_text_set)
                    )
                    saturated_penalty = .75 if (unscreened_saturated or batch_topic_over) else 0.0
                    dup_title = methods(item) != ['supplied'] and _near_duplicate_title(title_tok_cache[item['poolKey']])
                    return (
                        row.get('retryAfter', 0) <= now,
                        under_paper_cap,
                        not batch_topic_over,
                        not dup_title,
                        interest_fit - .35 * domains[source] - paper_fatigue - saturated_penalty - (.85 if dup_title else 0.0)
                        - .05 * min(5, recent[source]) - .1 * min(6, row.get('attempts', 0)) + value - .4 * repeated - (.6 if concept_repeat else 0),
                        -row.get('at', 0),
                    )

                key = max(eligible, key=lambda k: score(unique[k]))
                item, row = unique.pop(key)
                subscription = methods(item) == ['subscription']
                is_skill = is_skill_recommendation(item)
                subscription_budget -= int(subscription)
                paper_selected += int(is_paper_item(item))
                skill_selected += int(is_skill)
                if topics[key]:
                    topic_counts[topics[key]] += 1
                mq_topic = topic_key((item.get('materialQuality') or {}).get('topic')) or topic_key(row.get('qualityTopic'))
                if mq_topic:
                    batch_topic_counts[mq_topic] += 1
                    mq_fam = topic_family(mq_topic)
                    if mq_fam:
                        batch_family_counts[mq_fam] += 1
                selected.append(item)
                domains[publisher(item)] += 1
                selected_title_toks.append(title_tok_cache[key])
                if reserve:
                    state[key] = {
                        **row, 'fingerprint': item['poolFingerprint'], 'context': context_key,
                        'publisher': publisher(item), 'interest': topics[key], 'qualityTopic': mq_topic,
                        'subscription': subscription, 'isSkill': is_skill, 'owner': owner,
                        'leaseUntil': now + 600, 'at': now,
                    }
            if reserve and selected:
                if len(state) > 6000:
                    state = dict(sorted(
                        state.items(),
                        key=lambda p: (
                            p[1].get('leaseUntil', 0) > now or p[1].get('status') in ('used', 'rejected'),
                            p[1].get('at', 0),
                        ),
                    )[-6000:])
                write_json(self.path, state)
        return selected

    def finish(self, items, owner, used=(), rejected=(), failed=False, retry_at=None):
        if not owner:
            return
        from tide.recommendation.rules.diversity import topic_key
        used = set(used)
        verdicts = {
            r.get('id'): r.get('reason')
            for r in rejected
            if isinstance(r, dict) and r.get('reason') in ('promotion', 'insufficient', 'unrelated', 'no_substance')
        }
        with file_lock(self.directory, '.material-pool.lock'):
            state = read_json(self.path, {})
            for item in items:
                key = item.get('poolKey')
                row = state.get(key, {})
                if row.get('owner') != owner or row.get('fingerprint') != item.get('poolFingerprint'):
                    continue
                row.pop('owner', None)
                row.pop('leaseUntil', None)
                mq_topic = topic_key((item.get('materialQuality') or {}).get('topic'))
                if mq_topic:
                    row['qualityTopic'] = mq_topic
                row['at'] = time.time()
                if failed:
                    continue
                row['attempts'] = row.get('attempts', 0) + 1
                if item['id'] in used:
                    row['status'] = 'used'
                elif verdicts.get(item['id']) == 'insufficient' and item['id'] in (retry_at or {}):
                    row.update(status='awaiting_evidence', retryAfter=retry_at[item['id']])
                elif item['id'] in verdicts:
                    row.update(status='rejected', reason=verdicts[item['id']], context=item['poolContext'], rejectedContext=item['poolContext'])
                else:
                    row.update(status='unused', retryAfter=time.time() + 3600)
            write_json(self.path, state)
