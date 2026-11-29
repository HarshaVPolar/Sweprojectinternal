# Test Report: B27, Similar Channels

Date: 2026-11-30. Branch: `feat/B27-similar-channels`. Tests first (reviewed and approved), then three implementation commits, each followed by a full test run.

## 1. Result

**Behaviour matches the B27 brief.** One bug in the B24 fixture fallback came up during implementation and is fixed here (section 3).

| Step | Commit | Full suite after the commit |
|---|---|---|
| Tests | `214eb50` | 12 new fail as expected (no `similar_channels`, no tool) |
| Fixture index fix | `f8e3215` | run together with the next commit |
| SimilarityService.similar_channels | `79c2146` | 1,154 passed (1,143 + 1 fixture regression + 10); the 3 MCP tests held back until the tool existed |
| find_similar_channels tool | `6ab0638` | 1,157 passed (+3), 0 failed |

Final gate on `6ab0638`: `make lint` passes (ruff, mypy on domain, import-linter 5 of 5). `pytest -m "not live"` gives 1,157 passed, 1 deselected (live smoke), coverage 93%; `services/similarity_service.py` 96%.

## 2. Done-when checks

| Brief condition | Evidence |
|---|---|
| The three URL forms give the same channel ID | `/channel/UC4a-Gbdw7vOaccHmFo40b9g`, `/@khanacademy` and `/user/khanacademy` all resolve to Khan Academy's ID (service level), and give identical results over MCP. |
| The seed is never in the results | Checked over MCP and at service level. |
| The cold cost is at most 350 units | The planned cost is reported in `quota.estimate`: 237 units for an ID, handle or username, 336 for a custom `/c/` URL, plus 4 with `exclude_subscribed`. The tools.md estimate is about 210. |
| A hidden subscriber count is handled | With a stand-in provider that hides every candidate's count, the size component is null with a note, and ranking still works. |

Other checks:
- Results are sorted by score.
- `shared_topics` is the intersection of the topic IDs.
- There are 1 to 3 example videos per result, all from the candidate's own channel.
- Titles are delimited.
- A custom URL adds the notice "Channel resolved through a search; use the @handle for a cheaper lookup."
- `exclude_subscribed` reads the subscriptions only when set, and removes a subscribed channel.
- An unknown handle gives NOT_FOUND_OR_PRIVATE after only the handle lookup.
- Four kinds of malformed input give INVALID_ID with no provider call and no quota check.

Real fixtures:

| Seed | Similar channel found |
|---|---|
| Khan Academy | MIT OpenCourseWare |
| MIT OpenCourseWare | 3Blue1Brown |
| 3Blue1Brown (custom URL) | MIT OpenCourseWare |

Each seed gets only one result, because only three channels are recorded and the synthetic search does not link every pair. With the live API the candidate pool is larger.

## 3. Bug found and fixed (B24 fallback)

The recordings of handle and username lookups (`part=id`) contain bare `{"id": ...}` channel items. The fallback index kept the first item it saw per ID, so for Khan Academy the bare item from `@khanacademy` hid the full recorded channel, and mapping failed with "Missing required field 'snippet'". A full item now replaces a bare one. `test_fallback_prefers_full_items_over_bare_ids` covers it; its file names sort the bare file first, so it fails without the fix.

## 4. Approved choices and changes during implementation

1. `similar_channels` returns `SimilarChannels(seed_id, results, notices, estimated_units)`, with `ChannelMatch(profile, scored, shared_topics, examples)` per result. These are service dataclasses, not API models.
2. The tool reports the planned units in `quota.estimate`.
3. The whole plan is checked once before any call.
4. A candidate without a readable uploads list stays in, with an empty profile.
5. **Change during implementation:** candidates are looked up first (2 channel batches) and then capped to the first 15 that exist. Capping before the lookup let unknown IDs fill the 15 slots. This adds 1 unit to the plan compared with the design as approved.

## 5. Gaps

Untested service lines:
- a candidate whose uploads list raises NOT_FOUND_OR_PRIVATE (section 4, item 4);
- a resolved ID that returns no channel;
- the out-of-range `limit` check.

The custom-URL plan line is exercised only over MCP, which coverage does not follow.

Also not covered:
- `exclude_subscribed` was tested with a fake provider; it was not tested with the recorded synthetic subscriptions or with AUTH_REQUIRED, because the fixture provider has no OAuth.
- Channel metadata is not cached, so a repeat call is not free (FR-2 does not require it).
- `quota.spent` stays 0 until B30.
- B27 was assigned to Member B; HANDOFF.md now marks it done. Mutation testing was not run.
