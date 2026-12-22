"""With Claude Code as the brain, Argus approves a step in one process and its MCP server, which read the window, does it in
another. What the server saw has to reach the approval: a "Send" button asks you, whichever way it's pressed."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from argus import desktopctl, plans
from argus.agent import Agent
from argus.bridge import ApprovalBridge

HERE = Path(__file__).resolve().parent
NEW_NOTE = {"app": "Notes", "steps": "click 320 160"}  # by position in the 1280-wide picture of Notes
SEND_SPOT = {"app": "Notes", "steps": "click 640 320"}


@pytest.fixture
def claude(isolated):
    """Claude Code's side of a turn. say(...) sends it one request; asked is what you were asked; answer is your answer."""
    desktopctl.save_settings({"enabled": True, "ask_each_step": False, "screen": True, "pointer_speed": "instant"})

    class Turn:
        asked, answer = [], False
        agent = Agent({**isolated, "model": "claude-code"}, approver=lambda name, args, why: Turn.asked.append(why) or Turn.answer)

        def say(self, **request):
            proc.stdin.write(json.dumps(request) + "\n")
            proc.stdin.flush()
            out = json.loads(proc.stdout.readline())
            self.pressed = [tuple(p) if isinstance(p, list) else p for p in out["pressed"]]
            return out["said"]

    Turn.asked = []
    bridge = ApprovalBridge(Turn.agent._bridge_decide)
    env = {**os.environ, "ARGUS_APPROVAL_URL": bridge.url, "ARGUS_APPROVAL_TOKEN": bridge.token, "ARGUS_NO_OS_PROMPTS": "1",
           "PYTHONPATH": os.pathsep.join([str(HERE.parent), str(HERE)])}
    env.pop("ARGUS_NO_APPROVER", None)
    proc = subprocess.Popen([sys.executable, "-W", "ignore", str(HERE / "claude_side.py")], env=env, text=True,
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    yield Turn()
    proc.stdin.close()
    proc.wait(timeout=20)
    bridge.close()


def test_a_send_button_asks_you_however_it_is_pressed(claude):
    out = claude.say(claude="desktop_click", args={"app": "Notes", "element": "0.1"})
    assert out == ("Not done: look at Notes first (desktop_look), then use an [id] from there: [0.1] isn't a control in the "
                   "last reading of its window.")  # a new message starts with nothing read: nobody knows what [0.1] is
    assert "<picture>" in claude.say(tool="desktop_look", args={"app": "Notes", "screen": True}) and claude.asked == []
    ways = (("desktop_click", {"app": "Notes", "element": "0.1"}), ("desktop_do", {"app": "Notes", "steps": "click [0.1]"}),
            ("desktop_do", SEND_SPOT), ("desktop_click_at", {"app": "Notes", "x": 640, "y": 320}))
    for i, (tool, args) in enumerate(ways, 1):
        assert "declined" in claude.say(claude=tool, args=args)
        assert len(claude.asked) == i and "Send" in claude.asked[-1] and claude.pressed == []
    claude.agent.approver = lambda name, args, why: claude.asked.append(why) or True
    for tool, args in ways[:1] + ways[-1:]:
        claude.say(claude=tool, args=args)
    assert claude.pressed == ["0.1", (500, 250)] and len(claude.asked) == 6  # one question each


def test_ordinary_clicks_by_position_just_work(claude):
    assert "look at Notes first" in claude.say(claude="desktop_do", args=NEW_NOTE)
    claude.say(tool="desktop_look", args={"app": "Notes", "screen": True})
    out = claude.say(claude="desktop_do", args=NEW_NOTE)
    assert out.startswith('Done in Notes: click "New Note"') and out.endswith("<picture>")
    assert claude.pressed == [(300, 150)] and claude.asked == []


def test_a_yes_does_not_carry_over_to_what_the_button_says_now(claude):
    claude.say(tool="desktop_look", args={"app": "Notes", "screen": True})
    out = claude.say(claude="desktop_do", args=NEW_NOTE, spot_then="Delete Note")
    assert out.startswith("Refused by Argus policy") and claude.pressed == []
    assert len(claude.asked) == 1 and "Delete Note" in claude.asked[0]


def test_an_approved_plan_covers_ordinary_steps_but_not_send(claude):
    desktopctl.save_settings({"ask_each_step": True})
    claude.agent.plan = plans.parse(json.dumps({"goal": "Tidy up", "steps": ["Make a note"], "apps": ["Notes"]}))
    claude.say(tool="desktop_look", args={"app": "Notes", "screen": True})
    claude.say(claude="desktop_do", args=NEW_NOTE)
    assert claude.pressed == [(300, 150)] and claude.asked == []
    assert "declined" in claude.say(claude="desktop_do", args=SEND_SPOT)
    assert claude.pressed == [(300, 150)] and "Send" in claude.asked[0]


def test_in_one_process_a_button_nobody_read_is_looked_at_first_too(isolated, monkeypatch):
    """API and local models: a chat that goes on after a restart still knows old [id]s, but nothing has been read."""
    from test_outcomes import FakeDesk

    desk = FakeDesk()
    monkeypatch.setattr(desktopctl, "backend", lambda: desk)
    desktopctl._TREES.clear()
    desktopctl.save_settings({"enabled": True, "ask_each_step": False})
    agent = Agent({**isolated, "model": "ollama_chat/qwen3:4b"}, approver=lambda *a: False)
    ok, why = agent.authorize("desktop_click", json.dumps({"app": "Notes", "element": "0.1"}))
    assert not ok and why.startswith("look at Notes first")
    desktopctl.read("Notes")
    ok, why = agent.authorize("desktop_click", json.dumps({"app": "Notes", "element": "0.1"}))
    assert not ok and "look at" not in why  # now it's known to be Send: it asked, and you said no
    assert agent.authorize("desktop_click", json.dumps({"app": "Notes", "element": "0.2"}))[0]


def test_what_claude_points_at_is_drawn_by_the_app(claude, monkeypatch):
    from argus import overlay

    monkeypatch.setitem(overlay.S, "marks", [])
    monkeypatch.setitem(overlay.S, "seen", 0.0)
    monkeypatch.setattr(overlay, "_watch_follow", lambda: None)
    overlay.wait(-1, 0)  # the app's drawing window is there
    claude.say(tool="desktop_look", args={"app": "Notes", "screen": True})
    said = claude.say(tool="desktop_show", args={"app": "Notes", "marks": "point 320 160 Click New Note"})
    marks = overlay.snapshot()["marks"]
    assert [(m["kind"], round(m["x"]), round(m["y"])) for m in marks] == [("point", 300, 150)] and "No overlay window" not in said
    claude.say(claude="desktop_do", args=NEW_NOTE)
    assert "New Note" in overlay.S["action"]["caption"]  # and the ring where a click lands
    assert overlay.receive("working", [True]) is True and not overlay.S["working"]  # only drawings, nothing else
