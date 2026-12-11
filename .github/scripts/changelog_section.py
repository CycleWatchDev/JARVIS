"""Print one version's section of CHANGELOG.md, for the GitHub release notes.

    python .github/scripts/changelog_section.py v1.0.1            -> that version's notes
    python .github/scripts/changelog_section.py --title v1.0.1    -> "JARVIS 1.0.1: Mac loading fix"

A section starts at a heading like "## [1.0.1] - 2026-12-11 - Mac loading fix" (the date and the
short name are optional) and ends at the next "## " heading. Link lines at the very end of the file
("[1.0.1]: https://...") are left out. Exits with 1 when the version has no section, or an empty one,
so the release workflow can fall back to GitHub's generated notes. Standard library only.
"""
import argparse
import re
import sys
from pathlib import Path

HEADING = re.compile(
    r"^##[ \t]+\[(?P<version>[^\]]+)\]"
    r"(?:[ \t]+-[ \t]+(?P<date>\d{4}-\d{2}-\d{2}))?"
    r"(?:[ \t]+-[ \t]+(?P<name>.+?))?[ \t]*$"
)
LINK_LINE = re.compile(r"^\[[^\]]+\]:[ \t]*\S")
DEFAULT_FILE = Path(__file__).resolve().parents[2] / "CHANGELOG.md"


def normalize(version):
    """'v1.0.1', 'refs/tags/v1.0.1' and '1.0.1' are the same version."""
    version = version.strip()
    if version.startswith("refs/tags/"):
        version = version[len("refs/tags/"):]
    if version[:1] in ("v", "V") and version[1:2].isdigit():
        version = version[1:]
    return version


def headings(text):
    """Every '## [version]' heading: (line index, version, date or None, name or None)."""
    found = []
    for i, line in enumerate(text.splitlines()):
        m = HEADING.match(line)
        if m:
            found.append((i, m.group("version").strip(), m.group("date"), m.group("name")))
    return found


def versions(text):
    """The versions with a section, in file order (newest first), 'Unreleased' included."""
    return [v for _, v, _, _ in headings(text)]


def section(text, version):
    """The notes under that version's heading, without the heading. None if there is no section."""
    want = normalize(version).lower()
    lines = text.splitlines()
    for i, v, _, _ in headings(text):
        if v.lower() != want:
            continue
        body = []
        for line in lines[i + 1:]:
            if line.startswith("## "):
                break
            body.append(line)
        while body and (not body[-1].strip() or LINK_LINE.match(body[-1])):
            body.pop()
        return "\n".join(body).strip("\n")
    return None


def title(text, version):
    """A short release title: 'JARVIS 1.0.1: Mac loading fix', or 'JARVIS 1.0.1' with no name."""
    want = normalize(version)
    for _, v, _, name in headings(text):
        if v.lower() == want.lower() and name:
            return "JARVIS {}: {}".format(want, name.strip())
    return "JARVIS {}".format(want)


def _write(text):
    """UTF-8 out on every system (a Windows console may default to another code page)."""
    sys.stdout.flush()
    sys.stdout.buffer.write((text + "\n").encode("utf-8"))
    sys.stdout.flush()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("version", help="a tag like v1.0.1, or a version like 1.0.1")
    parser.add_argument("changelog", nargs="?", default=str(DEFAULT_FILE))
    parser.add_argument("--title", action="store_true", help="print the release title instead")
    args = parser.parse_args(argv)

    text = Path(args.changelog).read_text(encoding="utf-8")
    if args.title:
        _write(title(text, args.version))
        return 0
    notes = section(text, args.version)
    if not notes or not notes.strip():
        print("No notes for {} in {}".format(normalize(args.version), args.changelog), file=sys.stderr)
        return 1
    _write(notes)
    return 0


if __name__ == "__main__":
    sys.exit(main())
