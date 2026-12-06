"""Read Trae's desktop conversation cache without opening its encrypted agent DB.

The workspace mementos are a partial cache, not an authoritative history. Only
user/assistant content is retained; model credentials and tool payloads are not.
"""
import io
import json
import os
import sqlite3
import sys
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from tide.sessions.session_parser import parse_session

MAX_MEMENTO = 64 * 1024 * 1024


from tide.core.clients import trae_desktop_roots as desktop_roots


def desktop_stamp(value, fallback=''):
    try:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return datetime.fromtimestamp(value/1000 if value > 10**11 else value, timezone.utc).isoformat()
    except (OverflowError, ValueError, OSError):
        pass
    return fallback


def desktop_session(session, cwd, fallback=''):
    if not isinstance(session, dict) or not isinstance(session.get('messages'), list):
        return None
    sid = session.get('sessionId')
    if not isinstance(sid, str) or not sid or len(sid) > 200:
        return None
    rows = [{'type':'session_meta', 'payload':{'id':sid, 'cwd':cwd}}]
    model, latest_msg_ts = '', ''
    for message in session['messages']:
        if not isinstance(message, dict) or message.get('role') not in ('user', 'assistant'):
            continue
        # Never traverse agentTaskContent (reasoning, tool parameters and results).
        content = message.get('content')
        if not isinstance(content, str) or not content.strip():
            continue
        info = message.get('modelInfo')
        if isinstance(info, dict):
            model = info.get('display_model_name') or info.get('model_name') or model
        msg_ts = desktop_stamp(message.get('timestamp'))
        if msg_ts and msg_ts > latest_msg_ts:
            latest_msg_ts = msg_ts
        rows.append({'type':'response_item', 'timestamp':msg_ts,
                     'payload':{'type':'message', 'role':message['role'],
                                'content':content, 'id':message.get('agentMessageId')}})
    rows.append({'type':'turn_context', 'payload':{'model':model}})
    data = io.BytesIO(('\n'.join(json.dumps(row, ensure_ascii=False) for row in rows)).encode())
    item = parse_session(data, 'Trae', updated=desktop_stamp(session.get('updatedAt'), latest_msg_ts or fallback),
                         title=session.get('title') or session.get('name') or '', complete=True)
    if item:
        item.update(limited=True, historyCoverage='desktop_cache',
                    historyHasMore=bool(session.get('hasMore')))
    return item


def desktop_workspace(path):
    from urllib.parse import unquote, urlsplit
    def _file_uri(raw):
        uri = urlsplit(raw or '')
        if uri.scheme == 'file' and uri.netloc in ('', 'localhost'):
            value = unquote(uri.path)
            return value[1:] if os.name == 'nt' and len(value) > 2 and value[2] == ':' else value
        return ''
    try:
        metadata = path.parent/'workspace.json'
        if metadata.is_symlink() or metadata.stat().st_size > 1024*1024:
            return ''
        data = json.loads(metadata.read_text(encoding='utf-8'))
        folder = _file_uri(data.get('folder', ''))
        if folder:
            return folder
        ws_path = _file_uri(data.get('workspace', ''))
        if ws_path:
            ws_file = Path(ws_path)
            if not ws_file.is_symlink() and ws_file.is_file() and ws_file.stat().st_size <= 1024*1024:
                ws_data = json.loads(ws_file.read_text(encoding='utf-8'))
                folders = ws_data.get('folders') if isinstance(ws_data, dict) else None
                if isinstance(folders, list) and folders and isinstance(folders[0], dict):
                    raw_path = folders[0].get('path') or folders[0].get('uri') or ''
                    if isinstance(raw_path, str) and raw_path.startswith('file://'):
                        return _file_uri(raw_path)
                    if isinstance(raw_path, str) and raw_path:
                        return str((ws_file.parent / raw_path).resolve())
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return ''  # Never guess a project from the opaque workspace hash.


def collect_desktop(limit, roots=None):
    import threading
    roots = desktop_roots() if roots is None else roots
    cache_lock = getattr(collect_desktop, '_cache_lock', None)
    if cache_lock is None:
        cache_lock = threading.Lock()
        collect_desktop._cache_lock = cache_lock
    cache = getattr(collect_desktop, '_cache', None)
    if cache is None:
        cache = {}
        collect_desktop._cache = cache

    def _file_slice(file_path, head_len=0, tail_len=0):
        try:
            with file_path.open('rb') as stream:
                head = stream.read(head_len) if head_len else b''
                tail = b''
                if tail_len:
                    stream.seek(0, os.SEEK_END)
                    end = stream.tell()
                    if end > 0:
                        stream.seek(max(0, end - tail_len))
                        tail = stream.read(tail_len)
                return head, tail
        except OSError:
            return None

    def _db_signature(db_path, cwd):
        st = db_path.stat()
        db_slices = _file_slice(db_path, head_len=100)
        if db_slices is None:
            return None, st.st_mtime_ns
        db_hdr = db_slices[0]
        db_sig = (st.st_mtime_ns, st.st_size, st.st_ino, st.st_ctime_ns, db_hdr[24:44], len(db_hdr))
        eff_mtime = st.st_mtime_ns
        wal = db_path.with_name(db_path.name + '-wal')
        wal_sig, wal_size = None, 0
        try:
            if not wal.is_symlink():
                wal_st = wal.stat()
                wal_size = wal_st.st_size
                eff_mtime = max(eff_mtime, wal_st.st_mtime_ns)
                wal_slices = _file_slice(wal, head_len=32, tail_len=64)
                if wal_slices is None:
                    return None, eff_mtime
                wal_sig = (wal_st.st_mtime_ns, wal_st.st_size, wal_st.st_ino, wal_st.st_ctime_ns,
                           wal_slices[0], wal_slices[1])
        except FileNotFoundError:
            pass
        except OSError:
            return None, eff_mtime
        shm = db_path.with_name(db_path.name + '-shm')
        shm_sig = None
        try:
            if not shm.is_symlink():
                shm_st = shm.stat()
                shm_slices = _file_slice(shm, head_len=96)
                if shm_slices is None:
                    return None, eff_mtime
                shm_hdr = shm_slices[0]
                # WalIndexHdr is mirrored in two 48-byte slots; matching slots carry live iChange/mxFrame/cksums.
                if len(shm_hdr) >= 96 and shm_hdr[:48] == shm_hdr[48:96]:
                    shm_sig = (shm_st.st_ino, shm_hdr[:48])
                elif wal_size > 0 or len(shm_hdr) > 0:
                    return None, eff_mtime
        except FileNotFoundError:
            if wal_size > 0:
                return None, eff_mtime
        except OSError:
            return None, eff_mtime
        journal = db_path.with_name(db_path.name + '-journal')
        try:
            if not journal.is_symlink() and journal.stat().st_size > 0:
                return None, eff_mtime
        except FileNotFoundError:
            pass
        except OSError:
            return None, eff_mtime
        return (db_sig, wal_sig, shm_sig, cwd), eff_mtime

    files, errors, items = [], 0, {}
    for root in roots:
        root = Path(root)
        for path in (root/'User/workspaceStorage').glob('*/state.vscdb'):
            try:
                if path.is_symlink() or root.resolve() not in path.resolve().parents:
                    continue
                st = path.stat()
                eff_mtime = st.st_mtime_ns
                wal = path.with_name(path.name + '-wal')
                try:
                    if not wal.is_symlink():
                        eff_mtime = max(eff_mtime, wal.stat().st_mtime_ns)
                except OSError:
                    pass
                files.append((eff_mtime, path))
            except OSError:
                errors += 1
    scanned = 0
    started = time.monotonic()
    for _sort_mtime, path in sorted(files, reverse=True)[:2000]:
        if time.monotonic()-started > 8:
            break
        scanned += 1
        key = str(path)
        try:
            cwd = desktop_workspace(path)
            sig_before, eff_mtime = _db_signature(path, cwd)
            if sig_before is not None:
                with cache_lock:
                    cached = cache.get(key)
                if cached is not None and cached[0] == sig_before:
                    file_items, file_errors = cached[1], cached[2]
                    errors += file_errors
                    for item in file_items:
                        if item['id'] not in items or item['updated'] > items[item['id']]['updated']:
                            items[item['id']] = dict(item)
                    continue
            with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True, timeout=1)) as db:
                db.execute('PRAGMA query_only=ON')
                rows = db.execute("SELECT value FROM ItemTable WHERE "
                                  "(key='memento/icube-ai-agent-storage' OR key LIKE 'memento/icube-ai-ng-chat-storage-%') "
                                  "AND length(value)<=? LIMIT 64", (MAX_MEMENTO,))
                # Avoid multiplying a large per-row bound by the entire cache.
                raw_rows, total, file_errors = [], 0, 0
                for (raw,) in rows:
                    if not isinstance(raw, (str, bytes)):
                        continue
                    total += len(raw)
                    if total > MAX_MEMENTO:
                        file_errors += 1
                        break
                    raw_rows.append(raw)
            sig_after, eff_mtime_after = _db_signature(path, cwd)
            stamp = datetime.fromtimestamp(max(eff_mtime, eff_mtime_after)/1e9, timezone.utc).isoformat()
            file_items = []
            for raw in raw_rows:
                try:
                    data = json.loads(raw)
                except (ValueError, TypeError):
                    file_errors += 1
                    continue
                if not isinstance(data, dict) or not isinstance(data.get('list'), list):
                    file_errors += 1
                    continue
                for session in data['list']:
                    item = desktop_session(session, cwd, stamp)
                    if item:
                        file_items.append(item)
            errors += file_errors
            if sig_before is not None and sig_after == sig_before:
                with cache_lock:
                    if len(cache) >= 2048:
                        cache.pop(next(iter(cache)))
                    cache[key] = (sig_after, file_items, file_errors)
            for item in file_items:
                if item['id'] not in items or item['updated'] > items[item['id']]['updated']:
                    items[item['id']] = dict(item)
        except (OSError, sqlite3.Error, ValueError, TypeError, OverflowError):
            with cache_lock:
                cache.pop(key, None)
            errors += 1
    provider = {'source':'Trae', 'found':len(files), 'scanned':scanned, 'loaded':min(limit, len(items)),
                'sessionHasMore':len(items)>limit,
                'errors':errors, 'exists':any(Path(root).exists() for root in roots),
                'status':'partial' if items else 'unavailable', 'historyCoverage':'desktop_cache',
                'message':'Trae workspace cache only; encrypted agent history is not included.'}
    return sorted(items.values(), key=lambda item:item['updated'], reverse=True)[:limit], provider
