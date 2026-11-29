# Test Report: B22 Part 2, Loopback Approval Page

Date: 2026-11-29. Branch: `feat/B22-approval-server`. Commits: `277fbfe` (tests), `222e1e9` (implementation). Both pushed to origin. No pull request opened yet.

## 1. Result

**Behaviour matches the B22 brief, ADR-004 and threats T-03 to T-05. No unexpected results.**

| Check | Command | Result |
|---|---|---|
| Lint, format, mypy (domain), import contracts | `make lint` | Pass. Ruff clean, mypy clean, 5 of 5 contracts kept |
| Type check of the new module | `mypy src/ytmcp/infra/approval_server.py` | Pass, no issues |
| New B22 tests | `pytest tests/unit/test_approval_server.py tests/security/test_gate_bypass.py` | 36 passed |
| Flakiness (threaded server) | the same, 5 repeat runs | 36 passed every run, about 1.9 s each |
| Layer AST scan | `pytest tests/test_layers.py` | 59 passed |
| Full suite with coverage | `pytest -m "not live" --cov=ytmcp` | 1,047 passed, 1 deselected (live smoke), 0 failed; 95% total coverage |

Before the implementation, the same 36 tests failed at import (expected, tests-first) and the rest of the suite was 1,011 passed. The +36 equals the new tests, so no existing test changed outcome.

## 2. What was built

`src/ytmcp/infra/approval_server.py`, class `LoopbackApprovalServer`, implementing the gate's `ApprovalPage` protocol (`start`, `stop`, `is_active`), plus `bound_address` and `close`.

- One listener per proposal on `127.0.0.1`, port 0 (OS-chosen), path `/<32 hex chars>` (128-bit nonce from `secrets`).
- The page shows the HTML-escaped summary with Approve and Decline forms carrying a per-page CSRF value. The approval value itself is never sent to the browser.
- Request checks, in order: Host must equal `127.0.0.1:<port>` (403), path must equal the nonce (404, constant-time compare), and for POST: Origin must equal `http://127.0.0.1:<port>` (403), body at most 4 KiB (413), CSRF match (403, constant-time), decision is approve or decline (400).
- A single decision: the first valid POST is passed to the gate's `decide` callback, the page answers 200 (recorded) or 409 (gate refused, for example expired), and the listener shuts itself down.
- Hardening headers: `Cache-Control: no-store`, `X-Frame-Options: DENY`, `Content-Security-Policy: default-src 'none'; form-action 'self'`, `Referrer-Policy: no-referrer`.
- Access logging is silenced, because the request line contains the nonce. Verified: a full GET produced zero bytes on stderr. The only stderr output stays the gate's own `ytmcp approval page: <url>` line, as the contract requires.
- The browser opener is injected (default `webbrowser.open`); a failing opener does not stop the page.
- Imports only the standard library (layer rule: infra never imports services).

## 3. Coverage of the brief's acceptance tests

| Brief requirement | Test | Result |
|---|---|---|
| oob returns pending, then granted after a valid POST | `test_oob_end_to_end_pending_then_granted` | Pass |
| Stored approval is an HMAC value, never plain | same test (64-hex hash, nonce not in it) | Pass |
| Single use (second verify fails) | same test | Pass |
| Expiry after 15 minutes | `test_oob_expired_proposal_cannot_be_approved` | Pass (409, state not granted) |
| POST without CSRF gets 403 | `test_post_without_csrf_is_403`, `test_post_with_wrong_csrf_is_403` | Pass |
| Wrong Host or Origin refused | `test_wrong_host_is_refused` (10 cases), `test_wrong_or_missing_origin_is_refused` (4 cases) | Pass |
| Wrong path nonce gets 404 | `test_wrong_path_nonce_is_404` (GET and POST, 4 paths each) | Pass |
| Second decision refused | `test_second_decision_is_refused` | Pass |
| Bound to 127.0.0.1 only | `test_url_shape_and_loopback_bind` | Pass |
| Only confirmation_gate.py writes approval_state | `test_only_gate_writes_approval_state` | Pass |
| No nonce or URL in the result or exception text | end-to-end test | Pass |

The elicitation, auto-mode, altered-hash and state checks of the brief were already covered by `tests/unit/test_gate.py` in B22 part 1 and still pass.

## 4. Gaps and notes

- Coverage of `approval_server.py` is 93%. The uncovered lines are defensive paths: a GET after a decision but before shutdown, a non-numeric `Content-Length`, a second POST racing the first under the lock, and a `decide` callback that raises. They behave fail-closed by inspection but have no test; I suggest adding tests for them in review.
- Not tested: opening a real system browser and clicking the buttons by hand. The tests drive the page over HTTP the way a browser form submit would.
- The `Server` header reads `ytmcp ` with a trailing space (cosmetic).
- The gate is not yet wired into `server.py`; that is B25 per its brief.
- CI has not run on this branch: CI runs on pull requests, and none is open yet.
- The mutation testing named in the brief's "done when" (`make mutate`) was not run.
