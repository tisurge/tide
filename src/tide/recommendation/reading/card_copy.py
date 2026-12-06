"""Shared writing rules for discovery cards and session-backed continuations."""

COPY_RULES = '''Write every card title and hook as if telling a smart friend the one most interesting thing you just read, in two or three natural sentences.
Lead with the intriguing contrast, surprising result, clever mechanism, or concrete capability that actually makes someone want to read further, rather than a dry paper abstract or metric dump.
Make it effortless to understand on the first read: use plain everyday verbs, one clear idea per sentence, and concrete examples. Translate dense academic or engineering jargon into intuitive everyday words (for example, say "faster and cheaper than almost every baseline" instead of "Pareto-dominates 231 of 246 baseline configurations"; say "one page explains the event to visitors; another helps staff find names" instead of "compare information strategies across scenarios"; say "the task keeps running when the network drops" instead of "maintain execution under exceptional conditions"). These examples illustrate style, not facts or topics to recommend.
Keep attribution natural and brief inside the sentence itself (such as "in one survey", "on this benchmark", "in a simulation", "the authors report", "the team claims")—never use stiff meta-labels like "the paper abstract reports".
NEVER append defensive disclaimers or redundant cautionary tails at the end of a card—no "this is only a snapshot and cannot judge long-term demand", "this is a result on that benchmark", "these results only apply to the tested cluster/dataset/simulation", "these are vendor-reported numbers", "cannot generalize to all models or scenarios", or "further verification is needed". Once the sentence already names the study, report, simulation, or vendor, stop cleanly—never bolt on a trailing clause repeating that the finding is limited.
Only mention a boundary when it is itself a concrete, interesting fact from the source (such as "it breaks on sarcasm" or "it only works on quantized models"). Never invent hype or false certainty, and never pad the ending with filler conclusions or restated titles.
If a term needs a second explanation, use that explanation instead. Omit discoveries whose sources cannot support a concrete account; preserve uncertainty in session todos.
'''


# Headroom for necessary conditions, not a target to fill with prose.
HOOK_LIMITS = {'zh-CN': 240, 'en': 700}


def hook_limit(language):
    return HOOK_LIMITS.get(language, HOOK_LIMITS['zh-CN'])


SUBSTANCE_RULES = """Focus on one sharp, memorable takeaway using only as much text as it needs.
For research and essays: lead with the surprising question, counterintuitive result, or clever trick, then give just the 1-2 numbers or concrete setup details that make it click. Fold any essential scope naturally into that sentence (such as "in 600 simulated tests" or "across 152 paired questions") instead of dumping a full benchmark spec sheet or tacking a limitation disclaimer onto the end.
For open-source GitHub repositories and new AI products/models: name the project or product explicitly, highlight what genuinely interesting or useful problem it solves, and mention the standout design choice or reported performance (attributed simply in-sentence, such as "the developers report...").
For mechanisms and practical techniques: explain intuitively why it works and any surprising catch or tradeoff in plain words, without turning the card into a textbook definition.
For creative projects and everyday discoveries: keep the delight, story, or curiosity front and center; never impose academic framing or caveats onto it.
Use two to three crisp sentences (at most four when genuinely needed). Chinese reads best around 70-140 characters (max 240); English reads best around 35-70 words (max 700 characters). Stop as soon as the core idea is clear and intriguing—never pad a short gem into a dense abstract.
"""
