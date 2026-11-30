# Test Report: B28, Recommendations

Date: 2026-11-30. Branch: `feat/B28-recommendations`. Commits: `f471152` (tests, reviewed and approved), `187afe0` (taste profile and MMR), then the service and tool commits.

## 1. Result

**B28 meets its brief.** All acceptance tests pass.

| Check | Result |
|---|---|
| New tests before the change | Both files failed at import, as expected |
| `tests/unit/test_taste.py` | 12 passed |
| `tests/system/test_fr3.py` | 10 passed |
| `make lint` (ruff, mypy on domain, import-linter) | Pass, 5 contracts kept |
| Full suite `pytest -m "not live"` | 1,193 passed, 1 deselected, 0 failed |

## 2. Behaviour checks

| Brief condition | Evidence |
|---|---|
| Decay 1, 0.7071, 0.5, 0.25 | Parametrised test on centroid ratios; future times count as age 0 |
| Weighted centroid, renormalised when a source is empty | Hand-made sources give 0.5 : 0.3 (likes, playlists) and 0.3 : 0.2 (playlists, subscriptions), unit length |
| Top terms by weight, ties alphabetical; at most 20 | Tested |
| All sources empty | `ValueError` in the domain; `EMPTY_PROFILE` from the service on a fixture copy with no likes, subscriptions or playlists |
| MMR lambda formula, channel cap, ties by id | Worked example: lambda 0.7 picks a, c, b; lambda 1.0 picks a, b, c |
| No liked or playlist video in the results | Tested; the test also checks the searches did return such videos, so the exclusion is exercised |
| At most 2 per channel in the top 10 | Tested; on the fixtures the 10 results come from 10 channels |
| because: 1 to 3 titles, sanitised | Service returns raw titles; the tool wraps each in the untrusted delimiters (checked over MCP) |
| sources=["likes"] changes the result | Tested |
| AUTH_REQUIRED | Service with a refusing provider, and the tool over MCP with the live provider and no key |
| Quota plan at most 250 | Planned 243 units with all sources (user reads 39, 2 searches 200, candidate videos 4) |

Sample run on the fixtures: the top results are linear algebra and Python videos, each with "because" titles such as "Linear algebra lesson 1: vectors and matrices".

## 3. Approved changes outside the file list

- `tests/system/test_server_boot.py` and `tests/unit/test_server.py`: the exact tool lists now include `recommend_videos`, and the registrar count is 7. This is the expected update for a new tool, not a weakening.

## 4. Decisions and gaps

- The channel cap (2) applies to the whole result list, not only the top 10, because `mmr_select` has no separate top-10 parameter.
- `topic` is prefixed to both search queries; `exclude_channels` exists in `RecFilters` but the tool schema in docs/api/tools.md has no such parameter, so the tool never sets it.
- Exclusions cover what was read: with `sources=["likes"]`, playlist videos are not read and so not excluded.
- A subscription is described by its channel title only, so a "because" title can be a channel name with little overlap.
- `quota.spent` is 0 until B30. `providers/fixture.py` and `pyproject.toml` needed no change. Mutation testing was not run.
- B28 was assigned to Member C and was done on Member A's account.
