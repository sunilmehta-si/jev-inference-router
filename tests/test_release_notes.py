import pytest

from scripts.release_notes import notes

CHANGELOG = """# Changelog

## [Unreleased]

## [1.2.0] - 2026-12-01

Two things.

### Added
- One.

## [1.1.0] - 2026-11-01

Older.
"""


def test_the_notes_are_the_section_of_the_version():
    assert notes("v1.2.0", CHANGELOG, "1.2.0") == "Two things.\n\n### Added\n- One."
    assert notes("v1.1.0", CHANGELOG, "1.1.0") == "Older."


@pytest.mark.parametrize(("tag", "version"), [("v1.2.0", "1.1.0"), ("v1.3.0", "1.3.0")])
def test_a_tag_that_is_not_the_version_or_not_in_the_changelog_stops_the_release(tag, version):
    with pytest.raises(SystemExit):
        notes(tag, CHANGELOG, version)
