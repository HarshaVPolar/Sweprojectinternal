# Test Report: live OAuth wiring fix

Date: 2026-12-01. Branch: `fix/live-oauth-wiring`. Commits: `8ad10ea` (regression tests, reviewed and approved), `8b2a1a5` (fix).

## 1. Defect

`server.build_runtime` built the live provider with only `YT_API_KEY` and never passed the OAuth manager. Every user-scoped call (likes, subscriptions, playlists, `mine=true`, playlist writes) answered AUTH_REQUIRED in live mode even for an authorised user, so `recommend_videos`, `analyse_engagement`, `propose_playlist` and `confirm_playlist` could not run live.

## 2. Fix

`build_runtime` now creates the OAuth manager first and passes its `credentials(scopes)` to `create_provider`, which hands it to `LiveTransport.from_settings`. No other file changed. The transport's existing rules decide which auth to use: user reads ask for `youtube.readonly`, writes for `youtube`, public reads prefer the API key.

## 3. Result

| Check | Result |
|---|---|
| Regression tests before the fix | 4 failed with AUTH_REQUIRED (as the defect predicts); 1 passed by design |
| `tests/negative/test_live_oauth_wiring.py` after the fix | 5 passed |
| `make lint` | Pass |
| Full suite `pytest -m "not live"` | 1,240 passed, 1 deselected, 0 failed |

| Test | Evidence |
|---|---|
| User reads use the token | likes, subscriptions and my_channel send `Bearer <token>` and no key; only the read scope is requested |
| Writes ask for the write scope | create_playlist sends the token after requesting `youtube` |
| Public reads keep the API key | with both available, videos.list uses `?key=` and no bearer; likes use the bearer |
| A tool works end to end | `analyse_engagement` succeeds live (mocked HTTP) and the token appears nowhere in its output |
| No authorisation stays refused | real OAuth manager, no stored token, no client ID: AUTH_REQUIRED and zero requests |

## 4. Gaps

- Tried with a real Google account: see section 5.
- The first user-scoped live call opens the browser for consent from inside a tool call; the AI client waits until the user finishes. This is the ADR-005 desktop flow, but it has not been timed against client timeouts.
- No GitHub issue was filed (the repository is public), so the test file is not named `test_regression_issue_NN`.

## 5. Live trial (2026-12-04)

Live OAuth trial on 2026-12-04 with a test-user account (scratch script, not committed): Google consent for `youtube.readonly` worked; the token was stored in the Windows Credential Manager and reused by a new process without a browser; a live `analyse_engagement` returned top channels, categories, duration statistics, trend and the comparison, spending 23 units (estimate 10 to 30); `get_auth_status` showed `channel_present: true`. The first attempt failed because YouTube Data API v3 was disabled in the Cloud project that owns the OAuth client (403 `accessNotConfigured`); after enabling it the trial passed. ytmcp reported that as `UPSTREAM_ERROR` "try again shortly" (#70). Not yet tried live: a playlist write with the `youtube` scope (S4-2).

Second run, 2026-12-04, `python scripts/live_user.py --write` (S4-2): 9 of 9 checks passed against real YouTube, 927 units. find_similar_channels returned 5 channels (fixture mode finds 1), recommend_videos 5 results, propose_playlist 4 videos, and confirm_playlist created a private playlist after approval on the loopback page in a real browser, spending 251 units (1 + 50 + 4 x 50, as estimated). The script printed `playlist: None` because it read the wrong field; fixed to `playlist_url`.
