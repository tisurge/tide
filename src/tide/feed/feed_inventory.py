"""Local stock eligibility, exposure deduplication and delivery balance; no generation."""
from datetime import datetime

from tide.core.feed_policy import BATCH_ID
from tide.core.feed_request import cache_scope
from tide.core.recommendation_intent import affinity
from tide.core.settings import SettingsStore, read_json
from tide.core.text import normalized, tokens
from tide.recommendation.quality.editorial import VERSION as EDITORIAL_VERSION
from tide.recommendation.quality.preference_policy import (
    card_excluded, current_policy, eligible, excluded_terms, matches_excluded, score,
)
from tide.recommendation.reading.behavior_feedback import rank
from tide.recommendation.reading.card_presentation import recommendation_class
from tide.recommendation.reading.small_tasks import TASK_POLICY_VERSION
from tide.recommendation.rules.diversity import spread_cards
from tide.sessions.user_synthesis import cached as cached_synthesis, card_affinity_scorer, filter_synthesis
from tide.sessions.user_understanding import relevance
from tide.sources.provenance import VERSION as SOURCE_POLICY_VERSION, article_key, methods, subscription_balanced, upgrade
from tide.sources.source_identity import (
    explicit_cjk_request, explicit_howto_request, explicit_skill_request,
    is_cjk_card_prose, is_cjk_material, is_skill_recommendation, low_quality_source_reason,
)


def delivery_balance(state, scope):
    rows = [e for e in state.get('exposures', []) if e.get('balanceScope') == scope]
    return {
        kind: sum(e.get('recommendationClass') == kind for e in rows)
        for kind in ('related', 'exploration')
    }


def personalized_balance(state, scope, request):
    empty = state.get('sessionAvailability', {}).get(scope, {}).get('count') == 0
    return not (empty or request.get('history') == 'off' or request.get('topics') or request.get('mode') == 'explore')


def balanced_inventory(cards, state, scope, request):
    return subscription_balanced(cards, state, request)


def exposure(card, now):
    entry = {
        'id': card['id'], 'title': card.get('title', ''), 'deliveredAt': now,
        'kind': 'artifact' if card.get('task') else 'knowledge',
        'editorialReview': card.get('editorialReview', {}),
        'interestIds': card.get('interestIds', []),
        'acquisition': card.get('acquisition', []),
        'sourcePolicyVersion': card.get('sourcePolicyVersion'),
        'externalReferences': [
            {k: r.get(k, '') for k in ('web_id', 'title', 'url', 'source', 'seed')}
            for r in card.get('externalReferences', [])
        ],
    }
    if is_skill_recommendation(card):
        entry['isSkillRecommendation'] = True
        if isinstance(card.get('skillMeta'), dict):
            entry['skillMeta'] = dict(card['skillMeta'])
    return entry


def is_replayable_card(card, now, request, policy, configured_prefs):
    """Authoritative receipt-replay check for a previously delivered card."""
    if not isinstance(card, dict):
        return False
    if card.get('validUntil', 0) <= now:
        return False
    if card.get('deferred') or card.get('feedback') in ('dismissed', 'known') or card.get('outcome'):
        return False
    if not eligible(card, policy) or card_excluded(card, request, configured_prefs):
        return False
    english_only = (
        request.get('language') == 'en'
        and request.get('materials') is None
        and not explicit_cjk_request(request)
    )
    if english_only and (is_cjk_card_prose(card) or any(
        not ref.get('seed') and methods(ref) != ['supplied'] and is_cjk_material(ref)
        for ref in card.get('externalReferences') or []
    )):
        return False
    return True


class ExposureIndex:
    """Build once per delivery, instead of re-tokenizing the full ledger per card."""
    def __init__(self, ledger):
        self.ids, self.titles, self.urls = set(), set(), set()
        self.words, self.postings = [], {}
        for card in ledger:
            self.add(card)

    def add(self, card, *, norm_title=None, urls=None, words=None):
        self.ids.add(card['id'])
        self.titles.add(normalized(card['title']) if norm_title is None else norm_title)
        if urls is None:
            self.urls.update(article_key(r['url']) for r in card.get('externalReferences', []) if r.get('url'))
        else:
            self.urls.update(urls)
        words = tokens(card['title']) if words is None else words
        index = len(self.words)
        self.words.append(words)
        for word in words:
            self.postings.setdefault(word, set()).add(index)

    def _matches_words(self, words):
        if not words:
            return False
        possible = set().union(*(self.postings.get(w, set()) for w in words))
        n_words = len(words)
        for i in possible:
            other = self.words[i]
            inter = len(words & other)
            if inter / max(1, n_words + len(other) - inter) > .6:
                return True
        return False

    def contains(self, card):
        if card['id'] in self.ids or normalized(card['title']) in self.titles:
            return True
        if any(article_key(r['url']) in self.urls for r in card.get('externalReferences', []) if r.get('url')):
            return True
        return self._matches_words(tokens(card['title']))

    def add_if_new(self, card):
        if card['id'] in self.ids:
            return False
        norm_title = normalized(card['title'])
        if norm_title in self.titles:
            return False
        urls = [article_key(r['url']) for r in card.get('externalReferences', []) if r.get('url')]
        if any(u in self.urls for u in urls):
            return False
        words = tokens(card['title'])
        if self._matches_words(words):
            return False
        self.add(card, norm_title=norm_title, urls=urls, words=words)
        return True


def inventory(store, state, scope, now, request=None, *, balance=True, channel='skill', return_pair=False, count_only=False):
    if channel not in ('skill', 'web'):
        raise ValueError('Invalid delivery channel.')
    ledger = state.setdefault('exposures', [])
    exposed_ids = {e['id'] for e in ledger}
    for card in state['cards']:
        if not card.get('cacheScope') and card['id'] not in exposed_ids:
            ledger.append(exposure(card, now))
            exposed_ids.add(card['id'])
    seen_ledger = list(ledger)
    if channel == 'web':
        seen_ids = set(exposed_ids)
        for card in state['cards']:
            if card.get('webShownAt') and card['id'] not in seen_ids:
                seen_ledger.append(exposure(card, card['webShownAt']))
                seen_ids.add(card['id'])
    index = ExposureIndex(seen_ledger)
    cfg = SettingsStore(store.settings_directory).get()
    policy = current_policy(state, scope, cfg['recommendationPreferences'])
    r = request or {}
    kinds = r.get('types', ['knowledge', 'artifact', 'todo'])
    want_skills_now = explicit_skill_request(r)
    english_only = r.get('language') == 'en' and r.get('materials') is None and not explicit_cjk_request(r)
    generic = (
        not any(r.get(k) for k in ('topics', 'excludeTopics', 'userMessage'))
        and r.get('context') is None and r.get('materials') is None
    )
    generic_skill_query = (
        want_skills_now and not r.get('excludeTopics') and not r.get('topics')
        and r.get('context') is None and r.get('materials') is None
    )
    base_scope = store.base_scope(r) if r.get('project') else scope
    batches = {}
    candidates = []
    for card in state['cards']:
        if card.get('review') or card.get('direction') == '理一理':
            continue
        if card.get('sourcePolicyVersion') != SOURCE_POLICY_VERSION:
            batch_id = card.get('batchId', '')
            if BATCH_ID.fullmatch(batch_id) and batch_id not in batches:
                batches[batch_id] = read_json(store.directory / 'batches' / (batch_id + '.json'), {})
            upgrade(card, batches.get(batch_id))
        if card.get('understandingVersion') and card.get('editorialReview', {}).get('version') != EDITORIAL_VERSION:
            continue
        kind = 'artifact' if card.get('task') else 'knowledge'
        if kind not in kinds or not eligible(card, policy) or card_excluded(card, r, cfg['recommendationPreferences']):
            continue
        shared = (
            (generic or (generic_skill_query and is_skill_recommendation(card)))
            and card.get('baseScope') == base_scope
            and card.get('language', 'zh-CN') == r.get('language', 'zh-CN')
        )
        already_seen = bool(card.get('deliveredAt') or (channel == 'web' and card.get('webShownAt')))
        if (card.get('cacheScope') != scope and not shared or already_seen or card.get('validUntil', 0) <= now
                or card.get('deferred') or card.get('feedback') or card.get('outcome') or not card.get('presentation')):
            continue
        if english_only and (is_cjk_card_prose(card) or any(
            not ref.get('seed') and methods(ref) != ['supplied'] and is_cjk_material(ref)
            for ref in card.get('externalReferences') or []
        )):
            continue
        if (not card.get('task') and not explicit_howto_request(r)
                and card.get('acquisition') != ['supplied']
                and any(not ref.get('seed') and methods(ref) != ['supplied'] and low_quality_source_reason(ref)
                        for ref in card.get('externalReferences') or [])):
            continue
        if card.get('task') and card.get('taskPolicyVersion') != TASK_POLICY_VERSION:
            continue
        if card.get('references') and not card.get('contextDependencies'):
            continue
        candidates.append(card)

    dependencies = {
        sid for card in candidates if card.get('references')
        for sid, version in card.get('contextDependencies', {}).items() if version
    }
    revisions = {}
    if dependencies:
        from tide.sessions.session_context import revisions as context_revisions
        revisions = read_json(store.directory / 'context-state.json', {}).get('revisions', {})
        revisions.update(context_revisions(store.settings_directory / 'session-context', dependencies))
    changed = {
        sid: revisions[sid] for card in candidates
        if card.get('externalReferences') and not card.get('task')
        for sid, version in card.get('contextDependencies', {}).items()
        if version and revisions.get(sid, version) != version
    }
    texts = {}
    if changed:
        from tide.sessions.session_context import current_user_texts
        texts = current_user_texts(store.settings_directory / 'session-context', changed)

    ready = []
    for card in candidates:
        if card.get('references') and any(
            version and revisions.get(sid, version) != version
            for sid, version in card.get('contextDependencies', {}).items()
        ):
            refs = card.get('references', [])
            if (card.get('task') or not card.get('externalReferences')
                    or not all(
                        any(
                            r.get('session_id') == sid and r.get('quote')
                            and any(r['quote'] in text for text in texts.get(sid, []))
                            for r in refs
                        )
                        for sid, version in card.get('contextDependencies', {}).items()
                        if version and revisions.get(sid, version) != version
                    )):
                continue
        if index.add_if_new(card):
            ready.append(card)
    if not ready:
        return ([], []) if return_pair else []

    if count_only and not (generic and r.get('currentContext')):
        if not balance and not return_pair:
            return ready
        if not any(is_skill_recommendation(c) for c in ready):
            balanced = balanced_inventory(ready, state, scope, r)
            return (balanced, ready) if return_pair else balanced

    result, categories, result_ids = [], set(), set()
    for card in ready:
        cat = card.get('category', '')
        if cat not in categories:
            result.append(card)
            categories.add(cat)
            result_ids.add(id(card))
    base = cache_scope(
        r.get('project', '.'), cfg, r.get('history', 'project'),
        r.get('external', 'cached'), r.get('mode', 'auto'), r.get('sources'),
    )
    products = read_json(store.settings_directory / 'user-understanding.json', {})
    product = products.get(base, products.get(scope, {}))
    weights = {o['id']: relevance(o, now) for o in product.get('items', [])}
    support_counts = {o['id']: int(o.get('supportCount', 1) or 1) for o in product.get('items', [])}
    saved_synthesis = (
        cached_synthesis(store.settings_directory, base) or cached_synthesis(store.settings_directory, scope)
    ) if r.get('history', 'project') != 'off' else {}
    excludes = excluded_terms(r, cfg['recommendationPreferences'])
    if saved_synthesis and excludes:
        saved_synthesis = filter_synthesis(saved_synthesis, exclude_fn=lambda fields: matches_excluded(fields, excludes))
    synth_affinity = card_affinity_scorer(saved_synthesis)

    def raw_interest(c):
        return max(
            (weights.get(i, 0) * (1.0 if support_counts.get(i, 1) >= 2 else .55) for i in c.get('interestIds', [])),
            default=0,
        )

    skill_boost = lambda c: (.5 if want_skills_now and is_skill_recommendation(c) else 0)
    standout_bonus = lambda c: (.12 if (c.get('editorialReview') or {}).get('priority') == 'standout' else 0)
    interest_signal = lambda c: max(.22 * raw_interest(c), synth_affinity(c))

    def expiry_rescue(c):
        if r.get('currentContext'):
            return 0
        ttl_left = (c.get('validUntil') or 0) - now
        if not (0 < ttl_left < 86400):
            return 0
        created_raw = c.get('createdAt')
        if created_raw:
            try:
                created_ts = datetime.fromisoformat(str(created_raw).replace('Z', '+00:00')).timestamp()
                if (c.get('validUntil') or 0) - created_ts < 48 * 3600:
                    return 0
            except ValueError:
                pass
        return .04 if (standout_bonus(c) > 0 or synth_affinity(c) >= .10) else 0

    explicit_tier = lambda c: score(c, policy)
    affinity_cache = {id(c): affinity(c, r, product) for c in ready}
    interest_cache = {id(c): interest_signal(c) for c in ready}
    soft_relevance = lambda c: affinity_cache[id(c)] + interest_cache[id(c)] + standout_bonus(c) + expiry_rescue(c) + skill_boost(c)
    relevance_bonus = lambda c: .25 * affinity_cache[id(c)] + .35 * interest_cache[id(c)] + (.02 if expiry_rescue(c) else 0) + skill_boost(c)
    ordered_pool = result + [c for c in ready if id(c) not in result_ids]
    ranked = rank(ordered_pool, state, explicit_tier, now, soft_score=soft_relevance)
    unbalanced = spread_cards(ranked, seen_ledger, explicit_tier, soft_bonus=relevance_bonus)

    if generic and r.get('currentContext') and unbalanced and not any(affinity_cache.get(id(c), 0) >= .15 for c in unbalanced):
        return ([], []) if return_pair else []
    balanced = balanced_inventory(unbalanced, state, scope, request or {}) if (balance or return_pair) else unbalanced
    if return_pair:
        if generic and r.get('currentContext') and balanced and not any(affinity_cache.get(id(c), 0) >= .15 for c in balanced):
            return [], []
        return balanced, unbalanced
    if generic and r.get('currentContext') and balanced and not any(affinity_cache.get(id(c), 0) >= .15 for c in balanced):
        return []
    return balanced if balance else unbalanced
