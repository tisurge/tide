"""Non-blocking remote Codex and Cursor sessions using user-selected OpenSSH aliases."""
import base64
import copy
import glob
import hashlib
import inspect
import json
import os
import re
import shlex
import signal
import subprocess
import tempfile
import threading
import time
import zlib
from pathlib import Path
import tide.sessions.session_parser as session_parser
import tide.sessions.session_signals as session_signals
import tide.sessions.snapshots as snapshots
from tide.sessions.remote_reader import SNAPSHOT_FORMAT, collect_sessions, compact_item, cursor_files, cursor_session
from tide.core.settings import file_lock, read_json, write_json
from tide.core.clients import trae_home, traex_home, SESSION_SOURCES
from tide.sessions.trae_sessions import desktop_roots, desktop_stamp, desktop_workspace, desktop_session, collect_desktop

MAX_WIRE = 8*1024*1024
REFRESH_SECONDS = 300
MAX_CACHE_AGE = 7*86400
# Parsed transcript semantics changed: re-read unchanged remote files once.
PARSED_CACHE_VERSION = 3
# Version-2 entries (first + last 23 messages) keep serving until their file is re-read.
READABLE_CACHE_VERSIONS = (2, 3)
# One background sync and cache per (machine, source); both use the same SSH reader.
REMOTE_SOURCES = ('Codex', 'Cursor', 'TraeX', 'Trae')


from tide.core.cache_control import activity

class RemoteReadError(RuntimeError):
    """Only fixed public error messages; never expose remote stderr or credentials."""


def codex_home():
    return Path(os.environ.get('CODEX_HOME') or str(Path.home()/'.codex')).expanduser()


def ssh_aliases(config_path=None):
    """Discover concrete aliases, including Include files; OpenSSH resolves their options."""
    root = Path(config_path) if config_path else Path.home()/'.ssh/config'
    aliases, visited = set(), set()

    def read(path, depth=0):
        path = Path(path).expanduser()
        if depth > 8 or len(visited) >= 64 or path in visited:
            return
        visited.add(path)
        try:
            if path.stat().st_size > 1024*1024:
                return
            lines = path.read_text(encoding='utf-8', errors='replace').splitlines()
        except OSError:
            return
        for line in lines:
            try:
                parts = shlex.split(line, comments=True)
            except ValueError:
                continue
            if not parts:
                continue
            if '=' in parts[0]:
                key, value = parts[0].split('=', 1)
                parts = [key, value, *parts[1:]]
            if len(parts) > 1 and parts[1] == '=':
                parts.pop(1)
            if parts[0].lower() == 'host':
                aliases.update(a for a in parts[1:] if re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}', a))
            elif parts[0].lower() == 'include':
                for pattern in parts[1:]:
                    target = Path(pattern).expanduser()
                    if not target.is_absolute():
                        target = root.parent/target
                    for included in sorted(glob.glob(str(target)))[:64]:
                        read(included, depth+1)
    read(root)
    return sorted(aliases)[:100]


def discover_hosts(state_path=None, config_path=None):
    # Standard SSH configuration is the portable interface. Desktop state is optional metadata.
    found = {alias: {'hostId': 'ssh:'+alias, 'alias': alias, 'name': alias, 'discoveredBy': 'ssh'}
             for alias in ssh_aliases(config_path)}
    path = Path(state_path) if state_path else codex_home()/'.codex-global-state.json'
    try:
        state = read_json(path, {}) if path.stat().st_size <= 16*1024*1024 else {}
    except OSError:
        state = {}
    if not isinstance(state, dict):
        state = {}
    rows = state.get('codex-managed-remote-connections', [])
    if not isinstance(rows, list):
        rows = []
    for row in rows[:50]:
        if not isinstance(row, dict):
            continue
        alias, host_id = row.get('alias'), row.get('hostId')
        # Never interpret persisted strings as flags, commands, or wildcards.
        if not isinstance(alias, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}', alias):
            continue
        if not isinstance(host_id, str) or not host_id.startswith('remote-ssh-') or len(host_id) > 300:
            continue
        found[alias] = {'hostId': 'ssh:'+alias, 'alias': alias, 'name': str(row.get('displayName') or alias)[:100],
                        'discoveredBy': 'codex'}
    return sorted(found.values(), key=lambda h: (h['discoveredBy'] != 'codex', h['alias']))[:100]


def reader_program():
    # Reuse exactly the tested parser; only standard-library Python runs remotely.
    header = ('import hashlib,json,re,os,time,io,sqlite3,sys\nfrom contextlib import closing\nfrom pathlib import Path\n'
              'from datetime import datetime,timedelta,timezone\n'
              f"SESSION_SOURCES={SESSION_SOURCES!r}\nMAX_FILE=67108864\nMAX_COMPLETE_FILE=268435456\n"
              'MAX_LINE=2097152\nMAX_COMPLETE_LINE=33554432\nMAX_TEXT=16000\nMAX_MESSAGES=400\nMAX_MEMENTO=67108864\n')
    functions = [trae_home, traex_home, session_signals.opening_origin, session_signals.session_signals, compact_item,
                 session_parser.clean_text, session_parser.content_text, session_parser.add_links,
                 session_parser.cursor_timestamp, session_parser.cursor_text, session_parser.cursor_workspace,
                 session_parser.records, session_parser.transcript_records, session_parser.parse_session,
                 cursor_files, cursor_session, desktop_roots, desktop_stamp, desktop_workspace,
                 desktop_session, collect_desktop, collect_sessions]
    footer = ("\nimport sys\ntry:\n result=collect_sessions(json.load(sys.stdin))\n"
              " print('TIDE_REMOTE_V1 '+json.dumps(result,ensure_ascii=False))\n"
              "except Exception:\n print('TIDE_REMOTE_V1 '+json.dumps({'error':'reader_failed'}))\n")
    return (header+inspect.getsource(snapshots)+'\n'+f'\nSNAPSHOT_FORMAT={SNAPSHOT_FORMAT!r}\n\n'
            +'\n\n'.join(inspect.getsource(f) for f in functions)+'\ndesktop_roots=trae_desktop_roots\n'+footer)


def remote_stdin(known, limit, source='Codex'):
    packed = base64.b64encode(zlib.compress(reader_program().encode('utf-8'), 9))
    request = json.dumps({'known': known, 'limit': limit, 'source': source}).encode('utf-8')
    return packed + b'\n' + request + b'\n'


def ssh_arguments(alias):
    if not isinstance(alias, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}', alias):
        raise ValueError('Invalid SSH alias')
    # Keep argv tiny (<1 KiB) so Windows CreateProcessW (32 KiB) and .cmd shims (8 KiB)
    # never overflow; the compressed reader program arrives on line 1 of stdin.
    payload = 'exec python3 -c '+shlex.quote(
        'import base64,sys,zlib;'
        'exec(zlib.decompress(base64.b64decode(sys.stdin.readline())),{"__name__":"__main__"})'
    )
    # Match Desktop's login-shell environment; retain the user's SSH config/agent/proxy.
    wrapper = ('TIDE_READER_PAYLOAD="$1"; export TIDE_READER_PAYLOAD; '
               'case "${SHELL##*/}" in '
               'csh|tcsh) exec "$SHELL" -i -c '\
               +shlex.quote('set loginsh=1; if ( -r /etc/csh.login ) source /etc/csh.login; if ( -r ~/.login ) source ~/.login; exec /bin/sh -c "$TIDE_READER_PAYLOAD"')+' ;; '
               'nu) exec "$SHELL" -l -i -c '+shlex.quote('exec /bin/sh -c $env.TIDE_READER_PAYLOAD')+' ;; '
               '*) exec "${SHELL:-/bin/sh}" -l -i -c '+shlex.quote('exec /bin/sh -c "$TIDE_READER_PAYLOAD"')+' ;; esac')
    command = 'sh -c '+shlex.quote(wrapper)+' sh '+shlex.quote(payload)
    return ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10',
            '-o', 'ConnectionAttempts=1', '-o', 'ServerAliveInterval=5',
            '-o', 'ServerAliveCountMax=2', alias, command]


def fetch_remote(host, known, limit, source='Codex'):
    with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
        try:
            process = subprocess.Popen(ssh_arguments(host['alias']), stdin=subprocess.PIPE,
                                       stdout=stdout, stderr=stderr, start_new_session=(os.name != 'nt'))
        except FileNotFoundError as error:
            raise RemoteReadError('OpenSSH client (ssh) was not found in PATH') from error
        try:
            process.communicate(remote_stdin(known, limit, source), timeout=25)
        except BaseException:
            if process.poll() is None:
                if os.name != 'nt':
                    os.killpg(process.pid, signal.SIGKILL)
                else:
                    process.kill()
                process.wait()
            raise
        if process.returncode:
            stderr.seek(0)
            error = stderr.read(16384).decode(errors='replace').lower()
            if 'timed out' in error:
                raise RemoteReadError('SSH connection timed out')
            if 'host key verification failed' in error:
                raise RemoteReadError('The SSH host key is unverified or changed. Check the connection in your terminal')
            if 'permission denied' in error or 'authentication' in error:
                raise RemoteReadError('Non-interactive SSH authentication failed. Check your key or SSH agent')
            raise RemoteReadError('SSH connection failed. Verify this alias works in your terminal')
        if stdout.tell() > MAX_WIRE:
            raise RemoteReadError('The remote response exceeded the read limit')
        stdout.seek(0)
        # Not splitlines(): JSON with ensure_ascii=False keeps U+2028/U+0085 raw inside strings.
        lines = stdout.read(MAX_WIRE+1).decode('utf-8', errors='replace').split('\n')
        for line in reversed(lines):
            if line.startswith('TIDE_REMOTE_V1 '):
                result = json.loads(line[len('TIDE_REMOTE_V1 '):])
                if result.get('version') != 1:
                    raise RemoteReadError('Remote Python or session directories are unavailable')
                return result
        raise RemoteReadError('The remote host returned invalid session results')


def qualify(item, host):
    result = copy.deepcopy(item)
    source = result.get('source', 'Codex')
    result['id'] = 'session-'+hashlib.sha256((host['hostId']+':'+source+':'+result['sessionId']).encode()).hexdigest()[:24]
    result.update(hostId=host['hostId'], hostName=host['name'], remote=True)
    result['projectKey'] = host['hostId']+'::'+(result.get('projectKey') or result.get('cwd', ''))
    result['project'] = host['name']+' · '+result.get('project', '未标记项目')
    return result


def current(entry):
    """Negative parses must also be retried after a reader compatibility update."""
    item = entry.get('item')
    return entry.get('format') == SNAPSHOT_FORMAT if item is None else item.get('format') == SNAPSHOT_FORMAT


def sync_key(host_id, source='Codex'):
    # Codex keeps its pre-Cursor key so existing caches and backoff state stay valid.
    return host_id if source == 'Codex' else host_id+'|'+source


class RemoteSessionStore:
    def __init__(self, directory, fetcher=fetch_remote, discover=discover_hosts, clock=time.time):
        self.directory = Path(directory)/'remote-sessions'
        self.fetcher, self.discover, self.clock = fetcher, discover, clock
        self.lock = threading.Lock()
        self.caches, self.status, self.running, self.next_try, self.failures = {}, {}, set(), {}, {}
        self.errors = {}
        self.closed = False

    def cache_path(self, host_id, source='Codex'):
        return self.directory/(hashlib.sha256(sync_key(host_id, source).encode()).hexdigest()[:24]+'.json')

    def _cache(self, host_id, source='Codex'):
        key = sync_key(host_id, source)
        if key not in self.caches:
            path = self.cache_path(host_id, source)
            try:
                data = read_json(path, {}) if path.stat().st_size <= 32*1024*1024 else {}
            except OSError:
                data = {}
            self.caches[key] = data if isinstance(data, dict) and data.get('version') in READABLE_CACHE_VERSIONS else {}
        return self.caches[key]

    def snapshot(self, settings, limit=120):
        # No network waits on request or recommendation threads, including on first use.
        hosts = self.discover()
        selected = set(settings.get('remoteHosts', []))
        known_aliases = {h['alias'] for h in hosts}
        hosts += [{'hostId': 'ssh:'+alias, 'alias': alias, 'name': alias, 'discoveredBy': 'manual'}
                  for alias in sorted(selected-known_aliases)]
        items, providers = [], []
        with self.lock:
            for host in hosts:
                for source in REMOTE_SOURCES:
                    self._host_snapshot(host, source, settings, selected, limit, items, providers)
        return {'items': items, 'providers': providers}

    def _host_snapshot(self, host, source, settings, selected, limit, items, providers):
        hid, key = host['hostId'], sync_key(host['hostId'], source)
        enabled = settings.get('remoteSessions') and source in settings.get('sources', [])
        active = bool(enabled and host['alias'] in selected)
        cache = self._cache(hid, source)
        age = self.clock()-cache.get('syncedAt', 0)
        usable = cache.get('entries', {}) if active and 0 <= age <= MAX_CACHE_AGE else {}
        if not isinstance(usable, dict):
            usable = {}
        from tide.sessions.session_scope import excluded_project
        loaded = 0
        for entry in usable.values():
            if isinstance(entry, dict) and isinstance(entry.get('item'), dict):
                item = qualify(entry['item'], host)
                if excluded_project(item, settings):
                    continue
                items.append(item)
                loaded += 1
        needs_refresh = (
            not cache
            or cache.get('version') != PARSED_CACHE_VERSION
            or age < 0
            or age >= REFRESH_SECONDS
            or any(isinstance(e, dict) and not current(e) for e in usable.values())
        )
        if active and needs_refresh and not self.closed and key not in self.running and self.clock() >= self.next_try.get(key, 0):
            self.running.add(key)
            threading.Thread(target=self._sync, args=(host, min(120, max(1, limit)), source), daemon=True).start()
        state = 'disabled' if not active else 'syncing' if key in self.running else self.status.get(key, 'cached' if loaded else 'idle')
        providers.append({'source': source, 'hostId': hid, 'hostName': host['name'], 'alias': host['alias'],
            'discoveredBy': host.get('discoveredBy', 'ssh'), 'remote': True,
            'found': cache.get('found', 0), 'scanned': cache.get('scanned', 0), 'loaded': loaded,
            'errors': 1 if state == 'error' else cache.get('errors', 0), 'exists': bool(cache),
            'missing': bool(cache.get('missing')),
            'historyCoverage':cache.get('historyCoverage'),
            'status': state, 'stale': bool(loaded and (state == 'error' or age > REFRESH_SECONDS)),
            'syncedAt': cache.get('syncedAt', 0),
            'message': self.errors.get(key, 'Remote source unavailable')+'; continuing with cached and local sources' if state == 'error' else ''})

    def _sync(self, host, limit, source='Codex'):
        hid, key = host['hostId'], sync_key(host['hostId'], source)
        try:
            with activity(self.directory.parent):
                with self.lock:
                    old = copy.deepcopy(self._cache(hid, source).get('entries', {}))
                known = {name: entry['signature'] for name, entry in old.items() if current(entry)}
                result = self.fetcher(host, known, limit, source)
                manifest = result['manifest']
                if not isinstance(manifest, list) or len(manifest) > 120:
                    raise ValueError('invalid manifest')
                names = {row['name']: row['signature'] for row in manifest}
                entries = {name: entry for name, entry in old.items() if name in names}
                for row in result['changed']:
                    name, item = row['name'], row['item']
                    if name not in names or row['signature'] != names[name]:
                        raise ValueError('invalid file signature')
                    if item is not None and (not isinstance(item, dict) or item.get('source') != source
                            or not isinstance(item.get('sessionId'), str) or not isinstance(item.get('messages'), list)):
                        raise ValueError('invalid session')
                    entries[name] = {'signature': row['signature'], 'item': item, 'format': SNAPSHOT_FORMAT}
                titles = result.get('titles', {})
                for entry in entries.values():
                    if entry['item'] and entry['item']['sessionId'] in titles:
                        entry['item']['title'] = str(titles[entry['item']['sessionId']])[:160]
                data = {'version': PARSED_CACHE_VERSION, 'entries': entries, 'syncedAt': self.clock(),
                        'found': result['found'], 'scanned': len(manifest), 'errors': result.get('errors', 0),
                        'missing': bool(result.get('missing')), 'historyCoverage':result.get('historyCoverage')}
                with file_lock(self.directory, '.remote.lock'):
                    write_json(self.cache_path(hid, source), data)
                with self.lock:
                    self.caches[key] = data
                    self.status[key] = 'ready'
                    self.failures[key] = 0
                    pending = any(sig != entries.get(name, {}).get('signature') or not current(entries[name])
                                  for name, sig in names.items())
                    self.next_try[key] = self.clock()+(15 if pending else REFRESH_SECONDS)
        except Exception as error:
            with self.lock:
                self.status[key] = 'error'
                self.errors[key] = str(error) if isinstance(error, RemoteReadError) else 'Remote read timed out' if isinstance(error, (TimeoutError, subprocess.TimeoutExpired)) else 'Remote read failed'
                self.failures[key] = self.failures.get(key, 0)+1
                self.next_try[key] = self.clock()+min(900, 60*2**min(self.failures[key]-1, 4))
        finally:
            with self.lock:
                self.running.discard(key)

    def close(self):
        with self.lock:
            self.closed = True
