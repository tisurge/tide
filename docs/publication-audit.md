# Publication content audit

Checked on 2026-12-06 against this local source snapshot. This is a content review,
not a claim that a public release or a complete platform acceptance run has passed.

## Changes

- Removed the built-in private-name list from site discovery. Private names now
  come from local configuration and session context. The site denylist is
  documented in [Security and privacy](../SECURITY.md).
- Replaced private-name examples in tests and comments with synthetic names.
  Regression coverage checks that unconfigured names are allowed, explicit local
  names are excluded, and generic private-network checks remain in place.
- Removed the obsolete demo instruction from the README and made `tide update`
  the shared-runtime update path. Standalone exports retain their separate
  [documented update workflow](installation.md#standalone-skill-export).
- Rewrote all 12 cases in `evals/card_replay.json` and all 11 cases in
  `evals/selection_reading_value.json` as authored synthetic examples. Removed
  copied excerpts, real publisher attribution, old generated card text and old
  case IDs. Source URLs in the replacement replay set use `example.org`.
  These inputs no longer reproduce historical runs. No new model-scored results
  are claimed; validation here checks data format and offline behavior only.

## Scope and findings

The initial publication inventory contained 298 text files, including hidden
configuration, source, tests, docs, design examples and all evaluation inputs.
It excluded generated `build/`, `__pycache__/` and `*.egg-info/` directories.
This report adds one file to that inventory. No Git metadata was present.

The repository's high-signal release audit passed on all 298 initial publication
candidates, as well as the 284 explicitly allowlisted release members. The
release source's relative documentation file links resolved. Additional checks
for personal home paths, private-key headers, credential/session data filenames
and contact details found no real personal data. Three email-like matches were
URL-authentication rejection fixtures, not contact information.

[Gitleaks](https://github.com/gitleaks/gitleaks) v8.30.1 was downloaded from its
official release and verified against the release's SHA-256 checksum list. It
scanned the entire current directory, including generated build copies, with
full redaction and an empty ignore file. It reported four `generic-api-key`
findings (exit code 1), reviewed as follows:

| Location | Detected text | Review |
| --- | --- | --- |
| `src/tide/recommendation/quality/editorial.py:99` | `exceeds_max_length_600` | String-length validation reason, not a credential |
| `src/tide/sources/material_quality.py:164` | `exceeds_max_length_1600` | String-length validation reason, not a credential |
| Corresponding two files under `build/lib/tide/` | Same two strings | Generated duplicates of the findings above |

No real credentials were identified. No rules or files were blanket-ignored to
obtain that conclusion. Pattern scanning and manual review do not prove that
every possible sensitive datum is absent.

## Validation

- 21 related offline tests passed: site mining, query privacy guards and release
  bundles.
- Architecture and contributor-language checks passed.
- Both replacement fixture sets parsed with unique new IDs, explicit synthetic
  provenance and the evaluator's required fields. Both evaluator CLI help paths
  ran successfully without model calls.
- Searches of source and documentation found no remaining references to the
  removed private names or the obsolete demo instruction.

## Git history remains unchecked

This directory has no `.git` metadata, so historical revisions, branches, tags
and deleted files could not be scanned. Do not interpret this report as approval
of any existing remote history. Before publishing an existing Git repository,
run a redacted history scan in a complete clone and review its findings:

```sh
gitleaks git . --log-opts=--all --redact
```

The current-directory scan can be repeated without suppressing findings using
an empty ignore file outside the repository:

```sh
gitleaks dir . --redact --gitleaks-ignore-path /path/to/empty.ignore
```
