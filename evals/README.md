# Recommendation evaluations

Authored synthetic excerpts test the difference between factual-looking text and
substantive learning value. They are not real sources and never enter the normal
recommendation inventory. Expected outcomes are product regression criteria, not
objective interest labels or proof of usefulness.

These opt-in scripts call the configured model and consume its quota. Ordinary
unit tests do not make these calls. Use a new output directory for each run to
avoid cache contamination. Inputs, outcomes and failures are recorded in report.json.

```sh
python3 evals/run_selection.py --output .local/selection-check-1
python3 evals/run_cards.py --output .local/cards-check-1 --no-fetch
python3 evals/run_cards.py --output .local/first-batch-check --no-fetch --first-batch --repeat 2
python3 evals/run_cards.py --data-dir /path/to/settings-root --output .local/cards-repeat --no-fetch --repeat 3
```

`run_selection.py` uses fixture titles and text without fetching articles or
revealing expected labels to the model. Missing classifications, model errors and
valid rejections are separate outcomes. Use `--fixtures` for another compatible
fixture file. Check both false acceptances and rejected positive examples across
art, history, everyday life and technical subjects. Single-item replay can differ
from a mixed batch; preserve that difference rather than reporting only successes.

## Fixture sets

- `selection_cases.json`: baseline contrasts between content with an explanation
  and text that merely appears factual.
- `selection_holdout.json`: additional authored subjects, including conservation,
  leaf surfaces, music and ordinary notices, outside the prompt examples.
- `selection_specificity.json`: vague relationship claims versus concrete
  explanations, with positive art and simple-biology cases. Easy prose is not
  necessarily shallow.
- `release_holdout.json`: the default eight authored Chinese/English excerpts for
  `run_cards.py`, including mechanisms, craft, everyday life and negative notice/
  thin-content cases. Labels are withheld from the model.
- `card_replay.json`: authored synthetic cases covering thin evidence, unsupported
  claims, concrete explanations and borderline material. Specify it explicitly.
- `selection_reading_value.json`: authored synthetic contrasts between vague
  claims and specific explanations for the source-selection evaluator.

These two legacy filenames now contain entirely new authored text and case IDs.
They are development regression sets, not independent holdouts. Their old public
excerpts and generated cards have been removed; historical reports using those
inputs are not comparable with results from the replacements. Both files remain
checkout-only; portable archives use the release fixture sets. See ../NOTICE for
the rights boundary. Offline excerpts and live article retrieval are different
evidence and must be reported separately.

## Card pipeline

`run_cards.py` exercises source qualification, combined selection and writing,
local validation, publication and actual cached delivery in isolated directories. It does
not scan private sessions or alter the normal recommendation pool. Passing means
the actual delivery matches the expected keep/drop outcome. Model
errors are never counted as successful rejection; mismatches or model failures
produce a nonzero exit code.

`--first-batch` and `--no-fetch` remain accepted for command compatibility.
The current path qualifies supplied excerpts before writing; this evaluator never
fetches articles or repeats a model review of reading cards. Starter cards are disabled so fallback content cannot mask a rejection.

Reports include fixture digest, repeat count, selection and delivery outcomes,
validation, model calls and elapsed time. They do not measure private task
execution, long-term reading value or real-user satisfaction. Inspect quotations,
card promises, duplication, first-card latency and completion as well as counts.

## Full user journeys

`python3 evals/run_journeys.py --output .local/journeys-1` runs opt-in, billable
production paths with authored sessions and excerpts: personalization, artifacts,
explicit exclusion vs soft preference, invalid source quotations, consecutive cached
deliveries and receipt replay, injected transport timeout, todo completion and
assistant-only suggestions. Reports distinguish injected faults from actual model
failures and include per-case model requests and elapsed time. These are small
regressions, not proof of usefulness or successful task execution. No private
session collector is used. Configure a model with `--data-dir` if needed.
Use `--case todo-completion` (repeat `--case` for several cases) for targeted
rechecks. Report these separately from full runs; a targeted pass does not erase
an earlier failing full-run result.

Portable source archives include the authored release fixture sets. The additional
development cases in `card_replay.json` and `selection_reading_value.json` are
excluded from release archives.

## Reading taste regression

`reading_taste.json` contains authored industrial and explanatory positive controls
and routine implementation negatives. These are development regressions, not an
independent holdout or real-source evidence. Run the full source-review/writer/delivery
path with `python3 evals/run_cards.py --fixtures evals/reading_taste.json --output
.local/reading-taste-run`. The positive examples test that stronger filtering does
not categorically remove engineering practice or everyday explanations.

`source_taste_holdout.json` adds explanatory puzzles in music and astronomy, a
fictional conservation narrative, and ordinary debugging/promotional negatives.
These five authored cases were added after the shared source prompt was fixed;
labels are withheld and the narratives are never production sources. They test
broader reading value, not online ranking quality or factual source retrieval.

`release_holdout.json` retains its historical labels unchanged. Some positive
labels only require a correct mechanism and a caveat, which is a weaker bar than
the current reading-value policy. Report its mismatches separately and inspect
them rather than weakening the policy or silently relabeling the fixtures. A
mechanism can be illuminating, but correctness alone does not establish that.


## Source selection before writing

`run_source_selection.py --fixtures PUBLIC_POOL.json --provider codex --output FRESH_DIR`
compares a fixed public-source pool without any card writer. Repeat with `--provider traex`
and `--source-root BASELINE_CHECKOUT` for the other revision. Reports include the pool
SHA256, all verdicts, evidence, findings and actual model calls. Optional `expect` fields
(`keep` / `drop`) are checked, but unlabeled real sources need human assessment.

`run_search_selection.py --provider codex --query "PUBLIC_TOPIC" --output FRESH_DIR`
uses real search, normal public-page retrieval and the shared source selector. Compare
identical queries across revisions/providers; live search results are not deterministic.
Inspect selected findings and evidence before judging any generated prose. Do not put
private sessions or account state into tracked evaluation inputs or reports.
