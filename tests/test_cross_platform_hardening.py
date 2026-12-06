"""Cross-platform, non-UTF-8 locale, network edge-case, and resilience regression tests."""
import gzip
import io
import json
import os
import re
import runpy
import shlex
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zlib
from email.utils import formatdate
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from urllib.request import Request, urlopen

from tide.app import cli, installation, skill_cli
from tide.core import processes
from tide.core.job_registry import DaemonUnavailableError
from tide.core.settings import read_json, write_json
from tide.core.traex_search import literal_queries
from tide.feed.skill_cache import FeedStore
from tide.recommendation.quality.card_publication import publish
from tide.recommendation.reading.engagement import moment
from tide.sessions.remote_sessions import (
    RemoteReadError,
    fetch_remote,
    remote_stdin,
    ssh_aliases,
    ssh_arguments,
)
from tide.sessions.session_context import SessionContext
from tide.sessions.user_understanding import build as build_understanding
from tide.sources import article_text, discovery, keyword_sources, previews, skill_discovery
from tide.todos.todo_generation import timestamp as todo_timestamp
from tide.todos.todo_store import TodoStore
from tide.web.server import Handler
from tide.web.web_runtime import WebRuntime


ROOT = Path(__file__).resolve().parents[1]
HOST_TEST = {'hostId': 'ssh:devbox', 'alias': 'devbox', 'name': 'Dev', 'discoveredBy': 'ssh'}


class CrossPlatformHardeningTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='tide-hardening-')
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)

    def test_web_image_endpoint_falls_back_to_unified_skill_ledger_and_allows_ipv6_loopback(self):
        data_dir = self.base / 'web-data'
        runtime = WebRuntime(data_dir)
        self.addCleanup(runtime.close)
        card_id = 'card-skill-only-123'
        with runtime.application.feed.transaction() as state:
            state.setdefault('cards', []).append({
                'id': card_id,
                'title': 'Unified Ledger Card',
                'presentation': 'Unified Ledger Card\n\nBody',
                'createdAt': '2026-11-27T00:00:00+00:00',
                'externalReferences': [{
                    'url': 'https://github.blog/2026-01-01-systems/',
                    'imageUrl': 'https://github.blog/wp-content/uploads/2026/01/cover.png',
                    'source': 'GitHub Blog',
                }],
            })
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        server.runtime = runtime
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(lambda: (server.shutdown(), server.server_close(), thread.join(timeout=2)))
        port = server.server_port

        req = Request(
            f'http://127.0.0.1:{port}/api/inspirations/image?id={card_id}',
            headers={'X-Tide-Local': '1'},
        )
        with urlopen(req, timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            payload = json.loads(resp.read().decode('utf-8'))
            self.assertEqual(payload['image']['url'], 'https://github.blog/wp-content/uploads/2026/01/cover.png')

        ipv6_req = Request(
            f'http://127.0.0.1:{port}/api/instance',
            headers={'Host': f'[::1]:{port}', 'X-Tide-Local': '1'},
        )
        with urlopen(ipv6_req, timeout=5) as resp:
            self.assertEqual(resp.status, 200)

    def test_launcher_switches_across_symlinked_uv_venvs_and_windows_avoids_execv(self):
        install_root = self.base / 'install'
        old_env = install_root / 'versions' / 'old' / 'bin'
        new_env = install_root / 'versions' / 'new' / 'bin'
        old_env.mkdir(parents=True)
        new_env.mkdir(parents=True)
        if os.name != 'nt':
            (old_env / 'python').symlink_to(sys.executable)
            (new_env / 'python').symlink_to(sys.executable)
            # Even though both symlinks resolve to the same underlying interpreter,
            # their parent venv roots differ and must not falsely match same_env.
            self.assertEqual((old_env / 'python').resolve(), (new_env / 'python').resolve())
            self.assertNotEqual((old_env.parent).resolve(), (new_env.parent).resolve())

        self.assertIn('subprocess.call', installation.LAUNCHER)
        stage = installation.stage_skill(
            self.base / 'dest/tide',
            ROOT / 'skills/tide',
            self.base / 'bin/tide',
            install_root,
            '0.18.55',
        )
        try:
            staged_entry = (stage / 'scripts/tide.py').read_text(encoding='utf-8')
            self.assertIn('subprocess.call', staged_entry)
        finally:
            import shutil
            shutil.rmtree(stage)

        if os.name != 'nt':
            probe_env = install_root / 'versions' / 'probe'
            (probe_env / 'bin').mkdir(parents=True)
            (probe_env / 'bin/python').write_text('#!/bin/sh\n', encoding='utf-8')
            with patch.object(Path, 'symlink_to', side_effect=OSError('symlinks disabled')):
                self.assertFalse(installation.ensure_current(install_root, probe_env))

    def test_registry_powershell_wrapper_isolates_stdout_and_install_sh_supports_wget(self):
        reg_mod = runpy.run_path(str(ROOT / 'scripts/registry_skill.py'))
        self.assertIn('[Console]::Error.WriteLine', reg_mod['POWERSHELL'])
        self.assertIn("$env:PYTHONUTF8 = '1'", reg_mod['POWERSHELL'])
        self.assertIn('export PYTHONUTF8=1', reg_mod['POSIX'])

        if os.name != 'nt':
            bin_dir = self.base / 'minimal-bin'
            bin_dir.mkdir()
            for tool in ('sh', 'mkdir', 'mktemp', 'rm', 'dirname', 'cat', 'printf', 'chmod'):
                for sys_dir in ('/bin', '/usr/bin'):
                    candidate = Path(sys_dir) / tool
                    if candidate.exists():
                        (bin_dir / tool).symlink_to(candidate)
                        break
            fake_wget = bin_dir / 'wget'
            fake_wget.write_text(
                '#!/bin/sh\n'
                'out=""\n'
                'while [ "$#" -gt 0 ]; do\n'
                '  case "$1" in -qO) shift; out="$1" ;; esac\n'
                '  shift\n'
                'done\n'
                'cat > "$out" <<\'EOF\'\n'
                '#!/bin/sh\n'
                'mkdir -p "$UV_INSTALL_DIR"\n'
                'cat > "$UV_INSTALL_DIR/uv" <<\'INNER\'\n'
                '#!/bin/sh\n'
                'printf "uv-via-wget:%s\\n" "$PYTHONUTF8"\n'
                'INNER\n'
                'chmod 755 "$UV_INSTALL_DIR/uv"\n'
                'EOF\n',
                encoding='utf-8',
            )
            fake_wget.chmod(0o755)
            isolated_root = self.base / 'wget-root'
            env = {
                'HOME': str(self.base / 'home'),
                'PATH': str(bin_dir),
                'TMPDIR': str(self.base),
            }
            proc = subprocess.run(
                ['/bin/sh', str(ROOT / 'install.sh'), '--root', str(isolated_root)],
                env=env, capture_output=True, text=True, timeout=15,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(proc.stdout.strip(), 'uv-via-wget:1')

    def test_c_locale_without_pythonutf8_and_non_ascii_paths_and_broken_pipe(self):
        project_dir = self.base / '工作区 with spaces'
        data_dir = self.base / '数据 dir'
        project_dir.mkdir()
        env = {k: v for k, v in os.environ.items() if not k.startswith(('LC_', 'LANG', 'PYTHONUTF8', 'PYTHONIOENCODING'))}
        env.update({'LC_ALL': 'C', 'LANG': 'C', 'PYTHONPATH': str(ROOT / 'src')})

        help_run = subprocess.run(
            [sys.executable, '-m', 'tide.app.cli', '--help'],
            env=env, capture_output=True, text=True, encoding='utf-8', timeout=15,
        )
        self.assertEqual(help_run.returncode, 0, help_run.stderr)
        self.assertIn('Discover your next worthwhile question', help_run.stdout)

        status_run = subprocess.run(
            [
                sys.executable, str(ROOT / 'skills/tide/scripts/tide.py'),
                '--data-dir', str(data_dir / 'skill'),
                '--settings-dir', str(data_dir),
                'status', '--project', str(project_dir),
            ],
            env=env, capture_output=True, text=True, encoding='utf-8', timeout=15,
        )
        self.assertEqual(status_run.returncode, 0, status_run.stderr)
        self.assertEqual(json.loads(status_run.stdout)['available'], 0)

        with patch.object(cli, '_run_main', side_effect=BrokenPipeError()):
            self.assertEqual(cli.main(), 0)
        with patch.object(skill_cli, '_main', side_effect=BrokenPipeError()):
            self.assertEqual(skill_cli.main(['doctor', '--runtime-only']), 0)

    def test_windows_process_alive_handles_get_exit_code_failure_and_access_denied(self):
        fake_ctypes = MagicMock()
        fake_wintypes = SimpleNamespace(DWORD=MagicMock(side_effect=lambda: SimpleNamespace(value=259)), BOOL=int, HANDLE=int, POINTER=lambda x: x)
        kernel = MagicMock()
        fake_ctypes.WinDLL.return_value = kernel
        fake_ctypes.wintypes = fake_wintypes

        # Case 1: GetExitCodeProcess fails (returns 0) -> must be False, not stuck True.
        kernel.OpenProcess.return_value = 42
        kernel.GetExitCodeProcess.return_value = 0
        with patch.object(processes.os, 'name', 'nt'), patch.dict(sys.modules, {'ctypes': fake_ctypes, 'ctypes.wintypes': fake_wintypes}):
            self.assertFalse(processes.alive(1234))

        # Case 2: GetExitCodeProcess succeeds with STILL_ACTIVE (259) -> True.
        kernel.GetExitCodeProcess.return_value = 1
        with patch.object(processes.os, 'name', 'nt'), patch.dict(sys.modules, {'ctypes': fake_ctypes, 'ctypes.wintypes': fake_wintypes}):
            self.assertTrue(processes.alive(1234))

        # Case 3: OpenProcess fails with ERROR_ACCESS_DENIED (5) -> True; other errors -> False.
        kernel.OpenProcess.return_value = 0
        fake_ctypes.get_last_error.return_value = 5
        with patch.object(processes.os, 'name', 'nt'), patch.dict(sys.modules, {'ctypes': fake_ctypes, 'ctypes.wintypes': fake_wintypes}):
            self.assertTrue(processes.alive(1234))
        fake_ctypes.get_last_error.return_value = 87
        with patch.object(processes.os, 'name', 'nt'), patch.dict(sys.modules, {'ctypes': fake_ctypes, 'ctypes.wintypes': fake_wintypes}):
            self.assertFalse(processes.alive(1234))

    def test_refill_and_todo_enqueue_persist_spawn_failures_and_pids_to_disk(self):
        skill_dir = self.base / 'skill'
        settings_dir = self.base / 'settings'
        feed = FeedStore(skill_dir, settings_dir)
        req = {'project': str(self.base), 'history': 'off', 'external': 'off', 'count': 5}
        scope = feed.scope(req)
        now = time.time()

        state = feed.state()
        _, claim_fail = feed.queue.prepare_enqueue(state, scope, req, now, 0)
        out_fail = feed.queue.launch_prepared(claim_fail, lambda _: (_ for _ in ()).throw(OSError('spawn failed')))
        self.assertEqual(out_fail['status'], 'failed')
        reloaded_feed = FeedStore(skill_dir, settings_dir)
        persisted_job = reloaded_feed.state()['jobs'][feed.job_key(scope, req)]
        self.assertEqual(persisted_job['status'], 'failed')

        # DaemonUnavailableError rolls back cleanly on disk too.
        state2 = reloaded_feed.state()
        _, claim_roll = reloaded_feed.queue.prepare_enqueue(state2, scope, req, now + 600, 0)
        out_roll = reloaded_feed.queue.launch_prepared(
            claim_roll,
            lambda _: (_ for _ in ()).throw(DaemonUnavailableError('no daemon')),
        )
        self.assertEqual(out_roll['status'], 'stocked')
        self.assertEqual(FeedStore(skill_dir, settings_dir).state()['jobs'][feed.job_key(scope, req)]['id'], persisted_job['id'])

        todos = TodoStore(skill_dir, settings_dir)
        todo_req = {'project': str(self.base), 'history': 'project', 'count': 5}
        todo_state = todos.state()
        _, todo_claim = todos.prepare_enqueue(todo_state, todo_req, now, force=True)
        todo_fail = todos.launch_prepared(todo_claim, launch=lambda _: (_ for _ in ()).throw(OSError('no worker')))
        self.assertEqual(todo_fail['status'], 'failed')
        reloaded_todos = TodoStore(skill_dir, settings_dir)
        self.assertEqual(reloaded_todos.state()['todoJobs'][todos.scope(todo_req)]['status'], 'failed')

    def test_traex_literal_queries_preserve_remaining_statements_without_semicolons(self):
        item = {
            'type': 'custom_tool_call',
            'name': 'exec',
            'input': (
                'const a = await tools.WebSearch({query: "distributed consensus, lr: 1e-4"})'
                'const b = await tools.WebSearch({query: "raft lease read"})'
                'text(JSON.stringify(a));text(JSON.stringify(b))'
            ),
        }
        self.assertEqual(literal_queries(item), ['distributed consensus, lr: 1e-4', 'raft lease read'])

    def test_remote_ssh_uses_compact_argv_and_streams_program_over_stdin(self):
        args = ssh_arguments('devbox')
        self.assertLess(max(len(a.encode('utf-8')) for a in args), 1024)

        cursor_cfg = self.base / 'custom-cursor'
        proj = cursor_cfg / 'projects' / 'Users-demo-app' / 'agent-transcripts'
        proj.mkdir(parents=True)
        (proj / 'c1.jsonl').write_text(
            json.dumps({'role': 'user', 'message': {'content': [{'type': 'text', 'text': 'Why did latency spike?'}]}}) + '\n'
            + json.dumps({'role': 'assistant', 'message': {'content': [{'type': 'text', 'text': 'Lock contention in the queue.'}]}}) + '\n',
            encoding='utf-8',
        )
        # Extract the exact inner python3 -c expression from ssh_arguments('devbox').
        tokens = shlex.split(args[-1])
        payload_tokens = shlex.split(tokens[-1])
        py_expr = payload_tokens[-1]
        proc = subprocess.run(
            [sys.executable, '-c', py_expr],
            input=remote_stdin({}, 5, 'Cursor'),
            capture_output=True,
            env={**os.environ, 'CURSOR_CONFIG_DIR': str(cursor_cfg)},
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr.decode('utf-8', errors='replace'))
        marker_line = [ln for ln in proc.stdout.decode('utf-8').split('\n') if ln.startswith('TIDE_REMOTE_V1 ')][-1]
        remote_data = json.loads(marker_line[len('TIDE_REMOTE_V1 '):])
        self.assertEqual(remote_data['found'], 1)
        self.assertEqual(len(remote_data['changed']), 1)

        with patch('tide.sessions.remote_sessions.subprocess.Popen', side_effect=FileNotFoundError('ssh')):
            with self.assertRaisesRegex(RemoteReadError, 'OpenSSH client'):
                fetch_remote(HOST_TEST, {}, 5)

        ssh_cfg = self.base / 'ssh_config'
        ssh_cfg.write_bytes(b'# Comment in Latin-1: caf\xe9\nHost alpha-box\n  HostName 192.0.2.10\n')
        self.assertEqual(ssh_aliases(ssh_cfg), ['alpha-box'])

    def test_http_compression_non_ascii_urls_corrupt_caches_and_naive_timestamps(self):
        rss_xml = (
            b'<?xml version="1.0" encoding="UTF-8"?>'
            b'<rss version="2.0"><channel><title>Demo</title>'
            b'<item><title>Gzipped Entry</title><link>https://example.com/1</link>'
            b'<description>Detailed technical summary of the architecture.</description></item>'
            b'</channel></rss>'
        )
        gz_xml = gzip.compress(rss_xml)
        raw_deflate = zlib.compress(rss_xml)[2:-4]

        class FakeResp:
            def __init__(self, body, encoding):
                self._buf = io.BytesIO(body)
                self.headers = {'Content-Encoding': encoding}
            def read(self, n=-1):
                return self._buf.read(n)
            def __enter__(self):
                return self
            def __exit__(self, *_):
                return False

        feed_tuple = ('demo-feed', 'Demo', 'Engineering', 'https://example.com/feed.xml')
        with patch.object(discovery, 'urlopen', return_value=FakeResp(gz_xml, 'gzip')):
            parsed = discovery.DiscoveryStore.fetch(feed_tuple)
            self.assertEqual(len(parsed), 1)
            self.assertEqual(parsed[0]['title'], 'Gzipped Entry')
        with patch.object(discovery, 'urlopen', return_value=FakeResp(raw_deflate, 'deflate')):
            parsed_def = discovery.DiscoveryStore.fetch(feed_tuple)
            self.assertEqual(len(parsed_def), 1)

        with patch.object(keyword_sources, 'urlopen', return_value=FakeResp(raw_deflate, 'deflate')):
            self.assertEqual(keyword_sources.http_get('https://example.com/api', 'application/xml'), rss_xml)

        future_naive = re.sub(r'\s+(?:GMT|[+-]\d{4})$', '', formatdate(time.time() + 120, usegmt=True))
        delay = discovery.retry_after(future_naive)
        self.assertTrue(60 <= delay <= 180, f'unexpected retry_after delay: {delay}')

        split_non_ascii = article_text.urlsplit('https://tech.meituan.com/2026/大模型推理?tag=评测&ok=%20')
        ascii_target = article_text._ascii_target(split_non_ascii)
        ascii_target.encode('ascii')
        self.assertIn('%20', ascii_target)

        html_doc = gzip.compress(b'<html><head><meta property="og:image" content="https://tech.meituan.com/cover.png"></head></html>')
        class FakeCoverResp:
            headers = MagicMock(get_content_type=lambda: 'text/html', get=lambda k, d='': 'gzip' if k == 'Content-Encoding' else d)
            def __init__(self):
                self._buf = io.BytesIO(html_doc)
            def read1(self, n):
                return self._buf.read(n)
            def __enter__(self):
                return self
            def __exit__(self, *_):
                return False

        with patch.object(previews, 'build_opener', return_value=SimpleNamespace(open=lambda *a, **kw: FakeCoverResp())):
            cover = previews.fetch_cover('https://Tech.Meituan.com/2026/深度学习.html')
            self.assertEqual(cover, 'https://tech.meituan.com/cover.png')

        # Corrupt cache timestamps in skills-sh-discoveries.json must not raise ValueError.
        skills_dir = self.base / 'skills-cache'
        skills_dir.mkdir()
        write_json(skills_dir / 'skills-sh-discoveries.json', {
            'queries': {'agent': {'fetchedAt': 'not-a-float', 'skills': []}},
            'skills': {'org/repo/demo': {'verifiedAt': 'bad-ts', 'excerpt': 'x' * 200}},
        })
        source = skill_discovery.SkillsShSource(skills_dir, fetcher=lambda *_a, **_k: ('', '', b'{"skills":[]}'))
        self.assertEqual(source.cached(installed=['other'])['items'], [])
        res = skill_discovery.discover_skills_sh(
            skills_dir,
            {'topics': [{'subject': 'playwright browser testing', 'evidenceCount': 3}]},
            explicit=True,
            limit=2,
            fetcher=lambda *_a, **_k: ('', '', b'{"skills":[]}'),
        )
        self.assertEqual(res['items'], [])

        # Naive ISO timestamps normalize to UTC consistently.
        self.assertEqual(todo_timestamp('2026-11-27T12:00:00'), todo_timestamp('2026-11-27T12:00:00+00:00'))
        self.assertEqual(moment('2026-11-27T12:00:00'), moment('2026-11-27T12:00:00Z'))

        # Float whole-number expiresInHours in card_publication.
        from test_skill import CONTEXT, MATERIALS, candidate as skill_candidate
        pub_store = FeedStore(self.base / 'pub-skill', self.base / 'pub-settings')
        batch = pub_store.prepare(self.base, 'off', 'off', 5, 'auto', CONTEXT, MATERIALS)
        published = publish(pub_store, batch['id'], {'candidates': [{
            **skill_candidate(batch),
            'expiresInHours': 48.0,
        }]})
        self.assertEqual(len(published['cards']), 1)
        stored_card = pub_store.state()['cards'][0]
        self.assertLess(stored_card['validUntil'] - time.time(), 49 * 3600)
        self.assertGreater(stored_card['validUntil'] - time.time(), 47 * 3600)

    def test_session_context_corrupt_sqlite_rows_and_cross_timezone_ingest_and_windows_replace_retry(self):
        ctx = SessionContext(self.base / 'ctx')
        # 18:00+08:00 is 10:00 UTC; 11:00+00:00 is 11:00 UTC (1 hour newer!).
        older_plus8 = {
            'id': 's-tz', 'sessionId': 's-tz', 'source': 'Trae',
            'cwd': '/work/app', 'project': 'app',
            'updated': '2026-09-28T18:00:00+08:00',
            'messages': [{'role': 'user', 'text': 'first question', 'timestamp': '2026-09-28T18:00:00+08:00'}],
        }
        newer_utc = {
            **older_plus8,
            'updated': '2026-09-28T11:00:00+00:00',
            'messages': [
                {'role': 'user', 'text': 'first question', 'timestamp': '2026-09-28T10:00:00+00:00'},
                {'role': 'user', 'text': 'second newer question', 'timestamp': '2026-09-28T11:00:00+00:00'},
            ],
        }
        ctx.ingest(older_plus8)
        updated = ctx.ingest(newer_utc)
        self.assertEqual(updated['updated'], '2026-09-28T11:00:00+00:00')

        # Inject a corrupt row into understood_work and transcripts; neither may crash readers.
        with ctx.db() as db:
            db.execute("INSERT INTO understood_work VALUES ('corrupt-key', '{not-json')")
            db.execute("INSERT INTO transcripts VALUES ('corrupt-path', 'sig', 's-tz', '{broken-json')")
        self.assertEqual(ctx.source('s-tz')['updated'], '2026-09-28T11:00:00+00:00')
        profile = build_understanding(ctx, [], {'sources': ['Trae'], 'excludedProjects': []}, 'scope-x')
        self.assertIsInstance(profile, dict)

        # Windows transient PermissionError retry in write_json.
        target = self.base / 'win-retry.json'
        real_replace = os.replace
        calls = {'n': 0}
        def flaky_replace(src, dst):
            calls['n'] += 1
            if calls['n'] < 3:
                raise PermissionError('transient Windows sharing violation')
            return real_replace(src, dst)

        fake_os = SimpleNamespace(name='nt', fdopen=os.fdopen, replace=flaky_replace, path=os.path, unlink=os.unlink)
        with patch('tide.core.settings.os', fake_os):
            write_json(target, {'ok': True})
        self.assertEqual(read_json(target, {}), {'ok': True})
        self.assertEqual(calls['n'], 3)


if __name__ == '__main__':
    unittest.main()
