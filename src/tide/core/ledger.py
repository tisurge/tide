"""Unified SQLite WAL recommendation ledger and short cross-process writer transactions.

All reads and single-row worker heartbeats run lock-free against SQLite WAL.
Short read-modify-write transactions serialize writers with a cross-process lock
that is never held across network calls or subprocess launches.
"""
import json
import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from tide.core.settings import LockBusyError

_WORKER_MODE = False
_DELIVERY_LIMIT = 250
_FULL_HISTORY_DETAIL = 30
_BULKY_JOB_FIELDS = ('calls', 'timeline', 'activity', 'waveDiagnostics')
_TABLE_KEYS = frozenset(('cards', 'todos', 'deliveries', 'jobs', 'todoJobs', 'jobHistory'))

_REQUIRED_TABLES = frozenset(('meta', 'cards', 'todos', 'deliveries', 'jobs', 'job_history', 'kv'))

_SCHEMA_STATEMENTS = (
    """CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
)""",
    """CREATE TABLE IF NOT EXISTS cards (
    id TEXT PRIMARY KEY,
    seq INTEGER NOT NULL,
    delivered_at REAL NOT NULL DEFAULT 0,
    web_shown_at REAL NOT NULL DEFAULT 0,
    valid_until REAL NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT '',
    feedback TEXT NOT NULL DEFAULT '',
    cache_scope TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT '',
    data TEXT NOT NULL
)""",
    'CREATE INDEX IF NOT EXISTS idx_cards_seq ON cards(seq)',
    """CREATE INDEX IF NOT EXISTS idx_cards_shown ON cards(
    CASE WHEN web_shown_at > delivered_at THEN web_shown_at ELSE delivered_at END DESC,
    created_at DESC
)""",
    'CREATE INDEX IF NOT EXISTS idx_cards_scope ON cards(cache_scope, delivered_at, valid_until)',
    """CREATE TABLE IF NOT EXISTS todos (
    id TEXT PRIMARY KEY,
    status TEXT NOT NULL DEFAULT 'open',
    checked_at REAL NOT NULL DEFAULT 0,
    data TEXT NOT NULL
)""",
    """CREATE TABLE IF NOT EXISTS deliveries (
    request_id TEXT PRIMARY KEY,
    delivered_at REAL NOT NULL DEFAULT 0,
    data TEXT NOT NULL
)""",
    'CREATE INDEX IF NOT EXISTS idx_deliveries_at ON deliveries(delivered_at DESC)',
    """CREATE TABLE IF NOT EXISTS jobs (
    kind TEXT NOT NULL,
    scope_key TEXT NOT NULL,
    id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL DEFAULT 0,
    heartbeat_at REAL,
    heartbeat_mono REAL,
    model_requests INTEGER,
    model_request_limit INTEGER,
    data TEXT NOT NULL,
    PRIMARY KEY (kind, scope_key)
)""",
    'CREATE INDEX IF NOT EXISTS idx_jobs_id ON jobs(kind, id)',
    """CREATE TABLE IF NOT EXISTS job_history (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    created_at REAL NOT NULL DEFAULT 0,
    data TEXT NOT NULL
)""",
    'CREATE INDEX IF NOT EXISTS idx_job_history_created ON job_history(created_at DESC)',
    """CREATE TABLE IF NOT EXISTS kv (
    key TEXT PRIMARY KEY,
    data TEXT NOT NULL
)""",
)

_THREAD_CONNS = threading.local()


def set_worker_mode(enabled):
    global _WORKER_MODE
    previous = _WORKER_MODE
    _WORKER_MODE = bool(enabled)
    return previous


def _num(value, default=0.0):
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else default


def _dump(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


@contextmanager
def state_lock(directory, timeout=None):
    """Cross-process writer lock for short read/validate/write transactions."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    wait_seconds = (30 if _WORKER_MODE else 8) if timeout is None else timeout
    with (directory / '.skill.lock').open('a+b') as stream:
        try:
            os.chmod(stream.name, 0o600)
        except OSError:
            pass
        if not Path(stream.name).stat().st_size:
            stream.write(b'0')
            stream.flush()
        deadline = time.monotonic() + wait_seconds
        while True:
            try:
                stream.seek(0)
                if os.name == 'nt':
                    import msvcrt
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise LockBusyError('Another Tide process is saving. Try again shortly.')
                time.sleep(.02)
        try:
            yield
        finally:
            if os.name == 'nt':
                import msvcrt
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def _compact_ledger(state):
    """Bound delivery receipts and strip heavy job telemetry from archived snapshots."""
    if not isinstance(state, dict):
        return
    deliveries = state.get('deliveries')
    if isinstance(deliveries, dict):
        for receipt in deliveries.values():
            result = receipt.get('result') if isinstance(receipt, dict) else None
            if not isinstance(result, dict):
                continue
            for key in ('refill', 'todoRefresh'):
                sub = result.get(key)
                if isinstance(sub, dict):
                    for field in _BULKY_JOB_FIELDS:
                        sub.pop(field, None)
        if len(deliveries) > _DELIVERY_LIMIT:
            ranked = sorted(
                enumerate(deliveries.items()),
                key=lambda item: (_num(item[1][1].get('deliveredAt')) if isinstance(item[1][1], dict) else 0.0, item[0]),
            )
            keep = {k for _, (k, _) in ranked[-_DELIVERY_LIMIT:]}
            for key in [k for k in deliveries if k not in keep]:
                deliveries.pop(key, None)
    history = state.get('jobHistory')
    if isinstance(history, list) and len(history) > _FULL_HISTORY_DETAIL:
        for row in history[:-_FULL_HISTORY_DETAIL]:
            if isinstance(row, dict):
                for field in ('activity', 'timeline', 'waveDiagnostics'):
                    row.pop(field, None)


def _db_error(error):
    text = str(error).lower()
    if isinstance(error, sqlite3.OperationalError) and ('locked' in text or 'busy' in text):
        return LockBusyError('Another Tide process is saving. Try again shortly.')
    return ValueError("Tide's stock record is damaged. Serving has stopped; preserve the file and restore a backup.")


def _card_row(seq, card):
    return (
        str(card.get('id') or f'card-{seq}'),
        seq,
        _num(card.get('deliveredAt')),
        _num(card.get('webShownAt')),
        _num(card.get('validUntil')),
        str(card.get('createdAt') or ''),
        str(card.get('feedback') or ''),
        str(card.get('cacheScope') or ''),
        str(card.get('kind') or ''),
        _dump(card),
    )


def _merge_job_heartbeat(job, hb_at, hb_mono, reqs, req_limit):
    if hb_at is not None and hb_at >= _num(job.get('heartbeatAt')):
        job['heartbeatAt'] = hb_at
        if hb_mono is not None:
            job['heartbeatMonotonic'] = hb_mono
    if reqs is not None and reqs >= int(job.get('modelRequests') or 0):
        job['modelRequests'] = reqs
    if req_limit is not None and 'modelRequestLimit' not in job:
        job['modelRequestLimit'] = req_limit
    return job


class LedgerStore:
    def __init__(self, directory, settings_directory):
        self.directory = Path(directory).expanduser().resolve()
        self.settings_directory = Path(settings_directory).expanduser().resolve()
        self.path = self.directory / 'tide.db'

    def _pool(self):
        pool = getattr(_THREAD_CONNS, 'pool', None)
        if pool is None:
            pool = {}
            _THREAD_CONNS.pool = pool
        return pool

    def close(self):
        pool = self._pool()
        entry = pool.pop(str(self.path), None)
        if entry is not None:
            try:
                entry[0].close()
            except sqlite3.Error:
                pass

    def _connect(self, *, create=False):
        if not create and not self.path.exists():
            return None
        key = str(self.path)
        pool = self._pool()
        try:
            stat = self.path.stat()
            dev_ino = (stat.st_dev, stat.st_ino)
            size = stat.st_size
        except FileNotFoundError:
            dev_ino, size = None, 0
        if 0 < size < 512:
            # Never close a pooled WAL connection here: sqlite3_close() checkpoints
            # -wal back over the damaged file instead of preserving it untouched.
            raise _db_error(sqlite3.DatabaseError('Damaged ledger file.')) from None
        cached = pool.get(key)
        if cached is not None:
            conn, cached_dev_ino = cached
            if dev_ino is not None and dev_ino == cached_dev_ino:
                return conn
            try:
                conn.close()
            except sqlite3.Error:
                pass
            pool.pop(key, None)
        if not create and dev_ino is None:
            return None
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        timeout = 30.0 if _WORKER_MODE else 8.0
        conn = None
        try:
            conn = sqlite3.connect(str(self.path), timeout=timeout, isolation_level=None)
            conn.execute(f'PRAGMA busy_timeout={int(timeout * 1000)}')
            conn.execute('PRAGMA temp_store=MEMORY')
            existing_tables = {
                r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            schema_ready = _REQUIRED_TABLES.issubset(existing_tables)
            if schema_ready:
                ver_row = conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
                schema_ready = ver_row is not None
            if schema_ready:
                if create:
                    conn.execute('PRAGMA synchronous=NORMAL')
                    mode = conn.execute('PRAGMA journal_mode').fetchone()
                    if not mode or str(mode[0]).lower() != 'wal':
                        conn.execute('PRAGMA journal_mode=WAL')
            elif create:
                conn.execute('PRAGMA journal_mode=WAL')
                conn.execute('PRAGMA synchronous=NORMAL')
                conn.execute('BEGIN IMMEDIATE')
                try:
                    for stmt in _SCHEMA_STATEMENTS:
                        conn.execute(stmt)
                    conn.execute("INSERT OR IGNORE INTO meta(key, value) VALUES ('schema_version', '1')")
                    conn.execute("INSERT OR IGNORE INTO meta(key, value) VALUES ('revision', '0')")
                    conn.execute('COMMIT')
                except Exception:
                    if conn.in_transaction:
                        conn.execute('ROLLBACK')
                    raise
                try:
                    os.chmod(self.path, 0o600)
                except OSError:
                    pass
            else:
                if self.path.stat().st_size == 0 or existing_tables.issubset(_REQUIRED_TABLES):
                    conn.close()
                    return None
                raise sqlite3.DatabaseError('Missing ledger tables.')
            stat = self.path.stat()
            pool[key] = (conn, (stat.st_dev, stat.st_ino))
            return conn
        except sqlite3.Error as error:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
            raise _db_error(error) from None

    @staticmethod
    def _bump_revision(conn):
        row = conn.execute("SELECT value FROM meta WHERE key='revision'").fetchone()
        rev = (int(row[0]) if row else 0) + 1
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('revision', ?)", (str(rev),))
        return rev

    def revision(self):
        conn = self._connect(create=False)
        if conn is None:
            return 0
        try:
            row = conn.execute("SELECT value FROM meta WHERE key='revision'").fetchone()
            return int(row[0]) if row else 0
        except sqlite3.Error as error:
            raise _db_error(error) from None

    def next_expiry(self, now, *, channel='skill'):
        """Return the earliest future validUntil among unseen cards for channel, or None."""
        conn = self._connect(create=False)
        if conn is None:
            return None
        try:
            where = (
                'delivered_at = 0 AND web_shown_at = 0 AND valid_until > ?'
                if channel == 'web' else
                'delivered_at = 0 AND valid_until > ?'
            )
            row = conn.execute(f'SELECT MIN(valid_until) FROM cards WHERE {where}', (float(now),)).fetchone()
            return float(row[0]) if row and row[0] is not None else None
        except sqlite3.Error as error:
            raise _db_error(error) from None

    def get_card(self, card_id):
        if not card_id:
            return None
        conn = self._connect(create=False)
        if conn is None:
            return None
        try:
            row = conn.execute('SELECT data FROM cards WHERE id=?', (card_id,)).fetchone()
            return json.loads(row[0]) if row else None
        except (sqlite3.Error, ValueError) as error:
            raise _db_error(error) from None

    def visible_cards(self, *, limit=None, predicate=None):
        """Return delivered or web-shown cards in canonical newest-shown-first order."""
        conn = self._connect(create=False)
        if conn is None:
            return []
        try:
            sql = (
                'SELECT data FROM cards '
                'WHERE delivered_at > 0 OR web_shown_at > 0 '
                'ORDER BY CASE WHEN web_shown_at > delivered_at THEN web_shown_at ELSE delivered_at END DESC, '
                'created_at DESC'
            )
            params = ()
            if limit is not None and predicate is None:
                sql += ' LIMIT ?'
                params = (int(limit),)
            cards = []
            for (raw,) in conn.execute(sql, params):
                card = json.loads(raw)
                if predicate is not None and not predicate(card):
                    continue
                cards.append(card)
                if limit is not None and len(cards) >= limit:
                    break
            return cards
        except (sqlite3.Error, ValueError) as error:
            raise _db_error(error) from None

    def card_feedback_map(self):
        conn = self._connect(create=False)
        if conn is None:
            return {}
        try:
            return {
                cid: fb
                for cid, fb in conn.execute("SELECT id, feedback FROM cards WHERE feedback != ''")
            }
        except sqlite3.Error as error:
            raise _db_error(error) from None

    def stock_cards(self):
        """Return undelivered cards in insertion order (fast path for status/availability)."""
        conn = self._connect(create=False)
        if conn is None:
            return []
        try:
            return [
                json.loads(raw)
                for (raw,) in conn.execute('SELECT data FROM cards WHERE delivered_at = 0 ORDER BY seq ASC')
            ]
        except (sqlite3.Error, ValueError) as error:
            raise _db_error(error) from None

    def recent_cards(self, limit=48):
        """Return the newest cards in reverse insertion order without loading the whole ledger."""
        conn = self._connect(create=False)
        if conn is None:
            return []
        try:
            return [
                json.loads(raw)
                for (raw,) in conn.execute('SELECT data FROM cards ORDER BY seq DESC LIMIT ?', (int(limit),))
            ]
        except (sqlite3.Error, ValueError) as error:
            raise _db_error(error) from None

    def get_delivery(self, request_id):
        if not request_id:
            return None
        conn = self._connect(create=False)
        if conn is None:
            return None
        try:
            row = conn.execute('SELECT data FROM deliveries WHERE request_id=?', (request_id,)).fetchone()
            return json.loads(row[0]) if row else None
        except (sqlite3.Error, ValueError) as error:
            raise _db_error(error) from None

    def get_todos(self):
        conn = self._connect(create=False)
        if conn is None:
            return {}
        try:
            return {tid: json.loads(raw) for tid, raw in conn.execute('SELECT id, data FROM todos')}
        except (sqlite3.Error, ValueError) as error:
            raise _db_error(error) from None

    def get_jobs(self, kind=None):
        conn = self._connect(create=False)
        if conn is None:
            return {} if kind else {'jobs': {}, 'todoJobs': {}}
        try:
            if kind is not None:
                norm_kind = 'todo' if kind in ('todo', 'todos', 'todoJobs') else 'refill'
                out = {}
                for scope_key, hb_at, hb_mono, reqs, req_limit, raw in conn.execute(
                    'SELECT scope_key, heartbeat_at, heartbeat_mono, model_requests, model_request_limit, data '
                    'FROM jobs WHERE kind=?',
                    (norm_kind,),
                ):
                    out[scope_key] = _merge_job_heartbeat(json.loads(raw), hb_at, hb_mono, reqs, req_limit)
                return out
            refill, todo = {}, {}
            for row_kind, scope_key, hb_at, hb_mono, reqs, req_limit, raw in conn.execute(
                'SELECT kind, scope_key, heartbeat_at, heartbeat_mono, model_requests, model_request_limit, data FROM jobs'
            ):
                target = refill if row_kind == 'refill' else todo
                target[scope_key] = _merge_job_heartbeat(json.loads(raw), hb_at, hb_mono, reqs, req_limit)
            return {'jobs': refill, 'todoJobs': todo}
        except (sqlite3.Error, ValueError) as error:
            raise _db_error(error) from None

    def get_kv(self, key, default=None):
        conn = self._connect(create=False)
        if conn is None:
            return default
        try:
            row = conn.execute('SELECT data FROM kv WHERE key=?', (key,)).fetchone()
            return json.loads(row[0]) if row else default
        except (sqlite3.Error, ValueError) as error:
            raise _db_error(error) from None

    def state(self):
        """Load the full ledger snapshot cleanly without blocking writers."""
        conn = self._connect(create=False)
        if conn is None:
            return {'cards': [], 'jobs': {}, 'todoJobs': {}}
        try:
            conn.execute('BEGIN')
            try:
                cards = [json.loads(raw) for (raw,) in conn.execute('SELECT data FROM cards ORDER BY seq ASC')]
                data = {'cards': cards, 'jobs': {}, 'todoJobs': {}}
                todos = {tid: json.loads(raw) for tid, raw in conn.execute('SELECT id, data FROM todos')}
                if todos:
                    data['todos'] = todos
                deliveries = {rid: json.loads(raw) for rid, raw in conn.execute('SELECT request_id, data FROM deliveries')}
                if deliveries:
                    data['deliveries'] = deliveries
                jobs, todo_jobs = {}, {}
                for kind, scope_key, hb_at, hb_mono, reqs, req_limit, raw in conn.execute(
                    'SELECT kind, scope_key, heartbeat_at, heartbeat_mono, model_requests, model_request_limit, data FROM jobs'
                ):
                    target = jobs if kind == 'refill' else todo_jobs
                    target[scope_key] = _merge_job_heartbeat(json.loads(raw), hb_at, hb_mono, reqs, req_limit)
                data['jobs'] = jobs
                data['todoJobs'] = todo_jobs
                history = [
                    json.loads(raw)
                    for (raw,) in conn.execute('SELECT data FROM job_history ORDER BY created_at ASC')
                ]
                if history:
                    data['jobHistory'] = history
                for key, raw in conn.execute('SELECT key, data FROM kv'):
                    data[key] = json.loads(raw)
                return data
            finally:
                if conn.in_transaction:
                    conn.execute('ROLLBACK')
        except (sqlite3.Error, ValueError, TypeError) as error:
            raise _db_error(error) from None

    def save(self, state):
        """Atomically persist the full ledger snapshot and increment revision."""
        if not isinstance(state, dict) or not isinstance(state.get('cards'), list):
            raise ValueError('Invalid ledger state.')
        for dict_key in ('deliveries', 'jobs', 'todoJobs', 'todos'):
            if dict_key in state and state[dict_key] is not None and not isinstance(state[dict_key], dict):
                raise ValueError('Invalid ledger state.')
        _compact_ledger(state)
        conn = self._connect(create=True)
        try:
            conn.execute('BEGIN IMMEDIATE')
            try:
                existing_hb = {}
                for kind, scope_key, job_id, hb_at, hb_mono, reqs, req_limit, raw in conn.execute(
                    'SELECT kind, scope_key, id, heartbeat_at, heartbeat_mono, model_requests, model_request_limit, data FROM jobs'
                ):
                    try:
                        prev_json_at = json.loads(raw).get('heartbeatAt')
                    except ValueError:
                        prev_json_at = None
                    existing_hb[(kind, scope_key, job_id)] = (hb_at, hb_mono, reqs, req_limit, prev_json_at)
                conn.execute('DELETE FROM cards')
                card_rows = [_card_row(i, c) for i, c in enumerate(state['cards']) if isinstance(c, dict)]
                if card_rows:
                    conn.executemany(
                        'INSERT OR REPLACE INTO cards(id, seq, delivered_at, web_shown_at, valid_until, '
                        'created_at, feedback, cache_scope, kind, data) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                        card_rows,
                    )
                conn.execute('DELETE FROM todos')
                todos = state.get('todos')
                if isinstance(todos, dict) and todos:
                    conn.executemany(
                        'INSERT OR REPLACE INTO todos(id, status, checked_at, data) VALUES (?, ?, ?, ?)',
                        [
                            (tid, str(t.get('status') or 'open'), _num(t.get('checkedAt')), _dump(t))
                            for tid, t in todos.items() if isinstance(t, dict)
                        ],
                    )
                conn.execute('DELETE FROM deliveries')
                deliveries = state.get('deliveries')
                if isinstance(deliveries, dict) and deliveries:
                    conn.executemany(
                        'INSERT OR REPLACE INTO deliveries(request_id, delivered_at, data) VALUES (?, ?, ?)',
                        [
                            (rid, _num(rec.get('deliveredAt')) if isinstance(rec, dict) else 0.0, _dump(rec))
                            for rid, rec in deliveries.items()
                        ],
                    )
                conn.execute('DELETE FROM jobs')
                job_rows = []
                for field, kind in (('jobs', 'refill'), ('todoJobs', 'todo')):
                    group = state.get(field)
                    if not isinstance(group, dict):
                        continue
                    for scope_key, job in group.items():
                        if not isinstance(job, dict):
                            continue
                        jid = str(job.get('id') or scope_key)
                        hb_at = job.get('heartbeatAt')
                        hb_mono = job.get('heartbeatMonotonic')
                        reqs = job.get('modelRequests')
                        req_limit = job.get('modelRequestLimit')
                        prev = existing_hb.get((kind, scope_key, jid))
                        if prev is not None and job.get('status') == 'running':
                            p_at, p_mono, p_reqs, p_limit, prev_json_at = prev
                            if p_at is not None and _num(hb_at) >= _num(prev_json_at) and p_at > _num(hb_at):
                                hb_at, hb_mono = p_at, p_mono
                            if p_reqs is not None and p_reqs > int(reqs or 0):
                                reqs = p_reqs
                            if req_limit is None and p_limit is not None:
                                req_limit = p_limit
                        job_rows.append((
                            kind, scope_key, jid, str(job.get('status') or ''),
                            _num(job.get('createdAt')), hb_at, hb_mono, reqs, req_limit, _dump(job),
                        ))
                if job_rows:
                    conn.executemany(
                        'INSERT OR REPLACE INTO jobs(kind, scope_key, id, status, created_at, '
                        'heartbeat_at, heartbeat_mono, model_requests, model_request_limit, data) '
                        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                        job_rows,
                    )
                conn.execute('DELETE FROM job_history')
                history = state.get('jobHistory')
                if isinstance(history, list) and history:
                    conn.executemany(
                        'INSERT OR REPLACE INTO job_history(id, kind, created_at, data) VALUES (?, ?, ?, ?)',
                        [
                            (str(row.get('id') or i), str(row.get('kind') or ''), _num(row.get('createdAt')), _dump(row))
                            for i, row in enumerate(history) if isinstance(row, dict)
                        ],
                    )
                conn.execute('DELETE FROM kv')
                kv_rows = [
                    (key, _dump(val))
                    for key, val in state.items()
                    if key not in _TABLE_KEYS
                ]
                if kv_rows:
                    conn.executemany('INSERT OR REPLACE INTO kv(key, data) VALUES (?, ?)', kv_rows)
                rev = self._bump_revision(conn)
                conn.execute('COMMIT')
                return rev
            except Exception:
                if conn.in_transaction:
                    conn.execute('ROLLBACK')
                raise
        except sqlite3.Error as error:
            raise _db_error(error) from None

    def save_job(self, kind, scope_key, job):
        """Targeted single-row job write to avoid full-ledger WAL amplification on progress updates."""
        norm_kind = 'todo' if kind in ('todo', 'todos', 'todoJobs') else 'refill'
        conn = self._connect(create=True)
        try:
            conn.execute('BEGIN IMMEDIATE')
            try:
                jid = str(job.get('id') or scope_key)
                hb_at = job.get('heartbeatAt')
                hb_mono = job.get('heartbeatMonotonic')
                reqs = job.get('modelRequests')
                req_limit = job.get('modelRequestLimit')
                row = conn.execute(
                    'SELECT heartbeat_at, heartbeat_mono, model_requests, model_request_limit, data '
                    'FROM jobs WHERE kind=? AND scope_key=? AND id=?',
                    (norm_kind, scope_key, jid),
                ).fetchone()
                if row is not None and job.get('status') == 'running':
                    p_at, p_mono, p_reqs, p_limit, raw_data = row
                    try:
                        prev_json_at = json.loads(raw_data).get('heartbeatAt')
                    except Exception:
                        prev_json_at = None
                    if p_at is not None and _num(hb_at) >= _num(prev_json_at) and p_at > _num(hb_at):
                        hb_at, hb_mono = p_at, p_mono
                    if p_reqs is not None and p_reqs > int(reqs or 0):
                        reqs = p_reqs
                    if req_limit is None and p_limit is not None:
                        req_limit = p_limit
                conn.execute(
                    'INSERT OR REPLACE INTO jobs(kind, scope_key, id, status, created_at, '
                    'heartbeat_at, heartbeat_mono, model_requests, model_request_limit, data) '
                    'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                    (
                        norm_kind, scope_key, jid, str(job.get('status') or ''),
                        _num(job.get('createdAt')), hb_at, hb_mono, reqs, req_limit, _dump(job),
                    ),
                )
                rev = self._bump_revision(conn)
                conn.execute('COMMIT')
                return rev
            except Exception:
                if conn.in_transaction:
                    conn.execute('ROLLBACK')
                raise
        except sqlite3.Error as error:
            raise _db_error(error) from None

    def update_card_and_kv(self, card, kv_updates=None):
        """Fast single-card + metadata commit for Web feedback, ratings and handoff."""
        conn = self._connect(create=True)
        try:
            conn.execute('BEGIN IMMEDIATE')
            try:
                cid = str(card['id'])
                row = conn.execute('SELECT seq FROM cards WHERE id=?', (cid,)).fetchone()
                if row is not None:
                    seq = row[0]
                else:
                    max_row = conn.execute('SELECT COALESCE(MAX(seq), -1) FROM cards').fetchone()
                    seq = max_row[0] + 1
                conn.execute(
                    'INSERT OR REPLACE INTO cards(id, seq, delivered_at, web_shown_at, valid_until, '
                    'created_at, feedback, cache_scope, kind, data) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                    _card_row(seq, card),
                )
                for key, value in (kv_updates or {}).items():
                    conn.execute('INSERT OR REPLACE INTO kv(key, data) VALUES (?, ?)', (key, _dump(value)))
                rev = self._bump_revision(conn)
                conn.execute('COMMIT')
                return rev
            except Exception:
                if conn.in_transaction:
                    conn.execute('ROLLBACK')
                raise
        except sqlite3.Error as error:
            raise _db_error(error) from None

    def mark_delivered(
        self,
        cards,
        *,
        delivery_key=None,
        delivery_record=None,
        exposures=None,
        starter_shown=None,
        todos=None,
        kv_updates=None,
    ):
        """Targeted hot-path commit for show(): touches only delivered cards and receipt."""
        conn = self._connect(create=True)
        try:
            conn.execute('BEGIN IMMEDIATE')
            try:
                for card in cards:
                    cid = str(card['id'])
                    row = conn.execute('SELECT seq FROM cards WHERE id=?', (cid,)).fetchone()
                    seq = row[0] if row is not None else (conn.execute('SELECT COALESCE(MAX(seq), -1) FROM cards').fetchone()[0] + 1)
                    conn.execute(
                        'INSERT OR REPLACE INTO cards(id, seq, delivered_at, web_shown_at, valid_until, '
                        'created_at, feedback, cache_scope, kind, data) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                        _card_row(seq, card),
                    )
                if delivery_key and delivery_record is not None:
                    rec = dict(delivery_record)
                    res = rec.get('result')
                    if isinstance(res, dict):
                        res = dict(res)
                        for key in ('refill', 'todoRefresh'):
                            if isinstance(res.get(key), dict):
                                res[key] = {k: v for k, v in res[key].items() if k not in _BULKY_JOB_FIELDS}
                        rec['result'] = res
                    conn.execute(
                        'INSERT OR REPLACE INTO deliveries(request_id, delivered_at, data) VALUES (?, ?, ?)',
                        (delivery_key, _num(rec.get('deliveredAt')), _dump(rec)),
                    )
                    count = conn.execute('SELECT COUNT(*) FROM deliveries').fetchone()[0]
                    if count > _DELIVERY_LIMIT:
                        conn.execute(
                            'DELETE FROM deliveries WHERE request_id NOT IN '
                            '(SELECT request_id FROM deliveries ORDER BY delivered_at DESC LIMIT ?)',
                            (_DELIVERY_LIMIT,),
                        )
                if exposures is not None:
                    conn.execute("INSERT OR REPLACE INTO kv(key, data) VALUES ('exposures', ?)", (_dump(exposures),))
                if starter_shown is not None:
                    conn.execute("INSERT OR REPLACE INTO kv(key, data) VALUES ('starterShown', ?)", (_dump(starter_shown),))
                for todo in (todos or ()):
                    conn.execute(
                        'INSERT OR REPLACE INTO todos(id, status, checked_at, data) VALUES (?, ?, ?, ?)',
                        (todo['id'], str(todo.get('status') or 'open'), _num(todo.get('checkedAt')), _dump(todo)),
                    )
                for key, value in (kv_updates or {}).items():
                    conn.execute('INSERT OR REPLACE INTO kv(key, data) VALUES (?, ?)', (key, _dump(value)))
                rev = self._bump_revision(conn)
                conn.execute('COMMIT')
                return rev
            except Exception:
                if conn.in_transaction:
                    conn.execute('ROLLBACK')
                raise
        except sqlite3.Error as error:
            raise _db_error(error) from None

    def touch_heartbeat(self, kind, job_id, *, heartbeat_at=None, heartbeat_mono=None,
                        model_requests=None, model_request_limit=None):
        """Lock-free single-row worker heartbeat update directly in SQLite WAL."""
        if not job_id or not self.path.exists():
            return
        norm_kind = 'todo' if kind in ('todo', 'todos', 'todoJobs') else 'refill'
        now = time.time() if heartbeat_at is None else float(heartbeat_at)
        mono = time.monotonic() if heartbeat_mono is None else float(heartbeat_mono)
        try:
            conn = self._connect(create=False)
            if conn is None:
                return
            conn.execute(
                'UPDATE jobs SET heartbeat_at=?, heartbeat_mono=?, '
                'model_requests=COALESCE(?, model_requests), '
                'model_request_limit=COALESCE(?, model_request_limit) '
                'WHERE kind=? AND id=?',
                (now, mono, model_requests, model_request_limit, norm_kind, job_id),
            )
        except (sqlite3.Error, LockBusyError, ValueError, OSError):
            return

    def clear_fields(self, fields, *, clear_web_keys=(), keep_web_keys=None):
        """Clear selected ledger sections inside one WAL transaction without unlinking tide.db."""
        if not self.path.exists():
            return
        conn = self._connect(create=True)
        try:
            conn.execute('BEGIN IMMEDIATE')
            try:
                for field in fields:
                    if field == 'cards':
                        conn.execute('DELETE FROM cards')
                    elif field == 'todos':
                        conn.execute('DELETE FROM todos')
                    elif field == 'deliveries':
                        conn.execute('DELETE FROM deliveries')
                    elif field == 'jobs':
                        conn.execute("DELETE FROM jobs WHERE kind='refill'")
                    elif field == 'todoJobs':
                        conn.execute("DELETE FROM jobs WHERE kind='todo'")
                    elif field == 'jobHistory':
                        conn.execute('DELETE FROM job_history')
                    else:
                        conn.execute('DELETE FROM kv WHERE key=?', (field,))
                if clear_web_keys or keep_web_keys is not None:
                    row = conn.execute("SELECT data FROM kv WHERE key='web'").fetchone()
                    web = json.loads(row[0]) if row else {}
                    if isinstance(web, dict):
                        for k in clear_web_keys:
                            web.pop(k, None)
                        if keep_web_keys is not None:
                            web = {k: v for k, v in web.items() if k in keep_web_keys}
                        if web:
                            conn.execute("INSERT OR REPLACE INTO kv(key, data) VALUES ('web', ?)", (_dump(web),))
                        else:
                            conn.execute("DELETE FROM kv WHERE key='web'")
                self._bump_revision(conn)
                conn.execute('COMMIT')
            except Exception:
                if conn.in_transaction:
                    conn.execute('ROLLBACK')
                raise
            try:
                conn.execute('PRAGMA wal_checkpoint(TRUNCATE)')
            except sqlite3.Error:
                pass
        except sqlite3.Error as error:
            raise _db_error(error) from None

    def inspect_section(self, field):
        """Read a single logical ledger section for PipelineInspector."""
        if not self.path.exists():
            return None
        if field == 'cards':
            conn = self._connect(create=False)
            return [json.loads(r[0]) for r in conn.execute('SELECT data FROM cards ORDER BY seq ASC')] if conn else []
        if field == 'todos':
            return self.get_todos()
        if field == 'deliveries':
            conn = self._connect(create=False)
            return {rid: json.loads(raw) for rid, raw in conn.execute('SELECT request_id, data FROM deliveries')} if conn else {}
        if field == 'jobs':
            return self.get_jobs('refill')
        if field == 'todoJobs':
            return self.get_jobs('todo')
        if field == 'jobHistory':
            conn = self._connect(create=False)
            return [json.loads(r[0]) for r in conn.execute('SELECT data FROM job_history ORDER BY created_at ASC')] if conn else []
        return self.get_kv(field)

    @contextmanager
    def transaction(self):
        """Read and commit under one writer lock; exceptions leave persisted state intact."""
        with state_lock(self.directory):
            state = self.state()
            yield state
            self.save(state)
