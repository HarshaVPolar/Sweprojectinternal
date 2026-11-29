# Team Handoff: Remaining Build Items and Integration Seams

Repository: `HarshaVPolar/Sweprojectinternal`. Baseline: `main` at `e04c037` (B01 to B22 done, 1,047 tests passing, 95% coverage).

This file tells each member what they own, what they consume from the others, and how to merge without breaking each other. The specification of record stays the SRS, the Master Project Plan v3 section 5 and `docs/design/build-contract.md`; each item's brief is `docs/ai/briefs/Bxx.md`. If this file and a brief disagree, the brief wins.

## 1. Ownership

Each member works on their own machine and pushes from their own account. Reviews are done by one of the other two members (AGENTS.md).

| Member | Theme | Items | Requirements |
|---|---|---|---|
| A (HarshaVPolar) | Approval and playlist writes | B22 part 2, B24, B25, B31 | SEC-5, FR-5, SK-1 to SK-7 |
| B | Similarity | B23, B26, B27, B32 | FR-1, FR-2, SK-9 to SK-12 |
| C | Personal data, status and release | B28, B29, B30, B33 | FR-3, FR-4, QTA-6, UI-5, SEC-11, SK-8, TQ-7 |

Status: B22 (gate and loopback approval page) is complete on `main`; `LoopbackApprovalServer` is ready for B25 to wire into `server.py`. Test report: `reports/B22-part2-test-report.md`.

## 2. Order and dependencies

```
Wave 1 (start now):   B22p2 (A)    B23 (B)        B29 (C)
Wave 2:               B24 (A)      B26, B32 (B)   B30 (C, needs B22)
Wave 3:               B25 (A)      B27 (B)        B28 (C, needs B23)
Wave 4:               B31 (A, needs B24, B25, B26)
Wave 5:               B33 (C, needs B31)
```

Cross-member blockers: B28 waits for B23 (B). B30 waits for B22 (A). B31 waits for B26 (B). B33 waits for B31 (A). Merge those upstream items first.

## 3. Integration seams (who provides, who consumes)

Signatures below are from the briefs. Do not change them without agreeing with the consumers.

### 3.1 Domain (pure, mypy strict)

| Provider | Contract | Consumers |
|---|---|---|
| B23 (B) `domain/ranker.py` | `rank_videos(seed, cands, w, limit, *, field_weights=(3, 2, 1)) -> list[ScoredVideo]`; `rank_channels(...) -> list[ScoredChannel]`. Video weight keys: text, tag, category, duration, language. Channel keys: text, topic, cadence, size. Sorted by score desc, then id asc; seed never returned; `components` value `None` means dropped and renormalised. | B26, B27 (B), B28 (C), B24 relevance (A, scoring.md section 8) |
| B28 (C) `domain/taste_profile.py` | `build_taste_profile(sources, now, weights, half_life_days, top_n=20) -> TasteProfile`; `mmr_select(candidates, vectors, channel_of, limit, per_channel_cap, lam) -> list[ScoredVideo]` | B28 only |
| B29 (C) `domain/stats.py` | `EngagementItem`, `top_channels`, `category_distribution`, `trend`, `duration_stats`, `compare_periods` | B29 only |

`ScoredVideo`, `ScoredChannel`, `TasteProfile`, `QuotaReport` and `ToolResult` already exist in `src/ytmcp/models.py`. Do not add fields to them.

### 3.2 Services

| Owner | Class and methods | Notes |
|---|---|---|
| A | `ConfirmationGate` (done), `LoopbackApprovalServer` in `infra/approval_server.py` (B22p2) implementing the `ApprovalPage` protocol: `start(proposal_id, summary, value, decide) -> url`, `stop(proposal_id)`, `is_active(proposal_id)` | Only the gate writes `approval_state`. Never return the page URL or nonce from a tool. |
| A | `PlaylistService(provider, guard, conn, clock, settings, cache=None, uuid_factory=uuid.uuid4)`: `propose(req) -> Proposal` (B24), `async confirm(proposal_id)` (B25) | Only caller of `create_playlist` and `add_playlist_item`. |
| B | `SimilarityService(provider, guard, cache, clock, settings)`: `similar_videos`, `summarise` (B26), `similar_channels` (B27) | Searches cached 24 h; a repeat call costs 0 units. |
| C | `RecommendationService.recommend(limit, sources, filters)` (B28), `EngagementService.analyse(period, compare_to, dimensions, top_k, granularity)` (B29) | Raise `EmptyProfile` / `AuthRequired` per brief. |

Every service: build a plan, `QuotaGuard.check(plan, request_id)`, execute, record. Services import only domain, providers.base, infra, models, errors and config (import-linter enforces this).

### 3.3 Shared wiring files (conflict hot spots)

These files are edited by almost every item from B24 to B30:

| File | What each item adds |
|---|---|
| `src/ytmcp/server.py` | B24 creates the frozen dataclass `Runtime` and `build_runtime(settings, clock=None, provider=None)` (db + migrations, clock, cache, ledger, guard, audit, provider). Everyone else adds their service to `Runtime` and their registrar. B25 wires the gate and `settings.approval.mode`. B30 wraps every tool with `RateLimiter.acquire("default")`. |
| `src/ytmcp/tools/__init__.py` | Each tool adds one field to `ToolDeps` (today it only has `quota_status`). B30 adds the shared quota report helper. |
| `src/ytmcp/providers/fixture.py` | Fixture fallbacks of `docs/design/provider.md` section 8. Whoever lands first of B24 and B26 implements them, with tests in `tests/integration/test_fixture_provider.py`; the other rebases. |
| `pyproject.toml` | import-linter contracts or coverage entries for new modules. |

Rules for these files:
1. Add, do not reorder. Append your `ToolDeps` field and your registrar at the end, keep the existing ones untouched.
2. Until B24 merges `Runtime`, do not invent your own; build your service in tests with fakes, and wire it in a follow-up commit after rebasing.
3. Until B30 merges the quota report helper, fill `ToolResult.quota` from `QuotaGuard` the same way the existing `get_quota_status` tool does; B30 then replaces it in one place.
4. Merge PRs that touch these files one at a time. Before opening yours: `git fetch && git rebase origin/main`, rerun `make lint test`.

### 3.4 Tool boundary rules (all members)

- All YouTube text goes through `domain/sanitiser.py` and is wrapped in the `[[UNTRUSTED_YOUTUBE_TEXT]]` delimiters before it leaves a tool.
- Tools return `ToolResult` through `render_result`; errors use the catalogue in `errors.py`.
- Tools import only services, models, errors and `ytmcp.tools`.
- Video URLs are `https://www.youtube.com/watch?v=<id>`; playlist URLs `https://www.youtube.com/playlist?list=<id>`.

## 4. Per-item checklist

1. Branch `feat/Bxx-name` from fresh `main`. One build item per branch, about 300 changed lines; split larger items into several PRs (tests PR, service PR, tool and wiring PR).
2. Write the acceptance tests from the brief first, push, and stop for review by another member.
3. Implement, then `make lint test` (ruff, mypy on domain, import-linter, pytest).
4. Conventional Commit messages that reference the item and requirement IDs, for example `feat(services): add similarity service (B26, FR-1.1)`.
5. Add the traceability row in `docs/traceability.md` and the Explain-back in the PR description.

## 5. Setup and gotchas

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
pre-commit install
make lint test
```

- The pre-commit hooks call `python`, so activate the virtualenv before `git commit` or the hooks fail with "Executable `python` not found".
- Tests share helpers through `tests/conftest.py` and plain modules in `tests/` (for example `tests/loopback_helpers.py`); `tests/` has no `__init__.py`, so import them by module name.
- Run `pytest -m "not live"`; the live smoke test needs `YT_API_KEY` and `YTMCP_RUN_LIVE_SMOKE=1` and never runs in PR CI.
- Never commit `.env`, `client_secret*.json`, `token*.json` or real user data. Fixtures are synthetic.
