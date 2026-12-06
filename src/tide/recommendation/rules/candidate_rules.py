"""Local card evidence, description, opening and ranking rules.

This layer accepts supplied records only; no model, storage or generation dependency.
"""
import hashlib
import math
import re
from tide.core.model_schemas import CARD_POOLS
from tide.sources.discovery import has_external_link
from tide.recommendation.rules.diversity import allowed_material
from tide.recommendation.reading.reading import assess_reader
from tide.sessions.snapshots import normalized, similarity

BATCH_SIZE = 12
KINDS = CARD_POOLS + ['跨话题连接', '反向思考', '动手验证']


# Narrow wording checks, not a semantic quality score. No extra model request.
_DESCRIPTION_META = re.compile(
    r'一个值得聊的切口|提供一个观察点|真正值得拆开的是|'
    r'(?:这个|本)话题可以从[^。！？\n]{0,45}讲起|'
    r'具体(?:设计)?细节(?:留待|有待)[^。！？\n]{0,25}确认'
)
_SOURCE_GAP = re.compile(
    r'(?:摘录|材料|原文|摘要|来源|资料|帖子|文章|报道)(?:中|里)?(?:并|尚|仍|却|也)?(?:没有|未|没)'
    r'(?:进一步|具体|详细)?(?:交代|解释|说明|给出|展示|提供|讲)'
)


def description_issue(text, title=''):
    if _DESCRIPTION_META.search(text): return 'discussion_outline'
    # Only explicit missing-cause admissions paired with a causal title. This is
    # not a semantic answerability judge, and uncertainty alone is not a defect.
    if re.search(r'为什么|为何|何以', title) and re.search(
        r'(?:材料|原文|摘要|来源)(?:中)?(?:并|尚|仍|却)?(?:没有|未)(?:交代|解释|说明|给出)[^。！？\n]{0,10}(?:原因|成因|缘由)', text
    ): return 'unanswered_title'
    # A card that says its own source did not explain the point is admitting
    # thin material; general uncertainty about the world is still allowed.
    if _SOURCE_GAP.search(text): return 'admits_thin_material'
    return ''


def article_excerpt(text, anchors, size=600):
    """A bounded passage of the public article around the card's evidence."""
    flat = ' '.join(str(text or '').replace('Original discovery excerpt:', ' ').split())
    if len(flat) <= size:
        return flat
    keys = [k for a in anchors if len(k := ' '.join(str(a or '').split())[:40]) >= 10]
    at = next((flat.find(k) for k in keys if k in flat), 0)
    # Whole sentences on both sides of the evidence.
    start = max(0, at-size//2)
    if start:
        cuts = [i for p in '。！？.!?' if 0 <= (i := flat.find(p, start, at))]
        start = min(cuts)+1 if cuts else start
    end = min(len(flat), start+size)
    if end < len(flat):
        boundary = max(flat.rfind(p, at, end) for p in '。！？.!?')
        end = boundary+1 if boundary > at else end
    part = flat[start:end].strip()
    return ('' if flat.startswith(part) else '…')+part+('' if flat.endswith(part) else '…')


# Windows of session text (whitespace removed) that an opening may not repeat
# unless the card already shows them. A hit drops the opening, never the card.
PRIVATE_WINDOW = 12
# Openings for external material explain the material; guessing how it applies
# to the reader's own work is theirs to judge. A matching question or note is
# dropped; a matching intent drops the plan (the fallback is used), never the card.
SPECULATION = re.compile(
    r'(?:你|我)(?:们)?(?:的|手头的?|正在做的|当前的?|自己的?)[^，。？?；;]{0,8}?(?:项目|系统|工作|业务|团队|产品|方案|代码|仓库|环境|流程|平台|服务|改动|实验|Agent|agent)'
    r'|用户(?:手头|正在做|自己)的?|用户的(?:项目|系统|工作|业务|团队|仓库|平台|改动|方案)'
    r'|(?:用于|用在|应用到|迁移到|借鉴到|对应到|联系到|映射到|启发)[^，。？?；;]{0,16}?(?:你|我|用户)'
    r'|(?:与|和)[^，。？?；;]{0,6}(?:你|我|用户)[^，。？?；;]{0,12}(?:联系|关系|对应|相通|启发)'
    r'|(?:你|我)(?:们)?(?:关心|关注|在做|负责|所在|从事)|对(?:你|我|用户)(?:们)?(?:的|来说|而言|意味|有)'
    r'|这是推测|标为推测|属于推测|推测(?:地看|来看)|(?:联系|关联|关系|对应)[^，。？?；;]{0,12}推测'
    r'|历史(?:摘录|会话)|这段会话|learningFocus|workTheme')
MATERIAL_DIRECTIONS = ('连接新发现', '自由探索')


def opening_plan(value, sources=(), shown=(), direction=''):
    """Validate the card writer's first-turn plan; None means use the fallback."""
    if not isinstance(value, dict):
        return None
    lint = direction in MATERIAL_DIRECTIONS
    clean = lambda s: ' '.join(s.split())
    intent = value.get('intent')
    if not isinstance(intent, str) or not intent.strip() or len(clean(intent)) > 120 or lint and SPECULATION.search(intent):
        return None
    def items(key, cap, limit):
        raw = value.get(key, [])
        if not isinstance(raw, list):
            return None
        out = []
        for x in raw:
            if (isinstance(x, str) and x.strip() and len(clean(x)) <= cap and normalized(x) not in map(normalized, out)
                    and not (lint and SPECULATION.search(x))):
                out.append(clean(x))
        return out[:limit]
    questions, notes = items('questions', 100, 5), items('notes', 120, 3)
    if questions is None or notes is None or len(questions) < 2:
        return None
    plan = {'intent': clean(intent), 'questions': questions, 'notes': notes, 'readSource': value.get('readSource') is True}
    allowed = normalized(''.join(shown))
    written = normalized(''.join([plan['intent'], *questions, *notes]))
    for source in sources:
        for m in source.get('messages', []):
            text = normalized(m.get('text', '')) if isinstance(m, dict) else ''
            for i in range(len(text)-PRIVATE_WINDOW+1):
                window = text[i:i+PRIVATE_WINDOW]
                if window in written and window not in allowed:
                    return None
    return plan


def rank_candidates(raw, sources, past, limit=BATCH_SIZE, materials=None, targets=None, diagnostics=None, require_external_links=False, preference_scores=None, understanding=(), input_indices=None):
    def reject(reason):
        if diagnostics is not None:
            reasons = diagnostics.setdefault('rejections', {})
            reasons[reason] = reasons.get(reason, 0)+1
    by_id = {s['id']: s for s in sources}
    web = {s['id']: s for s in materials or []}
    candidates = []
    previous = [t['title'] for t in past]
    known_interests = {o['id'] for o in understanding}
    indices = {} if input_indices is None else input_indices
    rows = raw.get('candidates', []) if isinstance(raw, dict) else []
    for index, item in enumerate(rows[:40]):
        if not isinstance(item, dict) or any(not isinstance(item.get(k), str) or not item[k].strip() for k in ['title', 'hook']):
            reject('missing_fields')
            continue
        issue = description_issue(item['hook'], item['title'])
        if issue:
            reject('description_outline' if issue == 'discussion_outline' else issue)
            continue
        direction = item.get('direction')
        if direction not in KINDS or not isinstance(item.get('category'), str) or not item['category'].strip() or len(item['category']) > 100:
            reject('invalid_direction_or_category')
            continue
        requested_ids = item.get('interestIds', [])
        interest_ids = [i for i in requested_ids if isinstance(i, str) and i in known_interests][:8] if isinstance(requested_ids, list) else []
        refs, external = [], []
        supplied = item.get('references', [])
        for ref in supplied[:3] if isinstance(supplied, list) else []:
            if not isinstance(ref, dict) or not isinstance(ref.get('session_id'), str):
                continue
            source, evidence = by_id.get(ref.get('session_id')), ref.get('quote')
            if source and isinstance(evidence, str) and 10 <= len(evidence) <= 180:
                if any(normalized(evidence) in normalized(m['text']) for m in source['messages']):
                    if source['id'] not in [r['session_id'] for r in refs]:
                        refs.append({'session_id': source['id'], 'quote': evidence, 'title': source['title'], 'source': source['source'],
                                     'machine': source.get('hostName') or '本机'})
        supplied_web = item.get('externalReferences', [])
        for ref in supplied_web[:3] if isinstance(supplied_web, list) else []:
            if not isinstance(ref, dict) or not isinstance(ref.get('web_id'), str):
                continue
            source, evidence = web.get(ref.get('web_id')), ref.get('quote')
            if source and isinstance(evidence, str) and 10 <= len(evidence) <= 180 and any(normalized(evidence) in normalized(source[k]) for k in ('text', 'title')):
                if source['id'] not in [r['web_id'] for r in external]:
                    content = source.get('content') if isinstance(source.get('content'), dict) else {}
                    external.append({'web_id': source['id'], 'quote': evidence, **{k: source.get(k, '') for k in ['title', 'url', 'source', 'published', 'fetchedAt', 'domain', 'seed', 'kind', 'imageUrl', 'evidenceType', 'content', 'feedId', 'discoveryMethods', 'supplySource']},
                                     **({'field': source['field'], 'categories': [str(c)[:40] for c in source.get('categories') or []][:12]}
                                        if source.get('field') else {}),
                                     'excerpt': article_excerpt(source.get('text', ''), [content.get('quote'), evidence])})
        sample_artifact = isinstance(item.get('task'), dict) and item['task'].get('materials') == 'sample'
        if direction == '自由探索' and interest_ids and external:
            from tide.sources.source_identity import is_paper_item
            if all(is_paper_item(r) for r in external):
                direction = '连接新发现'
        if direction == '自由探索':
            if supplied or (not sample_artifact and (not external or (require_external_links and not any(has_external_link(r) for r in external)))):
                reject('invalid_external_evidence')
                continue
        elif not refs and not interest_ids and not (direction == '连接新发现' and external) and not (sample_artifact and (understanding or external)):
            reject('invalid_history_evidence')
            continue
        if direction == '连接新发现' and not sample_artifact and not any(has_external_link(r) for r in external):
            reject('invalid_bridge_evidence')
            continue
        if direction == '跨话题连接' and len(refs) < 2:
            reject('bridge_needs_two_sessions')
            continue
        if any(similarity(item['title'], old) > .6 or normalized(item['title']) == normalized(old) for old in previous):
            reject('repeated_title')
            continue
        title_clean = item['title'][:100]
        uid = 'idea-'+hashlib.sha256(normalized(title_clean).encode()).hexdigest()[:24]
        if any(c['id'] == uid for c in candidates):
            continue
        indices[uid] = index
        item = {**item, 'why': ''}
        value = item.get('value', .5)
        value = min(1, max(0, value)) if type(value) is int or (type(value) is float and math.isfinite(value)) else .5
        reader = assess_reader(item, sources)
        shown = [item['title'], item['hook'], item['why'], *(r['quote'] for r in refs + external),
                 *(r['quote'] for r in reader['evidence']), *(r['excerpt'] for r in external)]
        plan = opening_plan(item.get('opening'), sources, shown, direction)
        candidates.append({'id': uid, **{k: item[k][:cap] for k, cap in [('title', 100), ('hook', 700), ('why', 400)]},
                           'interestIds': interest_ids, 'readerProfile': reader, **({'opening': plan} if plan else {}),
                           'direction': direction, 'category': item['category'], 'references': refs, 'externalReferences': external, 'base': value})
    valid_count = len(candidates)
    chosen = []
    def score(c):
        overlap = max((similarity(c['title'], x['title']) for x in chosen), default=0)
        same_pool = sum(x['direction'] == c['direction'] for x in chosen)
        ids = {r['session_id'] for r in c['references']} | {r['web_id'] for r in c['externalReferences']}
        repeats = sum(bool(ids & ({r['session_id'] for r in x['references']} | {r['web_id'] for r in x['externalReferences']})) for x in chosen)
        scores = preference_scores or {}
        preference = scores.get(indices[c['id']], scores.get(c['id'], 0))
        return c['base'] + .15*preference - .6*overlap - .12*same_pool - .1*repeats
    # Reserve slots per pool first. Missing evidence never gets synthesized to meet a quota.
    slots = [pool for pool, count in (targets or {}).items() for _ in range(count)]
    for pool in slots + [None]*limit:
        if len(chosen) >= limit:
            break
        eligible = [c for c in candidates if pool is None or c['direction'] == pool]
        while eligible:
            item = max(eligible, key=score)
            candidates.remove(item)
            eligible.remove(item)
            if any(similarity(item['title'], x['title']) > .5 for x in chosen):
                continue
            # A catchy paraphrase is still the same material (same article, concept or subject).
            ids = {r['web_id'] for r in item['externalReferences']}
            used = {r['web_id'] for c in chosen for r in c['externalReferences']}
            previous_ids = {wid for p in past for wid in p.get('externalIds', [])}
            if any(not allowed_material(r, past, [ref for c in chosen for ref in c['externalReferences']], item['direction'] == '自由探索') for r in item['externalReferences']):
                reject('content_exposure_limit')
                continue
            if ids & used or {r['web_id'] for r in item['externalReferences'] if not r['seed']} & previous_ids:
                reject('repeated_article')
                continue
            chosen.append(item)
            break
    for c in chosen:
        c.pop('base')
    if diagnostics is not None:
        diagnostics.update(candidateCount=len(raw.get('candidates', [])), validatedCount=valid_count, selectedCount=len(chosen))
    return chosen


