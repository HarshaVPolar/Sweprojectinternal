# YouTube Video Intelligence MCP Server

An MCP server that lets an AI client discover, analyse and curate YouTube videos for an authorised user, using only the official YouTube Data API v3. Built by Team Larpers.

It finds similar videos and channels, summarises videos, recommends videos from the user's own likes and subscriptions, analyses engagement, and builds playlists for a topic and a time budget. It writes to YouTube only after a human approves the exact playlist. All similarity and ranking runs locally; no YouTube data goes to any other service.

## Status

Stages 0 to 3 are complete apart from the live OAuth trial; Stage 4 (review: demo and the v1.0.0 release) is in progress. Version 0.1.0 until the release. See CHANGELOG.md and the issues on GitHub.

## Using it

Install and connect it to Claude Desktop, sign in, example prompts, approval, quota and troubleshooting: **docs/user/guide.md**. Without a Google account or network, run it in fixture mode (`YTMCP_PROVIDER=fixture`, the default).

## Developing

    python -m venv .venv
    source .venv/bin/activate      # Windows: .venv\Scripts\activate
    make setup                     # Windows without make: run the python -m lines in the Makefile
    make lint test
    python scripts/local_check.py

| Command | What it does |
|---|---|
| `make lint` | ruff, mypy on `domain/`, import-linter |
| `make test` | all tests except the live ones, as CI runs them |
| `make cov` | tests with coverage (80 % overall) |
| `make docs` | regenerate docs/api/reference.md from the server and check the catalogue |
| `make mutate` | mutation testing (Linux or macOS) |
| `make local-check` | build, tests, server start and one read-only call |
| `make ollama` | chat with the tools through a local Ollama model (llama3.1:8b by default; `--live` for real YouTube) |

| Documentation | Where |
|---|---|
| Requirements | docs/srs/ (SRS v1.0 and Addendum 1) |
| Build contract, architecture, design, ADRs | docs/design/, docs/adr/ |
| Tools, resources and error codes | docs/api/tools.md (explained), docs/api/reference.md (generated) |
| Tests, results and defect log | docs/testing.md, docs/defects.md, reports/ |
| Requirement to code to test | docs/traceability.md |
| Newcomer's guide | HANDOFF.md |
| Demo script, the two demo clients, comprehension drill, releasing | docs/demo/demo-script.md, docs/demo/clients.md, docs/demo/drill.md, docs/release.md |

## Branching

Trunk-based. main is protected. Branches are short-lived: feat/Bxx-name, fix/issue-N, docs/..., brain/..., test/..., chore/.... Pull requests are squash-merged after one human review.

## Rules for contributors and AI agents

See AGENTS.md.

## Privacy and attribution

What data ytmcp reads, how long it is cached and how to delete it (`python scripts/purge_cache.py`): see the privacy notice in docs/user/guide.md.

This project uses YouTube API Services. Users agree to the [YouTube Terms of Service](https://www.youtube.com/t/terms); see also the [Google Privacy Policy](https://policies.google.com/privacy).
