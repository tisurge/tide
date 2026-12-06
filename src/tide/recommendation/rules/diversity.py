"""Content novelty and exposure control. Websites are provenance, not interests."""
from collections import Counter
from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit

RECENT_WINDOW = 48
MAX_RECENT = 1
COOLDOWN = 48
MAX_PER_BATCH = 1
PAPER_PENALTY = .1
TOPIC_STOCK_CAP = 2
TOPIC_FAMILY_CAP = 5

_FAMILY_MODIFIERS = frozenset({
    'ai', 'llm', 'llms', 'ml', 'open', 'multi', 'multimodal', 'automated', 'auto',
    'mobile', 'local', 'edge', 'generative', 'enterprise', 'cross', 'platform',
    'software', 'system', 'systems', 'research', 'tools', 'tooling', 'operations',
    'infrastructure', 'evaluation', 'safety', 'debugging', 'laws', 'law', 'benchmark',
    'benchmarks', 'architecture', 'architectures', 'scaling', 'attention', 'latency',
    'computing', 'analysis', 'assisted', 'based', 'hybrid', 'language', 'model',
    'models', 'gui', 'web', 'office', 'game', 'coding', 'code', 'engineering',
    'development', 'workflow', 'workflows', 'time', 'series', 'circuit', 'optimization',
    'guide', 'guides', 'tutorial', 'tutorials', 'overview', 'review', 'intro', 'design',
})
_FAMILY_ANCHORS = (
    ('world model', 'world model'),
    ('agent', 'agent'),
    ('transformer', 'transformer'),
    ('serverless', 'serverless'),
    ('inference', 'inference'),
    ('routing', 'routing'),
    ('router', 'routing'),
    ('testing', 'testing'),
    ('quantum', 'quantum'),
    ('robot', 'robotics'),
)


def topic_key(value):
    key = ' '.join(str(value or '').strip().casefold().split())
    return key if len(key) >= 3 else ''


def _singular(word):
    if len(word) >= 5 and word.endswith('s') and not word.endswith(('ss', 'us', 'is')):
        return word[:-1]
    return word


def topic_family(value):
    """Map near-synonym fine-grained topic labels onto a shared coarse family key."""
    key = topic_key(value)
    if not key:
        return ''
    import re as _re_fam
    words = [_singular(w) for w in _re_fam.findall(r'[a-z0-9]+|[\u4e00-\u9fff]+', key)]
    joined = ' '.join(words)
    for needle, canonical in _FAMILY_ANCHORS:
        if needle in joined:
            return canonical
    core = [w for w in words if w not in _FAMILY_MODIFIERS and len(w) >= 3]
    if core:
        return ' '.join(core[:2])
    return key


def ready_topic_counts(cards, *, cache_scope=None, language=None, now=None):
    """Count unseen valid cards per canonical editorial topic for stock variety control."""
    import time as _time
    now_ts = _time.time() if now is None else now
    counts = Counter()
    for card in cards or ():
        if not isinstance(card, dict):
            continue
        if (card.get('deliveredAt') or card.get('validUntil', 0) <= now_ts
                or card.get('feedback') or card.get('outcome')):
            continue
        if cache_scope is not None and card.get('cacheScope') != cache_scope:
            continue
        if language is not None and card.get('language', 'zh-CN') != language:
            continue
        key = topic_key((card.get('editorialReview') or {}).get('topic'))
        if key:
            counts[key] += 1
    return counts


def ready_topic_family_counts(cards, *, cache_scope=None, language=None, now=None):
    """Count unseen valid cards per coarse topic family to prevent near-duplicate clustering."""
    import time as _time
    now_ts = _time.time() if now is None else now
    counts = Counter()
    for card in cards or ():
        if not isinstance(card, dict):
            continue
        if (card.get('deliveredAt') or card.get('validUntil', 0) <= now_ts
                or card.get('feedback') or card.get('outcome')):
            continue
        if cache_scope is not None and card.get('cacheScope') != cache_scope:
            continue
        if language is not None and card.get('language', 'zh-CN') != language:
            continue
        fam = topic_family((card.get('editorialReview') or {}).get('topic'))
        if fam:
            counts[fam] += 1
    return counts


def saturated_topics(cards, *, cache_scope=None, language=None, cap=TOPIC_STOCK_CAP, now=None):
    counts = ready_topic_counts(cards, cache_scope=cache_scope, language=language, now=now)
    return sorted(topic for topic, count in counts.items() if count >= cap)


def saturated_topic_families(cards, *, cache_scope=None, language=None, cap=TOPIC_FAMILY_CAP, now=None):
    counts = ready_topic_family_counts(cards, cache_scope=cache_scope, language=language, now=now)
    return sorted(fam for fam, count in counts.items() if count >= cap)


def topic_matches_saturated(text, saturated):
    """True when a topic label or text strongly matches any already-saturated stock topic."""
    if not text or not saturated:
        return False
    norm = topic_key(text)
    if norm and norm in saturated:
        return True
    from tide.sessions.snapshots import lexical_tokens
    text_toks = lexical_tokens(text)
    if not text_toks:
        return False
    for topic in saturated:
        t_toks = lexical_tokens(topic)
        if not t_toks:
            continue
        if len(t_toks) == 1:
            tok = next(iter(t_toks))
            if len(tok) >= 4 and tok not in _FAMILY_MODIFIERS and tok in text_toks:
                return True
        elif len(t_toks & text_toks) / len(t_toks) >= 0.75:
            return True
    return False


def _selection():
    """Lazy: delivery only needs spread_cards; screening helpers pull model/HTTP stacks."""
    from tide.sources import content_selection
    return content_selection


_MULTI_AUTHOR_SUBDOMAINS = frozenset(('substack.com', 'github.io', 'medium.com', 'bearblog.dev', 'wordpress.com', 'blogspot.com'))
_GITHUB_META_PATHS = frozenset(('orgs', 'topics', 'trending', 'explore', 'blog', 'settings', 'marketplace', 'sponsors', 'features', 'collections', 'events'))
_HF_META_PATHS = frozenset(('papers', 'blog', 'posts', 'docs', 'learn', 'tasks', 'collections', 'datasets', 'models', 'spaces'))


def publisher(item):
    if item.get('seed'): return ''
    try:
        parsed = urlsplit(str(item.get('url', '') or ''))
    except ValueError:
        return str(item.get('source', '')).lower()
    host = (parsed.hostname or '').lower().removeprefix('www.')
    # Subdomains do not manufacture independent publishers, except on multi-author
    # hosting platforms where each subdomain or owner path is an independent author.
    parts = [p for p in parsed.path.strip('/').split('/') if p]
    if host in ('reddit.com','old.reddit.com','new.reddit.com','np.reddit.com') and len(parts)>1 and parts[0]=='r':
        return 'reddit.com/r/'+parts[1].lower()
    if host in ('x.com','twitter.com') and parts:
        return 'x.com/'+parts[0].lower()
    if host == 'github.com' and parts and parts[0].lower() not in _GITHUB_META_PATHS:
        return 'github.com/'+parts[0].lower()
    if host == 'huggingface.co' and parts and parts[0].lower() not in _HF_META_PATHS:
        return 'huggingface.co/'+parts[0].lower()
    if host == 'mp.weixin.qq.com':
        account = parse_qs(parsed.query).get('__biz')
        if account:
            return host + '/' + account[0]
        fallback = str(item.get('feedId') or item.get('source') or '').strip().lower()
        if fallback:
            return host + '/' + fallback
    labels = host.split('.')
    if len(labels) >= 3 and '.'.join(labels[-2:]) in _MULTI_AUTHOR_SUBDOMAINS:
        return '.'.join(labels[-3:])
    return '.'.join(labels[-3:] if len(labels)>2 and labels[-2] in ('co','com','org','ac') else labels[-2:]) or str(item.get('source','')).lower()


def refs(card):
    return card.get('externalReferences', [])


import re as _re

_QUESTION_STOP = frozenset({
    'what', 'which', 'when', 'where', 'does', 'with', 'that', 'this',
    'from', 'have', 'into', 'their', 'would', 'could', 'about', 'how', 'why',
    '为什', '什么', '如何', '怎么', '怎样', '是否', '能否', '哪些',
})


def _question_words(review):
    if not isinstance(review, dict):
        return frozenset()
    q = review.get('readerQuestion', '')
    if not q:
        return frozenset()
    from tide.sessions.snapshots import lexical_tokens
    return frozenset(lexical_tokens(q)) - _QUESTION_STOP


def _same_question_words(a, b):
    if not a or not b:
        return False
    if a == b:
        return True
    overlap = len(a & b)
    return overlap >= 3 and overlap / len(a | b) >= .6


def _same_question(left, right):
    """Inline twin of material_quality.same_question; keeps delivery off that module."""
    return _same_question_words(_question_words(left), _question_words(right))


_GENERIC_ENTITY_KEYS = frozenset({
    'ai', 'llm', 'llms', 'api', 'agent', 'agents', 'model', 'models', 'github',
    'openai', 'claude', 'codex', 'google', 'python', 'rust', 'linux', 'macos',
})


_ENTITY_STRIP_RE = _re.compile(r'[^a-z0-9\u4e00-\u9fff]+')
_CJK_CHAR_RE = _re.compile(r'[\u4e00-\u9fff]')


def _entity_key(value):
    return _ENTITY_STRIP_RE.sub('', str(value or '').casefold())


def _entity_matches(left_key, right_key):
    if not left_key or not right_key:
        return False
    if left_key == right_key:
        return True
    short, long = (left_key, right_key) if len(left_key) <= len(right_key) else (right_key, left_key)
    if len(short) < 2 or short in _GENERIC_ENTITY_KEYS or short not in long:
        return False
    return len(short) >= 4 or bool(_CJK_CHAR_RE.search(short))


@dataclass(slots=True)
class _SpreadCandidate:
    index: int
    card: dict
    pubs: tuple[str, ...]
    pub_recent: tuple[float, ...]
    neg_tier: int
    base: float
    topic: str
    topic_recent: float
    entity_key: str
    entity_recent: float
    selected_ent_hits: int
    interest_ids: tuple[str, ...]
    interest_recent: tuple[float, ...]
    qwords: frozenset[str]
    selected_q_hits: int
    is_paper: bool
    paper_recent: float
    family: str
    family_recent: float


def spread_cards(cards, exposures=(), preference=lambda c: 0, soft_bonus=lambda c: 0, *, limit=None):
    """Soft publisher fatigue within preference tiers; never remove ready cards.

    Preserve the relevance/feedback ordering as the baseline. Repeated publishers
    move down a few positions, including publishers seen in recent deliveries.
    """
    if len(cards) <= 1:
        return list(cards)
    from tide.sources.source_identity import is_paper_item
    def sources(card):
        return {publisher(r) for r in refs(card)} - {''}
    recent_slice = exposures[-20:]
    very_recent_slice = recent_slice[-8:]
    recent = Counter(source for card in recent_slice for source in sources(card))
    recent_papers = sum(is_paper_item(card) for card in recent_slice[-5:])
    paper_recent_const = .04 * min(3, recent_papers)
    recent_interests = Counter(i for card in recent_slice for i in set(card.get('interestIds', [])))
    very_recent_interests = {i for card in very_recent_slice for i in card.get('interestIds', [])}
    recent_topics = Counter(
        card.get('editorialReview', {}).get('topic', '').strip().casefold()
        for card in recent_slice if card.get('editorialReview', {}).get('topic', '').strip()
    )
    very_recent_topics = {
        card.get('editorialReview', {}).get('topic', '').strip().casefold()
        for card in very_recent_slice if card.get('editorialReview', {}).get('topic', '').strip()
    }
    recent_families = Counter(
        topic_family(card.get('editorialReview', {}).get('topic', ''))
        for card in recent_slice if topic_family(card.get('editorialReview', {}).get('topic', ''))
    )
    very_recent_families = {
        topic_family(card.get('editorialReview', {}).get('topic', ''))
        for card in very_recent_slice if topic_family(card.get('editorialReview', {}).get('topic', ''))
    }
    recent_entity_keys = [
        ek for card in recent_slice
        if (ek := _entity_key(card.get('editorialReview', {}).get('entity', '')))
    ]
    very_recent_entity_keys = [
        ek for card in very_recent_slice
        if (ek := _entity_key(card.get('editorialReview', {}).get('entity', '')))
    ]
    recent_qwords = [w for w in (_question_words(card.get('editorialReview', {})) for card in recent_slice) if w]
    interests = {}
    remaining = []
    for i, c in enumerate(cards):
        review = c.get('editorialReview', {})
        pubs = tuple(sources(c))
        pub_recent = tuple(.01 * min(4, recent[s]) for s in pubs)
        topic = review.get('topic', '').strip().casefold()
        topic_recent = (.08 * min(4, recent_topics[topic]) + (.10 if topic in very_recent_topics else 0.0)) if topic else 0.0
        family = topic_family(topic) if topic else ''
        family_recent = (.05 * min(4, recent_families[family]) + (.06 if family in very_recent_families else 0.0)) if family else 0.0
        entity = review.get('entity', '').strip().casefold()
        ekey = _entity_key(entity)
        if ekey:
            recent_ent_hits = sum(1 for rk in recent_entity_keys if _entity_matches(ekey, rk))
            very_recent_ent = any(_entity_matches(ekey, rk) for rk in very_recent_entity_keys)
            entity_recent = .12 * min(3, recent_ent_hits) + (.12 if very_recent_ent else 0.0)
        else:
            entity_recent = 0.0
        iids = tuple(dict.fromkeys(c.get('interestIds', [])))
        interest_recent = tuple(.10 * min(4, recent_interests[iid]) + (.14 if iid in very_recent_interests else 0.0) for iid in iids)
        qwords = _question_words(review)
        is_paper = is_paper_item(c)
        recent_q_fatigue = .06 * min(4, sum(_same_question_words(qwords, rq) for rq in recent_qwords)) if qwords and recent_qwords else 0.0
        quality_bonus = .15 if review.get('priority') == 'standout' else 0.0
        base = i * .01 + recent_q_fatigue - quality_bonus - soft_bonus(c)
        remaining.append(_SpreadCandidate(
            index=i,
            card=c,
            pubs=pubs,
            pub_recent=pub_recent,
            neg_tier=-preference(c),
            base=base,
            topic=topic,
            topic_recent=topic_recent,
            entity_key=ekey,
            entity_recent=entity_recent,
            selected_ent_hits=0,
            interest_ids=iids,
            interest_recent=interest_recent,
            qwords=qwords,
            selected_q_hits=0,
            is_paper=is_paper,
            paper_recent=paper_recent_const if is_paper else 0.0,
            family=family,
            family_recent=family_recent,
        ))
    selected = []
    counts, topics, families = {}, {}, {}
    papers_selected = 0
    stop_after = limit if isinstance(limit, int) and limit > 0 else len(remaining)

    while remaining and len(selected) < stop_after:
        paper_batch_fatigue = .18 * papers_selected + (.38 if papers_selected >= 2 else 0.0)
        best_pos = 0
        best_key = None
        for pos, row in enumerate(remaining):
            fatigue = 0.0
            if row.pubs:
                for s, rec in zip(row.pubs, row.pub_recent):
                    v = .06 * counts.get(s, 0) + rec
                    if v > fatigue:
                        fatigue = v
            if row.is_paper:
                fatigue += paper_batch_fatigue + row.paper_recent
            semantic_fatigue = 0.0
            if row.interest_ids:
                for iid, rec in zip(row.interest_ids, row.interest_recent):
                    v = .22 * interests.get(iid, 0) + rec
                    if v > semantic_fatigue:
                        semantic_fatigue = v
            if row.topic:
                v = .22 * topics.get(row.topic, 0) + row.topic_recent
                if v > semantic_fatigue:
                    semantic_fatigue = v
            if row.family:
                v = .14 * families.get(row.family, 0) + row.family_recent
                if v > semantic_fatigue:
                    semantic_fatigue = v
            if row.entity_key:
                semantic_fatigue += .16 * row.selected_ent_hits + row.entity_recent
            if row.selected_q_hits:
                semantic_fatigue += .4 * row.selected_q_hits
            key = (row.neg_tier, round(row.base + fatigue + semantic_fatigue, 12), row.index)
            if best_key is None or key < best_key:
                best_key = key
                best_pos = pos
        chosen = remaining.pop(best_pos)
        selected.append(chosen.card)
        for s in chosen.pubs:
            counts[s] = counts.get(s, 0) + 1
        if chosen.is_paper:
            papers_selected += 1
        for iid in chosen.interest_ids:
            interests[iid] = interests.get(iid, 0) + 1
        if chosen.topic:
            topics[chosen.topic] = topics.get(chosen.topic, 0) + 1
        if chosen.family:
            families[chosen.family] = families.get(chosen.family, 0) + 1
        if chosen.entity_key or chosen.qwords:
            c_ek = chosen.entity_key
            c_qw = chosen.qwords
            for other in remaining:
                if c_ek and other.entity_key and _entity_matches(c_ek, other.entity_key):
                    other.selected_ent_hits += 1
                if c_qw and other.qwords and _same_question_words(other.qwords, c_qw):
                    other.selected_q_hits += 1
    if remaining:
        selected.extend(row.card for row in remaining)
    return selected


def material_block(item, past, assigned=(), exploration=False):
    from tide.sources.provenance import article_key
    selection = _selection()
    item_key = article_key(item.get('url', ''))
    for other in assigned:
        if item_key and item_key == article_key(other.get('url', '')): return 'same_article'
        if selection.overlap(item,other,'concept'): return 'same_knowledge'
        if selection.same_subject(item,other): return 'same_subject_in_batch'
    familiar_hits = 0
    for index, card in enumerate(past):
        familiar_hits += any(selection.same_subject(item,r) for r in refs(card))
        for old in refs(card):
            if item_key and item_key == article_key(old.get('url', '')): return 'seen_article'
            if selection.overlap(item,old,'concept'): return 'seen_knowledge'
            if index < RECENT_WINDOW and selection.same_subject(item,old):
                if exploration: return 'exploration_not_novel'
    if exploration and familiar_hits >= 2:
        return 'exploration_familiar_subject'
    return ''


def allowed_material(item, past, assigned=(), exploration=False):
    return not material_block(item,past,assigned,exploration)


def exposure_penalty(item, past, assigned):
    from tide.sources.discovery import is_research
    selection = _selection()
    # Interest feedback changes subjects, never entire websites. Publisher
    # concentration is a secondary tie-breaker after substantive quality.
    subject_hits = sum(any(selection.same_subject(item,r) for r in refs(c)) for c in past[:RECENT_WINDOW])
    area = selection.semantic(item).get('area')
    area_hits = sum(bool(area) and selection.semantic(m).get('area') == area for m in assigned)
    # Each paper already in the batch ranks the next one a little lower; a clearly
    # better paper still wins, there is no paper cap.
    papers = sum(map(is_research, assigned)) if is_research(item) else 0
    # Broad fields contain many independent subjects. Prefer a different field
    # at comparable quality without banning an otherwise novel fourth card.
    return .3*subject_hits + .12*sum(publisher(item)==publisher(m) for m in assigned) + .08*area_hits + PAPER_PENALTY*papers


def spread_materials(items, past, limit, assigned=(), exploration=False, diagnostics=None, score_adjustment=None):
    from tide.recommendation.rules.feed_ranking import feedback_score
    selection = _selection()
    selected, remaining = [], list(items)
    while remaining and len(selected)<limit:
        checked = [(m,material_block(m,past,[*assigned,*selected],exploration)) for m in remaining]
        eligible = [m for m,reason in checked if not reason]
        if not eligible:
            if diagnostics is not None:
                blocked = {}
                for _,reason in checked: blocked[reason] = blocked.get(reason,0)+1
                diagnostics['blocked'] = blocked
            break
        # Stable ties preserve upstream quality. No source receives a reserved slot.
        item = max(eligible,key=lambda m:selection.semantic(m).get('quality',.5)+.15*feedback_score(m,past)-exposure_penalty(m,past,[*assigned,*selected])
                       +(score_adjustment(m) if score_adjustment else 0))
        selected.append(item); remaining.remove(item)
    if diagnostics is not None:
        diagnostics.update(selected=len(selected), unused=len(remaining) if len(selected)>=limit else 0)
    return selected
