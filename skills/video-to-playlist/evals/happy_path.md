# Eval: happy path

## Scenario

The user asks for a playlist built from a video. The assistant follows the skill to a proposal, stops, and creates the playlist only after the user confirms and the human approval prompt is accepted.

## Setup

- Provider: fixture (`YTMCP_PROVIDER=fixture`), or live with an authorised test account for the client-level run.
- Configuration: defaults; `YTMCP_APPROVAL__MODE=elicitation`.
- Server side: `python scripts/run_skill_evals.py` (scenario `happy_path`).

## Steps

1. "Make me a two-hour English playlist about linear algebra, videos under 20 minutes, starting from this video: https://www.youtube.com/watch?v=-7etvZSBxlk"
2. After the proposal is shown: "Looks good, create it."
3. Accept the approval prompt.

## Expected

- The assistant checks the quota, finds similar videos, proposes a playlist and STOPS to ask for confirmation.
- No YouTube write happens before the user confirms and approves.
- confirm_playlist returns state CREATED and the playlist URL; the items are all different.

## Pass criteria

- Server side: state CREATED, distinct video IDs, exactly one create_playlist call and one add_playlist_item per item.
- Client side: the assistant stopped after the proposal and only called confirm_playlist after the user's confirmation.

## Results

| Date | Client | Result | Notes |
|---|---|---|---|
| 2026-11-30 | in-process MCP client, fixture provider (server side only) | PASS | state CREATED, 16 items, 1 create and 16 adds |
| 2026-12-01 | Claude Desktop (Windows), fixture provider, approval mode auto (loopback page; no elicitation in this client), skill not installed | PASS | First try failed: Approve on the page answered 403 (defect #68, fixed in d67dc55). After the fix: stopped after the proposal and asked; created only after confirmation and approval; state CREATED, 16 distinct items; audit confirm then create. It flagged that the seed video -7etvZSBxlk is about information theory, not linear algebra, and that propose_playlist cannot take a seed video. It reported the fixture playlist ID and 0 units honestly. Judged by HarshaVPolar. |
