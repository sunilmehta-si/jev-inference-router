"""The published numbers: that they still describe this router, and that the pages quote them."""

import json
from pathlib import Path

from jev_router.inputs import fingerprint

ROOT = Path(__file__).resolve().parents[1]
LIVE = json.loads((ROOT / "evaluations/live-results.json").read_text())

# What Jev was sent on 6 October 2026, when live-results.json was recorded (commit cccaff9).
RECORDED_INPUTS = "99b77c7f9339744e"


def test_jev_is_still_sent_what_it_was_sent_when_the_results_were_recorded():
    assert LIVE.get("router_inputs", RECORDED_INPUTS) == fingerprint(), (
        "The routing instructions or the documents changed, so the published results are about "
        "another router. Run make evaluate-live and publish its report."
    )


def row(page, first_cell):
    """The cells of the one table row that starts with this text."""
    (line,) = [x for x in page.splitlines() if x.startswith(f"| {first_cell} |")]
    return [cell.strip() for cell in line.strip("|").split("|")]


def test_the_readme_quotes_the_recorded_results():
    readme = (ROOT / "README.md").read_text()
    for name, key in (
        ("Jev plus routing policy", "jev_or_demo"),
        ("Local Qwen JSON classification", "local_qwen"),
        ("Simple keyword rules", "rules"),
    ):
        result = LIVE[key]
        _, matched, p50, p95 = row(readme, name)[:4]
        share = f"{result['correct']}/{result['cases']} ({result['correct'] / result['cases']:.1%})"
        assert matched == share, name
        if key != "rules":
            for shown, percentile in ((p50, "latency_p50_ms"), (p95, "latency_p95_ms")):
                milliseconds = int(shown.removesuffix(" ms").replace(",", ""))
                assert abs(milliseconds - result[percentile]) <= 0.5, name
    assert f"${LIVE['estimated_jev_cost_usd']:.8f}" in readme
    assert f"**{LIVE['option_order_disagreements']} selected-route disagreements" in readme


def test_the_summaries_follow_from_the_recorded_cases():
    results = LIVE["results"]
    assert sum(r["route"] == r["expected"] for r in results) == LIVE["jev_or_demo"]["correct"]
    assert sum(r["input_tokens"] for r in results) == LIVE["measured_input_tokens"]
