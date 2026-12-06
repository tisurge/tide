"""Invocation intent shared by selection, retrieval and writing; never saved as interests."""
import hashlib
import re
from datetime import datetime, timezone

from tide.core.text import lexical_tokens as tokens


def normalize(raw):
    result = {}
    for key, maximum in (('userMessage', 2000), ('currentContext', 1200)):
        value = raw.get(key)
        if value is None:
            continue
        if not isinstance(value, str) or len(value) > maximum:
            raise ValueError(f'{key} must be text of at most {maximum} characters.')
        value = ' '.join(value.split())
        if key == 'userMessage' and re.fullmatch(r'(?i)[/$]?tide|next batch[.!]?|下一批[。！]?|换一批[。！]?', value):
            value = ''
        if value:
            result[key] = value
    return result


def criteria(request):
    return {k: request.get(k) for k in ('types', 'topics', 'excludeTopics', 'language', 'userMessage')}


def search_phrases(text):
    """Keep a broad domain anchor before optional clauses; never slice a query."""
    clauses = [c.strip() for c in re.split(r'[：:；;。!?！？、\n]+', text) if c.strip()]
    if not clauses:
        return []
    anchor = clauses[0]
    candidates = [anchor] + [anchor + ' ' + c for c in clauses[1:]]
    return list(dict.fromkeys(q for q in candidates if 4 <= len(q) <= 160))[:2]


def overlay(product, request):
    """Request-local search inputs. A host summary is not a quoted user observation."""
    texts = [*request.get('topics', []), request.get('currentContext')]
    # Explicit prose includes negatives and formatting requests, not just topics.
    # Prefer the host's domain summary/topic flags for retrieval; keep the full
    # request separately as mandatory writing criteria.
    if not any(texts):
        texts = [request.get('userMessage')]
    rows = []
    for text in dict.fromkeys(t for t in texts if t):
        rows.append({
            'id': 'invocation-' + hashlib.sha256(text.encode()).hexdigest()[:20],
            'kind': 'interest', 'subject': text[:160], 'text': text,
            'keywords': search_phrases(text), 'searchQueries': search_phrases(text),
            'searchEligible': True, 'transient': True, 'supportCount': 1,
            'updated': datetime.now(timezone.utc).isoformat(),
        })
    version = hashlib.sha256((product.get('version', '') + '|'.join(r['id'] for r in rows)).encode()).hexdigest() if rows else product.get('version')
    return {**product, 'version': version, 'items': rows + product.get('items', [])}


def affinity(card, request, product):
    """A bounded soft boost, never an eligibility test or an extra model call."""
    context = request.get('currentContext', '')
    if not context:
        return 0
    if 'invocation-' + hashlib.sha256(context.encode()).hexdigest()[:20] in card.get('interestIds', []):
        return .75
    wanted = tokens(context)
    if not wanted:
        return 0
    review = card.get('editorialReview') or {}
    text = ' '.join([
        *(str(card.get(k, '')) for k in ('title', 'hook', 'presentation', 'category')),
        *(str(review.get(k, '')) for k in ('topic', 'entity', 'concept', 'finding', 'readerQuestion') if isinstance(review, dict)),
        *(str(r.get('title', '')) for r in card.get('externalReferences', []) if isinstance(r, dict)),
    ])
    ids = set(card.get('interestIds', []))
    text += ' ' + ' '.join(
        o.get('subject', '') + ' ' + o.get('text', '')
        for o in product.get('items', []) if o.get('id') in ids
    )
    return min(.75, len(tokens(text) & wanted) / max(1, min(8, len(wanted))))
