# Recommendation quality

Tide's recommendation pipeline shares one policy across execution agents. A Skill
invocation selects the model transport; interests, source evidence, reviewed cards
and delivery history remain reusable across hosts.

## Selecting interests

The existing session-understanding call records learning intent separately from
work state. Curiosity and research can create public search demand. Operational
instructions, capability checks and a memory summary's own caveats cannot. Deeper inspection of existing code remains an operational request, even when
the user says to investigate further. A software domain does not imply a hobby
preference. Stale incidental topics, questions and goals no longer generate search
demand below the shared freshness threshold; explicit interests remain eligible. Those
observations remain available for tasks and context. Older ambiguous topic/goal
records without learning-intent evidence are not reused as search demand.

Cold start samples independent projects and sessions within three bounded analysis
calls; subsequent waves retain the two-call incremental budget. No history is
removed or marked covered merely because it was not selected. Search intent
selection spreads equally relevant domains and sessions before using additional
variants from one conversation. Broad domain/topic queries and optional depth
queries still use the existing privacy guard.

## Reading value before topical relevance

Search, material selection, writing and editorial review share one reading policy.
A card must earn attention independently of being related to work. Ordinary data
flow, component wiring, permission checks and predictable implementation behavior
are not discoveries. A historical beginner question is not a current request for
implementation help. High-quality industrial practice remains welcome: preserve
the consequential constraint, decision and supported outcome or cost together.
Do not invent metrics or turn a source's incidental detail into its main lesson.

## Qualifying sources before writing

Search workers search and judge reading value in the same Agent invocation. They
return source decisions, canonical topic/entity/takeaway labels, value priority and
an exact supporting passage. Code matches URLs against actual tool results and
checks that passage against retrieved evidence. Model-authored links never become
search evidence. A shorter CLI snippet may require a bounded public-page fetch to
verify the passage; that fetch does not add a model call.

Each accepted source also records a concrete `finding` and a canonical
`readerQuestion`. The finding states what the reader actually learns, with its
decisive observation or consequence; a generic evolution thesis, taxonomy or list
of challenges does not qualify just because it fits an interest. Source selection
compares reading payoffs before card prose is written. Research, explanatory
essays, accounts and industrial practice compete on substance, without a format
quota. The writer instructions are unchanged by this selection update.

Search and source review receive at most 20 recent public-source takeaways from
shared stock and delivery history. They receive neither private session text nor
project proposals through this channel. Those takeaways guide complementary
questions, not inferred new preferences. A repeated but worthwhile source remains
intrinsically eligible; repetition is a soft sampling/delivery penalty rather
than a persistent low-value rejection. Independent workers can still choose
different wording for the same question; local canonical-question matching is
conservative and does not guarantee semantic deduplication.

Public-page extraction includes blockquotes, including abstracts published in
that markup. Older excerpt caches are refreshed with the corrected parser.
Inaccessible pages and unsupported document formats can still leave insufficient
evidence; they must not be replaced with model-invented source claims.

Only qualified sources reach automated content writers. RSS, public APIs, supplied
material and older caches without a current decision use the same editorial policy
in a batched source review (at most eight excerpts per call, three concurrent groups).
A failed group cannot discard successful siblings; an all-group transport failure
remains an error, never a negative quality judgement. Decisions are cached by content and policy version,
independently of the execution Agent. Unverifiable search entries are dropped individually,
so one bad link does not discard verified siblings. Missing or malformed batch
entries remain pending and release their leases; only verified entries can reach
writing. Pending entries are neither cached as rejections nor accepted. Existing
run budgets bound retries; transport failure is not a low-quality verdict. Explicit low-value and insufficient
source decisions are recorded; unselected material is not condemned.

When cached non-subscription supply is exhausted, unrestricted discovery can renew public supply
within the existing search/job budgets. Subscription leftovers do not block that
renewal or increase their delivery quota. Immediate empty/error retries share a
60-second cooldown. Open web discovery admits primary sources even when that
publisher also has an RSS feed. Explicit topic requests do not expand into unrelated
exploration. Accepted and unused material survives a search refresh. Open discovery rotates
broad directions and requires concrete subjects; previous recommendations are
repetition hints, never new user interests. These directions are not acceptance
quotas or a topic allowlist.

Content writers preserve the approved takeaway and its conditions, select among
qualified sources and may return no cards. Content cards inherit the source's
priority and canonical labels. A separate bounded factual-support check compares
the actual title/hook with original excerpts, at most eight cards per call. It
does not repeat topic/taste selection or rewrite rejected cards. Complete, correctly
indexed boolean decisions are mandatory; diagnostic prose is truncated for storage
instead of invalidating an otherwise valid decision. Accepted assessments bind to
card content. Local checks validate language, citations, fields, preferences,
duplicates and job ownership. Real acceptance also inspects generated copy.

Original project ideas may have no external source. They retain a bounded editorial
review of the proposed result, feasibility and appeal. This does not add a search
or review call to ordinary reading cards. Todo reconciliation remains separate.

A routine implementation detail cannot pass as unsolicited reading, even if the
model labels it accepted or gives it a high score. Worthwhile industrial lessons,
illuminating explanations, discoveries and appealing experiences may pass. There
is no acceptance quota, and empty results never lower the quality bar. A specialist
result also needs a self-contained question and consequence from its evidence;
formal novelty alone does not establish reading value for a general digest.
An empty-supply recovery waits for the public-search cooldown before taking a fresh
sample. Two bounded retries remain cancellable; empty supply cannot spawn an
unlimited chain of detached jobs.

## Whole-batch variety and upgrades

Accepted cards carry canonical topic, entity and takeaway labels. Atomic
publication checks repeated takeaways against other writers. Local delivery uses
underlying-interest, reader-question and semantic topic/entity fatigue as well as source fatigue, so documentation and an
issue about the same product cannot appear diverse merely because their URLs or
category labels differ. Recent interest/topic exposures also reduce repetition across deliveries. Useful
stock is reordered, not deleted to satisfy quotas.

Generated legacy stock without the current review version is preserved but hidden
from new delivery. Refill replaces it with reviewed cards. Previously delivered
receipts remain historical records. No new setting or installation step is needed.

## Acceptance evidence

The 0.18.10 regression covers editor failure/timeout, invalid decisions, independent
priority, material leases, operational intent, stale incidental search demand,
project/session sampling, repeated-interest variety and lossless bounded copy.
Real Codex (Luna) and TraeX controlled checks rejected the reported game cards and
an overgeneralized claim while accepting substantive, conditioned controls. The
controlled inputs are never production recommendations. Full-package cold start,
upgrade, cross-host replay, model identities and historical verification corrections
are recorded in [release validation](release-validation.md). These observations do
not establish a universal quality score.
