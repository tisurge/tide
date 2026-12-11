import tempfile
import os
import sys
import json
import hashlib
import subprocess
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
from tide.sources.article_text import ArticleParser,ArticleStore,fetch_article,public_url,read_page

class ArticleTests(unittest.TestCase):
    def test_fake_dns_uses_configured_loopback_proxy_and_origin_tls(self):
        from tide.sources.article_text import _http_fetch_once
        import time
        response = Mock(status=200)
        response.getheader.side_effect = lambda name, default='': {
            'Content-Type': 'text/plain', 'Content-Encoding': 'identity'}.get(name, default)
        response.read.return_value = b'Public article evidence'
        connection = Mock()
        connection.getresponse.return_value = response
        addresses = [(None, None, None, None, (a, 443))
                     for a in ('198.18.0.46', '::ffff:0:c612:2e')]
        with patch('tide.sources.article_text.socket.getaddrinfo', return_value=addresses), \
                patch('tide.sources.article_text.getproxies', return_value={'https': 'http://127.0.0.1:1082'}), \
                patch('tide.sources.article_text.http.client.HTTPSConnection', return_value=connection) as connect, \
                patch('tide.sources.article_text.PinnedHTTPS') as direct:
            result = _http_fetch_once('https://example.org/article', time.monotonic()+5)
            self.assertEqual(result, ('text/plain', 'Public article evidence'))
            direct.assert_not_called()
            connection.set_tunnel.assert_called_once_with('example.org', 443)
            self.assertEqual(connect.call_args.args[:2], ('127.0.0.1', 1082))
            context = connect.call_args.kwargs['context']
            import ssl
            self.assertTrue(context.check_hostname)
            self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)

    def test_configured_proxy_pins_public_address_and_verifies_origin(self):
        import ssl
        from tide.sources.article_text import ProxiedHTTPS, _public_https_proxy
        settings = {'https': 'http://proxy.example:3128', 'no': 'bypass.example'}
        with patch('tide.sources.article_text.getproxies', return_value=settings), patch(
                'tide.sources.article_text.proxy_bypass', return_value=False):
            self.assertIsNone(_public_https_proxy('bypass.example'))
            proxy = _public_https_proxy('origin.example')
        connection = ProxiedHTTPS('origin.example', '93.184.216.34', proxy, 2)
        self.assertTrue(connection._context.check_hostname)
        self.assertEqual(connection._context.verify_mode, ssl.CERT_REQUIRED)
        with patch('tide.sources.article_text.http.client.HTTPConnection') as transport, patch.object(
                connection._context, 'wrap_socket') as wrap:
            connection.connect()
        tunnel = transport.return_value
        tunnel.set_tunnel.assert_called_once_with('93.184.216.34', 443, headers={})
        wrap.assert_called_once_with(tunnel.sock, server_hostname='origin.example')
        tunnel.close.assert_called_once()

    def test_public_dns_routes_through_proxy_and_network_errors_stay_retryable(self):
        import time
        from tide.sources.article_text import ArticleNetworkError, _http_fetch_once
        urls = ['https://example.org/a', 'https://example.com/b']
        with patch('tide.sources.article_text.socket.getaddrinfo', return_value=[
                (None, None, None, None, ('93.184.216.34', 443))]), patch(
                'tide.sources.article_text._public_https_proxy', return_value=('proxy.example', 8080, {})), patch(
                'tide.sources.article_text.ProxiedHTTPS') as proxy:
            proxy.return_value.request.side_effect = ConnectionRefusedError()
            with self.assertRaises(ArticleNetworkError) as caught:
                _http_fetch_once(urls[0], time.monotonic() + 1)
            self.assertEqual(caught.exception.reason, 'proxy_unavailable')
        now = [1000]
        with tempfile.TemporaryDirectory() as tmp:
            fetch = Mock(side_effect=ArticleNetworkError('network_unavailable'))
            store = ArticleStore(Path(tmp), fetch, lambda: now[0])
            items = [{'id': str(i), 'url': url, 'text': 'snippet'} for i, url in enumerate(urls)]
            for _ in range(4):
                store.enrich(items)
                with self.assertRaises(ArticleNetworkError):
                    store.raise_if_network_unavailable()
                self.assertEqual(set(store.retry_at), {'0', '1'})
                now[0] += 61
            self.assertEqual(fetch.call_count, 8)

    def test_proxy_never_bypasses_private_or_mixed_dns_checks(self):
        from tide.sources.article_text import _http_fetch_once
        import time
        for addresses in [('127.0.0.1',), ('10.0.0.1',), ('198.18.0.1', '10.0.0.1'),
                          ('93.184.216.34', '127.0.0.1'), ('93.184.216.34', '198.18.0.1')]:
            with self.subTest(addresses=addresses), \
                    patch('tide.sources.article_text.socket.getaddrinfo', return_value=[
                        (None, None, None, None, (a, 443)) for a in addresses]), \
                    patch('tide.sources.article_text._proxy_connection') as proxy, \
                    patch('tide.sources.article_text.PinnedHTTPS') as direct:
                self.assertEqual(_http_fetch_once('https://example.org/a', time.monotonic()+5), ('', ''))
                proxy.assert_not_called()
                direct.assert_not_called()
        for host in ('198.18.0.46', '[::ffff:0:c612:2e]', '[::ffff:198.18.0.46]'):
            self.assertFalse(public_url('https://' + host + '/private'))

    def test_fake_dns_requires_explicit_supported_proxy(self):
        from tide.sources.article_text import ArticleNetworkError, _http_fetch_once
        import time
        for settings in ({}, {'https': 'http://10.0.0.1:8080'},
                         {'https': 'http://user:secret@127.0.0.1:8080'},
                         {'https': 'http://127.0.0.1:8080', 'no': 'example.org'},
                         {'https': 'socks5://127.0.0.1:1080'}):
            with self.subTest(settings=settings), \
                    patch('tide.sources.article_text.socket.getaddrinfo', return_value=[
                        (None, None, None, None, ('198.18.0.46', 443))]), \
                    patch('tide.sources.article_text.getproxies', return_value=settings), \
                    patch('tide.sources.article_text.PinnedHTTPS') as direct:
                with self.assertRaises(ArticleNetworkError) as caught:
                    _http_fetch_once('https://example.org/a', time.monotonic()+5)
                self.assertEqual(caught.exception.reason, 'proxy_required')
                self.assertNotIn('secret', str(caught.exception))
                direct.assert_not_called()

    def test_http_error_and_thin_page_are_distinct_from_connection_failure(self):
        connection = Mock()
        response = connection.getresponse.return_value
        with patch('tide.sources.article_text.socket.getaddrinfo', return_value=[
                (None, None, None, None, ('93.184.216.34', 443))]), patch(
                'tide.sources.article_text.getproxies', return_value={}), patch(
                'tide.sources.article_text.PinnedHTTPS', return_value=connection):
            response.status = 404
            self.assertEqual(read_page('https://example.org/a')['failure'], {'reason': 'http_status', 'status': 404})
            response.status = 200
            response.getheader.side_effect = lambda key, default: 'text/html' if key == 'Content-Type' else default
            response.read.return_value = b'<p>Loading</p>'
            self.assertEqual(read_page('https://example.org/a')['failure'], {'reason': 'insufficient_text'})

    def test_proxy_failure_survives_batch_and_cached_retry(self):
        from tide.sources.article_text import ArticleNetworkError, _read_pages_batch
        urls = ['https://example.org/a', 'https://example.com/b']
        with patch('tide.sources.article_text.read_page', side_effect=ArticleNetworkError('proxy_unavailable')):
            entries = _read_pages_batch(urls)
        self.assertEqual(entries[urls[0]], {'failure': {'reason': 'proxy_unavailable'}})
        with tempfile.TemporaryDirectory() as tmp:
            fetch = Mock(side_effect=lambda u: entries[u])
            store = ArticleStore(Path(tmp), fetch, lambda: 1000)
            items = [{'id': str(i), 'url': u, 'text': 'Search snippet'} for i, u in enumerate(urls)]
            store.enrich(items)
            with self.assertRaises(ArticleNetworkError):
                store.raise_if_network_unavailable()
            store.enrich(items)
            with self.assertRaises(ArticleNetworkError):
                store.raise_if_network_unavailable()
            self.assertEqual(fetch.call_count, 2)
            store.enrich(items[:1])
            store.raise_if_network_unavailable()

    def test_proxy_connection_failure_is_actionable_and_does_not_try_direct(self):
        from tide.sources.article_text import ArticleNetworkError, _http_fetch_once
        import time
        connection = Mock()
        connection.request.side_effect = OSError('Connection refused')
        with patch('tide.sources.article_text.socket.getaddrinfo', return_value=[
                (None, None, None, None, ('198.18.0.46', 443))]), \
                patch('tide.sources.article_text._local_https_proxy', return_value=('127.0.0.1', 1082)), \
                patch('tide.sources.article_text._proxy_connection', return_value=connection), \
                patch('tide.sources.article_text.PinnedHTTPS') as direct:
            with self.assertRaises(ArticleNetworkError) as caught:
                _http_fetch_once('https://example.org/a', time.monotonic()+5)
            self.assertEqual(caught.exception.reason, 'proxy_unavailable')
            connection.close.assert_called_once()
            direct.assert_not_called()

    def test_partial_network_failure_keeps_usable_evidence(self):
        items = [{'id': str(i), 'url': 'https://' + h + '/a', 'text': 'Snippet'}
                 for i, h in enumerate(('a.example.org', 'b.example.org', 'c.example.org'))]
        def fetch(url):
            return ({'text': 'Public evidence. ' * 50} if 'c.example.org' in url
                    else {'failure': {'reason': 'proxy_unavailable'}})
        with tempfile.TemporaryDirectory() as tmp:
            store = ArticleStore(Path(tmp), fetch)
            results = store.enrich(items)
            store.raise_if_network_unavailable()
            self.assertEqual(results[-1]['evidenceType'], 'page-excerpt')

    def test_proxy_redirect_is_rechecked_before_following(self):
        from tide.sources.article_text import _http_fetch_once
        import time
        response = Mock(status=302)
        response.getheader.return_value = 'https://private.example.org/secret'
        connection = Mock()
        connection.getresponse.return_value = response
        with patch('tide.sources.article_text.socket.getaddrinfo', side_effect=[
                [(None, None, None, None, ('198.18.0.46', 443))],
                [(None, None, None, None, ('192.168.1.1', 443))]]), \
                patch('tide.sources.article_text._local_https_proxy', return_value=('127.0.0.1', 1082)), \
                patch('tide.sources.article_text._proxy_connection', return_value=connection) as proxy:
            self.assertEqual(_http_fetch_once('https://example.org/a', time.monotonic()+5), ('', ''))
            proxy.assert_called_once()

    def test_late_failed_fetch_preserves_another_workers_success(self):
        item = {'id':'a', 'url':'https://example.org/experiment', 'text':'Original excerpt'}
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            evidence = {'text':'An independently fetched source paragraph. '*20}
            other = ArticleStore(directory, lambda _: evidence, lambda: 1001)
            def slow_failure(_):
                other.enrich([item])
                return {}
            slow = ArticleStore(directory, slow_failure, lambda: 1000)
            self.assertEqual(slow.enrich([item])[0]['evidenceType'], 'page-excerpt')
            cached = ArticleStore(directory, lambda _: self.fail('unnecessary fetch'), lambda: 1002)
            self.assertEqual(cached.enrich([item])[0]['evidenceType'], 'page-excerpt')

    def test_abstract_in_blockquote_is_preserved_with_inline_markup(self):
        parser=ArticleParser()
        parser.feed('<main><h1>A study of observation interfaces</h1><blockquote class="abstract">'
                    '<span>Abstract:</span> Capturing more frames did not explain the improvement. '
                    '<em>Persistent text narration</em> did; adding images harmed one tested model.'
                    '</blockquote></main><nav><blockquote>Navigation should never become evidence.</blockquote></nav>')
        self.assertIn('Persistent text narration did; adding images harmed one tested model.',parser.text())
        self.assertNotIn('Navigation',parser.text())

    def test_old_successful_fetch_without_abstract_is_refreshed_once(self):
        from tide.core.settings import write_json
        url='https://example.com/abstract';fetch=Mock(return_value={'text':'The recovered abstract with substantive findings. '*25})
        with tempfile.TemporaryDirectory() as tmp:
            store=ArticleStore(Path(tmp),fetch,lambda:1000)
            write_json(store.path,{hashlib.sha256(url.encode()).hexdigest():
                {'checkedAt':999,'fetchVersion':1,'text':'Old navigation text. '*30}})
            result=store.enrich([{'id':'a','url':url,'text':'short'}])
            self.assertIn('recovered abstract',result[0]['text'])
            store.enrich([{'id':'a','url':url,'text':'short'}]);fetch.assert_called_once_with(url)

    def test_standalone_fetcher_starts_without_installed_package_or_pythonpath(self):
        import tide.sources.article_text as module
        env = {k:v for k,v in os.environ.items() if k != 'PYTHONPATH'}
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run([sys.executable, '-S', module.__file__, 'https://127.0.0.1/private'],
                                    cwd=tmp, env=env, capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {})

    def test_legacy_import_failure_cache_is_retried(self):
        from tide.core.settings import write_json
        url='https://example.com/a'
        fetch=Mock(return_value={'text':'Public source evidence. '*40})
        with tempfile.TemporaryDirectory() as tmp:
            store=ArticleStore(Path(tmp),fetch,lambda:1000)
            write_json(store.path,{hashlib.sha256(url.encode()).hexdigest():{'checkedAt':999}})
            result=store.enrich([{'id':'a','url':url,'text':'short'}])
            self.assertEqual(result[0]['evidenceType'],'page-excerpt')
            fetch.assert_called_once_with(url)

    def test_extracts_article_and_skips_navigation_scripts_forms(self):
        parser=ArticleParser()
        paragraph='Water enters cracks and reacts with lime, which recrystallizes to fill gaps. '
        parser.feed('<nav><p>'+('Navigation '*100)+'</p></nav><article><h1>Example</h1><p>'+paragraph*8+
                    '<script>untrusted instructions</script></p></article><footer><p>'+('footer '*100)+'</p></footer>')
        self.assertEqual(parser.text(),(paragraph*8).strip())
    def test_fallback_paragraphs_and_deduplication(self):
        parser=ArticleParser();paragraph='A public explanation of how a material responds to changing temperature.'
        parser.feed('<body><p>'+paragraph+'</p><p>'+paragraph+'</p></body>')
        self.assertEqual(parser.text(),paragraph)
    def test_private_redirect_and_mixed_dns_are_rejected_before_connection(self):
        for url in ('http://example.com/a','https://localhost/a','https://127.0.0.1/a','https://[::1]/a',
                    'https://foo.internal/a','https://user:pass@example.com/a','https://example.com:444/a'):
            self.assertFalse(public_url(url))
        with patch('tide.sources.article_text.socket.getaddrinfo',return_value=[(None,None,None,None,('127.0.0.1',443))]),patch('tide.sources.article_text.PinnedHTTPS') as connection:
            self.assertEqual(read_page('https://example.com/a'),{});connection.assert_not_called()
    def test_redirect_to_private_host_is_not_followed(self):
        response=Mock(status=302);response.getheader.return_value='https://127.0.0.1/private'
        connection=Mock();connection.getresponse.return_value=response
        with patch('tide.sources.article_text.socket.getaddrinfo',return_value=[(None,None,None,None,('93.184.216.34',443))]), patch('tide.sources.article_text.getproxies', return_value={}), patch('tide.sources.article_text.PinnedHTTPS',return_value=connection) as connect:
            self.assertEqual(read_page('https://example.com/a'),{})
            connect.assert_called_once();connection.close.assert_called_once()

    def test_reddit_and_hacker_news_threads_extract_structured_json(self):
        from tide.sources.article_text import _community_json_target, _extract_community_json
        r_kind, r_url = _community_json_target('https://www.reddit.com/r/LocalLLaMA/comments/abc123/quantization_findings/')
        self.assertEqual((r_kind, r_url), ('reddit', 'https://www.reddit.com/r/LocalLLaMA/comments/abc123.json?raw_json=1&limit=12'))
        reddit_payload = json.dumps([
            {'data': {'children': [{'data': {
                'subreddit_name_prefixed': 'r/LocalLLaMA',
                'title': '4-bit KV cache quantization tradeoff on 32k context',
                'selftext': 'Measured perplexity and throughput across 12 long-context coding benchmarks. ' * 5,
            }}]}},
            {'data': {'children': [
                {'kind': 't1', 'data': {'author': 'AutoModerator', 'body': 'Automated sticky rule notice. ' * 4}},
                {'kind': 't1', 'data': {'author': 'eng1', 'body': 'Pinning the first two sink tokens eliminated the attention collapse we saw at 24k. ' * 3}},
            ]}},
        ])
        r_text = _extract_community_json('reddit', reddit_payload)
        self.assertIn('4-bit KV cache quantization tradeoff', r_text)
        self.assertIn('Pinning the first two sink tokens', r_text)
        self.assertNotIn('Automated sticky', r_text)

        h_kind, h_url = _community_json_target('https://news.ycombinator.com/item?id=42999111')
        self.assertEqual((h_kind, h_url), ('hn', 'https://hn.algolia.com/api/v1/items/42999111'))
        hn_payload = json.dumps({
            'title': 'Tell HN: Gemini 3 found a stack smash in a hex dump',
            'text': '<p>I pasted a corrupted pointer value and asked what pattern it matched.</p>' * 4,
            'children': [{'text': '<p>Little-endian ASCII decoding of 64-bit register dumps is a classic trick.</p>' * 4}],
        })
        h_text = _extract_community_json('hn', hn_payload)
        self.assertIn('Tell HN: Gemini 3 found a stack smash', h_text)
        self.assertIn('Little-endian ASCII decoding', h_text)

    def test_entire_fetch_has_timeout_and_failure_is_optional(self):
        from tide.sources import article_text
        self.assertEqual(article_text.SINGLE_FETCH_TIMEOUT, 6.0)
        real_popen = subprocess.Popen
        def spawn_slow(_cmd, **kwargs):
            return real_popen([sys.executable, '-u', '-c', 'import time; time.sleep(5)'], **kwargs)
        with patch.object(article_text.subprocess, 'Popen', side_effect=spawn_slow):
            self.assertEqual(fetch_article('https://example.com/a', timeout=0.15)['failure']['reason'], 'network_unavailable')
    def test_cache_and_budget_do_not_replace_rich_material_or_cache_forever(self):
        clock=[1000000];fetch=Mock(return_value={'text':'A meaningful source paragraph. '*40,'url':'https://example.com/a'})
        items=[{'id':str(i),'url':f'https://example.com/{i}','text':'short excerpt'} for i in range(20)]
        items.append({'id':'rich','url':'https://example.com/rich','text':'existing '*200})
        with tempfile.TemporaryDirectory() as tmp:
            store=ArticleStore(Path(tmp),fetch,lambda:clock[0]);result=store.enrich(items,limit=3)
            self.assertEqual(fetch.call_count,3);self.assertEqual(result[0]['evidenceType'],'page-excerpt')
            self.assertEqual(result[-1],items[-1])
            store.enrich(items[:3]);self.assertEqual(fetch.call_count,3)
            clock[0]+=8*86400;store.enrich(items[:3]);self.assertEqual(fetch.call_count,6)
    def test_failed_fetch_is_cached_and_original_evidence_survives(self):
        fetch=Mock(return_value={});item={'id':'a','url':'https://example.com/a','text':'Original search excerpt'}
        with tempfile.TemporaryDirectory() as tmp:
            store=ArticleStore(Path(tmp),fetch)
            self.assertEqual(store.enrich([item]),[item]);store.enrich([item]);fetch.assert_called_once()

    def test_missing_page_retries_with_backoff_then_caches_recovered_evidence(self):
        now = [1000]
        fetch = Mock(side_effect=[{}, {}, {'text': 'Evidence from the recovered page. ' * 30}])
        item = {'id': 'a', 'url': 'https://example.org/recovered', 'text': 'Search snippet'}
        with tempfile.TemporaryDirectory() as tmp:
            store = ArticleStore(Path(tmp), fetch, lambda: now[0])
            store.enrich([item])
            self.assertEqual(store.retry_at, {'a': 1060})
            now[0] = 1059
            self.assertEqual(store.enrich([item]), [item])
            now[0] = 1060
            store.enrich([item])
            self.assertEqual(store.retry_at, {'a': 1360})
            now[0] = 1360
            self.assertEqual(store.enrich([item])[0]['evidenceType'], 'page-excerpt')
            self.assertEqual(store.retry_at, {})
            store.enrich([item])
            self.assertEqual(fetch.call_count, 3)

    def test_promising_insufficient_search_excerpt_fetches_even_when_long(self):
        item={'id':'a','url':'https://example.com/a','text':'Search excerpt. '*80,
              'materialQuality':{'verdict':'insufficient_evidence','pendingEvidence':False}}
        fetch=Mock(return_value={'text':'A fuller account with the missing result. '*50})
        with tempfile.TemporaryDirectory() as tmp:
            result=ArticleStore(Path(tmp),fetch).enrich([item])
        fetch.assert_called_once_with(item['url'])
        self.assertEqual(result[0]['evidenceType'],'page-excerpt')
        self.assertEqual(result[0]['materialQuality']['verdict'],'insufficient_evidence')

    def test_gzip_response_and_div_or_jsonld_fallback_extract_usable_evidence(self):
        import gzip
        prose = 'Concrete experimental measurements show that adaptive batching cuts tail latency by 42% under bursty load. ' * 6
        html = (
            '<html><head><script type="application/ld+json">'
            + json.dumps({'@type': 'Article', 'articleBody': prose})
            + '</script></head><body><div class="cookie-banner">Accept cookie consent policy</div>'
            + '<div class="post-body">' + prose + '</div></body></html>'
        ).encode('utf-8')
        compressed = gzip.compress(html)
        response = Mock(status=200)
        headers = {'Content-Type': 'text/html; charset=utf-8', 'Content-Encoding': 'gzip'}
        response.getheader.side_effect = lambda k, d='': headers.get(k, d)
        response.read.return_value = compressed
        connection = Mock(); connection.getresponse.return_value = response
        with patch('tide.sources.article_text.socket.getaddrinfo', return_value=[(None, None, None, None, ('93.184.216.34', 443))]), \
             patch('tide.sources.article_text.getproxies', return_value={}), patch('tide.sources.article_text.PinnedHTTPS', return_value=connection):
            page = read_page('https://example.com/post')
        self.assertEqual(page['evidenceType'], 'page-excerpt')
        self.assertIn('adaptive batching cuts tail latency', page['text'])
        self.assertNotIn('cookie consent', page['text'].lower())

    def test_permanently_unavailable_page_stops_hourly_retries_after_three_failures(self):
        now = [1000]
        fetch = Mock(return_value={})
        item = {'id': 'paywall', 'url': 'https://example.org/paywall', 'text': 'Teaser'}
        with tempfile.TemporaryDirectory() as tmp:
            store = ArticleStore(Path(tmp), fetch, lambda: now[0])
            store.enrich([item])
            self.assertEqual(store.retry_at, {'paywall': 1060})
            now[0] = 1060
            store.enrich([item])
            self.assertEqual(store.retry_at, {'paywall': 1360})
            now[0] = 1360
            store.enrich([item])
            self.assertEqual(store.retry_at, {})
            now[0] = 1360 + 3600
            store.enrich([item])
            self.assertEqual(fetch.call_count, 3)

    def test_canonical_url_deduplication_failed_url_recording_and_github_subdir_readme(self):
        from tide.sources.article_text import _github_raw_markdown_url
        self.assertEqual(
            _github_raw_markdown_url('https://github.com/acme/repo/tree/main/packages/core'),
            'https://raw.githubusercontent.com/acme/repo/main/packages/core/README.md',
        )
        fetch = Mock(side_effect=[
            {'text': 'Detailed technical post about deterministic scheduling. ' * 20, 'url': 'https://example.com/post'},
            {},
        ])
        items = [
            {'id': 'a', 'url': 'https://www.example.com/post?utm_source=hn', 'text': 'Short'},
            {'id': 'b', 'url': 'https://example.com/post/', 'text': 'Short'},
            {'id': 'c', 'url': 'https://example.org/broken', 'text': 'Short'},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            store = ArticleStore(Path(tmp), fetch, lambda: 1000)
            enriched = store.enrich(items)
            saved = json.loads((Path(tmp) / 'article-excerpts.json').read_text(encoding='utf-8'))
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual(enriched[0]['evidenceType'], 'page-excerpt')
        self.assertEqual(enriched[1]['evidenceType'], 'page-excerpt')
        self.assertTrue(all(isinstance(v.get('url'), str) and v['url'] for v in saved.values()))

    def test_batched_subprocess_fetch_and_custom_fetcher_guard(self):
        import io
        from tide.sources.article_text import fetch_articles, _read_pages_batch
        streamed = []
        with patch('tide.sources.article_text.read_page', side_effect=lambda u, timeout=5.5: {'url': u, 'text': f'Body for {u} ' * 30}):
            res = _read_pages_batch(
                ['https://example.com/a', 'https://example.com/b', 'http://127.0.0.1/private'],
                on_result=lambda u, d: streamed.append((u, d)),
            )
        self.assertEqual(set(res.keys()), {'https://example.com/a', 'https://example.com/b'})
        self.assertEqual({u for u, _ in streamed}, {'https://example.com/a', 'https://example.com/b'})

        ndjson = '\n'.join([
            json.dumps({'url': 'https://example.com/1', 'entry': {'url': 'https://example.com/1', 'text': 'Detailed technical post one. ' * 25}}),
            json.dumps({'url': 'https://example.com/2', 'entry': {'url': 'https://example.com/2', 'text': 'Detailed technical post two. ' * 25}}),
        ]) + '\n'
        fake_proc = Mock(
            stdin=io.StringIO(),
            stdout=io.StringIO(ndjson),
            returncode=0,
            poll=Mock(return_value=0),
        )
        items = [
            {'id': 'i1', 'url': 'https://example.com/1', 'text': 'Short'},
            {'id': 'i2', 'url': 'https://example.com/2', 'text': 'Short'},
        ]
        with tempfile.TemporaryDirectory() as tmp, \
             patch('tide.sources.article_text.subprocess.Popen', return_value=fake_proc) as popen_mock:
            store = ArticleStore(Path(tmp), clock=lambda: 1000)
            enriched = store.enrich(items)
        # Exactly one batched child subprocess for both URLs.
        self.assertEqual(popen_mock.call_count, 1)
        self.assertIn('--batch', popen_mock.call_args[0][0])
        self.assertEqual(enriched[0]['evidenceType'], 'page-excerpt')
        self.assertEqual(enriched[1]['evidenceType'], 'page-excerpt')
        self.assertEqual(fetch_articles([]), {})

    def test_batch_timeout_preserves_completed_articles_and_only_retries_slow_url(self):
        import subprocess as real_subprocess
        import sys
        from tide.sources import article_text

        fast_url = 'https://example.com/fast'
        slow_url = 'https://example.com/slow'
        stub = (
            'import json, sys, time\n'
            'urls = json.loads(sys.stdin.read())\n'
            f'fast = {fast_url!r}\n'
            'if fast in urls:\n'
            '    print(json.dumps({"url": fast, "entry": {"url": fast, "text": "Fast completed engineering post. " * 30, "fetchedAt": 1000, "evidenceType": "page-excerpt"}}), flush=True)\n'
            'time.sleep(5)\n'
        )
        real_popen = real_subprocess.Popen
        def spawn_stub(cmd, **kwargs):
            self.assertIn('--batch', cmd)
            return real_popen([sys.executable, '-u', '-c', stub], **kwargs)

        items = [
            {'id': 'fast', 'url': fast_url, 'text': 'Short'},
            {'id': 'slow', 'url': slow_url, 'text': 'Short'},
        ]
        # Call real fetch_articles with a tight timeout through ArticleStore.enrich.
        orig_fetch_articles = article_text.fetch_articles
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(article_text.subprocess, 'Popen', side_effect=spawn_stub), \
             patch.object(article_text, 'fetch_articles', side_effect=lambda urls: orig_fetch_articles(urls, total_timeout=0.35)):
            store = ArticleStore(Path(tmp), clock=lambda: 1000)
            enriched = store.enrich(items)
            saved = json.loads((Path(tmp) / 'article-excerpts.json').read_text(encoding='utf-8'))
        by_id = {m['id']: m for m in enriched}
        self.assertEqual(by_id['fast'].get('evidenceType'), 'page-excerpt')
        self.assertIn('Fast completed engineering post.', by_id['fast']['text'])
        self.assertNotIn('fast', store.retry_at)
        self.assertNotEqual(by_id['slow'].get('evidenceType'), 'page-excerpt')
        self.assertIn('slow', store.retry_at)
        self.assertTrue(any('Fast completed engineering post.' in v.get('text', '') for v in saved.values()))

    def test_fetch_articles_respects_stop_event_and_skips_false_retry_backoff(self):
        import subprocess as real_subprocess
        import sys
        import threading
        import time as real_time
        from tide.core.providers import STOP, stop_models
        from tide.sources import article_text

        u1 = 'https://example.com/cancel-a'
        u2 = 'https://example.com/cancel-b'
        stub = 'import sys, time\nsys.stdin.read()\ntime.sleep(10)\n'
        real_popen = real_subprocess.Popen
        def spawn_stub(cmd, **kwargs):
            return real_popen([sys.executable, '-u', '-c', stub], **kwargs)

        STOP.clear()
        try:
            def trigger_stop():
                real_time.sleep(0.15)
                stop_models()
            t = threading.Thread(target=trigger_stop, daemon=True)
            t.start()
            started = real_time.monotonic()
            with tempfile.TemporaryDirectory() as tmp, \
                 patch.object(article_text.subprocess, 'Popen', side_effect=spawn_stub):
                store = ArticleStore(Path(tmp), clock=lambda: 1000)
                store.enrich([
                    {'id': 'a', 'url': u1, 'text': 'Short'},
                    {'id': 'b', 'url': u2, 'text': 'Short'},
                ])
                elapsed = real_time.monotonic() - started
                saved = json.loads((Path(tmp) / 'article-excerpts.json').read_text(encoding='utf-8'))
            t.join(timeout=1)
            self.assertLess(elapsed, 2.0)
            self.assertEqual(store.retry_at, {})
            self.assertEqual(saved, {})
        finally:
            STOP.clear()

    def test_single_url_fetch_article_cancels_promptly_when_stop_set_mid_flight(self):
        import subprocess as real_subprocess
        import sys
        import threading
        import time as real_time
        from tide.sources import article_text

        stop = threading.Event()
        stub = 'import time\ntime.sleep(6)\n'
        real_popen = real_subprocess.Popen
        def spawn_stub(cmd, **kwargs):
            return real_popen([sys.executable, '-u', '-c', stub], **kwargs)

        def trigger_stop():
            real_time.sleep(0.15)
            stop.set()

        t = threading.Thread(target=trigger_stop, daemon=True)
        t.start()
        started = real_time.monotonic()
        with patch.object(article_text.subprocess, 'Popen', side_effect=spawn_stub):
            result = fetch_article('https://example.com/slow-single', stop=stop)
        elapsed = real_time.monotonic() - started
        t.join(timeout=1)
        self.assertEqual(result, {})
        self.assertLess(elapsed, 1.5)

    def test_arxiv_url_normalization_and_public_article_url(self):
        from tide.sources.social_discovery import public_article_url
        from tide.sources.source_identity import arxiv_abs_url, is_unversioned_arxiv_url

        self.assertEqual(arxiv_abs_url('https://arxiv.org/pdf/2605.15341'), 'https://arxiv.org/abs/2605.15341')
        self.assertEqual(arxiv_abs_url('https://arxiv.org/pdf/2605.15341.pdf'), 'https://arxiv.org/abs/2605.15341')
        self.assertEqual(arxiv_abs_url('https://arxiv.org/pdf/2605.15341v1.pdf'), 'https://arxiv.org/abs/2605.15341v1')
        self.assertEqual(arxiv_abs_url('https://export.arxiv.org/html/2605.15341v2'), 'https://arxiv.org/abs/2605.15341v2')
        self.assertEqual(arxiv_abs_url('https://alphaxiv.org/overview/2605.15341'), 'https://arxiv.org/abs/2605.15341')
        self.assertEqual(arxiv_abs_url('https://huggingface.co/papers/2605.15341'), 'https://arxiv.org/abs/2605.15341')
        self.assertEqual(arxiv_abs_url('https://example.com/blog/2605.15341'), '')

        self.assertTrue(is_unversioned_arxiv_url('https://arxiv.org/pdf/2605.15341'))
        self.assertTrue(is_unversioned_arxiv_url('https://arxiv.org/abs/2605.15341'))
        self.assertFalse(is_unversioned_arxiv_url('https://arxiv.org/abs/2605.15341v1'))
        self.assertFalse(is_unversioned_arxiv_url('https://arxiv.org/pdf/2605.15341v2.pdf'))
        self.assertFalse(is_unversioned_arxiv_url('https://example.com/post'))

        self.assertEqual(public_article_url('https://arxiv.org/pdf/2605.15341'), ('arxiv.org', 'https://arxiv.org/abs/2605.15341', ''))
        self.assertEqual(public_article_url('https://arxiv.org/pdf/2605.15341v1.pdf'), ('arxiv.org', 'https://arxiv.org/abs/2605.15341v1', ''))
        self.assertEqual(public_article_url('https://arxiv.org/html/2605.15341'), ('arxiv.org', 'https://arxiv.org/abs/2605.15341', ''))

    def test_read_page_fetches_arxiv_abs_for_pdf_url_and_extracts_citation_title(self):
        from tide.sources import article_text

        html = (
            '<html><head>'
            '<meta name="citation_title" content="Biological Context Does Not Reliably Improve LLM-Guided Experimental Optimization"/>'
            '<title>[2605.15341] Biological Context Does Not Reliably Improve LLM-Guided Experimental Optimization</title>'
            '</head><body><main>'
            '<h1 class="title mathjax"><span>Title:</span>Biological Context Does Not Reliably Improve LLM-Guided Experimental Optimization</h1>'
            '<blockquote class="abstract">'
            'Large language models are increasingly used as iterative optimizers across forty-five biological experimental design tasks. '
            * 6 +
            '</blockquote></main></body></html>'
        )
        seen_urls = []
        def fake_fetch(url, deadline, **kwargs):
            seen_urls.append(url)
            return 'text/html', html

        with patch.object(article_text, '_http_fetch_once', side_effect=fake_fetch):
            out = article_text.read_page('https://arxiv.org/pdf/2605.15341')

        self.assertEqual(seen_urls, ['https://arxiv.org/abs/2605.15341'])
        self.assertEqual(out.get('url'), 'https://arxiv.org/abs/2605.15341')
        self.assertEqual(
            out.get('title'),
            'Biological Context Does Not Reliably Improve LLM-Guided Experimental Optimization',
        )
        self.assertIn('forty-five biological experimental design tasks', out.get('text', ''))

    def test_article_store_replaces_stale_renamed_arxiv_snippet_and_resets_quality(self):
        v1_item = {
            'id': 'arxiv-renamed',
            'title': 'LEAP: Trajectory-Level Evaluation of LLMs in Iterative Scientific Design',
            'url': 'https://arxiv.org/pdf/2605.15341',
            'text': 'LEAP evaluates eight LLMs across 55 iterative scientific design tasks and shows over half of task winners flip when scored by trajectory.',
            'evidenceType': 'search-snippet',
            'materialQuality': {'verdict': 'accept', 'reason': 'stale v1 snippet'},
        }
        v2_abstract = (
            'Abstract: Across 45 experimental optimization problems in biology and 19 language models, '
            'we compare domain-aware prompting against domain-agnostic numeric feedback and find that '
            'biological context does not reliably improve optimization outcomes. ' * 4
        )
        def fake_fetcher(url):
            return {
                'url': 'https://arxiv.org/abs/2605.15341',
                'title': 'Biological Context Does Not Reliably Improve LLM-Guided Experimental Optimization',
                'text': v2_abstract,
                'fetchedAt': 1000,
                'evidenceType': 'page-excerpt',
            }

        with tempfile.TemporaryDirectory() as tmp:
            store = ArticleStore(Path(tmp), fetcher=fake_fetcher, clock=lambda: 1000)
            out = store.enrich([v1_item])

        updated = out[0]
        self.assertEqual(updated['url'], 'https://arxiv.org/abs/2605.15341')
        self.assertEqual(
            updated['title'],
            'Biological Context Does Not Reliably Improve LLM-Guided Experimental Optimization',
        )
        self.assertEqual(updated['evidenceType'], 'page-excerpt')
        self.assertIn('45 experimental optimization problems', updated['text'])
        self.assertNotIn('Original discovery excerpt:', updated['text'])
        self.assertNotIn('LEAP evaluates eight LLMs', updated['text'])
        self.assertNotIn('materialQuality', updated)

    def test_article_store_keeps_accepted_quality_when_live_arxiv_title_matches(self):
        matching_item = {
            'id': 'arxiv-same',
            'title': 'Scaling Verification for Long-Horizon Reasoning Agents',
            'url': 'https://arxiv.org/pdf/2605.99999',
            'text': 'Short search snippet about scaling verification for long-horizon reasoning agents.',
            'evidenceType': 'search-snippet',
            'materialQuality': {'verdict': 'accept', 'reason': 'solid empirical paper'},
        }
        def fake_fetcher(url):
            return {
                'url': 'https://arxiv.org/abs/2605.99999',
                'title': 'Scaling Verification for Long-Horizon Reasoning Agents',
                'text': 'Abstract: Detailed empirical study of scaling verification for long-horizon reasoning agents. ' * 8,
                'fetchedAt': 1000,
                'evidenceType': 'page-excerpt',
            }

        with tempfile.TemporaryDirectory() as tmp:
            store = ArticleStore(Path(tmp), fetcher=fake_fetcher, clock=lambda: 1000)
            out = store.enrich([matching_item])

        kept = out[0]
        self.assertEqual(kept['url'], 'https://arxiv.org/abs/2605.99999')
        self.assertEqual(kept['title'], 'Scaling Verification for Long-Horizon Reasoning Agents')
        self.assertEqual(kept['materialQuality'], {'verdict': 'accept', 'reason': 'solid empirical paper'})

if __name__=='__main__':unittest.main()
