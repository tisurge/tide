# Repository language and localization

English is the repository's working language: primary documentation, contributor
notes, comments, docstrings, Skill metadata, model instructions and default
runtime diagnostics. README.md is canonical; README.en.md is a compatibility link.
Keep product setup short. Language support does not require an onboarding wizard.

Chinese remains where it is functional data:

- Chinese interface copy, reading instructions, starter content and translations.
- Chinese session parsing, evidence checks and multilingual test/evaluation fixtures.
- Original source names and quotations, which must not be translated as interface copy.
- Persisted direction, category and profile-kind identifiers. Changing these values
  requires a storage/schema migration, not a global text replacement.

New runtime diagnostics originate in English. The shared message catalog also
recognizes older Chinese records and provides Chinese output at presentation
boundaries. Dynamic messages use explicit whole-message templates. Unknown
English text and values interpolated into templates stay intact; arbitrary
substring translation must not alter user content.

The UI and card language can still follow the user's language setting. English
repository prose does not force English recommendations on Chinese readers.
Source snippets, file paths, model names and session quotations retain their
original text. Retry decisions must recognize both canonical English diagnostics
and relevant legacy messages until structured failure codes replace them.

Run the contributor-language check along with runtime and browser checks:

```sh
python3 scripts/check_repository_language.py
python3 scripts/test.py
python3 scripts/check_javascript.py
```

The language check intentionally examines documentation, Python comments,
docstrings, literal runtime exceptions, and standalone JavaScript line comments. It does not ban Chinese
string literals, regular expressions or fixture data, nor claim complete static
analysis of every language in the repository.
