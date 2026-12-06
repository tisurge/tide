"""Validate explicitly supplied JSON context and public material at client boundaries."""
import hashlib
import json
from pathlib import Path
from datetime import datetime, timezone
from tide.sessions.session_parser import clean_text
from tide.sessions.session_signals import session_signals
from tide.sessions.session_context import identify
from tide.sessions.snapshots import strip_notice
from tide.core.text import public_url


def load_input(path, limit=256*1024):
    path = Path(path).expanduser()
    if path.stat().st_size > limit:
        raise ValueError('The input file is too large. Provide only the text excerpts needed for this request.')
    return json.loads(path.read_text(encoding='utf-8'))


def context_sources(raw):
    """Explicit current-chat excerpts; tools, reasoning and harness notices stay out."""
    rows = raw.get('sessions', []) if isinstance(raw, dict) else []
    if not isinstance(rows, list) or len(rows) > 18:
        raise ValueError('Provide at most 18 context sessions.')
    out = []
    for i, row in enumerate(rows):
        if not isinstance(row, dict) or not isinstance(row.get('messages'), list):
            raise ValueError('Each context session requires a messages array.')
        messages = []
        for m in row['messages']:
            if not isinstance(m, dict) or m.get('role') not in ('user', 'assistant') or not isinstance(m.get('text'), str):
                continue
            if m.get('channel') in ('analysis', 'summary') or m.get('type') in ('reasoning', 'analysis'):
                continue
            text = clean_text(strip_notice(m['text']))
            if text:
                messages.append({'role': m['role'], 'text': text})
        if not any(m['role'] == 'user' for m in messages):
            continue
        source = {'id': 'session-current-'+str(i), 'source': '当前对话',
                  'title': str(row.get('title', '当前对话'))[:160], 'messages': messages}
        source.update(session_signals(source))
        out.append(identify(source))
    return out


def imported_materials(raw):
    rows = raw.get('materials', []) if isinstance(raw, dict) else []
    if not isinstance(rows, list) or len(rows) > 20:
        raise ValueError('Provide at most 20 external materials.')
    result = []
    for row in rows:
        if not isinstance(row, dict) or not public_url(row.get('url')):
            raise ValueError('External materials must retain their real, public HTTPS source URLs.')
        if any(not isinstance(row.get(k), str) or not row[k].strip() for k in ('title', 'text', 'source')):
            raise ValueError('External materials require title, text, source and url.')
        result.append({'id': 'web-'+hashlib.sha256(row['url'].encode()).hexdigest()[:20],
                       **{k: row[k][:cap] for k, cap in (('title', 300), ('text', 8000), ('source', 100), ('url', 2000))},
                       'published': str(row.get('published', ''))[:40], 'seed': False,
                       'evidenceType': 'agent-excerpt', 'fetchedAt': datetime.now(timezone.utc).isoformat()})
    return result
