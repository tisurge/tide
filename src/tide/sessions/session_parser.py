"""Bounded, read-only transcript parsing shared by local and remote sessions."""
import hashlib
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tide.sessions.session_signals import opening_origin, session_signals
from tide.sessions.snapshots import strip_notice

from tide.core.clients import SESSION_SOURCES
MAX_FILE = 64 * 1024 * 1024
MAX_LINE = 2 * 1024 * 1024
MAX_COMPLETE_FILE = 256 * 1024 * 1024
MAX_COMPLETE_LINE = 32 * 1024 * 1024
MAX_TEXT = 16000
MAX_MESSAGES = 400


def clean_text(text):
    # These are harness-injected context blocks, not the user's conversation.
    if not isinstance(text, str):
        return ""
    text = text.strip()
    injected = ("environment_context", "recommended_plugins", "skills_instructions", "skill", "turn_aborted",
                "system-reminder", "system_reminder", "local-command-caveat", "in-app-browser-context",
                "app-context", "permissions instructions",
                "codex_internal_context", "trae_internal_context", "traex_internal_context")
    for tag in injected:
        if re.match(r"<" + re.escape(tag) + r"(?:\s[^>]*)?>", text):
            end = "</" + tag + ">"
            if end in text:
                return clean_text(text.split(end, 1)[1])
            return ""
    if "<system-reminder>" in text or "<system_reminder>" in text or "<local-command-caveat>" in text:
        text = re.sub(
            r"<(system-reminder|system_reminder|local-command-caveat)(?:\s[^>]*)?>.*?</\1>",
            "",
            text,
            flags=re.S,
        ).strip()
    if text.startswith(("# AGENTS.md instructions", "<environment_context>", "<recommended_plugins>",
                        "<skills_instructions>", "<skill>", "<turn_aborted>", "<system-reminder>", "<system_reminder>")):
        return ""
    return text


def content_text(content):
    if isinstance(content, str):
        return clean_text(content)
    if not isinstance(content, list):
        return ""
    return "\n\n".join(t for part in content if isinstance(part, dict)
                       and part.get("type") in ("text", "input_text", "output_text")
                       if (t := clean_text(part.get("text", ""))))


def add_links(value, links):
    """Web links as scheme://host/path only: queries and fragments may carry tokens. Bounded per session."""
    if not isinstance(value, str) or "http" not in value:
        return
    for url in re.findall(r"https?://[^\s<>\"'`()\[\]{}|\\^，。、；：（）【】《》]+", value[:200000]):
        found = re.match(r"(https?)://([A-Za-z0-9.-]+)(?::\d+)?(/[^?#]*)?", url.rstrip(".,;:!*"))
        if found and len(links) < 200:
            links.setdefault(f"{found[1]}://{found[2].lower().rstrip('.')}{(found[3] or '/')[:120]}", None)


def cursor_timestamp(text):
    # Cursor stamps each user turn as "<timestamp>Monday, Sep 28, 2026, 5:51 PM (UTC+8)</timestamp>" or "(UTC)".
    found = re.search(r"<timestamp>[^,<]*,\s*([^<]*?)\s*\(UTC(?:([+-]\d{1,2})(?::?(\d{2}))?)?\)\s*</timestamp>", text)
    if not found:
        return ""
    try:
        local = datetime.strptime(found[1], "%b %d, %Y, %I:%M %p")
        if found[2]:
            sign = -1 if found[2].startswith("-") else 1
            offset = timedelta(hours=int(found[2]), minutes=sign*int(found[3] or 0))
        else:
            offset = timedelta(0)
        return local.replace(tzinfo=timezone(offset)).isoformat()
    except (ValueError, OverflowError):
        return ""


def cursor_text(content, role):
    """Cursor wraps what the user typed in <user_query>; everything around it is harness context."""
    if not isinstance(content, list):
        return content_text(content)
    text = "\n\n".join(part["text"] for part in content if isinstance(part, dict)
                       and part.get("type") == "text" and isinstance(part.get("text"), str))
    if role != "user":
        return clean_text(text)
    queries = re.findall(r"<user_query>\s*(.*?)\s*</user_query>", text, re.S)
    if queries:
        return "\n\n".join(t for q in queries if (t := clean_text(q)))
    text = text.strip()
    # Only <tag>…</tag> context blocks remain: timestamps, tool catalogs, notifications.
    while (block := re.match(r"<([a-z][a-z_-]{0,40})(?:\s[^>]*)?>.*?</\1>\s*", text, re.S)):
        text = text[block.end():]
    if text.startswith("<") or text == "Your previous response was interrupted. Continue from where you left off.":
        return ""
    return clean_text(text)


def cursor_workspace(slug, root="/"):
    """Recover the folder path from a ~/.cursor/projects slug by matching real directories.

    Cursor replaces every non-alphanumeric path character with '-', so the slug alone is
    ambiguous; returns (cwd, resolved). Unresolved tails are kept as one best-guess name."""
    if not isinstance(slug, str) or not slug or slug.isdigit() or slug == "empty-window":
        return "", False
    key = lambda s: re.sub(r"[^0-9a-z]+", "-", s.lower()).strip("-")
    target, budget = key(slug), [256]
    if os.name == 'nt' and root == '/':
        if re.match(r'^[a-z]-', target):
            root, target = target[0].upper()+':\\', target[2:]
        else:
            root = Path.home().anchor or 'C:\\'

    def walk(directory, rest):
        if not rest:
            return directory
        if budget[0] <= 0:
            return None
        budget[0] -= 1
        try:
            with os.scandir(directory) as entries:
                names = [e.name for _, e in zip(range(4000), entries) if e.is_dir()]
        except OSError:
            return None
        for name in sorted(names, key=len, reverse=True):
            k = key(name)
            if k and (rest == k or rest.startswith(k + "-")):
                found = walk(os.path.join(directory, name), rest[len(k)+1:])
                if found:
                    return found
        return None

    found = walk(root, target)
    if found:
        return found, True
    # Deleted or moved folder: keep the deepest real prefix plus the slug tail as its name.
    directory, rest = root, target
    while rest:
        try:
            with os.scandir(directory) as entries:
                names = [e.name for _, e in zip(range(4000), entries) if e.is_dir()]
        except OSError:
            break
        step = next((n for n in sorted(names, key=len, reverse=True) if key(n) and rest.startswith(key(n) + "-")), None)
        if not step:
            break
        directory, rest = os.path.join(directory, step), rest[len(key(step))+1:]
    return os.path.join(directory, rest) if rest else directory, False


def records(stream, stats, complete=False):
    total = 0
    file_limit = MAX_COMPLETE_FILE if complete else MAX_FILE
    line_limit = MAX_COMPLETE_LINE if complete else MAX_LINE
    while True:
        line = stream.readline(line_limit + 1)
        if not line:
            break
        total += len(line)
        if total > file_limit:
            stats["limited"] = True
            break
        if len(line) > line_limit:
            stats["skipped"] += 1
            while line and not line.endswith(b"\n"):
                line = stream.readline(line_limit + 1)
                total += len(line)
                if total > file_limit:
                    stats["limited"] = True
                    return
            continue
        try:
            value = json.loads(line)
            if isinstance(value, dict):
                yield value
        except (ValueError, UnicodeError):
            stats["skipped"] += 1


def transcript_records(stream, stats, complete=False):
    """Normalize journal messages without treating compacted summaries as user input.

    Keep the original append history across context compaction. Replace records
    can restore real user turns from snapshot-only exports; stable creation-time
    identity prevents rewritten IDs from manufacturing repeated interests.
    """
    for row in records(stream, stats, complete):
        if row.get('type') != 'history_mutation':
            yield row
            continue
        payload = row.get('payload')
        if not isinstance(payload, dict) or payload.get('operation') not in ('append', 'replace'):
            stats['skipped'] += 1
            continue
        items = payload.get('items', [])
        if not isinstance(items, list):
            stats['skipped'] += 1
            continue
        for item in items:
            if not isinstance(item, dict) or item.get('type') != 'message':
                continue
            item = dict(item)
            meta = item.get('internal_chat_message_metadata_passthrough') or {}
            if not isinstance(meta, dict): meta = {}
            content = item.get('content')
            kinds = meta.get('content_item_kinds')
            if item.get('role') == 'user' and isinstance(kinds, list) and isinstance(content, list):
                item['content'] = [part for i, part in enumerate(content)
                                   if i < len(kinds) and kinds[i] in ('user.text', 'user.goal')]
            elif payload['operation'] == 'replace':
                # A replacement without provenance may be a synthetic summary.
                continue
            stamp = row.get('timestamp', '')
            created = meta.get('create_time')
            if isinstance(created, (int, float)) and not isinstance(created, bool):
                try:
                    ts = created / 1000 if created > 10**11 else created
                    stamp = datetime.fromtimestamp(ts, timezone.utc).isoformat()
                except (ValueError, OverflowError, OSError):
                    pass
                item['id'] = hashlib.sha256(json.dumps([created, meta.get('turn_id'),
                    item.get('role'), item.get('content')], sort_keys=True).encode()).hexdigest()
            yield {'type':'response_item', 'timestamp':stamp, 'payload':item}


def parse_session(stream, source=None, fallback_id="", updated="", title="", cwd="", complete=False, diagnostics=None):
    stats = {"skipped": 0, "limited": False, "trimmed": False}
    messages, legacy = [], []
    sid, model = fallback_id, ""
    stamp, reply = "", ""
    seen = set()
    counts = {"messages": 0, "legacy": 0}
    openings = {}
    user_turns = {"messages": 0, "legacy": 0}
    notices = {"messages": 0, "legacy": 0}
    last_roles = {}
    links = {}
    # File edits the agent made (Codex apply_patch, Cursor/Claude Code edit tools); tool text itself is never kept.
    edits = 0
    edit_tools = ("StrReplace", "Write", "Edit", "MultiEdit", "EditNotebook", "Delete", "ApplyPatch")

    def add(target, role, text, timestamp, key=None):
        if role not in ("user", "assistant") or not text:
            return
        lane = "messages" if target is messages else "legacy"
        if role == "user":
            # Harness notices are not user turns: no opening, no turn count, no text.
            rest = strip_notice(text)
            if rest != text:
                notices[lane] += 1
                text = rest
                if not text:
                    return
        add_links(text, links)
        key = key if isinstance(key, str) else None
        if key and key in seen:
            return
        if key:
            seen.add(key)
        if role == "user":
            openings.setdefault(lane, text)
            if last_roles.get(lane) != "user":
                user_turns[lane] += 1
        last_roles[lane] = role
        counts[lane] += 1
        if not complete and len(text) > MAX_TEXT:
            stats["trimmed"] = True
        target.append({"role": role, "text": text if complete else text[:MAX_TEXT], "timestamp": timestamp if isinstance(timestamp, str) else "",
                       **({'sourceMessageId': key} if key else {}),
                       "truncated": not complete and len(text) > MAX_TEXT})
        if not complete and len(target) > MAX_MESSAGES:
            # Keep the opening and recent context without unbounded memory growth.
            del target[1]
            stats["trimmed"] = True

    for row in transcript_records(stream, stats, complete=complete):
        typ = row.get("type")
        payload = row.get("payload")
        payload = payload if isinstance(payload, dict) else {}
        timestamp = row.get("timestamp", "")
        if typ == "session_meta":
            if any(marker in str(payload.get("cwd", "")) for marker in ("tide-internal-", "tide-topics-")):
                if diagnostics is not None:
                    diagnostics.update(reason='internal', sessionId=payload.get('id') or payload.get('session_id'))
                return None
            source = source or ("TraeX" if "trae" in str(payload.get("originator", "")).lower() else "Codex")
            sid = payload.get("id") or payload.get("session_id") or sid
            if payload.get("cwd"):
                cwd = payload["cwd"]
        if typ == "turn_context":
            if payload.get("model"):
                model = payload["model"]
            if payload.get("cwd"):
                cwd = payload["cwd"]
        if typ == "response_item" and payload.get("type") == "web_search_call" and isinstance(payload.get("action"), dict):
            # Pages the agent opened; search queries themselves are not links.
            add_links(payload["action"].get("url"), links)
        if typ == "response_item" and payload.get("type") in ("function_call", "custom_tool_call"):
            call = payload.get("input") or payload.get("arguments")
            if payload.get("name") == "apply_patch" or (isinstance(call, str) and "*** Begin Patch" in call[:200000]):
                edits += 1
        msg = row.get("message")
        if isinstance(msg, dict) and isinstance(msg.get("content"), list):
            for part in msg["content"]:
                if isinstance(part, dict) and part.get("type") == "tool_use":
                    edits += part.get("name") in edit_tools
                    if isinstance(part.get("input"), dict):
                        add_links(part["input"].get("url"), links)
        if typ == "response_item" and payload.get("type") == "message":
            source = source or "Codex"
            if payload.get("channel") not in ("analysis", "summary"):
                add(messages, payload.get("role"), content_text(payload.get("content")), timestamp, payload.get("id"))
        if typ == "event_msg" and payload.get("type") in ("user_message", "agent_message"):
            source = source or "Codex"
            role = "user" if payload["type"] == "user_message" else "assistant"
            add(legacy, role, clean_text(payload.get("message", "")), timestamp)
        msg = row.get("message")
        if typ in ("user", "assistant") and isinstance(msg, dict) and (row.get("sessionId") or source == "Claude Code"):
            source = source or "Claude Code"
            if row.get("isSidechain") or row.get("isMeta"):
                continue
            sid = row.get("sessionId") or sid
            if row.get("cwd"):
                cwd = row["cwd"]
            if msg.get("model"):
                model = msg["model"]
            add(messages, msg.get("role", typ), content_text(msg.get("content")), timestamp, row.get("uuid"))
        if (typ in (None, "message") and not row.get("sessionId")
                and row.get("role") in ("user", "assistant") and isinstance(msg, dict)
                and source in (None, "Cursor")):
            # Cursor agent-transcripts: {"role", "message": {"content": [text | tool_use]}}, no ids or times.
            source = "Cursor"
            msg_content = msg.get("content")
            text = cursor_text(msg_content, row["role"])
            if row["role"] == "assistant":
                # Each progress note is its own row; the turn's last text is the actual reply.
                reply = text or reply
                continue
            if text and not strip_notice(text):
                # A subagent-completion notice continues the same turn: its last text stays the reply.
                notices["messages"] += 1
                continue
            if isinstance(msg_content, list):
                stamp = next((s for p in msg_content if isinstance(p, dict) and isinstance(p.get("text"), str)
                              if (s := cursor_timestamp(p["text"]))), stamp)
            if not text:
                continue
            add(messages, "assistant", reply, stamp)
            reply = ""
            add(messages, "user", text, stamp)
        if typ == "custom-title" and isinstance(row.get("customTitle"), str):
            title = row["customTitle"]
    if source == "Cursor":
        add(messages, "assistant", reply, stamp)
        # Transcripts carry no id; the file is named by the conversation UUID.
        sid = Path(str(sid)).stem or sid
    selected = messages or legacy
    if source not in SESSION_SOURCES or not selected:
        if diagnostics is not None: diagnostics['reason'] = 'emptyOrUnsupported'
        return None
    # Legacy Codex events duplicate response_item messages: choose one stream only.
    lane = "messages" if messages else "legacy"
    count = counts[lane]
    question = openings.get(lane, "")
    origin, origin_topic = opening_origin(question)
    signals = session_signals({"origin": origin, "originTopicId": origin_topic, "userTurnCount": user_turns[lane]})
    latest_question = next((m["text"] for m in reversed(selected) if m["role"] == "user"), question)
    latest_answer = next((m["text"] for m in reversed(selected) if m["role"] == "assistant"), "")
    compact = lambda s: re.sub(r"\s+", " ", s).strip()
    title = title if isinstance(title, str) else ""
    title = title or compact(question)[:72] or "未命名会话"
    cwd = cwd if isinstance(cwd, str) else ""
    model = model if isinstance(model, str) else ""
    # Copying/restoring an old transcript changes mtime, not the user's activity.
    # Prefer real conversation timestamps; mtime is only a format fallback.
    activity = []
    for message in selected:
        if not message.get('timestamp'): continue
        try:
            value = datetime.fromisoformat(message['timestamp'].replace('Z', '+00:00'))
            if value.tzinfo is None: value = value.replace(tzinfo=timezone.utc)
            activity.append(value.astimezone(timezone.utc))
        except (ValueError, TypeError, OverflowError): pass
    # Desktop Trae supplies its session updatedAt, not the SQLite file's mtime.
    if activity and source != 'Trae': updated = max(activity).isoformat()
    uid = hashlib.sha256((source + ":" + str(sid)).encode()).hexdigest()[:24]
    return {**signals, "id": "session-" + uid, "sessionId": str(sid), "source": source, "title": title[:160],
            "project": Path(cwd).name if cwd else "未标记项目", "cwd": cwd, "model": model,
            "updated": updated or selected[-1]["timestamp"], "messageCount": count,
            "question": compact(latest_question)[:240], "excerpt": compact(latest_answer)[:260],
            "messages": selected, "limited": stats["limited"] or stats["trimmed"], "skippedLines": stats["skipped"],
            "links": list(links), "codeEdits": edits, "noticeCount": notices[lane]}

