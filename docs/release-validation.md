# 0.18.24 — Cold delivery, retries and detached workers

The November 19, 2026 audit started at `45a7424` (0.18.23). Both versions ran on
macOS from empty, isolated Tide data directories. Each live search used the
normal mixed five-card request, Chinese conversation language, a reserve target
of 96, and the default model-call and wave budgets. Codex had no configured
session sources. TraeX could read three authored Claude Code sessions about
conservation, public transit and string instruments. Neither run supplied
articles. Each used public search and an authenticated model CLI.

The foreground read through the standalone Skill on 0.18.24. An independent
wheel CLI replayed each receipt using the other agent. Timings include process
startup and waiting for the delivery. The backends ran concurrently and saw
different live search results. These individual runs show the experienced wait
and provide no estimate of a typical latency or a production success rate.

| Scenario | 0.18.23 delivery | 0.18.24 delivery | 0.18.24 cross-agent replay |
| --- | ---: | ---: | ---: |
| Codex, no history, first five | 631.4 s | 353.5 s | 0.8 s |
| Codex, same inventory, next five | 483.4 s | 1,032.0 s | 1.0 s |
| TraeX, three example sessions, first five | 270.6 s | 366.0 s | 0.2 s |

Both Codex batches had five distinct IDs and no overlap. All three 0.18.24
receipts replayed with identical display text and choices. The public-only
ledger recorded ten exposures and the example-session ledger recorded five.
All 15 delivered cards carried public references, editorial reviews and saved
factual-support assessments. These are recorded checks on the cards.

The second Codex batch took over 17 minutes. Its first refill worker finished
with nine published cards in total, five already delivered. The subscription
balance policy held one of the four remaining cards, leaving three eligible.
A second worker exhausted its sample without publishing. A third added a card
and the batch met its threshold. At delivery the quality cache held 74 source
assessments, including 58 marked insufficient evidence, six marked low value
and ten accepted. This run still shows a substantial wait for fresh supply.

### Recovery and state checks

- Two cold clients waiting on the same request both received the identical five
  cards after a controlled publication. The ledger contained five exposures.
  Previously the second client kept reporting zero after the first consumed
  the batch. A separate real-model test terminated the waiting foreground,
  confirmed its detached worker remained active, and recovered the delivery
  through the other client with one exposure.
- Cancelling a worker in a 45-second retry delay took 45.03 seconds from the
  cancellation record to process exit on the baseline and 3.10 seconds with
  the fix. Starting an extra worker for a running refill or task scan retained
  the original process ID and job state.
- Reversing completion order preserved both concurrent search result sets
  and the latest search metadata. A late failed article fetch preserved the
  successful cached text. An empty source pool under an active search cooldown
  skipped two repeated preparations in the same wave.
- A browser with session storage denied retried a delivery after its committed
  HTTP response was dropped. It reused the same request ID. Changing criteria
  produced a receipt conflict and a subsequent click succeeded with a new ID.
  A rejected task handoff for a knowledge card left the ledger and task
  directory untouched. A valid artifact handoff recorded its start.
- In an independent run with ten authored source fixtures, a fresh installed
  CLI started a detached Codex refill against a target of five. It finished
  in 63.8 seconds with five unread cards, six model requests, one wave and
  `completed/stock_filled`. A cache-only read delivered all five. A repeat
  returned identical cards. The live-search runs stopped background work after
  the requested deliveries, so they do not establish time to fill 96.
- An isolated managed installation upgraded from 0.18.23 to 0.18.24. Both
  the CLI and its installed Skill passed runtime doctor and replayed a saved
  five-card receipt with identical display text. Settings remained
  byte-for-byte identical and the ledger still held ten exposures.

### Automated verification

The complete source suite passed all 1,068 tests on Python 3.10.10 and
3.13.5 on macOS. The runs used `python3 scripts/test.py` and took 336 and
333 seconds respectively. To rerun the regressions for these changes:

```sh
python3 scripts/test.py test_skill_wait test_job_lifecycle test_search_policy \
  test_article_text test_generation_scheduling test_stack_history test_http_feed_inputs -q
```

A clean Git export built the wheel, source distribution and Skill archives.
The release check installed the rebuilt distributions, checked the standalone
Skill, and observed a detached empty-input job finish without model calls.
The JavaScript syntax, import-architecture and repository-language checks
also passed. Native Linux and Windows runs were outside this audit.

# 0.18.21 — Codex cold delivery and continued refill

The preceding Codex run was stopped while running at four cards. Its seven
research observations were too old to qualify for personalized retrieval.
Session analysis now cycles projects within recency bands based on the user
turn or summary timestamp. Older chunks remain eligible for later coverage.
On cold replay, Chinese search plans also reached keyword APIs that skip
queries without Latin letters. Automatic generation now selects the existing
privacy-checked bilingual terms for those APIs when the planned query is
incompatible. Public web searches retain the original plan.

The final registry ZIP bootstrapped an empty installation and empty Tide data
directory using the logged-in Codex backend. A normal mixed invocation returned
five cards in 452 seconds. A TraeX receipt replay returned the identical five
in 0.8 seconds. The detached job ended completed/stock_filled with 17 published,
five delivered and 12 available against a test reserve target of eight. All 17
cards carried editorial and factual-support records. The source suite passed
1030 tests on repeat. The first suite run had two TraeX fixture errors reporting
a stopped service. Their intermittent trigger was not established.

# 0.18.20 — Recover cold understanding failures without losing the run

Incident: on 2026-11-19, a native Trae invocation ended after about 196 seconds
with no cards. All three initial session-understanding calls exceeded 180 seconds;
search and writing never started. The worker then replaced its attempted-wave
count with zero. The original Tide ledger and analysis cache were preserved
before diagnosis; Agent sessions were not reset.

The TraeX adapter now uses the existing one-chunk, 60-second bootstrap stage
until saved observations exist. Codex/API and warm incremental analysis keep
their original larger batches. Transport limits are separate from shared
evidence semantics. Chunk identities, evidence validation, source quality,
card factual checks, model defaults and call budgets are unchanged. Only one
understanding future is in flight per worker. Failed chunks retain their normal
cooldown; verified siblings remain reusable. When all remaining chunks are
cooling down, recovery observes their retry time instead of spending its retries
on empty scans. With other eligible chunks, recovery proceeds immediately. A typed preparation failure receives
up to two fresh bounded recovery attempts inside the same job. Pending or cooled
down analysis must not masquerade as an empty interest profile and silently
substitute unrelated material. Exhausted retries remain an explicit failure.

Attempted waves are counted before preparation. Failed-job diagnostics include
background analysis calls. Successful terminal updates clear obsolete current
error fields while retaining the attempt timeline and call records.

A real replay using the saved session archive found two successful small calls
and one 60-second timeout (61.0 seconds overall). A separate large-batch replay
took 120.7 seconds, completing ten chunks with two evidence-validation errors.
This is not a controlled latency benchmark: service variability and different
batch sizes prevent attributing the original three timeouts solely to input
size. The confirmed TraeX defect is the unused bounded bootstrap path and immediate
terminal handling of a resumable analysis failure, not a proven login/network
outage. The same CLI completed a minimal authenticated probe in 4.56 seconds.

Three regressions fail on the previous implementation: cold batch shape,
attempted-wave accounting, and bounded recovery. They pass with the fix. Further
coverage checks shared in-flight analysis, cooldown semantics, successful retry,
retained timeout diagnostics and cleared terminal errors.

Live recovery in the original local Tide installation (no cache reset, Trae
host selecting TraeX) reproduced one bootstrap timeout. The same job recovered
on its second wave, delivered five at 288.4 seconds, and completed with 13
published / eight unread cards in 537.8 seconds. All 13 retained editorial and
factual-support records. The final package then preserved the identical receipt
when read through Codex and completed another real refill to nine unread cards,
with no terminal error. The production target remains 96; eight/nine were
explicit bounded acceptance targets restored immediately after enqueueing.

The final registry archive has 11 files; its runtime changes match the source.
Packaging checks passed wheel/source/sdist/standalone installation, offline
health, detached empty-input completion and the 301-member distribution audit.
The source suite passed 1028 tests; all 68 targeted regressions also passed
against the installed final wheel. These checks do not establish a universal
recommendation latency or subjective-quality guarantee.

A candidate that reduced cold batches for every backend was not published:
its Codex run had only three cards after 1163 seconds when stopped. This is not
causal proof that batch size alone caused low yield. The final version preserves
Codex's previous batch shape instead of generalizing the TraeX limit. A further
Codex cold run produced 4 cards in 754.4 seconds before the acceptance run
was stopped; it did not meet the first-five criterion and is **not a passed
full-chain acceptance**. Understanding completed; later qualified supply and
writing remained slow. This release fixes the reproduced TraeX interruption;
it does not claim to resolve cold-start latency across backends.

Final-package TraeX refill completed again with ten unread cards and no terminal
failure. Original local recommendations, analysis caches and failure evidence
were retained. No Agent session, memory, login or unrelated cache was reset.

# 0.18.19 — Consistent publication, cold delivery and background lifecycle

Validated on 2026-11-18. The audit covers cold installation, both model backends, native Trae desktop
invocation, first delivery, shared receipt replay, continued refill, terminal
status, upgrade and scoped cleanup. No quality gate was relaxed to fill inventory. Model defaults are unchanged;
there is no total job-age deadline.

Publication now commits its per-job receipt with the accepted cards. A crash
between publication and the generator return cannot erase the visible count;
replayed batches and duplicate activity events do not count twice. Optional
progress-log lock contention no longer turns useful model work into a failure.
Cold waiting counts only the card types the request can actually receive,
including multi-item todo-only requests.

A real Codex candidate run reproduced an additional race: background session
understanding refreshed inferred preferences while a writer was running, causing
valid results to be rejected solely because the snapshot version changed.
Publication and delivery now use the same compatibility rule. Explicit user
configuration changes still invalidate stale work, including a change between
precheck and ledger commit. That race fix adds no model call.

A prolonged real run also exposed open-search drift: eight queries all returned
to Antarctic subjects copied from prior recommendations. Open discovery now
rotates broad retrieval directions independently of past output, while asking
for concrete named subjects. Targeted interest queries retain their domain
anchors. Search budgets are unchanged, and source/card checks remain in place. A policy
version refresh applies this to existing caches without throwing away unused
materials. On the same repetition context, a real four-query probe covered four
different subjects in 23.3 seconds; its 44 raw hits were not treated as 44
qualified sources (one accepted decision, three pending evidence).

The first cold run exposed a specialist formal-mathematics result accepted only
for its counterintuitive property, with no self-contained reader payoff. Shared
taste policy 5 now requires an intelligible question and consequence from the
evidence; it does not exclude mathematics or unfamiliar fields. A real Luna
re-review of the same three sources rejected that result and retained both the
agent-delegation experiment and the first-hand coding account in 18.4 seconds.
The rule runs in existing source/card screening; no extra production call is added.

The native-path sample then exposed an unsupported causal paraphrase despite
source approval. Automatic generation now runs the existing independent factual
support check against the original bounded excerpts, in batches of at most eight
cards. It does not repeat topic/taste selection or rewrite rejected cards. Source
quality alone is not a factual seal on a subsequent paraphrase. The real failed
card was rejected in 9.7 seconds; a new integration regression confirms that a
source-approved unsupported writer claim never reaches the ledger. Accepted
cards retain a content-bound assessment. Empty/project-only batches add no
factual-check call; malformed assessments fail closed. This adds one bounded
call per nonempty knowledge batch, explicitly trading a small amount of latency
for factual verification.

TraeX additionally returned a complete boolean verdict with a diagnostic over
300 characters; the old validator rejected the whole assessment. Diagnostic text
is now bounded at storage without changing its verdict. Missing/duplicate indexes,
non-boolean votes and incomplete batches still fail closed. Both accept/reject
long-reason cases have a regression; the real TraeX recheck rejected the unsupported
card in 10.9 seconds.

Final long journeys use an explicit **12-card unseen reserve** to exercise the
complete cold-delivery/refill/terminal lifecycle at bounded acceptance cost. This
is a test configuration, not a change to the shipped **96-card** reserve default.
Superseded 96-target candidates were stopped to fix findings and are not counted
as successful reserve completion.

- All 1020 tests passed (283.019 seconds). Architecture, ten JavaScript syntax
  checks and whitespace checks passed. The publication, cold-wait and preference-race regressions were also
  reproduced on the pre-change implementation.
- The final installed runtime passed a real hard-exit experiment immediately
  after committing a fixture card. Recovery retained one card, reported one
  generated card, and classified the job as partial with worker_exited. This is
  a process/ledger experiment using validated fixture content, not a live-model
  quality evaluation.
- Release checks passed wheel/source/sdist/standalone installation, offline
  doctor, detached empty-input completion and the 301-file release-member audit.
  All 11 installed Skill files and 137 installed Python modules matched the
  release package. Session-understanding failures retain their real reason and
  are translated in the Chinese display, including TraeX structured-result errors.
- The installed Web server served its pages and real jobs/status/pipeline APIs;
  visible job counts agreed with durable publication. No generation was started
  by those read-only HTTP checks.

- Upgrade from 0.18.18 to this final wheel passed with three managed client
  entrypoints sharing one runtime, a retained data-file checksum, and zero model
  calls from installation/self-check.

Final-package live journeys (three concurrent acceptance runs, not an isolated
latency benchmark) all completed naturally:

| Entry | First published | First five | Full run | Published / unread | End state |
| --- | ---: | ---: | ---: | ---: | --- |

| codex | 219.029s | 788.83s | 1745.4s | 17 / 12 | stock_filled |
| traex | 304.873s | 506.678s | 1058.9s | 17 / 12 | stock_filled |
| desktop | 228.06s | 648.769s | 1347.4s | 17 / 12 | stock_filled |

All 51 knowledge cards carried factual-support assessments. The first batches
included model delegation/planning evidence, art, history, perception and natural
phenomena rather than routine implementation snippets. This is sample review,
not proof that every future recommendation will suit the reader. Unsupported
candidate paraphrases were rejected in all three journeys (2 Codex, 4 TraeX,
5 desktop); accepted source selection was not treated as approval of a writer's
later explanation.

The native Trae conversation displayed all five exact returned titles and the
follow-up invitation. Its original `show --keep-alive` command stayed running
while reserve cards were published, then exited with code 0 after stock filled;
native metadata recorded `target: sandbox`. Reading the same native receipt via
Codex and TraeX took 0.157s and 0.208s respectively, preserved the five IDs and
consumed no second batch. Each CLI journey also passed cross-host receipt replay.

Codex calls used gpt-6-luna. Trae/TraeX search recorded requested=auto,
selected=DeepSeek-V4.1-Flash, fallbackReason=auto_not_in_catalog, following the
approved compatibility policy. No Agent login or model settings were changed.

Known limit: first-five cold latency remained 8.4–13.1 minutes in these concurrent
runs. This release does not claim to have solved cold latency; factual checking
adds one bounded call per nonempty knowledge batch. Warm receipt replay remained
subsecond. Production's 96-card default was not exercised to exhaustion by these
12-card reserve acceptance runs.

Final registry ZIP SHA-256:
`477816d555133e7cfdd779b541cdf3704e25ff586e8c5e6738a25f72d46d7ea4`.

Post-publication cleanup removed the local shared CLI/runtime, Codex/Trae/TraeX
Tide entrypoints, Tide-specific registry/Python caches and identified Tide state
from previous acceptance runs. Source code, release archives and validation
reports remain. All **110,454 inventoried native Agent files** were still present;
no native session, memory, authentication or configuration file was modified by
cleanup. No targeted installation/cache path remained and `tide` was absent from
PATH. Tide was not invoked again after reset.

# 0.18.18 — No total job runtime deadline

Validated on 2026-11-17. A live 0.18.17 refill had published 68 cards and used
139/300 model requests when its heartbeat stopped 3597.8 seconds after creation.
The native desktop command ended after 3603.0 seconds; persisted recovery recorded
`failure.reason: job_deadline`. The one-hour age check also blocked publication,
metadata and todo-view writes, and the desktop monitor imposed its own total cap.

- Removed elapsed-job limits from recovery, heartbeat renewal, publication,
  final metadata, todo projections and desktop keep-alive. Legacy batch
  `jobDeadline` fields no longer invalidate an otherwise active job.
- Startup grace, heartbeat/process liveness, cancellation, per-call timeouts,
  model-request budgets, wave limits and bounded continuations remain. Search,
  recommendation selection and quality thresholds are unchanged.
- A real detached Python process aged its job timestamps by eight hours, renewed
  its claim, published an evidence-validated fixture card with an editorial
  review, and completed normally. This is a simulated-age boundary regression,
  not an eight-hour soak test or a fresh live-model recommendation-quality run.
- Additional regressions cover a day-old todo, late rich-generation metadata,
  todo projection publication, desktop monitoring beyond its former total cap,
  cancellation, stale heartbeat, dead workers and child reaping. All 28 focused
  tests passed against source, the packaged wheel outside the checkout, and
  the upgraded normal local runtime.
- All **1010 tests passed** in the final full regression run.
- Wheel/source/sdist/standalone installation, release-member audit, detached
  empty-input completion, architecture and JavaScript checks passed.
- Normal local upgrade to 0.18.18 passed the offline doctor; all 137 installed
  Python modules matched the release wheel. All 68 pre-existing card IDs were
  retained. Original Agent sessions, memories and settings were not reset.

# 0.18.17 Trae desktop execution and post-delivery refill

Validated on 2026-11-17 using the actual local Trae desktop workspace, normal
shared runtime/data paths and the final registry ZIP. No permission settings
were changed. Native command metadata recorded `target: sandbox`.

- The search failure was reproduced before model execution: TraeX app-server
  tried to initialize SQLite in the native CLI directory before applying the
  ephemeral thread option. Giving app-server its own temporary `sqlite_home`
  made the same initialization succeed. Authentication stays in its original
  directory; no credentials or native session databases are copied or removed.
- Removing the blanket desktop guard alone was insufficient. A first candidate
  delivered five cards in 305 seconds, but its refill worker disappeared when
  the command ended. The desktop Skill now uses `show --keep-alive`: delivery is
  flushed immediately, while the existing command watches its own bounded jobs
  and continuations. Completed child processes are reaped; cancellation and
  existing job deadlines still end the wait. No extra model stage is added.
- The final package prepared five real cards in **252.877 seconds**. The native
  desktop conversation export contained the exact returned display, including
  links and the follow-up invitation. The same job continued to **11 saved
  cards**, leaving **6 unseen cards**, with a live worker and renewed heartbeat.
  This is evidence of first delivery and continued refill, not a claim that the
  entire 96-card reserve was filled or that every topic is interesting.
- Codex and TraeX replayed the same receipt through the shared installed CLI in
  **0.267 s / 0.120 s**. All five IDs, ordering and card text were unchanged.
  The snapshot-only todo warning was absent on replay; this is not represented
  as byte-identical diagnostic text or a new cold-generation test for Codex.
- TraeX 0.215.0 search recorded `requested: auto`,
  `selected: DeepSeek-V4.1-Flash`, `fallbackReason: auto_not_in_catalog`.
  The account still does not advertise Auto; this run is not labeled Auto.
- **1006 tests passed**. Regressions cover writable per-search SQLite and cleanup,
  actual unusable local-state paths, delivery flush before job monitoring,
  bounded continuation tracking, dead workers, cancellation, and real POSIX
  child reaping. Packaging checks passed wheel/source/sdist/standalone imports,
  detached empty-input completion and the release-member audit.
- All **11 registry files** and **137 installed Python modules** matched the
  tested package. Recommendation selection, quality gates and budgets were
  unchanged. Registry ZIP SHA-256:
  `bc5a4f28997e521b0b57a224746c92f4c48796e5641a4b3d8a76333ff95b339f`.

# 0.18.16 TraeX search selection and detached-worker reliability

Validated on macOS with the official TraeX updater moving the local stable CLI
from 0.214.1 to 0.215.0. Neither local model catalog advertised Auto; explicit
`auto` and `Auto` thread requests were rejected as unresolved model metadata.
This is evidence for this CLI/account, not a universal claim about every rollout.

- Search now requests an advertised Auto model, including paginated catalogs and
  model aliases. An unavailable Auto falls back once to the configured/account
  model and records the reason. Explicit non-Auto search overrides still win.
  Real 0.215.0 search returned original tool results with the recorded fixed-model
  fallback; it is not reported as an Auto execution.
- Original desktop command records showed restricted writes to native CLI
  migration locks, model caches and SQLite sidecars. The original abrupt worker's
  terminal signal was not retained, so a specific killing mechanism is unproven.
  Tide now checks the observed macOS sandbox executor before enqueueing and asks
  for the same command via the host's normal permission mechanism. Tests include
  the exact remapped executable shape observed in a real sandbox. No permission
  rules, native sessions or authentication settings are modified.
- A source-level desktop host execution delivered five cards and continued to
  eighteen new cards (thirteen remaining after delivery). Its command record was
  `target: host`; it must not be represented as sandbox success.
- The first final-package journey was interrupted by about sixteen minutes of
  system sleep. Wall-clock heartbeat recovery and transient save contention
  ended the wait. Monotonic heartbeats and bounded cold-wait/heartbeat lock retries
  now have dedicated regressions. Model budgets and quality gates are unchanged.
- 997 full-suite tests passed; additional focused tests cover an Auto alias on a
  later catalog page and a real SIGTERM retaining six already published cards.
  Final packaging passed wheel/source/sdist/standalone imports and integrity,
  detached empty-input completion, and release-member audit (301 files, zero
  high-signal findings). An isolated 0.18.15 to 0.18.16 upgrade preserved settings
  and a data sentinel.
- Final desktop UI revalidation resumed on 2026-11-17 after unlocking. The
  published wheel correctly detected the native command sandbox and returned
  `host_execution_required` before creating Tide state. Execution metadata
  confirmed `target: sandbox` and exit code 1.
- The unchanged registry launcher could not initialize its isolated uv cache
  from that sandbox (permission denied, exit code 2). On continuation, the
  desktop agent reported that its current Shell tool exposed neither a host
  switch nor a host approval entrypoint and stopped. No host retry was observed.
  Thus desktop first delivery and continued reserve refill remain **unverified
  for this tool configuration**; screen unlocking did not resolve the execution
  capability limit. No sandbox rules were changed. The isolated test launcher
  and extracted package were removed; native sessions were retained.

Final registry-ZIP journeys used isolated Tide state, real native history/login,
no injected current-context summary, normal mixed delivery, stock target **8**, and
unchanged production wave/call budgets (24 / 300):

| Host | First five | Final generated | Remaining reserve | Final job | Model requests |
|---|---:|---:|---:|---|---:|
| Codex (gpt-6-luna) | 769.6 s | 13 | 8 | completed at 1067 s | 122 |
| Trae / TraeX (account model) | 183.4 s | 14 | 9 | completed at 333 s | 21 |

Both first-delivery receipts replayed unchanged through the other agent. Reserve
completion happened after foreground delivery without a manual refill command.
TraeX searches recorded `requested: auto`, `selected: DeepSeek-V4.1-Flash`, and
`fallbackReason: auto_not_in_catalog`. All 137 packaged Python runtime files
matched the tested checkout. Recommendation rules, source screening, writing and
quality thresholds were not relaxed. Codex's cold-start latency remains poor in
this sample; this release does not claim a speed improvement or universal quality
improvement from these two live runs. The earlier host-execution probe is not
final-package desktop UI proof; the subsequent desktop capability limitation is
recorded above and must not be counted as an end-to-end pass.

### Normal local installation follow-up (2026-11-17)

The user requested repeating the test with ordinary local paths rather than
isolated test directories. Trae desktop installed the marketplace Skill into its
current workspace, bootstrapped the default shared runtime and passed
`doctor --agent trae --runtime-only` with version 0.18.16. This disproves a general
installation failure: the preceding isolated-directory write failure did not
reproduce with the normal install paths.

Desktop `show` still exited with `host_execution_required` from Tide's own guard;
execution metadata confirmed a sandbox command. The current desktop tool did
not expose a host retry. This is a real desktop-entry limitation, not proof that
generation itself failed, and remains unresolved by changing the install path.

Running that installed launcher from the local terminal with the Trae backend,
default data paths, real history, no injected current context and the unchanged
96-card reserve target returned five real Chinese cards in 339.5 seconds. After
foreground delivery, generation continued from eight to eleven total cards,
leaving six available. The test then explicitly cancelled remaining work and
cleared Tide data; it did not wait for or claim completion of the 96-card reserve.
The separate todo analysis was partial because a quoted passage was absent from
its source. No universal quality claim or full desktop pass follows from this run.

The test Skill, shared runtime, command, Tide caches and its marketplace cache
entry were removed afterwards. Original Agent session records were preserved.

# 0.18.15 Cold-start work scheduling

- The investigated production invocation spent 754.6 seconds inside `show`;
  five cards became available after 751.8 seconds of background work. Its first
  card appeared at 91 seconds. It started 38 writer calls, 19 understanding calls
  and 12 three-lane searches before the first batch. Overlapping call durations
  must not be added as wall time.
- Approved cached evidence now bypasses new retrieval and unrelated page fetches.
  Current source-quality versions, content fingerprints, provenance, source
  preferences and leases still apply. Unreviewed siblings remain available.
- During unrestricted cold delivery, interest and cached exploration searches
  prepare supply concurrently; pending snippets no longer postpone exploration
  until an entire interest batch has failed screening. Explicit topics and user
  requests keep their scope.
- One bounded preparer overlaps writing. Ready inputs no longer wait for unrelated
  background history analysis. Writer partitions follow actual material supply;
  unchanged source-free project proposals are attempted once per job, with retry
  on changed inputs or failure. Knowledge, project and todo routes remain supported.
- Optional social lanes back off for ten minutes after two consecutive failures
  or empty lane-matched results. Valid but unqualified/pending evidence does not
  trip this rule. Web search, explicit site requests, backend isolation and
  expiry/reprobe remain supported. No publisher is permanently excluded.
- Search reports now record start times and slot waits. Per-job timing evidence
  survives trimming the UI activity tail; it contains no prompts or source bodies.
- All 988 regression tests passed on the final implementation in 276.5 seconds.
  Focused scheduling, source-quality, channel-health and timing tests also passed.
  Event-gated tests cover overlap with all
  writers blocked and with background understanding unfinished, source reuse
  without network calls, lease release, bounded disjoint input partitions,
  unchanged-idea suppression/retry and lane recovery.
- Source taste, source-quality schema/instructions, writer and editorial constants
  match 0.18.14. Model defaults, quality gates and the five-card threshold are unchanged.
- Final-package installation, wheel/source/sdist and standalone integrity checks,
  detached empty-input completion and release-member auditing passed. A real
  0.18.14 upgrade retained settings and a data sentinel.

- Real source-only holdout calls using the final exported package passed on both
  Codex and TraeX: each rejected all five low-payoff controls and retained the
  substantive outage/retry lesson. These six authored cases check policy
  preservation; they do not establish universal recommendation quality.
- The first candidate was not published: Trae/TraeX delivered five in 262.5 seconds
  and cross-host replay took 0.7 seconds, but Codex remained at one card when
  interrupted. This exposed exploration being gated by pending interest snippets;
  the final candidate includes the concurrent-supply fix above.

- Final-package cold starts read real native histories with empty Tide state,
  no injected chat context and the normal mixed recommendation entrypoint.
  Codex delivered five cards in 591.4 seconds (worker batch milestone 589.9),
  versus 754.6 seconds inside the investigated production `show`: 21.6% less
  wall time in these two runs. Trae/TraeX delivered five in 268.9 seconds.
  These are single real runs with variable search/model responses, not a
  controlled benchmark or a promised latency bound. Codex first-card latency
  was 143.9 seconds versus 91.0 seconds in the production trace, so this result
  does not demonstrate improvement at every publication milestone.
- Codex started 13 writer operations before its five-card milestone, compared
  with 38 in the investigated production run. Seven optional search-worker
  attempts were deferred by lane backoff before that milestone. These are
  observed scheduling counts, not equal-input quality or cost benchmarks.
- Cross-host receipt replay returned the same five choices and card text without
  regeneration: Codex-to-TraeX took 0.8 seconds, Trae-to-Codex 2.5 seconds.
- Both detached reserve jobs completed without a manual refill: each generated
  13 cards, delivered five and retained eight available. Codex completed after
  1,333.9 seconds with 148 recorded model requests; Trae/TraeX after 665.9 seconds
  with 29. The acceptance reserve target was explicitly eight, not the production
  default of 96. Codex also rejected/retried one publication after its preference
  snapshot changed; no publication check was bypassed.
- Both runs reported partial background todo analysis because an extracted quote
  failed original-text validation. This release does not claim a successful real
  todo refresh or universal recommendation quality. It retains the source check;
  this separate unresolved failure remains a limitation of the mixed journey.

# 0.18.14 Source-first topic selection

- Source selection now requires a concrete supported finding and a canonical
  reader question before writing. Recent public findings guide complementary
  search and source selection; session text and private task proposals are not
  included in this new context. Soft question fatigue affects sampling/delivery,
  without domain quotas or an extra fixed model stage. Card-writing instructions
  and model defaults remain unchanged.
- A real search comparison exposed missing blockquote abstracts in public-page
  extraction. The parser now retains those paragraphs and refreshes older excerpt
  caches. On a checked public abstract, extraction increased from 688 characters
  of mostly page furniture to 2,434 characters including the decisive result.
- All 981 regression tests passed on the final implementation in 290.9 seconds.
  The 94 focused source/search/editorial/detached-worker tests also passed
  in 66.4 seconds. The initial suite failures were traced to the detached fake
  model returning the old source schema; its responses now include the required
  fields. Acceptance conditions were retained.
- With an identical 18-source pool, baseline/new accepted counts were 8/9 on
  Codex and 13/10 on TraeX. The pool combines ten captured public candidates,
  three freshly retrieved public abstracts and five existing authored controls.
  Both final selectors withheld the generic evolution and benchmark-overview
  examples while retaining the concrete observation-interface result and all
  three nontechnical positive controls. Baseline Codex also rejected those two
  examples in this replay: this is not evidence of a deterministic regression
  or an online quality win. No card writer participated in the comparison.
- A first live package candidate still admitted a product teardown as a discovery
  based on implementation novelty and counts. That candidate was cancelled and
  not published. Final source-only checks reject that actual teardown on both
  backends and withhold an unsupported historical-summary payoff, while keeping
  the same three positive controls. A separate six-case authored topic holdout
  retains the industrial incident and withholds all five weak topics on both
  backends. These controlled checks do not guarantee universal reader interest.
- Same-topic live search comparisons included normal public-page retrieval and
  source selection. Results were mixed and several Reddit, PDF or gated sources
  remained insufficiently evidenced; they were not silently promoted to passes.
  Search results vary between requests, so counts are not a controlled search
  quality metric. The fixed-pool and live-search tools preserve all verdicts and
  evidence independently of card wording.

- Final wheel, source, sdist, standalone and registry archives passed isolated
  install/integrity checks, including detached empty-input completion. An isolated
  0.18.13-to-0.18.14 upgrade preserved settings and an existing data sentinel.
  All 156 wheel runtime files and four Skill assets match the checkout; the
  registry has 11 members. Source auditing scanned 298 files with no high-signal
  findings; this is not a claim about all secret formats or Git history.

- The first final-package Codex cold run produced only four cards within the
  validator's 900-second deadline and failed; its worker was cancelled. The
  validator now uses the installed Skill's existing 1,200-second wait, rather
  than testing a shorter flow. No runtime timeout or quality threshold was
  relaxed. This failed run remains part of the evidence and prevents a claim
  of consistent cold-start latency.

- Final-package cold starts used real native histories, empty Tide state, no
  supplied chat context and knowledge-only requests. Trae/TraeX delivered five
  Chinese cards in 396.1 seconds; the Codex rerun delivered five in 369.9 seconds.
  Cross-host receipt replay preserved card IDs, order and copy in 0.5 and 0.6
  seconds respectively. These are observed runs, not a latency guarantee.
- Trae/TraeX then completed detached production with 17 generated cards and
  12 available after delivery. This acceptance explicitly sets stockTarget=12;
  production defaults remain 96. It is not a full-96-reserve test.
- Inspection found concrete research outcomes and natural-history/language
  explanations, rather than routine component details. Trae/TraeX still groups
  several distinct RAG findings in its first batch. Sources and model decisions
  vary between runs; this is not an independent replication of the cited research
  or a guarantee that every topic suits the reader. Windows and another account
  were not tested.

- The Codex reserve observation stopped at eight generated / three available
  cards after model timeouts and worker interruption. macOS power logs show
  clamshell sleep starting at 20:09 on November 13, overlapping the long calls
  and repeated maintenance wakes. This environment-interrupted reserve probe
  is not counted as passed and is separate from the completed cold delivery.

- After wake, one explicit refill invocation using the same installed package
  and existing isolated state completed in 289 seconds, adding nine cards and
  reaching 12 available. All eight original card presentations were unchanged.
  This verifies bounded recovery after an invocation; it does not claim that
  an interrupted worker resumes automatically during system sleep.

- Registry ZIP SHA256:
  `0ae78ee2d7d3cdf777fcdcccf606e9667eab7cbe033b10b594d308c97382fdbf`.

# 0.18.13 Source qualification and detached replenishment

- Search now returns source-level reading-value decisions in the same Agent call.
  Verified decisions are reused across hosts. RSS/API/legacy inputs use the same
  policy before writing; reading cards have no additional editorial model call.
  Original project suggestions keep their separate review. Local publication
  checks and the existing model defaults, budgets and subscription ratio remain.
- All 975 regression tests passed in 215.2 seconds, including 46 focused tests
  of source qualification, search deadlines and cooldown-aware recovery. Coverage includes
  concurrent eight-source reviews, incomplete decisions,
  timeout isolation, exhausted-search renewal, hard request scope and detached
  continuation. Architecture, repository-language and frontend syntax checks pass.
- The real detached-process fixture produced 12 cards across distinct successor
  PIDs after the invoking process exited. Cancellation, empty supply, spawn
  failure and the continuation limit are covered without an active Web server.
- Final wheel, source, sdist, standalone and registry archives passed isolated
  install/integrity checks and detached empty-input completion. An isolated
  0.18.12-to-0.18.13 upgrade preserved settings and an existing data sentinel.
  All 156 wheel runtime files match the checkout; the registry has 11 members.
- On real Codex (`gpt-6-luna`) and TraeX (account-selected model), both the six-case
  reading-taste fixture and the separate five-case source-taste holdout passed
  every keep/drop expectation, with no transport failures or false acceptances.
  The holdout includes nontechnical explanations and experiences, not just AI
  benchmarks. These are authored examples, not an online usefulness score.
- The unchanged historical eight-case release holdout scored 5/8 on Codex and
  3/8 on TraeX, with no false acceptances or transport failures. Its older positive
  labels admitted ordinary correct mechanisms; the stricter current taste gate
  rejected several of those examples. These misses remain visible in the reports;
  labels were not rewritten to manufacture a pass.
- Early live candidates exposed an overwritten asynchronous readiness event,
  all-or-nothing source decisions, an empty-envelope exception, overlarge source
  reviews, cache-only exploration after exhausted samples, and subscription
  leftovers preventing renewal of exhausted search supply, and search inheriting
  the generic ten-minute task deadline. A subsequent full-reserve probe
  produced 17 cards on Codex but stopped during search cooldown, below its target;
  the TraeX probe produced 43 cards before intentional cancellation for this fix.
  Empty-supply recovery now waits until fresh search is permitted. Those candidates
  were not published. The final source-review groups have at most eight excerpts;
  incomplete groups remain pending, and a total transport failure remains an error.
- A recorded real TraeX search used identity-preserving `JSON.stringify` output.
  Replaying its original events now verifies all three search groups; result
  modification remains rejected. Search dates come from the clock, not the model.
- Final-package cold starts with real native histories, empty Tide state, no
  supplied chat context and knowledge-only requests delivered five Chinese cards
  in 317.3 seconds on Codex and 335.6 seconds on Trae/TraeX. Cross-host receipt
  replay preserved card IDs, order and copy (3.8 and 0.8 seconds respectively).
  The default reserve target was 96, with 24 waves and 300 requests per job.
- Continued observation produced 28 Codex cards and 32 TraeX cards. Codex's first
  detached job produced 26 cards over 24 waves, then automatically launched a
  successor which produced two more cards without another invocation or Web UI.
  Remaining isolated jobs were deliberately cancelled after this continuation
  acceptance. The stricter full-96-reserve probe was not completed or counted as
  passed; this run verifies continued production and automatic succession, not
  that either provider always fills 96 cards. Empty/error work remains bounded.
- TraeX 0.214.1 in the tested account did not list an `auto` model. A real search
  launch with that model failed during setup, and a direct app-server thread-start
  probe reported that its metadata could not be resolved. No unsupported model
  override was installed; this observation does not cover other accounts or versions.
- Inspection of the displayed cards found research findings, benchmark
  limitations and a natural-history explanation rather than routine setup
  tips. TraeX still favors agent-planning topics from sampled history, and
  some summaries are broad; this is not a guarantee that every reader finds each
  card compelling. Sources were not independently replicated. Windows, another
  account's auth/network and desktop interaction were not tested in this run.

- Registry ZIP SHA256:
  `e769ad151665729b1e69c306309e348542763fad107e06a2e69a4d2577dd3964`.

# 0.18.9 Editorial quality and representative cold-start inputs

- All 931 regression tests passed in 137.3 seconds. Tests cover fail-closed
  editorial decisions/timeouts, lease release, legacy-stock retention and hiding,
  shared host behavior, learning intent, project/session sampling and semantic
  topic/entity diversity. The frontend activity label passed JavaScript syntax
  validation.
- The final wheel, sdist, standalone, source and registry archives passed isolated
  installation/integrity checks and detached empty-input completion. The registry
  dry run accepted the package. No new user configuration is required.
- On real Codex and TraeX, the independent editor rejected all three reported
  cold-start examples plus a routine required-field-validation card discovered
  during acceptance. Both accepted two explicitly synthetic substantive controls
  (separating retrieval failure mechanisms; reproducibility versus live context).
  These controls were never installed into recommendation stock.
- Both backends extracted an explicit bird-navigation research interest from a
  controlled native-summary input while keeping installation/session-sharing
  verification as operations, not public-search demand. This used the normal
  shared understanding prompt and schema, without a separate classifier call.
- The first real-package cold run exposed the routine-validation false positive.
  That candidate was added to acceptance and the editorial distinction between
  concrete detail and information gain was tightened. That run was cancelled and
  is not counted as a passed final cold journey.
- Final-package empty-data cold starts returned five Chinese cards in 278.6
  seconds on Codex and 303.9 seconds on Trae/TraeX, with all recommendation types
  enabled and normal end-user budgets. Every generated card had editorial approval.
  The jobs recorded four low-value rejections on Codex and seven low-value plus two
  insufficient-evidence rejections on Trae before final delivery/cancellation.
- Cross-host receipt replays returned identical card IDs, ordering and card copy.
  The first harness comparison was overly strict: the transient todo-progress
  notice was absent on replay. Readback verified that this was the only display
  difference. The warm path did not rewrite or re-review the cards. Remaining
  reserve production was intentionally cancelled after delivery.
- Human inspection covered all ten displayed cards: concrete execution/rendering
  mechanisms, model-routing tradeoffs/results and adjacent visual-computing work.
  Codex still favored generative UI (three of five), reflecting the sampled
  interests; this is diversity improvement, not a guarantee of a particular topic
  mix or a universal usefulness score. No claim that every source assertion was
  independently reproduced. Desktop interaction, Windows and another account's
  network/auth environment were not exercised.

- Registry ZIP SHA256:
  `7e24ea3b8a80636ba67600969174365b8fdb11dbd7bf74d42930e5becd7e1368`.

# 0.18.8 Concurrent first-run cache migration

- Reproduced the reported 0/5 failure against the installed 0.18.7 runtime:
  refill and todo workers started together, and `reuse_legacy_analysis` failed
  before recommendation model calls. A held SQLite writer reproduced the
  deferred read-to-write upgrade failure immediately despite the busy timeout.
- Migration now reserves the writer before reading its inputs, rechecks its
  completion marker after waiting, and skips completed migrations per cache
  instance. A deterministic held-writer regression and four independent workers
  verify waiting, migrated data and all concurrent writes. Busy diagnostics
  identify the cache condition without exposing SQL, paths or row contents.
- All 923 regression tests passed (128.5 seconds).
- The final registry archive passed isolated wheel, sdist, source and standalone
  installation, integrity, detached empty-input and source-language checks.
- Two independent empty-data installations of that exact archive ran the normal
  `show` path with all recommendation types enabled. Codex delivered five Chinese
  cards in 262.4 seconds; Trae, executing through TraeX, delivered five in 334.8
  seconds. Both started the concurrent todo worker, with no SQLite failure.
  No seed cards or cache were injected, and no production budgets were changed.
  Remaining reserve generation was explicitly cancelled after first delivery.
- This is a targeted cold-start/concurrency acceptance, not a full quality claim.
  Todo extraction remained partial: Codex reported a user-intent evidence
  validation failure and TraeX reported a 180-second call timeout. Both still
  delivered the five recommendations. Displayed cards were Chinese, numbered,
  linked to sources and ended with the conversational usage hint. This run did
  not independently verify every source claim or prove expert-level usefulness.

- Registry ZIP SHA256:
  `54bbf6d4f0b9c70920271403a12b298aa53c6ca0434a89b5db0db6ed537d1159`.

# 0.18.7 Native agent memory release

- The implementation passed all 920 regression tests and real Codex/TraeX
  summary extraction, cross-host cache reuse and incremental task/interest
  updates. See [agent memory validation](agent-memory.md).
- The final 0.18.7 wheel, sdist, standalone Skill, source archive and registry
  archive passed isolated release checks. Another 21 packaging and release
  regression tests passed after the version bump.
- A real registry launcher upgraded an isolated shared runtime from 0.18.6 to
  0.18.7. Codex, Trae and TraeX runtime checks all passed; the data sentinel and
  registry-owned Skill files were unchanged.

- Registry ZIP SHA256:
  `6102d3bbbf6b783772963493008448b38725f6d8b7eadcd2b8700468938d8f06`.

# 0.18.6 Shared invocation and packaged acceptance

The release candidate is `tide-registry-skill-0.18.6.zip`, tested through its
installed launchers and wheel outside the source checkout. Runtime files match
the source; the registry Skill contains the generated shared-runtime launcher.
Registry ZIP SHA256: `3019bec0cff01fa8b20e161e1add7763a5f09f5a2e7c000b4421cd6b945098cf`.
Tests use isolated installation and Tide data directories. Existing agent history
is read, never modified; controlled task fixtures are stored separately.

- All 902 tests passed, including intent propagation through retrieval/writing,
  conversation-language precedence, context-sensitive cached ranking, unrelated
  stock preservation, constrained-stock reuse, pending-context handoff and strict
  task-state normalization. Architecture, Skill and repository-language checks passed.
- Packaging checks passed for wheel, sdist, source and Skill archives, integrity,
  allowlisted contents and detached empty-input completion.
- Real Codex cold delivery returned five Chinese knowledge cards in 166.7 seconds;
  Trae using TraeX returned five in 188.2 seconds. The same receipt replayed through
  the other backend in 0.5 seconds on both hosts, with identical choices and
  display. These are single local-account samples, not a latency SLA.
- Explicit bird-flight/migration requests returned two knowledge cards per host
  (Codex 47.1 seconds, TraeX 85.4 seconds), with no software/AI cards. Search logs
  contained only the requested bird topic. Two project suggestions then returned
  in 43.0 and 81.2 seconds; they described concrete maps, simulations or games using
  public/synthetic inputs and exposed the expected start action. The projects were
  recommended, not executed.
- A later bare-style invocation supplied only soft ceramic-glaze chat context,
  without topic or exclusion flags. Both backends returned two relevant glaze/
  firing cards (Codex 46.9 seconds, TraeX 77.3 seconds), rather than delivering the
  old model-routing/bird reserve. Old stock was retained for later use.
- Both real backends rejected three controlled low-value excerpts (routine cache
  recovery, a bootloader definition and generic evaluation workflow advice), chose
  the two substantive mechanism/tradeoff excerpts when mixed together, and returned
  no candidates for the weak-only set. This uses the production generation prompt
  and schema, without a separate online reviewer call.
- Both backends extracted an open bird-mapping task from controlled native-format
  session records, then recognized a later completion. Delivery changed from one
  task to zero, including receipt retry. An earlier real TraeX run exposed the
  equivalent status `completed`; shared parsing now canonicalizes that to `done`
  while retaining evidence and certainty validation. Unknown states stay invalid.
- Another real Codex run marked a confirmed open task as not recommendable despite
  empty configured exclusions. The shared projection now accepts that model flag
  only when an exclusion exists; session-derived preference policy still applies.
  The regression fixes the false-negative display without reopening closed work.
- A hard-topic journey exposed unnecessary historical-interest searches: generation
  rejected unrelated material after it had already consumed search/sample slots.
  Explicit topics now focus both stages, while full background remains available
  to the writer. Soft-context requests retain diverse historical interests.
- Upgrade from the 0.18.5 package preserved Tide data and isolated session sentinel
  files, and Codex, Trae and TraeX used the same installed interpreter/runtime.
  Reinvoking an older Skill did not downgrade it.

The live cold-run budget was eight reserve cards, six waves and 60 requests per
job to bound this maintainer test; end-user defaults are unchanged. Existing
history biased cold results toward model-routing research despite the softer
training/evaluation context. Current context is a relevance signal, not an exact
subject quota. Human review covered the displayed takeaway, language and sources;
some overviews still read as introductory rather than illuminating, so passing
these checks does not establish consistently expert-level depth. The small sample
is not a general usefulness benchmark. Desktop UI invocation,
Windows and another person's login/network were not exercised in this run.

# 0.18.5 TraeX history and interest freshness

- Reproduced a real TraeX import failure: 12 local journal files previously
  yielded zero sessions without errors. Native `history_mutation` support now
  loads nine conversations containing 2,109 messages; three files contain no
  usable conversation messages. Compaction summaries, internal goal reminders,
  reasoning and repeated snapshot turns do not become user interests.
- Local parser and remote snapshot versions invalidate old parses automatically,
  including remote negative results. File-copy timestamps no longer make an old
  transcript look newly active. Desktop Trae retains its actual session updatedAt.
- Search, material sampling, writing and cached delivery share a local freshness
  signal. One-off work decays faster than repeated explicit interests. Cached
  cards remain reusable across hosts; delivery still performs no transcript scan
  or model call, and freshness does not override diversity or explicit preferences.
- Cold understanding uses at most two calls, one stable chunk each, prioritizing
  user-containing chunks before long assistant tails. Remaining chunks retain
  their IDs and resume later. Failed understanding with no usable product reports
  the failure rather than treating missing analysis as a lack of interests.
- Internal failures preserve stage, exception type and source location without
  dumping exception payloads, local paths or prompts. Collection diagnostics
  distinguish excluded sessions from empty/unrecognized files.
- Real TraeX checks exposed analysis timeouts and inconsistent search invocation
  formatting. Smaller initial batches completed, and explicit literal search
  instructions produced verified results in all three parallel source lanes.
  Empty X/Reddit results remained empty; they were not replaced by invented links.
- A fresh isolated run through the real detached TraeX pipeline, reading the
  normal supported local history sources, delivered five Chinese cards in 179.3
  seconds. Topics included model routing, coding agents and agent security.
  This is one successful macOS/account sample, not a latency SLA or a replay of
  the colleague's machine. Earlier failing/restricted-source probes are retained
  locally; no original agent history or login settings were modified.
- A real Codex understanding call over controlled native-format inputs retained
  both recent model-training and bird-navigation interests ahead of a 160-day-old
  C++ question. Regression tests verify the same product updates reorder saved
  stock across Codex and TraeX without dropping cards or invoking a model.
- All 889 tests passed. Architecture, repository language and whitespace checks
  passed. Fresh wheel, sdist, portable Skill, source bundle, integrity checks and
  detached empty-input completion passed; installation checks made no model calls.

# 0.18.3 Codex desktop cold-start compatibility

- Reproduced the failed first invocation using the older npm Codex CLI selected
  by that chat's PATH (0.149.1). Its terminal error reported `model_not_found`
  for the configured model. The same minimal structured request succeeded with
  the newer shell CLI and with the invoking desktop runtime.
- Repeated the full cold-start path with the old npm directory first on PATH,
  the real desktop runtime supplied by its environment, empty isolated Tide
  state, and the user's existing permitted session sources. No executable/model
  override was configured. Five real recommendations were delivered in about
  150 seconds, including the follow-up invitation. Six cards had been published;
  the isolated refill job was then cancelled instead of filling its full reserve.
- Added regressions for explicit executable precedence, desktop discovery,
  missing-desktop fallback, terminal JSON failures and localized empty-delivery
  diagnostics. Unit subprocess fixtures discard the inherited desktop runtime
  path so their fake CLIs cannot accidentally invoke a live model.
- The user's original agent sessions and login configuration were not modified.
  This verifies the observed macOS multi-installation failure, not every CLI
  version, account, operating system or model.

# 0.17.1 restricted uv cache compatibility

- Reproduced the old bootstrap failure with a real uv process on macOS: both the
  configured shared uv cache and Python directory were unreadable/unwritable.
  The old launcher failed with a cache permission error before starting Tide.
- The new registry launcher installed 0.17.1 successfully in that same environment.
  Direct `tide update` also succeeded with the denied paths still inherited.
  CLI and Skill runtime checks passed; no model calls were made.
- uv cache was created under Tide's own program directory. The denied directories'
  permissions and sentinel contents were unchanged. Only isolated test directories
  had their permissions changed for this reproduction.
- 17 focused installation, registry, packaging and release-archive tests passed.
  Source language, Skill schema and whitespace checks passed.
- This reproduces a denied shared cache, not the other user's entire client
  sandbox. If a client also denies Tide's installation directory, its normal
  command approval is still required. Windows changes have no real-host validation.

# 0.17.0 unified installation and registry delivery

- Full suite: 770 tests passed on macOS (111.531 seconds). Package/source audit,
  standalone Skill, wheel, sdist rebuild, source bundle and detached empty-input
  worker checks passed. Installation probes made no model calls.
- A fresh macOS home with only system utilities on PATH had no uv or supported
  Python. The bootstrap downloaded uv and Python 3.12.16, installed the CLI and
  Skill, registered the shell command, and served the Web UI, assets and settings
  API. CLI and Skill reported the same runtime directory.
- Migrated the actual 0.16.3 wheel and standalone Skill to 0.17.0. Settings bytes,
  saved data and local Skill edits were preserved; the prior console symlink and
  Skill were backed up. Reinstallation and saved-URL updates selected fresh
  environments. A failed package installation left the previous version usable.
- Linux Python 3.13 container: actual wheel installation, unified update and shared
  CLI/Skill runtime doctor passed. This container had Python and used pip to obtain
  uv; it is not evidence of a Linux machine with neither prerequisite.

- Windows bootstrap and launcher are included but not validated on a real Windows
  host. No claim of live recommendation generation is made by these installation
  checks. Original Codex sessions and production settings were not cleared.

# 0.16.3 desktop overview organization

- 98 targeted regressions passed across pipeline inspection, pipeline behavior,
  Web startup, HTTP feed inputs and localization (7.129 seconds). JavaScript syntax,
  repository-language and whitespace checks passed.
- Browser validation used a private local copy of existing data with automatic
  generation disabled. At 1280, 1440 and 1920 pixels, records begin within the
  first 420 vertical pixels and the page has no horizontal overflow.
- Verified category keyboard navigation, search, pagination, readable details and
  original evidence, Escape dismissal, raw-data mode, dataset metadata, runtime
  datasets and empty-dataset access. No generation or feedback writes were triggered.
- Verified Chinese and English, retention of loaded content after status failures,
  and active work taking precedence over an older partial-run notification. No
  JavaScript errors were observed. Actual run details remain in Background jobs.
- Private snapshots, screenshots and browser scripts remain in ignored
  `.local/overview-validation/`; original sessions and saved settings are untouched.

# 0.16.2 soft refill target and uncapped inventory

- The default and standard-profile target is 96. Existing explicit targets are
  preserved; any positive integer target is accepted. Per-job budgets stay bounded.
- Regression coverage includes replenishing to a configured target of 120, keeping
  101 ready cards after a new-interest refresh against a target of 96, skipping
  writing for unchanged interests without trimming surplus, and retaining all 310
  previous records when the next card is published.
- A real detached Codex worker in an isolated copy of the preceding release's
  validation cache replenished 48 to 49 in one wave (35.29 seconds), ended with
  `stock_filled`, and preserved every existing card and its validity timestamp.
  This verifies removal of the previous 48-card clamp, not cold-start latency.
- Full suite: 760 tests passed on macOS (98.717 seconds). JavaScript syntax,
  architecture-boundary, repository-language and whitespace checks passed.
- Desktop browser validation saved a target of 120 through the real settings form,
  confirmed the fresh default of 96 and absence of the former HTML maximum, and
  rendered 101 ready cards against a target of 96 in Chinese and English without
  horizontal overflow at 1440/1920 pixels or JavaScript errors.
- Local CLI and Skill were updated to 0.16.2 and passed offline runtime doctor.
  The Web service was restarted; the local target was explicitly raised to 96,
  with other settings preserved.
- A fresh portable Skill reports version 0.16.2 and passes offline runtime doctor.
  Private cache copies, reports and screenshots remain in ignored
  `.local/soft-target-validation/`; original sessions are unchanged.

# 0.16.1 replenishment and terminal status

- Full suite: 752 tests passed on macOS (103.853 seconds), including replenishment
  above the former low-water mark, single-flight delivery, persisted retry cooldowns,
  continued production during consumption, interest-only completion and archived reasons.
- Real detached Codex worker: an isolated copy of existing recommendation/source
  caches was initialized with 46 eligible cards. The automatic application entry
  queued replenishment without a manual refill. Two preparation waves produced two
  accepted cards and ended at 48/48 with `completed`, `stock_filled`, and no error.
  Worker completion took 156.04 seconds in this single run, including background
  analysis and search; this is not a cold-start or performance benchmark.
- Desktop browser: Chinese and English render seven recorded outcomes consistently
  in the production summary and job history. Ambiguous legacy wave-limit records
  do not assert a cause. Checked 1440 and 1920 pixel layouts with no horizontal
  overflow or JavaScript errors. These outcome branches use controlled API fixtures;
  the real worker result above was verified separately from its persisted ledger.
- JavaScript syntax, architecture boundaries and repository language checks passed.
  After the final stop-message wording change, 26 targeted regressions passed.
  A fresh portable Skill snapshot and the updated local CLI/Skill report version
  0.16.1 and pass offline doctor. The installed Skill matches the managed snapshot;
  the local Web service serves the updated assets and preserves the settings hash.
- Original sessions and production data were not cleared for validation. Private
  fixtures, reports and screenshots remain in ignored `.local/refill-validation/`.

# 0.16.0 artifact-driven recommendation pipeline

Validated locally on macOS with Python 3.10 and the configured Codex CLI on
2026-11-10. These are local observations, not latency guarantees or a cross-platform benchmark.

- The full regression suite passes, including shared understanding, task state,
  publication, cache-only delivery, detached workers, cancellation, installation,
  scope isolation and desktop data inspection. Targeted regressions cover English
  keyword boundaries, interest-led cards without session references, all 54 eligible
  cards being deliverable, empty-sample traversal and unchanged-stock refresh.
- A real first-use run replayed actual conversation text into an isolated session
  directory with no Tide caches. Five source-backed cards reached stock in 116.12
  seconds. The validation stopped reserve production at five cards; normal wave
  and call budgets remained in force. This single run does not establish a speedup.
- A real GPU conversation was replayed as newly arriving input. Its new work topics
  produced search keywords and a CUDA shared-memory recommendation without a
  session citation. The test exercises acquisition, sampling, writing and publication,
  not merely updating a profile file.
- A controlled creative-interest fixture produced two original project cards using
  one real writer call, saved interests and sample materials, with no raw-session or
  public-article requirement. An earlier empty result exposed ambiguous instructions;
  the final contract explicitly supports interest-grounded original projects.
- A controlled unfinished-work fixture used the real model to create an open task.
  Unchanged input required zero additional calls. A later completion resolved to
  the same durable task identity even when the model reworded its subject. The final
  record was closed, without a duplicate open task.
- Desktop browser checks at 1440 and 1920 pixels passed for the saved-interest list,
  readable details, original evidence, truthful stop text, English/Chinese labels
  and absence of horizontal overflow or JavaScript errors. Mobile layout was out
  of scope.
- A fresh portable Skill installation and the wheel both pass offline diagnostics.
  Local CLI and Skill installation are updated through their normal installers.

Model-call accounting includes understanding, writing and the configured search
provider. Search can itself use multiple Codex workers; it is batched and cached,
not treated as a free stage. Warm generation from prepared inputs uses one writer
call per bounded batch, without separate screening, pairing, rationale or review.

Private logs, replayed conversations, model output and screenshots remain in the
ignored `.local/interest-validation/` directory and are not release artifacts.

---

# 0.15.0 simplified recommendation pipeline

Checked locally on 2026-11-09. Web and CLI now share bounded select-and-write
shards for knowledge and artifact recommendations. The normal path has no
separate model screening, pairing, recommendation-rationale field or independent
post-generation review. Local quotation, duplicate, task, scope, job and preference
configuration checks remain. Todo extraction/reconciliation remains incremental;
project/work reviews and operation-summary extraction are retired.

## Real first-use and recommendation journeys

Fresh standalone installations ran with empty isolated Tide storage and the real
Codex CLI, inherited login and default model. The no-history run set only isolated
`sources=[]` to simulate a new machine without supported session clients. The
personalized run read actual permitted local sessions. Neither changed the normal
user settings or original sessions. No task was executed by these checks.

| Journey | First publication | Default five-card delivery | Receipt replay | Final request attempts |
| --- | ---: | ---: | ---: | ---: |
| No local history | 84.165 s | 90.972 s | 0.289 s | 2 recommendation |
| Actual local sessions | 137.017 s | 142.610 s | 0.244 s | 20 recommendation + 8 Todo |

Both delivered five knowledge cards with public citations. All five personalized
cards also had validated session citations. Subsequent cached-only requests
returned three and two distinct cards respectively. Receipts were identical,
settings stayed unchanged, and cancellation left no active jobs or live test
workers. The actual-history Todo scan was partial (four accepted events, sixteen
pending sessions); it is not claimed as a complete historical backlog scan.

The preceding 0.14.6 observations were 95.084 s / 25 recommendation attempts
without history and 288.226 s / 121 total attempts with actual sessions. These are
single observations with live sources, evolving history and variable provider
latency, not a controlled latency distribution. Other local validation jobs also
ran during these observations. First publication with actual
history was slower than the old 118.599 s observation, while delivery of the full
five was faster. Do not infer a guaranteed speedup from this table.

Separate fresh installed-runtime journeys verified an artifact suggestion from an
authored current-conversation interest in drawing/guessing games (62.252 s), and a
Todo from an isolated native Claude Code JSONL fixture describing explicitly
unfinished work (23.162 s). Both used real model calls and verified detail lookup,
handoff preparation, identical receipt replay and unchanged settings. Todo
completion was persisted and removed from future delivery. A newly written active
session was correctly withheld by the existing quiet-session rule; the completed
fixture used an older timestamp, matching a task eligible for recommendation.

Early development runs exposed two defects, both fixed before the successful
personalized run: combined serialized session inputs exceeded the transport cap,
and growing inferred preferences invalidated completed sibling stock between
waves. Regressions now cover bounded full inputs and stock retention across
inferred-background changes. Explicit configuration changes still invalidate stale
stock. Unchanged Todo events can refresh recommendation suppression without
changing task status, version or event history.

## Quality comparison

The same eight authored Chinese/English source excerpts ran on the exported
0.14.6 baseline and the new production path using the same configured
`gpt-6-luna` model. Both passed 8/8 keep/drop expectations, with zero model failures,
false acceptances or false rejections. The baseline made twelve model calls
(screening, writing and source support); the new path made eight select-and-write
calls. Inputs and model settings matched; there was one repetition per version.
This small set checks regression behavior, not broad factual accuracy, personalized
usefulness or equivalence on all content.

The first new evaluation mistakenly counted configured starter cards as accepted
material when generation returned empty. The harness now disables starter cards;
its corrected fresh run is the result above. The fixture-labeling defect was fixed without changing the production decision. Semantic faithfulness is requested during writing;
local quote matching does not prove that every generated claim is supported.

## Additional real-model journeys

The final production-path journey suite passed 9/9: personalized knowledge,
artifact creation, explicit topic exclusion, soft preference, invalid quotation
rejection, successive distinct deliveries and receipt replay, injected transport
timeout, Todo closure from a later user message, and rejecting assistant-only task
suggestions. The timeout and invalid quotation are deliberate fault injections;
other model calls are real. No user task was executed.

An earlier full run passed 8/9 because an explicit topic exclusion was ignored.
Generation now makes exclusion compliance explicit in the same call and schema,
while preserving soft preferences as non-blocking. The targeted exclusion/soft
preference rerun passed 2/2, followed by the complete fresh 9/9 run above. This
remains a model-behavior test rather than a deterministic semantic guarantee.

## Frontend and compatibility checks

Playwright exercised real generated knowledge/artifact cards and the verified Todo
in isolated UI storage: details, prepared handoffs, Todo completion, English and
Chinese, desktop and a 390 px mobile viewport. Project-review controls and mandatory
rationale sections were absent. Pipeline inspection shows material preparation and
recommendation generation. Mobile cards now use one readable column, with no
horizontal overflow, and project/Todo cards have consistent spacing and typography.

An external illustration timed out; the card remained usable. A deliberately
copied Todo initially failed the isolated UI source-permission check, then its
handoff passed after matching that fixture's permitted source. Neither observation
is presented as a JavaScript failure or an unauthorized task execution.

Full regression runs passed on macOS Python 3.10 (735 tests), macOS Python 3.13
(736 tests on the final full run), and Linux Python 3.13 (735 tests,
one platform-specific skip). Final focused suites cover the added cache, prompt and Todo preference regressions. Initial Linux packaging tests lacked the development
`setuptools` dependency; the complete rerun installed it and passed. Runtime still
uses the standard library. JavaScript syntax, import-cycle and contributor-language
checks passed. Packaging and source audits are performed by `scripts/release_check.py`.

Raw evidence, local histories, model outputs and browser captures remain in ignored
local storage and are excluded from distribution and Git.

---

# 0.14.6 complete Codex input delivery

Checked locally on 2026-11-09. This release fixes a reproducible transport stall,
without changing the model, prompts, evidence windows, quality gates, budgets or
user configuration. Codex now receives the exact UTF-8 prompt through a file in
its existing private temporary workspace. Output polling, cancellation and stage
deadlines remain in place; output pipes close and the workspace is removed on
success, timeout and cancellation.

## Root cause and controlled reproduction

The old transport called `communicate(input=prompt, timeout=.5)` once, then retried
with `input=None`. The inspected CPython 3.10 and 3.13 POSIX implementations only
register stdin for writing when the new `input` argument is truthy. If the first
poll ended before a long prompt fit into the pipe, subsequent polls stopped
sending its remainder. Codex could wait for input/EOF while Tide waited for output
until the stage deadline. This is a transport bug, not evidence of slow inference.

A real local child sleeping one second before reading reproduced the difference:
1,024 characters completed in 1.628 seconds, whereas 60,000 characters hit a
three-second diagnostic deadline. No model or network was involved.

A controlled real Codex CLI probe used the same 71,482-byte synthetic prompt and
a wrapper delaying CLI startup by one second. The old path had written only
16,384 bytes after its first poll, with stdin still open, and hit the shortened
eight-second diagnostic deadline. The fixed path supplied all input and returned
the expected JSON in 10.871 seconds. The fixed probe allowed 60 seconds; these
unequal diagnostic deadlines are not a before/after latency benchmark.

Earlier no-history runs recorded four and six screening timeouts around 150.4
seconds. Their logs did not retain stdin progress, so the reproduction does not
establish the cause of every historical timeout. Genuine provider/network delays
can still reach the unchanged deadlines.

## Real first-use journeys

Fresh isolated standalone installs used empty Tide storage, real online discovery,
the inherited Codex login and the default five-card request. Only the no-history
harness set isolated `sources=[]` to simulate missing clients. Original sessions
and normal user settings were preserved.

| Journey | First published | Five-card delivery | Receipt replay | Final request attempts |
| --- | ---: | ---: | ---: | ---: |
| No local history | 88.376 s | 95.084 s | 0.259 s | 25 recommendation |
| Actual local sessions | 118.599 s | 288.226 s | 0.151 s | 113 recommendation + 8 todo = 121 |

Neither run recorded a model timeout. The personalized run required another
production wave: its first wave accepted three of eleven candidate attempts and
eight returned empty. Its slower delivery than the preceding observation is
retained; fixing transport does not establish a first-five latency improvement.
The harness polls completion every five seconds. Final attempt counts come from
the durable request counters after worker exit; the no-history delivery snapshot
reported 23 before cancellation completed, while the final counter was 25.

All ten delivered cards had public references and independent source-support
assessments. All five personalized cards also had session references. Receipt
replay preserved identical cards, subsequent cached-only requests returned no
unseen cards, settings stayed unchanged, and cancellation left no active jobs or
surviving worker processes. Raw session data and logs stay in ignored local storage.

## Regression and distribution checks

Three new real-subprocess regressions cover delayed consumption of a large
Unicode/CRLF prompt with exact byte count and SHA-256, a child that never reads
until timeout, and cancellation of that child. They also verify process exit and
private-workspace removal. No extra runtime dependency is introduced.

- macOS Python 3.10.10: 765 tests passed; the corrected cleanup regression also
  passed separately.
- macOS Python 3.13.5: 765 tests passed on the final full run. The initial run
  exposed an existing test cleanup race: a cache write did not mean background
  screening had ended. The test now joins its actual background futures before
  deleting temporary storage, retaining its latency and result assertions.
- Linux arm64 Python 3.13.18: 765 tests ran, with 764 passing and one Node-dependent
  test skipped. Final distribution checks rerun the transport and corrected
  cleanup regressions from the exported source distribution.
- Architecture, repository-language and diff-whitespace checks passed.

# 0.14.5 continuous candidate scheduling

Checked locally on 2026-11-09. Cached exploration, work reviews and ordinary card
writing now use one bounded executor and one pending-candidate map. Finished
candidates publish on the controller thread; vacant slots can immediately consume
new checked evidence. The former per-round executor barrier, first-round hold
branch and unused synchronous refill entry point were removed. Source preparation
and final publication remain separate responsibilities.

The candidate allocator reserves in-flight articles, focus allowances and direction
shares before submitting another task. A second deep-dive question still waits for
an accepted first title. Six card tasks per batch and twelve shared model calls
remain the limits. Model, evidence windows, source-selection budgets, quality
thresholds, stock target and normal user settings are unchanged. No setup step or
new user configuration was added. See [runtime boundaries](architecture.md).

## Controlled scheduler regressions

The same two deterministic scenarios ran against the exported 0.14.4 checkout and
the new scheduler. Both failed at the intended wait assertion on 0.14.4 and passed
on 0.14.5:

- A blocked writer plus an empty candidate: old code started five writers and
  published three cards, but did not refill the empty slot before the blocked
  sibling was released. The new scheduler started the sixth candidate while that
  sibling remained blocked, then completed exactly five distinct cards.
- New evidence arriving during writing: old code stayed at four published cards
  behind one blocked writer. The new scheduler used newly screened evidence to
  publish five before that writer was released, then completed the eight-card
  production batch. Every published fixture material was screened as usable.

These are controlled scheduling regressions, not live-model latency measurements.
Existing regressions retain checks for bounded attempts, empty/failed/rejected
candidates, topic caps, accepted-title dependencies, publication and durable state.
Tests that asserted an execution-round count now assert dispatch, budget and
outcome invariants. The allocator's historical `rounds` diagnostics field describes
allocation checkpoints; it no longer represents a writing barrier.

## Real first-use journeys

Each journey installed a fresh standalone Skill, used an empty Tide data directory
and requested the normal five cards. Online discovery and the inherited Codex
login were real (`codex-cli 0.162.1`, `gpt-6-astra`, low effort). The no-history
harness used only an isolated `sources=[]` setting to simulate missing clients.
Original sessions and normal user settings were not modified or deleted.

| Journey | First published | Five-card delivery | Receipt replay | Final request attempts |
| --- | ---: | ---: | ---: | ---: |
| Actual local sessions and online discovery | 88.321 s | 146.469 s | 0.119 s | 70 recommendation + 8 todo = 78 |
| No history, first run | 77.544 s | 224.694 s | 0.248 s | 37 recommendation |
| No history, independent fresh repeat | 76.168 s | 85.678 s | 0.487 s | 23 recommendation |

The preceding 0.14.4 observations were 248.983 seconds with actual sessions and
121.121 seconds without history. The personalized run filled five in one production
wave rather than two; its observed delivery time fell about 41%. In the first new
no-history run, four cards published by about 85 seconds, but six screening calls
hit the existing 150-second timeout. The fifth waited for recovered screening.
The independent repeat had no recorded screening failures and delivered in about
86 seconds. Both observations are retained: this does not establish a stable
no-history speedup or a latency guarantee. Inputs, live sources and provider load
vary, and the harness polls CLI completion every five seconds.

All fifteen delivered cards had public references and passed independent
source-support checks. All five personalized cards also had session references;
the ten public-only cards had none. Each original request ID replayed identical
content. Subsequent cached-only requests returned two distinct extra cards in the
first public-only run, one in its repeat, and no unseen stock in the personalized run. Every run
retained unchanged settings, preserved delivered cards after cancellation, and
ended with no active jobs and all detached worker processes exited. Request counts
include validation and background work through worker exit, not token or monetary
cost. Raw personalized content and logs remain in ignored local validation storage.

## Quality and portability verification

The unchanged eight authored holdout cases were repeated twice using
`evals/run_cards.py --first-batch --no-fetch --repeat 2`, the same inherited model
and fresh evaluation storage. Source screening matched all 16 expected decisions.
End-to-end delivery/rejection matched 11/16, versus the preceding 0.14.4 observation
of 12/16. There were five positive omissions, no negative acceptances and no
model/transport failures. Music and paper-storage positives were omitted in both
repetitions; the leaf positive was additionally omitted once. Leaf omissions also
occurred in the earlier 0.14.3 comparison documented below.

The evaluation exited nonzero and is not reported as a complete quality pass.
This particular evaluation calls the unchanged screening, direct writer and
publication paths; it does not invoke the refactored candidate scheduler. Its
varying positive omissions remain a limitation of the model-backed writing path,
not evidence of quality equivalence. The controlled scheduler regressions and
live journeys above provide the evidence for the actual scheduling changes.
No thresholds or expected labels were relaxed to improve these results.
The two quality repetitions took 128.840 and 110.420 seconds, with 19 total model
calls. Fixture SHA-256:
`13129d8f7ffaccffaed9bd340e7ae295cc58e4edb6ee05fb2f9042548c5022dd`.

| Environment/check | Result |
| --- | --- |
| macOS, Python 3.10.10 | 762 tests passed; 93.912 seconds |
| macOS, Python 3.13.5 | 762 tests passed; 93.892 seconds |
| Linux arm64, Python 3.13.18 | 762 tests run: 761 passed, 1 skipped; 66.951 seconds |
| Portable distribution | Wheel, standalone Skill, source ZIP and independently rebuilt sdist passed isolated macOS and Linux checks |
| Static checks | JavaScript syntax, import cycles, contributor language and whitespace passed |

The Linux skip requires Node; that frontend test passed on macOS. Linux tests ran
from the final runtime/test source allowlist export, and Linux packaging checks
used the macOS-built sdist. The renamed candidate planner is included in the
installer's explicit runtime allowlist. The first full regression pass exposed
one stale test import of the retired round planner; the corrected full suites
above include its replacement. Windows execution remains unverified. Source
exports exclude original sessions, caches and private validation results.

---

# 0.14.4 first-five latency validation

Checked locally on 2026-11-09. Cold first-batch screening now runs in smaller,
independent calls. Checked chunks can enter writing while other chunks are still
running. The scheduler observes partially persisted results instead of waiting
for their parent job to finish, and avoids starting another initial screening
wave while the current one is still pending.

No onboarding step, required setting, model change, stock-target change or request
budget change was added. Article selection budgets and the text available for each
article are unchanged, as are screening, quotation, source-support, preference
and publication checks. Background work remains under the existing model-process
limit. Later non-bootstrap screening keeps its original chunk size.

## Live cold delivery

Each run used a newly installed standalone Skill and an empty Tide data directory,
the normal five-card CLI request, stock target 48, and the inherited Codex login
(`codex-cli 0.162.1`, `gpt-6-astra`, low reasoning effort). Online sources were
fetched live. The no-history harness simulated absent clients with `sources=[]`;
normal users need no additional operation. Original sessions and settings were
not changed.

| Journey | 0.14.3 five-card delivery | 0.14.4 five-card delivery | Observed reduction | First published | Receipt replay |
| --- | ---: | ---: | ---: | ---: | ---: |
| Actual local sessions and online discovery | 385.188 s | 248.983 s | 35% | 88.758 s | 0.232 s |
| No available session history, public discovery | 250.735 s | 121.121 s | 52% | 82.012 s | 0.132 s |

These are single-host observations from successive live runs, not a controlled
benchmark or latency guarantee: session inputs, public sources and provider load
can vary. The delivery harness polls process completion every five seconds. The
no-history optimized run used the final runtime changes before the version label
was bumped from 0.14.3 to 0.14.4; the actual-history run used the 0.14.4 label.

- Both delivered five cards with public references and successful independent
  source-support checks. All five actual-history cards also had session references;
  the no-history cards had none.
- Both request IDs replayed identical content. Subsequent cached-only requests
  returned no repeated cards. Settings stayed unchanged, cancellation retained
  delivered content, and all detached workers exited with no active jobs left.
- Durable attempt counters after worker exit recorded 97 recommendation + 8 todo
  requests for actual history (previously 119 + 8), and 20 recommendation requests
  for no history (previously 20). Counts include validation and work underway at
  cancellation; they are not token or cost estimates.
- An intermediate streaming-only run still took 247.735 seconds for five cards:
  all four large screening calls timed out before retrying, and an early wait
  boundary allowed another wave to overlap. Smaller screening calls and retaining
  the initial job within the existing batch deadline address these observed delays.

Private session excerpts, generated personalized cards and raw logs remain in
ignored local validation storage. Cold generation still takes minutes; these
checks do not establish broad user usefulness or task execution success.

## Quality and regression checks

Deterministic regressions verify that all article inputs and evidence windows
survive the smaller grouping, that cached partial results wake the writer before
a parent future finishes, and that five qualified cards can publish while one
screening chunk is deliberately blocked. No quality threshold was relaxed.

The unchanged eight authored holdout excerpts were repeated twice with the same
inherited `gpt-6-astra` configuration, no fetching and fresh evaluation directories.
The baseline was an exported 0.14.3 checkout; the optimized run used
`evals/run_cards.py --first-batch --no-fetch --repeat 2`. Fixture SHA-256:
`13129d8f7ffaccffaed9bd340e7ae295cc58e4edb6ee05fb2f9042548c5022dd`.

| Fixed sample result | 0.14.3 baseline | 0.14.4 compact first batch |
| --- | ---: | ---: |
| Expected source screening decisions | 16/16 | 16/16 |
| Expected end-to-end delivery/rejection outcomes | 9/16 | 12/16 |
| Positive examples not delivered | 7 | 4 |
| Negative examples delivered | 0 | 0 |
| Model/transport failures | 0 | 0 |

Both full-card evaluation commands returned nonzero; neither is reported as a
complete pass. The optimized writer declined the music and paper-storage positive
examples in both repetitions, after successful screening and without a reported
publication-check rejection. The baseline also declined both examples, plus leaf
examples in both repetitions and the ceramic example once. No newly failing
fixture appeared in this sample. These small stochastic runs establish neither
broad quality equivalence nor a quality improvement; the existing over-rejection
limitation remains. Quality gates and authored expected labels were not changed
to make this comparison pass.

| Environment/check | Result |
| --- | --- |
| macOS, Python 3.10.10 | 760 tests passed; 112.595 seconds |
| macOS, Python 3.13.5 | 760 tests passed; 120.927 seconds |
| Linux arm64, Python 3.13.18 | 760 tests run: 759 passed, 1 skipped; 71.954 seconds |
| Build/install | Wheel, standalone Skill, source ZIP and independently rebuilt sdist passed isolated macOS and Linux checks |
| Static checks | JavaScript syntax, import cycles, contributor language and whitespace passed |

Linux unit tests ran from the portable source allowlist export; the Node-dependent
frontend test was skipped there and passed on macOS. Linux packaging was checked
from the macOS-built sdist. Windows execution remains unverified. Release export
checks include source/documentation integrity and exclusion of local runtime state.
Live-installed runtime files match the final sources (apart from the documented
no-history version-label difference).

---

# 0.14.3 first-use and release validation

Checked locally on 2026-11-09. No first-use setup step, consent gate, new required
setting or default budget change was introduced. Automatic generation no longer
depends on the legacy `onboarded` flag. Empty collected session scopes can deliver
public discovery; session-backed balance resumes when usable sessions appear.

## Runtime and distributable checks

| Environment | Result |
| --- | --- |
| macOS, Python 3.10.10 | 757 tests passed; 115.178 seconds |
| macOS, Python 3.13.5 | 757 tests passed; 111.754 seconds |
| Linux arm64, Python 3.13.18 | 757 tests run: 756 passed, 1 skipped |
| Build/install | Wheel, standalone Skill, source ZIP and independently rebuilt sdist passed isolated checks on macOS and Linux |
| Exported documentation | Required source members, local Markdown links and sample command startup checked after extraction |

The Linux skip is the Node-dependent frontend regression; it passes on macOS.
JavaScript syntax, import-cycle, contributor-language and whitespace checks pass.
Windows remains experimental, and third-party API compatibility is covered by
real loopback HTTP transport tests, not a live third-party account. HTTP 400,
401, 403, 429 and 503 diagnostics retain safe error handling and Chinese output.

A parallel verification run exposed test interference: simulated model transports
shared the user's process capacity, and a late-search test observed screening
before pairing finished. The test runner now uses an isolated capacity directory,
and the late-search test waits for the completed background job. The passing macOS
runs above include both fixes; they do not relax runtime limits or assertions.

## Live first-use journeys

Both journeys installed a fresh standalone Skill outside the source tree and used
new, empty Tide data directories. They called the actual CLI with the default
five-card request, stock target 48 and unchanged request budgets. Generation used
the existing Codex login and inherited model (`codex-cli 0.162.1`, `gpt-6-astra`,
low reasoning effort); public sources were fetched live. No authored article
fixture or previously populated Tide cache supplied these cards.

| Journey | First published | Five-card delivery | Receipt replay | Final model request attempts |
| --- | ---: | ---: | ---: | ---: |
| Actual local sessions and online discovery | 104.800 s | 385.188 s | 0.330 s | 119 recommendation + 8 todo = 127 |
| No available session history, public discovery | 241.751 s | 250.735 s | 0.134 s | 20 recommendation, 0 todo |

The no-history harness used an isolated `sources=[]` setting to simulate absent
client histories; the product does not require that operation. All other provider,
source-discovery, count and budget defaults remained unchanged. Neither journey
modified the user's normal settings or original session files. Request counts come
from durable attempt counters after worker exit, including validation, background
work and attempts already underway around cancellation; they are not token or
monetary estimates. These are two single-host observations, with other validation
work running on the host, not latency guarantees or a comparative speedup claim.

- Actual-history delivery contained five cards with both session references and
  public references. Each passed the independent source-support check. The next
  cached-only request correctly returned no old cards when no unseen stock remained.
- No-history delivery contained five public-reference cards, zero session
  references and five successful source-support checks. The next cached-only
  request returned one additional, distinct card.
- Both original request IDs replayed identical card content. After test-triggered
  cancellation, both retained published content, had no active jobs and all their
  worker processes exited. Normal first-use settings remained unchanged.
- The initial actual-history run exposed a language-replay defect: observing
  sessions changed automatic language detection during generation. The final run
  above passed from a fresh installation after fixing receipt language stability.
  Explicitly changing language or other request criteria still requires a new ID.

Private session excerpts, generated personalized cards and raw execution logs stay
in ignored local validation storage. These runs establish functional first-use
behavior, not broad user usefulness, long-term quality or task execution success.
Cold generation still takes minutes; cached receipt delivery remains fast.

## Git history and release contents

Gitleaks 8.30.1 scanned all reachable Git history at the pre-release baseline
(156 scanned commits, about 4.53 MB). Six findings came from deliberately invalid
credentials in historical redaction tests. Each was reviewed; the ignore file
contains only their exact commit/file/rule/line fingerprints, with no file-wide or
rule-wide exclusions. The reviewed scan reported no remaining findings. No Git
history was rewritten. This is a secret-pattern audit, not proof that all possible
private material or sensitive concepts can be recognized.

Source archives include contributor tools, tests, sample fixtures and linked docs.
The sdist is rebuilt independently before its wheel is installed and checked.
Portable exports are also scanned separately for unintended state, high-signal
secrets and developer paths. Original sessions and private validation outputs are
excluded. Public hosting, hosted CI and Windows execution remain deferred.

---

# 0.14.2 internationalization validation

Checked locally on 2026-11-09. Repository prose, Skill metadata and default
runtime diagnostics now use English. Chinese UI copy, language processing,
source evidence and persisted compatibility identifiers remain supported.

| Environment | Result |
| --- | --- |
| macOS, Python 3.10.10 | 750 tests passed; 90.086 seconds |
| macOS, Python 3.13.5 | 750 tests passed; 89.999 seconds |
| Linux arm64, Python 3.13.18 | 750 tests run: 749 passed, 1 skipped; 66.563 seconds |
| Contributor language | Documentation, Python comments/docstrings and literal exceptions, and standalone JavaScript line comments passed |
| Architecture / JavaScript | No internal import cycles; syntax checks passed |

The Linux skip requires Node, which is absent from the Python container; that
frontend regression passes on macOS. Windows execution and hosted CI remain
deferred. Runtime dependencies remain standard-library only.

Browser checks verified English/Chinese switching, matching localized HTTP 400
configuration errors, collapsed Advanced settings, no consent field, and no
horizontal overflow at 390px. The three browser-console entries were expected
HTTP 400 responses from deliberately invalid test requests, not JavaScript
exceptions.

Regression tests cover English diagnostics with Chinese presentation, dynamic
message templates, unchanged unknown text and original card content, cached
receipt replay after a localized failure, and bounded recovery with canonical
or legacy errors. Template parameters are preserved rather than translated as
arbitrary interface fragments.

An isolated live Codex sample delivered one English card using two model
requests, first published after 19.797 seconds. Receipt replay matched, the job
completed and the worker exited. Inputs were authored excerpts; original agent
sessions and normal settings were untouched. This single sample is a smoke
check, not a latency guarantee or a new broad recommendation-quality benchmark.

Wheel, standalone Skill, extracted source/Skill archives and detached empty-input
completion passed release checks on macOS and Linux. The artifacts include
SHA256SUMS and an explicit source allowlist; export scanning found no high-signal
secret or developer-path matches. Git hosting, commits and pushes are outside
this local validation.

See [internationalization](internationalization.md) for the retained Chinese
content boundary. The following 0.14.1 measurements are historical results from
the preceding release pass.

---

# 0.14.1 local release validation

Checked on 2026-11-09. These are local results, not hosted CI results or a claim
of universal provider compatibility. Git hosting, public release publication and
Windows execution are deferred.

## Runtime and installation

| Environment | Result |
| --- | --- |
| macOS 26.6.2 arm64, Python 3.10.10 | 748 tests passed; 121.655 seconds |
| macOS 26.6.2 arm64, Python 3.13.5 | 748 tests passed; 116.304 seconds |
| Linux arm64 container, Python 3.13.18 | 748 tests run: 747 passed, 1 skipped; 68.450 seconds |
| macOS and Linux fresh installations | Wheel import, standalone Skill integrity, source archive installation, extracted Skill integrity, and detached empty-input completion passed |
| Browser | Fresh discovery without setup redirect; save without consent checkbox; Advanced settings collapsed by default and expandable; Chinese/English; 390px layout without horizontal overflow; no console errors |
| API transport | Real loopback HTTP tests passed for strict schema, legacy `max_tokens`, and omitted capability fields; redirects are not followed, upstream error payloads are not exposed, non-object output is rejected |

The Linux image was `python:3.13-slim`, digest
`sha256:e48f59cdba69a3cbd9ed2cf0f348d90d45a8d350d98134cf1070bc106ee9ed90`.
Its missing Node executable skips one frontend test; that test and JavaScript
syntax checks pass on macOS. Architecture checks found no internal import cycles.
Build/test tools must be installed from `requirements-dev.txt`; an intermediate
Linux run without them failed on missing setuptools, not a runtime dependency.
Windows branches have unit coverage, but Windows is experimental until run on
a Windows host. No third-party API account was exercised in this round.

## Real model checks

Provider: Codex CLI 0.162.1, `gpt-6-luna`, low reasoning effort. All inputs below
are authored synthetic excerpts or sessions in isolated storage. No original
agent session files were scanned, modified or deleted.

- Fixed holdout: 8 cases repeated twice, **16/16** expected keep/drop outcomes,
  10 delivered cards, 6 rejected sources, zero model failures, false acceptances
  or false rejections. 22 model requests; runs took 318.977 and 371.679 seconds.
  Fixture SHA-256: `13129d8f7ffaccffaed9bd340e7ae295cc58e4edb6ee05fb2f9042548c5022dd`.
- Journeys: a complete run passed **8/9**, covering personalization, artifact
  cards, explicit exclusion, soft preference, unsupported claims, successive
  deliveries/receipt replay, injected timeout and assistant-only suggestions.
  The remaining fixture said “later”; extraction correctly deferred it, while
  the test expected immediate delivery. After making the fixture explicitly
  actionable now, the targeted todo-completion rerun passed **1/1**: initial
  delivery, closure after user confirmation, and removal from receipt replay.
  These are separate runs, not a claim of a single 9/9 run. The complete run
  used 17 model requests; the targeted rerun used 3.
- One-command sample: 1 card delivered, 2 model requests, first publication in
  26.207 seconds, identical receipt replay, completed job and observed worker
  exit. Normal settings and private histories were untouched.

An earlier journey run exposed a production defect: schema-valid knowledge
cards containing `task: null` were rejected as task cards. This is fixed and has
a learn/auto regression test. The harness was also corrected to refresh the
configured preference policy before publication, matching production behavior.
Earlier failed reports are retained locally alongside the final reports.

The small fixtures do not measure user usefulness, long-term recommendation
quality, task execution success or live article retrieval. Timeout and unsupported
claim cases inject faults deliberately. Artifact cards were validated and
delivered, not executed. Repeated holdout results do not establish an SLA.

## Performance and artifacts

Five status reads per synthetic ledger on the macOS host:

| Historical receipts | Ledger bytes | First read | Median read | Rewritten |
| --- | ---: | ---: | ---: | --- |
| 0 | 48 | 14.39 ms | 0.65 ms | No |
| 1,000 | 1,612,826 | 12.48 ms | 4.65 ms | No |
| 10,000 | 16,147,826 | 88.78 ms | 50.35 ms | No |

This measures local status reads with synthetic receipt history, not model or
source retrieval latency. It is not a before/after speedup comparison.

The release checker builds a wheel, sdist, standalone Skill ZIP, allowlisted
source ZIP and SHA256SUMS. ZIP metadata is deterministic. Exported members are
checked for symlinks, unintended state directories and high-signal secret/path
patterns. Historical excerpt fixtures and developer notes are excluded from
portable source archives. This is not a complete secret scan or Git-history audit.

## Reproduce

```sh
python3 -m pip install -r requirements-dev.txt
python3 scripts/test.py
python3 scripts/check_architecture.py
python3 scripts/check_javascript.py
python3 scripts/release_check.py
python3 scripts/benchmark_ledger.py
```

These additional commands call the configured model; use a new output directory
for each run:

```sh
python3 scripts/try_sample.py
python3 evals/run_cards.py --output .local/cards-check --no-fetch --repeat 2
python3 evals/run_journeys.py --output .local/journeys-check
python3 evals/run_journeys.py --output .local/todo-check --case todo-completion
```

Default stock and generation budgets are unchanged. Light mode remains optional.
Starting discovery does not require an authorization checkbox or setup wizard.

## 0.18.10 — Luna defaults and recommendation value

Validated on 2026-11-12 on macOS with the registry distribution installed into
isolated runtime/data directories. The user's real histories and logged-in CLI
backends were read; no session or memory data was modified by the test harness.

- 936 regression tests passed. Coverage includes all four Codex call stages using
  `gpt-6-luna`, explicit overrides, host switching, editorial priority and rejection,
  preservation of longer conditioned copy, stale incidental search intent and
  repeated-interest delivery fatigue. JavaScript syntax and repository language checks passed.
- A real controlled review used Codex `gpt-6-luna` and TraeX
  `DeepSeek-V4.1-Flash`, with host identity explicitly passed through execution
  context and actual model names recorded. Each rejected the three reported game
  cards and an overgeneralized experimental claim, accepted two substantive
  controls, and ranked the stronger explanation ahead of the narrower finding.
  Synthetic controls were isolated evaluation data, not published recommendations.
- In a real understanding call, each backend kept further inspection of an
  existing animation implementation as operational background, while extracting
  the separate, explicit planning/memory learning request as searchable interest.
- Final-runtime cold start delivered five Chinese knowledge cards in 172.8 seconds
  through Codex and 218.0 seconds through the Trae host/TraeX backend. The Codex
  run recorded Luna for search, understanding, writing and editorial review.
  TraeX retained the user's own CLI model. The first batches covered agent
  evaluation, architecture, runtime costs and memory; none repeated the game
  interest. These are observed runs, not latency or relevance guarantees.
- The Codex run accepted five and rejected six reviewed proposals (five evidence,
  one low-value); TraeX accepted six and rejected two low-value proposals before
  the remaining refill work was intentionally cancelled. Both delivered five;
  reserve completion and unfinished todo processing are not claimed.
- Cross-host receipt replay preserved all five IDs, order and displayed card text
  in 0.8 and 0.7 seconds. Transient background status can legitimately differ.
- A real 0.18.9-to-0.18.10 bootstrap upgrade retained settings and sentinel data.
  Invoking the older Skill afterward reused the shared newer runtime without
  downgrading it. Upgrade verification made no model calls.
- Wheel, sdist, source and standalone Skill installation/integrity checks passed,
  including detached empty-input completion and the allowlisted release-content
  audit. Rebuilt final runtime members were compared byte-for-byte with the
  registry runtime used by the live journeys.

The earlier 0.18.9 controlled review helper used a host label without the required
execution-context object. Its Trae-labelled controlled outputs are not independent
TraeX evidence. The real 0.18.9 packaged `--agent trae` journey was separate;
the 0.18.10 controlled check above corrects the helper and verifies actual backends.

Quality remains a judgment, not an objective acceptance score. The demonstrated
improvements are scoped to the regression cases and observed batches. Soft
context can still concentrate a batch around the current broad subject; no fixed
domain quotas or extra user configuration were added.

## 0.18.11 — Reading taste across retrieval and review

Validation date: 2026-11-13. These are development regression observations, not a
claim that subjective recommendation quality is solved.

- 937 regression tests passed; architecture, JavaScript and repository-language
  checks passed. The new regression rejects contradictory accept/routine-detail
  decisions and preserves the industrial value classification.
- Real Codex `gpt-6-luna` and TraeX `DeepSeek-V4.1-Flash` editorial calls rejected
  all four reported weak UI cards, a deliberately weak extraction from a good
  industrial source, and a generic architecture explanation that escaped the
  first full journey. Both preserved two authored industrial lessons and an
  authored explanatory control. Historical interests remain available to the
  pipeline but are now withheld from the independent value judge. No current
  question was supplied to override the standard.
- A six-case authored regression ran through the actual writer, editor, storage
  and cached delivery: three substantive controls were delivered, and all three
  routine implementation sources were rejected. Model failures: zero. These
  synthetic examples are retained in `evals/reading_taste.json`.
- A fresh registry ZIP passed the release checker, including wheel imports,
  standalone/Skill integrity, source and sdist installation, detached empty-input
  completion and release-member auditing.
- A real 0.18.10-to-0.18.11 bootstrap upgrade preserved settings and sentinel
  data. The old Skill launcher used the updated shared runtime.

- Final-package cold journeys used real local history, no artificial current
  context, Chinese output, and the production wave/call limits. Only reserve
  stock was reduced to eight for the test. Codex delivered five in 316.5 seconds;
  replay from TraeX preserved the exact card receipt.
- TraeX did NOT meet the five-card cold-start criterion within 900 seconds. Six
  cards were stored, but two subscription cards were withheld by the existing
  source ratio, leaving four deliverable search cards. Continuing the invocation
  delivered those four; replay from Codex preserved that receipt. The original
  timeout is retained in the acceptance log, not counted as a successful run.
- Quality regressions and installation checks passed; first-batch latency remains
  a limitation, especially on TraeX. Some batches still concentrate on related
  research topics. No latency improvement or universal subjective-quality claim
  is made for this release. Source quotas and quality gates were not relaxed to
  make the cold-start check pass.

## 0.18.12 — Cold-start scheduling and supply

Validation date: 2026-11-13. Timing observations below are individual real runs,
not a controlled benchmark or a latency guarantee.

- 944 regression tests passed. Event-gated concurrency tests prove that another
  input batch starts while a writer is blocked, and search starts before the last
  cold analysis finishes. Empty knowledge batches make no writer call. All
  prepared excerpts are assigned once within the eight-excerpt writer limit.
- Regression covers exhausted-interest supply falling back to public exploration,
  while explicit topics stay focused. Reviewed common words and compounds remain
  searchable; explicit local names and unknown codenames remain excluded.
- Architecture, JavaScript, repository-language and release-content checks passed.
  Fresh registry/standalone installs, wheel imports, source/sdist installation,
  integrity and detached empty-input completion passed. A real 0.18.11 upgrade
  preserved settings and sentinel data; the old launcher used the shared update.
- Final registry ZIP journeys ran with isolated Tide data, real local history,
  no injected current context, Chinese output and knowledge-only requests. Only
  reserve stock was reduced to eight; wave and model-call limits stayed at the
  production defaults. Codex used gpt-6-luna; Trae used the TraeX backend and its
  account-selected DeepSeek-V4.1-Flash model.

| First five deliverable cards | 0.18.11 observation | Final 0.18.12 observation |
| --- | --- | --- |
| Codex | 316.5 seconds | 112.2 seconds |
| Trae / TraeX | Four at the 900-second deadline | Five in 232.2 seconds |

The first card appeared at 72.4 seconds for Codex and 165.1 seconds for TraeX.
The jobs reserved 24 and 23 model requests respectively before cancellation of
remaining reserve work. Both hosts replayed the exact receipt from the other
backend without consuming it again. All ten delivered cards carried the current
independent editorial-review record and search provenance; the subscription
quota, model defaults and editorial thresholds were unchanged.

Intermediate runs exposed real residual bottlenecks: the first scheduling-only
candidate took 251.0/542.2 seconds (Codex/TraeX); the next candidate finished
TraeX in 197.2 seconds but stalled Codex at one card after exhausting its current
interest-search supply. That Codex run was explicitly interrupted, not counted
as a pass, and led to the exhausted-supply fix before the final package test.

Semantic inspection found supported research/industrial takeaways rather than
routine implementation instructions. Recommendation quality remains subjective;
the Codex batch was concentrated on RAG, so subject diversity remains a limitation.
These runs demonstrate faster successful cold delivery, not universal latency or
quality guarantees. No extra installation step or user setting was introduced.
