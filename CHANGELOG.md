# Changelog

## Unreleased

- Fetch public article excerpts through the system HTTP CONNECT proxy when configured, respect proxy exclusions, and keep network failures retryable.
- Deliver available cards when a default cold-start wait ends. An explicit minimum still applies.
- Continue a productive refill after an empty sample and its cooldown, and show when background work is queued.
- Reuse the chat language for subsequent warmups and refills in the same project and host.

- Remove built-in private project names from site discovery; use local user
  exclusions and session context, with synthetic names in regression tests.
- Correct the README's shared-runtime update instructions and remove the obsolete
  demo link. Document the separate standalone Skill export workflow.
- Replace the two legacy evaluation sets with authored synthetic material and
  new case IDs; earlier reports cannot be compared directly with the new inputs.

## 0.19.9

- Detect and filter low-quality unsolicited sources (cloud vendor console manuals, SEO glossary/encyclopedia Q&A pages, reprint portals, and single-flag troubleshooting blogs) with precision-tiered rules designed to avoid false positives on genuine engineering content:
  - **Tier 1 — Zero-False-Positive Structural Source Filter (`src/tide/sources/source_identity.py`, `src/tide/sources/search_policy.py`, `src/tide/recommendation/generation/evidence_preparation.py`, `src/tide/feed/feed_inventory.py`, `src/tide/recommendation/quality/card_publication.py`)**:
    - Add `low_quality_source_reason()` to deterministically detect unambiguous low-signal unsolicited sources: cloud/SaaS vendor console manuals (`support.huaweicloud.com`, `help.aliyun.com`, `cloud.tencent.com/document/`, `cloud.baidu.com/doc/`, `volcengine.com/docs/`, `docs.aws.amazon.com`, `cloud.google.com/docs/`, `learn.microsoft.com`, `docs.github.com`, `feishu.cn/hc/`, etc. — never touching vendor engineering blogs such as `blog.cloudflare.com`, `aws.amazon.com/blogs/`, `cloud.google.com/blog/`, `anthropic.com/engineering/`, or `github.blog`), pure SEO/reprint/encyclopedia portals (`bbs.huaweicloud.com/blogs/`, `developer.aliyun.com/article/`, `cloud.tencent.com/developer/article/`, `csdn.net`, `cnblogs.com`, `jianshu.com`, `51cto.com`, `baike.baidu.com`, `pingcode.com/baike/`, `worktile.com/kb/`, `geeksforgeeks.org`, etc.), bare generic documentation titles (such as bare "User Guide" / "Documentation" titles in English or Chinese, stripping only explicit vendor doc suffixes so project overviews are never false-positived), SEO glossary/metrics Q&A templates, and single-error troubleshooting notes.
    - Add `explicit_howto_request()` escape hatch so explicit user troubleshooting or documentation lookup requests are never blocked, and never filter user-supplied materials or seeds.
    - Enforce across search retrieval (`filter_results()`), candidate preparation (`eligible()` and post-enrichment live title checks), publication (`publish()`), and stock eligibility (`ready_cards()`, surgically excluding low-quality unshown cards without invalidating good stock).
  - **Tier 2 — Gray-Zone Live Page Verification & Independent Screening (`src/tide/sources/source_identity.py`, `src/tide/sources/article_text.py`, `src/tide/recommendation/generation/evidence_preparation.py`)**:
    - Add `needs_live_quality_verification()` for gray-zone search snippets from unknown documentation paths (`/docs/`, `/manual/`, `/guide/`, `/kb/`, `/baike/`), bare 2-6 CJK character menu titles, or mixed-quality Chinese UGC portals (`zhihu.com`, `juejin.cn`, `mp.weixin.qq.com`, etc.): never hard-blocked, but stripped of low-effort search-worker self-approval so `ArticleStore.enrich()` fetches live page text and independent `material_quality.screen()` evaluates the actual article.
  - **Tier 3 — Stricter Shared Reading, Search & Screening Policy (`src/tide/core/reading_policy.py`, `src/tide/sources/material_quality.py`, `src/tide/sources/search_policy.py`)**:
    - Bump `material_quality.VERSION` to `3` and `search_policy.VERSION` to `14`; explicitly reject routine cloud/SaaS user manuals, console feature settings (traffic-split percentages, API key model allowlists), SEO glossary platitudes, and single-flag troubleshooting notes as `routine_detail` / `low_value`.

## 0.19.8

- Verify live arXiv abstract titles and canonicalize arXiv URLs so unversioned papers renamed between revisions (for example `v1` -> `v2` under the same arXiv ID) never ship with stale search-snippet titles or mismatched abstracts:
  - **Canonical arXiv Landing URLs (`src/tide/sources/source_identity.py`, `src/tide/sources/social_discovery.py`)**:
    - Add `arxiv_abs_url()` and `is_unversioned_arxiv_url()` to normalize `arxiv.org` / `export.arxiv.org` `/pdf/` and `/html/` links (as well as `alphaxiv.org` and `huggingface.co/papers/` mirrors) to canonical `https://arxiv.org/abs/<id>` URLs while preserving explicit `vN` suffixes.
    - Canonicalize open-web arXiv PDF/HTML hits to `/abs/` at discovery time in `public_article_url()`.
  - **Live arXiv Title Verification & Stale-Snippet Replacement (`src/tide/sources/article_text.py`, `src/tide/recommendation/generation/evidence_preparation.py`)**:
    - Bump `article_text.FETCH_VERSION` to `5`, fetch the canonical `/abs/` HTML page for arXiv PDF/HTML URLs inside `read_page()`, and extract the live page title (`<meta name="citation_title">`, `<h1 class="title">`, `og:title`, `<title>`).
    - Always verify unversioned arXiv `search-snippet` items against the live `/abs/` page in `evidence_preparation` and `ArticleStore.enrich()`; when the live title diverges from the stale snippet (`_titles_diverge()`), replace the title and excerpt cleanly with the live version and clear stale `materialQuality` so screening evaluates the live paper, while keeping already-accepted quality decisions intact (zero extra screening calls) when titles match.

## 0.19.7

- Expand hands-on build projects far beyond mini-games into a diverse, "wow"-factor creative spectrum and eliminate nocturnal/cozy template clustering:
  - **6-Archetype Creative Lens Rotation & Anti-Monotony Guard (`src/tide/recommendation/reading/small_tasks.py`, `src/tide/recommendation/generation/skill_generation.py`, `src/tide/recommendation/quality/editorial.py`)**:
    - Bump `TASK_POLICY_VERSION` to `5` so repetitive unshown midnight/cozy-soundscape cards are automatically retired and replaced with genuinely diverse builds on refill.
    - Introduce deterministic creative-lens rotation (`_task_creative_lenses()`) across 6 distinct archetypes so consecutive waves span: (1) instant shareable visual/photo/meme/artifact generators, (2) playful zero-jargon "Aha!" interactive explainers, (3) retro OS/hardware & sensory toys, (4) witty everyday companions & personal "Wrapped"-style visual showcases, (5) crisp joyful little computer/life inventions, and (6) punchy, upbeat mini-games & physics contraptions — plus playful local remixes of cool open-internet finds.
    - Add explicit anti-monotony rules in `TASK_RULES`, `skill_generation.py`, and `editorial.py` to block repetitive late-night / midnight nocturnal/ambient cliché clustering and slight reskins of recent task cards.
  - **Broader Playful & Surprising Open-Web Discovery (`src/tide/sources/search_policy.py`, `src/tide/core/reading_policy.py`, `src/tide/sources/material_quality.py`)**:
    - Bump `search_policy.VERSION` to `13` and broaden playful exploration areas and `READING_POLICY` / `material_quality` / `_PLAYFUL_CUES` to actively surface interactive explainers, retro OS/hardware web toys, witty visual/photo generators, quirky clocks, and delightful weekend browser tools alongside indie games.

## 0.19.6

- Reorient hands-on build projects toward fun, relaxing, immediately understandable, visually surprising feed experiences — no longer tied to work sessions or dry technical workbenches:
  - **Playful, Intuitive, Delight-First Hands-On Build Policy (`src/tide/recommendation/reading/small_tasks.py`, `src/tide/recommendation/quality/editorial.py`, `src/tide/recommendation/generation/skill_generation.py`, `skills/tide/references/workflows.md`)**:
    - Bump `TASK_POLICY_VERSION` to `4` so older unshown dry workbench/sandbox cards are automatically retired from stock and replaced on refill.
    - Make `purpose="fun"` builds the primary default for unsolicited feed recommendations: instantly graspable playable mini-games, creative visual/audio playgrounds, cozy living interactive worlds/toys, and lighthearted everyday mini-apps, written in vivid everyday language focused on what you play, see, hear and get surprised by (keeping modular architecture and verification inside `task.steps` rather than card copy).
    - Add an explicit anti-boredom gate alongside anti-triviality: reject unsolicited dry engineering/infra/research workbenches, synthetic trace-replay sandboxes, metric/rubric perturbation tables, GPU/cluster/cache/routing simulators, failure-injection/regression harnesses, and mechanical paper-to-sandbox conversions unless explicitly requested by the user.
    - Remove the user-session grounding requirement from dedicated `mode=tasks` shards so fun builds can be standalone original creations (`materials="sample"`) or playful local remixes inspired by interesting interactive projects discovered on the open internet, prioritizing playful/experience public web finds ahead of dry papers.
  - **Playful Open-Web Discovery (`src/tide/sources/search_policy.py`, `src/tide/core/reading_policy.py`, `src/tide/sources/material_quality.py`)**:
    - Bump `search_policy.VERSION` to `12` and dedicate 2 of the 12 rotating `EXPLORATION_AREAS` to playable indie web games, browser puzzles, Show HN interactive web toys, creative coding, and WebAudio/generative visual experiments.
    - Explicitly accept playable web projects, interactive toys, indie games, and creative coding playgrounds under `valueBasis="experience"` or `"discovery"` in `READING_POLICY` and `material_quality` screening.

## 0.19.5

- Fix TraeX WebSearch verification failure for `tools.web_search` models, stabilize lightweight model selection, and eliminate duplicate hands-on build generations and reserve-wave shard over-splitting:
  - **TraeX Snake-Case `tools.web_search` Evidence Verification (`src/tide/core/traex_search.py`)**:
    - Accept both `tools.WebSearch(...)` and `tools.web_search(...)` in code-mode `exec` literal-query extraction, `search_expression()` parsing, and missing-alias `TypeError` fallback so models that invoke snake_case `tools.web_search` pass strict raw-tool provenance verification instead of failing every web search lane with `unverifiable WebSearch evidence`.
  - **Deterministic Stable-Tier Auto-Model Ranking & Selector Retry (`src/tide/core/model_selection.py`)**:
    - Bump `SELECTION_POLICY_VERSION` to `3`, prefer stable lightweight non-beta/non-dogfooding tiers ahead of beta/preview models via `_catalog_preference_key()`, instruct strict JSON output in `SELECTION_INSTRUCTIONS`, and retry once with the top preferred catalog model when the default selector model fails to return valid structured candidates.
  - **Hands-On Build History Retention & Reserve-Wave Shard Consolidation (`src/tide/recommendation/generation/evidence_preparation.py`, `src/tide/recommendation/generation/skill_generation.py`)**:
    - Retain up to 24 earlier hands-on build cards (`kind: "task"`) alongside `records[-30:]` in the writer `past` projection so dedicated `mode=tasks` shards no longer forget and repeatedly regenerate prior builds once card history exceeds 30 items.
    - Consolidate small steady-state reserve-wave material batches up to `SHARD_SIZE` per writer instead of splitting 2-3 materials into single-item shards, and skip spawning an extra `mode=tasks` shard when a wave has no external materials (since the primary `mode=auto` shard already covers task proposals).

## 0.19.4

- Significantly accelerate background refill throughput and eliminate multi-minute wave stalls without relaxing editorial or factual quality gates:
  - **Light-Reasoning Auto-Model Selection (`src/tide/core/model_selection.py`)**:
    - Bump `SELECTION_POLICY_VERSION` to `2` so stale cached `auto-models.json` entries automatically refresh once on upgrade.
    - Prefer catalog models that explicitly support `"low"`, `"minimal"`, or `"none"` reasoning efforts and deterministically demote models whose `defaultReasoningEffort` is `"high"`/`"xhigh"`/`"max"` without an advertised light reasoning effort (preventing `Doubao-Seed-2.1-Turbo`-class hidden-reasoning blowups in favor of fast low-reasoning models such as `deepseek-v4.1-flash`).
    - Skip slow probe candidates (`>25s`) when a faster ranked candidate is available.
  - **Public Search Circuit Breaker & Query Cache Fix (`src/tide/sources/search_workers.py`, `src/tide/core/traex_search.py`)**:
    - Escalate backoff exponentially (`600s` -> `1800s` -> `3600s`) for persistently empty/unreachable optional social lanes (`x`, `reddit`), tighten TraeX per-lane deadlines (`45s` optional social lanes, `90s` web lane), and tighten TraeX search prompt instructions to avoid extended multi-round deliberation.
    - Fix `completedQueries` cache poisoning: when the `web` lane succeeds with matched results for a non-`site:` query, an optional `x`/`reddit` failure no longer discards the query from the query cache or forces redundant re-searches on subsequent waves.
  - **Reserve-Wave Cache Reuse, Pre-Shard Topic Headroom & Smaller Batches (`src/tide/recommendation/generation/evidence_preparation.py`, `src/tide/recommendation/generation/skill_generation.py`, `src/tide/sources/material_quality.py`, `src/tide/sessions/session_context.py`)**:
    - Allow steady-state reserve waves (when no explicit topic/message or fresh `<2h` unsearched interest is present) to reuse sufficient already-approved cached materials before paying for another live search pass.
    - Cap per-topic and per-family volume across parallel shards in `prepare_batches()` against remaining ready-stock headroom, and deterministically filter already-saturated or duplicate-concept reading cards in `generate()` before paying for downstream `evidence-support` LLM calls.
    - Bound `material-quality` reserve groups to `5` items with up to `6` parallel workers, reduce `session-understanding` `CALL_CHARS` from `18000` to `12000` (`CHUNK_CHARS = 6000` unchanged for full cache compatibility) and `existing_work` tail from `80` to `40`, and execute split-batch understanding retries concurrently.

## 0.19.3

- Upgrade hands-on build project recommendations from tiny single-file toys/calculators to substantive, medium-sized modular projects calibrated for coding agents:
  - **Substantive Project Bar & Anti-Triviality Gate (`src/tide/recommendation/reading/small_tasks.py`, `src/tide/recommendation/generation/skill_generation.py`, `src/tide/recommendation/quality/editorial.py`)**:
    - Bump `TASK_POLICY_VERSION` to `3` so unshown old toy-scale artifact cards are automatically retired from stock and replaced on refill.
    - Add `app` and `tool` to `FORMATS` and expand step plans from `2-4` steps (`<=160`/`320` chars) to `2-6` steps (`<=200`/`360` chars) to describe modular architecture, cooperating subsystems, persistence/fixtures, and automated verification cleanly.
    - Rewrite generation prompts, `TASK_RULES`, and the independent editorial review gate to require medium-sized multi-module builds (local engineering/research workbenches, discrete-event simulators/mini-systems, end-to-end workflow automation suites, or full-loop playable games/creative studios) and explicitly reject single-formula calculators/TFLOPS/cost/weight sliders and textbook 1-screen physics/math/CA visual toys (double pendulum, Lorenz attractor, Fourier circles, reaction-diffusion, Wireworld, Game of Life, Riemann zeta, basic odds widgets).
    - Pass read-only top screened materials (`poolOwner=None`) into dedicated `mode=tasks` shards so hands-on build proposals can be grounded in real technical mechanisms instead of running in a vacuum.
  - **Card Labels & Skill Copy Alignment (`src/tide/recommendation/reading/card_presentation.py`, `skills/tide/`)**:
    - Update artifact card labels (`Interactive Build` / `Build Project` and matching localized Chinese labels) and Skill instructions so both recommendation generation and `start <id>` execution target complete, modular, well-verified builds.

## 0.19.2

- Harden SQLite WAL ledger bootstrap, job/heartbeat persistence, SSE stream caching, cache clearing, and worker delegation after the 0.19.x architecture refactor:
  - **Atomic Ledger Bootstrap & Targeted Job Writes (`src/tide/core/ledger.py`, `src/tide/core/job_registry.py`)**:
    - Execute all ledger DDL statements and `meta` version markers inside one `BEGIN IMMEDIATE ... COMMIT` transaction and verify full required tables plus `schema_version` on open, so interrupted first-run bootstrap self-heals on read and write instead of failing as a damaged ledger.
    - Fix `LedgerStore.save()` heartbeat preservation so a snapshot holding an older merged heartbeat never rewinds a newer lock-free worker heartbeat while still honoring explicit backwards rewinds.
    - Add targeted single-row `LedgerStore.save_job()` for `JobRegistry.update()` (and infer `kind` from `field` in `JobRegistry.__init__`) to eliminate full-ledger 6-table rewrites and WAL write amplification on worker progress ticks.
    - Filter `LedgerStore.next_expiry(..., channel='web')` by `web_shown_at = 0` so already-shown Web cards do not trigger spurious SSE expiry wakeups.
  - **Race-Free Single-Snapshot Web Stream & Engagement Parity (`src/tide/app/web_feed.py`, `src/tide/web/web_runtime.py`, `src/tide/web/actions.py`, `src/tide/feed/card_store.py`, `src/tide/feed/feed_inventory.py`)**:
    - Replace shared `_last_public_sig` with thread-local pre-read signature sampling in `WebFeedService.public()` and project visible cards from the single `state` snapshot via `visible_history_cards()`, preventing stale feedback from being cached under a newer revision and avoiding cross-snapshot reads.
    - Consistently exclude `review` cards across `feed_inventory.inventory()`, `visible_history_cards()`, `CardStore.feedback()`, and `WebFeedService._visible_card()`.
    - Restore `sources` mapping in `WebRuntime.observe_engagement()` so follow-up engagements on evicted articles still credit archived source stats, and serialize concurrent `WebActions.configure()` calls.
  - **Cache Clearing & Lock/Worker Queue Hygiene (`src/tide/core/cache_control.py`, `src/tide/feed/refill_queue.py`, `src/tide/feed/refill_continuation.py`, `src/tide/feed/refill_worker.py`, `src/tide/feed/skill_cache.py`, `src/tide/todos/todo_store.py`, `src/tide/app/application.py`)**:
    - Fix `clear --all` (when both `recommendations` and `runs` are cleared) to wipe `web` metadata in SQLite `kv`, remove dead `clear_ledger()`, and include residual pre-SQLite filenames (`skill-history.json`, `recommendations.json`, `profiles.json`) in the cache-clear allowlist.
    - Add `persist=False` on transactional `prepare_enqueue()` calls to remove back-to-back double saves, fix `rollback_prepared()` history cleanup when `jobHistory` is at capacity, skip redundant `finally` re-checks in `refill_worker.py`, and add a bounded completion handshake on high-reserve async daemon delegation so short-lived CLI exits never orphan `queued` jobs.

## 0.19.1

- Route the installed `launch.py` fast path in `src/tide/app/installation.py` through the top-level `tide.cli.main` composition root so `tide --port ...` always binds the Web server callback while preserving strict `L5 app` -> `L6 web` layer separation.

## 0.19.0

- Complete clean-slate architectural refactoring, unidirectional package layering, unified SQLite WAL ledger, and cross-entrypoint single-source-of-truth unification:
  - **Enforced Unidirectional Layered Architecture (54 -> 0 Layer Violations, 0 Import Cycles)**:
    - Established strict bottom-up package boundaries (`L0 core` -> `L1 sessions / sources` -> `L2 recommendation` -> `L3 todos` -> `L4 feed` -> `L5 app` -> `L6 web`), enforced permanently by `scripts/check_architecture.py` (reduced cross-layer violations from 54 to 0 with zero import cycles).
    - Promoted shared domain primitives and policies (`cache_control`, `feed_policy`, `feed_request`, `language`, `recommendation_intent`, `text`) into `tide.core`, moved `material_pool` to `tide.recommendation.generation` and `behavior_feedback` to `tide.recommendation.reading`, and broke reverse dependencies between `sources`, `sessions`, and `recommendation`.
    - Retired the entire legacy dual-track stack and dead shims (`src/tide/recommendation/legacy/*`, `recommendations.py`, `headless.py`, `server.py`, `skill_cache.py`, `feed/unified_store.py`, `recommendation/rules/difficulty.py`, `recommendation/quality/artifact_quality.py`, `recommendation/generation/generation_policy.py`), cutting production modules from 127 to 114 with zero unreferenced modules.
  - **Unified SQLite WAL Ledger & Hot-Path Performance (7.4x–8.6x Faster)**:
    - Replaced multi-megabyte full-file JSON rewrites and sidecar heartbeat files with a single SQLite WAL ledger (`skill/tide.db` in `src/tide/core/ledger.py`) featuring indexed queries (`visible_cards`, `stock_cards`, `recent_cards`, `next_expiry`), monotonic `revision` tracking, targeted `mark_delivered()` / `update_card_and_kv()` writes, lock-free `touch_heartbeat()`, and POSIX-lock-safe pooled connections that preserve damaged files untouched on error.
    - Cut 400-card median hot-path latency from 50.12 ms -> 6.75 ms for warm `show()` (**7.4x faster**), 33.96 ms -> 3.93 ms for Web `public()` (**8.6x faster**), and 11.49 ms -> 6.48 ms for `feed status()` (**1.8x faster**).
  - **Single Source of Truth Across Web, Dashboard, CLI & Skill**:
    - Replaced `recommendation/legacy/shared_recommendations.py` with the thin revision-driven `WebFeedService` (`src/tide/app/web_feed.py`) featuring bounded `STREAM_CACHE_TTL` + `next_expiry` SSE wakeups and race-free caching across dead-job recovery.
    - Unified visible card history and preference exclusion through `CardStore.visible_history()` across Web `public()`, Dashboard `Application.history()`, and `skill_cli list`, and unified todo visibility, preference exclusion, and language/topic projection through `resolve_todo_view()` across Skill `show()`, receipt replay, Web `public()`, and `TodoStore.listing()`.
    - Kept all worker launches strictly outside `state_lock` with zero rollback double-writes on high-reserve `show()`, and added permanent architecture, cross-entrypoint consistency, lock-free launch, and cross-process WAL guard tests in `tests/test_architecture_and_invariants.py`.

## 0.18.71

- Fix lock contention during warm high-stock delivery, unify Web/Dashboard visibility and preference filtering, harden language/engagement/WAL/URL/SSE edge cases, and enforce non-zero exit codes in quality evaluation scripts:
  - **Lock-Free Delivery & Simplified Daemon Delegation**:
    - Split `RefillQueue.prepare_enqueue()` / `TodoStore.prepare_enqueue()` (inside `state_lock`) from `launch_prepared()` / `rollback_prepared()` (outside `state_lock`), synchronizing updated job status back into the delivery receipt in the follow-up lock write (`src/tide/feed/refill_queue.py`, `src/tide/todos/todo_store.py`, `src/tide/feed/skill_cache.py`, `src/tide/app/application.py`).
    - On the high-stock keep-alive `show()` path, release `state_lock` before probing `daemon_available()` and delegate asynchronously so slow daemon probes never stall concurrent lock holders or delay returning ready cards.
    - Keep local `daemon_available()` fast and non-blocking (PID + port check without HTTP round-trips or HMAC handshake), accept `Mapping` (`os.environ`) in `_allowlisted_env()`, and forward CLI and valid configured `keyEnv` variables cleanly over loopback `/api/feed/spawn-worker` (`src/tide/core/job_registry.py`, `src/tide/web/server.py`).
  - **Cross-Entry Visibility, Preference & Channel Parity**:
    - Share `visible_history_cards()` between `web_projection()` and `Application.history()` so Dashboard history excludes `archivedByReset` cards/todos and sorts by actual delivery/display time (`max(webShownAt, deliveredAt)`) rather than reversed storage order (`src/tide/feed/unified_store.py`, `src/tide/app/application.py`).
    - Apply `card_excluded` preference filtering in `SharedRecommendationStore.public()` before slicing `web_projection()` to 60 cards so older matching cards are no longer hidden behind excluded newer cards (`src/tide/recommendation/legacy/shared_recommendations.py`).
    - Unify `todo_preference_allowed()` across `show()`, receipt replay, `status()`, and Web `public()`, and route channel-aware `delivered_snapshot()` snapshots on `get()`/`start()`/`handoff()` (`src/tide/recommendation/quality/preference_policy.py`, `src/tide/todos/todo_projection.py`, `src/tide/todos/todo_store.py`, `src/tide/app/skill_cli.py`).
  - **Language Detection, Engagement Deduplication, WAL/SSE Freshness, URL Safety & Evals**:
    - Prioritize title/body prose evidence before URL paths in `is_unsupported_language_material()` and restrict bare 2-letter URL locale fallbacks to unambiguous leading prefixes, preventing English articles under `/uk/...` or `/topics/it/...` from being dropped (`src/tide/sources/source_identity.py`).
    - Canonicalize inferred and explicit reading engagements onto one `(session, user_turn)` key (`sid#user_idx`) with `evidenceSource` (`explicit`/`inferred`) so evicting an explicit event from the 300-event `selectionEvents` window never double-counts `sessionCount` on rescan (`src/tide/recommendation/reading/engagement.py`, `src/tide/feed/behavior_feedback.py`).
    - Include WAL/SHM/journal and workspace-ownership signatures in Trae desktop hot-scan caching (`src/tide/sessions/trae_sessions.py`), add time-driven expiry and heartbeat/SQLite stat signatures to `SharedRecommendationStore.wait_for_change()` (`src/tide/recommendation/legacy/shared_recommendations.py`), and preserve IPv6 brackets, safe port validation, and non-tracking `?ref=` query params in URL canonicalization (`src/tide/sources/source_identity.py`, `src/tide/sources/article_text.py`, `src/tide/sources/feed_parser.py`, `src/tide/sources/site_mining.py`).
    - Reject empty fixture lists and return non-zero exit codes on failed or unscored runs in `evals/run_selection.py`, `evals/run_cards.py`, and `evals/run_source_selection.py`.
    - Add comprehensive regression tests in `tests/test_review_regressions.py`.

## 0.18.70

- Comprehensive reliability, recommendation quality, and performance overhaul across core runtime, session scanning/understanding, sourcing/material selection, generation/verification, ranking/diversity, and Web/Skill parity:
  - **Core, Workers, Todos, Web UI & Channel Parity**:
    - Reap direct child zombie processes in `processes.alive()` and attach daemon reaper threads in `job_registry.launch_worker()`; forward allowlisted CLI env vars across localhost `/api/feed/spawn-worker` (`src/tide/web/server.py`).
    - Enforce `warmup()` deadline on `LockBusyError`, align `wait_stage()` with `run_activity.py` lanes, include `webShownAt` in `Application.history()`, and isolate Web todo delivery metadata (`webShownVersion`, `webDeliveredLanguage`, `webDeliveredView`) and receipts from Skill todo pacing (`src/tide/feed/skill_cache.py`, `src/tide/feed/unified_store.py`).
    - Sort `web_projection()` topics by recency before slicing `[:60]`, preserve `webShownAt`/`recommendationGeneration` in `merge_web()`, fix receipt replay `starterTopics`, protect explicit `userOverrideAt` todos across `preferenceConfigKey` changes and stale `checkedAt=0` wipes, release unconsumed `prepared_parts` material leases in `refill_worker.py` `finally:`, batch `Activity.published()`, escape SQLite `LIKE` wildcards in `PipelineInspector`, exempt `/api/feed/pipeline` and `/api/diagnostics` from English rewriting, and optimize Web UI (`inspirations.js`, `sessions.js`, `pipeline-dashboard.js`, `dashboard.js`, incremental `i18n.js`) plus `tide.sh` JSON section tracking (`scripts/registry_skill.py`).
  - **Session Scanning, Understanding & Cross-Session Synthesis**:
    - Fix `snapshots.tokens()` to split ASCII words properly while preserving curated 2-char tech tokens (`ai`, `rl`, `kv`, `go`, `ci`, etc.) and standalone version numbers without splitting hyphenated IDs.
    - Strip mid/trailing `<system-reminder>`/`<local-command-caveat>` blocks, parse bare `(UTC)` Cursor timestamps, scale ms timestamps, fix remote `hostId::/path` exclusions, and speed up `SessionStore.scan(120)` by **~3x cold / ~3.5x warm** (and Trae desktop warm collection by **~48x**) via `(mtime_ns, size, ino, workspace_sig)` caching, batched SQLite `IN (...)` queries, `os.walk` pruning `subagents/`, and batched `ingest_many()`/`cached_many()`.
    - Fix `user_synthesis.card_affinity_scorer()` boilerplate ASCII inflation (`_AFFINITY_CONTEXT_ASCII`), 3-char CJK tokenization, word-boundary phrase matching, per-session observation caps, and `inFlightUntil` lock lease; preserve `searchEligible`/`searchPlan` across updates and cap persisted items at 600.
  - **Sourcing, QueryGuard, Provenance & Material Pool**:
    - Expand `PUBLIC_TERMS` / `public_words.py` and allow mixed `PUBLIC_TERMS` + CJK queries, hyphenated title-case compounds (`Multi-Agent`, `Fine-Tuning`), and `202x` years in `QueryGuard`; parenthesize GitHub `OR` clauses, isolate per-term HN/SE errors, and route pure-CJK targeted queries to web search.
    - Canonicalize arXiv/alphaXiv/HF-Papers URLs, X handles, default ports, and tracking params in `article_key()`; fix `subscription_balanced()` deadlock when `allow_skill=False` and eliminate its `O(N^2)` recomputation; detect Japanese Kana and Korean Hangul in `is_unsupported_language_material()`.
    - Fix `MaterialPool` rejected-context clobbering (`rejectedContext`), enforce per-window `skill_cap` matching `SKILL_DELIVERY_WINDOW` (preventing wasted LLM calls on held duplicate skill cards and speeding up cold-start warmup by >100s), add intra-batch near-duplicate title penalties, repair typographic quotes via `_span_in_source()`, support bilingual `same_question()`, and track timed-out URLs cleanly in `article_text.py` (with IPv4/IPv6 interleaving, `<meta charset>`/`gb18030`, and bot-shell rejection).
  - **Generation, Verification, Ranking, Diversity & Hot-Path Performance**:
    - Make cold-start understanding wait cancellable (`understanding_ready.wait(0.2)`), release `MaterialPool` leases on exception/surplus across `evidence_preparation.py` and `skill_generation.py`, run cheap deterministic pre-filters before LLM review/evidence calls, fix `editorial.review()` retry index sentinel `-1`, add typographic quote folding + quote-centered `public_excerpt()` in `evidence_quality.py`, include `configKey` in `preference_policy.current_policy()`, add deterministic `prefer`/`less` scoring, and pass `userSynthesis` IDs + backfill limits into `card_publication.py`.
    - Wire additive `soft_score` into `behavior_feedback.rank()` so behavioral feedback (`±0.15`) and 1-in-5 exploration operate cleanly within explicit tiers (`O(N)` placement, shallow copy in `report()`); split multi-author platform publishers (`github.com/<owner>`, `huggingface.co/<owner>`, `*.substack.com`, `*.github.io`, WeChat `feedId`), enforce intra-batch `_entity_matches()` and full `family` fatigue in `spread_cards()`, guard `topic_matches_saturated()` against generic modifiers, filter excluded topics out of `saved_synthesis` before affinity scoring, and add `count_only=True` fast paths (**7.4x faster** count-only `inventory(100)`), stat-gated SSE `wait_for_change()`, and lock-free `observe_engagement()` pre-checks.
    - Add 23 focused regression tests in `tests/test_quality_and_reliability_regressions.py` covering all Wave 1–4 fixes.

## 0.18.69

- Resolve 6 reproduced edge cases across shared-channel continuation, engagement deduplication, English stock scoping, final-wave worker completion, and cross-generation slot priority:
  - Always evaluate all joined channels in `old.get('channels')` alongside `pendingChannel` in `continue_refill_in_state()` (`src/tide/feed/refill_continuation.py`) even when `pendingRequest` is present (and honor `max(request['count'], old['target'])`), preventing a pending Skill request from dropping a starved Web channel.
  - Merge prior inferred delivery engagement keys (`#d{idx}` and shifted `#d{idx+1}`) when explicit Skill `get` selections record `#{idx}` in `observe()` (`src/tide/feed/behavior_feedback.py`), preventing a single user pick from being double-counted as two engaged sessions.
  - Compute the language/query-aware `batch_scope` (matching `FeedStore.scope()` while retaining `baseScope`) in `prepare()` (`src/tide/recommendation/generation/evidence_preparation.py`) so English and custom-query refills accurately count existing stock paper ratios and saturated topics/families in `MaterialPool.take()` and post-screening filters.
  - Read the live `refreshOnly` flag inside the wave loop and final transaction in `run_job()` (`src/tide/feed/refill_worker.py`) so a `refreshOnly` job joined by Web that fills stock on its final wave completes cleanly (`completed` / `stock_filled`, `retryAt=0`) instead of entering cooldown as `partial / wave_limit`.
  - Prevent retained legacy-generation auto-extracted todos from displacing fresh-generation recommendation cards in mixed batches in `FeedStore.show()` (`src/tide/feed/skill_cache.py`) whenever fresh cards alone can fill the requested batch (`fresh_cards_ready >= limit`), while keeping fresh/user-managed todos and genuine shortfall fallbacks intact.
  - Harden `test_cross_gen_fallback_does_not_let_legacy_artifact_displace_fresh_card` in `tests/test_recommendation_generation.py` with mixed `['knowledge', 'artifact']` criteria, valid `taskPolicyVersion`, explicit pre-delivery inventory proof, and positive fresh-artifact swap control alongside new regression tests for all 5 fixes.

## 0.18.68

- Close the remaining multi-channel refill, cross-generation inventory, and fallback lookup edge cases:
  - Re-read live `refreshOnly` and joined channels via `_channel_available()` in `src/tide/feed/refill_worker.py` (both before wave 1 and after each wave) so a `refreshOnly` Skill job joined mid-wave by an empty Web channel does not exit early with `interests_unchanged` or `interests_updated`.
  - Introduce channel-aware, `fresh_only=True` `_job_inventory()` in `src/tide/recommendation/generation/skill_generation.py` and wire it into `prepare_batches()` and `generate_shards()` so cold-bootstrap flags, artifact reserve checks, and concurrent continuation inspect the most starved live channel's fresh inventory.
  - Scan fallback cards newest-first (`reversed(...)`) in `/api/inspirations/image` (`src/tide/web/server.py`) when resolving duplicate card IDs.
  - Use `fresh_only=True` inventory counting in `Application.automatic_refill()` (`src/tide/app/application.py`), `TodoStore.run_job()` early-stop and `stocked_partial` cooldown checks (`src/tide/todos/todo_store.py`), and `FeedStore.show()` `defer_todo_on_active_refill` (`src/tide/feed/skill_cache.py`) so retained legacy-generation fallback items never suppress fresh-generation replenishment.

## 0.18.67

- Resolve all 10 post-`0.18.66` follow-up audit findings across generation hard-cut re-entry, multi-channel continuation, fetch cancellation cleanup, engagement key stability, scoped paper balancing, and cross-generation fallback parity:
  - Prevent duplicate card IDs when republishing a fresh card with the same normalized title as a retired unseen card: evict colliding unseen non-fresh records in `src/tide/recommendation/quality/card_publication.py` before appending, and resolve newest matching cards first (`reversed(...)`) in `src/tide/feed/card_store.py` (`get`, `feedback`) and `src/tide/feed/behavior_feedback.py`.
  - Release retired unseen articles across both `src/tide/recommendation/generation/evidence_preparation.py` (passing filtered `store.past(records)` to all `MaterialPool.take()` calls instead of raw `records`) and `src/tide/sources/material_pool.py` (stamping `usedGeneration` on `status='used'` in `finish()` and letting non-fresh `used` markers re-enter when absent from `past`, while keeping delivered/acted history and fresh `used` markers blocked).
  - Promote still-valid active legacy todos back to `CURRENT_GENERATION` in `src/tide/todos/todo_generation.py` when re-scanning unchanged session evidence hits `event_key in item['eventKeys']` (keeping terminal and user-overridden todos untouched).
  - Scope `MaterialPool.take()` ready-stock `ready_paper_ratio` and `subscription_stock` calculations in `src/tide/sources/material_pool.py` by `cache_scope` and `target_language` so one project/language's paper inventory cannot suppress another's.
  - Check all joined channels in `old.get('channels')` during `continue_refill_in_state()` (`src/tide/feed/refill_continuation.py`) and carry remaining under-target channels forward so Web never starves when a shared Skill+Web refill job hits `wave_limit`.
  - Switch single-URL `fetch_article()` in `src/tide/sources/article_text.py` to `Popen` + reader thread with 50ms `STOP` polling and full stream cleanup so mid-flight cancellation terminates immediately instead of waiting up to 6 seconds, and release claimed RSS feed leases (`_release_leases`) on `STOP` exit in `src/tide/sources/discovery.py` so immediate retries fetch cleanly instead of waiting 15 minutes.
  - Anchor engagement session keys onto the immutable triggering user turn (`user_idx` / `key_idx`) in both `delivery_session_engagements()` and `skill_session_engagements()` (`src/tide/recommendation/reading/engagement.py`) while keeping `reply_idx` for post-reply turn slicing, and clean up prior assistant-reply-indexed keys (`#d{idx+1}` / `#{idx+1}`) on rescan in `src/tide/feed/behavior_feedback.py`.
  - Harden cross-generation fallback mode: prevent retained legacy artifact cards from displacing fresh-generation cards during artifact-slot swapping in `src/tide/feed/skill_cache.py`, and expose `todos.freshActionable` in `FeedStore.status()` so `Application.warmup()` (`src/tide/app/application.py`) counts only fresh/user-managed todos toward `ready`.

## 0.18.66

- Harden installer safety, streaming article fetch & worker cancellation, Web/Skill dual-channel refill parity, configurable recommendation generation retention (`CURRENT_GENERATION = 1`), synthesis cooldown & engagement tracking stability, and source/diversity maintainability:
  - Protect unmanaged non-symlink `current` directories in `src/tide/app/installation.py` (`ensure_current` and `install` refuse to delete user files and report the exact blocking path) and make managed symlink switches atomic via `tmp.replace(current)`.
  - Stream completed article excerpts incrementally as NDJSON in `src/tide/sources/article_text.py` (`fetch_articles` / `--batch`) so one slow or timed-out URL never discards already-fetched siblings and retries only unfinished URLs; wire `STOP` cancellation checks into `article_text.py` (skipping false backoff on stop), `keyword_sources.py`, `discovery.py`, and `evidence_preparation.py`, and tighten `WorkerHeartbeat` from 5s to 2s in `src/tide/feed/refill_worker.py`.
  - Fix Web/Skill dual-channel refill starvation across `src/tide/feed/refill_queue.py`, `src/tide/feed/refill_worker.py`, `src/tide/feed/refill_continuation.py`, `src/tide/feed/skill_cache.py`, `src/tide/app/application.py`, and `src/tide/web/server.py`: carry `channel` / `channels` through active refill jobs and measure `_channel_available()` across all live waiting channels (`min(fresh_inventory(channel=ch))`) so exhausting the Web channel (`webShownAt`) triggers real replenishment even while Skill stock (`deliveredAt`) remains full.
  - Introduce configurable recommendation generation policy (`CURRENT_GENERATION = 1`, `FRESH_MIN_GENERATION = 1`, `RETAIN_MIN_GENERATION = 1`, `BLOCKED_GENERATIONS`) in `src/tide/feed/feed_policy.py` and integrate across `feed_inventory.py`, `card_store.py`, `card_publication.py`, `diversity.py`, `evidence_preparation.py`, `skill_cache.py`, `application.py`, `todo_store.py`, and `todo_generation.py`: hard-cut legacy `gen=0` unseen cards and unseen auto-extracted todos cleanly on upgrade to regenerate with the latest quality/diversity rules while preserving delivered/acted card history, user-overridden/closed todo states, and topic/material slot availability.
  - Fix `user_synthesis.refresh()` first-failure cooldown bypass in `src/tide/sessions/user_synthesis.py` via `_raw_entry()` so an unversioned `failedAt` enforces the 1-hour retry window while `cached()` remains strictly version-gated; stabilize per-card selection keys (`f'{sid}#{anchor_idx}'` and `f'{sid}#d{anchor_idx}'`) in `src/tide/recommendation/reading/engagement.py` and migrate legacy unindexed keys in `src/tide/feed/behavior_feedback.py` so selecting a second card in the same chat never double-counts the first.
  - Refactor `spread_cards()` in `src/tide/recommendation/rules/diversity.py` from 14-element positional lists into a named `@dataclass(slots=True)` record (`_SpreadCandidate`, cutting 100-card median runtime from ~9.4ms to ~6.8ms), tighten stock-aware paper balancing (`paper_heavy >= 0.25`, `paper_cap = 0` at `>= 0.32` when non-papers exist, ignoring retired generations) in `src/tide/sources/material_pool.py` alongside stronger engineering-blog focus in `src/tide/sources/search_policy.py`, add concise target-language `category` guidance in `src/tide/recommendation/generation/skill_generation.py`, and overlap session-independent `corpus.load()` with cold `session_context` understanding in `src/tide/recommendation/generation/evidence_preparation.py`.

## 0.18.65

- Deliver hands-on project/skill cards reliably, accelerate Wave-1 cold start to reach 5 cards in one pass, tighten todo quality & delivery pacing, cluster near-duplicate topic families, and handle per-job call budgets gracefully:
  - Append one dedicated lightweight `mode="tasks"` shard (`materials=[]`, `limit=2`) during non-bootstrap waves in `src/tide/recommendation/generation/skill_generation.py` whenever ready hands-on artifacts are missing or scarce, reusing existing `editorial-review` and `artifact-value` gates so interactive toys, single-purpose utilities, and custom workflow skills/Hooks are produced reliably instead of being crowded out by pre-screened articles.
  - Increase cold-bootstrap first-wave sampling (`sample_limit` up to 16, `enrich_cap` up to 14) in `src/tide/recommendation/generation/evidence_preparation.py` and balance initial shard sizing in `src/tide/recommendation/generation/skill_generation.py` so Wave 1 reliably publishes 5+ cards without forcing an extra ~90-second second wave.
  - Raise todo quality and reduce noisy todo frequency across `src/tide/sessions/session_context.py`, `src/tide/todos/todo_rules.py`, `src/tide/todos/todo_store.py`, and `src/tide/feed/skill_cache.py`: require genuine unfinished/deferred work at extraction (skipping one-off questions, exploratory discussions, code-fenced pasted prompts, and single-turn agent commands), forbid third-person system/assistant perspective (`the memory summary reports`, `notify the user`), strip Markdown code fences from source titles, tighten auto-inferred `in_progress` expiry (5 days) and mid-session superseding (2 hours), extend unchanged repeat cooldown to 7 days, filter non-actionable/assistant-delegated todo stubs, and pace mixed `/tide` todo delivery to at most once every 3 batches within 6 hours while keeping explicit todo queries immediate.
  - Prevent near-duplicate topic clustering (`AI Agent Operations`, `Agent Safety`, `GUI Agent Evaluation`, `Transformer Scaling Laws`, etc.) with coarse canonical topic rules in `src/tide/sources/material_quality.py` and `src/tide/recommendation/quality/editorial.py` plus `topic_family()` family capping (`TOPIC_FAMILY_CAP = 5`) and delivery interleaving across `src/tide/recommendation/rules/diversity.py`, `src/tide/recommendation/quality/card_publication.py`, `src/tide/sources/material_pool.py`, and `src/tide/recommendation/generation/evidence_preparation.py`.
  - Add `BudgetExhaustedError` and `remaining_calls()` in `src/tide/core/capacity.py`, check remaining calls before starting a new wave in `src/tide/feed/refill_worker.py`, and record per-job call ceiling exits cleanly as `stopReason="budget_reached"` (localized in `src/tide/web/static/run-flow.js` and `src/tide/app/messages-en.json`) instead of misreporting them as `generation_error`.

## 0.18.64

- Fix same-session todo false-closure regression, move ready-stock topic-cap awareness upstream to eliminate late publication waste, harden cold-start speed and structured-JSON recovery, remove prompt-induced defensive disclaimer tails from card copy, clarify cold-start progress messaging, and simplify the Web Control Panel:
  - Tighten same-session terminal todo reconciliation in `src/tide/todos/todo_generation.py` to match only core `subject`/`title` identity tokens (stripping status/action verbs, never matching against `summary`), reject any candidate when both sides carry unmatched distinguishing tokens (such as `desktop` vs `mobile`, including bilingual equivalents), require `>= 0.70` core Jaccard overlap, and require a unique match so sibling tasks in the same session are never accidentally closed.
  - Share `TOPIC_STOCK_CAP`, `ready_topic_counts()`, `saturated_topics()`, and `topic_matches_saturated()` in `src/tide/recommendation/rules/diversity.py` across `card_publication.py`, `material_pool.py`, `evidence_preparation.py`, and `skill_generation.py`: `MaterialPool.take()` now skips screened materials on already-saturated topics and tracks `qualityTopic` across concurrent shard leases, targeted search rotates unsaturated interests first, post-screening releases newly-screened materials whose topic is already saturated before writer/editorial calls, and the writer prompt receives `saturatedTopics`.
  - Accelerate cold start and harden generation transport: add cold-start ramp-up (`COLD_RAMP_SESSION_THRESHOLD = 20`, `COLD_RAMP_MIN_INTERVAL = 300`) to `user_synthesis.is_due()`, add strict `_parse_structured_json()` unwrapping (BOM, single markdown fence, or unambiguous single top-level JSON object) in `src/tide/core/providers.py`, split failed multi-chunk `session-understanding` batches once in `src/tide/sessions/session_context.py`, add first-pass transport split-and-retry in `src/tide/recommendation/quality/editorial.py` when `max_retries > 0`, cap cold-bootstrap wait on `discover_open` to 8 seconds once targeted search has enough candidates in `src/tide/recommendation/generation/evidence_preparation.py`, and batch `ArticleStore.enrich()` URL fetches into one child subprocess (`fetch_articles` / `--batch`) in `src/tide/sources/article_text.py`.
  - Refine card-writing and review prompts (`src/tide/recommendation/reading/card_copy.py`, `src/tide/recommendation/generation/skill_generation.py`, `src/tide/recommendation/quality/editorial.py`, `src/tide/recommendation/quality/evidence_quality.py`) with zero extra pipeline steps: eliminate prompt-induced defensive disclaimer tails ("this is only a snapshot...", "results only apply to this benchmark/cluster/simulation..."), fold scope naturally inside the factual clause, and prioritize plain, engaging, jargon-free readability over dry abstract prose.
  - Improve cold-start expectation communication (keeping the 5-card delivery threshold): emit factual `waitStage` and `coldStart` status in `recommend_wait()` / `TIDE_WAIT`, guide host agents in `skills/tide/SKILL.md` to explain one-time cold start once and share stage transitions on subsequent polls, and show graded cold-start-completed reserve notices in `src/tide/app/skill_display.py`.
  - Synchronize and simplify the Web Control Panel: flatten `user-synthesis.json` into readable workflow/theme/project cards and register `skills-sh-discoveries.json` + `ledger:selectionEvents` in `src/tide/app/pipeline_inspector.py`; consolidate Overview to 3 non-overlapping tabs with top reserve/understanding/todo KPIs and always-visible dataset descriptions in `pipeline-dashboard.js`, `dashboard.html`, and `dashboard.css`; add missing operation labels, human-readable rejection counts, and de-duplicated run output metrics in `run-flow.js`; rename Delivery & feedback to History & feedback, and merge Settings & sources from 6 tabs down to 4 in `dashboard.js` and `messages-en.json`.

## 0.18.63

- Eliminate zombie todos, unblock transcript-based behavioral feedback, reduce evergreen card expiry waste, and harden `material-quality` screening plus ready-stock topic diversity:
  - Add `is_standing_rule_todo()` and `IN_PROGRESS_SESSION_ADVANCE_SECONDS` (24h) in `src/tide/todos/todo_rules.py`, track per-source `sourceLatestAt` and same-session lexical reconciliation for paraphrased terminal (`done`/`cancelled`/`superseded`) observations in `src/tide/todos/todo_generation.py`, and filter standing rules and superseded mid-session `in_progress` items (unless explicitly resumed via `userOverrideAt`) from both `ready_items()` and active `TodoStore.listing()` in `src/tide/todos/todo_store.py`.
  - Clarify standing-rule exclusion and same-session completion closure in `src/tide/sessions/session_context.py` while preserving `LEGACY_V2_PROMPT` in `reuse_legacy_analysis()` so existing cached session analyses migrate with zero invalidation.
  - Add `delivery_session_engagements()` in `src/tide/recommendation/reading/engagement.py` and wire it into `src/tide/feed/behavior_feedback.py` (`observe`) to capture post-delivery user picks (bare index replies like `"5"`/`"#2"`, explicit pick phrasing, and unambiguous title-term follow-ups while ignoring `/tide` re-invocations and unrelated numbers in general questions) even when host agents skip `tide get`/`tide start`, and tighten `skills/tide/SKILL.md` so host agents invoke `get <id>` or `start <id>` before answering selected recommendations.
  - Extend evergreen card lifetime up to 14 days (`expiresInHours` up to `336`, default `240`) in `src/tide/recommendation/generation/skill_generation.py` and `src/tide/recommendation/quality/card_publication.py`, and add bounded near-expiry rescue (`expiry_rescue`) in `src/tide/feed/feed_inventory.py` for strong (`standout` or high-synthesis-affinity) multi-day cards entering their final 24 hours when no explicit `currentContext` overrides ranking.
  - Add split-and-retry recovery on transient `transport_failed` (`TimeoutError`/runtime) errors in `src/tide/sources/material_quality.py` when `max_retries > 0` (preserving strict raise behavior when `max_retries == 0`), and enforce a per-scope/language cap of 2 ready cards per normalized `editorialReview.topic` (`duplicate_topic_stock`, bypassed for explicit `--topic` requests) in `src/tide/recommendation/quality/card_publication.py`.

## 0.18.62

- Wire cross-session `user-synthesis.json` into warm delivery ranking, add cross-batch entity/interest fatigue, tighten `skills.sh` anchor matching and fallback queries, cool saturated one-off search topics, fix recent-session tail starvation in understanding/todo scans, and enable proactive workflow automation artifacts (Plan B):
  - Add pure, zero-I/O `card_affinity_scorer()` in `src/tide/sessions/user_synthesis.py` and integrate it into `src/tide/feed/feed_inventory.py` alongside recurrence-scaled interest weighting (`supportCount >= 2` vs single-session) and `standout` priority so high-activity synthesized themes and standout cards consistently lead delivery without requiring exact raw `interestIds` copies.
  - Strengthen cross-batch fatigue in `src/tide/recommendation/rules/diversity.py` (`spread_cards`) with normalized entity matching (`_entity_key`/`_entity_matches`) and recent-exposure cooldowns across the latest 8–20 delivered cards so back-to-back batches avoid repeating the same entity or single-session interest.
  - Expand `src/tide/sources/public_words.py` with missing common engineering, workflow, and analytical terms (`recommendation`, `cross`, `cold`, `start`, `making`, `weekly`, `probability`, `poker`, `hook`, `cron`, `observability`, etc.), add `GENERIC_SKILL_TOKENS` + anchor-required `_query_match_score`, `video-editing` vertical filtering, `_tight_skill_query` 2-word fallback for verbose workflow phrases, and `log10(installs)` tie-breaking in `src/tide/sources/skill_discovery.py`.
  - Add `cooled_single_session_ids()` in `src/tide/sessions/user_understanding.py` wired into `src/tide/recommendation/generation/evidence_preparation.py` so unengaged one-off (`supportCount == 1`) topics already served with 2+ cards step behind core themes and fresh interests, and pause active web search at 3+ unengaged cards until the user engages or revisits the topic.
  - Reorder chunk analysis priority in `src/tide/sessions/session_context.py` to `(recency, has_intent, substantive)` with timestamp fallback to chunk/source `updated` (and hoisted `analysis_attempts` lookup), prioritize recent non-limited incomplete sessions in `src/tide/todos/todo_generation.py`, expose `unanalyzedPending` and `sourceLimited` in `todoCoverage`, and settle `sourceLimited`-only partial todo runs onto `REFRESH_SECONDS` cooldown in `src/tide/todos/todo_store.py`.
  - Add `actionable_workflows()` in `src/tide/sessions/user_synthesis.py` (filtering verified `periodic`/`event_driven`/`on_demand` workflows with `distinctSessions >= 2` not covered by `installedSkills`), surface `actionableWorkflows` in `writer_view`, teach `skill_generation.py` to propose bounded Hook / pre-release verification script / periodic digest automations, and pass `userSynthesis` into `editorial.review()` context so the independent editor can verify recurring-workflow grounding.

## 0.18.61

- Denoise `skills.sh` recommendations, sharpen cross-session `publicTerms` with multi-term query rotation, curb academic paper stockpiling, filter unsupported-language pages, and recover `evidence-support` on transient transport errors:
  - Add `is_meta_installer_skill`, `profile_platform_tokens`, and `is_unmentioned_platform_skill` in `src/tide/sources/skill_discovery.py` (enforced in both live discovery, `SkillsShSource.cached()`, and `evidence_preparation.eligible()`) to block personal skill-pack bootstrap installers (`setup-*-skills`) and unmentioned cloud-vendor/niche-vertical skills (`azure-*`, `gcp-*`, `aws-*`, `jetson-*`, `seo-*`, `image-generation`, `anti-reversing-*`) unless referenced in the user's own session profile, and add `debug`→`bug`/`diagnos` stem matching in query scoring.
  - Tighten `user_synthesis.PROMPT` Rule 6 and `_clean_public_terms()` to discourage and demote broad umbrella labels (`AI research`, `Research papers`, `Machine learning`, `Software engineering`, `System architecture`) behind concrete technical phrases, allow up to 3 `searchQueries` per profile in `social_discovery.connection_terms`, and rotate 24h-cached sub-queries on multi-term themes in `evidence_preparation.py` so consecutive refills explore every concrete facet.
  - Add zero-cost `is_unsupported_language_material()` in `src/tide/sources/source_identity.py` (URL locale path segments such as `/it-it/`, `/fr-fr/`, `/de-de/` plus non-Latin/CJK script and foreign function-word checks) wired into `evidence_preparation.eligible()`, and add stock-aware paper balancing in `src/tide/sources/material_pool.py` (tightening `paper_cap` and adding cross-host paper fatigue when ready knowledge stock already exceeds 35% papers).
  - Add split-and-retry recovery in `src/tide/recommendation/quality/evidence_quality.py` when an `evidence-support` chunk hits transient `RuntimeError`/`ValueError`/`TimeoutError` with `max_retries > 0`, recovering verified cards instead of discarding whole batches while keeping fail-closed evidence verification intact.

## 0.18.60

- Wire cross-session `user_synthesis` directly into upstream retrieval and material ranking, fix `QueryGuard` prose-sentence poisoning, and improve `skills.sh` workflow coverage:
  - Elevate verified cross-session themes and recurring workflows into upstream search (`user_understanding.synthesized_interests`, `diverse_interests`, `profiles`) and material ranking (`evidence_preparation.py` + `material_pool.py`), reserving leading search slots for multi-session themes while keeping explicit transient intent first and preserving fresh single-session curiosity slots, scoring each synthesized `publicTerm` independently under one shared theme `topic_id` (no `1/N` dilution) with a bounded recurrence multiplier for `supportCount >= 2`.
  - Fix `social_discovery.private_names` and `QueryGuard.public_token` so prose explanations stored inside `privateTerms` still extract every internal codename, hostname, repository, and branch without poisoning `PUBLIC_TERMS` (`agent`, `coding`, `gpu`, `gpt`, `npm`) or ordinary stopwords, and expand `public_words.py` + Title-Case inflection stemming so common engineering phrases (`Agent evaluation`, `LLM benchmarking`, `Software debugging`, `Regression testing`, `Architecture design`) pass cleanly while short explicit local names still override unconditionally.
  - Use `query_guard.keyword` consistently in `skill_discovery.workflow_skill_queries` and round-robin across workflow queries with lexical relevance ranking in `discover_skills_sh` so one noisy query cannot monopolize all slots.
  - Scope Writer `userSynthesis` injection in `skill_generation.py` to shards where workflow context adds value (`artifactFocus`, `mode == 'tasks'`, empty-material shards, and `skills.sh` recommendations), removing unnecessary prompt bloat on ordinary pure-reading shards.

## 0.18.59

- Add a product-agnostic cross-session user synthesis layer (`src/tide/sessions/user_synthesis.py`, persisted to `user-synthesis.json`) reused across reading generation, Agent Skill discovery, Web Interest Mixer, and Pipeline Inspector:
  - Synthesize single-session observations from the recent 45-day window into verified cross-session recurring `workflows` (with `cadence`: `periodic`, `event_driven`, `on_demand`, `project_phase`), semantically merged `themes`, and `activeProjects`, programmatically verifying `distinctSessions >= 2` from real cited `observationIds`, computing exact `distinctDays`/`firstSeen`/`lastSeen`, and stripping `privateTerms` from `publicTerms`.
  - Run low-frequency incremental updates asynchronously inside the background `understanding_executor` during steady-state refills (`evidence_preparation.py`), guarded by fingerprint caching, 24-hour / 6-new-session cooldowns, failure cooldown, and a 3-session minimum so warm delivery and cold bootstrap never block.
  - Reuse verified cross-session synthesis across existing surfaces: pass exclusion-filtered `userSynthesis` into `skill_generation.py` (omitted on explicit `--topic` requests), feed cross-session workflow `publicTerms` through `QueryGuard` in `skill_discovery.workflow_skill_queries`, elevate merged themes and collapse covered fragments in `user_understanding.interest_mixer`, track `stage='user-synthesis'` under the `understand` lane in `run_activity.py`, include `user-synthesis.json` in `cache_control.py` (`sessions` group), expose it in `pipeline_inspector.py` and `pipeline-dashboard.js`, and add `sessions.user_synthesis` to `RUNTIME_MODULES` in `scripts/install_skill.py`.

## 0.18.58

- Retire the legacy Free Exploration category and scope open public discovery strictly to AI, technology, internet, software engineering, open-source, and developer-product material:
  - Replace the broad encyclopedic `EXPLORATION_AREAS` in `search_policy.py` (bumping `VERSION = 11` / `TECH_SCOPE_POLICY_VERSION = 11`) and `TOPICS` in `social_discovery.py` with 12 AI/tech/engineering/open-source/product domains, and instruct open-discovery workers to reject unrelated lifestyle, urban planning, food/travel, history/archaeology, politics, arts, and general-interest trivia.
  - Drop pre-v11 legacy non-tech `open-discoveries.json` items in `OpenDiscoveryStore.cached()` and `_load()` on upgrade, tag new open-discovery items with `scope='open-tech'` (preserved through `provenance.merge_materials`), enforce `selectionScope = 'AI and technology reporting'` / `editorialScope = EDITORIAL_SCOPE` in `material_quality.py`, and stop steady-state refills with active user interests from speculatively firing `discover_open` in `evidence_preparation.py`.
  - Remove the legacy exploration value from the `skill_generation.py` output direction enum and rewrite generation instructions to stay focused on user interests and substantive AI/technology/engineering/open-source/product content.
  - Remove the legacy exploration / `Discovery` card badge in `card_presentation.py` (falling back to the Reading rubric) and from `src/tide/web/static/inspirations.js` (mapping legacy stored exploration cards cleanly to the Reading rubric, deduplicating identical pills, and removing the legacy exploration-difficulty tag).

## 0.18.57

- Close second-pass task-boundary, recommendation-quality, replay, session, and Web/CLI edge cases verified against both the full test suite and real production state:
  - Fix bidirectional todo language projection and exclusion recovery: add `view_key`/`needs_language_projection` in `todo_projection.py` and sharpen `SessionContext` prompt (with seamless `LEGACY_LANG_PROMPT` SQLite migration so existing caches are preserved) so English-canonical todos extracted from Chinese user chats are withheld until `todo_views.prepare` translates them to `zh-CN` (rejecting untranslated `zh-CN` output as well as CJK leaks in `en`), remove the `prefs.get('exclude')` guard in `todo_views.prepare` so deleting an exclusion re-evaluates previously blocked views instead of leaving them permanently stuck at `matches=False`, and prevent `TodoStore.listing` and `SharedRecommendationStore.public` from falling back to wrong-language canonical todos.
  - Tighten todo/session lifecycle boundaries: parse `notBefore` via `defer_until` in `todo_generation.apply_events` so valid negative UTC offsets (such as `-04:00`) are accepted, require non-empty `sources` before verifying `checkedAt`, deduplicate same-project identical-title todos in `todo_generation.update` and `ready_items`, normalize local/remote project paths consistently via `session_scope.canonical_project`, support remote Windows parent-directory exclusions (`PureWindowsPath`) and reject remote sessions under `history='project'`, recognize `[tide-card:...]` openings in `session_signals.opening_origin` and `LanguageStore.observe`, and guard corrupt SQLite JSON rows across `session_context.py` (including delivery-path `current_user_texts`).
  - Strengthen recommendation quality and exclusion enforcement: expand `matches_excluded` to match space/hyphen/underscore multi-word ASCII terms while preserving strict word boundaries, extend `card_excluded`, `todo_excluded`, and `evidence_preparation.eligible` across `hook`, `task.*`, `externalReferences[].title`, `skillMeta.*`, `summary`, `nextStep`, `condition`, and `materialQuality.*`, enforce `requestCriteria.types` and `installed_skill_names` rejection in `card_publication.publish`, drop unqualified external references (and `materials='public'` tasks with no surviving qualified sources) in `material_quality.attach_to_cards`, and guard `urlsplit` against malformed URLs across `source_identity`, `card_presentation`, `diversity`, and `evidence_preparation`.
  - Harden feed delivery, replay, worker, and Web/CLI boundaries: apply normalized request fields throughout `FeedStore.show`, tighten `_replay_card_ok` against expired (`validUntil <= now`), acted (`outcome`), retired (`review`), ghost/deleted, CJK-leaking `en`, and unprojected todo cards, drop the redundant `language == 'en'` gate before `is_cjk_card_prose` in `feed_inventory.inventory`, treat naive ISO timestamps as UTC in `behavior_feedback.timestamp`, retry bounded `LockBusyError` writes on terminal `refill_worker` failures, guard missing `createdAt` in `job_state.expiry_reason`, retry `partial` todo waves in `Application.warmup`, exclude retired review cards in `Application.history`, localize `TodoStore.start` / `Application.get` and guard empty project paths, add explicit `timeout` wording in `warmup_summary` and defensive fallbacks in `display_result`, filter excluded cards and wrong-language todos in `SharedRecommendationStore.public` while preserving `locale` on `feedback`/`clear_queue`, localize remaining English rating/evidence strings and add toggle/rollback on task feedback in `inspirations.js`, and initialize `$result = 1` in `install.ps1`.

## 0.18.56

- Harden task boundaries, exclusion/language guarantees, background worker lifecycles, and Web/CLI edge cases across the entire codebase:
  - Project `in_progress` todos (without explicit `userOverrideAt`) in `todo_views.prepare`, reject East Asian prose leaks on `language="en"` todo views, track `preferenceConfigKey` so new exclusions re-evaluate cached views, and honor `topics`, `excludeTopics`, `userMessage`, and explicit `matches=False` views in `TodoStore.listing` as well as explicit `tide todos --project .` scoping.
  - Prevent actively streaming sessions (`source['id'] in active`) from mutating ledger `todos` from incomplete chunks in `todo_generation.update`, and block recommendation handoff openings (`origin == 'recommendation'`) and bare `/tide` / `$tide` / next-batch invocations from seeding `goal`, `action`, or `interest` observations in `SessionContext.validate`.
  - Enforce configured `recommendationPreferences.exclude` and `excludeTopics` across every stage: add conservative literal whole-word/CJK safety-net helpers (`excluded_terms`, `matches_excluded`, `card_excluded`, `todo_excluded`) in `preference_policy.py`; filter excluded historical interests and non-supplied materials in `evidence_preparation.prepare` without falling back on explicit `--topic` requests; include configured exclusions in `skill_generation` `constrained` checks and pass `configuredPreferences` into `editorial.review`; enforce exclusions at `card_publication.publish`, `feed_inventory.inventory`, `ready_items`, and `FeedStore.show` receipt replay (`reused=True`, together with `eligible()` and `english_only` checks).
  - Align `skill_generation` task schema bounds with `language="en"` (`360`/`320` vs `180`/`160`), add `maxLength` bounds to `editorial.SCHEMA` (`reason <= 500`, `topic`/`entity`/`concept <= 180`) so English artifacts no longer fail `exceeds_max_length_600`, repair external quote punctuation on `task` cards in `material_quality.attach_to_cards`, extend `is_cjk_card_prose` to inspect `task` fields (`deliverable`, `curiosity`, `firstStep`, `doneWhen`, `steps`), skip cards with terminal `outcome` in `feed_inventory.inventory`, and use rounded float tier comparison (`round(..., 6)`) in `behavior_feedback.rank`.
  - Merge `job-heartbeats/<id>.json` sidecar heartbeats in `host_runtime.hold_delivery_jobs` so `--keep-alive` never prematurely exits on healthy >90s workers, bound terminal-job PID waiting to a 15-second post-completion grace window so OS PID reuse cannot hang `--keep-alive`, keep `WorkerHeartbeat` alive across bounded transient `OSError`/`ValueError` races, include `'job-heartbeats'` in `cache_control` `GROUPS['runs']['folders']`, and verify the refill job is still `running` before persisting `stockUnderstanding` in `refill_worker.run_job`.
  - Forward `defer_high_stock_refill` and retry `partial` `todoRefresh` waves with `pending > 0` in `Application.recommend_wait`, cap default `warmup` `min_ready` to `stockTarget`, stop CLI `warmup` from clobbering `defaults.excludeTopics` / `defaults.count`, exclude retired `review` cards from `skill_cli list`, report `projectExists` and localize `next` in `TodoStore.start` / `CardStore.start`, sanitize non-`http(s)` URLs and backticks in `card_display`, enforce parent-directory exclusions on remote POSIX sessions in `session_scope` / `remote_sessions`, and update `SharedRecommendationStore` and `inspirations.js` so Web Discover filters out-of-scope/excluded todos, localizes English todo/stack/empty labels, omits the unsupported bookmark button on todo cards, and clears ledger `pendingRequest` in `clear_queue`.

## 0.18.55

- Fix cross-platform, non-UTF-8 locale, network, process, and Web/ledger bugs found during a full-codebase cross-environment audit:
  - Fix `/api/inspirations/image` unified-ledger fallback (`self.services.application.feed.state()` instead of nonexistent `self.services.app.feed`), accept IPv6 loopback `Host: [::1]:<port>` alongside `127.0.0.1` and `localhost`, ignore `ConnectionAbortedError` on client disconnects, and guard `webbrowser.open` on headless hosts.
  - Fix Windows and multi-venv execution in unified and registry installers: compare `sys.prefix` against the active venv root in `launch.py` instead of `Path(sys.executable).resolve()` (which resolves `uv` venv Python symlinks to the same base interpreter across versions), use `subprocess.call` instead of asynchronous MSVCRT `os.execv` on Windows in `launch.py` and `stage_skill`, redirect `install.ps1` output to `stderr` in registry `tide.ps1` so first-run JSON `stdout` stays clean, add a `wget` fallback alongside `curl` in `install.sh`, tolerate filesystems where symlinks or `chmod` are disallowed, and add bounded `PermissionError` retries around `os.replace` on Windows.
  - Fix Windows process liveness (`processes.alive`) so `GetExitCodeProcess` failures return `False` instead of treating exited handles as permanently running, pass `--stdio` when supported in `list_catalog_models`, and fix two `traex_search` parser bugs (`search_expression` multi-call offset calculation and `literal_queries` zero-length semicolon match).
  - Reconfigure `stdout`/`stderr` to UTF-8 (`errors='replace'`) and export `PYTHONUTF8=1` across `cli`, `skill_cli`, `installation`, `install_skill`, `registry_skill`, and detached workers so `LC_ALL=C` and non-UTF-8 Windows consoles never raise `UnicodeEncodeError`, and handle `BrokenPipeError` cleanly without closing `sys.stdout` in-process.
  - Persist `RefillQueue.enqueue` and `TodoStore.enqueue` post-spawn PIDs, rollbacks, and `OSError` failures immediately, route all ledger mutations through `LedgerStore.save` (and clear `_snapshot` on permanent `cache clear`) so coarse-mtime/Windows filesystems never serve stale in-memory snapshots, stream the compressed remote SSH session reader over `stdin` so `ssh` `argv` stays under 1 KiB (safe for Windows `CreateProcessW` and `.cmd` shims) while honoring `CURSOR_CONFIG_DIR` and reporting missing `ssh` cleanly.
  - Support `gzip`/`deflate` feed and preview responses, percent-encode non-ASCII URL paths/queries before `http.client` requests, match publisher hostnames case-insensitively in `previews`, normalize naive ISO/RFC2822 timestamps to UTC across `todo_generation`, `engagement`, `discovery`, `site_mining`, and `session_context`, guard corrupt JSON rows/timestamps in `session_context`, `user_understanding`, `skill_discovery`, and `search_workers`, and harden Web dashboard numeric inputs and Windows project path labels.

## 0.18.54

- Fix CLI, installer, proxy, feed, session, and Web UI edge cases found during a full-repository line-by-line audit and Headless Chrome end-to-end verification:
  - Map `warmup` CLI filter aliases (`limit -> count`, `topic -> topics`, `type='artifact'`, `type='reading' -> ['knowledge']`, `type='skill' -> ['knowledge']` + `skills.sh`) inside `normalize_request` so filtered `warmup` invocations scope generation end-to-end.
  - Make `register_external_skill` return immediately without acquiring `install.lock` when a registry Skill directory is already registered, and tolerate transient lock contention when a managed installation is already present so concurrent `/tide` invocations never trigger redundant bootstrap installs while unmanaged commands still bootstrap cleanly.
  - Bypass system `HTTP_PROXY` / `HTTPS_PROXY` via `ProxyHandler({})` in `providers.py` whenever `provider.baseUrl` targets `localhost`, `127.0.0.1`, or `::1`.
  - Filter out `dismissed`, `known`, and `deferred` cards on `requestId` receipt replay (`reused=True`) in `SkillCache.show`, guard missing `category` / `task.purpose` fields on legacy ledger records, and project localized English `title`/`summary`/`nextStep`/`presentation` views in `TodoStore.listing` when available.
  - Invalidate `SessionStore.cache` and populate `SessionStore.files` on `ConcurrentSessionChange` so active session appends are re-read cleanly on the next scan instead of hitting stale cached parses.
  - Expand East Asian script filtering (`EAST_ASIAN_RE` covering CJK, Kana, and Hangul) and card prose checks (`is_cjk_card_prose`) for `language="en"` recommendations, unescape HTML entities (`html.unescape`) in `clean_source_title` and `clean_cached_presentation`, sanitize stray `**` in `card_display` titles, classify GitHub `/issues/`, `/pull/`, and `/discussions/` URLs as `Discussion` in both backend and Web UI pills, and persist `artifactFocus` into saved shard batch envelopes (`batches/<id>.json`) across up to half of wave shards when `artifact` stock is empty.
  - Fall back to `feed.state()['cards']` in `/api/inspirations/image` so history/trimmed card cover images never `404`, remove duplicate keys in `messages-en.json` (restoring `"Engineering"` for the engineering rubric tag and adding `"Misread my interest"`), show the active resolved language (`(English)` / Chinese indicator) next to `Auto` in `#tide-language-status` without triggering `MutationObserver` loops, send the active Tide UI language in `X-Tide-Locale`, and localize remaining Web session/task/toast strings in English mode.

## 0.18.53

- Fix live production regressions uncovered by auditing real `~/.local/share/tide` ledger state, detached worker heartbeats, batch diagnostics, and rendered Markdown links:
  - Merge `job-heartbeats/<job_id>.json` sidecar heartbeats in `TodoStore._jobs` via `JobRegistry(self, 'todoJobs', 'todos').recover` so `_todo-worker` sessions lasting >90s are not falsely marked `heartbeat_expired`, avoid rewriting the ledger on routine heartbeat-only `status` polls, and stop echoing expired historical `todoRefresh` failures on warm high-reserve `show` calls.
  - Bypass `HTTP_PROXY` / `http_proxy` via `ProxyHandler({})` in `_delegate_worker_to_daemon` (`127.0.0.1:<port>/api/feed/spawn-worker`) so corporate proxy environments do not silently drop daemon worker delegation and fall back to short-lived client sandboxes.
  - Scale `validate_task` character limits for `language="en"` (`deliverable`/`curiosity`/`firstStep`/`doneWhen` `<=360`, `steps` `<=320`) and state concise `<=300`-char `reason` guidance in `editorial.py` on attempt 1 so approved playable mini-games and tools (such as `Pot-Odds Trainer` and `Self-Attention Playground`) are not rejected after review.
  - Enforce a post-screening `paper_cap` in `evidence_preparation.prepare` when non-paper web pages fail fetch/screening at higher rates than arXiv/PDFs, returning excess approved papers unleased instead of letting single batches skew to 67%+ papers.
  - Sanitize unescaped `[` / `]` brackets (for example `[video]`) and mid-word 200-character HTML `<title>` truncations (`GitHub - owner/repo: ...`) in `card_display` and `clean_cached_presentation` so every `Source:` link renders as valid CommonMark.

## 0.18.52

- Unify Skill recommendation language across Codex and Trae (`LanguageStore.resolve` & `SKILL.md`):
  - Omit `--conversation-language` on bare `/tide`, `$tide`, and `tide` invocations in `SKILL.md`, and in `LanguageStore.resolve` prefer established user session language (`language-state.json`) over host `--conversation-language` guesses whenever the current invocation carries no `userMessage` or `currentContext`, preventing Codex and Trae from diverging into English vs Chinese on bare `/tide` calls while still honoring explicit chat prose, `currentContext`, and cold-start host hints.
- Prevent Chinese-language domestic sources from leaking into English recommendations (`language == "en"`):
  - Require CJK-free Latin queries in `connection_queries(..., latin_required=True)` / `connection_terms` when preparing English batches unless the request explicitly contains Chinese topics or prose.
  - Filter out primarily Chinese-language external sources (`is_cjk_material`) during English material eligibility (`evidence_preparation.prepare`), candidate publication (`card_publication.publish`), and cached stock delivery (`feed_inventory.inventory`), and join multiple English `Source:` links with `"; "` instead of `"；"`.

## 0.18.51

- Replenish desktop `--keep-alive` reserve much earlier and adopt background workers via a running local Tide daemon with zero shell wait:
  - Raise the `--keep-alive` replenishment watermark from `LOW_WATER` (`24`, emergency starvation threshold) to `KEEP_ALIVE_WATERMARK = 75` (`75%` of `stockTarget=100`), so even without a local Web daemon running, background replenishment starts while 75 cards (15 batches) are still buffered in stock instead of waiting until stock is nearly exhausted.
  - When a local Tide Web daemon is running, delegate replenishment to `/api/feed/spawn-worker` even above `75%` (for example `95 -> 100`) and preserve foreign-job ownership (`delegated=True`) in `RefillQueue.enqueue` and `TodoStore.enqueue` so `show --keep-alive` still exits immediately without holding the desktop shell.

## 0.18.50

- Unlock `skills.sh` discovery on varied natural-language sessions and harden skill metadata: detect recurring workflows across distinct sessions via bilingual workflow-token recurrence when exact free-form `subject` strings differ (`supportCount == 1`), reject whitespace in `SLUG_RE` so generated `npx skills add` commands stay shell-safe, and add one-click install-command copy in the Web detail dialog.
- Prevent academic paper saturation and restore interactive mini-game / tool card acceptance: enforce `paper_cap` as a hard eligibility bound on non-`supplied` pools in `MaterialPool.take` so large batch pools leave capacity for non-paper recall, clarify standalone `task` (`purpose="fun"` / `"useful"`) evaluation in `editorial.py`, record `bridge_needs_two_sessions` diagnostics in `candidate_rules.py`, and delay automatic `discover_open` refreshes until targeted `currentContext` searches run first.
- Harden public source fetching, canonical deduplication, and feedback propagation: strip `www.` across hosts and recognize `.pdf` paper URLs in `source_identity.py`, deduplicate canonical URLs within and across `ArticleStore.enrich` calls while recording `url` on failed fetches, support GitHub subdirectory `/tree/` READMEs, Hugging Face `/papers/<id>` abstracts, `Content-Type` charsets, multi-IP fallback, relative RSS/Atom links, and `new.reddit.com` / `np.reddit.com`, and propagate `behaviorSignal` ratings on delivered `exposures` through `CardStore.past` to the card writer.
- Fix detached `_todo-worker` heartbeat/continuation accounting and session cache isolation: initialize and clear worker heartbeat timestamps across `_todo-worker` lifecycle transitions, skip empty `cwd` transcripts in workspace-scoped todo extraction, track `unanalyzedPending` separately from permanently truncated sources so workers do not spin redundant passes, and include `complete` mode in `SessionStore` per-file parse cache keys.
- Align Web server, inspector, CLI, and Discover UI contracts: normalize `POST` query strings, return `409` (`code="busy"`) on `LockBusyError` and `413` on oversized `/api/sources/discovered` payloads, guard duplicate `/api/feed/spawn-worker` launches, deep-copy cached `PipelineInspector` JSON snapshots, accept `--type`/`--topic`/`--exclude-topic`/`--count` on `skill_cli warmup`, align Web `contentFormLabel` with all 13 backend rubric labels (including `Discovery`, `.pdf`, and RSS `feedId` cards), coalesce initial `/api/inspirations` loads, isolate malformed NDJSON lines, roll back failed save toggles, and expand English Discover localization.

## 0.18.49

- Separate recommendation category tags from card titles in Skill `display` output (`display_result`): place each card's numbered 4-character rubric label on its own muted blockquote eyebrow line (`> N · Category`) above a dedicated `### Title` heading so category labels and headlines have clear vertical, typographic, and color separation across Codex, Trae, and Cursor Markdown renderers without inline code badges or extra I/O.
- Keep `show --keep-alive` instant on warm high-stock batches (`remaining >= LOW_WATER`) even when no ready `todo` items exist yet, preserving sub-second exit on Trae desktop while still refreshing todos on low-stock batches, `warmup`, and non-`--keep-alive` hosts.

## 0.18.48

- Fix an infinite retry loop on assistant-only continuation chunks in `SessionContext.validate`: when a continuation chunk contains only assistant messages and the model redundantly echoes a verified user observation from `chunk['before']`, skip the already-covered `before` echo instead of rejecting the entire chunk as uncited, allowing multi-chunk sessions with open tasks to reach `complete=True` and surface as ready `todo` items.

## 0.18.47

- Redesign recommendation type labels in Skill `display` output and Web `#discover` cards: replace inline monospace code badges and dingbats with clean, uniform 4-character localized editorial rubric labels (`Research`, `Open Source`, `AI Launch`, `Discussion`, `Engineering`, `Deep Dive`, `Curated`, `Discovery`, `Reading`, `Agent Skill`, `Mini Game`, `Mini Build`, `Open Task`) so every numbered headline aligns cleanly on the same horizontal column.
- Rebalance recommendation discovery, sampling, generation, and delivery across all recommendation types: cap academic paper saturation in `MaterialPool.take` and `diversity.spread_cards` while shifting keyword recall balance toward GitHub and Hacker News, reserve subscription screening slots when curated RSS stock is empty, extract structured JSON threads for Reddit (`.json`) and Hacker News (`hn.algolia.com/api/v1/items`) plus raw GitHub repository READMEs in `ArticleStore`, un-short-circuit `skills.sh` and open-exploration discovery when cached reading stock is already populated, cap reading-material crowding on `artifactFocus` shards so hands-on tools and playable mini-games enter stock, and prioritize finishing missing tail chunks on recent sessions with open tasks while isolating unrelated observation rejections per subject in `_todo-worker`.

## 0.18.46

- Add zero-cost recommendation type badges across Skill `display` output and Web `#discover` cards without extra model calls, disk I/O, or delivery-path imports: classify each card from cached metadata into `Open Task`, `Agent Skill`, `Mini Project`, or `Related` / `Explore` paired with content form (`Paper`, `Open Source`, `Engineering`, `Deep Dive`, `Discussion`, `Reading` / `Discovery`), render aligned inline pills in `display_result`, and pair direction pills with secondary form pills on Web cards and detail dialogs.

## 0.18.45

- Cut `diversity.spread_cards` on 100-card stock from ~1.63s (`O(N^3)` repeated regex scans) to ~2ms by pre-tokenizing `readerQuestion` words once per card and updating selected-question overlap incrementally, making both warm `show` (`/tide`) and `/api/feed/status` ~28x faster at full capacity.
- Render Dashboard `Background jobs` immediately when switching to `#jobs-panel` even if the initial background `/api/feed/jobs` poll was started while `#jobs-panel` was still hidden.

## 0.18.44

- Harden detached background workers against premature interruption: give worker `state_lock` calls a 30s lock budget and guard intermediate progress/recovery writes against `LockBusyError`, enqueue productive wave continuations atomically inside the finishing transaction, delegate worker spawning through a running local Tide Web daemon (`POST /api/feed/spawn-worker`) so ephemeral host shells do not reap background workers, and stop raising a false-positive unusable-history error when a project has zero matching sessions alongside excluded sessions from other projects.
- Separate Web feed browsing from Skill consumption: Web `#discover` requests pass `channel='web'` (`webShownAt`) so browsing cards in the browser never marks `deliveredAt`, never appends Skill `exposures`, and never increments Skill delivery counts; also hide the empty `0/100` Discover waiting slot once cards are visible on screen.
- Make warm Trae/TraeX `/tide` invocations return immediately without noisy background-log polling: raise the `SKILL.md` foreground wait guidance from 2s to 10s with explicit no-polling rules once JSON `display` is printed, and defer spawning new refill workers during warm `show --keep-alive` when ready stock is already at or above `LOW_WATER`.
- Speed up Dashboard initial load by ~15-30x: add `mtime_ns`/`ino`/`size` JSON and `os.scandir` caches plus single-round-trip `bootstrapStage` payloads in `PipelineInspector`, use optimistic lock-free ledger reads in `FeedStore.status()` and `TodoStore.listing()` unless stale-job recovery is needed, deduplicate `/api/config` and `/api/feed/jobs`+`/api/feed/status` polling on the frontend, and defer `/api/sources` and `/api/feed/history` until their tabs open.
- Replace warehouse/inventory terminology with natural recommendation preparation and Skill delivery wording across Web UI, CLI/Skill summaries, and English localization, and remove the redundant bottom-left `#profile-button` from the Discover sidebar.

## 0.18.43

- Fix Carbon Rack contrast, stylesheet load order, and visual consistency across Discover and Dashboard: load `carbon-rack.css` after `i18n.css` and `disclosure.css`, replace light Interest Mixer boxes and unreadable white-on-pastel `.inspiration-cover` surfaces with dark console tone covers and stronger photo scrims, remove double-boxed outer feed sections, and fix invisible desktop Settings navigation tabs, sticky action bars, table headers, modals, and untranslated search labels.
- Eliminate `409 Conflict` (`LockBusyError`) bursts on Dashboard load by coalescing concurrent in-process `cache_control.activity()` threads onto a single shared `.cache-control.json` lease per process.
- Cut `skill-history.json` size by ~52% and warm `show` latency by ~9x: strip verbose `calls`, `timeline`, `activity`, and `waveDiagnostics` telemetry from `show()` stdout and `deliveries` receipts, bound `deliveries` to 250 receipts, trim archived detail on older `jobHistory` entries, record `deliveredAt` and compact `request` metadata on receipts for `behavior_feedback`, keep `LedgerStore` snapshots warm across saves, serialize compact JSON, and raise `.skill.lock` timeout to 8s.
- Normalize URL deduplication in `diversity.material_block` with `article_key`, surface a clear `tide update --source` error when a previously pinned local wheel path was deleted while pruning removed `externalSkills` directories, restore lazy `content_selection.ArticleStore` access and full `behavior_feedback.history()` card coverage, and propagate `modelRequests` through sidecar job heartbeats.

## 0.18.42

- Restyle the Web UI and control panel with Carbon Rack: dense dark console chrome, cyan status accents, and harder panel edges for ops-first browsing instead of the warm reading feed look.

## 0.18.41

- Keep warm `show` off the SQLite session archive stack: `preference_policy.eligible` / `score` / `current_policy` and `user_understanding.relevance` no longer import `session_context` just to score local stock.

## 0.18.40

- Finish the warm-show latency sweep: keep `feed_ranking.terms` / `content_selection` semantic helpers off the article-fetch stack, inline `same_question` in `spread_cards`, defer `session_context` until cards actually need revision checks, bound feedback `history()` to cards with signal hints, and renew worker heartbeats via a small sidecar so refill no longer rewrites the multi-MB ledger under the skill lock every few seconds.

## 0.18.39

- Keep warm `show` off the generation/HTTP import path: `diversity.spread_cards` no longer loads `content_selection` / `providers` / article fetchers, so cached delivery does not pay model-stack startup.

## 0.18.38

- Keep `~/.local/share/tide-install/current` pointed at the active runtime after install/register, and let registry `tide.sh` fall back to the `python` path in `install.json`, so warm `show` hits the fast path instead of re-running install on every invocation.

## 0.18.37

- Cap pure RSS subscription deliveries at about one in every five content cards, and when a subscription slot is open promote waiting feed cards ahead of search-ranked knowledge so curated subscriptions are not buried behind abundant search stock.

## 0.18.36

- Block domain-free generic metric and editorial phrases (such as `coverage rate`, `ground truth`, `accuracy` and `typo correction`) from leaving `QueryGuard` as bare search queries or inflating `MaterialPool` lexical relevance, expand bundled `public_words` with standard AI/open-source technical vocabulary (`trajectory`, `assignment`, `reinforcement`, `rollout`, `distillation`, `quantization`, `orchestration`, `repository`, etc.), and bump `search_policy` to v10.
- Admit notable GitHub open-source repositories, developer tools and newly launched AI products, agents and models as first-class recommendations across `READING_POLICY` v6, `material-quality`, `editorial-review`, `skill_generation` and `card_copy` (explicitly naming the project or product and attributing vendor-reported benchmarks), while raising `GITHUB_MIN_STARS` to `50`, expanding GitHub per-query recall/README fetches to `5` with lowercase `readme.md` fallback, and filtering piracy/spam repositories.
- Gate unsolicited `todo` recommendations in `ready_items()` to sessions active within the last 21 days (`MAX_ACTIVE_AGE_SECONDS`, overridable via explicit `resume`), and format local session source labels cleanly (`Local Cursor/Codex/Trae session · <project>`) without raw mid-sentence prompt truncation.

## 0.18.35

- Extract `build_query_guard`, `build_discovery_store` and read-only session context helpers out of legacy `Pipeline`, remove dead pairing and rich-generation modules, retire `review` and `starterTopics` fallback branches while reading legacy settings tolerantly, and default `siteMining` to `False` without automatic background RSS probing.
- Clean prototype demo fixtures, simulated chat modals and fake scheduled-subscription controls from the Web UI, simplify card detail dialogs, and add a zero-model-call Interest Mixer (`prefer` / `less` / `exclude`) across Discover and Dashboard backed by `user-understanding.json` and `/api/preferences`.
- Close the Skill-mode implicit behavioral feedback loop by recording card and task selections (`get` / `start`), applying a mild `-0.06` unselected sibling signal within the delivered batch, and matching post-selection follow-up depth, multi-day returns and `codeEdits` across local Agent transcripts with zero model calls.
- Discover workflow-relevant public Agent Skills directly from `skills.sh` via stdlib HTTPS with `QueryGuard` privacy filtering (`supportCount >= 2`), local installed-skill deduplication, `installs >= 100` and verifiable `SKILL.md` excerpt gates, `installGuide` handoff metadata, and a persistent global `1`-in-`15` exposure sliding window.
- Stagger `_todo-worker` behind initial cold-start recommendation cards during `warmup` and empty-stock `show`, defer redundant todo respawns during active refills when actionable todos are already stocked so `show --keep-alive` exits immediately on warm hits, extend `session-understanding-bootstrap` (`135s`) and `material-quality` (`150s`) CLI deadlines, and tighten `SKILL.md` host execution guidance.

## 0.18.34

- Record structured item, field and rule diagnostics across `editorial-review`, `evidence-support` and `material-quality`, keep sibling items that passed review, retry only invalid or missing review entries once, enforce `require_reviews=True` at publication so unreviewed cards never enter stock, and keep refill jobs running across recoverable single-shard review failures.
- Reduce cold-start pre-writer latency by bounding initial session scans, overlapping `discover_open` with bootstrap understanding, releasing targeted search as soon as the first verified interest profile lands, accepting sequential verified `WebSearch` bindings and optional `num`/`lr` arguments in `traex_search`, repairing mechanical quote punctuation after page enrichment, and prioritizing a compact first writer shard on empty stock.
- Remove the obsolete session-aggregation (`archive`) tab and startup session scan from the Web UI and replace the raw prompt-template composer in Web card details with a lightweight Skill-first reading surface.
- Break the circular import between `tide.sources.material_quality` and `tide.sources.provenance` by moving `methods()` into `tide.sources.source_identity`, run due feed refreshes on bounded daemon threads with `LockBusyError` protection, and cap repeated page-fetch failures after three attempts.

## 0.18.33

- Select curated technology feeds by recommendation language and allow up to three subscription-only picks per ten content deliveries.
- Refill according to deliverable stock, reuse reviewed material, and screen alternative excerpts when the next batch needs one more card.
- Recover from temporary article fetch failures and retry a malformed material review once within the existing model budget.

## 0.18.32

- Isolate active transcripts that append or disappear mid-scan (`ConcurrentSessionChange` / `FileNotFoundError`) from corrupt-provider `readErrors`, keeping tasks in actively streaming sessions withheld while allowing verified `todo` items from quiet sessions across other chats and providers to stay actionable.

## 0.18.31

- Opportunistically discover and recommend workflow-relevant Agent Skills (`SKILL.md` / CLI workflow skills) based on recurring session workflows while filtering out skills already installed locally and fetching clean raw Markdown for GitHub `/blob/.../*.md` skill specifications.
- Restore hands-on `artifact` recommendations (playable mini-games, interactive visual web tools, scripts and custom workflow skills) in `auto` mode by dedicating one shard when artifact reserve is low, allowing sample-material original artifacts in candidate validation, and surfacing a ready artifact card alongside reading cards in mixed batches.
- Fix `todo` recommendation starvation by isolating rejected observations per session instead of zeroing `checkedAt` across all sessions, surfacing unfinished `in_progress` tasks from quiet ended sessions unless explicitly marked `started`, and promoting explicit user goals on complete transcripts to `confirmed`.

## 0.18.30

- Exit `show --keep-alive` immediately with code `0` whenever no background worker was started by that invocation (for example when stock is full or an earlier command already owns the active refill/todo worker), and restrict `hold_delivery_jobs` to jobs started by the current command plus their continuations with fast initial polling.
- Add a zero-subprocess `install.json` fast path to registry launchers (`tide.sh` / `tide.ps1`), run `launch.py` in-process when already executing inside the managed Python interpreter, skip redundant ledger migration reads via `.unified-v1.json`, and avoid eager `copy.deepcopy` on ledger loads so warm cached delivery completes within Trae desktop's initial foreground yield window.
- Speed up non-cold-start low-stock replenishment (`available < 24`) by serving already-qualified (`accept`) cached sources directly to writers without blocking on synchronous RSS/search timeouts unless an explicit `--topic`/`--user-message` or an unsearched `< 2h` user interest is present, and repair mechanical quote-length (`> 180` chars), punctuation and source-summary quote mismatches before the unchanged independent `evidence-support` factual verification step.
- Tighten `SKILL.md` warm-delivery instructions so agents run `show` immediately without pre-checks, file redirection or unnecessary `--current-context` synthesis in fresh chats, and use a short (`<= 2s`) initial wait when `--keep-alive` is passed on Trae desktop.

## 0.18.29

- Automatically discover, rank, probe and cache a lightweight current-generation CLI model per backend (`auto-models.json`) via `app-server` `model/list`, with one-shot self-healing if an auto-selected model is later retired upstream and deterministic fallback to `gpt-6-luna` (Codex) or `$TRAE_HOME/traecli.toml` (TraeX) whenever dynamic selection fails; explicit user `model` settings always take precedence.
- Unify Web UI, Skill, handoff and localized CLI branding around the single English name `Tide` / `tide`, removing legacy Chinese brand labels.

## 0.18.28

- Raise the default and `profile standard` stock target to 100 and add install-time `warmup` (`tide warmup` / `tide skill warmup`), waiting for the first 10 unseen recommendations after installation commits while detached background replenishment continues toward 100 (`--no-warmup` / `TIDE_NO_WARMUP=1` to skip, and `--keep-alive` support for desktop hosts).
- Surface active background refresh and unread reserve progress directly in `/tide` display footers, `tide status` summaries, and installation completion output without consuming cards during warmup.

## 0.18.27

- Prioritize substantive user turns ahead of tiny operational one-liners within each recency band, raise `session-understanding-bootstrap` timeout to 105 seconds for full single chunks, probe an extra bounded slice when cold-start understanding initially hits only operational sessions, and draw from targeted interest search ahead of speculative open-exploration supply on the first batch.

## 0.18.26

- Stream `exec --json` output in `ModelClient._cli`, isolate TraeX `sqlite_home`/`log_dir` per call, and harvest completed `agent_message` + `turn.completed` events when `traex exec` hangs in post-turn teardown under Trae desktop's read-only `~/.trae` sandbox before writing `--output-last-message`.
- Apply transport-specific cold `understanding_limits` in `_todo-worker` as well so initial TraeX task scans use bounded single-chunk calls.

## 0.18.25

- Skip redundant second-pass model screening on unchanged `insufficient_evidence` search snippets while still screening enriched full-page excerpts, and let pipelined follow-up bootstrap preparations batch-screen remaining candidates instead of deferring one item at a time.
- Prioritize the full-web search lane ahead of social lanes under shared slot contention, balance multi-session cold understanding across parallel worker slots, fan out cold-start writer shards at up to four excerpts per writer, overlap mixed-batch artifact editorial review with reading factual-support checks, and speed up article fetching and wait polling.
- Decompress `gzip`/`deflate` HTML pages and extract `<div>`/`<section>`/JSON-LD/`<meta>` fallback article text while filtering cookie/newsletter chrome, refreshing truncated cached excerpts.
- Enrich contextual affinity, material-pool sampling, behavioral feedback indexing and delivery variety with canonical `editorialReview`/`materialQuality` topics, entities, concepts and `interestIds`, and supply covered concepts in writer history to reduce duplicate-concept rejections.

## 0.18.24

- Return the saved receipt to every caller waiting on the same cold delivery. Honor an explicit minimum on partially stocked caches and stop waiting when a worker exhausts fixed offline input.
- Wake retrying workers on cancellation and preserve ownership when a duplicate refill or todo worker starts.
- Merge overlapping public searches and article fetches across processes. A slow failure preserves a freshly fetched article. Cold generation skips redundant preparation while its search results are exhausted and the next search is cooling down.
- Keep uncertain Web deliveries retryable when browser storage is unavailable. Signal a receipt conflict separately so changing settings cannot leave the delivery button stuck on an incompatible request.
- Validate task handoffs before recording a start. Sending a knowledge card to the task endpoint no longer adds a false selection to the user's history or creates a task workspace.

## 0.18.23

- Keep delivery receipts and consumed stock together when a foreground process exits during worker launch. Cold delivery replenishes the reserve even when its producer has already finished, and receipt retries retain the worker identity. Waiting for reading cards ignores unrelated todo jobs.
- Check remaining stock and finalize each refill in one transaction. Preserve requests for a larger reserve or a new discussion while another job is running. The CLI can inspect the same supplied evidence and count used for delivery. Report session coverage across language and topic filters, and count analyzed sessions even when writers receive only the derived understanding.
- Bind task fields, expiry and quality assessments to the candidate selected for publication when multiple proposals share a title. Reuse prechecked verdicts only for the same source material. Skip malformed reference IDs without aborting sibling cards and skip generic starter cards for constrained or contextual requests.
- Re-evaluate excluded transcripts when the user changes the project filter and apply current source settings when opening cached Web session details. Fix singular card counts and source notes in the English interface. Reject non-boolean refill flags before an HTTP request consumes stock or starts a worker.
- Verify the installed command still belongs to Tide before replacing it on update. The one-article sample now waits for its detached worker to finish before consuming stock and verifies the receipt and worker exit.

## 0.18.22

- Fix a race in `WorkerHeartbeat` and worker shutdown that could set the process-wide model stop flag during normal job completion and cause subsequent model/search calls in the same process to fail as stopped.
- Wire prechecked preference and factual-support assessments through `checked_publish` and `rich_generation` so unsupported claims and excluded preferences are consistently blocked and sealed on published cards.
- Replace non-blocking `put_nowait` writes on TraeX's stdio search queue with bounded backpressure so bursty RPC requests or catalog pagination cannot raise `queue.Full`.
- Bound `complete=True` transcript line/file reads against extreme JSONL inputs, guard recommendation-origin validation when user turns are absent, and harden URL canonicalization, empty arXiv stopword queries, ledger snapshot invalidation, `--keep-alive` lock safety, Web card merges, frontend link schemes and unified `tide prepare`/`publish` CLI forwarding.

## 0.18.17

- Give TraeX search app-server its own temporary SQLite state directory before initialization, while keeping authentication in its original location. Desktop search no longer needs to write the user's native CLI session databases.
- Add desktop delivery keep-alive: flush the first batch immediately, then retain the command while its existing bounded refill and todo jobs finish, including productive continuations. Cancellation still stops the work; no additional model stage is introduced.
- Remove the blanket Trae desktop sandbox rejection. Use the normal installed runtime and surface actual execution failures instead of requiring a host-switch tool that may not exist.
- Report activity-lease filesystem failures as structured local-state errors; preserve failed commands and existing state instead of leaking an exception traceback.
- Keep recommendation quality gates, backend selection, model defaults and normal tool approvals unchanged.

## 0.18.16

- Prefer the TraeX Auto search model when the CLI advertises it. Keep the configured/account model when unavailable and record the selection and fallback reason; explicit search model overrides remain supported.
- Detect Trae desktop's command sandbox before generation and direct the host to its normal approved persistent execution facility, without changing permission rules or consuming cards first.
- Drain bounded search stderr and retain safe failure categories, protocol phase and exit codes instead of losing startup failures.
- Preserve worker bootstrap, termination, last heartbeat, execution backend, model calls and operation diagnostics in archived jobs. Recovered duration uses the last observed heartbeat, not the later detection time.
- Tolerate transient local save contention during cold-start polling and heartbeat renewal; use monotonic heartbeats so system sleep is not mistaken for a worker failure.
- Keep detached work independent of terminal hangup. Recommendation quality gates and model defaults outside TraeX search are unchanged.

## 0.18.14

- Select concrete, evidenced reading payoffs before writing, rather than rewarding topical papers and generic overviews.
- Carry a source finding and canonical reader question through shared source decisions; invalidate older approvals.
- Give search and source selection recent public takeaways without exposing session text or private task context.
- Prefer complementary reader questions during sampling and delivery with soft fatigue, without field quotas or another model stage.
- Preserve blockquote abstracts during public-page extraction and refresh older excerpt caches.
- Add source-only fixed-pool and live-search comparison tools, independent of card wording.

## 0.18.13

- Qualify reading sources inside search; reuse grounded decisions across agents.
- Batch-review unqualified RSS/API/legacy material before writing; retain original-project review.
- Continue productive bounded refills in detached jobs and distinguish run output from reserve completeness.
- Wait for search cooldown before retrying empty supply, rather than counting repeated cache reads as fresh recovery attempts.
- Inspect and clear source quality decisions with other derived source data.
- Renew exhausted non-subscription supply within existing budgets instead of replaying a six-hour cache or draining subscription leftovers; permit primary sources in open exploration.
- Bound source reviews to eight excerpts per call, preserve successful sibling groups, and leave incomplete decisions pending.
- Accept identity-preserving TraeX JSON serialization, supply current search dates explicitly, and bound each search worker to two minutes.
- Preserve late understanding callbacks, treat exhausted preparation as empty supply, and retain verified search siblings when one decision is invalid.


## 0.18.12

- Pipeline bounded cold-start generation batches while slower siblings finish; publish each reviewed result immediately.
- Send every prepared excerpt to a bounded writer instead of fetching evidence that is truncated out of the prompt.
- Prioritize searchable supply until subscription quota is available; defer feed refreshes to reserve production.
- Avoid resubmitting unsuccessful material within the same pass while retaining approved surplus and later reuse.
- Start search after two cold analysis batches yield verified interests while the remaining analysis continues; skip knowledge writers without public evidence.
- Refresh public exploration when sampled interest-search supply is exhausted; retain hard request scope and all source/quality checks.
- Preserve reviewed ordinary search vocabulary across capitalization and compound terms, while retaining explicit private-name exclusions.
- Keep model defaults, quality review, source ratios and user configuration unchanged.

## 0.18.11

- Share a reading-value standard across search, material selection, writing and editorial review, independent of the execution agent.
- Reject incidental implementation details even when relevant; retain illuminating explanations, discoveries and industrial decisions with supported consequences.
- Preserve the strongest supported lesson of a source instead of extracting a routine fact. Historical beginner questions do not authorize an endless stream of implementation tips.
- Record the editorial value basis, invalidate older review/search caches, and keep the existing model-call budget.

## 0.18.10

- Default every Codex search, understanding, generation and editorial call to `gpt-6-luna`; retain explicit Tide overrides and independent TraeX model selection.
- Rank reviewed cards by independently assessed learning value, with no extra model stage. Preserve research conditions and mechanism limits with flexible, bounded card lengths.
- Distinguish deeper inspection of an existing implementation from independent learning intent, and prevent stale incidental work from creating fresh search demand.
- Spread cards by the underlying interest as well as topic, entity and publisher, including recent deliveries. Domain-specific implementation work does not imply a hobby or project preference.

## 0.18.9

- Distinguish explicit learning/research intent from operations and summary-authored caveats before creating search demand.
- Spread bounded cold-start understanding across projects and sessions; diversify search intents without narrowing away adjacent discoveries.
- Retrieve article evidence across each sampled batch, and review generated cards in one independent editorial call before publication. Failed or incomplete reviews cannot publish unreviewed cards.
- Preserve semantic topic, entity and takeaway decisions for cross-batch duplicate checks and varied delivery across websites and category labels. Unreviewed legacy generated stock is retained but not newly delivered.
- Keep reviewed stock, analysis and the quality pipeline shared across Codex and Trae/TraeX, with no added user configuration.

## 0.18.8

- Fix a first-run SQLite lock-upgrade race when recommendation and todo workers migrate the shared understanding cache concurrently.
- Reserve the migration writer before reading, recheck migration ownership and reuse completed checks within a worker.
- Record a specific, localized cache-busy diagnostic without exposing SQL or private paths.

## 0.18.7

- Reuse optional Codex v1/v2, TraeX and Trae desktop conversation summaries in the shared understanding pipeline.
- Retain uncovered original messages, update interests and task state incrementally, and reuse analysis across execution hosts.
- Preserve summary provenance without presenting generated summaries as user quotations; support incomplete summary-only history with existing scope checks.
- Include the new adapter in distributable runtimes and automatically upgrade older shared installations from the marketplace launcher.

## 0.18.6 — release candidate

- Carry per-invocation requests, current discussion background and conversation language through one shared recommendation contract. Bare Skill invocation includes context automatically; no additional user setup.
- Apply explicit requests to search, writing and delivery. Soft background reranks shared stock and triggers fresh preparation when the reserve is entirely unrelated. Preserve cross-host receipt replay and reuse request-scoped cards for later general delivery.
- Keep transient background separate from durable interests and task evidence. Preserve broad public search anchors when optional details cannot pass the existing query guard.
- Retain new background arriving during active work, use the correct underlying interest scope for cached ranking, and distinguish unreadable history from absent interests.
- Enforce the existing single-pass writer's substantive-value judgment and clarify required public citations. Canonicalize equivalent completed/cancelled task labels across backends without weakening evidence checks; prevent an unsupported suppression flag from hiding work when there are no configured exclusions.
- Add a final-package journey runner for isolated installation, real cold-start delivery and cross-host replay, plus regression coverage for the shared request contract.

## 0.18.4 — release candidate

- Resolve a completely fresh automatic-language delivery from a bounded sample of permitted local user messages before starting jobs. Preserve explicit language, receipt retries and cache-only warm delivery; no extra model call or user configuration.
- Separate operational instructions from search-worthy learning intent in the existing shared understanding pass. Reuse historical observations conservatively, prioritize genuine interests in writer context, and keep operational keywords out of material ranking.
- Require a worthwhile, audience-appropriate takeaway during selection and writing. Skip routine definitions, thin snippets and incidental word matches without introducing another model review stage or excluding introductory learning and adjacent discoveries.

- Select the newest bundled release when marketplace overlay upgrades leave older wheels behind, instead of silently reinstalling the previous version.
- Keep marketplace setup within its selected Skill scope: bootstrap the shared runtime without enrolling other clients or changing shell profiles. Complete the offline setup check as part of installation, with a short usage handoff.
- Shorten the Skill entrypoint to installation, delivery and follow-up essentials. Remove obsolete pipeline instructions and keep detailed commands in references.

## 0.18.3 — release candidate

- Prefer the invoking Codex desktop runtime over an older CLI on PATH, while preserving explicit executable settings and normal CLI fallback. Do not change the model, account or agent family.
- Recognize model availability and CLI compatibility failures, including errors emitted only in terminal JSON events. Keep private upstream output out of user-facing diagnostics.
- Localize incomplete todo preparation and show its analysis failure when available. Empty deliveries no longer claim that existing cards can be viewed.

## 0.18.2 — release candidate

- Produce domain-specific public search queries in the existing session understanding pass, retaining the domain while balancing broad coverage with optional focused queries and diverse interest sampling. Reuse prior analysis and support incremental new interests without another model stage.
- Track actual discovery provenance through deduplication, enrichment, publication and delivery. Limit RSS-only content to at most one in any ten content deliveries across batches and agents; artifacts and todos remain independent. Bound subscription sampling so missing search supply is not replaced by RSS.

- Reduce the default RSS catalog from 82 sources to 35 curated publishers across science, culture, data, design and engineering. Retired subscriptions no longer enter the candidate pool through old RSS caches; their sites remain searchable.
- Include session-discovered feeds only after an explicit source enable action, preserving existing explicit subscriptions without silently expanding the default catalog.

## 0.18.1 — release candidate

- Report missing TraeX before background session analysis, with localized installation and login guidance in the invoking chat. Keep cached delivery available without prerequisite checks.

## 0.17.4 — release candidate

- Wait for real cold-start recommendations in chat display mode by default. Enabled presets and old preset receipts cannot end that wait; normal wave limits continue after the retry cooldown.
- Deliver the requested batch immediately when ready and append a localized invitation to reply with a card number. Keep terminal errors, cancellation and the wait deadline explicit.

## 0.17.3 — release candidate

- Give installation assistants a short, localized Codex usage handoff after success, including how to invoke Tide and request another batch. Keep normal recommendation replies unchanged.

## 0.17.2 — release candidate

- Normalize interest matching across existing Chinese/English keyword aliases and remove the automatic relevance bonus for technical feeds.
- Spread material sampling across publishers, accounting for recent stock and concurrent reservations. Spread ready cards across publishers within preference tiers without withholding eligible recommendations.
- Keep selection local: no extra model calls, new configuration or source blacklist.

## 0.17.1 — release candidate

- Keep uv cache and managed Python inside Tide's installation directory during bootstrap and updates. Do not depend on access to a shared user uv cache or change its permissions.
- Clarify normal client approval handling when an execution sandbox denies installation access.

## 0.17.0 — release candidate

- Add unified shell and PowerShell bootstraps that prepare Python with uv and install CLI, Web and client Skills together.
- Add `tide update` with remembered package sources, staged environment checks, rollback on activation failure, and backups of managed legacy entrypoints. Keep user settings, sessions and recommendation data unchanged.
- Ship a ready-to-install bundle and Skill instructions in the wheel. Shared Skills use the same runtime as CLI and Web; retain standalone Skill exports as an optional offline route.

## 0.16.3 — release candidate

- Reorganize the desktop recommendation overview into a compact status line and a single data workspace with category navigation, dataset index and readable records.
- Remove duplicate progress cards, activity banners and storage-wrapper breadcrumbs from the default view. Keep complete run details in Background jobs.
- Group dataset descriptions, raw structure and runtime datasets behind explicit controls; retain search, pagination, evidence and all saved data. Active work no longer inherits a stale failure banner from a previous run.

## 0.16.2 — release candidate

- Raise the default and standard-profile refill target to 96; accept larger positive targets without a fixed count ceiling. Preserve existing saved targets on upgrade.
- Treat the refill target as a replenishment threshold, not an inventory cap. Interest refresh retains valid surplus cards instead of expiring older recommendations.
- Remove publication pruning at 300 cards so undisplayed recommendations are not silently deleted; retain bounded per-job work and show the refill target explicitly in the UI.

## 0.16.1 — release candidate

- Replenish below the configured stock target from delivery and automatic checks; reserve interest-only refresh for full inventory. Shortages bypass the periodic interest-check cadence while retaining single-flight jobs, retry cooldowns and budgets.
- Continue replenishing when cards are consumed during an interest refresh. Report completed replenishment, unchanged interests, updated recommendations and interrupted attempts separately.
- Persist explicit stop reasons and retry metadata in run history; show consistent Chinese and English results, and label ambiguous historical stop reasons without inventing a cause.

## 0.16.0 — release candidate

- Reuse persisted interests and needs across sourcing, generation and task reconciliation; generate interest-led recommendations without session pairing or compulsory rationale.
- Extract interests and actual task states together using message IDs, resolve evidence locally, reuse unchanged analysis and defer failed chunks without blocking other work.
- Refresh new interests in the background even with sufficient inventory; unchanged interests require no new writer call.
- Remove the hard session/exploration delivery quota, advance beyond empty material samples and report bounded-run stops without claiming global exhaustion.
- Expose reusable interests and needs in the desktop data browser, clarify historical quota records and preserve all technical data.

## 0.15.0 — release candidate

- Use one bounded select-and-write model call per knowledge/artifact shard, shared by Web and CLI; remove online screening, pairing, mandatory rationale and independent post-generation reviews.
- Persist material sampling, in-flight reservations and explicit rejection decisions; keep unused material available and release failed attempts.
- Bound combined session evidence and preserve completed stock as inferred background grows between waves. Apply explicit recommendation preferences before generation.
- Keep incremental Todo extraction, exact evidence validation, task reconciliation and preference suppression without changing task completion state.
- Remove project/work review cards, operation-summary extraction and frontend controls; migrate old settings locally while preserving original sessions.
- Simplify pipeline inspection and card details, retain local quotation/task/deduplication checks, and update English interface copy and contributor documentation.

## 0.14.6 — release candidate

- Fix a long-input Codex transport deadlock when CLI startup exceeds the first output poll: supply UTF-8 input through a private temporary file instead of abandoning partially written stdin pipes.
- Preserve full prompt bytes, evidence, model settings, cancellation and existing deadlines; close output pipes on success and failure and remove temporary input after completion.
- Add real subprocess regressions for delayed input consumption, Unicode/newline integrity, timeouts, cancellation and cleanup.

## 0.14.5 — release candidate

- Replace separate early/review executors and per-round writing pools with one bounded candidate queue.
- Refill vacant writer slots as candidates finish, including while slower siblings and new source screening are still running.
- Reserve in-flight articles, direction shares and topic allowances; retain accepted-title dependencies for distinct follow-up questions.
- Remove the first-round hold branch and unused synchronous refill path; expose dispatch diagnostics instead of writing-round timings.
- Preserve model, evidence, publication gates, request budgets and user-facing configuration.

## 0.14.4 — release candidate

- Stream checked public-source chunks into first-batch writing without waiting for slower screening siblings or retries.
- Notice incremental search/screening results while their parent task is still running.
- Use smaller first-batch screening calls with unchanged source selection, per-article evidence, quality checks, model and user settings.
- Keep unfinished initial screening within the existing batch deadline instead of starting overlapping cold waves.

## 0.14.3 — release candidate

- Remove the legacy setup-state condition from automatic generation and background observation.
- Discover sourced public knowledge when no usable sessions exist, with no extra setup; restore personalized balance when sessions become available.
- Preserve automatic language on delivery retries even when background session analysis changes language detection.
- Include contributor tools, tests, sample fixtures and linked documentation in source distributions; verify extracted source archives and independently rebuilt sdists.
- Align Skill workflow limits with runtime defaults and localize API authentication/limit errors.
- Audit reachable Git history with exact exclusions for deliberately invalid redaction-test credentials.

## 0.14.2 — release candidate

- Use English for repository documentation, comments, Skill metadata and runtime diagnostics.
- Retain Chinese interface copy, multilingual evidence handling and persisted compatibility identifiers.
- Localize dynamic diagnostics with whole-message templates, preserving unknown text and interpolated values.
- Keep bounded recovery compatible with English and legacy diagnostics; add a contributor-language release check.

## 0.14.1 — release candidate

- Start discovery directly, without a first-use settings redirect or consent checkbox.
- Collapse advanced settings; retain existing default stock and request budgets.
- Add one-command isolated sample generation, portable Skill/source archives and checksums.
- Extend release evaluation across generation, preferences, todos and repeated delivery.
- Accept schema-required `task: null` on knowledge cards instead of rejecting valid model output.

## 0.14.0 — release candidate

- Add MIT licensing, contributor/security documentation, bilingual quickstarts,
  a cross-platform CI matrix, and isolated wheel/Skill acceptance checks.
- Bound ordinary background-supply handovers; retain longer waits for explicit
  stock jobs. Derive expired-job tests from the runtime deadline.
- Ship a consistent public query vocabulary instead of using a system dictionary.
- Add offline readiness checks, an explicit one-request model probe, sanitized
  support exports, and actionable recovery guidance in CLI and Dashboard.
- Inherit the Codex-configured model for new installations; retain existing model
  choices. Expose optional API reasoning and output-length parameters.
- Add light generation budgets, a cross-process model ceiling, per-job call limits,
  ordinary Codex usage accounting, and optional first-ready delivery.
- Avoid rewriting unchanged job state during polling and reuse parsed ledgers
  while preserving cross-process invalidation and durable delivery receipts.
- Use UTF-8 for model transport, read-only Windows process liveness, heartbeat
  recovery, custom client roots and drive-aware Cursor path recovery.
- Use production quality/publication/delivery in isolated model evaluations;
  add authored holdout excerpts and repeatable reports. Hide prototype navigation
  outside explicit demo mode and explain data use before first Web setup.

Earlier development notes describe historical versions and are excluded from
portable release archives. Use the current README and compatibility documentation.
