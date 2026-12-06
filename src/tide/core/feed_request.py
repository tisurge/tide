"""Channel-independent recommendation requests; normalization never persists settings."""
import hashlib
import json
from pathlib import Path

from tide.core.clients import execution_context
from tide.core.language import locale_language
from tide.core.recommendation_intent import normalize
from tide.core.settings import SOURCES, permitted_sources, validate_defaults


class ReceiptConflict(ValueError):
    """The saved delivery belongs to different request criteria."""


def normalize_request(raw, settings):
    if not isinstance(raw, dict):
        raise ValueError('The recommendation request must be a JSON object.')
    mapped = dict(raw)
    if mapped.get('count') is None and mapped.get('limit') is not None:
        mapped['count'] = mapped['limit']
    if mapped.get('topics') is None and isinstance(mapped.get('topic'), str) and mapped['topic'].strip():
        mapped['topics'] = [mapped['topic'].strip()]
    if mapped.get('types') is None and isinstance(mapped.get('type'), str):
        shorthand = mapped['type']
        if shorthand in ('knowledge', 'artifact', 'todo'):
            mapped['types'] = [shorthand]
        elif shorthand == 'reading':
            mapped['types'] = ['knowledge']
        elif shorthand == 'skill':
            mapped['types'] = ['knowledge']
            if not mapped.get('topics'):
                mapped['topics'] = ['skills.sh']
    raw = mapped
    defaults = settings['defaults']
    values = {k: raw.get(k) if raw.get(k) is not None else defaults[k] for k in defaults}
    mode = raw.get('mode') if raw.get('mode') is not None else 'auto'
    if mode not in ('auto', 'learn', 'tasks'):
        raise ValueError('Invalid recommendation mode.')
    if raw.get('types') is None and mode != 'auto':
        values['types'] = ['knowledge'] if mode == 'learn' else ['artifact', 'todo']
    if raw.get('project') and raw.get('history') is None:
        values['history'] = 'project'
    values = validate_defaults(values)
    if values['language'] == 'auto':
        values['language'] = locale_language(raw.get('locale'))
    values['project'] = str(Path(values['project'] or '.').expanduser().resolve())
    sources = raw.get('sources')
    if sources is not None and (not isinstance(sources, list) or any(s not in SOURCES for s in sources)):
        raise ValueError('Invalid session source.')
    external = raw.get('external') if raw.get('external') is not None else 'cached'
    if external not in ('cached', 'refresh', 'off'):
        raise ValueError('Invalid public-source mode.')
    execution = execution_context(raw.get('agent'), raw.get('execution'))
    return {
        **values,
        **normalize(raw),
        'mode': mode,
        'external': external,
        'sources': sources,
        **({'execution': execution} if execution else {}),
        **{k: raw[k] for k in ('context', 'materials') if raw.get(k) is not None},
    }


def query_key(request):
    """Count/type are delivery filters. Language/topic constraints affect generated stock."""
    value = {
        'language': request.get('language', 'zh-CN'),
        'topics': sorted(set(request.get('topics', []))),
        'excludeTopics': sorted(set(request.get('excludeTopics', []))),
    }
    if request.get('userMessage'):
        value['userMessage'] = request['userMessage']
    supplied = {k: request[k] for k in ('context', 'materials') if request.get(k) is not None}
    if supplied:
        value['inputHash'] = hashlib.sha256(json.dumps(supplied, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return value


def receipt_key(request, count, *, canonical=True):
    value = dict(request)
    value.pop('execution', None)  # Delivery is shared across hosts, just like stock.
    value.pop('agent', None)
    value['count'] = count
    if canonical:
        for key in ('types', 'topics', 'excludeTopics', 'sources'):
            if value.get(key) is not None:
                value[key] = sorted(set(value[key]))
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def cache_scope(project, cfg, history='project', external='cached', mode='auto', sources=None):
    allowed = sorted(permitted_sources({'sources': sources}, cfg))
    value = [
        '*' if history == 'all' else str(Path(project).expanduser().resolve()),
        history,
        mode,
        allowed,
        sorted(cfg['excludedProjects']),
        external != 'off' and cfg['external'],
        cfg['focus'],
    ]
    extra = {
        k: cfg.get(k)
        for k, default in [
            ('disabledFeeds', []),
            ('sourcePreferences', {}),
            ('socialSearch', True),
            ('siteMining', False),
            ('remoteSessions', False),
            ('remoteHosts', []),
        ]
        if cfg.get(k, default) != default
    }
    if extra:
        value.append(extra)
    return hashlib.sha256(json.dumps(value, ensure_ascii=False).encode()).hexdigest()[:24]
