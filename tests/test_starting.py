"""An app that is still starting, or that macOS doesn't let Argus use, looks the same from outside: no window, no menus. Argus
has to tell them apart, wait for the one and ask you about the other."""

import json
import sys
import threading
import time

import pytest

from argus import desktopctl, pilot, screenctl, skills
from argus.webapp import server

from test_mac_windows import Clock, El, Running, mac, text  # noqa: F401  (fixture)
from test_pilot import ask, desk  # noqa: F401  (fixture)
from test_webapp import H, login, web  # noqa: F401  (fixture)

only_mac = pytest.mark.skipif(sys.platform != "darwin", reason="macOS Accessibility (pyobjc)")


class Began:
    def __init__(self, clock, at):
        self.clock, self.at = clock, at

    def timeIntervalSinceNow(self):
        return self.at - self.clock.now


@pytest.fixture
def slow(mac, monkeypatch):  # noqa: F811
    """slow(ready, window): the app "Desk" was opened just now; it answers after `ready` seconds and has a window after `window`
    seconds (None: never)."""
    from argus import macax

    clock = Clock()
    monkeypatch.setattr(macax, "time", clock)

    def start(ready, window, opened=0.0):
        t0, win = clock.now, El("AXWindow", text("Hello"), Title="Untitled")

        class Starts(Running):
            def launchDate(self):
                return Began(clock, t0 - opened)

            def isFinishedLaunching(self):
                return clock.now - t0 >= ready

            def isHidden(self):
                return False

        ra = Starts()
        monkeypatch.setattr(macax, "running", lambda app: ra)
        _, app = mac()

        class Says(dict):
            def get(self, k, default=None):
                if clock.now - t0 < ready:
                    return default
                has = window is not None and clock.now - t0 >= window
                return {"AXWindows": [win] if has else [], "AXMenuBar": El("AXMenuBar"), "AXRole": "AXApplication"}.get(k, default)

            __getitem__ = get
        app.a = Says()
        monkeypatch.setattr(macax, "_somewhere", lambda app: False)
        return macax, clock, t0
    return start


@only_mac
def test_an_app_that_takes_half_a_minute_is_waited_for(slow):
    macax, clock, t0 = slow(ready=28, window=31)
    assert macax.wait_for_window("Desk", 5.0) == "Untitled" and 31 <= clock.now - t0 < 32


@only_mac
def test_an_app_that_is_ready_and_has_no_window_is_said_at_once(slow):
    macax, clock, t0 = slow(ready=0, window=None)
    said = macax.no_window("Desk")
    assert "running and ready, but it has no window" in said and "File > New" in said and clock.now - t0 < 1


@only_mac
def test_an_app_that_never_gets_ready_is_not_waited_for_forever(slow):
    macax, clock, t0 = slow(ready=9999, window=None)
    assert "still starting" in macax.no_window("Desk") and clock.now - t0 < macax.START + 1
    with pytest.raises(macax.AXFail, match="still starting"):
        macax.window("Desk")


@only_mac
def test_an_app_opened_long_ago_is_not_starting(slow):
    macax, _, _ = slow(ready=9999, window=None, opened=3600)
    assert not macax.starting("Desk")


@only_mac
def test_stop_ends_the_waiting(slow):
    macax, clock, t0 = slow(ready=9999, window=None)
    screenctl.STATE["stop"] = "you pressed Stop"
    with pytest.raises(screenctl.Stopped, match="you pressed Stop"):
        macax.wait_for_window("Desk", 5.0)
    assert clock.now == t0
    screenctl.reset()


@only_mac
def test_without_permission_it_is_macos_that_gets_the_blame(mac, monkeypatch):  # noqa: F811
    macax, _ = mac()
    monkeypatch.setattr(macax, "trusted", lambda: False)
    for go in (macax.no_window, macax.windows, macax.read):
        with pytest.raises(macax.AXFail, match="macOS hasn't allowed .*Accessibility"):
            go("Desk")


@only_mac
def test_asking_argus_for_something_does_not_count_as_working(monkeypatch):
    from argus import macax

    monkeypatch.setattr(macax, "since_you", lambda kind="key": 3.0)  # you typed three seconds ago
    monkeypatch.setitem(macax.ASKED, "at", 0.0)
    assert macax.busy()
    desktopctl.asked()  # and with that you asked Argus
    assert not macax.busy()
    monkeypatch.setitem(macax.ASKED, "at", time.time() - 10)  # you asked, and went on typing after that
    assert macax.busy()


# --------------------------------------------------------------------------- asking you, where you are

def _allowed(monkeypatch, **now):
    monkeypatch.setattr(desktopctl, "may_use_apps", lambda: now["use"])
    monkeypatch.setattr(desktopctl, "may_see_apps", lambda: now.get("see", True))


def test_not_allowed_yet_asks_once_and_then_does_it(desk, isolated, monkeypatch):  # noqa: F811
    looks = []  # you turn it on in System Settings while the question is open
    monkeypatch.setattr(desktopctl, "may_use_apps", lambda: looks.append(1) or len(looks) > 1)
    said, _, brain, asked = ask(desk, isolated, monkeypatch, "In the Memo app add eggs", "type eggs\ndone Added.", yes=True)
    assert len(asked) == 1 and "macOS asks you once" in asked[0] and said == "Added." and "eggs" in desk.text


def test_not_now_says_how_and_touches_nothing(desk, isolated, monkeypatch):  # noqa: F811
    _allowed(monkeypatch, use=False)
    said, _, brain, asked = ask(desk, isolated, monkeypatch, "In the Memo app add eggs")
    assert said == pilot.NO_ACCESS and len(asked) == 1 and brain.got == [] and desk.text == "milk\nbread"
    assert brain.agent.messages[-1]["content"] == pilot.NO_ACCESS


def test_opening_an_app_needs_no_permission(desk, isolated, monkeypatch):  # noqa: F811
    _allowed(monkeypatch, use=False)
    said, _, _, asked = ask(desk, isolated, monkeypatch, "open Safari")
    assert "Safari" in said and asked == [] and ("open", "Safari") in desk.calls


def test_seeing_is_asked_for_only_when_an_app_says_nothing_and_once(desk, isolated, monkeypatch):  # noqa: F811
    _allowed(monkeypatch, use=True, see=False)
    monkeypatch.setattr(screenctl, "capture", lambda app: pytest.fail("no picture without permission"))
    assert ask(desk, isolated, monkeypatch, "In the Memo app add eggs", "look", "done Ok.")[3] == []
    read = desk.call
    monkeypatch.setattr(desk, "call", lambda op, **a: {"title": "x", "items": []} if op == "read" else read(op, **a))
    desktopctl.save_settings({"screen": True})
    said, _, brain, asked = ask(desk, isolated, monkeypatch, "In the Memo app add eggs", "look", "done Ok.")
    assert len(asked) == 1 and desktopctl.page_names()["screen"] in asked[0] and "macOS hasn't allowed" in brain.got[-1]


# --------------------------------------------------------------------------- the question in the chat

class Asks:
    """An agent that needs macOS' permission for what it was asked."""
    in_apps = True

    def __init__(self, cfg, approver):
        self.ask, self.messages, self.tainted, self.claude_session, self.claude_seen, self.app_work = approver, [], False, None, 0, {}

    def chat(self, text, files):
        yes = self.ask(pilot.ACCESS, json.dumps({"app": "Memo", "need": "accessibility"}), "why")
        yield {"type": "text", "text": "allowed" if yes else "not allowed"}


@pytest.fixture
def chat(web, monkeypatch):  # noqa: F811
    login(web)
    monkeypatch.setattr(server, "Agent", Asks)
    monkeypatch.setattr(server.models, "is_allowed", lambda m: True)

    def say(meanwhile):
        """Send a message; `meanwhile(event)` runs when the question comes up."""
        out = []
        with web.stream("POST", "/api/chat", json={"message": "add eggs", "model": "test/model"}, headers=H) as r:
            for line in r.iter_lines():
                ev = json.loads(line)
                out.append(ev)
                if ev["type"] == "approval":
                    threading.Thread(target=meanwhile, args=(ev,), daemon=True).start()
        return out
    return say


def test_it_goes_on_by_itself_and_opens_the_second_page(web, chat, monkeypatch):  # noqa: F811
    now, pages = {"use": False, "see": False}, []
    monkeypatch.setattr(desktopctl, "may_use_apps", lambda: now["use"])
    monkeypatch.setattr(desktopctl, "may_see_apps", lambda: now["see"])
    monkeypatch.setattr(desktopctl, "setup_access", lambda: {})
    monkeypatch.setattr(desktopctl, "open_privacy_pane", lambda which: (pages.append(which), now.update(see=True)))

    def set_up(ev):
        assert web.post("/api/desktop/setup", headers=H, json={}).status_code == 200
        now["use"] = True  # the first switch
    out = chat(set_up)
    assert [e["text"] for e in out if e["type"] == "text"] == ["allowed"] and pages == ["screen"]
    assert skills.store().get("resume", {}) == {}


def test_after_a_restart_the_request_is_handed_out_once(web, monkeypatch):  # noqa: F811
    login(web)
    was = {"conv": "a" * 16, "text": "add eggs", "need": "accessibility", "at": time.time()}
    _allowed(monkeypatch, use=True)
    skills.store().put("resume", was)
    assert web.post("/api/resume", headers=H).json() == {"conversation_id": "", "text": "add eggs"}
    assert web.post("/api/resume", headers=H).json() == {}
    skills.store().put("resume", {**was, "at": time.time() - 3600})  # you came back an hour later
    assert web.post("/api/resume", headers=H).json() == {}
    _allowed(monkeypatch, use=False)
    skills.store().put("resume", was)  # and it still isn't allowed
    assert web.post("/api/resume", headers=H).json() == {}


def test_no_answers_and_stop_end_the_question(web, chat, monkeypatch):  # noqa: F811
    _allowed(monkeypatch, use=False)
    out = chat(lambda ev: web.post("/api/approve", json={"id": ev["id"], "allow": False}, headers=H))
    assert [e["text"] for e in out if e["type"] == "text"] == ["not allowed"] and skills.store().get("resume", {}) == {}
    out = chat(lambda ev: web.post("/api/stop", json={"conversation_id": next(iter(server.RUNS))}, headers=H))
    assert [e for e in out if e["type"] == "error"] and screenctl.STATE["stop"] == "you pressed Stop"
    screenctl.reset()
