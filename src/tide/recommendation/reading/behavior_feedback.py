"""Shared, bounded behavioral learning. Never an eligibility filter or model call."""
import time
from datetime import datetime, timezone

HALF_LIFE = 30 * 86400
LIMIT = .15
VALUES = {
    'selected': .1, 'started': .2, 'opened': .1, 'liked': 1., 'saved': 1.,
    'dismissed': -.8, 'tried': .3, 'adopted': .8, 'enjoyed': .8,
    'needsWork': -.3, 'disappointed': -.6, 'done': .5,
    'useful': .6, 'notUseful': -.5, 'glance': .1, 'engaged': .5, 'deep': .9,
    'unselected': -.06,
}


def kind(card):
    return 'todo' if card.get('id', '').startswith('todo-') else 'artifact' if card.get('task') else 'knowledge'


def signal(state, cid, channel, value, now=None):
    """Latest value per card/channel; retries do not strengthen or refresh a vote."""
    now = time.time() if now is None else now
    rows = state.setdefault('behavior', {})
    row = rows.setdefault(cid, {})
    previous = row.get(channel, {})
    if previous.get('value') == value:
        return False
    if channel == 'selection' and previous.get('value') == 'started' and value == 'selected':
        return False
    if channel == 'engagement' and VALUES.get(previous.get('value'), 0) > VALUES.get(value, 0):
        return False
    card = next((c for c in reversed(state.get('cards', [])) if c['id'] == cid), state.get('todos', {}).get(cid, {'id': cid}))
    before = strength(state, {**card, **({channel: previous.get('value', '')} if channel in ('feedback', 'outcome') else {})}, now)
    if channel in ('selection', 'feedback', 'rating', 'outcome', 'engagement') and value:
        row.pop('batchSkip', None)
    row[channel] = {'value': value, 'at': now}
    events = state.setdefault('feedbackEvents', [])
    events.append({
        'id': cid, 'channel': channel, 'value': value,
        'before': previous.get('value', ''), 'beforeAt': previous.get('at'),
        'at': now, 'beforeSignal': before, 'afterSignal': strength(state, card, now),
    })
    del events[:-2000]
    return True


def record(store, cid, channel, value):
    with store.transaction() as state:
        if not any(c['id'] == cid for c in state.get('cards', [])) and cid not in state.get('todos', {}):
            raise ValueError('Unknown card')
        signal(state, cid, channel, value)


def _batch_for_card(state, cid):
    deliveries = [d for d in state.get('deliveries', {}).values() if isinstance(d, dict)]
    deliveries.sort(key=lambda d: float(d.get('deliveredAt') or 0), reverse=True)
    for delivery in deliveries:
        cards = [c for c in (delivery.get('result') or {}).get('cards', []) if isinstance(c, dict) and isinstance(c.get('id'), str)]
        ids = [c['id'] for c in cards]
        if cid in ids:
            return delivery, ids
    return None, []


def record_selection(store, cid, value='selected', *, now=None, agent=None, project=None):
    """Record a Skill/CLI card selection, mild sibling batch-skip, and session-matching anchor."""
    from tide.recommendation.rules.feed_ranking import terms
    now = time.time() if now is None else now
    with store.transaction() as state:
        card = next((c for c in reversed(state.get('cards', [])) if c['id'] == cid), state.get('todos', {}).get(cid))
        if card is None:
            raise ValueError('Unknown card')
        state.get('behavior', {}).get(cid, {}).pop('batchSkip', None)
        signal(state, cid, 'selection', value, now)
        delivery, batch_ids = _batch_for_card(state, cid)
        if len(batch_ids) >= 2:
            for other_id in batch_ids:
                if other_id == cid:
                    continue
                other_row = state.get('behavior', {}).get(other_id, {})
                other_card = next((c for c in reversed(state.get('cards', [])) if c['id'] == other_id), state.get('todos', {}).get(other_id, {}))
                if (any(ch in other_row for ch in ('selection', 'feedback', 'rating', 'outcome', 'engagement'))
                        or other_card.get('feedback') or other_card.get('outcome')):
                    continue
                signal(state, other_id, 'batchSkip', 'unselected', now)
        delivery_req = (delivery or {}).get('request') or {}
        exec_info = delivery_req.get('execution') if isinstance(delivery_req.get('execution'), dict) else {}
        resolved_agent = str(agent or exec_info.get('host') or exec_info.get('agent') or delivery_req.get('agent') or '').strip()
        resolved_project = str(project or delivery_req.get('project') or card.get('project') or '').strip()
        title = str(card.get('title', '')).strip()
        body = str(card.get('hook') or card.get('summary') or '').strip()
        title_terms = sorted(terms(title))[:12]
        card_terms = sorted(terms(title + ' ' + body))[:20]
        events = state.setdefault('selectionEvents', [])
        recent = next((e for e in reversed(events) if e.get('cardId') == cid and abs(now - float(e.get('selectedAt') or 0)) <= 300), None)
        if recent is not None:
            if value == 'started' or not recent.get('action'):
                recent['action'] = value
            if resolved_agent:
                recent['agent'] = resolved_agent
            if resolved_project:
                recent['project'] = resolved_project
            if title:
                recent['title'] = title[:200]
            if title_terms:
                recent['titleTerms'] = title_terms
            if card_terms:
                recent['terms'] = card_terms
        else:
            events.append({
                'cardId': cid,
                'selectedAt': now,
                'action': value,
                'agent': resolved_agent[:40],
                'project': resolved_project[:400],
                'title': title[:200],
                'titleTerms': title_terms,
                'terms': card_terms,
            })
            del events[:-300]


def timestamp(value):
    if isinstance(value, (int, float)):
        return value
    try:
        dt = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except (ValueError, TypeError):
        return 0


def strength(state, card, now=None):
    now = time.time() if now is None else now
    row = state.get('behavior', {}).get(card['id'], {})
    votes = [VALUES.get(v['value'], 0) * 2 ** (-max(0, now - v['at']) / HALF_LIFE) for v in row.values()]
    at = timestamp(card.get('deliveredAt') or card.get('createdAt'))
    fallback = [('feedback', card.get('feedback'), at), ('outcome', card.get('outcome'), at)]
    web = state.get('web', {})
    rating = web.get('ratings', {}).get(card['id'], {})
    fallback.append(('rating', rating.get('value'), timestamp(rating.get('at')) or at))
    rows = web.get('engagement', {}).get(card['id'], {})
    if rows and 'engagement' not in row:
        from tide.recommendation.reading.engagement import card_engagement
        fallback.append(('engagement', card_engagement(rows)['level'], max(timestamp(r.get('lastActive')) for r in rows.values())))
    for channel, value, ts in fallback:
        if channel not in row:
            votes.append(VALUES.get(value, 0) * 2 ** (-max(0, now - ts) / HALF_LIFE))
    return max([0, *votes]) + min([0, *votes])


def _signal_hint(state, card):
    """Cheap gate before strength(); skips the bulk of a cold ledger."""
    cid = card.get('id')
    if not cid:
        return False
    if state.get('behavior', {}).get(cid):
        return True
    if card.get('feedback') or card.get('outcome'):
        return True
    web = state.get('web') or {}
    return bool(web.get('ratings', {}).get(cid) or web.get('engagement', {}).get(cid))


def history(state, now=None):
    now = time.time() if now is None else now
    by_id = {}
    for c in (*state.get('exposures', []), *state.get('cards', []), *state.get('todos', {}).values()):
        if isinstance(c, dict) and c.get('id'):
            by_id[c['id']] = c
    return [{**c, 'behaviorSignal': strength(state, c, now)} for c in by_id.values() if _signal_hint(state, c)]


class FeedbackIndex:
    """One local snapshot per ranking/report; never retains state across requests."""
    def __init__(self, past):
        self.rows = []
        self.topics, self.types, self.sources = {}, {}, {}
        for old in past:
            vote = old.get('behaviorSignal', 0)
            if not vote:
                continue
            words, sources = self.features(old)
            index = len(self.rows)
            self.rows.append((old['id'], vote, words))
            self.types.setdefault(kind(old), set()).add(index)
            for word in words:
                self.topics.setdefault(word, set()).add(index)
            for source in sources:
                self.sources.setdefault(source, set()).add(index)

    @staticmethod
    def features(card):
        from tide.recommendation.rules.feed_ranking import terms
        review = card.get('editorialReview') or {}
        semantic_text = ' '.join(str(review.get(k, '')) for k in ('topic', 'entity', 'concept')) if isinstance(review, dict) else ''
        tokens = terms(card.get('title', '') + ' ' + card.get('hook', card.get('summary', '')) + ' ' + semantic_text)
        tokens |= {'interest:' + i for i in card.get('interestIds', []) if isinstance(i, str) and i}
        if isinstance(review, dict):
            for field in ('topic', 'entity'):
                val = str(review.get(field, '')).strip().casefold()
                if val:
                    tokens.add(field + ':' + val)
        return (tokens, {r.get('source') for r in card.get('externalReferences', [])} - {None, ''})

    @staticmethod
    def matching(index, values):
        return set().union(*(index.get(value, ()) for value in values))

    def adjustment(self, card):
        if not self.rows:
            return {'score': 0, 'parts': {}}
        words, sources = self.features(card)
        matches = {
            'topic': self.matching(self.topics, words),
            'type': self.types.get(kind(card), ()),
            'source': self.matching(self.sources, sources),
        }
        parts = {}
        for dimension, weight in [('topic', .10), ('type', .03), ('source', .02)]:
            total, count = 0, 0
            for index in sorted(matches[dimension]):
                cid, vote, other = self.rows[index]
                if cid == card['id']:
                    continue
                total += vote * (len(words & other) / max(1, len(words | other)) if dimension == 'topic' else 1)
                count += 1
            parts[dimension] = round(weight * total / (3 + count), 6)
        return {'score': max(-LIMIT, min(LIMIT, sum(parts.values()))), 'parts': parts}


def adjustment(card, past):
    return FeedbackIndex(past).adjustment(card)


def rank(cards, state, preference=lambda c: 0, now=None, *, soft_score=None):
    """Bounded additive score against original position; one in five retains baseline exploration."""
    if len(cards) <= 1:
        return list(cards)
    past = history(state, now)
    index = FeedbackIndex(past)
    pref_by_id = {id(c): preference(c) for c in cards}
    if soft_score is not None:
        soft_by_id = {id(c): soft_score(c) for c in cards}
        base = sorted(cards, key=lambda c: (-pref_by_id[id(c)], -soft_by_id[id(c)]))
        ordered = sorted(
            enumerate(base),
            key=lambda pair: (
                -pref_by_id[id(pair[1])],
                -(soft_by_id[id(pair[1])] + index.adjustment(pair[1])['score']),
                pair[0] * .01,
            ),
        )
    else:
        base = sorted(cards, key=lambda c: -pref_by_id[id(c)])
        ordered = sorted(
            enumerate(base),
            key=lambda pair: (-pref_by_id[id(pair[1])], pair[0] * .01 - index.adjustment(pair[1])['score']),
        )
    result = [c for _, c in ordered]
    # Restore one baseline candidate in every five, within the same explicit preference tier.
    for i in range(4, len(result), 5):
        tier = round(pref_by_id[id(result[i])], 6)
        placed = {id(c) for c in result[:i]}
        candidate = next((c for c in base if id(c) not in placed and round(pref_by_id[id(c)], 6) == tier), None)
        if candidate is not None:
            result.remove(candidate)
            result.insert(i, candidate)
    return result


def report(state, now=None):
    now = time.time() if now is None else now
    past = history(state, now)
    events = state.get('feedbackEvents', [])
    if events:
        last = events[-1]
        cid = last['id']
        behavior = dict(state.get('behavior', {}))
        row = dict(behavior.get(cid, {}))
        if last.get('beforeAt') is None:
            row.pop(last['channel'], None)
        else:
            row[last['channel']] = {'value': last['before'], 'at': last['beforeAt']}
        behavior[cid] = row
        prior = {**state, 'behavior': behavior}
        if last['channel'] in ('feedback', 'outcome'):
            prior['cards'] = [
                {**c, last['channel']: last['before']} if c.get('id') == cid else c
                for c in state.get('cards', [])
            ]
        if last['channel'] in ('rating', 'engagement'):
            key = 'ratings' if last['channel'] == 'rating' else 'engagement'
            web = dict(state.get('web', {}))
            bucket = dict(web.get(key, {}))
            bucket.pop(cid, None)
            web[key] = bucket
            prior['web'] = web
        before = history(prior, now)
    else:
        before = past
    current_index, previous_index = FeedbackIndex(past), FeedbackIndex(before)
    titles = {c['id']: c.get('title', c['id']) for c in [*state.get('cards', []), *state.get('todos', {}).values()] if c.get('id')}
    return {
        'halfLifeDays': 30, 'maxAdjustment': LIMIT,
        'events': [dict(e, title=titles.get(e['id'], e['id'])) for e in reversed(state.get('feedbackEvents', [])[-100:])],
        'weights': [
            {'id': c['id'], 'title': c.get('title', ''), 'type': kind(c),
             'signal': c['behaviorSignal'], **current_index.adjustment(c)}
            for c in past if c['behaviorSignal']
        ],
        'candidates': [
            {'id': c['id'], 'title': c.get('title', ''), 'beforeLastFeedback': previous_index.adjustment(c)['score'],
             **current_index.adjustment(c)}
            for c in [
                c for c in [*state.get('cards', []), *state.get('todos', {}).values()]
                if not c.get('deliveredAt') and c.get('status', 'open') not in ('done', 'cancelled', 'superseded')
            ][:50]
        ],
    }


def observe(state, sessions):
    from tide.recommendation.reading.engagement import (
        card_engagement, delivery_session_engagements, session_engagement, skill_session_engagements,
    )
    known = {c['id'] for c in state.get('cards', [])} | set(state.get('todos', {}))
    stored = state.setdefault('web', {}).setdefault('engagement', {})
    selection_events = state.get('selectionEvents', [])
    deliveries = state.get('deliveries', {})
    changed = False
    level_rank = {'glance': 0, 'read': 1, 'engaged': 2, 'deep': 3}
    for item in sessions:
        matched = []
        direct = session_engagement(item)
        if direct:
            matched.append(direct)
        if selection_events:
            for row in skill_session_engagements(item, selection_events):
                if not any(r['topicId'] == row['topicId'] for r in matched):
                    matched.append(row)
        if deliveries:
            for row in delivery_session_engagements(item, deliveries):
                if not any(r['topicId'] == row['topicId'] for r in matched):
                    matched.append(row)
        for row in matched:
            if row['topicId'] not in known:
                continue
            rows = stored.setdefault(row['topicId'], {})
            key = row['sessionId']
            existing = rows.get(key)
            merged_row = dict(row)
            if isinstance(existing, dict) and existing.get('evidenceSource') == 'explicit' and merged_row.get('evidenceSource') == 'inferred':
                merged_row['evidenceSource'] = 'explicit'
                if level_rank.get(existing.get('level'), -1) > level_rank.get(merged_row.get('level'), -1):
                    merged_row['level'] = existing['level']
                if merged_row.get('codeEdits') is None and existing.get('codeEdits') is not None:
                    merged_row['codeEdits'] = existing['codeEdits']
            if existing != merged_row:
                rows[key] = merged_row
                changed = True
            if signal(state, row['topicId'], 'engagement', card_engagement(rows)['level']):
                changed = True
    return changed
