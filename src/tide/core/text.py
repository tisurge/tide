"""Pure text normalization, tokenization, and public HTTPS URL validation."""
import ipaddress
import re
from urllib.parse import urlsplit

_SHORT_TECH_TOKENS = frozenset((
    'ai', 'ml', 'rl', 'kv', 'go', 'os', 'db', 'ui', 'ux', 'ci', 'cd',
    'js', 'ts', 'io', 'vm', '3d', '4o', 'pr', 'qa', 'ir', 'gc', 'vr', 'ar',
))
_CJK_RUN = re.compile(r'[\u4e00-\u9fff]{2,}')
_ASCII_WORD = re.compile(r'[a-z][a-z0-9_+-]{2,}')
_ASCII_SHORT = re.compile(r'(?<![a-z0-9])[a-z0-9]{2}(?![a-z0-9])')
_ASCII_NUM = re.compile(r'(?<![a-z0-9_-])\d+(?![a-z0-9_-])')
_LEXICAL_STOP = frozenset((
    'the', 'and', 'for', 'with', 'from', 'that', 'this', 'into', 'how', 'are', 'was', 'what', 'its',
))


def normalized(text):
    return re.sub(r'\s+', '', str(text)).lower()


def _cjk_bigrams(text):
    out = set()
    for run in _CJK_RUN.findall(text):
        for i in range(len(run) - 1):
            out.add(run[i:i + 2])
    return out


def tokens(text):
    raw = str(text).lower()
    ascii_toks = set(_ASCII_WORD.findall(raw))
    ascii_toks.update(w for w in _ASCII_SHORT.findall(raw) if w in _SHORT_TECH_TOKENS)
    ascii_toks.update(_ASCII_NUM.findall(raw))
    return ascii_toks | _cjk_bigrams(normalized(raw))


def lexical_tokens(text):
    """Word-preserving English tokens and Chinese bigrams for local relevance."""
    raw = str(text).lower()
    ascii_toks = set(_ASCII_WORD.findall(raw)) - _LEXICAL_STOP
    ascii_toks.update(w for w in _ASCII_SHORT.findall(raw) if w in _SHORT_TECH_TOKENS)
    return ascii_toks | _cjk_bigrams(normalized(raw))


def similarity(a, b):
    x, y = tokens(a), tokens(b)
    return len(x & y) / max(1, len(x | y))


def public_url(value):
    if not isinstance(value, str) or len(value) > 2000:
        return False
    try:
        u = urlsplit(value)
        host = (u.hostname or '').lower().rstrip('.')
        if u.scheme != 'https' or u.username or u.password or u.port not in (None, 443):
            return False
        if '.' not in host or host.endswith(('.local', '.localhost', '.internal', '.test')):
            return False
        try:
            return ipaddress.ip_address(host).is_global
        except ValueError:
            return True
    except ValueError:
        return False
