"""Validated hands-on project descriptions shared by the skill workflow."""
import re

# Bump when old unshown task suggestions should no longer enter new deliveries.
TASK_POLICY_VERSION = 5

OUTCOMES = {'fun': ('enjoyed', 'disappointed'), 'useful': ('adopted', 'needsWork')}


FORMATS = {
    'app': 'README.md',
    'tool': 'README.md',
    'webpage': 'index.html',
    'replay': 'index.html',
    'report': 'result.md',
    'skill': 'SKILL.md',
    'script': 'main.py',
    'other': 'README.md',
}


TASK_RULES = """Tide is an energizing, relaxing between-tasks feed — people are already tired from work. Design hands-on build projects that are immediately understandable at a glance, genuinely fun, varied and surprising ("wow, I want to try building that right now!"), with vivid, tangible results you can see, click, hear, customize or share right away.
Hands-on projects do NOT need to connect to the user's work sessions or technical tasks, and they are NOT just mini-games. Great inspiration comes from cool, delightful things discovered on the open internet (cite in externalReferences with direction="连接新发现" when building a playful local version or remix) OR fresh, standalone original ideas (materials="sample", externalReferences=[], direction="连接新发现").
Draw across a WIDE, vibrant spectrum of "wow"-factor builds (purpose="fun" for playful/delightful/creative builds, or purpose="useful" for genuinely charming, zero-friction everyday mini-inventions) — NEVER collapse into only one genre or mood:
1. Instant Shareable Visual / Photo / Meme / Artifact Generators (format="webpage" or "app", purpose="fun"): turn a sentence or photo into something unexpectedly cool and downloadable in 3 seconds — e.g., a vintage newspaper front page, convenience-store thermal receipt, retro cinema ticket, neon signboard, pixel/LEGO/polaroid/manga-halftone/ASCII photo transformer, or witty poster/comic maker.
2. Playful "Aha!" Interactive Explainers (format="webpage" or "app", purpose="fun"): zero-jargon Nicky Case / Bartosz Ciechanowski-style interactive pages where tweaking one thing creates an instant "Whoa, THAT'S why!" moment — e.g., phantom highway traffic jams, why elevators always go the wrong way, how musical chords flip mood in one click, mind-bending optical illusions, gacha pity/compound-interest traps, or auction/crowd dynamics.
3. Retro OS, Nostalgic Hardware & Sensory Magic (format="webpage" or "app", purpose="fun"): clickable Win95 / classic Mac mini-desktop, retro handheld / Nokia / Tamagotchi shell, 4-shot film photo booth, mechanical-switch / typewriter / piano typing soundbox, or inventive quirky clocks and kinetic displays.
4. Witty Everyday Companions & Personal "Wrapped"-Style Visual Showcases (format="app" or "webpage", purpose="fun" or "useful"): lunch-duel / gacha-capsule "what to eat" picker, ambient soundscape mixer with a growing desk plant/pet while waiting for agents, fridge-leftovers recipe roulette, or turning a personal movie/book/coffee/travel list or commit timestamps into a gorgeous scrollable mini-exhibition.
5. Delightful Little Computer & Life Inventions (format="app", "tool", "webpage", or "script", purpose="useful" or "fun"): crisp, joyful zero-friction utilities that scratch a tiny daily itch with instant visual polish — e.g., one-click screenshot beautifier (rounded frame, backdrop, callout arrows, PNG export), safe undoable messy-Downloads organizer, long-article-to-swipeable-pocket-cards reader — plus only occasionally a reusable Agent Skill (format="skill") backed by userSynthesis.actionableWorkflows (distinctSessions>=2).
6. Punchy, Inventive Mini-Games & Tactile Playgrounds (format="webpage" or "app", purpose="fun"): bright, witty, physical, chaotic, deduction, puzzle, rhythm or arcade twists with crisp feel and instant rematch — vary wildly in tone and mechanics instead of repeating quiet cozy sims.
ANTI-MONOTONY & MOOD VARIETY RULE:
- Check past cards carefully: NEVER repeat the same genre, mechanic or aesthetic cliché back-to-back.
- STRICTLY AVOID poetic/nocturnal cliché spam: do NOT default to "深夜 / 午夜 / 夜光 / 夜晚" titles or endless quiet lo-fi soundscape/shop/music-box webpages! Mix bright, humorous, visual, nostalgic, clever, tactile and useful-yet-fun creations across batches.
STRICT ANTI-BOREDOM & ANTI-TRIVIALITY GATE — REJECT both dreary work homework AND lazy tiny tricks:
- REJECT unsolicited boring technical workbenches and overtime homework: NEVER propose dry engineering/infra/research workbenches, synthetic trace-replay sandboxes, metric/rubric perturbation tables, GPU/cluster/cache/routing/scheduling simulators, failure-injection/regression/contract-test harnesses, log/session/citation analytics panels, or mechanical conversions of dry technical articles, papers or debugging sessions into "XXX 沙盘 / 工作台 / 实验台 / 评测台" unless the user EXPLICITLY asks for a technical/engineering tool in requestCriteria.userMessage or requestCriteria.topics.
- REJECT trivial single-formula calculators, unit/cost/TFLOPS multipliers, bare parameter-slider widgets (e.g., GPU equivalent calculators, token cost pages, static rubric sliders, 3-input form calculators), and bare textbook 1-screen physics/math/CA curves without real delight, surprise or craft (e.g., bare double pendulum, Lorenz/Rossler attractors, Fourier epicycle drawers, Gray-Scott reaction-diffusion, Wireworld, plain Conway's Game of Life, Mandelbrot/Riemann zeta viewers, or basic poker/dice odds widgets).
- An artifact must produce a real, working, immediately enjoyable result the user can play, see, hear, customize, use or share. Watching a video, reading an article, discussing a topic or summarizing it is a knowledge recommendation, not an artifact.
Write title, hook and task.deliverable in plain, lively, vivid everyday language focused on the "wow" moment — what you make, see, hear, discover or laugh at — NEVER pad hook or deliverable with dry backend plumbing (such as "synthetic clickstream", "state machine", "data persistence", "pytest regression suite" or "自动化测试").
Calibrate build scope for a capable coding agent (Codex / Trae / TraeX) in one focused session: keep clean modular structure, rich interactive polish (smooth animation/controls/WebAudio/presets/export) and self-checks inside task.steps (2-6 concrete steps) so the finished project works cleanly and surprises on first launch.
Original creations may be inspired by a public internet find, but identify them clearly as a playable/usable local take or new design. Sources support only cited facts or features, not invented claims.
State the strongest specific spark of fun, surprise or delight in task.curiosity. Generic "interactivity", "learning", "efficiency" or "feasibility" are not reasons.
Claims of frequent or repeated work need two independent sessions showing similar user needs, or an explicit user statement about recurrence. Before proposing a skill, check existing skills in firstStep and improve one when suitable.
Session-derived artifacts must not redo completed work; continuing unfinished work belongs to the separate todo path.
Materials must suffice to start: sample means self-contained presets/synthetic assets generated locally with no user files needed; public means supplied public sources; context means supplied conversation content only.
Final gate: would a tired person scrolling Tide instantly understand what this is, go "哇，这个有意思！", and genuinely want an AI agent to build it right now — rather than feeling handed overtime homework, a 50-line slider toy, or the fifth "深夜治愈小网页" in a row? If not, reject it rather than rescuing its title.
No artifact quota: auto may contain only knowledge cards; tasks may return fewer than requested, including none.
"""


def artifact_issue(task):
    """Reject explicit viewing/reading homework without judging topic or format."""
    if not isinstance(task,dict):return None
    result=str(task.get('deliverable','')).strip()
    learning=re.search(r'\b(?:watch[- ]and[- ]notice|guided (?:viewing|watching|reading)|viewing experience|reading (?:experience|exercise)|watching (?:experience|exercise))\b',result,re.I)
    learning=learning or re.match(r'^(?:观看|阅读|看完|读完|了解|学习|讨论|理解|赏析|参观).*(?:体验|活动|练习|文章|视频|电影)',result)
    return 'reading_activity' if learning else None

TEXT_LIMITS = {'deliverable': 180, 'curiosity': 180, 'firstStep': 180, 'doneWhen': 180}
EN_TEXT_LIMITS = {'deliverable': 360, 'curiosity': 360, 'firstStep': 360, 'doneWhen': 360}


def validate_task(value, refs, external, sources, *, language='zh-CN'):
    if artifact_issue(value):return None
    if not isinstance(value, dict):
        return None
    if (not isinstance(value.get('purpose'), str) or value['purpose'] not in OUTCOMES
            or not isinstance(value.get('format'), str) or value['format'] not in FORMATS):
        return None
    if value.get('materials') not in ('sample', 'public', 'context') or value.get('materials') == 'public' and not external:
        return None
    if value.get('materials') == 'context' and not refs:
        return None
    english = language == 'en'
    limits = EN_TEXT_LIMITS if english else TEXT_LIMITS
    step_limit = 360 if english else 200
    clean = {}
    for key, cap in limits.items():
        text = value.get(key)
        if not isinstance(text, str) or not text.strip() or len(text) > cap:
            return None
        clean[key] = ' '.join(text.split())
    steps = value.get('steps')
    if (not isinstance(steps, list) or not 2 <= len(steps) <= 6
            or any(not isinstance(s, str) or not s.strip() or len(s) > step_limit for s in steps)):
        return None
    # Existing knowledge cards may quote either role; task relevance requires the user's voice.
    by_id = {s['id']: s for s in sources}
    flat = lambda s: ''.join(s.split()).lower()
    for ref in refs:
        source = by_id.get(ref['session_id'], {})
        messages = source.get('messages', [])
        if source.get('origin') == 'recommendation':
            first = next((i for i, m in enumerate(messages) if m.get('role') == 'user'), -1)
            messages = messages[first+1:]
        if not any(m.get('role') == 'user' and flat(ref['quote']) in flat(m.get('text', '')) for m in messages):
            return None
    return {**clean, **{k: value[k] for k in ('purpose', 'format', 'materials')},
            'steps': [' '.join(s.split()) for s in steps]}
