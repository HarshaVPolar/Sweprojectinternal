---
title: review-stage-3
type: review
created: 2026-12-01
tags: [review, stage-3]
requirements: [SB-2]
sources: []
status: distilled
---

# Summary

Stage 3 (Build and test) is complete when this note is merged and the tag stage-3 exists. Delivered: build items B01 to B33 (nine tools, four resources, the video-to-playlist and local-check skills, skill evals), hardening H1 to H5, and fixes for every defect found on the way (#65 to #69 and the live OAuth wiring). On main at 2fc4745: 1,359 tests pass, coverage 94.7 %, CI green on Linux, Windows and macOS with the full suite. The issue board was cleaned up: 48 finished issues closed with links to their evidence.

# Exit criteria check

| Criterion | Result |
|---|---|
| All FR tests pass in CI on fixtures | yes, CI green at 2fc4745, full suite on all three operating systems |
| Skill evals recorded | server side 4 of 4 (docs/test/skill-evals/2026-12-01.md); Claude Desktop 3 of 4 on 2026-12-01, injection not run (the client cannot use the planted fixtures) |
| Hardening H1 benchmarks | done: every NFR-PERF target met with a wide margin (#19) |
| Hardening H2 mutation testing | done: 3,717 mutants, 80.5 % killed, the rest justified (#20) |
| Hardening H3 purge and privacy notice | done (#21) |
| Hardening H4 dependencies, licences, security run | done (#22) |
| Hardening H5 documentation | done: user guide, test documentation, make docs (#23) |
| Hardening H6 defect burn-down | five defects found and fixed; #24 stays open as the defect buffer until the release |

# Design decisions added during Stage 3

- Tool and resource handlers run one at a time under a lock in LimitedServer: the MCP SDK runs synchronous handlers in worker threads and they share one SQLite connection (#66).
- The loopback approval page reads and drops a refused request's body (bounded) so the refusal reaches the client (#67), and sends `Referrer-Policy: same-origin` so a real browser can approve (#68).
- sanitise_text repeats its steps until the text is stable (#69).
- CI installs pinned versions from requirements.lock with `--no-deps`; the audit job blocks on vulnerabilities, licences outside the allow-list and medium bandit findings; the full suite runs on Windows and macOS; coverage gates are 80 % overall and 90 % for domain/.
- Mutation testing covers the domain, quota guard and ledger, confirmation gate and approval page. Message-wording and letter-case survivors are accepted in bulk; the sanitiser, taste profile, stats, ranker and difficulty modules are out of mutation scope for v1.0.0.
- `make docs` generates docs/api/reference.md from the running server and checks the catalogue against it.

# What worked

Tests first and a regression test per defect: every defect found in hardening is pinned by a test named after its issue. Looking at the system from new angles found what unit tests could not: the benchmark found the concurrency defect, mutation testing found weak tests and the Windows reset, and a real client found that no browser could ever approve a playlist.

# What did not work

Most Stage 3 items went straight to main without pull requests, non-author reviews or Explain-backs, and the items of members B and C were committed on member A's account. CI hid problems: the Windows and macOS jobs ran only unit tests, the audit job could not fail, and the mutation workflow reported success while testing nothing. No test drove a real browser or a real MCP client until 2026-12-01, and the live OAuth path has still not met a real Google account.

# What to change

From Stage 4 (feature freeze): every change through a pull request with a non-author reviewer. A CI job that cannot fail is a bug. Check behaviour in the real client before calling a flow done. Members B and C review the items committed for them before the comprehension drill.

# Carried into Stage 4

- Live OAuth trial with a test account: passed on 2026-12-04 (read-only scope; see reports/fix-live-oauth-test-report.md section 5). Still for S4-2 (#26): a live playlist write, and checking that the API key and OAuth client share one Cloud project.
- Skill eval injection scenario in a real client (needs a way to point the server at planted fixtures).
- Process debt above (S4-6 preparation).

# Related

- [[review-stage-2]]
- [[schedule]]
- [[team-workflow]]
- [[prompt-injection]]
