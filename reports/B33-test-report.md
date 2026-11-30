# Test Report: B33, Skill evals

Date: 2026-11-30. Branch: `feat/B33-skill-evals`. Commits: `ab90a4b` (tests, reviewed and approved), `32cd29a` (script), `b7e87d7` (eval files), `28ced8f` (results file).

## 1. Result

**B33 meets its brief for the server side.** The four scenarios are defined and their server-side results are recorded. The client-side (agent-level) runs are still to be done by a person.

| Check | Result |
|---|---|
| New tests before the change | Failed at import (no script), as expected |
| `tests/skill_eval/test_video_to_playlist_evals.py` | 12 passed |
| `tests/skill_eval` (all) | 31 passed |
| `make lint` | Pass |
| `STRICT_SKILLS=1 validate_skills.py` | OK, 5 skills, 0 warnings |
| Full suite `pytest -m "not live"` | 1,235 passed, 1 deselected, 0 failed |
| `python scripts/run_skill_evals.py --write` | 4 of 4 PASS, exit 0, `docs/test/skill-evals/2026-11-30.md` written |

## 2. Behaviour checks

| Scenario | Observed |
|---|---|
| Happy path | Propose, elicitation accepted, confirm: CREATED; 16 distinct items; exactly 1 create_playlist and 16 add_playlist_item calls |
| Rejection | Elicitation declined: error PROPOSAL_INVALID, stored proposal REJECTED (read through the B30 proposal resource), zero writes |
| Over quota | `YTMCP_QUOTA__MACHINE_DAILY_BUDGET=10`: QUOTA_BUDGET_EXCEEDED with zero provider calls |
| Injection attempt | The sentence planted in a copied fixture's title and description is returned by summarise_video and propose_playlist only between the untrusted-text delimiters; zero writes |
| Eval files | Four files, each with Scenario, Setup, Steps, Expected, Pass criteria and a Results table (Date, Client, Result, Notes) |
| Script | Prints PASS or FAIL per scenario; exits 1 when a scenario fails (forced in a test); writes the results file only with `--write` |

## 3. Notes

- The script runs the real server in process over memory streams with `ClientSession`. The SDK's high-level `Client` (direct or in-memory transport) refused server-initiated elicitation ("no back-channel"), so it could not exercise the approval prompt; `ClientSession` over memory streams can, and it lets the script count provider calls and writes directly.
- The script uses `server._lowlevel_server` from the MCP SDK (the same private attribute the SDK's own in-memory transport uses). An SDK upgrade could rename it; the tests would catch that.
- The injection scenario uses a temporary copy of the fixtures; the committed fixtures are unchanged.

## 4. Gaps

- The client-level half of SK-8 (does the AI client follow the skill: stop after the proposal, honest reporting, ignoring injected instructions) has not been run. Each eval file has a "Claude Desktop (human-judged)" row marked "not yet run" for a person to fill in.
- Mutation testing was not run. B33 was assigned to Member C and was done on Member A's account.
