# Security and privacy

Tide has no operator-hosted collection endpoint or built-in telemetry. It reads configured session sources and stores normalized text locally. When
generation is requested, permitted excerpts are sent to the selected model
provider. Public search receives filtered query terms. Local-first does not mean
that model-backed generation stays offline. Cache delivery is local; detached
preparation may continue after closing the Web UI.

Use source selection, excluded projects, history=off and external=false to reduce
access. SSH sources require explicit configuration. API keys stay in the launching
environment. The Web server binds to loopback and requires same-origin local API
requests. It is not designed to be exposed to the internet or shared users.

To report a suspected vulnerability, use the hosting repository's private
vulnerability reporting channel when enabled. If it is unavailable, open an issue
requesting a private contact without disclosing exploit details or private data.
Never attach raw sessions, settings, credentials or the Tide data directory.
`tide diagnostics` produces a restricted report that excludes these payloads;
review any attachment before sharing it.

For ordinary failures, run `tide doctor`; `--connect` sends one model probe and
can consume quota. Preserve damaged configuration/ledger files for local recovery.
Use `tide cache clear --dry-run` to inspect a reset before confirming deletion.
Cache clearing never targets the original client session directories.

The public-search privacy filter is conservative, not a guarantee that all
sensitive concepts can be recognized. A term that is both public vocabulary and
private project terminology may need an explicit exclusion. Source support checks
validate supplied excerpts, not universal factual truth.

Site discovery has no built-in list of private company or project names. To add
your own exclusions, create or edit `site-denylist.json` in the Tide data directory
(normally `~/.local/share/tide`, or `TIDE_DATA_DIR` when set). It contains a JSON
array, for example `["private-project", "blocked.example.org"]`. Merge additions
with existing entries rather than replacing them. Discovery also uses locally
recorded private names, session project names, excluded projects and remote hosts.
These name-based exclusions are conservative and may match related spellings;
private-network and redirect checks still apply independently.

Public article fetches reject private destinations and validate redirects and TLS
certificates. When a local VPN returns fake DNS addresses in `198.18.0.0/15`,
Tide can use an explicitly configured loopback HTTP proxy (the system HTTPS proxy
or `HTTPS_PROXY`) with CONNECT to the original hostname. In this mode the trusted
local proxy resolves the destination; Tide still verifies the origin certificate.
Fake addresses are never contacted directly. Private IP literals, private or mixed
DNS responses, and private redirect destinations remain blocked. Proxy credentials
and remote or SOCKS proxies are not supported by this article-fetch fallback.
An explicit `NO_PROXY` exclusion is respected. If this transport is unavailable
across multiple origins, preparation reports the proxy failure and stops the run
instead of repeatedly spending model calls on sources without article evidence.
