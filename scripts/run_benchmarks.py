"""Measure the NFR-PERF targets of the SRS and optionally record them (H1, issue #19).

    python scripts/run_benchmarks.py           print the results
    python scripts/run_benchmarks.py --write   also save docs/test/benchmarks/<date>.md

Targets (SRS 5.1, for a 4-core, 8 GB laptop): NFR-PERF-1 local processing of 200 candidates under
1.0 s at p95; NFR-PERF-2 a cache-warm similar-videos call under 500 ms; NFR-PERF-3 the solver for
60 candidates and a 2-hour target under 200 ms; quota estimate under 5 ms; NFR-PERF-4 five
concurrent tool calls without deadlock and resident memory under 300 MB. Everything runs locally on
the fixture provider: no network, no quota. Exit code 0 when every target is met, else 1.
"""

from __future__ import annotations

import argparse
import asyncio
import gc
import json
import math
import os
import platform
import random
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from ytmcp.config import load_settings
from ytmcp.domain.constraint_solver import solve
from ytmcp.domain.ranker import rank_videos
from ytmcp.infra.clock import SystemClock
from ytmcp.infra.db import connect, migrate
from ytmcp.infra.quota_ledger import QuotaLedger
from ytmcp.models import Candidate, PlanItem, SolveSpec, Video
from ytmcp.providers.fixture import FixtureYouTubeProvider
from ytmcp.server import DEFAULT_FIXTURE_DIR, build_server
from ytmcp.services.quota_guard import QuotaGuard

RESULTS_DIR = Path(__file__).resolve().parents[1] / "docs" / "test" / "benchmarks"
WORDS = (
    "linear algebra matrix vector eigenvalue determinant basis span rank kernel calculus "
    "derivative integral limit series python tutorial lecture course proof theorem geometry "
    "probability statistics physics music guitar cooking travel history review"
).split()
CONCURRENT_TIMEOUT_S = 60.0


@dataclass(frozen=True)
class Timing:
    """p95 of `runs` timed repetitions; `size` is the input size where one applies."""

    p95_s: float
    runs: int
    size: int = 0
    target_s: int = 0


@dataclass(frozen=True)
class CachedTiming:
    p95_s: float
    runs: int
    provider_calls_after_warm: int


@dataclass(frozen=True)
class Concurrency:
    calls: int
    ok: int
    timed_out: bool
    elapsed_s: float


def p95(samples: list[float]) -> float:
    ordered = sorted(samples)
    return ordered[max(math.ceil(0.95 * len(ordered)) - 1, 0)]


def _time(fn: Callable[[], object], runs: int, warmup: int = 2) -> list[float]:
    for _ in range(warmup):
        fn()
    samples = []
    for _ in range(runs):
        start = time.perf_counter()
        fn()
        samples.append(time.perf_counter() - start)
    return samples


def _raw_videos(count: int, seed: int = 7) -> list[dict[str, Any]]:
    """Deterministic synthetic video records with varied text, as the API mapping produces."""
    rng = random.Random(seed)
    base = datetime(2025, 1, 1, tzinfo=UTC)
    out = []
    for i in range(count):
        words = rng.sample(WORDS, 8)
        out.append(
            {
                "id": f"b{i:010d}",
                "title": " ".join(words[:5]).title(),
                "description": " ".join(rng.choices(WORDS, k=60)),
                "tags": words[3:8],
                "category_id": rng.choice(["27", "28", "10"]),
                "duration_s": rng.randint(60, 3600),
                "channel_id": "UC" + f"{rng.randrange(20):02d}" * 11,
                "channel_title": f"Channel {i % 20}",
                "language": rng.choice(["en", "en", "de"]),
                "published_at": (base + timedelta(days=i)).isoformat(),
            }
        )
    return out


def measure_ranking(size: int = 200, runs: int = 30) -> Timing:
    """NFR-PERF-1: validate 200 raw records and score and rank them against a seed."""
    settings = load_settings()
    sim = settings.similarity
    weights = sim.video.model_dump()
    fields = (sim.field_weight_title, sim.field_weight_tags, sim.field_weight_description)
    raw = _raw_videos(size + 1)

    def once() -> object:
        videos = [Video.model_validate(r) for r in raw]
        return rank_videos(videos[0], videos[1:] + [videos[0]], weights, 10, field_weights=fields)

    return Timing(p95(_time(once, runs)), runs, size=size)


def _solve_inputs(size: int, target_s: int) -> tuple[list[Candidate], SolveSpec]:
    rng = random.Random(42)
    channels = [f"UC{chr(97 + i) * 22}" for i in range(12)]
    cands = [
        Candidate(
            video_id=f"p{i:010d}",
            channel_id=rng.choice(channels),
            duration_s=rng.randint(120, 1200),
            relevance=rng.random(),
        )
        for i in range(size)
    ]
    p = load_settings().playlist
    spec = SolveSpec(
        target_s=target_s,
        tolerance_pct=p.tolerance_pct,
        max_item_s=1200,
        per_channel_cap=p.per_channel_cap,
        dp_unit_s=p.dp_unit_s,
        dp_top_n=p.dp_top_n,
    )
    return cands, spec


def measure_solver(size: int = 60, target_s: int = 7200, runs: int = 30) -> Timing:
    """NFR-PERF-3: constraint solving for 60 candidates and a 2-hour target."""
    cands, spec = _solve_inputs(size, target_s)
    return Timing(p95(_time(lambda: solve(cands, spec), runs)), runs, size=size, target_s=target_s)


def measure_quota_estimate(runs: int = 500) -> Timing:
    """Quota estimate of a 20-item plan (SRS 6.1)."""
    with tempfile.TemporaryDirectory() as tmp:
        conn = connect(Path(tmp) / "q.db")
        try:
            migrate(conn)
            settings = load_settings()
            clock = SystemClock(reset_tz=settings.quota.reset_tz)
            guard = QuotaGuard(settings.quota, QuotaLedger(conn, clock), clock)
            plan = [PlanItem(endpoint="videos_list", count=1)] * 20
            samples = _time(lambda: guard.estimate(plan), runs)
        finally:
            conn.close()
    return Timing(p95(samples), runs)


class CountingProvider:
    """Wraps the fixture provider and counts every call made through it."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.calls = 0

    def __getattr__(self, name: str) -> Any:
        target = getattr(self._inner, name)
        if not callable(target):
            return target

        def counted(*args: Any, **kwargs: Any) -> Any:
            self.calls += 1
            return target(*args, **kwargs)

        return counted


def fixture_seed(fixture_dir: Path = DEFAULT_FIXTURE_DIR) -> str:
    """First result with tags of the recorded 'linear algebra' search."""
    videos: dict[str, dict[str, Any]] = {}
    for path in sorted(fixture_dir.glob("videos_list__*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("status", 200) < 400:
            for item in data["response"].get("items", []):
                videos.setdefault(item["id"], item)
    for path in sorted(fixture_dir.glob("search_list__*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        if data["args"].get("q") == "linear algebra":
            for item in data["response"]["items"]:
                vid = item["id"]["videoId"]
                if videos.get(vid, {}).get("snippet", {}).get("tags"):
                    return str(vid)
    raise RuntimeError("no recorded linear algebra seed with tags in the fixtures")


def _server(work: Path) -> tuple[Any, CountingProvider]:
    settings = load_settings(env={"YTMCP_DATA_DIR": str(work / "data")})
    provider = CountingProvider(FixtureYouTubeProvider(DEFAULT_FIXTURE_DIR))
    return build_server(settings, provider=provider), provider  # type: ignore[arg-type]


def _payload(result: Any) -> dict[str, Any]:
    content = result.content if hasattr(result, "content") else result
    for block in content:
        try:
            data = json.loads(getattr(block, "text", ""))
        except (TypeError, ValueError):
            continue
        if isinstance(data, dict) and "ok" in data:
            return data
    raise RuntimeError("tool result has no JSON envelope")


def measure_cached_similar_videos(work: Path, runs: int = 20) -> CachedTiming:
    """NFR-PERF-2: find_similar_videos after one warm-up call fills the cache."""
    server, provider = _server(work)
    args = {"video": fixture_seed(), "limit": 10}

    async def call() -> dict[str, Any]:
        return _payload(await server.call_tool("find_similar_videos", args))

    first = asyncio.run(call())
    if not first.get("ok"):
        raise RuntimeError(f"warm-up call failed: {first.get('error')}")
    provider.calls = 0
    samples = []
    for _ in range(runs):
        start = time.perf_counter()
        asyncio.run(call())
        samples.append(time.perf_counter() - start)
    return CachedTiming(p95(samples), runs, provider.calls)


def measure_concurrency(work: Path) -> Concurrency:
    """NFR-PERF-4: five tool calls in flight at once on one server, with a deadlock timeout."""
    server, _ = _server(work)
    seed = fixture_seed()
    calls = [
        ("find_similar_videos", {"video": seed, "limit": 10}),
        ("find_similar_videos", {"video": seed, "limit": 5}),
        ("summarise_video", {"video": seed}),
        ("get_quota_status", {}),
        ("get_auth_status", {}),
    ]

    async def run_all() -> list[dict[str, Any]]:
        results = await asyncio.wait_for(
            asyncio.gather(*(server.call_tool(name, a) for name, a in calls)),
            timeout=CONCURRENT_TIMEOUT_S,
        )
        return [_payload(r) for r in results]

    start = time.perf_counter()
    try:
        payloads = asyncio.run(run_all())
    except TimeoutError:
        return Concurrency(len(calls), 0, True, time.perf_counter() - start)
    ok = sum(1 for p in payloads if p.get("ok"))
    return Concurrency(len(calls), ok, False, time.perf_counter() - start)


def peak_rss_mb() -> float:
    """Peak resident memory of this process in MB (includes the interpreter and any test runner)."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        counters = Counters()
        counters.cb = ctypes.sizeof(Counters)
        psapi = ctypes.WinDLL("psapi")
        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        psapi.GetProcessMemoryInfo.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(Counters),
            wintypes.DWORD,
        ]
        psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
        handle = kernel32.GetCurrentProcess()
        if not psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
            raise OSError("GetProcessMemoryInfo failed")
        return counters.PeakWorkingSetSize / 2**20

    import resource

    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak / 2**20 if sys.platform == "darwin" else peak / 2**10


@dataclass(frozen=True)
class Row:
    name: str
    what: str
    measured: str
    target: str
    passed: bool


def run_all(work: Path) -> list[Row]:
    rank = measure_ranking()
    cached = measure_cached_similar_videos(work / "cached")
    solver = measure_solver()
    estimate = measure_quota_estimate()
    conc = measure_concurrency(work / "concurrent")
    gc.collect()  # close the servers' database files before the folder is removed (Windows)
    memory = peak_rss_mb()
    ms = 1000.0
    return [
        Row(
            "NFR-PERF-1",
            f"validate, score and rank {rank.size} candidates ({rank.runs} runs)",
            f"p95 {rank.p95_s * ms:.1f} ms",
            "p95 < 1000 ms",
            rank.p95_s < 1.0,
        ),
        Row(
            "NFR-PERF-2",
            f"cache-warm find_similar_videos ({cached.runs} runs, "
            f"{cached.provider_calls_after_warm} provider calls)",
            f"p95 {cached.p95_s * ms:.1f} ms",
            "p95 < 500 ms, 0 provider calls",
            cached.p95_s < 0.5 and cached.provider_calls_after_warm == 0,
        ),
        Row(
            "NFR-PERF-3",
            f"solver, {solver.size} candidates, {solver.target_s // 3600} h target "
            f"({solver.runs} runs)",
            f"p95 {solver.p95_s * ms:.1f} ms",
            "p95 < 200 ms",
            solver.p95_s < 0.2,
        ),
        Row(
            "quota estimate",
            f"20-item plan ({estimate.runs} runs)",
            f"p95 {estimate.p95_s * ms:.3f} ms",
            "p95 < 5 ms",
            estimate.p95_s < 0.005,
        ),
        Row(
            "NFR-PERF-4",
            f"{conc.calls} concurrent tool calls",
            f"{conc.ok} ok in {conc.elapsed_s * ms:.0f} ms"
            + (", timed out" if conc.timed_out else ""),
            f"all ok, no deadlock ({CONCURRENT_TIMEOUT_S:.0f} s limit)",
            conc.ok == conc.calls and not conc.timed_out,
        ),
        Row(
            "NFR-PERF-4",
            "peak resident memory of the benchmark process",
            f"{memory:.0f} MB",
            "< 300 MB",
            0 < memory < 300,
        ),
    ]


def machine() -> list[str]:
    return [
        f"- Python {platform.python_version()} ({platform.python_implementation()})",
        f"- OS {platform.platform()}",
        f"- CPU {platform.processor() or platform.machine()}, {os.cpu_count()} logical cores",
    ]


def _verdict(passed: bool) -> str:
    return "PASS" if passed else "FAIL"


def results_markdown(rows: list[Row], now: datetime) -> str:
    lines = [
        f"# Benchmarks {now.date().isoformat()}",
        "",
        "Produced by `python scripts/run_benchmarks.py --write` on the fixture provider"
        " (no network). SRS targets assume a 4-core, 8 GB laptop.",
        "",
        "## Machine",
        "",
        *machine(),
        "",
        "## Results",
        "",
        "| Requirement | What | Measured | Target | Result |",
        "|---|---|---|---|---|",
        *(
            f"| {r.name} | {r.what} | {r.measured} | {r.target} | {_verdict(r.passed)} |"
            for r in rows
        ),
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--write", action="store_true", help="save the results file")
    parser.add_argument("--out-dir", type=Path, default=RESULTS_DIR)
    args = parser.parse_args(argv)

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        rows = run_all(Path(tmp))
    for r in rows:
        print(f"{'PASS' if r.passed else 'FAIL'} {r.name}: {r.what}: {r.measured} ({r.target})")

    if args.write:
        args.out_dir.mkdir(parents=True, exist_ok=True)
        now = datetime.now(UTC)
        path = args.out_dir / f"{now.date().isoformat()}.md"
        path.write_text(results_markdown(rows, now), encoding="utf-8")
        print(f"results written to {path}")
    return 0 if all(r.passed for r in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
