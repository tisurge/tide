import hashlib
import json
import os
import tempfile
import unittest
from concurrent.futures import Future
from pathlib import Path
from unittest.mock import Mock, patch

from tide.sources.discovery import (parse_feed, FEEDS, CONNECTION_FEEDS, DiscoveryStore, connection_only,
                       feed_limit, is_research)
from tide.core.providers import ModelClient, search_results, codex_failure_hint
from tide.core.settings import DEFAULTS, validate_settings, write_json
from tide.sources.corpus import build_discovery_store
from tide.sources.social_discovery import (CombinedDiscoveryStore, OpenDiscoveryStore, SocialDiscoveryStore,
                              build_query_guard, connection_queries, public_keyword, post_url, public_queries,
                              search_materials, TTL, TARGETED_QUERY_LIMIT)

NOW = 1790424000


def hit(source='X', age=0):
    snowflake = (int((NOW-age)*1000)-1288834974657) << 22
    return {'type': 'text_result', 'url': f'https://x.com/example/status/{snowflake}',
            'title': 'An author describes a repeatable experiment',
            'snippet': 'The author describes an experiment comparing two implementations with repeated measurements.'} if source == 'X' else {
            'type': 'text_result', 'url': 'https://www.reddit.com/r/gamedev/comments/abc123/example/',
            'title': 'An experiment with game animation',
            'snippet': 'This post explains an animation experiment, including the setup and observations made by its author.'}


def output(results):
    return '\n'.join(json.dumps(e) for e in [
        {'type': 'item.started', 'item': {'type': 'web_search', 'results': results}},
        {'type': 'item.completed', 'item': {'type': 'web_search', 'action': {'type': 'search'}, 'results': results}},
        {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': 'https://x.com/fake/status/999999999999999999'}},
        {'type': 'turn.completed', 'usage': {'total_tokens': 123}},
    ])


class SocialTests(unittest.TestCase):
    def test_tool_evidence_only_no_model_generated_sources(self):
        self.assertEqual(search_results(output([hit()]))['results'], [hit()])
        with self.assertRaisesRegex(RuntimeError, 'did not perform'):
            search_results(json.dumps({'type': 'item.completed', 'item': {'type': 'agent_message', 'text': json.dumps(hit())}}))

    def test_permalink_validation_and_alias_dedup(self):
        canonical = post_url(hit()['url'])[1]
        self.assertEqual(post_url(hit()['url'].replace('x.com','twitter.com')+'/photo/1?utm=x')[1],canonical)
        for url in ('https://x.com/search?q=test','https://x.com/user', 'https://x.com.evil.test/a/status/1234567890',
                    'https://user:secret@x.com/a/status/1234567890', 'http://x.com/a/status/1234567890',
                    'https://x.com:444/a/status/1234567890','https://reddit.com/r/test/',None):
            self.assertIsNone(post_url(url), url)
        alias = {**hit(), 'url': hit()['url'].replace('x.com','twitter.com')}
        self.assertEqual(len(search_materials([hit(), alias],NOW)),1)

    def test_insufficient_evidence_old_future_and_offsite_results_rejected(self):
        items = search_materials([hit(age=46*86400),hit(age=-3*86400),
            {**hit(),'snippet':'Just a title'}, {**hit(),'url':'https://example.com/article'}, hit()],NOW)
        self.assertEqual(len(items),1)
        self.assertEqual(items[0]['evidenceType'],'search-snippet')
        self.assertEqual(items[0]['kind'],'community')
        self.assertTrue(items[0]['published'])
        self.assertEqual(search_materials([hit('Reddit')],NOW)[0]['published'],'')

    def test_success_cache_and_failed_search_backoff(self):
        with tempfile.TemporaryDirectory() as tmp:
            search = Mock(return_value={'results':[hit(),hit('Reddit')],'searchCount':2})
            clock = Mock(return_value=NOW)
            store = SocialDiscoveryStore(Path(tmp),search,clock)
            first = store.load()
            self.assertEqual(len(first['items']),2)
            self.assertEqual(first['errors'],[])
            store.load();search.assert_called_once()
            clock.return_value=NOW+TTL+1
            search.side_effect=RuntimeError('private upstream error')
            fallback=store.load()
            self.assertTrue(fallback['stale'])
            self.assertNotIn('private upstream error',str(fallback))
            store.load();self.assertEqual(search.call_count,2)
            clock.return_value=NOW+8*86400
            expired=store.load()
            self.assertEqual(expired['items'],[])
            self.assertFalse(expired['stale'])

    def test_empty_results_report_each_platform_and_no_fake_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            search=Mock(return_value={'results':[], 'searchCount':2})
            result=SocialDiscoveryStore(Path(tmp),search,lambda:NOW).load()
            self.assertEqual(result['items'],[])
            self.assertEqual(len(result['errors']),2)

    def test_rss_and_search_same_post_prefer_feed_body(self):
        article=search_materials([hit('Reddit')],NOW)[0]
        rss={**article,'url':hit('Reddit')['url'],'evidenceType':'feed-body','text':'Full body of the post',
             'feedId':'reddit', 'discoveryMethods':['subscription']}
        result=CombinedDiscoveryStore(Mock(load=lambda:{'items':[rss],'errors':[],'stale':False}),
            Mock(cached=lambda:{'items':[article],'errors':[],'stale':False,'checkedAt':NOW,'queries':[], 'searchCount':1})).load()
        self.assertEqual(result['items'],[{**rss,'discoveryMethods':['search','subscription']}])

    def test_reddit_atom_canonical_url_and_community_label(self):
        feed=('reddit-test','Reddit · gamedev','游戏','https://www.reddit.com/r/gamedev/new/.rss')
        xml=b'<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>A post</title><link href="https://www.reddit.com/r/GameDev/comments/abc123/title/"/><content>Full public content</content></entry></feed>'
        item=parse_feed(xml,feed,now=NOW)[0]
        url=post_url(hit('Reddit')['url'])[1]
        self.assertEqual(item['url'],url)
        self.assertEqual(item['id'],'web-'+hashlib.sha256(url.encode()).hexdigest()[:20])
        self.assertEqual(item['kind'],'community')

    def test_external_off_disables_social_search_too(self):
        with tempfile.TemporaryDirectory() as tmp:
            model=Mock(calls=[])
            store=build_discovery_store(Path(tmp),{**DEFAULTS,'socialSearch':False},model=model)
            self.assertIsInstance(store, DiscoveryStore)
            model.search_public.assert_not_called()

    def test_fixed_queries_rotate_and_config_rejects_non_boolean(self):
        queries=public_queries(NOW)
        self.assertEqual(len(queries),6)
        self.assertNotEqual(queries,public_queries(NOW+TTL))
        self.assertTrue(all(q.startswith(('site:reddit.com ','site:x.com ')) for q in queries))
        with self.assertRaises(ValueError):validate_settings({**DEFAULTS,'socialSearch':'true'})

    def test_failure_hints_require_error_evidence_not_incidental_log_words(self):
        for text in ['session 140129 terminated; login cache loaded', 'authentication manager initialized; process failed']:
            self.assertIn('Codex failed',codex_failure_hint(text))
        for text in ['HTTP 401 Unauthorized','status code: 401','authentication failed']:
            self.assertIn('login is unavailable',codex_failure_hint(text))
        for text in ['HTTP/1.1 429 Too Many Requests','usage limit reached']:
            self.assertIn('quota or rate limit',codex_failure_hint(text))
        self.assertIn('schema is incompatible',codex_failure_hint('ERROR invalid_json_schema: invalid literal'))
        client=ModelClient(DEFAULTS)
        with patch.object(client,'_codex',side_effect=RuntimeError('fixture private body')):
            with self.assertRaises(RuntimeError):client('private prompt',{},'card-1')
        self.assertEqual(client.calls[0]['status'],'failed')
        self.assertEqual(client.calls[0]['stage'],'card-1')
        self.assertNotIn('private',json.dumps(client.calls))
        self.assertGreaterEqual(client.calls[0]['seconds'],0)

    def test_newer_cli_required_error_is_actionable_without_echoing_stderr(self):
        message = codex_failure_hint('ERROR HTTP 400: The model requires a newer version of Codex. private-token')
        self.assertIn('version does not support', message)
        self.assertIn('codexExecutable', message)
        self.assertNotIn('private-token', message)

    def test_desktop_cli_wins_over_stale_path_but_not_explicit_selection(self):
        from tide.core.clients import codex_executable, default_provider
        available = {'/host/codex': '/host/codex', 'codex': '/old/codex', '/chosen/codex': '/chosen/codex'}
        with patch.dict(os.environ, {'CODEX_APP_RUNTIME_CLI_PATH':'/host/codex'}), \
             patch('tide.core.clients.shutil.which', side_effect=available.get):
            self.assertEqual(codex_executable({}), '/host/codex')
            self.assertEqual(codex_executable({'codexExecutable':'/chosen/codex'}), '/chosen/codex')
            self.assertIsNone(codex_executable({'codexExecutable':'/missing/codex'}))
            self.assertEqual(default_provider(), 'codex')
        for host in ('', '/missing/codex', 'relative/codex'):
            with patch.dict(os.environ, {'CODEX_APP_RUNTIME_CLI_PATH':host}), \
                 patch('tide.core.clients.shutil.which', side_effect=available.get):
                self.assertEqual(codex_executable({}), '/old/codex')

    def test_json_terminal_failure_is_classified_without_exposing_model_or_credentials(self):
        events = '\n'.join(json.dumps(e) for e in [
            {'type':'item.completed','item':{'text':'model_not_found in this article'}},
            {'type':'turn.failed','error':{'message':json.dumps({'error':{'code':'model_not_found','message':'private model and token'}})}}])
        hint = codex_failure_hint('unrelated warning', events)
        self.assertIn('selected model is unavailable', hint)
        self.assertNotIn('private', hint)
        self.assertIn('Codex failed', codex_failure_hint('', events.splitlines()[0]))
        self.assertIn('required invocation options', codex_failure_hint("error: unexpected argument '--new-option'"))
        with patch('tide.core.providers.shutil.which',return_value='/fixture/codex'), \
             patch('tide.core.providers.subprocess.Popen',return_value=Mock(returncode=1,communicate=Mock(return_value=(events,'')))):
            with self.assertRaisesRegex(RuntimeError, 'selected model is unavailable'):
                ModelClient(DEFAULTS)._codex('fixture', {'type':'object'})

    def test_explicit_codex_executable_is_persisted_and_used_for_detection_and_calls(self):
        from tide.core.settings import SettingsStore
        from tide.core.providers import detect_provider
        with tempfile.TemporaryDirectory() as tmp:
            settings = SettingsStore(tmp)
            settings.update({'codexExecutable': '/fixture/new codex'})
            cfg = SettingsStore(tmp).get()
        commands = []
        def process(args, **kwargs):
            commands.append(args)
            Path(args[args.index('--output-last-message')+1]).write_text('{"ok":true}')
            return Mock(returncode=0, communicate=Mock(return_value=('', '')))
        with (patch('tide.core.providers.shutil.which', return_value='/fixture/new codex') as which,
              patch('tide.core.providers.traex_executable', return_value=None),
              patch('tide.core.providers.subprocess.run', return_value=Mock(returncode=0)) as login,
              patch('tide.core.providers.subprocess.Popen', side_effect=process)):
            self.assertTrue(detect_provider(cfg)['codexLoggedIn'])
            self.assertEqual(login.call_args.args[0][0], '/fixture/new codex')
            result = ModelClient(cfg)._codex('fixture', {'type':'object'})
        self.assertEqual(result[0], {'ok':True})
        self.assertEqual(commands[0][0], '/fixture/new codex')
        self.assertTrue(all(c.args == ('/fixture/new codex',) for c in which.call_args_list))
        with (patch('tide.core.providers.shutil.which', return_value=None) as which,
              patch('tide.core.providers.subprocess.Popen') as popen):
            with self.assertRaisesRegex(RuntimeError, 'codexExecutable'):
                ModelClient(cfg)._codex('fixture', {'type':'object'})
            which.assert_called_once_with('/fixture/new codex')
            popen.assert_not_called()

    def test_codex_executable_setting_rejects_invalid_values(self):
        for value in (None, [], 'x'*2049, 'codex\x00extra'):
            with self.assertRaises(ValueError):
                validate_settings({'codexExecutable':value})

    def test_transport_search_enabled_only_for_search_and_preserves_isolation(self):
        commands=[]
        def process(args,**kwargs):
            commands.append(args)
            from test_material_quality import approved_sources
            item=hit()
            Path(args[args.index('--output-last-message')+1]).write_text(json.dumps(approved_sources([{**item,'text':item['snippet']}])) )
            return Mock(returncode=0,communicate=Mock(return_value=(output([hit()]),'')))
        with patch('tide.core.providers.shutil.which',return_value='/fixture/codex'),patch('tide.core.providers.subprocess.Popen',side_effect=process):
            client=ModelClient(DEFAULTS)
            result=client.search_public(public_queries(NOW))
            self.assertEqual([{k:v for k,v in r.items() if k!='materialQuality'} for r in result['results']],[hit()])
            self.assertEqual(client.calls[0]['stage'],'social-search')
            self.assertIn('web_search="live"',commands[0])
            self.assertNotIn('code_mode_host',commands[0])
            self.assertIn('shell_tool',commands[0])
            self.assertIn('multi_agent',commands[0])
            self.assertIn('--ignore-user-config',commands[0])
            client._codex('ordinary generation',{'type':'object'})
            self.assertIn('web_search="disabled"',commands[-1])
            self.assertIn('code_mode_host',commands[-1])

    def test_api_mode_does_not_silently_use_codex_account(self):
        with patch('tide.core.providers.subprocess.Popen') as process:
            with self.assertRaisesRegex(RuntimeError,'local Codex'):
                ModelClient({**DEFAULTS,'provider':'api'}).search_public(public_queries(NOW))
            process.assert_not_called()


ARXIV_API = b'''<?xml version='1.0' encoding='UTF-8'?>
<feed xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/" xmlns:arxiv="http://arxiv.org/schemas/atom" xmlns="http://www.w3.org/2005/Atom">
  <id>https://arxiv.org/api/fixture</id><title>arXiv Query: search_query=cat:cs.AI</title>
  <entry>
    <id>http://arxiv.org/abs/2609.30266v2</id>
    <title>LLM Agents Can Easily Tamper
      With Their Own Traces</title>
    <updated>2026-09-25T10:00:00Z</updated>
    <link href="https://arxiv.org/abs/2609.30266v2" rel="alternate" type="text/html"/>
    <link href="https://arxiv.org/pdf/2609.30266v2" rel="related" type="application/pdf" title="pdf"/>
    <summary>Asynchronous monitoring and audits rely on agent traces. We show that local agents
      can delete their own traces without triggering monitor guardrails.</summary>
    <category term="cs.AI" scheme="http://arxiv.org/schemas/atom"/>
    <published>2026-09-24T17:59:54Z</published>
    <author><name>A. Author</name></author>
  </entry>
  <entry>
    <id>http://arxiv.org/abs/2607.00001v1</id><title>An old paper</title>
    <link href="https://arxiv.org/abs/2607.00001v1" rel="alternate" type="text/html"/>
    <summary>Old abstract outside the recent window.</summary><published>2026-07-01T00:00:00Z</published>
  </entry>
  <entry>
    <id>http://arxiv.org/api/errors#incorrect_id_format_for_1234</id><title>Error</title>
    <summary>incorrect id format for 1234</summary>
    <link href="http://arxiv.org/api/errors#incorrect_id_format_for_1234" rel="alternate" type="text/html"/>
  </entry>
</feed>'''


class CatalogTests(unittest.TestCase):
    ARXIV = ('arxiv-ai', 'arXiv · AI', 'Research', 'https://export.arxiv.org/api/query?search_query=cat:cs.AI')

    def test_catalog_upgrade_drops_retired_and_unidentified_cached_subscriptions(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = DiscoveryStore(Path(tmp), sites=False, request={'language':'en'})
            write_json(store.path, {'catalogVersion':8, 'items':[
                {'id':'old-company', 'feedId':'meituan'},
                {'id':'old-untagged'},
                {'id':'retained', 'feedId':'quanta'}]})
            self.assertEqual([row['id'] for row in store.cached()['items']], ['retained'])

    def test_arxiv_uses_api_atom_with_canonical_links(self):
        # rss.arxiv.org publishes an empty channel on weekends/holidays (skipDays),
        # which is why the source reported "No usable recent excerpts" every batch.
        weekend = b'<rss version="2.0"><channel><title>cs.AI updates on arXiv.org</title><skipDays><day>Saturday</day><day>Sunday</day></skipDays></channel></rss>'
        self.assertEqual(parse_feed(weekend, self.ARXIV, now=NOW), [])
        self.assertNotIn('rss.arxiv.org', self.ARXIV[3])
        rows = parse_feed(ARXIV_API, self.ARXIV, now=NOW)
        self.assertEqual(len(rows), 1)
        paper = rows[0]
        self.assertEqual(paper['url'], 'https://arxiv.org/abs/2609.30266')
        self.assertEqual(paper['title'], 'LLM Agents Can Easily Tamper With Their Own Traces')
        self.assertIn('delete their own traces', paper['text'])
        self.assertTrue(paper['published'].startswith('2026-09-24'))
        self.assertTrue(is_research(paper))
        self.assertFalse(connection_only(paper))
        self.assertEqual(feed_limit(self.ARXIV), 6)

    def test_specialist_feeds_are_connection_only_and_bounded(self):
        from tide.sources.catalog import EN_FEEDS
        rss = b'<rss><channel><item><title>Tiered KV cache offloading</title><link>https://vllm.ai/blog/kv</link><description>How a serving engine moves KV cache blocks between GPU and CPU memory.</description></item></channel></rss>'
        specialist = parse_feed(rss, ('site-vllm', 'vLLM', 'Engineering', 'https://vllm.ai/rss', 'connection'), now=NOW)[0]
        general = parse_feed(rss, EN_FEEDS[0], now=NOW)[0]
        self.assertTrue(connection_only(specialist))
        self.assertFalse(connection_only(general))
        with tempfile.TemporaryDirectory() as tmp:
            store = DiscoveryStore(Path(tmp), lambda f: [{'id': f'{f[0]}-{i}'} for i in range(30)], request={'language':'en'})
            data = store.load()
            self.assertEqual(data['feedCounts'], {f[0]:12 for f in EN_FEEDS})


PRIVATE_PROFILE = {'session_id': 'private-session-id', 'theme': '检查 Aiden 网关的内部路由告警', 'topicUse': 'background',
                   'learningFocus': '', 'facts': [{'kind': '问题', 'role': 'user', 'text': '内部告警', 'quote': '我们的 Aiden 网关昨晚告警了'}],
                   'keywords': ['模型路由 model routing', '级联 cascade', 'Aiden 网关', 'agent-router', 'HydraFusion cascade', '问候 greeting']}


class TargetedSearchTests(unittest.TestCase):
    def test_queries_use_only_sanitized_public_keywords(self):
        self.assertEqual(public_keyword('模型路由 model routing'), 'model routing')
        self.assertEqual(public_keyword('智能体强化学习 / agentic reinforcement learning'), 'agentic reinforcement learning')
        self.assertEqual(public_keyword('KV Cache'), 'KV Cache')
        for internal in ('Aiden 网关', 'HydraFusion cascade', 'agent-router', 'M5 Max', '问候 greeting', 'Codex'):
            self.assertEqual(public_keyword(internal), '', internal)
        self.assertEqual(public_keyword('并行编码任务隔离'), '并行编码任务隔离')
        queries = connection_queries([PRIVATE_PROFILE])
        self.assertEqual(queries, ['model routing'])
        text = json.dumps(queries, ensure_ascii=False)
        for private in ('Aiden', 'HydraFusion', 'agent-router', '告警', 'private-session-id', '网关'):
            self.assertNotIn(private, text)
        many = [{'keywords': [f'topic {c} explained', f'other {c} method']} for c in 'abcdefghijklmnop']
        self.assertEqual(len(connection_queries(many)), TARGETED_QUERY_LIMIT)
        self.assertEqual(connection_queries([{'keywords': ['KV Cache', 'prefix reuse']}, {'keywords': ['kv cache', 'prefix reuse']}]),
                         ['KV Cache prefix reuse'])

    def test_targeted_search_is_cached_per_query_for_a_day_and_kept_for_later_batches(self):
        result = {'type': 'text_result', 'url': 'https://example.org/cascade-routing', 'title': 'Cascade model routing',
                  'snippet': 'Routing easy requests to a small model and escalating hard ones to a larger model.'}
        clock = [NOW]
        with tempfile.TemporaryDirectory() as tmp:
            from tide.sources.search_policy import VERSION
            write_json(Path(tmp)/'open-discoveries.json', {'items': [], 'checkedAt': NOW, 'ttl': TTL, 'policyVersion':VERSION})
            search = Mock(return_value={'results': [result], 'searchCount': 1})
            store = OpenDiscoveryStore(Path(tmp), search, clock=lambda: clock[0])
            self.assertEqual(store.query_status(['model routing'])['misses'], ['model routing'])
            found = store.search_connection_items(['model routing', '', 3])
            search.assert_called_once_with(['model routing'])
            self.assertEqual(len(found['items']), 1)
            self.assertTrue(connection_only(found['items'][0]))
            later = store.load()
            search.assert_called_once()
            self.assertEqual([m['url'] for m in later['items']], ['https://example.org/cascade-routing'])
            # Normalized key: case and spacing do not make a new query.
            self.assertEqual(store.query_status(['Model  Routing', 'kv cache']),
                             {'hits': ['Model  Routing'], 'inFlight': [], 'misses': ['kv cache']})
            self.assertTrue(store.search_connection_items(['model routing'])['skipped'])
            search.assert_called_once()
            clock[0] = NOW+25*3600
            self.assertEqual(store.query_status(['model routing'])['misses'], ['model routing'])
            search.side_effect = RuntimeError('private upstream detail')
            failed = store.search_connection_items(['model routing'])
            self.assertNotIn('private upstream detail', json.dumps(failed, ensure_ascii=False))
            self.assertEqual(failed['items'], [])
            # A failed search is not cached; earlier results stay in the pool.
            self.assertEqual(store.query_status(['model routing'])['misses'], ['model routing'])
            self.assertEqual(len(store.targeted_items()), 1)

    def test_cancelled_discovery_refresh_releases_lease_for_immediate_retry(self):
        from tide.core.providers import STOP
        from tide.core.settings import read_json
        from tide.sources.discovery import DiscoveryStore
        calls = []
        feed = ('test-blog', 'Test Blog', 'https://example.org/rss', 'blog')

        def fake_fetcher(f):
            calls.append(f[0])
            return [{'id': 'p1', 'title': 'Engineering post', 'url': 'https://example.org/post-1',
                     'text': 'Detailed engineering write-up on tail latency reduction. ' * 3, 'source': 'Test Blog'}]

        STOP.clear()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                store = DiscoveryStore(Path(tmp), fetcher=fake_fetcher)
                store.feeds = lambda: [feed]
                # 1) Calling load() while STOP is set must not lock feeds under a 900s lease.
                STOP.set()
                store.load(wait_seconds=1.0)
                self.assertEqual(calls, [])
                cache_after_stop = read_json(store.path, {})
                self.assertNotIn('leaseUntil', cache_after_stop.get('sources', {}).get('test-blog', {}))

                # 2) Cancelling mid-refresh (STOP set during fetcher failure / retry wait) must release lease.
                def fail_and_stop(_f):
                    STOP.set()
                    raise TimeoutError('slow feed')
                store.fetcher = fail_and_stop
                STOP.clear()
                store.load(wait_seconds=1.0)
                cache_mid_stop = read_json(store.path, {})
                self.assertNotIn('leaseUntil', cache_mid_stop.get('sources', {}).get('test-blog', {}))

                # 3) Immediate retry after clearing STOP must actually fetch instead of waiting 900s!
                STOP.clear()
                store.fetcher = fake_fetcher
                loaded = store.load(wait_seconds=2.0)
                self.assertEqual(calls, ['test-blog'])
                self.assertEqual(len(loaded['items']), 1)
        finally:
            STOP.clear()

    def test_legacy_targeted_file_counts_its_last_queries_as_cached(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_json(Path(tmp)/'targeted-discoveries.json', {'items': [], 'checkedAt': NOW-3600,
                                                               'queries': ['model routing'], 'searchCount': 1})
            store = OpenDiscoveryStore(Path(tmp), Mock(), clock=lambda: NOW)
            self.assertEqual(store.query_status(['model routing', 'kv cache'])['hits'], ['model routing'])

    def test_unmatched_connection_slots_search_anchor_keywords(self):
        source = {'id': 'private-session-id', 'source': 'Codex', 'title': 'private-title',
                  'messages': [{'role': 'user', 'text': '我们的 Aiden 网关昨晚告警了，需要看看模型路由'}]}
        with tempfile.TemporaryDirectory() as tmp:
            guard = build_query_guard(Path(tmp), DEFAULTS, [source], [PRIVATE_PROFILE])
            queries = connection_queries([PRIVATE_PROFILE], guard=guard)
        self.assertEqual(queries, ['model routing'])
        sent = json.dumps(queries, ensure_ascii=False)
        for private in ('Aiden', '告警', 'private-session-id', 'private-title', PRIVATE_PROFILE['theme']):
            self.assertNotIn(private, sent)


if __name__ == '__main__':
    unittest.main()
