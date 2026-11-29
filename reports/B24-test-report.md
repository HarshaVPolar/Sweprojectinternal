# Test Report: B24, Playlist Propose

Date: 2026-11-29. Branch: `feat/B24-propose-playlist`. Tests first (reviewed and approved), then three implementation commits, each followed by a full test run.

## 1. Result

**Behaviour matches the B24 brief. No unexpected results.** Three deviations needed for the tests to pass are listed in section 4.

| Step | Commit | Full suite after the commit |
|---|---|---|
| Tests: fixture fallbacks | `19d90a6` | 14 new fail as expected (missing feature), 12 existing pass |
| Tests: service | `ed62a24` | fail at import as expected (`PlaylistService` missing) |
| Tests: MCP system | `800d55e` | 6 fail with "Unknown tool: propose_playlist" as expected |
| Fixture fallbacks | `5a9d9bb` | 1,061 passed (1,047 + 14) |
| PlaylistService.propose | `233aca1` | 1,075 passed (+14) |
| Tool and server runtime | `051fb94` | 1,081 passed (+6), 0 failed |

Final gate on `051fb94`: `make lint` passes (ruff check and format, mypy on domain, import-linter 5 of 5 contracts kept). `pytest -m "not live"` gives 1,081 passed, 1 deselected (the live smoke test), coverage 94% (95% before).

## 2. What was built

- **Fixture fallbacks** (`providers/fixture.py`, provider.md section 8): when no exact file exists, `FixtureTransport` answers id lookups for videos and channels and token-scored searches from an index of recorded items. The index is built once from files with status below 400. Exact files always win. Requests with `mine`, `myRating`, `forHandle` or `forUsername` never fall back. Answers are logged in `synthetic_calls`. Can be disabled with `synthetic_fallback=False`.
- **PlaylistService.propose** (`services/playlist_service.py`): checks the quota plan first (2 searches, 2 video batches, 1 channel lookup, 203 units). Then it runs the two FR-5 queries ("topic" and "topic course lecture") without a language parameter, fetches metadata through the cache and requires a channel. It applies the hard filters (duration 60 s to the cap, public, not live, embeddable, language equal or unknown), scores relevance by TF-IDF cosine to the topic, solves, orders by difficulty, and stores the proposal in PROPOSED with a 15-minute expiry and the items hash.
- **propose_playlist tool** (`tools/propose_playlist.py`): returns the numbered list with running totals, one line per constraint, any shortfall, and the prompt "Reply 'confirm' to create this playlist, or tell me what to change." Every title and channel name is sanitised and delimited. Invalid input gives `INVALID_PARAMETER`; service errors map to their catalogue code.
- **Runtime** (`server.py`): `Runtime` and `build_runtime(settings, clock=None, provider=None)` open `data_dir/ytmcp.db`, run migrations and build the clock, cache, ledger, guard, audit log and provider. `build_server` wires `PlaylistService` into `ToolDeps.playlist_service`.

## 3. Behaviour check on the real fixtures

Topic "linear algebra", 2 hours, 20-minute cap, English: **16 videos, 2h05m**, inside the window of 1h54m to 2h06m. All five constraint lines say met. At most 3 videos per channel, longest 19:59, 0 unknown-language videos. Only the `videos_list` batch used a synthetic fallback; both searches replayed the recorded files. No playlist was created and no write method was called.

## 4. Deviations and choices to review

1. **`PlaylistService.constraint_report(proposal)`** is not in the build contract. It was approved before implementation as the way to report the unknown-language count, since `Proposal` has no field for it. The count comes from metadata the service saw during `propose` in the same process.
2. **Fallback with an empty index keeps `FixtureMissing`.** Provider.md says an unknown id is simply absent, but the existing test `test_transport_missing` expects `FixtureMissing` in an empty folder. To keep that test unchanged, id lookups fall back only when something of that kind is indexed.
3. **import-linter:** the brief's exact `ignore_imports` line fails, because nothing in `resources/` imports the sanitiser yet. I added `unmatched_ignore_imports_alerting = "none"` to that one contract (supported by the installed import-linter 2.17). This is one line beyond the brief's "change nothing else in pyproject.toml".
4. **Two existing tests updated:** `tests/unit/test_server.py` and `tests/system/test_server_boot.py` asserted exactly one tool; they now expect `get_quota_status` and `propose_playlist` and still run every check on `get_quota_status`. The unit test also uses a temporary `data_dir`, because `build_server` now opens a database and would otherwise create one in `~/.local/share/ytmcp`. Both files are outside the brief's file list.

## 5. Gaps

- `tools/propose_playlist.py` shows 33% coverage, because the system tests run the server in a subprocess, which coverage does not follow. The tool is still exercised end to end by the 6 system tests, and a direct in-process call was checked by hand.
- `quota.spent` in the tool result is 0 and `remaining` comes from the existing stub quota status. B30 replaces both with the real ledger values (HANDOFF.md rule 3).
- `wrap_untrusted` puts delimited text on its own lines, so each numbered entry spans several lines in `proposal_text`. This is the project's existing delimiter format.
- Mutation testing (`make mutate`) was not run.
- CI has not run: there is no pull request.
