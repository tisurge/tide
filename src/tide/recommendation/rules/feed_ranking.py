"""Small, transparent feedback ranking; soft preferences never define an allowlist."""
import re

# One card's signal = its strongest positive + its strongest negative, so a card the user
# talked through but then rated not useful partly cancels out. Clicks stay weak; what happened
# after a handoff (engagement) and an explicit useful are the strong positives.
FEEDBACK = {'saved': 1.0, 'opened': .1, 'dismissed': -.8}
ENGAGEMENT = {'glance': .1, 'engaged': .5, 'deep': .9}
USEFUL = .6
# not useful by reason: irrelevant speaks against the subject, too shallow mostly against the depth.
REASONS = {'不相关': -.8, '看过了': -.5, '猜错了我': -.4, '其他': -.4, '太浅': -.3}
NOT_USEFUL = -.5
# agent-work review items marked already-read: all three count like a not useful·already-read rating, fewer proportionally.
REVIEW_SEEN = -.5
# Retained for compatibility; rating reasons only contribute soft negative scores.
REJECTING = frozenset(('不相关', '看过了'))
# Priors: mean card signal per source / material kind / direction, shrunk toward 0 as if
# PRIOR_SHRINK neutral cards were added, so one vote moves little.
PRIOR_SHRINK = 3
PRIOR_WEIGHTS = {'source': .15, 'kind': .1}
_PRIORS = {}


_CJK_STOP_BIGRAMS = frozenset((
    '一个 这个 那个 一些 这些 那些 可以 可能 如果 因为 所以 但是 而且 或者 以及 通过 进行 '
    '没有 已经 正在 什么 为什 怎么 怎样 如何 其中 之后 之前 时候 我们 他们 自己 这样 那样 '
    '不是 就是 只是 都是 还是'
).split())
_SHORT_TECH_TERMS = frozenset((
    'ai ml rl kv go os db ui ux ci cd js ts io vm pr qa ir gc vr ar 3d 4o r1 v3 o1 o3 o4 c++'
).split())
_CJK_BIGRAM_RE = re.compile(r'(?=([\u4e00-\u9fff]{2}))')
_ASCII_TOKEN_RE = re.compile(r'[a-z0-9][a-z0-9+_-]*')


def terms(text):
    low = str(text or '').lower()
    cjk = {b for b in _CJK_BIGRAM_RE.findall(low) if b not in _CJK_STOP_BIGRAMS}
    ascii_words = set()
    for tok in _ASCII_TOKEN_RE.findall(low):
        if len(tok) >= 3 and tok[0].isalpha():
            ascii_words.add(tok)
        elif tok in _SHORT_TECH_TERMS:
            ascii_words.add(tok)
        if '-' in tok or '_' in tok:
            for part in re.split(r'[-_]+', tok):
                if (len(part) >= 3 and part[0].isalpha()) or part in _SHORT_TECH_TERMS:
                    ascii_words.add(part)
    return ascii_words | cjk


def card_signal(card):
    if 'behaviorSignal' in card: return card['behaviorSignal']
    positive = max(FEEDBACK.get(card.get('feedback'), 0), ENGAGEMENT.get(card.get('engagement'), 0),
                   USEFUL if card.get('rating') == 'useful' else 0, 0)
    negative = min(FEEDBACK.get(card.get('feedback'), 0), 0)
    if card.get('rating') == 'notUseful':
        negative = min(negative, min((REASONS.get(r, NOT_USEFUL) for r in card.get('reasons') or ()), default=NOT_USEFUL))
    if card.get('reviewSeen'):
        negative = min(negative, REVIEW_SEEN*min(3, card['reviewSeen'])/3)
    return round(positive+negative, 3)


def _selection():
    """Lazy: `terms` is used on warm show; semantic overlap is generation-only."""
    from tide.sources.content_selection import semantic, same_subject
    return semantic, same_subject


def material_kind(item):
    semantic, _ = _selection()
    return semantic(item).get('kind') or item.get('kind') or ''


def feedback_priors(past):
    """{'source'|'kind'|'direction': {value: (shrunk mean, cards)}} over all remembered cards."""
    key = (id(past), len(past), id(past[0]) if past else 0, id(past[-1]) if past else 0)
    if key in _PRIORS and _PRIORS[key][0] is past:
        return _PRIORS[key][1]
    votes = {'source': {}, 'kind': {}, 'direction': {}}
    for card in past:
        signal = card_signal(card)
        if not signal:
            continue
        refs = card.get('externalReferences') or []
        for dim, values in (('source', {str(r.get('source', '')) for r in refs}), ('kind', {material_kind(r) for r in refs}),
                            ('direction', {card.get('direction', '')})):
            for value in values - {''}:
                votes[dim].setdefault(value, []).append(signal)
    priors = {dim: {k: (round(sum(v)/(len(v)+PRIOR_SHRINK), 3), len(v)) for k, v in rows.items()} for dim, rows in votes.items()}
    if len(_PRIORS) > 8:
        _PRIORS.clear()
    _PRIORS[key] = (past, priors)
    return priors


def feedback_score(material, past):
    _, same_subject = _selection()
    words=terms(material.get('title',''))
    score=0
    for i, card in enumerate(past[:24]):
        weight=card_signal(card)
        if not weight:
            continue
        best=0
        for ref in card.get('externalReferences',[]):
            original=terms(ref.get('title',''))
            overlap=len(words & original)/max(1,len(words | original))
            domain=.15 if same_subject(material,ref) else 0
            best=max(best,overlap+domain)
        score+=weight*best/(1+i/6)
    priors = feedback_priors(past)
    score += PRIOR_WEIGHTS['source']*priors['source'].get(str(material.get('source', '')), (0, 0))[0]
    score += PRIOR_WEIGHTS['kind']*priors['kind'].get(material_kind(material), (0, 0))[0]
    return max(-.75,min(.75,score))


def rejecting(card):
    """Behavioral ratings never create a subject exclusion."""
    return False


def rank_discoveries(materials, past):
    semantic, _ = _selection()
    return sorted(materials,key=lambda m:semantic(m).get('quality',.5)+.15*feedback_score(m,past),reverse=True)
