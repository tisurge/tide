# Contributing to Tide

Use Python 3.10 or newer. Runtime code uses the standard library; development
and packaging tools are listed in `requirements-dev.txt`. Read `AGENTS.md` and
`docs/architecture.md` before changing a runtime boundary.

```sh
python -m pip install -r requirements-dev.txt
python scripts/test.py
python scripts/check_architecture.py
python scripts/check_repository_language.py
python scripts/release_check.py
```

Use a dedicated `TIDE_DATA_DIR` for manual testing. Never put credentials,
conversation histories, user settings, model prompts, caches, or screenshots
containing personal data in a contribution. Use synthetic test fixtures.
The normal tests must not require accounts, model calls, or public network access.
Model evaluations are opt-in; see `evals/README.md` and record their actual limits.

Write documentation, comments and diagnostics in English. Retain Chinese only
where needed for localization, original evidence, language parsing or compatibility.
See `docs/internationalization.md` for the boundary and dynamic-message rules.

Changes to delivery must preserve receipt idempotency and exposure history.
Changes to generation must preserve scope restrictions, independent evidence and
preference checks, cancellation, and detached-worker heartbeat/budget bounds. Add new modules
to the explicit installer allowlist. Check the built wheel and standalone Skill,
not only imports from the checkout. Document a user-visible change in CHANGELOG.md.

Submit a focused pull request describing the problem, new behavior, validation,
and remaining limitations. Do not include real user transcripts as reproducers.
Contributions are made under the project's MIT license. Third-party quotations
and media retain their original rights; source attribution does not relicense them.

Before publishing Git history, run `gitleaks git . --log-opts=--all --redact`.
The checked-in ignore file lists only exact historical findings from invalid
redaction-test credentials; it does not ignore entire files or secret rules.
Investigate new findings without publishing their values. Portable source exports
have a separate high-signal content check; neither scan proves absence of every
possible secret or private document.
