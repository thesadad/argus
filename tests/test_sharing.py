"""Sharing the Mac with you: Argus works in the background where it can, waits while you type before it brings an
app forward, and gives the front back to the app you were working in. No real windows or keys in these tests."""

import sys
import time
from contextlib import contextmanager

import pytest

from argus import desktopctl, screenctl

mac = pytest.mark.skipif(sys.platform != "darwin", reason="macOS Accessibility (pyobjc)")


class _App:
    def __init__(self, pid):
        self.pid = pid

    def processIdentifier(self):
        return self.pid


@pytest.fixture
def mac_front(monkeypatch):
    """You work in app 100; the target app (TextEdit) is 200. `you` says when you type and whether you're busy."""
    from argus import macax

    st = {"front": 100, "events": [], "typing_until": 0.0, "busy": True, "typed_during": False}
    monkeypatch.setattr(macax, "running", lambda app: _App(200))
    monkeypatch.setattr(macax, "is_front", lambda ra: st["front"] == ra.processIdentifier())
    monkeypatch.setattr(macax, "front_pid", lambda: st["front"])

    def activate(app, wait=1.5):
        st["events"].append(("activate", app, round(time.time(), 2)))
        st["front"] = 200
        return True

    def give_back(pid):
        st["events"].append(("give back", pid))
        st["front"] = pid

    def since_you(kind="key"):
        if kind == "key" and time.time() < st["typing_until"]:
            return 0.0
        if kind == "key" and st["typed_during"] and st["front"] == 200:
            return 0.01
        return 5.0 if st["busy"] else 999.0

    monkeypatch.setattr(macax, "activate", activate)
    monkeypatch.setattr(macax, "_give_back", give_back)
    monkeypatch.setattr(macax, "since_you", since_you)
    macax.take_notes()
    return st


@mac
def test_your_typing_is_told_apart_from_argus_own(monkeypatch):
    import Quartz

    from argus import macax

    monkeypatch.setattr(Quartz, "CGEventSourceSecondsSinceLastEventType", lambda state, kind: 0.5)
    monkeypatch.setitem(macax.OWN, "at", 0.0)
    assert 0.4 < macax.since_you("key") < 0.6  # a real key press half a second ago
    monkeypatch.setitem(macax.OWN, "at", time.time() - 0.5)
    assert macax.since_you("key") == float("inf")  # that one was Argus's own


@mac
def test_a_step_that_needs_the_front_waits_for_your_pause_and_gives_it_back(mac_front):
    from argus import macax

    mac_front["typing_until"] = time.time() + 0.3
    t0 = time.time()
    with macax.front("TextEdit", "press keys"):
        mac_front["events"].append("key")
    kinds = [e if isinstance(e, str) else e[0] for e in mac_front["events"]]
    assert kinds == ["activate", "key", "give back"]
    assert mac_front["events"][0][2] >= round(t0 + 0.3, 2) - 0.01  # not while you were typing
    assert mac_front["front"] == 100 and macax.take_notes() == ""


@mac
def test_while_you_keep_typing_argus_does_not_take_the_front(mac_front, monkeypatch):
    from argus import macax

    monkeypatch.setattr(macax, "TYPING_WAIT", 0.3)
    mac_front["typing_until"] = time.time() + 60
    with pytest.raises(macax.AXFail, match="you're typing"):
        with macax.front("TextEdit", "press keys"):
            mac_front["events"].append("key")
    assert mac_front["events"] == [] and mac_front["front"] == 100


@mac
def test_when_you_are_watching_or_it_is_already_in_front_nothing_moves(mac_front):
    from argus import macax

    mac_front["busy"] = False
    with macax.front("TextEdit", "press keys"):
        pass
    assert [e[0] for e in mac_front["events"]] == ["activate"] and mac_front["front"] == 200  # it stays for you to see
    mac_front["events"].clear()
    with macax.front("TextEdit", "press keys"):
        pass
    assert mac_front["events"] == []  # already in front: no switching at all


@mac
def test_you_hear_when_your_typing_may_have_gone_into_the_app(mac_front):
    from argus import macax

    mac_front["typed_during"] = True

    def step():
        with macax.front("TextEdit", "press keys"):
            time.sleep(0.05)
        return "Pressed cmd+s in TextEdit."

    out = desktopctl._safe(step)
    assert out.startswith("Pressed cmd+s") and "you typed while TextEdit was in front" in out
    assert desktopctl._safe(lambda: "Pressed return in TextEdit.") == "Pressed return in TextEdit."  # said once


@mac
def test_a_menu_item_that_opens_a_dialog_keeps_the_app_in_front(monkeypatch):
    from argus import macax

    seen = []

    @contextmanager
    def fake_front(app, what, give_back=True, required=True):
        seen.append(give_back)
        yield True

    monkeypatch.setattr(macax, "front", fake_front)
    monkeypatch.setattr(macax, "_app_el", lambda app: (None, "app"))
    monkeypatch.setattr(macax, "_get", lambda el, attr: "bar" if attr == "AXMenuBar" else True)
    monkeypatch.setattr(macax, "_menu_children", lambda el: [])
    monkeypatch.setattr(macax, "_pick", lambda items, want, where: want)
    monkeypatch.setattr(macax.AS, "AXUIElementPerformAction", lambda el, act: 0)
    macax.menu("TextEdit", ["File", "Export as PDF…"])
    macax.menu("TextEdit", ["File", "New"])
    assert seen == [False, True]  # you answer the dialog in the app; a plain command hands the front back


@mac
def test_a_window_on_another_space_is_read_without_pulling_you_there(monkeypatch):
    from argus import macax

    pulled = []
    attrs = {("app", "AXWindows"): [], ("app", "AXMainWindow"): "doc", ("app", "AXFocusedWindow"): "doc",
             ("doc", "AXRole"): "AXWindow", ("doc", "AXMinimized"): False}
    monkeypatch.setattr(macax, "_app_el", lambda app: (_App(200), "app"))
    monkeypatch.setattr(macax, "_get", lambda el, attr: attrs.get((el, attr)))
    monkeypatch.setattr(macax, "activate", lambda app, wait=1.5: pulled.append(app) or True)
    assert macax.windows("TextEdit") == ["doc"] and pulled == []


class _BgPlat(screenctl.Platform):
    """Types through Accessibility, like the Mac: no front needed for typing."""
    background_typing = True

    def __init__(self):
        self.fronts, self.sent = [], []

    @contextmanager
    def front(self, app, give_back=False):
        self.fronts.append(give_back)
        yield

    def front_is(self, app):
        return True

    def key(self, combo):
        self.sent.append(combo)

    def type_into(self, app, text):
        self.sent.append(text)

    def secure_input(self):
        return False


def test_desktop_do_takes_the_front_only_for_steps_that_need_it(monkeypatch):
    from argus import overlay

    plat = _BgPlat()
    monkeypatch.setattr(screenctl, "platform", lambda: plat)
    monkeypatch.setattr(desktopctl, "_need", lambda app: None)
    monkeypatch.setattr(screenctl, "_need_screen", lambda app: None)
    monkeypatch.setattr(screenctl, "_awake", lambda: None)
    monkeypatch.setattr(overlay, "acting", lambda app: None)
    monkeypatch.setattr(overlay, "action", lambda *a: None)
    screenctl.reset()

    screenctl.run("TextEdit", screenctl.parse("type second line"))
    assert plat.fronts == [] and plat.sent == ["second line"]  # typing alone: TextEdit stays where it is
    screenctl.run("TextEdit", screenctl.parse("type x\nkey cmd+s"))
    assert plat.fronts == [True]  # keys: in front for a moment, then back to you
    screenctl.run("TextEdit", screenctl.parse("key cmd+s"), give_back=False)
    assert plat.fronts == [True, False]  # a picture comes next: it stays in front


@mac
def test_opening_an_app_while_you_work_keeps_it_behind(monkeypatch):
    from argus import macax

    cmds = []
    monkeypatch.setattr(desktopctl, "_run", lambda cmd, **kw: cmds.append(cmd) or "")
    monkeypatch.setattr(macax, "busy", lambda: True)
    monkeypatch.setattr(macax, "wait_for_window", lambda app, timeout=10.0: "note.txt")
    r = desktopctl.MacBackend().call("open", app="TextEdit", file="/tmp/note.txt")
    assert cmds == [["open", "-g", "-a", "TextEdit", "/tmp/note.txt"]] and r["background"] is True

    monkeypatch.setattr(macax, "busy", lambda: False)
    monkeypatch.setattr(macax, "wait_for_pause", lambda app: None)
    desktopctl.MacBackend().call("open", app="TextEdit", file="/tmp/note.txt")
    assert cmds[-1] == ["open", "-a", "TextEdit", "/tmp/note.txt"]  # you're watching: it comes to the front
