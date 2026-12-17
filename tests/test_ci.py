"""CI checks the tested dependency versions against the OSV database, with a pinned osv-scanner."""

import re
from pathlib import Path

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github/workflows"
CI = (WORKFLOWS / "ci.yml").read_text()


def test_ci_scans_the_tested_requirements_for_known_vulnerabilities():
    assert re.search(
        r"osv-scanner\"? scan source --lockfile requirements\.txt:requirements-tested\.txt", CI
    )


def test_the_scanner_is_pinned_by_version_and_checksum():
    assert re.search(r"OSV_SCANNER_VERSION: v\d+\.\d+\.\d+", CI)
    assert re.search(r"OSV_SCANNER_SHA256: [0-9a-f]{64}", CI)
    assert "sha256sum -c -" in CI


def test_every_action_is_pinned_by_commit_and_every_job_has_a_time_limit():
    for workflow in WORKFLOWS.glob("*.y*ml"):
        text = workflow.read_text()
        for action in re.findall(r"uses: (\S+)", text):
            assert re.search(r"@[0-9a-f]{40}$", action), f"{workflow.name}: {action}"
        jobs = text.split("\njobs:\n")[1]
        assert len(re.findall(r"^    runs-on:", jobs, re.M)) == len(
            re.findall(r"^    timeout-minutes:", jobs, re.M)
        ), workflow.name
