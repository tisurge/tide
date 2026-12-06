"""Public feed catalog and material eligibility rules, independent of collectors."""
import re
from urllib.parse import urlsplit

ZH_FEEDS = [
    ('36kr', '36氪', 'AI 与科技', 'https://www.36kr.com/feed-article'),
    ('geekpark', '极客公园', 'AI 与科技', 'https://www.geekpark.net/rss'),
    ('qbitai', '量子位', 'AI 与科技', 'https://www.qbitai.com/feed'),
    ('infoq-zh', 'InfoQ 中文', 'AI 与科技', 'https://www.infoq.cn/feed'),
    ('tmtpost', '钛媒体', 'AI 与科技', 'https://www.tmtpost.com/rss'),
    ('huxiu', '虎嗅', 'AI 与科技', 'https://rss.huxiu.com/'),
    ('ifanr', '爱范儿', 'AI 与科技', 'https://www.ifanr.com/feed'),
    ('jiqizhixin', '机器之心', 'AI 与科技', 'https://wechat2rss.bestblogs.dev/feed/8d97af31b0de9e48da74558af128a4673d78c9a3.xml'),
    ('sspai', '少数派', 'AI 与科技', 'https://sspai.com/feed'),
    ('qq-tech', '腾讯科技', 'AI 与科技', 'https://wechat2rss.bestblogs.dev/feed/a81bdfcbb9eefe870d285e81510ffa1af26e4520.xml'),
    ('inside', 'INSIDE', 'AI 与科技', 'https://www.inside.com.tw/feed/rss'),
    ('technews-ai', '科技新报 · AI 栏目', 'AI 与科技', 'https://technews.tw/category/ai/feed/'),
    ('ithome-tw', 'iThome 台湾', 'AI 与科技', 'https://www.ithome.com.tw/rss'),
    ('ithome-cn', 'IT之家', 'AI 与科技', 'https://www.ithome.com/rss/'),
    ('msra', '微软亚洲研究院（中文）', 'AI 与科技', 'https://www.microsoft.com/en-us/research/lab/microsoft-research-asia-zh-cn/feed/'),
    ('latepost', '晚点 LatePost', 'AI 与科技', 'https://wechat2rss.bestblogs.dev/feed/c442206ec9957f3c52f2f40300ca532079538b31.xml'),
    ('jazzyear', '甲子光年', 'AI 与科技', 'https://wechat2rss.bestblogs.dev/feed/1c4008936645d5c17239d99bba91522cf2bdfa26.xml'),
    ('zhidx', '智东西', 'AI 与科技', 'https://wechat2rss.bestblogs.dev/feed/cfd52b4245ca6119b2fda4ef934832c689028927.xml'),
    ('founder-park', 'Founder Park', 'AI 与科技', 'https://wechat2rss.bestblogs.dev/feed/f940695505f2be1399d23cc98182297cadf6f90d.xml'),
]

EN_FEEDS = [
    ('ars', 'Ars Technica AI', 'AI & research', 'https://arstechnica.com/ai/feed/'),
    ('mit-tech-review', 'MIT Technology Review AI', 'AI & research', 'https://www.technologyreview.com/topic/artificial-intelligence/feed'),
    ('the-decoder', 'The Decoder', 'AI & research', 'https://the-decoder.com/feed/'),
    ('the-verge', 'The Verge AI', 'AI & research', 'https://www.theverge.com/rss/ai-artificial-intelligence/index.xml'),
    ('wired', 'WIRED AI', 'AI & research', 'https://www.wired.com/feed/tag/ai/latest/rss'),
    ('quanta', 'Quanta Magazine', 'AI & research', 'https://www.quantamagazine.org/computer-science/feed/'),
    ('the-conversation', 'The Conversation AI', 'AI & research', 'https://theconversation.com/global/topics/artificial-intelligence-ai-90/articles.atom'),
    ('ieee-spectrum', 'IEEE Spectrum', 'Engineering & hardware', 'https://spectrum.ieee.org/feeds/feed.rss'),
    ('the-register', 'The Register', 'Engineering & hardware', 'https://www.theregister.com/headlines.atom'),
    ('the-new-stack', 'The New Stack', 'Engineering & hardware', 'https://thenewstack.io/feed/'),
    ('infoq', 'InfoQ', 'Engineering & hardware', 'https://feed.infoq.com/'),
    ('ee-times', 'EE Times', 'Engineering & hardware', 'https://www.eetimes.com/feed/'),
    ('techspot', 'TechSpot', 'Engineering & hardware', 'https://www.techspot.com/backend.xml'),
    ('techcrunch', 'TechCrunch AI', 'Technology & industry', 'https://techcrunch.com/category/artificial-intelligence/feed/'),
    ('ft-tech', 'Financial Times Technology', 'Technology & industry', 'https://www.ft.com/technology?format=rss'),
    ('guardian-ai', 'Guardian AI', 'Technology & industry', 'https://www.theguardian.com/technology/artificialintelligenceai/rss'),
    ('scmp-tech', 'SCMP Tech', 'Technology & industry', 'https://www.scmp.com/rss/36/feed'),
    ('404-media', '404 Media', 'Technology & industry', 'https://www.404media.co/rss/'),
    ('bbc-tech', 'BBC Technology', 'Technology & industry', 'https://feeds.bbci.co.uk/news/technology/rss.xml'),
    ('nyt-tech', 'NYT Technology', 'Technology & industry', 'https://rss.nytimes.com/services/xml/rss/nyt/Technology.xml'),
    ('computerworld', 'Computerworld', 'Technology & industry', 'https://www.computerworld.com/feed/'),
]

FEEDS = ZH_FEEDS + EN_FEEDS
EDITORIAL_IDS = frozenset(feed[0] for feed in FEEDS)
CATALOG_VERSION = 10
# Old stored materials can still carry these scopes.
CONNECTION_FEEDS = frozenset('simonw ronacher fowler cloudflare openai deepmind google-research hf-blog apple-ml interconnects'.split())
TITLE_ONLY_FEEDS = frozenset(('hf-blog',))


def editorial_feeds(language):
    return ZH_FEEDS if language == 'zh-CN' else EN_FEEDS

WORK_CATEGORIES = re.compile(r'cs\.|stat\.ML$|eess\.|math\.IT$')

WORK_AREAS = re.compile(r'人工智能|机器学习|深度学习|大模型|语言模型|神经网络|计算机|软件|编程|智能体|'
                        r'\bai\b|artificial intelligence|machine learning|deep learning|neural network|language model|\bllms?\b|software|comput', re.I)

def feed_limit(feed):
    # Per-feed caps keep the pool bounded as the catalog grows; screening has its own per-batch cap.
    return 6 if feed[0].startswith('arxiv') else 8 if feed[0].startswith('site-') else 10 if feed_scope(feed) else 12

def feed_scope(feed):
    """True for connection-only feeds: catalog specialists and discovered sites classified as technical."""
    return feed[0] in CONNECTION_FEEDS or (len(feed) > 4 and feed[4] == 'connection')

def connection_only(item):
    """Specialist-feed and keyword-search material may anchor connections, never free exploration."""
    return item.get('scope') == 'connection'

def has_external_link(item):
    """A publisher URL from supplied evidence, never an invented link on a seed."""
    try:
        url = urlsplit(item.get('url', ''))
        return not item.get('seed') and url.scheme in ('http', 'https') and bool(url.hostname)
    except (ValueError, TypeError):
        return False

def is_research(item):
    host = (urlsplit(item.get('url', '')).hostname or '').lower()
    content = item.get('content') if isinstance(item.get('content'),dict) else {}
    return content.get('kind') == 'research' or item.get('kind') == 'research' or 'arxiv' in item.get('source', '').lower() or host == 'arxiv.org' or host.endswith('.arxiv.org')

def cross_disciplinary(item, work_areas=()):
    """A paper from a field outside the user's work: its arXiv categories carry no cs.* or AI field,
    and neither its screened area/topic nor the user's own work areas say otherwise."""
    field, categories = item.get('field'), item.get('categories') or []
    if not isinstance(field, str) or not field or not isinstance(categories, list):
        return False
    if any(WORK_CATEGORIES.match(str(c)) for c in [field, *categories]):
        return False
    content = item.get('content') if isinstance(item.get('content'), dict) else {}
    described = ' '.join(str(content.get(k, '')) for k in ('area', 'topic')).lower()
    if WORK_AREAS.search(described) or WORK_AREAS.search(str(item.get('title', ''))):
        return False
    return not any(len(a) >= 2 and a.lower() in described for a in work_areas)
