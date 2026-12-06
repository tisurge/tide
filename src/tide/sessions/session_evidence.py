"""Stable conversation evidence identities and cheap local transcript measures."""
import hashlib
import json
import re
import time
from datetime import datetime, timezone
from tide.sessions.snapshots import user_chars, SOURCE_BUDGET, snapshot_messages
from tide.sessions.session_signals import session_signals


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def history_evidence(source):
    """Stable user-evidence identity; assistant edits and UI timestamps are not new intent."""
    messages = [m.get('text','') for m in source.get('messages',[]) if m.get('role') == 'user']
    return {'session_id':source['id'], 'version':source.get('userEvidenceVersion') or fingerprint(messages)}


def normalize(text):
    return re.sub(r'\s+', '', text).lower()


def session_user_chars(item):
    """What the user wrote in their own words, counted on the full stream when the reader did; None if unknown."""
    value = item.get('userChars')
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if not item.get('messages'):
        return None
    return user_chars(item['messages'], session_signals(item)['origin'] == 'recommendation')


def session_age_days(source, now=None):
    try:
        stamp = datetime.fromisoformat(str(source.get('updated', '')).replace('Z', '+00:00'))
    except ValueError:
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return max(0, ((time.time() if now is None else now)-stamp.timestamp())/86400)


def text_mark(text):
    return hashlib.sha256(text.encode('utf-8', 'replace')).hexdigest()[:16]


def last_user_mark(messages):
    """Where the user side of a snapshot ends: a hash of its last user turn, for novelty next time."""
    users = [m['text'] for m in messages if isinstance(m, dict) and m.get('role') == 'user' and isinstance(m.get('text'), str)]
    return text_mark(users[-1]) if users else None


def novelty_start(messages, mark):
    """Index of the first message after the last user turn the previous profile saw; None if unknown or nothing new."""
    if not isinstance(mark, str):
        return None
    for i in range(len(messages)-1, -1, -1):
        m = messages[i]
        if isinstance(m, dict) and m.get('role') == 'user' and isinstance(m.get('text'), str) and text_mark(m['text']) == mark:
            return i+1 if any(isinstance(x, dict) and x.get('role') == 'user' for x in messages[i+1:]) else None
    return None


def source_snapshot(item, budget=SOURCE_BUDGET):
    messages = item.get('messages', [])
    if not messages and item.get('raw'):
        messages = [{'role': 'user', 'text': item['raw']}]
    messages = [m for m in messages if isinstance(m, dict) and m.get('role') in ('user', 'assistant') and isinstance(m.get('text'), str)]
    signals = session_signals(item)
    evidence_version = history_evidence({**item,'messages':messages})['version']
    return {**signals, **({'contextVersion': item['contextVersion']} if item.get('contextVersion') else {}),
            'userEvidenceVersion':evidence_version, 'id': item['id'], 'source': str(item.get('source', '手动导入'))[:30], 'title': str(item.get('title', '未命名'))[:160],
            'hostId': str(item.get('hostId', ''))[:300], 'hostName': str(item.get('hostName', ''))[:100],
            'updated': str(item.get('updated', ''))[:40], 'project': str(item.get('project', ''))[:100],
            'messages': snapshot_messages(messages, signals['origin'] == 'recommendation', budget, notes=False)}
