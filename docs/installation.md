# Installation and updates

**Generation supports Codex CLI and TraeX (`traex`).**
Install and sign in to the selected CLI before generating recommendations.
Tide reuses its login; installing Tide does not install or sign in to either CLI.

Inside Codex desktop, automatic discovery uses the CLI supplied by the invoking
app (`CODEX_APP_RUNTIME_CLI_PATH`) before PATH. This avoids an older npm CLI
shadowing the current desktop runtime. An explicit `codexExecutable` still wins;
outside desktop, or when its runtime is unavailable, Tide uses PATH. It never
changes the account or silently substitutes a different model or agent.

The bootstrap prepares Tide's runtime, not an account. New settings select TraeX
when `traex` is available and `codex` is absent; existing model settings are kept.
Choose `provider=traex` in the Dashboard or CLI to switch explicitly. The Trae
desktop app is a Skill/session client; it requires TraeX or another configured
backend for automatic refill. Compatible API mode remains experimental.

## Installation assistant handoff

After the Skill files are installed or updated, run its launcher with
`doctor --agent <host-agent> --runtime-only` to verify runtime setup offline,
then run `warmup --agent <host-agent> --localized-status` (adding `--keep-alive`
on Trae desktop) to prepare the initial 10 recommendations while background
replenishment continues toward 100. `warmup` never consumes or marks cards
delivered. Respect an actual host permission denial; do not invent a second
approval step for normal setup.

After a successful install or upgrade, tell the user how to start in their own
language, including the warmup and background refresh status: "Tide is installed;
10 recommendations are ready now and background refresh is continuing toward 100.
In your current agent, type `/tide`, select Tide and send to get recommendations.
Send it again for another batch, or invoke `$tide`."
Keep the final handoff short. Only mention reloading Skills or opening a new chat
if Tide is not listed. Keep runtime paths and Python details out of a successful
handoff. If warmup skipped because the CLI is not signed in yet, note that signing
in enables generation when they run `/tide`.

## Recommended: one installation

Extract `tide-install-VERSION.zip`, then run `sh install.sh` on macOS/Linux or
`powershell -ExecutionPolicy Bypass -File .\install.ps1` on Windows. The bundle
contains a wheel and the bootstraps; a source checkout is not needed. The same
commands work in a complete checkout. Windows has not been tested on a real host.

The bootstrap downloads uv if absent and lets uv provide Python 3.12. The program
is installed in `~/.local/share/tide-install`, separate from user data. It exposes
`~/.local/bin/tide` (`tide.cmd` on Windows) and registers that folder for subsequent
shells if necessary. The full launch command printed at the end works immediately.
No administrator permissions, API key, model setup or consent wizard is added.

uv cache and downloaded Python live under the Tide program directory (`cache/uv`
and `python`), including during `tide update`. A restricted or broken shared uv
cache does not need to be deleted, repaired or made more permissive. If an agent
client's execution sandbox blocks the installation directory itself, approve the
launcher through that client's normal command approval flow when available.
The installer does not bypass sandbox restrictions.

The default Skill is `~/.agents/skills/tide`, or `$CODEX_HOME/skills/tide` when set.
Existing `~/.claude/skills` and `~/.cursor/skills` folders also receive the Skill.
When TraeX is detected, `$TRAE_HOME/skills/tide` (default
`~/.trae/skills/tide`) is also connected to the same runtime. Existing Trae and
Trae CN product directories receive the Skill at `~/.trae/skills/tide` and
`~/.trae-cn/skills/tide`, respectively. Changing `TRAE_HOME` moves the CLI's
resources, not the desktop product directory; `TRAECLI_HOME` does not move
Skills. Unmanaged destinations are never overwritten.
For another client use its documented folder, for example
`sh install.sh --skill-dir /path/to/client/skills/tide`. Explicit destinations
replace automatic detection on first install. Upgrades retain registered
destinations; add another explicitly with `tide update --skill-dir /path/to/client/skills/tide`.
A client may need to reload Skills or open a new chat.

Skill instructions call the installed program. No second runtime is copied into
each Skill, and there is no requirement for a separate Web server. Existing
managed Tide/legacy Skill snapshots and Python console launchers can be migrated;
old directories and launchers are backed up. Unmanaged directories are refused.

## Updates and recovery

Run `tide update`. The saved source is reinstalled into a new environment, checked
offline, and activated for all entrypoints together. Existing configuration,
sessions, cached recommendations and feedback are untouched. Repeated installs
use the same mechanism. A failed installation or activation preserves the previous
working version. Concurrent installers cannot modify the same installation.

The source is explicit, not a guessed public package name:

- A checkout installs the files currently in that checkout; it does not fetch Git.
- A wheel or versioned URL stays on that version. Run a newer bundle's installer,
  or `tide update --source /path/to/new.whl`, to switch versions.
- An HTTPS wheel URL or a pip-compatible Git URL can be remembered for subsequent
  updates. Downloads are refreshed. Only use distribution sources you trust.
- A package index name can be used once the intended package is actually published.
  Tide is not yet published to PyPI; do not guess `pip install tide`.

No public hosting address is embedded yet. The release bundle is installable now;
a public one-line download command must wait for a real release endpoint.

Old environments and `.tide-backup-*` / command backups are retained, including
local edits to Skills. They do not contain copies of conversation history.
Running jobs and Web servers remain on their original process version; restart
the Web server to load the update. New CLI and Skill invocations use the new version.
The installer does not kill jobs or reset user data.

Optional flags: `--root DIR` changes the managed program directory, `--bin-dir DIR`
changes the command directory, and repeatable `--skill-dir DIR` selects client
destinations. These are unnecessary for normal use. `TIDE_INSTALL_ROOT` also
selects a program directory, independently of `TIDE_DATA_DIR`.

## Offline and developer alternatives

The install bundle includes the Tide wheel. Initial bootstrap still needs network
access if uv or the requested Python is absent. For an offline machine, prepare
uv and Python beforehand, then run the bundle's standalone installer with that
Python: `python3 install.py --bundle .`. uv must be available on PATH.

Developers can use `uv tool install .` or a virtual environment and `pip install .`
for a CLI-only package install. That route does not register Skills or a unified
update manifest; the package manager owns its updates. `python3 cli.py` runs the
checkout directly. Normal users should use the bootstrap above.

## Standalone Skill export

For an intentionally independent, self-contained Skill, use
`python3 scripts/install_skill.py` or extract `tide-skill-VERSION.zip` into the
client's Skill directory. This alternative requires Python 3.10+ and retains
its own snapshot. Upgrade it with `scripts/install_skill.py --update`, or migrate
to the unified installer. Do not copy `SKILL.md` alone.
