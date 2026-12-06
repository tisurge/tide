# Unified Tide implementation

Goal: one configuration and application service behind Skill, CLI and Web, with a real Dashboard, shared delivery/history/feedback and persistent background generation. Preserve existing Web review/handoff/source statistics and Skill artifacts/todos. No model, scan or network on cached delivery.

## Baseline

- Branch: feat/tide-skill; starting HEAD 299a230.
- Existing uncommitted session-context work is preserved. Private baseline patch and copies: `.local/unification/`.
- Baseline full suite: 399 tests passed (TMPDIR=/tmp).
- This is a local-machine unification; no multi-machine synchronization or public server exposure.

## Work sequence and completion gates

1. Shared configuration: fresh reads, cross-process merge/lock, revisions/conflicts, nested defaults, CLI and HTTP access. Test concurrent edits, legacy migration and corrupted files.
2. Canonical request and application service: count/types/topics/exclusions/language/history/project; overrides never persist; cross-format request idempotency. Apply constraints to background generation as well as delivery.
3. Shared durable recommendation storage: transactions, idempotent/recoverable imports of old Skill and Web records; preserve IDs, ratings, review/handoff metadata; distinguish generated/delivered/opened/completed. Do not infer reads from old generation exposures.
4. Shared durable jobs and generation integration: preserve context analysis, external sources/search/selection, artifacts and project reviews; deduplicate jobs, enforce shared budgets, allow detached completion and restart recovery.
5. Web/Dashboard: same service, explicit next-batch delivery and receipt restore, shared feedback, settings/source/privacy/status panels; remove fake subscription controls from real paths; retain existing useful Web functions.
6. Validation and delivery: complete regression, real source/model samples, HTTP/CLI/Skill cross-channel journeys, browser checks, fresh standalone install, managed skill update, documentation, commit and push.

## Completion

All six stages are implemented and validated. The managed Skill is updated to 0.8.0 with a sibling backup. The final regression suite passes 416 tests. See [UNIFICATION_VALIDATION.md](UNIFICATION_VALIDATION.md) for release checks and limits.

## Important compatibility details

- `mode` in old Web settings means exploration strategy; old Skill `mode` means content kind. Keep explicit mapping.
- Default count remains five. Default types: knowledge/artifact/todo; explicit review must retain Web agent-work review semantics rather than masquerading as todo.
- `settings.json` remains authoritative configuration. Recommendation state uses the shared locked JSON ledger; source/context caches remain specialized stores.
- Saved defaults and invocation overrides are separate. Query constraints do not authorize a broader session scope.
- Explicit unsupported or unmet constraints must not return unrelated cached cards.
- Browser refresh and Dashboard reads must not consume a new batch. Retried receipts must not revive closed/stale todos.
- Legacy read APIs and Skill `--format json` remain compatible; `--format display` stays the fast host path.
- Installed runtime allowlist must include all new modules and referenced documents. Private validation data must never be committed.

### Integration checkpoint

- Shared storage uses the existing process-locked, atomically replaced JSON ledger rather than introducing SQLite for card state. Web metadata is in the same transaction; the existing session understanding SQLite archive remains separate. This avoids dual authority and lets installed workers continue to use the ledger format.
- Added recoverable one-time Web import and backups, Web compatibility facade, common HTTP feed endpoints, real dashboard defaults/source switches/status/history/actions, explicit next-batch delivery, shared feedback and todo/task handoff.
- Type-specific inventory and job identities, shared budget reservations, background todo language/topic projections, review worker adapter and durable receipts added. Public source selection now affects shared discovery and cache scope.
- Legacy Web in-process generation routes now submit to common detached refill; old generation methods remain library compatibility APIs. Imported context has its own cache/receipt identity.
- The full knowledge pipeline is adapted through `rich_generation.py`: profiles, public/keyword search, content screening, pairing and progressive publication remain available. Artifacts, explicit topic constraints, todos and reviews retain their dedicated rules.
- Source preferences and source statistics use shared settings/storage; mutable profile and selection caches use process locks. Disabled session sources and excluded projects are filtered before context archival.
- Browser checks cover saved defaults, revision conflicts, next-batch delivery, refresh idempotency and task details. Real model runs cover English knowledge, artifacts and session-backed recommendations. Fresh standalone and managed installation checks pass.
