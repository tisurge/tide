"""Local provenance and engagement signals; never infer interest from AI volume."""
import re
from tide.sessions.snapshots import is_notice


def opening_origin(text):
    """Inspect only the opening user turn, not later quotations of a handoff."""
    if not isinstance(text, str):
        return 'organic', ''
    text = text.strip()
    marker = re.search(r'\[tide-(?:topic|card):((?:idea|todo)-[a-f0-9]{24})\]\s*$', text)
    if marker:
        return 'recommendation', marker[1]
    # Handoffs without a marker: sent before markers existed, or the user deleted it.
    if ((text.startswith('我想先了解这个话题：')
         and ('首轮请先给我一段有实质信息的科普' in text or '首轮请按顺序讲清这些问题' in text))
            or (text.startswith(('我想聊：', '我想和你继续探讨这个话题：'))
                and ('先说一个具体例子或你的看法，再问我一个容易接着聊的问题' in text
                     or '先回应一个有价值的切入点，再提出一个具体问题' in text))):
        return 'recommendation', ''
    return 'organic', ''


def session_signals(item):
    messages = item.get('messages') or ([{'role': 'user', 'text': item['raw']}] if item.get('raw') else [])
    opening = next((m.get('text', '') for m in messages if isinstance(m, dict) and m.get('role') == 'user'
                    and not is_notice(m.get('text'))), '')
    origin, topic = opening_origin(opening)
    # Parsed files carry full-stream counts even when messages have been trimmed.
    if item.get('origin') == 'recommendation':
        origin, topic = 'recommendation', item.get('originTopicId', topic)
    turns, last_role = 0, None
    for m in messages:
        if (not isinstance(m, dict) or m.get('role') not in ('user', 'assistant') or not m.get('text')
                or (m['role'] == 'user' and is_notice(m['text']))):
            continue
        if m['role'] == 'user' and last_role != 'user':
            turns += 1
        last_role = m['role']
    count = item.get('userTurnCount')
    if isinstance(count, int) and not isinstance(count, bool) and count >= 0:
        turns = count
    followups = max(0, turns-1)
    weight = min(.8, round(.2 + .1*followups, 2)) if origin == 'recommendation' else 1.0
    return {'origin': origin, 'originTopicId': topic, 'userTurnCount': turns,
            'followupCount': followups, 'interestWeight': weight}


def interest_weight(item):
    return session_signals(item)['interestWeight']


class HistoryAllocator:
    """Weighted fair allocation, shared across pools/refills within one batch."""
    def __init__(self, sources):
        self.sources = sources
        self.uses = {s['id']: 0 for s in sources}

    def take(self, candidates=None):
        source = max(self.sources if candidates is None else candidates, key=lambda s: interest_weight(s)/(1+self.uses[s['id']]))
        self.uses[source['id']] += 1
        return source
