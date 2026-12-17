import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_every_link_to_a_file_in_the_documentation_has_a_file():
    pages = [ROOT / "README.md", *ROOT.glob("docs/*.md"), *ROOT.glob("evaluations/*.md")]
    links = 0
    for page in pages:
        for target in re.findall(r"\]\((?!https?:|#)([^)#]+)", page.read_text()):
            assert (page.parent / target).exists(), f"{page.name}: {target}"
            links += 1
    assert links > 10


def test_the_range_in_the_readme_is_the_one_in_the_analysis():
    readme = " ".join((ROOT / "README.md").read_text().split())
    low, high = re.search(r"22 right means somewhere between (\d+%) and (\d+%)", readme).groups()
    assert f"| 22/24 | {low} to {high} |" in (ROOT / "evaluations/analysis.md").read_text()
