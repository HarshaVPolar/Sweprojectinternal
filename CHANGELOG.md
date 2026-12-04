# Changelog

All notable changes to this project are documented here. The format follows Keep a Changelog and versions follow Semantic Versioning.

## [Unreleased]

Everything up to version 1.0.0. Stages 0 to 3 are complete apart from the live OAuth trial; Stage 4 (review) is in progress.

### Added

Tools, resources and skills (Stage 3, build items B01 to B33):

- Nine MCP tools: `find_similar_videos`, `summarise_video`, `find_similar_channels` (FR-1, FR-2); `recommend_videos` with a taste profile and MMR diversity (FR-3); `analyse_engagement` with periods and comparison (FR-4); `propose_playlist` and `confirm_playlist` with a constraint solver, human approval and resume after partial creation (FR-5); `get_quota_status` and `get_auth_status`.
- Four read-only resources: `youtube://quota/status`, `youtube://auth/status`, `youtube://video/{id}` (cache only), `youtube://playlist/proposal/{id}`.
- Local similarity and ranking: tokenizer, TF-IDF, cosine and weighted ranking, all on the user's machine (B14, B23); playlist ordering by estimated difficulty (B13).
- Input validation, and sanitising and delimiting of every YouTube string against prompt injection (B10).
- Quota guard and ledger: every call is planned, checked against the budget and recorded; 5 % reserve and a machine budget (B16, B30).
- Human approval gate: MCP elicitation, or a one-time loopback page with Host, Origin and CSRF checks; single-use HMAC approvals; 15-minute proposals (B22, B25, ADR-004).
- OAuth with incremental scopes, token storage in the OS keyring or an encrypted file, and an audit log (B17, B19, B20, ADR-005).
- Live, recording and fixture providers; recorded public fixtures and synthetic user data (B04, B06, B21, B24).
- Rate limiting of every tool (30 calls a minute), structured logs with secret redaction (B07, B15, B30).
- Agent Skills `video-to-playlist` and `local-check`, with skill evals and `scripts/local_check.py` (B31 to B33).

Hardening (Stage 3, H1 to H6):

- Benchmarks (H1): `scripts/run_benchmarks.py` measures NFR-PERF-1 to 4 on the fixture provider and records them in docs/test/benchmarks/; every target is met.
- Mutation testing (H2): mutmut now runs on the domain, quota guard and ledger, confirmation gate and approval page (3,717 mutants, 80.5 % killed); tests added for the gaps it found; triage in reports/H2-test-report.md.
- Purge command `scripts/purge_cache.py` (all cached data and proposals, `--expired-only`, `--tokens`), privacy notice and YouTube API Services attribution in docs/user/guide.md and the README (H3).
- Dependency checks (H4): the CI test job installs from `requirements.lock`; the audit job now fails the build on a known vulnerability, a licence outside the allow-list or a medium bandit finding; a manual `lock` workflow regenerates the lock; triage in reports/H4-test-report.md.
- Two MCP clients checked in fixture mode: Claude Desktop and the MCP Inspector (docs/demo/clients.md, S4-4).
- Stage 4 preparation: a timed demo script with fallbacks (docs/demo/demo-script.md), the comprehension drill with random picks (`scripts/drill_picks.py`, docs/demo/drill.md), and the release workflow `release.yml` that checks versions and the CHANGELOG, runs the tests and publishes the GitHub release (docs/release.md).
- Live user check (S4-2): `make live-user` runs every tool once against real YouTube and, with `--write`, creates a small private playlist behind the approval page.
- Documentation (H5): user guide (setup, sign-in, example prompts, approval, quota, troubleshooting, privacy notice), test documentation (docs/testing.md) with a defect log (docs/defects.md), and `make docs`, which generates docs/api/reference.md from the running server and checks the catalogue against it.

Stages 0 to 2:

- Repository structure, tooling and CI skeleton (Stage 0).
- SRS v1.0 and SRS Addendum 1 (approval gate, PARTIALLY_CREATED state, error codes, resolutions of the open items).
- Agent Skills drafts: brain-ingest, brain-refine, brain-query, and stubs for video-to-playlist and local-check.
- Ten research notes in the second brain, a refine run and the Stage 1 review note.
- Build contract, ADR-001 to ADR-005, architecture, schema, provider, scoring, security and tool catalogue documents and diagram sources (Stage 2).
- Walking skeleton: configuration, errors and models, clock, provider interface with fixture provider, duration parser and an MCP server skeleton.
- Fixture recorder and sanitiser, synthetic and recorded fixtures with a scanner, and local-check version 1.
- Elicitation spike result and the completed task briefs B01 to B33.
- Task brief stubs B01 to B33, a seeded traceability matrix and the project issue backlog.
- Team workflow note: shared ownership, optional reviews, no fixed roles.

### Changed

- CI runs the full test suite on Windows and macOS, not only the unit tests, and enforces 80 % overall coverage as well as 90 % for `domain/` (NFR-MNT-2).

### Fixed

- Live mode: the live provider received only the API key, so every call needing the user's account answered AUTH_REQUIRED; it now uses the OAuth credentials (fix report in reports/).
- Overlapping tool or resource calls shared the SQLite connection across worker threads and failed; handlers now run one at a time under a lock (#66).
- A disabled YouTube Data API was reported as UPSTREAM_ERROR "try again shortly"; the message now says to enable the API (#70).
- The approval page refused every approval made in a real browser: its `Referrer-Policy: no-referrer` made browsers send `Origin: null`, which the Origin check rejects (#68).
- Sanitising untrusted text twice could reorder combining marks; the sanitiser now repeats its steps until the text is stable (#69).
- Windows: the approval page could lose a refusal because it closed the connection without reading the request body (#67).
- Windows: the skill-eval script crashed when removing its temp folders, and the gate-bypass test compared Windows paths; CI on Windows and macOS now runs the full suite (H6, #65).
- Mutation testing (H2): mutmut's sandbox lacked services/, resources/ and files the tests read, so no mutant was ever tested while the workflow reported success; the copy list is fixed and checked by a test, and a failed run now fails the workflow.
