# Team Handoff: Remaining Build Items and Integration Seams

Repository: `HarshaVPolar/Sweprojectinternal`. Baseline: `main` at `04f8ed1` (B01 to B22, B24, B25 and B31 done; 1,111 tests passing, 94% coverage).

This file tells each member what they own, what they consume from the others, and how to merge without breaking each other. The specification of record stays the SRS, the Master Project Plan v3 section 5 and `docs/design/build-contract.md`; each item's brief is `docs/ai/briefs/Bxx.md`. If this file and a brief disagree, the brief wins.

## 1. Ownership

Each member works on their own machine and pushes from their own account. Reviews are done by one of the other two members (AGENTS.md).

| Member | Theme | Items | Requirements |
|---|---|---|---|
| A (HarshaVPolar) | Approval and playlist writes | B22 part 2, B24, B25, B31 | SEC-5, FR-5, SK-1 to SK-7 |
| B | Similarity | B23, B26, B27, B32 | FR-1, FR-2, SK-9 to SK-12 |
| C | Personal data, status and release | B28, B29, B30, B33 | FR-3, FR-4, QTA-6, UI-5, SEC-11, SK-8, TQ-7 |

Status:

| Member | Done on `main` | Remaining |
|---|---|---|
| A | B22 part 2, B24, B25, B31 (all items) | none; available for reviews |
| B | B23, B26, B27, B32 (all done on Member A's account) | none |
| C | B28, B29, B30 (done on Member A's account) | B33 |

Test reports for the finished items are in `reports/` (`B22-part2`, `B24`, `B25`, `B31`). Section 3.5 lists what they give you.

## 2. Order and dependencies

```
Done:                 B22p2, B24, B25, B31 (A)
Done:                 B23, B26, B27, B32 (Member B's items)
Done:                 B28, B29, B30 (Member C's items)
Last:                 B33 (C, needs B31, which is done, and B26 for the happy path)
```

Cross-member blockers: none left. B23 and B26 are done, so B28 and B33 can start; the video-to-playlist skill now runs end to end.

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
| `src/ytmcp/server.py` | Done (B24, B25): `Runtime` and `build_runtime(settings, clock=None, provider=None)` give `settings, clock, conn, cache, ledger, guard, audit, provider`; `build_server` builds the `ConfirmationGate` and `PlaylistService` from it. You add: build your service in `build_server` from `rt.*` the same way, pass it into `ToolDeps`, and append your registrar to `TOOL_REGISTRARS`. Done (B30): `build_server` registers tools through `LimitedServer`, which runs `RateLimiter.acquire("default")` first and fills `quota.spent` and `quota.remaining` afterwards. `build_server(settings, clock=None, *, provider=None, oauth=None)` takes fakes for tests. |
| `src/ytmcp/tools/__init__.py` | `ToolDeps` has `quota_status` and `playlist_service`. Add one optional field per service (default `None`, type imported under `TYPE_CHECKING` like `playlist_service`). Done (B30): `with_quota` and `rate_limited` build the quota report; tools need not compute spent or remaining. |
| `src/ytmcp/providers/fixture.py` | Done (B24): the provider.md section 8 fallbacks exist, including channel search for B27. Do not reimplement them. |
| `pyproject.toml` | The sanitiser exception for tools and resources is already in the "tools and resources use services only" contract (with `unmatched_ignore_imports_alerting = "none"`). Add nothing for it. |
| `tests/unit/test_server.py`, `tests/system/test_server_boot.py` | Both list the registered tool names. Add your tool name to both lists when you register a tool. |

Rules for these files:
1. Add, do not reorder. Append your `ToolDeps` field and your registrar at the end, keep the existing ones untouched.
2. Use `Runtime`; do not build a second database connection, cache or guard.
3. Until B30 merges the quota report helper, fill `ToolResult.quota` from `QuotaGuard` the same way the existing `get_quota_status` tool does; B30 then replaces it in one place.
4. Merge PRs that touch these files one at a time. Before opening yours: `git fetch && git rebase origin/main`, rerun `make lint test`.

### 3.4 Tool boundary rules (all members)

- All YouTube text goes through `domain/sanitiser.py` and is wrapped in the `[[UNTRUSTED_YOUTUBE_TEXT]]` delimiters before it leaves a tool.
- Tools return `ToolResult` through `render_result`; errors use the catalogue in `errors.py`.
- Tools import only services, models, errors and `ytmcp.tools`.
- Video URLs are `https://www.youtube.com/watch?v=<id>`; playlist URLs `https://www.youtube.com/playlist?list=<id>`.

### 3.5 What Member A delivered (use these)

- **Fixture fallbacks** (`providers/fixture.py`): any `videos_list` or `channels_list` by `id`, and any `search_list` of type video or channel, is answered from the recorded fixtures when no exact file matches. `FixtureTransport.synthetic_calls` lists those answers for assertions. An unknown id is simply absent, but an empty fixture folder still raises `FixtureMissing`. Exact recordings exist for "linear algebra", "linear algebra course lecture", "python programming tutorial" and the channel search "3blue1brown".
- **`PlaylistService`** (`services/playlist_service.py`): `propose(req)`, `constraint_report(proposal)` and `async confirm(proposal_id, ctx)`. Helpers `mmss(seconds)` and `format_hm` are exported for tools, which may not import `ytmcp.domain` directly.
- **Tool template:** `tools/propose_playlist.py` shows the pattern every tool should follow: validate input into a model (`INVALID_PARAMETER` on error), call the service, map `YtmcpError` to the envelope with `err.code`, `err.message` and `err.next_step`, and wrap each YouTube string with `wrap_untrusted(sanitise_text(...))`.
- **SDK context:** a tool that needs the MCP context must annotate the parameter with the SDK's `Context` type (see `tools/confirm_playlist.py`); with `Any` the SDK does not inject it.
- **Approval:** `ConfirmationGate` and `LoopbackApprovalServer` are wired in `server.py`. Resources that show a proposal (B30) must never expose `approval_state` or `approval_hash`.
- **Test helpers:**
  - `make_proposal_row` (in `tests/conftest.py`) inserts a stored proposal.
  - `tests/confirm_helpers.py` builds a database, clock, gate and service.
  - `tests/loopback_helpers.py` drives the approval page over HTTP.
  - B33's evaluation runner can reuse all three.
- **MCP system tests:** start the server with `YTMCP_DATA_DIR` set to a temporary folder (`build_server` now opens a database there) and `BROWSER=true` (so the oob mode never opens a real browser). `ClientSession(..., elicitation_callback=...)` makes the client advertise elicitation; see `tests/system/test_fr5_confirm.py`.
- **Ranker** (`domain/ranker.py`, B23): `rank_videos` and `rank_channels` as in section 3.1, plus the pure helpers `video_components`, `channel_components`, `combine` and `upload_rate`. Pass the weights from `settings.similarity.video.model_dump()` or `settings.similarity.channel.model_dump()`, and the field weights from `similarity.field_weight_*`. Tag similarity is undefined when either video has no tags; B26 adds its notice for a seed without tags.
- **SimilarityService** (`services/similarity_service.py`, B26): `similar_videos(video, limit, filters)` returns `SimilarVideos(results, notices)` and `summarise(video)` returns `VideoSummary(video, chapters)`; `VideoFilters` holds the local filters. Videos are cached under `video:<id>` (shared with PlaylistService), searches under `search:video:<n>:<query>`. `similar_channels(channel, limit, exclude_subscribed)` (B27) returns `SimilarChannels(seed_id, results, notices, estimated_units)`. The fixture index now prefers full items over bare `part=id` items.
- **local-check** (B32): `python scripts/local_check.py --live` needs `YT_API_KEY` and calls `summarise_video`. `server.create_provider` builds the live and recording providers; `build_runtime` passes `YT_API_KEY` and records live quota in the ledger (request id `server`).
- **Skill:** `skills/video-to-playlist/SKILL.md` is final. B33 writes its evaluations; the quota stop in step 2 is 760 units.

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
