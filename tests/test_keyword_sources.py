import hashlib
import json
import re
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from threading import Event
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import tide.sources.keyword_sources as keyword_sources
from tide.sources.keyword_sources import KeywordSources, readme_lead, WINDOWS, _ARXIV, QUERY_LIMITS
from tide.core.settings import DEFAULTS, read_json, write_json
from tide.sources.corpus import build_discovery_store
from tide.sources.social_discovery import CombinedDiscoveryStore, OpenDiscoveryStore, connection_terms, TTL

NOW = time.time()
DAY = 86400
QUOTE = '大小模型级联路由怎么设计？'
SESSION = {'id': 'private-session', 'source': 'Codex', 'title': 'private-title',
           'messages': [{'role': 'user', 'text': QUOTE}]}
ROUTING = {'session_id': 'a', 'keywords': ['模型路由 model routing']}
KV = {'session_id': 'b', 'keywords': ['前缀缓存 KV Cache', '复用 prefix reuse']}
PRIVATE = {'session_id': 'c', 'keywords': ['Aiden 网关', 'HydraFusion', '模型评测 model evaluation', '基准设计 benchmark design'],
           'privateTerms': ['Aiden', 'HydraFusion']}
GREETING = {'session_id': 'd', 'keywords': []}
ABSTRACT = ('We study cascade model routing: a small model answers easy requests and a router escalates hard ones '
            'to a larger model, cutting cost by 40% at equal accuracy.')


def stamp(age):
    return datetime.fromtimestamp(NOW-age, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def atom(*entries):
    body = ''.join(f'<entry><id>{i}</id><published>{p}</published><title>{t}</title><summary>{s}</summary></entry>' for i, p, t, s in entries)
    return f'<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">{body}</feed>'.encode()


ARXIV = atom(('http://arxiv.org/abs/2605.01234v2', stamp(3*DAY), 'Cascade Model Routing at Scale', ABSTRACT),
             ('http://arxiv.org/abs/1901.00001v1', stamp(1200*DAY), 'Old routing paper', ABSTRACT),
             ('http://arxiv.org/api/errors#bad', stamp(DAY), 'Error', 'malformed query ' * 10))
HF = json.dumps([{'paper': {'id': '2605.01234', 'title': 'Cascade Model Routing at Scale', 'summary': ABSTRACT, 'publishedAt': stamp(3*DAY)}},
                 {'paper': {'id': '2604.00002', 'title': 'Model routing with learned deferral', 'summary': ABSTRACT.replace('cascade', 'deferral'),
                            'publishedAt': stamp(20*DAY)}, 'publishedAt': stamp(20*DAY)},
                 {'paper': {'id': 'not-an-id', 'title': 'x', 'summary': ABSTRACT, 'publishedAt': stamp(DAY)}},
                 {'paper': {'id': '2001.00003', 'title': 'Too old', 'summary': ABSTRACT, 'publishedAt': stamp(900*DAY)}}]).encode()
HN = json.dumps({'hits': [
    {'objectID': '101', 'title': 'Show HN: A model routing proxy', 'url': None, 'points': 40, 'created_at_i': int(NOW-5*DAY),
     'story_text': '<p>' + 'Our model routing proxy sends easy prompts to a small model and escalates hard ones. ' * 4 + '</p>'},
    {'objectID': '102', 'title': 'First principles of model routing', 'url': 'https://blog.example.com/routing', 'points': 55,
     'created_at_i': int(NOW-9*DAY), 'story_text': None},
    {'objectID': '103', 'title': 'Routing, but no page text', 'url': 'https://empty.example.com/post', 'points': 30, 'created_at_i': int(NOW-9*DAY)},
    {'objectID': '104', 'title': 'Low points', 'url': None, 'points': 2, 'created_at_i': int(NOW-DAY), 'story_text': 'model routing ' * 30},
    {'objectID': '105', 'title': 'Private host link', 'url': 'https://intranet.local/post', 'points': 90, 'created_at_i': int(NOW-DAY)},
    {'objectID': '106', 'title': 'Two years old', 'url': None, 'points': 90, 'created_at_i': int(NOW-800*DAY), 'story_text': 'model routing ' * 30},
]}).encode()
GITHUB = json.dumps({'items': [
    {'full_name': 'acme/router', 'html_url': 'https://github.com/acme/router', 'description': 'A cascade model routing gateway for LLM inference.',
     'pushed_at': stamp(2*DAY), 'stargazers_count': 900},
    {'full_name': 'acme/fork', 'html_url': 'https://github.com/acme/fork', 'description': 'A forked model routing gateway copy.', 'fork': True,
     'pushed_at': stamp(2*DAY)},
    {'full_name': 'acme/tiny', 'html_url': 'https://github.com/acme/tiny', 'description': 'router', 'pushed_at': stamp(2*DAY)},
    {'full_name': 'acme/stale', 'html_url': 'https://github.com/acme/stale', 'description': 'A model routing gateway nobody maintains.',
     'pushed_at': stamp(400*DAY)},
]}).encode()
README = ('# Router\n\n[![build](https://img.shields.io/badge.svg)](https://ci)\n\n'
          'Router picks the cheapest model routing target that can answer each request, escalating hard requests to a larger model.\n\n'
          '```bash\npip install router\n```\n\n| a | b |\n|---|---|\n\n'
          '<p align="center">It measures cost and latency per route, and falls back when a provider times out or returns an error.</p>\n'
          'See the [docs](https://example.com/docs) for details on how the cascade model routing thresholds are tuned per workload.\n').encode()
ANSWER = '<p>Route by predicted difficulty: score each request with a small classifier and escalate above a threshold. ' * 3 + '</p><pre><code>router.route(x)</code></pre>'
SE_SEARCH = json.dumps({'items': [
    {'question_id': 11, 'title': 'How do I route requests between a small and a large model?', 'score': 7, 'answer_count': 2,
     'creation_date': int(NOW-90*DAY), 'body': '<p>I want cheap requests on a small model.</p><pre><code>secret()</code></pre>'},
    {'question_id': 12, 'title': 'Downvoted question', 'score': -1, 'answer_count': 1, 'creation_date': int(NOW-DAY), 'body': 'x'},
    {'question_id': 13, 'title': 'Answer too short', 'score': 5, 'answer_count': 1, 'creation_date': int(NOW-DAY), 'body': '<p>y</p>'},
]}).encode()
SE_ANSWERS = json.dumps({'items': [{'question_id': 11, 'score': 9, 'is_accepted': True, 'body': ANSWER},
                                   {'question_id': 11, 'score': 1, 'body': '<p>short</p>'},
                                   {'question_id': 13, 'score': 1, 'body': '<p>too short</p>'}]}).encode()
PAGE = 'The article explains model routing: how a router predicts difficulty and escalates only hard requests. ' * 6


class FakeHTTP:
    def __init__(self, fail=None, gate=None):
        self.sent, self.fail, self.gate = [], dict(fail or {}), gate
    def __call__(self, url, accept):
        self.sent.append(url)
        host = urlsplit(url).hostname
        if self.gate is not None and host in self.gate[0]: self.gate[1].wait(timeout=10)
        if host in self.fail: raise self.fail[host]
        if host == 'api.stackexchange.com': return SE_ANSWERS if '/answers' in url else SE_SEARCH
        return {'export.arxiv.org': ARXIV, 'huggingface.co': HF, 'hn.algolia.com': HN, 'api.github.com': GITHUB,
                'raw.githubusercontent.com': README}[host]


class FakeArticles:
    def __init__(self): self.urls = []
    def enrich(self, items, limit=12):
        self.urls += [m['url'] for m in items]
        return [{**m, 'text': PAGE+'\n\nOriginal discovery excerpt:\n'+m['text'], 'evidenceType': 'page-excerpt'}
                if m['url'] == 'https://blog.example.com/routing' else m for m in items]


def reset_limits():
    for window in WINDOWS.values(): window.calls, window.blocked = [], 0
    _ARXIV['last'] = 0.0


class KeywordSourceTests(unittest.TestCase):
    def setUp(self):
        reset_limits()
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.dir, self.now = Path(self.tmp.name), [NOW]

    def sources(self, http=None, articles=None):
        self.http, self.articles = http or FakeHTTP(), articles or FakeArticles()
        return KeywordSources(self.dir, self.http, self.articles, clock=lambda: self.now[0], sleep=lambda _: None)

    def by(self, result, source):
        return {m['title']: m for m in result['items'] if m['supplySource'] == source}

    def test_a_paper_from_the_arxiv_feed_and_from_hugging_face_is_one_item(self):
        from tide.sources.discovery import FEEDS, parse_feed
        from tide.sources.provenance import merge_materials
        feed = ('<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Cascade Model Routing at Scale</title>'
                f'<link rel="alternate" href="http://arxiv.org/abs/2605.01234v3"/><published>{stamp(3*DAY)}</published>'
                f'<summary>{ABSTRACT}</summary></entry></feed>').encode()
        [rss] = parse_feed(feed, ('arxiv-ai', 'arXiv', 'Research', 'https://export.arxiv.org/api/query'), NOW)
        hf = keyword_sources.parse_hf(HF, NOW)[0]
        self.assertEqual((rss['url'], rss['id']), (hf['url'], hf['id']))
        merged = merge_materials([rss, hf])
        self.assertEqual(len(merged), 1)

    def test_each_source_is_parsed_into_connection_materials(self):
        [paper] = keyword_sources.parse_arxiv(ARXIV, NOW)  # old and API-error entries dropped
        self.assertEqual((paper['url'], paper['source'], paper['title'], paper['text'], paper['kind'], paper['scope'], paper['evidenceType']),
                         ('https://arxiv.org/abs/2605.01234', 'arXiv', 'Cascade Model Routing at Scale', ABSTRACT, 'research', 'connection', 'abstract'))
        self.assertEqual(paper['id'], 'web-'+hashlib.sha256(paper['url'].encode()).hexdigest()[:20])
        self.assertTrue(paper['published'].startswith(stamp(3*DAY)[:10]))
        self.assertEqual([(m['url'], m['discussionUrl'], m['source']) for m in keyword_sources.parse_hf(HF, NOW)],
                         [('https://arxiv.org/abs/2605.01234', 'https://huggingface.co/papers/2605.01234', 'Hugging Face Papers'),
                          ('https://arxiv.org/abs/2604.00002', 'https://huggingface.co/papers/2604.00002', 'Hugging Face Papers')])
        result = self.sources().search([('model routing', ['model routing'])])
        hn, github = self.by(result, 'hn'), self.by(result, 'github')
        # The same paper from Hugging Face resolves to the arXiv page and is one item.
        self.assertEqual(sorted(m['url'] for m in result['items'] if m['kind'] == 'research'),
                         ['https://arxiv.org/abs/2604.00002', 'https://arxiv.org/abs/2605.01234'])
        self.assertEqual((result['sources']['arxiv']['accepted'], result['sources']['hf']['accepted']), (1, 2))
        # HN: self-post text, or the fetched article lead for link posts; nothing without real text.
        self.assertEqual(sorted(hn), ['First principles of model routing', 'Show HN: A model routing proxy'])
        post, link = hn['Show HN: A model routing proxy'], hn['First principles of model routing']
        self.assertEqual((post['url'], post['evidenceType'], post['source']), ('https://news.ycombinator.com/item?id=101', 'post-text', 'Hacker News'))
        self.assertNotIn('<p>', post['text'])
        self.assertEqual((link['url'], link['discussionUrl'], link['evidenceType'], link['text']),
                         ('https://blog.example.com/routing', 'https://news.ycombinator.com/item?id=102', 'page-excerpt', PAGE))
        self.assertEqual(self.articles.urls, ['https://blog.example.com/routing', 'https://empty.example.com/post'])
        self.assertEqual(result['sources']['hn']['returned'], 3)
        # GitHub: forks, stubs and stale repositories dropped; README lead cleaned into prose.
        repo = github['acme/router']
        self.assertEqual(list(github), ['acme/router'])
        self.assertEqual((repo['url'], repo['evidenceType'], repo['source']), ('https://github.com/acme/router', 'repo-readme', 'GitHub'))
        self.assertTrue(repo['text'].startswith('A cascade model routing gateway for LLM inference.\n\nRouter picks'))
        for noise in ('```', 'pip install', 'shields.io', '](', '<p', '| a'):
            self.assertNotIn(noise, repo['text'])
        self.assertIn('falls back when a provider times out', repo['text'])

    def test_results_are_cached_per_source_and_query_for_a_day(self):
        sources = self.sources()
        first = sources.search([('model routing', ['model routing'])])
        calls = len(self.http.sent)
        self.assertTrue(all(first['sources'][s]['queried'] == 1 for s in keyword_sources.SOURCES))
        self.now[0] += 23*3600
        again = sources.search([('Model  Routing', ['Model Routing'])])
        self.assertEqual((len(self.http.sent), again['items']), (calls, []))
        self.assertTrue(all(again['sources'][s] == {**again['sources'][s], 'queried': 0, 'cached': 1} for s in keyword_sources.SOURCES))
        # Cached items remain in the pool that feeds every batch's connection supply.
        self.assertEqual({m['id'] for m in sources.pool()}, {m['id'] for m in first['items']})
        self.now[0] += 2*3600
        stale = sources.search([('model routing', ['model routing'])])
        self.assertGreater(len(self.http.sent), calls)
        self.assertEqual(stale['sources']['arxiv']['queried'], 1)
        self.now[0] += 8*DAY
        self.assertEqual(sources.pool(), [])

    def test_a_failing_source_does_not_affect_the_others_and_is_retried(self):
        failing = FakeHTTP(fail={'api.github.com': HTTPError('u', 503, 'down', {}, None), 'export.arxiv.org': TimeoutError()})
        sources = self.sources(failing)
        result = sources.search([('model routing', ['model routing'])])
        self.assertEqual({s: result['sources'][s]['errors'] for s in keyword_sources.SOURCES},
                         {'arxiv': 1, 'hn': 0, 'github': 1, 'hf': 0, 'se': 0})
        self.assertEqual((result['sources']['arxiv']['errorType'], result['sources']['github']['errorType']), ('TimeoutError', 'HTTPError'))
        self.assertEqual({m['supplySource'] for m in result['items']}, {'hn', 'hf', 'se'})
        sources.http = FakeHTTP()
        retry = sources.search([('model routing', ['model routing'])])
        self.assertEqual({s: (retry['sources'][s]['queried'], retry['sources'][s]['cached']) for s in keyword_sources.SOURCES},
                         {'arxiv': (1, 0), 'hn': (0, 1), 'github': (1, 0), 'hf': (0, 1), 'se': (0, 1)})
        self.assertIn('acme/router', self.by(retry, 'github'))

    def test_rate_limits_are_respected_within_and_across_calls(self):
        sleeps = []
        sources = self.sources()
        sources.sleep = sleeps.append
        pairs = [(f'model routing {i}', ['model routing', f'topic {i}']) for i in range(8)]
        result = sources.search(pairs)
        self.assertEqual({s: result['sources'][s]['queried'] for s in keyword_sources.SOURCES}, QUERY_LIMITS)
        self.assertEqual(result['sources']['github']['deferred'], 8-QUERY_LIMITS['github'])
        # arXiv calls are spaced by ARXIV_GAP; the first of the process is not delayed.
        self.assertEqual(len(sleeps), QUERY_LIMITS['arxiv'])
        self.assertEqual(sum(s > 3 for s in sleeps), QUERY_LIMITS['arxiv']-1)
        # A GitHub 403 stops further GitHub calls for a while instead of hammering it.
        reset_limits()
        sources.http = FakeHTTP(fail={'api.github.com': HTTPError('u', 403, 'rate limited', {}, None)})
        sources.search([('prefix caching', ['prefix caching'])])
        sources.http = FakeHTTP()
        blocked = sources.search([('agent memory', ['agent memory'])])
        self.assertEqual((blocked['sources']['github']['errors'], blocked['sources']['github']['errorType']), (1, 'RuntimeError'))
        self.assertFalse(any('api.github.com' in u for u in sources.http.sent))

    def test_only_sanitized_query_strings_leave_the_process(self):
        pairs = connection_terms([ROUTING, KV, PRIVATE, GREETING, {**ROUTING, 'session_id': 'e', 'keywords': ['任务难度 标注']}], limit=10)
        self.assertEqual(pairs, [('model routing', ['model routing']), ('KV Cache prefix reuse', ['KV Cache', 'prefix reuse']),
                                 ('model evaluation benchmark design', ['model evaluation', 'benchmark design']), ('任务难度标注', ['任务难度标注'])])
        allowed = {v for q, terms in pairs for v in (q, *terms)}
        result = self.sources().search(pairs)
        self.assertEqual(result['queries'], 3)  # a query without Latin letters is not sent to English APIs
        named = ('raw.githubusercontent.com', 'api.stackexchange.com/2.3/questions/')
        api = [u for u in self.http.sent if not any(n in u for n in named)]
        # arXiv searches the single lower-case words of each term.
        allowed |= {w for t in allowed for w in t.lower().split()}
        for url in api:
            params = parse_qs(urlsplit(url).query)
            user = params.get('q', []) + params.get('query', []) + params.get('search_query', []) + params.get('title', [])
            self.assertEqual(len(user), 1, url)
            text = user[0].split(' AND submittedDate')[0].split(' pushed:>')[0]
            text = text.replace('(', '').replace(')', '').replace('abs:', '')
            pieces = {p.strip('"') for p in text.replace(' AND ', '|').replace(' OR ', '|').split('|')}
            self.assertTrue(pieces <= allowed, (url, pieces))
        # Everything else is a public page named by an API response, not by the user.
        self.assertTrue(all(re.match(r'https://(raw\.githubusercontent\.com/acme/router/|api\.stackexchange\.com/2\.3/questions/11;13/answers\?)', u)
                            for u in self.http.sent if u not in api))
        sent = json.dumps([*self.http.sent, *self.articles.urls], ensure_ascii=False)
        for private in ('Aiden', 'HydraFusion', '网关', 'private-title', QUOTE, '模型路由', '大小模型', '任务难度', 'session', SESSION['id']+'/'):
            self.assertNotIn(private, sent)

    def test_stack_overflow_questions_carry_their_top_answer(self):
        result = self.sources().search([('model routing', ['model routing'])])
        [qa] = self.by(result, 'se').values()
        self.assertEqual((qa['url'], qa['source'], qa['kind'], qa['evidenceType']),
                         ('https://stackoverflow.com/questions/11', 'Stack Overflow', 'community', 'qa-answer'))
        self.assertIn('Top answer:\nRoute by predicted difficulty', qa['text'])
        self.assertNotIn('secret()', qa['text'])
        self.assertNotIn('router.route', qa['text'])
        self.assertEqual({m['url'] for m in result['items'] if m['url'].startswith('https://arxiv.org/abs/2605.01234')}, {'https://arxiv.org/abs/2605.01234'})
        # Semantic Scholar and DEV are no longer queried.
        self.assertFalse(any(h in u for u in self.http.sent for h in ('semanticscholar', 'dev.to')))

    def test_loosened_queries_search_words_per_term(self):
        query = parse_qs(urlsplit(keyword_sources.arxiv_query(['context selection', 'the conversation summarization'], NOW)).query)
        self.assertEqual(query['sortBy'], ['relevance'])
        search, window = query['search_query'][0].split(' AND submittedDate:')
        # Every word of one term, either term; stopwords dropped; three years back.
        self.assertEqual(search, '((abs:context AND abs:selection) OR (abs:conversation AND abs:summarization))')
        start = datetime.strptime(window[1:9], '%Y%m%d').replace(tzinfo=timezone.utc).timestamp()
        self.assertAlmostEqual((NOW-start)/DAY, keyword_sources.ARXIV_DAYS, delta=1.5)
        # Stack Overflow: one title search per term, not the joined query.
        sources = self.sources()
        sources.search([('context selection summarization', ['context selection', 'summarization'])])
        titles = [parse_qs(urlsplit(u).query).get('title', [''])[0] for u in self.http.sent if '/search/advanced' in u]
        self.assertEqual(titles, ['context selection', 'summarization'])

    def test_readme_lead_keeps_prose_only(self):
        lead = readme_lead(README.decode())
        self.assertEqual(lead.splitlines()[0], 'Router picks the cheapest model routing target that can answer each request, escalating hard requests to a larger model.')
        self.assertEqual(len(lead.splitlines()), 3)


    def test_disabled_open_search_sends_no_keyword_request(self):
        store = build_discovery_store(self.dir, {**DEFAULTS, 'socialSearch': False}, model=lambda *a, **k: None)
        self.assertFalse(getattr(store, 'has_keywords', False))
        enabled = build_discovery_store(self.dir, DEFAULTS, model=type('M', (), {'search_public': lambda *a, **k: {'results': [], 'searchCount': 0}})())
        self.assertTrue(enabled.has_keywords)

    def test_stopword_only_arxiv_terms_skip_empty_network_query_and_bad_urls_do_not_crash_identity(self):
        from tide.sources.keyword_sources import arxiv_query
        from tide.sources.source_identity import article_key
        from tide.sources.provenance import merge_materials
        self.assertEqual(arxiv_query(['in a', 'to the'], NOW), '')
        called = []
        store = KeywordSources(self.dir, http=lambda *a: called.append(a) or b'')
        self.assertEqual(store.fetch('arxiv', 'in a', ['in a', 'to the'], NOW), ([], 0))
        self.assertEqual(called, [])
        self.assertEqual(article_key('https://[invalid-ipv6/path'), 'https://[invalid-ipv6/path')
        merged = merge_materials([{'id': 'bad', 'url': 'https://[invalid-ipv6/path', 'text': 'body'}])
        self.assertEqual(len(merged), 1)

    def test_github_filters_low_star_and_spam_repos_and_reads_lowercase_readme(self):
        payload = json.dumps({'items': [
            {'full_name': 'org/notable-agent', 'html_url': 'https://github.com/org/notable-agent',
             'description': 'An open-source AI agent browser runtime with deterministic replay.',
             'pushed_at': stamp(2*DAY), 'stargazers_count': 180},
            {'full_name': 'user/low-stars', 'html_url': 'https://github.com/user/low-stars',
             'description': 'A tiny personal experiment with twelve stars.',
             'pushed_at': stamp(2*DAY), 'stargazers_count': 12},
            {'full_name': 'spam/GTA-6-Download-Torrent', 'html_url': 'https://github.com/spam/GTA-6-Download-Torrent',
             'description': 'Free download cracked torrent installer package.',
             'pushed_at': stamp(2*DAY), 'stargazers_count': 500},
        ]}).encode()
        parsed = keyword_sources.parse_github(payload, NOW)
        self.assertEqual([m['title'] for m in parsed], ['org/notable-agent'])
        self.assertEqual(parsed[0]['stars'], 180)

        def http(url, accept):
            if 'api.github.com' in url:
                return payload
            if url.endswith('/README.md'):
                raise HTTPError(url, 404, 'not found', {}, None)
            if url.endswith('/readme.md'):
                return README
            raise AssertionError(url)

        store = KeywordSources(self.dir, http=http, clock=lambda: NOW)
        items, _ = store.fetch('github', 'agent browser', ['agent browser'], NOW)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]['evidenceType'], 'repo-readme')


if __name__ == '__main__':
    unittest.main()
