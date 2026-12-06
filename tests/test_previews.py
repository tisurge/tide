import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from tide.sources.discovery import parse_feed
from tide.recommendation.generation.skill_generation import writer_materials
from tide.sources.previews import PreviewStore, ImageMetadata, image_url, fetch_cover

REF={'url':'https://hackaday.com/2026/09/24/example/', 'source':'Hackaday', 'seed':False}

class PreviewTests(unittest.TestCase):
    def test_feed_images_and_model_input_stay_separate(self):
        xml=b'''<rss xmlns:media="http://search.yahoo.com/mrss/"><channel><item><title>A source</title><link>https://hackaday.com/article/</link><description>Useful article summary here.</description><media:thumbnail url="https://hackaday.com/image.jpg"/></item></channel></rss>'''
        item=parse_feed(xml,('example', 'Example', 'Tech', 'https://hackaday.com/feed/'))[0]
        self.assertEqual(item['imageUrl'],'https://hackaday.com/image.jpg')
        self.assertNotIn('imageUrl',writer_materials([item])[0])
        html=b'''<rss><channel><item><title>A source</title><link>https://hackaday.com/article/</link><description><![CDATA[<img width="1" height="1" src="/tracking.gif"><img src="/cover.jpg">A useful summary.]]></description></item></channel></rss>'''
        self.assertEqual(parse_feed(html,('example', 'Example', 'Tech', 'https://hackaday.com/feed/'))[0]['imageUrl'],'https://hackaday.com/cover.jpg')

    def test_og_priority_and_unsafe_urls(self):
        parser=ImageMetadata(REF['url'])
        parser.feed('<img src="/logo.jpg"><meta name="twitter:image" content="/twitter.jpg"><meta content="/cover.jpg?a=1&amp;b=2" property="og:image">')
        self.assertEqual(parser.pick(),'https://hackaday.com/cover.jpg?a=1&b=2')
        for url in ['javascript:alert(1)','data:image/png,x','file:///etc/passwd','http://example.com/a','https://127.0.0.1/a','https://[::1]/a','https://host.local/a','https://user:pass@example.com/a','https://example.com:8080/a']:
            self.assertEqual(image_url(url),'',url)
        parser=ImageMetadata(REF['url']);parser.feed('<img src="/logo.jpg">')
        self.assertEqual(parser.pick(),'')

    def test_cache_failures_seeds_and_direct_feed_image(self):
        calls=[]
        def fetch(url):calls.append(url);return 'https://hackaday.com/cover.jpg'
        with tempfile.TemporaryDirectory() as tmp:
            store=PreviewStore(Path(tmp),fetch)
            self.assertIsNone(store.get([{'seed':True}])['image'])
            self.assertTrue(store.get([{**REF,'imageUrl':'https://hackaday.com/rss.jpg'}])['image'])
            self.assertFalse(calls)
            self.assertEqual(store.get([REF]),store.get([REF]))
            self.assertEqual(len(calls),1)
            self.assertTrue(PreviewStore(Path(tmp),lambda _:self.fail('Cached image refetched')).get([REF])['image'])
            other={**REF,'url':REF['url']+'bad'}
            fail=PreviewStore(Path(tmp),lambda _:(_ for _ in ()).throw(TimeoutError()))
            self.assertIsNone(fail.get([other])['image'])
            fail.fetcher=lambda _:self.fail('Failure was not cached')
            self.assertIsNone(fail.get([other])['image'])

    def test_slow_preview_does_not_hold_lock_or_queue_unbounded_work(self):
        entered,release=threading.Event(),threading.Event()
        def fetch(_):entered.set();release.wait(timeout=2);return ''
        with tempfile.TemporaryDirectory() as tmp:
            store=PreviewStore(Path(tmp),fetch)
            thread=threading.Thread(target=store.get,args=([REF],));thread.start()
            try:
                self.assertTrue(entered.wait(timeout=1))
                started=time.monotonic()
                self.assertTrue(store.get([REF])['pending'])
                self.assertLess(time.monotonic()-started,.1)
                self.assertTrue(store.lock.acquire(timeout=.1));store.lock.release()
            finally:release.set();thread.join(timeout=2)

    def test_page_redirect_cannot_fetch_local_or_arbitrary_hosts(self):
        class Opener:
            calls=[]
            def open(self,request,timeout):
                self.calls.append(request.full_url)
                raise HTTPError(request.full_url,302,'redirect',{'Location':'https://127.0.0.1/private'},None)
        opener=Opener()
        with patch('tide.sources.previews.build_opener',return_value=opener):
            self.assertEqual(fetch_cover(REF['url']),'')
            self.assertEqual(fetch_cover('https://unknown.example.com/page'),'')
        self.assertEqual(opener.calls,[REF['url']])

if __name__=='__main__':unittest.main()
