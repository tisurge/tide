# Codex-first source discovery (0.12.0)

Validated on 2026-10-19 using the locally available `gpt-6-luna`, low reasoning,
and live tool searches. No fabricated search links or final-answer citations were
accepted. Measurements include process startup and search, not recommendation generation.

| Run | Queries | Wall time | Results passing existing material validation |
| --- | ---: | ---: | --- |
| Targeted: coding agents / context engineering | 3 | 15.91 s | 22 Reddit, 17 blog-lane candidates, 0 X |
| Open discovery across three lanes | 12 | 14.17 s | 24 Reddit, 20 blog-lane candidates, 0 X |

The open run found, for example, “Why I Build Local-First Software” on
[an author blog](https://bogusyogi.com/blog/why-i-build-local-first-software/)
and a personal digital-life account on
[Miro's World](https://www.miroadamy.com/posts/2026-09-24-reorganizing-my-digital-life/).
These are search snippets, not independently verified articles. Host routing does
not certify author independence: the blog lane also returned general publisher
pages. Existing content screening remains responsible for relevance and quality.

X is an important target but this test did not produce usable recent X material.
The initial unrestricted-date run found X results that failed existing material
validation; adding a 45-day search window did not establish reliable fresh recall.
This path is not a replacement for authenticated X timeline access or a guarantee
of complete coverage. Empty lanes remain empty; other lanes and direct feeds continue.

A nested-subagent probe returned a final completion message without observable
child search-result events in parent JSON output. Production therefore uses three
independent leaf processes, not nested agents whose evidence cannot be collected.
Both per-request concurrency (1–3) and an OS-user-wide three-slot file lock apply.
Query limits are prompt instructions (12 open / 6 targeted); process concurrency,
slot wait time and invocation timeouts are enforced in code. Raw actual queries,
worker failures, duration, usage and lane-matched counts are retained in source caches.

Validation: 485 unit tests passed, including concurrent partial failure, correct
query-cache retry behavior, slot capacity/release, prompt/routing tests and the
existing cache-first serving suite. A fresh standalone skill installation includes
the new policy module. Real search artifacts stay in ignored `.local/`.
