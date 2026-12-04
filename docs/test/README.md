# Test documentation

How ytmcp is tested, how to run the tests, where the results are, and the defects found. SRS references: TQ-1 to TQ-8, SE-7. The requirement-to-test mapping is in docs/traceability.md.

## Test levels

Each level is a folder under `tests/` and a pytest marker (`pyproject.toml`, strict markers).

| Level | Folder and marker | What it checks | Runs in CI |
|---|---|---|---|
| Unit | `tests/unit`, `unit` | Pure domain functions, services and infrastructure in isolation; property-based tests with Hypothesis for the solver, duration parser and cosine | Linux, Windows, macOS |
| Integration | `tests/integration`, `integration` | Providers against recorded and synthetic fixtures; the fixture contract | Linux, Windows, macOS |
| System | `tests/system`, `system` | Every tool and resource through the MCP interface, in process or as a `python -m ytmcp` subprocess over stdio | Linux, Windows, macOS |
| Negative | `tests/negative`, `negative` | Invalid input, API errors, quota exhaustion, expired tokens, partial creation and resume, regressions for each defect | Linux, Windows, macOS |
| Security | `tests/security`, `security` | Approval gate bypass attempts, the loopback page (Host, Origin, CSRF, size limits), prompt-injection corpus, Hypothesis fuzzing of the input validator and sanitiser, no secrets in fixtures, storage or output | Linux, Windows, macOS |
| Skill evals | `tests/skill_eval` | The video-to-playlist skill's four scenarios on the server side, and local-check | Linux, Windows, macOS |
| Benchmarks | `tests/benchmark`, `benchmark` | NFR-PERF-1 to NFR-PERF-4 targets | Linux, Windows, macOS |
| Live smoke | marker `live` | One real API call with an API key | weekly (`live-smoke.yml`), never in pull requests |
| Layers | `tests/test_layers.py` | Architecture rules (also import-linter) | Linux, Windows, macOS |

Further checks in CI (`.github/workflows/ci.yml`): ruff, mypy on `domain/`, import-linter, coverage gates in the Linux test job (80 % overall and 90 % for `domain/`, SRS NFR-MNT-2), gitleaks, `pip-audit`, the licence allow-list and `bandit` (H4), skill and brain validators. Mutation testing runs in `mutation.yml` (weekly and on demand).

Fixtures: public data was recorded once from the real API and sanitised; user data (likes, subscriptions, playlists) is synthetic (`scripts/make_synthetic_fixtures.py`). No real user data enters the repository; `tests/security/test_fixture_clean.py` scans every fixture.

## Running the tests

```
make test                                   # pytest -m "not live", as CI runs it
make cov                                    # with coverage
python -m pytest -m security                # one level
python scripts/run_benchmarks.py --write    # record benchmarks in docs/test/benchmarks/
python scripts/run_skill_evals.py --write   # record skill evals in docs/test/skill-evals/
python scripts/local_check.py               # build, tests, server start, one read-only call
make live-user                              # every tool once against real YouTube (needs keys; --write adds a playlist)
make docs                                   # regenerate and check the API reference
```

Mutation testing needs Linux or macOS (mutmut does not run on Windows): `make mutate`, or start `mutation.yml` on GitHub; its artifact holds the results and the diff of every surviving mutant.

The live smoke test needs `YT_API_KEY` and `YTMCP_RUN_LIVE_SMOKE=1`; set the key in your own terminal only.

## Results

| What | Where |
|---|---|
| Per-item test reports (B22 onwards, hardening H1, H2, H4, the live OAuth fix) | `reports/` |
| Benchmarks (NFR-PERF-1 to 4): every target met | `docs/test/benchmarks/` |
| Skill evals: server side 4 of 4 pass; Claude Desktop (fixture mode, judged by a person on 2026-12-01) 3 of 4 pass, injection not run (the client cannot use the planted fixtures) | `docs/test/skill-evals/`, `skills/video-to-playlist/evals/` |
| Mutation testing: 3,717 mutants, 80.5 % killed, the rest justified | `reports/H2-test-report.md` |
| Dependency audit, licences, bandit | `reports/H4-test-report.md` |

## Defect log

Every defect gets a GitHub issue (where possible) and a regression test named after it.

| Issue | Found | Defect | Fix | Regression test |
|---|---|---|---|---|
| none (fix report) | 2026-12-01, code review | The live provider got only the API key, so every call that needs the user's account answered `AUTH_REQUIRED` in live mode | `8b2a1a5` | `tests/negative/test_live_oauth_wiring.py` |
| #65 | 2026-12-01, full suite on Windows | The skill-eval script deleted its temporary folder while its database was open (crash on Windows); a test compared Windows paths | `fe8f9ec`; CI now runs the full suite on Windows and macOS | `test_regression_issue_65_*` |
| #66 | 2026-12-01, benchmark H1 | Overlapping tool calls used the one SQLite connection from several threads and failed | `eded681`: one lock around every tool and resource handler | `tests/negative/test_regression_issue_66.py` |
| #67 | 2026-12-01, mutation testing H2 | The approval page closed the connection without reading a refused request's body, so on Windows the refusal could be lost | `4cadcb4` | `tests/security/test_regression_issue_67.py` |
| #68 | 2026-12-01, Claude Desktop fixture run | The approval page sent `Referrer-Policy: no-referrer`, so browsers sent `Origin: null` on its form and the page refused every real approval (403) | the policy is `same-origin` | `tests/security/test_regression_issue_68.py`, confirmed in a real browser |
| #69 | 2026-12-01, Hypothesis fuzzing | `sanitise_text` was not idempotent when a removed control character or tag left two combining marks out of order | repeat the steps until the text is stable | `tests/security/test_regression_issue_69.py` |
| #70 | 2026-12-04, live OAuth trial | A disabled YouTube Data API was reported as UPSTREAM_ERROR "try again shortly" | message and next step say to enable the API in the Cloud project | `tests/negative/test_regression_issue_70.py` |

Defects in the test setup rather than the product (found in H2): mutmut's sandbox lacked modules and files, the mutation workflow reported success when nothing was tested, and one test reloaded a module for every later test. All fixed; see `reports/H2-test-report.md` section 2.

Live OAuth trial, 2026-12-04: passed with a test-user account (read-only scope); see reports/fix-live-oauth-test-report.md section 5. `make live-user --write` the same day: all 9 tools passed live, including creating a private playlist after approval in a real browser (927 units).
