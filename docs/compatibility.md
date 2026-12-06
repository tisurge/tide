# Compatibility and recovery

**Generation supports Codex CLI and TraeX (`traex`).**
Install and sign in to the selected CLI before generating recommendations.
Tide reuses its login; installing Tide does not install or sign in to either CLI.

The compatible Chat Completions API path is experimental and does not supply
the CLI web-search stage. Loading the Skill in another
client or reading its sessions does not imply support for that client's models.

The supported runtime contract is Python 3.10+ and a local writable data directory.
The 0.15.0 local release checks cover macOS with Python 3.10/3.13 and a Linux
container with Python 3.13. Windows support remains experimental: its code paths
have unit coverage, but this release has not been executed on Windows. See
[actual validation results](release-validation.md). Hosted CI is deferred.
Windows shared drives and concurrent multi-user access are outside the storage contract.

| Capability | Codex CLI / TraeX | Experimental Chat Completions API | No provider |
| --- | --- | --- | --- |
| Cached delivery, history, feedback | Yes | Yes | Yes |
| Model-backed generation/verification | Requires model access | Requires configured model/key/parameters | No |
| RSS and keyless public APIs | Yes | Yes | Fetching only |
| Model web search | Requires live search and tool-result events | Unavailable | Unavailable |
| Local session collection | Configured sources | Configured sources | Read-only inspection |
| SSH sources | Optional OpenSSH; POSIX remote and Python 3.8+ | Same | Read-only inspection |

## Codex

The tested CLI baseline is **0.162.1**. Readiness checks inspect `exec --help` for
`--ignore-user-config`, `--ignore-rules`, `--ephemeral`, `--output-schema`,
`--output-last-message`, `--sandbox`, `--disable`, and `--json`. Older releases are
not promised; version numbers alone are insufficient. Live `doctor --connect`
verifies a minimal actual structured response, not web search access.

New settings leave model names blank. When `model` is blank, Tide queries the CLI
`app-server` `model/list` catalog once per backend, verifies a lightweight
current-generation model with a minimal structured probe, and caches the result in
`auto-models.json` (re-selecting once if an auto-selected model is later retired
upstream). If catalog discovery, ranking, or probing fails at any point, Codex
falls back to `gpt-6-luna` for search, session understanding, generation and
editorial review. It does not inherit the host Codex session model;
tools/hooks/rules also remain isolated. Custom Codex providers/profiles are not
imported; use explicit Tide API settings. Explicit Tide `model` choices always win
and are never overwritten or silently substituted. Search uses its explicit
`searchModel` or the resolved generation model.

## Trae and TraeX

TraeX is the `traex` CLI, not the desktop editor's `trae` launcher. Tide detects
`traex` on PATH. Set
`traexExecutable` to select a particular installation. The tested local TraeX
baseline is **0.214.1**. Earlier builds are not promised to implement the same
structured-output and raw-search protocol.

TraeX supports the same generation, verification, session understanding, todos,
cached delivery, feedback and detached refill pipeline. When `model` is blank,
Tide uses the same verified lightweight catalog selection stored per backend in
`auto-models.json`; if dynamic selection fails, it falls back to the top-level
`model` in `$TRAE_HOME/traecli.toml` (or the CLI account default). Model access
still depends on the CLI account. Search uses a private ephemeral stdio app-server with tools
restricted to WebSearch. Tide validates the actual search invocation and original
tool output; assistant-written URLs never substitute for search evidence.
No persistent HTTP service is started. Search incompatibility is reported as a
failure and leaves existing cards intact. `doctor --connect` checks generation,
not search.

Search app-server initializes its SQLite state before creating the ephemeral
thread. Tide supplies a per-search temporary `sqlite_home` at process startup;
login remains in the original CLI directory. Search state is removed after the
process stops, including on failure or cancellation. No native session database
or desktop permission configuration is relocated or changed.

`TRAE_HOME` defaults to `~/.trae` (configuration and Skills). `TRAECLI_HOME`
defaults to `$TRAE_HOME/cli` (login and sessions). Session titles are read from
`session_index.jsonl`; user/assistant JSONL messages share Codex's filtering and
scope rules. Internal Tide generation sessions are excluded. Local and selected
SSH sources use the same parsers.

Trae desktop caches live in `User/workspaceStorage/*/state.vscdb` under its user
data directory. Tide reads only conversation mementos, not credentials, tool
records or reasoning. macOS, Windows and Linux paths are detected; set
`TRAE_USER_DATA_DIR` for a custom installation. This is **partial history**:
newer encrypted `ModularData` databases are not decoded. The UI shows this limit,
including when the app exists but has no readable cache. Missing project paths
are left unknown rather than guessed. Pasted conversations remain available.

## Skill execution

The current Skill host selects execution for this invocation. Codex uses Codex
CLI; Trae (including CN/Solo) and TraeX use TraeX. A Trae desktop installation
alone cannot execute detached jobs: install and sign in to TraeX first. A missing
or incompatible selected CLI fails explicitly, without switching to Codex.
The Skill supplies `--agent codex`, `--agent trae`, or `--agent traex`; the user
does not choose a backend or edit settings. Direct CLI/Web invocations without a
host retain the configured backend. An unidentified host may use that fallback;
a known unsupported host must not pretend to be a supported one.

Host selection does not filter sessions. All enabled sources are read within the
existing project/exclusion rules. Detached jobs retain their invoking host; later
invocations do not change an active job. Shared stock and delivery receipts are
reused across hosts. An already running job remains single-flight; a second host
can consume its results without launching duplicate work. After it finishes,
new jobs use the new caller. A failed backend's cooldown does not block a different
host from retrying. Model names from a different configured backend are not reused.

Follow-ups happen in the current agent chat. The optional Web UI browses data,
feedback and status; it does not choose an agent, launch one, or build terminal
commands. Legacy follow-up endpoints return portable text with an empty URL.

See [Trae and TraeX validation](trae-validation.md) for the tested workflows,
real refill results and remaining platform limits.

## Experimental API

The endpoint is `BASE_URL/chat/completions`. Keys come from an environment variable
(default `TIDE_API_KEY`). HTTPS is required except for localhost. Redirects are
not followed. `apiReasoningEffort=false` omits reasoning_effort;
`apiTokenParameter=max_tokens` supports that field instead of max_completion_tokens;
`omit` sends no length field. `apiMaxTokens` is used when a field is enabled.
`structuredOutput=false` omits response_format. Output must still be a JSON object
and pass local field, citation, task and duplicate validation. Preferences and
editorial requirements are included before generation. These switches do
not make every model suitable for the workload.

## Paths, encoding and process behavior

`CODEX_HOME`, `CLAUDE_CONFIG_DIR`, and `CURSOR_CONFIG_DIR` override local client
roots. Defaults are `.codex`, `.claude`, and `.cursor` under the user's home.
Cursor Windows drive slugs are resolved using their drive, not the current drive.
CLI JSON and model pipes use UTF-8. Detached workers have closed inherited pipes;
shared file locks use fcntl on POSIX and msvcrt on Windows. Windows liveness uses
read-only process handles. Lost heartbeats expire after 90 seconds; existing
published output is retained. A suspended machine can therefore require a retry.

Data defaults to `~/.local/share/tide`. An explicit TIDE_DATA_DIR wins; the legacy
ZHIGENG_DATA_DIR is also recognized. If only the former `~/.local/share/zhigeng`
has settings or a ledger, Tide continues using it. It does not move or delete it.

## Recovery

- `doctor`: offline configuration/storage/import/CLI checks; missing model access
  is reported separately from cache usability. No session scan.
- `doctor --connect`: one quota-consuming model probe without private text.
- `diagnostics`: payload-free support JSON; no paths, usernames, session IDs,
  source URLs, model names, preferences, prompts or raw error bodies.
- Missing CLI/key: configure it, then retry. Existing cache remains readable.
- Parameter incompatibility: change the API capability fields explicitly; no
  silent retries with different semantics.
- Corrupt state/config: preserve it and restore a known-good backup. Do not treat
  damage as empty history. Never delete original agent session directories.
- Budget or source exhaustion: inspect jobs, lower requested count or increase
  an explicit budget. Repeated failures do not authorize broader source access.

Dashboard offers readiness/model checks and a sanitized download using saved
settings. The default Web action works immediately; model tuning and diagnostics stay in Advanced settings. No first-use authorization checkbox is required.

An empty session scope automatically uses the permitted public discovery path. These cards carry public sources, not invented session references. Later background collection restores personalized recommendations when usable sessions appear. Automatic generation follows its existing setting without a separate setup-completion flag. Retrying a request ID preserves its originally detected language; an explicit language change remains a new request.
# Trae desktop background execution

Tide uses the desktop's normal command tool and default shared runtime paths.
The desktop Skill adds `show --keep-alive`: when no new background worker is
started by that invocation (for example when stock is full or an earlier command
already owns the active worker), `show --keep-alive` exits `0` immediately after
printing JSON. When the invocation starts a background worker, JSON is flushed
at first delivery, `TIDE_DELIVERED` tells the host to display it immediately and
leave the command running, and the command watches only its own started jobs and
their bounded continuations. It exits on completion, cancellation or loss of the
worker; it does not launch more model calls. This retains the command lifetime
needed by desktop executors that stop children when a command exits, without
holding warm cached deliveries on foreign jobs.
Codex and TraeX CLI retain the usual detached execution path.
A sandbox marker alone does not establish whether that configuration permits
generation. Actual file, CLI and worker failures are reported by the existing
runtime diagnostics. Tide does not require a separate host-switch tool, edit
permission rules or automatically switch execution backends. Cache-only delivery
and status inspection remain available independently of generation.

TraeX search prefers Auto only when the runtime model catalog advertises it.
When absent or explicitly rejected as unavailable, search retains the configured
or account model and records `modelSelection.fallbackReason`. This is a fixed
model fallback, not Auto execution. An explicit non-Auto `searchModel` wins.
The locally tested stable CLI 0.215.0 did not advertise or accept Auto; availability
can depend on the installed CLI and account. Generation/understanding models are
not changed by this search policy.
