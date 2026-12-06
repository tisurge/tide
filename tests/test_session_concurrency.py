"""First-run recommendation and todo workers share a real SQLite cache."""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import contextmanager
from pathlib import Path

from tide.core.settings import DEFAULTS
from tide.sessions.session_context import SessionContext, digest, ANALYSIS_VERSION, LEGACY_PLAN_PROMPT, LEGACY_PLAN_SCHEMA


class SessionConcurrencyTests(unittest.TestCase):
    def test_migration_waits_for_existing_writer_without_read_to_write_deadlock(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = SessionContext(directory)
            reached_read = threading.Event()
            db_factory = cache.db
            @contextmanager
            def traced():
                with db_factory() as db:
                    db.set_trace_callback(lambda sql: reached_read.set()
                                         if 'SELECT key,data FROM understood_work' in sql else None)
                    yield db
            cache.db = traced
            holder = sqlite3.connect(cache.path)
            holder.execute('BEGIN IMMEDIATE')
            holder.execute('INSERT INTO analyses VALUES (?,?)', ('other-worker', '[]'))
            errors = []
            def migrate():
                try: cache.reuse_legacy_analysis(DEFAULTS)
                except Exception as error: errors.append(error)
            worker = threading.Thread(target=migrate)
            worker.start()
            try:
                # Before the fix, the read succeeds while the other writer is
                # reserved, then migration fails immediately upgrading its lock.
                # A correct migration waits before reading and proceeds on commit.
                reached_read.wait(.2)
                time.sleep(.05)
                holder.commit()
            finally:
                holder.close()
            worker.join(5)
            self.assertFalse(worker.is_alive())
            self.assertEqual(errors, [])
            with cache.db() as db:
                self.assertGreater(db.execute('SELECT count(*) FROM analysis_migrations').fetchone()[0], 0)
                self.assertEqual(db.execute('SELECT data FROM analyses WHERE key=?', ('other-worker',)).fetchone(), ('[]',))

    def test_independent_workers_migrate_and_write_without_losing_either_result(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = SessionContext(directory)
            old = digest([ANALYSIS_VERSION, LEGACY_PLAN_PROMPT, LEGACY_PLAN_SCHEMA,
                          {'recommendationPreferences': DEFAULTS['recommendationPreferences']}])
            with cache.db() as db:
                db.execute('INSERT INTO analyses VALUES (?,?)', (old+'legacy-chunk', '[]'))
            code = '''
import sys,time
from pathlib import Path
from tide.sessions.session_context import SessionContext
from tide.core.settings import DEFAULTS
root=Path(sys.argv[1]); name=sys.argv[2]
cache=SessionContext(root)
(root/(name+'.ready')).touch()
while not (root/'start').exists():time.sleep(.005)
for i in range(20):
    cache.reuse_legacy_analysis(DEFAULTS)
    with cache.db() as db:
        db.execute('INSERT OR REPLACE INTO analyses VALUES (?,?)',(name+str(i),'[]'))
print('ok')
'''
            workers = [subprocess.Popen([sys.executable, '-c', code, directory, str(i)],
                                        env=os.environ.copy(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                       for i in range(4)]
            try:
                deadline = time.monotonic()+10
                while len(list(Path(directory).glob('*.ready'))) < 4 and time.monotonic() < deadline:
                    time.sleep(.01)
                self.assertEqual(len(list(Path(directory).glob('*.ready'))), 4)
                (Path(directory)/'start').touch()
                for worker in workers:
                    stdout, stderr = worker.communicate(timeout=15)
                    self.assertEqual(worker.returncode, 0, stderr)
                    self.assertEqual(stdout.strip(), 'ok')
            finally:
                for worker in workers:
                    if worker.poll() is None: worker.kill(); worker.wait()
            with cache.db() as db:
                self.assertEqual(db.execute('SELECT count(*) FROM analyses').fetchone()[0], 82)
                self.assertEqual(db.execute('SELECT data FROM analyses WHERE key=?',
                                            (cache.namespace(DEFAULTS)+'legacy-chunk',)).fetchone(), ('[]',))

    def test_cache_busy_diagnostic_is_specific_without_sql_or_paths(self):
        from tide.core.job_state import failure_details
        result = failure_details(sqlite3.OperationalError('database is locked'), 'refill')
        self.assertEqual(result['failure']['reason'], 'cache_busy')
        self.assertIn('local cache is busy', result['error'])
        other = failure_details(sqlite3.OperationalError('bad SQL /private/path'), 'refill')
        self.assertNotIn('/private/path', json.dumps(other))

    def test_concurrent_session_append_invalidates_stale_cache_and_populates_files(self):
        from unittest.mock import patch
        from tide.sessions.session_context import ConcurrentSessionChange, SessionContext
        from tide.sessions.session_store import SessionStore
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            codex_dir = root / 'codex' / '2026' / '11' / '26'
            codex_dir.mkdir(parents=True)
            session_file = codex_dir / 'rollout-1.jsonl'
            lines = [
                json.dumps({'type': 'session_meta', 'payload': {'id': 's-1', 'cwd': str(root), 'timestamp': '2026-11-26T10:00:00Z'}}),
                json.dumps({'type': 'response_item', 'payload': {'type': 'message', 'role': 'user', 'content': [{'type': 'input_text', 'text': 'First turn question about compilers'}]}}),
                json.dumps({'type': 'response_item', 'payload': {'type': 'message', 'role': 'assistant', 'content': [{'type': 'output_text', 'text': 'Initial compiler overview.'}]}}),
            ]
            session_file.write_text('\n'.join(lines) + '\n', encoding='utf-8')
            store = SessionStore(roots={'Codex': root / 'codex'}, directory=root / 'ctx')
            store.scan(50)
            self.assertEqual(len(store.cache), 1)
            # Append a new turn and simulate file changing mid-parse on the next scan.
            lines.append(json.dumps({'type': 'response_item', 'payload': {'type': 'message', 'role': 'user', 'content': [{'type': 'input_text', 'text': 'Second turn follow-up on SSA'}]}}))
            session_file.write_text('\n'.join(lines) + '\n', encoding='utf-8')
            real_read = SessionContext.read
            calls = {'n': 0}
            def flaky_read(ctx_self, path, signature, parse, accept):
                calls['n'] += 1
                if calls['n'] == 1:
                    raise ConcurrentSessionChange('changing')
                return real_read(ctx_self, path, signature, parse, accept)
            with patch.object(SessionContext, 'read', flaky_read):
                store.scan(50)
            self.assertEqual(store.cache, {})
            self.assertEqual(len(store.changing_ids), 1)
            live_id = next(iter(store.changing_ids))
            self.assertIn(live_id, store.files)
            # Subsequent calm scan must parse the appended 2nd user turn cleanly instead of hitting a stale cache.
            store.scan(50)
            self.assertEqual(len(store.cache), 1)
            detail = store.details[live_id]
            self.assertEqual(sum(1 for m in detail['messages'] if m['role'] == 'user'), 2)


if __name__ == '__main__': unittest.main()
