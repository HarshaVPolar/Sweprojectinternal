# Test Report: B32, local-check Final

Date: 2026-11-30. Branch: `feat/B32-local-check-final`. Commits: `a4a9e4c` (tests, reviewed and approved), `3c4f893` (script), `27e97a0` (skill).

## 1. Result

**The script and skill meet the B32 brief.** One gap remains outside B32's file list (section 4).

| Check | Result |
|---|---|
| Local-check tests before the change | 8 failed as expected (old B21 message, missing functions); 24 passed |
| Local-check tests after: `tests/skill_eval`, `tests/unit/test_local_check.py`, `tests/system/test_local_check_script.py` | 32 passed |
| `make lint` | Pass |
| Full suite `pytest -m "not live"` | 1,164 passed (1,157 + 7), 1 deselected, 0 failed |
| `STRICT_SKILLS=1 validate_skills.py` | OK, 5 skills, 0 warnings |

## 2. Behaviour checks

| Brief condition | Evidence |
|---|---|
| The existing unit tests still pass | All of them pass. The one that expected the old B21 rejection message was updated as approved (section 3). |
| `--live` without `YT_API_KEY` returns 2 and names the variable | Real run: "--live needs the environment variable YT_API_KEY (a YouTube Data API key). Set it in your own terminal and run again.", exit 2. No step runs before this check. |
| `--live` with a stubbed server runs summarise_video and prints the units | With the server replaced by a fake session, `YTMCP_PROVIDER=live` is set and exactly one call `summarise_video {"video": <first recorded ID>}` is made. The step prints "units used: 1" and the run ends "local-check: PASS (4/4 steps)". The key value never appears in the output. A failed call fails the step and exits 1. |
| The default run needs no network | The script passes (`--skip-tests`, 3 of 3 steps) with `HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY` and the lower-case variants pointing to `127.0.0.1:9`, and without `YT_API_KEY`. |
| The skill passes strict validation and contains no STUB | Pass. It now documents `--live`, `YT_API_KEY`, the summarise_video call and its 1-unit cost. It adds rules never to ask for the key and to run `--live` only on request. |

Real default run: build, server start and read-only call all PASS. The four steps and the PASS, FAIL and SKIP output format are unchanged.

## 3. Approved changes outside the file list

1. `tests/unit/test_local_check.py::test_main_live_rejected` became `test_main_live_without_key_rejected`, and `tests/system/test_local_check_script.py::test_live_flag_rejected` became `test_live_flag_without_key_rejected`. Both still expect exit 2. They now expect the message to name `YT_API_KEY`, and run without that variable; before, a developer with the key set would have run live.
2. `tests/skill_eval/__init__.py` was added, because `tests/skill_eval/test_local_check.py` (the name the brief gives) clashes with `tests/unit/test_local_check.py` when neither folder is a package.

## 4. Gaps

- **Resolved after B32 (commits `391df06`, `925e392`):** `--live` could not reach YouTube because `server.create_provider` raised NotImplementedError for the live provider. It now builds `LiveYouTubeProvider`, and `RecordingProvider` for `recording`, with `YT_API_KEY` from the environment and live quota recorded in the ledger. Without a key or OAuth the server starts and answers AUTH_REQUIRED without any request. A real `--live` run with a key was not done here.
- "units used" shows the tool's `quota.spent`. That is 0 until B30, so a real run would print "1 (planned)".
- `mypy scripts/local_check.py` reports one error on line 73 (`TimeoutExpired.stdout` typing). It was there before B32 and is not part of CI, which checks only `src/ytmcp/domain`.
- B32 was assigned to Member B; HANDOFF.md now marks Member B's share done. Mutation testing was not run.
