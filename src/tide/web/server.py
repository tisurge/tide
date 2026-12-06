"""Loopback application server with explicit model and public-feed integrations."""
import argparse
import errno
from http.client import HTTPConnection, HTTPException
import hashlib
import io
import json
import threading
import signal
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from tide.core.providers import stop_models
from tide.web.actions import WebActions, BusyConfiguration
from tide.core.feed_request import ReceiptConflict
from tide.core.settings import read_json, write_json, file_lock, ConfigConflict
from tide import __version__
from tide.sessions.session_parser import parse_session, clean_text, MAX_TEXT, MAX_MESSAGES
from tide.sessions.session_store import SessionStore

from tide.core.cache_control import activity, paused

APP = Path(__file__).resolve().parent/'static'
MAX_IMPORT = 16 * 1024 * 1024
# Two CLI-sized JSON inputs (context and materials), plus request selectors.
MAX_FEED_REQUEST = 2 * 256 * 1024 + 32000
STATIC = {"i18n.js", "i18n.css", "messages-en.json","index.html", "styles.css", "aggregation.css", "sessions.css", "app.js", "feed-data.js", "ui.js", "sessions.js"}
STATIC.update({"disclosure.css", "inspirations.js", "inspirations.css", "setup.js", "setup.css", "dashboard.html", "dashboard.js", "dashboard.css", "pipeline-dashboard.js", "run-flow.js", "carbon-rack.css"})
# How often the background loop reads what happened after a card was handed off.
ENGAGEMENT_MINUTES = 5




_runtime = None
_runtime_lock = threading.Lock()
_RUNTIME_NAMES = {'RECOMMENDATIONS':'recommendations', 'APPLICATION':'application', 'REMOTE':'remote',
                  'STORE':'sessions', 'PREVIEWS':'previews', 'SITES':'sites', 'STATS':'stats'}

def default_runtime():
    global _runtime
    with _runtime_lock:
        if _runtime is None:
            from tide.web.web_runtime import WebRuntime
            _runtime = WebRuntime()
        return _runtime


def __getattr__(name):
    if name in _RUNTIME_NAMES: return getattr(default_runtime(), _RUNTIME_NAMES[name])
    raise AttributeError(name)


def service(name):
    # Existing integrations may override the old named services. New servers use
    # an explicit runtime attached to the HTTP server.
    return globals().get(name) if name in globals() else getattr(default_runtime(), _RUNTIME_NAMES[name])


def generate_from_history(automatic=False, request=None):
    app = service('APPLICATION')
    if automatic: app.automatic_refill(request or {})
    else: app.refill(request or {})
    return service('RECOMMENDATIONS').public(request)


def background(stop):
    return default_runtime().background(stop)


def sync_cache_epoch():
    return default_runtime().sync_cache_epoch()

class CompatibilityRuntime:
    """Adapt legacy library service overrides without global instances in production."""
    def __getattr__(self, name):
        reverse = {value:key for key,value in _RUNTIME_NAMES.items()}
        if name in reverse: return service(reverse[name])
        if name == 'generate_from_history': return generate_from_history
        from tide.web.web_runtime import WebRuntime
        method = getattr(WebRuntime, name)
        return method.__get__(self, type(self))


class Handler(BaseHTTPRequestHandler):
    @property
    def services(self):
        bound = getattr(self.server, 'runtime', None)
        if bound is not None: return bound
        return CompatibilityRuntime()

    def sync_services(self):
        bound = getattr(self.server, 'runtime', None)
        return bound.sync_cache_epoch() if bound is not None else sync_cache_epoch()

    def log_message(self, *_):
        pass  # Do not log private titles, requests, or transcripts.

    def send(self, status, data, mime="application/json; charset=utf-8", localize=True):
        if localize and isinstance(data,(dict,list)):
            from tide.app.localization import diagnostics
            try: data=diagnostics(data,getattr(self,'response_language',None) or self.services.application.language({'locale':self.headers.get('X-Tide-Locale') or self.headers.get('Accept-Language')})['language'])
            except (ValueError,OSError):pass
        body = json.dumps(data, ensure_ascii=False).encode() if isinstance(data, (dict, list)) else data
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: https:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def allowed(self, api=False):
        hosts = {
            f"127.0.0.1:{self.server.server_port}",
            f"localhost:{self.server.server_port}",
            f"[::1]:{self.server.server_port}",
        }
        host = self.headers.get("Host")
        origin = self.headers.get("Origin")
        if host not in hosts or (origin and origin != "http://" + host) or self.headers.get("Sec-Fetch-Site") == "cross-site":
            self.send(403, {"error": 'Only local same-origin requests are allowed'})
            return False
        if api and self.headers.get("X-Tide-Local") != "1":
            self.send(403, {"error": 'Missing the local request header'})
            return False
        return True

    def stream_inspirations(self):
        self.send_response(200)
        self.send_header('Content-Type', 'application/x-ndjson; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Connection', 'close')
        self.end_headers()
        self.close_connection = True
        self.connection.settimeout(15)
        revision = -1  # Always deliver a snapshot on connect/reconnect; no missing cards.
        deadline = time.monotonic()+30
        try:
            while time.monotonic() < deadline:
                previous = revision
                revision, state = self.services.recommendations.wait_for_change(revision, timeout=10, request={'locale':self.headers.get('X-Tide-Locale') or self.headers.get('Accept-Language')})
                if revision != previous:
                    from tide.app.localization import diagnostics
                    lang = self.services.application.language({'locale':self.headers.get('X-Tide-Locale') or self.headers.get('Accept-Language')})['language']
                    payload = json.dumps(diagnostics(state, lang), ensure_ascii=False)
                else:
                    payload = ''
                self.wfile.write((payload+'\n').encode())
                self.wfile.flush()
        except (OSError, TimeoutError):
            pass  # A disconnected reader never cancels the shared generation job.

    def do_GET(self):
        # Streaming waits indefinitely; its projection reads the ledger under its own lock.
        path = urlsplit(self.path).path
        if not path.startswith('/api/') or path == '/api/inspirations/stream':return self.handle_get()
        try:
            with activity(self.services.recommendations.directory):
                self.sync_services()
                return self.handle_get()
        except ValueError as error:return self.send(409, {'error':str(error)})

    def handle_get(self):
        url = urlsplit(self.path)
        if not self.allowed(url.path.startswith("/api/")):
            return
        if url.path == "/api/instance":
            return self.send(200, instance_identity(self.services.recommendations.directory))
        if url.path == "/api/cache":
            return self.send(200, self.services.application.cache_preview())
        if url.path == "/api/diagnostics":
            from tide.app.diagnostics import support_report
            app = self.services.application
            return self.send(200, support_report(app.directory, app.feed.directory), localize=False)
        if url.path == "/api/config":
            from tide.sessions.user_understanding import interest_mixer
            settings = self.services.recommendations.settings.get()
            return self.send(200, {
                'settings': settings,
                'interestMixer': interest_mixer(self.services.recommendations.directory, settings['recommendationPreferences']),
                'language': self.services.application.language({'locale':self.headers.get('X-Tide-Locale') or self.headers.get('Accept-Language')}),
            })
        if url.path == "/api/preferences":
            from tide.sessions.user_understanding import interest_mixer
            settings = self.services.recommendations.settings.get()
            return self.send(200, {
                **interest_mixer(self.services.recommendations.directory, settings['recommendationPreferences']),
                'revision': settings['revision'],
            })
        if url.path == "/api/setup":
            return self.send(200, self.services.setup_state())
        if url.path == '/api/sources':
            return self.send(200, self.services.sources_state())
        if url.path == "/api/inspirations/image":
            topic_id = parse_qs(url.query).get('id', [''])[0]
            refs = self.services.recommendations.card_refs(topic_id)
            if refs is None:
                return self.send(404, {'error': 'This topic does not exist.'})
            # Network work happens outside the recommendation lock and generation pipeline.
            return self.send(200, self.services.previews.get(refs))
        if url.path == "/api/inspirations/stream":
            return self.stream_inspirations()
        if url.path == "/api/inspirations":
            return self.send(200, self.services.recommendations.public({'locale':self.headers.get('X-Tide-Locale') or self.headers.get('Accept-Language')}))
        if url.path == "/api/sessions":
            try:
                limit = min(120, max(1, int(parse_qs(url.query).get("limit", [24])[0])))
            except ValueError:
                return self.send(400, {"error": "Invalid count"})
            scanned = {'sessions':[], 'providers':[]} if paused(self.services.recommendations.directory) else self.services.sessions.scan(limit)
            self.services.observe_engagement()
            return self.send(200, scanned)
        if url.path.startswith("/api/sessions/"):
            from urllib.parse import unquote
            sid = unquote(url.path.rsplit("/", 1)[-1]).split('#', 1)[0]
            if not paused(self.services.recommendations.directory) and sid not in self.services.sessions.details:
                self.services.sessions.scan(120)
            with self.services.sessions.lock:
                item = self.services.sessions.details.get(sid)
            from tide.sessions.session_scope import visible_in_settings
            if item and visible_in_settings(item, self.services.application.settings.get()):
                return self.send(200, item)
            return self.send(404, {"error": 'This session is not indexed. Refresh the list.'})
        filename = "dashboard.html" if url.path in ("/dashboard", "/dashboard/") else url.path.lstrip("/") or "index.html"
        if filename not in STATIC:
            return self.send(404, {"error": "Not found"})
        types = {".html": "text/html", ".css": "text/css", ".js": "text/javascript", ".json": "application/json"}
        try:
            self.send(200, (Path(__file__).resolve().parents[1]/'app/messages-en.json' if filename == 'messages-en.json' else APP/filename).read_bytes(), types[Path(filename).suffix] + "; charset=utf-8")
        except OSError:
            self.send(404, {"error": "Not found"})

    def do_POST(self):
        from tide.core.settings import LockBusyError
        path = urlsplit(self.path).path
        if path == '/api/cache/clear':
            if not self.allowed(True):return
            try:
                length=int(self.headers.get('Content-Length',0))
                if not 0 < length <= 1024:raise ValueError('Invalid confirmation body.')
                body=json.loads(self.rfile.read(length))
                if not isinstance(body,dict):raise ValueError('Invalid confirmation body.')
                result=self.services.application.clear_cache(body.get('confirmation'), body.get('groups'))
                self.sync_services()
                return self.send(200,result)
            except (ValueError,OSError) as error:return self.send(409,{'error':str(error)})
        try:
            with activity(self.services.recommendations.directory):
                self.sync_services()
                return self.handle_post()
        except LockBusyError as error:return self.send(409,{'code':'busy','error':str(error)})
        except ValueError as error:return self.send(409,{'error':str(error)})

    def handle_post(self):
        from tide.core.settings import LockBusyError
        if not self.allowed(True):
            return
        path = urlsplit(self.path).path
        if path in ('/api/settings', '/api/config'):
            try:
                length = int(self.headers.get('Content-Length', 0))
                if not 0 < length <= 32000:
                    raise ValueError('Settings payload is too large.')
                body = json.loads(self.rfile.read(length))
                if not isinstance(body, dict):
                    raise ValueError('Invalid settings.')
                return self.send(200, WebActions(self.services).configure(body))
            except (BusyConfiguration, LockBusyError) as error:
                return self.send(409, {'error':str(error)})
            except ConfigConflict as error:
                return self.send(409, {'error': str(error), 'settings': self.services.recommendations.settings.get()})
            except (ValueError, TypeError) as error:
                return self.send(400, {'error': str(error)})
            except OSError:
                return self.send(500, {'error': 'Settings could not be written to the local directory.'})
        if path == '/api/preferences':
            try:
                length = int(self.headers.get('Content-Length', 0))
                if not 0 < length <= 4096:
                    raise ValueError('Invalid recommendation preferences.')
                body = json.loads(self.rfile.read(length))
                if not isinstance(body, dict):
                    raise ValueError('Invalid recommendation preferences.')
                return self.send(200, WebActions(self.services).set_preference(body))
            except LockBusyError as error:
                return self.send(409, {'code': 'busy', 'error': str(error)})
            except ConfigConflict as error:
                return self.send(409, {'error': str(error), 'settings': self.services.recommendations.settings.get()})
            except (ValueError, TypeError) as error:
                return self.send(400, {'error': str(error)})
            except OSError:
                return self.send(500, {'error': 'Settings could not be written to the local directory.'})
        if path == '/api/sources/discovered':
            try:
                length = int(self.headers.get('Content-Length', 0))
                if length > 2000:
                    return self.send(413, {'error': 'Source payload is too large.'})
                body = json.loads(self.rfile.read(length)) if 0 < length <= 2000 else None
                if not isinstance(body, dict) or not isinstance(body.get('domain'), str):
                    raise ValueError('Invalid source operation.')
                self.services.sites.update(body['domain'], body.get('action'))
                return self.send(200, {**self.services.sources_state(),'settings':self.services.recommendations.settings.get()})
            except LockBusyError as error:
                return self.send(409, {'code': 'busy', 'error': str(error)})
            except ValueError as error:
                return self.send(400, {'error': str(error)})
            except OSError:
                return self.send(500, {'error': 'Source settings could not be written to the local directory.'})
        if path.startswith('/api/feed/'):
            return self.handle_feed()
        if path.startswith("/api/inspirations/"):
            return self.handle_inspiration()
        if path != "/api/import":
            return self.send(404, {"error": "Not found"})
        try:
            length = int(self.headers.get("Content-Length", 0))
        except ValueError:
            length = 0
        if not 0 < length <= MAX_IMPORT:
            return self.send(413, {"error": 'Choose a JSONL file no larger than 16 MB'})
        data = self.rfile.read(length)
        item = parse_session(io.BytesIO(data), fallback_id=hashlib.sha256(data).hexdigest())
        if not item:
            return self.send(422, {"error": 'No Codex, Claude Code, Cursor or TraeX text messages were recognized. Use paste import for other formats'})
        self.send(200, item)

    def handle_feed(self):
        from tide.core.settings import LockBusyError
        path = urlsplit(self.path).path
        try:
            length = int(self.headers.get('Content-Length',0))
            if not 0 < length <= MAX_FEED_REQUEST: raise ValueError('The request is empty or too large.')
            body = json.loads(self.rfile.read(length))
            if not isinstance(body,dict): raise ValueError('The request must be a JSON object.')
            raw = body.get('request',{})
            if isinstance(raw,dict):
                raw={**raw,'locale':self.headers.get('X-Tide-Locale') or self.headers.get('Accept-Language')}
                self.response_language=self.services.application.language(raw,observe=False)['language']
            if path == '/api/feed/doctor':
                from tide.app.diagnostics import doctor
                connect = body.get('connect', False)
                if type(connect) is not bool: raise ValueError('connect must be a boolean')
                app = self.services.application
                return self.send(200, doctor(app.directory, app.feed.directory, connect=connect))
            if path == '/api/feed/recommend':
                return self.send(200, self.services.application.recommend(
                    raw, body.get('requestId'), body.get('refill', True),
                    channel=body.get('channel', 'skill')))
            if path == '/api/feed/spawn-worker':
                from tide.core.job_registry import launch_worker
                from tide.core.processes import alive
                command, job_id = body.get('command'), body.get('jobId')
                if command not in ('_worker', '_todo-worker') or not isinstance(job_id, str) or not job_id:
                    raise ValueError('Invalid worker launch request.')
                state = self.services.application.feed.state()
                group = 'todoJobs' if command == '_todo-worker' else 'jobs'
                target = next((j for j in state.get(group, {}).values()
                               if isinstance(j, dict) and j.get('id') == job_id and j.get('status') in ('queued', 'running')), None)
                if target is None:
                    raise ValueError('Worker claim not found.')
                if target.get('status') == 'running' and target.get('pid') and alive(target.get('pid')):
                    return self.send(200, {'pid': target['pid'], 'reused': True})
                child = launch_worker(
                    self.services.application.feed, command, job_id,
                    allow_delegate=False, extra_env=body.get('env'),
                )
                return self.send(200, {'pid': child.pid})
            if path == '/api/feed/pipeline':
                return self.send(200, self.services.application.pipeline(body), localize=False)
            if path == '/api/feed/jobs':
                return self.send(200, self.services.application.jobs(body.get('limit',100)))
            if path == '/api/feed/jobs/cancel':
                return self.send(200, self.services.application.cancel_job(body.get('id')))
            if path == '/api/feed/history':
                return self.send(200, self.services.application.history(body.get('limit',100)))
            if path == '/api/feed/status':
                return self.send(200, self.services.application.status(raw, channel=body.get('channel', 'skill')))
            if path == '/api/feed/refill':
                return self.send(202, self.services.application.refill(raw, channel=body.get('channel', 'skill')))
            if path == '/api/feed/get':
                channel = 'web' if body.get('channel') is None else body.get('channel')
                return self.send(200, self.services.application.get(body.get('id',''), channel=channel))
            if path == '/api/feed/handoff':
                channel = 'web' if body.get('channel') is None else body.get('channel')
                return self.send(200, self.services.application.handoff(body.get('id',''), channel=channel))
            if path == '/api/feed/start':
                channel = 'web' if body.get('channel') is None else body.get('channel')
                return self.send(200, self.services.application.start(body.get('id',''), channel=channel))
            if path == '/api/feed/feedback':
                return self.send(200, self.services.application.feedback(body.get('id',''),body.get('value'),body.get('until')))
            if path == '/api/feed/todos':
                return self.send(200, self.services.application.todo_listing(raw, body.get('includeClosed',False)))
            self.send(404, {'error':'Not found'})
        except ReceiptConflict as error:
            return self.send(409, {'code':'receipt_conflict','error':str(error)})
        except LockBusyError as error:
            return self.send(409, {'code':'busy','error':str(error)})
        except (ValueError, TypeError, AttributeError) as error:
            self.send(400, {'error':str(error)})
        except OSError:
            self.send(500, {'error':'The local record operation failed. Existing data is preserved.'})

    def handle_inspiration(self):
        from tide.core.settings import LockBusyError
        path = urlsplit(self.path).path
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 0 < length <= 512 * 1024:
                return self.send(413, {"error": 'Source material is too large. Select fewer items or shorten the imported text.'})
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError('Invalid request.')
            status, result = WebActions(self.services).inspiration(
                path.removeprefix('/api/inspirations/'), body,
                self.headers.get('X-Tide-Locale') or self.headers.get('Accept-Language'))
            return self.send(status, result)
        except LockBusyError as error:
            self.send(409, {"code": "busy", "error": str(error)})
        except ValueError as error:
            self.send(400, {"error": str(error) or 'Invalid request. Refresh and retry.'})
        except (TypeError, KeyError):
            self.send(400, {"error": 'The request is invalid or the selected session is stale. Refresh and retry.'})
        except OSError:
            self.send(500, {"error": 'Local data could not be saved. Check directory permissions and disk space.'})


def instance_identity(directory=None):
    return {'application':'tide', 'version':__version__,
            'dataId':hashlib.sha256(str(Path(directory or service('RECOMMENDATIONS').directory).resolve()).encode()).hexdigest()}


def matching_instance(port):
    if type(port) is not int or not 1 <= port <= 65535:
        return False
    connection = HTTPConnection('127.0.0.1', port, timeout=.5)
    try:
        connection.request('GET', '/api/instance', headers={'X-Tide-Local':'1'})
        response = connection.getresponse()
        return response.status == 200 and json.loads(response.read(4096)) == instance_identity()
    except (OSError, ValueError, HTTPException):
        return False
    finally:
        connection.close()


def bind_server(port, auto_port=False, runtime=None):
    """Reuse a matching app, or bind without disturbing whoever owns another port."""
    def bind():
        if auto_port:
            recorded = read_json(service('RECOMMENDATIONS').directory/'.web-server.json', {}).get('port')
            for candidate in dict.fromkeys((recorded, port)):
                if matching_instance(candidate):
                    return None, candidate
        try:
            server = ThreadingHTTPServer(('127.0.0.1', port), Handler)
        except OSError as error:
            if not auto_port or error.errno != errno.EADDRINUSE:
                raise
            server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        if runtime is not None: server.runtime = runtime
        if auto_port:
            try: write_json(service('RECOMMENDATIONS').directory/'.web-server.json', {'port':server.server_port})
            except Exception:
                server.server_close()
                raise
        return server, server.server_port
    if auto_port:
        with file_lock(service('RECOMMENDATIONS').directory, '.web-start.lock'):
            return bind()
    return bind()


def _open_browser_safe(address):
    import webbrowser
    try:
        webbrowser.open(address)
    except Exception:
        pass


def serve(port=4187, open_browser=False, auto_port=False):
    server, active_port = bind_server(port, auto_port)
    address = f'http://127.0.0.1:{active_port}/#discover'
    if server is None:
        print(f'Tide is already running: {address}', flush=True)
        if open_browser: _open_browser_safe(address)
        return
    if not any(name in globals() for name in _RUNTIME_NAMES): server.runtime = default_runtime()
    try:
        import os
        write_json(service('RECOMMENDATIONS').directory/'.web-server.json', {'port': active_port, 'pid': os.getpid()})
    except OSError:
        pass
    server.daemon_threads = True
    stop = threading.Event()
    if threading.current_thread() is threading.main_thread():
        def interrupt(*_):
            raise KeyboardInterrupt
        signal.signal(signal.SIGTERM, interrupt)
    worker = threading.Thread(target=background, args=(stop,), daemon=True)
    worker.start()
    print(f'Tide: {address}', flush=True)
    print(f"Data directory: {service('RECOMMENDATIONS').directory}\nPress Ctrl+C to stop the web server. Detached refill jobs continue running.", flush=True)
    if open_browser:
        threading.Timer(.4, _open_browser_safe, args=(address,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        service('REMOTE').close()
        stop_models()
        worker.join(timeout=1)
        time_limit = time.monotonic()+4
        while service('RECOMMENDATIONS').job['status'] == 'running' and time.monotonic()<time_limit:
            time.sleep(.1)
        server.server_close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=4187)
    args = parser.parse_args()
    serve(args.port)
