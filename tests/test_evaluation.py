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
