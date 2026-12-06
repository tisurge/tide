"""Discovery provenance and a shared subscription budget; independent of agents."""
from collections import deque
from tide.sources.source_identity import article_key, methods

VERSION = 2
# Soft target and hard cap: about one pure RSS card in every five content
# deliveries when stock exists; fewer is fine when it does not.
SUBSCRIPTION_WINDOW = 5
SUBSCRIPTION_MAX = 1


def subscription_allowance(content_count):
    return content_count * SUBSCRIPTION_MAX // SUBSCRIPTION_WINDOW


def merge_materials(items):
    """Merge duplicate URLs without losing a real search hit or a richer body."""
    result = {}
    for item in items:
        if not isinstance(item, dict) or not item.get('id'): continue
        key = article_key(item['url']) if item.get('url') else item['id']
        previous = result.get(key)
        combined = sorted(set(methods(item)) | set(methods(previous or {})))
        quality = lambda m: (m.get('evidenceType') in ('feed-body', 'page-excerpt', 'repo-readme'), len(m.get('text') or ''))
        richest = previous if previous and quality(previous) >= quality(item) else item
        result[key] = {**richest, 'discoveryMethods': combined}
        if previous: result[key]['id'] = previous['id']
        if item.get('scope') == 'connection' or (previous or {}).get('scope') == 'connection':
            result[key]['scope'] = 'connection'
        elif item.get('scope') == 'open-tech' or (previous or {}).get('scope') == 'open-tech':
            result[key]['scope'] = 'open-tech'
        from tide.sources.material_quality import qualified
        for candidate in (item, previous or {}):
            if qualified(candidate) and qualified({**result[key], 'materialQuality':candidate['materialQuality']}):
                result[key]['materialQuality'] = candidate['materialQuality']
                break
    return list(result.values())


def pure_subscription(card):
    if card.get('task') or card.get('review') or card.get('kind') in ('task', 'artifact', 'todo', 'review'):
        return False
    acquired = set(card.get('acquisition') or [])
    if not acquired:
        acquired = {method for ref in card.get('externalReferences', []) for method in methods(ref)}
    return acquired == {'subscription'}


def upgrade(card, batch=None):
    """Recover old stock provenance from saved evidence, never publisher names."""
    if card.get('sourcePolicyVersion') == VERSION: return
    backing = {m['id']: m for m in (batch or {}).get('materials', [])}
    found = {method for ref in card.get('externalReferences', [])
             for method in methods(backing.get(ref.get('web_id'), ref))}
    if found: card['acquisition'] = sorted(found)
    card['sourcePolicyVersion'] = VERSION


def content_card(card):
    return (card.get('kind') not in ('task', 'artifact', 'todo', 'review')
            and not card.get('task') and not card.get('review'))


def subscription_balanced(cards, state, request=None):
    """About one RSS-only recommendation in any five content deliveries when
    stock exists (hard cap; fewer is fine), plus at most one public Skill
    recommendation in any fifteen deliveries.

    When a subscription slot is open, promote a waiting pure-RSS card ahead of
    other content so search-heavy ranking cannot bury it; artifacts and todos
    still pass through in ranked order and neither earn nor consume quota.
    Runs under the shared delivery lock across hosts, scopes and batch sizes.
    """
    from tide.sources.source_identity import (
        SKILL_DELIVERY_WINDOW,
        explicit_skill_request,
        is_skill_recommendation,
    )
    enforce_skill_window = not explicit_skill_request(request)
    by_id = {card['id']: card for card in state.get('cards', [])}
    history = deque(maxlen=SUBSCRIPTION_WINDOW - 1)
    skill_history = deque(maxlen=SKILL_DELIVERY_WINDOW - 1)
    for exposure in state.get('exposures', []):
        card = {**by_id.get(exposure.get('id'), {}), **exposure}
        if exposure.get('sourcePolicyVersion') != VERSION and exposure.get('id') in by_id:
            card['acquisition'] = by_id[exposure['id']].get('acquisition', [])
        if content_card(card): history.append(pure_subscription(card))
        skill_history.append(is_skill_recommendation(card))
    pending = [
        (card, pure_subscription(card), is_skill_recommendation(card), content_card(card))
        for card in cards
    ]
    sub_all = sum(1 for _, is_sub, _, _ in pending if is_sub)
    sub_non_skill = sum(1 for _, is_sub, is_skill, _ in pending if is_sub and not is_skill)
    result = []
    while pending:
        allow_subscription = sum(history) < subscription_allowance(len(history) + 1)
        allow_skill = (not enforce_skill_window) or (not any(skill_history))
        prefer_subscription = allow_subscription and (sub_all > 0 if allow_skill else sub_non_skill > 0)
        index = None
        for i, (card, is_sub, is_skill, is_content) in enumerate(pending):
            if is_sub and not allow_subscription:
                continue
            if is_skill and not allow_skill:
                continue
            # Keep non-content cards in ranked order; only skip search/knowledge
            # content while a due RSS slot still needs filling.
            if prefer_subscription and is_content and not is_sub:
                continue
            index = i
            break
        if index is None: break
        card, is_sub, is_skill, is_content = pending.pop(index)
        if is_sub:
            sub_all -= 1
            if not is_skill:
                sub_non_skill -= 1
        result.append(card)
        if is_content: history.append(is_sub)
        skill_history.append(is_skill)
    return result
