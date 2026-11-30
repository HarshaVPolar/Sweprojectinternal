# Changelog

All notable changes to this project are documented here. The format follows Keep a Changelog and versions follow Semantic Versioning.

## [Unreleased]

### Added

- Mutation testing (H2, in progress): mutmut now runs on the domain, quota guard and ledger, confirmation gate and approval page (3,717 mutants, 79 % killed); tests added for the gaps it found; triage in reports/H2-test-report.md.
- Benchmarks (H1): `scripts/run_benchmarks.py` measures NFR-PERF-1 to 4 on the fixture provider and records them in docs/test/benchmarks/; every target is met.
- Dependency checks (H4): the CI test job installs from `requirements.lock`; the audit job now fails the build on a known vulnerability, a licence outside the allow-list or a medium bandit finding; a manual `lock` workflow regenerates the lock; triage in reports/H4-test-report.md.
- Purge command `scripts/purge_cache.py` (all cached data and proposals, `--expired-only`, `--tokens`), privacy notice and YouTube API Services attribution in docs/user/guide.md and the README (H3).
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

### Fixed

- Mutation testing (H2): mutmut's sandbox lacked services/, resources/ and files the tests read, so no mutant was ever tested while the workflow reported success; the copy list is fixed and checked by a test, and a failed run now fails the workflow.
- Overlapping tool or resource calls shared the SQLite connection across worker threads and failed; handlers now run one at a time under a lock (#66).
- Windows: the skill-eval script crashed when removing its temp folders, and the gate-bypass test compared Windows paths; CI on Windows and macOS now runs the full suite (H6, #65).
