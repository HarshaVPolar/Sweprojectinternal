# Test Report: H2, Mutation testing

Date: 2026-12-01. Branch: `main` (team choice for Step 0 hardening). Issue: #20. Tool: mutmut 3.9.0 in `.github/workflows/mutation.yml` (Ubuntu, Python 3.11; mutmut does not run on Windows).

## 1. Result

**Mutation testing works for the first time. Every surviving mutant in the six items #20 names is now killed or justified, except 10 solver tie-break mutants masked by the greedy alternative (section 5).** Since the scope first covered all six items, 169 more mutants are killed (2,824 to 2,993). The two large equivalent classes were accepted in bulk on 2026-12-01 (section 6).

| Run | Scope | Mutants | Killed | Survived | Timed out |
|---|---|---|---|---|---|
| Before 2026-12-01 | `domain/`, `quota_guard.py` | 0 tested | | | |
| 46530711623 (`0f74d3b`) | same | 2,273 | 1,865 (82.1%) | 403 | 5 |
| 46532064505 (`d255b95`) | + quota ledger, gate, approval page | 3,717 | 2,824 (76.0%) | 879 | 14 |
| 46538313401 (`b09c377`) | same | 3,717 | 2,935 (79.0%) | 772 | 10 |
| 46616675586 (`9540d47`) | same | 3,717 | 2,993 (80.5%) | 714 | 10 |

Timed-out mutants count as detected (the mutant made a test hang).

## 2. Why no mutant had ever been tested

Three defects, each fixed with a test or a CI change:

| Defect | Effect | Fix |
|---|---|---|
| `also_copy` named `services/__init__.py` but not the other services, and left out `resources/`, `requirements.lock`, `.github/` | mutmut's sandbox could not import `ytmcp.services.confirmation_gate`; the baseline test run failed before any mutant ran | copy list fixed; `tests/unit/test_mutation_config.py` checks every source module and every file the selected tests read (`4b11c19`) |
| `mutation.yml` ran `mutmut run` with `continue-on-error: true` | the workflow reported success although nothing was tested | the run step now fails visibly (`4b11c19`) |
| `test_no_stdout_in_module` reloaded `ytmcp.infra.oauth` | mutmut runs pytest several times in one process; after the reload `AuthResult` was a different class and `test_authoriser_arguments` failed, stopping the run | the test imports the module in a fresh interpreter (`0f74d3b`) |

While checking the test selection for other leaks, a Windows-only flaky failure in the approval-page security tests was found and fixed (#67, `4cadcb4`).

## 3. Tests added (each checked by applying its mutants by hand)

| Commit | Module (item) | What was untested |
|---|---|---|
| `e9a50fb` | TF-IDF (B14) | repeated tokens, custom weights on a non-empty corpus, a single weight-1 token, idf of a one-document corpus, idf of a term not in the corpus |
| `e9a50fb` | Quota ledger and guard (B16) | `spent_for` with a non-string id, the exhausted marker's timestamp, the reserve rounded down |
| `e9a50fb` | Solver (B12) | smallest valid inputs; per-channel cap counting; **relevance over length inside the window (the whole DP search could be replaced by `None` unnoticed)**; the top of the window; the longest set below it; greedy recovering a set hidden by unit rounding |
| `4ba378a` | Input validator | **error messages naming the user-facing parameter**; `visibility: None`; input of exactly the maximum length; a blank first `v=`; Shorts IDs starting or ending with `X` |
| `3ecce59` | Confirmation gate (B22) | gate key in a new nested folder and in the "another process wrote it first" branch; **the expiry instant itself** (tests used 901 s, not 900 s); asking again after a decision |
| after `a31a56d` | Confirmation gate (B22) | `load_proposal` fields read back; smallest valid secret and TTL; expiry reached exactly during elicitation; elicitation after a pending page withdraws the page approval |
| 2026-12-01 | Approval page (B22) | a decision retires the page (stops listening, removed); requests while a decision is being recorded get 409; a refusal without a body is answered at once, not after the drain timeout |
| 2026-12-01 | Gate (B22), solver (B12) | overlapping elicitations for one proposal ask once; a feasible set at exactly the window floor; equal relevance prefers the total closest to the target |
| `b09c377` | Approval page (B22) | **a refused GET (wrong Host or nonce) must not be followed by the page and its CSRF value**; malformed requests (no or non-numeric Content-Length, empty body, exactly 4 KiB, invalid UTF-8, no decision); a failing decide callback; a slow client |

The approval-page case is the most important. Mutants that made `_checked` return `True` after refusing would send the 403 and then the full page with its CSRF value to a DNS-rebinding request. The existing tests used `http.client`, which reads only the first response, so they could not see it. The code was correct; the test now proves it.

## 4. Survivors judged equivalent (no test can tell them apart)

| Kind | Count now | Why |
|---|---|---|
| Error message wording only (`raise X("...")` -> `X(None)`, `"XX...XX"`) | 243 | Tests check error codes and types, which are the contract; the wording is not. Messages that name a user-facing parameter are now pinned (validator) |
| Letter case of literals, mostly SQL (`INSERT` -> `insert`) | about 170 | SQLite keywords and identifiers ignore case |
| `_items_hash` JSON options (`sort_keys`, `separators`, `ensure_ascii`) | 8 | The hash is only compared with one computed by the same function, so any consistent format gives the same answer |
| Cosine: empty-vector shortcut and choosing the smaller vector | 4 | cosine is symmetric; an empty vector gives 0.0 either way |
| TF-IDF `tf = count * total`, `/ 1` -> `* 1` | 2 | vectors are L2-normalised, so a common factor cancels |
| Ledger `if row` / `else 1` on aggregate queries | 4 | `SELECT SUM(...)` always returns one row |
| Solver: tie-breaking duplicate candidates, `count >= cap` in the drop loop, `round(..., 10)`, `solve` with an empty selection and `lo = 0` | about 6 | identical candidates; a channel at the cap drops nothing; `SolveSpec` caps tolerance at 50 %, so `lo` is at least 1 |
| Validator `max_video_duration_s` branch | 1 | the fallback branch maps to the same name |
| `verify_and_consume` `or` -> `and` | 1 | the final `UPDATE ... WHERE approval_state = 'granted'` still refuses a pending or denied approval (defence in depth) |
| `decide` `rowcount != 1` return | 1 | reachable only from a second process; `_decide_lock` serialises one process |
| `request_approval` early return for granted or denied | 1 | both the page and the elicitation handler check the same states again and give the same answer |
| `_digest` arguments on the elicitation path | 3 | there the stored hash is only checked for presence, never compared |
| Default `ttl_minutes` | 1 | the server always passes it from `config/default.toml` |
| Approval page thread options (`daemon`, `poll_interval`, `join` timeout and conditions in shutdown) | about 15 | `daemon` only matters at interpreter exit; `httpd.shutdown()` already waits for the serving loop, so the join adds nothing observable |
| Approval page `decided = None` at start, `ok = None`, `length = -2` | 3 | falsy like `False`; both negative |
| Gate `_get_async_lock(None)` | 1 | every proposal would share one lock: coarser, same results |
| Gate summary and playlist-title truncation (150 -> 151, 200 -> 201, no limit) | about 6 | the request model already caps the title at 150 characters; the shortfall message is built short |
| `solve` result without `items=[]` or `total_s=0` | 2 | those are the `SolveResult` defaults |
| Solver search ranges (`range(uhi + 1)`, `range(2, ...)`, `range(1, uhi - 1)`) and the shortfall `< hi` | 4 | sets with units inside the window are found by the feasible search first; the shortfall pass only decides below the window, and an empty set is filtered out |
| Solver `greedy_cand or ...`, `sort(key=None)` | 2 | an empty greedy set sorts last and is never chosen over a real one; keys end in the sorted video IDs, so they never tie and tuples sort the same |
| Gate key creation options (`token_bytes()` without a size, `O_BINARY` lookups, the file mode on Windows) | 5 | `token_bytes()` defaults to 32 bytes; `os.O_BINARY` exists wherever it matters (Windows), and its default is never used; Windows ignores the mode bits apart from read-only |
| `load_proposal` passing `channel_id=""`, `channel_title=""` | 2 | the same values are the item model's defaults |
| Elicitation approval value (`token_hex(16)` -> `None`, default size, 17) and `resume = None` | 4 | on the elicitation path the value only feeds a digest whose presence is checked; `None` is falsy like `False` |
| Second expiry check before eliciting (`>=` -> `>`) and `_get_async_lock(None)` there | 2 | the same instant was checked a moment earlier while preparing; a shared lock gives the same results |
| Drain loop details (`chunk = None`, `if chunk`, `> 1`, `8193`, `return`) | 6 | each drains a little less, which can only bring back the connection-reset race of #67; the #67 regression test catches that race only some of the time, so these cannot be killed reliably |
| Approval page `close_connection`, `Content-Length: None` | 4 | HTTP/1.0 closes every connection; clients read to close |

Observation, not a defect: the solver counts durations in 10 s units rounded half up (build contract), so a set whose exact total fits the top of the window can exceed it in units (2 x 525 s = 106 units > 105). The greedy pass in exact seconds recovers it; a test now pins that.

## 5. What is left (run 46616675586)

| Module | In #20 scope | Logic survivors | State |
|---|---|---|---|
| Gate, approval page, solver, validator, TF-IDF, ledger, cosine | yes | 107 | all in the equivalent kinds of section 4, except the 10 below |
| sanitiser, taste profile, stats, ranker, difficulty | no | 103 | not triaged; scope decision open (section 6) |

The full list with diffs is in the `mutmut-results` artifact of each run (`mutmut-survivors.txt`).

Not killed, masked by the greedy alternative: the closest-shortfall search's relevance tie-break (`-round(..., 9)` sign and rounding, 10 mutants on the DP and greedy keys). Greedy always proposes the most relevant videos first, so for two shortfall sets of equal length the more relevant one is reached either way in every case tried. A test would need a pool where greedy misses the most relevant equal-length set; left open as low value.

## 6. Decisions

| Date | Decision | By |
|---|---|---|
| 2026-12-01 | The two large equivalent classes, error-message wording only and letter case of literals (mostly SQL), are accepted as justified in bulk, with the reasons in section 4, instead of one by one. A wording mutant on a message that names a user-facing parameter is not covered: those messages are pinned by tests. | HarshaVPolar |
| 2026-12-01 | The 10 solver tie-break mutants masked by the greedy alternative (section 5) are accepted as justified. | HarshaVPolar |
| 2026-12-01 | The five domain modules outside #20 (sanitiser, taste profile, stats, ranker, difficulty) are out of scope for v1.0.0; their 103 logic survivors stay untriaged. #20 is closed. | HarshaVPolar |
