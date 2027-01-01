import json
import math
from pathlib import Path

import pytest

from jev_router.policy import Policy
from scripts.analyze import EVALUATIONS, analysis, at_limit, most_wrong, paired, wilson

LIVE = json.loads((EVALUATIONS / "live-results.json").read_text())


def test_the_published_analysis_is_what_the_script_makes_of_the_recorded_run():
    page = (EVALUATIONS / "analysis.md").read_text()
    assert page == analysis(LIVE), "run python scripts/analyze.py --write"
    assert Path(EVALUATIONS / "README.md").exists()


def test_the_interval():
    # Newcombe (1998), table I: 81 of 263.
    low, high = wilson(81, 263)
    assert (round(low, 4), round(high, 4)) == (0.2553, 0.3662)
    assert wilson(0, 10)[0] == 0 and wilson(10, 10)[1] == pytest.approx(1)


def test_no_mistake_in_n_cases_is_not_a_proof():
    # The chance to see no mistake in 24 cases at that error rate is the 5% that is left.
    assert math.isclose((1 - most_wrong(24)) ** 24, 0.05)


def test_the_paired_comparison_counts_only_the_cases_that_differ():
    truth = ["x"] * 8
    first, second = ["x"] * 8, ["x"] * 3 + ["y"] * 5
    assert paired(first, second, truth) == (5, 0, 0.0625)
    assert paired(first, first, truth) == (0, 0, 1.0)
    # Both wrong in different ways is still no difference.
    assert paired(["y"], ["z"], ["x"]) == (0, 0, 1.0)


def row(expected, selected, confidence, needs_context=0.1):
    return {
        "expected": expected,
        "selected_route": selected,
        "confidence": confidence,
        "needs_context": needs_context,
    }


def test_a_question_answered_by_the_wrong_route_is_not_also_counted_as_clarified():
    """It was in both columns: answered by the wrong route, and clarified although answerable."""
    rows = [row("retrieve", "local_llm", 0.9), row("local_llm", "local_llm", 0.9)]
    assert at_limit(rows, 0.65) == (2, 1, 0), "both were answered, one of them wrongly"
    assert at_limit(rows, 0.95) == (0, 0, 2), "both were clarified"


def test_a_limit_trades_wrong_answers_for_needless_clarifications():
    rows = [
        row("local_llm", "local_llm", 0.9),
        row("retrieve", "retrieve", 0.6),
        row("retrieve", "local_llm", 0.5),
        row("clarify", "local_llm", 0.4),
        row("clarify", "clarify", 0.9),
        row("local_llm", "local_llm", 0.9, needs_context=0.7),
    ]
    assert at_limit(rows, 0) == (4, 2, 1)
    assert at_limit(rows, 0.55) == (2, 0, 2)
    assert at_limit(rows, 0.95) == (0, 0, 4)


def test_the_recorded_policy_is_the_analysed_policy():
    answered, wrong, _ = at_limit(LIVE["results"], LIVE["confidence_threshold"])
    assert answered == LIVE["accepted_nonclarify_count"]
    assert 1 - wrong / answered == LIVE["accepted_nonclarify_accuracy"]


def test_a_question_without_an_answer_counts_as_a_wrong_one():
    """A run with one failed call is written like any other, and ended here in a traceback."""
    report = json.loads(json.dumps(LIVE))
    first = report["results"][0]
    keep = ("id", "expected", "duration_ms")
    report["results"][0] = {k: first[k] for k in keep} | {"route": None, "error": "unavailable"}
    report["qwen_results"][1] |= {"route": None, "error": "generation_or_parse_failure"}
    right = [
        sum(r.get(key) == r["expected"] for r in rows)
        for rows, key in (
            (report["results"], "route"),
            (report["results"], "selected_route"),
            (report["qwen_results"], "route"),
        )
    ]
    page = analysis(report)
    for name, count in zip(
        ("Jev with the policy", "Jev's choice alone", "Local Qwen"), right, strict=True
    ):
        assert f"| {name} | {count}/24 |" in page
    assert "Jev gave no decision for 1 of the 24" in page
    assert "Jev's own choice was wrong 0 times in 23" in page, "it made no choice for the other"
    assert "Jev gave no decision" not in analysis(LIVE)


def test_the_words_of_the_analysis_follow_from_the_run():
    """The date, the number of questions and "no mistake" were those of the published run whatever
    the report held: a new run with mistakes was said to have none, beside a table that has them."""
    report = json.loads(json.dumps(LIVE)) | {"created_utc": "2027-01-05T09:30:00+00:00"}
    report["results"][0] |= {"selected_route": "retrieve", "route": "retrieve"}
    vague = next(r for r in report["results"] if r["expected"] == "clarify")
    vague["needs_context"] = 0.2
    for rows in ("results", "qwen_results"):
        report[rows] = report[rows][:-1]
    assert "The intervals overlap almost entirely" in analysis(report)
    report["rules"] = {"correct": 5}
    page = analysis(report)
    assert "The intervals do not all overlap." in page and "almost entirely" not in page
    assert page.startswith("# What 23 questions can say\n")
    assert "the run of 5 January 2027" in page and "2026" not in page
    assert "Jev's own choice was wrong for 1 of 23 questions" in page
    assert "No mistake" not in page and "has none to catch" not in page
    assert "at least 0.20. The default of 0.65 does not separate the two." in page


def test_the_relevance_scores_of_a_new_report_are_used():
    """Every report since 0.3.0 has them, and the page said "this report does not hold the relevance
    scores". It counted a question as answered that the policy had clarified for want of a
    document."""
    report = json.loads(json.dumps(LIVE))
    for r in report["results"]:
        r["relevance"] = {"setup.md": 1.9, "routing.md": 0.1}
    assert "| 0.65 (the default) | 14 | 0 | 2 |" in analysis(report)
    lost = next(r for r in report["results"] if r["route"] == "retrieve")
    lost["relevance"] = {"setup.md": Policy.relevance_min - 0.01, "routing.md": 0.1}
    lost["route"] = "clarify"
    page = analysis(report)
    assert "| 0.65 (the default) | 13 | 0 | 3 |" in page
    assert "does not hold the relevance" not in page
    assert "with the same recorded decisions and relevance scores:" in page
    lost["relevance"]["setup.md"] = Policy.relevance_min
    assert "| 0.65 (the default) | 14 | 0 | 2 |" in analysis(report)


def test_a_run_without_the_qwen_comparison_is_analysed_without_it():
    """`evaluate.py --mode live` without --include-qwen writes one, and it ended in a KeyError."""
    report = {k: v for k, v in LIVE.items() if k != "qwen_results"}
    page = analysis(report)
    assert "Qwen" not in page and "McNemar" not in page
    assert "| Jev with the policy | 22/24 |" in page and "| Keyword rules | 22/24 |" in page
    assert "the suite does not rank these systems.\n\n## The confidence limit" in page


def test_a_limit_set_for_the_run_is_not_called_the_default():
    """The row of ROUTE_CONFIDENCE_MIN was marked as the default, whatever it was set to, and a
    limit between two rows had no row."""
    report = json.loads(json.dumps(LIVE)) | {"confidence_threshold": 0.75}
    page = analysis(report)
    assert "| 0.65 (the default) | 14 |" in page and page.count("(the default)") == 1
    assert "| 0.70 | 14 |" in page and "| 0.75 (this run) | 14 |" in page
    assert "(this run)" not in analysis(LIVE)


def undecided(report, lost):
    """The report as evaluate.py writes it when the calls for the `lost` questions failed."""
    report = json.loads(json.dumps(report))
    keep = ("id", "expected", "duration_ms")
    report["results"] = [
        {k: r[k] for k in keep} | {"route": None, "error": "decision_unavailable"} if lost(r) else r
        for r in report["results"]
    ]
    return report


def test_a_run_in_which_jev_decided_nothing_ends_after_the_scores():
    """With a refused key every call fails, and the page was a traceback: "max() iterable argument
    is empty"."""
    page = analysis(undecided(LIVE, lambda r: True))
    assert "| Jev with the policy | 0/24 |" in page and "| Keyword rules | 22/24 |" in page
    assert "Jev gave no decision for any of the 24 questions" in page
    assert "## The confidence limit" not in page and "## The missing-context limit" not in page
    assert page.endswith(".\n")


@pytest.mark.parametrize(
    ("lost", "kind"), [("clarify", "that lacked context"), ("answerable", "that could be answered")]
)
def test_a_run_with_one_kind_of_question_undecided_does_not_compare_the_two(lost, kind):
    page = analysis(undecided(LIVE, lambda r: (r["expected"] == "clarify") == (lost == "clarify")))
    assert f"Jev decided no question {kind}, so this run cannot say what the limit" in page
    assert "got at most" not in page and "separate" not in page
    assert "| 0.65 (the default) |" in page and "## What would say more" in page


def test_a_report_without_questions_is_refused():
    with pytest.raises(SystemExit, match="no questions"):
        analysis(LIVE | {"results": []})
