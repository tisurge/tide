"""Optional source images. Independent of recommendation generation and model calls."""
import html
import ipaddress
import threading
import time
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError
from tide.core.settings import file_lock, read_json, write_json

PUBLISHERS = {'rss.arxiv.org', 'arxiv.org', 'github.blog', 'www.nasa.gov', 'nasa.gov',
              'www.themarginalian.org', 'themarginalian.org', 'godotengine.org',
              'www.smashingmagazine.com', 'smashingmagazine.com', 'hackaday.com',
              'arstechnica.com', 'www.arstechnica.com', 'www.atlasobscura.com', 'atlasobscura.com',
              'vllm.ai', 'developer.nvidia.com', 'simonwillison.net', 'www.seangoedecke.com', 'lucumr.pocoo.org',
              'martinfowler.com', 'arize.com', 'opentelemetry.io', 'tech.meituan.com'}
_ALL_PUBLISHERS = None


def _known_publishers():
    global _ALL_PUBLISHERS
    if _ALL_PUBLISHERS is None:
        hosts = set(PUBLISHERS)
        try:
            from tide.sources.catalog import FEEDS
            for feed in FEEDS:
                host = (urlsplit(feed[3]).hostname or '').lower()
                if host:
                    hosts.add(host)
                    hosts.add(host.removeprefix('www.'))
        except Exception:
            pass
        _ALL_PUBLISHERS = frozenset(hosts)
    return _ALL_PUBLISHERS


def image_url(value, base=''):
    """Remote HTTPS images only; never load local resources or credentialed URLs."""
    if not isinstance(value, str) or not value.strip() or len(value) > 2000:
        return ''
    try:
        value = urljoin(base, html.unescape(value.strip()))
        u = urlsplit(value)
        host = (u.hostname or '').lower()
        if u.scheme != 'https' or not host or u.username or u.password or u.port not in (None, 443):
            return ''
        if '.' not in host or host.endswith(('.local', '.localhost', '.internal', '.test')):
            return ''
        try:
            if not ipaddress.ip_address(host).is_global: return ''
        except ValueError:
            pass
        return value
    except ValueError:
        return ''


class ImageMetadata(HTMLParser):
    def __init__(self, base):
        super().__init__(convert_charrefs=True)
        self.base, self.meta, self.inline = base, {}, []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'meta':
            key = (attrs.get('property') or attrs.get('name') or '').lower()
            if key in ('og:image', 'og:image:secure_url', 'twitter:image', 'twitter:image:src'):
                url = image_url(attrs.get('content'), self.base)
                if url: self.meta.setdefault(key, url)
        elif tag == 'img':
            for key in ('width', 'height'):
                dimension = (attrs.get(key) or '').replace('px', '')
                if dimension.isdigit() and int(dimension) < 80: return
            url = image_url(attrs.get('src') or attrs.get('data-src'), self.base)
            if url: self.inline.append(url)

    def pick(self, inline=False):
        return next((self.meta[k] for k in ('og:image:secure_url', 'og:image', 'twitter:image', 'twitter:image:src') if k in self.meta),
                    self.inline[0] if inline and self.inline else '')


def feed_image(entry, base):
    # media:content, media:thumbnail, RSS enclosure, or the first usable content image.
    for node in entry.iter():
        kind = node.tag.rsplit('}', 1)[-1]
        if kind == 'thumbnail' or (kind in ('content', 'enclosure') and (node.get('medium') == 'image' or node.get('type', '').startswith('image/'))):
            url = image_url(node.get('url'), base)
            if url: return url
    parser = ImageMetadata(base)
    for node in entry:
        if node.tag.rsplit('}', 1)[-1] in ('encoded', 'description', 'summary', 'content'):
            parser.feed(node.text or '')
    return parser.pick(inline=True)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def fetch_cover(url):
    """Fetch only known publishers, at most 256 KiB and 3 seconds of page metadata."""
    from urllib.parse import quote
    import zlib
    deadline = time.monotonic()+3
    opener = build_opener(NoRedirect)
    for _ in range(3):
        try:
            parsed = urlsplit(url)
            host = (parsed.hostname or '').lower()
            if host not in _known_publishers() or not image_url(url): return ''
            req_path = quote(parsed.path or '/', safe="/:@!$&'()*+,;=-._~%")
            if parsed.query:
                req_path += '?' + quote(parsed.query, safe="=&/:@!$'()*+,;-._~%?")
            req_url = f'https://{host}{req_path}'
            request = Request(req_url, headers={'User-Agent':'Tide/0.6 (source preview)', 'Accept':'text/html', 'Accept-Encoding':'gzip, identity'})
            with opener.open(request, timeout=max(.1, deadline-time.monotonic())) as response:
                if response.headers.get_content_type() not in ('text/html', 'application/xhtml+xml'): return ''
                encoding = (response.headers.get('Content-Encoding') or '').strip().lower()
                chunks, size = [], 0
                while size < 256*1024 and time.monotonic() < deadline:
                    block = response.read1(min(8192, 256*1024-size))
                    if not block: break
                    chunks.append(block); size += len(block)
                raw = b''.join(chunks)
                if raw and ('gzip' in encoding or raw[:2] == b'\x1f\x8b'):
                    try:
                        raw = zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(raw, 256*1024)
                    except zlib.error:
                        return ''
                parser = ImageMetadata(url)
                parser.feed(raw.decode('utf-8', errors='replace'))
                return parser.pick()  # Do not mistake arbitrary logos/avatars for article covers.
        except HTTPError as error:
            if error.code not in (301, 302, 303, 307, 308) or time.monotonic() >= deadline: return ''
            url = urljoin(url, error.headers.get('Location', ''))
        except (OSError, ValueError):
            return ''
    return ''


class PreviewStore:
    def __init__(self, directory, fetcher=None):
        self.path = directory/'source-images.json'
        self.cache = read_json(self.path, {})
        self.lock = threading.Lock()
        self.slots = threading.BoundedSemaphore(2)
        self.inflight = set()
        self.fetcher = fetcher or fetch_cover

    def get(self, refs):
        references = [r for r in refs if not r.get('seed') and r.get('url')]
        for ref in references:
            url = image_url(ref.get('imageUrl'), ref['url'])
            if url: return {'image':{'url':url, 'source':ref.get('source',''), 'sourceUrl':ref['url']}, 'pending':False}
        if not references: return {'image':None, 'pending':False}
        ref = references[0]  # One article per card at most; optional, never crawl all citations.
        key = ref['url']
        try:
            host = (urlsplit(key).hostname or '').lower()
        except ValueError:
            return {'image': None, 'pending': False}
        if host not in _known_publishers() or not image_url(key): return {'image':None, 'pending':False}
        with self.lock:
            entry = self.cache.get(key)
            if entry and time.time()-entry.get('at', 0) < (7*86400 if entry.get('image') else 3600):
                return {'image':entry.get('image'), 'pending':False}
            if key in self.inflight or not self.slots.acquire(blocking=False): return {'image':None, 'pending':True}
            self.inflight.add(key)
        try:
            try: url = image_url(self.fetcher(key), key)
            except Exception: url = ''  # Optional image failure never breaks a card.
            image = {'url':url, 'source':ref.get('source',''), 'sourceUrl':key} if url else None
            with self.lock:
                self.cache[key] = {'at':time.time(), 'image':image}
                self.cache = dict(sorted(self.cache.items(), key=lambda kv:kv[1].get('at', 0), reverse=True)[:300])
                try:
                    with file_lock(self.path.parent, '.' + self.path.name + '.lock'):
                        disk = read_json(self.path, {})
                        if isinstance(disk, dict):
                            disk.update(self.cache)
                            self.cache = dict(sorted(disk.items(), key=lambda kv:kv[1].get('at', 0), reverse=True)[:300])
                        write_json(self.path, self.cache)
                except OSError: pass
            return {'image':image, 'pending':False}
        finally:
            with self.lock: self.inflight.discard(key)
            self.slots.release()
