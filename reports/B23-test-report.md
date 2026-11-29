# Test Report: B23, Ranker

Date: 2026-11-30. Branch: `feat/B23-ranker`. Commits: `29f0e9a` (tests, reviewed and approved), `faace5f` (ranker and traceability).

## 1. Result

**The ranker meets the B23 brief. No unexpected results.**

| Check | Result |
|---|---|
| Ranker tests before the ranker was written | failed at import, as expected |
| `tests/unit/test_ranker.py` after | 18 passed |
| `mypy src/ytmcp/domain` (strict) | no issues |
| Layer contracts and AST layer scan | 5 of 5 kept; 59 passed |
| `make lint` | Pass |
| Full suite `pytest -m "not live"` | 1,129 passed (1,111 + 18), 1 deselected, 0 failed |
| Coverage of `domain/ranker.py` | 100% (lines and branches) |

## 2. Worked examples reproduced (scoring.md sections 4 and 5)

| Example | Expected | Result |
|---|---|---|
| Video, all components (C 0.6, J 0.5, K 1, 600 s against 900 s, L 1) | 0.6708 | 0.6708 |
| Video, candidate without tags (J dropped) | 0.7134 | 0.7134 |
| Channel, all components (C 0.4, T 0.5, 0.1 against 0.2 uploads per day, 1,000,000 against 100,000 subscribers) | 0.445 | 0.445 |
| Channel, hidden subscriber count (Z dropped) | 0.4389 | 0.4389 |

## 3. Behaviour checks

- Weights are used as given; the score divides by the sum of the weights of the defined components only. When nothing is defined, the score is 0.
- Ties are broken by ID ascending; five shuffled orders of the same candidates give the same ranking; the seed is never returned; `limit` caps the list; empty input gives an empty list.
- Tags are compared lower-cased and trimmed. A different category or language gives 0, a missing one drops the component.
- Cadence is undefined below two upload dates; the span is at least one day. A hidden subscriber count drops size. Every dropped component adds a note.
- Field weights change the text cosine (description-heavy weights raise the score of a description-only match).
- Real fixtures: with the seed "Lecture 2: Linear Algebra", all of the top 5 are linear algebra lectures. This is the condition B26 tests at system level.

## 4. Approved choices

1. Besides the contract's `rank_videos` and `rank_channels`, the module exports the pure helpers `video_components`, `channel_components`, `combine` and `upload_rate`, so the worked examples can be checked from given component values.
2. Tag Jaccard is undefined when either side has no tags (scoring.md example and the B26 notice). Topic Jaccard keeps the general section 3 rule (undefined only when both are empty).

## 5. Notes

- The factors 4, 4 and 100 are formula constants from scoring.md, kept as module constants because `config/default.toml` has no keys for them. The weights come from `similarity.video` and `similarity.channel` through the caller.
- Candidates with a duplicated ID are both scored; callers (B26, B27) pass unique IDs.
- B23 was assigned to Member B in `HANDOFF.md`; it was done here and HANDOFF.md now marks it done.
- Mutation testing was not run; CI runs when the branch reaches `main`.
