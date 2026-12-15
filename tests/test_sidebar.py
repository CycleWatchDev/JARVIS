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


def off_rail():
    return re.findall(r'"(\w+)"', JS.split("const OFF_RAIL = [")[1].split("];")[0])


def test_every_page_has_exactly_one_home():
    panels = re.findall(r'^\s+\["(\w+)", "[^"]+", "[^"]*"\],$', JS.split("const PANELS = [")[1].split("];")[0], re.M)
    pages = [t for g in groups() for t, _ in g[3]]
    assert len(pages) == len(set(pages)) and not set(pages) & set(off_rail())
    assert sorted(pages + off_rail()) == sorted(panels + ["settings"])


def test_pages_off_the_sidebar_still_open_from_somewhere():
    assert sorted(off_rail()) == ["builds", "missions", "phone", "queue", "setup", "shopping"]   # + menu (2.2, 2.3)
    assert 'openPanel("setup")' in JS.split("function renderSettings(body)")[1]     # Settings > Setup steps
    assert '[["missions", "Missions"], ["shopping", "Shopping"], ["builds", "Builds"], ["queue", "Task queue"]]' in JS.split("function drawPlus()")[1].split("function togglePlus")[0]
    assert 'data-act="phone"' in HTML and 'else if (a === "phone") openPanel("phone");' in JS


def test_the_new_layout():
    gs = {g[0]: g for g in groups()}
    assert "log" not in gs and '"activity"' not in JS.split("const PANELS = [")[1].split("];")[0]
    assert [t for t, _ in gs["camera"][3]] == ["presence", "gestures"]           # camera and gestures together
    assert [t for t, _ in gs["hud"][3]] == ["hud"]
    assert [t for t, _ in gs["settings"][3]] == ["settings", "voice", "safety", "routines"]   # routines: 1.13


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


def test_the_sidebar_names_every_group_and_opens_groups_in_place():
    css = (Path(__file__).resolve().parent.parent / "jarvis/app/web/app.css").read_text(encoding="utf-8")
    assert "function railGroup(g)" in JS and 'el("div", "rail-sub")' in JS        # a group's pages listed under it
    assert 'el("span", "lbl", label)' in JS                                        # names, not just icons
    assert 'q.placeholder = "Find a page or chat"' in JS and "function filterRail()" in JS
    assert 'setPref("sidebar_small"' in JS and "body.rail-small" in css            # shrink to icons, remembered
    assert "window.innerWidth - 220 - drawerW - 360 < 440" in JS                   # tight windows: icons for now
    from jarvis.prefs import DEFAULTS
    assert DEFAULTS["sidebar_small"] is False
