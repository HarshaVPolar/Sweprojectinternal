# Handoff: Starting Stage 4

Written for someone who has never seen this project. Read it top to bottom once; after that, use the section headings as a map. Last updated 2026-12-01, `main` at the commit that added this file.

Repository: `HarshaVPolar/Sweprojectinternal` (GitHub). Team: Team Larpers, three members (A = HarshaVPolar, B, C).

---

## 1. What this project is

**ytmcp** is an MCP server. MCP (Model Context Protocol) is the standard way an AI client such as Claude Desktop calls outside tools. Our server gives the AI tools for YouTube:

- find videos or channels similar to a given one,
- summarise a video from its metadata,
- recommend videos from the user's own likes, playlists and subscriptions,
- analyse the user's engagement (top channels, categories, trends, durations),
- propose a playlist for a topic and time budget, and create it on YouTube **only after a human approves**.

It is a Python 3.11 package that talks to the AI client over stdio. It uses **only the official YouTube Data API v3** (no scraping) and keeps everything else local in a SQLite database. All similarity and ranking maths (TF-IDF, cosine, MMR) runs locally, so no YouTube data is sent to any other service.

The controlling documents are the **SRS v1.0** (`docs/srs/SRS_v1.0.pdf`) plus **Addendum 1** (`docs/srs/SRS_Addendum_1.md`), and the **Master Project Plan v3**. Section 5 of the plan is copied into `docs/design/build-contract.md`, which is the single source of truth for code: models, function signatures, formulas, schemas and configuration keys. If anything you plan conflicts with the SRS or the build contract, stop and ask the team. (The root folder `SRS/` holds loose copies of PDFs, including one from another course; `docs/srs/` is the authoritative copy.)

## 2. Where the project stands

The plan has five stages (`brain/projects/schedule.md`):

| Stage | Exit criteria | Status |
|---|---|---|
| 0 Kick-off | Everyone can clone, build and run the tests | Done (tag `stage-0`) |
| 1 Requirements | SRS merged, brain vault, 10+ notes, CI green | Done (tag `stage-1`) |
| 2 Design | Design review passed, local-check runs on all machines | Done (tag `stage-2`) |
| 3 Build and test | All FR tests pass in CI on fixtures, skill evals recorded | **Build items done; hardening (H1 to H6) and the formal close are not** |
| 4 Review | Demo done, v1.0.0 tagged | **Next. Not started** |

Concretely, on `main` today:

- All 33 build items **B01 to B33** are implemented. Each finished item from B22 onwards has a test report in `reports/Bxx-test-report.md`.
- **1,240 tests** pass (`pytest -m "not live"`), coverage about **94%** of `src/ytmcp`.
- CI (GitHub Actions, `.github/workflows/ci.yml`) has 8 jobs and all pass on `main`: lint, test, test-os (Windows and macOS), secrets, skills-validate, brain-validate, audit.
- The server exposes **9 tools, 4 resources**, and the repo has **5 Agent Skills** (section 6).
- Skill evals for `video-to-playlist` ran on 2026-11-30: 4 of 4 scenarios pass on the server side (`docs/test/skill-evals/2026-11-30.md`).
- A real `--live` run against YouTube with an API key passed (1 quota unit).

What is **not** done is listed honestly in section 10. Read it before you plan anything.

## 3. Get it running (about 15 minutes)

You need Python 3.11+, git and `make` (on Windows run the `python -m ...` lines from the `Makefile` by hand).

```bash
git clone https://github.com/HarshaVPolar/Sweprojectinternal.git
cd Sweprojectinternal
python3.11 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
make setup                         # pip install -e ".[dev]" and pre-commit install
make lint test                     # ruff, mypy on domain, import-linter, then all non-live tests
python scripts/local_check.py      # build, tests, server start, one read-only call
```

`local_check.py` should end with `local-check: PASS (4/4 steps)` (add `--skip-tests` to make it fast). It needs no network: it uses the **fixture provider**, which replays recorded and synthetic API answers from `tests/fixtures/youtube/`.

### 3.1 Talk to it from Claude Desktop (fixture mode, no Google account needed)

Add this to Claude Desktop's config (macOS: `~/Library/Application Support/Claude/claude_desktop_config.json`, Windows: `%APPDATA%\Claude\claude_desktop_config.json`), with your real absolute path, then restart Claude Desktop:

```json
{
  "mcpServers": {
    "ytmcp": {
      "command": "/ABSOLUTE/PATH/TO/Sweprojectinternal/.venv/bin/python",
      "args": ["-m", "ytmcp"],
      "env": { "YTMCP_PROVIDER": "fixture" }
    }
  }
}
```

Then ask, for example: "Make me a two-hour English playlist about linear algebra, videos under 20 minutes." In fixture mode, playlist "creation" is simulated in memory; nothing reaches YouTube.

### 3.2 Against real YouTube (API key, public data only)

Create an API key in the team's single Google Cloud project (section 7), restricted to YouTube Data API v3. Set it **in your own terminal**, never in a file or an AI chat:

```bash
read -s "YT_API_KEY?Paste key: " && export YT_API_KEY     # zsh; in bash: read -s -p "Paste key: " YT_API_KEY && export YT_API_KEY
python scripts/local_check.py --live --skip-tests          # costs 1 quota unit
```

With only an API key, the public tools work live (similar videos, summary, similar channels). The tools that need the user's own account (recommendations, engagement, the playlist workflow) also need user authorisation: set `YT_CLIENT_ID` and `YT_CLIENT_SECRET` (the team's OAuth Desktop-app client, from the password manager) in the environment that starts the server. The first such call opens the browser for Google sign-in; the refresh token is then kept in the OS keyring (or the encrypted file, with `YTMCP_TOKEN_PASSPHRASE`). This path has unit and system tests with a mocked API but has **not yet been tried with a real Google account** (section 10, gap 1).

## 4. How the code is organised

```
src/ytmcp/
  __main__.py      python -m ytmcp: load settings, build the server, run on stdio
  server.py        composition root: builds everything once (Runtime), registers tools and resources
  config.py        loads config/default.toml, then YTMCP_* environment overrides
  models.py        pydantic models (Video, Channel, Proposal, ToolResult, ...)
  errors.py        the error catalogue (codes such as AUTH_REQUIRED, QUOTA_BUDGET_EXCEEDED)
  tools/           thin MCP tool handlers (one file per tool) + ToolDeps and envelope helpers
  resources/       thin MCP resource handlers (one file per resource)
  services/        the logic: quota guard, similarity, recommendation, engagement, playlist, confirmation gate
  domain/          pure functions: no I/O, no clock, no randomness (tokenizer, TF-IDF, ranker, solver, stats, ...)
  providers/       YouTubeProvider interface; live (HTTP), fixture (replay), recording (live + save raw)
  infra/           SQLite, cache, quota ledger, token store, OAuth, rate limiter, audit log, clock, approval page
config/default.toml   every tunable value (quota costs, weights, TTLs, limits)
migrations/           SQL schema
tests/                unit, integration, system, negative, security, skill_eval, fixtures
skills/               Agent Skills, one folder each with SKILL.md
brain/                the team's Obsidian "second brain" (PARA folders: projects, areas, resources, archive)
docs/                 SRS, design, ADRs, API catalogue, AI briefs, test docs, traceability matrix
reports/              per-item test reports (B22 onwards)
scripts/              local_check, run_skill_evals, record/sanitise fixtures, validators
```

**Layer rules** (enforced in CI by import-linter and `tests/test_layers.py`):

1. `domain/` is pure. Time and randomness are passed in as arguments.
2. `tools/` and `resources/` call `services/` only (plus `domain.sanitiser` for wrapping text).
3. `services/` use `domain`, `providers.base`, `infra`, `models`, `errors`, `config`.
4. Only `providers/live.py` does HTTP to YouTube. Only `infra/token_store.py` touches token secrets. Only `services/confirmation_gate.py` grants a write approval. Only `PlaylistService.confirm` creates playlists or adds items.
5. Tunable numbers live in `config/default.toml`, never as code constants.

**What one tool call looks like** (for example `recommend_videos`):

1. The AI client calls the tool over stdio. `server.py` wraps every tool (`LimitedServer`): it checks the **rate limiter** (30 calls a minute by default) and gives the call a request ID.
2. The tool handler validates the input and calls `RecommendationService.recommend(...)`.
3. The service **builds a quota plan** (which API calls, how many units), asks `QuotaGuard.check` whether it fits the budget, and only then calls the provider.
4. The provider fetches data (live: HTTP; fixture: files). Live calls record their units in the quota ledger under the request ID.
5. Pure domain code scores and ranks the results.
6. The tool wraps every YouTube string in the untrusted-text delimiters and returns the standard envelope. The wrapper fills in `quota.spent` and `quota.remaining`.

Every tool returns the same JSON envelope (`ToolResult`): `ok`, `summary`, `data`, `quota {spent, remaining, estimate}`, `notices`, `error {code, message, next_step}`.

## 5. Key ideas you must understand

- **Quota.** YouTube gives 10,000 units a day per Google Cloud project (resets at midnight Pacific Time). A search costs 100 units, most reads cost 1, creating a playlist or adding an item costs 50. Our guard keeps a 5% reserve and a machine budget of 2,000 units a day for automated runs. Every quota-spending operation follows the same pattern: **build a plan, check it, execute, record**. Over budget means `QUOTA_BUDGET_EXCEEDED` **before** any API call.
- **Human approval gate (ADR-004).** No tool writes to YouTube without a human approving. `propose_playlist` only stores a proposal (15-minute expiry). `confirm_playlist` asks the human, either by MCP **elicitation** (a prompt inside the AI client) or, if the client cannot, by a one-time **loopback web page** on 127.0.0.1 (`oob` mode). Approvals are single-use HMAC values. Proposal states: PROPOSED, CONFIRMED, CREATED, PARTIALLY_CREATED, FAILED, REJECTED. A partial creation can be resumed without duplicates.
- **Untrusted text.** Everything that comes from YouTube (titles, descriptions, tags, channel names) may contain prompt injection. Tools and resources pass it through `sanitise_text` and wrap it in `[[UNTRUSTED_YOUTUBE_TEXT]]` ... `[[/UNTRUSTED_YOUTUBE_TEXT]]`. The skill tells the AI to treat that text as data only.
- **Providers.** `YTMCP_PROVIDER=fixture` (default for tests and demos without network), `live` (real API), `recording` (live, and saves raw answers to the git-ignored `tests/fixtures/_raw/` for making new fixtures).
- **Fixtures.** Public data was recorded once from the real API and sanitised; user data (likes, subscriptions, playlists) is **synthetic** (`scripts/make_synthetic_fixtures.py`). Real user data must never enter the repository.
- **Cache.** Videos and channels 24 hours, searches 24 hours, categories 7 days, all in SQLite. A repeated similar-videos call costs 0 units.
- **Secrets.** Tokens live in the OS keyring, with an encrypted file fallback (ADR-005). Logs are redacted; the httpx request log (which would show `?key=...`) is turned off.

## 6. What the server offers

### Tools

| Tool | What it does | Quota (units) | Needs user authorisation |
|---|---|---|---|
| `get_quota_status` | Today's use, remaining, reserve, reset time | 0 | no |
| `get_auth_status` | has_token, scopes, expiry, channel present (never a token value) | about 1 when a token exists | no |
| `find_similar_videos` | Videos similar to a seed video (text, tags, category, duration, language) | about 102 cold, 0 cached | no |
| `summarise_video` | Metadata summary with chapters from description timestamps | 1 | no |
| `find_similar_channels` | Channels similar to a seed channel (@handle or URL) | about 237 (handle), 336 (custom URL) | no |
| `recommend_videos` | Unseen videos from the user's taste profile, with "because" titles | about 243, at most 250 | yes |
| `analyse_engagement` | Top channels, categories, trend, durations, period comparison | 10 to 30 | yes |
| `propose_playlist` | Stores a playlist proposal for a topic and time budget | about 203 | yes (checks the account has a YouTube channel) |
| `confirm_playlist` | Human approval, then creates the playlist | 1 + 50 + 50 per item | yes (write scope) |

Full schemas: `docs/api/tools.md`.

### Resources (read-only JSON)

`youtube://quota/status`, `youtube://auth/status`, `youtube://video/{id}` (cache only, never calls the API), `youtube://playlist/proposal/{id}` (never approval data).

### Agent Skills (`skills/`)

| Skill | Purpose |
|---|---|
| `video-to-playlist` | The main user workflow: quota check, similar videos, proposal, STOP for confirmation, confirm. Its evals are in `skills/video-to-playlist/evals/`. |
| `local-check` | Run `scripts/local_check.py` and report. `--live` only when the user asks. |
| `brain-ingest`, `brain-refine`, `brain-query` | Maintain and query the team's second brain in `brain/`. |

## 7. Configuration and secrets

All defaults are in `config/default.toml`. Override any key with an environment variable `YTMCP_<SECTION>__<KEY>` (double underscore), for example `YTMCP_LIMITS__RATE_LIMIT_PER_MIN=3`.

| Variable | Meaning |
|---|---|
| `YTMCP_PROVIDER` | `fixture`, `live` or `recording` |
| `YTMCP_DATA_DIR` | Where the database and keys live (default `~/.local/share/ytmcp`). Use a temporary folder in tests. |
| `YTMCP_APPROVAL__MODE` | `auto` (default: elicitation if the client supports it, otherwise the loopback page), `elicitation`, `oob` |
| `YT_API_KEY` | API key for public reads in live mode. Set it in your own terminal only. |
| `YT_CLIENT_ID`, `YT_CLIENT_SECRET` | OAuth Desktop-app client; needed for any tool that reads the user's account or writes a playlist |
| `YTMCP_TOKEN_PASSPHRASE` | Passphrase for the encrypted token file when no OS keyring is available |
| `BROWSER=true` | In tests: stop the loopback approval page from opening a real browser |

Google Cloud (`brain/areas/google-cloud.md`): the team uses **exactly one** Cloud project (creating more to get quota is forbidden). The OAuth consent screen is in **Testing** mode, so only listed test users can sign in, and **refresh tokens expire after 7 days**: re-authorise every demo account the day before the demo. Scopes: `youtube.readonly` for reading, `youtube` only for playlist writes. The client JSON and the API key are kept in a password manager.

**Never** read, write, print or commit `.env`, `client_secret*.json`, `token*.json` or any credential, and never paste a secret or real user data into an AI tool.

## 8. How we work

These are the team rules (`AGENTS.md`, which `CLAUDE.md` repeats for AI agents):

- One item per branch and pull request, about 300 changed lines at most. Branch names: `feat/Bxx-name`, `fix/issue-N`, `docs/...`, `brain/...`, `test/...`, `chore/...`.
- **Write the tests first and stop for a human review before implementing.** Never weaken or delete a test to make it pass. Every defect fix gets a regression test (`test_regression_issue_NN`).
- Before finishing: `make lint test`.
- No new dependency without an ADR (`docs/adr/000-template.md`).
- Conventional Commits that name the item and requirement IDs, for example `fix(server): ... (S4-2, CON-4)`.
- Every PR needs an **Explain-back** written by the author and a **human reviewer who is not the author**.
- Update `docs/traceability.md` (requirement, design element, build item, tests, skill, brain note) when you add or change behaviour.
- Activate the virtualenv before `git commit`: the pre-commit hooks call `python` and fail otherwise.

Testing tips:

- `pytest -m "not live"` is what CI runs. The live smoke test (`-m live`) needs `YT_API_KEY` and `YTMCP_RUN_LIVE_SMOKE=1` and runs weekly in `live-smoke.yml`.
- Shared test helpers are plain modules in `tests/` (`similar_helpers.py`, `confirm_helpers.py`, `loopback_helpers.py`) and fixtures in `tests/conftest.py`; `tests/` is not a package, so import them by module name.
- MCP tests either start `python -m ytmcp` as a subprocess (see `tests/system/test_fr5_confirm.py`) or build the server in process with `build_server(settings, clock, provider=..., oauth=...)` (see `tests/system/test_status_tools.py`). For elicitation in process, use `ClientSession` over memory streams as `scripts/run_skill_evals.py` does; the SDK's high-level `Client` cannot carry elicitation.

To add a tool: write its service method (plan, check, execute), add the tool file in `src/ytmcp/tools/` following `propose_playlist.py`, add a field to `ToolDeps` if it needs a new service, append its `register` to `TOOL_REGISTRARS` in `server.py`, and add its name to the tool lists in `tests/unit/test_server.py` and `tests/system/test_server_boot.py`.

## 9. Where to find things

| You want | Look at |
|---|---|
| Requirements | `docs/srs/SRS_v1.0.pdf`, `docs/srs/SRS_Addendum_1.md` |
| Exact signatures, formulas, schema, config keys | `docs/design/build-contract.md` |
| Why things are designed this way | `docs/adr/001` to `005`, `docs/design/architecture.md`, `security.md`, `scoring.md`, `provider.md`, `schema.md`, `diagrams.md` |
| Tool and resource catalogue, error codes | `docs/api/tools.md` |
| What each build item had to do | `docs/ai/briefs/B01.md` to `B33.md` |
| Requirement to code to test mapping | `docs/traceability.md` |
| What was verified for each item, and known limits | `reports/Bxx-test-report.md` |
| Background research (quota, OAuth testing mode, prompt injection, TF-IDF, ...) | `brain/resources/`, index in `brain/index.md` |
| Past stage reviews and the schedule | `brain/projects/` |
| Open work | GitHub issues (`gh issue list`) |

## 10. Known gaps and blockers (read before planning Stage 4)

1. **Live user authorisation: fixed but not yet tried for real.** Until 2026-12-01 the live provider got only `YT_API_KEY`, so every user-scoped call answered `AUTH_REQUIRED` live. The fix (branch `fix/live-oauth-wiring`, commit `8b2a1a5`) builds the OAuth manager first in `server.build_runtime` and passes its `credentials(scopes)` to the live provider: user reads ask for `youtube.readonly`, playlist writes for `youtube`, public reads still use the API key. Regression tests: `tests/negative/test_live_oauth_wiring.py`. **Still to do:** run the real consent flow once with a test-user Google account (that is the first part of S4-2), and confirm the token lands in the keyring and survives a server restart.
2. **Stage 3 is not formally closed.** There is no `review-stage-3` note in `brain/projects/` and no `stage-3` tag. The hardening issues **H1 to H6** (#19 to #24) are still open and nothing was done on them:
   - H1 benchmarks (performance targets in the issue) are not measured.
   - H2 mutation testing has never been run (`make mutate`, `mutation.yml`).
   - H3 `scripts/purge_cache.py` is a placeholder; there is no privacy notice.
   - H4 `requirements.lock` exists but has not been re-checked; no licence report.
   - H5 `docs/user/` is empty (no user guide); `make docs` is not implemented; `README.md` still says "Stage 0"; `CHANGELOG.md` stops at Stage 2.
   - H6 defect burn-down (gap 1 was the known defect and is fixed; file any new ones as issues with a regression test).
3. **GitHub issues are out of date.** All 60 issues are open, including B01 to B33 and the Stage 2 tasks that are done. Close the finished ones (link the commit or report) so the board shows the real state.
4. **Process debt from Stage 3.** Most Stage 3 items were pushed straight to `main` without pull requests, reviews or Explain-backs. Member B's items (B23, B26, B27, B32) and Member C's items (B28, B29, B30, B33) were implemented on Member A's account. Before S4-6 (each member explains a random merged change without AI help), B and C should review and be able to explain those items; the test reports in `reports/` are the place to start.
5. **Skill evals: client half not run.** The server-side half passed. Each eval file in `skills/video-to-playlist/evals/` has a "Claude Desktop (human-judged)" row marked "not yet run": a person must run each scenario in a real client and fill it in.
6. **Smaller limits** (details in the reports):
   - Fixture runs always report `quota.spent` 0 (only live calls record units).
   - `recommend_videos`: the 2-per-channel cap applies to the whole list; with `sources=["likes"]`, playlist videos are not excluded; a "because" title can be a channel name.
   - `analyse_engagement` reads at most 10 playlists and uses US category names.
   - `find_similar_channels` finds only one channel per seed on the fixtures.
   - `make live-user`, named in issue S4-2, does not exist yet.
   - Two old mypy errors in `scripts/local_check.py` and `providers/live.py` (CI only type-checks `domain/`).
   - Version is still `0.1.0` in `pyproject.toml`.

## 11. Stage 4 plan

Stage 4 is **Review**: exit when the **demo is done and `v1.0.0` is tagged**. Recommended order:

**Step 0. Close Stage 3** (otherwise Stage 4 starts on a moving base)
- Try the gap 1 fix with a real test-user account (sign in once, call `analyse_engagement` live).
- Do H1 to H6 (#19 to #24), or agree as a team which are cut and record why.
- Run `make test`, CI, and `python scripts/run_skill_evals.py --write`; write `brain/projects/review-stage-3.md` (same shape as `review-stage-2.md`); tag `stage-3`; close the finished issues.

**Step 1. The Stage 4 issues** (#25 to #31; each issue has its acceptance criteria)

| Issue | Task | What "done" means | Depends on |
|---|---|---|---|
| S4-1 (#25) | Feature freeze | From now on only fixes with regression tests are merged | Step 0 |
| S4-2 (#26) | Re-authorise demo accounts, live checks | All demo accounts re-authorised (7-day tokens: do it the day before the demo); a live user check run once (add the `make live-user` target it names); Cloud Console quota page checked; the demo account has a YouTube channel | Gap 1 fix tried with a real account |
| S4-3 (#27) | Finalise documentation | User guide, developer docs, ADRs, design docs, test docs and CHANGELOG final; README current | H5 |
| S4-4 (#28) | Fixture demo mode, two clients | The full demo runs with `YTMCP_PROVIDER=fixture` (no network needed, a safe fallback); two MCP clients configured (for example Claude Desktop and one other) | none |
| S4-5 (#29) | Demo rehearsals | Two timed rehearsals of a written demo script; every segment has a speaker | S4-4 |
| S4-6 (#30) | Comprehension drill | Each member explains a random merged change, a skill and a brain note without AI help | gap 4 |
| S4-7 (#31) | Release PR, tag v1.0.0 | Version 1.0.0 in `pyproject.toml`, CHANGELOG and traceability matrix complete, tag `v1.0.0` (the release workflow `release.yml` does not exist yet) | everything above |

**Demo tips.** Rehearse on fixtures first (no quota, no tokens). Before a live playlist demo, sign in with the demo account the day before (tokens expire after 7 days in Testing mode). For the live part, check `get_quota_status` first: the full video-to-playlist flow needs about 760 units, and searches are 100 each. Never show a token, API key or the approval page URL on screen. Keep the demo playlist private.

## 12. Glossary

| Term | Meaning |
|---|---|
| MCP | Model Context Protocol: how an AI client calls our tools and reads our resources |
| Tool / resource | A callable action / a read-only document the server offers to the AI client |
| Elicitation | MCP feature: the server asks the human a question through the client |
| oob | "Out of band" approval: a one-time web page on 127.0.0.1 instead of elicitation |
| Fixture | A saved API answer used instead of calling YouTube |
| Quota unit | YouTube's cost measure; 10,000 a day per Cloud project |
| Agent Skill | A `SKILL.md` that tells an AI agent how to run a workflow with our tools |
| Second brain / PARA | The `brain/` Obsidian vault: Projects, Areas, Resources, Archive |
| Bxx / Hx / S4-x | Build item / hardening item / Stage 4 task, each with a GitHub issue |
| Explain-back | The author's own explanation of a change in the PR description |
| TF-IDF, cosine, MMR | Text weighting, similarity measure, and diversity-aware selection used in ranking |
