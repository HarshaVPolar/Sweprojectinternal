# Releasing v1.0.0 (S4-7)

Stage 4 ends when the demo is done and v1.0.0 is tagged. Release after the demo rehearsals and the comprehension drill.

1. Check main: CI green, `make test`, `make docs`, and `make live-user` on the demo account within the last day.
2. Set the version to `1.0.0` in `pyproject.toml` and `src/ytmcp/__init__.py`.
3. In CHANGELOG.md rename `## [Unreleased]` to `## [1.0.0] - YYYY-MM-DD` (the release date) and add a new empty `## [Unreleased]` above it.
4. Check: `python scripts/release_notes.py 1.0.0` must print the notes and exit 0.
5. Commit (`chore(S4-7): release 1.0.0`), push, wait for CI.
6. Tag and push: `git tag -a v1.0.0 -m "ytmcp 1.0.0"` then `git push origin v1.0.0`.
7. The `release` workflow checks the versions again, runs the tests and the docs check, builds the wheel and publishes the GitHub release with the CHANGELOG section as its notes.
8. Close S4-3 (#27) and S4-7 (#31) with a link to the release; close H6 (#24) if no defect is open.

If the workflow fails, fix main, delete the tag (`git push origin :refs/tags/v1.0.0` and `git tag -d v1.0.0`) and tag again.
