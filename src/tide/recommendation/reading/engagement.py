"""Closed loop: what the user did in a session that started from a card. Rules only, no model calls.

Reads the parsed session the scan already has (local or remote, Codex or Cursor); the
handoff opening is the card's words, so it counts neither as a turn nor as user text.
"""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
from tide.sessions.session_signals import session_signals
from tide.sessions.snapshots import user_chars, is_notice

# Signal strengths used by feed_ranking: a card handed off but never answered is worth an
# 'opened' click; one follow-up is real engagement; a long or returned-to session is more.
LEVELS = ('glance', 'engaged', 'deep')
DEEP_FOLLOWUPS, DEEP_CHARS = 5, 800
# A file modified much later than its last message says nothing about the conversation.
END_SLACK = timedelta(hours=2)
MAX_SESSIONS = 8


def moment(value):
    if not isinstance(value, str) or not value:
        return None
    try:
        stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        return None
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


def level(followups, chars, returned):
    if followups <= 0:
        return 'glance'
    return 'deep' if followups >= DEEP_FOLLOWUPS or chars >= DEEP_CHARS or returned else 'engaged'


HOST_SOURCES = {
    'cursor': 'Cursor',
    'trae': 'Trae',
    'traex': 'TraeX',
    'claude': 'Claude Code',
    'claude-code': 'Claude Code',
    'codex': 'Codex',
}
_MENU_LIST = re.compile(r'(?m)^\s*1[\.\)、]\s+.+\n[\s\S]*?^\s*2[\.\)、]\s+')
_TIDE_INVOKE = re.compile(r'^\s*(?:[/$]tide(?:\b|\s|$)|tide\s*$|换一批[。！!]?$|下一批[。！!]?$|next batch[.!]?$)', re.I)
_BARE_PICK_RE = re.compile(r'^\s*#?([1-9])(?:\s*[,，、和&/]\s*#?([1-9]))*\s*[.。!！?？]?\s*$')
_EXPLICIT_PICK_RE = re.compile(
    r'第\s*([1-9])(?![0-9])\s*(?:个|条|项|张|篇)'
    r'|(?:展开|聊聊|说说|看看|讲讲|细说|详细|试一试|做一下|开始|打开|安装|选)\s*(?:第\s*)?#?([1-9])(?![0-9])(?:\s*(?:个|条|项|张|篇))?'
    r'|\b(?:item|option|card|number|pick|explore|try|start|open|explain|discuss|about)\s*#?([1-9])(?![0-9])\b',
    re.I,
)


def _extract_picked_indices(text, max_index):
    cleaned = str(text or '').strip()
    if not cleaned or len(cleaned) > 120 or max_index <= 0:
        return []
    found = []
    if _BARE_PICK_RE.match(cleaned):
        for raw in re.findall(r'[1-9]', cleaned):
            num = int(raw)
            if 1 <= num <= max_index and num not in found:
                found.append(num)
        return found
    for match in _EXPLICIT_PICK_RE.finditer(cleaned):
        raw = next((g for g in match.groups() if g), '')
        if raw:
            num = int(raw)
            if 1 <= num <= max_index and num not in found:
                found.append(num)
    return found


def _norm_text(value):
    return re.sub(r'[\s\W_]+', '', str(value or '').casefold())


def _paths_compatible(left, right):
    if not left or not right:
        return True
    try:
        a = Path(left).expanduser().resolve()
        b = Path(right).expanduser().resolve()
        return a == b or a in b.parents or b in a.parents
    except OSError:
        return True


def skill_level(followups, chars, returned, edits=None, action='selected'):
    has_edits = isinstance(edits, int) and not isinstance(edits, bool) and edits > 0
    if followups <= 0:
        return 'engaged' if (has_edits and action == 'started') else 'glance'
    if (returned or followups >= 4 or chars >= 600
            or (has_edits and edits >= 2 and followups >= 2)
            or (has_edits and action == 'started' and followups >= 2)):
        return 'deep'
    return 'engaged'


def _locate_skill_anchor(messages, ev, terms_fn):
    cid = str(ev.get('cardId', '')).strip()
    if not cid:
        return None
    selected_at = float(ev.get('selectedAt') or 0)
    norm_title = _norm_text(ev.get('title', ''))
    title_terms = set(ev.get('titleTerms') or ())
    card_terms = set(ev.get('terms') or ())
    # 1. Explicit card marker or ID inside any message.
    for idx, msg in enumerate(messages):
        text = str(msg.get('text', ''))
        if cid in text:
            if msg.get('role') == 'user':
                reply_idx = idx + 1 if (idx + 1 < len(messages) and messages[idx + 1].get('role') == 'assistant') else idx
                return idx, reply_idx
            key_idx = idx - 1 if (idx > 0 and messages[idx - 1].get('role') == 'user') else idx
            return key_idx, idx
    # 2. Title or distinctive card-term match around selectedAt.
    candidates = []
    for idx, msg in enumerate(messages):
        text = str(msg.get('text', ''))
        stamp = moment(msg.get('timestamp'))
        if stamp and selected_at > 0:
            delta = stamp.timestamp() - selected_at
            if delta < -120 or delta > 14400:
                continue
        norm_msg = _norm_text(text)
        title_hit = len(norm_title) >= 5 and norm_title in norm_msg
        msg_terms = terms_fn(text)
        term_hit = (
            (len(title_terms) >= 2 and len(msg_terms & title_terms) >= max(2, (len(title_terms) + 1) // 2))
            or (len(card_terms) >= 3 and len(msg_terms & card_terms) >= max(3, (len(card_terms) + 2) // 3))
        )
        if not (title_hit or term_hit):
            continue
        is_menu = msg.get('role') == 'assistant' and bool(_MENU_LIST.search(text))
        time_dist = abs(stamp.timestamp() - selected_at) if (stamp and selected_at > 0) else 1e9
        candidates.append((idx, msg.get('role'), is_menu, title_hit, time_dist))
    if not candidates:
        return None
    # Prefer the post-selection assistant expansion closest to selected_at over a numbered batch menu,
    # while anchoring the stable key on the triggering user turn when present.
    non_menu_assistant = [row for row in candidates if row[1] == 'assistant' and not row[2]]
    if non_menu_assistant:
        non_menu_assistant.sort(key=lambda row: (not row[3], row[4], row[0]))
        idx = non_menu_assistant[0][0]
        key_idx = idx - 1 if (idx > 0 and messages[idx - 1].get('role') == 'user') else idx
        return key_idx, idx
    candidates.sort(key=lambda row: (row[2], not row[3], row[4], row[0]))
    first_idx, first_role, first_menu, _, _ = candidates[0]
    if first_menu:
        # If the user chose an item right after the menu and the assistant replied, anchor on that pick turn.
        if (first_idx + 2 < len(messages)
                and messages[first_idx + 1].get('role') == 'user'
                and len(str(messages[first_idx + 1].get('text', '')).strip()) <= 60
                and messages[first_idx + 2].get('role') == 'assistant'):
            reply_terms = terms_fn(str(messages[first_idx + 2].get('text', '')))
            if not (title_terms | card_terms) or (reply_terms & (title_terms | card_terms)):
                return first_idx + 1, first_idx + 2
        return None
    if first_role == 'user':
        reply_idx = first_idx + 1 if (first_idx + 1 < len(messages) and messages[first_idx + 1].get('role') == 'assistant') else first_idx
        return first_idx, reply_idx
    return first_idx, first_idx


def skill_session_engagements(item, selection_events, tz=None):
    """Associate recorded Skill get/start selections with follow-up turns in local sessions."""
    from tide.recommendation.rules.feed_ranking import terms
    messages = [m for m in item.get('messages') or []
                if isinstance(m, dict) and m.get('role') in ('user', 'assistant') and m.get('text')]
    if not messages or not selection_events:
        return []
    updated = moment(item.get('updated'))
    updated_ts = updated.timestamp() if updated else 0
    source_name = str(item.get('source', '')).strip()
    item_cwd = str(item.get('cwd', '')).strip()
    full_text = '\n'.join(str(m.get('text', '')) for m in messages)
    anchors = {}
    for ev in selection_events:
        if not isinstance(ev, dict) or not ev.get('cardId'):
            continue
        selected_at = float(ev.get('selectedAt') or 0)
        if updated_ts > 0 and selected_at > 0 and updated_ts < selected_at - 120:
            continue
        host = HOST_SOURCES.get(str(ev.get('agent', '')).casefold())
        if host and source_name and host != source_name:
            continue
        explicit_id = str(ev['cardId']) in full_text
        if not explicit_id and not _paths_compatible(ev.get('project', ''), item_cwd):
            continue
        located = _locate_skill_anchor(messages, ev, terms)
        if located is None:
            continue
        key_idx, reply_idx = located
        prev = anchors.get(key_idx)
        if prev is None or float(ev.get('selectedAt') or 0) >= float(prev[1].get('selectedAt') or 0):
            anchors[key_idx] = (reply_idx, ev)
    if not anchors:
        return []
    ordered = sorted(anchors.items(), key=lambda pair: pair[0])
    results = []
    raw_edits = item.get('codeEdits')
    valid_edits = raw_edits if isinstance(raw_edits, int) and not isinstance(raw_edits, bool) and raw_edits >= 0 else None
    for pos, (key_idx, (reply_idx, ev)) in enumerate(ordered):
        stop_idx = ordered[pos + 1][0] if pos + 1 < len(ordered) else len(messages)
        for idx in range(reply_idx + 1, stop_idx):
            if messages[idx].get('role') == 'user' and _TIDE_INVOKE.match(str(messages[idx].get('text', '')).strip()):
                stop_idx = idx
                break
        post_messages = messages[reply_idx + 1 : stop_idx]
        followups, last_role = 0, None
        user_post = []
        for msg in post_messages:
            if msg['role'] == 'user' and is_notice(msg.get('text')):
                continue
            if msg['role'] == 'user':
                user_post.append(msg)
                if last_role != 'user':
                    followups += 1
            last_role = msg['role']
        chars = user_chars(user_post, False)
        span_messages = messages[key_idx : stop_idx]
        stamps = sorted(s for m in span_messages if (s := moment(m.get('timestamp'))))
        selected_at = float(ev.get('selectedAt') or 0)
        start = stamps[0] if stamps else (datetime.fromtimestamp(selected_at, timezone.utc) if selected_at > 0 else None)
        end = stamps[-1] if stamps else None
        if updated and end and end <= updated <= end + END_SLACK and pos == len(ordered) - 1:
            end = updated
        elif updated and not end and pos == len(ordered) - 1:
            end = updated
        user_days = sorted({s.astimezone(tz).date() for m in span_messages
                            if m['role'] == 'user' and (s := moment(m.get('timestamp')))})
        returned = len(user_days) > 1
        edits = valid_edits if (pos == len(ordered) - 1 or ev.get('action') == 'started') else None
        lvl = skill_level(followups, chars, returned, edits, ev.get('action', 'selected'))
        sid = str(item.get('id', ''))[:64]
        session_key = f'{sid}#{key_idx}'
        results.append({
            'topicId': ev['cardId'],
            'sessionId': session_key,
            'evidenceSource': 'explicit',
            'source': source_name[:30],
            'machine': str(item.get('hostName') or '本机')[:100],
            'followups': followups,
            'userChars': chars,
            'minutes': round(max(0, (end - start).total_seconds()) / 60) if (start and end) else None,
            'activeDays': len(user_days),
            'returned': returned,
            'codeEdits': edits,
            'started': start.isoformat() if start else '',
            'lastActive': (end or updated).isoformat() if (end or updated) else '',
            'level': lvl,
        })
    return results


def delivery_session_engagements(item, deliveries, tz=None):
    """Infer post-delivery card engagement from local chat transcripts even without `tide get`."""
    from tide.recommendation.rules.feed_ranking import terms
    messages = [m for m in item.get('messages') or []
                if isinstance(m, dict) and m.get('role') in ('user', 'assistant') and m.get('text')]
    if len(messages) < 2 or not deliveries:
        return []
    delivery_list = [
        d for d in (deliveries.values() if isinstance(deliveries, dict) else deliveries)
        if isinstance(d, dict) and isinstance((d.get('result') or {}).get('cards'), list)
    ]
    if not delivery_list:
        return []
    delivery_list.sort(key=lambda d: float(d.get('deliveredAt') or 0), reverse=True)
    delivery_list = delivery_list[:80]
    updated = moment(item.get('updated'))
    updated_ts = updated.timestamp() if updated else 0
    source_name = str(item.get('source', '')).strip()
    item_cwd = str(item.get('cwd', '')).strip()
    norm_messages = [_norm_text(m.get('text', '')) for m in messages]
    raw_edits = item.get('codeEdits')
    valid_edits = raw_edits if isinstance(raw_edits, int) and not isinstance(raw_edits, bool) and raw_edits >= 0 else None

    matched_anchors = []
    seen_pairs = set()
    for delivery in delivery_list:
        delivered_at = float(delivery.get('deliveredAt') or 0)
        if updated_ts > 0 and delivered_at > 0 and updated_ts < delivered_at - 120:
            continue
        req = delivery.get('request') if isinstance(delivery.get('request'), dict) else {}
        exec_info = req.get('execution') if isinstance(req.get('execution'), dict) else {}
        agent = str(exec_info.get('host') or exec_info.get('agent') or req.get('agent') or '').strip()
        host = HOST_SOURCES.get(agent.casefold())
        if host and source_name and host != source_name:
            continue
        cards = [
            c for c in (delivery.get('result') or {}).get('cards', [])
            if isinstance(c, dict) and isinstance(c.get('id'), str) and c.get('id') and isinstance(c.get('title'), str) and c.get('title').strip()
        ]
        if not cards:
            continue
        req_proj = str(req.get('project') or '').strip()
        if len(cards) == 1 and req_proj and item_cwd and not _paths_compatible(req_proj, item_cwd):
            continue
        norm_titles = [_norm_text(c['title']) for c in cards]
        min_hits = 2 if len(cards) >= 2 else 1
        for menu_idx, msg in enumerate(messages[:-1]):
            if msg.get('role') != 'assistant':
                continue
            msg_stamp = moment(msg.get('timestamp'))
            if msg_stamp and delivered_at > 0:
                delta = msg_stamp.timestamp() - delivered_at
                if delta < -300 or delta > 7200:
                    continue
            norm_menu = norm_messages[menu_idx]
            title_hits = sum(1 for nt in norm_titles if len(nt) >= 6 and nt in norm_menu)
            if title_hits < min_hits:
                continue
            # Find the immediate user follow-up after this batch display.
            user_idx = menu_idx + 1
            while user_idx < len(messages) and messages[user_idx].get('role') == 'user' and is_notice(messages[user_idx].get('text')):
                user_idx += 1
            if user_idx >= len(messages) or messages[user_idx].get('role') != 'user':
                continue
            user_text = str(messages[user_idx].get('text', '')).strip()
            if not user_text or _TIDE_INVOKE.match(user_text):
                continue
            picked = []
            picked_indices = _extract_picked_indices(user_text, len(cards))
            if picked_indices:
                picked = [cards[n - 1] for n in picked_indices]
                bare_pick = bool(_BARE_PICK_RE.match(user_text))
            else:
                bare_pick = False
                u_norm = norm_messages[user_idx]
                u_terms = terms(user_text)
                reply_terms = terms(str(messages[user_idx + 1].get('text', ''))) if (
                    user_idx + 1 < len(messages) and messages[user_idx + 1].get('role') == 'assistant'
                ) else set()
                scored = []
                for card, nt in zip(cards, norm_titles):
                    t_terms = terms(card['title'])
                    u_overlap = len(u_terms & t_terms)
                    direct_sub = len(nt) >= 6 and nt in u_norm
                    if direct_sub or (u_overlap >= 2 and (not reply_terms or bool(reply_terms & t_terms))):
                        scored.append((1 if direct_sub else 0, u_overlap, card))
                scored.sort(key=lambda row: (row[0], row[1]), reverse=True)
                if scored and (len(scored) == 1 or (scored[0][0], scored[0][1]) > (scored[1][0], scored[1][1])):
                    picked = [scored[0][2]]
            if not picked:
                continue
            reply_idx = user_idx + 1 if (user_idx + 1 < len(messages) and messages[user_idx + 1].get('role') == 'assistant') else user_idx
            for card in picked:
                pair_key = (card['id'], user_idx)
                if pair_key in seen_pairs:
                    continue
                seen_pairs.add(pair_key)
                matched_anchors.append((user_idx, reply_idx, card, delivered_at, bare_pick))

    if not matched_anchors:
        return []
    matched_anchors.sort(key=lambda row: row[0])
    results = []
    for pos, (user_idx, reply_idx, card, delivered_at, bare_pick) in enumerate(matched_anchors):
        # Multiple cards picked in the same turn share user_idx; advance stop_idx to the next distinct turn.
        stop_idx = next((row[0] for row in matched_anchors[pos + 1:] if row[0] > user_idx), len(messages))
        for idx in range(reply_idx + 1, stop_idx):
            if messages[idx].get('role') == 'user' and _TIDE_INVOKE.match(str(messages[idx].get('text', '')).strip()):
                stop_idx = idx
                break
        post_messages = messages[reply_idx + 1 : stop_idx]
        followups, last_role = 0, None
        user_post = []
        if not bare_pick and len(str(messages[user_idx].get('text', '')).strip()) >= 12:
            user_post.append(messages[user_idx])
            followups = 1
        for msg in post_messages:
            if msg['role'] == 'user' and is_notice(msg.get('text')):
                continue
            if msg['role'] == 'user':
                user_post.append(msg)
                if last_role != 'user':
                    followups += 1
            last_role = msg['role']
        chars = user_chars(user_post, False)
        span_messages = messages[user_idx : stop_idx]
        stamps = sorted(s for m in span_messages if (s := moment(m.get('timestamp'))))
        start = stamps[0] if stamps else (datetime.fromtimestamp(delivered_at, timezone.utc) if delivered_at > 0 else None)
        end = stamps[-1] if stamps else None
        if updated and end and end <= updated <= end + END_SLACK and pos == len(matched_anchors) - 1:
            end = updated
        elif updated and not end and pos == len(matched_anchors) - 1:
            end = updated
        user_days = sorted({s.astimezone(tz).date() for m in span_messages
                            if m['role'] == 'user' and (s := moment(m.get('timestamp')))})
        returned = len(user_days) > 1
        edits = valid_edits if pos == len(matched_anchors) - 1 else None
        lvl = skill_level(followups, chars, returned, edits, 'selected')
        sid = str(item.get('id', ''))[:64]
        session_key = f'{sid}#{user_idx}'
        results.append({
            'topicId': card['id'],
            'sessionId': session_key,
            'evidenceSource': 'inferred',
            'source': source_name[:30],
            'machine': str(item.get('hostName') or '本机')[:100],
            'followups': followups,
            'userChars': chars,
            'minutes': round(max(0, (end - start).total_seconds()) / 60) if (start and end) else None,
            'activeDays': len(user_days),
            'returned': returned,
            'codeEdits': edits,
            'started': start.isoformat() if start else '',
            'lastActive': (end or updated).isoformat() if (end or updated) else '',
            'level': lvl,
        })
    return results


def session_engagement(item, tz=None):
    """Engagement numbers for one handed-off session, or None for any other session."""
    signals = session_signals(item)
    if signals['origin'] != 'recommendation' or not signals['originTopicId']:
        return None
    messages = [m for m in item.get('messages') or [] if isinstance(m, dict) and m.get('role') in ('user', 'assistant')]
    chars = item.get('userChars')
    if not isinstance(chars, int) or isinstance(chars, bool) or chars < 0:
        chars = user_chars(messages, True)
    stamps = sorted(s for m in messages if (s := moment(m.get('timestamp'))))
    user_days = sorted({s.astimezone(tz).date() for m in messages if m['role'] == 'user' and (s := moment(m.get('timestamp')))})
    start, end = (stamps[0], stamps[-1]) if stamps else (None, None)
    updated = moment(item.get('updated'))
    if updated and end and end <= updated <= end+END_SLACK:
        # Cursor stamps only user turns; the file time marks when the last reply landed.
        end = updated
    returned = len(user_days) > 1
    edits = item.get('codeEdits')
    followups = signals['followupCount']
    return {'topicId': signals['originTopicId'], 'sessionId': str(item.get('id', ''))[:80],
            'evidenceSource': 'handoff',
            'source': str(item.get('source', ''))[:30], 'machine': str(item.get('hostName') or '本机')[:100],
            'followups': followups, 'userChars': chars,
            'minutes': round((end-start).total_seconds()/60) if start else None,
            'activeDays': len(user_days), 'returned': returned,
            'codeEdits': edits if isinstance(edits, int) and not isinstance(edits, bool) and edits >= 0 else None,
            'started': start.isoformat() if start else '', 'lastActive': (end or updated).isoformat() if (end or updated) else '',
            'level': level(followups, chars, returned)}


def card_engagement(rows):
    """One card's sessions (keyed by session id) folded into what the card shows and ranking uses."""
    rows = sorted(rows.values(), key=lambda r: r.get('lastActive', ''), reverse=True)[:MAX_SESSIONS]
    if not rows:
        return None
    edits = [r['codeEdits'] for r in rows if r.get('codeEdits') is not None]
    followups = sum(r.get('followups', 0) for r in rows)
    chars = sum(r.get('userChars', 0) for r in rows)
    returned = any(r.get('returned', False) for r in rows)
    return {'sessions': rows, 'sessionCount': len(rows), 'followups': followups, 'userChars': chars,
            'minutes': sum(r.get('minutes') or 0 for r in rows), 'returned': returned,
            'codeEdits': sum(edits) if edits else None, 'sources': list(dict.fromkeys(r.get('source', '') for r in rows if r.get('source'))),
            'lastActive': rows[0].get('lastActive', ''), 'level': max((r.get('level', 'glance') for r in rows), key=LEVELS.index)}


def summary(card):
    """The one line a card shows, e.g. 12 follow-up turns in Codex · 1,340 characters · returned later."""
    if not card:
        return ''
    tool = '、'.join(card['sources']) or 'Codex'
    parts = [f"你在 {tool} 里追问了 {card['followups']} 轮" if card['followups'] else f'在 {tool} 里打开过，还没有追问']
    if card['followups'] and card['userChars'] >= 20:
        parts.append(f"写了 {card['userChars']:,} 字")
    if card['returned']:
        parts.append('之后又回来过')
    if card['codeEdits']:
        parts.append('动手改了代码')
    if card['sessionCount'] > 1:
        parts.append(f"{card['sessionCount']} 段会话")
    return ' · '.join(parts)
