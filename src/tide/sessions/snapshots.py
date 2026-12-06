"""What of each session the models see: rule-weighted excerpts of the whole session.

Only math and re: the module is also sent verbatim inside the remote reader program.
"""
import math
import re


_SHORT_TECH_TOKENS = frozenset((
    'ai', 'ml', 'rl', 'kv', 'go', 'os', 'db', 'ui', 'ux', 'ci', 'cd',
    'js', 'ts', 'io', 'vm', '3d', '4o', 'pr', 'qa', 'ir', 'gc', 'vr', 'ar',
))
_CJK_RUN = re.compile(r'[\u4e00-\u9fff]{2,}')
_ASCII_WORD = re.compile(r'[a-z][a-z0-9_+-]{2,}')
_ASCII_SHORT = re.compile(r'(?<![a-z0-9])[a-z0-9]{2}(?![a-z0-9])')
_ASCII_NUM = re.compile(r'(?<![a-z0-9_-])\d+(?![a-z0-9_-])')
_LEXICAL_STOP = frozenset(('the', 'and', 'for', 'with', 'from', 'that', 'this', 'into', 'how', 'are', 'was', 'what', 'its'))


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


# The flat per-session budget of 0.6.49/0.6.50; the fallback selection still defaults to it.
SNAPSHOT_BUDGET = 8000
# The widest excerpt kept per session (source snapshots, the remote transfer) and the
# most one session can be given for profiling: 2.25x the old flat budget.
SOURCE_BUDGET = 18000
# Profiling budget for all sessions of one batch that need (re-)profiling, split by value;
# a session whose excerpt needs at least this much is never cut below PROFILE_FLOOR.
PROFILE_TOTAL = 54000
PROFILE_FLOOR = 2000
# A card writer sees a smaller re-selection of the same snapshot; its quotes stay
# exact slices of the snapshot, so they validate against it unchanged.
CARD_SNAPSHOT_BUDGET = 4000
# Assistant text may take at most this share of the budget; user text dominates.
ASSISTANT_SHARE = .35
# Omission markers are messages with this role: never user or assistant text, so no
# quote can validate against them.
NOTE_ROLE = 'note'
# A skipped run between two kept messages gets a marker from this many user turns or
# this many messages (a few narration messages inside one turn are dropped silently).
MARKER_TURNS, MARKER_MESSAGES = 2, 8
# Codex wraps annotations and attachments around the user's own words.
_REQUEST_MARK = re.compile(r'^##\s*My request:[ \t]*\n?', re.M)
_MARKERS = re.compile(r'为什么|为何|怎么|如何|是不是|是否|能不能|可不可以|要不要|应该|应当|我觉得|我认为|我理解|我想|我希望|我的目的|'
                      r'其实|但是|不过|因为|所以|区别|差异|比较|原理|本质|意味着|不需要|而不是|\?|？|'
                      r'\b(?:why|how|should|i think|i want|i mean|because|instead|whether|what if)\b', re.I)
# Disagreement and corrections, direction changes, decisions and trade-offs, goals.
_PUSHBACK = re.compile(r'不对|不是这样|不是这个|不是我要|错了|搞错|不行|不要|别(?:再|用|改|加|动|删|搞|去|做|写|管|急|这样)|没必要|并不|反而|'
                       r'太笨|太差|还是不|还是太|不满意|不够好|没达到|没解决|没用|'
                       r'\b(?:wrong|incorrect|not what i|that\'s not|don\'t|do not|stop|actually|still (?:not|broken|wrong|fails?))\b|(?:^|[\s,.])no[,.!，。]', re.I)
_CHANGE = re.compile(r'改成|换成|改为|改用|换个|换一|重新|算了|先不|不做了|转而|还是用|'
                     r'\b(?:instead of|rather than|switch to|change to|let\'s|pivot|start over)\b', re.I)
_DECIDE = re.compile(r'决定|选择|取舍|权衡|方案|优先|就用|定了|利弊|代价|折中|'
                     r'\b(?:trade-?offs?|decide|choose|option|pros|cons|versus)\b', re.I)
_GOAL = re.compile(r'我想|我要|我希望|目标|目的|需求|帮我|想要|打算|\b(?:i want|i need|goal|help me|we need|i\'d like)\b', re.I)
_CODE_LINE = re.compile(r'^\s*(?:[{}\[\]()<>;|]|[\w.\[\]]+\s*[-+*/]?=\s*\S|def |class |import |from \S+ import |const |let |var |function |return |'
                        r'if \(|for \(|#include|\$ |>>> |at [\w.$<>]+\(|File ".*", line \d+|\w+(?:Error|Exception)\b|Traceback|'
                        r'\[?\d{4}-\d{2}-\d{2}[ T]\d|\d{2}:\d{2}:\d{2}|(?:INFO|WARN|WARNING|ERROR|DEBUG|TRACE|FATAL)\b|"[\w-]+"\s*:)')
_LINKS = re.compile(r'\[[^\]\n]*\]\([^)\n]*\)|<image [^>\n]*>|https?://\S+|(?:~|\.{0,2})/[\w./-]+|`[^`\n]*`')
_FENCE = re.compile(r'```.*?(?:```|$)', re.S)
_SENTENCE = re.compile(r'[^。！？!?\n]+[。！？!?\n]*')
_LIST_LINE = re.compile(r'^\s*(?:[-*•·]\s|\d{1,2}[.)、]\s?|#{1,4}\s|[一二三四五六七八九十]{1,3}[、.]|\|)', re.M)
# What an omitted run was about: frequent error names, file names and commands.
_ERROR_WORD = re.compile(r'error|failed|failure|exception|traceback|panic|timeout|timed out|not found|报错|失败|错误|异常|超时', re.I)
_TOPIC = re.compile(r'\b[A-Z][A-Za-z]{2,30}(?:Error|Exception)\b|\berror TS\d{3,5}\b|'
                    r'\b[\w-]{1,40}\.(?:py|ts|tsx|js|jsx|mjs|go|rs|java|kt|swift|c|cc|cpp|h|rb|php|sh|json|ya?ml|toml|md|css|html|sql|vue)\b|'
                    r'\b(?:npm|pnpm|yarn|npx|pytest|pip|uv|cargo|make|docker|kubectl|git|gradle|mvn|bazel|go)'
                    r' (?:run [\w:-]{1,20}|test|build|install|push|pull|commit|merge|rebase|apply|up)\b')
_ACK_CHARS = 6
# Text a harness records as a user turn although the user never wrote it: Cursor's
# subagent-completion and resume prompts (inside <user_query>), Codex subagent and task
# notifications, app events and command output, Claude Code's interruption marker.
_NOTICE_PHRASE = re.compile(r'\s*(?:Perform any necessary follow-up actions in response to the subagent completion above'
                            r'|Briefly inform the user about the task result and perform any follow-up actions'
                            r'|The beginning of the above subagent result is already visible to the user'
                            r'|Your previous response was interrupted\. Continue from where you left off'
                            r'|\[Request interrupted by user[^\]\n]{0,40}\]\s*$)')
_NOTICE_TAG = re.compile(r'\s*<(subagent_notification|task-notification|realtime_delegation|external_codex_apps_open_page'
                         r'|local-command-stdout|local-command-stderr|bash-stdout|bash-stderr)(?:\s[^>]*)?>')


def strip_notice(text):
    """The user's own words left once leading harness notices are removed; '' when it is all notice."""
    if not isinstance(text, str):
        return text
    rest = text
    for _ in range(8):
        if _NOTICE_PHRASE.match(rest):
            return ''
        tag = _NOTICE_TAG.match(rest)
        if not tag:
            break
        end = rest.find('</'+tag[1]+'>', tag.end())
        if end < 0:
            return ''
        rest = rest[end+len(tag[1])+3:].lstrip()
    return rest


def is_notice(text):
    """A 'user' message that is wholly harness text."""
    return isinstance(text, str) and bool(text.strip()) and not strip_notice(text)


def _request_span(text):
    """The user's own words inside a Codex wrapper; the whole text otherwise."""
    marks = list(_REQUEST_MARK.finditer(text))
    return (marks[-1].end(), len(text)) if marks else (0, len(text))


def _symbol_dense(line):
    """Minified JSON or code on one line; a long prose paragraph with a few brackets is not."""
    symbols = sum(line.count(c) for c in '{}()[];=<>"')
    return symbols >= 4 and symbols > .06*len(line.strip())


def _prose(text):
    """(natural-language characters, share of the rest that is pasted code, logs or JSON).

    Links, paths and inline code are neither prose nor paste.
    """
    text = _LINKS.sub(' ', text)
    body = _FENCE.sub('\n', text)
    lines = [line for line in body.splitlines() if not _CODE_LINE.match(line) and not _symbol_dense(line)]
    kept = '\n'.join(lines)
    prose = len(re.findall(r'[\u4e00-\u9fff]', kept)) + sum(len(w) for w in re.findall(r'[A-Za-z]{2,}', kept))
    total = len(re.sub(r'\s', '', text))
    return prose, (1-len(re.sub(r'\s', '', kept))/total if total else 0)


def _signals(core):
    """Capped counts of thinking signals in the user's own words."""
    return (min(3, len(_MARKERS.findall(core))), min(2, len(_PUSHBACK.findall(core))),
            min(2, len(_CHANGE.findall(core))), min(2, len(_DECIDE.findall(core))), min(1, len(_GOAL.findall(core))))


def substance(text):
    """How much a user message says in the user's own words; 0 for acks and pure pastes.

    Questions and judgements count, disagreement and corrections most, then direction
    changes, decisions and trade-offs, and stated goals.
    """
    start, end = _request_span(text)
    core = text[start:end]
    prose, pasted = _prose(core)
    if prose < _ACK_CHARS:
        return 0.0
    marker, pushback, change, decide, goal = _signals(core)
    return max(0.0, math.log1p(min(prose, 600)) + .8*marker + 1.2*pushback + .8*change + .6*decide + .4*goal - 3*pasted)


def reacts(text):
    """The user pushes back, changes direction, decides or judges: what came before mattered."""
    core = text[slice(*_request_span(text))]
    return _prose(core)[0] >= _ACK_CHARS and any(_signals(core)[:4])


def user_chars(messages, recommendation=False):
    """Natural-language characters the user wrote; a recommendation's handoff opening is not theirs."""
    users = [m['text'] for m in messages if isinstance(m, dict) and m.get('role') == 'user'
             and isinstance(m.get('text'), str) and not is_notice(m['text'])]
    return sum(_prose(text[slice(*_request_span(text))])[0] for text in users[1 if recommendation else 0:])


def _centred(text, start, end, cap):
    """(start, end) of at most cap characters around the most substantive sentence of text[start:end]."""
    if end-start <= cap:
        return start, end
    sentences = [(m.start()+start, m.end()+start) for m in _SENTENCE.finditer(text[start:end])] or [(start, end)]
    best = max(sentences, key=lambda s: (_prose(text[s[0]:s[1]])[0] > 0, len(_MARKERS.findall(text[s[0]:s[1]])),
                                         min(80, _prose(text[s[0]:s[1]])[0]), -s[0]))
    at = max(start, min(best[0]-max(0, cap-(best[1]-best[0]))//2, end-cap))
    at = next((s for s, _ in sentences if at <= s <= best[0]), at)
    return at, min(end, at+cap)


def _head_window(text, cap, at=0):
    if len(text)-at <= cap:
        return at, len(text)
    cut = max(text.rfind(p, at, at+cap) for p in '。！？.!?\n')
    return at, cut+1 if cut >= at+cap//2 else at+cap


def _blocks(text, start, end):
    """Maximal runs of prose lines in text[start:end]: code fences, code, log and JSON lines split them."""
    blocks, fence, at, run = [], False, start, None
    for line in text[start:end].splitlines(True):
        body = line.strip()
        toggles = body.startswith('```')
        code = fence or toggles or bool(_CODE_LINE.match(line)) or _symbol_dense(line)
        if toggles:
            fence = not fence
        if code:
            run = None
        elif body:
            if run is None:
                run = [at, at+len(line.rstrip())]
                blocks.append(run)
            run[1] = at+len(line.rstrip())
        at += len(line)
    return [(a, b) for a, b in blocks if _prose(text[a:b])[0] > 0]


def _user_window(text, cap):
    """The user's words around their most substantive part; pasted code and logs are left out."""
    start, end = _request_span(text)
    if end-start <= cap and (end-start < 400 or _prose(text[start:end])[1] < .3):
        return start, end
    blocks = _blocks(text, start, end)
    if not blocks:
        return _centred(text, start, end, cap)
    score = lambda b: (sum(_signals(text[b[0]:b[1]])), min(400, _prose(text[b[0]:b[1]])[0]), -b[0])
    i = blocks.index(max(blocks, key=score))
    a, b = blocks[i]
    left, right = i-1, i+1
    # Neighbouring prose joins when little pasted text lies between.
    while True:
        if right < len(blocks) and blocks[right][1]-a <= cap and blocks[right][0]-b <= 200:
            b, right = blocks[right][1], right+1
        elif left >= 0 and b-blocks[left][0] <= cap and a-blocks[left][1] <= 200:
            a, left = blocks[left][0], left-1
        else:
            break
    return _centred(text, a, b, cap)


def _assistant_window(text, cap):
    """The head of a reply, starting at its first prose line rather than a code block."""
    blocks = _blocks(text, 0, min(len(text), 4000))
    return _head_window(text, cap, blocks[0][0] if blocks and blocks[0][0] < len(text)//2 else 0)


def _structured(text):
    """A plan, comparison or report: long, with lists, numbered steps, headings or a table."""
    return len(text) >= 300 and len(_LIST_LINE.findall(text[:6000])) >= 3


def _meta(value):
    """An omission record carried on a message (from a wider excerpt or the remote reader); untrusted."""
    if not isinstance(value, dict):
        return None
    count = lambda k: min(10**6, value[k]) if isinstance(value.get(k), int) and not isinstance(value.get(k), bool) and value[k] > 0 else 0
    topics = value.get('topics') if isinstance(value.get('topics'), dict) else {}
    out = {k: count(k) for k in ('messages', 'turns', 'debug', 'acks', 'paste')}
    out['topics'] = {t: min(10**6, c) for t, c in list(topics.items())[:8]
                     if isinstance(t, str) and 0 < len(t) <= 60 and _TOPIC.fullmatch(t) and isinstance(c, int) and not isinstance(c, bool) and c > 0}
    return out if out['messages'] else None


def _omission(messages, dropped, metas):
    """Counts, kind signals and frequent topics of a run of skipped messages."""
    out = {'messages': 0, 'turns': 0, 'debug': 0, 'acks': 0, 'paste': 0, 'topics': {}}
    for meta in metas:
        for k in ('messages', 'turns', 'debug', 'acks', 'paste'):
            out[k] += meta[k]
        for t, c in meta['topics'].items():
            out['topics'][t] = out['topics'].get(t, 0)+c
    for i in dropped:
        text = messages[i]['text'][:20000]
        out['messages'] += 1
        out['debug'] += bool(_ERROR_WORD.search(text))
        if messages[i]['role'] == 'user':
            out['turns'] += 1
            prose, pasted = _prose(text[slice(*_request_span(text))])
            out['acks'] += prose < 20 and pasted < .3
            out['paste'] += pasted >= .5
        for t in dict.fromkeys(m.group(0) for m in _TOPIC.finditer(text)):
            out['topics'][t] = out['topics'].get(t, 0)+1
    out['topics'] = dict(sorted(out['topics'].items(), key=lambda kv: (-kv[1], kv[0]))[:5])
    return out


def _marker(gap, chinese):
    """A one-line, clearly system-inserted note for an omitted run."""
    n, turns = gap['messages'], gap['turns']
    kind = ('debug' if gap['debug'] >= max(2, .3*n) else 'acks' if turns and gap['acks'] >= .6*turns
            else 'paste' if turns and gap['paste'] >= .5*turns else 'narration' if not turns else '')
    topics = [t for t, c in gap['topics'].items() if c >= 2][:3]
    if chinese:
        head = f'此处略去 {turns} 轮对话（{n} 条消息）' if turns else f'此处略去 {n} 条助手消息'
        kinds = {'debug': '，主要在排查报错', 'acks': '，用户多为简短确认', 'paste': '，多为粘贴的代码或日志', 'narration': '，多为执行过程说明'}
        return f"[系统插入，非原文] {head}{kinds.get(kind, '')}{'；常见：'+'、'.join(topics) if topics else ''}。"
    head = f'{turns} turns ({n} messages) omitted here' if turns else f'{n} assistant messages omitted here'
    kinds = {'debug': ', mostly debugging errors', 'acks': ', mostly short acknowledgements',
             'paste': ', mostly pasted code or logs', 'narration': ', mostly progress narration'}
    return f"[system note, not transcript] {head}{kinds.get(kind, '')}{'; frequent: '+', '.join(topics) if topics else ''}."


def _chinese(messages):
    """Whether the user writes mostly Chinese, judged on their prose (pasted code and logs left out)."""
    text = _FENCE.sub('\n', _LINKS.sub(' ', '\n'.join(m['text'][:4000] for m in messages if m['role'] == 'user')[:40000]))
    text = '\n'.join(line for line in text.splitlines() if not _CODE_LINE.match(line) and not _symbol_dense(line))
    return len(re.findall(r'[\u4e00-\u9fff]', text)) >= len(re.findall(r'[A-Za-z]{2,}', text))


def _choose(messages, recommendation, budget, since):
    """{message index: (start, end)} under the tiers: kept verbatim, context, dropped."""
    n = len(messages)
    user_cap, assistant_cap, plan_cap = max(850, min(2400, budget//6)), max(200, min(400, budget//25)), max(400, min(1200, budget//12))
    users = [i for i, m in enumerate(messages) if m['role'] == 'user']
    windows, used = {}, [0, 0]
    # Assistant text stays below the user text taken so far; a floor keeps context
    # for sessions whose user side is a single line.
    assistant_limit = lambda: min(budget*ASSISTANT_SHARE, max(used[0], budget*.15))
    def add(i, window, force=False):
        if i in windows or i < 0 or window[1] <= window[0]:
            return True
        size, assistant = window[1]-window[0], messages[i]['role'] == 'assistant'
        if not force and (sum(used)+size > budget or (assistant and used[1]+size > assistant_limit())):
            return False
        windows[i] = window
        used[assistant] += size
        return True
    def context(i):
        # The reply a user reacts to (pushback, a decision, a judgement) is a decision
        # point: a plan or report there gets a long view; otherwise a short lead-in.
        if i > 0 and i in windows and messages[i-1]['role'] == 'assistant':
            prior, size = messages[i-1]['text'], windows[i][1]-windows[i][0]
            reaction = reacts(messages[i]['text'])
            cap = plan_cap if reaction and _structured(prior) else assistant_cap if reaction else min(assistant_cap, max(160, 2*size))
            add(i-1, _assistant_window(prior, cap))
    if not users:
        for i in range(n-1, max(-1, n-5), -1):
            add(i, _assistant_window(messages[i]['text'], assistant_cap))
        return windows
    opening, latest = users[0], users[-1]
    add(opening, _head_window(messages[opening]['text'], min(400, user_cap)) if recommendation
        else _user_window(messages[opening]['text'], user_cap), force=True)
    if messages[-1]['role'] == 'assistant':
        # The reply the session ended on says what was settled; it gets a longer view.
        last = messages[-1]['text']
        add(n-1, _assistant_window(last, plan_cap if _structured(last) else 2*assistant_cap), force=True)
    add(latest, _user_window(messages[latest]['text'], user_cap), force=True)
    context(latest)
    # Later turns weigh a little more; what the session added since its last profile more.
    scores = {i: substance(messages[i]['text'])*(1+.25*i/n)*(1.5 if since is not None and i >= since else 1)
              for i in users if i != opening or not recommendation}
    pending = [i for i in users if i not in windows and scores.get(i, 0) > 0]
    words = {i: tokens(messages[i]['text'][:6000]) for i in scores}
    seen = {normalized(messages[i]['text'][:6000]) for i in windows if i in scores}
    # Repeating what an already chosen turn said adds little: rank = score x (1 - overlap)^2,
    # and a near-duplicate is skipped.
    overlap = dict.fromkeys(pending, 0.0)
    def chose(c):
        for i in pending:
            overlap[i] = max(overlap[i], len(words[i] & words[c])/max(1, len(words[i] | words[c])))
    for c in windows:
        if c in scores:
            chose(c)
    while pending:
        best = max(pending, key=lambda i: (scores[i]*(1-overlap[i])**2, i))
        pending.remove(best)
        text = normalized(messages[best]['text'][:6000])
        if overlap[best] >= .75 or text in seen or not add(best, _user_window(messages[best]['text'], user_cap)):
            continue
        seen.add(text)
        chose(best)
        context(best)
    # Budget left goes to the most recent replies that end a turn; progress narration
    # between tool calls (an assistant message followed by another) does not.
    for i in range(n-1, -1, -1):
        if messages[i]['role'] == 'assistant' and (i == n-1 or messages[i+1]['role'] == 'user'):
            add(i, _assistant_window(messages[i]['text'], assistant_cap))
    return windows


def _render(messages, windows, notes):
    """Chronological excerpts; skipped runs become notes (terminal views) or omittedBefore records (wide excerpts)."""
    chinese, out, previous = _chinese(messages), [], -1
    for i in sorted(windows):
        dropped = range(previous+1, i)
        metas = [m for m in (_meta(messages[j].get('omittedBefore')) for j in [*dropped, i]) if m]
        gap = _omission(messages, dropped, metas) if dropped or metas else None
        a, b = windows[i]
        item = {'role': messages[i]['role'], 'text': messages[i]['text'][a:b]}
        if gap and notes and (gap['turns'] >= MARKER_TURNS or gap['messages'] >= MARKER_MESSAGES):
            out.append({'role': NOTE_ROLE, 'text': _marker(gap, chinese)})
        elif gap and not notes:
            item['omittedBefore'] = gap
        out.append(item)
        previous = i
    return out


def snapshot_messages(messages, recommendation=False, budget=SNAPSHOT_BUDGET, since=None, notes=True):
    """Chronological excerpt of a session within budget characters.

    Kept verbatim, in priority order: the opening (the task statement, or the handoff
    for a recommendation, kept short and never ranked), the latest user turn and the
    reply the session ends on; then the user's most substantive turns (questions,
    judgements, pushback, direction changes, decisions) with the reply each one
    answers, long when it is a plan or report the user reacts to. Pasted code, logs
    and acks are dropped; a skipped run of 2+ user turns or 8+ messages becomes one note
    (role NOTE_ROLE) saying how many turns were omitted and what they were about, or,
    with notes=False, an omittedBefore record on the next kept message so a narrower
    re-selection can merge it. User turns at or after index `since` (new since the
    last profile) rank higher. Excerpts are exact slices; the selection is
    deterministic. Malformed input or any failure falls back to the 0.6.50 selection.
    """
    clean = [m for m in messages if isinstance(m, dict) and m.get('role') in ('user', 'assistant') and isinstance(m.get('text'), str)
             and not (m['role'] == 'user' and is_notice(m['text']))]
    try:
        budget = max(500, int(budget))
        since = since if isinstance(since, int) and not isinstance(since, bool) and 0 <= since < len(clean) else None
        windows = _choose(clean, recommendation, budget, since)
        out = _render(clean, windows, notes)
        extra = sum(len(m['text']) for m in out)-budget
        if notes and extra > 0 and any(m['role'] == NOTE_ROLE for m in out):
            # Markers take room too: select again inside what they leave.
            out = _render(clean, _choose(clean, recommendation, max(500, budget-extra), since), notes)
        return out
    except Exception:
        return legacy_snapshot(clean, recommendation, budget if isinstance(budget, int) else SNAPSHOT_BUDGET)


def excerpt(source, budget, since=None):
    """A terminal view of a source snapshot within budget: notes rendered, nothing padded."""
    messages = source.get('messages', [])
    if not isinstance(messages, list) or not all(isinstance(m, dict) and isinstance(m.get('text'), str) for m in messages):
        return source
    if sum(len(m['text']) for m in messages) <= budget and not any(m.get('omittedBefore') for m in messages):
        return source
    return {**source, 'messages': snapshot_messages(messages, source.get('origin') == 'recommendation', budget, since)}


def card_view(source, budget=CARD_SNAPSHOT_BUDGET):
    """The same snapshot re-selected within budget, for card-writer prompts."""
    if source.get('contextManaged'):
        return source
    return excerpt(source, budget)


def session_value(messages, recommendation=False, since=None, prior=None, age_days=None):
    """Relative worth of profiling budget for a session; rules only.

    The user's own words (log of natural-language characters), thinking signals in
    distinct user turns (pushback and direction changes count double, near-duplicates
    once), recency, the share that is new since the last profile, and the previous
    profile as a mild prior.
    """
    texts, chars, new, think, seen = [], 0, 0, 0.0, []
    for i, m in enumerate(messages):
        if not isinstance(m, dict) or m.get('role') != 'user' or not isinstance(m.get('text'), str) or is_notice(m['text']):
            continue
        texts.append((i, m['text']))
    for i, text in texts[1 if recommendation else 0:]:
        core = text[slice(*_request_span(text))]
        prose = _prose(core)[0]
        chars += prose
        new += prose if since is not None and i >= since else 0
        if prose < _ACK_CHARS:
            continue
        words = tokens(core[:6000])
        if any(len(words & w)/max(1, len(words | w)) >= .75 for w in seen):
            continue
        seen.append(words)
        marker, pushback, change, decide, _ = _signals(core)
        think += min(3, bool(marker)+2*bool(pushback)+2*bool(change)+bool(decide))
    volume = min(1.5, math.log1p(chars)/math.log1p(3000))
    thinking = min(1.5, math.sqrt(think)/3)
    recency = 1 if not isinstance(age_days, (int, float)) else max(.4, 1/(1+max(0, age_days)/14))
    novelty = 1 if since is None else .7+.6*(new/chars if chars else 0)
    mild = 1
    if isinstance(prior, dict):
        facts = prior.get('facts') if isinstance(prior.get('facts'), list) else []
        mild = 1.15 if prior.get('topicUse') == 'explore' else .85 if not any(isinstance(f, dict) and f.get('role') == 'user' for f in facts) else 1
    return round((.5+volume+thinking)*(.6+.4*recency)*novelty*mild, 4)


def allocate(demands, weights, total=PROFILE_TOTAL, floor=PROFILE_FLOOR, cap=SOURCE_BUDGET):
    """Split total characters by weight: nobody gets more than it needs (demand) or cap,
    and nobody who needs at least floor gets less, unless floors alone exceed total."""
    want = [max(0, min(int(d), cap)) for d in demands]
    if sum(want) <= total:
        return want
    out = [min(w, floor) for w in want]
    if sum(out) >= total:
        return [int(b*total/sum(out)) for b in out]
    left, active = total-sum(out), [i for i in range(len(want)) if want[i] > out[i]]
    weight = lambda i: max(1e-6, float(weights[i]))
    while active and left > 0:
        share = sum(weight(i) for i in active)
        full = [i for i in active if want[i]-out[i] <= left*weight(i)/share]
        if not full:
            for i in active:
                out[i] += int(left*weight(i)/share)
            break
        for i in full:
            left -= want[i]-out[i]
            out[i] = want[i]
        active = [i for i in active if i not in full]
    return out


def legacy_snapshot(messages, recommendation=False, budget=SNAPSHOT_BUDGET):
    """The 0.6.50 selection, kept verbatim as the fallback."""
    user_cap, assistant_cap = max(850, min(2000, budget//6)), max(200, min(400, budget//25))
    users = [i for i, m in enumerate(messages) if m['role'] == 'user']
    windows, used = {}, [0, 0]
    assistant_limit = lambda: min(budget*ASSISTANT_SHARE, max(used[0], budget*.15))
    window = lambda text: _centred(text, *_request_span(text), user_cap)
    def add(i, window, force=False):
        if i in windows or i < 0:
            return True
        size, assistant = window[1]-window[0], messages[i]['role'] == 'assistant'
        if not force and (sum(used)+size > budget or (assistant and used[1]+size > assistant_limit())):
            return False
        windows[i] = window
        used[assistant] += size
        return True
    def context(i):
        if i > 0 and messages[i-1]['role'] == 'assistant':
            size = windows[i][1]-windows[i][0]
            add(i-1, _head_window(messages[i-1]['text'], min(assistant_cap, max(160, 2*size))))
    def score(text):
        core = text[slice(*_request_span(text))]
        prose, pasted = _prose(core)
        return 0.0 if prose < 6 else max(0.0, math.log1p(min(prose, 600)) + .8*min(3, len(_MARKERS.findall(core))) - 3*pasted)
    if not users:
        for i in range(len(messages)-1, max(-1, len(messages)-5), -1):
            add(i, _head_window(messages[i]['text'], assistant_cap))
        return [{'role': messages[i]['role'], 'text': messages[i]['text'][a:b]} for i, (a, b) in sorted(windows.items())]
    opening, latest = users[0], users[-1]
    add(opening, _head_window(messages[opening]['text'], min(400, user_cap)) if recommendation
        else window(messages[opening]['text']), force=True)
    if messages[-1]['role'] == 'assistant':
        add(len(messages)-1, _head_window(messages[-1]['text'], 2*assistant_cap), force=True)
    add(latest, window(messages[latest]['text']), force=True)
    context(latest)
    scores = {i: score(messages[i]['text']) for i in users if i != opening or not recommendation}
    pending = [i for i in users if i not in windows and scores.get(i, 0) > 0]
    words = {i: tokens(messages[i]['text']) for i in scores}
    overlap = dict.fromkeys(pending, 0.0)
    def chose(c):
        for i in pending:
            overlap[i] = max(overlap[i], len(words[i] & words[c])/max(1, len(words[i] | words[c])))
    for c in windows:
        if c in scores:
            chose(c)
    while pending:
        best = max(pending, key=lambda i: (scores[i]*(1-overlap[i]), i))
        pending.remove(best)
        if scores[best]*(1-overlap[best]) <= 0 or not add(best, window(messages[best]['text'])):
            continue
        chose(best)
        context(best)
    for i in range(len(messages)-1, -1, -1):
        if messages[i]['role'] == 'assistant':
            add(i, _head_window(messages[i]['text'], assistant_cap))
    return [{'role': messages[i]['role'], 'text': messages[i]['text'][a:b]} for i, (a, b) in sorted(windows.items())]
