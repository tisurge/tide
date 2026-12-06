# Commands and data contracts

Entry: `python3 <skill-dir>/scripts/tide.py`. `TIDE` below stands for that entrypoint command. Requires Python 3.10+. Use safely quoted arguments. Never copy personal settings or data into the skill.

## Cached delivery

```sh
TIDE show --format display --localized-status --wait 1200
TIDE show --count 8 --type knowledge --topic astronomy --exclude-topic work --language en
TIDE show --request-id <previous-request-id>
TIDE show --no-refill
TIDE status
TIDE refill
TIDE warmup --min-ready 10
```

Show returns `display`, `choices` and `requestId`. Cached delivery is immediate; empty stock waits up to 20 minutes for the requested real batch. Poll the same process while `TIDE_WAIT` is emitted. Failures and timeouts must remain visible. Use `--min-ready 1` only when the user asks for one card sooner. `--no-refill` disables preparation; presets never satisfy the normal wait. When background replenishment is active during card delivery, `display` includes the unread reserve count and background refresh notice above the follow-up prompt.

Keep the same scope/language filters for show, status and refill. Show defaults to all permitted projects; use `--project` only for an explicit project restriction. The program handles deduplication, receipts, source balance and publication. Do not reimplement those policies in the host agent.

Below the configured target (100 by default), detached workers replenish stock. `warmup` prepares initial stock (10 ready by default, continuing toward 100 in the background) without consuming or marking cards delivered. The target is not an inventory cap. `status` and `jobs` report actual progress, limits and errors. Periodic interest refresh can add recommendations even above target. There is no requirement to start a Web server or manually orchestrate pipeline stages.

`doctor --runtime-only` verifies the installation offline. `doctor` adds local configuration/storage/CLI checks without model calls. `doctor --connect` performs a real model probe without session data. `diagnostics` exports a sanitized support report. Use these for setup or diagnosis, not before each delivery.

## Manual evidence preparation

```sh
TIDE doctor
TIDE doctor --connect
TIDE diagnostics
TIDE profile light
TIDE prepare --project /path/to/project --history project --external cached --limit 12
TIDE prepare --history off --external off --context-file context.json --materials-file materials.json --mode tasks
TIDE status --history off --external off --context-file context.json --materials-file materials.json --count 5
```

history: project|all|off (default project); all requires authorization. Repeat --source Codex, --source 'Claude Code', --source Cursor, --source Trae, --source TraeX to narrow allowed sources. Existing source switches, project exclusions and explicitly configured remote sources still apply.

external: cached|refresh|off (default cached). Refresh may access configured public sources and bounded excerpts with cache/failure fallbacks. Off disables discovery network access, while explicitly supplied material remains usable. mode: auto|learn|tasks. Prepare limit: 1-18, default 12.

Optional context.json:
```json
{"sessions":[{"title":"Current conversation","messages":[{"role":"user","text":"Actual user words establishing the question or interest."}]}]}
```
At most four supplied sessions and 40 user/assistant messages each, then existing bounded excerpt rules. The program assigns IDs such as session-current-0. Supply only needed original words, no tool/reasoning/system messages. Preserve role distinctions.

Optional materials.json:
```json
{"materials":[{"title":"Actual source title","url":"https://example.org/actual-article","source":"Actual author","text":"A contiguous excerpt actually read from the source, not a generated summary.","published":""}]}
```
The example URL is a format illustration, never evidence. At most 20 sources with title/url/source/text; unknown dates stay empty. Use the web IDs returned by prepare. Input files are limited to 256 KiB. Import checks structure and quote consistency, not truth or complete-page coverage.

Prepare returns id, sessions, materials, past, warnings, limit and mode; it stores an evidence snapshot and retains recent batches. New material requires new preparation, not invented sources during publication.

## Candidate publication

```sh
TIDE publish --batch batch-... --input candidates.json
```

Publication validates candidates locally against the prepared evidence, structure, task rules and duplicates. Explicit preference processing may use the configured model. This command saves cards; it never executes a proposed task.

Publicly sourced knowledge cards call the model for a separate source-support check, at most eight per call. A quotation must both exist and support the actual factual introduction. An unrelated citation, unsupported number or missing judgment prevents publication; model memory and user questions cannot replace source evidence. Context-only knowledge cards add no source-support call.

```json
{"candidates":[{"title":"One specific finding","hook":"A concrete introduction in two or three short sentences.","direction":"继续深挖","category":"A specific subject","value":0.8,"references":[{"session_id":"session-current-0","quote":"Exact contiguous evidence from the prepared session."}],"externalReferences":[]}]}
```
Direction values are persisted compatibility identifiers: 继续深挖 is for session-grounded deep dives or hands-on projects; 连接新发现 is for public technical reading, research, open-source repositories, AI products and interest-led discoveries. External references use web_id and a contiguous 10-180-character quote. URLs are filled from supplied materials, never invented. Do not populate readerProfile or Web reading plans manually.

Artifacts add task:
```json
{"purpose":"useful","format":"app","materials":"sample","deliverable":"A substantive modular app, workbench, simulator or playable system to use, extend or play.","curiosity":"Specific engineering utility, architectural depth, or replayable creative challenge.","firstStep":"An action the assistant can start with available inputs.","steps":["Design the core engine/state module and fixtures.","Build the interactive UI or CLI workbench.","Add edge-case handling, persistence or comparison views.","Run automated verification and deliver the runnable project."],"doneWhen":"An observable end-to-end completion and verification condition."}
```
purpose: fun|useful. format: app|tool|webpage|replay|report|skill|script|other. materials: sample (explicitly synthetic or workspace fixtures), public (supplied sources suffice), context (supplied conversation suffices, not access to mentioned files/accounts). Each descriptive field <=180 characters (<=360 for English); 2-6 steps <=200 each (<=360 for English). Artifact history evidence must come from actual user messages, not assistant suggestions or prepared openings.

Obey prepare.taskRules: value and architectural depth before format, calibrate scope to a substantive medium-sized multi-module project (reject trivial single-formula calculators, slider widgets, and 1-file textbook physics/math animations), no artifact quota, industry-specific tools need actual user needs, general-interest builds must appeal without specialist knowledge. Synthetic inputs, interactivity and testability alone are not value. Never claim recurrence without evidence.

Publish returns cards and rejections; accepted cards become unseen inventory, not delivery. Empty output must be reported honestly. It checks evidence, structure, preferences and deduplication, not all facts or feasibility. Repeating a successful batch returns its prior result. Use a new prepare for additional ideas.

## Selection, execution and feedback

```sh
TIDE list --limit 5
TIDE list --later
TIDE get idea-...
TIDE start idea-...
TIDE feedback idea-... later
TIDE feedback idea-... resume
TIDE feedback idea-... enjoyed
```
Start returns card/workspace/status=ready and creates tasks/<card-id>/ for ordinary artifacts. It does not execute or finish work. Explain knowledge in the current chat; implement artifacts only within user authorization. Todos continue in their original project.

Feedback: liked=saved, dismissed=explicit disinterest, known=already familiar, later=deferred, resume=remove deferral, clear=clear rating. tried records trying; fun uses enjoyed/disappointed; useful uses adopted/needsWork. Deferral is stored separately from outcomes. Explicit selections via get/start add idempotent weak feedback. Substantive ordinary-card follow-ups may use engaged; at least five substantive follow-ups may use deep. Never count automatic openings or assistant/tool activity.

## Session todos

```sh
TIDE todos --project /path/to/project
TIDE todos --project /path/to/project --refresh
TIDE todos --project /path/to/project --closed
TIDE get todo-...
TIDE start todo-...
TIDE feedback todo-... done
TIDE feedback todo-... cancel
TIDE feedback todo-... started
TIDE feedback todo-... later --until 2026-12-01T09:00:00+08:00
TIDE feedback todo-... resume
```
Todos returns items/refresh/coverage from local state; --refresh starts a detached check. Supports history/source filters and checks that stored scope remains authorized for get/start/feedback.

For a selected todo, inspect its returned original project and current state before continuing. Use `done`, `cancel`, `started`, `later` or `resume` only for the corresponding user intent. `--until` requires a timezone-bearing ISO8601 date; later defaults to one day. Refresh schedules analysis, not task execution or completion.

## Shared configuration and language

Skill, CLI and Dashboard share settings.json. Default root is ~/.local/share/tide; TIDE_DATA_DIR overrides it. Skill --settings-dir explicitly chooses the root; its legacy --data-dir chooses the ledger directory. Top-level tide --data-dir chooses the unified root.

```sh
TIDE config get
TIDE config set defaults.count 5
TIDE config set defaults.types '["knowledge","artifact","todo"]'
TIDE config set defaults.topics '["natural science"]'
TIDE config set defaults.language en
TIDE show --count 8 --type knowledge --topic astronomy --language en --format display
```
For Codex, blank `model` selects and caches a verified lightweight catalog model in `auto-models.json`, falling back to `gpt-6-luna` for understanding, generation and quality review. Blank `searchModel` uses the same model. The host Codex model is not inherited; explicit Tide model names are preserved. API providers require an explicit model. Compatible Chat Completions endpoints can set `apiReasoningEffort false`, `structuredOutput false`, and `apiTokenParameter max_tokens` or `omit`; local result validation always remains enabled. `apiMaxTokens` controls the configured output ceiling.

Writes merge under a process lock with incrementing revision. --revision N prevents overwriting newer edits. One-time filters never modify defaults. Count does not partition stock; types filter it; topics, exclusions, language and explicit inputs constrain eligible inventory. Never fill with nonmatching cards.

Review cards revisit agent decisions/changes, not unfinished todos. Localized/topic-filtered todos retain original identity, state and project; display versions are generated in background. Closed todos cannot be revived by stale receipts.

Language defaults: auto|zh-CN|en; --language overrides once. Pass only short original user prose via --user-message in the same show call. Never infer nationality/expertise from language or scan history solely for language. Explicit saved language wins over automatic evidence. Existing source quotations stay original. Missing target-language inventory is generated in background, never translated on the serving path. Return display verbatim. --localized-status lets chat hosts render empty-result explanations in the recommendation language; normal terminal status stays English. Skill instructions, prompts and CLI chrome use English; Web chrome and recommendation content follow the user's selected language.

## Jobs, preferences and cache clearing

jobs --limit 100 inspects running/history jobs (up to 500 archived records) without scanning, delivering or generating. cancel-job <id> requires a request to stop that job; stopping foreground waiting is distinct. Already-published cards remain; future automatic refill is not disabled. In-flight API calls may still take time to return. Never describe cancellation as completion.

preferences list reads shared choices. preferences add --effect prefer|less|exclude --text <condition> persists explicit feedback; preferences remove --text <exact-text> removes it. Less means lower ranking, not exclusion. One-time constraints belong to show. Background preference checks may temporarily make stock unavailable; checks never run on cached serving. Manual publish with preferences also validates independently.

Preview the requested cleanup with `cache clear --all --dry-run` (or `cache status`). Groups are `recommendations`, `sessions`, `sources` and `runs`; use `--only <groups>` for partial cleanup. Clear the authorized scope with `cache clear --all --yes` or the same `--only` selection. Ask only if the desired destructive scope has not been authorized.

Clearing permanently removes the selected Tide data without a new backup and stops Tide jobs. It preserves original Agent sessions, projects, configuration and generated work. Verify through the result/status, never show/refill: that would restart preparation.

Skill hosts pass `--agent codex`, `--agent trae`, or `--agent traex` on show/refill/todo refresh/doctor. This is per invocation, not a saved provider switch. Trae and TraeX use the TraeX backend; optional `traexExecutable` selects its binary. Blank model names select and cache a verified lightweight catalog model in `auto-models.json`, falling back to `$TRAE_HOME/traecli.toml`. Calls without host context use the saved provider. Trae desktop history is a partial workspace cache, not its complete encrypted history.
