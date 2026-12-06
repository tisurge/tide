"""Read-only collector sent over SSH; no package installation on the remote host."""
import os
import json
import hashlib
import time
from datetime import datetime, timezone
from pathlib import Path
from tide.sessions.session_parser import parse_session, records, cursor_workspace
from tide.sessions.session_signals import session_signals
from tide.core.clients import traex_home
from tide.sessions.trae_sessions import collect_desktop
from tide.sessions.snapshots import snapshot_messages, user_chars, SOURCE_BUDGET


# v2 adds the session's web links (host and path only) for local site mining.
# v3: excerpts up to SOURCE_BUDGET with omittedBefore records for skipped runs.
# v4: harness notices (subagent completions, task notifications) are not user turns.
# v5: sessions of the last REVIEW_DAYS days carry compact agent-work review candidates.
# v6: TraeX history mutations and original user-message activity timestamps.
SNAPSHOT_FORMAT = 'snapshot-v6'


def cursor_files(root):
    """Top-level Cursor agent transcripts: <slug>/agent-transcripts/<uuid>/<uuid>.jsonl (or flat <uuid>.jsonl).

    Sub-agent transcripts (<uuid>/subagents/*.jsonl) are prompts written by the parent agent, not the user."""
    root = Path(root)
    try:
        slugs = [e for _, e in zip(range(2000), os.scandir(root)) if e.is_dir(follow_symlinks=False)]
    except OSError:
        return
    for slug in slugs:
        base = Path(slug.path)/'agent-transcripts'
        try:
            if base.is_symlink() or not base.is_dir():
                continue
            entries = [e for _, e in zip(range(5000), os.scandir(base))]
        except OSError:
            continue
        for entry in entries:
            if entry.is_symlink():
                continue
            if entry.is_file() and entry.name.endswith('.jsonl'):
                yield Path(entry.path)
            elif entry.is_dir():
                main = Path(entry.path)/(entry.name+'.jsonl')
                if main.is_file() and not main.is_symlink():
                    yield main


def cursor_session(stream, name, stamp, workspaces, complete=False):
    """Parse one Cursor transcript; `name` is relative to ~/.cursor/projects, starting with the slug."""
    slug = Path(str(name)).parts[0]
    if slug not in workspaces:
        workspaces[slug] = cursor_workspace(slug)[0]
    cwd = workspaces[slug]
    item = parse_session(stream, 'Cursor', str(name), stamp, cwd=cwd, complete=complete)
    if item and not cwd:
        # Cursor windows opened without a folder (numeric slugs, empty-window).
        item['projectKey'], item['project'] = 'cursor:'+slug, '无工作区'
    return item


def compact_item(item):
    """Send the whole-session snapshot instead of every message; counts stay those of the full stream."""
    messages = item['messages']
    recommendation = session_signals(item)['origin'] == 'recommendation'
    item['userChars'] = user_chars(messages, recommendation)
    selected, at = [], 0
    for excerpt in snapshot_messages(messages, recommendation, SOURCE_BUDGET, notes=False):
        # Excerpts are ordered slices of distinct messages; map each back for its timestamp.
        cursor = at
        while cursor < len(messages) and (messages[cursor]['role'] != excerpt['role'] or excerpt['text'] not in messages[cursor]['text']):
            cursor += 1
        if cursor >= len(messages):
            continue
        original = messages[cursor]
        at = cursor + 1
        selected.append({**original, 'text': excerpt['text'], 'excerpt': len(excerpt['text']) < len(original['text']),
                         **({'omittedBefore': excerpt['omittedBefore']} if 'omittedBefore' in excerpt else {})})
    if len(selected) < len(messages) or any(m['excerpt'] for m in selected):
        item['limited'] = True
    item['messages'] = selected
    item['format'] = SNAPSHOT_FORMAT
    return item


def collect_sessions(request):
    started = time.monotonic()
    source = request.get('source', 'Codex')
    if source not in ('Codex', 'Cursor', 'TraeX', 'Trae'):
        raise ValueError('Invalid remote session source')
    known = request.get('known', {})
    limit = min(120, max(1, int(request.get('limit', 120))))
    if source == 'Trae':
        items, provider = collect_desktop(limit)
        manifest, changed = [], []
        for item in items:
            compact_item(item)
            name = item['id']
            signature = hashlib.sha256(json.dumps(item, sort_keys=True).encode()).hexdigest()
            manifest.append({'name':name, 'signature':signature})
            if known.get(name) != signature:
                changed.append({'name':name, 'signature':signature, 'item':item})
        return {'version':1, 'manifest':manifest, 'changed':changed, 'titles':{},
                'found':len(items), 'errors':provider['errors'], 'limited':True,
                'missing':not provider['exists'], 'historyCoverage':'desktop_cache'}
    titles, files, errors, walked, limited = {}, [], 0, 0, False
    if source == 'Cursor':
        root = (Path(os.environ.get('CURSOR_CONFIG_DIR') or str(Path.home()/'.cursor')).expanduser()/'projects').resolve()
        if not root.is_dir():
            # Not an error: this machine simply has no Cursor agent history.
            return {'version': 1, 'manifest': [], 'changed': [], 'titles': {}, 'found': 0, 'errors': 0,
                    'limited': False, 'missing': True}
        for path in cursor_files(root):
            walked += 1
            if walked > 20000 or time.monotonic()-started > 8:
                limited = True
                break
            try:
                stat = path.stat()
                files.append((stat.st_mtime_ns, stat.st_size, path))
            except OSError:
                errors += 1
    else:
        home = traex_home() if source == 'TraeX' else Path(os.environ.get('CODEX_HOME') or str(Path.home()/'.codex')).expanduser()
        root = (home/'sessions').resolve()
        if not root.is_dir():
            return {'version': 1, 'manifest': [], 'changed': [], 'titles': {}, 'found': 0, 'errors': 0,
                    'limited': False, 'missing': True}
        try:
            with (home/'session_index.jsonl').open('rb') as stream:
                for row in records(stream, {'skipped': 0, 'limited': False}):
                    if isinstance(row.get('id'), str) and isinstance(row.get('thread_name'), str):
                        titles[row['id']] = row['thread_name'][:160]
        except OSError:
            pass
        # Do not follow links or descend into sub-agent directories.
        for directory, dirs, names in os.walk(root, followlinks=False):
            dirs[:] = [d for d in dirs if d != 'subagents' and not (Path(directory)/d).is_symlink()]
            for name in names:
                walked += 1
                if walked > 20000 or time.monotonic()-started > 8:
                    limited = True
                    break
                if not name.endswith('.jsonl') or name.startswith('agent-'):
                    continue
                path = Path(directory)/name
                try:
                    if path.is_symlink() or root not in path.resolve().parents:
                        continue
                    stat = path.stat()
                    files.append((stat.st_mtime_ns, stat.st_size, path))
                except OSError:
                    errors += 1
            if limited:
                break
    workspaces = {}
    files.sort(key=lambda f: (f[0], str(f[2])), reverse=True)
    manifest, changed = [], []
    title_ids = set()
    for mtime, size, path in files[:limit]:
        # Codex filenames end in the thread UUID; avoid returning the entire title index.
        title_ids.add(path.stem[-36:])
        name = str(path.relative_to(root))
        signature = [mtime, size]
        manifest.append({'name': name, 'signature': signature})
        if known.get(name) == signature or len(changed) >= 12 or time.monotonic()-started > 12:
            continue
        try:
            stamp = datetime.fromtimestamp(mtime/1e9, timezone.utc).isoformat()
            with path.open('rb') as stream:
                if source == 'Cursor':
                    item = cursor_session(stream, name, stamp, workspaces)
                else:
                    item = parse_session(stream, source, name, stamp)
            if item:
                title_ids.add(item['sessionId'])
                item['title'] = titles.get(item['sessionId'], item['title'])
                compact_item(item)
            changed.append({'name': name, 'signature': signature, 'item': item})
        except (OSError, ValueError, TypeError):
            errors += 1
    return {'version': 1, 'manifest': manifest, 'changed': changed,
            'titles': {sid: title for sid, title in titles.items() if sid in title_ids},
            'found': len(files), 'errors': errors, 'limited': limited}
