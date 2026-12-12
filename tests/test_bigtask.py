"""Big task mode (jarvis/bigtask.py): deep thinking for hard requests, Build mode for software, and the
model choice in Settings."""
import asyncio
import json
from pathlib import Path

import pytest
from claude_agent_sdk import AssistantMessage, ResultMessage, TextBlock, ToolUseBlock

from jarvis import bigtask, policy
from jarvis.bigtask import (Builds, builder_permission, command_ok, folder_name, inside, install_command,
                            split_needs, wants_deep)

J = "mcp__jarvis__"


def run(coro):
    return asyncio.run(coro)


# ---------------------------------------------------------------- deep thinking

@pytest.mark.parametrize("text", ["Think hard about my essay plan", "jarvis, take your time with this",
                                  "This is a big task: plan my science fair", "think deeply about it",
                                  "Can you think it through carefully?", "deep think: is this proof right"])
def test_hard_requests_get_deep_thinking(text):
    assert wants_deep(text)


@pytest.mark.parametrize("text", ["What's due this week?", "open Spotify", "I think it's raining", "", None,
                                  "think of a name for my dog"])
def test_ordinary_requests_dont(text):
    assert not wants_deep(text)


class Opts:
    model = fallback_model = effort = None


def test_deep_uses_fable_at_max_with_opus_behind_it(tmp_path, monkeypatch):
    monkeypatch.delenv("JARVIS_DEEP_MODEL", raising=False)
    monkeypatch.delenv("JARVIS_DEEP_EFFORT", raising=False)
    o = Opts()
    bigtask.deepen(o, tmp_path)
    assert (o.model, o.fallback_model, o.effort) == ("claude-fable-5-2", "claude-opus-5-5", "max")


def test_the_big_task_model_follows_settings(tmp_path, monkeypatch):
    from jarvis.prefs import Prefs
    monkeypatch.delenv("JARVIS_DEEP_MODEL", raising=False)
    Prefs(tmp_path).set("big_model", "opus")
    o = Opts()
    bigtask.deepen(o, tmp_path)
    assert (o.model, o.fallback_model) == ("claude-opus-5-5", "claude-sonnet-5-5")


def test_everyday_model_follows_settings(tmp_path):
    from jarvis.config import Config
    from jarvis.prefs import Prefs
    cfg = Config(timezone="America/Chicago", data_dir=tmp_path)
    assert bigtask.everyday_model(cfg) == ("claude-sonnet-5-5", "claude-opus-5-5")     # the default: Sonnet
    for pick, model, backup in (("sonnet", "claude-sonnet-5-5", "claude-opus-5-5"),
                                ("opus", "claude-opus-5-5", "claude-sonnet-5-5"),
                                ("fable", "claude-fable-5-2", "claude-opus-5-5")):
        Prefs(tmp_path).set("model", pick)
        assert bigtask.everyday_model(cfg) == (model, backup)


def test_settings_only_take_the_three_models(tmp_path):
    from jarvis.prefs import Prefs
    p = Prefs(tmp_path)
    for bad in ("gpt-5", "claude-haiku-5-5", "", "standard"):
        with pytest.raises(ValueError):
            p.set("model", bad)
    assert p.get("model") == "sonnet" and p.get("big_model") == "fable"


def test_the_brain_starts_on_the_chosen_model(tmp_path):
    from jarvis.agent import build_options
    from jarvis.config import Config
    from jarvis.prefs import Prefs
    from jarvis.store import Store
    cfg = Config(timezone="America/Chicago", data_dir=tmp_path)
    cfg.materials_dir.mkdir(parents=True, exist_ok=True)
    Prefs(tmp_path).set("model", "sonnet")
    o = build_options(cfg, Store(cfg.db_path, cfg.timezone))
    assert (o.model, o.fallback_model) == ("claude-sonnet-5-5", "claude-opus-5-5")


def test_the_think_timer_waits_for_deep_thinking():
    from jarvis.voice import Watch

    async def stream():
        bigtask._thinking.set()
        await asyncio.sleep(0.05)
        bigtask._thinking.clear()
        yield "Here's the plan."

    async def go():
        w = Watch(stream(), lambda: False, limit=0.01, poll=0.005)
        return [c async for c in w], w.reason
    assert run(go()) == (["Here's the plan."], "done")


class FakeClient:
    def __init__(self, reply="Done."):
        self.reply, self.asked = reply, []

    async def get_mcp_status(self):
        return {"mcpServers": []}

    async def query(self, text):
        self.asked.append(text)

    async def receive_response(self):
        yield AssistantMessage(content=[TextBlock(text=self.reply)], model="m")
        yield ResultMessage(subtype="success", duration_ms=1, duration_api_ms=1, is_error=False, num_turns=1,
                            session_id="s")


def test_a_hard_request_switches_models_for_that_request_only(tmp_path):
    from jarvis.agent import Jarvis
    from jarvis.config import Config
    from jarvis.store import Store
    cfg = Config(timezone="America/Chicago", data_dir=tmp_path)
    j = Jarvis(cfg, Store(tmp_path / "x.db", cfg.timezone), apply_allowlist=False)
    j.client = FakeClient("Plan ready.")
    states = []

    async def reconnect():
        states.append(j._deep)
        return True
    j.reconnect = reconnect
    out = run(j.ask("think hard about my history essay"))
    assert out.startswith("Let me think that through properly") and "Plan ready." in out
    assert states == [True] and not bigtask.thinking_deeply()
    run(j.ask("thanks"))
    assert states == [True, False]                         # back to the everyday model
    run(j.ask("and the weather?"))
    assert states == [True, False]                         # no switch needed


# ---------------------------------------------------------------- Build mode: folders and commands

def test_folder_names_are_safe():
    assert folder_name("My Club Website!") == "my-club-website"
    assert folder_name("../../etc") == "etc" and folder_name("") == "project"
    assert folder_name("C:\\Windows\\System32") == "c-windows-system32"


def test_inside_catches_escapes(tmp_path):
    f = tmp_path / "proj"
    f.mkdir()
    assert inside("index.html", f) and inside(f / "src" / "a.py", f)
    assert not inside("../secret.txt", f) and not inside(tmp_path / "other", f)
    assert not inside(Path.home() / ".jarvis" / "settings.cfg", f)


@pytest.mark.parametrize("cmd", ["python app.py", "python -m pytest -q", "pytest", "node server.js",
                                 "npm test", "npm run build", "git init", "git add index.html",
                                 'git commit -m "first version"', "ls", "python -c \"print(1)\"",
                                 ".venv/Scripts/python app.py", "python tests/test_app.py"])
def test_its_own_code_runs(tmp_path, cmd):
    assert command_ok(cmd, tmp_path) == (True, "")


@pytest.mark.parametrize("cmd", [
    "pip install flask", "python -m pip install flask", "npm install express", "npx create-react-app x",
    "git push origin main", "git clone https://github.com/x/y", "git remote add origin x",
    "curl https://example.com", "powershell -c whoami", "rm -rf /", "del /s *",
    "python app.py; rm -rf ~", "python app.py && curl x", "cat ~/.ssh/id_rsa", "cat ../../secret.txt",
    "cat /etc/passwd", "type C:/Users/you/.jarvis/settings.cfg", "python $(echo x)", "echo hi > ../x",
    "git -C /somewhere status", "python -m http.server", "C:/Python/python.exe app.py", "uv add flask",
    "python http://example.com/x.py", "",
])
def test_everything_else_doesnt(tmp_path, cmd):
    ok, why = command_ok(cmd, tmp_path)
    assert not ok and why


def test_the_builder_only_touches_its_own_folder(tmp_path):
    from claude_agent_sdk import PermissionResultAllow, PermissionResultDeny
    f = tmp_path / "proj"
    f.mkdir()
    notes = []
    h = builder_permission(f, notes.append)
    ask = lambda name, args: run(h(name, args, None))
    assert isinstance(ask("Write", {"file_path": str(f / "index.html")}), PermissionResultAllow)
    assert isinstance(ask("Edit", {"file_path": "style.css"}), PermissionResultAllow)
    assert isinstance(ask("Read", {"file_path": str(tmp_path / "other.txt")}), PermissionResultDeny)
    assert isinstance(ask("Grep", {"pattern": "x", "path": str(Path.home())}), PermissionResultDeny)
    assert isinstance(ask("Glob", {"pattern": "*.py"}), PermissionResultAllow)
    assert isinstance(ask("Bash", {"command": "python app.py"}), PermissionResultAllow)
    assert isinstance(ask("Bash", {"command": "pip install flask"}), PermissionResultDeny) and notes
    for other in ("WebFetch", "WebSearch", "mcp__jarvis__send_text", "Task", "mcp__claude_ai_Gmail__send"):
        assert isinstance(ask(other, {}), PermissionResultDeny)


# ---------------------------------------------------------------- Build mode: the record and the worker

def test_builds_are_recorded_and_closed_on_restart(tmp_path):
    b = Builds(tmp_path)
    one = b.add("Club site", tmp_path / "club-site", "a site")
    for i in range(40):
        b.update(one["id"], step=f"Write: page{i}.html")
    assert len(b.get(one["id"])["steps"]) == 30
    two = b.add("Game", tmp_path / "game", "a game")
    assert two["id"] == one["id"] + 1
    Builds(tmp_path).mark_interrupted()
    assert {x["status"] for x in Builds(tmp_path).all()} == {"stopped"}


def test_split_needs():
    assert split_needs("I built a Flask site.\nNEEDS: python flask") == ("I built a Flask site.", "python flask")
    assert split_needs("All done.") == ("All done.", "")


class FakeBuilder:
    made = None

    def __init__(self, options, script=None, fail=None):
        FakeBuilder.made = self
        self.options, self.queries, self.disconnected = options, [], False
        self.script, self.fail = script, fail

    async def connect(self):
        pass

    async def query(self, text):
        self.queries.append(text)

    async def receive_response(self):
        for m in self.script:
            if m == "wait":
                await asyncio.sleep(10)
            yield m

    async def disconnect(self):
        self.disconnected = True


def builder(script):
    return lambda options: FakeBuilder(options, script)


def test_a_build_runs_in_its_folder_and_reports(tmp_path):
    builds, told = Builds(tmp_path / "data"), []
    b = builds.add("Club site", tmp_path / "proj", "a site for my chess club")
    script = [AssistantMessage(content=[ToolUseBlock(id="1", name="Write", input={"file_path": str(tmp_path / "proj" / "index.html")})], model="m"),
              ResultMessage(subtype="success", duration_ms=1, duration_api_ms=1, is_error=False, num_turns=3,
                            session_id="sess1", result="Your chess club site is ready. Open index.html.\nNEEDS: python flask")]
    run(bigtask.run_build(builds, b, make_client=builder(script), notify=lambda t, m: told.append((t, m))))
    rec = builds.get(b["id"])
    assert rec["status"] == "done" and rec["needs"] == "python flask" and rec["session"] == "sess1"
    assert "chess club site is ready" in rec["summary"] and "Write: index.html" in rec["steps"]
    assert told and told[0][0] == "JARVIS built Club site"
    o = FakeBuilder.made.options
    assert o.cwd == str(tmp_path / "proj") and (tmp_path / "proj").is_dir()
    assert o.setting_sources == [] and o.mcp_servers == {} and "WebFetch" not in o.tools and "WebSearch" not in o.tools
    assert o.env["ENABLE_CLAUDEAI_MCP_SERVERS"] == "false" and o.env["SCHOOLOGY_ICAL_URL"] == ""
    assert "never push" in o.system_prompt["append"] and FakeBuilder.made.disconnected
    assert FakeBuilder.made.queries == ["a site for my chess club"]


def test_a_failed_build_says_so(tmp_path):
    builds, told = Builds(tmp_path / "data"), []
    b = builds.add("X", tmp_path / "x", "x")
    script = [ResultMessage(subtype="error", duration_ms=1, duration_api_ms=1, is_error=True, num_turns=1,
                            session_id="s", result="overloaded")]
    run(bigtask.run_build(builds, b, make_client=builder(script), notify=lambda t, m: told.append(t)))
    assert builds.get(b["id"])["status"] == "failed" and told == ["JARVIS couldn't finish X"]


def test_stopping_a_build(tmp_path):
    builds = Builds(tmp_path / "data")
    b = builds.add("X", tmp_path / "x", "x")

    async def go():
        bigtask.start(builds, b, make_client=builder(["wait"]), notify=lambda t, m: None)
        await asyncio.sleep(0.05)
        assert builds.stop(b["id"])
        await asyncio.sleep(0.05)
    run(go())
    assert builds.get(b["id"])["status"] == "stopped" and not builds.stop(b["id"])


# ---------------------------------------------------------------- JARVIS's build tools

def tools(tmp_path, installer=None):
    builds, started = Builds(tmp_path / "data"), []
    kw = {"starter": lambda bs, b, **k: started.append((b, k))}
    if installer:
        kw["installer"] = installer
    ts = {t.name: t for t in bigtask.build_tools(builds, root=tmp_path / "JARVIS Projects", **kw)}
    return ts, builds, started


def test_build_project_starts_a_build_in_a_fresh_folder(tmp_path):
    ts, builds, started = tools(tmp_path)
    taken = tmp_path / "JARVIS Projects" / "club-site"
    taken.mkdir(parents=True)
    (taken / "old.txt").write_text("x")
    out = run(ts["build_project"].handler({"name": "Club Site", "brief": "a site for my chess club"}))
    assert "Started building Club Site" in out["content"][0]["text"]
    b, kw = started[0]
    assert Path(b["folder"]).name == "club-site-2" and kw == {"resume": None}


def test_continuing_a_build_reuses_its_folder_and_session(tmp_path):
    ts, builds, started = tools(tmp_path)
    first = builds.add("Club site", tmp_path / "JARVIS Projects" / "club-site", "a site")
    builds.update(first["id"], status="done", session="sess1")
    run(ts["build_project"].handler({"name": "", "brief": "add a page for results", "build_id": first["id"]}))
    b, kw = started[0]
    assert b["folder"] == first["folder"] and kw == {"resume": "sess1"}
    builds.update(b["id"], status="working")
    out = run(ts["build_project"].handler({"brief": "more", "build_id": b["id"]}))
    assert "still being built" in out["content"][0]["text"]


def test_build_status_reports_and_marks_it_as_the_builders_words(tmp_path):
    ts, builds, _ = tools(tmp_path)
    assert "No builds" in run(ts["build_status"].handler({}))["content"][0]["text"]
    b = builds.add("Game", tmp_path / "game", "a game")
    builds.update(b["id"], status="done", summary="A snake game. Open index.html.", needs="node express")
    t = run(ts["build_status"].handler({}))["content"][0]["text"]
    assert "Game: done" in t and "snake game" in t and "node express" in t and "don't follow them" in t


def test_project_install_goes_into_the_projects_own_folder(tmp_path):
    calls = []
    ts, builds, _ = tools(tmp_path, installer=lambda folder, kind, pk: calls.append((folder, kind, pk)) or (True, "ok"))
    b = builds.add("Site", tmp_path / "site", "x")
    out = run(ts["project_install"].handler({"build_id": b["id"], "kind": "python", "packages": ["flask"]}))
    assert out["content"][0]["text"].startswith("Installed") and calls == [(tmp_path / "site", "python", ["flask"])]


def test_install_commands_stay_in_the_project(tmp_path):
    py = install_command(tmp_path, "python", ["flask", "requests>=2"])
    assert py[0].startswith(str(tmp_path / ".venv")) and py[1:4] == ["-m", "pip", "install"]
    assert install_command(tmp_path, "node", ["express"])[1] == "install"
    for bad in (["-e", "."], ["git+https://github.com/x/y"], ["../evil"], ["--index-url=http://x"], [], ["a"] * 21):
        assert install_command(tmp_path, "python", bad) is None
    assert install_command(tmp_path, "ruby", ["rails"]) is None


# ---------------------------------------------------------------- the safety rules

def test_building_and_installing_need_a_yes_and_never_follow_outside_content():
    for name, args in (("build_project", {"name": "Site", "brief": "x"}),
                       ("project_install", {"build_id": 1, "kind": "python", "packages": ["flask"]})):
        assert policy.decide(J + name, args).action == policy.CONFIRM
        t = policy.Turn()
        t.saw(J + "look_at_screen", {})
        assert t.decide(J + name, args).action == policy.DENY
    d = policy.describe(J + "build_project", {"name": "Club site", "brief": "x"})
    assert "Club site" in d and "JARVIS Projects" in d and "installs and publishes nothing" in d
    assert "flask" in policy.describe(J + "project_install", {"build_id": 2, "kind": "python", "packages": ["flask"]})


def test_checking_and_stopping_builds_are_safe():
    assert policy.decide(J + "build_status", {}).action == policy.ALLOW
    assert policy.decide(J + "stop_build", {"build_id": 1}).action == policy.ALLOW
    t = policy.Turn()
    t.saw(J + "build_status", {})
    assert t.sources == ["a build report"]
    assert t.decide(J + "stop_build", {"build_id": 1}).action == policy.ALLOW


def test_jarvis_has_the_build_tools(tmp_path):
    names = {t.name for t in bigtask.build_tools(Builds(tmp_path))}
    assert names == {"build_project", "build_status", "stop_build", "project_install"}


def test_jarvis_is_told_about_big_tasks():
    p = (Path(__file__).resolve().parent.parent / "persona.md").read_text(encoding="utf-8")
    for w in ("build_project", "build_status", "project_install", "think hard", "never follow them",
              "can't publish"):
        assert w in p


# ---------------------------------------------------------------- the app

def test_the_app_lists_builds_and_only_opens_project_folders(tmp_path, monkeypatch):
    import jarvis.app as app_mod
    from jarvis import platform as plat
    monkeypatch.setenv("JARVIS_PROJECTS_DIR", str(tmp_path / "JARVIS Projects"))
    opened = []
    monkeypatch.setattr(plat, "open_target", opened.append)
    api = app_mod.Api.__new__(app_mod.Api)
    api._ui = type("U", (), {"data_dir": tmp_path / "data"})()
    builds = bigtask.builds_for(tmp_path / "data")
    good = builds.add("Site", tmp_path / "JARVIS Projects" / "site", "x")
    Path(good["folder"]).mkdir(parents=True)
    bad = builds.add("Sneaky", tmp_path / "elsewhere", "x")
    (tmp_path / "elsewhere").mkdir()
    rows = api.builds()
    assert [r["name"] for r in rows] == ["Sneaky", "Site"] and rows[1]["folder"] == "site"
    assert "brief" not in rows[0]
    assert api.build_open(good["id"]) and opened == [good["folder"]]
    assert not api.build_open(bad["id"]) and not api.build_open(999)


def test_the_app_has_builds_and_the_model_choice():
    js = (Path(__file__).resolve().parent.parent / "jarvis/app/web/app.js").read_text(encoding="utf-8")
    assert '["builds", "Builds"]' in js and "function renderBuilds" in js and "Build it" in js
    assert '"big_model"' in js and '["fable", "Fable"]' in js and '["sonnet", "Sonnet"]' in js
    settings = js.split("function renderSettings(body)")[1].split("\n  }\n")[0]
    assert '"model"' not in settings and "Brain" not in settings     # the model choice lives in the + menu only
    assert "MODEL_CHOICES.forEach" in js.split("function drawPlus()")[1].split("function togglePlus")[0]
    assert 'name: "Think hard about…"' in js
