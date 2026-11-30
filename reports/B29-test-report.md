# Test Report: B29, Engagement analysis

Date: 2026-11-30. Branch: `feat/B29-engagement`. Commits: `1f14098` (tests, reviewed and approved), then the stats, service and tool commits.

## 1. Result

**B29 meets its brief.** All acceptance tests pass.

| Check | Result |
|---|---|
| New tests before the change | Both files failed at import, as expected |
| `tests/unit/test_stats.py` | 10 passed |
| `tests/system/test_fr4.py` | 11 passed |
| `make lint` (ruff, mypy on domain, import-linter) | Pass, 5 contracts kept |
| Full suite `pytest -m "not live"` | 1,214 passed, 1 deselected, 0 failed |

## 2. Behaviour checks

| Brief condition | Evidence |
|---|---|
| Duration buckets, lower bound inclusive | 299 s is under 5, 300 s is 5-10, 2,399 s is 20-40, 2,400 s is 40 or more |
| Quartiles (inclusive method) | [60, 120, 180, 240, 300] gives q1 120, median 180, q3 240; one value gives that value; empty gives zeros |
| Categories | Count and percent to one decimal, "Unknown" when missing, sum about 100 |
| Trend gap filling | Month and ISO week (2025-W52, 2026-W01, 2026-W02), empty buckets filled |
| Period comparison | abs and rel change; rel change is None when the previous value is 0; "none" skips it |
| Period "all" | No comparison, plus a notice |
| timestamp_used and limitations | Present in every report; the limitations text is the exact contract text |
| Empty period | Clock in 2040: zeros, empty lists and "No activity in this period.", not an error |
| All analysis local | No provider write call; quota plan 24 units (10 to 30 allowed) |
| AUTH_REQUIRED | Raised when the provider refuses |
| Tool over MCP | Envelope has statistics, comparison, timestamp_used, limitations and narrative; channel titles wrapped as untrusted text |

Sample run (last 365 days, fixtures, clock 2026-07-15): "44 liked videos, 32 playlist items and 39 new subscriptions. Likes changed by +24 against the previous period." Categories: Education 50.0, Music 25.0, Science & Technology 25.0.

## 3. Approved changes outside the file list

- `tests/system/test_server_boot.py` and `tests/unit/test_server.py`: the exact tool lists now include `analyse_engagement`, and the registrar count is 8. This is the expected update for a new tool.

## 4. Decisions and gaps

- The comparison metrics are the counts per source: likes, playlist_items and subscriptions.
- Top channels include subscribed channels with no likes or playlist items (count 0); they sort last.
- Playlists are capped at 10 to keep the plan inside 30 units; video categories are read for region US and cached 7 days.
- The narrative is one short generated sentence; `quota.spent` is 0 until B30.
- `pyproject.toml` needed no change. Mutation testing was not run.
- B29 was assigned to Member C and was done on Member A's account.
