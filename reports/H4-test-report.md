# Test Report: H4, Dependency pinning, licences and final security run

Date: 2026-12-01. Branch: `main` (team choice for Step 0 hardening). Issue: #22. Requirements: SEC-9, NFR-MNT-1, SRS section 6.4.

## 1. Result

| Acceptance criterion | Result |
|---|---|
| `requirements.lock` is current | Every direct dependency is pinned exactly once (tests). The CI test job now installs from the lock, so tests run on the pinned versions. Regenerated on Python 3.11 / Ubuntu by the new `lock` workflow; see section 5 |
| A licence report is generated | CI uploads `licenses.md` and now fails on a licence outside the allow-list |
| The complexity check passes | ruff `C90`, `max-complexity = 10`, is part of `make lint`: pass |
| All security tests are green | `pytest -m security` passes in the full suite; `pip-audit` finds no known vulnerabilities in the lock; bandit finds nothing of medium or high severity |

| Check | Result |
|---|---|
| New tests before the change | 16 tests; 14 passed at once (lock and licences already in order), 2 failed as expected (audit job not blocking, no licence enforcement or bandit) |
| `tests/unit/test_dependencies.py` after the change | 16 passed |
| `make lint` | Pass |
| Full suite `pytest -m "not live"` (Windows, Python 3.12) | 1,266 passed, 1 skipped (POSIX only), 0 failed |

## 2. CI changes

| Job | Before | After |
|---|---|---|
| test (Ubuntu, 3.11) | `pip install -e ".[dev]"`: newest versions | `pip install -r requirements.lock`, then the project with `--no-deps`, then `pip check` |
| test-os (Windows, macOS) | newest versions | unchanged on purpose: catches an upstream break before the lock is refreshed |
| audit | `continue-on-error: true`, so it never failed the build | blocking: `pip_audit -r requirements.lock`, licence allow-list, `bandit -r src -ll` |
| lock (new, manual) | none | regenerates the lock on Ubuntu 3.11, checks it, audits it and uploads it as an artifact |

## 3. Licences

Allowed: MIT, MIT-0, BSD (2-, 3-clause, 0BSD), Apache-2.0, ISC, PSF, MPL-2.0, Unlicense. Rejected: GPL, AGPL, LGPL and unknown licences. An `OR` expression passes when one option is allowed; every `AND` part must be allowed. The unit test applies this rule exactly; the CI step uses pip-licenses partial matching on the same list.

Installed set on 2026-12-01 (97 third-party packages, Windows, Python 3.12): MIT 49, BSD 21, Apache-2.0 19 (2 of them dual-licensed with BSD), PSF 4, MPL-2.0 3 (certifi, hypothesis, pathspec), MIT-0 1. No package is rejected. MPL-2.0 is file-level copyleft and applies only if those files are modified; they are used unmodified.

Open for the team: the repository has no `LICENSE` file, so `ytmcp` itself reports "UNKNOWN" (excluded from the check). SRS 6.4 asks for licences compatible with the course repository; confirm the course's licence. If it is permissive, the allow-list stands.

## 4. Bandit triage

`bandit -r src`: 15 findings, all low severity, none medium or high. CI fails from medium upwards. Each low finding was read:

| Rule | Where | Why it is acceptable |
|---|---|---|
| B101 assert (8) | `domain/input_validator.py` 253, 258; `infra/approval_server.py` 43, 226; `infra/oauth.py` 494; `services/confirmation_gate.py` 521; `services/playlist_service.py` 305, 360 | Type narrowing after a check that already guarantees the value. None is a security check: with `python -O` the next line fails closed (attribute error), it never grants an approval |
| B110 try/except/pass (3) | `infra/approval_server.py` 199; `providers/live.py` 207; `services/confirmation_gate.py` 596 | Best-effort steps: opening a browser (the URL is also printed), reading an error body, stopping an approval page |
| B311 random (2) | `infra/clock.py` 82; `providers/live.py` 231 | Seeded or jitter generators for retry back-off, not for secrets. Approval values use HMAC with a key from `secrets` |
| B105 hardcoded password (2) | `resources/auth_status.py` 14; `tools/get_auth_status.py` 28 | False positive: the key `has_token` with the value `False` |

## 5. Lock regeneration

The `lock` workflow ran on 2026-12-01 (run 46522946391, Python 3.11 / Ubuntu): `pip check` clean, `pip-audit` no known vulnerabilities. Changes against the old lock:

| Package | Old | New | Note |
|---|---|---|---|
| httpx | 0.28.1 | 0.29.0 | Runtime dependency. The Windows and macOS CI jobs and the local run (Python 3.12) already test on 0.29.0 |
| httpcore2, httpx2 | 2.16.2 | 2.17.0 | |
| jeepney, SecretStorage | missing | 0.9.0, 3.5.0 | Linux backend of `keyring`. The old lock lacked them; `pip install -r` filled the gap silently with whatever was newest |
| coverage, cyclonedx-python-lib, filelock, hypothesis, platformdirs, python-discovery, uvicorn, virtualenv | | patch or minor bumps | Dev tools and their dependencies |

Because of the missing keyring backend, CI now installs the lock with `--no-deps`: a package missing from the lock makes `pip check` fail instead of being installed unpinned. The workflow keeps the order of `pip freeze` (by package name), so a later refresh shows only version changes.

## 6. Not verified here

- The CI jobs that install from the lock run on Python 3.11 / Ubuntu; this machine has neither. They are checked by the first CI run after the push.
