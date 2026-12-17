import json
import os
import subprocess
import sys
from collections import Counter

from scripts.evaluate import ROOT, percentile, summarize


def test_percentiles_interpolate():
    assert percentile([10, 20, 30, 40], 0.5) == 25
    assert percentile([10, 20, 30, 40], 0.95) == 38.5
    assert percentile([7], 0.95) == 7 and percentile([], 0.5) is None


def test_a_failed_case_counts_against_the_score_but_not_in_the_latency():
    rows = [
        {"expected": "retrieve", "route": "retrieve", "duration_ms": 10},
        {"expected": "retrieve", "route": "clarify", "duration_ms": 30},
        {"expected": "clarify", "route": None, "duration_ms": 8000},
    ]
    summary = summarize(rows)
    assert (summary["cases"], summary["successful_requests"], summary["correct"]) == (3, 2, 1)
    assert summary["accuracy_over_all_cases"] == 0.3333 and summary["latency_p95_ms"] == 29
    assert summary["confusion_matrix"]["retrieve"] == {
        "local_llm": 0,
        "retrieve": 1,
        "clarify": 1,
    }


def test_the_suite_is_the_one_described():
    cases = json.loads((ROOT / "evaluations/cases.json").read_text())
    assert Counter(c["expected"] for c in cases) == dict.fromkeys(
        ("local_llm", "retrieve", "clarify"), 8
    )
    assert len({c["id"] for c in cases}) == len({c["question"] for c in cases}) == 24


def test_the_offline_evaluation_runs_from_any_directory(tmp_path):
    report = tmp_path / "report.json"
    command = [sys.executable, ROOT / "scripts/evaluate.py", "--output", report]
    subprocess.run(command, cwd=tmp_path, env=os.environ, check=True, capture_output=True)
    result = json.loads(report.read_text())
    assert result["mode"] == "demo" and result["estimated_jev_cost_usd"] == 0
    assert len(result["router_inputs"]) == 16
    assert all("relevance" in row for row in result["results"])
    recorded = json.loads((ROOT / "evaluations/demo-results.json").read_text())
    assert result["jev_or_demo"]["correct"] == recorded["jev_or_demo"]["correct"]
