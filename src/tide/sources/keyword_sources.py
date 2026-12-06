"""Keyless public search APIs for connection supply; only sanitized public keyword queries leave."""
import hashlib
import json
import zlib
import re
import threading
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from itertools import zip_longest
from urllib.error import HTTPError
from urllib.parse import urlencode, quote
from urllib.request import Request, urlopen
from tide.core.settings import read_json, write_json, file_lock
from tide.sources.discovery import plain, FeedTreeBuilder, ARXIV
from tide.sources.social_discovery import query_key, public_article_url
from tide.sources.article_text import ArticleStore

USER_AGENT = 'Tide/0.6 (local personal inspiration reader; public keyword search, no account)'
TIMEOUT = 5
MAX_BYTES = 1024*1024
QUERY_TTL = 24*3600
POOL_LIMIT = 300
PER_QUERY = 6
RECENT_DAYS = 365
# Papers with Code now redirects to Hugging Face and Lobsters has no JSON search, so neither is here.
# Keyless Semantic Scholar answered 429 to every query even 5 s apart, and DEV has no usable
# keyword search (tag listings rarely match; /articles/search returns recent low-reaction
# posts and often times out), so neither is queried; their labels stay for old ledger rows.
SOURCES = ('arxiv', 'hn', 'github', 'hf', 'se')
LABELS = {'arxiv': 'arXiv', 'hn': 'Hacker News', 'github': 'GitHub', 'hf': 'Hugging Face Papers',
          's2': 'Semantic Scholar', 'se': 'Stack Overflow', 'devto': 'DEV Community'}
# Network queries per call and source; the rest stay misses for the next batch or warm-up.
QUERY_LIMITS = {'arxiv': 2, 'hn': 6, 'github': 6, 'hf': 3, 'se': 3}
WORKERS = {'arxiv': 1, 'hn': 3, 'github': 1, 'hf': 2, 'se': 1}
KINDS = {'hn': 'community', 'github': 'editorial', 'se': 'community'}
DOMAINS = {'hn': '社区与技术', 'github': '项目与工程', 'se': '社区与技术'}
ARXIV_GAP = 3.1
# Papers stay relevant longer than posts: arXiv looks back three years.
ARXIV_DAYS = 3*365
ARXIV_WORDS = 4
_STOP = frozenset('a an and are as at by for from in into is it of on or the to via with'.split())
SE_SITE, SE_SCORE, SE_DAYS = 'stackoverflow', 2, 6*365
HN_POINTS = 8
HN_PAGES_PER_QUERY = PER_QUERY
GITHUB_MIN_STARS = 50
GITHUB_READMES_PER_QUERY = 5
_LOCK = threading.Lock()
_INFLIGHT = set()


class Window:
    """At most `limit` calls per `seconds` in this process; callers skip instead of waiting."""
    def __init__(self, limit, seconds):
        self.limit, self.seconds, self.calls, self.blocked, self.lock = limit, seconds, [], 0, threading.Lock()

    def take(self, now):
        with self.lock:
            self.calls = [t for t in self.calls if now-t < self.seconds]
            if now < self.blocked or len(self.calls) >= self.limit: return False
            self.calls.append(now); return True

    def block(self, until):
        with self.lock: self.blocked = max(self.blocked, until)


# Unauthenticated limits: GitHub search 10/min, Hugging Face search 50 per 5 min, Stack Exchange
# 300 a day per address (a third kept for this process).
WINDOWS = {'github': Window(8, 60), 'hf': Window(40, 300), 'hn': Window(120, 60), 'se': Window(100, 86400)}
_ARXIV = ARXIV


def http_get(url, accept):
    with urlopen(Request(url, headers={'User-Agent': USER_AGENT, 'Accept': accept, 'Accept-Encoding': 'gzip, deflate'}), timeout=TIMEOUT) as response:
        encoding = (response.headers.get('Content-Encoding') or '').strip().lower()
        data = response.read(MAX_BYTES+1)
    if len(data) > MAX_BYTES: raise ValueError('Response too large')
    if data and (data[:2] == b'\x1f\x8b' or encoding in ('gzip', 'x-gzip', 'deflate')):
        # Stack Exchange always compresses; the inflated size is bounded too.
        wbits = 16+zlib.MAX_WBITS if (data[:2] == b'\x1f\x8b' or 'gzip' in encoding) else -zlib.MAX_WBITS
        inflater = zlib.decompressobj(wbits)
        try:
            data = inflater.decompress(data, MAX_BYTES+1)
        except zlib.error:
            if encoding == 'deflate':
                inflater = zlib.decompressobj()
                data = inflater.decompress(data, MAX_BYTES+1)
            else:
                raise
        if len(data) > MAX_BYTES or inflater.unconsumed_tail: raise ValueError('Response too large')
    return data


def material(source, url, title, text, published, now, evidence, **extra):
    return {'id': 'web-'+hashlib.sha256(url.encode()).hexdigest()[:20], 'title': title[:200], 'text': text[:7000], 'url': url,
            'source': LABELS[source], 'domain': DOMAINS.get(source, '研究与技术'),
            'kind': KINDS.get(source, 'research'), 'evidenceType': evidence,
            'published': published, 'fetchedAt': datetime.fromtimestamp(now, timezone.utc).isoformat(),
            'scope': 'connection', 'supplySource': source, 'discoveryMethods':['search'], **extra}


def first(items):
    """One item per id, canonical URL or DOI, the earliest arrival kept."""
    from tide.sources.source_identity import article_key
    seen, out = set(), []
    for m in items:
        keys = {m['id'], m['url'], article_key(m.get('url', '')), *(['doi:'+m['doi']] if m.get('doi') else [])} - {''}
        if not keys & seen:
            seen.update(keys); out.append(m)
    return out


def iso(value):
    try:
        stamp = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return (stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)).isoformat()
    except (ValueError, TypeError):
        return ''


def recent(published, now, days=RECENT_DAYS):
    try:
        stamp = datetime.fromisoformat(str(published).replace('Z', '+00:00'))
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        return now-days*86400 <= stamp.timestamp() <= now+2*86400
    except (ValueError, TypeError):
        return False


def arxiv_url(value):
    match = re.fullmatch(r'https?://(?:www\.|export\.)?arxiv\.org/abs/([^?#]+?)(?:v\d+)?/?', value or '')
    return f'https://arxiv.org/abs/{match[1]}' if match else ''


def arxiv_query(terms, now):
    start = datetime.fromtimestamp(now-ARXIV_DAYS*86400, timezone.utc).strftime('%Y%m%d0000')
    end = datetime.fromtimestamp(now+86400, timezone.utc).strftime('%Y%m%d2359')
    # Every word of one term in the abstract, either term: exact phrases of two terms at once
    # matched nothing for 8 of 10 real queries; relevance order keeps the union on topic.
    groups = []
    for term in terms[:2]:
        words = [w for w in re.findall(r'[a-z0-9][a-z0-9-]*', term.lower()) if len(w) >= 2 and w not in _STOP][:ARXIV_WORDS]
        if words:
            groups.append('('+' AND '.join('abs:'+w for w in words)+')')
    if not groups:
        return ''
    return 'https://export.arxiv.org/api/query?'+urlencode({'search_query': f"({' OR '.join(groups)}) AND submittedDate:[{start} TO {end}]",
                                                            'sortBy': 'relevance', 'max_results': PER_QUERY+2})


def parse_arxiv(data, now, days=ARXIV_DAYS):
    atom = '{http://www.w3.org/2005/Atom}'
    root = ET.fromstring(data, parser=ET.XMLParser(target=FeedTreeBuilder()))
    out = []
    for entry in root.findall(atom+'entry'):
        url = arxiv_url((entry.findtext(atom+'id') or '').strip())
        title, text = plain(entry.findtext(atom+'title') or ''), plain(entry.findtext(atom+'summary') or '')
        published = iso(entry.findtext(atom+'published'))
        if url and title and len(text) >= 120 and recent(published, now, days):
            out.append(material('arxiv', url, title, text, published, now, 'abstract'))
    return out


def parse_hf(data, now):
    rows = json.loads(data)
    out = []
    for row in rows if isinstance(rows, list) else []:
        paper = row.get('paper') if isinstance(row, dict) and isinstance(row.get('paper'), dict) else row if isinstance(row, dict) else {}
        pid, title, text = paper.get('id'), paper.get('title'), paper.get('summary')
        if not (isinstance(pid, str) and re.fullmatch(r'\d{4}\.\d{4,5}', pid) and isinstance(title, str) and isinstance(text, str)):
            continue
        published = iso(paper.get('publishedAt') or row.get('publishedAt'))
        title, text = plain(title), plain(text)
        # The arXiv abstract page is canonical, so a paper found by both sources is one item.
        if title and len(text) >= 120 and recent(published, now):
            out.append(material('hf', f'https://arxiv.org/abs/{pid}', title, text, published, now, 'abstract',
                                discussionUrl=f'https://huggingface.co/papers/{pid}'))
    return out


def parse_hn(data, now):
    """Stories as (item, needs_page): self-posts carry their text, link posts need the article lead."""
    hits = json.loads(data).get('hits', [])
    out = []
    for hit in hits if isinstance(hits, list) else []:
        if not isinstance(hit, dict) or not isinstance(hit.get('title'), str) or not str(hit.get('objectID', '')).isdigit():
            continue
        if not isinstance(hit.get('points'), int) or hit['points'] < HN_POINTS:
            continue
        discussion = f"https://news.ycombinator.com/item?id={hit['objectID']}"
        article = public_article_url(hit.get('url')) if hit.get('url') else None
        stamp = hit.get('created_at_i')
        published = datetime.fromtimestamp(stamp, timezone.utc).isoformat() if isinstance(stamp, int) else ''
        text = plain(hit.get('story_text') or '')
        if not recent(published, now) or (hit.get('url') and not article):
            continue
        item = material('hn', article[1] if article else discussion, plain(hit['title']), text, published, now,
                        'post-text', discussionUrl=discussion, points=hit['points'])
        out.append((item, len(text) < 200))
    return out


def se_text(html_text):
    return plain(re.sub(r'<pre\b.*?</pre>', ' ', html_text or '', flags=re.S | re.I))


def parse_se(data, now):
    """Answered, upvoted questions as (question id, material without answer)."""
    rows = json.loads(data).get('items', [])
    out = []
    for q in rows if isinstance(rows, list) else []:
        if not isinstance(q, dict) or not isinstance(q.get('title'), str) or not isinstance(q.get('question_id'), int):
            continue
        if not isinstance(q.get('score'), int) or q['score'] < SE_SCORE or not q.get('answer_count'):
            continue
        stamp = q.get('creation_date')
        published = datetime.fromtimestamp(stamp, timezone.utc).isoformat() if isinstance(stamp, int) else ''
        url = f"https://stackoverflow.com/questions/{q['question_id']}"
        if recent(published, now, SE_DAYS):
            out.append((q['question_id'], material('se', url, plain(q['title']), se_text(q.get('body'))[:2500], published, now,
                                                   'qa-answer', score=q['score'])))
    return out


def readme_lead(markdown):
    """Readable prose from a README: no code, images, badges, tables or HTML chrome."""
    text = re.sub(r'```.*?```|~~~.*?~~~', ' ', markdown, flags=re.S)
    text = re.sub(r'<!--.*?-->', ' ', text, flags=re.S)
    text = re.sub(r'!\[[^\]]*\]\([^)]*\)', ' ', text)
    text = re.sub(r'\[([^\]]*)\]\([^)]*\)', r'\1', text)
    lines = []
    for line in text.splitlines():
        line = re.sub(r'^[#>*+\-\s]+|[*_`]+', '', plain(line)).strip()
        if len(line) >= 40 and not line.startswith('|') and not re.fullmatch(r'[\W\d_]+', line):
            lines.append(line)
    return '\n'.join(lines)[:3000]


_REPO_SPAM = re.compile(r'\b(?:torrent|cracked|keygen|pirated|cheat[- ]?engine|aimbot|free[- ]?download)\b', re.I)


def parse_github(data, now):
    items = json.loads(data).get('items', [])
    out = []
    for repo in items if isinstance(items, list) else []:
        if not isinstance(repo, dict) or not isinstance(repo.get('full_name'), str) or repo.get('fork') or repo.get('archived'):
            continue
        stars = repo.get('stargazers_count', 0)
        if not isinstance(stars, int) or stars < GITHUB_MIN_STARS:
            continue
        url, description = repo.get('html_url'), plain(repo.get('description') or '')
        if not re.fullmatch(r'https://github\.com/[\w.-]+/[\w.-]+', url or '') or len(description) < 20:
            continue
        if _REPO_SPAM.search(repo['full_name'] + ' ' + description):
            continue
        published = iso(repo.get('pushed_at'))
        if recent(published, now, 180):
            out.append(material('github', url, repo['full_name'], description, published, now, 'repo-description',
                                stars=stars))
    return out


class KeywordSources:
    """Per-(source, query) cached keyword search over keyless public APIs.

    queries arrive as (query, terms) pairs from connection_terms; a query is its
    terms joined, so nothing beyond the sanitized query is ever sent.
    """
    def __init__(self, directory, http=http_get, articles=None, clock=time.time, sleep=time.sleep):
        self.directory, self.path, self.http, self.clock, self.sleep = directory, directory/'keyword-discoveries.json', http, clock, sleep
        self.articles = articles or ArticleStore(directory)

    def pool(self, now=None):
        now = self.clock() if now is None else now
        def fresh(item):
            try: return 0 <= now-datetime.fromisoformat(item.get('fetchedAt', '')).timestamp() < 7*86400
            except (ValueError, TypeError): return False
        return [m for m in read_json(self.path, {}).get('items', []) if fresh(m)]

    def _stopped(self):
        try:
            from tide.core.providers import STOP
            return STOP.is_set()
        except Exception:
            return False

    def _get(self, source, url, accept):
        if self._stopped():
            raise RuntimeError('stopped')
        if source == 'arxiv':
            # arXiv asks for one request every three seconds (shared with the arXiv feeds).
            with _ARXIV['lock']:
                delay = max(0, _ARXIV['last']+ARXIV_GAP-time.monotonic())
                if self.sleep is time.sleep:
                    if delay > 0:
                        try:
                            from tide.core.providers import STOP
                            if STOP.wait(delay):
                                raise RuntimeError('stopped')
                        except RuntimeError:
                            raise
                        except Exception:
                            self.sleep(delay)
                else:
                    self.sleep(delay)
                if self._stopped():
                    raise RuntimeError('stopped')
                try: return self.http(url, accept)
                finally: _ARXIV['last'] = time.monotonic()
        if not WINDOWS[source].take(time.monotonic()):
            raise RuntimeError('rate-limited')
        try:
            data = self.http(url, accept)
        except HTTPError as error:
            if error.code in (403, 429): WINDOWS[source].block(time.monotonic()+60)
            raise
        if source == 'se':
            backoff = json.loads(data).get('backoff')
            if isinstance(backoff, int): WINDOWS['se'].block(time.monotonic()+backoff)
        return data

    def fetch(self, source, query, terms, now):
        if source == 'arxiv':
            url = arxiv_query(terms, now)
            if not url:
                return [], 0
            found = parse_arxiv(self._get('arxiv', url, 'application/atom+xml'), now)
            return found, len(found)
        if source == 'hf':
            found = parse_hf(self._get('hf', 'https://huggingface.co/api/papers/search?'+urlencode({'q': query, 'limit': PER_QUERY+2}), 'application/json'), now)
            return found, len(found)
        if source == 'hn':
            ranked, last_err = [], None
            for term in terms[:2]:
                try:
                    ranked.append(parse_hn(self._get('hn', 'https://hn.algolia.com/api/v1/search?'+urlencode({'query': term, 'tags': 'story', 'hitsPerPage': 10,
                                  'numericFilters': f'created_at_i>{int(now-RECENT_DAYS*86400)},points>={HN_POINTS}'}), 'application/json'), now))
                except Exception as exc:
                    if self._stopped():
                        raise
                    last_err = exc
            if not ranked and last_err is not None:
                raise last_err
            rows = list({r[0]['id']: r for row in zip_longest(*ranked) for r in row if r}.values())
            # Link posts get the cleaned article lead through the bounded, cached page reader.
            thin = [{**m, 'text': ''} for m, needs in rows if needs and m['url'] != m['discussionUrl']][:HN_PAGES_PER_QUERY]
            leads = {m['id']: {**m, 'text': m['text'].split('\n\nOriginal discovery excerpt:\n')[0]}
                     for m in self.articles.enrich(thin, limit=len(thin)) if m.get('evidenceType') == 'page-excerpt'}
            ready = [leads.get(m['id']) if (needs and m['url'] != m['discussionUrl']) else m for m, needs in rows if not needs or m['id'] in leads]
            return [m for m in ready if m][:PER_QUERY], len(rows)
        if source == 'se':
            return self.stack_exchange(terms, now)
        gh_parts = [f'"{t}"' if ' ' in t else t for t in (t.replace('"', '').strip() for t in terms[:2]) if t]
        q = '(' + ' OR '.join(gh_parts) + ')' if len(gh_parts) > 1 else (gh_parts[0] if gh_parts else '')
        if not q:
            return [], 0
        found = parse_github(self._get('github', 'https://api.github.com/search/repositories?'+urlencode(
            {'q': f"{q} pushed:>{datetime.fromtimestamp(now-180*86400, timezone.utc).strftime('%Y-%m-%d')} stars:>={GITHUB_MIN_STARS}", 'per_page': 10}),
            'application/vnd.github+json'), now)
        def readme(repo):
            if self._stopped():
                return repo
            lead = ''
            for name in ('README.md', 'readme.md'):
                if self._stopped():
                    break
                try:
                    lead = readme_lead(self.http(f"https://raw.githubusercontent.com/{quote(repo['title'])}/HEAD/{name}", 'text/plain').decode('utf-8', 'replace'))
                    if len(lead) >= 200:
                        break
                except Exception:
                    lead = ''
            return {**repo, 'text': repo['text']+'\n\n'+lead, 'evidenceType': 'repo-readme'} if len(lead) >= 200 else repo
        with ThreadPoolExecutor(max_workers=GITHUB_READMES_PER_QUERY) as pool:
            leads = list(pool.map(readme, found[:GITHUB_READMES_PER_QUERY]))
        return [*leads, *found[GITHUB_READMES_PER_QUERY:]][:PER_QUERY], len(found)

    def stack_exchange(self, terms, now):
        """Question plus its top answer: the answer is where a Stack Overflow thread has substance.

        One title search per term: the whole multi-term query matched nothing, and a body
        match on one term is mostly off-topic, while a title match stays on it.
        """
        ranked, last_err = [], None
        for term in terms[:2]:
            try:
                ranked.append(parse_se(self._get('se', 'https://api.stackexchange.com/2.3/search/advanced?'+urlencode(
                    {'order': 'desc', 'sort': 'relevance', 'title': term, 'site': SE_SITE, 'pagesize': 10, 'answers': 1,
                     'fromdate': int(now-SE_DAYS*86400), 'filter': 'withbody'}), 'application/json'), now))
            except Exception as exc:
                if self._stopped():
                    raise
                last_err = exc
        if not ranked and last_err is not None:
            raise last_err
        found = list({qid: (qid, m) for row in zip_longest(*ranked) for qid, m in (r for r in row if r)}.values())[:PER_QUERY]
        if not found:
            return [], 0
        rows = json.loads(self._get('se', f"https://api.stackexchange.com/2.3/questions/{';'.join(str(i) for i, _ in found)}/answers?"+urlencode(
            {'order': 'desc', 'sort': 'votes', 'site': SE_SITE, 'pagesize': 30, 'filter': 'withbody'}), 'application/json')).get('items', [])
        best = {}
        for a in rows if isinstance(rows, list) else []:
            if isinstance(a, dict) and isinstance(a.get('question_id'), int) and isinstance(a.get('score'), int):
                key = (bool(a.get('is_accepted')), a['score'])
                if a['question_id'] not in best or key > best[a['question_id']][0]: best[a['question_id']] = (key, a)
        out = []
        for qid, m in found:
            answer = se_text(best[qid][1].get('body')) if qid in best else ''
            if len(answer) >= 200:
                out.append({**m, 'text': (m['text']+'\n\nTop answer:\n'+answer)[:7000]})
        return out, len(found)

    def search(self, queries, on_items=None):
        """Fetch stale (source, query) pairs concurrently; returns only new items and per-source counts.

        Each source fails on its own and a failure is not cached, so it is retried later.
        on_items(items) is called as each fetch lands, before the whole search ends.
        """
        now, started = self.clock(), time.monotonic()
        pairs = [(q, list(t)) for q, t in dict((q, tuple(t)) for q, t in queries if isinstance(q, str) and q.strip() and t).items()
                 if re.search(r'[A-Za-z]', q)]
        stats = {s: {'queried': 0, 'returned': 0, 'accepted': 0, 'cached': 0, 'errors': 0, 'deferred': 0} for s in SOURCES}
        cache = read_json(self.path, {}).get('queryCache', {})
        jobs = []
        with _LOCK:
            for source in SOURCES:
                for query, terms in pairs:
                    key = source+'|'+query_key(query)
                    if 0 <= now-cache.get(key, {}).get('fetchedAt', -QUERY_TTL) < QUERY_TTL: stats[source]['cached'] += 1
                    elif (str(self.directory), key) in _INFLIGHT or sum(j[0] == source for j in jobs) >= QUERY_LIMITS[source]:
                        stats[source]['deferred'] += 1
                    else:
                        jobs.append((source, query, terms, key)); _INFLIGHT.add((str(self.directory), key))
        found, done = [], {}
        def run(job):
            source, query, terms, key = job
            if self._stopped():
                return
            try:
                items, returned = self.fetch(source, query, terms, now)
            except Exception as error:
                if self._stopped():
                    return
                # Only the class name: raw error text may echo the request.
                with _LOCK: stats[source].update(queried=stats[source]['queried']+1, errors=stats[source]['errors']+1,
                                                 errorType=error.__class__.__name__)
                return
            with _LOCK:
                row = stats[source]
                row.update(queried=row['queried']+1, returned=row['returned']+returned, accepted=row['accepted']+len(items))
                done[key] = {'query': query, 'fetchedAt': now, 'ids': [m['id'] for m in items]}
                found.extend(items)
            if on_items and items: on_items(items)
        def run_source(source):
            with ThreadPoolExecutor(max_workers=WORKERS[source], thread_name_prefix='tide-keyword-'+source) as pool:
                list(pool.map(run, [j for j in jobs if j[0] == source]))
        try:
            if jobs:
                with ThreadPoolExecutor(max_workers=len(SOURCES), thread_name_prefix='tide-keyword') as pool:
                    list(pool.map(run_source, SOURCES))
            with _LOCK, file_lock(self.path.parent, '.'+self.path.name+'.lock'):
                data = read_json(self.path, {})
                items = first([*found, *self.pool(now)])[:POOL_LIMIT]
                kept = {k: v for k, v in data.get('queryCache', {}).items() if isinstance(v, dict) and 0 <= now-v.get('fetchedAt', 0) < 7*86400}
                if jobs:
                    write_json(self.path, {'items': items, 'checkedAt': now, 'queryCache': {**kept, **done}})
        finally:
            with _LOCK: _INFLIGHT.difference_update((str(self.directory), j[3]) for j in jobs)
        return {'items': first(found), 'sources': stats,
                'queries': len(pairs), 'seconds': round(time.monotonic()-started, 1)}
