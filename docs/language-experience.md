# Chinese and English in Tide

Tide 0.9 supports `auto`, `zh-CN` and `en` across the Skill, CLI and local Web UI. New installations use `auto`. Existing saved Chinese or English preferences remain explicit and are not overwritten.

```sh
tide config set defaults.language auto
tide config set defaults.language en
tide config set defaults.language zh-CN
tide show --language en --count 5 --format display
tide show --user-message 'Show me something interesting to make.' --format display
```

The language selector on either web page edits the same `defaults.language` in `settings.json`. A CLI request's `--language` overrides it only for that request. The standalone Skill uses the same commands and data root. Language does not grant access to additional sessions or enable public sources.

## Resolution

1. A concrete language on this request wins.
2. Otherwise a concrete saved preference wins.
3. Under `auto`, use the current original user message if recognizable, then the host's language hint when the request includes chat context.
4. Use the stable language inferred from previous user messages, then any language hint supplied by the host.
5. Delivery, warmup and refill remember the resolved chat hint for the same host and project. A later command without a stronger signal reuses that hint.
6. Otherwise use the browser locale for HTTP requests, or `LC_ALL` / `LC_MESSAGES` / `LANG` for CLI requests. Unknown locales fall back to English.

Explicit `--language auto` bypasses a saved concrete preference for that request only. Both Chinese variants such as `zh-TW` and `zh-HK` currently resolve to simplified Chinese; regional variants are not separate supported output languages.

Detection is local and deterministic, not another model call. It ignores assistant messages, code fences, inline code, quoted blocks, URLs, document wrappers, common log/code lines and generated Tide openings. Mixed Chinese prose with English technical terms can still count as Chinese. Short or ambiguous messages produce no vote. This is a conservative heuristic, not proof of a person's identity or native language; unmarked pasted prose can still be mistaken for original writing. Explicit selection is always available.

The most recent 12 distinct votes need at least three agreeing messages and 75% agreement to establish a stable preference. Switching an established preference also requires the last four votes to agree with the new language. Repeated messages do not accumulate votes. Summaries retain at most 48 hashes/language votes per scope and 64 scope summaries, not original message text. Source permissions and excluded projects are part of the summary key. Permitted background collection updates the summary. Before the first job on completely empty stock, if only a locale fallback is available, Tide also samples up to eight recent local sessions per permitted source using the existing read-only parsers. Source/project exclusions apply; no remote request, transcript archive or model call is made. Existing stock, jobs and delivery receipts skip this bootstrap, so cached serving remains scan-free.

## Content and interfaces

The resolved language is part of the stock key. Chinese and English stock cannot substitute for each other. Preparation writes native-language card titles, descriptions and task fields. Existing todo identities, evidence and status remain canonical; workers prepare language-specific display variants. Deliveries retain their language so opening a task uses the version that was shown.

CLI help, common validation/provider errors, empty states, web navigation/settings and Dashboard controls have English text. Knowledge, artifact and todo handoffs use the card language. Reading depth, source references and execution boundaries remain intact. Original source titles, quotations, imported conversations, historical cards and prewritten demo content remain original content rather than being silently translated by the interface.

Language is an expression preference, not a proxy for nationality, location, expertise or interests. Both languages can draw on any permitted source; original source language may differ from the card language. This release does not replace the news-source catalog with country-specific feeds.

A language change applies to subsequent requests. Already-running jobs finish in the language captured when they were queued; already-delivered cards remain available in history. If the chosen language has no stock, Tide starts detached preparation and reports that state instead of translating cards synchronously or serving another language. Cold start can therefore still require waiting.

## Implementation

- `language.py`: bounded detection, hash-only local state and resolution.
- `application.py`: one resolved request for Skill, CLI and HTTP.
- `settings.py`: shared defaults and backward-compatible validation.
- `headless.py` / `todo_generation.py`: observe only already-permitted collected messages.
- `messages-en.json`, `localization.py`, `cli_locale.py`, `i18n.js`: presentation text and pre-parser CLI language.
- `skill_cache.py` / `todo_views.py`: language-separated stock and retained delivery language.
- `recommendations.py`, `reading.py`: English handoff and reading templates.

Interface localization excludes marked user content and keeps the original text for switching back. New UI strings should be added to the catalog; dynamic messages need complete templates or explicit format rules. Do not translate evidence by matching arbitrary text inside cards.

## Validation on 2026-10-19

- Full standard-library unittest suite: 432 tests passed, including source boundaries, cache/delivery, installation and new language regressions.
- Real existing Chinese session excerpts: auto resolved `zh-CN` despite an `en-US` fallback locale. English automatic detection was tested with controlled original-message inputs; no real English-user cohort was available.
- Real model generation using existing source excerpts and sessions: 17 Chinese knowledge cards, 18 English knowledge cards, and one artifact card in each language. All card hooks matched their target writing language. English used an explicit override for this real-session comparison. This validates the language pipeline, not the external claims in the excerpts.
- The isolated test directories had daily batch limits. Jobs stopped as partial when those limits were reached; generated stock remained usable. The two artifact requests each admitted one card rather than filling their two-card target.
- Five fresh cached CLI deliveries per language, one card each, including process startup: English median 116.03 ms; Chinese median 121.51 ms. These are local measurements, not a latency guarantee or comparison against a controlled baseline.
- Browser validation: English/Chinese Dashboard switching and persistence; English onboarding/model/source disclosures; real generated English knowledge and artifact cards; artifact details and English Codex draft. No task was executed by opening its details.

Private inputs, model outputs, timing samples and screenshots remain under ignored `.local/language/`; no session content is included in the commit.

Fresh Skill installation and a wheel installed into a separate virtual environment were exercised from `/tmp`, including English empty stock, invalid configuration, packaged web assets, and HTTP single-request overrides. A todo regression verifies English delivery and handoff without changing its canonical identity or bypassing completion checks.
