"""Set up once: ask macOS for everything at the start, then Argus works in your apps without asking each step.
Steps that send, buy, pay, delete or publish, risky keys, and typing after outside content still ask."""

import json
from pathlib import Path

import pytest

from argus import desktopctl, plans, security, skills
from argus.agent import Agent

from test_outcomes import desk  # noqa: F401  (fixture)
from test_people import _join
from test_webapp import H, login, web  # noqa: F401  (fixture)

ROOT = Path(__file__).resolve().parent.parent
PLAN = {"goal": "add a line", "steps": ["Open note.txt", "Add the line", "Save"], "apps": ["TextEdit"]}


def _say(tool, args, tainted=False, cfg=None):
    return security.decide(tool, json.dumps(args), cfg or skills._cfg(), tainted)[0]


def test_argus_works_by_itself_once_desktop_apps_are_on(desk):  # noqa: F811
    assert not desktopctl.works_alone() and _say("desktop_type", {"app": "Notes", "text": "hi"}) == "deny"  # off until you turn it on
    desktopctl.save_settings({"enabled": True})
    assert desktopctl.settings()["ask_each_step"] is False and desktopctl.works_alone()
    assert _say("desktop_type", {"app": "Notes", "text": "hi"}) == "allow" and _say("propose_plan", PLAN) == "allow"
    assert _say("desktop_open", {"app": "Notes"}) == "allow"


def test_asking_before_each_step_is_a_switch_that_says_so(desk):  # noqa: F811
    desktopctl.save_settings({"enabled": True, "ask_each_step": True})
    assert not desktopctl.works_alone() and _say("propose_plan", PLAN) == "ask"
    decision, why = security.decide("desktop_type", json.dumps({"app": "Notes", "text": "hi"}), skills._cfg(), False)
    assert decision == "ask" and "work in Notes" in why and "Settings → Desktop apps" in why


def test_only_what_the_switch_asks_can_be_switched_off_from_the_question(desk):  # noqa: F811
    desktopctl.save_settings({"enabled": True, "ask_each_step": True})
    desktopctl.read("Notes")

    def offered(tool, args, tainted=False):
        decision, why = security.decide(tool, json.dumps(args), skills._cfg(), tainted)
        assert decision == "ask"
        return security.only_each_step(tool, why)

    assert offered("propose_plan", PLAN) and offered("desktop_type", {"app": "Notes", "text": "hi"})
    assert offered("desktop_do", {"app": "Blender", "steps": [{"do": "type", "text": "bpy.ops.mesh.primitive_cube_add()"}]})
    assert not offered("desktop_click", {"app": "Notes", "element": "0.1"})  # Send
    assert not offered("desktop_menu", {"app": "Notes", "path": "File > Delete Note"})
    assert not offered("desktop_type", {"app": "Blender", "text": "import os\nos.system('ls')"})
    assert not offered("run_python", {"code": "1"})


def test_code_that_stays_in_its_app_is_part_of_the_work(desk):  # noqa: F811
    desktopctl.save_settings({"enabled": True})
    cube, far = "bpy.ops.mesh.primitive_cube_add()", "import subprocess\nsubprocess.run(['ls'])"
    assert _say("desktop_type", {"app": "Blender", "text": cube}) == "allow"
    assert _say("desktop_type", {"app": "Blender", "text": cube}, tainted=True) == "ask"  # after outside content you look at it first
    assert _say("desktop_type", {"app": "Blender", "text": far}) == "ask"
    for reach in ("new File('~/x').remove()", "Folder('~/').getFiles()", "doc.saveAs(target)", "$.evalFile(x)"):
        assert _say("desktop_type", {"app": "Adobe Photoshop", "text": f"app.run();\n{reach};"}) == "ask", reach


def test_closing_a_window_does_not_ask_but_ending_your_session_does(desk):  # noqa: F811
    desktopctl.save_settings({"enabled": True})
    for keys in ("cmd+w", "cmd+q", "cmd+alt+w", "alt+f4"):
        assert _say("desktop_key", {"app": "Notes", "keys": keys}) == "allow", keys
    assert _say("desktop_menu", {"app": "Notes", "path": "Notes > Quit Notes"}) == "allow"
    for keys in ("cmd+shift+q", "cmd+delete", "cmd+alt+esc"):
        assert _say("desktop_key", {"app": "Notes", "keys": keys}) == "ask", keys
    for path in ("Apple > Shut Down…", "Apple > Log Out Sam…", "File > Delete Note", "Notes > Quit and Delete Everything"):
        assert _say("desktop_menu", {"app": "Notes", "path": path}) == "ask", path
    desktopctl.save_settings({"ask_each_step": True})
    assert _say("desktop_key", {"app": "Notes", "keys": "cmd+q"}) == "ask"


def test_after_set_up_ordinary_steps_run_and_consequential_ones_still_ask(desk):  # noqa: F811
    desktopctl.save_settings({"enabled": True, "ask_each_step": False})
    assert desktopctl.works_alone()
    desktopctl.read("Notes")  # the fake window has a Send button (0.1) and a text area (0.2)
    assert _say("desktop_type", {"app": "Notes", "text": "hi"}) == "allow"
    assert _say("desktop_click", {"app": "Notes", "element": "0.2"}) == "allow"
    assert _say("desktop_do", {"app": "Notes", "steps": "key cmd+down\ntype milk"}) == "allow"
    assert _say("desktop_click", {"app": "Notes", "element": "0.1"}) == "ask"  # Send
    assert _say("desktop_key", {"app": "Notes", "keys": "cmd+delete"}) == "ask"
    assert _say("desktop_menu", {"app": "Notes", "path": "File > Delete Note"}) == "ask"
    assert _say("desktop_type", {"app": "Notes", "text": "hi"}, tainted=True) == "allow"  # it stays in Notes
    assert _say("desktop_type", {"app": "Safari", "text": "hi"}, tainted=True) == "ask"  # into a web page, after outside content
    assert _say("desktop_type", {"app": "Visual Studio Code", "text": "hi"}, tainted=True) == "ask"  # it can be a command
    assert _say("desktop_open", {"app": "Keychain Access"}) == "deny"  # always blocked
    desktopctl.save_settings({"blocked": ["Notes"]})
    assert _say("desktop_type", {"app": "Notes", "text": "hi"}) == "deny"


def test_team_agents_and_your_own_overrides_still_ask(desk):  # noqa: F811
    desktopctl.save_settings({"enabled": True, "ask_each_step": False})
    cfg = skills._cfg()
    assert _say("desktop_type", {"app": "Notes", "text": "hi"}, cfg={**cfg, "team_agent": "closer"}) == "ask"
    assert _say("propose_plan", PLAN, cfg={**cfg, "team_agent": "closer"}) == "ask"
    assert _say("desktop_type", {"app": "Notes", "text": "hi"}, cfg={**cfg, "tool_policy": {"desktop_type": "ask"}}) == "ask"
    desktopctl.save_settings({"enabled": False})  # desktop control off: nothing runs
    assert _say("desktop_type", {"app": "Notes", "text": "hi"}) == "deny"


def test_a_plan_shows_and_goes_ahead(desk):  # noqa: F811
    desktopctl.save_settings({"enabled": True, "ask_each_step": False})
    asked = []
    agent = Agent(model="test/model", approver=lambda *a: asked.append(a) or False)
    ok, why = agent.authorize("propose_plan", json.dumps(PLAN))
    assert ok and "without asking each step" in why and agent.plan is not None and asked == []
    said = plans.propose_plan(**PLAN)
    assert "go ahead now" in said and "will still ask" in said and "approved" not in said


def test_claude_code_runs_ordinary_steps_without_a_prompt(desk):  # noqa: F811
    desktopctl.save_settings({"enabled": True, "ask_each_step": False})
    desktopctl.read("Notes")
    asked = []
    agent = Agent(model="claude-code/opus", approver=lambda name, args, reason: asked.append(name) or False)
    assert agent._bridge_decide("mcp__argus__propose_plan", PLAN) is True and agent.plan is not None
    assert agent._bridge_decide("mcp__argus__desktop_type", {"app": "Notes", "text": "eggs", "element": "0.2"}) is True
    assert agent._acted and asked == []  # it went ahead itself, so the faster model isn't asked to do it again
    assert agent._bridge_decide("mcp__argus__desktop_click", {"app": "Notes", "element": "0.1"}) is False
    assert asked == ["desktop_click"]  # Send still asks you (and you said no)


def test_claude_code_never_pre_approves_a_plan_or_a_desktop_step(desk, monkeypatch):  # noqa: F811
    desktopctl.save_settings({"enabled": True, "ask_each_step": False})
    seen = {}

    class Stop(Exception):
        pass

    def popen(cmd, **kw):
        seen["allowed"] = cmd[cmd.index("--allowedTools") + 1] if "--allowedTools" in cmd else ""
        raise Stop

    monkeypatch.setattr("subprocess.Popen", popen)
    agent = Agent(model="claude-code/opus", approver=lambda *a: True)
    with pytest.raises(Stop):
        list(agent._claude_run("/usr/bin/claude", "hi", "claude-code/opus", []))
    allowed = seen["allowed"].split(",")
    assert "mcp__argus__desktop_read" in allowed  # reading a window needs no OK
    assert not [t for t in allowed if security.TOOL_RISK.get(t.replace("mcp__argus__", "")) in ("plan", "desktop")]


def test_set_up_turns_it_all_on(monkeypatch):
    # In tests macOS is never asked; set up still turns on desktop work without asking each step.
    assert desktopctl.may_prompt() is False
    got = desktopctl.setup_access()
    st = desktopctl.settings()
    assert st["enabled"] and st["screen"] and st["ask_each_step"] is False and st["set_up"] is True
    assert set(got) == {"accessibility", "screen", "automation", "files"}
    monkeypatch.setattr(desktopctl.sys, "platform", "linux")
    assert desktopctl._automation(True) is None and desktopctl._files(True) is None


def test_set_up_asks_macos_once_and_opens_the_first_switch_still_off(monkeypatch):
    monkeypatch.setattr(desktopctl, "may_prompt", lambda: True)
    asked = []
    monkeypatch.setattr(desktopctl, "access", lambda ask=False: asked.append(ask) or
                        {"accessibility": True, "screen": False, "automation": True, "files": False})
    opened = []
    monkeypatch.setattr(desktopctl, "open_privacy_pane", lambda w: opened.append(w))
    desktopctl.setup_access()
    assert asked == [True] and opened == ["screen"]


def test_files_are_only_checked_once_asked(monkeypatch, tmp_path):
    monkeypatch.setattr(desktopctl.sys, "platform", "darwin")
    monkeypatch.setattr(desktopctl.Path, "home", lambda: tmp_path)
    (tmp_path / "Documents").mkdir()
    assert desktopctl._files(False) is None  # checking would make macOS ask, so not before Set up
    assert desktopctl._files(True) is True
    assert desktopctl._files(False) is True  # asked once: now it can look


def test_set_up_endpoints(web, monkeypatch):  # noqa: F811
    monkeypatch.setattr(desktopctl, "access", lambda ask=False: {"accessibility": True, "screen": True,
                                                                  "automation": True, "files": True})
    login(web)
    d = web.get("/api/desktop").json()
    assert d["ask_each_step"] is False and d["access"]["automation"] is True
    d = web.post("/api/desktop/setup", json={}, headers=H).json()
    assert d["enabled"] and d["ask_each_step"] is False and d["set_up"] is True
    assert web.get("/api/desktop/access").json()["access"]["files"] is True
    d = web.patch("/api/desktop", json={"ask_each_step": True}, headers=H).json()
    assert desktopctl.settings()["ask_each_step"] is True
    member = _join(web, name="Priya")
    assert member.post("/api/desktop/setup", json={}, headers=H).status_code == 403
    assert member.post("/api/desktop/permission", json={"which": "files"}, headers=H).status_code == 403


def test_dropdowns_match_the_other_fields():
    """The native macOS select box looked out of place: every dropdown is drawn like the inputs, with a chevron."""
    css = (ROOT / "argus" / "webapp" / "static" / "app.css").read_text(encoding="utf-8")
    rule = css[css.index("select.input, .field select {"):]
    rule = rule[:rule.index("}")]
    assert "-webkit-appearance: none" in rule and "background-image" in rule
