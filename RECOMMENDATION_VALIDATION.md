# Historical recommendation validation — 2026-09-27, 0.6.20

This is a dated development record, not a claim about the current release. The
runs used Codex GPT-6 Luna with high reasoning effort, actual search/RSS inputs
and isolated storage retaining exposure history. Original user cards, feedback
and settings were not replaced. See RECOMMENDATION_POLICY.md for the design.

## Failed iterations

| Iteration | Cards | First / complete | Finding |
| --- | --- | --- | --- |
| Initial bounded screening | 10/12 | 20.8s / 204.2s | Sampling spent work on old material; prioritize unseen recent inputs. |
| Revised sampling | 8/12 | 86.2s / 277.6s | Incorrect source IDs/quotes and insufficient replacement material; constrain exact fields and add bounded replenishment. |
| Initial field constraints | 11/12 | 13.0s / 341.1s | Shared schema mutation constrained unrelated title fields. The whole batch was invalid and withheld. |
| Corrected constraints | 12/12 | 18.6s / 331.0s | Adjacent cookware-seasoning topics escaped deduplication; full count alone did not pass acceptance. |

An earlier unbounded indexing experiment exceeded five minutes to the first card
and was abandoned. These measurements are neither cold-start guarantees nor an
SLA. Failed batches remained in local logs and were not written to user data.

## Final consecutive-batch observation

With prior valid exposures preserved, the final run delivered 12/12 cards, all
with external links: first card at 16.9 seconds, complete at 214.4 seconds. It made
14 writing calls without request errors and screened 40 new articles while reusing
other cached work. This was not an empty-cache cold start.

The batch covered four broad areas (history/archaeology, natural science,
society/behavior and technology/engineering), three cards each, from nine
publishers. Pairwise checks found no duplicate topics, objects or knowledge under
the implemented rules, including against the previous valid exploration batch.

Manual inspection included passive ventilation towers, Yoruba tone, atmospheric
flashes in Cherenkov telescopes, mycorrhizal nutrient exchange and seed storage.
Coverage broadened beyond product announcements, but some cards still described
phenomena without enough explanation. Subjective appeal was not considered solved.
Regression examples retained both cast-iron/cookware seasoning and food/sourdough
fermentation overlaps across differently worded titles and websites.

## Checks and limits

104 unit/integration tests, JavaScript syntax checks and whitespace checks passed
at that time. Tests covered source granularity, deduplication, feedback scope,
evidence, cold-work bounds, streaming, source weights, difficulty and remote
sessions. Schema tests kept ID/quote constraints separate from free-text fields;
search-order tests prevented source grouping from crowding out other results.
Browser checks covered search settings, direction labels and generation state;
external images could still time out while card text remained readable.

Links and excerpts are not full-source verification. Model value scores are not
user-interest labels, lexical deduplication is imperfect, and cold sourcing still
adds latency. Insufficient evidence or external failures must leave an honest
partial result instead of fabricated or duplicate cards. Current release results
are in docs/release-validation.md.
