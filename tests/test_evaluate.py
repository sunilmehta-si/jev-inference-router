import argparse
import json
import os
import subprocess
import sys
from collections import Counter

import pytest

from jev_router.config import Settings
from jev_router.decision import DecisionUnavailable, DemoDecider
from scripts import evaluate
from scripts.analyze import analysis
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


class ReversedFails(DemoDecider):
    """Decides every question, and fails each with the options in reverse order."""

    def __init__(self, settings):
        pass

    async def decide(self, question, documents, reverse=False):
        if reverse:
            raise DecisionUnavailable("timeout")
        return await super().decide(question, documents)


@pytest.mark.asyncio
async def test_a_failed_reversed_call_keeps_the_decision_of_the_first(tmp_path, monkeypatch):
    """It replaced the first call's route with None, so the case counted as a failed one."""
    monkeypatch.setattr(evaluate, "JevDecider", ReversedFails)
    settings = Settings(typesafe_key="t" * 24)
    monkeypatch.setattr(evaluate.Settings, "from_env", classmethod(lambda cls: settings))
    report = tmp_path / "report.json"
    options = argparse.Namespace(
        mode="live", include_qwen=False, reverse_options=True, output=report
    )
    assert await evaluate.run(options) == 0
    result = json.loads(report.read_text())
    assert result["jev_or_demo"]["successful_requests"] == 24
    assert result["option_order_checks"] == 0
    assert all(row["reversed_error"] == "decision_unavailable" for row in result["results"])


@pytest.mark.parametrize(
    ("variables", "named"),
    [
        ({}, "TYPESAFE_API_KEY"),
        ({"TYPESAFE_API_KEY": "your key here"}, "TYPESAFE_API_KEY must be"),
        ({"TYPESAFE_API_KEY": "t" * 24, "LLM_BASE_URL": "gateway:8000"}, "LLM_BASE_URL"),
    ],
)
def test_a_live_run_without_its_configuration_says_what_is_missing(tmp_path, variables, named):
    """It ended in the SDK's traceback, or in the one of ConfigError, where the router names it."""
    blank = {"TYPESAFE_API_KEY": "", "ROUTER_API_KEY": "", "ROUTER_MODE": "demo"}
    report = tmp_path / "report.json"
    command = [sys.executable, ROOT / "scripts/evaluate.py", "--mode", "live", "--output", report]
    env = os.environ | blank | variables
    done = subprocess.run(command, cwd=tmp_path, env=env, capture_output=True, text=True)
    assert done.returncode == 1 and not report.exists()
    assert done.stderr.startswith("Configuration: ") and named in done.stderr
    assert "Traceback" not in done.stderr and "ROUTER_API_KEY" not in done.stderr


@pytest.mark.asyncio
async def test_the_analysis_applies_the_limits_that_the_run_was_made_with(tmp_path, monkeypatch):
    """Only the confidence limit was in the report, so the row "(this run)" was worked out with the
    default of the other two, whatever ROUTE_NEEDS_CONTEXT_MAX and ROUTE_RELEVANCE_MIN had been."""

    class Unsure(DemoDecider):
        def __init__(self, settings):
            pass

        async def decide(self, question, documents, reverse=False):
            made = await super().decide(question, documents)
            changed = {"needs_context": 0.7, "relevance": {d["id"]: 1.0 for d in documents}}
            return made.model_copy(update=changed)

    monkeypatch.setattr(evaluate, "JevDecider", Unsure)
    settings = Settings(typesafe_key="t" * 24, needs_context_max=0.9, relevance_min=0.8)
    monkeypatch.setattr(evaluate.Settings, "from_env", classmethod(lambda cls: settings))
    path = tmp_path / "report.json"
    options = argparse.Namespace(
        mode="live", include_qwen=False, reverse_options=False, output=path
    )
    assert await evaluate.run(options) == 0
    report = json.loads(path.read_text())
    assert (report["needs_context_max"], report["relevance_min"]) == (0.9, 0.8)
    answered = report["accepted_nonclarify_count"]
    assert answered > 0
    assert f"| 0.65 (the default) | {answered} |" in analysis(report)


@pytest.mark.asyncio
@pytest.mark.parametrize("where", ["", "file/report.json"])
async def test_a_report_that_cannot_be_written_is_refused_before_the_paid_calls(
    tmp_path, monkeypatch, where
):
    """--output naming a directory ended in a traceback after all of the calls, with no report."""
    asked = []

    class Paid(DemoDecider):
        def __init__(self, settings):
            pass

        async def decide(self, *args, **options):
            asked.append(args)
            return await super().decide(*args, **options)

    monkeypatch.setattr(evaluate, "JevDecider", Paid)
    settings = Settings(typesafe_key="t" * 24)
    monkeypatch.setattr(evaluate.Settings, "from_env", classmethod(lambda cls: settings))
    (tmp_path / "file").write_text("not a directory")
    options = argparse.Namespace(
        mode="live", include_qwen=False, reverse_options=False, output=str(tmp_path / where)
    )
    with pytest.raises(SystemExit, match="Cannot write the report"):
        await evaluate.run(options)
    assert not asked
