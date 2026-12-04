# Defect log

Defects found in ytmcp during testing and use. Test plan and results: docs/testing.md. GitHub issues: label `bug` in the repository.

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
| none (found in use) | 2026-12-04, sign-in from the Ollama chat | Every new Google sign-in failed with "Authorisation was not completed (Warning)": with `include_granted_scopes`, Google returned the earlier write scope too, and oauthlib raises a bare `Warning` when scopes change unless `OAUTHLIB_RELAX_TOKEN_SCOPE` is set | `b28e569`: relax the check; returned scopes are still validated | `tests/unit/test_oauth_helpers.py::test_authoriser_accepts_extra_scopes_from_google` |

Defects in the test setup rather than the product (found in H2): mutmut's sandbox lacked modules and files, the mutation workflow reported success when nothing was tested, and one test reloaded a module for every later test. All fixed; see `reports/H2-test-report.md` section 2.
