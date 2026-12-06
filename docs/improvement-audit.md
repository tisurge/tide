# Tide improvement audit

This audit tracks the full improvement scope independently of older release
checklists. Passing an individual stage does not establish that the overall
recommendation experience is complete. Private inputs and execution evidence
stay in ignored local validation directories.

## Release candidate 0.14.0 (2026-11-09)

This release work covers performance, source quality, provider portability,
bounded generation, onboarding, packaging and open-source documentation.
The selected license is MIT. No original Codex sessions were deleted or modified.
All acceptance inputs and generated cards used isolated Tide directories.

### Implemented

- Ordinary generation gives slow background source work one bounded handover;
  explicit stock jobs retain their longer supply wait. The stale deadline fixture
  now follows the runtime deadline.
- Public query checks use an authored bundled vocabulary on every OS. Private-name
  checks remain in place. New installations inherit the top-level Codex model;
  existing explicit choices remain. API reasoning, schema and token parameters
  are configurable without weakening publication validation.
- Light budgets target five cards, two waves, 40 model attempts and four daily
  batches. Shared process locks cap active model transports at 12 per OS user;
  durable per-job reservations include failures. Termination releases capacity.
  Already-stocked light requests do not start empty jobs. First-ready delivery is
  opt-in. Jobs expose attempt limits and publication milestones.
- Unchanged status/jobs polls no longer rewrite the ledger. Parsed snapshots are
  invalidated by file identity and timestamps; callers receive isolated copies.
- UTF-8 model/CLI traffic, Windows read-only liveness, stale-heartbeat recovery,
  configurable client roots and Cursor drive handling improve portability.
- Offline readiness, explicit live probing, sanitized diagnostics, Web data-use
  acknowledgement and generation budgets are available through shared settings.
  Prototype pages require explicit demo mode; their deep links survive reload.
- Bilingual quickstarts, contributor/security notes, MIT license, notices, CI,
  release verification and production-path evaluations are included. Public
  historical excerpts retain their original rights; new holdouts are authored.

### Verification and measurements

- macOS: complete **742-test** runs passed on Python **3.10.10** and **3.13.5**.
  After the final Codex-config parsing refinement, **17 focused tests** passed on
  both versions, including single-quoted models, profile isolation and usage.
  JavaScript syntax, architecture cycles and Git whitespace checks passed.
- Wheel and source archive contain LICENSE and NOTICE; the standalone Skill
  contains LICENSE. Artifact inspection found no local caches, sessions or test
  payloads. Fresh wheel and Skill ran from outside the source checkout. The
  empty-input detached worker exited without model calls.
- A freshly installed standalone Skill made **2 real model requests**, published
  one English card at **18.531 s**, and completed its one-card stock target at
  **18.561 s**. Its launcher and worker both exited. Cached delivery returned the
  card and repeated request ID replayed it without another exposure. Source was
  an explicitly authored leaf-physiology excerpt, with history/network sources
  disabled. This does not measure crawling or a full 48-card refill.
- Production-path evaluation: **8 cases, one run**, Codex CLI **0.162.1** with
  **gpt-6-luna / low**, fixed offline authored excerpts in English and Chinese.
  Five expected positives passed independent source-support checks, entered
  storage and were delivered; three expected negatives were not selected.
  **8/8**, no false acceptance/rejection and no model failures; **11 model
  requests**, **112.048 s** total. Fixture SHA-256:
  `13129d8f7ffaccffaed9bd340e7ae295cc58e4edb6ee05fb2f9042548c5022dd`.
  This small synthetic run does not establish user satisfaction, factual truth,
  multilingual generalization or a quality improvement over the prior model.
- Same-host synthetic ledger benchmark, five status calls per size, no real user
  data: at **10,000 historical receipts (~16 MB)**, median status latency was
  **163.40 ms before / 49.77 ms after** (about 70% lower). At 1,000 receipts it was
  17.81 / 6.53 ms. Old polls rewrote the file; new polls did not. These numbers
  concern repeated in-process status queries, not first-card generation or
  end-to-end assistant latency.
- Browser: source/default preservation, light-budget save, offline doctor,
  sanitized download, Codex/API field switching, demo links, Chinese/English and
  390-pixel layout passed. Final checked Dashboard had no console errors.

### Release boundary

CI is configured for macOS/Linux/Windows × Python 3.10/3.13. Only the local macOS
runs above have been executed here; Linux/Windows remain unverified until the
hosted matrix passes. No public release, tag, push or package publication was
performed. Compatible API request shapes are covered by local transport fixtures;
third-party provider account access still requires the user's live probe.

Reproduction: `scripts/test.py`, `scripts/check_javascript.py`,
`scripts/check_architecture.py`, `scripts/release_check.py`,
`scripts/benchmark_ledger.py`, and `evals/run_cards.py --no-fetch` (billable).
Local reports are under ignored `.local/release-*`; prepared wheel/source
artifacts and installation reports are under ignored `dist/0.14.0/`.

## Scope and acceptance evidence

| Area | Required behavior | Evidence needed |
| --- | --- | --- |
| Recommendation quality | Grounded, diverse, useful cards; history and explicit preferences respected | Real generated cards, source checks, successive deliveries and feedback |
| Skill and CLI | Cache delivery stays local and fast; selected items and overrides behave consistently | Independent installation, process journeys, receipt replay and real detached completion |
| Web and Dashboard | Shared configuration, inventory and feedback; accurate job and item states | Browser interaction, refresh and cross-channel state checks |
| Configuration | Validated updates, scope constraints, preserved defaults and conflict handling | CLI/HTTP/browser edits and concurrent changes |
| Cache and jobs | Bounded production, cancellation, recovery, correct invalidation and durable exposure | Real worker termination/completion and restart checks |
| Chinese and English | Clear interface, output and handoff language; original evidence preserved | Both rendered languages, generated samples and follow-up workflows |
| Architecture | Common operations own validation and storage rules; entrances adapt requests | Dependency inspection and regression journeys across entrances |

## Stage: common operations and cache delivery (2026-10-21)

### Root causes and changes

- CLI feedback parsed deferral times itself, while HTTP passed values directly
  to the todo store. ISO timestamps therefore worked through CLI and failed
  through HTTP; booleans and nonfinite timestamps could escape validation.
  The todo store now validates both aware ISO times and finite Unix timestamps
  before writing. CLI, HTTP and application calls share that boundary.
- CLI separately routed IDs and constructed stores in multiple branches.
  Selection, start and feedback now use the application service; only worker
  and preparation commands use their specialized stores directly.
- Delivery receipt hashes treated selector order as meaningful. Equivalent
  types, topics, exclusions or repeated source flags could reject a retry.
  Receipt identity now normalizes these sets. An existing order-sensitive
  receipt still replays with its original request and upgrades for later
  equivalent retries; a changed constraint remains a conflict.
- Language evidence used source-list order as part of its scope. New evidence
  uses permitted source sets and retains a fallback for the existing keys.
  Invalid recommendation requests are validated before recording language
  observations.
- Inventory read every archived session revision before checking whether any
  eligible card used history. It now filters delivery candidates first and
  queries only their actual session dependencies using the indexed revision
  table. Public-only inventory no longer depends on an unrelated session
  database. SQLite readers close explicitly, and a required unreadable revision
  cache produces an actionable error instead of an uncaught database exception.
- Dashboard treated stored `saved`, `snoozed`, `waiting`, `known` and
  `superseded` values as ordinary delivery. Labels now reflect stored states;
  deferred cards and snoozed todos offer resume, and saved cards do not offer
  another save action.

The pre-existing removal of provider concurrency controls was examined and
reversed after the user delegated the decision. Shared capacity, rate-limit
reduction and request timing remain available to workers and Dashboard.

### Verification

- Final isolated regression: **604 tests passed** using Python 3.10 and
  `TMPDIR=/tmp`. JavaScript syntax and Git whitespace checks pass.
- The new process/store journeys reproduce timestamp, retry, language and
  unrelated-cache failures on the starting commit and pass on the changed
  implementation. They also verify unchanged canonical todo intent, English
  delivered views, explicit completion and stale-receipt suppression.
- A benchmark with 100,000 archived revisions measured empty inventory at
  35.6–42.4 ms before filtering and 0.15–0.20 ms on subsequent reads after the
  change (1.91 ms first read). This measures inventory work, not total assistant
  or browser latency; it is not a universal speed claim.
- Fresh standalone Skill installation, manifest verification and doctor pass.
  Repeated delivery from outside the checkout preserves the same three-card
  receipt. Installation uses the explicit runtime allowlist.
- Real HTTP requests accept ISO and numeric deferral times, reject invalid
  times with 400, and preserve existing state. Browser checks in Chinese and
  English cover save, later, resume, done and reload with the correct labels.
- An installed detached worker using the configured Codex Luna / low model
  generated two English knowledge cards from real cached excerpts about a
  medieval surgical scroll and an instrumented airport runway. The launcher
  exited while the worker remained alive; both cards were published and the
  worker later exited after 8.79 seconds. Exact source quotations were checked against the
  supplied excerpts. Installed CLI delivery, application replay and Web
  rendering all retain those cards.
- That isolated run allowed one generation batch. Its final state is `partial`
  because the daily limit stopped further production after two cards; it does
  not prove a completed 48-card stock refill or a fresh network crawl.
- The Dashboard's existing favicon request returns 404; browser interaction
  and recommendation rendering have no application exceptions.

## Further audit

The complete goal still requires current evidence across recommendation
quality, successive personalized deliveries, artifacts, reviews, source
exhaustion/recovery, configuration and cache lifecycle. Existing release
validation provides leads; those older results must not be silently treated as
proof for the current code. Continue independent stages, verify each stage,
then commit and push it to `dev`.

## Stage: shared behavior scoring index (2026-10-21)

The recommendation ranker and Dashboard report extracted the same historical
card words and source sets once for every candidate. A request-local
`FeedbackIndex` now extracts them once, indexes topic/type/source membership,
and reuses the same scoring operation for ranking and reporting. It keeps
history order for deterministic sums, counts a card with multiple matching
source references once, excludes the candidate's own vote, and rebuilds on
every operation so clearing feedback takes effect immediately.

- A mixed Chinese/English history containing 300 knowledge, artifact, review
  and todo records produced identical per-card scores, rank order and complete
  reports compared with the previous implementation.
- With 600 historical cards and 500 feedback signals, the complete report
  measured 1744.61 ms before and 319.16 ms after; sorting 100 candidates measured
  283.18 ms before and 56.49 ms after. Both outputs were identical. This is a
  controlled scale sample, not a typical-user latency claim.
- The current user's 384 cards and one todo produced an identical report. With
  only four recorded feedback events, timings were 23.52 ms before and 22.23 ms
  after; the benefit grows with feedback history, not merely stored cards.
- The full isolated regression passes **607 tests**. Additional checks cover
  duplicate source references, candidate self-votes, feedback clearing, explicit
  preference precedence and retention of every eligible candidate.
- Fresh installed runtime integrity passes, and its CLI feedback is visible in
  the shared Dashboard history after reload. The browser renders 100 history
  rows, clears that feedback and refreshes the report successfully. A live HTTP
  history response including the large feedback report took 230 ms in this
  isolated sample. No schema, weight, decay, eligibility, model
  call or source access changes are introduced by the index.

## Stage: Dashboard cross-entrypoint refresh (2026-10-21)

Real browser verification exposed that the Dashboard refreshed jobs every five
seconds while keeping delivery and feedback history at its initial snapshot.
CLI feedback only appeared after reloading the page. The history pane now
refreshes on the same timer, when opened, when the tab becomes visible and on
window focus. Requests share one pending operation; unchanged history avoids a
DOM rebuild. History and job refresh share the existing refresh action without
duplicating stock-status requests.

The refresh preserves open card details and feedback explanations, the selected
history tab and unsubmitted settings. Config edits remain under revision
conflict control; background observation does not reload the settings form.

Browser acceptance covers CLI feedback appearing without page reload, open
details surviving that update, switching between settings/history with a draft
count of nine, and a concurrent CLI config edit producing a visible conflict
while retaining that draft. JavaScript syntax and Git whitespace checks pass.
Python behavior is unchanged from the 607-test verified stage.

## Stage: shared job recovery and cancellation boundaries (2026-10-21)

Refill and todo observers previously had separate liveness rules. Todo listing
projected a failed state without persisting it, so a later process could still
see `running`; an exited refill with saved cards became `failed` even though it
had produced usable output. The rich pipeline also wrote final Web batch
metadata after cancellation.

`job_state.py` now owns the deadline, startup grace, process-exit detection and
terminal recovery rules. Refill, todo listing/status, worker heartbeats, job
history and Web projection use that common boundary. Recovery is written under
the existing ledger lock, preserves `partial` when durable progress exists and
sets a retry cooldown without relaunching from an observer. A missing/stale
heartbeat alone does not terminate a verified live process. Late workers cannot
claim expired jobs or overwrite cancelled final metadata. Todo transport failure
after accepted updates retains a partial result.

- A fresh standalone Skill includes the new runtime module and passes manifest
  verification. Actual detached launch, Codex subprocess transport, schema and
  publication were exercised with an explicitly synthetic upstream fixture.
- The first fixture accidentally blocked every partition, so it produced no
  progressive result. That isolated run was observed live and stopped; its
  unsuccessful evidence is retained locally. A corrected fixture immediately
  completed one partition and left another request running.
- The corrected real worker saved three cards before its process was stopped.
  Its process handle was checked before and after termination. Installed CLI
  `jobs` persisted `partial`, retained the three cards and exposed the retry
  cooldown. The cards were then delivered through the installed Skill and
  replayed under the same receipt through HTTP.
- Browser checks show zero active jobs and the same partial history, generated
  count and exit explanation in English and Chinese. The fixture checks process
  behavior and durability; its cards do not establish recommendation quality.
- Regression covers real process exit, startup/deadline recovery, idempotent
  terminal state, preserved progress, cooldown, Web persistence, late todo
  claims, cancellation and late metadata. Existing publication and cache-reset
  journeys remain in the full suite. Final isolated regression: **616 tests
  passed**; Git whitespace and standalone integrity checks pass.

## Stage: automatic refill cadence and inventory policy (2026-10-21)

The Web scheduler called ordinary refill every minute. After unification this
lost the automatic 30-minute interval and would top up any inventory below 48,
even when it exceeded the serving path's low-water threshold. Exhausted input
could therefore repeatedly start jobs after only the short retry cooldown.

The application now owns a distinct automatic-refill operation. Under the
shared ledger lock it recovers job states, checks enabled/onboarded settings,
active work, daily budget and the last persisted job start across all scopes.
It starts card production at or below 24 ready cards, honors the 30-minute
interval across process/server restarts, and uses the independent todo worker
for permitted todo requests. It never consumes a delivery or resumes a cache
paused by clearing. Manual delivery/refill keeps its existing behavior.

An independent installed runtime process started a real detached worker with
no permitted input. The worker stopped without making model calls. A new
runtime process then reported `automatic_interval` and retained the same job
instead of relaunching. Regression additionally covers due restart, changed
scope, full/low stock, active jobs, disabled settings, cache pause, daily budget,
todo-only/mixed requests and the Web scheduler route.
The live Web server remained open for multiple one-minute scheduler ticks and
kept the same one failed job without replacements. Dashboard showed the failed
input reason and no active work. Final isolated regression: **622 tests
passed**; fresh installation integrity and Git whitespace checks pass.

## Stage: common session permissions (2026-10-21)

Todo/review collection used `sources or defaults`, and the session collector
used `roots or default_roots`. Explicitly empty lists/maps therefore selected
default client history. The common todo predicate also treated `history=off`
as an allowed project scope. Knowledge, review and todo paths independently
implemented descendant/project exclusions.

`session_scope.py` now owns permitted source intersection, project identifier
and descendant exclusion, and project/all/off history rules. Knowledge,
todo/review workers, session collection, pipeline sampling and review grouping
reuse it. Empty roots stay empty, disabled Codex sources do not read its title
index, and remote collection receives the same permitted source subset. Explicit
host-supplied context remains usable when local history is disabled.

- The starting commit reproduces both empty-list/map fallback failures. The new
  regression checks empty/omitted/subset sources, history off, descendants,
  project keys, remote subsets and no default client scan.
- Local session-file collection includes the permitted project and excludes its
  private descendant before archival; explicit imported context remains intact.
- A fresh installed runtime was invoked outside the checkout. It retained empty
  roots, processed no todo model input for empty sources and preserved supplied
  context. Separate real detached todo and review workers with no allowed sources
  finished without model calls, cards or todos.
- macOS Cursor depth-sensitive tests pass using `TMPDIR=/tmp`; the default deep
  system temporary directory reproduces the previously documented path-recovery
  failures. No claim of fixing that unrelated path limitation is made here.
- Final isolated regression: **630 tests passed** with `TMPDIR=/tmp`; standalone
  integrity, doctor and Git whitespace checks pass.

## Stage: selected review handoff across entrances (2026-10-21)

The shared `start` operation treated agent-work reviews as artifact tasks and
created a task workspace; shared handoff then rejected them as knowledge cards.
Web already had the intended review flow. Reviews now return the existing
`review_handoff` prompt through start and shared handoff: one item at a time,
read-only verification in the original local project, then the user's choice
before edits. Remote reviews retain their read-only/SSH-gap rules and use a
conversation workspace. Display choices map reviews to start, and the Skill
follow-up instructions explain the same behavior.

Review publication also checks the actual deadline under the publication lock
and records durable progress immediately, preserving partial recovery before
the overall wave counter catches up.

- English and Chinese regression verifies original project, same prompt, no
  artifact directory, remote boundaries, CLI output and expired publication.
- Standalone installed CLI start and both HTTP handoff routes retain the same
  read-only review flow. The browser displays the review and its actual Codex
  link contains the read-only instructions.
- The current-project authorized Codex scan found no usable review sessions.
  The interface journey therefore uses an explicit synthetic review fixture;
  it is not evidence of a real generated recap or its factual accuracy.
- Final isolated regression: **634 tests passed**; fresh installed integrity,
  JavaScript-independent runtime journeys and Git whitespace checks pass.

## Stage: artifact value before publication (2026-10-21)

A real artifact-only run on twelve cached public excerpts returned two tasks
whose promised outputs were a "watch-and-notice experience" and "guided
viewing". Their titles sounded like creations, but their deliverables were
reading homework. Stronger generation rules now require a concrete useful,
creative, expressive or playable result and allow an empty artifact batch.

`artifact_quality.py` owns the independent publication check. It rejects
explicit reading/viewing activities locally, then checks remaining artifacts
with the configured model in groups of at most eight. Manual publish and
background publication use the same operation. Missing, duplicate or malformed
judgments fail closed. Rejected artifacts are counted as
`invalid_artifact_value` and cannot be silently converted to knowledge cards.
Knowledge batches add no artifact call; cached delivery stays local. Policy
version 2 expires older unseen artifact suggestions without erasing delivered
history. The installer explicitly includes the new runtime module, and the
Dashboard shows the check in its validation lane.

- The two real weak proposals were replayed through durable publication:
  both were rejected locally and zero cards were stored. The same public
  materials produced zero artifacts after the improved rules; that is an
  observed empty result, not successful stock replenishment.
- A separate, explicitly synthetic user request for an original bookmark
  produced one real Codex Luna / low artifact. It passed the independent value
  check and preference check. A historical A/B-discussion context produced no
  artifacts; the synthetic positive must not be presented as that user's
  historical intent.
- The real detached worker published the bookmark and exited. Its one-batch
  daily allowance left a `partial` job. Installed Skill delivery retained the
  task and its exact user quotation; browser details and the actual Codex link
  retained the selected-task instructions, original evidence, English language
  and dedicated workspace.
- An original prototype was built only inside the ignored validation workspace.
  Browser interaction changed its pattern color and exported a valid SVG.
  XML inspection confirms a 497-byte scalable image at 40 by 120 mm with the
  requested `#ff5500` stroke. This proves a concrete selected-task journey,
  not the subjective quality of every future artifact.
- Final isolated regression: **640 tests passed**. Fresh installation outside
  the checkout passes manifest verification and performs real-model manual
  publication from a separate working directory. A new manual batch accepts
  the original bookmark; replaying a terminal background job's batch correctly
  fails its job-validity guard and was not counted as successful publication.
  Negative manual publication and
  incomplete assessment tests preserve zero stored output. JavaScript syntax
  and Git whitespace checks pass.

Quality sampling also exposed an independent projected-session bug: a view
keeps `contextVersion` but omits message positions, and preference collection
can try to chunk it after a missing archive lookup. The observed TypeError is
retained as the next separate repair stage; this artifact stage does not claim
to fix session projection.

## Stage: projected session evidence and stable positions (2026-10-21)

The artifact replay exposed a real TypeError in preference collection: a
managed session view retained the full context version but discarded message
positions. When an ephemeral supplied context had no archive entry, collection
tried to chunk that view as a complete transcript.

Preference collection now prefers an exact archived revision and otherwise
uses the view's already validated observations, checking every quote and role
against its visible messages. It does not rechunk or cache cropped text.
New views preserve message positions, timestamps, original project path and
opening-message identity. A follow-up that is the first visible user message
cannot become a generated opening by accident. Legacy views without positions
remain readable. Chunk neighbour selection also uses transcript indexes rather
than original positions, preserving preceding turns when excluded system/tool
records leave gaps in the position sequence.

- The previous code reproduces `TypeError: unsupported operand type(s) for -:
  'str' and 'int'` for a projected ephemeral context. The changed code collects
  the actual saved bookmark-generation view and retains its evidenced rule.
- Regression compares full and projected preference identities, checks legacy
  views, exact archive precedence, absent/altered quotes, assistant-role
  rejection, generated-opening boundaries and filtered-message neighbours.
- An independent installed runtime, invoked from outside the checkout, reads
  the actual old projected batch without an exception. Its cached Skill retry
  returns the original artifact after supplying the exact original criteria;
  changed project/count/input criteria correctly trigger receipt conflicts.
- Final isolated regression: **644 tests passed**; fresh standalone manifest
  integrity and Git whitespace checks pass.

## Stage: public evidence must support the card (2026-10-21)

Continuing the real five-card Chinese sample exposed a failed card: its
Bayesian-statistics introduction cited an authentic sentence about a medieval
anatomy scroll. Exact-quotation validation passed because the sentence existed;
it did not support the statistical claims. This card is a quality failure and
is excluded from successful sample counts.

`evidence_quality.py` now independently checks publicly sourced knowledge
candidates against their actual quotations and bounded surrounding excerpts,
in groups of at most eight. It checks core facts, numbers, conditions,
attribution and explanations. It cannot use a user question or model memory to
fill missing source support. Invalid citations are rejected locally; incomplete
or malformed model judgments prevent publication. Manual, simple-shard and
rich-pipeline publication share the check. Rich generation can retain sibling
cards when an individual assessment fails. The installed runtime explicitly
includes the new module, and live operations label it as validation.

Accepted cards retain a versioned `evidenceSupport` assessment bound to their
title, introduction and resolved citations. Later changes invalidate it. Old unseen
public knowledge cards without this version leave serving inventory; delivery
does not call a model to repair them. Delivered history and existing receipts
remain available. Context-only knowledge and creative artifacts retain their
own separate evidence/value boundaries.

- A real Codex Luna / low replay assessed all five old cards in 9.48 seconds:
  it rejected the statistics/scroll mismatch and accepted the other four
  sourced descriptions. This is a bounded sample, not a universal accuracy or
  latency claim.
- A fresh standalone Skill installation outside the checkout replayed those
  five real proposals through manual publication with the actual model. Four
  cards were stored with assessments; `unsupported_evidence: 1` records the
  rejected card. Installed cached delivery returns two checked cards and two
  remaining cards with refill disabled.
- Regression covers authentic but unrelated quotes, unsupported numbers,
  invalid IDs, incomplete/duplicate judgments, bounded batches, manual durable
  rejection, retained assessments and old-stock expiry with receipt/history
  preservation. The real detached transport regression handles the additional
  check and still publishes before slow siblings finish.
- Final isolated regression: **651 tests passed**. Fresh installed manual
  publication stores the four accepted cards with content-bound assessments;
  installed cached delivery and browser rendering retain the checked cards and
  omit the rejected statistics card. The actual GP32 handoff contains its
  original SDK quotation and source link. JavaScript syntax, catalog JSON and
  Git whitespace checks pass.

This check validates supplied excerpts, not full articles or independently
verified reality. Model judgments can still miss subtle unsupported claims or
reject supported details outside the bounded excerpt. No checker verdict is
presented as measured user interest.

## Stage: successive delivery, HTTP inputs and empty-state truth (2026-10-21)

Two real detached installed workers generated native Chinese and English
knowledge cards from the same twelve cached public excerpts and the permitted
historical discussion. They exited with two Chinese and eight English cards;
both jobs are `partial` because the shared two-batch daily allowance stopped
further production. Public-source support checks and duplicate-material
rejections remain visible. The different counts are retained, not normalized
into a successful full-stock claim.

- Installed CLI delivered one Chinese card and two successive three-card
  English batches. Display-format retries returned the same choices without
  additional exposures. HTTP then delivered the remaining one Chinese and two
  English cards. Ten distinct cards were exposed exactly once across these
  operations; two requested five-card final batches returned only available
  stock. A final source-check replay retained all ten cards.
- CLI save, later, resume and substantive-engagement feedback appear in the
  shared Dashboard. CLI resume appeared without reloading the history pane;
  Web later was read back by an independently installed CLI. English/Chinese
  interface switching preserves native card text and original source evidence.
- The actual English knowledge handoff retains its English opening and source
  excerpts. Browser empty-cache requests show active preparation while queued,
  then the actual budget-exhaustion reason once stopped.

This journey exposed two additional entrance bugs. HTTP limited complete
requests to 32 KB while CLI accepted up to 256 KB per supplied input. The real
110,854-byte request could not replay its CLI receipt over HTTP. The feed
request limit now permits two bounded CLI-sized inputs plus selector overhead;
oversized input is still rejected before reading or mutating state. The same
request now returns HTTP 200 and the original receipt.

Web also always reported background preparation for an empty result, even when
the returned job had stopped. It now distinguishes active, stopped and disabled
preparation using returned states. A full English translation preserves the
actionable daily-budget reason instead of reducing it to a generic failure.

These journeys use cached excerpts, not a new crawl. English is explicitly
requested for the same real Chinese context, not a measured English-user
cohort. The browser's existing favicon 404 and transient connection errors
during intentional isolated-server restarts are not reported as application
success or new product failures.

Manual provider-failure verification also exposed an unhandled RuntimeError:
missing API authentication printed a traceback instead of the CLI's JSON error
contract. The CLI now handles the provider's safe error message, and English
localization preserves the missing environment-variable name and restart
instruction. An independent installed process reproduces the failure as a
nonzero JSON result with no traceback and no published cards.

Final isolated regression: **655 tests passed**. Fresh standalone installation,
manifest integrity, JavaScript syntax and Git whitespace checks pass.

## Stage: publication ownership and portable distributions (2026-10-21)

Candidate publication orchestration now lives in `publication.py`. It composes
artifact value, public source support and preference recovery; preference
extraction/refresh remains in `preference_policy.py`, and structural ranking,
job validity and atomic persistence remain in the store. Manual publication,
simple shards and the rich pipeline import the common owner directly. The old
preference-module entrypoint remains a delegating compatibility wrapper.
[Architecture documentation](architecture.md) records operations, authority,
storage, dependencies and extension/verification rules.

Wheel inspection found that the previous package included all test modules:
`MANIFEST.in` exclusions do not control setuptools Python module collection.
`setup.py` now uses the Skill installer's explicit runtime allowlist and adds
only the three Web/CLI adapters. It also excludes stale Python modules left
in a previous `build/lib` output. Source distributions include the installation
script and its portable resources so wheels built from them use the same list.
Build output cannot point at the source package.

- Fresh Skill manifest verification includes `publication.py`; a real-model
  manual artifact request passes through the new owner. A cached retry of the
  actual live-RSS delivery retains three cards and three exposures.
  A new installed detached worker with no permitted inputs exits with zero
  calls/cards and the actual missing-input failure reason.
- A new wheel and source distribution contain no test modules, personal
  helpers or private cache directories. The wheel includes both independent
  checks and the common publication module.
- A wheel built from the source distribution was installed in a fresh virtual
  environment. Doctor reports zero model calls; the packaged Web server
  returns 200 for Dashboard, shared config with the required local header and
  live-progress JavaScript. The first raw config request without that header
  correctly returned 403 and is not counted as a successful API check.
- The full public pipeline was exercised with twenty actually fetched Aeon RSS
  entries. A real installed detached worker screened sources, wrote cards,
  checked support, progressively published ten cards and exited. It made 34
  recorded model calls; the one-batch allowance ended the job as `partial`.
  First installed delivery returned three cards and seven remaining. Browser
  rendering preserves the three actual source links and English content.
  Replaying those quotations with bare RSS summaries rejects all three locally
  because the summaries do not contain them; the original pipeline's saved
  enriched article excerpts are required for the manual replay. Replaying with
  those actual saved excerpts through the final installed publication owner
  accepts all three cards with no rejections.
- The live-RSS sample covers stories, scientific observations and attributed
  interpretations. It establishes that this pipeline runs through the shared
  checks; it does not prove all generated claims or subjective appeal.
- An isolated synthetic cache lifecycle retains source files and saved history,
  creates its recovery backup, clears derived stock and pauses automatic
  refill. The initial incomplete fixture lacked `createdAt` and was corrected;
  only the complete fixture is counted as lifecycle evidence.

Final isolated regression: **656 tests passed**. Fresh standalone runtime,
wheel/source-distribution install, syntax and Git whitespace checks pass.

## Current acceptance and limits

| Scope | Current evidence | Limit |
| --- | --- | --- |
| Recommendation quality | Real negative artifact/citation failures rejected; original creation and ten-card live RSS journey | Model/excerpt judgments remain fallible; no guarantee every recommendation is appealing |
| Skill and CLI | Independent portable installs, receipt retries, real detached exit, no-model cached serving and JSON provider errors | A cold start can return partial or insufficient stock |
| Web and Dashboard | Cross-entrypoint deliveries/feedback, automatic history refresh, configuration conflicts, source links and actual empty states | Browser favicon 404 remains cosmetic |
| Configuration and permissions | Empty/default scopes, disabled providers, local exclusions, current preference versions and HTTP bounded inputs | Live remote SSH unavailable in this validation; remote boundaries have regression evidence |
| Cache and background jobs | Actual progressive publication, process termination/recovery, budget/cadence, clearing and backups | Daily limits count generation batches, not a hard money/token ceiling |
| Chinese and English | Native real cards, separate stock, repeated deliveries, bilingual status and handoffs | English uses explicit overrides on supplied real context; no cohort study |
| Reviews and todos | Shared read-only review handoff; canonical todo selection/defer/completion journeys | No currently eligible real review session; review UI evidence is explicitly synthetic |
| Architecture and distribution | Shared operations, publication owner, session/job/source abstractions and one portable runtime list | Legacy library facades remain for compatibility |

The earlier completion assessment was withdrawn after the user pointed out
that overall code restructuring remained unfinished. These stages establish
behavioral repairs and local extractions, not completion of the refactoring
objective. The structural follow-up below remains active. Older release notes
remain historical; their counts and quality claims are not substituted for
current evidence. Future failures should extend the independent
checks or shared owners with a reproducing example, and preserve honest
partial/failed results rather than filling a requested count.

## Structural refactoring follow-up: foundation dependencies

The user correctly identified that the earlier changes did not finish the
requested code restructuring. This follow-up remains active. The first stage
removes infrastructure imports through generation/storage facades:

- `ledger.py` owns integrity checks, the shared lock and rollback-on-error
  transactions. Recommendation and todo stores use that foundation; todos no
  longer inherit recommendation preparation, publishing or task workspaces.
- Web ledger projection, behavioral recording and todo refresh/listing reuse
  the shared reader/transaction boundary instead of importing `headless.py`
  merely for a lock or maintaining another card-ledger reader.
- Schemas, local candidate validation, supplied-input parsing, stable session
  evidence and local session sampling have independent owners. Session
  collectors and todo display/generation do not import the full pipeline.
  Existing `headless`, `pipeline` and `recommendations` names retain compatible
  exports while production consumers use the lower layer directly.
- Import regression verifies that eight foundation modules do not import
  `pipeline`, `headless`, `recommendations` or `server`. Four real processes
  increment a shared transaction counter without lost updates, and a failed
  transaction leaves the persisted bytes intact.

The isolated full suite passes **659 tests**. A fresh standalone installation
includes the new modules, passes manifest integrity, replays the real previous
three-card RSS receipt without another exposure, and completes a detached
empty-input worker with zero calls/cards. This is the foundation stage; profile,
public-supply and generation orchestration restructuring remains unfinished.

## Structural refactoring: profiles and connection supply

`SessionProfiles` now owns incremental analysis, evidence validation, chunk
budgets, timing and errors; `ProfileCache` owns request-dependent merging and
pruning. `material_matching` owns anchor and pair rules, and `ConnectionSupply`
owns asynchronous search, screening and pairing. Neither service imports
Pipeline; launch and concurrency policies are explicitly supplied by its adapter.
Existing library tuning constants and patched callbacks remain compatible.

The isolated full regression passes **659 tests** (73.037 s), including the
focused 165-test profile/supply/snapshot suite. A fresh portable installation
passes manifest integrity and doctor with zero calls; all three new modules
import from that installation without importing Pipeline. Pipeline generation
state, allocation and execution remain the next structural stage.

## Structural refactoring: generation state and stages

The original 784-line `Pipeline.run` no longer owns a graph of shared closures.
`GenerationRun` schedules cached early cards, concurrent evidence preparation,
allocation, completion and final accounting. `CardBatch` and `HistoryAllocation`
make card acceptance/budgets and session allocation state explicit.
`GenerationMaterials` owns public pool, landed supply and bounded refill state;
its background refill snapshots policy instead of reading live round state.
`RoundPlanner` has independent bridge/deep/free/review selectors and task/ceiling
assignment methods over one `RoundAllocation`. `CardWorkers` owns bounded
schemas, prechecks, retries, early completion and acceptance callbacks. Policy
and prompts have independent owners. Pipeline retains public adapters and tuning.
Initial and refill pool rebuilding now share one operation with an explicit
search-priority choice. Pool cleanup runs even when preparation raises.

Focused regression passes **200 tests**. Final isolated regression passes
**659 tests** (74.926 s); independent imports cover the new stage modules. A fresh
portable installation passes manifest and doctor, replays the prior actual
three-card RSS receipt with unchanged three exposures, and an empty-input
detached worker finishes with zero calls/cards and then exits.

The attempted one-card live generation did not succeed: the worker was recovered
as failed with no card after its deadline. This is failed evidence, not a passed
journey. A separate real transport preflight returned valid JSON in 8.8 s with
queue time recorded. Earlier saved real-RSS delivery and regression establish
compatibility; they do not turn that new live attempt into a success. Inventory,
job lifecycle and application boundaries remain active follow-up work.

## Structural refactoring: inventory and detached lifecycle

`FeedStore` now composes stock eligibility/exposure balance and refill queue
services over `CardStore`; it no longer inherits the manual Skill workflow.
Evidence preparation and card publication have explicit store inputs.
`SkillStore` retains the old manual API as a compatibility adapter. Card feedback
uses a single read/commit ledger transaction instead of repeated reads.

The refill worker owns only claim/renewal, bounded waves and terminal accounting.
`JobRegistry` owns claim updates and recovery; refill and todo workers share the
same detached launch and heartbeat implementation. `feed_policy` owns capacity
and concurrency values, eliminating the `skill_cache`/`skill_generation` import
cycle. Independent-import regression verifies cache serving does not load
generation or manual/headless facades, and generation does not load the cache.

The final isolated suite passes **660 tests** (75.172 s); the focused 68-test
Skill/cache/application/todo suite includes real detached simulated-transport
completion, cold reset and CLI wait behavior. A fresh portable installation
passes integrity/doctor, replays the actual prior three-card RSS receipt without
new exposure, and a real empty-input detached child exits 0 with zero calls/cards
and the expected failed missing-input result. HTTP/application/global cleanup
and legacy Web-generation separation remain in progress.

## Structural refactoring: explicit Web runtime

`server` import no longer constructs application, recommendation, session, remote,
preview, site and statistics instances. `WebRuntime` owns these services and cache
epoch renewal; a running HTTP server can bind its own independent runtime.
Handlers use that bound runtime; old named service overrides are lazily adapted
for library compatibility. Session/source observation and automatic scheduling
live in the runtime, separate from HTTP parsing/limits.

The focused 26-test HTTP/startup/cache/application suite passes. A real server
with an explicit isolated runtime returns 200 for Dashboard, config and instance
identity. Import regression verifies no default runtime is constructed by import.
The complete isolated regression passes **661 tests**. Physical package/test/asset
organization is the next required stage after the user's directory correction.

## Structural refactoring: physical package hierarchy

Implementation now lives in `src/tide` under core, sessions, sources,
recommendation, feed, todos, app and web. Recommendation has separate rule,
quality, generation, reading, review and legacy directories. Tests moved to
`tests`, Web resources to `web/static`, and the locale catalog to app. Root
Python files are limited to build configuration and two source CLI launchers.
Internal imports use actual package paths, eliminating flat-directory fallback
imports. Seven package-root aliases retain documented historical library APIs.

The installer allowlist now names package-relative modules and parent package
initializers. Skill and wheel use the same nested source list; wheel adds Web
adapters/assets. Build cleanup excludes stale flat assets as well as stale
Python modules. Test fixtures, mock targets, remote parser source extraction,
child launch paths, evaluation scripts and development instructions were updated.

The final regression passes **661 tests** (80.299 s). A fresh installed Skill
replays three actual RSS cards with unchanged exposures, and an empty-input
detached child exits 0 with zero calls/cards. The wheel installs in a fresh
virtual environment outside the source checkout; Dashboard, config, locale JSON
and run-flow JavaScript return 200. The source distribution independently builds
and installs the portable Skill. Distribution inspection contains no private
state or tests and keeps only the small compatibility modules at package root.
Dependency-graph audit identified remaining source and todo/preference cycles;
those and the larger legacy facade are the next follow-up, not declared complete.

## Structural refactoring: dependency and acceptance closeout

RSS catalog/material rules and feed parsing now live below discovery and site
collectors. Todo state/presentation rules and cached query projections live below
the store and worker. These changes remove the remaining source and
todo/preference cycles. `scripts/check_architecture.py` checks internal import
edges including deferred imports, and regression keeps that graph acyclic.
Historical lazy compatibility exports are explicit; production consumers import
the actual owners. The core ledger owns legacy text migration, and the provider
transport delegates public-search planning to the source worker owner. Shared
model slots, rate-limit backoff and queued-time accounting remain intact.

The former 735-line recommendation facade now delegates queue coordination,
streamed batch acceptance/history and reading handoffs to independent owners.
The HTTP handler delegates configuration, source selection and card operations
to WebActions; manual CLI prepare/publish and todo queries use Application.
These changes preserve old library APIs and make the final source hierarchy
reflect actual ownership rather than renamed copies of the old controllers.

Final full regression passes **662 tests** (78.796 s), with all imported historical
public names checked. The independent Skill installation passes integrity and
doctor, replays the earlier real three-card RSS receipt without new exposure,
and its empty-input detached child exits 0 with zero calls/cards. A new wheel
installed in a fresh environment returns 200 for Dashboard, config, locale JSON,
run-flow, inspiration JavaScript and feed status. JavaScript syntax checks pass.

The final real-model journey used previously fetched public RSS/article evidence,
no private history or search, one card target and one batch allowance. The actual
installed detached child **completed, generated one card with two recorded model
calls, and exited 0**. Delivery exposed one card. The Web projection returned that
card with its source link, and an HTTP retry reused the same receipt with exposure
count still one. This supersedes the earlier failed live-generation attempt only
for the final success scenario; the earlier failure remains recorded above.

The requested structural scope is implemented: independent generation stages,
profiles and public supply, shared ledger access, separated inventory/jobs,
application/HTTP boundaries, and physical source/test/asset packages. Compatibility
adapters remain to preserve existing callers. Larger evidence parsers remain
within their cohesive domain modules; this work does not claim model judgments
are infallible or that every future generated card will appeal to the reader.

## Naming closeout: Tide throughout the runtime

At the user's request, the source package is `src/tide`, all imports and
distribution metadata use Tide, and the wheel is `tide-local`. Skill manifests,
runtime directory, defaults, API-key environment variable, headers, browser
state keys, remote wire markers and reading handoff markers use Tide names.
The repository itself retains its existing remote name. Old brand-specific
compatibility paths are removed; explicit data-directory arguments still allow
reading existing user data without automatic moving or deletion.

Renamed-runtime regression passes **662 tests** (82.392 s). Fresh install
integrity/doctor reports `runtime/tide` and default `~/.local/share/tide`. The
installed worker makes two recorded model calls, publishes one real English
RSS/article card, completes and exits 0; delivery records one exposure. Existing
three-card receipt replay keeps three exposures, and the real empty-input child
exits with zero calls/cards. A fresh wheel environment runs `tide doctor` and
serves Dashboard, config, locale JSON and run-flow at 200. The source distribution
independently installs the Skill. Both wheel and source archive scans contain
no retired brand names, tests or private state. Source/docs scan has no old-name
occurrences outside the unchanged repository identity.

Browser validation with playwright-cli confirms the final Tide feed title,
`tideSetup` configuration, actual generated English card and original Aeon link.
The Dashboard renders the six stages, 17 inspectable datasets and zero read
issues. Its only console error is the previously documented favicon 404.

## Selective cache clearing and upgrade repair

Cache clearing now offers four shared categories: recommendations/interactions,
session analysis, public sources and run records. CLI `--only` and Dashboard
checkboxes use the same validated selection; `--all` includes delivery receipts,
feedback, preset seen history, usage counters, legacy projections and cache backups
whose manifest belongs to the current data directory. No new backup is made.
Original sessions, project files, configuration and generated work are preserved.
Web service reconstruction no longer eagerly creates an empty analysis database.
Open feed pages observe recommendation resets, including browser saved/stack state.

Verification: 99 targeted cache, shared-store, session and starter-topic checks
passed, plus the upgrade and source-rejection checks. Isolated browser verification
covered Chinese/English choices, cancel, source-only clearing, full clearing, an
already-visible card disappearing after a CLI clear, and reload without resurrection.
After the reset, the managed cache list was empty; only settings, an empty ledger,
coordination locks and reset markers remained. Fresh standalone Skill installation
and wheel build succeeded. No production cache was cleared for these checks.

Upgrade repair retains a configured old data directory when the new directory has
no configuration/state, recognizes the old installer manifest for a managed update,
and retains source-support rejection counts in wave and job reports.


## Cold-start scheduling and candidate retention (0.13.33)

Personalized first delivery no longer waits for a full subscription refresh. It
uses cached subscriptions and concurrent targeted search; reserve production
still refreshes feeds. The initial wave has bounded candidate headroom (eight
for a five-card request), while the delivery threshold remains the requested
count. Landed searches refresh the unscreened count, asynchronous screening no
longer blocks the next writing round, and old refill snapshots retain newer
search results. A history-only editorial decline no longer suppresses new
external evidence for the same session.

Public screening now accepts supported specialist practices, constraints and
changed behavior. Evidence, relevance and duplicate gates remain in place.
Old negative classifications are reconsidered within the existing budget;
positive caches stay valid. Session understanding requests specific public
search phrases instead of generic subject labels, with unchanged private-name
filtering. The changed understanding prompt naturally refreshes analysis under
the existing cache namespace mechanism, in background only.

Verification: 208 focused checks passed, plus an acyclic import check and fresh
standalone installation. Eight fixed public excerpts retained one item under
the old screening prompt and three under the new one; bare announcements and
thin introductions still failed. This targeted audit is not a general quality
score. The new deep-dive/external-evidence test fails under the old predicate
and passes after the fix.

An isolated empty Tide root reached five eligible generated cards in 181.9 s
(first at 81.9 s), versus an earlier 338.4 s observation. An intermediate build
took 239.3 s; diagnostic runs deliberately stopped before completion are not
counted as successful measurements. These live runs include model/search
variation and concurrent production load, not a controlled latency benchmark.
The installed Skill delivered the five cards in 0.296 s with no refill or presets.
The timing job was stopped at five; full 48-card completion was not remeasured
here. Original agent sessions and production caches were preserved.
