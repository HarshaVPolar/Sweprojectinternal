"""Benchmarks for NFR-PERF-1 to NFR-PERF-4 (H1, issue #19).

scripts/run_benchmarks.py measures; these tests hold it to the SRS targets. With --write the script
records the numbers in docs/test/benchmarks/<date>.md. Targets are for a 4-core, 8 GB laptop.
"""

import importlib.util
import re
import sys
from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.benchmark

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "run_benchmarks.py"


def _load() -> Any:
    spec = importlib.util.spec_from_file_location("run_benchmarks_h1", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["run_benchmarks_h1"] = module
    spec.loader.exec_module(module)
    return module


rb = _load()


def test_perf1_local_processing_of_200_candidates_under_1s_at_p95() -> None:
    result = rb.measure_ranking()
    assert result.size == 200
    assert result.runs >= 20
    assert result.p95_s < 1.0


def test_perf2_cache_warm_similar_videos_under_500ms(tmp_path: Path) -> None:
    result = rb.measure_cached_similar_videos(tmp_path)
    assert result.runs >= 10
    assert result.provider_calls_after_warm == 0, "the timed calls must be served from the cache"
    assert result.p95_s < 0.5


def test_perf3_solver_60_candidates_2h_target_under_200ms() -> None:
    result = rb.measure_solver()
    assert result.size == 60
    assert result.target_s == 7200
    assert result.p95_s < 0.2


def test_quota_estimate_under_5ms() -> None:
    result = rb.measure_quota_estimate()
    assert result.runs >= 100
    assert result.p95_s < 0.005


def test_perf4_five_concurrent_tool_calls_without_deadlock(tmp_path: Path) -> None:
    result = rb.measure_concurrency(tmp_path)
    assert result.calls == 5
    assert result.ok == 5
    assert not result.timed_out


def test_perf4_resident_memory_under_300mb(tmp_path: Path) -> None:
    rb.measure_concurrency(tmp_path)
    peak = rb.peak_rss_mb()
    assert 0 < peak < 300


def test_script_writes_results_only_with_flag(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out_dir = tmp_path / "results"
    assert rb.main(["--out-dir", str(out_dir)]) == 0
    printed = capsys.readouterr().out
    for name in ("NFR-PERF-1", "NFR-PERF-2", "NFR-PERF-3", "NFR-PERF-4", "quota estimate"):
        assert name in printed
    assert not out_dir.exists()

    assert rb.main(["--write", "--out-dir", str(out_dir)]) == 0
    files = list(out_dir.glob("*.md"))
    assert len(files) == 1
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}\.md", files[0].name)
    text = files[0].read_text(encoding="utf-8")
    assert "p95" in text and "PASS" in text
    assert "cpu" in text.lower() and "python" in text.lower()


def test_script_exits_1_when_a_target_is_missed(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    slow = rb.measure_solver()
    monkeypatch.setattr(
        rb, "measure_solver", lambda: slow.__class__(**{**vars(slow), "p95_s": 9.0})
    )
    assert rb.main(["--out-dir", str(tmp_path / "r")]) == 1
    assert "FAIL NFR-PERF-3" in capsys.readouterr().out
