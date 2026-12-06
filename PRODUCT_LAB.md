# Historical product experiments

The development journal has been condensed into the English references below.
It described prototypes and dated experiments, not a current product contract.

- [Architecture](docs/architecture.md): package boundaries, shared state and workers.
- [Recommendation policy](RECOMMENDATION_POLICY.md): the historical selection redesign.
- [Recommendation validation](RECOMMENDATION_VALIDATION.md): successes, failed iterations and limits.
- [Unification plan](UNIFICATION_PLAN.md) and [validation](UNIFICATION_VALIDATION.md): shared Skill, CLI and Web behavior.
- [Language experience](docs/language-experience.md): interface language and source fidelity.
- [Changelog](CHANGELOG.md) and [release validation](docs/release-validation.md): current changes and evidence.

Early experiments mixed product announcements, discussion prompts, prototype feeds
and agent-work reviews. Subsequent work separated sourced knowledge, useful
artifacts and unfinished user work; unified serving and feedback across entry
points; and moved expensive preparation into bounded background jobs.

The enduring constraints are evidence before publication, no foreground model
calls for cached delivery, faithful user intent, durable delivery receipts, and
explicit distinction between published output and background completion.
Prototype measurements and proposed features must not be presented as current
capabilities or real-world user benefits.
