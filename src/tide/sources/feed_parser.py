"""Bounded RSS/Atom parsing and exact public text normalization."""
import hashlib
import html
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin, urlsplit
from tide.sources.previews import feed_image
from tide.sources.catalog import TITLE_ONLY_FEEDS, WORK_CATEGORIES, feed_scope

def plain(text):
    text = re.sub(r'<(script|style)\b[^>]*>.*?</\1\s*>', ' ', text or '', flags=re.I | re.S)
    return re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]*>', ' ', text))).strip()

class FeedTreeBuilder(ET.TreeBuilder):
    def doctype(self, name, pubid, system):
        raise ValueError('XML declarations not supported')

def parse_feed(data, feed, now=None):
    # Reject real DTDs, not HTML examples inside an article's CDATA body.
    root = ET.fromstring(data, parser=ET.XMLParser(target=FeedTreeBuilder()))
    now = now or time.time()
    out = []
    entries = root.findall('.//item') or root.findall('{http://www.w3.org/2005/Atom}entry')
    def field(node, name):
        child = node.find(name)
        if child is None:
            child = node.find('{http://www.w3.org/2005/Atom}'+name)
        return (child.text or '') if child is not None else ''
    for entry in entries[:30]:
        title = plain(field(entry, 'title'))[:200]
        url = field(entry, 'link').strip()
        if not url:
            links = entry.findall('{http://www.w3.org/2005/Atom}link')
            child = next((x for x in links if x.get('rel', 'alternate') == 'alternate'), links[0] if links else None)
            url = child.get('href', '') if child is not None else ''
        try:
            if url and not urlsplit(url).scheme and len(feed) > 3 and feed[3]:
                url = urljoin(feed[3], url)
            parsed_url = urlsplit(url)
            _ = parsed_url.port
        except ValueError:
            continue
        if parsed_url.scheme not in ('http', 'https') or not parsed_url.hostname:
            continue
        if feed[0].startswith('arxiv'):
            match = re.fullmatch(r'https?://(?:www\.|export\.)?arxiv\.org/abs/([^?#]+?)(?:v\d+)?/?', url)
            if match:
                url = f'https://arxiv.org/abs/{match[1]}'
            elif (parsed_url.hostname or '').endswith('arxiv.org'):
                continue  # API errors arrive as an entry linking to arxiv.org/api/errors
        if feed[0].startswith('reddit'):
            match = re.fullmatch(r'https://www\.reddit\.com/r/([^/]+)/comments/([A-Za-z0-9]+)(?:/[^/]*)?/?', url)
            if not match:
                continue
            url = f'https://www.reddit.com/r/{match[1].lower()}/comments/{match[2].lower()}/'
        date = (field(entry, 'pubDate') or field(entry, 'published')
                or field(entry, 'updated') or field(entry, '{http://purl.org/dc/elements/1.1/}date'))
        try:
            date = ' '.join(date.split())
            iso = re.sub(r' ([+-]\d{2})(\d{2})$', r'\1:\2', date)
            try:
                stamp = parsedate_to_datetime(date) if ',' in date else datetime.fromisoformat(iso.replace('Z', '+00:00'))
            except ValueError:
                stamp = parsedate_to_datetime(date)
            if stamp.tzinfo is None:
                zone = timezone(timedelta(hours=8)) if feed[0] == 'ithome-tw' else timezone.utc
                stamp = stamp.replace(tzinfo=zone)
            if now-stamp.timestamp() > 45*86400 or stamp.timestamp()-now > 2*86400:
                continue
            date = stamp.isoformat()
        except (ValueError, TypeError, OverflowError):
            date = ''
        # Many publishers put only a teaser in description and the actual article
        # in content:encoded. Dropping that body made grounded workers abstain.
        body = (field(entry, '{http://purl.org/rss/1.0/modules/content/}encoded')
                or field(entry, 'content'))
        summary = max((plain(body), plain(field(entry, 'description')), plain(field(entry, 'summary'))), key=len)[:7000]
        if feed[0] in TITLE_ONLY_FEEDS and not summary:
            summary = title
        fields = {}
        if feed[0].startswith('arxiv'):
            primary = entry.find('{http://arxiv.org/schemas/atom}primary_category')
            categories = [c.get('term', '') for c in entry.findall('{http://www.w3.org/2005/Atom}category')][:12]
            if primary is not None and primary.get('term'):
                fields = {'field': primary.get('term')[:40], 'categories': [c[:40] for c in categories if c]}
        if title and summary:
            out.append({'id': 'web-'+hashlib.sha256(url.encode()).hexdigest()[:20], 'title': title, 'url': url,
                        'text': summary, 'evidenceType': 'feed-body' if body and len(plain(body)) >= len(summary) else 'feed-summary',
                        'imageUrl': feed_image(entry, url), 'published': date, 'fetchedAt': datetime.fromtimestamp(now, timezone.utc).isoformat(),
                        'source': feed[1], 'domain': feed[2], 'kind': 'research' if feed[0].startswith('arxiv') else 'community' if feed[0].startswith('reddit') else 'editorial',
                        'feedId': feed[0], 'discoveryMethods':['subscription'], **fields, **({'scope': 'connection'} if feed_scope(feed) else {})})
    return out
