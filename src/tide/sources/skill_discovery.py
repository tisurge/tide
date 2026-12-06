"""Public skills.sh discovery, local installed-skill deduplication and 1-in-15 delivery quota."""
import hashlib
import json
import math
import re
import time
from collections import deque
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote_plus, urlsplit

from tide.core.settings import file_lock, read_json, write_json
from tide.sources.source_identity import (
    SKILL_DELIVERY_WINDOW,
    article_key,
    explicit_skill_request,
    is_skill_recommendation,
    skill_cooldown_active,
)
from tide.sources.social_discovery import QueryGuard, public_keyword

MIN_SKILL_INSTALLS = 100
MIN_SKILL_EXCERPT_CHARS = 180
SKILLS_SH_SEARCH_URL = 'https://skills.sh/api/search'
SKILLS_SH_DETAIL_BASE = 'https://www.skills.sh'
SKILLS_CACHE_FILE = 'skills-sh-discoveries.json'
SKILLS_CACHE_TTL = 12 * 3600
SKILL_EVIDENCE_TTL = 7 * 86400

GLOBAL_SKILL_DIRS = (
    '.agents/skills',
    '.cursor/skills',
    '.cursor/skills-cursor',
    '.claude/skills',
    '.codex/skills',
    '.trae/skills',
    '.trae-cn/skills',
)
PROJECT_SKILL_DIRS = (
    '.agents/skills',
    '.trae/skills',
    '.cursor/skills',
    '.claude/skills',
    '.codex/skills',
)
SLUG_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$')
NAME_LINE_RE = re.compile(r'^name:\s*["\']?([A-Za-z0-9][A-Za-z0-9._ -]{0,63})["\']?\s*$', re.M)
DESC_LINE_RE = re.compile(r'^description:\s*["\']?(.+?)["\']?\s*$', re.M)
SKILL_PATH_RE = re.compile(r'^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$')
REPO_PATH_RE = re.compile(r'^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$')
EXPLICIT_SKILL_TOPIC_RE = re.compile(
    r'(?:skills\.sh|\bskills?\b|\bplugins?\b|技能|插件|工具)',
    re.I,
)
EXPLICIT_SKILL_MESSAGE_RE = re.compile(
    r'(?:skills\.sh'
    r'|\b(?:agent|cursor|claude|codex|trae|workflow)\s+skills?\b'
    r'|\b(?:find|recommend|suggest|discover|search|install)\b[^.!?\n]{0,36}\b(?:skills?|tools?|plugins?)\b'
    r'|(?:推荐|找|搜|发现|看看|有没有|求推荐)[^。！？\n]{0,16}(?:skill|skills|技能|插件|工具)'
    r'|(?:skill|skills|技能|插件)[^。！？\n]{0,12}(?:推荐|有哪些|好用))',
    re.I,
)
CHROME_EXACT = {
    'summary', 'skill.md', 'weekly installs', 'github stars', 'first seen',
    'installed on', 'repository', 'install', 'copy', 'skills',
}
META_INSTALLER_RE = re.compile(
    r'(?:^(?:setup|install|bootstrap|init|configure)[-_].*skills?$|'
    r'^skills?[-_](?:setup|installer|pack|bundle)$|'
    r'[-_]skills?[-_](?:setup|installer|pack|bundle)$)',
    re.I,
)
# Platform, cloud-vendor or narrow vertical skills that should only be recommended
# when the user's own session understanding actually mentions that platform/domain.
VENDOR_PLATFORM_MARKERS = {
    'azure': ('azure', 'microsoft-azure', 'cosmosdb', 'entra', 'bicep'),
    'aws': ('aws', 'amazon-web-services', 'cloudformation', 'dynamodb', 'bedrock', 'sagemaker'),
    'gcp': ('gcp', 'google-cloud', 'cloud-logging', 'cloud-run', 'bigquery', 'vertex-ai', 'gke'),
    'jetson': ('jetson', 'tegra', 'orin'),
    'salesforce': ('salesforce', 'soql'),
    'hubspot': ('hubspot', 'revops', 'lead-scoring'),
    'shopify': ('shopify',),
    'wordpress': ('wordpress', 'woocommerce'),
    'drupal': ('drupal',),
    'seo': ('seo', 'seo-geo', 'backlink', 'semrush'),
    'image-gen': ('image-generation', 'ai-image-generation', 'stable-diffusion', 'comfyui', 'midjourney', 'dall-e'),
    'react-native': ('react-native', 'expo', 'tv-interact'),
    'flutter': ('flutter',),
    'gamedev': ('unity3d', 'unreal-engine', 'godot'),
    'blockchain': ('solidity', 'ethereum', 'web3', 'solana', 'smart-contract'),
    'reverse-engineering': ('anti-reversing', 'reverse-engineering', 'ghidra', 'ida-pro', 'malware', 'exploit-dev'),
    'video-editing': ('shot-by-shot', 'premiere-pro', 'after-effects', 'davinci-resolve', 'capcut', 'final-cut', 'storyboard'),
}
GENERIC_SKILL_TOKENS = frozenset((
    'skill skills agent agents cli tool tools workflow workflows using with for and the from into via '
    'analysis analyze analyzer review reviewer summary summarize validation validate validator '
    'verification verify check checker system systems software platform service application app '
    'quality performance reliability efficiency optimization optimize evidence methodology method '
    'approach practice guide helper management manager process pipeline framework architecture '
    'comparison compare report reporting status context data technical engineering development '
    'developer automated automation cross multi source work task tasks project projects '
    'llm ai model models code'
).split())


def _token_stems(tok):
    stems = {tok}
    if tok.startswith('debug'):
        stems.update(('bug', 'bugs', 'diagnos'))
    elif tok.startswith('rout'):
        stems.update(('route', 'router', 'routing'))
    elif tok.startswith('bench'):
        stems.update(('benchmark', 'benchmarks', 'bench'))
    elif tok.startswith('eval'):
        stems.update(('eval', 'evals', 'evaluat'))
    elif tok.startswith('test'):
        stems.update(('test', 'tests', 'testing'))
    elif tok.startswith('regress'):
        stems.add('regress')
    elif tok.startswith('releas'):
        stems.update(('release', 'releases', 'releasing'))
    elif tok.startswith('refactor'):
        stems.add('refactor')
    elif tok.startswith('monitor'):
        stems.add('monitor')
    elif tok.startswith('profil'):
        stems.add('profil')
    elif tok.startswith('cach'):
        stems.update(('cache', 'caching'))
    elif tok.startswith('schedul'):
        stems.update(('schedule', 'scheduler', 'cron'))
    elif tok.startswith('hook'):
        stems.update(('hook', 'hooks'))
    elif tok in ('weekly', 'daily', 'monthly'):
        stems.update(('digest', 'briefing', 'schedule', 'cron'))
    return stems


def _tight_skill_query(query):
    """Shorten a 3+ word workflow phrase into a tighter 2-word skills.sh query."""
    words = [w for w in re.findall(r"[A-Za-z0-9][A-Za-z0-9_-]*", str(query or '')) if len(w) >= 2]
    if len(words) < 3:
        return ''
    def _is_generic_word(word):
        parts = [p for p in re.split(r'[-_]+', word.lower()) if p]
        return bool(parts) and all(p in GENERIC_SKILL_TOKENS for p in parts)
    anchors = [w for w in words if not _is_generic_word(w)]
    if not anchors:
        return ''
    if len(anchors) >= 2:
        picked = anchors[:2]
    else:
        anchor = anchors[0]
        idx = words.index(anchor)
        neighbors = [w for w in (words[idx - 1:idx] + words[idx + 1:idx + 2]) if w.lower() not in ('llm', 'ai', 'software', 'cross', 'multi')]
        companion = neighbors[0] if neighbors else next((w for w in words if w != anchor), '')
        if not companion:
            return ''
        picked = [w for w in words if w in (anchor, companion)][:2]
    short = ' '.join(picked)
    return short if short.lower() != str(query or '').strip().lower() else ''


def is_meta_installer_skill(name='', skill_slug='', skill_path=''):
    """True for personal skill-pack bootstrap/setup wrappers rather than real workflow skills."""
    for value in (name, skill_slug, str(skill_path or '').rsplit('/', 1)[-1]):
        cleaned = str(value or '').strip().lower()
        if cleaned and META_INSTALLER_RE.search(cleaned):
            return True
    return False


def profile_platform_tokens(product):
    """Collect normalized ASCII/hyphen platform tokens evidenced in the user's profile."""
    if not isinstance(product, dict):
        return set()
    parts = []
    for item in product.get('items') or ():
        if not isinstance(item, dict) or not item.get('current', True) or item.get('reported'):
            continue
        parts.append(str(item.get('subject') or ''))
        parts.append(str(item.get('text') or ''))
        for kw in item.get('keywords') or ():
            parts.append(str(kw or ''))
    synthesis = product.get('synthesis') if isinstance(product.get('synthesis'), dict) else {}
    for group in ('workflows', 'themes', 'activeProjects'):
        for row in synthesis.get(group) or ():
            if not isinstance(row, dict):
                continue
            for k in ('name', 'description', 'summary', 'project', 'projectScope', 'currentStage'):
                parts.append(str(row.get(k) or ''))
            for k in ('publicTerms', 'toolsOrSkills'):
                for v in row.get(k) or ():
                    parts.append(str(v or ''))
    blob = ' '.join(parts).lower()
    words = set(re.findall(r'[a-z0-9][a-z0-9._-]{1,}', blob))
    # Also add space-joined bigrams normalized with hyphens (e.g. "react native" -> "react-native").
    plain_words = re.findall(r'[a-z0-9]+', blob)
    words.update(plain_words)
    for a, b in zip(plain_words, plain_words[1:]):
        words.add(f'{a}-{b}')
    return words


def is_unmentioned_platform_skill(skill_path='', source_repo='', skill_slug='', name='', profile_tokens=()):
    """True when a skill is locked to a cloud vendor or vertical absent from the user's profile."""
    hay = ' '.join(str(v or '') for v in (skill_path, source_repo, skill_slug, name)).lower()
    hay_tokens = set(re.findall(r'[a-z0-9]+', hay))
    hay_slugs = set(re.findall(r'[a-z0-9]+(?:-[a-z0-9]+)+', hay))
    profile = set(profile_tokens or ())
    for group_key, markers in VENDOR_PLATFORM_MARKERS.items():
        hit = any(
            (m in hay_slugs or m in hay) if '-' in m else (m in hay_tokens)
            for m in markers
        )
        if not hit:
            continue
        allowed = (group_key in profile) or any(m in profile for m in markers)
        if not allowed:
            return True
    return False


def _canon_slug(value):
    return re.sub(r'[^a-z0-9]+', '', str(value or '').lower())


def _skill_names_from_dir(entry):
    skill_md = entry / 'SKILL.md'
    if not skill_md.is_file():
        return []
    found = []
    try:
        with skill_md.open('r', encoding='utf-8', errors='replace') as handle:
            head = handle.read(2048)
        if head.startswith('---'):
            end = head.find('\n---', 3)
            frontmatter = head[3:end] if end > 0 else head[:600]
            match = NAME_LINE_RE.search(frontmatter)
            if match:
                parsed = match.group(1).strip()
                if parsed and SLUG_RE.fullmatch(parsed):
                    found.append(parsed)
    except OSError:
        pass
    if SLUG_RE.fullmatch(entry.name):
        found.append(entry.name)
    return found


_INSTALLED_CACHE = {}
_INSTALLED_CACHE_TTL = 30.0


def installed_skill_names(project=None, home=None, limit=120):
    """Return canonical names of locally installed skills without reading private data."""
    base_home = Path(home).expanduser() if home else Path.home()
    proj_resolved = None
    if project:
        try:
            p = Path(project).expanduser().resolve()
            if p.is_dir():
                proj_resolved = p
        except OSError:
            proj_resolved = None
    cache_key = (str(proj_resolved or ''), str(base_home), int(limit))
    now_mono = time.monotonic()
    cached = _INSTALLED_CACHE.get(cache_key)
    if cached is not None and (now_mono - cached[0]) < _INSTALLED_CACHE_TTL:
        # Revalidate directory mtimes cheaply so tests creating new skills see them immediately.
        roots_mtimes = cached[1]
        if all(((r.stat().st_mtime_ns if r.is_dir() else -1) == mt) for r, mt in roots_mtimes):
            return list(cached[2])
    roots = [base_home / rel for rel in GLOBAL_SKILL_DIRS]
    if proj_resolved is not None:
        roots.extend(proj_resolved / rel for rel in PROJECT_SKILL_DIRS)
    mtimes = []
    seen = {'tide': 'tide'}
    for root in roots:
        try:
            if not root.is_dir():
                mtimes.append((root, -1))
                continue
            mtimes.append((root, root.stat().st_mtime_ns))
            for entry in sorted(root.iterdir()):
                if len(seen) >= limit:
                    break
                if not entry.is_dir() or entry.name.startswith('.'):
                    continue
                for name in _skill_names_from_dir(entry):
                    seen.setdefault(name.lower(), name)
        except OSError:
            mtimes.append((root, -1))
            continue
    result = sorted(seen.values(), key=str.lower)[:limit]
    if len(_INSTALLED_CACHE) > 32:
        _INSTALLED_CACHE.clear()
    _INSTALLED_CACHE[cache_key] = (now_mono, mtimes, tuple(result))
    return result


def _workflow_tokens(text):
    raw = str(text or '').lower()
    ascii_toks = {t for t in re.findall(r'[a-z0-9]{3,}', raw)
                  if t not in {'skill', 'skills', 'agent', 'agents', 'cli', 'tool', 'tools', 'workflow', 'using', 'with'}}
    cjk_toks = set(re.findall(r'[\u4e00-\u9fff]{2,4}', raw))
    return ascii_toks | cjk_toks


def is_skill_installed(name, skill_id='', source_repo='', installed=()):
    """Check whether a candidate skill matches any locally installed skill."""
    installed_canon = {_canon_slug(item) for item in installed if _canon_slug(item)}
    candidates = [name, skill_id]
    if source_repo and '/' in source_repo:
        repo_tail = source_repo.rsplit('/', 1)[-1]
        if repo_tail.lower().endswith('-skill'):
            candidates.append(repo_tail[:-6])
    for cand in candidates:
        canon = _canon_slug(cand)
        if canon and canon in installed_canon:
            return True
    return False


def skill_window_balanced(cards, exposures, request=None, window=SKILL_DELIVERY_WINDOW):
    """Allow at most 1 Skill recommendation card in any contiguous window of deliveries."""
    if explicit_skill_request(request) or window <= 1:
        return list(cards)
    history = deque(
        (is_skill_recommendation(entry) for entry in (exposures or [])),
        maxlen=window - 1,
    )
    pending, result = list(cards), []
    while pending:
        allow_skill = not any(history)
        index = next(
            (i for i, card in enumerate(pending) if allow_skill or not is_skill_recommendation(card)),
            None,
        )
        if index is None:
            break
        card = pending.pop(index)
        result.append(card)
        history.append(is_skill_recommendation(card))
    return result


def workflow_skill_queries(product, installed=(), guard=None, limit=2, *, require_repeated=True):
    """Build bounded, privacy-guarded public queries for relevant Agent Skills."""
    if not isinstance(product, dict) or limit <= 0:
        return []
    synthesis = product.get('synthesis') if isinstance(product.get('synthesis'), dict) else {}
    synth_workflows = [
        wf for wf in (synthesis.get('workflows') or [])
        if isinstance(wf, dict) and int(wf.get('distinctSessions') or 0) >= 2
    ]
    items = [o for o in product.get('items', [])
             if isinstance(o, dict) and o.get('current', True) and not o.get('reported')
             and o.get('kind') in ('topic', 'goal', 'interest', 'question')]
    if not items and not synth_workflows:
        return []
    query_guard = guard or QueryGuard(names=list(product.get('privateTerms', [])))
    clean = query_guard.keyword
    installed_sets = [_workflow_tokens(name) for name in installed if _workflow_tokens(name)]
    queries, seen_anchors = [], set()

    def _try_add(candidates):
        for cand in candidates:
            phrase = query_guard.search_phrase(cand)
            if not phrase or not re.search(r'[A-Za-z]{3,}', phrase):
                continue
            words = _workflow_tokens(phrase)
            if not words:
                continue
            if any(inst and ((len(inst) >= 2 and inst <= words) or inst == words) for inst in installed_sets):
                continue
            key = ' '.join(sorted(words))
            if key in seen_anchors:
                continue
            seen_anchors.add(key)
            queries.append(' '.join(phrase.split()[:4]))
            return True
        return False

    if synth_workflows:
        synth_workflows.sort(key=lambda wf: (
            wf.get('cadence') != 'project_phase',
            int(wf.get('distinctSessions') or 0),
            str(wf.get('lastSeen') or ''),
        ), reverse=True)
        for wf in synth_workflows:
            candidates = []
            raw_terms = [t for t in (wf.get('publicTerms') or [])[:3] if isinstance(t, str) and t.strip()]
            raw_terms.sort(key=lambda t: (abs(len(t.split()) - 2), len(t)))
            for term in raw_terms:
                cleaned = clean(term)
                if cleaned and re.search(r'[A-Za-z]', cleaned):
                    candidates.append(cleaned)
            name_clean = clean(wf.get('name', ''))
            if name_clean and re.search(r'[A-Za-z]', name_clean):
                candidates.append(name_clean)
            if _try_add(candidates) and len(queries) >= limit:
                return queries

    if not items:
        return queries
    token_sources = {}
    for idx, obs in enumerate(items):
        sid = str(obs.get('sessionId') or obs.get('id') or f'obs-{idx}')
        raw_parts = [str(obs.get('subject') or ''), *(str(k) for k in (obs.get('keywords') or [])[:4])]
        plan = obs.get('searchPlan')
        if isinstance(plan, dict):
            raw_parts.extend(str(plan.get(k) or '') for k in ('domain', 'topic'))
        for tok in _workflow_tokens(' '.join(raw_parts)):
            token_sources.setdefault(tok, set()).add(sid)
    def _is_repeated_workflow(obs):
        if obs.get('transient') or int(obs.get('supportCount', 1) or 1) >= 2:
            return True
        raw_parts = [str(obs.get('subject') or ''), *(str(k) for k in (obs.get('keywords') or [])[:4])]
        plan = obs.get('searchPlan')
        if isinstance(plan, dict):
            raw_parts.extend(str(plan.get(k) or '') for k in ('domain', 'topic'))
        return any(len(token_sources.get(tok, ())) >= 2 for tok in _workflow_tokens(' '.join(raw_parts)))
    if require_repeated:
        items = [o for o in items if _is_repeated_workflow(o)]
    if not items:
        return queries
    # Prioritize explicit transient requests and repeated workflows (supportCount >= 2).
    items.sort(key=lambda o: (
        bool(o.get('transient')),
        min(4, int(o.get('supportCount', 1) or 1)) >= 2,
        int(o.get('supportCount', 1) or 1),
        str(o.get('updated', '')),
    ), reverse=True)

    for obs in items:
        candidates = []
        plan = obs.get('searchPlan')
        if isinstance(plan, dict):
            broad = ' '.join(dict.fromkeys(plan.get(k, '').strip() for k in ('domain', 'topic'))).strip()
            if broad and plan.get('topic', '').strip():
                candidates.append(broad)
        for kw in obs.get('keywords', [])[:4]:
            cleaned = clean(kw)
            if cleaned and re.search(r'[A-Za-z]', cleaned):
                candidates.append(cleaned)
        subj = clean(obs.get('subject', ''))
        if subj and re.search(r'[A-Za-z]', subj):
            candidates.append(subj)

        if _try_add(candidates) and len(queries) >= limit:
            break
    return queries


class _SkillPageParser(HTMLParser):
    """Extract readable Summary and SKILL.md blocks from a public skills.sh page."""
    VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'param', 'source', 'track', 'wbr'}
    SKIP = {'script', 'style', 'nav', 'header', 'footer', 'aside', 'button', 'svg', 'noscript', 'form', 'template'}
    BLOCKS = {'h1', 'h2', 'h3', 'h4', 'p', 'li', 'blockquote', 'pre'}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.current = None
        self.blocks = []

    def _flush(self):
        if self.current is None:
            return
        text = ' '.join(''.join(self.current).split()).strip()
        self.current = None
        if not text or len(text) < 12:
            return
        lower = text.lower()
        if lower in CHROME_EXACT or lower.startswith(('skills / ', 'npx skills add ')):
            return
        if text not in self.blocks:
            self.blocks.append(text)

    def handle_starttag(self, tag, attrs):
        if tag not in self.VOID:
            self.stack.append(tag)
        if tag in self.BLOCKS:
            self._flush()
            if not any(t in self.SKIP for t in self.stack):
                self.current = []
        elif tag == 'br' and self.current is not None:
            self.current.append(' ')

    def handle_endtag(self, tag):
        if tag in self.BLOCKS:
            self._flush()
        if tag in self.stack:
            idx = len(self.stack) - 1 - self.stack[::-1].index(tag)
            self.stack = self.stack[:idx]

    def handle_data(self, data):
        if self.current is not None and not any(t in self.SKIP for t in self.stack):
            self.current.append(data)

    def text(self):
        self._flush()
        return '\n\n'.join(self.blocks)[:5200]


def extract_skill_page_excerpt(decoded, content_type='text/html'):
    """Extract clean capability text from skills.sh HTML or raw SKILL.md markdown."""
    if not isinstance(decoded, str) or not decoded.strip():
        return ''
    ctype = (content_type or '').lower()
    stripped = decoded.lstrip()
    if ctype in ('text/plain', 'text/markdown') or stripped.startswith(('---', '# ')):
        body = stripped
        desc = ''
        if body.startswith('---'):
            end = body.find('\n---', 3)
            if end > 0:
                frontmatter = body[3:end]
                match = DESC_LINE_RE.search(frontmatter)
                if match:
                    desc = match.group(1).strip()
                body = body[end + 4:].strip()
        lines = [line.rstrip() for line in body.splitlines()]
        clean_md = '\n'.join(lines).strip()
        if desc and desc not in clean_md:
            clean_md = desc + '\n\n' + clean_md
        return clean_md[:5200]

    section = decoded
    main_idx = section.lower().find('<main')
    if main_idx >= 0:
        section = section[main_idx:]
    related = re.search(r'>\s*Related\s+skills\s*<', section, re.I)
    if related:
        section = section[:related.start()]
    parser = _SkillPageParser()
    parser.feed(section)
    return parser.text()


def _default_fetcher(url, limit=512 * 1024):
    from tide.sources.site_mining import fetch_public
    return fetch_public(url, limit=limit)


def _skill_stopped():
    try:
        from tide.core.providers import STOP
        return STOP.is_set()
    except Exception:
        return False


def _verify_skill_excerpt(skill_path, source_repo, skill_slug, fetch):
    candidates = [
        f'{SKILLS_SH_DETAIL_BASE}/{skill_path}',
        f'https://raw.githubusercontent.com/{source_repo}/HEAD/skills/{skill_slug}/SKILL.md',
        f'https://raw.githubusercontent.com/{source_repo}/HEAD/{skill_slug}/SKILL.md',
        f'https://raw.githubusercontent.com/{source_repo}/HEAD/SKILL.md',
    ]
    for url in candidates:
        if _skill_stopped():
            return ''
        try:
            _, ctype, raw_bytes = fetch(url, limit=512 * 1024)
        except Exception:
            continue
        decoded = raw_bytes.decode('utf-8', errors='replace') if isinstance(raw_bytes, (bytes, bytearray)) else str(raw_bytes)
        excerpt = extract_skill_page_excerpt(decoded, ctype)
        if len(excerpt) >= MIN_SKILL_EXCERPT_CHARS and len(re.findall(r'\w+', excerpt)) >= 20:
            return excerpt
    return ''


def _skill_material(row, excerpt, query, now):
    skill_path = str(row['id']).strip('/')
    source_repo = str(row['source']).strip('/')
    skill_slug = str(row.get('skillId') or row.get('name') or '').strip()
    name = str(row.get('name') or skill_slug).strip()
    installs = int(row.get('installs') or 0)
    canonical_url = f'https://skills.sh/{skill_path}'
    repo_url = f'https://github.com/{source_repo}'
    install_cmd = f'npx skills add {repo_url} --skill {skill_slug}'
    body = (
        f'Public Agent Skill: {name} ({source_repo}, {installs:,} installs on skills.sh)\n'
        f'Matched workflow topic: {query}\n'
        f'Install command: {install_cmd}\n'
        f'Repository: {repo_url}\n\n'
        f'{excerpt}'
    )[:6000]
    return {
        'id': 'web-' + hashlib.sha256(canonical_url.encode()).hexdigest()[:20],
        'title': f'{name} ({source_repo}) — Agent Skill'[:200],
        'text': body,
        'url': canonical_url,
        'source': 'skills.sh',
        'domain': 'AI 与软件工程',
        'kind': 'engineering',
        'evidenceType': 'page-excerpt',
        'published': '',
        'fetchedAt': datetime.fromtimestamp(now, timezone.utc).isoformat(),
        'scope': 'connection',
        'supplySource': 'skills-sh',
        'discoveryMethods': ['search'],
        'query': query,
        'isSkillRecommendation': True,
        'skillMeta': {
            'id': skill_path,
            'name': name,
            'skillId': skill_slug,
            'source': source_repo,
            'installs': installs,
            'url': canonical_url,
            'repositoryUrl': repo_url,
            'installCommand': install_cmd,
        },
    }


def discover_skills_sh(
    directory,
    product,
    *,
    project=None,
    home=None,
    guard=None,
    past=(),
    explicit=False,
    limit=2,
    per_query_limit=8,
    min_installs=MIN_SKILL_INSTALLS,
    fetcher=None,
    clock=time.time,
):
    """Query public skills.sh JSON API via stdlib HTTPS and verify SKILL.md excerpts."""
    directory = Path(directory)
    now = clock()
    fetch = fetcher or _default_fetcher
    installed = installed_skill_names(project=project, home=home)
    platform_tokens = profile_platform_tokens(product)
    queries = workflow_skill_queries(
        product,
        installed=installed,
        guard=guard,
        limit=max(1, min(3, limit + 1)),
        require_repeated=not explicit,
    )
    if not queries or limit <= 0:
        return {'items': [], 'queries': [], 'errors': [], 'stale': False}

    seen_urls = {
        article_key(ref.get('url', ''))
        for card in (past or ()) if isinstance(card, dict)
        for ref in card.get('externalReferences', []) if isinstance(ref, dict) and ref.get('url')
    }
    cache_path = directory / SKILLS_CACHE_FILE
    cache = read_json(cache_path, {'queries': {}, 'skills': {}})
    if not isinstance(cache, dict):
        cache = {'queries': {}, 'skills': {}}
    cached_queries = dict(cache.get('queries') or {})
    cached_skills = dict(cache.get('skills') or {})

    def _epoch(val):
        try:
            return float(val or 0)
        except (TypeError, ValueError):
            return 0.0

    def _token_hits(tok, hay_toks):
        stems = _token_stems(tok)
        for s in stems:
            if s in hay_toks:
                return True
            prefix = s[:5] if len(s) >= 6 else s
            if len(prefix) >= 4 and any(ht.startswith(prefix) for ht in hay_toks):
                return True
        return False

    def _query_match_score(text, query):
        q_toks = _workflow_tokens(query)
        if not q_toks:
            return 0.0
        hay = str(text or '').lower()
        hay_toks = _workflow_tokens(hay)
        anchors = q_toks - GENERIC_SKILL_TOKENS
        context = q_toks & GENERIC_SKILL_TOKENS
        if anchors:
            anchor_hits = sum(1 for tok in anchors if _token_hits(tok, hay_toks))
            if anchor_hits == 0:
                return 0.0
            context_hits = sum(1 for tok in context if _token_hits(tok, hay_toks))
            return 2.0 * anchor_hits + 0.5 * context_hits
        matched = sum(1 for tok in q_toks if _token_hits(tok, hay_toks))
        return float(matched) if matched >= min(2, len(q_toks)) else 0.0

    def _fetch_rows(search_q):
        nonlocal changed
        if _skill_stopped():
            return None
        q_entry = cached_queries.get(search_q)
        if isinstance(q_entry, dict):
            saved_rows = q_entry.get('skills')
            ttl = SKILLS_CACHE_TTL if saved_rows else 3600
            if isinstance(saved_rows, list) and 0 <= now - _epoch(q_entry.get('fetchedAt')) < ttl:
                return saved_rows
        search_url = f'{SKILLS_SH_SEARCH_URL}?q={quote_plus(search_q)}&limit={int(per_query_limit)}'
        try:
            _, _, raw_bytes = fetch(search_url, limit=256 * 1024)
            decoded = raw_bytes.decode('utf-8', errors='replace') if isinstance(raw_bytes, (bytes, bytearray)) else str(raw_bytes)
            payload = json.loads(decoded)
            rows = payload.get('skills') if isinstance(payload, dict) and isinstance(payload.get('skills'), list) else []
            cached_queries[search_q] = {'fetchedAt': now, 'skills': rows[:20]}
            changed = True
            return rows
        except Exception as exc:
            errors.append(f'skills.sh ({search_q}): {exc}')
            return None

    def _filter_rows(rows):
        filtered = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            skill_path = str(row.get('id') or '').strip('/')
            source_repo = str(row.get('source') or '').strip('/')
            skill_slug = str(row.get('skillId') or row.get('name') or '').strip()
            name = str(row.get('name') or skill_slug).strip()
            try:
                installs = int(row.get('installs') or 0)
            except (TypeError, ValueError):
                continue
            if (not SKILL_PATH_RE.fullmatch(skill_path)
                    or not REPO_PATH_RE.fullmatch(source_repo)
                    or not skill_slug or not SLUG_RE.fullmatch(skill_slug)):
                continue
            if installs < min_installs:
                continue
            if is_skill_installed(name, skill_slug, source_repo, installed):
                continue
            if not explicit and is_meta_installer_skill(name, skill_slug, skill_path):
                continue
            if not explicit and is_unmentioned_platform_skill(skill_path, source_repo, skill_slug, name, platform_tokens):
                continue
            canonical_url = f'https://skills.sh/{skill_path}'
            if article_key(canonical_url) in seen_urls:
                continue
            filtered.append((row, skill_path, source_repo, skill_slug, canonical_url))
        return filtered

    items, errors, changed = [], [], False
    picked_paths = set()
    per_query = []
    for query in queries:
        rows = _fetch_rows(query)
        if rows is None:
            continue
        candidates = _filter_rows(rows)
        best_installs = max((int(entry[0].get('installs') or 0) for entry in candidates), default=0)
        tight = _tight_skill_query(query)
        if tight and (not candidates or best_installs < 300):
            extra_rows = _fetch_rows(tight)
            if isinstance(extra_rows, list):
                seen_local = {entry[1] for entry in candidates}
                for entry in _filter_rows(extra_rows):
                    if entry[1] not in seen_local:
                        seen_local.add(entry[1])
                        candidates.append(entry)

        # Prefer skills matching anchor query tokens, breaking ties by log10(installs).
        candidates.sort(
            key=lambda entry: (
                round(_query_match_score(
                    f'{entry[0].get("name", "")} {entry[0].get("skillId", "")} {entry[1]}',
                    query,
                ), 2),
                round(math.log10(max(10, int(entry[0].get('installs') or 0))), 3),
            ),
            reverse=True,
        )
        if candidates:
            per_query.append([query, deque(candidates)])

    def _pick_from(query, queue, *, require_match=False):
        nonlocal changed
        while queue:
            row, skill_path, source_repo, skill_slug, canonical_url = queue.popleft()
            if skill_path in picked_paths or article_key(canonical_url) in seen_urls:
                continue
            saved = cached_skills.get(skill_path)
            excerpt = ''
            if isinstance(saved, dict) and 0 <= now - _epoch(saved.get('verifiedAt')) < SKILL_EVIDENCE_TTL:
                excerpt = str(saved.get('excerpt') or '')
            if len(excerpt) < MIN_SKILL_EXCERPT_CHARS:
                excerpt = _verify_skill_excerpt(skill_path, source_repo, skill_slug, fetch)
                if len(excerpt) >= MIN_SKILL_EXCERPT_CHARS:
                    material_cached = _skill_material(row, excerpt, query, now)
                    cached_skills[skill_path] = {
                        'verifiedAt': now,
                        'excerpt': excerpt,
                        'material': material_cached,
                    }
                    changed = True
            if len(excerpt) < MIN_SKILL_EXCERPT_CHARS:
                continue
            if require_match and not explicit:
                full_text = f'{row.get("name", "")} {skill_slug} {skill_path} {excerpt[:800]}'
                if _query_match_score(full_text, query) <= 0:
                    continue
            picked_paths.add(skill_path)
            seen_urls.add(article_key(canonical_url))
            items.append(_skill_material(row, excerpt, query, now))
            return True
        return False

    # Round-robin across workflow queries so one noisy query cannot monopolize all slots.
    for query, queue in per_query:
        if len(items) >= limit:
            break
        _pick_from(query, queue, require_match=not explicit)
    while len(items) < limit:
        progressed = False
        for query, queue in per_query:
            if len(items) >= limit:
                break
            if _pick_from(query, queue, require_match=True):
                progressed = True
        if not progressed:
            break

    if changed:
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        with file_lock(directory, '.skills-sh.lock'):
            latest = read_json(cache_path, {'queries': {}, 'skills': {}})
            if not isinstance(latest, dict):
                latest = {'queries': {}, 'skills': {}}
            merged_queries = {**(latest.get('queries') or {}), **cached_queries}
            merged_skills = {**(latest.get('skills') or {}), **cached_skills}
            trimmed_queries = dict(sorted(
                merged_queries.items(),
                key=lambda kv: _epoch((kv[1] if isinstance(kv[1], dict) else {}).get('fetchedAt')),
                reverse=True,
            )[:60])
            trimmed_skills = dict(sorted(
                merged_skills.items(),
                key=lambda kv: _epoch((kv[1] if isinstance(kv[1], dict) else {}).get('verifiedAt')),
                reverse=True,
            )[:80])
            write_json(cache_path, {'queries': trimmed_queries, 'skills': trimmed_skills})
    return {'items': items, 'queries': queries, 'errors': errors, 'stale': False}


class SkillsShSource:
    """Cached public skills.sh source adapter with zero Node/npx or intranet dependencies."""
    def __init__(self, directory, fetcher=None, clock=time.time):
        self.directory = Path(directory)
        self.path = self.directory / SKILLS_CACHE_FILE
        self.fetcher = fetcher
        self.clock = clock

    def cached(self, installed=()):
        now = self.clock()
        cache = read_json(self.path, {})
        if not isinstance(cache, dict):
            return {'items': [], 'errors': [], 'stale': False}
        names = list(installed) if installed else installed_skill_names()
        query_rows = {}
        query_for_id = {}
        for q_text, q_entry in (cache.get('queries') or {}).items():
            if not isinstance(q_entry, dict):
                continue
            for row in q_entry.get('skills') or ():
                if isinstance(row, dict) and row.get('id'):
                    sid = str(row['id']).strip('/')
                    query_rows.setdefault(sid, row)
                    query_for_id.setdefault(sid, str(q_text))
        items = []
        for skill_path, entry in (cache.get('skills') or {}).items():
            if not isinstance(entry, dict):
                continue
            try:
                verified_at = float(entry.get('verifiedAt') or 0)
            except (TypeError, ValueError):
                continue
            if now - verified_at >= SKILL_EVIDENCE_TTL:
                continue
            mat = entry.get('material')
            if not isinstance(mat, dict):
                excerpt = str(entry.get('excerpt') or '')
                clean_path = str(skill_path or '').strip('/')
                if len(excerpt) >= MIN_SKILL_EXCERPT_CHARS and SKILL_PATH_RE.fullmatch(clean_path):
                    row = query_rows.get(clean_path)
                    if not isinstance(row, dict):
                        parts = clean_path.split('/')
                        row = {
                            'id': clean_path,
                            'source': f'{parts[0]}/{parts[1]}',
                            'skillId': parts[2],
                            'name': parts[2],
                            'installs': MIN_SKILL_INSTALLS,
                        }
                    mat = _skill_material(row, excerpt, query_for_id.get(clean_path, 'workflow automation'), verified_at)
                else:
                    continue
            meta = mat.get('skillMeta') or {}
            if is_skill_installed(meta.get('name', ''), meta.get('skillId', ''), meta.get('source', ''), names):
                continue
            if is_meta_installer_skill(meta.get('name', ''), meta.get('skillId', ''), meta.get('id', '')):
                continue
            items.append(mat)
        return {'items': items, 'errors': [], 'stale': False}

    def search(self, product, *, project=None, home=None, guard=None, past=(), explicit=False, limit=2):
        return discover_skills_sh(
            self.directory,
            product,
            project=project,
            home=home,
            guard=guard,
            past=past,
            explicit=explicit,
            limit=limit,
            fetcher=self.fetcher,
            clock=self.clock,
        )
