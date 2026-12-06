import io
import json
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import tide.sources.site_mining as site_mining
from tide.sources.discovery import DiscoveryStore
from tide.sources.catalog import EN_FEEDS
from tide.sessions.session_parser import parse_session
from tide.core.settings import DEFAULTS, SettingsStore
from tide.sources.site_mining import SiteStore, exclusion, fetch_public, find_feed, mine, registrable, PrivateAddress

NOW = time.time()
DAY = 86400
CFG = {**DEFAULTS, 'siteMining': True, 'sources': ['Codex', 'Cursor'], 'excludedProjects': ['/work/secret-project']}
RSS = ('<?xml version="1.0"?><rss version="2.0"><channel><title>Julia Evans</title>'
       + ''.join(f'<item><title>Prompt caching note {i}</title><link>https://jvns.ca/{i}</link>'
                 f'<pubDate>{datetime.fromtimestamp(NOW-i*DAY, timezone.utc).strftime("%a, %d %b %Y %H:%M:%S +0000")}</pubDate>'
                 f'<description>How LLM prompt caching changes latency for agents.</description></item>' for i in range(3))
       + '</channel></rss>').encode()
HOME = b'<html><head><link rel="alternate" type="application/atom+xml" href="/atom/everything/"></head></html>'


def session(sid, links, age=DAY, source='Codex', project='tide', cwd='/work/tide', **extra):
    return {'id': sid, 'source': source, 'project': project, 'cwd': cwd, 'links': links,
            'updated': datetime.fromtimestamp(NOW-age, timezone.utc).isoformat(), **extra}


class Fetch:
    def __init__(self, pages): self.pages, self.urls = pages, []
    def __call__(self, url):
        self.urls.append(url)
        page = self.pages.get(url)
        if isinstance(page, Exception): raise page
        if page is None: raise OSError('HTTP 404')
        return url, ('text/html' if page.startswith(b'<html') else 'application/rss+xml'), page


class ExclusionTests(unittest.TestCase):
    def test_private_and_generic_hosts_are_never_considered(self):
        names = frozenset({'samplerouter'})
        cases = {'127.0.0.1': 'ip-address', '10.2.3.4': 'ip-address', 'localhost': 'local-host', 'printer.local': 'non-public-tld',
                 'foo.internal': 'non-public-tld', 'blog.example.com': 'reserved', 'engineering.acme.com': '',
                 'intranet.acme.com': 'intranet-pattern', 'git.corp.acme.com': 'intranet-pattern', 'samplerouter.ai': 'private-name',
                 'github.com': 'generic-platform', 'www.google.com': 'generic-platform', 'stackoverflow.com': 'generic-platform',
                 'docs.python.org': 'not-a-site', 'jvns.ca': '', 'www.bbc.co.uk': '', 'simonwillison.net': ''}
        for host, reason in cases.items():
            self.assertEqual(exclusion(host.removeprefix('www.'), names), reason, host)
        self.assertEqual(registrable('news.bbc.co.uk'), 'bbc.co.uk')
        self.assertEqual(registrable('alice.github.io'), 'alice.github.io')
        self.assertEqual(exclusion('sspai.com', covered=site_mining.catalog_domains()), 'in-catalog')

    def test_links_keep_host_and_path_only(self):
        rows = [{'type': 'session_meta', 'payload': {'id': 's1', 'cwd': '/w'}},
                {'type': 'response_item', 'payload': {'type': 'message', 'role': 'user', 'content': [
                    {'type': 'input_text', 'text': '看看 https://Jvns.ca/2026/x?token=abc#frag 和 https://a.example.org/p.'}]}},
                {'type': 'response_item', 'payload': {'type': 'web_search_call', 'action': {'type': 'open_page', 'url': 'https://lilianweng.github.io/posts/?q=1'}}}]
        item = parse_session(io.BytesIO('\n'.join(json.dumps(r) for r in rows).encode()), 'Codex', 's1', '2026-09-01T00:00:00+00:00')
        self.assertEqual(item['links'], ['https://jvns.ca/2026/x', 'https://a.example.org/p', 'https://lilianweng.github.io/posts/'])
        self.assertFalse(any('token' in link or 'frag' in link for link in item['links']))


class MiningTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def store(self, fetch=None):
        return SiteStore(self.dir, fetch or Fetch({}), clock=lambda: NOW)

    def test_thresholds_window_scope_and_exclusions(self):
        link = lambda h, n: [f'https://{h}/p{i}' for i in range(n)]
        sessions = [session('a', link('jvns.ca', 2)+link('intranet.acme.com', 5)+link('github.com', 9)),
                    session('b', link('jvns.ca', 1)+link('once.dev', 3)+link('intranet.acme.com', 1)),
                    session('c', link('old.dev', 3), age=90*DAY), session('d', link('old.dev', 3), age=70*DAY),
                    session('e', link('hidden.dev', 3), cwd='/work/secret-project'), session('f', link('hidden.dev', 3), cwd='/work/secret-project'),
                    session('g', link('claude-only.dev', 3), source='Claude Code'), session('h', link('claude-only.dev', 3), source='Claude Code'),
                    session('i', ['https://accounts.login.dev/login', 'https://login.dev/oauth/authorize', 'https://login.dev/signin']),
                    session('j', ['https://login.dev/login', 'https://login.dev/sso', 'https://login.dev/auth/x'])]
        store = self.store()
        excluded = store.observe(sessions, CFG)
        data = store.data()
        self.assertEqual(sorted(data['sites']), ['jvns.ca'])
        site = data['sites']['jvns.ca']
        self.assertEqual((site['mentions'], site['sessions'], site['projects'], site['enabled']), (3, 2, ['tide'], True))
        # github.com appears in one session only, so it is below the threshold rather than excluded.
        self.assertEqual(excluded, {'acme.com': 'intranet-pattern'})
        self.assertEqual(data['excluded'], {'intranet-pattern': 1})
        self.assertNotIn('c', data['sessions'])

    def test_private_names_are_user_configured(self):
        (self.dir/'site-denylist.json').write_text(json.dumps(['blocked.dev']))
        initial = site_mining.local_names(self.dir, CFG)
        self.assertEqual(exclusion('samplerouter.ai', initial), '')
        self.assertEqual(exclusion('sampleagent2.com', initial), '')
        (self.dir/'private-names.json').write_text(json.dumps(['SampleRouter', 'sampleagent']))
        names = site_mining.local_names(self.dir, CFG)
        self.assertEqual({h: exclusion(h, names) for h in ('blocked.dev', 'samplerouter.ai', 'www.sample-router.io', 'sampleagent2.com', 'jvns.ca')},
                         {'blocked.dev': 'private-name', 'samplerouter.ai': 'private-name', 'www.sample-router.io': 'private-name',
                          'sampleagent2.com': 'private-name', 'jvns.ca': ''})

    def test_session_project_names_are_private(self):
        link = lambda h: [f'https://{h}/a', f'https://{h}/b']
        store = self.store()
        excluded = store.observe([session('a', link('tide-docs.dev')), session('b', link('tide-docs.dev'))], CFG)
        self.assertEqual(excluded, {'tide-docs.dev': 'private-name'})

    def test_feed_autodiscovery_and_user_choices(self):
        fetch = Fetch({'https://jvns.ca/': HOME, 'https://jvns.ca/atom/everything/': RSS,
                       'https://quiet.dev/': b'<html></html>', 'https://quiet.dev/index.xml': RSS.replace(b'<item>', b'<x>').replace(b'</item>', b'</x>'),
                       'https://paths.dev/': OSError('down'), 'https://paths.dev/rss.xml': RSS,
                       'https://offsite.dev/': b'<html><link rel="alternate" type="application/rss+xml" href="https://tracker.example.net/feed"></html>'})
        store = self.store(fetch)
        sessions = [session(s, [f'https://{h}/{s}{i}' for h in ('jvns.ca', 'quiet.dev', 'paths.dev', 'offsite.dev') for i in range(2)])
                    for s in 'ab']
        store.observe(sessions, CFG)
        results = store.discover()
        self.assertEqual({d: r['status'] for d, r in results.items()},
                         {'jvns.ca': 'ok', 'quiet.dev': 'none', 'paths.dev': 'ok', 'offsite.dev': 'none'})
        self.assertNotIn('https://tracker.example.net/feed', fetch.urls)
        self.assertEqual(results['jvns.ca']['feedUrl'], 'https://jvns.ca/atom/everything/')
        self.assertEqual(results['jvns.ca']['scope'], 'connection')
        feeds = store.feeds()
        self.assertEqual([f[0] for f in feeds], ['site-paths-dev', 'site-jvns-ca'] if feeds[0][0] == 'site-paths-dev' else ['site-jvns-ca', 'site-paths-dev'])
        self.assertTrue(all(f[2] == site_mining.CATEGORY and f[4] == 'connection' for f in feeds))
        # Probes are cached: nothing is due again right away.
        self.assertEqual(store.due(), [])
        public = store.public()
        self.assertEqual((len(public['feeds']), public['withoutFeed']), (2, 2))
        store.update('paths.dev', 'disable')
        self.assertEqual([f[0] for f in store.feeds()], ['site-jvns-ca'])
        store.update('jvns.ca', 'remove')
        store.observe(sessions, CFG)
        self.assertEqual(store.feeds(), [])
        self.assertEqual(store.public()['removed'], 1)
        store.update('paths.dev', 'enable')
        self.assertEqual([f[0] for f in store.feeds()], ['site-paths-dev'])
        with self.assertRaises(ValueError): store.update('paths.dev', 'delete')

    def test_a_site_resolving_to_a_private_address_is_dropped(self):
        store = self.store(Fetch({'https://split.dev/': PrivateAddress('non-global address')}))
        sessions = [session(s, ['https://split.dev/a', 'https://split.dev/b']) for s in 'ab']
        store.observe(sessions, CFG)
        self.assertEqual(store.discover(), {'split.dev': {'status': 'private-network'}})
        store.observe(sessions, CFG)
        self.assertEqual((store.feeds(), store.due(), store.data()['excluded']), ([], [], {'private-network': 1}))

    def test_fetch_public_refuses_non_public_targets(self):
        for url in ('http://jvns.ca/', 'https://localhost/', 'https://10.0.0.8/', 'https://wiki.corp.acme.com/', 'https://x.larkoffice.com/'):
            with self.assertRaises(PrivateAddress, msg=url): fetch_public(url)
        with patch('tide.sources.site_mining.socket.getaddrinfo', return_value=[(2, 1, 6, '', ('10.1.2.3', 443))]):
            with self.assertRaises(PrivateAddress): fetch_public('https://rebind.dev/')

    def test_discovered_feeds_join_the_catalog_and_disabling_needs_no_refetch(self):
        self.assertFalse(DEFAULTS['siteMining'])
        fetch = Fetch({'https://jvns.ca/': HOME, 'https://jvns.ca/atom/everything/': RSS})
        sites = self.store(fetch)
        sessions = [session(s, ['https://jvns.ca/a', 'https://jvns.ca/b']) for s in 'ab']
        sites.observe(sessions, CFG); sites.discover()
        self.assertEqual(DiscoveryStore(self.dir, sites=sites, request={"language":"en"}).feeds(), EN_FEEDS)
        self.assertFalse(sites.public()['feeds'][0]['enabled'])
        sites.update('jvns.ca', 'enable')
        self.assertTrue(sites.public()['feeds'][0]['enabled'])
        # Site mining stays off by default until explicitly enabled in settings.
        self.assertEqual(DiscoveryStore(self.dir, sites=sites, request={"language":"en"}).feeds(), EN_FEEDS)
        SettingsStore(self.dir).set('siteMining', True)
        calls = []
        fetcher = lambda feed: calls.append(feed[0]) or [{'id': f'{feed[0]}-1', 'source': feed[1], 'title': 't', 'url': 'https://x.dev/1'}]
        store = DiscoveryStore(self.dir, fetcher, sites=sites, request={"language":"en"})
        first = store.load()
        self.assertEqual(len(calls), len(EN_FEEDS)+1)
        self.assertIn('site-jvns-ca', first['feedIds'])
        self.assertEqual({x['feedId'] for x in first['items'] if x['feedId'].startswith('site-')}, {'site-jvns-ca'})
        sites.update('jvns.ca', 'disable')
        again = store.load()
        self.assertEqual(len(calls), len(EN_FEEDS)+1)
        self.assertNotIn('site-jvns-ca', {x['feedId'] for x in again['items']})
        sites.update('jvns.ca', 'enable')
        store.load()
        self.assertEqual(calls[len(EN_FEEDS)+1:], ['site-jvns-ca'])
        self.assertEqual(DiscoveryStore(self.dir, fetcher, sites=False, request={"language":"en"}).feeds(), EN_FEEDS)


class CatalogLoadTests(unittest.TestCase):
    def test_a_slow_feed_keeps_its_last_items_and_does_not_hold_the_rest(self):
        with tempfile.TemporaryDirectory() as tmp:
            slow = {EN_FEEDS[0][0]}
            def fetcher(feed):
                if feed[0] in slow and slow.pop(): time.sleep(.6)
                return [{'id': f'{feed[0]}-{len(slow)}', 'source': feed[1]}]
            store = DiscoveryStore(Path(tmp), fetcher, sites=False, request={"language":"en"})
            first = store.load()
            self.assertEqual(len(first['items']), len(EN_FEEDS))
            data = json.loads((Path(tmp)/'discoveries.json').read_text())
            data['sources'][EN_FEEDS[0][0]]['nextCheck'] = 0
            (Path(tmp)/'discoveries.json').write_text(json.dumps(data))
            slow.add(EN_FEEDS[0][0])
            started = time.monotonic()
            with patch('tide.sources.discovery.LOAD_SECONDS', .2):
                second = store.load()
            self.assertLess(time.monotonic()-started, .55)
            self.assertIn(EN_FEEDS[0][1]+': refresh in progress; using previous entries', second['errors'])
            self.assertIn(f'{EN_FEEDS[0][0]}-0', {x['id'] for x in second['items']})
            self.assertEqual(second['feedCounts'][EN_FEEDS[0][0]], -1)
            deadline = time.monotonic() + 3
            while store.cached()['errors'] and time.monotonic() < deadline:
                time.sleep(.05)
            self.assertEqual(store.cached()['errors'], [])
            self.assertEqual(store.cached()['feedCounts'][EN_FEEDS[0][0]], 1)


if __name__ == '__main__':
    unittest.main()
