# Recommendation selection policy — historical 0.6.20 design

This document records the September 2026 redesign. Its batch sizes and limits are
historical, not current defaults; see README.md and docs/architecture.md for the
current runtime.

The failure was treating a vendor blog, publication and community platform as
comparable recommendation units with exposure quotas. Unseen URLs were mistaken
for new knowledge, repeatedly promoting the same product and applying feedback
about one article to an entire site.

## Selection and delivery

1. Sample permitted sessions with separate weights for active work and generated
   recommendation conversations. Infer concrete interests and familiarity from
   evidence; a work obligation alone is not an interest.
2. Run public search and RSS concurrently. Public queries use public topics and
   objects, not private transcripts. Open discovery spans multiple domains,
   without a fixed interest vocabulary or site exposure quotas. Disabling search
   limits the available pool to configured feeds.
3. Cache each article's topic, central object, knowledge contribution, broad area
   and evidence. Screen unseen recent material first, in bounded batches of at
   most 40 articles. Title sampling decides what to read, not what to recommend.
4. Require a concrete learning contribution and a verifiable contiguous quote.
   Reject maintenance notices, promotion, collections, empty introductions, thin
   restatements and unsupported causal speculation. Write around the strongest
   supported contribution, not incidental background. Both providers use the
   configured model and reasoning effort.
5. Rank by content quality, feedback, exposure and concentration. Deduplicate
   topics, objects and knowledge across URLs and platforms. Domain concentration
   is a ranking penalty, not a hard quota. Publisher concentration is a weak
   penalty; Reddit communities and X authors are separate editorial sources.
6. Exploration avoids topics/objects from the previous 48 cards and those already
   exposed twice. Related discovery may revisit a subject only with new knowledge.
   All public directions avoid repeating the same source or knowledge contribution.
7. Deliver accepted cards incrementally without waiting for more sourcing. The
   historical pipeline targeted 12 cards with at most 24 writing requests, three
   concurrent writers and one bounded supplementary search. Missing related slots
   could use another distinct question/source before increasing unrelated discovery.
   Shortfalls remain explicit; do not fabricate, duplicate or relax evidence gates.
8. Retain a separate 600-card exposure history even when old cards leave the page.
   Negative feedback concerns the relevant subject, not every article from that
   website. Legacy tags can only be reconstructed imperfectly.

## Source-specific implications

| Source | Rule |
| --- | --- |
| Godot / GitHub Blog | No vendor quotas; filter routine releases and promotion; deduplicate the underlying product across sites. |
| Reddit / X | Judge the post's object and contribution; shared exposure history catches reposts. |
| arXiv | Research is not automatically preferred; a narrow paper pool does not constitute broad discovery. |
| NASA | Separate explanations from mission notices, events and promotion. |
| The Marginalian | Require substantive evidence; abstract shared vocabulary does not justify a work connection. |
| Smashing Magazine | Separate explanatory articles from collections and promotion. |
| Hackaday / Ars Technica | Technical relevance alone does not make routine troubleshooting or release news valuable. |
| Atlas Obscura | Judge actual content; source style does not earn a reserved slot. |

These rules do not imply every article was reviewed or correctly classified.
Preserve actual search-result order before truncation so one platform cannot
occupy the entire pool through premature source grouping.

## Validation limits

Deterministic tests cover cross-platform deduplication, feedback scope, diversity,
evidence, cache invalidation, bounded work, failure handling and exposure storage.
Live evaluation must inspect content, objects, source links and successive batches;
a successful model call or a full batch does not prove recommendation quality.

Model labels and lightweight lexical matching can miss synonyms or merge adjacent
subjects. A domain taxonomy supports diversity, not a whitelist of user interests.
Report cold screening separately from cache hits. Search excerpts do not verify a
full article. See RECOMMENDATION_VALIDATION.md for the dated observations.
