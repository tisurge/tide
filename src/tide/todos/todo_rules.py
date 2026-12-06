"""Todo identity, state policy, deferral and local presentation; no generation or store."""
import math
import re
import uuid
from datetime import datetime
from tide.core.feed_request import cache_scope

REFRESH_SECONDS = 300

FRESH_SECONDS = 86400

MAX_ACTIVE_AGE_SECONDS = 21*86400

IN_PROGRESS_MAX_AGE_SECONDS = 5*86400

IN_PROGRESS_SESSION_ADVANCE_SECONDS = 2*3600

REPEAT_SECONDS = 7*86400

TODO_PACE_SECONDS = 6*3600

TODO_PACE_BATCHES = 2

TERMINAL = ('done', 'cancelled', 'superseded')

STATUSES = ('open', 'in_progress', 'waiting', 'snoozed', *TERMINAL)

_STANDING_RULE_RE = re.compile(
    r'(?:今后|以后|往后|此后|后续)(?:每次|每当|只要|凡是|所有|发布|改动|提交|做|遇到|.{0,10}时)'
    r'|每次.{0,18}(?:后都|时都|都要|均需|自动)'
    r'|无需再次提醒|以后不用再问|长期规则'
    r'|\b(?:from now on|going forward|for all future)\b'
    r'|\bevery time (?:you|we|i)\b'
    r'|\bwhenever\b.{0,40}\balways\b',
    re.I,
)

_EMPTY_NEXT_STEP_RE = re.compile(
    r'^(?:无明确后续步骤|无需后续|暂无后续|无后续步骤|暂无明确下一步|no clear next step|no further action|none|n/a)\b',
    re.I,
)

_ASSISTANT_DELEGATION_RE = re.compile(
    r'(?:通知用户|回复用户|告知用户|汇报给用户|向用户汇报|等待用户确认|等用户回复|notify the user|report back to the user|reply to the user)',
    re.I,
)

_ONE_SHOT_QUERY_TITLE_RE = re.compile(
    r'^(?:讨论|探讨|询问|确认.{0,16}(?:是否|有没有)|查看.{0,12}(?:是否|状态)|discuss\b|ask whether\b|confirm whether\b)',
    re.I,
)


def is_standing_rule_todo(item):
    """True when an extracted todo is actually an ongoing preference/standing rule, not a one-off task."""
    if not isinstance(item, dict):
        return False
    title = str(item.get('title') or '').strip()
    next_step = str(item.get('nextStep') or '').strip()
    summary = str(item.get('summary') or '').strip()
    if (title and _STANDING_RULE_RE.search(title)) or (next_step and _STANDING_RULE_RE.search(next_step)):
        return True
    if summary and _STANDING_RULE_RE.search(summary):
        # Avoid hiding a genuine one-off task that merely mentions a rule in background;
        # require nextStep to also look policy/habit-like or lack a concrete single action.
        if not next_step or re.search(r'(?:今后|以后|每次|按流程|统一|始终|\balways\b|\bfuture\b|\bevery\b)', next_step, re.I):
            return True
    return False


def is_low_value_todo(item):
    """True when an auto-inferred todo is non-actionable, assistant-delegated, or a one-shot query stub."""
    if not isinstance(item, dict) or item.get('userOverrideAt'):
        return False
    if is_standing_rule_todo(item):
        return True
    title = str(item.get('title') or '').strip()
    next_step = str(item.get('nextStep') or '').strip()
    if not next_step or _EMPTY_NEXT_STEP_RE.search(next_step):
        return True
    if item.get('status') == 'in_progress':
        if _ASSISTANT_DELEGATION_RE.search(next_step):
            return True
        if title and _ONE_SHOT_QUERY_TITLE_RE.search(title):
            return True
    return False

def defer_until(value):
    """Shared CLI/HTTP boundary: aware ISO time or a finite Unix timestamp."""
    if value is None:
        return None
    if isinstance(value, str):
        try:
            instant = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except ValueError:
            raise ValueError('The defer-until time must be an ISO 8601 time with a timezone.') from None
        if instant.tzinfo is None:
            raise ValueError('The deferral time must include a timezone.')
        value = instant.timestamp()
    try:
        valid = type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        valid = False
    if not valid:
        raise ValueError('The defer-until time must be a finite timestamp or an ISO 8601 time with a timezone.')
    return value

def todo_scope(request, cfg):
    return cache_scope(request['project'], cfg, request.get('history', 'project'), 'off', 'todos', request.get('sources'))

def _clean_source_label(source, item_project='', english=False):
    from pathlib import Path, PureWindowsPath
    agent = str(source.get('source') or 'Agent').strip()
    cwd = str(source.get('cwd') or item_project or '').strip()
    if cwd and len(cwd) >= 3 and cwd[1] == ':' and cwd[2] in ('\\', '/'):
        proj = PureWindowsPath(cwd).name
    else:
        proj = Path(cwd).name if cwd else ''
    raw_title = str(source.get('title') or '')
    raw_title = re.sub(r'```[a-zA-Z0-9_-]*', ' ', raw_title)
    raw_title = raw_title.replace('`', ' ')
    raw_title = re.sub(r'^\s*[#>*]+\s*', '', raw_title)
    raw_title = ' '.join(raw_title.split()).replace('[', '（').replace(']', '）')
    skip_titles = {'', 'conversation memory', 'untitled', 'new chat', proj.lower()}
    short_title = ''
    if raw_title.lower() not in skip_titles:
        short_title = (raw_title[:36].rstrip(' ,.，。；;：:·-') + '…') if len(raw_title) > 36 else raw_title
    is_remote = bool(source.get('remote'))
    if english:
        label = f"{'Remote' if is_remote else 'Local'} {agent} session"
        if proj:
            label += f' · {proj}'
        if short_title:
            label += f' ("{short_title}")'
    else:
        label = f"{'远程' if is_remote else '本地'} {agent} 会话"
        if proj:
            label += f' · {proj}'
        if short_title:
            label += f'（「{short_title}」）'
    sid = source.get('sessionId', '')
    try:
        uuid.UUID(sid)
        if source.get('source') == 'Codex':
            return f'[{label}](codex://threads/{sid})'
    except ValueError:
        pass
    return label


def presentation(item):
    english = item.get('language') == 'en'
    text = f"**{item['title']}**\n\n{item['summary']}\n\n"+('Next: ' if english else '下一步：')+item['nextStep']
    links = []
    item_project = item.get('project', '')
    for source in item.get('sources', []):
        link = _clean_source_label(source, item_project=item_project, english=english)
        if link not in links: links.append(link)
    return text+('\n\nSource: ' if english else '\n\n来源：')+('; ' if english else '；').join(links[:3])

def view(item):
    return {k: item[k] for k in ('id', 'title', 'presentation', 'createdAt')} | {
        'kind': 'todo', 'todoId': item['id'], 'todoVersion': item['version']}
