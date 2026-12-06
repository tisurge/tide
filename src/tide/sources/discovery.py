"""Small public RSS corpus, cached locally. No personal queries sent to publishers."""
import socket
import threading
import uuid
from urllib.error import HTTPError, URLError
import time
from http.client import IncompleteRead
from itertools import zip_longest
from urllib.request import Request, urlopen
from tide.core.settings import LockBusyError, SettingsStore, file_lock, read_json, write_json
from tide.core.language import LanguageStore
from tide.sources.catalog import editorial_feeds, FEEDS, CONNECTION_FEEDS, TITLE_ONLY_FEEDS, CATALOG_VERSION, WORK_CATEGORIES, WORK_AREAS, feed_limit, feed_scope, connection_only, has_external_link, is_research, cross_disciplinary
from tide.sources.feed_parser import plain, FeedTreeBuilder, parse_feed


# Slow sources finish in the background; readers may use the previous day's result.
LOAD_SECONDS = 25
REFRESH_SECONDS = 24 * 3600
RETRY_COOLDOWN = 15 * 60
LEASE_SECONDS = 15 * 60
RETRY_DELAYS = (2, 4)

ARXIV = {'lock': threading.Lock(), 'last': 0.0}
ARXIV_GAP = 3.1


def arxiv_turn(sleep=time.sleep):
    """Hold the process-wide arXiv slot: waits until ARXIV_GAP after the previous request."""
    ARXIV['lock'].acquire()
    try:
        sleep(max(0, ARXIV['last']+ARXIV_GAP-time.monotonic()))
    except BaseException:
        ARXIV['lock'].release()
        raise


def arxiv_done():
    ARXIV['last'] = time.monotonic()
    ARXIV['lock'].release()


def retry_after(value):
    from datetime import timezone
    from email.utils import parsedate_to_datetime
    try:
        if value.isdigit():
            return int(value)
        dt = parsedate_to_datetime(value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return max(0, dt.timestamp() - time.time())
    except (TypeError, ValueError, OverflowError, AttributeError):
        return 0


class DiscoveryStore:
    def __init__(self, directory, fetcher=None, sites=None, request=None, skills=None):
        self.directory = directory
        self.request = request or {}
        self.path = directory/'discoveries.json'
        self.fetcher = fetcher or self.fetch
        if sites is None:
            from tide.sources.site_mining import SiteStore
            sites = SiteStore(directory)
        self.sites = sites
        self.skills = skills

    @property
    def has_skills(self):
        return self.skills is not None

    def search_skills(self, product, **kwargs):
        if self.skills is None:
            return {'items': [], 'queries': [], 'errors': [], 'stale': False}
        return self.skills.search(product, **kwargs)

    def feeds(self):
        """Curated defaults plus feeds the user explicitly enabled."""
        try: mined = self.sites.feeds() if self.sites else []
        except Exception: mined = []
        cfg = SettingsStore(self.directory).get()
        language = LanguageStore(self.directory).resolve(self.request, cfg, observe=False)['language']
        if not cfg['siteMining']: mined=[]
        # Mentioning a website is not a request to subscribe to all its posts.
        # Keep discovered sites available in source management without growing
        # the automatic supply beyond the curated catalog.
        from tide.sources.site_mining import feed_id
        enabled = {feed_id(domain) for domain, preference in cfg['sourcePreferences'].items() if preference == 'enabled'}
        mined = [f for f in mined if f[0] in enabled]
        return [f for f in [*editorial_feeds(language), *mined] if f[0] not in cfg['disabledFeeds']]

    @staticmethod
    def fetch(feed):
        if feed[0].startswith('site-'):
            # Discovered from session links: only public, globally routable HTTPS with pinned DNS.
            from tide.sources.site_mining import fetch_public
            return parse_feed(fetch_public(feed[3])[2], feed)
        request = Request(feed[3], headers={
            'User-Agent': 'Tide/0.5 (local personal inspiration reader)',
            'Accept-Encoding': 'gzip, deflate, identity',
        })
        if feed[0].startswith('arxiv'):
            arxiv_turn()
        try:
            with urlopen(request, timeout=12) as response:
                encoding = (response.headers.get('Content-Encoding') or '').strip().lower()
                data = response.read(2*1024*1024+1)
        finally:
            if feed[0].startswith('arxiv'): arxiv_done()
        if len(data) > 2*1024*1024:
            raise ValueError('Feed too large')
        if data and (encoding in ('gzip', 'x-gzip', 'deflate') or data[:2] == b'\x1f\x8b'):
            import zlib
            wbits = 16 + zlib.MAX_WBITS if ('gzip' in encoding or data[:2] == b'\x1f\x8b') else -zlib.MAX_WBITS
            inflater = zlib.decompressobj(wbits)
            try:
                data = inflater.decompress(data, 2*1024*1024+1)
            except zlib.error:
                if encoding == 'deflate':
                    inflater = zlib.decompressobj()
                    data = inflater.decompress(data, 2*1024*1024+1)
                else:
                    raise
            if len(data) > 2*1024*1024 or inflater.unconsumed_tail:
                raise ValueError('Feed too large')
        return parse_feed(data, feed)

    def _cache(self):
        cache = read_json(self.path, {})
        if cache.get('catalogVersion') == CATALOG_VERSION and isinstance(cache.get('sources'), dict):
            return cache
        # Retain recognizable articles on upgrade while scheduling a fresh fetch.
        rows = [m for m in cache.get('items', []) if m.get('feedId')]
        states = {}
        if rows:
            try:
                fetched = cache.get('fetchedAtEpoch') or self.path.stat().st_mtime
            except FileNotFoundError:
                fetched = 0
            for item in rows:
                state = states.setdefault(item['feedId'], {'updatedAt': fetched, 'count': 0})
                state['count'] += 1
        return {'catalogVersion': CATALOG_VERSION, 'sources': states, 'items': rows}

    def _view(self, cache, feeds):
        now = time.time()
        counts, errors, usable_ids = {}, [], set()
        stale = False
        for key, name, *_ in feeds:
            state = cache['sources'].get(key, {})
            has_previous = state.get('updatedAt', 0) > now - 7 * 86400 and bool(state.get('count'))
            if has_previous:
                usable_ids.add(key)
            error = state.get('error')
            if state.get('token'):
                error = 'refresh in progress' if state.get('leaseUntil', 0) > now else 'refresh interrupted'
            if error:
                errors.append(name + ': ' + error + ('; using previous entries' if has_previous else ''))
                stale = stale or has_previous
            if has_previous and now - state['updatedAt'] >= REFRESH_SECONDS:
                stale = True
            counts[key] = -1 if error else (state['count'] if has_previous else 0)
        by_feed = {key: [] for key in counts if key in usable_ids}
        for material in cache['items']:
            if material.get('feedId') in by_feed:
                by_feed[material['feedId']].append(material)
        items = {}
        for group in zip_longest(*by_feed.values()):
            for material in group:
                if material is not None:
                    items.setdefault(material['id'], material)
        merged_items = list(items.values())
        if self.skills is not None:
            from tide.sources.provenance import merge_materials
            merged_items = merge_materials([*merged_items, *self.skills.cached().get('items', [])])
        return {'catalogVersion': CATALOG_VERSION, 'feedIds': list(counts), 'feedCounts': counts,
                'items': merged_items, 'errors': errors, 'stale': stale,
                'checkedAt': cache.get('checkedAt', 0), 'fetchedAtEpoch': cache.get('fetchedAtEpoch', 0)}

    def cached(self):
        return self._view(self._cache(), self.feeds())

    def _stopped(self):
        try:
            from tide.core.providers import STOP
            return STOP.is_set()
        except Exception:
            return False

    def _release_leases(self, keys, token):
        if not keys or not self.directory.exists():
            return
        try:
            with file_lock(self.directory, '.discovery.lock'):
                cache = self._cache()
                changed = False
                for key in keys:
                    state = cache['sources'].get(key, {})
                    if state.get('token') != token:
                        continue
                    state.pop('token', None)
                    state.pop('leaseUntil', None)
                    changed = True
                if changed:
                    write_json(self.path, cache)
        except (LockBusyError, OSError):
            pass

    def _release_lease(self, key, token):
        self._release_leases((key,), token)

    def _refresh(self, feed, token):
        key = feed[0]
        cooldown = RETRY_COOLDOWN
        found, error = [], 'cancelled'
        for attempt in range(len(RETRY_DELAYS) + 1):
            if self._stopped():
                self._release_lease(key, token)
                return
            try:
                found = self.fetcher(feed)[:feed_limit(feed)]
                error = '' if found else 'no usable recent excerpts'
                if not found:
                    cooldown = max(cooldown, 6 * 3600)
                break
            except Exception as exc:
                found = []
                reason = exc.reason if isinstance(exc, URLError) else exc
                retry = (isinstance(reason, (TimeoutError, ConnectionError, IncompleteRead))
                         or isinstance(reason, socket.gaierror) and reason.errno == socket.EAI_AGAIN)
                error = 'response timed out' if isinstance(reason, TimeoutError) else 'temporarily unavailable'
                if isinstance(exc, HTTPError):
                    retry = exc.code in (408, 500, 502, 503, 504)
                    if exc.code in (403, 404, 410):
                        cooldown = max(cooldown, 24 * 3600)
                    if exc.headers and exc.headers.get('Retry-After'):
                        cooldown = max(cooldown, retry_after(exc.headers['Retry-After']))
                        retry = False
                if not retry or attempt == len(RETRY_DELAYS):
                    break
                try:
                    from tide.core.providers import STOP
                    if STOP.wait(RETRY_DELAYS[attempt]):
                        self._release_lease(key, token)
                        return
                except Exception:
                    time.sleep(RETRY_DELAYS[attempt])
                if self._cache()['sources'].get(key, {}).get('token') != token:
                    return
        if self._stopped() and not found:
            self._release_lease(key, token)
            return
        if not self.directory.exists():
            return
        try:
            with file_lock(self.directory, '.discovery.lock'):
                cache = self._cache()
                state = cache['sources'].get(key, {})
                # Cache clearing, disabling the source, or a newer worker supersedes this request.
                if state.get('token') != token:
                    return
                state.pop('token')
                state.pop('leaseUntil')
                now = time.time()
                state.update(error=error, nextCheck=now + (cooldown if error else REFRESH_SECONDS))
                if found:
                    state.update(updatedAt=now, count=len(found))
                    cache['items'] = [m for m in cache['items'] if m.get('feedId') != key]
                    cache['items'].extend({**m, 'feedId': key} for m in found)
                    cache['fetchedAtEpoch'] = now
                write_json(self.path, cache)
        except (LockBusyError, OSError):
            return

    def load(self, wait_seconds=None):
        feeds = self.feeds()
        if self._stopped():
            return self._view(self._cache(), feeds)
        active = {f[0] for f in feeds}
        catalog = {f[0] for f in FEEDS}
        token = uuid.uuid4().hex
        with file_lock(self.directory, '.discovery.lock'):
            cache = self._cache()
            states = cache['sources']
            now = time.time()
            disabled = set(SettingsStore(self.directory).get()['disabledFeeds'])
            remove = {key for key in states if key in disabled or (key not in catalog and key not in active)}
            for key in remove:
                del states[key]
            if remove:
                cache['items'] = [m for m in cache['items'] if m.get('feedId') not in remove]
            due = []
            for feed in feeds:
                state = states.setdefault(feed[0], {})
                if max(state.get('leaseUntil', 0), state.get('nextCheck', 0)) <= now:
                    state.update(token=token, leaseUntil=now + LEASE_SECONDS)
                    due.append(feed)
            if due or remove:
                cache['checkedAt'] = now
                write_json(self.path, cache)
        if due:
            slots = threading.Semaphore(12)
            done = threading.Condition()
            remaining = [len(due)]
            def run_one(feed):
                with slots:
                    try:
                        self._refresh(feed, token)
                    finally:
                        with done:
                            remaining[0] -= 1
                            if remaining[0] <= 0:
                                done.notify_all()
            for idx, feed in enumerate(due):
                threading.Thread(target=run_one, args=(feed,), name=f'tide-feed-{idx}', daemon=True).start()
            budget = LOAD_SECONDS if wait_seconds is None else wait_seconds
            if budget > 0:
                deadline = time.monotonic() + budget
                stopped_early = False
                with done:
                    while remaining[0] > 0:
                        if self._stopped():
                            stopped_early = True
                            break
                        left = deadline - time.monotonic()
                        if left <= 0:
                            break
                        done.wait(min(left, 0.2))
                if stopped_early or self._stopped():
                    self._release_leases([f[0] for f in due], token)
            cache = self._cache()
        return self._view(cache, feeds)
