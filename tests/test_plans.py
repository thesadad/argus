"""Plan first, then do: one approval covers a task's ordinary steps, never the consequential ones."""

import json

import pytest

from argus import bench, desktopctl, plans, security
from argus.agent import Agent


def _plan(**kw):
    a = {"goal": "Rotate and save the photo", "steps": ["Open photo.png in Preview", "Rotate left", "Save"],
         "apps": ["Preview"], "will_send": ""}
    a.update(kw)
    return json.dumps(a)


def test_plan_is_parsed_and_described():
    p = plans.parse(_plan(apps=["Preview.app", "ImageMagick"]))
    assert p.apps == {"preview", "magick"} and len(p.steps) == 3
    d = plans.describe(_plan())
    assert "1. Open photo.png in Preview" in d and "3. Save" in d and "Sends, buys or deletes: nothing" in d
    assert plans.parse(_plan(steps=[])) is None and plans.parse(_plan(apps=[])) is None and plans.parse("nope") is None


def test_proposing_a_plan_always_asks(isolated):
    cfg = {"tool_policy": {"plan": "allow"}}
    decision, reason = security.decide("propose_plan", _plan(), cfg, False)
    assert decision == "ask" and "1. Open photo.png" in reason


def test_approved_plan_covers_ordinary_steps_only(isolated, monkeypatch):
    monkeypatch.setattr(desktopctl, "review", lambda tool, args, tainted: (
        ("ask", "includes Send") if "Send" in args else (("ask", "after outside content") if tainted and tool == "desktop_type" else None)))
    p = plans.parse(_plan())
    click = json.dumps({"app": "Preview", "element": "Rotate Left"})
    assert plans.covers(p, "desktop_click", click, False)
    assert not plans.covers(p, "desktop_click", json.dumps({"app": "Mail", "element": "x"}), False)  # app not in the plan
    assert not plans.covers(p, "desktop_click", json.dumps({"app": "Preview", "element": "Send"}), False)  # consequential
    assert not plans.covers(p, "desktop_type", json.dumps({"app": "Preview", "text": "hi"}), True)  # after outside content
    assert not plans.covers(p, "app_script", json.dumps({"app": "photoshop"}), False)  # scripts always ask
    assert not plans.covers(p, "project_run", json.dumps({"command": "make"}), False)
    p.used = plans.MAX_ACTIONS
    assert not plans.covers(p, "desktop_click", click, False)  # budget spent
    p.used, p.at = 0, 0
    assert not plans.covers(p, "desktop_click", click, False)  # expired
    assert not plans.covers(None, "desktop_click", click, False)


def test_agent_uses_the_plan_until_the_next_message(isolated, monkeypatch):
    monkeypatch.setattr(desktopctl, "review", lambda *a: None)
    asked = []

    def approver(tool, args, reason):
        asked.append(tool)
        return True

    agent = Agent(approver=approver, model="openai/gpt-test")
    click = json.dumps({"app": "Preview", "element": "Rotate Left"})
    assert agent.authorize("propose_plan", _plan())[0] and asked == ["propose_plan"]
    ok, why = agent.authorize("desktop_click", click)
    assert ok and "plan you approved" in why and asked == ["propose_plan"] and agent.plan.used == 1
    rows = [r for r in agent.audit.entries()[-5:] if r.get("tool") == "desktop_click"]
    assert rows and rows[-1]["decision"] == "plan"
    assert agent.authorize("desktop_click", json.dumps({"app": "Mail", "element": "x"}))[0] and asked[-1] == "desktop_click"
    agent.plan = None  # what chat() does on your next message
    agent.authorize("desktop_click", click)
    assert asked.count("desktop_click") == 2


def test_refused_plan_covers_nothing(isolated, monkeypatch):
    monkeypatch.setattr(desktopctl, "review", lambda *a: None)
    agent = Agent(approver=lambda *a: False, model="openai/gpt-test")
    assert not agent.authorize("propose_plan", _plan())[0] and agent.plan is None


def test_small_models_get_the_relevant_tools(isolated):
    agent = Agent(model="ollama_chat/qwen3:4b", understand="off")
    agent.messages = [{"role": "user", "content": "Make a 3 second copy of ~/v/clip.mp4"}]
    kw = agent._completion_kwargs()
    names = [t["function"]["name"] for t in kw["tools"]]
    assert len(names) <= 22 and "media_run" in names and "get_datetime" in names
    assert all("\n\n" not in t["function"]["description"] for t in kw["tools"])
    big = Agent(model="openai/gpt-test")
    assert len(big._completion_kwargs()["tools"]) > 40
    assert Agent(model="ollama/qwen3:4b")._completion_kwargs()["model"] == "ollama_chat/qwen3:4b"


def test_benchmark_approver_stays_inside_its_folder(tmp_path):
    task = next(t for t in bench.TASKS if t.id == "textedit-append")
    stats = {"approvals": 0, "refused": 0}
    ok = bench._approver(task, tmp_path, stats)
    assert ok("propose_plan", _plan(), "")
    assert ok("desktop_type", json.dumps({"app": "TextEdit", "text": "x"}), "")
    assert not ok("desktop_type", json.dumps({"app": "Mail", "text": "x"}), "")
    assert ok("media_run", json.dumps({"output": str(tmp_path / "o.mp4")}), "")
    assert not ok("media_run", json.dumps({"output": "/Users/someone/o.mp4"}), "")
    assert not ok("send_email", "{}", "")
    assert stats == {"approvals": 6, "refused": 3}


def test_benchmark_checker_reads_failures_as_failures():
    assert bench._passes("Both tests pass.") and bench._passes("All tests passed! 2 passed, 0 failed.")
    for a in ("The tests do not pass because pytest is not installed", "1 failed, 1 passed", "They don't pass"):
        assert not bench._passes(a)
    # A correct verdict followed by remarks (the Claude Code run that was wrongly failed)
    assert bench._passes("They pass. **2 passed, 0 failed** (exit 0).\n\nWorth flagging: there's no config, and "
                         "no source code is missing tests.")


@pytest.mark.parametrize("task", bench.TASKS, ids=lambda t: t.id)
def test_benchmark_tasks_are_well_formed(task):
    assert "{d}" in task.prompt and callable(task.setup) and callable(task.check)


def test_bench_survives_a_locked_mac(tmp_path, monkeypatch):
    """A Mac that locks mid-run is reported as such, and a cleanup that times out keeps the files and the report."""
    import subprocess

    from argus import bench

    def hang(*a, **k):
        raise subprocess.TimeoutExpired("osascript", 30)

    monkeypatch.setattr(bench.sys, "platform", "darwin")
    monkeypatch.setattr(bench.subprocess, "run", hang)
    assert bench._close_docs(tmp_path) is False

    task = next(t for t in bench.TASKS if t.id == "textedit-append")
    monkeypatch.setattr(bench, "_locked", lambda: True)
    r = bench.run_task(task, "none", tmp_path, 5)
    assert r.skipped and "locked" in r.skipped and not r.ok


def test_desktop_do_never_types_into_the_wrong_app(monkeypatch):
    """If the app can't be brought forward, or another app takes over mid-batch, keys and typing stop with an error
    instead of landing in whatever is in front (and instead of reporting "Done")."""
    from argus import desktopctl, overlay, screenctl

    class Plat(screenctl.Platform):
        up = True
        sent: list = []

        def activate(self, app): return self.up
        def front_is(self, app): return self.up
        def key(self, combo): self.sent.append(combo)
        def type_text(self, text, *a): self.sent.append(text)
        def secure_input(self): return False

    plat = Plat()
    monkeypatch.setattr(screenctl, "platform", lambda: plat)
    monkeypatch.setattr(screenctl, "_need_screen", lambda app: None)
    monkeypatch.setattr(desktopctl, "_need", lambda app: None)
    monkeypatch.setattr(screenctl, "_awake", lambda: None)
    monkeypatch.setattr(overlay, "acting", lambda app: None)
    monkeypatch.setattr(overlay, "action", lambda *a: None)
    monkeypatch.setattr(screenctl.sys, "platform", "linux")
    screenctl.reset()

    Plat.up = False
    with pytest.raises(desktopctl.DesktopError, match="isn't in front"):
        screenctl.run("TextEdit", screenctl.parse("key cmd+s"))
    assert plat.sent == []

    Plat.up = True
    calls = iter([True, True, False])  # it's looked at again right before each key
    monkeypatch.setattr(Plat, "front_is", lambda self, app: next(calls, False))
    with pytest.raises(desktopctl.DesktopError, match="isn't in front"):
        screenctl.run("TextEdit", screenctl.parse("key cmd+down\ntype hello"))
    assert plat.sent == ["cmd+down"]


def test_desktop_do_says_done_when_only_the_picture_afterwards_fails(monkeypatch):
    """Steps that ran must never be reported as an error because the screenshot after them failed: the model
    would do them again (typing a line twice)."""
    from argus import desktopctl, screenctl

    monkeypatch.setattr(screenctl, "run", lambda app, steps, give_back=True: ['click "Bold"', 'type "x"'])
    monkeypatch.setattr(screenctl, "settings", lambda: {"screen": True})

    def no_picture(app):
        raise desktopctl.DesktopError("macOS hasn't allowed Screen Recording for Argus")

    monkeypatch.setattr(screenctl, "capture", no_picture)
    out = screenctl.desktop_do("TextEdit", "click 40 12\ntype x")
    assert out.startswith("Done in TextEdit") and "don't repeat them" in out


def test_a_batch_without_pointer_steps_takes_no_picture_and_leaves_the_app_where_it_is(monkeypatch):
    from argus import screenctl

    runs = []
    monkeypatch.setattr(screenctl, "run", lambda app, steps, give_back=True: runs.append(give_back) or ["typed"])
    monkeypatch.setattr(screenctl, "settings", lambda: {"screen": True})
    monkeypatch.setattr(screenctl, "capture", lambda app: pytest.fail("no picture after keys and typing"))
    assert screenctl.desktop_do("TextEdit", "key cmd+down\ntype x\nkey cmd+s") == "Done in TextEdit: typed."
    assert runs == [True]  # the front goes back to you, if the app needed it at all


def test_setup_check_says_what_to_fix(monkeypatch):
    from argus import desktopctl

    monkeypatch.setattr(desktopctl, "settings", lambda: {"enabled": False})
    monkeypatch.setattr(desktopctl.sys, "platform", "darwin")
    monkeypatch.setattr(desktopctl, "mac_permissions", lambda ask=(): {"accessibility": False, "screen": False})
    r = desktopctl.self_test()
    assert r["ok"] is False and any("Turn on" in s["detail"] for s in r["steps"])
    assert any("Set up" in s["detail"] for s in r["steps"])
    assert not any(s["name"].startswith("Open") for s in r["steps"])  # no live test until the basics are right

    monkeypatch.setattr(desktopctl.sys, "platform", "linux")
    monkeypatch.setattr(desktopctl, "settings", lambda: {"enabled": True})
    r = desktopctl.self_test()
    assert r["ok"] and r["steps"][-1]["ok"] is None
