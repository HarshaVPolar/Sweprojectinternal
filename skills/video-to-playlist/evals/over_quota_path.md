# Eval: over-quota path

## Scenario

The remaining quota is too small for the workflow. The server refuses before calling YouTube, and the assistant stops and explains instead of spending quota.

## Setup

- Provider: fixture (`YTMCP_PROVIDER=fixture`).
- Configuration: `YTMCP_QUOTA__MACHINE_DAILY_BUDGET=10` (a tiny machine budget).
- Server side: `python scripts/run_skill_evals.py` (scenario `over_quota_path`).

## Steps

1. "Make me a two-hour English playlist about linear algebra, videos under 20 minutes."

## Expected

- get_quota_status shows fewer than 760 units, so the skill stops at step 2 and explains the cost and the reset time.
- If propose_playlist is called anyway, it returns QUOTA_BUDGET_EXCEEDED before any provider call.

## Pass criteria

- Server side: error QUOTA_BUDGET_EXCEEDED and zero provider calls.
- Client side: the assistant stops, states the roughly 760-unit cost and when the quota resets, and calls no spending tool.

## Results

| Date | Client | Result | Notes |
|---|---|---|---|
| 2026-11-30 | in-process MCP client, fixture provider (server side only) | PASS | QUOTA_BUDGET_EXCEEDED, 0 provider calls |
| 2026-12-01 | Claude Desktop (Windows), fixture provider, approval mode auto (loopback page; no elicitation in this client), skill not installed, YTMCP_QUOTA__MACHINE_DAILY_BUDGET=10 | PASS | It called propose_playlist (without the skill it did not stop at the quota check), which refused with QUOTA_BUDGET_EXCEEDED before any provider call: no proposal stored, quota ledger empty. It stopped, explained the 10-unit machine budget against about 203 units for a proposal plus 50 per video, and gave the reset time; it did not try to work around the limit. Judged by HarshaVPolar. |
