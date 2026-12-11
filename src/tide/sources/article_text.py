"""Bounded, cached public article excerpts; never claim full-text verification."""
import base64
import hashlib
import http.client
import ipaddress
import json
import socket
import ssl
import subprocess
import sys
import threading
import time
import zlib
from concurrent.futures import ThreadPoolExecutor, as_completed
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, unquote, urljoin, urlsplit
from urllib.request import getproxies, proxy_bypass, proxy_bypass_environment

# The bounded fetcher runs this file directly, including from standalone skills.
# It must not depend on the caller having installed Tide or set PYTHONPATH.
if __name__ == '__main__' and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tide.core.settings import file_lock, read_json, write_json

MAX_BYTES = 768 * 1024
MAX_TEXT = 10000
FETCH_VERSION = 7
FAILED_FETCH_DELAYS = (60, 300, 3600)
NETWORK_FAILURES = {
    'proxy_required': 'Public article DNS uses virtual proxy addresses, but no supported local HTTP proxy is configured. Configure the system HTTPS proxy and retry.',
    'proxy_unavailable': 'The configured proxy could not fetch public articles. Check the proxy settings and retry.',
    'proxy_unsupported': 'This proxy configuration is unsupported for public articles. Configure an HTTP CONNECT proxy for HTTPS destinations.',
    'network_unavailable': 'Could not reach public article servers. Check the network connection and retry.',
}


class ArticleNetworkError(RuntimeError):
    """An actionable transport failure, rather than a low-quality source."""
    def __init__(self, reason):
        self.reason = reason
        self.diagnostic = {'reason': reason}
        super().__init__(NETWORK_FAILURES[reason])


def _fake_address(address):
    """Recognize benchmark addresses used by local fake-IP DNS, including its IPv6 form."""
    value = ipaddress.ip_address(address)
    if isinstance(value, ipaddress.IPv6Address):
        if value.ipv4_mapped is not None:
            value = value.ipv4_mapped
        elif value in ipaddress.ip_network('::ffff:0:0:0/96'):
            value = ipaddress.IPv4Address(int(value) & 0xffffffff)
        else:
            return False
    return value in ipaddress.ip_network('198.18.0.0/15')


def _local_https_proxy(host):
    """Trust only an explicitly configured loopback HTTP CONNECT proxy.

    The configured proxy owns DNS resolution for fake-IP hosts. Never connect
    directly to a fake address or turn arbitrary private DNS into proxy access.
    """
    proxies = getproxies()
    # macOS's system bypass matcher resolves the hostname and matches fake IPs
    # against the VPN's 198.18/15 loop-prevention exclusion. That exclusion is
    # for transparent routing; it must not disable this explicit CONNECT path.
    # An explicit no_proxy environment setting still takes precedence.
    if proxy_bypass_environment(host, proxies):
        return None
    value = proxies.get('https', '')
    try:
        proxy = urlsplit(value if '://' in value else 'http://' + value)
        if (proxy.scheme != 'http' or proxy.username or proxy.password
                or proxy.path not in ('', '/') or proxy.query or proxy.fragment):
            return None
        address = ipaddress.ip_address(proxy.hostname or '')
        if not address.is_loopback:
            return None
        return str(address), proxy.port or 80
    except ValueError:
        return None


def _proxy_connection(host, proxy, timeout):
    connection = http.client.HTTPSConnection(
        proxy[0], proxy[1], timeout=timeout, context=ssl.create_default_context())
    # HTTPSConnection performs CONNECT before TLS and verifies the origin's
    # certificate/hostname, not the loopback proxy's certificate.
    connection.set_tunnel(host, 443)
    return connection


def _public_https_proxy(host):
    proxies = getproxies()
    value = proxies.get('https') or proxies.get('all')
    if not value or proxy_bypass_environment(host, proxies) or proxy_bypass(host):
        return None
    try:
        proxy = urlsplit(value if '://' in value else 'http://' + value)
        if (proxy.scheme != 'http' or not proxy.hostname or proxy.path not in ('', '/')
                or proxy.query or proxy.fragment):
            raise ValueError
        headers = {}
        if proxy.username is not None:
            auth = unquote(proxy.username) + ':' + unquote(proxy.password or '')
            headers['Proxy-Authorization'] = 'Basic ' + base64.b64encode(auth.encode()).decode('ascii')
        return proxy.hostname, proxy.port or 80, headers
    except ValueError:
        raise ArticleNetworkError('proxy_unsupported') from None


class ProxiedHTTPS(http.client.HTTPSConnection):
    """Tunnel to a checked IP while verifying TLS and sending Host for the origin."""
    def __init__(self, host, address, proxy, timeout):
        super().__init__(host, timeout=timeout, context=ssl.create_default_context())
        self.address = address
        self.proxy = proxy

    def connect(self):
        host, port, headers = self.proxy
        tunnel = http.client.HTTPConnection(host, port, timeout=self.timeout)
        target = f'[{self.address}]' if ':' in self.address else self.address
        tunnel.set_tunnel(target, 443, headers=headers)
        try:
            tunnel.connect()
            self.sock = self._context.wrap_socket(tunnel.sock, server_hostname=self.host)
        finally:
            tunnel.close()


def _https_url(value):
    if not isinstance(value, str) or len(value) > 2000:
        return ''
    if value.startswith('http://'):
        try:
            u = urlsplit(value)
            port = u.port
        except ValueError:
            return value
        if port in (None, 80):
            host = (u.hostname or '')
            if ':' in host and not (host.startswith('[') and host.endswith(']')):
                host = f'[{host}]'
            return 'https://' + host + (u.path or '') + ('?' + u.query if u.query else '')
    return value


def _ascii_target(u):
    path = quote(u.path or '/', safe="/:@!$&'()*+,;=-._~%")
    if u.query:
        path += '?' + quote(u.query, safe="=&/:@!$'()*+,;-._~%?")
    return path


def public_url(value):
    if not isinstance(value, str) or len(value) > 2000: return False
    try:
        u = urlsplit(value); host = (u.hostname or '').lower().rstrip('.')
        if u.scheme != 'https' or u.username or u.password or u.port not in (None,443): return False
        if '.' not in host or host.endswith(('.local','.localhost','.internal','.test')): return False
        try: return ipaddress.ip_address(host).is_global and not _fake_address(host)
        except ValueError: return True
    except ValueError: return False


class ArticleParser(HTMLParser):
    """Prefer article/main paragraphs; discard page chrome and executable data."""
    VOID = {'area','base','br','col','embed','hr','img','input','link','meta','param','source','track','wbr'}
    SKIP = {'script','style','nav','header','footer','aside','form','button','noscript','svg','template'}
    BLOCKS = {'p','h1','h2','h3','li','blockquote','pre','dd','figcaption'}
    FALLBACK_CONTAINERS = {'div','section'}
    CHROME_HINT = ('cookie','consent','subscribe','newsletter','sign in','log in','all rights reserved','privacy policy','terms of service')
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack=[]; self.blocks=[]; self.fallback_blocks=[]; self.meta_descriptions=[]
        self.current=None; self.json_ld=None; self.ld_texts=[]
        self.citation_title=''; self.og_title=''; self.h1_title=''; self.doc_title=''
        self._capture_title=None
    def handle_starttag(self,tag,attrs):
        attr_map = {k.lower(): (v or '') for k, v in attrs if k}
        if tag == 'meta':
            key = (attr_map.get('property') or attr_map.get('name') or '').lower()
            content = ' '.join(attr_map.get('content', '').split())
            if key in ('description', 'og:description', 'twitter:description') and len(content) >= 60:
                self.meta_descriptions.append(content)
            elif key == 'citation_title' and content and not self.citation_title:
                self.citation_title = content
            elif key in ('og:title', 'twitter:title') and content and not self.og_title:
                self.og_title = content
        if tag not in self.VOID: self.stack.append(tag)
        if tag == 'title' and not self.doc_title:
            self._capture_title = ('doc', [])
        elif tag == 'h1' and not self.h1_title and not any(t in self.SKIP for t in self.stack):
            cls = attr_map.get('class', '').lower()
            if 'title' in cls or 'main' in self.stack or 'article' in self.stack:
                self._capture_title = ('h1', [])
        if tag == 'script' and 'ld+json' in attr_map.get('type', '').lower():
            self.json_ld = []
            return
        if tag in self.BLOCKS:
            self.flush()
            if not any(t in self.SKIP for t in self.stack):
                level=2 if 'article' in self.stack else 1 if 'main' in self.stack else 0
                self.current=[level,[],False]
        elif tag in self.FALLBACK_CONTAINERS and self.current is None and not any(t in self.SKIP for t in self.stack):
            cls = (attr_map.get('class', '')+' '+attr_map.get('id', '')).lower()
            if not any(c in cls for c in ('nav','menu','footer','header','sidebar','comment','cookie','modal','banner')):
                level=2 if 'article' in self.stack else 1 if 'main' in self.stack else 0
                self.current=[level,[],True]
        elif tag=='br' and self.current: self.current[1].append(' ')
    def handle_endtag(self,tag):
        if self._capture_title is not None and ((tag == 'title' and self._capture_title[0] == 'doc') or (tag == 'h1' and self._capture_title[0] == 'h1')):
            kind, parts = self._capture_title
            self._capture_title = None
            cleaned = ' '.join(''.join(parts).split())
            if kind == 'doc' and cleaned:
                self.doc_title = cleaned
            elif kind == 'h1' and cleaned:
                self.h1_title = cleaned
        if tag == 'script' and self.json_ld is not None:
            raw = ''.join(self.json_ld).strip()
            self.json_ld = None
            if len(raw) <= 256*1024:
                try:
                    self._collect_ld(json.loads(raw))
                except ValueError:
                    pass
        if tag in self.BLOCKS or (tag in self.FALLBACK_CONTAINERS and self.current and self.current[2]):
            self.flush()
        if tag in self.stack:
            index=len(self.stack)-1-self.stack[::-1].index(tag)
            self.stack=self.stack[:index]
    def _collect_ld(self, node):
        if isinstance(node, list):
            for item in node[:12]: self._collect_ld(item)
        elif isinstance(node, dict):
            for field in ('articleBody', 'description'):
                val = node.get(field)
                if isinstance(val, str):
                    clean = ' '.join(val.split())
                    if len(clean) >= 80: self.ld_texts.append(clean)
            if isinstance(node.get('@graph'), list):
                self._collect_ld(node['@graph'])
    def handle_data(self,data):
        if self._capture_title is not None:
            self._capture_title[1].append(data)
        if self.json_ld is not None:
            self.json_ld.append(data)
            return
        if self.current and not any(t in self.SKIP for t in self.stack): self.current[1].append(data)
    def page_title(self):
        import re
        for raw in (self.citation_title, self.h1_title, self.og_title, self.doc_title):
            cleaned = ' '.join(str(raw or '').split())
            if not cleaned:
                continue
            cleaned = re.sub(r'^Title:\s*', '', cleaned, flags=re.I)
            cleaned = re.sub(r'^\[\d{4}\.\d{4,5}(?:v\d+)?\]\s*', '', cleaned)
            cleaned = cleaned.strip()
            if cleaned:
                return cleaned[:240]
        return ''
    def flush(self):
        if self.current:
            text=' '.join(''.join(self.current[1]).split())
            if len(text)>=35:
                if self.current[2]:
                    if len(text)>=80 and not any(h in text.lower() for h in self.CHROME_HINT):
                        self.fallback_blocks.append((self.current[0],text))
                else:
                    self.blocks.append((self.current[0],text))
        self.current=None
    def text(self):
        self.flush()
        # A tiny article wrapper is not enough to discard meaningful main/body text.
        level=next((level for level in (2,1) if sum(len(t) for n,t in self.blocks if n==level)>=400),0)
        chosen=list(dict.fromkeys(t for n,t in self.blocks if n>=level))
        result='\n\n'.join(chosen)
        if len(result)<400 and (self.fallback_blocks or self.ld_texts or self.meta_descriptions):
            fb_level=next((lv for lv in (2,1) if sum(len(t) for n,t in self.fallback_blocks if n==lv)>=400),0)
            extras=[*(t for n,t in self.fallback_blocks if n>=fb_level), *self.ld_texts, *self.meta_descriptions]
            merged=list(dict.fromkeys([*chosen, *extras]))
            result='\n\n'.join(merged)
        return result[:MAX_TEXT]


class PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self,host,address,timeout):
        super().__init__(host,timeout=timeout,context=ssl.create_default_context())
        self.address=address
    def connect(self):
        raw=socket.create_connection((self.address,443),timeout=self.timeout)
        try: self.sock=self._context.wrap_socket(raw,server_hostname=self.host)
        except Exception:
            raw.close();raise


def _github_raw_markdown_url(url):
    u = urlsplit(url)
    host = (u.hostname or '').lower().removeprefix('www.')
    if host != 'github.com':
        return ''
    parts = [p for p in u.path.split('/') if p]
    if len(parts) >= 5 and parts[2] == 'blob' and parts[-1].lower().endswith(('.md', '.mdx')):
        owner, repo, _, ref = parts[:4]
        rest = '/'.join(parts[4:])
        return f'https://raw.githubusercontent.com/{owner}/{repo}/{ref}/{rest}'
    if len(parts) >= 4 and parts[2] == 'tree':
        owner, repo, _, ref = parts[:4]
        rest = '/'.join(parts[4:])
        suffix = f'{rest}/README.md' if rest else 'README.md'
        return f'https://raw.githubusercontent.com/{owner}/{repo}/{ref}/{suffix}'
    if len(parts) == 2 and parts[0].lower() not in (
        'orgs', 'topics', 'trending', 'explore', 'blog', 'settings',
        'marketplace', 'sponsors', 'features', 'collections', 'events',
    ):
        return f'https://raw.githubusercontent.com/{parts[0]}/{parts[1]}/HEAD/README.md'
    return ''


def _strip_inline_html(value):
    import html
    import re
    if not isinstance(value, str) or not value:
        return ''
    cleaned = re.sub(r'<br\s*/?>|</p>|</li>|</blockquote>', '\n', value, flags=re.I)
    cleaned = re.sub(r'<[^>]+>', ' ', cleaned)
    cleaned = html.unescape(cleaned)
    lines = [' '.join(line.split()) for line in cleaned.splitlines()]
    return '\n'.join(line for line in lines if line)


def _community_json_target(url):
    import re
    from urllib.parse import parse_qs
    u = urlsplit(url)
    host = (u.hostname or '').lower().removeprefix('www.')
    if host in ('reddit.com', 'old.reddit.com', 'new.reddit.com', 'np.reddit.com'):
        m = re.match(r'^/r/([A-Za-z0-9_]+)/comments/([A-Za-z0-9]+)', u.path)
        if m:
            return ('reddit', f'https://www.reddit.com/r/{m.group(1)}/comments/{m.group(2)}.json?raw_json=1&limit=12')
    if host == 'news.ycombinator.com' and u.path.rstrip('/') == '/item':
        item_id = (parse_qs(u.query).get('id') or [''])[0]
        if item_id.isdigit():
            return ('hn', f'https://hn.algolia.com/api/v1/items/{item_id}')
    return ('', '')


def _extract_community_json(kind, decoded):
    try:
        payload = json.loads(decoded)
    except ValueError:
        return ''
    blocks = []
    if kind == 'reddit' and isinstance(payload, list) and payload:
        post_children = (((payload[0] if isinstance(payload[0], dict) else {}).get('data') or {}).get('children') or [])
        if post_children and isinstance(post_children[0], dict):
            pdata = post_children[0].get('data') or {}
            title = ' '.join(str(pdata.get('title') or '').split())
            sub = str(pdata.get('subreddit_name_prefixed') or '')
            selftext = _strip_inline_html(str(pdata.get('selftext') or ''))
            if title:
                blocks.append(f'{sub}: {title}' if sub else title)
            if selftext and selftext not in ('[removed]', '[deleted]'):
                blocks.append(selftext[:4500])
        if len(payload) > 1 and isinstance(payload[1], dict):
            for child in ((payload[1].get('data') or {}).get('children') or [])[:10]:
                if not isinstance(child, dict) or child.get('kind') != 't1':
                    continue
                cdata = child.get('data') or {}
                if str(cdata.get('author') or '') == 'AutoModerator':
                    continue
                body = _strip_inline_html(str(cdata.get('body') or ''))
                if len(body) >= 45 and body not in ('[removed]', '[deleted]'):
                    blocks.append(body[:1200])
    elif kind == 'hn' and isinstance(payload, dict):
        title = ' '.join(str(payload.get('title') or '').split())
        story_text = _strip_inline_html(str(payload.get('text') or ''))
        if title:
            blocks.append(title)
        if story_text:
            blocks.append(story_text[:4500])
        for child in (payload.get('children') or [])[:12]:
            if not isinstance(child, dict):
                continue
            cbody = _strip_inline_html(str(child.get('text') or ''))
            if len(cbody) >= 45:
                blocks.append(cbody[:1200])
    return '\n\n'.join(blocks)[:MAX_TEXT]


_BOT_SHELL_RE = (
    'just a moment', 'checking your browser', 'enable javascript and cookies to continue',
    'attention required! | cloudflare', 'verify you are human', 'access denied',
    'please enable js and disable any ad blocker',
)


def _interleave_ip_families(addresses):
    from itertools import zip_longest
    v4 = [a for a in addresses if ':' not in a]
    v6 = [a for a in addresses if ':' in a]
    return [a for pair in zip_longest(v4, v6) for a in pair if a]


def _decode_body(data, content_type_header):
    import re
    candidates = []
    m = re.search(r'charset\s*=\s*["\']?([A-Za-z0-9._-]+)', content_type_header or '', flags=re.I)
    if m:
        candidates.append(m.group(1).strip())
    head = data[:4096].decode('ascii', errors='ignore')
    meta_m = re.search(r'<meta[^>]+charset\s*=\s*["\']?([A-Za-z0-9._-]+)', head, flags=re.I)
    if meta_m:
        candidates.append(meta_m.group(1).strip())
    for enc in candidates:
        low = enc.lower()
        if low in ('gb2312', 'gbk', 'gb_2312', 'gb_2312-80'):
            enc = 'gb18030'
        try:
            return data.decode(enc)
        except (LookupError, UnicodeDecodeError):
            pass
    try:
        return data.decode('utf-8')
    except UnicodeDecodeError:
        for fallback in ('gb18030', 'latin-1'):
            try:
                return data.decode(fallback)
            except UnicodeDecodeError:
                pass
    return data.decode('utf-8', errors='replace')


def _http_fetch_once(url, deadline, *, failure_out=None, accept='text/html,application/xhtml+xml', allowed_types=('text/html', 'text/plain', 'application/xhtml+xml')):
    for _ in range(3):
        url = _https_url(url)
        if not public_url(url):
            return '', ''
        u = urlsplit(url)
        try:
            raw_addresses = list(dict.fromkeys(row[4][0] for row in socket.getaddrinfo(u.hostname, 443, type=socket.SOCK_STREAM)))
        except OSError:
            raise ArticleNetworkError('network_unavailable') from None
        if not raw_addresses:
            raise ArticleNetworkError('network_unavailable')
        fake_dns = all(_fake_address(a) for a in raw_addresses)
        if fake_dns:
            proxy = _local_https_proxy(u.hostname)
            if proxy is None:
                raise ArticleNetworkError('proxy_required')
        elif any(not ipaddress.ip_address(a).is_global or _fake_address(a) for a in raw_addresses):
            return '', ''
        else:
            proxy = _public_https_proxy(u.hostname)
        addresses = _interleave_ip_families(raw_addresses)
        response = None
        connection = None
        attempts = [None] if fake_dns else addresses[:3]
        for idx, addr in enumerate(attempts):
            timeout = max(.1, deadline - time.monotonic())
            if fake_dns:
                connection = _proxy_connection(u.hostname, proxy, timeout)
            elif proxy:
                connection = ProxiedHTTPS(u.hostname, addr, proxy, timeout)
            else:
                connection = PinnedHTTPS(u.hostname, addr, timeout)
            try:
                path = _ascii_target(u)
                connection.request('GET', path, headers={
                    'User-Agent': 'Tide/0.6 (public article excerpt)',
                    'Accept': accept,
                    'Accept-Encoding': 'gzip, deflate, identity',
                })
                response = connection.getresponse()
                if proxy and response.status == 407:
                    raise OSError('Proxy authentication required')
                break
            except (OSError, UnicodeError, http.client.HTTPException):
                connection.close()
                connection = None
                if idx + 1 >= len(attempts) or time.monotonic() >= deadline:
                    raise ArticleNetworkError('proxy_unavailable' if proxy else 'network_unavailable') from None
        if connection is None or response is None:
            return '', ''
        try:
            if response.status in (301, 302, 303, 307, 308):
                url = urljoin(url, response.getheader('Location', ''))
                continue
            if response.status != 200:
                if failure_out is not None:
                    failure_out.update(reason='http_status', status=response.status)
                return '', ''
            raw_ctype = response.getheader('Content-Type', '')
            ctype = raw_ctype.split(';')[0].strip().lower()
            if ctype not in allowed_types:
                if failure_out is not None:
                    failure_out.update(reason='unsupported_content')
                return '', ''
            encoding = response.getheader('Content-Encoding', 'identity').strip().lower()
            if encoding not in ('', 'identity', 'gzip', 'x-gzip', 'deflate'):
                return '', ''
            data = response.read(MAX_BYTES)
            if encoding in ('gzip', 'x-gzip', 'deflate') and data:
                inflater = zlib.decompressobj(16 + zlib.MAX_WBITS if 'gzip' in encoding else -zlib.MAX_WBITS)
                try:
                    data = inflater.decompress(data, MAX_BYTES)
                except zlib.error:
                    if encoding == 'deflate':
                        try:
                            data = zlib.decompressobj().decompress(data, MAX_BYTES)
                        except zlib.error:
                            return '', ''
                    else:
                        return '', ''
            return ctype, _decode_body(data, raw_ctype)
        except (OSError, http.client.HTTPException):
            raise ArticleNetworkError('network_unavailable') from None
        finally:
            connection.close()
    return '', ''


def read_page(url, timeout=5.5):
    """Run only inside the time-bounded child process. DNS answers are pinned."""
    import re
    deadline = time.monotonic() + max(1.0, float(timeout))
    original_url = url
    if not public_url(original_url):
        return {}
    comm_fallback = ''
    comm_kind, comm_url = _community_json_target(original_url)
    if comm_kind and comm_url:
        ctype, decoded = _http_fetch_once(
            comm_url, deadline,
            accept='application/json,text/plain',
            allowed_types=('application/json', 'text/plain'),
        )
        if decoded:
            extracted = _extract_community_json(comm_kind, decoded)
            if len(extracted) >= 300:
                return {'text': extracted, 'url': original_url, 'fetchedAt': time.time(), 'evidenceType': 'page-excerpt'}
            if len(extracted) >= 140:
                comm_fallback = extracted
    from tide.sources.source_identity import arxiv_abs_url
    original_target = arxiv_abs_url(original_url) or original_url
    raw_md = _github_raw_markdown_url(original_url)
    if raw_md:
        candidates = [raw_md]
        if raw_md.endswith('/HEAD/README.md'):
            candidates.append(raw_md[:-9] + 'readme.md')
        for md_url in candidates:
            ctype, decoded = _http_fetch_once(
                md_url, deadline,
                accept='text/plain,text/markdown,text/html,application/xhtml+xml',
                allowed_types=('text/plain', 'text/markdown', 'text/html', 'application/xhtml+xml'),
            )
            if decoded and ctype in ('text/plain', 'text/markdown'):
                text = '\n'.join(line.rstrip() for line in decoded.splitlines()).strip()[:MAX_TEXT]
                if len(text) >= 200:
                    return {'text': text, 'url': original_url, 'fetchedAt': time.time(), 'evidenceType': 'page-excerpt'}
    failure = {}
    ctype, decoded = _http_fetch_once(original_target, deadline, failure_out=failure,
                                      allowed_types=('text/html', 'application/xhtml+xml'))
    if not decoded:
        if comm_fallback:
            return {'text': comm_fallback, 'url': original_url, 'fetchedAt': time.time(), 'evidenceType': 'page-excerpt'}
        return {'failure': failure} if failure else {}
    parser = ArticleParser()
    parser.feed(decoded)
    text = parser.text()
    low_head = text[:500].lower()
    if len(text) < 400 or (len(text) < 900 and any(shell in low_head for shell in _BOT_SHELL_RE)):
        if comm_fallback:
            return {'text': comm_fallback, 'url': original_url, 'fetchedAt': time.time(), 'evidenceType': 'page-excerpt'}
        return {'failure': {'reason': 'insufficient_text'}}
    out = {'text': text, 'url': original_target, 'fetchedAt': time.time(), 'evidenceType': 'page-excerpt'}
    live_title = parser.page_title()
    if live_title:
        out['title'] = live_title
    return out


def _stop_event(stop=None):
    if stop is not None:
        return stop
    try:
        from tide.core.providers import STOP
        return STOP
    except Exception:
        return None


def _is_stopped(stop=None):
    ev = _stop_event(stop)
    return bool(ev is not None and ev.is_set())


SINGLE_FETCH_TIMEOUT = 6.0


def _terminate_proc(proc):
    if proc.poll() is None:
        try:
            proc.terminate()
            proc.wait(timeout=0.5)
        except Exception:
            try:
                proc.kill()
                proc.wait(timeout=0.5)
            except Exception:
                pass
    for stream in (getattr(proc, 'stdin', None), getattr(proc, 'stdout', None), getattr(proc, 'stderr', None)):
        if stream is not None:
            try:
                stream.close()
            except Exception:
                pass


def fetch_article(url, *, timeout=SINGLE_FETCH_TIMEOUT, stop=None):
    if not public_url(url) or _is_stopped(stop): return {}
    proc = None
    chunks = []
    try:
        # Includes DNS, redirects and slow/chunked responses in the wall-clock bound,
        # while still terminating promptly if STOP is triggered mid-fetch.
        proc = subprocess.Popen(
            [sys.executable, '-B', str(Path(__file__).resolve()), url],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding='utf-8',
        )
        def _reader():
            if proc.stdout is None:
                return
            try:
                chunks.append(proc.stdout.read())
            except OSError:
                pass
        reader = threading.Thread(target=_reader, daemon=True)
        reader.start()
        deadline = time.monotonic() + float(timeout)
        while reader.is_alive():
            if _is_stopped(stop):
                _terminate_proc(proc)
                return {}
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                _terminate_proc(proc)
                return {'failure': {'reason': 'network_unavailable'}}
            reader.join(timeout=min(0.05, remaining))
        if _is_stopped(stop):
            _terminate_proc(proc)
            return {}
        try:
            proc.wait(timeout=0.2)
        except subprocess.TimeoutExpired:
            _terminate_proc(proc)
            return {}
        if proc.returncode != 0:
            return {}
        value = json.loads(''.join(chunks))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        if proc is not None:
            _terminate_proc(proc)
        return {}
    finally:
        if proc is not None:
            _terminate_proc(proc)


_DEFAULT_FETCH_ARTICLE = fetch_article


def fetch_articles(urls, *, total_timeout=12, stop=None, incomplete_out=None):
    """Fetch multiple public URLs in one isolated child process, streaming each completed URL."""
    clean = [u for u in dict.fromkeys(urls) if public_url(u)]
    if not clean:
        return {}
    if _is_stopped(stop):
        if incomplete_out is not None:
            incomplete_out.update(clean)
        return {u: {} for u in clean}
    if len(clean) == 1:
        return {clean[0]: fetch_article(clean[0], stop=stop)}
    results = {}
    lock = threading.Lock()
    proc = None
    try:
        proc = subprocess.Popen(
            [sys.executable, '-B', str(Path(__file__).resolve()), '--batch'],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding='utf-8',
        )
        try:
            if proc.stdin is not None:
                proc.stdin.write(json.dumps(clean))
                proc.stdin.close()
        except OSError:
            pass
        def drain():
            try:
                if proc.stdout is None:
                    return
                for raw_line in proc.stdout:
                    line = raw_line.strip()
                    if not line:
                        continue
                    try:
                        msg = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(msg, dict) and isinstance(msg.get('url'), str) and isinstance(msg.get('entry'), dict):
                        with lock:
                            results[msg['url']] = msg['entry']
                    elif isinstance(msg, dict):
                        with lock:
                            for u in clean:
                                if isinstance(msg.get(u), dict):
                                    results[u] = msg[u]
            except (OSError, ValueError):
                pass
        reader = threading.Thread(target=drain, daemon=True)
        reader.start()
        deadline = time.monotonic() + max(0.1, float(total_timeout))
        while reader.is_alive():
            if _is_stopped(stop) or time.monotonic() >= deadline:
                _terminate_proc(proc)
                break
            reader.join(timeout=0.05)
        if proc.poll() is None:
            _terminate_proc(proc)
        reader.join(timeout=0.5)
    except OSError:
        if proc is not None:
            _terminate_proc(proc)
    finally:
        if proc is not None:
            for stream in (proc.stdin, proc.stdout):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass
    with lock:
        if incomplete_out is not None:
            incomplete_out.update(u for u in clean if u not in results)
        return {u: (results.get(u) if isinstance(results.get(u), dict) else {}) for u in clean}


_DEFAULT_FETCH_ARTICLES = fetch_articles


def _read_pages_batch(urls, *, on_result=None):
    clean = [u for u in dict.fromkeys(urls) if public_url(u)]
    if not clean:
        return {}
    def one(u):
        try:
            return u, read_page(u, timeout=5.5)
        except ArticleNetworkError as error:
            return u, {'failure': {'reason': error.reason}}
        except Exception:
            return u, {}
    out = {}
    with ThreadPoolExecutor(max_workers=min(12, len(clean)), thread_name_prefix='tide-article-batch') as pool:
        futures = {pool.submit(one, u): u for u in clean}
        for future in as_completed(futures):
            u = futures[future]
            try:
                u, data = future.result()
            except Exception:
                data = {}
            entry = data if isinstance(data, dict) else {}
            out[u] = entry
            if on_result is not None:
                on_result(u, entry)
    return out


_TITLE_STOPWORDS = frozenset((
    'the and for with from that this into over under using via does not are was were can how why '
    'what when where towards toward study paper analysis review survey'
).split())


def _title_tokens(value):
    import re
    cleaned = re.sub(r'^Title:\s*', '', str(value or '').strip(), flags=re.I)
    cleaned = re.sub(r'^\[\d{4}\.\d{4,5}(?:v\d+)?\]\s*', '', cleaned)
    words = [w.lower() for w in re.findall(r'[A-Za-z0-9]{3,}', cleaned) if w.lower() not in _TITLE_STOPWORDS]
    cjk = re.findall(r'[\u4e00-\u9fff]{2,}', cleaned)
    return cleaned.lower(), set(words) | set(cjk)


def _titles_diverge(old_title, live_title):
    """True when a live page title clearly represents a renamed/replaced document (e.g. arXiv v1->v2)."""
    old_norm, old_toks = _title_tokens(old_title)
    live_norm, live_toks = _title_tokens(live_title)
    if len(old_toks) < 3 or len(live_toks) < 3:
        return False
    if old_norm in live_norm or live_norm in old_norm:
        return False
    shared = old_toks & live_toks
    return len(shared) < 2 and (len(shared) / min(len(old_toks), len(live_toks))) < 0.25


class ArticleStore:
    def __init__(self,directory,fetcher=fetch_article,clock=time.time):
        self.path=directory/'article-excerpts.json';self.fetcher=fetcher;self.clock=clock;self.last_requests=0
        self.retry_at = {}
        self.network_failures = {}
        self.successful_fetches = 0

    def raise_if_network_unavailable(self):
        # Report a repeated transport failure across origins when no usable page was fetched.
        reasons = list(self.network_failures.values())
        if not self.successful_fetches and len(reasons) >= 2 and len(set(reasons)) == 1:
            raise ArticleNetworkError(reasons[0])

    def enrich(self,items,limit=12):
        cache=read_json(self.path,{}); result={m['id']:m for m in items}; pending=[]
        now=self.clock()
        self.retry_at = {}
        self.network_failures = {}
        self.successful_fetches = 0
        from tide.sources.source_identity import article_key, arxiv_abs_url, is_unversioned_arxiv_url
        def apply(m,entry):
            text=entry.get('text','')
            reason = (entry.get('failure') or {}).get('reason')
            if text:
                self.successful_fetches += 1
            elif reason in NETWORK_FAILURES:
                self.network_failures[urlsplit(m['url']).hostname] = reason
            if not text and not entry.get('exhausted'):
                self.retry_at[m['id']] = entry.get('retryAt', entry['checkedAt'] + FAILED_FETCH_DELAYS[0])
            live_title = str(entry.get('title') or '').strip()
            diverged = bool(live_title and _titles_diverge(m.get('title', ''), live_title))
            if diverged and isinstance(text, str) and len(text) >= 200:
                # Live page was renamed/replaced (e.g., arXiv v1 -> v2): replace title and
                # excerpt cleanly without keeping stale snippet prose or stale quality verdicts.
                clean_m = {k: v for k, v in m.items() if k != 'materialQuality'}
                canon_url = arxiv_abs_url(m.get('url', '')) or m['url']
                result[m['id']] = {
                    **clean_m,
                    'url': canon_url,
                    'title': live_title[:200],
                    'text': f'{live_title}\n{text}'[:MAX_TEXT],
                    'evidenceType': 'page-excerpt',
                    'evidenceUrl': entry.get('url', canon_url),
                    'evidenceFetchedAt': entry.get('fetchedAt', now),
                }
                return
            if isinstance(text,str) and len(text)>max(400,len(m.get('text',''))):
                if (m.get('materialQuality', {}).get('verdict') == 'accept'
                        and m.get('evidenceType') == 'search-snippet'
                        and is_unversioned_arxiv_url(m.get('url', ''))):
                    # Live arXiv title matches the already-accepted snippet; keep its quality decision intact
                    # while upgrading raw /pdf/ or /html/ URLs to the canonical /abs/ landing page.
                    canon_url = arxiv_abs_url(m.get('url', ''))
                    if canon_url and canon_url != m.get('url'):
                        result[m['id']] = {**m, 'url': canon_url}
                    return
                updated_item = {**m,'text':text[:MAX_TEXT-900]+'\n\nOriginal discovery excerpt:\n'+m.get('text','')[:800], 'evidenceType':'page-excerpt',
                    'evidenceUrl':entry.get('url',m['url']),'evidenceFetchedAt':entry.get('fetchedAt',now)}
                if live_title:
                    updated_item['liveTitle'] = live_title[:200]
                result[m['id']] = updated_item
            elif (not diverged
                  and m.get('evidenceType') == 'search-snippet'
                  and is_unversioned_arxiv_url(m.get('url', ''))):
                canon_url = arxiv_abs_url(m.get('url', ''))
                if canon_url and canon_url != m.get('url'):
                    result[m['id']] = {**m, 'url': canon_url}
        pending_groups = {}
        for m in items:
            if (m.get('supplySource') == 'skills-sh' and m.get('evidenceType') == 'page-excerpt'): continue
            if not public_url(m.get('url')): continue
            unversioned_arxiv_snippet = (
                m.get('evidenceType') == 'search-snippet' and is_unversioned_arxiv_url(m.get('url', ''))
            )
            if not unversioned_arxiv_snippet and len(m.get('text',''))>=800 and m.get('materialQuality',{}).get('verdict') != 'insufficient_evidence': continue
            canonical = article_key(m['url'])
            key = hashlib.sha256(canonical.encode()).hexdigest()
            raw_key = hashlib.sha256(m['url'].encode()).hexdigest()
            old = cache.get(key) or cache.get(raw_key, {})
            checked = old.get('checkedAt', 0)
            expires = checked + 7*86400 if old.get('text') else old.get('retryAt', checked + FAILED_FETCH_DELAYS[0])
            if old and old.get('fetchVersion') == FETCH_VERSION and checked <= now < expires:
                apply(m,old)
            elif key in pending_groups:
                pending_groups[key].append(m)
            elif len(pending)<limit:
                pending_groups[key] = [m]
                pending.append((m,key,raw_key))
        self.last_requests=len(pending)
        if pending and _is_stopped():
            return [result[m['id']] for m in items]
        incomplete_urls = set()
        if len(pending) > 1 and self.fetcher is _DEFAULT_FETCH_ARTICLE and fetch_article is _DEFAULT_FETCH_ARTICLE:
            urls_to_fetch = [m['url'] for m, _, _ in pending]
            if fetch_articles is _DEFAULT_FETCH_ARTICLES:
                batch_entries = fetch_articles(urls_to_fetch, incomplete_out=incomplete_urls)
            else:
                batch_entries = fetch_articles(urls_to_fetch)
            fetched = [
                (m, key, {'url': m['url'], **(batch_entries.get(m['url']) or {}), 'checkedAt': now, 'fetchVersion': FETCH_VERSION})
                for m, key, _ in pending
            ]
        else:
            def fetch(triple):
                m,key,_=triple
                if _is_stopped():
                    return m,key,{'url': m['url'], 'checkedAt':now,'fetchVersion':FETCH_VERSION}
                try: entry=self.fetcher(m['url'])
                except ArticleNetworkError as error: entry={'failure': error.diagnostic}
                except Exception: entry={}
                base = entry if isinstance(entry, dict) else {}
                return m,key,{'url': m['url'], **base, 'checkedAt':now,'fetchVersion':FETCH_VERSION}
            with ThreadPoolExecutor(max_workers=min(16,max(1,len(pending))),thread_name_prefix='tide-article') as pool:
                fetched = list(pool.map(fetch,pending))
        stopped = _is_stopped()
        if pending:
            with file_lock(self.path.parent, '.article-excerpts.lock'):
                cache = read_json(self.path, {})
                for (material, _, raw_key), (_, key, entry) in zip(pending, fetched):
                    group_materials = pending_groups.get(key, [material])
                    if (stopped or material['url'] in incomplete_urls) and not entry.get('text'):
                        # Cancelled or truncated by batch wall-clock limit before this URL finished:
                        # do not penalize or back off unfinished URLs as failed fetches.
                        continue
                    previous = cache.get(key) or cache.get(raw_key, {})
                    # A timed-out request can finish after another worker fetched
                    # the same page. Keep its usable evidence until the normal expiry.
                    if (previous.get('fetchVersion') == FETCH_VERSION and previous.get('text')
                            and now - previous['checkedAt'] < 7*86400
                            and (not entry.get('text') or previous['checkedAt'] > now)):
                        entry = previous
                    if not entry.get('text') and previous.get('fetchVersion') == FETCH_VERSION and previous.get('retryAt', 0) > now:
                        for gm in group_materials:
                            apply(gm, previous)
                        continue
                    if not entry.get('text'):
                        # Connectivity failures say nothing about an article's quality.
                        failures = previous.get('failures', 0) + 1 if previous.get('fetchVersion') == FETCH_VERSION else 1
                        if (entry.get('failure') or {}).get('reason') in NETWORK_FAILURES:
                            entry.update(retryAt=now + FAILED_FETCH_DELAYS[0])
                        elif failures >= len(FAILED_FETCH_DELAYS):
                            entry.update(failures=failures, exhausted=True, retryAt=now + 7*86400)
                        else:
                            delay = FAILED_FETCH_DELAYS[failures - 1]
                            entry.update(failures=failures, retryAt=now + delay)
                    cache[key] = entry
                    for gm in group_materials:
                        apply(gm, entry)
                cache=dict(sorted(cache.items(),key=lambda row:row[1].get('checkedAt',0),reverse=True)[:600])
                write_json(self.path,cache)
        return [result[m['id']] for m in items]


if __name__=='__main__':
    try:
        if len(sys.argv) > 1 and sys.argv[1] == '--batch':
            raw_urls = json.loads(sys.stdin.read() or '[]')
            write_lock = threading.Lock()
            def emit(url, entry):
                line = json.dumps({'url': url, 'entry': entry if isinstance(entry, dict) else {}}, ensure_ascii=False)
                with write_lock:
                    sys.stdout.write(line + '\n')
                    sys.stdout.flush()
            _read_pages_batch(raw_urls if isinstance(raw_urls, list) else [], on_result=emit)
        else:
            print(json.dumps(read_page(sys.argv[1])))
    except ArticleNetworkError as error:
        print(json.dumps({'failure': {'reason': error.reason}}))
    except Exception:
        print('{}')
