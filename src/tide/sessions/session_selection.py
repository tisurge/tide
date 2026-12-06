"""Permitted session eligibility, cache reuse and weighted local selection."""
import math
import random
import re
import time
from collections import Counter
from datetime import datetime, timezone
from tide.sessions.session_evidence import fingerprint, session_user_chars
from tide.sessions.session_signals import session_signals, interest_weight
from tide.core.settings import read_json

MIN_USER_CHARS = 10
CACHED_WEIGHT = 1.3


def eligible_sessions(items, settings, now=None):
    """Apply the user's source/privacy scope before sampling, ignoring legacy pin lists."""
    now = time.time() if now is None else now
    out, seen = [], set()
    from tide.sessions.session_scope import excluded_project
    for item in items:
        project = item.get('projectKey') or item.get('cwd') or item.get('project', '')
        if (item.get('source') not in settings['sources'] or excluded_project(item,settings)
                or 'tide-internal-' in project or 'tide-topics-' in project):
            continue
        try:
            stamp = datetime.fromisoformat(item.get('updated', '').replace('Z', '+00:00'))
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=timezone.utc)
            if now-stamp.timestamp() > 30*86400:
                continue
        except (ValueError, TypeError, AttributeError):
            continue
        if item.get('messageCount', len(item.get('messages', []))) < 2:
            continue
        if re.fullmatch(r'(查看|查询|检查)?(账号|账户|订阅|余额|额度|当前时间|现在几点)[？?。！!\s]*', item.get('title', '')):
            continue
        chars = session_user_chars(item)
        if chars is not None and chars < MIN_USER_CHARS:
            continue
        if item.get('id') and item['id'] not in seen:
            seen.add(item['id'])
            out.append(item)
    return out


def select_sessions(items, settings, now=None, rng=None, recent_ids=(), cached_ids=(), per_project=4):
    """Weighted sampling without replacement; fresh draws on each generation.

    A session whose profile is still cached (cached_ids) weighs CACHED_WEIGHT times
    more: it needs no profiling call, and its model pairs from earlier batches and
    the warm-up still apply.
    """
    now = time.time() if now is None else now
    rng = rng or random.SystemRandom()
    candidates = eligible_sessions(items, settings, now)
    counts, out = {}, []
    weight = session_weight(candidates, now, recent_ids, cached_ids, counts)
    while candidates and len(out) < 12:
        item = rng.choices(candidates, weights=[weight(s) for s in candidates], k=1)[0]
        out.append(item)
        project = item.get('projectKey') or item.get('cwd') or item.get('project', '')
        counts[project] = counts.get(project, 0)+1
        candidates = [s for s in candidates if s['id'] != item['id']
                      and counts.get(s.get('projectKey') or s.get('cwd') or s.get('project', ''), 0) < per_project]
    return out


def session_weight(candidates, now, recent_ids=(), cached_ids=(), counts=None):
    """select_sessions' draw weight; `counts` (projects drawn so far) is read at call time."""
    recent, cached, counts = set(recent_ids), set(cached_ids), {} if counts is None else counts
    # A tool's total share grows with the square root of its eligible sessions (local and
    # remote pooled), so 4x the Cursor volume gives 2x the draws rather than 4x.
    per_source = Counter(item.get('source') for item in candidates)
    def weight(item):
        try:
            stamp = datetime.fromisoformat(str(item.get('updated', '')).replace('Z', '+00:00'))
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=timezone.utc)
            age = max(0, now-stamp.timestamp())/86400
        except (ValueError, TypeError, AttributeError, OverflowError):
            age = 0
        project = item.get('projectKey') or item.get('cwd') or item.get('project', '')
        return (interest_weight(item)/(1+age/7)/(1+counts.get(project, 0)) * (.35 if item['id'] in recent else 1)
                * (CACHED_WEIGHT if item['id'] in cached else 1) / math.sqrt(max(1, per_source[item.get('source')])))
    return weight


def likely_sessions(items, settings, recent_ids=(), cached_ids=(), now=None):
    """Session ids by first-draw weight, for the warm-up to pre-pair the anchors most likely sampled next."""
    now = time.time() if now is None else now
    candidates = eligible_sessions(items, settings, now)
    weight = session_weight(candidates, now, recent_ids, cached_ids)
    return [s['id'] for s in sorted(candidates, key=weight, reverse=True)]
