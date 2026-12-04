# Test documentation

How ytmcp is tested, how to run the tests, where the results are, and the skill evaluation results. SRS references: TQ-1 to TQ-8, SE-7. The requirement-to-test mapping is in docs/traceability.md; defects found and their regression tests are in docs/defects.md.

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
| Skill evals: server side 4 of 4 pass; Claude Desktop (fixture mode, judged by a person on 2026-12-01 and 2026-12-04) 4 of 4 pass | `docs/test/skill-evals/`, `skills/video-to-playlist/evals/` |
| Mutation testing: 3,717 mutants, 80.5 % killed, the rest justified | `reports/H2-test-report.md` |
| Dependency audit, licences, bandit | `reports/H4-test-report.md` |

Live OAuth trial, 2026-12-04: passed with a test-user account (read-only scope); see reports/fix-live-oauth-test-report.md section 5. `make live-user --write` the same day: all 9 tools passed live, including creating a private playlist after approval in a real browser (927 units).

## Defects

The defect log, with each defect's fix and regression test, is in docs/defects.md.
