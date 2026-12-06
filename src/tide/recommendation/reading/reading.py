"""Topic-specific, evidence-backed reading guidance and conservative defaults."""
from tide.sessions.session_signals import session_signals
from tide.sessions.snapshots import normalized

LEVELS = {'introductory': '从基础讲起', 'familiar': '有些了解', 'advanced': '专业深入'}


def assess_reader(item, sources):
    proposed = item.get('readerProfile')
    proposed = proposed if isinstance(proposed, dict) else {}
    level = proposed.get('level', 'introductory')
    domain = proposed.get('domain', '')
    domain = domain[:60] if isinstance(domain, str) else ''
    by_id = {s['id']: s for s in sources}
    evidence = []
    refs = proposed.get('evidence', [])
    for ref in refs[:2] if isinstance(refs, list) else []:
        if not isinstance(ref, dict): continue
        source, quote = by_id.get(ref.get('session_id')), ref.get('quote')
        if not source or not isinstance(quote, str) or not 10 <= len(quote) <= 180: continue
        users = [m['text'] for m in source.get('messages', []) if m.get('role') == 'user']
        if session_signals(source)['origin'] == 'recommendation':
            users = users[1:]  # The prefilled opening is not evidence of knowledge.
        if any(normalized(quote) in normalized(text) for text in users):
            evidence.append({'session_id': source['id'], 'quote': quote})
    if not isinstance(level, str) or level not in LEVELS or not evidence or not domain or item.get('direction') == '自由探索':
        return {'level': 'introductory', 'domain': domain, 'evidence': [], 'basis': 'unknown'}
    return {'level': level, 'domain': domain, 'evidence': evidence, 'basis': 'user_evidence'}


def reading_instruction(level, estimated=True, language='zh-CN'):
    if language=='en':
        styles={
            'introductory':'Assume no prior knowledge of this field. Start with a concrete example, explain each new concept in plain words, then name it.',
            'familiar':'Assume familiarity with the basics of this topic. Explain new concepts, abbreviations and key reasoning; do not assume familiarity with adjacent fields.',
            'advanced':'Use relevant technical terms, equations and detail. Focus on mechanisms, assumptions, tradeoffs and counterexamples. Explain unfamiliar concepts from other fields.'}
        return ('Reading level: '+level+(' (estimated; adjust to subsequent responses). ' if estimated else ' (explicitly selected). ')+styles[level]+
                ' Answer the central question plainly first, then build the causal explanation around the same example. Use short paragraphs, each advancing one point. '
                'Keep important conditions, counterexamples and uncertainties. Explain where analogies break down. Add one important limitation after the main explanation; leave tangents as optional follow-ups.')

    mode = '暂估，若与我后续表现不符请调整' if estimated else '我为本话题手动选择'
    style = {
        'introductory': '不要预设我学过这个领域。先用一个具体例子建立直觉，再补理解原理所需的前置概念。新术语先用白话解释，再给名称；避免连续引入多个未解释的概念。',
        'familiar': '可以假设我知道本话题的基本概念，略过通用入门介绍，但新增概念、缩写和关键推导仍要解释。重点连接已有知识与新机制，不把相邻领域也视为熟悉。',
        'advanced': '可以使用本话题的专业术语、必要公式和技术细节，跳过确已掌握的基础。重点讲机制、关键假设、取舍和反例；跨领域的新概念仍要解释，不用术语密度代替深度。'
    }[level]
    return (f'本话题的讲解起点：{LEVELS[level]}（{mode}）。{style}\n'
            '易懂不等于浅：保留关键因果链、适用条件、反例与不确定性，只调整铺垫和表达。'
            '先用一两句直白的话回答核心问题，然后沿同一个例子逐层解释为什么。'
            '每段只推进一个要点，通常 2–3 个短句；需要区分多个条件时用短列表，必要时用简短小标题。'
            '不要把多个专业领域、机制和例外塞进同一段。每引入一个概念，都说明它和前文的关系。'
            '核心解释完整后再补一个重要限制；旁支放到末尾作为可选延伸，不突然跳到另一个领域。'
            '类比用于建立直觉，随后解释真实机制和类比不成立的地方。')
