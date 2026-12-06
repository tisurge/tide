# Tide runtime boundaries

Skill, CLI and local HTTP adapt requests to the same application service. The Web
server is optional. Cached delivery reads the local ledger; detached workers do
session analysis, retrieval and generation.

```mermaid
flowchart TD
    Clients[Skill / CLI / Web] --> App[Application]
    App --> Feed[Cached inventory and delivery receipts]
    Feed --> Worker[Detached refill worker]
    Worker --> Sessions[Incremental session understanding]
    Sessions --> Understanding[Saved interests, preferences and task states]
    Understanding --> Search[Search and qualify sources]
    Sources[Feeds and public discovery] --> Pool[Local material sampling]
    Search --> Pool
    Pool --> Quality[Reuse source decisions or review unqualified sources]
    Understanding --> Write[Select material and generate cards]
    Quality --> Write
    Write --> Check[Local fields, citations and duplicate checks]
    Write --> Ideas[Review original project ideas]
    Ideas --> Check
    Understanding --> Todo[Local task reconciliation]
    Todo --> TodoCheck[Local evidence and task-state validation]
    Check --> Ledger[Shared inventory and delivery ledger]
    TodoCheck --> Ledger
    Ledger --> Feed
    Feed --> Feedback[User feedback]
    Feedback --> Pool
```

## Runtime ownership

| Owner | Responsibility |
| --- | --- |
| `app/application.py` | Canonical requests, language, selection, feedback and handoff; no HTTP dependency |
| `core/settings.py` | Configuration, migration and revision conflicts |
| `sessions/session_context.py` | Archived transcripts, incremental observations and bounded views retaining original quotations and recent corrections |
| `sessions/user_understanding.py` | Scope-specific persisted interests and needs; no model call |
| `sessions/session_scope.py` | Permitted clients, project scope and exclusions |
| `sources/` | Feeds, public search, excerpts and the persistent material pool |
| `recommendation/generation/evidence_preparation.py` | Collect authorized evidence once and prepare bounded inputs |
| `recommendation/generation/skill_generation.py` | Partition materials into independent shards; generate knowledge and artifact cards, reuse source quality decisions; batch-check factual support and independently review original project ideas |
| `recommendation/quality/card_publication.py` | Local field, quotation, task and duplicate validation; atomic job/preference checks and publication counts |
| `recommendation/quality/preference_policy.py` | Evidence-backed preferences supplied before generation and local invalidation on configuration changes |
| `todos/` | Shared-understanding consumption, reconciliation, language/topic projection and canonical unfinished-work state |
| `feed/` | Inventory, soft diversity, receipts, detached refill lifecycle and cancellation |
| `web/` | Local HTTP adapter, card UI and read-only operation/data inspection |

Source and test modules are under `src/tide/` and `tests/`. The installer has an
explicit runtime allowlist. Source archives include contributor tools and tests;
installed Skills and wheels exclude private state and development helpers.

## Invocation intent

The host supplies the user's substantive request (`userMessage`), a short current
chat summary (`currentContext`) and the observed conversation language. These are
per-invocation inputs, never a new global preference or a session-source filter.
A bare invocation can carry soft background without requiring the user to repeat
it. Explicit language/settings still take precedence over host language.

One normalized request connects cached delivery, detached sourcing, writing and
Todo projections. Explicit prose and topic/exclusion flags constrain generation
and stock identity; unverified general stock is not delivered for a new hard
constraint. Soft context keeps the shared inventory and locally boosts relevance
without a model call or eliminating diversity. If no available card connects to
the current discussion, treat it as a contextual cache miss and prepare fresh
content; retain unrelated stock for later use. Receipt retries freeze the same
arguments and results across hosts. Request-scoped cards may later serve general
delivery in the same source scope and language.

Sourcing overlays transient invocation interests onto the saved understanding
product before query construction and material sampling. Explicit topic filters
focus both search and sampling on those invocation topics; the writer retains
the full understanding product for background and preferences. Writers consume that
same product plus the original request. Summaries are never persisted as quoted
user evidence, durable preferences or confirmed todos. Inventory reads freshness
from the underlying source scope, independently of language and query variants.
A running refill retains its backend; changed context is retained for a successor
instead of spawning competing work or being lost behind the full-stock cooldown.

## Generation and sampling

Normal Web/CLI/Skill refill uses the same direct generation path for knowledge
and artifact recommendations. A model sees permitted user background, current
preferences, request criteria, prior cards and a small material batch. It chooses
qualified material and writes cards in that call. Search includes source qualification; RSS/API and legacy inputs use cached source reviews before writing, with at most eight excerpts per call and three concurrent groups. Original project ideas retain editorial review.
There is no session/article pairing or recommendation rationale.

During first-batch preparation, completed shards release capacity for another
bounded material batch while slow siblings continue. A window admits at most
three preparations and uses the existing six-worker executor and durable model
request ceiling. Every qualified excerpt is assigned to exactly one writer. During cold delivery, already-qualified sources proceed without waiting for unreviewed samples; those samples remain available for later preparation. Cards
publish as soon as their required checks complete; delivery
does not wait for the window to drain. Cancellation still prevents publication.

When subscription quota is unavailable, first-batch preparation uses search and
explicitly supplied evidence, deferring feed refresh to reserve production. This
changes work ordering, not delivery quotas or editorial standards. Completed
unsuccessful material is not resent during the current pass. Approved surplus
beyond a shard's publication limit remains available; none of these scheduling
choices deletes source material or marks unexamined history as analyzed.

Cold analysis keeps the same three-call budget. Once two batches have finished
and verified interests exist, retrieval starts while the last batch continues.
The remaining observations are persisted for subsequent preparation. Empty
knowledge batches do not invoke a writer; if understanding is still updating,
the scheduler waits for that product before consuming more empty recovery waves.
Artifact generation can still use understanding without a public article.
If interest search has no remaining material, unconstrained requests can draw
from public exploration. If the cached selection is also exhausted, a fresh bounded
search renews supply after a 60-second retry cooldown. Primary publishers remain
eligible in the open web lane; unused sources survive refresh. Explicit topics
and user requests remain focused. Exploration uses the same exclusions, evidence
checks, source review and model-call ceiling, and never changes subscription quota.

Each shard receives at most eight excerpts and a bounded projection of saved
interests and needs. Automatic writing does not sample six conversations or require
a session quote. Interest-led public sources can be used directly; public citations
still resolve against supplied excerpts. Interest IDs record relevance without
forcing recommendation rationales or session/article pairing.

Understanding uses up to three bounded calls for an empty first run and two
per incremental update, spreading projects/sessions while reusing persisted chunks. The model returns message IDs; code resolves
evidence. Interests, preferences and real task states are extracted together.
Cross-process leases prevent duplicate analysis, and failed chunks cool down while
other chunks progress. With existing understanding, refill can update it in the
background while generating from saved products. Cold start waits only for the
first bounded understanding batch, not complete historical coverage.

Cached delivery and periodic Web observation can request a background refresh even
with sufficient stock. Unchanged interests cause no writer call; changed interests
can produce a small fresh batch before the old inventory is consumed. At capacity,
fresh cards replace older unshown stock while retaining the historical records. No extra
configuration is required. Discovery merges cached subscription and search results,
prioritizes uncached interest and recent-work queries, and retains the existing per-query search
cache. CLI-backed search remains accounted model work, not a free stage.

Writers run concurrently and publish before slow siblings finish. Model transport
capacity and existing job/call budgets still apply. Source reviews, factual-support checks and original-project reviews share that budget; content cards have no second taste review, pairing or rationale call. Diversity affects
ranking, never eligibility: the old hard 5:1 session/exploration quota is removed.

`material-pool.json` records canonical article identity, content fingerprints,
leases, attempts and explicit rejection reasons. In-flight and used material is
not sampled again. Unselected material remains eligible for later rounds; failed
calls release their leases without rejecting the material. Explicit rejection is
reused for unchanged content; relevance rejection can be reconsidered when user
context changes. English words retain their boundaries during keyword matching,
alongside Chinese bigrams. The pool uses local relevance, sampling history and source
diversity to choose a bounded batch; it does not send the entire corpus to a model. Exact matching historical selection
cache entries are reused locally, without another screening call. An empty sample
advances to other material within the existing budget; it is not reported as global
exhaustion. Only material actually sent to a writer counts as attempted.

Todo recommendations consume action records from shared understanding, reconcile
later events and validate resolved evidence locally. Unchanged understanding is
not sent through a second task-extraction model. They do not require a public article. Preference
suppression affects recommendation visibility, never completion or cancellation.
Language/topic projections are prepared in workers. Feedback and `done` update the
canonical task rather than a disposable card.

## Compatibility and retired functionality

Project/work review cards and operation-summary extraction are removed. Old review
settings migrate locally and historical review records are hidden without deleting
original sessions. Knowledge, artifact and Todo remain supported in both clients.

Historical library adapters (`Pipeline`, `GenerationRun` and related modules) and
offline evaluation helpers remain for compatibility. They are not the normal
Web/CLI refill controller. Their independent quality evaluators may be used in
explicit development evaluations; they are not invoked after every new card.

## Storage and consistency

Settings merge under a cross-process file lock. `skill/skill-history.json` is the
atomic authority for cards, receipts, feedback, todos and jobs. Session transcripts
and analysis use SQLite transactions; retrieval and sampling have separate derived
caches. The Dashboard observes those stores rather than maintaining a second copy.

Publication checks exact supplied citations, structural limits, task fields,
duplicates, active job, source scope and the current preference snapshot.
Growing inferred background applies to subsequent generation without discarding
completed sibling stock; explicit preference configuration changes invalidate old
stock. These local checks do not prove semantic faithfulness or usefulness. Search workers judge source value and evidence during retrieval. Non-search inputs
without current decisions are batch-reviewed before writing. Invalid decisions fail
closed. Content cards reuse approved subject/entity/concept metadata for atomic
cross-writer deduplication and local delivery diversity. Original project ideas
retain their independent editorial check. Knowledge cards also receive a bounded
factual-support check against the same original excerpts used by the writer,
without repeating topic/taste selection. Diagnostics are clipped independently
of strict boolean/index validation. Warm reads never call a model.
Legacy generated cards without a current editorial result are retained for history
but excluded from new delivery; automatic replenishment supplies reviewed stock.
This is a quality gate, not a guarantee: real-model acceptance includes both weak
examples that must fail and substantive controls that must pass.

Opening details or requesting a handoff does not execute a task. Artifact handoffs
use a dedicated workspace; Todo handoffs use the original project. Original
sessions are read-only. Cache clearing includes the material pool and never targets
original session stores, project files or generated work.

## Verification

Run `python3 scripts/test.py` for all tests, or pass unittest module names for a
focused suite. The runner isolates Tide data and model-slot locks, sets source/fixture
paths and the macOS temporary root.
Run `python3 scripts/check_architecture.py` for internal import cycles. Test a fresh
standalone install outside the checkout, real detached completion and cancellation,
all three recommendation types, and frontend interactions. A queued job or mocked
response does not establish a successful real first run.

Maintainers can run `python3 scripts/validate_release_journey.py --bundle PATH --output PATH --context "public discussion summary"` against the actual registry ZIP. It uses real logged-in backends, isolates installation and Tide data, verifies cross-host receipt replay, and cancels its own remaining work. Review the saved display text for semantic quality; a count assertion alone is insufficient.

See [release validation](release-validation.md) for measured runs and limitations.

## Skill host and execution adapters

The Skill passes its actual host as `--agent`; it must not infer this from the
installation folder or session files. `core/clients.py` owns host-to-backend
mapping (`AGENT_BACKENDS`), transport dispatch (`CLI_BACKENDS`) and validated
execution context. Request normalization saves that context in the job ledger.
`execution_settings` overlays the backend in memory for understanding, discovery,
card writers and todo analysis, without writing settings. No process-global host
variable is used, so concurrent clients and detached jobs cannot overwrite it.

To add an agent, add a host/backend entry and an execution method implementing
the existing structured generation/search result contract. Keep protocol-specific
commands, search evidence parsing, timeout/cancellation and errors in its adapter;
never add agent branches to the recommendation pipeline. Register new modules in
the standalone install allowlist. Add a reader independently only if that agent's
history format needs one. Loading a Skill alone is not proof of CLI compatibility.
Test with multiple installed clients, missing selected credentials, detached
execution and all three recommendation types. Existing user scopes remain intact.

Stock, receipts, interests and material products are shared across hosts. Active
jobs keep their original backend and remain single-flight. Job execution context
is not part of content scope or receipt identity. Follow-up actions run in the
current chat after selection; Web no longer routes users to an agent.

Validated session understanding is keyed by analysis schema/prompt and preference
policy, not the execution backend or model. Switching hosts reuses accepted
observations. Compatible older model-keyed caches are promoted once from the
saved configuration; originals remain available for rollback.

## Productive refill continuation

A useful run ending at its wave limit starts a detached successor when the reserve
is still below target. The ledger records the actual successor identifier and
launch status; a retry timestamp alone is never described as scheduled work.
Cancellation, errors, empty supply and a maximum of three automatic continuations
stop the chain. This bounds unattended cost without depending on the Web server or
another Skill invocation. Existing per-job wave/call budgets and per-call timeouts remain; there is no total job-age deadline.
Each run reports its production count separately from reserve completeness.
