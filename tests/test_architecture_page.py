import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_the_page_places_every_module():
    page = (ROOT / "docs/architecture.md").read_text()
    listed = set(re.findall(r"`(\w+\.py)`", page))
    modules = {p.name for p in (ROOT / "jev_router").glob("*.py")}
    plumbing = {"__init__.py", "__main__.py", "app.py", "config.py"}
    elsewhere = {"models.py", "retrieval.py", "pricing.py"}
    assert listed == modules - plumbing - elsewhere
