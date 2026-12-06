"""Core contracts for discovery, session sampling, settings, model transport and SSE."""
import json
import os
import random
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread, Lock
from unittest.mock import patch

from tide.sources.discovery import FEEDS, parse_feed, DiscoveryStore, is_research, CATALOG_VERSION
from tide.recommendation.rules.diversity import spread_materials
from tide.app.application import Application
from tide.app.web_feed import WebFeedService
from tide.core.model_schemas import TOPIC_SCHEMA
from tide.sessions.session_selection import CACHED_WEIGHT, select_sessions, eligible_sessions, likely_sessions, session_weight
from tide.core.providers import ModelClient
from tide.recommendation.rules.candidate_rules import rank_candidates
from test_materials import SEEDS
from tide.core.settings import DEFAULTS, SettingsStore, validate_settings, write_json
from tide.sessions.session_signals import session_signals

QUOTE = '我正在探索一种尚未解决的科研问题，希望设计一个实验。'
SOURCE = {'id': 'session-private', 'source': 'Codex', 'title': 'private-secret', 'messages': [{'role': 'user', 'text': QUOTE},
          {'role': 'assistant', 'text': '助手建议优先选择控制变量实验，但用户尚未表示接受。'}]}


def topic(direction='自由探索', title='重新度量时间，会改变我们的生活选择吗？'):
    return {'title': title, 'hook': '从生活与时间的关系中提出一个不同的问题。', 'why': '自由探索，不依赖过去的对话。',
            'opening': '请与我聊聊这个问题，先提出一个具体的切口。', 'category': '认知升级', 'direction': direction, 'value': .8,
            'references': [] if direction == '自由探索' else [{'session_id': SOURCE['id'], 'quote': QUOTE}],
            'externalReferences': [{'web_id': SEEDS[-1]['id'], 'quote': SEEDS[-1]['text']}]}


def public_materials():
    return [{**seed, 'id': f'web-{i}', 'seed': False, 'source': f'Publisher {i}',
             'url': f'https://publisher-{i}.example/article'} for i, seed in enumerate(SEEDS)]


class CoreContractTests(unittest.TestCase):
    def test_semantic_research_label_is_used_after_public_search(self):
        paper = {**public_materials()[0], 'id': 'journal-paper', 'kind': 'editorial',
                 'url': 'https://journal.example/article', 'content': {'kind': 'research'}}
        self.assertTrue(is_research(paper))

    def test_topic_schema_opening_is_strict_compatible(self):
        def strict(node):
            if node.get('type') == 'object':
                self.assertIs(node['additionalProperties'], False)
                self.assertEqual(sorted(node['required']), sorted(node['properties']))
                for child in node['properties'].values():
                    strict(child)
            elif node.get('type') == 'array':
                strict(node['items'])
        strict(TOPIC_SCHEMA)
        opening = TOPIC_SCHEMA['properties']['candidates']['items']['properties']['opening']
        self.assertEqual(sorted(opening['properties']), ['intent', 'notes', 'questions', 'readSource'])
        self.assertEqual((opening['properties']['questions']['maxItems'], opening['properties']['notes']['maxItems']), (5, 3))

    def test_linked_exploration_requires_external_links(self):
        self.assertEqual(rank_candidates({'candidates': [topic()]}, [], [], materials=SEEDS,
                                         require_external_links=True), [])

    def test_materials_cannot_be_dominated_by_papers(self):
        paper = lambda i, q: {'id': f'q{i}', 'title': f'paper {i}', 'source': 'arXiv', 'url': f'https://arxiv.org/abs/{i}',
                              'content': {'kind': 'research', 'quality': q, 'area': f'area-{i}', 'topic': f'topic-{i}'}}
        blog = {'id': 'b', 'title': 'blog', 'source': 'Blog', 'url': 'https://blog.example/post',
                'content': {'kind': 'explanation', 'quality': .7, 'area': 'area-b', 'topic': 'topic-b'}}
        self.assertEqual([m['id'] for m in spread_materials([paper(1, .8), blog], [], 1, [paper(0, .8)])], ['b'])
        self.assertEqual([m['id'] for m in spread_materials([paper(1, 1.0), blog], [], 1, [paper(0, .8)])], ['q1'])
        self.assertEqual(len(spread_materials([paper(i, .8) for i in range(1, 4)], [], 3, [paper(0, .8)])), 3)

    def test_feed_round_robin_and_catalog_cache_invalidation(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            (path/'discoveries.json').write_text(json.dumps({'checkedAt': time.time(), 'items': [{'id': 'old'}]}))
            calls = []
            def fetch(feed):
                calls.append(feed[0])
                return [{'id': f'{feed[0]}-{i}', 'source': feed[1]} for i in range(30)]
            store = DiscoveryStore(path, fetch)
            active_feeds = store.feeds()
            data = store.load()
            self.assertEqual(len(calls), len(active_feeds))
            self.assertEqual(data['catalogVersion'], CATALOG_VERSION)
            self.assertEqual({x['source'] for x in data['items']}, {f[1] for f in active_feeds})
            self.assertLessEqual(sum(x['source'] == 'arXiv · AI' for x in data['items']), 6)
            store.load()
            self.assertEqual(len(calls), len(active_feeds))

    def test_recommendation_allows_several_papers_but_no_repeated_material(self):
        materials = [dict(x, id=f'p{i}', kind='research', source='arXiv', url=f'https://arxiv.org/abs/{i}') for i, x in enumerate(SEEDS[:3])]
        for x in materials:
            x['seed'] = False
        titles = ['让闹钟只在你醒着时响起', '用旧键盘造一台会唱歌的机器', '只删一个按钮会让软件更好用吗', '怎么给陌生人设计一场寻宝游戏', '为什么楼下的小店总有人排队']
        candidates = []
        for i, title in enumerate(titles):
            item = topic(title=title)
            material = materials[i] if i < 3 else SEEDS[-1]
            item['externalReferences'] = [{'web_id': material['id'], 'quote': material['text']}]
            candidates.append(item)
        ranked = rank_candidates({'candidates': candidates}, [], [], materials=materials+SEEDS, targets={'自由探索': 6})
        self.assertEqual(sum(any(is_research(r) for r in t['externalReferences']) for t in ranked), 3)
        self.assertEqual(len(ranked), 4)
        previous = [{'title': '另一个完全不同的旧标题', 'externalIds': [materials[0]['id']]}]
        self.assertEqual(rank_candidates({'candidates': [candidates[0]]}, [], previous, materials=materials), [])

    def test_no_history_has_real_exploration_and_strict_evidence(self):
        valid = topic()
        forged = topic(title='伪造的外部引用')
        forged['externalReferences'][0]['quote'] = '这段引文其实根本不在提供的材料里'
        fake_bridge = topic('连接新发现', '常青题库不能冒充新项目')
        cross = topic(title='自由探索不能携带个人历史')
        cross['references'] = [{'session_id': SOURCE['id'], 'quote': QUOTE}]
        out = rank_candidates({'candidates': [valid, forged, fake_bridge, cross]}, [SOURCE], [], materials=SEEDS)
        self.assertEqual([t['title'] for t in out], [valid['title']])

    def test_recent_selection_exclusions_and_project_diversity(self):
        now = datetime.now(timezone.utc)
        items = [{'id': str(i), 'source': 'Codex', 'title': '研究问题', 'messageCount': 5,
                  'cwd': '/work/'+('a' if i < 10 else 'b'), 'updated': (now-timedelta(minutes=i)).isoformat()} for i in range(16)]
        items.append({**items[0], 'id': 'old', 'updated': (now-timedelta(days=40)).isoformat()})
        cfg = {**DEFAULTS, 'excludedProjects': ['/work/b']}
        self.assertEqual(len(select_sessions(items, cfg)), 4)
        self.assertEqual(len(select_sessions(items, cfg, per_project=6)), 6)
        cfg['selectedIds'] = ['old']
        self.assertNotIn('old', [s['id'] for s in select_sessions(items, cfg)])
        self.assertEqual(len(select_sessions(items, cfg)), 4)
        self.assertIsNone(validate_settings(cfg)['selectedIds'])
        cfg['sources'] = []
        self.assertEqual(select_sessions(items, cfg), [])

    def test_sampling_varies_without_replacement_and_preserves_scope(self):
        now = datetime.now(timezone.utc)
        items = [{'id': str(i), 'source': 'Codex', 'title': '研究问题', 'messageCount': 5,
                  'cwd': f'/work/{i % 20}', 'updated': (now-timedelta(hours=i)).isoformat()} for i in range(60)]
        items += [{**items[0], 'id': 'short', 'messageCount': 1}, {**items[0], 'id': 'excluded', 'cwd': '/secret'}]
        cfg = {**DEFAULTS, 'sources': ['Codex'], 'selectedIds': [], 'excludedProjects': ['/secret']}
        rng = random.Random(87)
        draws = [select_sessions(items, cfg, now.timestamp(), rng) for _ in range(60)]
        self.assertGreater(len({frozenset(s['id'] for s in draw) for draw in draws}), 50)
        for draw in draws:
            self.assertEqual(len({s['id'] for s in draw}), 12)
            self.assertTrue(all(s['id'].isdigit() for s in draw))
            self.assertTrue(all(sum(s['cwd'] == p for s in draw) <= 4 for p in {s['cwd'] for s in draw}))
        recent = [s['id'] for s in draws[0]]
        baseline = sum(len(set(recent) & {s['id'] for s in select_sessions(items, cfg, now.timestamp(), rng)}) for _ in range(200))
        cooled = sum(len(set(recent) & {s['id'] for s in select_sessions(items, cfg, now.timestamp(), rng, recent)}) for _ in range(200))
        self.assertLess(cooled, baseline*.7)
        self.assertEqual(len(eligible_sessions(items, cfg, now.timestamp())), 60)

    def test_sessions_with_a_valid_cached_profile_are_drawn_a_little_more(self):
        now = datetime.now(timezone.utc)
        items = [{'id': str(i), 'source': 'Codex', 'title': '研究问题', 'messageCount': 4,
                  'cwd': f'/project/{i}', 'updated': now.isoformat()} for i in range(40)]
        cfg = {**DEFAULTS, 'sources': ['Codex'], 'selectedIds': []}
        weight = session_weight(items, now.timestamp(), cached_ids={'0'})
        self.assertAlmostEqual(weight(items[0])/weight(items[1]), CACHED_WEIGHT)
        self.assertEqual(likely_sessions(items, cfg, recent_ids={'1'}, cached_ids={'2'}, now=now.timestamp())[0], '2')
        self.assertEqual(likely_sessions(items, cfg, recent_ids={'1'}, now=now.timestamp())[-1], '1')
        rng, cached = random.Random(5), {str(i) for i in range(10)}
        plain = sum(len(cached & {s['id'] for s in select_sessions(items, cfg, now.timestamp(), rng)}) for _ in range(300))
        boosted = sum(len(cached & {s['id'] for s in select_sessions(items, cfg, now.timestamp(), rng, cached_ids=cached)}) for _ in range(300))
        self.assertGreater(boosted, plain*1.1)

    def test_rss_dates_html_and_untrusted_urls(self):
        data = b'<rss><channel><item><title>Topic</title><link>https://example.com/a</link><description>&lt;b&gt;Useful description&lt;/b&gt;</description><pubDate>invalid</pubDate></item><item><title>Bad</title><link>javascript:alert(1)</link><description>Bad</description></item></channel></rss>'
        rows = parse_feed(data, FEEDS[0])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['text'], 'Useful description')
        self.assertEqual(rows[0]['published'], '')
        with self.assertRaises(ValueError):
            parse_feed(b'<!DOCTYPE x><rss/>', FEEDS[0])

    def test_rss_uses_article_body_instead_of_teaser(self):
        data = b'''<rss xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel><item>
        <title>Container queries</title><link>https://example.com/article</link>
        <description>Read more...</description><content:encoded><![CDATA[
        <p>Container queries respond to the size of a parent element, rather than the viewport.</p>
        <script>unwanted script</script><p>An HTML example: <!DOCTYPE html></p>
        ]]></content:encoded></item></channel></rss>'''
        item = parse_feed(data, FEEDS[1])[0]
        self.assertIn('size of a parent element', item['text'])
        self.assertNotIn('unwanted script', item['text'])
        self.assertEqual(item['evidenceType'], 'feed-body')
        atom = b'''<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Science</title>
        <link href="https://example.com/science"/><summary>A teaser</summary>
        <content type="html">A substantive explanation of a particular scientific phenomenon.</content></entry></feed>'''
        self.assertIn('substantive explanation', parse_feed(atom, FEEDS[1])[0]['text'])
        with self.assertRaises(ValueError):
            parse_feed(b'<!DOCTYPE rss [<!ENTITY x "expansion">]><rss>&x;</rss>', FEEDS[1])

    def test_settings_private_persistence_and_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SettingsStore(tmp)
            store.update({'focus': '科研', 'apiKey': 'NEVER-PERSIST-THIS'})
            text = (Path(tmp)/'settings.json').read_text()
            self.assertNotIn('NEVER-PERSIST-THIS', text)
            self.assertEqual((Path(tmp)/'settings.json').stat().st_mode & 0o777, 0o600)
            with self.assertRaises(ValueError):
                store.update({'baseUrl': 'http://public.example/api'})
            with self.assertRaises(ValueError):
                store.update({'provider': 'api', 'model': ''})
            self.assertEqual(store.get()['reasoningEffort'], 'low')
            self.assertFalse(store.get()['siteMining'])
            # Legacy configuration files containing retired starterTopics load cleanly without error.
            write_json(Path(tmp)/'settings.json', {**store.get(), 'starterTopics': {'enabled': True, 'threshold': 10}})
            self.assertNotIn('starterTopics', SettingsStore(tmp).get())
            self.assertNotIn('starterTopics', store.update({'starterTopics': {'enabled': False, 'threshold': 5}}))
            self.assertEqual(store.get()['model'], '')
            self.assertEqual(store.get()['searchModel'], '')
            self.assertEqual(store.update({'model': ''})['model'], '')
            for model in ('gpt-6-astra', 'gpt-6-sol', 'gpt-6-luna'):
                self.assertEqual(SettingsStore(tmp).update({'model': model})['model'], model)
            with self.assertRaises(ValueError):
                store.update({'reasoningEffort': 'invalid'})
            self.assertEqual(store.update({'dailyLimit': 1000})['dailyLimit'], 1000)
            self.assertIsNone(store.update({'dailyLimit': None})['dailyLimit'])
            for bad in (0, -1, 1.5, True):
                with self.assertRaises(ValueError):
                    store.update({'dailyLimit': bad})

    def test_known_feedback_and_external_handoff(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = Application(tmp)
            ranked = rank_candidates({'candidates': [topic()]}, [], [], materials=SEEDS)
            ranked[0]['deliveredAt'] = 1000
            app.feed.save({'cards': ranked})
            store = WebFeedService(app)
            tid = ranked[0]['id']
            store.feedback(tid, 'known')
            self.assertEqual(store.public()['topics'][0]['feedback'], 'known')
            pack = store.handoff(tid)
            self.assertIn(SEEDS[-1]['text'], pack['contextText'])
            self.assertIn(SEEDS[-1]['text'], pack['prompt'])
            self.assertFalse((Path(tmp)/'handoffs').exists())
            self.assertLess(len(pack['prompt']), 6000)

    def test_codex_transport_cancels_child_process(self):
        import tide.core.providers as providers
        class FakeProcess:
            returncode = None
            pid = 987654321
            def communicate(self, **kwargs):
                providers.STOP.set()
                raise providers.subprocess.TimeoutExpired('fixture', .5)
            def poll(self): return self.returncode
            def wait(self, **kwargs): self.returncode = -15
            def terminate(self): self.returncode = -15
            def kill(self): self.returncode = -9
        process = FakeProcess()
        try:
            with patch('tide.core.providers.shutil.which', return_value='/fixture/codex'), patch('tide.core.providers.subprocess.Popen', return_value=process) as popen, patch('tide.core.providers.os.killpg', create=True) as kill:
                with self.assertRaises(RuntimeError):
                    ModelClient({**DEFAULTS, 'model': 'gpt-6-luna'})._codex('fixture', {'type': 'object'})
                self.assertIsNotNone(process.returncode)
                args = popen.call_args.args[0]
                self.assertIn('model_reasoning_effort="low"', args)
                self.assertEqual(args[args.index('--model')+1], 'gpt-6-luna')
                if os.name != 'nt':
                    self.assertTrue(kill.called)
        finally:
            providers.STOP.clear()

    def test_stream_requires_local_header_and_reconnects_to_latest_snapshot(self):
        import http.client
        import tide.web.server as server_mod
        with tempfile.TemporaryDirectory() as tmp:
            app = Application(tmp)
            store = WebFeedService(app)
            server = ThreadingHTTPServer(('127.0.0.1', 0), server_mod.Handler)
            server.daemon_threads = True
            Thread(target=server.serve_forever, daemon=True).start()
            try:
                with patch.object(server_mod, 'RECOMMENDATIONS', store):
                    denied = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=2)
                    denied.request('GET', '/api/inspirations/stream')
                    self.assertEqual(denied.getresponse().status, 403)
                    denied.close()
                    connection = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=2)
                    connection.request('GET', '/api/inspirations/stream', headers={'X-Tide-Local': '1'})
                    response = connection.getresponse()
                    self.assertEqual(response.status, 200)
                    initial = json.loads(response.readline())
                    ranked = rank_candidates({'candidates': [topic()]}, [], [], materials=SEEDS)
                    ranked[0]['webShownAt'] = time.time()
                    app.feed.save({'cards': ranked})
                    store.notify()
                    updated = json.loads(response.readline())
                    self.assertGreater(updated['revision'], initial['revision'])
                    self.assertEqual(len(updated['topics']), 1)
                    connection.close()
                    connection = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=2)
                    connection.request('GET', '/api/inspirations/stream', headers={'X-Tide-Local': '1'})
                    latest = json.loads(connection.getresponse().readline())
                    self.assertEqual(latest['revision'], updated['revision'])
                    self.assertEqual(len(latest['topics']), 1)
                    connection.close()
            finally:
                server.shutdown(); server.server_close()

    def test_api_contract_secret_stays_out_of_results(self):
        requests = []
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_): pass
            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                requests.append((self.path, self.headers.get('Authorization'), payload))
                body = json.dumps({'choices': [{'finish_reason': 'stop', 'message': {'content': '{"answer":"ok"}'}}], 'usage': {'total_tokens': 17}}).encode()
                self.send_response(200); self.end_headers(); self.wfile.write(body)
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            cfg = {**DEFAULTS, 'provider': 'api', 'baseUrl': f'http://127.0.0.1:{server.server_port}/v1', 'model': 'fixture'}
            with patch.dict(os.environ, {'TIDE_API_KEY': 'test-only-secret'}):
                client = ModelClient(cfg)
                value, model = client('hello', {'type': 'object'}, 'test')
            self.assertEqual(value, {'answer': 'ok'})
            self.assertEqual(requests[0][0], '/v1/chat/completions')
            self.assertEqual(requests[0][1], 'Bearer test-only-secret')
            self.assertEqual(requests[0][2]['response_format']['type'], 'json_schema')
            self.assertEqual(requests[0][2]['reasoning_effort'], 'low')
            self.assertNotIn('test-only-secret', json.dumps(client.calls))
            self.assertEqual(client.calls[0]['usage']['total_tokens'], 17)
        finally:
            server.shutdown(); server.server_close()


if __name__ == '__main__':
    unittest.main()
