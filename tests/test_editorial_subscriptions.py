"""Regression coverage for daily feed refreshes shared by concurrent recommendation requests."""
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError

from tide.core.settings import read_json, write_json
from tide.sources.catalog import EN_FEEDS, ZH_FEEDS
from tide.sources.discovery import DiscoveryStore, REFRESH_SECONDS
from tide.sources.material_quality import screen


class EditorialSubscriptionsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)

    def test_conversation_language_and_shared_cache(self):
        def source(feed):
            return [{'id': feed[0]}]
        zh, en = [DiscoveryStore(self.directory, source, sites=False, request={'conversationLanguage': lang})
                  for lang in ('zh-CN', 'en')]
        with ThreadPoolExecutor(2) as pool:
            views = list(pool.map(lambda store: store.load(), (zh, en)))
        for store, view, feeds in zip((zh, en), views, (ZH_FEEDS, EN_FEEDS)):
            ids = [feed[0] for feed in feeds]
            self.assertEqual([m['id'] for m in view['items']], ids)
            self.assertEqual([m['id'] for m in store.cached()['items']], ids)
            store.fetcher = Mock(side_effect=AssertionError('unexpected network request'))
            self.assertEqual(store.load()['feedIds'], ids)
            store.fetcher.assert_not_called()

    def test_retry_only_a_transient_failure_and_honor_cooldown(self):
        denied = HTTPError('https://example.org', 429, 'busy', {'Retry-After': '3600'}, None)
        fetch = Mock(side_effect=[URLError(TimeoutError()), TimeoutError(), [{'id':'recovered'}], denied])
        store = DiscoveryStore(self.directory, fetch, sites=False)
        feed = EN_FEEDS[0]
        with patch.object(store, 'feeds', return_value=[feed]), patch('tide.sources.discovery.RETRY_DELAYS', (0, 0)):
            self.assertEqual(store.load()['items'][0]['id'], 'recovered')
            cache = read_json(store.path, {})
            state = cache['sources'][feed[0]]
            self.assertEqual(state['nextCheck'] - state['updatedAt'], REFRESH_SECONDS)
            state['nextCheck'] = 0
            write_json(store.path, cache)
            self.assertTrue(store.load()['stale'])
            state = read_json(store.path, {})['sources'][feed[0]]
            self.assertGreaterEqual(state['nextCheck'] - state['updatedAt'], 3600)
            self.assertEqual(store.load()['items'][0]['id'], 'recovered')
            self.assertEqual(fetch.call_count, 4)

    def test_clearing_cache_while_a_worker_is_fetching(self):
        started, release = Event(), Event()
        def fetch(feed):
            started.set()
            self.assertTrue(release.wait(3))
            return [{'id':'late'}]
        store = DiscoveryStore(self.directory, fetch, sites=False)
        with patch.object(store, 'feeds', return_value=EN_FEEDS[:1]), ThreadPoolExecutor(1) as pool:
            fetching = pool.submit(store.load)
            try:
                self.assertTrue(started.wait(3))
                self.assertIn('refresh in progress', store.load()['errors'][0])
                store.path.unlink()
            finally:
                release.set()
            self.assertEqual(fetching.result()['items'], [])
            self.assertFalse(store.path.exists())

    def test_thin_subscription_needs_body_before_model_review(self):
        material = {'id':'a', 'url':'https://example.org/a', 'feedId':EN_FEEDS[0][0],
                    'title':'Study', 'text':'A brief claim in a teaser.', 'evidenceType':'feed-summary'}
        model = Mock()
        ready, decisions = screen([material], model, self.directory)
        self.assertFalse(ready)
        self.assertEqual(decisions[0]['verdict'], 'insufficient_evidence')
        model.assert_not_called()
