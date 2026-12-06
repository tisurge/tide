"""Local cached card presentation, independent of stores and generation."""
import html
import re
from urllib.parse import urlsplit

from tide.sources.source_identity import is_paper_url


def recommendation_class(card):
    return 'related' if (card.get('interestIds') or card.get('references') or
                         'search' in card.get('acquisition', [])) else 'exploration'

_REPO_HOSTS = frozenset({'github.com', 'gitlab.com', 'codeberg.org'})
_DISCUSSION_HOSTS = frozenset({
    'news.ycombinator.com', 'reddit.com', 'old.reddit.com', 'lobste.rs',
    'stackoverflow.com', 'stackexchange.com', 'v2ex.com', 'linux.do',
})
_PRODUCT_HOSTS = frozenset({
    'openai.com', 'anthropic.com', 'claude.ai', 'deepmind.google',
    'ai.meta.com', 'mistral.ai', 'x.ai', 'cursor.com', 'vercel.com',
    'producthunt.com', 'qwenlm.github.io',
})
_HF_NON_REPO_SEGMENTS = frozenset({
    'papers', 'blog', 'posts', 'docs', 'learn', 'tasks', 'collections', 'datasets',
})
# Every Chinese label is strictly 4 characters so headline columns align cleanly.
_FORM_LABELS = {
    'paper': ('论文研究', 'Research'),
    'repo': ('开源项目', 'Open Source'),
    'product': ('前沿产品', 'AI Launch'),
    'discussion': ('社区讨论', 'Discussion'),
    'engineering': ('工程实践', 'Engineering'),
    'explanation': ('深度解析', 'Deep Dive'),
    'subscription': ('精选订阅', 'Curated'),
}


def _extract_urls(card):
    refs = card.get('externalReferences')
    if isinstance(refs, list) and refs:
        return [str(r.get('url') or '') for r in refs if isinstance(r, dict) and r.get('url')]
    text = card.get('presentation') or ''
    urls = []
    pos = 0
    while True:
        idx = text.find('](http', pos)
        if idx < 0:
            break
        end = text.find(')', idx + 2)
        if end < 0:
            break
        urls.append(text[idx + 2:end].strip())
        pos = end + 1
    return urls


def _is_pure_subscription(card):
    acq = card.get('acquisition')
    if isinstance(acq, list) and acq:
        return acq == ['subscription']
    refs = [r for r in (card.get('externalReferences') or []) if isinstance(r, dict)]
    if not refs:
        return False
    return all(
        (r.get('discoveryMethods') == ['subscription'])
        or (not r.get('discoveryMethods') and not r.get('supplySource') and bool(r.get('feedId') or str(r.get('evidenceType', '')).startswith('feed-')))
        for r in refs
    )


def _detect_content_form(card):
    existing = card.get('contentForm')
    if existing in ('paper', 'repo', 'product', 'discussion', 'engineering', 'explanation', 'subscription', 'reading'):
        return existing
    urls = _extract_urls(card)
    product_host_hit = False
    for raw_url in urls:
        if is_paper_url(raw_url):
            return 'paper'
        try:
            parsed = urlsplit(raw_url)
        except ValueError:
            continue
        host = (parsed.hostname or '').lower().removeprefix('www.')
        if not host:
            continue
        segments = [s for s in parsed.path.lower().split('/') if s]
        if host in _REPO_HOSTS and len(segments) >= 2 and segments[0] not in ('orgs', 'topics', 'trending', 'explore', 'blog'):
            if len(segments) >= 3 and segments[2] in ('issues', 'pull', 'pulls', 'discussions'):
                return 'discussion'
            return 'repo'
        if host == 'huggingface.co' and len(segments) >= 2 and segments[0] not in _HF_NON_REPO_SEGMENTS:
            return 'repo'
        if any(host == dh or host.endswith('.' + dh) for dh in _DISCUSSION_HOSTS):
            return 'discussion'
        if (any(host == ph or host.endswith('.' + ph) for ph in _PRODUCT_HOSTS)
                or (host == 'huggingface.co' and segments[:1] in (['blog'], ['posts']))):
            product_host_hit = True
    if product_host_hit:
        return 'product'
    basis = ((card.get('editorialReview') or {}).get('valueBasis') or '') if isinstance(card.get('editorialReview'), dict) else ''
    if basis == 'industrial_lesson':
        return 'engineering'
    if basis == 'explanation':
        return 'explanation'
    if _is_pure_subscription(card):
        return 'subscription'
    return 'reading'


def _detect_intent(card):
    existing = card.get('recommendationIntent')
    if existing == 'related':
        return 'related'
    direction = card.get('direction') or ''
    if direction in ('跨话题连接', '继续深挖') or card.get('interestIds') or card.get('references'):
        return 'related'
    if direction == '连接新发现' and (
        card.get('recommendationClass') == 'related'
        or any(isinstance(r, dict) and r.get('scope') == 'connection' for r in (card.get('externalReferences') or ()))
    ):
        return 'related'
    return ''


def card_view_tags(card):
    """Compact zero-IO classification metadata attached to delivered card views."""
    if not isinstance(card, dict) or card.get('kind') == 'todo' or card.get('todoId'):
        return {}
    out = {}
    intent = _detect_intent(card)
    if intent:
        out['recommendationIntent'] = intent
    task = card.get('task')
    if isinstance(task, dict) and task.get('purpose') in ('fun', 'useful'):
        out['taskPurpose'] = task['purpose']
    if not task and not card.get('isSkillRecommendation'):
        out['contentForm'] = _detect_content_form(card)
    return out


def card_type_label(card, language='zh-CN'):
    """Render a clean, uniform-length editorial rubric label without extra I/O."""
    english = language == 'en'
    if not isinstance(card, dict):
        return 'Reading' if english else '延伸阅读'
    kind = card.get('kind') or ''
    if kind == 'todo' or card.get('todoId') or card.get('todo'):
        return 'Open Task' if english else '待办事项'
    skill_meta = card.get('skillMeta')
    def _safe_host(url):
        try:
            return (urlsplit(url).hostname or '').lower().removeprefix('www.')
        except ValueError:
            return ''
    is_skill = bool(
        card.get('isSkillRecommendation')
        or (isinstance(skill_meta, dict) and (skill_meta.get('id') or skill_meta.get('installCommand')))
        or any(_safe_host(u) == 'skills.sh' for u in _extract_urls(card))
    )
    if is_skill:
        return 'Agent Skill' if english else '实用技能'
    task = card.get('task')
    if kind in ('task', 'artifact') or task:
        purpose = card.get('taskPurpose') or (task.get('purpose') if isinstance(task, dict) else '')
        if purpose == 'fun':
            return 'Interactive Build' if english else '互动项目'
        return 'Build Project' if english else '动手项目'
    form = _detect_content_form(card)
    if form in _FORM_LABELS:
        return _FORM_LABELS[form][1 if english else 0]
    return 'Reading' if english else '延伸阅读'


def clean_source_title(title, url=''):
    """Keep Markdown link labels CommonMark-safe and free of mid-word HTML title cuts."""
    text = ' '.join(html.unescape(str(title or '')).split()).replace('[', '(').replace(']', ')')
    if not text:
        return str(url or '')
    gh = re.match(r'^GitHub\s*-\s*([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)\s*:\s*(.+)$', text)
    if gh:
        repo, desc = gh.group(1), gh.group(2).strip()
        if len(text) >= 195 and re.search(r'\s\w{1,4}$', desc):
            desc = desc[:desc.rfind(' ')].rstrip(' ,;:-.') + '…'
        if len(desc) > 90:
            cut = desc[:90].rfind(' ')
            desc = (desc[:cut] if cut >= 50 else desc[:90]).rstrip(' ,;:-.') + '…'
        return f'{repo} — {desc}'
    if len(text) >= 195 and re.search(r'\s\w{1,4}$', text):
        return text[:text.rfind(' ')].rstrip(' ,;:-.') + '…'
    return text


def card_display(card):
    """Complete display copy is computed at publication, never on the serving path."""
    english = card.get('language') == 'en'
    safe_title = ' '.join(str(card['title']).split()).replace('**', '')
    lines = [f"**{safe_title}**", card['hook']]
    if card.get('task'):
        task = card['task']
        preparation = {'sample': '使用合成样例，无需你提供文件。',
                       'public': '使用所引公开材料。',
                       'context': '使用所引会话内容；不包含其中提到的文件。'}
        if english:
            preparation = {'sample':'Synthetic examples; no files needed.', 'public':'The cited public material.',
                           'context':'The cited conversation text, not files mentioned in it.'}
        lines += [('Deliverable: ' if english else '产物：')+task['deliverable'],
                  ('Materials: ' if english else '准备：')+preparation.get(task.get('materials'), preparation['sample'])]
    install_cmd = (card.get('skillMeta') or {}).get('installCommand', '') if isinstance(card.get('skillMeta'), dict) else ''
    if install_cmd:
        safe_cmd = ' '.join(str(install_cmd).split()).replace('`', '')
        if safe_cmd:
            lines.append(('Install: ' if english else '安装方式：') + f'`{safe_cmd}`')
    links = list(dict.fromkeys((clean_source_title(r.get('title', ''), r.get('url', '')), str(r.get('url', '')).strip())
                               for r in card.get('externalReferences', []) if isinstance(r, dict)))
    if links:
        sep = '; ' if english else '；'
        rendered = []
        for title, url in links:
            if url.startswith(('http://', 'https://')) and not any(ch.isspace() for ch in url):
                safe_url = url.replace('(', '%28').replace(')', '%29')
                rendered.append(f'[{title}]({safe_url})')
            elif title:
                rendered.append(title)
        if rendered:
            lines.append(('Source: ' if english else '来源：')+sep.join(rendered))
    return '\n\n'.join(lines)


def _clean_source_line(part):
    prefix = '来源：' if part.startswith('来源：') else ('Source: ' if part.startswith('Source: ') else None)
    if not prefix:
        return part
    body = part[len(prefix):]
    def _fix_link(match):
        label, url = html.unescape(match.group(1)), match.group(2)
        label = label.replace('[', '(').replace(']', ')')
        gh = re.match(r'^GitHub\s*-\s*([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)\s*:\s*(.+)$', label)
        if gh:
            repo, desc = gh.group(1), gh.group(2).strip()
            if len(label) >= 195 and re.search(r'\s\w{1,4}$', desc):
                desc = desc[:desc.rfind(' ')].rstrip(' ,;:-.') + '…'
            if len(desc) > 90:
                cut = desc[:90].rfind(' ')
                desc = (desc[:cut] if cut >= 50 else desc[:90]).rstrip(' ,;:-.') + '…'
            label = f'{repo} — {desc}'
        elif len(label) >= 195 and re.search(r'\s\w{1,4}$', label):
            label = label[:label.rfind(' ')].rstrip(' ,;:-.') + '…'
        return f'[{label}]({url})'
    return prefix + re.sub(r'\[(.+?)\]\((https?://[^\s)]+)\)', _fix_link, body)


def clean_cached_presentation(presentation):
    """Normalize cached presentation markdown and source links."""
    return '\n\n'.join(_clean_source_line(part) for part in presentation.split('\n\n')
                        if not part.startswith(('推荐理由：', '卡片 ID：', '卡片ID：')))
