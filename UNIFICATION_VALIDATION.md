# Unified release validation · 0.8.0

Validated on 2026-10-19, Python 3.10 / macOS. This release unifies one local data directory across Skill, CLI and Web; it does not provide multi-machine synchronization.

## Automated checks

- Baseline: 399 tests. Final: **416 tests passed**, 22.884 seconds, using an isolated `TIDE_DATA_DIR` and `TMPDIR=/tmp`.
- Coverage includes cross-process configuration merge and revision conflicts, malformed-file preservation, reversible legacy import, shared HTTP/CLI delivery and feedback, request-id replay, type-specific inventories, shared generation budgets, version-bound todo translations, review handoff/seen state, bounded progressive knowledge publication, detached completion and recovery.
- JavaScript syntax checks for Dashboard, setup and recommendation UI; `git diff --check` passed.
- Standalone install outside the checkout: 49 files, integrity check, doctor and real cached-card replay passed. Managed local Skill updated with a preserved backup; integrity check and doctor passed.

## Browser journey

Using a separate private test data directory:

1. Dashboard changed default count from five to three; CLI immediately read three.
2. Web requested the next batch and delivered three cards under one receipt. Refresh kept the same receipt and delivered count.
3. Artifact details displayed deliverable, steps, continuation link and feedback controls.
4. CLI changed the count while Dashboard held an older form; saving returned a visible conflict. Reload showed the latest value.
5. Empty permitted inputs failed without replacing already delivered cards. Final Dashboard reload produced no browser console errors.

Synthetic UI fixtures were used only for deterministic interaction checks. Real generation was checked separately; no card task or continuation link was executed.

## Real generation and cached delivery

- Real cached public excerpts, English astronomy constraints: two valid knowledge cards.
- Real public excerpts, artifact-only request: two cards, including an original nebula wallpaper and an editable musical starfield with image/audio export.
- Actual prior session excerpts plus real public excerpts: eleven validated cards, including two with session evidence. Session analysis hit a 240.5-second timeout and fell back to available raw evidence; later refill waves were explicitly stopped after the sample was obtained. This is not a claim of completing the full 48-card target.
- Full knowledge pipeline, bounded target of two: content screening plus two parallel card calls completed in **46.1 seconds**, with both cards published to the shared inventory and the job marked completed. The run used two existing real source excerpts; it was not a broad fresh-news crawl.
- Repeated CLI cached delivery took **110–132 ms** in the first runs. Installed-runtime replay took **348 / 273 / 109 ms**; all three replies returned the same two cards under one request ID. These measurements include Python process startup but exclude the host assistant's reasoning and rendering.

Private inputs, raw outputs, job ledgers and browser fixtures remain under ignored local validation storage and are not shipped.

## Remaining limits

- Cold start, new constraints, source exhaustion and model/network failures can still leave fewer cards than requested. Background refill reduces waiting; it cannot guarantee zero waiting.
- Shared daily budgets count generation waves and todo refresh attempts, not tokens or money. One wave may make multiple model calls.
- Card state and receipts use a locked atomic JSON ledger. This preserves compatibility and local consistency; very large long-term histories may need a later storage migration.
- Web's old in-process generation methods remain available as library compatibility APIs; normal HTTP generation routes use the common detached job service.
- Recommendation appeal and language quality require ongoing user feedback. The observed samples validate the engineering path, not universal recommendation quality.

## tide rename · 0.8.1

- 418 automated tests passed (22.105 seconds), including new/legacy data-directory precedence and the stable default directory.
- Only `tide` is exported as a console command; the Skill source and installed entry are `tide` / `scripts/tide.py`. The old CLI entry is removed. The prior managed Skill is preserved outside the client's enabled skills directory.
- Existing settings/data directories, record IDs and browser storage keys are retained. Both local API header spellings are accepted for existing browser tabs.
- Fresh isolated Skill installation and integrity checks passed. Installed CLI and Skill doctor both report 0.8.1 and the original data root, when run outside the checkout.
- Installed CLI config and live HTTP config matched exactly. Browser recommendation and Dashboard pages display Tide and load the existing defaults; the Dashboard's pre-existing favicon 404 is unrelated to application behavior.
