"""Regression tests for the d22f0c7 review fixes, follow-up hardening, and related entrypoints."""
from contextlib import ExitStack
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit
import urllib.request

from tide.app.application import Application
from tide.app import skill_cli
from tide.core import job_registry
from tide.core.settings import SettingsStore, write_json
from tide.core import feed_policy
from tide.feed.feed_inventory import ExposureIndex, inventory
from tide.core.feed_request import normalize_request
from tide.feed.skill_cache import FeedStore
from tide.app.web_feed import WebFeedService as SharedRecommendationStore
from tide.recommendation.quality import preference_policy
from tide.sessions.remote_sessions import reader_program
from tide.sessions.session_context import SessionContext
from tide.sessions.session_store import SessionStore
from tide.sessions.trae_sessions import collect_desktop
from tide.sources import article_text, feed_parser, provenance, site_mining, source_identity
from tide.todos import todo_projection
from tide.web import server as web_server


def _make_card(card_id, scope, base_scope, *, now, valid_until=None, language='zh-CN',
               url='https://example.org/article', title='Concrete engineering finding'):
    return {
        'id': card_id,
        'title': title,
        'hook': 'Measured latency drop after tuning lock contention.',
        'presentation': f'**{title}**\n\nMeasured latency drop after tuning lock contention.',
        'createdAt': '2026-11-30T00:00:00Z',
        'cacheScope': scope,
        'baseScope': base_scope,
        'language': language,
        'validUntil': valid_until if valid_until is not None else now + 3600,
        'category': '系统',
        'direction': '自由探索',
        'acquisition': ['search'],
        'sourcePolicyVersion': 2,
        'externalReferences': [{'web_id': 'w-1', 'url': url, 'title': 'Source'}],
        'references': [],
    }


def _make_todo(todo_id, scope, project, *, now, language='zh-CN', title='完成压测脚本',
               summary='补齐本地压测脚本。', next_step='运行压测脚本并记录结果。',
               version=1, user_override_at=None, pref_key=None, views=None, request=None):
    item = {
        'id': todo_id,
        'scope': scope,
        'project': str(project),
        'subject': title,
        'title': title,
        'summary': summary,
        'nextStep': next_step,
        'presentation': f'**{title}**\n\n{summary}\n\n下一步：{next_step}',
        'status': 'open',
        'certainty': 'confirmed',
        'userIntent': True,
        'language': language,
        'version': version,
        'checkedAt': now,
        'eventAt': now - 60,
        'updatedAt': now - 60,
        'createdAt': '2026-11-30T00:00:00Z',
        'preferenceConfigKey': pref_key if pref_key is not None else preference_policy.digest({'prefer': [], 'less': [], 'exclude': []}),
        'sources': [],
        'views': views if views is not None else {},
    }
    if request is not None:
        item['request'] = dict(request)
    if user_override_at is not None:
        item['userOverrideAt'] = user_override_at
    return item


class DelegatedWorkerEnvTests(unittest.TestCase):
    """Simplified loopback daemon delegation and allowlisted env forwarding."""

    def test_allowlisted_env_accepts_os_environ_and_configured_key_env(self):
        fake_cli = '/tmp/fake-client-codex-cli'
        with patch.dict(os.environ, {
            'CODEX_APP_RUNTIME_CLI_PATH': fake_cli,
            'TIDE_API_KEY': 'fake-default-api-key',
            'TIDE_TEST_FAKE_API_KEY': 'fake-custom-api-key',
            'UNRELATED_SECRET': 'never-forward-me',
            'PYTHONPATH': '/tmp/untrusted-pythonpath',
            'LD_PRELOAD': '/tmp/untrusted.so',
            'TIDE_JOB_FAKE': '1',
        }, clear=False):
            self.assertNotIsInstance(os.environ, dict)
            allowed = job_registry._allowlisted_env(os.environ, extra_keys=('TIDE_TEST_FAKE_API_KEY', 'PYTHONPATH'))
        self.assertEqual(allowed.get('CODEX_APP_RUNTIME_CLI_PATH'), fake_cli)
        self.assertEqual(allowed.get('TIDE_API_KEY'), 'fake-default-api-key')
        self.assertEqual(allowed.get('TIDE_TEST_FAKE_API_KEY'), 'fake-custom-api-key')
        self.assertNotIn('UNRELATED_SECRET', allowed)
        self.assertNotIn('PYTHONPATH', allowed)
        self.assertNotIn('LD_PRELOAD', allowed)
        self.assertNotIn('TIDE_JOB_FAKE', allowed)

    def test_valid_api_key_env_rejects_loader_prefixes(self):
        self.assertEqual(job_registry._valid_api_key_env({'provider': 'api', 'keyEnv': 'TIDE_FAKE_KEY'}), 'TIDE_FAKE_KEY')
        for dangerous in ('PYTHONHOME', 'LD_PRELOAD', 'DYLD_INSERT_LIBRARIES', 'TIDE_JOB_INJECT', 'BAD-NAME'):
            self.assertEqual(job_registry._valid_api_key_env({'provider': 'api', 'keyEnv': dangerous}), '')

    def _start_server(self, app, resources):
        resources.enter_context(patch.object(web_server, 'APPLICATION', app))
        resources.enter_context(patch.object(web_server, 'RECOMMENDATIONS', SimpleNamespace(directory=app.directory)))
        resources.enter_context(patch.object(web_server, 'sync_cache_epoch', lambda: None))
        httpd, port = web_server.bind_server(0, auto_port=True)
        httpd.daemon_threads = False
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        resources.callback(lambda: (httpd.shutdown(), httpd.server_close(), thread.join(timeout=5)))
        return httpd, port

    def test_daemon_available_is_local_only_and_delegates_cli_and_api_env(self):
        with tempfile.TemporaryDirectory() as td, ExitStack() as resources:
            root = Path(td).resolve()
            app = Application(root)
            app.settings.update({
                'sources': [], 'external': False, 'autoGenerate': False,
                'provider': 'api', 'model': 'fake-model', 'keyEnv': 'TIDE_FAKE_API_KEY',
            })
            now = time.time()
            app.feed.save({
                'cards': [],
                'jobs': {'scope-refill': {'id': 'job-deleg-1', 'status': 'queued', 'createdAt': now, 'request': {}}},
                'todoJobs': {'scope-todo': {'id': 'todo-deleg-1', 'status': 'queued', 'createdAt': now, 'request': {}}},
            })

            client_cli = root / 'client-codex'
            client_cli.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8')
            client_cli.chmod(0o755)

            _httpd, port = self._start_server(app, resources)
            write_json(app.directory / '.web-server.json', {'pid': os.getppid(), 'port': port})

            # daemon_available() must never perform blocking HTTP probes.
            with patch.object(urllib.request, 'build_opener', side_effect=AssertionError('daemon_available must not make HTTP calls')):
                self.assertTrue(job_registry.daemon_available(app.directory))

            captured_spawns = []
            orig_launch = job_registry.launch_worker

            def fake_daemon_launch(store, command, job_id, *args, **kwargs):
                if not kwargs.get('allow_delegate', True):
                    def fake_popen(cmd, **kw):
                        captured_spawns.append((command, job_id, dict(kw.get('env') or {})))
                        return SimpleNamespace(pid=424242, wait=lambda: 0)
                    daemon_env = {
                        k: v for k, v in os.environ.items()
                        if k not in ('CODEX_APP_RUNTIME_CLI_PATH', 'TIDE_FAKE_API_KEY', 'PYTHONPATH')
                    }
                    with patch.dict(os.environ, daemon_env, clear=True), \
                         patch.object(job_registry.subprocess, 'Popen', side_effect=fake_popen):
                        return orig_launch(store, command, job_id, *args, **kwargs)
                return orig_launch(store, command, job_id, *args, **kwargs)

            with patch.dict(os.environ, {
                'CODEX_APP_RUNTIME_CLI_PATH': str(client_cli),
                'TIDE_FAKE_API_KEY': 'fake-api-key-value',
                'PYTHONPATH': '/tmp/should-not-forward',
            }, clear=False), patch.object(job_registry, 'launch_worker', side_effect=fake_daemon_launch):
                p_refill = orig_launch(app.feed, '_worker', 'job-deleg-1', allow_delegate=True)
                p_todo = orig_launch(app.todos, '_todo-worker', 'todo-deleg-1', allow_delegate=True)

            self.assertTrue(getattr(p_refill, 'delegated', False))
            self.assertTrue(getattr(p_todo, 'delegated', False))
            self.assertEqual(len(captured_spawns), 2)
            for _cmd, _jid, worker_env in captured_spawns:
                self.assertEqual(worker_env.get('CODEX_APP_RUNTIME_CLI_PATH'), str(client_cli))
                self.assertEqual(worker_env.get('TIDE_FAKE_API_KEY'), 'fake-api-key-value')
                self.assertNotEqual(worker_env.get('PYTHONPATH'), '/tmp/should-not-forward')


class TraeDesktopWalCacheTests(unittest.TestCase):
    """Issue 2: Trae desktop hot scans refresh WAL appends/updates and workspace ownership changes."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.desktop = self.root / 'Trae CN'
        self.ws_dir = self.desktop / 'User' / 'workspaceStorage' / 'ws-wal'
        self.ws_dir.mkdir(parents=True)
        self.db_path = self.ws_dir / 'state.vscdb'
        self.proj_a = self.root / 'proj-alpha'
        self.proj_b = self.root / 'proj-bravo'
        self.proj_c = self.root / 'proj-charl'
        for p in (self.proj_a, self.proj_b, self.proj_c):
            p.mkdir()
        (self.ws_dir / 'workspace.json').write_text(json.dumps({'folder': self.proj_a.as_uri()}), encoding='utf-8')

    def _session(self, sid, title, text, updated_ms=1794000000000):
        return {
            'sessionId': sid,
            'title': title,
            'updatedAt': updated_ms,
            'messages': [
                {'role': 'user', 'content': text, 'timestamp': updated_ms - 1000},
                {'role': 'assistant', 'content': 'Acknowledged.', 'timestamp': updated_ms},
            ],
        }

    def test_wal_append_update_and_workspace_ownership_refresh_in_hot_scans(self):
        s1 = self._session('wal-1', 'Initial WAL session', 'Investigate WAL cache invalidation.', 1794000000000)
        writer = sqlite3.connect(self.db_path)
        self.addCleanup(writer.close)
        writer.execute('PRAGMA journal_mode=WAL')
        writer.execute('PRAGMA wal_autocheckpoint=0')
        writer.execute('CREATE TABLE IF NOT EXISTS ItemTable (key TEXT PRIMARY KEY, value TEXT)')
        writer.execute(
            'INSERT OR REPLACE INTO ItemTable VALUES (?, ?)',
            ('memento/icube-ai-agent-storage', json.dumps({'list': [s1]})),
        )
        writer.commit()
        writer.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchall()

        cfg = SettingsStore(self.root / 'data')
        cfg.update({'sources': ['Trae']})
        store = SessionStore(roots={'Trae': self.desktop}, settings=cfg, directory=self.root / 'context')
        ctx = SessionContext(self.root / 'context')

        # 1. Baseline hot scan sees only s1.
        items1, _ = collect_desktop(24, [self.desktop])
        self.assertEqual([i['sessionId'] for i in items1], ['wal-1'])
        self.assertEqual(items1[0]['cwd'], str(self.proj_a))
        scan1 = store.scan(24)
        self.assertEqual(len(scan1['sessions']), 1)

        # Unchanged scan must hit the in-process cache without opening SQLite again.
        with patch('tide.sessions.trae_sessions.sqlite3.connect', side_effect=AssertionError('expected cache hit')):
            cached_items, _ = collect_desktop(24, [self.desktop])
        self.assertEqual([i['sessionId'] for i in cached_items], ['wal-1'])

        # 2. Committed append on the SAME open WAL writer WITHOUT checkpointing.
        s2 = self._session('wal-2', 'Appended WAL session', 'Added second session in WAL only.', 1794000060000)
        writer.execute(
            'INSERT OR REPLACE INTO ItemTable VALUES (?, ?)',
            ('memento/icube-ai-agent-storage', json.dumps({'list': [s1, s2]})),
        )
        writer.commit()

        items2, _ = collect_desktop(24, [self.desktop])
        self.assertEqual({i['sessionId'] for i in items2}, {'wal-1', 'wal-2'})
        scan2 = store.scan(24)
        self.assertEqual(len(scan2['sessions']), 2)

        # Remote reader subprocess also sees both sessions from the live WAL.
        remote_env = {**os.environ, 'TRAE_USER_DATA_DIR': str(self.desktop)}
        remote_res = subprocess.run(
            [sys.executable, '-c', reader_program()],
            input=json.dumps({'source': 'Trae', 'limit': 24, 'known': {}}),
            text=True, capture_output=True, env=remote_env, timeout=15,
        )
        self.assertEqual(remote_res.returncode, 0, remote_res.stderr)
        remote_payload = json.loads(remote_res.stdout.split('TIDE_REMOTE_V1 ')[-1])
        self.assertEqual({row['item']['sessionId'] for row in remote_payload['changed']}, {'wal-1', 'wal-2'})

        # 3. Committed in-place update of equal length & same timestamp (no checkpoint).
        s2_updated = self._session('wal-2', 'Updated WAL session!', 'Fixed second session in WAL only.', 1794000060000)
        writer.execute(
            'INSERT OR REPLACE INTO ItemTable VALUES (?, ?)',
            ('memento/icube-ai-agent-storage', json.dumps({'list': [s1, s2_updated]})),
        )
        writer.commit()

        items3, _ = collect_desktop(24, [self.desktop])
        by_sid = {i['sessionId']: i for i in items3}
        self.assertEqual(by_sid['wal-2']['title'], 'Updated WAL session!')
        self.assertIn('Fixed second session in WAL only.', by_sid['wal-2']['messages'][0]['text'])
        scan3 = store.scan(24)
        wal2_row = next(r for r in scan3['sessions'] if r['title'] == 'Updated WAL session!')
        self.assertIn('Fixed second session in WAL only.', ctx.source(wal2_row['id'])['messages'][0]['text'])

        # 4. Workspace ownership change in workspace.json (preserving mtime_ns and equal file size!).
        ws_json = self.ws_dir / 'workspace.json'
        old_stat = ws_json.stat()
        ws_json.write_text(json.dumps({'folder': self.proj_b.as_uri()}), encoding='utf-8')
        os.utime(ws_json, ns=(old_stat.st_atime_ns, old_stat.st_mtime_ns))

        items4, _ = collect_desktop(24, [self.desktop])
        self.assertTrue(all(i['cwd'] == str(self.proj_b) for i in items4))
        scan4 = store.scan(24)
        self.assertTrue(all(r['cwd'] == str(self.proj_b) for r in scan4['sessions']))
        self.assertEqual(ctx.source(wal2_row['id'])['cwd'], str(self.proj_b))

        # 5. Workspace ownership change via a referenced .code-workspace file (without touching workspace.json).
        code_ws = self.root / 'multi.code-workspace'
        code_ws.write_text(json.dumps({'folders': [{'path': str(self.proj_b)}]}), encoding='utf-8')
        ws_json.write_text(json.dumps({'workspace': code_ws.as_uri()}), encoding='utf-8')
        items5, _ = collect_desktop(24, [self.desktop])
        self.assertTrue(all(i['cwd'] == str(self.proj_b) for i in items5))

        code_ws.write_text(json.dumps({'folders': [{'path': str(self.proj_c)}]}), encoding='utf-8')
        items6, _ = collect_desktop(24, [self.desktop])
        self.assertTrue(all(i['cwd'] == str(self.proj_c) for i in items6))
        scan6 = store.scan(24)
        self.assertTrue(all(r['cwd'] == str(self.proj_c) for r in scan6['sessions']))
        self.assertEqual(ctx.source(wal2_row['id'])['cwd'], str(self.proj_c))


class StreamTimeDrivenRefreshTests(unittest.TestCase):
    """Issue 3 & Follow-up 3: time-driven refreshes and race-free stream caching."""

    def test_card_expiration_refreshes_immediately_and_reuses_cache_before_expiry(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            settings = SettingsStore(root)
            settings.update({'sources': [], 'external': False, 'autoGenerate': False})
            store = SharedRecommendationStore(root, settings=settings)
            feed = FeedStore(store.state_directory, store.directory)
            req = {'locale': 'zh-CN'}
            scope_req = normalize_request({**req, 'language': 'zh-CN'}, settings.get())
            scope = feed.scope(scope_req)
            base_scope = feed.base_scope(scope_req)

            wall = [1_800_000_000.0]
            mono = [1000.0]
            card = _make_card('idea-' + 'a' * 24, scope, base_scope, now=wall[0], valid_until=wall[0] + 10.0)
            store.save({'cards': [card]})

            with patch('time.time', side_effect=lambda: wall[0]), \
                 patch('time.monotonic', side_effect=lambda: mono[0]):
                rev1, state1 = store.wait_for_change(-1, timeout=0.01, request=req)
                self.assertEqual(state1['available'], 1)

                orig_public = store.public
                calls = []
                def counted_public(r=None):
                    calls.append(wall[0])
                    return orig_public(r)

                with patch.object(store, 'public', side_effect=counted_public):
                    # Before STREAM_CACHE_TTL and before validUntil: bounded cache hit (0 public() calls).
                    wall[0] += 1.0
                    mono[0] += 1.0
                    rev_hit, state_hit = store.wait_for_change(rev1, timeout=0.01, request=req)
                    self.assertEqual(rev_hit, rev1)
                    self.assertEqual(state_hit['available'], 1)
                    self.assertEqual(len(calls), 0)

                    # Past STREAM_CACHE_TTL (5s) but still before validUntil (10s): bounded refresh once.
                    wall[0] += 5.5
                    mono[0] += 5.5
                    rev_mid, state_mid = store.wait_for_change(rev1, timeout=0.01, request=req)
                    self.assertEqual(rev_mid, rev1)
                    self.assertEqual(state_mid['available'], 1)
                    self.assertEqual(len(calls), 1)

                    # Advance past validUntil (+4.0s -> t0+10.5s, STILL within STREAM_CACHE_TTL of last refresh!).
                    # File stats are completely untouched, yet wait_for_change MUST refresh immediately.
                    wall[0] += 4.0
                    mono[0] += 4.0
                    rev_exp, state_exp = store.wait_for_change(rev1, timeout=0.01, request=req)
                    self.assertNotEqual(rev_exp, rev1)
                    self.assertEqual(state_exp['available'], 0)
                    self.assertEqual(store.public(req)['available'], 0)

    def test_concurrent_ledger_write_after_public_not_cached_under_new_signature(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            settings = SettingsStore(root)
            settings.update({'sources': [], 'external': False, 'autoGenerate': False})
            store = SharedRecommendationStore(root, settings=settings)
            feed = FeedStore(store.state_directory, store.directory)
            req = {'locale': 'zh-CN'}
            scope_req = normalize_request({**req, 'language': 'zh-CN'}, settings.get())
            scope = feed.scope(scope_req)
            base_scope = feed.base_scope(scope_req)

            wall = [1_800_000_000.0]
            mono = [1500.0]
            c1 = _make_card('idea-' + 'c' * 24, scope, base_scope, now=wall[0], url='https://example.org/one', title='Card One')
            c2 = _make_card('idea-' + 'd' * 24, scope, base_scope, now=wall[0], url='https://example.org/two', title='Card Two')
            store.save({'cards': [c1]})

            orig_public = store.public
            calls = []
            injected = [False]

            def public_with_concurrent_ledger_write(r=None):
                calls.append(True)
                snap = orig_public(r)
                if not injected[0]:
                    injected[0] = True
                    # Simulate another process writing the ledger AFTER public() returned
                    # and BEFORE wait_for_change records post_stat_sig.
                    store.save({'cards': [c1, c2]})
                return snap

            with patch('time.time', side_effect=lambda: wall[0]), \
                 patch('time.monotonic', side_effect=lambda: mono[0]), \
                 patch.object(store, 'public', side_effect=public_with_concurrent_ledger_write):
                # Poll 1: returns snapshot 1 cleanly without busy-looping (only 1 public() call).
                rev1, state1 = store.wait_for_change(-1, timeout=0.01, request=req)
                self.assertEqual(state1['available'], 1)
                self.assertEqual(len(calls), 1)

                # Poll 2 (immediately after, within 5s TTL): MUST NOT reuse stale 1-card snapshot!
                wall[0] += 0.1
                mono[0] += 0.1
                rev2, state2 = store.wait_for_change(rev1, timeout=0.01, request=req)
                self.assertNotEqual(rev2, rev1)
                self.assertEqual(state2['available'], 2)
                self.assertEqual(len(calls), 2)

                # Poll 3 (disk now steady, within TTL): caches cleanly (0 additional public() calls).
                wall[0] += 0.1
                mono[0] += 0.1
                rev3, state3 = store.wait_for_change(rev2, timeout=0.01, request=req)
                self.assertEqual(rev3, rev2)
                self.assertEqual(state3['available'], 2)
                self.assertEqual(len(calls), 2)

    def test_active_job_death_and_heartbeat_expiry_refresh_without_file_changes(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            settings = SettingsStore(root)
            settings.update({'sources': [], 'external': False, 'autoGenerate': False})
            store = SharedRecommendationStore(root, settings=settings)
            feed = FeedStore(store.state_directory, store.directory)
            req = {'locale': 'zh-CN'}
            scope_req = normalize_request({**req, 'language': 'zh-CN'}, settings.get())
            scope = feed.scope(scope_req)
            job_key = feed.job_key(scope, scope_req)

            wall = [1_800_000_000.0]
            mono = [2000.0]
            alive_flag = [True]

            def seed_running_job():
                store.save({
                    'cards': [],
                    'jobs': {
                        job_key: {
                            'id': 'job-alive-check',
                            'scope': scope,
                            'status': 'running',
                            'pid': 999999,
                            'createdAt': wall[0] - 5,
                            'startedAt': wall[0] - 4,
                            'updatedAt': wall[0] - 1,
                            'heartbeatAt': wall[0] - 1,
                            'heartbeatMonotonic': mono[0] - 1,
                            'request': scope_req,
                        }
                    },
                })

            seed_running_job()
            with patch('time.time', side_effect=lambda: wall[0]), \
                 patch('time.monotonic', side_effect=lambda: mono[0]), \
                 patch('tide.core.job_state.alive', side_effect=lambda _pid: alive_flag[0]):
                rev1, state1 = store.wait_for_change(-1, timeout=0.01, request=req)
                self.assertEqual(state1['job']['status'], 'running')

                # Worker exits with ZERO file changes and ZERO time advance.
                alive_flag[0] = False
                rev2, state2 = store.wait_for_change(rev1, timeout=0.01, request=req)
                self.assertNotEqual(rev2, rev1)
                self.assertEqual(state2['job']['status'], 'error')

                # Once terminal (no active job), idle polling reuses bounded cache.
                with patch.object(store, 'public', side_effect=AssertionError('should reuse terminal cache')):
                    rev_idle, state_idle = store.wait_for_change(rev2, timeout=0.01, request=req)
                    self.assertEqual(rev_idle, rev2)
                    self.assertEqual(state_idle['job']['status'], 'error')

                # Heartbeat expiry while PID is still alive also refreshes with zero file changes.
                alive_flag[0] = True
                seed_running_job()
                rev3, state3 = store.wait_for_change(rev2, timeout=0.01, request=req)
                self.assertEqual(state3['job']['status'], 'running')

                wall[0] += 180.0
                mono[0] += 180.0
                rev4, state4 = store.wait_for_change(rev3, timeout=0.01, request=req)
                self.assertNotEqual(rev4, rev3)
                self.assertEqual(state4['job']['status'], 'error')

    def test_http_inspirations_stream_emits_expiry_update(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            app = Application(root)
            app.settings.update({'sources': [], 'external': False, 'autoGenerate': False})
            recs = SharedRecommendationStore(root, settings=app.settings)
            feed = FeedStore(recs.state_directory, recs.directory)
            scope_req = normalize_request({'locale': 'zh-CN', 'language': 'zh-CN'}, app.settings.get())
            scope = feed.scope(scope_req)
            base_scope = feed.base_scope(scope_req)
            now = time.time()
            card = _make_card('idea-' + 'b' * 24, scope, base_scope, now=now, valid_until=now + 1.2)
            recs.save({'cards': [card]})

            with patch.object(web_server, 'APPLICATION', app), \
                 patch.object(web_server, 'RECOMMENDATIONS', recs), \
                 patch.object(web_server, 'sync_cache_epoch', lambda: None):
                httpd, port = web_server.bind_server(0, auto_port=True)
                thread = threading.Thread(target=httpd.serve_forever, daemon=True)
                thread.start()
                self.addCleanup(lambda: (httpd.shutdown(), httpd.server_close(), thread.join(timeout=5)))

                conn = HTTPConnection('127.0.0.1', port, timeout=10)
                conn.request('GET', '/api/inspirations/stream', headers={'X-Tide-Locale': 'zh-CN', 'X-Tide-Local': '1'})
                resp = conn.getresponse()
                self.assertEqual(resp.status, 200)
                snapshots = []
                deadline = time.monotonic() + 6.0
                try:
                    while len(snapshots) < 2 and time.monotonic() < deadline:
                        raw = resp.readline()
                        if not raw:
                            break
                        line = raw.decode('utf-8').strip()
                        if line:
                            snapshots.append(json.loads(line))
                finally:
                    conn.close()

            self.assertEqual(len(snapshots), 2, snapshots)
            self.assertEqual(snapshots[0]['available'], 1)
            self.assertEqual(snapshots[1]['available'], 0)
            self.assertEqual(recs.public({'locale': 'zh-CN'})['available'], 0)


class TodoPreferenceOverrideConsistencyTests(unittest.TestCase):
    """Issue 4: prefer/exclude/userOverrideAt behave identically across show, replay, status, and Web public."""

    def test_user_override_todo_consistent_across_show_replay_and_web_public(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            app = Application(root)
            app.settings.update({'sources': [], 'external': False, 'autoGenerate': False})
            recs = SharedRecommendationStore(root, settings=app.settings)

            req = {
                'project': str(root),
                'history': 'project',
                'external': 'off',
                'mode': 'auto',
                'language': 'zh-CN',
                'types': ['todo'],
                'count': 5,
            }
            todo_scope = app.todos.scope(req)
            now = time.time()
            old_pref_key = preference_policy.digest({'prefer': [], 'less': [], 'exclude': []})
            managed = _make_todo(
                'todo-managed-1', todo_scope, root, now=now,
                title='补齐压测脚本', summary='完成压测基线并核对延迟。',
                next_step='执行 bench.py 检查结果。',
                user_override_at=now - 30, pref_key=old_pref_key, request=req,
            )
            unmanaged = _make_todo(
                'todo-unmanaged-1', todo_scope, root, now=now,
                title='整理旧会议记录', summary='归档历史讨论。',
                next_step='整理笔记。',
                user_override_at=None, pref_key=old_pref_key, request=req,
            )
            app.feed.save({'cards': [], 'todos': {managed['id']: managed, unmanaged['id']: unmanaged}})

            # Change ONLY `prefer`: userOverrideAt todo stays eligible; unmanaged todo becomes stale.
            app.settings.preference('prefer', 'Rust')

            with patch.object(web_server, 'APPLICATION', app), \
                 patch.object(web_server, 'RECOMMENDATIONS', recs), \
                 patch.object(web_server, 'sync_cache_epoch', lambda: None):
                httpd, port = web_server.bind_server(0, auto_port=True)
                thread = threading.Thread(target=httpd.serve_forever, daemon=True)
                thread.start()
                self.addCleanup(lambda: (httpd.shutdown(), httpd.server_close(), thread.join(timeout=5)))

                def post_json(path, body):
                    c = HTTPConnection('127.0.0.1', port, timeout=5)
                    c.request('POST', path, json.dumps(body), {'Content-Type': 'application/json', 'X-Tide-Local': '1'})
                    r = c.getresponse(); data = json.loads(r.read()); c.close()
                    return r.status, data

                def get_json(path, locale='zh-CN'):
                    c = HTTPConnection('127.0.0.1', port, timeout=5)
                    c.request('GET', path, headers={'X-Tide-Local': '1', 'X-Tide-Locale': locale})
                    r = c.getresponse(); data = json.loads(r.read()); c.close()
                    return r.status, data

                # 0. Status before show reports 1 actionable todo (managed only, unmanaged stale).
                self.assertEqual(app.feed.status(req)['todos']['actionable'], 1)

                # 1. First show returns 1 card (managed only).
                st1, first = post_json('/api/feed/recommend', {'request': req, 'requestId': 'same-req-id', 'refill': False})
                self.assertEqual(st1, 200)
                self.assertEqual([c['id'] for c in first['cards']], ['todo-managed-1'])

                # 2. Replay with the EXACT same request_id still returns 1 card!
                st2, replay = post_json('/api/feed/recommend', {'request': req, 'requestId': 'same-req-id', 'refill': False})
                self.assertEqual(st2, 200)
                self.assertTrue(replay['reused'])
                self.assertEqual([c['id'] for c in replay['cards']], ['todo-managed-1'])

                # 3. Web public agrees (managed included, unmanaged excluded).
                st_web, web_pub = get_json('/api/inspirations', 'zh-CN')
                self.assertEqual(st_web, 200)
                web_ids = [t['id'] for t in web_pub['topics']]
                self.assertIn('todo-managed-1', web_ids)
                self.assertNotIn('todo-unmanaged-1', web_ids)

                # 4. Explicit exclude MUST override userOverrideAt across show, replay, status, and Web public.
                app.settings.preference('exclude', '压测')
                st3, replay_excl = post_json('/api/feed/recommend', {'request': req, 'requestId': 'same-req-id', 'refill': False})
                self.assertEqual(st3, 200)
                self.assertEqual(replay_excl['cards'], [])
                st4, fresh_excl = post_json('/api/feed/recommend', {'request': req, 'requestId': 'fresh-excl-id', 'refill': False})
                self.assertEqual(st4, 200)
                self.assertEqual(fresh_excl['cards'], [])
                self.assertEqual(app.feed.status(req)['todos']['actionable'], 0)
                self.assertNotIn('todo-managed-1', [t['id'] for t in recs.public({'locale': 'zh-CN'})['topics']])

                # 5. Removing the explicit exclude (keeping prefer='Rust') restores consistency everywhere.
                app.settings.preference('exclude', '压测', remove=True)
                st5, replay_restored = post_json('/api/feed/recommend', {'request': req, 'requestId': 'same-req-id', 'refill': False})
                self.assertEqual(st5, 200)
                self.assertEqual([c['id'] for c in replay_restored['cards']], ['todo-managed-1'])
                self.assertIn('todo-managed-1', [t['id'] for t in recs.public({'locale': 'zh-CN'})['topics']])

                # 6. Request-level excludeTopics also blocks replay and Web public consistently.
                req_excl = {**req, 'excludeTopics': ['压测']}
                self.assertEqual(app.feed.show(req_excl, request_id='req-excl-topic', refill=False)['cards'], [])
                self.assertNotIn('todo-managed-1', [t['id'] for t in recs.public({'language': 'zh-CN', 'excludeTopics': ['压测']})['topics']])


class WebDeliveredTodoSnapshotTests(unittest.TestCase):
    """Issue 5 & Follow-up 1: Web/CLI delivered snapshots with channel priority, fallback, and guards."""

    def test_web_topic_english_delivery_visible_in_generic_english_history_and_enforces_guards(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            app = Application(root)
            app.settings.update({'sources': [], 'external': False, 'autoGenerate': False})
            recs = SharedRecommendationStore(root, settings=app.settings)

            req_topic_en = {
                'project': str(root),
                'history': 'project',
                'external': 'off',
                'mode': 'auto',
                'language': 'en',
                'topics': ['experiments'],
                'types': ['todo'],
                'count': 5,
            }
            todo_scope = app.todos.scope(req_topic_en)
            now = time.time()
            topic_vkey = todo_projection.view_key(req_topic_en)
            todo = _make_todo(
                'todo-bilingual-1', todo_scope, root, now=now,
                language='zh-CN',
                title='完成实验报告',
                summary='把最新消融结果补进报告里。',
                next_step='在原项目里运行消融实验。',
                version=1,
                views={
                    topic_vkey: {
                        'version': 1,
                        'language': 'en',
                        'matches': True,
                        'title': 'Finish the experiment report',
                        'summary': 'Add the latest ablation numbers to the draft report.',
                        'nextStep': 'Run the ablation script in the original project.',
                        'presentation': '**Finish the experiment report**\n\nAdd the latest ablation numbers to the draft report.\n\nNext: Run the ablation script in the original project.',
                        'updatedAt': now,
                    }
                },
            )
            app.feed.save({'cards': [], 'todos': {todo['id']: todo}})

            # Web show on English topic succeeds and saves webDeliveredView / webDeliveredLanguage / webShownVersion.
            shown = app.feed.show(req_topic_en, request_id='web-en-topic', refill=False, channel='web')
            self.assertEqual(len(shown['cards']), 1)
            self.assertEqual(shown['cards'][0]['title'], 'Finish the experiment report')
            persisted = app.feed.state()['todos'][todo['id']]
            self.assertEqual(persisted.get('webShownVersion'), 1)
            self.assertEqual(persisted.get('webDeliveredLanguage'), 'en')
            self.assertIsNone(persisted.get('deliveredView'))

            # 1. Generic English Web history (no topics!) MUST keep the actual Web-delivered English snapshot.
            generic_en = recs.public({'language': 'en'})
            en_match = [t for t in generic_en['topics'] if t['id'] == todo['id']]
            self.assertEqual(len(en_match), 1)
            self.assertEqual(en_match[0]['title'], 'Finish the experiment report')
            self.assertEqual(en_match[0]['language'], 'en')
            self.assertIn('ablation', en_match[0]['summary'])

            # Related entrypoints: Application.get, TodoStore.start, Application.handoff also read Web snapshot.
            got = app.get(todo['id'])
            self.assertEqual(got['title'], 'Finish the experiment report')
            self.assertEqual(got['language'], 'en')
            started = app.todos.start(todo['id'])
            self.assertEqual(started['item']['title'], 'Finish the experiment report')
            self.assertIn('Run the ablation script', started['nextStep'])
            self.assertIn('Check the latest progress', started['next'])
            handoff = app.handoff(todo['id'])
            self.assertIn('Finish the experiment report', handoff['prompt'])

            # 2. Language check: Chinese generic Web history does NOT leak the English Web snapshot.
            generic_zh = recs.public({'language': 'zh-CN'})
            zh_match = [t for t in generic_zh['topics'] if t['id'] == todo['id']]
            self.assertEqual(len(zh_match), 1)
            self.assertEqual(zh_match[0]['title'], '完成实验报告')

            # 3. Current exclusion rules: matching either Web snapshot (English) or canonical todo (Chinese) hides it.
            app.settings.preference('exclude', 'ablation')
            self.assertEqual([t for t in recs.public({'language': 'en'})['topics'] if t['id'] == todo['id']], [])
            app.settings.preference('exclude', 'ablation', remove=True)

            # With userOverrideAt set, canonical Chinese exclusion still hides the English Web snapshot.
            with app.feed.transaction() as state:
                state['todos'][todo['id']]['userOverrideAt'] = now
            app.settings.preference('exclude', '实验报告')
            self.assertEqual([t for t in recs.public({'language': 'en'})['topics'] if t['id'] == todo['id']], [])
            app.settings.preference('exclude', '实验报告', remove=True)

            # Request-level excludeTopics matching the Web snapshot also hides it.
            self.assertEqual(
                [t for t in recs.public({'language': 'en', 'excludeTopics': ['experiment']})['topics'] if t['id'] == todo['id']],
                [],
            )

            # 4. Script/language integrity guard: CJK prose inside an 'en' webDeliveredView is rejected.
            with app.feed.transaction() as state:
                state['todos'][todo['id']]['webDeliveredView']['title'] = '错误的中文标题'
            self.assertEqual([t for t in recs.public({'language': 'en'})['topics'] if t['id'] == todo['id']], [])
            with app.feed.transaction() as state:
                state['todos'][todo['id']]['webDeliveredView']['title'] = 'Finish the experiment report'

            # 5. Version check: bumping canonical version invalidates stale webShownVersion=1 snapshot everywhere.
            with app.feed.transaction() as state:
                state['todos'][todo['id']]['version'] = 2
            self.assertEqual([t for t in recs.public({'language': 'en'})['topics'] if t['id'] == todo['id']], [])
            self.assertEqual(app.get(todo['id'])['title'], '完成实验报告')

    def test_dual_channel_delivery_prefers_own_channel_snapshot_in_both_orders_and_single_channel_fallback(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            app = Application(root)
            app.settings.update({'sources': [], 'external': False, 'autoGenerate': False})
            recs = SharedRecommendationStore(root, settings=app.settings)

            req_en = {
                'project': str(root), 'history': 'project', 'external': 'off',
                'mode': 'auto', 'language': 'en', 'topics': ['experiments'],
                'types': ['todo'], 'count': 5,
            }
            req_zh = {
                'project': str(root), 'history': 'project', 'external': 'off',
                'mode': 'auto', 'language': 'zh-CN',
                'types': ['todo'], 'count': 5,
            }
            todo_scope = app.todos.scope(req_zh)
            en_vkey = todo_projection.view_key(req_en)
            now = time.time()

            def build_todo(tid):
                return _make_todo(
                    tid, todo_scope, root, now=now,
                    language='zh-CN',
                    title='完成我的实验',
                    summary='把最新结果补进实验记录。',
                    next_step='回到原项目跑完剩余实验。',
                    version=1,
                    views={
                        en_vkey: {
                            'version': 1,
                            'language': 'en',
                            'matches': True,
                            'title': 'Finish my experiment',
                            'summary': 'Add the latest measurements to the experiment notes.',
                            'nextStep': 'Run the remaining experiment in the original project.',
                            'presentation': '**Finish my experiment**\n\nAdd the latest measurements to the experiment notes.\n\nNext: Run the remaining experiment in the original project.',
                            'updatedAt': now,
                        }
                    },
                )

            with patch.object(web_server, 'APPLICATION', app), \
                 patch.object(web_server, 'RECOMMENDATIONS', recs), \
                 patch.object(web_server, 'sync_cache_epoch', lambda: None), ExitStack() as resources:
                httpd, port = web_server.bind_server(0, auto_port=True)
                httpd.daemon_threads = False
                thread = threading.Thread(target=httpd.serve_forever, daemon=True)
                thread.start()
                resources.callback(lambda: (httpd.shutdown(), httpd.server_close(), thread.join(timeout=5)))

                def post_api(path, body):
                    conn = HTTPConnection('127.0.0.1', port, timeout=5)
                    conn.request('POST', path, json.dumps(body), {'Content-Type': 'application/json', 'X-Tide-Local': '1'})
                    resp = conn.getresponse(); data = json.loads(resp.read()); conn.close()
                    return resp.status, data

                def run_cli(cmd, tid):
                    out, err = io.StringIO(), io.StringIO()
                    with patch('sys.stdout', out), patch('sys.stderr', err):
                        rc = skill_cli.main([
                            '--data-dir', str(app.feed.directory),
                            '--settings-dir', str(app.directory),
                            cmd, tid,
                        ])
                    self.assertEqual(rc, 0, err.getvalue())
                    return json.loads(out.getvalue())

                # --- Order A: Web delivers English FIRST, then Skill delivers Chinese SECOND ---
                app.feed.save({'cards': [], 'todos': {'todo-order-a': build_todo('todo-order-a')}})
                w_res = app.feed.show(req_en, request_id='order-a-web', refill=False, channel='web')
                self.assertEqual(w_res['cards'][0]['title'], 'Finish my experiment')
                time.sleep(0.02)
                s_res = app.feed.show(req_zh, request_id='order-a-skill', refill=False, channel='skill')
                self.assertEqual(s_res['cards'][0]['title'], '完成我的实验')

                # Web HTTP entrypoints MUST return Web's English snapshot even though Skill delivered more recently!
                st_g, web_get = post_api('/api/feed/get', {'id': 'todo-order-a'})
                st_s, web_start = post_api('/api/feed/start', {'id': 'todo-order-a'})
                st_h, web_handoff = post_api('/api/feed/handoff', {'id': 'todo-order-a'})
                self.assertEqual((st_g, st_s, st_h), (200, 200, 200))
                self.assertEqual(web_get['title'], 'Finish my experiment')
                self.assertEqual(web_get['language'], 'en')
                self.assertEqual(web_start['item']['title'], 'Finish my experiment')
                self.assertIn('Run the remaining experiment', web_start['nextStep'])
                self.assertIn('Check the latest progress', web_start['next'])
                self.assertIn('Finish my experiment', web_handoff['prompt'])
                self.assertIn('Respond in clear English', web_handoff['prompt'])

                # CLI entrypoints MUST return Skill's Chinese snapshot!
                cli_get = run_cli('get', 'todo-order-a')
                cli_start = run_cli('start', 'todo-order-a')
                self.assertEqual(cli_get['title'], '完成我的实验')
                self.assertEqual(cli_get['language'], 'zh-CN')
                self.assertEqual(cli_start['item']['title'], '完成我的实验')

                # --- Order B: Skill delivers Chinese FIRST (earlier), then Web delivers English SECOND ---
                from tide.todos.todo_rules import REPEAT_SECONDS
                app.feed.save({'cards': [], 'todos': {'todo-order-b': build_todo('todo-order-b')}})
                s_res_b = app.feed.show(req_zh, request_id='order-b-skill', refill=False, channel='skill')
                self.assertEqual(s_res_b['cards'][0]['title'], '完成我的实验')
                with app.feed.transaction() as st_b:
                    st_b['todos']['todo-order-b']['lastShown'] = time.time() - REPEAT_SECONDS - 60
                w_res_b = app.feed.show(req_en, request_id='order-b-web', refill=False, channel='web')
                self.assertEqual(w_res_b['cards'][0]['title'], 'Finish my experiment')
                persisted_b = app.feed.state()['todos']['todo-order-b']
                self.assertGreater(persisted_b['webShownAt'], persisted_b['lastShown'])

                # Web HTTP still returns Web's English snapshot; CLI STILL returns Skill's Chinese snapshot!
                _, web_get_b = post_api('/api/feed/get', {'id': 'todo-order-b'})
                _, web_start_b = post_api('/api/feed/start', {'id': 'todo-order-b'})
                _, web_handoff_b = post_api('/api/feed/handoff', {'id': 'todo-order-b'})
                self.assertEqual(web_get_b['title'], 'Finish my experiment')
                self.assertEqual(web_start_b['item']['title'], 'Finish my experiment')
                self.assertIn('Finish my experiment', web_handoff_b['prompt'])

                cli_get_b = run_cli('get', 'todo-order-b')
                cli_start_b = run_cli('start', 'todo-order-b')
                self.assertEqual(cli_get_b['title'], '完成我的实验')
                self.assertEqual(cli_get_b['language'], 'zh-CN')
                self.assertEqual(cli_start_b['item']['title'], '完成我的实验')

                # --- Single-channel fallback compatibility ---
                # Only Web delivered English -> CLI falls back to Web's valid English snapshot.
                app.feed.save({'cards': [], 'todos': {'todo-web-only': build_todo('todo-web-only')}})
                app.feed.show(req_en, request_id='web-only', refill=False, channel='web')
                self.assertEqual(run_cli('get', 'todo-web-only')['title'], 'Finish my experiment')
                self.assertEqual(run_cli('start', 'todo-web-only')['item']['title'], 'Finish my experiment')

                # Only Skill delivered English -> Web HTTP falls back to Skill's valid English snapshot.
                app.feed.save({'cards': [], 'todos': {'todo-skill-only': build_todo('todo-skill-only')}})
                app.feed.show(req_en, request_id='skill-only', refill=False, channel='skill')
                _, wg_fb = post_api('/api/feed/get', {'id': 'todo-skill-only'})
                _, ws_fb = post_api('/api/feed/start', {'id': 'todo-skill-only'})
                _, wh_fb = post_api('/api/feed/handoff', {'id': 'todo-skill-only'})
                self.assertEqual(wg_fb['title'], 'Finish my experiment')
                self.assertEqual(ws_fb['item']['title'], 'Finish my experiment')
                self.assertIn('Finish my experiment', wh_fb['prompt'])

                # Invalid channel rejected cleanly with HTTP 400.
                bad_st, _ = post_api('/api/feed/get', {'id': 'todo-skill-only', 'channel': 'unknown'})
                self.assertEqual(bad_st, 400)


class UrlCanonicalizationAndSafetyTests(unittest.TestCase):
    """Issue 6: article_key & related URL parsers handle IPv6, invalid ports, branch refs, and tracking params."""

    def test_article_key_ipv6_invalid_ports_branch_ref_and_tracking_params(self):
        # 1. Valid IPv6 preserves brackets, lowercases hex, strips default ports, and stays parseable.
        ipv6_port = source_identity.article_key('https://[2001:DB8::1]:8443/Path/Doc/?b=2&utm_source=x&a=1#sec')
        self.assertEqual(ipv6_port, 'https://[2001:db8::1]:8443/Path/Doc?a=1&b=2')
        parsed = urlsplit(ipv6_port)
        self.assertEqual((parsed.hostname, parsed.port), ('2001:db8::1', 8443))

        self.assertEqual(
            source_identity.article_key('https://[2001:DB8::1]:443/doc'),
            'https://[2001:db8::1]/doc',
        )
        self.assertEqual(
            source_identity.article_key('http://[2001:DB8::1]:80/doc'),
            'https://[2001:db8::1]/doc',
        )

        # 2. Invalid ports and malformed URLs never raise ValueError.
        for bad in (
            'https://example.org:99999/article',
            'https://example.org:notaport/article',
            'https://[2001:db8::1/broken',
            'https://[::1]:bad/path',
            '',
            None,
        ):
            result = source_identity.article_key(bad)
            self.assertIsInstance(result, str)

        # 3. Branch/resource `ref` is preserved so distinct branches/files are never merged.
        gh_main = 'https://api.github.com/repos/org/repo/contents/README.md?ref=main'
        gh_dev = 'https://api.github.com/repos/org/repo/contents/README.md?ref=dev'
        self.assertNotEqual(source_identity.article_key(gh_main), source_identity.article_key(gh_dev))
        self.assertIn('ref=main', source_identity.article_key(gh_main))
        self.assertIn('ref=dev', source_identity.article_key(gh_dev))

        gl_v1 = 'https://gitlab.com/api/v4/projects/1/repository/files/a.py?ref=v1'
        gl_v2 = 'https://gitlab.com/api/v4/projects/1/repository/files/a.py?ref=v2'
        self.assertNotEqual(source_identity.article_key(gl_v1), source_identity.article_key(gl_v2))

        merged = provenance.merge_materials([
            {'id': 'm1', 'url': gh_main, 'title': 'README main', 'text': 'Main branch README content.'},
            {'id': 'm2', 'url': gh_dev, 'title': 'README dev', 'text': 'Dev branch README content.'},
        ])
        self.assertEqual(len(merged), 2)

        # Non-YouTube `feature` / `si` query params are preserved as semantic parameters.
        self.assertNotEqual(
            source_identity.article_key('https://example.org/docs?feature=fts&si=1'),
            source_identity.article_key('https://example.org/docs?feature=vec&si=2'),
        )

        # 4. Real tracking parameters are stripped across hosts (and YouTube/Spotify host-specific params).
        clean = source_identity.article_key('https://example.org/post?id=42')
        tracked = source_identity.article_key(
            'https://www.example.org/post/?id=42&utm_source=hn&utm_medium=web'
            '&fbclid=abc&gclid=def&mc_cid=1&mc_eid=2&ref_src=tw&ref_url=https://x.com&spm=1.2&share_token=xyz#top'
        )
        self.assertEqual(tracked, clean)
        self.assertEqual(
            source_identity.article_key('https://youtu.be/abc123?si=tracker&feature=share&t=30'),
            source_identity.article_key('https://youtu.be/abc123?t=30'),
        )
        self.assertEqual(
            source_identity.article_key('https://open.spotify.com/episode/xyz?si=track123'),
            source_identity.article_key('https://open.spotify.com/episode/xyz'),
        )

    def test_malformed_external_link_does_not_break_other_cards_or_parsers(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            feed = FeedStore(root / 'skill', root)
            req = {
                'project': str(root),
                'history': 'off',
                'external': 'off',
                'mode': 'auto',
                'language': 'zh-CN',
                'types': ['knowledge'],
                'count': 5,
            }
            scope = feed.scope(req)
            base_scope = feed.base_scope(req)
            now = time.time()

            delivered_bad = _make_card(
                'idea-' + '1' * 24, scope, base_scope, now=now,
                url='https://broken.example.org:99999/bad', title='Past broken card',
            )
            delivered_bad['deliveredAt'] = now - 60
            in_stock_bad = _make_card(
                'idea-' + '2' * 24, scope, base_scope, now=now,
                url='https://broken.example.org:badport/still-safe', title='Stock card with bad port',
            )
            in_stock_good = _make_card(
                'idea-' + '3' * 24, scope, base_scope, now=now,
                url='https://good.example.org/valid-article', title='Healthy card',
            )
            feed.save({'cards': [delivered_bad, in_stock_bad, in_stock_good]})

            idx = ExposureIndex([delivered_bad])
            self.assertFalse(idx.contains(in_stock_good))
            avail = inventory(feed, feed.state(), scope, now, req)
            self.assertIn('idea-' + '3' * 24, [c['id'] for c in avail])

            res = feed.show(req, request_id='safe-show-1', refill=False)
            self.assertIn('idea-' + '3' * 24, [c['id'] for c in res['cards']])

        # Related URL entrypoints also stay resilient to invalid ports and valid IPv6.
        self.assertEqual(article_text._https_url('http://example.org:99999/bad'), 'http://example.org:99999/bad')
        self.assertFalse(article_text.public_url('https://example.org:99999/bad'))
        self.assertEqual(
            article_text._https_url('http://[2001:db8::1]:80/article'),
            'https://[2001:db8::1]/article',
        )
        with self.assertRaises(site_mining.PrivateAddress):
            site_mining.fetch_public('https://example.org:99999/bad')

        rss = (
            b'<?xml version="1.0"?><rss version="2.0"><channel><title>Feed</title>'
            b'<item><title>Bad port</title><link>https://example.org:99999/bad</link><description>Bad</description></item>'
            b'<item><title>Good item</title><link>https://example.org/good</link><description>Good</description></item>'
            b'</channel></rss>'
        )
        parsed_items = feed_parser.parse_feed(rss, ('f1', 'Feed', 'tech', 'https://example.org/rss', 'global'))
        self.assertEqual([i['url'] for i in parsed_items], ['https://example.org/good'])


class CrossEntryConsistencyAndEvalsTests(unittest.TestCase):
    """Regression coverage for the 6 cross-entry consistency, delivery latency, and eval exit-code bugs."""

    def test_high_stock_show_releases_lock_before_probing_and_does_not_block_cards(self):
        from tide.core.ledger import state_lock
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            app = Application(root)
            app.settings.update({'sources': [], 'external': False, 'autoGenerate': False, 'provider': 'codex'})
            req = {
                'project': str(root), 'history': 'off', 'external': 'off',
                'mode': 'auto', 'language': 'zh-CN', 'types': ['knowledge'], 'count': 5,
            }
            scope = app.feed.scope(req)
            base_scope = app.feed.base_scope(req)
            now = time.time()
            cards = [
                _make_card(
                    f'idea-{i:024x}', scope, base_scope, now=now,
                    url=f'https://host{i}.example.org/post/{i}',
                    title=f'Distinct high-stock card alpha{i}',
                )
                for i in range(90)
            ]
            app.feed.save({'cards': cards})

            probe_entered = threading.Event()
            release_probe = threading.Event()
            lock_acquired_during_probe = []

            def slow_probe(_settings_dir):
                probe_entered.set()
                release_probe.wait(timeout=2.0)
                return False

            def concurrent_locker():
                if probe_entered.wait(timeout=1.5):
                    with state_lock(app.feed.directory, timeout=0.15):
                        lock_acquired_during_probe.append(True)

            locker = threading.Thread(target=concurrent_locker, daemon=True)
            locker.start()
            started = time.monotonic()
            with patch.object(job_registry, 'daemon_available', side_effect=slow_probe):
                res = app.feed.show(req, limit=5, request_id='high-stock-nonblocking', refill=True, defer_high_stock_refill=True)
            elapsed = time.monotonic() - started
            # 5 ready cards return immediately without waiting for the 2s probe,
            # and concurrent state_lock acquisition succeeds while probe is blocked.
            self.assertEqual(len(res['cards']), 5)
            self.assertLess(elapsed, 0.35)
            locker.join(timeout=1.5)
            self.assertEqual(lock_acquired_during_probe, [True])
            release_probe.set()
            # Give the background probe thread a moment to roll back the unlaunched claim cleanly.
            deadline = time.monotonic() + 1.0
            while time.monotonic() < deadline and app.feed.state().get('jobs'):
                time.sleep(0.01)
            self.assertEqual(app.feed.state().get('jobs', {}), {})

    def test_web_public_filters_excluded_topics_before_slicing_to_60(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            app = Application(root)
            now = time.time()
            ocean = _make_card(
                'idea-' + 'a' * 24, 's1', 'b1', now=now - 5000,
                url='https://ocean.example.org/currents',
                title='Deep ocean thermohaline circulation',
            )
            ocean['deliveredAt'] = now - 5000
            rust_cards = []
            for i in range(60):
                c = _make_card(
                    f'idea-{i + 1:024x}', 's1', 'b1', now=now - i,
                    url=f'https://rust.example.org/post/{i}',
                    title=f'Rust borrow checker note {i}',
                )
                c['deliveredAt'] = now - i
                rust_cards.append(c)
            app.feed.save({'cards': [ocean, *rust_cards]})
            app.settings.update({'recommendationPreferences': {'prefer': [], 'less': [], 'exclude': ['Rust']}})

            public = SharedRecommendationStore(root).public()
            self.assertEqual([t['id'] for t in public['topics']], [ocean['id']])

    def test_admin_history_hides_archived_cards_and_orders_by_delivery_time(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            app = Application(root)
            now = time.time()
            older_stored_latest_delivered = _make_card(
                'idea-' + '1' * 24, 's1', 'b1', now=now - 1000,
                url='https://example.org/latest-delivered',
                title='Stored first, delivered last',
            )
            older_stored_latest_delivered['deliveredAt'] = now - 5

            newer_stored_earlier_delivered = _make_card(
                'idea-' + '2' * 24, 's1', 'b1', now=now - 100,
                url='https://example.org/earlier-delivered',
                title='Stored second, delivered earlier',
            )
            newer_stored_earlier_delivered['deliveredAt'] = now - 200

            app.feed.save({
                'cards': [older_stored_latest_delivered, newer_stored_earlier_delivered],
            })

            top_one = app.history(limit=1)['cards']
            self.assertEqual([c['id'] for c in top_one], [older_stored_latest_delivered['id']])
            all_hist = app.history(limit=10)['cards']
            self.assertEqual(
                [c['id'] for c in all_hist],
                [older_stored_latest_delivered['id'], newer_stored_earlier_delivered['id']],
            )
            # Clean cache clear removes history cards directly.
            from tide.core.cache_control import CONFIRM
            app.clear_cache(CONFIRM)
            self.assertEqual(app.history(limit=10)['cards'], [])

    def test_english_articles_with_uk_or_it_path_segments_are_not_dropped(self):
        title = 'How grid storage reshapes regional electricity prices'
        body = (
            'This engineering overview explains how battery storage and transmission lines '
            'interact across markets, why peak pricing shifts over time, and what operators measure.'
        )
        for path in ('/world/economy', '/uk/economy', '/topics/it/infrastructure', '/de/grid-storage-english'):
            self.assertFalse(
                source_identity.is_unsupported_language_material({
                    'title': title, 'text': body, 'url': f'https://example.org{path}',
                }),
                f'English article falsely dropped for path {path}',
            )
        # Sparse text with ambiguous /uk/ or /topics/it/ paths also stays allowed.
        self.assertFalse(source_identity.is_unsupported_language_material({
            'title': 'UK Budget', 'url': 'https://example.org/uk/economy',
        }))
        self.assertFalse(source_identity.is_unsupported_language_material({
            'title': 'IT Infrastructure', 'url': 'https://example.org/topics/it/infrastructure',
        }))
        # Unambiguous foreign locale tag or foreign prose is still rejected.
        self.assertTrue(source_identity.is_unsupported_language_material({
            'title': 'NVIDIA HGX', 'url': 'https://www.nvidia.com/it-it/data-center/hgx/',
        }))
        self.assertTrue(source_identity.is_unsupported_language_material({
            'title': 'Guide', 'url': 'https://example.org/fr/guide',
        }))

    def test_single_reading_not_double_counted_after_selection_window_eviction(self):
        from datetime import datetime, timezone
        from tide.recommendation.reading.behavior_feedback import observe
        from tide.recommendation.reading.engagement import card_engagement
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            app = Application(root)
            t0 = datetime(2026, 11, 28, 10, 0, 0, tzinfo=timezone.utc).timestamp()
            c1 = _make_card('idea-' + 'a' * 24, 's1', 'b1', now=t0, url='https://example.org/a', title='SQLite WAL checkpoint internals')
            c2 = _make_card('idea-' + 'b' * 24, 's1', 'b1', now=t0, url='https://example.org/b', title='Arrow zero-copy IPC memory layout')
            state = {
                'cards': [c1, c2],
                'deliveries': {
                    'req-1': {
                        'deliveredAt': t0,
                        'request': {'project': str(root), 'execution': {'host': 'codex'}},
                        'result': {'cards': [{'id': c1['id'], 'title': c1['title']}, {'id': c2['id'], 'title': c2['title']}]},
                    },
                },
                'selectionEvents': [],
                'web': {'engagement': {}},
            }
            session = {
                'id': 'sess-evict-1',
                'source': 'Codex',
                'cwd': str(root),
                'updated': '2026-11-28T10:05:00+00:00',
                'messages': [
                    {'role': 'user', 'text': '/tide', 'timestamp': '2026-11-28T09:59:55+00:00'},
                    {'role': 'assistant', 'text': f"1. {c1['title']}\n\n2. {c2['title']}", 'timestamp': '2026-11-28T10:00:05+00:00'},
                    {'role': 'user', 'text': '1', 'timestamp': '2026-11-28T10:00:20+00:00'},
                    {'role': 'assistant', 'text': 'WAL checkpoints flush frames back to the main db file.', 'timestamp': '2026-11-28T10:00:40+00:00'},
                ],
                'codeEdits': 0,
            }
            # 1) Inferred from menu pick.
            self.assertTrue(observe(state, [session]))
            self.assertEqual(card_engagement(state['web']['engagement'][c1['id']])['sessionCount'], 1)
            # 2) Explicit selection arrives.
            state['selectionEvents'].append({
                'cardId': c1['id'], 'title': c1['title'], 'selectedAt': t0 + 18,
                'agent': 'codex', 'project': str(root), 'action': 'started',
            })
            self.assertTrue(observe(state, [session]))
            rows = state['web']['engagement'][c1['id']]
            self.assertEqual(card_engagement(rows)['sessionCount'], 1)
            self.assertEqual(rows['sess-evict-1#2']['evidenceSource'], 'explicit')
            # 3) Explicit event evicted by 300-event window; rescanning must keep sessionCount == 1.
            state['selectionEvents'] = [
                {'cardId': f'idea-other-{i:014x}', 'title': f'Other {i}', 'selectedAt': t0 + 100 + i,
                 'agent': 'codex', 'project': str(root), 'action': 'selected'}
                for i in range(300)
            ]
            observe(state, [session])
            rows_after = state['web']['engagement'][c1['id']]
            self.assertEqual(list(rows_after.keys()), ['sess-evict-1#2'])
            self.assertEqual(card_engagement(rows_after)['sessionCount'], 1)
            self.assertEqual(rows_after['sess-evict-1#2']['evidenceSource'], 'explicit')

    def test_eval_scripts_exit_nonzero_on_failure_and_reject_empty_fixtures(self):
        import importlib.util
        repo_root = Path(__file__).resolve().parents[1]

        def load_script(rel_path, mod_name):
            spec = importlib.util.spec_from_file_location(mod_name, repo_root / rel_path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod

        run_selection = load_script('evals/run_selection.py', 'eval_run_selection')
        run_cards = load_script('evals/run_cards.py', 'eval_run_cards')

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            empty_path = root / 'empty.json'
            empty_path.write_text('[]', encoding='utf-8')
            one_case = root / 'selection_one.json'
            one_case.write_text(json.dumps([
                {'id': 'case-1', 'title': 'Sample', 'text': 'Body text', 'eligible': True, 'reason': 'valid'},
            ]), encoding='utf-8')

            # 1) Empty fixture list rejected with non-zero SystemExit in both scripts.
            with patch('sys.stderr', io.StringIO()), self.assertRaises(SystemExit) as sel_empty:
                run_selection.main(['--output', str(root / 'sel-empty'), '--data-dir', str(root / 'data'), '--fixtures', str(empty_path)])
            self.assertNotEqual(sel_empty.exception.code, 0)

            with patch('sys.stderr', io.StringIO()), self.assertRaises(SystemExit) as cards_empty:
                run_cards.main(['--output', str(root / 'cards-empty'), '--data-dir', str(root / 'data'), '--fixtures', str(empty_path)])
            self.assertNotEqual(cards_empty.exception.code, 0)

            # 2) Failed selection classification (pass: false) returns non-zero exit code.
            stdout = io.StringIO()
            with patch.object(run_selection.ContentIndex, 'enrich', return_value=([{'id': 'case-1', 'content': {}}], {'calls': 0})), \
                 patch('sys.stdout', stdout):
                rc = run_selection.main(['--output', str(root / 'sel-fail'), '--data-dir', str(root / 'data'), '--fixtures', str(one_case)])
            self.assertNotEqual(rc, 0)
            report = json.loads((root / 'sel-fail' / 'report.json').read_text(encoding='utf-8'))
            self.assertEqual(report['cases'][0]['pass'], False)
            self.assertEqual(report['passed'], 0)


if __name__ == '__main__':
    unittest.main()
