"""Sites the user actually reads, mined locally from session links.

Session text never leaves the machine. The only network actions are plain GETs of a
qualifying public site's homepage and feed paths, over HTTPS to globally routable
addresses (DNS answers are checked and pinned).
"""
import http.client
import ipaddress
import re
import socket
import threading
import time
import xml.etree.ElementTree as ET
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from tide.core.settings import read_json, write_json, file_lock, SettingsStore
from tide.sources.catalog import FEEDS
from tide.sources.feed_parser import FeedTreeBuilder, parse_feed, plain
from tide.sources.article_text import PinnedHTTPS
from tide.sources.social_discovery import private_names

FILE = 'discovered-sources.json'
# Optional, user-edited: domains or names never to consider, in addition to private-names.json.
DENYLIST = 'site-denylist.json'
VERSION = 1
WINDOW = 60*86400
# Distinct links, summed over sessions: one session pasting the same URL ten times is one mention.
MIN_MENTIONS, MIN_SESSIONS = 3, 2
MAX_FEEDS = 24
PROBES_PER_RUN = 8
PROBE_EVERY = 6*3600
RECHECK = {'ok': 7*86400, 'quiet': 7*86400, 'none': 30*86400, 'error': 86400}
FEED_PATHS = ('/feed', '/rss.xml', '/atom.xml', '/index.xml', '/feed.xml', '/rss')
TIMEOUT = 6
MAX_BYTES = 2*1024*1024
USER_AGENT = 'Tide/0.6 (local personal inspiration reader; feed autodiscovery)'
CATEGORY = '你常读的网站'

MULTI_SUFFIXES = frozenset('co.uk org.uk ac.uk gov.uk com.cn net.cn org.cn edu.cn gov.cn com.au co.jp co.kr com.br com.tw com.hk co.in co.nz'.split())
# Each subdomain of these is its own site (and feed).
PLATFORM_SUFFIXES = frozenset(('github.io gitlab.io substack.com medium.com blogspot.com wordpress.com netlify.app vercel.app pages.dev '
                               'hashnode.dev readthedocs.io gitbook.io ghost.io bearblog.dev micro.blog tumblr.com notion.site web.app '
                               'herokuapp.com fly.dev').split())
NON_PUBLIC_TLDS = frozenset('local localhost internal lan corp home intranet test example invalid arpa private svc cluster localdomain'.split())
RESERVED = frozenset('example.com example.org example.net'.split())
INTRANET_LABELS = frozenset(('internal intranet corp sso vpn boe ppe staging stg admin console dashboard login auth accounts account passport '
                             'oauth id git gitlab code jira confluence wiki grafana kibana jenkins office oa').split())
# Platforms, code hosts, docs, drives and chat apps are not "a site to follow"; some are covered by keyword APIs.
GENERIC = frozenset((
    'github.com githubusercontent.com gitlab.com bitbucket.org gitee.com sourceforge.net google.com googleusercontent.com googleapis.com gstatic.com '
    'youtube.com youtu.be stackoverflow.com stackexchange.com superuser.com serverfault.com askubuntu.com reddit.com redd.it x.com twitter.com t.co '
    'facebook.com instagram.com linkedin.com tiktok.com douyin.com qq.com zhihu.com bilibili.com xiaohongshu.com weibo.com baidu.com csdn.net '
    'wikipedia.org wikimedia.org wikidata.org amazon.com amazonaws.com cloudfront.net azureedge.net akamaized.net jsdelivr.net unpkg.com cdnjs.com '
    'npmjs.com npmjs.org pypi.org crates.io docker.com rubygems.org pkg.go.dev go.dev huggingface.co arxiv.org doi.org semanticscholar.org '
    'openreview.net researchgate.net chatgpt.com claude.ai gemini.google.com perplexity.ai poe.com notion.so figma.com dropbox.com box.com '
    'icloud.com apple.com microsoft.com office.com live.com sharepoint.com slack.com discord.com discord.gg zoom.us atlassian.net atlassian.com '
    'linear.app vercel.com netlify.com shields.io imgur.com medium.com substack.com openrouter.ai localhost.run ngrok.io ngrok-free.app').split())
SKIP_PREFIXES = ('docs.', 'doc.', 'api.', 'status.', 'cdn.', 'static.', 'assets.', 'raw.', 'img.', 'images.', 'media.', 'files.', 'download.', 'mail.')
AUTH_PATH = re.compile(r'/(?:login|log-in|signin|sign-in|signup|sign-up|logout|oauth2?|auth|sso|share|shared|invite|join|token|callback|authorize)(?:/|$|\.)', re.I)
TECH = re.compile(r'(?<![a-z])(?:ai|llms?|gpt|models?|agents?|agentic|api|apis|code|coding|software|engineering|engineer|developers?|programming|python|'
                  r'rust|golang|javascript|typescript|kubernetes|cloud|database|gpus?|inference|machine learning|open source|linux|security|devops|'
                  r'frameworks?|sdk|compiler|benchmark|infrastructure|latency|deploy\w*)(?![a-z])|模型|智能体|工程|开发|代码|编程|算法|架构|开源|推理', re.I)
_LOCK = threading.Lock()
_PROBING = set()


def registrable(host):
    if re.fullmatch(r'[\d.]+|.*:.*', host): return host
    labels = host.split('.')
    tail = '.'.join(labels[-2:])
    return '.'.join(labels[-3:]) if len(labels) >= 3 and (tail in MULTI_SUFFIXES or tail in PLATFORM_SUFFIXES) else tail


def catalog_domains():
    hosts = {(urlsplit(f[3]).hostname or '').lower() for f in FEEDS}
    # Mirrored or aggregated catalog feeds cover the publisher's own site.
    return ({registrable(h.removeprefix('www.')) for h in hosts if h} | {'anthropic.com', 'nvidia.com', 'arxiv.org', 'ycombinator.com'}) - {'githubusercontent.com'}


def exclusion(host, names=frozenset(), covered=frozenset()):
    """Why a host is never fetched or considered ('' when it may be); private reasons first."""
    if not re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,62}\.)*[a-z0-9-]{1,63}', host or ''):
        return 'invalid'
    try:
        ipaddress.ip_address(host); return 'ip-address'
    except ValueError:
        pass
    labels = host.split('.')
    if len(labels) < 2 or host == 'localhost':
        return 'local-host'
    if not labels[-1].isalpha() or labels[-1] in NON_PUBLIC_TLDS:
        return 'non-public-tld'
    domain = registrable(host)
    if domain == 'larkoffice.com' and host != domain:
        return 'intranet-pattern'
    if domain in RESERVED:
        return 'reserved'
    sub = labels[:-len(domain.split('.'))]
    if any(l in INTRANET_LABELS for l in sub):
        return 'intranet-pattern'
    plain_host = re.sub(r'[^a-z0-9]', '', host)
    # As in QueryGuard: long or alphanumeric names also match inside one label.
    if (any(l in names for l in labels) or any(len(t) >= 4 and t in names for t in re.split(r'[.-]', host))
            or any((len(n) >= 6 or re.search(r'\d', n)) and n in plain_host for n in names)):
        return 'private-name'
    if domain in GENERIC or host in GENERIC or any(host.endswith('.'+g) for g in ('google.com', 'googleapis.com', 'amazonaws.com')):
        return 'generic-platform'
    if host.startswith(SKIP_PREFIXES):
        return 'not-a-site'
    if domain in covered:
        return 'in-catalog'
    return ''


PRIVATE_REASONS = ('ip-address', 'local-host', 'non-public-tld', 'reserved', 'intranet-pattern', 'private-name', 'private-network')


def local_names(directory, settings, sessions=()):
    """The same local names the query guard blocks, plus these sessions' projects and hosts."""
    directory = Path(directory)
    raw, deny = read_json(directory/'private-names.json', []), read_json(directory/DENYLIST, [])
    values = [*(raw if isinstance(raw, list) else []), *(deny if isinstance(deny, list) else []), *settings.get('excludedProjects', []), *settings.get('remoteHosts', []),
              Path.home().name, socket.gethostname()]
    values += [s.get(k) for s in sessions for k in ('project', 'cwd', 'hostName', 'hostId')]
    return frozenset(private_names(v for v in values if isinstance(v, str)))


def session_hosts(links):
    """Distinct link count per host, ignoring auth and share pages."""
    out = Counter()
    for link in links if isinstance(links, list) else []:
        u = urlsplit(link) if isinstance(link, str) else None
        host = (u.hostname or '').lower().removeprefix('www.') if u else ''
        if host and not AUTH_PATH.search(u.path or ''):
            out[host] += 1
    return out


def in_scope(row, settings):
    return row.get('source') in settings.get('sources', []) and not {row.get('cwd'), row.get('projectKey')} & set(settings.get('excludedProjects', []))


def mine(rows, settings, names, now, covered=None):
    """(qualifying sites by registrable domain, exclusion counts) from in-scope session rows."""
    covered = catalog_domains() if covered is None else covered
    mentions, sessions, hosts, projects, seen = Counter(), {}, {}, {}, {}
    for sid, row in rows.items():
        if not in_scope(row, settings) or not 0 <= now-row.get('at', 0) <= WINDOW:
            continue
        for host, count in row.get('hosts', {}).items():
            domain = registrable(host)
            mentions[domain] += count
            sessions.setdefault(domain, set()).add(sid)
            hosts.setdefault(domain, Counter())[host] += count
            if row.get('project'): projects.setdefault(domain, Counter())[row['project']] += 1
            first, last = seen.get(domain, (row['at'], row['at']))
            seen[domain] = (min(first, row['at']), max(last, row['at']))
    sites, excluded = {}, {}
    for domain, count in mentions.items():
        if count < MIN_MENTIONS or len(sessions[domain]) < MIN_SESSIONS:
            continue
        host = hosts[domain].most_common(1)[0][0]
        reason = exclusion(host, names, covered) or exclusion(domain, names, covered)
        if reason:
            excluded[domain] = reason
            continue
        sites[domain] = {'host': host, 'mentions': count, 'sessions': len(sessions[domain]),
                         'projects': [p for p, _ in projects.get(domain, Counter()).most_common(5)],
                         'firstSeen': seen[domain][0], 'lastSeen': seen[domain][1]}
    return sites, excluded


from tide.core.cache_control import guarded

class PrivateAddress(Exception):
    pass


def fetch_public(url, limit=MAX_BYTES):
    """GET over HTTPS to a globally routable address only; DNS is pinned, redirects re-checked."""
    import zlib
    from tide.sources.article_text import _interleave_ip_families
    deadline = time.monotonic()+TIMEOUT
    for _ in range(4):
        try:
            u = urlsplit(url)
            port = u.port
        except ValueError:
            raise PrivateAddress('invalid url')
        host = (u.hostname or '').lower()
        if u.scheme != 'https' or u.username or u.password or port not in (None, 443) or exclusion(host) in PRIVATE_REASONS+('invalid',):
            raise PrivateAddress('not a public https url')
        raw_addresses = list(dict.fromkeys(r[4][0] for r in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)))
        if not raw_addresses or any(not ipaddress.ip_address(a).is_global for a in raw_addresses):
            raise PrivateAddress('non-global address')
        addresses = _interleave_ip_families(raw_addresses)
        connection = None
        response = None
        for idx, addr in enumerate(addresses[:2]):
            connection = PinnedHTTPS(host, addr, max(.5, deadline-time.monotonic()))
            try:
                from urllib.parse import quote
                req_path = quote(u.path or '/', safe="/:@!$&'()*+,;=-._~%")
                if u.query:
                    req_path += '?' + quote(u.query, safe="=&/:@!$'()*+,;-._~%?")
                connection.request('GET', req_path, headers={
                    'User-Agent': USER_AGENT, 'Accept': 'text/html,application/rss+xml,application/atom+xml,application/xml;q=0.9,*/*;q=0.5',
                    'Accept-Encoding': 'gzip, identity'})
                response = connection.getresponse()
                break
            except (OSError, UnicodeError, http.client.HTTPException):
                connection.close()
                connection = None
                if idx + 1 >= min(2, len(addresses)):
                    raise
        try:
            if response.status in (301, 302, 303, 307, 308):
                url = urljoin(url, response.getheader('Location', '')); continue
            if response.status != 200:
                raise OSError(f'HTTP {response.status}')
            encoding = (response.getheader('Content-Encoding') or 'identity').strip().lower()
            data = response.read(limit+1)
            if len(data) > limit:
                raise ValueError('too large')
            if data and ('gzip' in encoding or data[:2] == b'\x1f\x8b'):
                inflater = zlib.decompressobj(16 + zlib.MAX_WBITS)
                data = inflater.decompress(data, limit + 1)
                if len(data) > limit or inflater.unconsumed_tail:
                    raise ValueError('too large')
            return url, response.getheader('Content-Type', '').split(';')[0].lower(), data
        finally:
            if connection is not None:
                connection.close()
    raise OSError('too many redirects')


class Alternates(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True); self.links = []
    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or '') for k, v in attrs}
        if tag == 'link' and 'alternate' in a.get('rel', '').lower().split() and a.get('type', '').lower() in (
                'application/rss+xml', 'application/atom+xml', 'application/feed+xml', 'application/xml', 'text/xml') and a.get('href'):
            self.links.append(a['href'])


def feed_meta(data):
    """(title, entry count) for an RSS/Atom document; raises for anything else."""
    root = ET.fromstring(data, parser=ET.XMLParser(target=FeedTreeBuilder()))
    tag = root.tag.rsplit('}', 1)[-1].lower()
    if tag not in ('rss', 'feed', 'rdf'):
        raise ValueError('not a feed')
    title = root.findtext('channel/title') or root.findtext('{http://www.w3.org/2005/Atom}title') or ''
    entries = root.findall('.//item') or root.findall('{http://www.w3.org/2005/Atom}entry')
    return plain(title)[:60], len(entries)


def classify(items):
    """connection when most recent posts are about software/AI engineering; cheap and local."""
    if not items:
        return 'general'
    hits = sum(bool(TECH.search(m.get('title', '')+' '+m.get('text', '')[:300])) for m in items)
    return 'connection' if hits >= .5*len(items) else 'general'


def find_feed(domain, host, fetch=fetch_public, now=None):
    """Homepage <link rel=alternate>, then common feed paths; the first valid feed on the same site wins."""
    base = f'https://{host}/'
    candidates = []
    try:
        final, ctype, body = fetch(base)
        if 'html' in ctype:
            parser = Alternates(); parser.feed(body[:512*1024].decode('utf-8', 'replace'))
            candidates += [urljoin(final, h) for h in parser.links[:3]]
        elif 'xml' in ctype:
            candidates.append(final)
    except PrivateAddress:
        return {'status': 'private-network'}
    except Exception:
        pass
    candidates += [urljoin(base, p) for p in FEED_PATHS]
    for url in dict.fromkeys(candidates):
        try:
            target = (urlsplit(url).hostname or '').lower().removeprefix('www.')
        except ValueError:
            continue
        if registrable(target) != domain and target != 'feeds.feedburner.com':
            continue
        try:
            final, _, data = fetch(url)
            title, entries = feed_meta(data)
        except PrivateAddress:
            return {'status': 'private-network'}
        except Exception:
            continue
        if not entries:
            continue
        items = parse_feed(data, ('site-probe', title or host, CATEGORY, final), now)
        title = re.sub(r'\s*[|·:–-]?\s*(?:RSS|Atom)?\s*Feed$', '', title, flags=re.I).strip()
        return {'status': 'ok' if items else 'quiet', 'feedUrl': final, 'title': title or host,
                'recentItems': len(items), 'scope': classify(items)}
    return {'status': 'none'}


def feed_id(domain):
    return 'site-'+re.sub(r'[^a-z0-9]+', '-', domain)


class SiteStore:
    def __init__(self, directory, fetch=fetch_public, clock=time.time):
        self.directory, self.path, self.fetch, self.clock = Path(directory), Path(directory)/FILE, fetch, clock

    def data(self):
        data = read_json(self.path, {})
        data = data if data.get('version') == VERSION else {'version': VERSION, 'sessions': {}, 'sites': {}}
        for domain,preference in SettingsStore(self.directory).get()['sourcePreferences'].items():
            if domain in data['sites']:
                data['sites'][domain].update(enabled=preference=='enabled',removed=preference=='removed')
        return data

    def observe(self, sessions, settings):
        """Record in-scope sessions' link hosts and recompute qualifying sites. Local only; returns the exclusions."""
        now = self.clock()
        with _LOCK, file_lock(self.path.parent, '.'+self.path.name+'.lock'):
            data = self.data()
            rows = data['sessions']
            for s in sessions:
                try:
                    dt = datetime.fromisoformat(str(s.get('updated', '')).replace('Z', '+00:00'))
                    if dt.tzinfo is None:
                        from datetime import timezone
                        dt = dt.replace(tzinfo=timezone.utc)
                    at = dt.timestamp()
                except ValueError:
                    continue
                if not s.get('links') or not 0 <= now-at <= WINDOW:
                    continue
                rows[s['id']] = {'at': at, 'source': s.get('source'), 'project': s.get('project', ''), 'cwd': s.get('cwd', ''),
                                 'projectKey': s.get('projectKey', ''), 'remote': bool(s.get('remote') or s.get('hostId')), 'hosts': dict(session_hosts(s['links']))}
            data['sessions'] = {k: v for k, v in rows.items() if 0 <= now-v.get('at', 0) <= WINDOW}
            found, excluded = mine(data['sessions'], settings, local_names(self.directory, settings, sessions), now)
            sites = data['sites']
            for domain, row in sites.items():
                if domain not in found: row['qualifies'] = False
            for domain, row in found.items():
                old = sites.get(domain, {})
                if old.get('status') == 'private-network':
                    excluded[domain] = 'private-network'
                sites[domain] = {**old, **row, 'qualifies': old.get('status') != 'private-network', 'domain': domain,
                                 'enabled': old.get('enabled', True), 'addedAt': old.get('addedAt', now)}
            reasons = Counter(excluded.values())
            data.update(minedAt=now, excluded=dict(reasons), sessionsWithLinks=len(data['sessions']))
            write_json(self.path, data)
        return excluded

    def due(self, now=None):
        now = self.clock() if now is None else now
        sites = self.data()['sites'].values()
        todo = [s for s in sites if s.get('qualifies') and not s.get('removed') and s.get('status') != 'private-network'
                and now-s.get('checkedAt', -1e12) >= RECHECK.get(s.get('status'), 0)]
        return sorted(todo, key=lambda s: (s.get('checkedAt', 0) > 0, -s['mentions']))[:PROBES_PER_RUN]

    @guarded(lambda self,*a,**k: self.directory)
    def discover(self):
        """Probe due sites for feeds (bounded, parallel, network); never raises."""
        todo = self.due()
        with _LOCK, file_lock(self.path.parent, '.'+self.path.name+'.lock'):
            todo = [s for s in todo if (str(self.path), s['domain']) not in _PROBING]
            _PROBING.update((str(self.path), s['domain']) for s in todo)
        try:
            def probe(site):
                try: return site['domain'], find_feed(site['domain'], site['host'], self.fetch, self.clock())
                except Exception: return site['domain'], {'status': 'error'}
            with ThreadPoolExecutor(max_workers=4, thread_name_prefix='tide-sites') as pool:
                results = list(pool.map(probe, todo))
            now = self.clock()
            with _LOCK, file_lock(self.path.parent, '.'+self.path.name+'.lock'):
                data = self.data()
                for domain, result in results:
                    if domain in data['sites']:
                        row = data['sites'][domain]
                        if result.get('status') == 'error' and row.get('feedUrl'):
                            # Preserve working feed metadata across transient network errors on recheck.
                            row['checkedAt'] = now
                            continue
                        for k in ('feedUrl', 'title', 'recentItems'): row.pop(k, None)
                        row.update(result, checkedAt=now)
                        if result['status'] == 'private-network': row['qualifies'] = False
                data['probedAt'] = now
                write_json(self.path, data)
            return dict(results)
        finally:
            with _LOCK, file_lock(self.path.parent, '.'+self.path.name+'.lock'): _PROBING.difference_update((str(self.path), s['domain']) for s in todo)

    def discover_later(self):
        """Start one background probe run when some site is due; batches never wait for it."""
        if not self.due() or any(p[0] == str(self.path) for p in _PROBING):
            return False
        threading.Thread(target=self.discover, daemon=True, name='tide-site-discovery').start()
        return True

    def feeds(self):
        """Enabled discovered feeds as catalog rows (id, name, category, url, scope)."""
        sites = [s for s in self.data()['sites'].values() if s.get('qualifies') and s.get('enabled', True) and not s.get('removed')
                 and s.get('status') in ('ok', 'quiet') and s.get('feedUrl')]
        sites.sort(key=lambda s: -s['mentions'])
        return [(feed_id(s['domain']), s.get('title') or s['host'], CATEGORY, s['feedUrl'], s.get('scope', 'general')) for s in sites[:MAX_FEEDS]]

    def update(self, domain, action):
        if action not in ('enable', 'disable', 'remove'):
            raise ValueError('Invalid source operation.')
        with _LOCK, file_lock(self.path.parent, '.'+self.path.name+'.lock'):
            data = self.data()
            row = data['sites'].get(domain)
            if not row:
                raise ValueError('This source is no longer listed. Refresh the page.')
            # A removed site stays as a tombstone so re-mining never brings it back.
            preference='removed' if action=='remove' or row.get('removed',False) and action!='enable' else 'enabled' if action=='enable' else 'disabled'
            SettingsStore(self.directory).update({'sourcePreferences':{domain:preference}})

    def public(self):
        data = self.data()
        preferences = SettingsStore(self.directory).get()['sourcePreferences']
        rows = [s for s in data['sites'].values() if s.get('qualifies') and not s.get('removed')]
        feeds = [{k: s.get(k) for k in ('domain', 'host', 'title', 'feedUrl', 'status', 'scope', 'enabled', 'mentions', 'sessions',
                                        'projects', 'firstSeen', 'lastSeen', 'checkedAt', 'recentItems')}
                 for s in sorted(rows, key=lambda s: -s['mentions']) if s.get('status') in ('ok', 'quiet')]
        for feed in feeds:
            feed['enabled'] = preferences.get(feed['domain']) == 'enabled'
        return {'feeds': feeds, 'withoutFeed': sum(s.get('status') == 'none' for s in rows),
                'pending': sum(not s.get('status') for s in rows), 'removed': sum(bool(s.get('removed')) for s in data['sites'].values()),
                'excluded': data.get('excluded', {}), 'minedAt': data.get('minedAt'), 'probedAt': data.get('probedAt'),
                'thresholds': {'mentions': MIN_MENTIONS, 'sessions': MIN_SESSIONS, 'days': WINDOW//86400}}
