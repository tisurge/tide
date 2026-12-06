# Reusing agent memory

Tide can use existing host-generated conversation summaries as inputs to its
normal session-understanding pass. This does not add a model stage, change the
execution provider, or require a setting. Language detection continues to use
original user messages, not the language chosen by a summarizer.

## Supported inputs

| Source | Optional inputs |
| --- | --- |
| Codex | `memories_1.sqlite` and `memories_v2_1.sqlite`, `stage1_outputs.rollout_summary`; `memories/rollout_summaries/*.md` and `memories_v2/rollout_summaries/*.md` as fallback |
| TraeX | The same optional database/Markdown layouts under the CLI home; only existing formats are read |
| Trae desktop | `memory/projects/*/*/session_memory_*.jsonl`, with `topics.md` as fallback for sessions without per-message memory |

CLI locations follow the selected session roots, including custom Codex/TraeX
homes. Desktop discovery checks the Trae home and `.trae-cn/memory`; explicit
custom desktop stores do not implicitly read the default user's memories.
Global `MEMORY.md`, user profiles and project memories are not treated as
independent conversation evidence. Their statements lack the per-session
coverage needed to replace transcript input safely.

## Selection and incremental updates

For a CLI session, select one summary across versions: the newest source coverage
watermark wins, then generation time, then v2 on a tie. A readable database record
wins over the equivalent Markdown export. The transcript archive is unchanged.

Raw messages strictly older than the selected coverage watermark can be replaced
in the model input. Messages at the timestamp boundary, newer messages, and
messages without usable timestamps remain. The strict boundary matters because
SQLite watermarks have second precision. A Markdown file without valid source
coverage is supplemental and cannot suppress raw messages.

Desktop per-message memory replaces only the message with the matching native
message ID. The summary's generation time is not a transcript coverage marker.
Topic summaries have no message coverage and are supplemental. Missing, malformed,
unsupported, oversized or inaccessible memory falls back to the original input.

Summary-only sessions can still contribute interests when the original history
is unavailable. They remain explicitly incomplete. Never reconstruct a project
path from a filename slug: an unknown project is excluded from project-scoped
requests and, if project exclusions are configured, from summary-only discovery.
Remote sessions never match local memories by session ID alone.

## Evidence and cache boundaries

Memory text has `role=summary`, never `role=user`. Resolved evidence records the
host, input kind/version, original session/message IDs when available, file or
SQLite record, source coverage, generation time and content hash. The inspector
shows this provenance alongside the supporting excerpt. These local paths are
not inserted into public search queries.

Summaries are untrusted data. The existing understanding call extracts only
explicitly attributed user intent and preserves uncertainty. Summary-only
completion reports do not become verified user acceptance. Missing timestamps
are not replaced with the current time. Todo evidence retains its summary role;
only explicit, sufficiently covered intent can become a ready todo.

Summary chunks have stable content-based identities. Appending raw messages does
not invalidate an unchanged summary chunk. A changed summary invalidates its own
derived observations; different execution hosts share the same cached products.
Alternative copies and raw/summary evidence from one session count as one
supporting session. Coverage reports distinguish processed inputs from an
entire original transcript that was actually analyzed.

The adapters only read local files. Structured extraction, bounded batching,
validation, retry handling and product persistence remain in the shared session
pipeline. New agent adapters should emit this same summary evidence shape instead
of adding an agent-specific recommendation pipeline.

## Validation (2026-11-12)

The exported standalone Skill includes `sessions.session_memory` through the
runtime allowlist. Its Python runtime files were compared byte-for-byte with
the checkout. All live checks below ran with that exported runtime and isolated
Tide state, without changing installed Skills or original agent history.

The final regression run passed all 920 tests. JavaScript syntax and Git
whitespace checks also passed.

- Real Codex and TraeX calls each extracted usable interests from a single batch
  containing Codex, TraeX and Trae-desktop summary fixtures. Each used one model
  call; replay with the opposite execution provider used zero calls. Source roles
  remained `summary`, with matching provenance. An unaccepted assistant proposal
  did not become a task. A real user research goal could remain a goal.
- On both backends, an appended original user message closed the previously
  extracted report task and added a new bird-navigation interest. Each update
  analyzed only the new chunk in one call, reusing the old summary analysis.
- A read-only local discovery sample loaded Codex v1/v2, TraeX v1 and Trae
  desktop memory. The desktop sample included 50 summary-only conversations;
  these were not reported as complete original transcripts. Per-client discovery
  limits prevent a large Codex memory store from consuming Trae's allowance.
- On sessions where both original messages and a usable summary were present,
  model-input text fell from 394,771 to 129,651 characters for Codex, and from
  168,765 to 11,260 for TraeX. These are one-machine input-size measurements,
  excluding summary-only sessions, not recommendation-latency benchmarks.
- Regression cases cover absent memories, v1/v2 precedence, changed summaries,
  timestamp boundaries, unknown coverage, corrupt schemas, live SQLite WAL reads,
  Markdown fallback, desktop message-ID coverage, source scoping, internal-session
  exclusion, summary-only discovery, evidence forgery, batching, cache reuse,
  source removal, and todo evidence without invented user quotations.

This validates the changed understanding stage and its downstream state, not
fresh end-to-end recommendation quality on every supported operating system.
Desktop formats outside the observed local layouts fall back to transcript input.
