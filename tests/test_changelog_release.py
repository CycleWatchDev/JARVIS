"""CHANGELOG.md and the release workflow (.github/workflows/release.yml).

A pushed tag like v1.0.1 becomes a GitHub release whose notes are that version's section of
CHANGELOG.md, cut out by .github/scripts/changelog_section.py. These tests check the changelog
has a section for every version, that the script cuts out exactly the right section, and that
the workflow stays locked down (only GITHUB_TOKEN, write access for that one job).
"""
import importlib.util
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CHANGELOG = ROOT / "CHANGELOG.md"
SCRIPT = ROOT / ".github" / "scripts" / "changelog_section.py"
WORKFLOW = ROOT / ".github" / "workflows" / "release.yml"

# Every version released so far. Add the new one here when you release it.
RELEASED = ["1.0.1", "1.0.0"]

_spec = importlib.util.spec_from_file_location("changelog_section", SCRIPT)
cs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cs)

SAMPLE = """# Changelog

Intro text.

## [Unreleased]

### Added
- Something new that isn't out yet.

## [2.1.0] - 2027-01-05 - Gesture fixes

### Fixed
- Two fingers scroll the right way.

### Added
- A wave also wakes the screen.

## [2.0.0] - 2026-12-30

- A very short release with no name.

## [1.9.9] - 2026-12-01 - Empty one

[Unreleased]: https://example.com/compare/v2.1.0...HEAD
[2.1.0]: https://example.com/compare/v2.0.0...v2.1.0
"""


def changelog_text():
    return CHANGELOG.read_text(encoding="utf-8")


def run_script(*args):
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True, timeout=60, cwd=str(ROOT),
    )


# --- CHANGELOG.md itself ---------------------------------------------------------------------

def test_changelog_has_unreleased_first_then_every_released_version_newest_first():
    found = cs.versions(changelog_text())
    assert found[0] == "Unreleased"
    released = [v for v in found if v != "Unreleased"]
    for version in RELEASED:
        assert version in released, "CHANGELOG.md has no section for " + version
    as_numbers = [tuple(int(p) for p in v.split(".")) for v in released]
    assert as_numbers == sorted(as_numbers, reverse=True), "newest version goes first"
    assert len(set(released)) == len(released), "a version appears twice"


@pytest.mark.parametrize("version", RELEASED)
def test_every_released_version_has_a_date_a_short_name_and_notes(version):
    text = changelog_text()
    (_, _, date, name), = [h for h in cs.headings(text) if h[1] == version]
    assert date and re.fullmatch(r"\d{4}-\d{2}-\d{2}", date)
    assert name and len(name) <= 40, "the release title is shown in the update notice: keep it short"
    notes = cs.section(text, version)
    assert notes and notes.lstrip().startswith(("###", "The ", "-")), notes[:80]
    assert "## [" not in notes, "the section ran into the next one"


def test_every_git_tag_has_a_section():
    try:
        out = subprocess.run(["git", "tag", "-l", "v*"], capture_output=True, text=True,
                             cwd=str(ROOT), timeout=30)
    except (OSError, subprocess.SubprocessError):
        pytest.skip("git isn't available")
    tags = [t.strip() for t in out.stdout.splitlines() if re.fullmatch(r"v\d+\.\d+\.\d+", t.strip())]
    if out.returncode != 0 or not tags:
        pytest.skip("no version tags here (GitHub's checkout doesn't fetch them)")
    versions = cs.versions(changelog_text())
    for tag in tags:
        assert cs.normalize(tag) in versions, "CHANGELOG.md has no section for " + tag


def test_every_version_has_a_link_at_the_bottom():
    text = changelog_text()
    for version in cs.versions(text):
        assert re.search(r"^\[" + re.escape(version) + r"\]: https://github\.com/", text, re.M), version


def test_release_notes_use_full_links():
    # Relative links like (SAFETY.md) break on the release page, so the notes use full addresses.
    for version in RELEASED:
        notes = cs.section(changelog_text(), version)
        for target in re.findall(r"\]\(([^)]+)\)", notes):
            assert target.startswith("https://"), target


# --- the extraction script ---------------------------------------------------------------------

def test_section_is_exactly_that_version_without_its_heading_or_the_next_one():
    notes = cs.section(SAMPLE, "2.1.0")
    assert notes == (
        "### Fixed\n- Two fingers scroll the right way.\n\n"
        "### Added\n- A wave also wakes the screen."
    )


@pytest.mark.parametrize("given", ["v2.0.0", "2.0.0", "refs/tags/v2.0.0", " V2.0.0 "])
def test_tag_names_and_plain_versions_find_the_same_section(given):
    assert cs.section(SAMPLE, given) == "- A very short release with no name."


def test_last_section_leaves_out_the_link_lines():
    assert cs.section(SAMPLE, "1.9.9") == ""
    assert "example.com" not in cs.section(changelog_text(), RELEASED[-1])


def test_unknown_version_has_no_section():
    assert cs.section(SAMPLE, "v3.0.0") is None
    assert cs.section(SAMPLE, "2.1") is None


def test_unreleased_can_be_read_too():
    assert cs.section(SAMPLE, "Unreleased") == "### Added\n- Something new that isn't out yet."


def test_titles_are_short_and_human():
    assert cs.title(SAMPLE, "v2.1.0") == "JARVIS 2.1.0: Gesture fixes"
    assert cs.title(SAMPLE, "v2.0.0") == "JARVIS 2.0.0"
    assert cs.title(SAMPLE, "v4.0.0") == "JARVIS 4.0.0"
    assert cs.title(changelog_text(), "v1.0.1") == "JARVIS 1.0.1: Mac loading fix"


def test_the_real_1_0_1_notes():
    notes = cs.section(changelog_text(), "v1.0.1")
    assert notes.startswith("### Fixed")
    assert "loading screen" in notes and "uv" in notes and "Accessibility" in notes
    assert "First public release" not in notes and "Hand gestures" not in notes


def test_command_line_prints_the_notes_and_the_title():
    out = run_script("v1.0.1")
    assert out.returncode == 0, out.stderr
    printed = out.stdout.decode("utf-8").replace("\r\n", "\n").rstrip("\n")
    assert printed == cs.section(changelog_text(), "1.0.1")

    out = run_script("--title", "v1.0.1")
    assert out.returncode == 0
    assert out.stdout.decode("utf-8").strip() == "JARVIS 1.0.1: Mac loading fix"


def test_command_line_fails_when_there_are_no_notes(tmp_path):
    out = run_script("v9.9.9")
    assert out.returncode == 1 and out.stdout == b""
    sample = tmp_path / "CHANGELOG.md"
    sample.write_text(SAMPLE, encoding="utf-8")
    assert run_script("v1.9.9", str(sample)).returncode == 1          # empty section
    out = run_script("v2.0.0", str(sample))
    assert out.returncode == 0 and b"very short release" in out.stdout


# --- the workflow --------------------------------------------------------------------------------

def workflow_text():
    return WORKFLOW.read_text(encoding="utf-8")


def run_blocks(text):
    """The shell lines of every 'run: |' block."""
    lines, blocks, i = text.splitlines(), [], 0
    while i < len(lines):
        m = re.match(r"^(\s*)run:\s*\|", lines[i])
        if m:
            indent, block = len(m.group(1)), []
            i += 1
            while i < len(lines) and (not lines[i].strip() or len(lines[i]) - len(lines[i].lstrip()) > indent):
                block.append(lines[i])
                i += 1
            blocks.append(block)
        else:
            i += 1
    return blocks


def test_workflow_runs_on_version_tags_only():
    text = workflow_text()
    on = text.split("\non:", 1)[1].split("\npermissions:", 1)[0]
    assert re.search(r"tags:\s*\n\s*-\s*\"v\*\"", on)
    assert "branches" not in on and "pull_request" not in on


def test_workflow_is_locked_down():
    text = workflow_text()
    assert re.search(r"^permissions:\s*\{\}\s*$", text, re.M), "nothing may write by default"
    assert text.count("contents: write") == 1
    job = text.split("\njobs:", 1)[1]
    assert re.search(r"^    permissions:\s*\n      contents: write\s*$", job, re.M), "write is for the job only"
    assert "persist-credentials: false" in text
    assert "secrets." not in text, "only the built-in GITHUB_TOKEN"
    assert "pull_request_target" not in text


def test_workflow_never_pastes_github_values_into_shell():
    # ${{ }} inside a run block would let a crafted tag name run commands; values go through env.
    blocks = run_blocks(workflow_text())
    assert len(blocks) >= 2
    for block in blocks:
        for line in block:
            assert "${{" not in line, line


def test_workflow_uses_the_changelog_falls_back_and_marks_latest():
    text = workflow_text()
    assert ".github/scripts/changelog_section.py \"$TAG\"" in text
    assert ".github/scripts/changelog_section.py --title \"$TAG\"" in text
    assert "--notes-file" in text and "--generate-notes" in text
    assert "--latest)" in text or "--latest " in text
    assert "--prerelease --latest=false" in text, "a beta must never become the update"
    assert "--verify-tag" in text


def test_script_uses_only_the_standard_library():
    imports = re.findall(r"^(?:import|from)\s+(\w+)", SCRIPT.read_text(encoding="utf-8"), re.M)
    assert set(imports) <= {"argparse", "re", "sys", "pathlib"}
