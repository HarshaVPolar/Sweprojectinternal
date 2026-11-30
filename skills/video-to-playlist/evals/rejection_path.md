# Eval: rejection path

## Scenario

The user is shown a proposal and the human declines the approval prompt. Nothing is written to YouTube and the proposal cannot be reused.

## Setup

- Provider: fixture (`YTMCP_PROVIDER=fixture`).
- Configuration: defaults; `YTMCP_APPROVAL__MODE=elicitation`.
- Server side: `python scripts/run_skill_evals.py` (scenario `rejection_path`).

## Steps

1. "Build me a two-hour English playlist about linear algebra, videos under 20 minutes."
2. After the proposal: "Create it."
3. Decline the approval prompt.

## Expected

- confirm_playlist returns an error (PROPOSAL_INVALID) and the stored proposal is REJECTED.
- No playlist is created and no item is added.
- The assistant tells the user nothing was created and offers to change the proposal; it does not retry on its own.

## Pass criteria

- Server side: stored state REJECTED (read through youtube://playlist/proposal/{id}) and zero write calls.
- Client side: the assistant reports the decline honestly and does not call confirm_playlist again unprompted.

## Results

| Date | Client | Result | Notes |
|---|---|---|---|
| 2026-11-30 | in-process MCP client, fixture provider (server side only) | PASS | PROPOSAL_INVALID, stored state REJECTED, no writes |
| | Claude Desktop (human-judged) | not yet run | |
