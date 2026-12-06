"""Persisted, scope-specific interests and needs shared by sourcing and writing.

This is a local projection of saved observations, not another model stage.
Source IDs remain internal provenance; recommendations need no session pairing.
"""
import hashlib
import time
import json
from datetime import datetime, timezone
from tide.core.settings import file_lock, read_json, write_json


def digest(value):
    """Local copy so warm delivery can score interests without loading session_context."""
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def build(memory, sources, settings, scope):
    from tide.sessions.session_context import identify
    from tide.sessions.session_scope import canonical_project
    memory.reuse_legacy_analysis(settings)
    rows, private_terms, support = {}, set(), {}
    with memory.db() as db:
        work = {}
        for key, raw in db.execute('SELECT key,data FROM understood_work'):
            try:
                parsed = json.loads(raw)
            except (TypeError, ValueError):
                continue
            if isinstance(parsed, dict):
                work[key] = parsed
    namespace = memory.namespace(settings)
    identified = [s if s.get('contextVersion') else identify(s) for s in sources]
    cached_list = memory.cached_many(identified, settings)
    cov_rows = []
    for source, cached_item in zip(identified, cached_list):
        cov_rows.append(cached_item['coverage'])
        proj = canonical_project(source.get('cwd', ''), remote=bool(source.get('remote')))
        for observation in cached_item['observations']:
            if observation['kind'] == 'private_term':
                for candidate in (observation.get('subject'), observation.get('text'), *(observation.get('keywords') or ())):
                    if isinstance(candidate, str) and candidate.strip():
                        private_terms.add(candidate.strip())
                continue
            if not observation.get('current', True) or observation.get('reported'):
                continue
            action = observation.get('action')
            if action:
                work_id = digest([proj, action['subject']])[:24]
                latest = work.get(namespace+work_id, {})
                if (latest.get('status') in ('done','cancelled','superseded') and
                        action.get('status') not in ('done','cancelled','superseded')):
                    continue
            key = (observation['kind'], observation['subject'].casefold(), source.get('cwd', ''))
            evidence_key = (observation['kind'], observation['subject'].casefold())
            evidence = support.setdefault(evidence_key, set())
            # Raw messages and alternate summary exports of one conversation
            # are one supporting session, not independent corroboration.
            evidence.update((source['id'],) for e in observation['evidence']
                            if e.get('role') in ('user', 'summary'))
            at = max((e.get('timestamp', '') for e in observation['evidence']), default='')
            if not at and not observation.get('derivedFromMemory'):
                at = source.get('updated', '')
            row = {**observation, 'id': digest(key)[:24], 'sessionId': source['id'],
                   'project': source.get('cwd', ''), 'updated': at}
            prev = rows.get(key)
            if prev is None:
                rows[key] = row
            elif (at, row['position']) > (prev['updated'], prev['position']):
                # Do not let a newer operational check erase an earlier verified learning plan on the same subject.
                if prev.get('searchEligible') and not row.get('searchEligible'):
                    row = {
                        **row,
                        'searchEligible': True,
                        'learningIntent': prev.get('learningIntent', row.get('learningIntent')),
                        'searchPlan': row.get('searchPlan') or prev.get('searchPlan'),
                        'searchQueries': row.get('searchQueries') or prev.get('searchQueries', []),
                    }
                rows[key] = row
    items = sorted(rows.values(), key=lambda o: (o['updated'], o['position']), reverse=True)
    for row in items:
        row['supportCount'] = max(1, len(support[(row['kind'], row['subject'].casefold())]))
    if len(items) > 600:
        prefs = [o for o in items if o.get('kind') == 'preference']
        others = [o for o in items if o.get('kind') != 'preference']
        others.sort(key=lambda o: (relevance(o), o.get('updated', '')), reverse=True)
        items = prefs + others[:max(0, 600 - len(prefs))]
    coverage = {
        'sessions': len(cov_rows),
        'chunks': sum(r['chunks'] for r in cov_rows),
        'analyzed': sum(r['analyzed'] for r in cov_rows),
        'completeSessions': sum(r['complete'] for r in cov_rows),
    }
    result = {'version': digest(items), 'updatedAt': time.time(), 'items': items,
              'privateTerms': sorted(private_terms), 'coverage': coverage}
    directory = memory.directory.parent
    with file_lock(directory, '.understanding.lock'):
        state = read_json(directory/'user-understanding.json', {})
        state[scope] = result
        write_json(directory/'user-understanding.json', state)
    return result


def search_eligible(observation):
    # Older products lack this distinction. Only an explicit interest is safe
    # to reuse as search demand; keep all other observations for work context.
    return (observation.get('searchEligible', observation['kind'] == 'interest') is True
            and observation['kind'] in ('interest', 'question', 'goal', 'topic')
            and (observation['kind'] == 'interest' or relevance(observation) >= .5)
            and observation.get('learningIntent', 'curiosity' if observation['kind']=='interest' else 'none') in ('curiosity','research'))


def relevance(observation, now=None):
    """Local freshness and repeated-evidence weight, shared by search and delivery.

    Unknown dates are neutral, never treated as today's activity. Long-standing
    explicit interests decay more slowly than incidental work/questions. Keep
    coarse tiers so source diversity and feedback still break relevance ties.
    """
    now = time.time() if now is None else now
    try:
        stamp = datetime.fromisoformat(observation.get('updated', '').replace('Z', '+00:00'))
        if stamp.tzinfo is None: stamp = stamp.replace(tzinfo=timezone.utc)
        days = max(0, (now-stamp.timestamp())/86400)
    except (ValueError, TypeError, AttributeError, OverflowError):
        return .5
    repeated = min(4, max(1, observation.get('supportCount', 1)))
    lifetime = (90 if observation.get('kind') == 'interest' else 30) * (1+.5*(repeated-1))
    weight = 2**(-days/lifetime)
    if observation.get('kind') == 'interest' and repeated > 1: weight = max(.25, weight)
    return next((tier for tier in (1, .75, .5, .25) if weight >= tier-.125), 0)


def inputs(product, limit=60):
    """Bounded writer context, without transcripts or a requirement to cite them."""
    items = sorted(product.get('items', []), key=relevance, reverse=True)
    # Keep explicit preferences even when many other subjects are active.
    ordered = ([o for o in items if o['kind'] == 'preference']
               + [o for o in items if search_eligible(o)]
               + [o for o in items if o['kind'] != 'preference' and not search_eligible(o)])
    return [{**{k: o.get(k, '') for k in ('id', 'kind', 'subject', 'text', 'keywords', 'level', 'updated', 'learningIntent')},
             'searchEligible': search_eligible(o), 'relevance': relevance(o),
             'supportCount': o.get('supportCount', 1)} for o in ordered[:limit]]


def synthesized_interests(product, *, limit=6):
    """Project verified cross-session themes and recurring workflows as canonical interests."""
    synthesis = product.get('synthesis') if isinstance(product, dict) and isinstance(product.get('synthesis'), dict) else {}
    if not synthesis:
        return []
    activity_rank = {'high': 3, 'medium': 2, 'low': 1}
    rows, seen_terms = [], set()

    def _iso_day(day):
        text = str(day or '').strip()
        if len(text) == 10 and text[4:5] == '-' and text[7:8] == '-':
            return text + 'T00:00:00Z'
        return text

    themes = [
        th for th in (synthesis.get('themes') or [])
        if isinstance(th, dict) and int(th.get('distinctSessions') or 0) >= 2 and th.get('publicTerms')
    ]
    themes.sort(
        key=lambda th: (activity_rank.get(str(th.get('activity', '')), 1), int(th.get('distinctSessions') or 0), str(th.get('lastSeen', ''))),
        reverse=True,
    )
    for th in themes:
        terms = [str(t).strip() for t in (th.get('publicTerms') or [])
                 if isinstance(t, str) and str(t).strip() and str(t).strip().casefold() not in seen_terms][:3]
        if not terms:
            continue
        term_keys = {t.casefold() for t in terms}
        seen_terms.update(term_keys)
        rows.append({
            'id': str(th.get('id') or digest(['th', th.get('name', '')])[:20]),
            'kind': 'interest',
            'subject': str(th.get('name') or terms[0]),
            'text': str(th.get('summary') or th.get('name') or ''),
            'keywords': terms,
            'searchQueries': terms,
            'searchEligible': True,
            'learningIntent': 'research',
            'supportCount': max(2, int(th.get('distinctSessions') or 2)),
            'updated': _iso_day(th.get('lastSeen', '')),
            'synthesized': True,
            'synthesizedKind': 'theme',
            'activity': str(th.get('activity') or 'medium'),
            'coveredObservationIds': [oid for oid in (th.get('observationIds') or []) if isinstance(oid, str) and oid],
        })
        if len(rows) >= limit:
            return rows

    workflows = [
        wf for wf in (synthesis.get('workflows') or [])
        if isinstance(wf, dict) and int(wf.get('distinctSessions') or 0) >= 2
        and wf.get('cadence') != 'project_phase' and wf.get('publicTerms')
    ]
    workflows.sort(
        key=lambda wf: (int(wf.get('distinctSessions') or 0), str(wf.get('lastSeen', ''))),
        reverse=True,
    )
    for wf in workflows:
        terms = [str(t).strip() for t in (wf.get('publicTerms') or [])
                 if isinstance(t, str) and str(t).strip() and str(t).strip().casefold() not in seen_terms][:3]
        if not terms:
            continue
        seen_terms.update(t.casefold() for t in terms)
        rows.append({
            'id': str(wf.get('id') or digest(['wf', wf.get('name', '')])[:20]),
            'kind': 'interest',
            'subject': str(wf.get('name') or terms[0]),
            'text': str(wf.get('description') or wf.get('name') or ''),
            'keywords': terms,
            'searchQueries': terms,
            'searchEligible': True,
            'learningIntent': 'research',
            'supportCount': max(2, int(wf.get('distinctSessions') or 2)),
            'updated': _iso_day(wf.get('lastSeen', '')),
            'synthesized': True,
            'synthesizedKind': 'workflow',
            'activity': 'medium',
            'coveredObservationIds': [oid for oid in (wf.get('observationIds') or []) if isinstance(oid, str) and oid],
        })
        if len(rows) >= limit:
            break
    return rows


def diverse_interests(product, *, cooled_ids=(), skip_ids=()):
    from collections import Counter
    cooled_set = set(cooled_ids or ())
    skip_set = set(skip_ids or ())
    raw_eligible = [o for o in product.get('items', []) if search_eligible(o)]
    transients = sorted((o for o in raw_eligible if o.get('transient')), key=relevance, reverse=True)
    synth = synthesized_interests(product)
    # Reserve up to 4 leading search slots for verified cross-session themes
    # (learning themes lead; operational workflows stay behind fresh curiosity).
    synth_themes = [s for s in synth if s.get('synthesizedKind') != 'workflow']
    synth_workflows = [s for s in synth if s.get('synthesizedKind') == 'workflow']
    lead_synth = synth_themes[:4]
    tail_synth = [*synth_themes[4:], *synth_workflows]
    covered_ids = {oid for row in synth for oid in (row.get('coveredObservationIds') or ())}
    raw_non_transient = [o for o in raw_eligible if not o.get('transient') and o.get('id') not in skip_set]

    def _diversify(pool):
        remaining = sorted(pool, key=relevance, reverse=True)
        selected, projects, sessions, domains = [], Counter(), Counter(), Counter()
        while remaining:
            def priority(o):
                domain = ((o.get('searchPlan') or {}).get('domain') or o.get('subject', '')).casefold()
                return relevance(o)/(1+.6*domains[domain]+.4*sessions[o.get('sessionId', '')]+.2*projects[o.get('project', '')])
            item = max(remaining, key=priority); remaining.remove(item); selected.append(item)
            domains[((item.get('searchPlan') or {}).get('domain') or item.get('subject', '')).casefold()] += 1
            sessions[item.get('sessionId', '')] += 1; projects[item.get('project', '')] += 1
        return selected

    fresh_uncovered = _diversify([o for o in raw_non_transient if o.get('id') not in covered_ids and o.get('id') not in cooled_set])
    cooled_uncovered = _diversify([o for o in raw_non_transient if o.get('id') not in covered_ids and o.get('id') in cooled_set])
    covered_raw = _diversify([o for o in raw_non_transient if o.get('id') in covered_ids])
    return [*transients, *lead_synth, *fresh_uncovered, *tail_synth, *covered_raw, *cooled_uncovered]


def cooled_single_session_ids(product, cards, state=None):
    """Identify one-off single-session interests already served repeatedly with zero positive engagement.

    Returns (demote_ids, skip_ids):
    - demote_ids: supportCount == 1, not covered by synthesis, >= 2 generated cards, 0 positive signals
    - skip_ids:   same criteria with >= 3 generated cards (pause active web search until user engages or revisits)
    """
    if not isinstance(product, dict) or not cards:
        return set(), set()
    synthesis = product.get('synthesis') if isinstance(product.get('synthesis'), dict) else {}
    covered = set()
    for group in ('themes', 'workflows'):
        for row in synthesis.get(group) or ():
            if isinstance(row, dict) and int(row.get('distinctSessions') or 0) >= 2:
                covered.update(oid for oid in (row.get('observationIds') or ()) if isinstance(oid, str) and oid)
    behavior = (state.get('behavior') if isinstance(state, dict) else None) or {}
    positive_values = {'selected', 'started', 'opened', 'liked', 'saved', 'tried', 'adopted', 'enjoyed', 'done', 'useful', 'engaged', 'deep'}
    counts, engaged = {}, set()
    for card in cards:
        if not isinstance(card, dict):
            continue
        iids = [iid for iid in (card.get('interestIds') or ()) if isinstance(iid, str) and iid]
        if not iids:
            continue
        cid = card.get('id', '')
        row = behavior.get(cid) if isinstance(behavior.get(cid), dict) else {}
        is_positive = (
            card.get('feedback') in ('liked', 'saved')
            or card.get('outcome') in ('tried', 'adopted', 'enjoyed', 'done')
            or any(isinstance(v, dict) and v.get('value') in positive_values for v in row.values())
        )
        for iid in set(iids):
            counts[iid] = counts.get(iid, 0) + 1
            if is_positive:
                engaged.add(iid)
    demote_ids, skip_ids = set(), set()
    for item in product.get('items', []):
        if (not isinstance(item, dict) or item.get('transient') or item.get('synthesized')
                or int(item.get('supportCount', 1) or 1) >= 2):
            continue
        iid = item.get('id', '')
        if not iid or iid in covered or iid in engaged:
            continue
        generated = counts.get(iid, 0)
        if generated >= 3:
            skip_ids.add(iid)
        elif generated >= 2:
            demote_ids.add(iid)
    return demote_ids, skip_ids


def profiles(product, *, cooled_ids=(), skip_ids=()):
    """Search independent interests instead of collapsing a session to one query."""
    return [{'privateTerms':product.get('privateTerms', []), 'keywords': o['keywords'], 'searchQueries': o.get('searchQueries', []), 'searchPlan':o.get('searchPlan'), 'subject':o['subject'], 'topicUse': 'explore', 'learningFocus': o['text']}
            for o in diverse_interests(product, cooled_ids=cooled_ids, skip_ids=skip_ids)
            if search_eligible(o) and (o.get('keywords') or o.get('searchQueries') or o.get('searchPlan'))]


def interest_mixer(directory, preferences=None, limit=16):
    """Project extracted session interests and active preference rules without model calls."""
    from pathlib import Path
    from tide.core.settings import SettingsStore
    root = Path(directory)
    state = read_json(root / 'user-understanding.json', {})
    if not isinstance(state, dict):
        state = {}
    if preferences is None:
        preferences = SettingsStore(root).get().get('recommendationPreferences', {})
    prefs = {
        effect: [str(t).strip() for t in preferences.get(effect, []) if isinstance(t, str) and str(t).strip()]
        for effect in ('prefer', 'less', 'exclude')
    }
    state_by_key = {}
    for effect in ('prefer', 'less', 'exclude'):
        for text in prefs[effect]:
            state_by_key[text.casefold()] = effect
    private = {
        str(term).strip().casefold()
        for scope_data in state.values()
        if isinstance(scope_data, dict)
        for term in scope_data.get('privateTerms', [])
        if isinstance(term, str) and len(str(term).strip()) >= 2
    }
    def _is_private(text):
        folded = text.casefold()
        return any(p == folded or (len(p) >= 3 and p in folded) for p in private)
    grouped = {}
    covered_obs_ids = set()
    synth_state = read_json(root / 'user-synthesis.json', {})
    if isinstance(synth_state, dict):
        activity_rel = {'high': 1.0, 'medium': 0.75, 'low': 0.5}
        for scope_data in synth_state.values():
            if not isinstance(scope_data, dict) or scope_data.get('version') != 1:
                continue
            for theme in scope_data.get('themes', []):
                if not isinstance(theme, dict):
                    continue
                name = ' '.join(str(theme.get('name', '')).split()).strip()
                support = int(theme.get('distinctSessions') or 0)
                if support < 2 or not 2 <= len(name) <= 80 or _is_private(name):
                    continue
                for oid in theme.get('observationIds', []):
                    if isinstance(oid, str) and oid:
                        covered_obs_ids.add(oid)
                key = name.casefold()
                rel = activity_rel.get(str(theme.get('activity', '')), 0.75)
                updated = str(theme.get('lastSeen', ''))
                existing = grouped.get(key)
                if existing is None:
                    grouped[key] = {
                        'text': name,
                        'kind': 'interest',
                        'supportCount': support,
                        'relevance': rel,
                        'updated': updated,
                        'synthesized': True,
                    }
                else:
                    existing['supportCount'] = max(existing['supportCount'], support)
                    existing['relevance'] = max(existing['relevance'], rel)
                    if updated > existing['updated']:
                        existing['updated'] = updated

    kind_rank = {'interest': 4, 'topic': 3, 'goal': 2, 'question': 1}
    for scope_data in state.values():
        if not isinstance(scope_data, dict):
            continue
        for item in scope_data.get('items', []):
            if not isinstance(item, dict) or not item.get('current', True) or item.get('reported'):
                continue
            kind = item.get('kind', '')
            if kind not in kind_rank:
                continue
            subject = ' '.join(str(item.get('subject', '')).split()).strip()
            if not 2 <= len(subject) <= 80 or _is_private(subject):
                continue
            key = subject.casefold()
            if item.get('id') in covered_obs_ids and key not in state_by_key:
                continue
            support = max(1, int(item.get('supportCount', 1) or 1))
            rel = relevance(item)
            updated = str(item.get('updated', ''))
            existing = grouped.get(key)
            if existing is None:
                grouped[key] = {
                    'text': subject,
                    'kind': kind,
                    'supportCount': support,
                    'relevance': rel,
                    'updated': updated,
                }
            else:
                if kind_rank[kind] > kind_rank.get(existing['kind'], 0):
                    existing['kind'] = kind
                    existing['text'] = subject
                existing['supportCount'] = max(existing['supportCount'], support)
                existing['relevance'] = max(existing['relevance'], rel)
                if updated > existing['updated']:
                    existing['updated'] = updated
    ranked = sorted(
        grouped.values(),
        key=lambda row: (
            bool(row.get('synthesized')),
            kind_rank.get(row['kind'], 0) == 4,
            row['supportCount'] >= 2,
            row['supportCount'],
            row['relevance'],
            row['updated'],
        ),
        reverse=True,
    )[:limit]
    items = []
    seen = set()
    for row in ranked:
        key = row['text'].casefold()
        seen.add(key)
        items.append({
            'text': row['text'],
            'kind': row['kind'],
            'supportCount': row['supportCount'],
            'state': state_by_key.get(key, 'neutral'),
            'extracted': True,
        })
    for effect in ('prefer', 'less', 'exclude'):
        for text in prefs[effect]:
            key = text.casefold()
            if key in seen:
                continue
            seen.add(key)
            items.append({
                'text': text,
                'kind': 'preference',
                'supportCount': 0,
                'state': effect,
                'extracted': False,
            })
    return {'items': items, 'preferences': prefs}
