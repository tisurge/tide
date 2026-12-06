# Tide

Find worthwhile questions, small tasks and unfinished work in the agent sessions
you permit Tide to read, combined with public material. Skill, CLI and optional
local Web UI share one configuration and ledger. Python 3.10+, standard-library runtime.

[Compatibility](docs/compatibility.md) · [Privacy](SECURITY.md)

## Install and try

**Generation supports Codex CLI and TraeX (`traex`).**
Install and sign in to the selected CLI before generating recommendations.
Tide reuses its login; installing Tide does not install or sign in to either CLI.

Tide reads permitted Codex, Claude Code, Cursor, Trae and TraeX sessions. Trae
desktop collection reads its workspace cache; encrypted history is not included.
Invoke the Skill in Codex to use Codex; invoke it in Trae or TraeX to use TraeX.
The Skill passes this automatically, without changing global settings. Trae
desktop needs a locally installed, signed-in TraeX for background generation. The compatible API option is
experimental. See [client support and limits](docs/compatibility.md#trae-and-traex).

For agents installing Tide: read the installed `SKILL.md`, run its offline runtime
check followed by `warmup` (preparing the first 10 recommendations while background
replenishment continues toward 100), then give a brief usage tip and warmup status in
the user's language: type `/tide` in your current supported agent, select Tide and send;
repeat for another batch, or invoke `$tide`. Do not call `show` during installation.

Download and extract the complete **Tide install bundle** for your platform, then run:

```sh
sh install.sh
```

On Windows, run `powershell -ExecutionPolicy Bypass -File .\install.ps1`.
The same commands work from a complete source checkout. The installer prepares
Python and an isolated environment automatically, installs the `tide` command,
connects the Skill, and warms up the first 10 personalized recommendations while
background replenishment continues toward 100 (pass `--no-warmup` to skip warmup).
With Codex CLI or TraeX already installed and signed in, no manual
Python, pip, virtual environment or additional model configuration is required. Windows remains experimental; see [compatibility](docs/compatibility.md).

Run `tide` to open the local Web UI, or invoke `$tide` in your agent client.
The installer also prints the full launch command, which works immediately even
if the current terminal has not picked up its PATH change. A new terminal can
use `tide` directly. Clients that cache Skill instructions may need a new chat.
Offline verification (`tide doctor --runtime-only` or `sh install.sh --no-warmup`) does not read sessions or call a model.

CLI, Web and installed Skills use **one shared runtime**. Upgrade them together:

```sh
tide update
```

Updates use the saved installation source: a checkout, wheel, package URL or
pip-compatible Git URL. A checkout update installs its current local contents;
it does not pull Git. A versioned wheel or URL stays pinned. To move to a newer
download, run its installer, or `tide update --source /path/to/new.whl`.
Installing again is safe: managed Skills and command launchers are backed up,
a new environment is checked before switching, and existing data is preserved.
An already running Web server or job continues using its old process; restart
that Web server to load the new version. New invocations use the updated runtime.

With a working login for the selected CLI, click **Start discovering** or invoke `$tide`.
Tide defaults to `gpt-6-luna` for Codex work; TraeX inherits its CLI model. If no usable sessions are found, it discovers
sourced public topics without inventing personal interests. No first-run
checklist or budget configuration is required. Experimental API access and tuning are under
**Advanced settings**.

The public internet release endpoint and PyPI publication are not configured yet. Use a
complete provided release bundle or checkout; do not `pip install tide`.
See [installation details](docs/installation.md) for alternative clients,
offline packages, developer installs and recovery, and [validation results](docs/release-validation.md)
for what has actually been tested.

## Data and budgets

Cached delivery does not scan sessions or invoke models. Inventory below the
configured target (100 by default) starts detached replenishment, which can continue
after closing the Web UI. When background replenishment is active, `/tide` deliveries
also display the remaining unread reserve and background refresh status. The running Web service checks for shortages every minute;
delivery also queues replenishment immediately. Failed attempts retain saved cards
and wait before retrying on a later check or invocation. Background refresh
checks new interests when stock is full; unchanged interests do not trigger
new writing. The target is not a storage cap: valid surplus cards remain available,
and new interests can add recommendations above it. Existing configured targets
are preserved on upgrade. Generation sends permitted
conversation excerpts to the selected model service. Public search receives filtered
queries. SSH sources are off by default. See [SECURITY.md](SECURITY.md).

Default subscriptions supplement interest-led search with 19 Chinese or 21 English
AI and technology publications, selected using the recommendation language.
The running Web service checks for daily updates. Background refill also refreshes
due sources. A slow publisher retries independently while other results are available. At most three of
any ten content recommendations come only from subscriptions. Projects and todos
are independent of this limit, and changing agents does not reset it. A real
search hit remains search-sourced even when its publisher also has a subscription.
Complete public queries are produced in the existing session understanding pass;
new interests update incrementally without another model stage. Mentioning a
website does not automatically subscribe to it; explicit personal subscriptions
are preserved. Sites outside the subscription catalog remain searchable.

```sh
tide config set defaults.history off
tide config set external false
tide config set defaults.language en
tide preferences add --effect less --text politics
tide jobs
tide cancel-job JOB_ID
tide diagnostics
```

Default storage is `~/.local/share/tide`; override it with `TIDE_DATA_DIR` or the
top-level `--data-dir`. Cache clearing never deletes original client sessions.

`profile light` sets a 5-card target, 2 waves and 40 model requests per job,
and 4 batches per UTC day. `profile standard` sets 100 cards, 24 waves and 300
requests per job, with no daily batch cap. These commands change only budgets
and never start generation. Both enforce per-call timeouts, bounded continuations,
and a shared 12-request process ceiling per OS user (with no total job-age deadline).
Requests for larger batches raise the stock target to at least the requested count. Budgets can yield fewer or no cards;
source and task validation still apply. Request limits are not hard monetary limits.
Unavailable upstream token usage remains unknown.

For API mode, first set a model, then change provider:

```sh
tide config set model YOUR_MODEL
tide config set provider api
tide config set baseUrl https://your-provider.example/v1
```

Provide the key through `TIDE_API_KEY` in the launching environment. Configure
`apiReasoningEffort`, `apiTokenParameter` (`max_completion_tokens`, `max_tokens`,
`omit`), `apiMaxTokens`, and `structuredOutput` for the service's capabilities.
API mode supports generation, RSS and keyless source APIs; model web search
requires Codex or TraeX mode. Never put keys in issues, settings or diagnostic attachments.

This release is checked on macOS with Python 3.10/3.13 and a Linux container with
Python 3.13. Windows remains experimental and has not been run on a Windows host.
[Compatibility and troubleshooting](docs/compatibility.md).

## Update and contribute

Use `tide update` to upgrade the shared CLI, Web runtime and managed Skills together.
For explicitly exported standalone Skill snapshots, see the
[standalone update instructions](docs/installation.md#standalone-skill-export).
Do not copy only SKILL.md.

[Contributing](CONTRIBUTING.md) · [Architecture](docs/architecture.md) ·
[Evaluations](evals/README.md) · [Changelog](CHANGELOG.md) · [MIT License](LICENSE)
