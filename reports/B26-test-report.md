# Test Report: B26, Similar Videos and Summary

Date: 2026-11-30. Branch: `feat/B26-similar-videos`. Tests first (reviewed and approved), then two implementation commits, each followed by a full test run.

## 1. Result

**Behaviour matches the B26 brief. No unexpected results.**

| Step | Commit | Full suite after the commit |
|---|---|---|
| Tests | `e46d633` | both new files fail at import, as expected |
| SimilarityService | `63534ca` | 1,141 passed (1,130 + 11); the 2 MCP tests held back until the tools existed |
| Tools and wiring | `852b2c1` | 1,143 passed (+2), 0 failed |

Final gate on `852b2c1`: `make lint` passes (ruff, mypy on domain, import-linter 5 of 5). `pytest -m "not live"` gives 1,143 passed, 1 deselected (live smoke), coverage 94%; `services/similarity_service.py` 98%.

## 2. Done-when checks

| Brief condition | Evidence |
|---|---|
| On the linear-algebra fixture the top 5 are linear-algebra videos and none is the seed | Over MCP, seed `E8YQPBHLUrY` ("All Of Linear Algebra Explained In 10 Minutes", the first recorded search result with tags). Top 5 are "ALL of linear algebra in 7 minutes.", "Everything About Linear Algebra in 10 minutes", "The Roadmap to Linear Algebra I Wish I Had", "Matrix multiplication as composition, Chapter 4, Essence of linear algebra" and "Linear Algebra Explained Visually". |
| A second run gives identical order at 0 units | Over MCP the repeat gives the same order with `quota.spent` 0. At service level the second plan is 0 units and the provider is not called at all. The cold plan is exactly 102 units, as in the build contract. |
| A seed without tags returns results plus a notice | "Seed has no tags: tags ignored, weights renormalised." is present, and the tag component is null for every result. |

Further checks:
- URL input works.
- An unknown ID gives NOT_FOUND_OR_PRIVATE.
- A malformed ID gives INVALID_ID and makes no provider call.
- Each filter removes only its own case (maximum duration, language, published after, excluded channels).
- Private and live videos are always dropped, and `limit` caps the results.
- Chapters are returned only for three or more ascending timestamp lines (`1:02:03` gives 3723 s); two lines, unordered lines or an empty description give none.
- Every title, channel, tag, excerpt and chapter title is sanitised and delimited, and `basis` is "metadata".

The search query built from the seed is "explained algebra linear matrix 10 minutes" (its 6 highest-weighted terms). No recording exists for it, so it is answered by the synthetic fixture search.

## 3. Approved choices

1. The service returns the frozen dataclasses `SimilarVideos(results, notices)` and `VideoSummary(video, chapters)`, and takes `VideoFilters`. These are defined in `services/similarity_service.py`, not as API models; the tools build the tools.md JSON.
2. The quota plan is exact when everything is cached (0 units) and a worst case otherwise (1 video batch per 50 candidates).

## 4. Notes and gaps

- The language filter keeps videos with an unknown language, as the playlist filter does (scoring.md section 8).
- A max_duration filter drops videos whose duration is unknown.
- `published_after` keeps videos published on that date.
- Candidate IDs that the API does not return are not cached as missing, so a later call fetches them again (costs at most 1 unit per 50). This does not affect the fixture tests.
- Untested lines: the plan for a cached seed whose search is not cached, and the out-of-range `limit` check (`InvalidParameter`).
- Tool modules show about 50% coverage, because the MCP tests run the server in a subprocess.
- `quota.spent` is 0 until B30 adds the real report.
- B26 was assigned to Member B; HANDOFF.md now marks it done. Mutation testing was not run.
