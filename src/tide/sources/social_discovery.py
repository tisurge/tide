"""Public social search: fixed queries, tool evidence, independent bounded cache."""
import hashlib
import re
import socket
import time
from datetime import datetime, timezone
from itertools import zip_longest
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
import ipaddress
import threading
from concurrent.futures import ThreadPoolExecutor
from tide.core.settings import read_json, write_json, file_lock
from tide.sources.feed_parser import plain

VERSION = 1
TTL = 6*3600
PUBLIC_POOL_LIMIT = 400
TARGETED_QUERY_LIMIT = 6
PRIVATE_NAMES = 'private-names.json'
# Results of one keyword query are reused for a day before it is searched again.
QUERY_TTL = 24*3600
TARGETED_POOL_LIMIT = 240
# A batch's background search and the post-batch warm-up share one process.
_TARGETED_LOCK = threading.Lock()
_SEARCHING = set()
# Capitalised or alphanumeric keyword tokens outside this list may be internal
# system names (a gateway, a project codename); such a keyword is never searched.
PUBLIC_TERMS = frozenset((
    'ai api llm llms gpu gpus cpu tpu cuda mlx kv cache json yaml sql nosql orm http grpc rpc sse '
    'ssh tls dns tcp udp quic ebpf simd jit aot lsp ast wal lsm mvcc crdt ssr rsc git github gitlab '
    'hive spark kafka flink parquet python rust java go golang cpp c++ zig swift kotlin typescript '
    'kubernetes k8s docker linux mac uv bun deno react nextjs sqlite postgres redis duckdb ray triton '
    'agent agents agentic coding code rl rlhf rlvr grpo dpo ppo reasoning classifier rubric '
    'mcp a2a rag graphrag e2e ci cd lora moe fp8 bf16 int4 int8 r1 v3 o1 o3 o4 4o '
    'openai anthropic claude codex gpt chatgpt copilot deepseek qwen llama gemini mistral ollama '
    'cursor trae traex dspy langgraph vllm sglang tensorrt pytorch opentelemetry prometheus '
    'cli macos ios android html css ui ux sdk ide npm graphql wasm webgpu '
    'benchmark benchmarks eval evals tokenizer tokenization embedding embeddings dataset datasets prompt prompts '
    'workflow workflows frontend backend middleware serverless microservice microservices observability telemetry '
    'multimodal chatbot finetuning fine-tuning multi-agent dedup deduplication gameplay bugfix server servers'
).split())
# Plain lowercase words must be real words: in this dictionary (inflections stripped),
# in PUBLIC_TERMS, or seen in ATTESTED fetched public articles. Coined lowercase
# names ("sampleagent") are not. The bundled vocabulary is identical on every OS.
DICTIONARY = 'bundled-public-vocabulary-v1'
_WORDS = None
# A capitalised or alphanumeric token outside PUBLIC_TERMS may leave only if it already
# appears, in exactly that spelling, in this many fetched public articles.
ATTESTED = 2
_TOKEN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9+.'_-]*[A-Za-z0-9+])?")
# Path and label parts too common to identify anything private.
_COMMON_NAMES = frozenset((
    'users home documents desktop downloads library tmp private var mnt root src code repo repos '
    'project projects work workspace workspaces dev git local opt data app apps codex cursor claude '
    'remote ssh default main master'
).split()) | {'未标记项目', '无工作区', '本机', '远程来源', '手动导入'}
# English prose glue words that appear inside LLM-written privateTerms explanations
# ("User's default npm registry is the private mirror bnpm.internal.example..."). Only ignored
# when parsing prose sentences; short explicit private identifiers still block any word.
_PROSE_STOPWORDS = frozenset((
    'the and for with which that this from into are was were has have had been can could will would '
    'not but all any one two used uses using cited mentioned mentions involves involving refers '
    'default internal private local public system product project session sessions source sources '
    'name names term terms repository repo repos package packages mirror registry branch branches '
    'service services platform framework tool tools model models host hosts user users team teams '
    'space server client proxy gateway mirror returns return error status test testing output '
    'profile data query queries search leak prevent preventing work coding agentic'
).split())
_PROSE_SENTENCE_RE = re.compile(r'[。，；！？：、]|(?:\.\s)|(?:,\s)')
_PROSE_QUOTED_CJK_RE = re.compile(r'[（(《“「]([\u4e00-\u9fff]{2,8})[）)》”」]')
_GENERIC_CJK_PROSE = frozenset((
    '内部系统', '内部项目', '内部仓库', '内部名称', '内部工具', '内部平台', '内部主机',
    '内部产品', '内部模型', '内部代码', '内部术语', '工作术语', '代码仓库', '项目名称',
    '系统名称', '产品名称', '主机名称', '公网搜索', '搜索泄露', '命令行工具', '推理平台',
))
_GENERIC_TOKENS = frozenset((
    'work summary analysis session sessions documentation technical management software version '
    'application desktop data user users system design method tool tools model models ai assistant '
    'mode modes greeting conversation opening local product general knowledge '
    'coverage rate rates accuracy precision recall ground truth score scores scoring metric metrics '
    'result results quality performance error errors failure failures typo typos proofreading '
    'punctuation formatting correction corrections check checks checking status update updates '
    'config configuration setting settings feature features issue issues report reports table tables '
    'document documents file files list lists comparison comparisons threshold thresholds ratio ratios '
    'count counts average weighted level levels online offline current recent new old'
).split())
_GENERIC_CJK = frozenset((
    '校对', '标点', '错别字', '格式调整', '覆盖率', '准确率', '指标对比', '统计口径',
    '数据对比', '工作总结', '状态更新', '配置修改',
))


def is_generic_phrase(phrase):
    if not isinstance(phrase, str) or not phrase.strip():
        return True
    words = _TOKEN.findall(phrase)
    cjk = ''.join(re.findall(r'[\u4e00-\u9fff]+', phrase))
    if words and all(w.lower() in _GENERIC_TOKENS for w in words) and (not cjk or cjk in _GENERIC_CJK):
        return True
    if not words and cjk in _GENERIC_CJK:
        return True
    return False
TOPICS = ('coding agents open source', 'AI models inference systems',
          'developer tools CLI workflows', 'distributed systems databases engineering',
          'AI products launches benchmarks', 'software architecture performance postmortem')


def public_queries(now):
    # No private sessions, profiles, project names or user-supplied queries enter search.
    start = int(now//TTL) % len(TOPICS)
    date = datetime.fromtimestamp(now-45*86400, timezone.utc).strftime('%Y-%m-%d')
    return [f'site:{host} {TOPICS[(start+i) % len(TOPICS)]} after:{date}'
            for i in range(3) for host in ('reddit.com', 'x.com')]


def public_keyword(keyword):
    """One searchable public technology phrase from a profile keyword, or ''."""
    if not isinstance(keyword, str):
        return ''
    tokens = re.findall(r"[A-Za-z0-9][A-Za-z0-9+.'_-]*", keyword)
    if any((t != t.lower() or re.search(r'\d', t)) and t.lower() not in PUBLIC_TERMS for t in tokens):
        return ''
    # "model routing model routing" / "Chinese / English": use the longest Latin run.
    runs = [re.findall(r"[A-Za-z0-9][A-Za-z0-9+.'_-]*", run) for run in re.split(r'[\u3000-\u9fff/|,;()（）]+', keyword)]
    latin = max(runs, key=len, default=[])
    if len(latin) >= 2 and not all(t.lower() in _GENERIC_TOKENS for t in latin):
        return ' '.join(latin)[:60]
    cjk = ''.join(re.findall(r'[\u4e00-\u9fff]+', keyword))
    if len(latin) == 1 and latin[0].lower() in PUBLIC_TERMS and len(cjk) >= 3 and cjk not in _GENERIC_CJK:
        return f'{latin[0]} {cjk}'[:32]
    return cjk[:20] if not tokens and len(cjk) >= 4 and cjk not in _GENERIC_CJK else ''


def _dictionary():
    global _WORDS
    if _WORDS is None:
        from tide.sources.public_words import WORDS
        _WORDS = WORDS
    return _WORDS


def _stems(word):
    yield word
    for suffix, repl in (('ies', 'y'), ('es', ''), ('s', ''), ('ed', ''), ('ed', 'e'), ('d', ''), ('ing', ''), ('ing', 'e')):
        if word.endswith(suffix) and len(word)-len(suffix) >= 3:
            stem = word[:-len(suffix)] + repl
            yield stem
            # Handle doubled trailing consonant (running->run, caching/tuning handled above, planning->plan, pinned->pin).
            if not repl and len(stem) >= 4 and stem[-1] == stem[-2] and stem[-1].isalpha():
                yield stem[:-1]


def _plain_name(value):
    return re.sub(r'[^a-z0-9\u4e00-\u9fff]+', '', value.lower())


def _is_prose_private_entry(value):
    text = value.strip()
    if _PROSE_SENTENCE_RE.search(text):
        return True
    words = text.split()
    if len(words) >= 5 and any(w.strip('.,;:!?').lower() in _PROSE_STOPWORDS for w in words):
        return True
    return False


def private_names(values):
    """Normalised local names (project and cwd parts, repos, hosts, profile-flagged terms)."""
    out = set()
    for value in values:
        if not isinstance(value, str):
            continue
        text = value.strip()
        if not text:
            continue
        if _is_prose_private_entry(text):
            # Prose explanation sentences (e.g. "User's default npm registry is the private mirror
            # bnpm.internal.example..." or CJK explanations of internal terms) contain real internal
            # codenames alongside ordinary descriptive prose. Extract every non-public identifier and
            # any short quoted/parenthesized CJK proper name without poisoning PUBLIC_TERMS or glue words.
            for match in _PROSE_QUOTED_CJK_RE.findall(text):
                if match not in _GENERIC_CJK_PROSE:
                    out.add(match)
            for part in re.split(r'[\\/:|·@、，。；！？：（）()\[\],;]+|\s+', text):
                cleaned = part.strip('.,;:!?\'\"`')
                if not cleaned:
                    continue
                if re.search(r'[\u4e00-\u9fff]', cleaned):
                    # Extract embedded Latin/alphanumeric identifiers inside CJK prose segments.
                    for sub in re.findall(r'[A-Za-z0-9][A-Za-z0-9._-]*', cleaned):
                        sub_name = _plain_name(sub)
                        if (len(sub_name) >= 3
                                and sub_name not in _COMMON_NAMES
                                and sub_name not in PUBLIC_TERMS
                                and sub_name not in _PROSE_STOPWORDS):
                            out.add(sub_name)
                    continue
                name = _plain_name(cleaned)
                if (len(name) >= 3
                        and name not in _COMMON_NAMES
                        and cleaned not in _COMMON_NAMES
                        and name not in PUBLIC_TERMS
                        and name not in _PROSE_STOPWORDS):
                    out.add(name)
                if '.' in cleaned:
                    for seg in cleaned.split('.'):
                        seg_name = _plain_name(seg)
                        if (len(seg_name) >= 3
                                and seg_name not in _COMMON_NAMES
                                and seg_name not in PUBLIC_TERMS
                                and seg_name not in _PROSE_STOPWORDS
                                and seg_name not in {'com', 'org', 'net', 'edu', 'gov', 'html', 'json', 'yaml', 'txt', 'md', 'py', 'js', 'ts'}):
                            out.add(seg_name)
            continue
        for part in re.split(r'[\\/:|·@]+|\s+', text):
            name = _plain_name(part)
            if len(name) >= (2 if re.search(r'[\u4e00-\u9fff]', name) else 3) and name not in _COMMON_NAMES and part.strip() not in _COMMON_NAMES:
                out.add(name)
    return out


class QueryGuard:
    """Which profile keywords may leave the machine as public search queries.

    A token with capitals or digits outside the reviewed public vocabulary is allowed
    only if that exact spelling already appears in ATTESTED fetched public articles; a
    plain lowercase word only if it is a dictionary word, a PUBLIC_TERM or seen in
    ATTESTED articles (any case). Internal names are neither. A keyword touching any
    local private name (project/cwd parts, repos, hosts, profile privateTerms) is never
    sent, whatever its spelling.
    """
    def __init__(self, texts=(), names=()):
        self.seen, self.seen_lower = {}, {}
        for text in texts:
            tokens = set(_TOKEN.findall(text or ''))
            for token in tokens:
                self.seen[token] = self.seen.get(token, 0)+1
            for token in {t.lower() for t in tokens}:
                self.seen_lower[token] = self.seen_lower.get(token, 0)+1
        self.names = private_names(names)
        # Long or alphanumeric names also block inside one token ("sample-router-v2"),
        # Chinese names anywhere in the keyword.
        self.embedded = {n for n in self.names if not re.search(r'[\u4e00-\u9fff]', n) and (len(n) >= 6 or re.search(r'\d', n))}
        self.chinese = {n for n in self.names if re.search(r'[\u4e00-\u9fff]', n)}

    def private(self, keyword):
        parts = [_plain_name(t) for t in _TOKEN.findall(keyword)]
        if any(''.join(parts[i:j]) in self.names for i in range(len(parts)) for j in range(i+1, len(parts)+1)):
            return True
        if any(name in part for part in parts for name in self.embedded):
            return True
        whole = _plain_name(keyword)
        return any(name in whole for name in self.chinese)

    def public_token(self, token):
        if token.lower() in PUBLIC_TERMS or self.seen.get(token, 0) >= ATTESTED:
            return True
        if re.fullmatch(r'202\d', token):
            return True
        # Case does not make a reviewed ordinary word a private name. Explicit
        # local names are still rejected by private() before this check.
        words = _dictionary()
        if token.lower() in words:
            return True
        if re.fullmatch(r'[A-Z][a-z]+', token):
            return any(w in words or w in PUBLIC_TERMS for w in _stems(token.lower()))
        # Hyphen/underscore compounds like "Multi-Agent" or "Fine-Tuning": validate every part.
        if re.search(r'[-_]', token):
            parts = [part for part in re.split(r'[-_]+', token) if part]
            if len(parts) >= 2 and all(self.public_token(part) for part in parts):
                return True
        if token != token.lower() or re.search(r'\d', token):
            return False
        return all(part in PUBLIC_TERMS or self.seen_lower.get(part, 0) >= ATTESTED
                   or any(w in words or w in PUBLIC_TERMS for w in _stems(part))
                   for part in re.split(r"[-_.'+]+", token) if part)

    def search_phrase(self, phrase):
        """Preserve a complete public query; never truncate away its disambiguator."""
        if not isinstance(phrase, str) or self.private(phrase): return ''
        phrase = ' '.join(phrase.split())
        if not 4 <= len(phrase) <= 160 or re.search(r'https?://|[/\\@=:<>]', phrase): return ''
        words = _TOKEN.findall(phrase)
        if not all(self.public_token(word) for word in words): return ''
        if len(words) < 2 and len(re.findall(r'[\u4e00-\u9fff]', phrase)) < 4: return ''
        if words and all(word.lower() in _GENERIC_TOKENS for word in words): return ''
        return phrase

    def keyword(self, keyword):
        """One searchable public phrase from a profile keyword, or ''."""
        if not isinstance(keyword, str) or self.private(keyword):
            return ''
        tokens = _TOKEN.findall(keyword)
        if not all(self.public_token(t) for t in tokens):
            return ''
        runs = [_TOKEN.findall(run) for run in re.split(r'[\u3000-\u9fff/|,;()（）]+', keyword)]
        latin = max(runs, key=len, default=[])
        if len(latin) >= 2 and not all(t.lower() in _GENERIC_TOKENS for t in latin):
            return ' '.join(latin)[:60]
        # One word is too broad to search, unless it is a specific name like CodeAct or GPT-4o.
        if len(latin) == 1 and len(latin[0]) >= 3 and re.search(r'\d|[a-z][A-Z]|[A-Z][a-z]+[A-Z]', latin[0]):
            return latin[0][:60]
        cjk = ''.join(re.findall(r'[\u4e00-\u9fff]+', keyword))
        if len(latin) == 1 and latin[0].lower() in PUBLIC_TERMS and len(cjk) >= 3 and cjk not in _GENERIC_CJK:
            return f'{latin[0]} {cjk}'[:32]
        return cjk[:20] if not tokens and len(cjk) >= 4 and cjk not in _GENERIC_CJK else ''


def query_key(query):
    return ' '.join(query.lower().split())


def connection_terms(profiles, limit=TARGETED_QUERY_LIMIT, guard=None, *, latin_required=False):
    """Complete sanitized queries, with cached-keyword fallback and a fixed budget.

    Cover distinct interests before spending spare slots on alternate phrasing.
    Transcripts, evidence, private names and task identifiers never reach search.
    """
    clean = guard.keyword if guard is not None else public_keyword
    query_guard = guard or QueryGuard(names=[name for p in profiles for name in p.get('privateTerms', [])])
    pairs, seen = [], set()
    alternate = []
    for profile in profiles:
        plan = profile.get('searchPlan')
        planned = []
        if isinstance(plan, dict):
            domain_part = str(plan.get('domain') or '').strip()
            topic_part = str(plan.get('topic') or '').strip()
            focus_part = str(plan.get('focus') or '').strip()
            broad = ' '.join(dict.fromkeys(p for p in (domain_part, topic_part) if p)).strip()
            # Keep the broad anchor intact. A private/invalid focused phrase
            # cannot contaminate the broader query or create a bare focus query.
            if broad and topic_part and query_guard.search_phrase(broad):
                planned.append(broad)
                if focus_part: planned.append(broad+' '+focus_part)
        raw_candidates = list(dict.fromkeys([*planned, *(profile.get('searchQueries') or [])]))[:5]
        queries = [query_guard.search_phrase(q) for q in raw_candidates]
        queries = list(dict.fromkeys(
            q for q in queries
            if q and (not latin_required or (re.search(r"[A-Za-z]", q) and not re.search(r"[\u3400-\u9fff]", q)))
        ))
        if queries:
            first, *rest = queries
            if query_key(first) not in seen:
                seen.add(query_key(first)); pairs.append((first, [first]))
            alternate.extend((q, [q]) for q in rest)
            if len(pairs) >= limit: break
            continue
        terms = [t for t in dict.fromkeys(clean(k) for k in profile.get('keywords', [])[:6]) if t]
        # Older cached understanding has no searchQueries. Keep its public
        # subject as an anchor instead of reanalyzing the user's entire history.
        subject = clean(profile.get('subject', ''))
        if subject: terms = list(dict.fromkeys([subject, *terms]))
        if latin_required:
            terms = [t for t in terms if re.search(r"[A-Za-z]", t) and not re.search(r"[\u3400-\u9fff]", t)]
        # Preserve the specific interest when only the broad subject is English.
        # Every term has already passed the same privacy guard.
        picked = []
        for term in terms:
            if not any(term.lower() in p.lower() or p.lower() in term.lower() for p in picked):
                picked.append(term)
        query = ' '.join(picked[:2])
        if query and query.lower() not in seen:
            seen.add(query.lower()); pairs.append((query, picked[:2]))
        if len(pairs) >= limit:
            break
    for query, terms in alternate:
        if len(pairs) >= limit: break
        if query_key(query) not in seen:
            seen.add(query_key(query)); pairs.append((query, terms))
    return pairs


def connection_queries(profiles, limit=TARGETED_QUERY_LIMIT, guard=None, *, latin_required=False):
    """Bounded web queries built only from profile keywords (see connection_terms)."""
    return [query for query, _ in connection_terms(profiles, limit, guard, latin_required=latin_required)]


def post_url(value):
    """Only actual public post permalinks; reject search, profiles and lookalike hosts."""
    try:
        u = urlsplit(value)
        if u.scheme != 'https' or u.username or u.password or u.port not in (None, 443):
            return None
        host = (u.hostname or '').lower().removeprefix('www.')
        if host in ('x.com', 'twitter.com'):
            m = re.fullmatch(r'/([A-Za-z0-9_]{1,15})/status/([0-9]{10,22})(?:/(?:photo|video)/[0-9]+)?/?', u.path)
            if m:
                return 'X', f'https://x.com/{m[1]}/status/{m[2]}', m[2]
        if host in ('reddit.com', 'old.reddit.com', 'new.reddit.com', 'np.reddit.com'):
            m = re.fullmatch(r'/r/([A-Za-z0-9_]+)/comments/([A-Za-z0-9]+)(?:/[^/]*)?/?', u.path)
            if m:
                return 'Reddit', f'https://www.reddit.com/r/{m[1].lower()}/comments/{m[2].lower()}/', ''
    except (ValueError, TypeError):
        pass
    return None


def public_article_url(value):
    try:
        u=urlsplit(value)
        if u.scheme not in ('http','https') or not u.hostname or u.username or u.password: return None
        host=u.hostname.lower().rstrip('.')
        if '.' not in host or host.endswith(('.local','.localhost','.internal')): return None
        try:
            if not ipaddress.ip_address(host).is_global: return None
        except ValueError: pass
        if u.port not in (None,80,443): return None
        if not u.path.strip('/') or u.path.rstrip('/') in ('/search','/login','/signup'): return None
        if host.removeprefix('www.') in ('x.com','twitter.com','reddit.com','old.reddit.com','new.reddit.com','np.reddit.com'):
            return post_url(value)
        from tide.sources.source_identity import arxiv_abs_url
        if host.removeprefix('www.') in ('arxiv.org', 'export.arxiv.org'):
            canonical_arxiv = arxiv_abs_url(value)
            if canonical_arxiv:
                return 'arxiv.org', canonical_arxiv, ''
        scheme = 'https' if u.scheme == 'http' and u.port in (None, 80) else u.scheme
        return host.removeprefix('www.'), urlunsplit((scheme,host,u.path,u.query,'')), ''
    except (ValueError,TypeError): return None


def search_materials(results, now, open_web=False, scope=None):
    batches = {'Reddit': [], 'X': []}
    ordered = []
    seen = set()
    for result in results:
        if not isinstance(result, dict):
            continue
        post = public_article_url(result.get('url')) if open_web else post_url(result.get('url'))
        if not post:
            continue
        source, url, snowflake = post
        title, snippet = result.get('title'), result.get('snippet')
        if not isinstance(title, str) or not isinstance(snippet, str):
            continue
        title, snippet = plain(title), plain(snippet)
        if not title or len(snippet) < 40 or url in seen:
            continue
        published = ''
        if snowflake:
            stamp = ((int(snowflake) >> 22)+1288834974657)/1000
            if not now-45*86400 <= stamp <= now+2*86400:
                continue
            published = datetime.fromtimestamp(stamp, timezone.utc).isoformat()
        # Search snippets can truncate or mix context: never label them as full post text.
        text = (title+'\n'+snippet)[:7000]
        seen.add(url)
        item = {'id': 'web-'+hashlib.sha256(url.encode()).hexdigest()[:20],
            'title': title[:200], 'text': text, 'url': url, 'source': source,
            'discoveryMethods':['search'], 'domain': '', 'kind': 'community' if source in ('Reddit','X') else 'editorial', 'evidenceType': 'search-snippet',
            'published': published, 'fetchedAt': datetime.fromtimestamp(now, timezone.utc).isoformat()}
        if scope:
            item['scope'] = scope
        if isinstance(result.get('materialQuality'), dict):
            from tide.sources.material_quality import EDITORIAL_SCOPE, fingerprint as quality_fingerprint
            quality = dict(result['materialQuality'])
            if scope == 'open-tech':
                quality.setdefault('editorialScope', EDITORIAL_SCOPE)
            item['materialQuality'] = {**quality, 'assessedFingerprint': quality_fingerprint(item)}
        ordered.append(item)
        batches.setdefault(source,[]).append(item)
    return ordered[:PUBLIC_POOL_LIMIT] if open_web else [item for row in zip_longest(*(b[:12] for b in batches.values())) for item in row if item]


class SocialDiscoveryStore:
    def __init__(self, directory, searcher, clock=time.time):
        self.path = directory/'social-discoveries.json'
        self.searcher, self.clock = searcher, clock

    def load(self):
        now = self.clock()
        cache = read_json(self.path, {})
        if cache.get('version') == VERSION and 0 <= now-cache.get('checkedAt', 0) < cache.get('ttl', TTL):
            return cache
        queries, errors = public_queries(now), []
        count = 0
        try:
            result = self.searcher(queries)
            count = result.get('searchCount', 0)
            if not count:
                raise RuntimeError('The search tool did not run. Social search was skipped.')
            items = search_materials(result.get('results', []), now)
            for source in ('Reddit', 'X'):
                if not any(i['source'] == source for i in items):
                    errors.append(source+': no citable recent search excerpts')
        except Exception:
            # No raw transport errors: they may contain credentials or private configuration.
            items = []
            errors.append('Reddit/X search is unavailable (requires local Codex or TraeX web search). RSS sources remain available.')
        stale = False
        if not items and cache.get('version') == VERSION and now-cache.get('fetchedAtEpoch', 0) < 7*86400:
            items = [i for i in cache.get('items', []) if post_url(i.get('url'))]
            stale = bool(items)
        result = {'version': VERSION, 'items': items, 'errors': errors, 'stale': stale,
                  'checkedAt': now, 'ttl': TTL if items and not stale else 3600,
                  'fetchedAtEpoch': cache.get('fetchedAtEpoch', now) if stale else now,
                  'queries': queries, 'searchCount': count}
        write_json(self.path, result)
        return result


class OpenDiscoveryStore:
    """Open-ended search. Only public exposure labels ever leave this process."""
    def __init__(self,directory,searcher,clock=time.time,keywords=None):
        self.directory,self.path,self.searcher,self.clock=directory,directory/'open-discoveries.json',searcher,clock
        self.keywords=keywords

    def targeted_items(self, now=None, keywords=True):
        """Keyword-found connection material: model search results, then keyless API results."""
        now = self.clock() if now is None else now
        def fresh(item):
            try: return 0 <= now-datetime.fromisoformat(item.get('fetchedAt','')).timestamp() < 7*86400
            except (ValueError, TypeError): return False
        items = [m for m in read_json(self.directory/'targeted-discoveries.json', {}).get('items', []) if fresh(m)]
        if keywords and self.keywords:
            seen = {m.get('id') for m in items} | {m.get('url') for m in items}
            items += [m for m in self.keywords.pool(now) if m.get('id') not in seen and m.get('url') not in seen]
        return items

    def search_keywords(self, queries, on_items=None):
        """Keyless public APIs over (query, terms) pairs from connection_terms; None when not configured."""
        return self.keywords.search(queries, on_items) if self.keywords else None

    def with_targeted(self, result, targeted=None):
        # Earlier keyword-search finds stay available to later batches' connections.
        seen = {m.get('id') for m in result.get('items', [])}
        extra = [m for m in (self.targeted_items() if targeted is None else targeted) if m.get('id') not in seen]
        return {**result, 'items': [*result.get('items', []), *extra]} if extra else result

    @staticmethod
    def _query_cache(data):
        if isinstance(data.get('queryCache'), dict):
            return {k:{**v,'policyVersion':v.get('policyVersion',data.get('policyVersion'))}
                    for k,v in data['queryCache'].items()}
        # 0.6.41 files kept only the last search's queries.
        if data.get('searchCount') and isinstance(data.get('queries'), list):
            return {query_key(q): {'query': q, 'fetchedAt': data.get('checkedAt', 0)} for q in data['queries'] if isinstance(q, str)}
        return {}

    def query_caches(self):
        """(targeted, keyword API) query caches: normalised query -> result ids."""
        targeted = self._query_cache(read_json(self.directory/'targeted-discoveries.json', {}))
        keyword = read_json(self.keywords.path, {}).get('queryCache', {}) if self.keywords else {}
        return targeted, keyword if isinstance(keyword, dict) else {}

    def query_status(self, queries, now=None):
        """Split sanitized queries into fresh cache hits, searches running now, and misses."""
        now = self.clock() if now is None else now
        cache = self._query_cache(read_json(self.directory/'targeted-discoveries.json', {}))
        from tide.sources.search_policy import VERSION
        status = {'hits': [], 'inFlight': [], 'misses': []}
        for query in queries:
            key = query_key(query)
            if (cache.get(key, {}).get('policyVersion') in (None, VERSION)
                    and 0 <= now-cache.get(key, {}).get('fetchedAt', -QUERY_TTL) < QUERY_TTL): status['hits'].append(query)
            elif (str(self.directory), key) in _SEARCHING: status['inFlight'].append(query)
            else: status['misses'].append(query)
        return status

    def search_connection_items(self, queries):
        """One search over already-sanitized public keyword queries; returns only its new items."""
        now = self.clock()
        queries = [q for q in queries if isinstance(q, str) and q.strip()][:TARGETED_QUERY_LIMIT]
        items, errors, count, returned = [], [], 0, 0
        result = {}
        with _TARGETED_LOCK:
            # Another searcher may have taken or finished some of these since the caller checked.
            queries = self.query_status(queries, now)['misses']
            marks = {(str(self.directory), query_key(q)) for q in queries}
            _SEARCHING.update(marks)
        if not queries:
            return {'items': [], 'errors': [], 'queries': [], 'searchCount': 0, 'returnedCount': 0,
                    'acceptedCount': 0, 'checkedAt': now, 'skipped': True}
        try:
            try:
                result = self.searcher(queries); count = result.get('searchCount', 0)
                if not count: raise ValueError('No tool evidence')
                errors.extend('Search worker failed: '+w.get('channel','unknown') for w in result.get('workers',[]) if w.get('status')=='failed')
                returned = len(result.get('results', []))
                items = search_materials(result.get('results', []), now, open_web=True, scope='connection')
                if not items: errors.append('Keyword search returned no public material with content excerpts.')
            except Exception:
                count = 0
                errors.append('Public keyword search is unavailable. Previously retrieved public material is still used.')
            with _TARGETED_LOCK, file_lock(self.directory,'.targeted-discoveries.lock'):
                data = read_json(self.directory/'targeted-discoveries.json', {})
                seen = {m['id'] for m in items}
                pool = [*items, *(m for m in self.targeted_items(now, keywords=False) if m.get('id') not in seen)][:TARGETED_POOL_LIMIT]
                cache = {k: v for k, v in self._query_cache(data).items() if 0 <= now-v.get('fetchedAt', 0) < 7*86400}
                # A failed search is not cached, so the next batch or warm-up retries it.
                if count:
                    cache.update({query_key(q): {'query': q, 'fetchedAt': now, 'ids': [m['id'] for m in items], 'policyVersion':result.get('policyVersion')} for q in result.get('completedQueries', queries)})
                write_json(self.directory/'targeted-discoveries.json',
                           {'items': pool, 'checkedAt': now, 'queries': queries, 'searchCount': count, 'queryCache': cache, 'workers':result.get('workers',[]), 'policyVersion':result.get('policyVersion')})
        finally:
            with _TARGETED_LOCK: _SEARCHING.difference_update(marks)
        return {'items': items, 'errors': errors, 'queries': queries, 'searchCount': count,
                'returnedCount': returned, 'acceptedCount': len(items), 'checkedAt': now}

    def cached(self):
        """The open and keyword pools as last stored; never searches."""
        from tide.sources.search_policy import TECH_SCOPE_POLICY_VERSION
        cache = read_json(self.path, {})
        eligible = (cache.get('policyVersion') or 0) >= TECH_SCOPE_POLICY_VERSION
        items = cache.get('items', []) if eligible else []
        return self.with_targeted({'items': items, 'errors': [], 'stale': bool(cache.get('stale')) if eligible else False})

    def load(self,refresh=False,excluded=()):
        return self.with_targeted(self._load(refresh, excluded))

    def _load(self,refresh=False,excluded=()):
        now=self.clock(); cache=read_json(self.path,{})
        from tide.sources.search_policy import VERSION, TECH_SCOPE_POLICY_VERSION
        if not refresh and cache.get('policyVersion')==VERSION and now-cache.get('checkedAt',0)<cache.get('ttl',TTL): return cache
        if not excluded:
            from tide.core.ledger import LedgerStore
            try:
                recent_cards = LedgerStore(self.directory / 'skill', self.directory).recent_cards(limit=48)
            except ValueError:
                recent_cards = []
            for card in recent_cards:
                rev = card.get('editorialReview') or {}
                if isinstance(rev, dict):
                    excluded = (*excluded, rev.get('topic', ''), rev.get('entity', ''))
                for ref in card.get('externalReferences', []):
                    c = ref.get('content') or {}
                    excluded = (*excluded, c.get('topic', ''), *c.get('entities', []))
        # Previously found public subjects guide the next supply pass without
        # sending private interests or treating old subjects as prohibitions.
        for material in cache.get('items', [])[:60]:
            quality = material.get('materialQuality', {})
            excluded = (*excluded, quality.get('topic', ''), quality.get('entity', ''))
        request={'mode':'open','round':max(int(now//TTL),cache.get('request', {}).get('round', -1)+1),
                 'recentSubjects':list(dict.fromkeys(x for x in excluded if isinstance(x,str) and x))[:60]}
        items,errors,count,queries=[],[],0,[]
        returned_count = accepted_count = 0
        result = {}
        try:
            result=self.searcher(request); count=result.get('searchCount',0); queries=result.get('queries',[])
            if not count: raise ValueError('No tool evidence')
            errors.extend('Search worker failed: '+w.get('channel','unknown') for w in result.get('workers',[]) if w.get('status')=='failed')
            returned_count = len(result.get('results',[]))
            items=search_materials(result.get('results',[]),now,open_web=True,scope='open-tech')
            accepted_count = len(items)
            if not items: errors.append('Public search returned no material with content excerpts.')
        except Exception:
            errors.append('Public web search is unavailable. This batch uses public material already retrieved.')
        report = {'items':items, 'errors':errors, 'stale':False, 'checkedAt':now,
                  'ttl':TTL if items else 3600, 'fetchedAtEpoch':now,
                  'queries':queries, 'searchCount':count, 'request':request,
                  'returnedCount':returned_count, 'acceptedCount':accepted_count,
                  'workers':result.get('workers',[]), 'policyVersion':result.get('policyVersion') or VERSION}
        with file_lock(self.directory, '.open-discoveries.lock'):
            latest = read_json(self.path, {})
            # Search outside the lock. A slower search can contribute its articles
            # without replacing a newer search's results, timestamp or retry policy.
            if latest.get('checkedAt', -1) > now and (latest.get('policyVersion') or 0) >= TECH_SCOPE_POLICY_VERSION:
                report, latest = latest, report
            latest_eligible = (latest.get('policyVersion') or 0) >= TECH_SCOPE_POLICY_VERSION
            latest_items = latest.get('items', []) if latest_eligible else []
            combined = list(report['items'])
            seen = {m['id'] for m in combined}
            if not combined and latest_eligible and report['checkedAt']-latest.get('fetchedAtEpoch', 0) < 7*86400:
                combined = list(latest_items)
                if combined:
                    report.update(stale=True, ttl=3600, fetchedAtEpoch=latest.get('fetchedAtEpoch', report['checkedAt']))
            else:
                for old in latest_items:
                    try: age = report['checkedAt']-datetime.fromisoformat(old.get('fetchedAt','')).timestamp()
                    except (ValueError,TypeError): continue
                    if old.get('id') not in seen and 0 <= age < 7*86400:
                        combined.append(old)
                        seen.add(old['id'])
            report['items'] = combined[:PUBLIC_POOL_LIMIT]
            write_json(self.path, report)
        return report


class CombinedDiscoveryStore:
    def __init__(self, rss, social, skills=None):
        self.rss, self.social, self.skills = rss, social, skills

    @staticmethod
    def combine(rss,social,skills_cached=None):
        from tide.sources.provenance import merge_materials
        extra = (skills_cached or {}).get('items', [])
        items = merge_materials([*rss['items'], *social['items'], *extra])
        targeted=social.get('mode')=='targeted'
        return {'items':items,'errors':rss['errors']+social['errors'],'stale':rss['stale'] or social['stale'],
                'method':('Targeted search using public technical keywords from sessions + ' if targeted else '')+'CLI discovery (X, Reddit and independent blogs), supplemented by RSS and public APIs; selection uses knowledge value and exposure, without site quotas',
                'socialSearch':{k:social.get(k) for k in ('checkedAt','queries','searchCount','stale','returnedCount','acceptedCount','mode','workers','policyVersion')}}

    def load(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            rss=pool.submit(self.rss.load); social=pool.submit(self.social.cached)
            skills_cached = self.skills.cached() if self.skills is not None else None
            return self.combine(rss.result(),social.result(),skills_cached)

    def refresh_public(self,excluded):
        skills_cached = self.skills.cached() if self.skills is not None else None
        return self.combine(self.rss.load(),self.social.cached(),skills_cached)

    def replenish_open(self):
        """Exhausted samples may renew public supply; never loop identical cache reads.

        Immediate empty/error retries share a short cooldown. Each real search
        still consumes the normal worker/query/job budgets.
        """
        cache = read_json(self.social.path, {})
        fresh = self.social.clock()-cache.get('checkedAt', 0) < 60
        result = self.social.load(refresh=not fresh)
        return {**result, 'searchRetryAt':result.get('checkedAt', 0)+60}

    def discover_open(self):
        """Supply public exploration when no usable interest query exists yet."""
        return self.social.load()

    def cached(self):
        skills_cached = self.skills.cached() if self.skills is not None else None
        return self.combine(self.rss.cached(),self.social.cached(),skills_cached)

    @property
    def has_keywords(self):
        return bool(getattr(self.social,'keywords',None))

    @property
    def has_skills(self):
        return self.skills is not None

    def search_skills(self, product, **kwargs):
        if self.skills is None:
            return {'items': [], 'queries': [], 'errors': [], 'stale': False}
        return self.skills.search(product, **kwargs)

    def targeted_items(self):
        return self.social.targeted_items()

    def query_status(self,queries):
        return self.social.query_status(queries)

    def query_caches(self):
        return self.social.query_caches()

    def search_connections(self,queries):
        """queries must already be sanitized public keywords (see connection_queries)."""
        return self.social.search_connection_items(queries)

    def search_keywords(self,queries,on_items=None):
        """(query, terms) pairs from connection_terms only."""
        return self.social.search_keywords(queries,on_items)


def build_query_guard(directory, settings, sources=(), profiles=(), discovery=None):
    """Build QueryGuard from local private names and cached public pool without instantiating ModelClient or DiscoveryStore."""
    directory = Path(directory)
    cfg = settings or {}
    names = [*cfg.get('excludedProjects', []), *cfg.get('remoteHosts', []), Path.home().name, socket.gethostname()]
    found = [s.get(k) for s in sources if isinstance(s, dict)
             for k in ('project', 'projectKey', 'cwd', 'hostName', 'hostId')]
    path = directory/PRIVATE_NAMES
    with file_lock(directory, '.private-names.lock'):
        raw = read_json(path, [])
        stored = [n for n in raw if isinstance(n, str)] if isinstance(raw, list) else []
        merged = list(dict.fromkeys([*(n for n in found if isinstance(n, str) and n.strip()), *stored]))[:3000]
        if merged != stored:
            write_json(path, merged)
    flagged = []
    understanding = read_json(directory/'user-understanding.json', {})
    if isinstance(understanding, dict):
        for scope_product in understanding.values():
            if isinstance(scope_product, dict):
                flagged.extend(t for t in scope_product.get('privateTerms', []) if isinstance(t, str))
    flagged.extend(t for p in profiles if isinstance(p, dict) for t in p.get('privateTerms', []))
    try:
        texts = [m.get('title', '')+' '+m.get('text', '') for m in discovery.cached().get('items', [])] \
            if discovery is not None and hasattr(discovery, 'cached') else []
    except Exception:
        texts = []
    return QueryGuard(texts, [*names, *merged, *flagged])


