"""The sidebar shows a few groups; each group's pages are tabs at the top of the drawer (app.js: GROUPS)."""
import re
from pathlib import Path

JS = (Path(__file__).resolve().parent.parent / "jarvis/app/web/app.js").read_text(encoding="utf-8")
HTML = (Path(__file__).resolve().parent.parent / "jarvis/app/web/index.html").read_text(encoding="utf-8")


def groups():
    block = JS.split("const GROUPS = [")[1].split("\n  ];")[0]
    out = []
    for line in block.strip().splitlines():
        m = re.match(r'\s*\["(\w+)", "([^"]+)", "(\w+)", \[(.*)\]\],?$', line)
        assert m, line
        out.append((m.group(1), m.group(2), m.group(3), re.findall(r'\["(\w+)", "([^"]+)"\]', m.group(4))))
    return out


def test_every_page_has_exactly_one_home():
    panels = re.findall(r'^\s+\["(\w+)", "[^"]+", "[^"]*"\],$', JS.split("const PANELS = [")[1].split("];")[0], re.M)
    pages = [t for g in groups() for t, _ in g[3]]
    assert sorted(pages) == sorted(panels + ["settings"]) and len(pages) == len(set(pages))


def test_the_sidebar_is_short():
    gs = groups()
    assert len(gs) <= 6                                         # plus the power button
    assert gs[-1][0] == "settings" and [t for t, _ in gs[-1][3]][:1] == ["settings"]
    for g in gs:
        assert f"{g[2]}:" in JS.split("const ICONS = {")[1].split("};")[0]     # every group has an icon


def test_the_drawer_has_a_tab_strip_and_pages_open_by_name():
    assert 'id="dTabs"' in HTML and "function buildTabs(k)" in JS and "buildTabs(k);" in JS
    for k in ("presence", "text", "gmail", "apps", "settings"):    # opened from elsewhere in the page
        assert f'openPanel("{k}")' in JS
