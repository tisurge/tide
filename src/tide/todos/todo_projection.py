"""Local topic/language view identity and lookup; no todo generation or storage."""
import hashlib
import json
from tide.core.feed_request import query_key
from tide.sources.source_identity import EAST_ASIAN_RE, explicit_cjk_request, is_cjk_card_prose


def view_key(request):
    criteria = query_key(request)
    return hashlib.sha256(json.dumps(criteria, sort_keys=True).encode()).hexdigest()[:24]


def key(request):
    criteria = query_key(request)
    if criteria == {'language': 'zh-CN', 'topics': [], 'excludeTopics': []}:
        return ''
    return view_key(request)


def has_cjk_prose(item):
    text = f"{item.get('title', '')} {item.get('summary', '')} {item.get('nextStep', '')}"
    return bool(EAST_ASIAN_RE.search(text))


def _evidence_has_cjk(item):
    quotes = [e.get('quote', '') for e in (item.get('intentEvidence') or ()) if isinstance(e, dict)]
    titles = [s.get('title', '') for s in (item.get('sources') or ()) if isinstance(s, dict)]
    return bool(EAST_ASIAN_RE.search(' '.join([*quotes, *titles])))


def needs_language_projection(item, request):
    req = request or {}
    lang = req.get('language', 'zh-CN')
    if lang == 'zh-CN':
        if has_cjk_prose(item):
            return False
        return _evidence_has_cjk(item) or view_key(req) in (item.get('views') or {})
    if lang == 'en' and not explicit_cjk_request(req):
        return is_cjk_card_prose({'title': item.get('title', ''), 'hook': f"{item.get('summary', '')} {item.get('nextStep', '')}"})
    return False


def projected(item, request):
    req = request or {}
    query = key(req)
    lang = req.get('language', 'zh-CN')
    if not query:
        if not needs_language_projection(item, req):
            return item
        variant = item.get('views', {}).get(view_key(req))
        if not variant or variant.get('version') != item['version'] or not variant.get('matches'):
            return None
        if not has_cjk_prose(variant):
            return None
        return {**item, 'preferenceAssessment': variant.get('preferenceAssessment', {}), 'language': 'zh-CN',
                **{k: variant[k] for k in ('title', 'summary', 'nextStep', 'presentation')}}
    variant = item.get('views', {}).get(query)
    if not variant or variant.get('version') != item['version'] or not variant.get('matches'):
        return None
    if lang == 'en' and not explicit_cjk_request(req):
        if is_cjk_card_prose({'title': variant.get('title', ''), 'hook': f"{variant.get('summary', '')} {variant.get('nextStep', '')}"}):
            return None
    elif lang == 'zh-CN' and not has_cjk_prose(variant):
        return None
    return {**item, 'preferenceAssessment': variant.get('preferenceAssessment', {}), 'language': lang,
            **{k: variant[k] for k in ('title', 'summary', 'nextStep', 'presentation')}}


def _valid_delivered_view(view):
    return (
        isinstance(view, dict)
        and all(isinstance(view.get(k), str) and view[k].strip() for k in ('title', 'summary', 'nextStep'))
    )


def delivered_snapshot(item, *, channel=None, language=None):
    """Return a version- and language-validated delivered view snapshot (Web or Skill), or None."""
    if not isinstance(item, dict):
        return None
    version = item.get('version')
    if version is None:
        return None
    candidates = []
    if item.get('webShownVersion') == version and _valid_delivered_view(item.get('webDeliveredView')):
        candidates.append((
            'web',
            float(item.get('webShownAt') or 0),
            item.get('webDeliveredLanguage'),
            item['webDeliveredView'],
        ))
    if item.get('shownVersion') == version and _valid_delivered_view(item.get('deliveredView')):
        candidates.append((
            'skill',
            float(item.get('lastShown') or 0),
            item.get('deliveredLanguage'),
            item['deliveredView'],
        ))
    if not candidates:
        return None
    if channel == 'web':
        candidates.sort(key=lambda c: (0 if c[0] == 'web' else 1, -c[1]))
    elif channel == 'skill':
        candidates.sort(key=lambda c: (0 if c[0] == 'skill' else 1, -c[1]))
    else:
        candidates.sort(key=lambda c: (-c[1], 0 if c[0] == 'skill' else 1))
    for _ch, _at, lang, view in candidates:
        if language is not None and lang != language:
            continue
        fields = {k: view[k] for k in ('title', 'summary', 'nextStep')}
        if isinstance(view.get('presentation'), str) and view['presentation'].strip():
            fields['presentation'] = view['presentation']
        candidate = {**item, **fields}
        if lang in ('en', 'zh-CN'):
            candidate['language'] = lang
        if language == 'en' and is_cjk_card_prose({
            'title': candidate.get('title', ''),
            'hook': f"{candidate.get('summary', '')} {candidate.get('nextStep', '')}",
        }):
            continue
        if language == 'zh-CN' and not has_cjk_prose(candidate):
            continue
        return candidate
    return None
