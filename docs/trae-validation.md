# Trae and TraeX validation

## Skill-first revision: 0.18.0

The current implementation binds execution to each Skill invocation: Codex uses
Codex CLI; Trae/CN/Solo and TraeX use TraeX. Session sources, inventory, delivery
receipts, feedback, material caches and validated understanding remain shared.
Web client selection, launch commands and new-chat URLs have been removed.

Validation on macOS with TraeX 0.214.1 and the account-selected Seed-Evolving model:

- Two isolated empty-inventory runs returned five real cards in 297.5 and 286.3
  seconds, including knowledge and artifact recommendations. Inputs were synthetic
  interests; public discovery and model calls were real. Both deliberately kept
  a nonexistent Codex executable in saved settings and invoked `--agent trae`.
  Stock target/wave budgets were bounded in the test directories only.
- A real detached todo run read a synthetic Codex transcript, used TraeX, and
  delivered an actionable todo in about 51 seconds. No suggested task was executed.
  A paused-work fixture correctly stayed waiting; two earlier multi-state attempts
  returned invalid structured output and remained partial. This is evidence of
  supported execution and error preservation, not guaranteed first-attempt quality.
- Live search exposed two protocol variants: native `web_search` and a sequence
  of literal `tools.WebSearch` calls inside one code-mode invocation. Both retain
  original tool output and matching execution IDs. Native search returned 10
  results from three searches; Seed-Evolving's batched format returned 14 from
  three. Description-prefixed records and genuine empty results are handled.
  The final integrated search worker completed three queries and accepted 15
  results in 19.8 seconds. Literal parallel calls and unchanged result-variable
  forwarding are recognized without evaluating JavaScript. Modified results,
  missing outputs and unverified execution are still rejected.
- Cross-host regressions prohibit model calls/session scans while Codex-created
  stock is delivered in TraeX, verify no duplicate exposure, preserve feedback and
  receipt replay, and reuse migrated understanding without another model call.
  A real separate worker process retains its original host after global settings
  change. This process test uses a fixture model transport.
- The actual POSIX registry launcher upgraded an isolated 0.17.4 installation to
  0.18.0, updating Trae and Trae CN Skills together and retaining a user-data
  sentinel. The version bump prevents reuse of an old same-version core.
- A real browser exercised card/task details and the Dashboard. No agent launch
  links, launch-command buttons or handoff-client selector remained; there were
  zero console errors/warnings. Web still exposes the optional direct-CLI backend
  setting; Skill host selection does not write it.

The final full regression run passed **845 tests in 123.0 seconds**. Import-cycle
and repository-language checks also passed.

Fresh distribution checks cover wheel/sdist/source/offline Skill imports, resource
integrity, detached empty-input completion, source language and release-member
secret checks. Windows/Linux runtime behavior and invoking the Skill from inside
Trae's desktop chat UI were not exercised. Desktop session support remains a partial
cache reader, and desktop generation requires a signed-in TraeX CLI. Real local
Skills were not reinstalled during these isolated checks.

## Earlier branch validation (before the Skill-first revision)

The results below describe the preceding implementation, including Web handoffs
that the Skill-first revision intentionally removed.

Development validation on 2026-11-11, based on Tide 0.17.4 plus this worktree,
macOS, Python 3.10/3.12 and TraeX 0.214.1. This is not a release certification or
a promise that every model response will produce an accepted recommendation.

## Implemented and exercised

| Area | Observed result |
| --- | --- |
| Backend | `traex` discovery, explicit executable, default model, structured generation and token accounting work without invoking Codex. Saved backend selection is preserved. |
| Search | Real ephemeral stdio app-server searches returned five original WebSearch results in 53.7 seconds and, after stricter completeness checks, 11.8 seconds. Parsing requires the actual search event, matching call identifier and unmodified tool output. Incomplete evidence and incomplete targeted query groups are rejected. |
| Generation isolation | A structured probe returned `ready=true` in 45.3 seconds. A separate request to invoke a harmless shell command emitted no command/tool execution event. Generation disables task tools and code mode; search permits WebSearch with separate app-server session configuration. Both isolate client resources while reusing the existing login directory. |
| Detached refill | The normal queue launched a worker and returned in 0.07 seconds. The successful job completed in 157.2 seconds, recorded one model request, published one cited knowledge card and exited. A later cache read took 0.006 seconds with session scanning and model generation forbidden by the test. |
| Desktop reader | A real local scan found 212 workspace databases and read 53 cached conversations with 334 text messages, with zero reported read errors. Only 12 conversations had a known local project path. No private titles or excerpts are included in this report. |
| Web | Knowledge, artifact and todo handoffs were exercised for TraeX, Trae and Codex. Edited prompts reach copied commands or draft links; reading level persists; delayed responses cannot overwrite a newer task dialog. Backend, executable, source and handoff preferences survive refresh. |
| Installation | A fresh unified install and `tide update` outside the checkout exercised default discovery for the shared agent directory, Trae, Trae CN and a separate custom TraeX resource home. All four Skill entrypoints passed runtime doctor before and after switching to a new shared environment. User data was preserved and real shell profiles were unchanged. All 127 packaged Python modules and Web assets matched source. A separate 128-file offline Skill export also passed its runtime doctor. No model calls were made by installation checks. |

The first detached attempt exhausted two waves with zero published cards because
the candidates failed citation validation. A later attempt succeeded without
changing the validation rules. The successful run temporarily used a transparent
executable wrapper to retain the actual structured output for inspection; it ran
the real TraeX binary and did not inject or modify the response. The configured
executable was restored afterwards. This demonstrates a completed refill, not a
guarantee of first-attempt success. Generation uses the account's selected model
(`Seed-Evolving` for these live probes).

Browser validation used an isolated ledger with synthetic cards and real local
HTTP endpoints. It inspected handoff payloads and clipboard contents; it did not
launch clients or execute the suggested tasks. The final browser checks reported
zero console errors and warnings. Temporary install resources stayed outside the
checkout; the test installer's temporary shell PATH entry was removed.

## Automated regressions

`python3 scripts/test.py` covers the existing runtime and new client adapters.
The final full run passed 831 tests in 117.4 seconds, including the installation
directory and update regressions. An earlier full run exposed an omitted report
in the source-release documentation allowlist; both source ZIP and sdist lists
now include it, and the four release-bundle regressions passed before the final
full run.
Focused tests include actual child processes for slow stdin consumption,
timeouts, cancellation and output bounds; original-search-output provenance;
SQLite desktop reads, source opt-out, stale snapshot protection and partial
coverage; a remote reader launched as a real subprocess; and shared Web handoff
behavior after switching clients. JavaScript syntax and `git diff --check` are
also checked. SSH transport against a real remote Trae installation was not run.

Real upgrade checks also exposed two existing installer problems, now covered by
regressions: aliases such as macOS `/tmp` and `/private/tmp` must identify the same
installation, and updating a custom installation must keep its registered Skill
directories instead of claiming unrelated default client folders. Unmanaged
Skills continue to be protected.

Trae CN's product directory is `.trae-cn`; it is independent of TraeX's
`TRAE_HOME`. Default discovery now includes existing `.trae` and `.trae-cn`
directories alongside the configured TraeX resource home, without registering
the same destination twice. Installation regressions cover that distinction and
a Trae CN-only home. The real installation smoke used an isolated client home
for directory discovery and the actual package installer and installed commands.

Fresh wheel and sdist builds succeeded. The extracted sdist passed its 270-file
source and relative-documentation-link check, then produced a 128-file offline
Skill whose runtime doctor succeeded outside the checkout. All 127 wheel Python
modules matched source. The release-member audit reported zero high-signal
findings; this check does not cover Git history or every possible secret format.

## Desktop interface investigation

Static inspection of Trae CN 3.4.17 (editor core 1.107.1) found the
`trae-cn://trae.ai-ide/side-chat?query=...` route. Its handler truncates the query
to 2,000 JavaScript string units by default, requests confirmation, and adds text
to the current chat. It does not pass a workspace or request a new chat. Tide
therefore continues to provide the complete copied prompt and workspace path;
it does not use this route as an equivalent of Codex's draft handoff. No desktop
setting was changed to raise the query limit. The desktop `chat` CLI's draft
versus submission behavior was not verified.

The desktop implementation also exposes internal session/message and Markdown
export RPC methods. The inspected client uses Electron's internal Aha IPC; no
working external history API was established. No exported history sample was
available locally. These findings do not extend Tide's implemented cache reader
to the encrypted history. Native UI inspection timed out before interaction, so
neither URI behavior nor export was exercised in the desktop UI.

A later [community report](https://forum.trae.cn/t/topic/183857) identified the
bundled ContextFS CLI as another possible history route. The local installation
contains `modules/ai-agent/bin/ctx-cli`; its help documents read-only `ls` and
`cat` operations. A direct `ls context://history` probe exited with
`CFS_TOKEN environment variable not set`. No history payload or schema was
obtained, so Tide does not claim support for this transport. An authenticated
ContextFS invocation remains necessary to establish its coverage and lifecycle.
Desktop automation was retried and timed out again before any interaction.

## Remaining platform limits

- **Trae desktop history is partial.** Workspace mementos can omit conversations
  and later messages. Encrypted `ModularData` history is not decoded. The UI and
  archived records retain this limitation; analysis does not report full coverage.
  Incomplete histories cannot establish that an open task is still actionable.
- **Trae and TraeX lack a verified equivalent of Codex's draft handoff here.**
  Trae uses a copied prompt and an explicit project path. Its inspected URI has
  the limits described above. TraeX provides a quoted interactive launch command
  and a copied prompt. Codex retains its draft URI.
- Windows command quoting and path selection have automated coverage, but Trae
  and TraeX have not been exercised on Windows or Linux hosts in this change.
  TraeX's experimental raw-event protocol may differ in another CLI version.

See [client compatibility](compatibility.md#trae-and-traex) and
[installation](installation.md). These limits mean desktop support does not yet
match Codex's full-history collection or one-click draft opening.
