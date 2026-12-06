"""Confirmed, allowlisted cache clearing; original session stores are never targets."""
import os
import shutil
import threading
import time
import uuid
from contextlib import contextmanager
from functools import wraps
from pathlib import Path

from tide.core.clients import trae_desktop_roots, trae_home, traex_home
from tide.core.processes import alive
from tide.core.settings import file_lock, read_json, write_json

CONTROL = '.cache-control.json'
CONFIRM = 'CLEAR TIDE CACHE'
WARNING = (
    'This permanently removes the selected Tide data and cancels running Tide jobs. '
    'Recommendations include saved cards, todos, feedback and delivery history. '
    'Run records include usage counters and old cache recovery backups. No new backup is created. '
    'Rebuilding may take time and model usage. Original sessions, project files, settings '
    'and generated work files are preserved. Automatic preparation stays paused until the next explicit request.'
)
GROUPS = {
    'recommendations': {
        'label': 'Recommendations and interactions',
        'description': 'Cards, saved items, todos, feedback and seen-topic history.',
        'files': ('skill-history.json', 'recommendations.json'),
        'folders': (),
        'fields': ('cards', 'todos', 'exposures', 'deliveries', 'feedbackEvents', 'starterShown',
                   'todoScans', 'todoCoverage', 'stockUnderstanding', 'behavior', 'selectionEvents'),
    },
    'sessions': {
        'label': 'Session analysis',
        'description': 'Tide copies and analyses of sessions; original sessions are never removed.',
        'files': ('user-understanding.json', 'user-synthesis.json', 'profiles.json', 'language-state.json',
                  'context-state.json', 'private-names.json', 'selected_imports.json'),
        'folders': ('session-context', 'remote-sessions'),
        'fields': ('preferencePolicies', 'sessionAvailability'),
    },
    'sources': {
        'label': 'Public sources',
        'description': 'Fetched articles, search results, images and material matching.',
        'files': ('discoveries.json', 'social-discoveries.json', 'open-discoveries.json',
                  'targeted-discoveries.json', 'keyword-discoveries.json', 'skills-sh-discoveries.json',
                  'discovered-sources.json', 'article-excerpts.json', 'content-index.json', 'anchor-pairs.json',
                  'declined-materials.json', 'material-quality.json', 'material-pool.json', 'source-images.json'),
        'folders': (),
        'fields': (),
    },
    'runs': {
        'label': 'Run records',
        'description': 'Execution history, intermediate batches, usage counters and old cache backups.',
        'files': ('warmup-status.json', 'source-stats.json'),
        'folders': ('batches', 'model-budget'),
        'fields': ('jobs', 'todoJobs', 'jobHistory', 'budgetReservations'),
    },
}
FILES = tuple(name for group in GROUPS.values() for name in group['files'])
FOLDERS = tuple(name for group in GROUPS.values() for name in group['folders'])


def selection(groups=None):
    if groups is None or groups == ['all']:
        return list(GROUPS)
    if (not isinstance(groups, list) or not groups
            or any(not isinstance(key, str) or key not in GROUPS for key in groups)):
        raise ValueError('Select all or at least one of: ' + ', '.join(GROUPS))
    return list(dict.fromkeys(groups))


_local = threading.local()
_slots_lock = threading.Lock()
_slots = {}


class _LeaseSlot:
    def __init__(self):
        self.lock = threading.Lock()
        self.count = 0
        self.token = None


def _lease_slot(key):
    slot_key = (os.getpid(), key)
    with _slots_lock:
        slot = _slots.get(slot_key)
        if slot is None:
            slot = _LeaseSlot()
            _slots[slot_key] = slot
        return slot


def control(root):
    value = read_json(Path(root) / CONTROL, {})
    return value if isinstance(value, dict) else {}


def paused(root):
    c = control(root)
    return bool(c.get('paused') or c.get('clearing'))


def resume(root):
    with file_lock(root, '.cache-control.lock'):
        c = control(root)
        if c.get('clearing') and alive(c.get('owner')):
            raise ValueError('Cache clearing is in progress. Retry when it finishes.')
        if c.get('paused') or c.get('clearing'):
            c.update(paused=False, clearing=False)
            write_json(Path(root) / CONTROL, c)


@contextmanager
def activity(root):
    """Short registry lock; concurrent threads in one process share a single lease."""
    root = Path(root).resolve()
    key = str(root)
    held = getattr(_local, 'held', {})
    if held.get(key):
        yield
        return
    slot = _lease_slot(key)
    with slot.lock:
        if slot.count == 0:
            token = uuid.uuid4().hex
            with file_lock(root, '.cache-control.lock'):
                c = control(root)
                if c.get('clearing') and alive(c.get('owner')):
                    raise ValueError('Cache clearing is in progress. Retry when it finishes.')
                leases = {k: v for k, v in c.get('leases', {}).items() if alive(v)}
                leases[token] = os.getpid()
                c['leases'] = leases
                write_json(root / CONTROL, c)
            slot.token = token
            slot.count = 1
        else:
            c = control(root)
            if c.get('clearing') and alive(c.get('owner')):
                raise ValueError('Cache clearing is in progress. Retry when it finishes.')
            slot.count += 1
    _local.held = {**held, key: True}
    try:
        yield
    finally:
        _local.held = held
        with slot.lock:
            slot.count -= 1
            if slot.count == 0:
                token, slot.token = slot.token, None
                if root.exists() and token:
                    try:
                        with file_lock(root, '.cache-control.lock'):
                            c = control(root)
                            c.setdefault('leases', {}).pop(token, None)
                            write_json(root / CONTROL, c)
                    except FileNotFoundError:
                        pass


def guarded(root_for):
    def decorate(fn):
        @wraps(fn)
        def call(*args, **kwargs):
            with activity(root_for(*args, **kwargs)):
                return fn(*args, **kwargs)
        return call
    return decorate


def targets(app, groups=None):
    groups = selection(groups)
    if app.feed.path.is_symlink():
        raise ValueError('Refusing a symlink ledger.')
    roots = [app.directory.resolve(), app.feed.directory.resolve()]
    home = Path.home()
    protected = [home / '.codex', home / '.claude', home / '.cursor', home / '.trae', home / 'Library/Application Support/Cursor']
    protected.extend([trae_home(), traex_home(), *trae_desktop_roots()])
    if os.environ.get('CODEX_HOME'):
        protected.append(Path(os.environ['CODEX_HOME']).expanduser().resolve())
    for root in roots:
        if any(part in ('.codex', '.claude', '.cursor', '.trae', 'sessions', 'archived_sessions') for part in root.parts):
            raise ValueError('Original session directories are never cache-clear targets.')
        if any(root == p.resolve() or root.is_relative_to(p.resolve()) or p.resolve().is_relative_to(root) for p in protected):
            raise ValueError('Refusing to clear a session/client directory. Use a dedicated Tide data directory.')
    found = []
    for root in dict.fromkeys(roots):
        for name in dict.fromkeys(name for key in groups for name in (*GROUPS[key]['files'], *GROUPS[key]['folders'])):
            p = root / name
            if p.is_symlink():
                raise ValueError('Refusing a symlink cache target: ' + str(p))
            if p.exists():
                if p.is_dir() and any(x.is_symlink() for x in p.rglob('*')):
                    raise ValueError('Refusing a cache directory containing symlinks: ' + str(p))
                found.append(p)
    if 'runs' in groups:
        for pattern in ('tide-cache-backup-*', 'zhigeng-cache-backup-*'):
            for path in app.directory.parent.glob(pattern):
                manifest = read_json(path / 'manifest.json', {})
                if not isinstance(manifest, dict) or manifest.get('state') not in (
                    str(app.feed.path),
                    str(app.feed.directory / 'skill-history.json'),
                ):
                    continue
                if path.is_symlink() or any(x.is_symlink() for x in path.rglob('*')):
                    raise ValueError('Refusing a symlink cache backup: ' + str(path))
                found.append(path)
    return found


def preview(app, groups=None):
    chosen = selection(groups)
    paths = targets(app, chosen)
    state = app.feed.state()
    options = []
    for key, group in GROUPS.items():
        entries = sum(
            len(state.get(field, {}))
            for field in group['fields']
            if isinstance(state.get(field), (list, dict))
        )
        options.append({
            'id': key, 'label': group['label'], 'description': group['description'],
            'selected': key in chosen, 'records': entries,
            'paths': len(targets(app, [key])),
        })
    return {
        'warning': WARNING, 'confirmation': CONFIRM, 'groups': options, 'selected': chosen,
        'cachePaths': [str(p) for p in paths],
        'bytes': sum(x.stat().st_size for p in paths for x in ([p] if p.is_file() else p.rglob('*')) if x.is_file()),
        'dataDirectory': str(app.directory), 'requiresConfirmation': True,
    }


def clear(app, confirmation=None, timeout=30, groups=None):
    chosen = selection(groups)
    if confirmation != CONFIRM:
        raise ValueError('Explicit confirmation is required. Preview the cache clear operation first.')
    paths = targets(app, chosen)
    root = app.directory
    with file_lock(root, '.cache-control.lock'):
        c = control(root)
        if c.get('clearing') and alive(c.get('owner')):
            raise ValueError('Cache clearing is already running.')
        c.update(clearing=True, owner=os.getpid())
        write_json(root / CONTROL, c)
    changed = False
    try:
        state = app.feed.state()
        worker_pids = []
        for group in ('jobs', 'todoJobs'):
            for job in state.get(group, {}).values():
                if job.get('status') in ('running', 'queued'):
                    if job.get('pid') and job['pid'] != os.getpid():
                        worker_pids.append(job['pid'])
                    app.cancel_job(job['id'])
        deadline = time.monotonic() + timeout
        while True:
            c = control(root)
            if not any(alive(pid) for pid in [*c.get('leases', {}).values(), *worker_pids]):
                break
            if time.monotonic() >= deadline:
                raise ValueError('Tide work has not stopped yet; no caches were removed. Retry after it finishes.')
            time.sleep(.1)
        from tide.core.ledger import state_lock
        with state_lock(app.feed.directory):
            paths = targets(app, chosen)
            fields = [field for key in chosen for field in GROUPS[key]['fields']]
            web_interaction_keys = ('ratings', 'engagement', 'readingLevels', 'sources')
            if 'recommendations' in chosen and 'runs' in chosen:
                clear_web, keep_web = (), ()
            elif 'recommendations' in chosen:
                clear_web, keep_web = web_interaction_keys, None
            elif 'runs' in chosen:
                clear_web, keep_web = (), web_interaction_keys
            else:
                clear_web, keep_web = (), None
            app.feed.clear_fields(fields, clear_web_keys=clear_web, keep_web_keys=keep_web)
            changed = True
            for p in paths:
                if p.is_dir():
                    shutil.rmtree(p)
                else:
                    p.unlink()
        return {
            'cleared': True, 'selected': chosen, 'removedPaths': len(paths),
            'nextRequest': 'cold_start' if set(chosen) == set(GROUPS) else 'rebuild_selected',
            'preserved': ['original sessions', 'project files', 'settings', 'generated work files'],
        }
    finally:
        with file_lock(root, '.cache-control.lock'):
            c = control(root)
            c.update(clearing=False, owner=None)
            if changed:
                epoch = uuid.uuid4().hex
                resets = {**c.get('resets', {}), **{key: epoch for key in chosen}}
                c = {'paused': True, 'clearing': False, 'epoch': epoch, 'resets': resets, 'leases': {}}
            write_json(root / CONTROL, c)
