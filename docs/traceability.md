# Traceability matrix

Seeded from SRS Appendix E and maintained alongside implementation. Columns are filled progressively through the planned stages. A star marks a brain note that is planned and written later.

| Requirement | Design element | Build item | Issue | PR | Test | Skill | Brain note |
|---|---|---|---|---|---|---|---|
| FR-1 | SimilarityService, TfIdfVectoriser, WeightedRanker | B10, B14, B23, B26 | | | unit scoring; system FR-1; negative invalid ID and missing tags | video-to-playlist (step 2) | [[tf-idf-cosine]], [[youtube-api-quota]] |
| FR-2 | SimilarityService, ChannelProfileBuilder, WeightedRanker | B23, B27 | | | unit ranker; system FR-2; negative handle not found | - | [[channel-similarity]] * |
| FR-3 | RecommendationService, TasteProfile, MMR, recommend_videos tool | B28 | | | unit taste and MMR; system FR-3 (exclusions, channel cap, because, EMPTY_PROFILE, AUTH_REQUIRED) | - | [[taste-profile-design]] * |
| FR-4 | EngagementService, domain stats, analyse_engagement tool | B29 | | | unit stats (buckets, quartiles, trend gaps, comparison); system FR-4 (dimensions, limitations, empty period, no writes) | - | [[engagement-metrics]] * |
| FR-5 | PlaylistService, ConstraintSolver, ConfirmationGate, propose_playlist and confirm_playlist tools, FixtureTransport fallbacks | B11, B12, B13, B22, B24, B25 | | | unit constraints and durations; system FR-5; negative channel required and partial resume | video-to-playlist (steps 3 to 5) | [[iso8601-durations]], [[playlist-constraints]] |
| QTA, TQ-6 | QuotaGuard, QuotaLedger | B16 | | | unit and system reject-before-call; negative quotaExceeded | video-to-playlist (SK-6) | [[youtube-api-quota]] |
| SEC-1, SEC-2 | OAuthManager, TokenStore | B19, B20 | | | security scopes and storage; negative expired token | - | [[oauth-testing-mode]] |
| SEC-7, NFR-CMP-1, BR-5 | scripts/purge_cache.py (Cache.purge, purge_expired, TokenStore.delete), privacy notice and attribution in docs/user/guide.md and README | H3 | #21 | | unit purge (all, expired only, tokens, kept tables, nothing readable after purge, confirmation, file closed) | - | - |
| SEC-9, NFR-MNT-1, SRS 6.4 licences | requirements.lock (CI test job installs from it), lock workflow, blocking audit job (pip-audit, licence allow-list, bandit -ll), ruff C90 | H4 | #22 | | unit dependencies (exact pins, direct deps covered, licence rule and installed licences, audit job blocking) | - | - |
| SE-7, SRS 6.4 privacy notice | docs/user/guide.md, docs/testing.md, docs/defects.md, docs/api/tools.md, scripts/build_docs.py (docs/api/reference.md), README, CHANGELOG | H5, S4-3 | #23, #27 | | unit docs (server surface, reference current, catalogue complete, guide sections and error codes, test docs and defect log) | - | - |
| SEC-4 | InputValidator, Sanitiser | B10 | | | unit; security fuzz | - | [[prompt-injection]] |
| SEC-5, SEC-6 | ConfirmationGate, LoopbackApprovalServer, Sanitiser | B10, B22, B25, B31 | | | security gate bypass and injection corpus; system FR-5; skill text checks | video-to-playlist (SK-3) | [[prompt-injection]], [[approval-gate-design]] * |
| QTA-6, UI-5 | get_quota_status, get_auth_status, four resources, per-call quota report | B30 | | | system status tools and resources (real ledger, spent and remaining, no token value) | - | - |
| SEC-11, NFR-REL-1, NFR-REL-2 | RateLimiter (wraps every tool), LiveYouTubeProvider | B15, B21, B30 | | | unit; negative rate limit and API errors; system rate limit over MCP | - | [[rate-limiting-backoff]] * |
| SE-6, TQ-5 | YouTubeProvider and implementations | B04, B06, B21 | | | integration contract tests | local-check | [[provider-pattern]] *, [[fixture-recording-strategy]] |
| SK-1 to SK-8, TQ-7 | skills/video-to-playlist, evals/, scripts/run_skill_evals.py | B31, B33 | | | skill evals (four scenarios, server side automated; client side human-judged) | video-to-playlist | [[agent-skills-format]] |
| SK-9 to SK-12 | scripts/local_check.py | B32 | | | skill eval | local-check | [[local-check-design]] * |
| SK-13 to SK-16 | brain/ vault and skills | Stage 1 | | | CI brain-note validation | brain-ingest, brain-refine, brain-query | [[para-method]] *, [[second-brain-schema]] * |
| NFR-PERF-1 to NFR-PERF-6, NFR-MNT-2, NFR-POR-1 | scripts/run_benchmarks.py, LimitedServer handler lock, CI | B18, H1 | #19, #66 | | benchmark NFR-PERF-1 to 4 (tests/benchmark, docs/test/benchmarks); negative regression #66 (concurrent calls); 3-OS matrix; coverage gates | - | [[sqlite-wal]] |
