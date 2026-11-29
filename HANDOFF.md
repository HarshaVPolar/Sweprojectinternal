# Project Handoff Document: YouTube Video Intelligence MCP Server

**Repository:** `HarshaVPolar/Sweprojectinternal`  
**Current Branch:** `main`  
**Current HEAD SHA:** `3ff257e8248721696d056ffd46971e9abab637a6`  
**Status Date:** 2026-11-29  
**Python Runtime:** 3.11+  
**Package:** `ytmcp`  

---

## 1. Executive Summary & Controlling Documents

The **YouTube Video Intelligence MCP Server** (`ytmcp`) is a Model Context Protocol (MCP) server providing intelligent discovery, similarity ranking, engagement analysis, and constraint-based playlist curation over standard I/O using the official **YouTube Data API v3** exclusively.

### Controlling Specifications
- **SRS v1.0 & SRS Addendum 1**: Functional requirements (FR-1 through FR-5), non-functional reliability and performance rules (NFR-REL-1/2, NFR-SEC-1/2), security constraints (SEC-5, SA-1, SA-2).
- **Master Project Plan v3 (Section 5 Build Contract)**: Single source of truth for all schemas, model definitions, domain signatures, error hierarchies, quota costs, and configuration keys.
- **Architectural Decision Records (ADRs)**:
  - `ADR-001`: Python 3.11+ runtime, pydantic v2, httpx, sqlite3.
  - `ADR-002`: Local SQLite storage with Write-Ahead Logging (WAL) and foreign keys.
  - `ADR-003`: Pure in-memory local similarity scoring (TF-IDF, cosine, Jaccard, proximity).
  - `ADR-004`: Human-only approval gate with dual elicitation and loopback out-of-band (OOB) modes.
  - `ADR-005`: OAuth 2.0 PKCE with OS keyring and encrypted file fallback.

---

## 2. Completed Build Items & Architectural State

As of commit `3ff257e`, the foundation, core domain algorithms, infrastructure, provider layer, and the human confirmation gate service are fully implemented, verified, and passing continuous integration.

### Completed Modules:

1. **Configuration System (`B01`)**:
   - `config/default.toml` & `src/ytmcp/config.py`: Hierarchical configuration (`quota`, `similarity`, `taste`, `playlist`, `cache`, `limits`, `approval`) with env variable overrides (`YTMCP_<SECTION>__<KEY>`).
2. **Models and Error Hierarchy (`B02`)**:
   - `src/ytmcp/models.py`: Immutable Pydantic v2 models (`Video`, `Channel`, `Playlist`, `PlaylistItem`, `Proposal`, `ProposalItem`, `PlaylistRequest`, `Candidate`, `ChannelProfile`, `TextDoc`).
   - `src/ytmcp/errors.py`: Catalog error hierarchy rooted at `YtmcpError` (e.g., `QuotaExhausted`, `RateLimited`, `ChannelRequired`, `ReauthRequired`, `AuthRequired`, `NotFoundOrPrivate`, `InvalidParameter`, `ProposalInvalid`, `UpstreamError`).
3. **Pure Domain Utilities (`B03`, `B10`–`B14`)**:
   - `src/ytmcp/domain/duration.py`: ISO 8601 duration parser (`PT#H#M#S` -> integer seconds).
   - `src/ytmcp/domain/sanitiser.py`: Untrusted text sanitizer and delimiter wrapper (`[[UNTRUSTED_YOUTUBE_TEXT]]`).
   - `src/ytmcp/domain/input_validator.py`: Grammar and regex validation for video IDs, channel IDs, handles, and URLs.
   - `src/ytmcp/domain/tokenizer.py` & `tfidf.py`: Unicode NFKC tokenizer, stop-word filtering, weighted field TF-IDF vectorizer.
   - `src/ytmcp/domain/cosine.py`: Vector cosine similarity, Jaccard similarity, and non-linear ratio proximity metrics.
   - `src/ytmcp/domain/difficulty.py`: Duration and keyword heuristic difficulty scoring (0.0 to 1.0).
   - `src/ytmcp/domain/constraint_solver.py`: 0/1 knapsack dynamic programming playlist solver with cap repair and greedy path.
4. **Infrastructure Layer (`B15`–`B17`, `B19`, `B20`)**:
   - `src/ytmcp/infra/clock.py`: `SystemClock` and deterministic `FakeClock` with Pacific reset-day calculations.
   - `src/ytmcp/infra/db.py`: SQLite connection factory with WAL mode, foreign keys, 5000ms busy timeout, and transaction manager.
   - `src/ytmcp/infra/rate_limiter.py`: In-memory token-bucket rate limiter.
   - `src/ytmcp/infra/quota_ledger.py`: Persistent SQLite quota ledger tracking daily unit expenditures.
   - `src/ytmcp/infra/audit_log.py`: Structured SQLite audit trail for security and approval events (`confirm`, `create`, `reject`, `resume`, `fail`).
   - `src/ytmcp/infra/token_store.py`: Credential storage with OS keyring integration and encrypted file fallback (AES-256-GCM + PBKDF2).
   - `src/ytmcp/infra/oauth.py`: OAuth 2.0 PKCE manager, incremental scope management (`READONLY`, `WRITE`), and Google Auth RefreshError classification.
5. **Provider Layer (`B04`, `B21`)**:
   - `src/ytmcp/providers/base.py`: Abstract `YouTubeProvider` interface.
   - `src/ytmcp/providers/transport.py`: `ApiTransport` protocol, canonical JSON serialization, deterministic fixture keying, and error translation.
   - `src/ytmcp/providers/mapping.py`: Robust JSON-to-model mappers.
   - `src/ytmcp/providers/api_provider.py`: `ApiBackedProvider` coordinating pagination, batching, and error translation without direct I/O.
   - `src/ytmcp/providers/fixture.py`: Synthetic fixture transport and mock state provider for offline execution and testing.
   - `src/ytmcp/providers/live.py`: `LiveTransport` (httpx client, exponential backoff, rate limit handling, quota recording) and `LiveYouTubeProvider`.
   - `src/ytmcp/providers/recording.py`: `RecordingTransport` and `RecordingProvider` for generating reproducible JSON test fixtures (contains zero httpx dependencies).
6. **Confirmation Gate Service (`B22` Part 1)**:
   - `src/ytmcp/services/confirmation_gate.py`: Human-only approval gate service coordinating playlist confirmation through client elicitation or out-of-band loopback pages. Enforces canonical proposal integrity, conditional SQL updates, single-use approval consumption, and secret protection.

---

## 3. Architecture Rules and Layer Enforcements

Layer integrity is strictly enforced by `import-linter` (via `pyproject.toml`) and AST scanning (`tests/test_layers.py`):

```
+-------------------------------------------------------------+
|                     tools / resources                       |
|  (Thin MCP handlers; wrap untrusted text; no direct I/O)    |
+-------------------------------------------------------------+
                              |
                              v
+-------------------------------------------------------------+
|                         services                            |
| (QuotaGuard, ConfirmationGate, PlaylistService, Similarity) |
+-------------------------------------------------------------+
         |                    |                    |
         v                    v                    v
+------------------+  +-----------------+  +------------------+
|      domain      |  | providers.base  |  |      infra       |
| (Pure functions, |  | (YouTubeProvider|  | (DB, Clock,      |
|  no I/O, no time,|  |  interface only)|  |  TokenStore,     |
|  models/errors)  |  +-----------------+  |  OAuth, AuditLog)|
+------------------+           |           +------------------+
                               v
                      +-----------------+
                      | providers.impl  |
                      | (Live, Fixture, |
                      |  Recording)     |
                      +-----------------+
```

### Critical Invariants:
1. **Domain Purity**: `src/ytmcp/domain/` functions are pure mathematical routines. No network, disk, database, system clock, or randomness imports are permitted.
2. **Provider Isolation**: Only `src/ytmcp/providers/live.py` executes HTTP requests to YouTube Data API v3. Only `src/ytmcp/infra/oauth.py` communicates with Google OAuth endpoints.
3. **Approval Column Control**: `src/ytmcp/services/confirmation_gate.py` is the only module in the entire codebase permitted to update the `approval_state` and `approval_hash` columns in `playlist_proposal`.
4. **Secret Redaction**: Raw tokens, client secrets, gate HMAC nonces, and loopback URLs must never appear in exceptions, stdout, log files, or database records.

---

## 4. Current Quality Status and Gate Metrics

All continuous integration checks and local verification gates are green:

- **Linting & Formatting**: Ruff checks and Ruff formatting clean across all 203 project files.
- **Static Typing**: `mypy src/ytmcp/domain` passing with strict configuration (zero issues in 12 files).
- **Import Architecture**: `lint-imports` passes all 5 structural contracts (0 broken).
- **Full Test Suite (`pytest -m "not live"`)**:
  - **1,011 passed**, 1 deselected (live smoke marker), 1 expected layer warning.
  - Runtime: ~3 minutes 15 seconds.
  - **Test Coverage**: **95.12%** across the entire `ytmcp` package (domain layer coverage 96%–100%).
- **Live Smoke Test (`tests/live/test_live_smoke.py`)**:
  - Double opt-in skip check (`YT_API_KEY` present and `YTMCP_RUN_LIVE_SMOKE=1`).
  - Skips cleanly locally without making network calls.
  - Scheduled weekly (`.github/workflows/live-smoke.yml`).
- **GitHub Actions Status**: Run ID `46276112658` on commit `3ff257e` succeeded across all 8 matrix jobs (audit, test-os macos/windows, test linux, lint, secrets, skills, brain).

---

## 5. Remaining Roadmap and Build Items

The following modules remain placeholders in `src/ytmcp/` and define the remaining implementation schedule:

```
[B01-B21] Complete
    |
    v
[B22 Part 1] ConfirmationGate Service (Complete - commit 3ff257e)
    |
    v
[B22 Part 2 / U23] Loopback Approval Server (src/ytmcp/infra/approval_server.py)
    |
    v
[B23] Domain Ranker (src/ytmcp/domain/ranker.py)
    |
    v
[B24] PlaylistService & propose_playlist tool (src/ytmcp/services/playlist_service.py)
    |
    v
[B25] confirm_playlist tool (src/ytmcp/tools/confirm_playlist.py)
    |
    v
[B26] SimilarityService & find_similar_videos / summarise_video tools
    |
    v
[B27] find_similar_channels tool (src/ytmcp/tools/find_similar_channels.py)
    |
    v
[B28] TasteProfile, RecommendationService & recommend_videos tool
    |
    v
[B29] EngagementService, stats domain & analyse_engagement tool
    |
    v
[B30] MCP Resources & get_auth_status / get_quota_status tools
    |
    v
[B31-B33] Server Assembly, Skill Evals & Release Packaging (v1.0.0)
```

### Detailed Next Tasks:

1. **Build Item B22 Part 2 (`src/ytmcp/infra/approval_server.py`)**:
   - Implement loopback HTTP server on `127.0.0.1` binding to an ephemeral OS port (`port=0`).
   - Implement random 128-bit path nonce, per-page CSRF tokens, strict `Host` and `Origin` header validation.
   - Render single-decision HTML page (Approve / Decline) matching ADR-004.
   - Connect `ApprovalPage` protocol lifecycle (`start`, `stop`, `is_active`) to `ConfirmationGate`.
2. **Build Item B23 (`src/ytmcp/domain/ranker.py`)**:
   - Implement candidate ranking, composite similarity scoring (text, tags, category, duration, language), and MMR diversity selection.
3. **Build Item B24 (`src/ytmcp/services/playlist_service.py`, `src/ytmcp/tools/propose_playlist.py`)**:
   - Implement playlist constraint evaluation, candidate fetching, DP knapsack solver integration, proposal generation, and database persistence.
4. **Build Item B25 (`src/ytmcp/tools/confirm_playlist.py`)**:
   - Implement proposal confirmation flow, write-scope verification, human approval gate invocation, and progressive playlist insertion with failure recovery.
5. **Build Items B26–B30**:
   - Implement similarity, recommendation, and engagement services along with their respective MCP tools and resources.

---

## 6. Development & Verification Guide

### Quick Start:
```bash
# Setup virtual environment and development dependencies
python3.11 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

# Run full local validation suite
make lint test

# Or run individual verification steps:
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
.venv/bin/python -m mypy src/ytmcp/domain
.venv/bin/lint-imports
.venv/bin/python -m pytest -m "not live" --cov=ytmcp --cov-report=term-missing --cov-fail-under=80 -q
```

### Key Environment Variables:
- `YT_API_KEY`: YouTube Data API v3 key (used only in live smoke tests or production execution).
- `YTMCP_RUN_LIVE_SMOKE`: Set to `"1"` to opt into running the live smoke test against the live YouTube API.
- `YTMCP_TOKEN_PASSPHRASE`: Optional passphrase for headless / non-keyring token storage encryption.
- `YTMCP_QUOTA__DAILY_BUDGET`: Config override for daily quota limits.
- `YTMCP_APPROVAL__MODE`: Mode override (`auto`, `elicitation`, or `oob`).
