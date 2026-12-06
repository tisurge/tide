# Recommendation sourcing

Tide's sourcing policy is shared by all Skill hosts. Codex, Trae and TraeX supply
execution context, not separate recommendation policies or inventories.

## Precise public queries

The existing session-understanding call emits structured public search intent:
`domain`, `topic` and an optional `focus`. The program builds the broad query from
domain + topic, and a focused query by adding focus. Domain and topic do not
contain task conditions or desired outcomes. This keeps domain disambiguation
without requiring every search to satisfy every constraint. No topic-specific
branch is used. Previously saved complete query phrases remain supported.

Queries pass the existing private-name and public-vocabulary guard. They are not
truncated into a different meaning. Distinct interests get a primary query before
optional alternate wording uses remaining slots; the existing six-query budget
is unchanged. Provider search adapters receive these shared queries. Local material
sampling softly discounts repeated coverage of the same interest, including
concurrent reservations, so one abundant topic does not crowd out other relevant
interests. It does not force irrelevant material to satisfy a topic quota.

Accepted older observations are migrated locally. They do not trigger a full
history reanalysis merely to add the optional field; sanitized subjects and
keywords provide a fallback until new messages naturally update the product.
This preserves caches across agent changes. No additional query-planning model
stage is introduced. The output schema constrains chunk and evidence identifiers
to the current batch for every backend; ordinary evidence validation still applies. Public-web exploration supplies first use when no usable interest query exists yet; it does not require subscription-only cards to fill the first batch.

## Curated subscriptions

The default catalog contains 19 Chinese and 21 English AI and technology
publications, selected according to the active recommendation language. It avoids
subscribing to large numbers of company feeds, community rankings or broad paper
streams. The authoritative list is `src/tide/sources/catalog.py`.

Merely mentioning a website does not subscribe to all its posts. Explicitly
enabled personal subscriptions are retained. Removing a default subscription
removes its cached RSS items from future sampling, not its website from search.
Existing saved cards are not deleted.

## Delivery budget

A content card is subscription-only when all known discovery methods are
subscriptions. Technical relevance, session references and publisher identity do
not establish search provenance. A genuine search hit on a subscribed article
retains both discovery methods and is not subscription-only. Deduplication keeps
the richer article text and the union of actual discovery methods.

At most three subscription-only cards can appear in any ten consecutive content
deliveries. On first use the earliest eligible positions are 4, 7 and 10. The shared exposure
ledger carries the rolling window across invocation sizes, restarts, hosts,
languages and scopes. Replaying a delivery receipt does not advance the counter.
Projects and todos neither earn quota nor get blocked by it. Unused quota does
not force a subscription recommendation.

Sampling also limits subscription material and accounts for active reservations
and unused subscription stock. Missing search supply is not filled with an
arbitrary RSS backlog. The delivery limit is deterministic local code, under the
existing ledger lock, and needs no model call or new user setting.

Below 24 deliverable cards, a refill can start writing from previously approved
excerpts even when only part of a batch is ready. With known interests, cached
subscription articles must match an interest for this shortcut. A 25% boost to their interest-match score favors relevant subscriptions
within the existing material budget. The worker prepares the missing search material
alongside those writers. Explicit topic requests and recent unsearched interests
retain their normal retrieval path. Delivery still enforces the rolling cap.

## Validation (0.18.2)

- Deterministic tests cover domain disambiguation, private names, query budget,
  incremental interests, legacy analysis reuse, discovery deduplication,
  subscription sampling, rolling delivery limits and receipt reuse across Codex,
  Trae and TraeX.
- Real Codex and TraeX runs used synthetic Chinese conversations about LLM
  routing, bird photography and Rust ownership. Each successful understanding
  run used one model call and produced domain-specific search phrases.
- Earlier precise-query probes returned model-routing material in both backends:
  Codex returned 30 search results and TraeX returned 5. These are retrieval results,
  not independently verified research claims or a benchmark of recommendation
  quality. Some TraeX attempts failed evidence-ID validation; isolated later attempts
  passed. The final shared parser additionally accepts exact bare evidence IDs
  while retaining source/visibility checks. Failed evidence was not published.
  Structured-intent runs produced separate domain/topic/focus fields in both
  backends; some broad TraeX searches returned no results, which remain empty
  rather than being replaced by fabricated or subscription-only material.
- Of 35 default feeds, 33 returned parseable content on the first check. The
  Marginalian and Ruan Yifeng timed out or failed transport on the check/retry;
  source availability is not guaranteed. Existing per-source failure isolation
  and cached fallback remain in place.
- A fresh standalone Skill export includes the shared provenance module and
  passes its runtime self-check. Validation uses isolated Tide data and leaves
  original agent sessions untouched.

Final acceptance: 864 tests passed on macOS; release checks passed for wheel,
sdist, source installation, standalone Skill integrity, detached empty-input
completion, contributor language and packaged-source audit.
