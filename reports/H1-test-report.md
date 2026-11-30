# Test Report: H1, Benchmarks (and defect #66)

Date: 2026-12-01. Branch: `main` (team choice for Step 0 hardening). Issues: #19 (H1), #66 (defect found by H1). Requirements: NFR-PERF-1 to NFR-PERF-4.

## 1. Result

**Every NFR-PERF target is met, with a wide margin.** The concurrency benchmark found a real defect (#66), fixed in the same change.

| Requirement | Measured (p95) | Target | Margin |
|---|---|---|---|
| NFR-PERF-1: validate, score and rank 200 candidates | 17.5 ms | under 1,000 ms | 57x |
| NFR-PERF-2: cache-warm `find_similar_videos`, 0 provider calls | 9.4 ms | under 500 ms | 53x |
| NFR-PERF-3: solver, 60 candidates, 2-hour target | 3.9 ms | under 200 ms | 51x |
| Quota estimate, 20-item plan | 0.003 ms | under 5 ms | over 1,000x |
| NFR-PERF-4: 5 concurrent tool calls | all 5 ok in 35 ms | no deadlock | |
| NFR-PERF-4: peak resident memory | 90 MB | under 300 MB | 3x |

Recorded in `docs/test/benchmarks/2026-11-30.md` (UTC date of the run). Machine: Windows 11, Python 3.12.4, Intel, 22 logical cores. That is faster than the SRS reference laptop (4 cores, 8 GB); the margins leave room for it.

| Check | Result |
|---|---|
| New tests before the change | 8 benchmark tests; failed as expected (no script) |
| After the script | 4 passed; the concurrency and memory tests failed on defect #66 |
| Regression test for #66 before the fix | Failed in 5 of 5 runs (`InterfaceError`, `IndexError`, half-read rows) |
| After the fix | Regression test passed in 3 of 3 runs; 8 benchmark tests pass |
| Full suite and lint | 1,275 passed, 0 failed; lint clean |

## 2. How it is measured

`scripts/run_benchmarks.py` runs everything locally on the fixture provider (no network, no quota). Each timing takes 2 warm-up runs, then 20 to 500 timed runs, and reports the 95th percentile. NFR-PERF-1 uses 201 deterministic synthetic records: pydantic validation of the raw records, then `rank_videos` (tokenising, TF-IDF, cosine, weighted components, sort). NFR-PERF-2 counts provider calls after one warm-up call; the timed calls make none. Memory is the peak working set (Windows) or `ru_maxrss` (Linux, macOS) of the whole benchmark process, interpreter and test runner included, so it overstates the server alone.

`tests/benchmark/test_nfr_perf.py` (marker `benchmark`) holds the script to the targets and checks the recording; it runs in every CI job.

## 3. Defect #66: concurrent tool calls

The MCP SDK runs synchronous tool and resource handlers in worker threads (`anyio.to_thread.run_sync`), and every handler shares the one SQLite connection from `build_runtime`. Five overlapping calls failed with `sqlite3.InterfaceError` or half-read rows.

Fix in `server.py`: `LimitedServer` holds one lock around every tool and every resource handler (resources are now registered through `LimitedServer` too, without the rate limiter). Synchronous handlers take it in their worker thread; asynchronous ones (`confirm_playlist`) poll it every 5 ms so the event loop never blocks and a cancelled call cannot leak it. Overlapping calls now queue.

Consequence to know: `confirm_playlist` holds the lock while it waits for the human's approval by elicitation, so other calls wait until the person answers. The loopback approval page writes from its own thread under the gate's existing lock, not this one, so it cannot deadlock.

## 4. Not verified

- Overlapping calls over stdio from a real client (Claude Desktop) were not reproduced; the in-process path goes through the same SDK threading.
- The benchmarks were not run on the reference 4-core laptop. CI runners (2 to 4 cores) run them on every push.

## 5. Full suite

Full suite after the fix (Windows, Python 3.12): 1,275 passed, 1 skipped (POSIX only), 0 failed. Lint, mypy on domain, import-linter and `bandit -ll` pass.
