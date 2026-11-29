# Test Report: B25, Playlist Confirm and Resume

Date: 2026-11-29. Branch: `feat/B25-confirm-playlist`. Tests first (reviewed and approved), then two implementation commits, each followed by a full test run.

## 1. Result

**Behaviour matches the B25 brief and the build contract's state machine. No unexpected results.** The approved deviations are listed in section 4.

| Step | Commit | Full suite after the commit |
|---|---|---|
| Tests: system | `084051c` | 11 new fail as expected (no `gate` argument, no tool) |
| Tests: negative | `db44c5f` | 7 new fail as expected |
| PlaylistService.confirm and resume | `b8f2634` | 1,096 passed (1,081 + 15); the 3 MCP tests held back until the tool existed |
| confirm_playlist tool and gate wiring | `11f24db` | 1,099 passed (+3), 0 failed |

Final gate on `11f24db`: `make lint` passes (ruff check and format, mypy on domain, import-linter 5 of 5 contracts kept). `pytest -m "not live"` gives 1,099 passed, 1 deselected (live smoke), coverage 94%. No database or key file was written outside the test temp folders.

## 2. What was built

- **`PlaylistService.confirm(proposal_id, ctx)`**, async:
  - **Approval:** loads the proposal and asks the gate for the human approval. Pending raises `ApprovalPending`; declined sets REJECTED and raises `ProposalInvalid` ("declined by the user"). It then consumes the approval; the gate writes the audit entry `confirm`.
  - **Quota:** checks the plan of channels_list 1, playlists_insert 1 and playlist_items_insert per item, then sets CONFIRMED.
  - **Create:** requires a channel and creates the playlist with the request title, or the topic plus " (curated)", and the requested visibility. It adds the items in order, setting `added_ok` after each.
  - **Outcomes:** all added gives CREATED with audit `create`. A failure after the playlist exists gives PARTIALLY_CREATED with the progress in the notices; `QuotaExhausted` also marks the day exhausted. A failure before the playlist exists gives FAILED with audit `fail`.
  - **Resume (PARTIALLY_CREATED):** lists the playlist first (1 unit) and marks the items already present. It then needs a new approval (audit `resume`) and adds only the missing items.
  - **Threads:** all provider calls run in a worker thread.
- **`confirm_playlist` tool:**
  - Adapts the MCP SDK `Context` to the gate's `ApprovalContext`, using the elicitation capability and an `approve` checkbox schema.
  - Returns `state`, `playlist_url`, `items_added` and `items_missing`.
  - Catalogue errors map to the envelope. A partial creation is reported as `UPSTREAM_ERROR`, with the progress in `data` and `notices`.
- **Server wiring:** `ConfirmationGate` is built with the per-install secret in `data_dir/gate.key`, `approval.mode`, `LoopbackApprovalServer` for the oob mode, the audit log and the proposal TTL. It is passed to `PlaylistService`.

## 3. Behaviour checks

| Brief requirement | Test | Result |
|---|---|---|
| Happy path: CREATED, 8 items, audit confirm then create, URL returned | `test_happy_path_creates_playlist` | Pass |
| Decline gives REJECTED and zero writes | `test_decline_rejects_without_writes`, MCP decline | Pass |
| oob gives APPROVAL_PENDING without nonce or address, succeeds after approval | `test_oob_pending_then_success` (real loopback page), `test_mcp_oob_pending_has_no_address` | Pass |
| Expired and altered proposals give PROPOSAL_INVALID | `test_expired_proposal_is_invalid`, `test_altered_items_are_invalid` | Pass |
| Over budget raises QuotaBudgetExceeded with zero writes | `test_over_budget_raises_before_writes` | Pass |
| No channel gives FAILED, CHANNEL_REQUIRED, no retry | `test_no_channel_fails_without_retry`, `test_signup_required_on_insert_is_not_retried` (1 create attempt) | Pass |
| Failure on the 5th insert gives PARTIALLY_CREATED with 4 items; resume needs a new approval and adds only the 4 missing; 8 distinct items, no duplicate | `test_failure_on_fifth_insert_then_resume` | Pass |
| A lost insert response causes no duplicate on resume | `test_resume_after_lost_response_has_no_duplicate` | Pass |
| QuotaExhausted marks the day exhausted | `test_quota_exhausted_marks_the_day` | Pass |
| End to end over MCP: propose, approve in the client dialog, CREATED with playlist URL | `test_mcp_confirm_with_elicitation_accept` | Pass |

One problem was found and fixed during implementation: the tool's context parameter was first typed `Any`, so the MCP SDK did not inject its `Context`. Elicitation was then never offered and the tool fell back to the browser approval. The MCP accept test caught this; the parameter is now typed as the SDK's `Context`.

## 4. Approved deviations and choices

1. **Signature:** `confirm(proposal_id, ctx)` instead of the contract's `confirm(proposal_id)`, because the human approval needs the MCP context. `gate` and `audit` are optional keyword-only constructor arguments, so propose is unchanged.
2. **Partial creation** is returned by the service as a `ConfirmResult` and shown by the tool as `UPSTREAM_ERROR`, with the progress in `data` and `notices`. When the cause was `QuotaExhausted`, the code is still `UPSTREAM_ERROR`, because `ConfirmResult` has no error-code field; the day is still marked exhausted.
3. **Test isolation:** the MCP tests set `BROWSER=true`, so the oob mode never opens a real browser window.
4. **Write-scope check:** left out, because B25's own steps do not list it and the fixture provider has no OAuth. It needs a follow-up when the OAuth manager is wired into the server (B30 wires `get_auth_status`).
5. **Tool-count tests** (`test_server.py`, `test_server_boot.py`) now expect three tools.

## 5. Gaps

- `tools/confirm_playlist.py` shows 41% coverage, because the MCP tests run the server in a subprocess, which coverage does not follow. The accept, decline and pending paths are covered end to end; the partial-creation envelope is covered only at service level.
- Three defensive service paths have no test: no gate configured, a PARTIALLY_CREATED row without a playlist ID, and `QuotaExhausted` raised by `create_playlist` itself.
- A declined resume leaves the proposal in PARTIALLY_CREATED (the playlist exists). The brief only defines REJECTED for a first-time decline.
- `quota.spent` is 0 and `remaining` comes from the stub quota status until B30.
- Mutation testing (`make mutate`) was not run. CI runs once the branch reaches `main` or a pull request.
