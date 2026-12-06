"""Stable public source identities shared by collection and quality checks."""
import re
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode

SKILL_DELIVERY_WINDOW = 15
PAPER_HOSTS = frozenset({
    'arxiv.org', 'alphaxiv.org', 'openreview.net', 'semanticscholar.org',
    'aclanthology.org', 'aclweb.org', 'papers.nips.cc', 'neurips.cc',
    'icml.cc', 'iclr.cc', 'dl.acm.org', 'ieeexplore.ieee.org', 'nature.com',
    'science.org', 'biorxiv.org', 'medrxiv.org', 'jmlr.org', 'pnas.org',
    'openaccess.thecvf.com', 'doi.org',
})
EXPLICIT_SKILL_TOPIC_RE = re.compile(
    r'(?:skills\.sh|\bskills?\b|\bplugins?\b|技能|插件|agent\s*工具|实用工具|效率工具)',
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
_TRACKING_PARAMS = frozenset((
    'fbclid', 'gclid', 'mc_cid', 'mc_eid', 'ref_src', 'ref_url',
    'spm', 'share_token',
))
_HOST_TRACKING_PARAMS = {
    'youtube.com': frozenset(('feature', 'si')),
    'm.youtube.com': frozenset(('feature', 'si')),
    'youtu.be': frozenset(('feature', 'si')),
    'open.spotify.com': frozenset(('si',)),
}


_ARXIV_ID_RE = re.compile(r'^/(?:abs|pdf|html|overview)/([^/?#]+?)(?:\.pdf)?/?$')
_ARXIV_VERSION_RE = re.compile(r'v\d+$', re.I)


def arxiv_abs_url(url):
    """Return canonical https://arxiv.org/abs/<id> (preserving explicit vN) for arXiv-family URLs."""
    if not isinstance(url, str) or not url:
        return ''
    try:
        p = urlsplit(url)
    except ValueError:
        return ''
    host = (p.hostname or '').lower().removeprefix('www.')
    if host in ('arxiv.org', 'export.arxiv.org', 'alphaxiv.org'):
        m = _ARXIV_ID_RE.fullmatch(p.path or '')
        if m:
            return f'https://arxiv.org/abs/{m[1]}'
    if host == 'huggingface.co':
        m = re.fullmatch(r'/papers/(\d{4}\.\d{4,5}(?:v\d+)?)/?', p.path or '')
        if m:
            return f'https://arxiv.org/abs/{m[1]}'
    return ''


def is_unversioned_arxiv_url(url):
    """True for arXiv-family URLs without an explicit vN suffix (where v2+ can rename/replace v1)."""
    abs_url = arxiv_abs_url(url)
    if not abs_url:
        return False
    paper_id = abs_url.rsplit('/', 1)[-1]
    return not bool(_ARXIV_VERSION_RE.search(paper_id))


def article_key(url):
    """Stable article identity across collectors and tracking links."""
    if not isinstance(url, str):
        return str(url or '').strip()
    try:
        p = urlsplit(url)
        port = p.port
    except ValueError:
        return url.strip()
    if not p.scheme and not p.netloc:
        return url.strip()
    raw_host = (p.hostname or '').lower()
    if raw_host:
        if ':' in raw_host and not (raw_host.startswith('[') and raw_host.endswith(']')):
            host = f'[{raw_host}]'
            plain_host = raw_host
        else:
            host = raw_host.removeprefix('www.')
            plain_host = host
    else:
        host = p.netloc.lower().removeprefix('www.')
        plain_host = host
    netloc = f'{host}:{port}' if port not in (None, 80, 443) else host
    if netloc in ('reddit.com', 'old.reddit.com', 'new.reddit.com', 'np.reddit.com'):
        match = re.fullmatch(r'/r/([^/]+)/comments/([A-Za-z0-9]+)(?:/[^/]*)?/?', p.path)
        if match: return 'https://www.reddit.com/r/'+match[1].lower()+'/comments/'+match[2].lower()
    if netloc in ('x.com', 'twitter.com'):
        match = re.fullmatch(r'/([A-Za-z0-9_]+)/status/([0-9]+)(?:/(?:photo|video)/[0-9]+)?/?', p.path)
        if match: return 'https://x.com/'+match[1].lower()+'/status/'+match[2]
    if netloc in ('arxiv.org', 'export.arxiv.org', 'alphaxiv.org'):
        match = re.fullmatch(r'/(?:abs|pdf|html)/([^/?#]+?)(?:v\d+)?(?:\.pdf)?/?', p.path)
        if match: return 'https://arxiv.org/abs/'+match[1]
    if netloc == 'huggingface.co':
        match = re.fullmatch(r'/papers/(\d{4}\.\d{4,5})(?:v\d+)?/?', p.path)
        if match: return 'https://arxiv.org/abs/'+match[1]
    if netloc == 'skills.sh':
        return urlunsplit(('https', 'skills.sh', p.path.rstrip('/'), '', ''))
    host_tracking = _HOST_TRACKING_PARAMS.get(plain_host, ())
    query = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True)
             if not k.lower().startswith('utm_')
             and k.lower() not in _TRACKING_PARAMS
             and k.lower() not in host_tracking]
    return urlunsplit(('https', netloc, p.path.rstrip('/'), urlencode(sorted(query)), ''))


def methods(item):
    """Return canonical discovery provenance methods without importing quality modules."""
    explicit = item.get('discoveryMethods')
    if isinstance(explicit, list) and explicit:
        return sorted(set(explicit) & {'search', 'subscription', 'supplied'})
    # Legacy evidence is usable, but a technical scope is never search proof.
    if item.get('evidenceType') == 'search-snippet' or item.get('supplySource'):
        return ['search']
    if item.get('feedId') or str(item.get('evidenceType', '')).startswith('feed-'):
        return ['subscription']
    return []


def explicit_skill_request(request):
    """True only when the user explicitly requested tool/skill recommendations."""
    if not isinstance(request, dict):
        return False
    for topic in request.get('topics') or []:
        if isinstance(topic, str) and EXPLICIT_SKILL_TOPIC_RE.search(topic):
            return True
    message = request.get('userMessage')
    if isinstance(message, str) and EXPLICIT_SKILL_MESSAGE_RE.search(message):
        return True
    return False


def is_skill_recommendation(item):
    """Identify whether a card or exposure entry is a public Skill recommendation."""
    if not isinstance(item, dict):
        return False
    if item.get('isSkillRecommendation'):
        return True
    meta = item.get('skillMeta')
    if isinstance(meta, dict) and (meta.get('id') or meta.get('installCommand')):
        return True
    for ref in item.get('externalReferences') or []:
        if not isinstance(ref, dict):
            continue
        try:
            host = (urlsplit(str(ref.get('url') or '')).hostname or '').lower().removeprefix('www.')
        except ValueError:
            continue
        if host == 'skills.sh':
            return True
    return False


def skill_cooldown_active(exposures, window=SKILL_DELIVERY_WINDOW):
    """True when any of the preceding (window - 1) delivered cards was a Skill card."""
    if window <= 1:
        return False
    tail = list(exposures or [])[-(window - 1):]
    return any(is_skill_recommendation(entry) for entry in tail)


def is_paper_url(url):
    """True when a URL points to an academic preprint, journal or paper index."""
    if not isinstance(url, str) or not url:
        return False
    try:
        parsed = urlsplit(url)
    except ValueError:
        return False
    host = (parsed.hostname or '').lower().removeprefix('www.')
    if not host:
        return False
    if any(host == ph or host.endswith('.' + ph) for ph in PAPER_HOSTS):
        return True
    lower_path = parsed.path.lower()
    if lower_path.endswith('.pdf'):
        return True
    segments = [s for s in lower_path.split('/') if s]
    return host == 'huggingface.co' and segments[:1] == ['papers']


def is_paper_item(item):
    """True when a material, reference or card represents an academic paper."""
    if not isinstance(item, dict):
        return False
    if item.get('contentForm') == 'paper':
        return True
    if item.get('supplySource') in ('arxiv', 'hf', 's2'):
        return True
    if is_paper_url(item.get('url', '')):
        return True
    refs = item.get('externalReferences')
    if isinstance(refs, list) and refs:
        return any(
            isinstance(r, dict) and (r.get('supplySource') in ('arxiv', 'hf', 's2') or is_paper_url(r.get('url', '')))
            for r in refs
        )
    return False


CJK_CHAR_RE = re.compile(r'[\u3400-\u9fff]')
JA_KO_SCRIPT_RE = re.compile(r'[\u3040-\u30ff\uac00-\ud7af]')
EAST_ASIAN_RE = re.compile(r'[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]')
OTHER_SCRIPT_RE = re.compile(r'[\u0400-\u04ff\u0600-\u06ff\u0590-\u05ff\u0900-\u097f\u0e00-\u0e7f\u0370-\u03ff]')
_URL_STRIP_RE = re.compile(r'https?://\S+')
_UNSUPPORTED_LOCALE_TAG_PATH_RE = re.compile(
    r'/(?:it-it|fr-fr|fr-ca|fr-ch|de-de|de-at|de-ch|es-es|es-la|es-mx|es-419|'
    r'pt-br|pt-pt|ja-jp|ko-kr|ru-ru|nl-nl|nl-be|pl-pl|tr-tr|vi-vn|th-th|'
    r'ar-sa|ar-ae|sv-se|da-dk|nb-no|fi-fi|cs-cz|id-id|uk-ua|he-il|ro-ro|hu-hu|el-gr)(?:/|$)',
    re.I,
)
# Unambiguous leading 2-letter locale prefixes only (excludes /uk/ UK news and /it/ IT sections).
_UNSUPPORTED_LEADING_LOCALE_RE = re.compile(
    r'^/(?:ja|ko|fr|de|es|pt|ru|nl|pl|tr|vi|th|ar)(?:/|$)',
    re.I,
)
_FOREIGN_TITLE_CUES = frozenset({
    'piattaforma', 'plateforme', 'plataforma', 'plattform',
    'architettura', 'intelligenza', 'artificiale', 'sviluppo', 'guida',
    'entwicklung', 'einführung', 'überblick', 'leistungsfähig', 'unternehmen',
    'découvrez', 'comment', 'pourquoi', 'comprendre', 'meilleur', 'système',
    'inteligencia', 'guía', 'desarrollo', 'arquitectura', 'cómo', 'según',
    'inteligência', 'arquitetura', 'desenvolvimento', 'soluções',
})
_FOREIGN_STOPWORDS = frozenset({
    # Italian / French / German / Spanish / Portuguese high-frequency function words absent from English
    'della', 'degli', 'delle', 'nella', 'nelle', 'sono', 'anche', 'più', 'tutti', 'questo', 'questa', 'senza', 'che', 'gli', 'alla', 'dal', 'nel', 'sul', 'tra', 'fino',
    'avec', 'pour', 'dans', 'une', 'des', 'les', 'sur', 'sont', 'être', 'mais', 'nous', 'vous', 'cette', 'leurs', 'très', 'peut',
    'und', 'für', 'der', 'das', 'den', 'dem', 'ein', 'eine', 'einer', 'ist', 'sind', 'wird', 'werden', 'über', 'nicht', 'auch', 'oder', 'durch',
    'para', 'los', 'las', 'del', 'por', 'como', 'más', 'pero', 'sobre', 'entre', 'desde', 'todo', 'todos', 'esta', 'este', 'tiene', 'pueden', 'según',
    'uma', 'das', 'não', 'mais', 'pelo', 'pela', 'isso', 'essa', 'esse', 'muito', 'pode', 'podem', 'através',
})
_ENGLISH_STOPWORDS = frozenset({
    'the', 'and', 'for', 'with', 'that', 'this', 'from', 'are', 'was', 'were',
    'have', 'has', 'not', 'but', 'you', 'your', 'can', 'will', 'how', 'why', 'what',
})


def is_unsupported_language_material(item):
    """True when a public material is clearly in a language other than Chinese or English."""
    if not isinstance(item, dict):
        return False
    title = str(item.get('title') or '')
    text = str(item.get('text') or item.get('excerpt') or '')[:1200]
    combined = _URL_STRIP_RE.sub(' ', f'{title} {text}')
    cjk_chars = len(CJK_CHAR_RE.findall(combined))
    # Japanese Kana / Korean Hangul (distinct from Chinese)
    ja_ko_chars = len(JA_KO_SCRIPT_RE.findall(combined))
    if ja_ko_chars >= 6 and ja_ko_chars >= cjk_chars // 3:
        return True
    # Non-Latin / non-CJK scripts (Cyrillic, Arabic, Hebrew, Devanagari, Thai, Greek)
    other_chars = len(OTHER_SCRIPT_RE.findall(combined))
    if other_chars >= 12 and other_chars > len(re.findall(r'[A-Za-z]', combined)) // 2 and cjk_chars < 6:
        return True
    # Strong Chinese prose evidence takes precedence over URL path hints.
    if cjk_chars >= 12:
        return False
    title_words = [w.lower() for w in re.findall(r"[A-Za-zÀ-ÖØ-öø-ÿ]{3,}", _URL_STRIP_RE.sub(' ', title))]
    body_words = [w.lower() for w in re.findall(r"[A-Za-zÀ-ÖØ-öø-ÿ]{3,}", combined)]
    if body_words:
        foreign_hits = sum(1 for w in body_words if w in _FOREIGN_STOPWORDS)
        english_hits = sum(1 for w in body_words if w in _ENGLISH_STOPWORDS)
        if any(w in _FOREIGN_TITLE_CUES for w in title_words) and foreign_hits >= 1 and foreign_hits >= english_hits:
            return True
        if foreign_hits >= 6 and foreign_hits > english_hits * 1.5:
            return True
        # Strong English prose evidence takes precedence over URL locale segments.
        if (english_hits >= 3 and foreign_hits == 0) or (english_hits >= 4 and english_hits >= foreign_hits * 2):
            return False
    # Only fall back to explicit URL locale markers when text evidence is sparse or ambiguous.
    url = str(item.get('url') or '')
    if url:
        try:
            path = urlsplit(url).path or ''
        except ValueError:
            path = ''
        if _UNSUPPORTED_LOCALE_TAG_PATH_RE.search(path) or _UNSUPPORTED_LEADING_LOCALE_RE.match(path):
            return True
    return False


def explicit_cjk_request(request):
    """True when the current request explicitly specifies East Asian topics or prose."""
    if not isinstance(request, dict):
        return False
    for topic in request.get('topics') or []:
        if isinstance(topic, str) and EAST_ASIAN_RE.search(topic):
            return True
    message = request.get('userMessage')
    return isinstance(message, str) and bool(EAST_ASIAN_RE.search(message))


def is_cjk_material(item):
    """True when a public material or external reference is primarily East Asian script."""
    if not isinstance(item, dict):
        return False
    title = str(item.get('title') or '')
    if len(EAST_ASIAN_RE.findall(title)) >= 2:
        return True
    text = str(item.get('text') or item.get('excerpt') or item.get('quote') or '')[:600]
    cjk_chars = len(EAST_ASIAN_RE.findall(text))
    latin_words = len(re.findall(r'[A-Za-z]{2,}', text))
    return cjk_chars >= 12 and cjk_chars > latin_words


def is_cjk_card_prose(card):
    """True when a card's own title, hook or task prose is written in East Asian script rather than English."""
    if not isinstance(card, dict):
        return False
    if len(EAST_ASIAN_RE.findall(str(card.get('title') or ''))) >= 3:
        return True
    if len(EAST_ASIAN_RE.findall(str(card.get('hook') or ''))) >= 10:
        return True
    task = card.get('task')
    if isinstance(task, dict):
        task_parts = [str(task.get(k) or '') for k in ('deliverable', 'curiosity', 'firstStep', 'doneWhen')]
        steps = task.get('steps')
        if isinstance(steps, list):
            task_parts.extend(str(s or '') for s in steps)
        if len(EAST_ASIAN_RE.findall(' '.join(task_parts))) >= 6:
            return True
    return False


_EXPLICIT_HOWTO_RE = re.compile(
    r'(?:\b(?:how\s+to\s+(?:fix|configure|setup|set\s+up|enable|install)|troubleshoot|troubleshooting|'
    r'error\s+message|config\s+flag|user\s+guide|official\s+docs|documentation\s+for|manual\s+for)\b'
    r'|(?:报错|怎么解决|如何解决|怎么配置|如何配置|查一下?文档|官方文档|用户指南|使用手册|排查步骤|无法使用|选不到))',
    re.I,
)
_VENDOR_MANUAL_HOSTS = frozenset({
    'support.huaweicloud.com', 'help.aliyun.com', 'docs.aws.amazon.com',
    'learn.microsoft.com', 'docs.github.com', 'help.openai.com', 'support.anthropic.com',
})
_VENDOR_MANUAL_PATHS = (
    ('cloud.tencent.com', ('/document/',)),
    ('cloud.baidu.com', ('/doc/',)),
    ('volcengine.com', ('/docs/',)),
    ('cloud.google.com', ('/docs/',)),
    ('feishu.cn', ('/hc/',)),
    ('open.feishu.cn', ('/document/',)),
    ('dingtalk.com', ('/document/',)),
    ('open.dingtalk.com', ('/document/',)),
    ('developers.weixin.qq.com', ('/doc/',)),
)
_CONTENT_FARM_HOSTS = frozenset({
    # Chinese SEO reprint, encyclopedia, Q&A, and beginner tutorial portals
    'csdn.net', 'cnblogs.com', 'jianshu.com', '51cto.com', 'jb51.net', 'iteye.com',
    'php.cn', 'runoob.com', 'w3cschool.cn', 'w3school.com.cn', 'biancheng.net',
    'yiibai.com', 'cainiaojc.com', 'baike.baidu.com', 'zhidao.baidu.com',
    'jingyan.baidu.com', 'wenku.baidu.com', 'baijiahao.baidu.com', 'baike.sogou.com',
    'baike.so.com', 'wiki.mbalib.com', 'modb.pro',
    # English SEO tutorial / glossary mills
    'geeksforgeeks.org', 'tutorialspoint.com', 'w3schools.com', 'javatpoint.com',
    'guru99.com', 'techtarget.com', 'simplilearn.com', 'interviewbit.com',
})
_CONTENT_FARM_PATHS = (
    ('bbs.huaweicloud.com', ('/blogs/',)),
    ('developer.aliyun.com', ('/article/', '/ask/')),
    ('cloud.tencent.com', ('/developer/article/', '/developer/information/', '/developer/ask/')),
    ('pingcode.com', ('/baike/', '/blog/')),
    ('worktile.com', ('/kb/', '/tech/')),
    ('ones.cn', ('/blog/',)),
    ('ones.com', ('/blog/',)),
    ('jiandaoyun.com', ('/index/knowledge/',)),
    ('segmentfault.com', ('/q/',)),
    ('oschina.net', ('/question/',)),
    ('ibm.com', ('/topics/', '/think/topics/')),
    ('aws.amazon.com', ('/what-is/',)),
    ('cloudflare.com', ('/learning/',)),
    ('azure.microsoft.com', ('/resources/cloud-computing-dictionary/',)),
    ('atlassian.com', ('/agile/', '/git/tutorials/', '/devops/', '/continuous-delivery/')),
    ('educative.io', ('/answers/',)),
)
_GENERIC_MANUAL_TITLES = frozenset({
    '用户指南', '使用指南', '操作指南', '产品文档', '帮助文档', '快速入门', '入门指南',
    '开发指南', '配置指南', '部署指南', '管理指南', '参考指南', '产品介绍', '产品概述',
    '功能概述', '常见问题', '术语表', 'api参考', 'api文档', '文档中心', '帮助中心',
    '功能介绍', '版本说明', '更新日志',
    'user guide', 'developer guide', 'getting started', 'quick start', 'quickstart',
    'documentation', 'reference', 'api reference', 'faq', 'help center',
    'configuration', 'installation', 'manual', 'release notes', 'changelog',
})
_VENDOR_TITLE_SUFFIX_RE = re.compile(
    r'(?:\s*[-_|—–]\s*(?:华为云|阿里云|腾讯云|火山引擎|百度智能云|飞书开放平台|钉钉开放平台|'
    r'文档中心|帮助中心|官方文档|aws|amazon\s+web\s+services|microsoft\s+learn|'
    r'google\s+cloud|github\s+docs|documentation|docs))+$',
    re.I,
)
_SEO_GLOSSARY_TITLE_RE = re.compile(
    r'(?:^.{2,24}(?:是什么|是什么意思|有什么用|怎么理解)[？?，,：:、\s]*(?:$|主要|常见|如何|怎么|有哪些|一文|详解|全面|深度|概念|定义|作用|区别|原理|优缺点|流程|意义)'
    r'|^什么是[\u4e00-\u9fffA-Za-z0-9\s/·_-]{2,26}[？?]?$'
    r'|^如何(?:评估|衡量|做好|提升|管理|建立|搭建|优化).{2,24}(?:是否到位|效果|质量|效率|能力)?[：:？?].{0,28}(?:还能看哪些指标|有哪些指标|核心指标|关键指标|常见方法|核心要素|\d+个|\d+大|全面指南)'
    r'|(?:一文看懂|一文读懂|一文搞懂|史上最全|保姆级教程|手把手教你|从入门到精通|零基础入门|新手入门指南)'
    r'|^.{2,24}(?:的区别与联系|和.{2,16}有什么区别|的优缺点|概念详解|入门教程|使用教程|配置教程)[？?]?$'
    r'|^what\s+is\s+.{2,50}\?\s*(?:definition|a\s+complete\s+guide|complete\s+guide|guide|explained|benefits|examples|types|best\s+practices|overview|everything\s+you\s+need)'
    r'|^(?:top|best)\s+\d{1,2}\s+.{3,45}\s+(?:tools|platforms|software|tips|practices|metrics|alternatives)\b)',
    re.I,
)
_TROUBLESHOOTING_TITLE_RE = re.compile(
    r'(?:解决.{2,40}(?:无法使用|不能使用|报错|失败|不生效|找不到|打不开|无法选择|无法登录|无法连接|异常)(?:的问题)?'
    r'|(?:报错|异常|错误).{0,16}(?:解决办法|解决方案|完美解决|已解决|处理方法)'
    r'|(?:完美解决|亲测有效|踩坑记录|避坑指南)'
    r'|^(?:how\s+to\s+fix|solved:|fix:)\s+.{2,60}(?:error|not\s+working|issue|cannot|unable\s+to|failed))',
    re.I,
)
_MIXED_UGC_HOSTS = frozenset({
    'zhihu.com', 'zhuanlan.zhihu.com', 'juejin.cn', 'mp.weixin.qq.com',
    'segmentfault.com', 'oschina.net', 'toutiao.com', 'sohu.com', '163.com',
})
_DOC_LIKE_PATH_RE = re.compile(
    r'/(?:docs?|manual|usermanual|user-guide|guide|help|hc|kb|baike|faq|reference|support)(?:/|$)',
    re.I,
)
_DOC_EXEMPT_HOSTS = frozenset({
    'arxiv.org', 'github.com', 'github.blog', 'huggingface.co', 'wikipedia.org',
    'news.ycombinator.com', 'lobste.rs', 'reddit.com', 'x.com', 'twitter.com',
})
_BARE_CJK_MENU_TITLE_RE = re.compile(r'^[\u4e00-\u9fff]{2,6}$')


def explicit_howto_request(request):
    """True only when the user explicitly asks for troubleshooting, config flags, or product docs."""
    if not isinstance(request, dict):
        return False
    message = request.get('userMessage')
    return isinstance(message, str) and bool(_EXPLICIT_HOWTO_RE.search(message))


def _host_matches(host, domains):
    return any(host == d or host.endswith('.' + d) for d in domains)


def low_quality_source_reason(item):
    """Return a non-empty reason code for unambiguous low-value unsolicited sources, else ''.

    Targets only structural low-signal categories (cloud console user manuals, pure SEO/reprint
    portals, bare manual titles, SEO glossary Q&A templates, and single-error fix notes) so
    legitimate engineering blogs, papers, repositories, and mixed-quality platforms avoid false positives.
    """
    if not isinstance(item, dict):
        return ''
    url = str(item.get('url') or '').strip()
    title = re.sub(r'\s+', ' ', str(item.get('title') or '').strip())
    host, path = '', ''
    if url:
        try:
            parsed = urlsplit(url)
            host = (parsed.hostname or '').lower().removeprefix('www.')
            path = (parsed.path or '').lower()
        except ValueError:
            host, path = '', ''
    if host:
        if _host_matches(host, _VENDOR_MANUAL_HOSTS):
            return 'vendor_manual'
        for domain, prefixes in _VENDOR_MANUAL_PATHS:
            if (host == domain or host.endswith('.' + domain)) and any(path.startswith(p) for p in prefixes):
                return 'vendor_manual'
        if _host_matches(host, _CONTENT_FARM_HOSTS):
            return 'content_farm_host'
        for domain, prefixes in _CONTENT_FARM_PATHS:
            if (host == domain or host.endswith('.' + domain)) and any(path.startswith(p) for p in prefixes):
                return 'content_farm_host'
    if title:
        stripped = _VENDOR_TITLE_SUFFIX_RE.sub('', title).strip().lower()
        if stripped in _GENERIC_MANUAL_TITLES:
            return 'generic_manual_title'
        if _SEO_GLOSSARY_TITLE_RE.search(title):
            return 'seo_glossary_title'
        if _TROUBLESHOOTING_TITLE_RE.search(title):
            return 'trivial_troubleshooting_title'
    return ''


def needs_live_quality_verification(item):
    """True for gray-zone search snippets that should fetch live page text and run independent screening.

    Never blocks the source; instead prevents a low-effort search worker from self-approving thin
    snippets from unknown vendor doc paths, bare 2-6 CJK character menu titles,
    or mixed-quality UGC portals without inspecting the real page.
    """
    if not isinstance(item, dict) or item.get('evidenceType') != 'search-snippet':
        return False
    url = str(item.get('url') or '').strip()
    title = re.sub(r'\s+', ' ', str(item.get('title') or '').strip())
    host, path = '', ''
    if url:
        try:
            parsed = urlsplit(url)
            host = (parsed.hostname or '').lower().removeprefix('www.')
            path = (parsed.path or '').lower()
        except ValueError:
            host, path = '', ''
    if host and _host_matches(host, _DOC_EXEMPT_HOSTS):
        return False
    if host and _host_matches(host, _MIXED_UGC_HOSTS):
        return True
    if path and _DOC_LIKE_PATH_RE.search(path):
        return True
    stripped = _VENDOR_TITLE_SUFFIX_RE.sub('', title).strip()
    if stripped and _BARE_CJK_MENU_TITLE_RE.fullmatch(stripped):
        return True
    return False



