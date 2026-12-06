# Working with Tide

Tide has a Web UI and a skill with cache-only delivery and detached refill jobs.
No Web server is needed. Automatic refill uses a logged-in Codex CLI, TraeX (`traex`), or the user's
configured compatible API; cached delivery needs neither. Keep instructions portable;
do not embed the author's paths, account, private sessions, or local state.

## When the user asks to install or use the skill

Read `skills/tide/SKILL.md` and the installation section of `README.md`.
The normal installation is `sh install.sh` (Windows: `install.ps1`) from the
complete checkout or extracted install bundle. It prepares Python, installs one
shared CLI/Web runtime, connects client Skills, and warms up the first 10
recommendations while background replenishment continues toward 100 (pass
`--no-warmup` or `TIDE_NO_WARMUP=1` for offline/scripted verification). Use
`tide update` to update all managed entrypoints together; use `--source PATH_OR_URL`
to change sources. Verify `tide --version`, `tide doctor --runtime-only`, and the
installed Skill entrypoint. Do not invoke `show` merely to verify an installation.
For marketplace or assistant-driven installs, run `doctor --agent <host-agent> --runtime-only`
followed by `warmup --agent <host-agent> --localized-status` (adding `--keep-alive`
on Trae desktop) to prepare the initial 10 recommendations without consuming them.
Marketplace bootstrap respects the selected client/scope and does not enroll extra clients.
After a successful install or upgrade, finish with a brief usage tip and warmup/background
refresh status in the user's language: invoke Tide in the current supported agent, select Tide and send; repeat for another batch.
`$tide` also invokes the Skill. Mention reloading only if Tide is not listed.
See the installation guidance at the top of `skills/tide/SKILL.md`.

Installation never changes model settings; `doctor --runtime-only` and `--no-warmup`
never start generation. Do not copy `.local`, `.git`, environments, credentials,
sessions or caches. Keep existing user data and client settings. Unmanaged Skill
directories and unrelated commands must not be overwritten. Managed legacy Skill
snapshots can be migrated, with backups. Only install when the user's request authorizes installation.

`python3 scripts/install_skill.py` remains the standalone/offline Skill export
route for users who explicitly need a self-contained snapshot. It requires
Python 3.10+ and is separate from the recommended unified installation. Its
`--update` preserves a backup; never force-copy over an unmanaged directory.
See `docs/installation.md` for source selection and client directory behavior.

## Development

The source skill lives in `skills/tide/`; runtime implementation lives in
`src/tide/`. The package has `core`, `sessions`, `sources`, `recommendation`,
`feed`, `todos`, `app` and `web` boundaries. Recommendation code is further split
into rules, quality, generation, reading and legacy compatibility.
`app/skill_cli.py` is the JSON command surface. `feed/skill_cache.py` composes
inventory and detached refill services over the shared ledger. Generation lives
in `recommendation/generation/`; session storage is shared with the Web runtime.
Tests live in `tests/`; front-end assets live in `web/static/`. Root CLI files
are source-checkout launchers, not implementation modules.

Warm `show` delivery performs no history scan, network, model call or rewriting.
On a completely empty first run only, automatic language may read a bounded local
session sample before enqueueing, so terminal locale does not override user prose. Low stock starts a detached worker with closed inherited pipes;
never wait for it before displaying existing cards. Refill may call the model only
for generation, never for task execution or recursively invoking this skill.
The current agent executes a task only after the user selects it. No HTTP service
is required. Test real detached completion, not merely a queued job record.

When adding a runtime dependency, update `RUNTIME_MODULES` in
`scripts/install_skill.py` and test a fresh install outside the checkout. The
installer uses an explicit source allowlist so personal helper scripts cannot
accidentally enter distributed skills.

Relevant verification:

```sh
python3 scripts/test.py test_skill test_skill_cache -q
python3 scripts/test.py
python3 scripts/install_skill.py --dest /tmp/tide-smoke/tide
python3 /tmp/tide-smoke/tide/scripts/tide.py doctor
```

Some existing Cursor path-recovery tests depend on temporary-directory depth.
On macOS, use `python3 scripts/test.py` (the runner sets `TMPDIR=/tmp`) for that suite;
report any failure that also reproduces on the base branch separately.

Keep generated skill state in the user's data directory or ignored `.local/`
during development. Never include it in commits or installation resources.
