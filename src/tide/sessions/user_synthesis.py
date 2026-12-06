"""Low-frequency, product-agnostic cross-session user synthesis.

Synthesizes single-session observations from user_understanding into verified
cross-session facts (recurring workflows, merged themes and active projects)
that reading retrieval, skill discovery, artifact generation, Web Interest
Mixer and future recommendation surfaces can all reuse without re-scanning raw
transcripts or blocking warm delivery.
"""
import hashlib
import json
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from tide.core.model_schemas import STRING, arr, obj
from tide.core.settings import file_lock, read_json, write_json

VERSION = 1
FILENAME = 'user-synthesis.json'
LOCKNAME = '.user-synthesis.lock'
WINDOW_DAYS = 45
MAX_INPUT_OBSERVATIONS = 260
MIN_SESSIONS = 3
REFRESH_INTERVAL_SECONDS = 24 * 3600
EARLY_REFRESH_NEW_SESSIONS = 6
EARLY_REFRESH_MIN_INTERVAL = 3600
COLD_RAMP_SESSION_THRESHOLD = 20
COLD_RAMP_MIN_INTERVAL = 300
FAILURE_COOLDOWN_SECONDS = 3600
CADENCES = ('periodic', 'event_driven', 'on_demand', 'project_phase')
ACTIVITIES = ('high', 'medium', 'low')

SCHEMA = obj({
    'workflows': arr(obj({
        'name': STRING,
        'description': STRING,
        'observationIds': arr(STRING),
        'cadence': {'type': 'string', 'enum': list(CADENCES)},
        'triggerHint': STRING,
        'toolsOrSkills': arr(STRING),
        'publicTerms': arr(STRING),
        'projectScope': STRING,
    })),
    'themes': arr(obj({
        'name': STRING,
        'summary': STRING,
        'observationIds': arr(STRING),
        'activity': {'type': 'string', 'enum': list(ACTIVITIES)},
        'publicTerms': arr(STRING),
    })),
    'activeProjects': arr(obj({
        'project': STRING,
        'summary': STRING,
        'currentStage': STRING,
        'observationIds': arr(STRING),
    })),
})

PROMPT = '''Synthesize cross-session factual user understanding from single-session observations.
Do NOT recommend cards, tasks, skills, or automations here — extract only objective, evidence-backed cross-session facts that any downstream feature can reuse.

Rules:
1. Output a workflow or theme ONLY when genuinely supported by AT LEAST 2 DISTINCT sessions (distinct "sid" values) in the supplied observations. Never invent recurring habits from a single session.
2. Merge semantically identical subjects phrased differently across sessions (Chinese, English, abbreviations or paraphrases).
3. For workflows (at most 10): capture concrete recurring operational, engineering, research or document workflows. Classify cadence:
   - periodic: naturally recurs on a calendar/clock cadence (daily/weekly/regular check-in)
   - event_driven: recurs around a concrete trigger (after code edits, before/after release, on PR/CI, on new docs)
   - on_demand: recurring multi-step workflow triggered manually when needed
   - project_phase: repeated tightly inside one short sprint/debugging push unlikely to recur long-term
   Do NOT treat bare Tide usage/invocation meta-chatter (asking /tide for recommendations or installing Tide) as a user workflow; software development on a repository itself IS valid engineering work.
4. For themes (at most 10): merge fragmented technical, learning or product interests into canonical cross-session themes with activity (high, medium, low).
5. For activeProjects (at most 6): summarize the main active projects/workstreams and their current stage.
6. publicTerms: provide 1-3 concrete, searchable English technical/workflow phrases (2-4 words each) anchored to the user's specific sub-problem or practice (e.g., "LLM agent evaluation", "LLM model routing", "inference cost optimization", "automated regression testing", "coding agent architecture"). NEVER output overly broad umbrella labels like "AI research", "Research papers", "Machine learning", "Deep learning", "Software engineering", "System architecture", "Computer science" or "Data science". NEVER include internal hostnames, private product codenames, local paths, or any item in privateTerms.
7. Every observationId MUST come verbatim from the supplied input list. Match the user's primary language for names and summaries (Simplified Chinese when most observations are Chinese, English when mostly English). Return strict JSON only.
'''

_BROAD_UMBRELLA_TERMS = frozenset({
    'ai research', 'research papers', 'machine learning', 'deep learning',
    'software engineering', 'system architecture', 'computer science', 'data science',
    'artificial intelligence', 'software development', 'ai models', 'technical documentation',
})


def _parse_iso(value):
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        dt = datetime.fromisoformat(value.strip().replace('Z', '+00:00'))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except (ValueError, TypeError, OverflowError):
        return None


def _clean_text(value, limit):
    if not isinstance(value, str):
        return ''
    return ' '.join(value.split()).strip()[:limit]


def _clean_public_terms(values, private_terms, *, limit=3):
    if not isinstance(values, list):
        return []
    private_lower = [str(t).strip().casefold() for t in (private_terms or ()) if isinstance(t, str) and len(str(t).strip()) >= 2]
    specific, broad, seen = [], [], set()
    for raw in values:
        text = _clean_text(raw, 60)
        if not text or not re.search(r'[A-Za-z]{2,}', text):
            continue
        folded = text.casefold()
        if any(p in folded for p in private_lower):
            continue
        if folded in seen:
            continue
        seen.add(folded)
        if folded in _BROAD_UMBRELLA_TERMS:
            broad.append(text)
        else:
            specific.append(text)
    return (specific + broad)[:limit]


def window_observations(product, *, now=None, window_days=WINDOW_DAYS, limit=MAX_INPUT_OBSERVATIONS):
    """Select recent non-private, non-transient observations for cross-session synthesis."""
    if not isinstance(product, dict):
        return []
    now_ts = time.time() if now is None else float(now)
    cutoff = datetime.fromtimestamp(now_ts, timezone.utc) - timedelta(days=max(1, int(window_days)))
    dated, undated = [], []
    for item in product.get('items', []):
        if (not isinstance(item, dict)
                or item.get('kind') == 'private_term'
                or not item.get('current', True)
                or item.get('reported')
                or item.get('transient')):
            continue
        dt = _parse_iso(item.get('updated', ''))
        if dt is not None:
            if dt >= cutoff:
                dated.append((dt.timestamp(), item))
        else:
            undated.append(item)
    dated.sort(key=lambda pair: (pair[0], str(pair[1].get('id', ''))), reverse=True)
    # Cap per-session share so one massive session cannot crowd out dozens of other sessions.
    selected, per_session, overflow = [], {}, []
    for _, item in dated:
        sid = str(item.get('sessionId') or '')
        if sid and per_session.get(sid, 0) >= 8:
            overflow.append(item)
            continue
        if sid:
            per_session[sid] = per_session.get(sid, 0) + 1
        selected.append(item)
    if len(selected) < limit and overflow:
        selected.extend(overflow[:limit - len(selected)])
    if len(selected) < limit:
        selected.extend(undated[:limit - len(selected)])
    return selected[:limit]


def fingerprint(items):
    rows = [
        (
            str(o.get('id', '')),
            str(o.get('sessionId', '')),
            str(o.get('updated', '')),
            str(o.get('kind', '')),
            str(o.get('subject', '')),
        )
        for o in (items or ())
        if isinstance(o, dict)
    ]
    rows.sort()
    payload = json.dumps([VERSION, rows], ensure_ascii=False)
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()


def _raw_entry(directory, scope):
    """Read raw persisted synthesis metadata for scheduling (including failure cooldown stubs)."""
    if not directory or not scope:
        return {}
    state = read_json(Path(directory) / FILENAME, {})
    if not isinstance(state, dict):
        return {}
    entry = state.get(scope)
    return entry if isinstance(entry, dict) else {}


def cached(directory, scope):
    """Read persisted synthesis for one scope without model calls."""
    entry = _raw_entry(directory, scope)
    if entry.get('version') != VERSION:
        return {}
    return entry


def is_due(product, existing=None, *, now=None, window_days=WINDOW_DAYS):
    """Decide whether background cross-session synthesis should run now."""
    now_ts = time.time() if now is None else float(now)
    items = window_observations(product, now=now_ts, window_days=window_days)
    sessions = {str(o.get('sessionId') or '').strip() for o in items if str(o.get('sessionId') or '').strip()}
    if len(sessions) < MIN_SESSIONS:
        return False
    prev = existing if isinstance(existing, dict) else {}
    failed_at = float(prev.get('failedAt') or 0)
    if failed_at and 0 <= now_ts - failed_at < FAILURE_COOLDOWN_SECONDS:
        return False
    fp = fingerprint(items)
    if prev.get('version') == VERSION and prev.get('fingerprint') == fp:
        return False
    if prev.get('version') == VERSION:
        updated_at = float(prev.get('updatedAt') or 0)
        age = max(0.0, now_ts - updated_at) if updated_at else REFRESH_INTERVAL_SECONDS
        known_sessions = set(prev.get('sessionIds') or ())
        prev_count = len(known_sessions) or int(prev.get('sessionCount') or 0)
        new_sessions = len(sessions - known_sessions)
        if age < REFRESH_INTERVAL_SECONDS:
            cold_ramp_ready = (
                prev_count < COLD_RAMP_SESSION_THRESHOLD
                and age >= COLD_RAMP_MIN_INTERVAL
                and new_sessions >= max(EARLY_REFRESH_NEW_SESSIONS, prev_count)
            )
            steady_early_ready = (
                age >= EARLY_REFRESH_MIN_INTERVAL
                and new_sessions >= EARLY_REFRESH_NEW_SESSIONS
            )
            if not (cold_ramp_ready or steady_early_ready):
                return False
    return True


def _resolve_evidence(raw_ids, by_id):
    if not isinstance(raw_ids, list):
        return [], [], 0, 0, '', ''
    valid_compact = []
    real_obs_ids = []
    sessions = set()
    days = set()
    seen_compact = set()
    for oid in raw_ids:
        if not isinstance(oid, str) or oid not in by_id or oid in seen_compact:
            continue
        seen_compact.add(oid)
        valid_compact.append(oid)
        obs = by_id[oid]
        real_id = str(obs.get('id') or '').strip()
        if real_id:
            real_obs_ids.append(real_id)
        sid = str(obs.get('sessionId') or '').strip()
        if sid:
            sessions.add(sid)
        day = str(obs.get('updated') or '')[:10]
        if re.fullmatch(r'\d{4}-\d{2}-\d{2}', day):
            days.add(day)
    ordered_days = sorted(days)
    first_seen = ordered_days[0] if ordered_days else ''
    last_seen = ordered_days[-1] if ordered_days else ''
    return valid_compact, sorted(set(real_obs_ids)), len(sessions), len(ordered_days), first_seen, last_seen


def validate(raw, by_id, *, private_terms=()):
    """Verify cross-session session counts, bounds and privacy locally."""
    if not isinstance(raw, dict):
        raise ValueError('Cross-session synthesis returned a non-object payload.')
    workflows_by_name = {}
    for row in raw.get('workflows') if isinstance(raw.get('workflows'), list) else []:
        if not isinstance(row, dict):
            continue
        name = _clean_text(row.get('name'), 80)
        desc = _clean_text(row.get('description'), 280)
        cadence = row.get('cadence')
        if not name or not desc or cadence not in CADENCES:
            continue
        _, real_ids, n_sessions, n_days, first_seen, last_seen = _resolve_evidence(row.get('observationIds'), by_id)
        if n_sessions < 2:
            continue
        tools = []
        for t in row.get('toolsOrSkills') if isinstance(row.get('toolsOrSkills'), list) else []:
            cleaned = _clean_text(t, 48)
            if cleaned and cleaned not in tools:
                tools.append(cleaned)
            if len(tools) >= 8:
                break
        entry = {
            'id': 'wf-' + hashlib.sha256(name.casefold().encode('utf-8')).hexdigest()[:16],
            'name': name,
            'description': desc,
            'cadence': cadence,
            'triggerHint': _clean_text(row.get('triggerHint'), 160),
            'toolsOrSkills': tools,
            'publicTerms': _clean_public_terms(row.get('publicTerms'), private_terms, limit=3),
            'projectScope': _clean_text(row.get('projectScope'), 120),
            'observationIds': real_ids,
            'distinctSessions': n_sessions,
            'distinctDays': n_days,
            'firstSeen': first_seen,
            'lastSeen': last_seen,
        }
        key = name.casefold()
        if key not in workflows_by_name or entry['distinctSessions'] > workflows_by_name[key]['distinctSessions']:
            workflows_by_name[key] = entry
    workflows = sorted(
        workflows_by_name.values(),
        key=lambda item: (item['distinctSessions'], item['distinctDays'], item['lastSeen']),
        reverse=True,
    )[:10]

    themes_by_name = {}
    for row in raw.get('themes') if isinstance(raw.get('themes'), list) else []:
        if not isinstance(row, dict):
            continue
        name = _clean_text(row.get('name'), 80)
        summary = _clean_text(row.get('summary'), 280)
        activity = row.get('activity')
        if not name or not summary or activity not in ACTIVITIES:
            continue
        _, real_ids, n_sessions, n_days, first_seen, last_seen = _resolve_evidence(row.get('observationIds'), by_id)
        if n_sessions < 2:
            continue
        entry = {
            'id': 'th-' + hashlib.sha256(name.casefold().encode('utf-8')).hexdigest()[:16],
            'name': name,
            'summary': summary,
            'activity': activity,
            'publicTerms': _clean_public_terms(row.get('publicTerms'), private_terms, limit=3),
            'observationIds': real_ids,
            'distinctSessions': n_sessions,
            'distinctDays': n_days,
            'firstSeen': first_seen,
            'lastSeen': last_seen,
        }
        key = name.casefold()
        if key not in themes_by_name or entry['distinctSessions'] > themes_by_name[key]['distinctSessions']:
            themes_by_name[key] = entry
    activity_rank = {'high': 3, 'medium': 2, 'low': 1}
    themes = sorted(
        themes_by_name.values(),
        key=lambda item: (activity_rank.get(item['activity'], 0), item['distinctSessions'], item['lastSeen']),
        reverse=True,
    )[:10]

    projects_by_name = {}
    for row in raw.get('activeProjects') if isinstance(raw.get('activeProjects'), list) else []:
        if not isinstance(row, dict):
            continue
        project = _clean_text(row.get('project'), 80)
        summary = _clean_text(row.get('summary'), 280)
        stage = _clean_text(row.get('currentStage'), 160)
        if not project or not summary:
            continue
        _, real_ids, n_sessions, n_days, first_seen, last_seen = _resolve_evidence(row.get('observationIds'), by_id)
        if n_sessions < 1:
            continue
        entry = {
            'id': 'proj-' + hashlib.sha256(project.casefold().encode('utf-8')).hexdigest()[:16],
            'project': project,
            'summary': summary,
            'currentStage': stage,
            'observationIds': real_ids,
            'distinctSessions': n_sessions,
            'distinctDays': n_days,
            'firstSeen': first_seen,
            'lastSeen': last_seen,
        }
        key = project.casefold()
        if key not in projects_by_name or entry['distinctSessions'] > projects_by_name[key]['distinctSessions']:
            projects_by_name[key] = entry
    active_projects = sorted(
        projects_by_name.values(),
        key=lambda item: (item['distinctSessions'], item['distinctDays'], item['lastSeen']),
        reverse=True,
    )[:6]

    return {'workflows': workflows, 'themes': themes, 'activeProjects': active_projects}


def refresh(
    directory,
    scope,
    product,
    model,
    *,
    installed_skills=(),
    force=False,
    now=None,
    window_days=WINDOW_DAYS,
):
    """Incrementally update persisted cross-session synthesis when due; never raises."""
    root = Path(directory)
    now_ts = time.time() if now is None else float(now)
    raw_existing = _raw_entry(root, scope)
    existing = raw_existing if raw_existing.get('version') == VERSION else {}
    if not callable(model) or not scope:
        return existing
    if not force and not is_due(product, raw_existing, now=now_ts, window_days=window_days):
        return existing

    # Prevent duplicate concurrent LLM calls across parallel workers.
    with file_lock(root, LOCKNAME):
        state = read_json(root / FILENAME, {})
        if not isinstance(state, dict):
            state = {}
        cur = state.get(scope) if isinstance(state.get(scope), dict) else {}
        if not force and float(cur.get('inFlightUntil') or 0) > now_ts:
            return cur if cur.get('version') == VERSION else existing
        if not force and not is_due(product, cur, now=now_ts, window_days=window_days):
            return cur if cur.get('version') == VERSION else existing
        state[scope] = {**cur, 'inFlightUntil': now_ts + 300}
        write_json(root / FILENAME, state)

    items = window_observations(product, now=now_ts, window_days=window_days)
    sessions = sorted({str(o.get('sessionId') or '').strip() for o in items if str(o.get('sessionId') or '').strip()})
    if len(sessions) < MIN_SESSIONS:
        return existing

    by_id = {}
    compact = []
    for idx, obs in enumerate(items):
        oid = f'o{idx}'
        by_id[oid] = obs
        dt = _parse_iso(obs.get('updated', ''))
        at_str = dt.strftime('%Y-%m-%d %a %H:%M') if dt is not None else str(obs.get('updated') or '')[:16]
        proj = Path(str(obs['project'])).name if obs.get('project') else ''
        compact.append({
            'id': oid,
            'sid': str(obs.get('sessionId') or '')[:16],
            'at': at_str,
            'proj': proj[:48],
            'kind': str(obs.get('kind') or ''),
            'intent': str(obs.get('learningIntent') or ''),
            'subj': _clean_text(obs.get('subject'), 64),
            'text': _clean_text(obs.get('text'), 160),
        })

    private_terms = [str(t).strip() for t in (product.get('privateTerms') or ()) if isinstance(t, str) and str(t).strip()][:80]
    skills = [str(s).strip() for s in (installed_skills or ()) if isinstance(s, str) and str(s).strip()][:80]
    payload = {
        'observations': compact,
        'installedSkills': skills,
        'privateTerms': private_terms,
    }
    prompt = PROMPT + '\n' + json.dumps(payload, ensure_ascii=False)
    try:
        raw, used_model = model(prompt, SCHEMA, stage='user-synthesis')
        verified = validate(raw, by_id, private_terms=private_terms)
    except Exception:
        with file_lock(root, LOCKNAME):
            state = read_json(root / FILENAME, {})
            if not isinstance(state, dict):
                state = {}
            prev = state.get(scope) if isinstance(state.get(scope), dict) else {}
            prev = {k: v for k, v in prev.items() if k != 'inFlightUntil'}
            state[scope] = {**prev, 'failedAt': now_ts}
            write_json(root / FILENAME, state)
        return existing

    entry = {
        'version': VERSION,
        'fingerprint': fingerprint(items),
        'updatedAt': now_ts,
        'windowDays': int(window_days),
        'observationCount': len(items),
        'sessionCount': len(sessions),
        'sessionIds': sessions,
        'model': str(used_model or ''),
        **verified,
    }
    with file_lock(root, LOCKNAME):
        state = read_json(root / FILENAME, {})
        if not isinstance(state, dict):
            state = {}
        state[scope] = entry
        write_json(root / FILENAME, state)
    return entry


def filter_synthesis(synthesis, *, exclude_fn=None):
    """Return exclusion-filtered cross-session synthesis preserving evidence IDs."""
    if not isinstance(synthesis, dict) or synthesis.get('version') != VERSION:
        return {}
    def _excluded(fields):
        return bool(exclude_fn and exclude_fn(fields))

    workflows = [
        dict(wf) for wf in synthesis.get('workflows', [])
        if isinstance(wf, dict) and int(wf.get('distinctSessions') or 0) >= 2
        and not _excluded((wf.get('name'), wf.get('description'), wf.get('projectScope'), *(wf.get('publicTerms') or ())))
    ][:6]

    themes = [
        dict(th) for th in synthesis.get('themes', [])
        if isinstance(th, dict) and int(th.get('distinctSessions') or 0) >= 2
        and not _excluded((th.get('name'), th.get('summary'), *(th.get('publicTerms') or ())))
    ][:6]

    projects = [
        dict(proj) for proj in synthesis.get('activeProjects', [])
        if isinstance(proj, dict)
        and not _excluded((proj.get('project'), proj.get('summary'), proj.get('currentStage')))
    ][:4]

    if not (workflows or themes or projects):
        return {}
    return {
        **synthesis,
        'workflows': workflows,
        'themes': themes,
        'activeProjects': projects,
    }


_AFFINITY_ASCII_STOP = frozenset((
    'the and for with from that this into how are was were what its use using used '
    'system systems software tool tools data work user users code design model models '
    'analysis analyze review quality performance method approach new ai llm llms '
    'experience practice research engineering development developer product platform '
    'service management process status report summary cross multi source task tasks '
    'project projects workflow workflows'
).split())
_AFFINITY_CONTEXT_ASCII = frozenset((
    'agent agents llm llms model models ai tool tools code coding skill skills api'
).split())
_AFFINITY_CJK_STOP = frozenset((
    '系统', '工程', '工具', '方法', '设计', '体验', '问题', '研究', '实践',
    '分析', '评估', '性能', '质量', '工作', '开发', '技术', '能力', '使用',
    '应用', '管理', '平台', '产品', '模式', '结构', '策略', '长期', '跨端',
    '来源', '核对', '排查', '状态', '周报', '仓库',
))
_AFFINITY_CONTEXT_CJK = frozenset(('大模', '模型', '智能', '能体', '人工'))
_AUTOMATION_HINT = {
    'periodic': 'scheduled_task_or_digest',
    'event_driven': 'hook_or_verification_script',
    'on_demand': 'reusable_skill_or_cli',
}


def _affinity_tokens(text):
    raw = str(text or '').lower()
    ascii_toks = set(re.findall(r'[a-z][a-z0-9_+-]{2,}', raw))
    for tok in list(ascii_toks):
        if '-' in tok or '_' in tok:
            ascii_toks.update(part for part in re.split(r'[-_]+', tok) if len(part) >= 3)
    cjk_runs = re.findall(r'[\u4e00-\u9fff]{2,}', raw)
    cjk_toks = set()
    for run in cjk_runs:
        if len(run) <= 3:
            cjk_toks.add(run)
        else:
            for i in range(len(run) - 1):
                cjk_toks.add(run[i:i + 2])
    return ascii_toks, cjk_toks


def card_affinity_scorer(synthesis):
    """Build a fast, local, bounded [0, 0.24] affinity scorer from verified cross-session synthesis."""
    if not isinstance(synthesis, dict) or synthesis.get('version') != VERSION:
        return lambda _card: 0.0

    id_weights = {}
    lex_entries = []
    activity_direct = {'high': 0.22, 'medium': 0.15, 'low': 0.09}
    activity_phrase = {'high': 0.18, 'medium': 0.12, 'low': 0.07}
    activity_token = {'high': 0.15, 'medium': 0.10, 'low': 0.06}

    def _register(entry, direct_w, phrase_w, token_w, text_parts, public_terms):
        eid = str(entry.get('id') or '').strip()
        if eid:
            id_weights[eid] = max(id_weights.get(eid, 0.0), direct_w)
        for oid in entry.get('observationIds') or ():
            if isinstance(oid, str) and oid:
                id_weights[oid] = max(id_weights.get(oid, 0.0), direct_w)
        phrases = []
        for term in public_terms or ():
            cleaned = ' '.join(str(term or '').lower().split())
            if len(cleaned) >= 6 and len(cleaned.split()) >= 2:
                phrases.append(re.compile(r'(?<![a-z0-9])' + re.escape(cleaned) + r'(?![a-z0-9])'))
        a_toks, c_toks = _affinity_tokens(' '.join(text_parts))
        # Exclude context-only ASCII words (agent, coding, skill, api, ...) from anchors
        # so generic software words cannot trigger false-positive affinity alone.
        anchors = (a_toks - _AFFINITY_ASCII_STOP - _AFFINITY_CONTEXT_ASCII) | (c_toks - _AFFINITY_CJK_STOP - _AFFINITY_CONTEXT_CJK)
        context = (a_toks & _AFFINITY_CONTEXT_ASCII) | (c_toks & _AFFINITY_CONTEXT_CJK)
        if phrases or anchors:
            lex_entries.append((phrase_w, token_w, tuple(phrases), frozenset(anchors), frozenset(context)))

    for th in synthesis.get('themes') or ():
        if not isinstance(th, dict) or int(th.get('distinctSessions') or 0) < 2:
            continue
        act = str(th.get('activity') or 'medium')
        sessions = int(th.get('distinctSessions') or 2)
        direct_w = min(0.24, activity_direct.get(act, 0.15) + (0.02 if sessions >= 5 and act == 'high' else 0.01 if sessions >= 5 and act == 'medium' else 0.0))
        terms = [t for t in (th.get('publicTerms') or ()) if isinstance(t, str)]
        _register(
            th,
            direct_w,
            activity_phrase.get(act, 0.12),
            activity_token.get(act, 0.10),
            [str(th.get('name') or ''), *terms],
            terms,
        )

    for wf in synthesis.get('workflows') or ():
        if not isinstance(wf, dict) or int(wf.get('distinctSessions') or 0) < 2 or wf.get('cadence') == 'project_phase':
            continue
        sessions = int(wf.get('distinctSessions') or 2)
        direct_w = min(0.18, 0.16 + (0.02 if sessions >= 4 else 0.0))
        terms = [t for t in (wf.get('publicTerms') or ()) if isinstance(t, str)]
        _register(
            wf,
            direct_w,
            0.13,
            0.10,
            [str(wf.get('name') or ''), *terms],
            terms,
        )

    if not id_weights and not lex_entries:
        return lambda _card: 0.0

    def score(card):
        if not isinstance(card, dict):
            return 0.0
        best = max((id_weights.get(iid, 0.0) for iid in (card.get('interestIds') or ())), default=0.0)
        if best >= 0.18 or not lex_entries:
            return best
        review = card.get('editorialReview') if isinstance(card.get('editorialReview'), dict) else {}
        parts = [
            str(card.get('title') or ''),
            str(review.get('topic') or ''),
            str(review.get('entity') or ''),
            str(review.get('concept') or ''),
            *(str(r.get('title') or '') for r in (card.get('externalReferences') or ()) if isinstance(r, dict)),
        ]
        blob = ' '.join(parts).lower()
        if not blob.strip():
            return best
        card_ascii, card_cjk = _affinity_tokens(blob)
        card_all = card_ascii | card_cjk
        for phrase_w, token_w, phrases, anchors, context in lex_entries:
            if best >= phrase_w and best >= token_w:
                continue
            if any(p.search(blob) for p in phrases):
                best = max(best, phrase_w)
                continue
            anchor_hits = len(card_all & anchors)
            if anchor_hits >= 2:
                best = max(best, token_w)
            elif anchor_hits == 1 and (card_all & context):
                best = max(best, token_w)
        return round(min(0.24, best), 4)

    return score


def actionable_workflows(synthesis, installed_skills=()):
    """Select verified recurring workflows eligible for Hook, schedule, or custom Skill automation."""
    if not isinstance(synthesis, dict) or synthesis.get('version') != VERSION:
        return []
    installed_canon = {
        re.sub(r'[^a-z0-9]+', '', str(s or '').lower())
        for s in (installed_skills or ())
        if re.sub(r'[^a-z0-9]+', '', str(s or '').lower()) and str(s or '').strip().lower() != 'tide'
    }
    installed_toks = [
        set(re.findall(r'[a-z0-9]{3,}', str(s or '').lower())) - {'skill', 'skills', 'cli', 'tool', 'agent'}
        for s in (installed_skills or ())
        if str(s or '').strip().lower() != 'tide'
    ]
    installed_toks = [t for t in installed_toks if t]
    result = []
    for wf in synthesis.get('workflows') or ():
        if not isinstance(wf, dict):
            continue
        cadence = str(wf.get('cadence') or '')
        if int(wf.get('distinctSessions') or 0) < 2 or cadence not in _AUTOMATION_HINT:
            continue
        tools = [str(t or '').strip() for t in (wf.get('toolsOrSkills') or ()) if str(t or '').strip()]
        covered = False
        for tool in tools:
            canon = re.sub(r'[^a-z0-9]+', '', tool.lower())
            if canon and canon != 'tide' and canon in installed_canon:
                covered = True
                break
        if not covered:
            wf_words = set(re.findall(
                r'[a-z0-9]{3,}',
                ' '.join([str(wf.get('name') or ''), *(str(t or '') for t in (wf.get('publicTerms') or ()))]).lower(),
            ))
            if wf_words and any(len(it) >= 2 and it <= wf_words for it in installed_toks):
                covered = True
        if covered:
            continue
        result.append({
            'id': wf.get('id', ''),
            'name': wf.get('name', ''),
            'cadence': cadence,
            'triggerHint': wf.get('triggerHint', ''),
            'automationHint': _AUTOMATION_HINT[cadence],
            'distinctSessions': int(wf.get('distinctSessions') or 2),
            'projectScope': wf.get('projectScope', ''),
        })
    return result[:4]


def writer_view(synthesis, *, exclude_fn=None, installed_skills=()):
    """Compact, exclusion-filtered view of cross-session synthesis for card generation."""
    filtered = filter_synthesis(synthesis, exclude_fn=exclude_fn)
    if not filtered:
        return {}
    workflows = [
        {
            k: wf.get(k) for k in (
                'id', 'name', 'description', 'cadence', 'triggerHint',
                'toolsOrSkills', 'publicTerms', 'projectScope', 'distinctSessions', 'distinctDays', 'lastSeen',
            )
        }
        for wf in filtered.get('workflows', [])
    ]
    themes = [
        {
            k: th.get(k) for k in (
                'id', 'name', 'summary', 'activity', 'publicTerms', 'distinctSessions', 'distinctDays', 'lastSeen',
            )
        }
        for th in filtered.get('themes', [])
    ]
    projects = [
        {
            k: proj.get(k) for k in ('id', 'project', 'summary', 'currentStage', 'distinctSessions', 'lastSeen')
        }
        for proj in filtered.get('activeProjects', [])
    ]
    out = {'workflows': workflows, 'themes': themes, 'activeProjects': projects}
    actionable = actionable_workflows(filtered, installed_skills=installed_skills)
    if actionable:
        out['actionableWorkflows'] = actionable
    return out
