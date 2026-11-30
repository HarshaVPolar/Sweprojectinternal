# Test Report: B30, Status tools, resources and rate limiting

Date: 2026-11-30. Branch: `feat/B30-status-rate-limit`. Commits: `54b8508` (tests, reviewed and approved), `49441bf` (tools, helper and resources), `ffe75df` (server wiring).

## 1. Result

**B30 meets its brief.** All acceptance tests pass.

| Check | Result |
|---|---|
| New tests before the change | 9 failed for the expected reasons (no limiter, spent 0, no injection points) |
| `tests/system/test_status_tools.py` | 7 passed |
| `tests/system/test_rate_limit_mcp.py` | 2 passed |
| `make lint` (ruff, mypy on domain, import-linter) | Pass, 5 contracts kept |
| Full suite `pytest -m "not live"` | 1,223 passed, 1 deselected, 0 failed |

## 2. Behaviour checks

| Brief condition | Evidence |
|---|---|
| Four resources registered and readable | `youtube://quota/status` and `youtube://auth/status` listed; `youtube://video/{id}` and `youtube://playlist/proposal/{id}` listed as templates |
| get_quota_status reads the real guard | 100 units recorded in the ledger appear as `used_today` 100 in the tool and the resource; the stub notice is gone |
| Every spending result reports spent and remaining | `summarise_video` through the live provider (HTTP mocked): one request, `quota.spent` 1, `remaining` down by 1, `used_today` 1 |
| Video resource reads only the cache | After the call, the resource returns the video with delimited text and no new request; an uncached ID says "not cached" and a provider that fails on any read is never called |
| get_auth_status: has_token, scopes, no token value | A fake OAuth manager holding a planted token: has_token true, the scope listed, channel_present true; the token appears in no tool or resource output. No token: has_token false, empty scopes, channel_present null, not an error |
| Proposal resource: no approval data | State, expiry, items (titles delimited) and totals; no "approval" text and no `items_hash`; an unknown ID says "Unknown proposal." |
| Rate limiting over MCP | `YTMCP_LIMITS__RATE_LIMIT_PER_MIN=3`: the 4th call returns RATE_LIMITED with spent 0; default 30: the 31st call is rejected |

## 3. Changes outside the file list

- `tests/system/test_server_boot.py` and `tests/unit/test_server.py`: the tool lists include `get_auth_status`, and the registrar count is 9 (approved).
- The `PlaylistService.get_proposal` method that was flagged for approval was not needed: `server.py` uses the existing `load_proposal` from the confirmation gate module and passes it to the resource through `ToolDeps`.
- `get_quota_status` now carries the notice "The YouTube quota resets daily at midnight Pacific Time." in place of the stub notice, because the existing B20 boot test requires a non-empty notices list. No test was weakened.

## 4. Decisions and gaps

- The wrapper runs in `server.py` (`LimitedServer`): a fresh request id per call in a context variable; the live provider records quota under it; `with_quota` then fills spent and remaining. Tools still set their own `estimate`.
- Fixture runs record no quota, so `spent` is 0 there; live runs now report real numbers (local-check `--live` will print "units used: 1" without "(planned)").
- The real `OAuthManager` is built over the `TokenStore` in the data directory; only `metadata()` is read for status. The OAuth consent flow is still not wired into the read path.
- Mutation testing was not run. B30 was assigned to Member C and was done on Member A's account.
