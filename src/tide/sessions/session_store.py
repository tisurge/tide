"""Shared read-only session collection, independent of the web server."""
import threading
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from tide.sessions.session_parser import parse_session, records
from tide.sessions.remote_reader import cursor_files, cursor_session
from tide.sessions.remote_sessions import codex_home
from tide.core.clients import traex_home
from tide.sessions.session_evidence import session_user_chars
from tide.core.settings import read_json, write_json

ROOTS = {"Trae": None, "TraeX": traex_home()/'sessions', "Codex": codex_home() / 'sessions',
         "Claude Code": Path(os.environ.get('CLAUDE_CONFIG_DIR', Path.home()/'.claude')).expanduser()/'projects',
         "Cursor": Path(os.environ.get('CURSOR_CONFIG_DIR', Path.home()/'.cursor')).expanduser()/'projects'}


def session_files(source, root):
    if source == "Cursor":
        yield from cursor_files(root)
        return
    root = Path(root)
    if not root.is_dir():
        return
    for directory, dirs, names in os.walk(root, followlinks=False):
        dirs[:] = [d for d in dirs if d != "subagents" and not (Path(directory) / d).is_symlink()]
        for name in names:
            if name.endswith(".jsonl") and not name.startswith("agent-"):
                yield Path(directory) / name


class SessionStore:
    def __init__(self, roots=None, remote=None, settings=None, directory=None, accept=None):
        self.roots = ROOTS if roots is None else roots
        self.remote, self.settings = remote, settings
        self.cache = {}
        self.workspaces = {}
        self._title_cache = {}
        self.details = {}
        self.files = {}
        self.changing_ids = set()
        self.lock = threading.Lock()
        self.context = None
        self.exclusions = None
        self.accept = accept
        self.context_directory = directory

    def local_reviews(self, directory, now=None):
        return {}  # Compatibility for older read-only clients; no operation extraction.

    def _read_titles(self, source, root):
        index_path = Path(root).parent / 'session_index.jsonl'
        try:
            st = index_path.stat()
            sig = (st.st_mtime_ns, st.st_size)
        except OSError:
            return {}
        cached = self._title_cache.get((source, str(index_path)))
        if cached is not None and cached[0] == sig:
            return cached[1]
        found = {}
        try:
            with index_path.open("rb") as f:
                for row in records(f, {"skipped": 0, "limited": False}):
                    if row.get("id") and row.get("thread_name"):
                        found[row["id"]] = row["thread_name"]
        except OSError:
            return {}
        self._title_cache[(source, str(index_path))] = (sig, found)
        return found

    def scan(self, limit):
        cfg = self.settings.get() if self.settings else None
        denied = set()
        from tide.sessions.session_scope import visible_in_settings
        def permitted(item):
            if self.accept is not None and not self.accept(item): return False
            return cfg is None or visible_in_settings(item, cfg)
        with self.lock:
            exclusions = tuple(cfg['excludedProjects']) if cfg else ()
            if self.exclusions != exclusions or self.accept is not None:
                # A rejected transcript was never archived. Re-evaluate it when
                # its permission changes even if the underlying file is unchanged.
                self.cache = {path: entry for path, entry in self.cache.items()
                              if entry[2].get('reason') != 'excluded'}
                self.exclusions = exclusions
            titles = {}
            for source in ('Codex', 'TraeX'):
                if source not in self.roots or (cfg is not None and source not in cfg['sources']):
                    continue
                for tid, name in self._read_titles(source, self.roots[source]).items():
                    titles[(source, tid)] = name
            items, providers = [], []
            paths_in_scan = set()
            self.details, self.files, self.changing_ids = {}, {}, set()
            from tide.sessions.session_context import ConcurrentSessionChange
            for source, root in self.roots.items():
                if cfg is not None and source not in cfg['sources']:
                    providers.append({'source':source,'found':0,'scanned':0,'loaded':0,'errors':0,'exists':False,'status':'disabled'})
                    continue
                if source == 'Trae':
                    from tide.sessions.trae_sessions import collect_desktop
                    desktop, provider = collect_desktop(limit, [root] if root is not None else None)
                    accepted_desktop = []
                    for item in desktop:
                        if not permitted(item):
                            continue
                        item['userChars'] = session_user_chars(item)
                        accepted_desktop.append(item)
                    if accepted_desktop and self.context is None and self.context_directory is not None:
                        from tide.sessions.session_context import SessionContext
                        self.context = SessionContext(self.context_directory)
                    if accepted_desktop and self.context:
                        accepted_desktop = self.context.ingest_many(accepted_desktop)
                    for item in accepted_desktop:
                        self.details[item['id']] = item
                        items.append({k:v for k,v in item.items() if k not in ('messages','links')})
                    providers.append({**provider, 'loaded':len(accepted_desktop)})
                    continue
                files, errors, imported_count = [], 0, 0
                empty_or_unsupported, excluded = 0, 0
                try:
                    root_resolved = Path(root).resolve()
                    for path in session_files(source, root):
                        try:
                            if path.is_symlink() or not path.resolve().is_relative_to(root_resolved):
                                continue
                            stat = path.stat()
                            files.append((stat.st_mtime_ns, stat.st_size, path))
                        except FileNotFoundError:
                            continue
                        except OSError:
                            errors += 1
                except OSError:
                    errors += 1
                files.sort(reverse=True)
                want_complete = bool(self.context is not None or self.context_directory is not None)
                scan_cap = min(len(files), max(limit * 4, limit + 100))
                scanned_count = 0
                for mtime, size, path in files[:scan_cap]:
                    if imported_count >= limit:
                        break
                    scanned_count += 1
                    paths_in_scan.add(path)
                    signature = (mtime, size)
                    cache_sig = (mtime, size, want_complete)
                    try:
                        diagnostic = {}
                        def accept(item):
                            ok = permitted(item)
                            if not ok:
                                diagnostic.update(reason='excluded', sessionId=item.get('sessionId'))
                            return ok
                        cached = self.cache.get(path)
                        if cached and cached[0] == cache_sig:
                            item = cached[1]
                            diagnostic = dict(cached[2])
                        else:
                            if self.context is None and self.context_directory is not None:
                                from tide.sessions.session_context import SessionContext
                                self.context = SessionContext(self.context_directory)
                            stamp = datetime.fromtimestamp(mtime / 1e9, timezone.utc).isoformat()
                            def parse():
                                with path.open("rb") as f:
                                    if source == "Cursor":
                                        return cursor_session(f, path.relative_to(root), stamp, self.workspaces,
                                                              complete=self.context is not None)
                                    return parse_session(f, source, str(path), stamp, complete=self.context is not None,
                                                         diagnostics=diagnostic)
                            item = self.context.read(path, signature, parse, accept) if self.context else parse()
                            if item:
                                item["userChars"] = session_user_chars(item)
                            self.cache[path] = (cache_sig, item, diagnostic)
                        if item and not permitted(item):
                            denied.add((source, str(item.get('sessionId'))))
                            excluded += 1
                            continue
                        if item is None:
                            if diagnostic.get('reason') in ('excluded', 'internal'):
                                denied.add((source, str(diagnostic.get('sessionId'))))
                            excluded += diagnostic.get('reason') in ('excluded', 'internal')
                            empty_or_unsupported += diagnostic.get('reason') not in ('excluded', 'internal')
                        if item:
                            item = dict(item)
                            if (source, item["sessionId"]) in titles:
                                item["title"] = str(titles[(source, item["sessionId"])])[:160]
                            self.details[item["id"]] = item
                            self.files[item["id"]] = (path, signature)
                            items.append({k: v for k, v in item.items() if k not in ('messages', 'links')})
                            imported_count += 1
                    except FileNotFoundError:
                        continue
                    except ConcurrentSessionChange:
                        self.cache.pop(path, None)
                        try:
                            live = parse()
                        except (OSError, ValueError, TypeError):
                            live = None
                        if live and permitted(live):
                            from tide.sessions.session_context import identify
                            live = identify({**dict(live), "updated": datetime.now(timezone.utc).isoformat()})
                            if (source, live["sessionId"]) in titles:
                                live["title"] = str(titles[(source, live["sessionId"])])[:160]
                            self.details[live["id"]] = live
                            self.files[live["id"]] = (path, signature)
                            self.changing_ids.add(live["id"])
                            items.append({k: v for k, v in live.items() if k not in ('messages', 'links')})
                            imported_count += 1
                    except (OSError, ValueError, TypeError):
                        errors += 1
                providers.append({"source": source, "found": len(files), "scanned": scanned_count,
                                  "loaded": imported_count, "errors": errors, "exists": root.exists(),
                                  "emptyOrUnsupported": empty_or_unsupported, "excluded": excluded})
            self.cache = {p: c for p, c in self.cache.items() if p in paths_in_scan}
            if self.remote and self.settings and self.roots:
                try:
                    remote_cfg=self.settings.get()
                    remote_cfg={**remote_cfg,'sources':[s for s in remote_cfg['sources'] if s in self.roots]}
                    remote = self.remote.snapshot(remote_cfg, 120)
                    remote_accepted = []
                    for item in remote['items']:
                        if not permitted(item): continue
                        remote_accepted.append(item)
                    if remote_accepted and self.context is None and self.context_directory is not None:
                        from tide.sessions.session_context import SessionContext
                        self.context = SessionContext(self.context_directory)
                    if remote_accepted and self.context:
                        remote_accepted = self.context.ingest_many(remote_accepted)
                    for item in remote_accepted:
                        self.details[item['id']] = item
                        items.append({k: v for k, v in item.items() if k not in ('messages', 'links', 'review')})
                    providers.extend(remote['providers'])
                except Exception:
                    # Optional remote discovery must never break local recommendations.
                    providers.append({'source': 'Codex', 'remote': True, 'hostName': '远程来源',
                                      'status': 'error', 'found': 0, 'scanned': 0, 'loaded': 0,
                                      'errors': 1, 'exists': False, 'message': 'Remote sources are unavailable; continuing with local sources'})
            # Summary discovery happens only during authorized history scans,
            # never on the warm delivery path. Keep the raw archive untouched.
            from tide.sessions.session_memory import attach, missing_sources
            from tide.sessions.session_context import identify
            memory_roots = {k:v for k,v in self.roots.items() if cfg is None or k in cfg['sources']}
            extra = [s for s in missing_sources(memory_roots, list(self.details.values()), limit)
                     if (s['source'], str(s['sessionId'])) not in denied and permitted(s)]
            candidates = [s if s.get('contextVersion') else identify(s) for s in [*self.details.values(), *extra]]
            enriched = attach(candidates, memory_roots)
            extra_ids = {s['id'] for s in extra}
            enriched = [s for s in enriched if s['id'] not in extra_ids or s.get('memoryInputs')]
            extra_enriched = [s for s in enriched if s['id'] in extra_ids]
            if extra_enriched and self.context is None and self.context_directory is not None:
                from tide.sessions.session_context import SessionContext
                self.context = SessionContext(self.context_directory)
            if extra_enriched and self.context:
                self.context.ingest_many(extra_enriched)
            for s in extra_enriched:
                items.append({k:v for k,v in s.items() if k not in ('messages', 'links', 'memoryInputs')})
            unique = {item["id"]: item for item in reversed(items)}
            self.details = {s['id']: s for s in enriched}
            if self.context:
                self.context.save_memory_inputs(enriched)
            return {"sessions": sorted(unique.values(), key=lambda x: x["updated"], reverse=True), "providers": providers,
                    "syncedAt": datetime.now(timezone.utc).isoformat(), "limit": limit}
