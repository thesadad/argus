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
    monkeypatch.setattr(macax, "keyboard_pid", lambda: st["front"])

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
    monkeypatch.setattr(macax, "pulse", lambda app: [])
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
    monkeypatch.setattr(macax, "running", lambda app: None)
    monkeypatch.setattr(macax, "window_titles", lambda app: [])
    monkeypatch.setattr(macax, "wait_for_window", lambda app, timeout=10.0, **kw: "note.txt")
    r = desktopctl.MacBackend().call("open", app="TextEdit", file="/tmp/note.txt")
    assert cmds == [["open", "-g", "-a", "TextEdit", "/tmp/note.txt"]] and r["background"] is True

    monkeypatch.setattr(macax, "busy", lambda: False)
    monkeypatch.setattr(macax, "wait_for_pause", lambda app: None)
    desktopctl.MacBackend().call("open", app="TextEdit", file="/tmp/note.txt")
    assert cmds[-1] == ["open", "-a", "TextEdit", "/tmp/note.txt"]  # you're watching: it comes to the front


@mac
def test_an_app_that_is_open_comes_forward_instead_of_a_second_copy_of_it(monkeypatch):
    from argus import macax

    class Url:
        def path(self):
            return "/Volumes/Tools/TextEdit.app"

    class Ra(_App):
        def bundleURL(self):
            return Url()

    cmds, forward = [], []
    monkeypatch.setattr(desktopctl, "_run", lambda cmd, **kw: cmds.append(cmd) or "")
    monkeypatch.setattr(macax, "busy", lambda: False)
    monkeypatch.setattr(macax, "wait_for_pause", lambda app: None)
    monkeypatch.setattr(macax, "running", lambda app: Ra(200))
    monkeypatch.setattr(macax, "activate", lambda app: forward.append(app))
    monkeypatch.setattr(macax, "window_titles", lambda app: ["note.txt"])
    monkeypatch.setattr(macax, "wait_for_window", lambda app, timeout=10.0, **kw: "other.txt")
    assert desktopctl.MacBackend().call("open", app="TextEdit")["window"] == "note.txt"
    assert (cmds, forward) == ([], ["TextEdit"])
    desktopctl.MacBackend().call("open", app="TextEdit", file="/tmp/other.txt")  # in the copy that runs, not in another one
    assert cmds == [["open", "-a", "/Volumes/Tools/TextEdit.app", "/tmp/other.txt"]]


class _Keys:
    def __init__(self, events):
        self.events = events

    def key(self, combo):
        self.events.append(("key", combo))

    def secure_input(self):
        return False


@mac
def test_cursor_keys_move_the_cursor_through_accessibility_without_the_front(mac_front, monkeypatch):
    from argus import macax

    sel = []
    vals = {"AXValue": "first line\nsecond line\n", "AXSelectedTextRange": (3, 0), "AXNumberOfCharacters": 23}
    monkeypatch.setattr(macax, "_text_el", lambda app: "field")
    monkeypatch.setattr(macax, "_get", lambda el, attr: vals.get(attr))
    monkeypatch.setattr(macax, "_select", lambda el, start, length=0: sel.append((start, length)) or True)
    monkeypatch.setattr(macax, "_param", lambda el, attr, arg: {"AXLineForIndex": 0, "AXRangeForLine": (0, 11),
                                                                "AXStringForRange": "\n"}[attr])
    monkeypatch.setattr(screenctl, "platform", lambda: _Keys(mac_front["events"]))
    assert macax.key("TextEdit", "cmd+End") == "Moved the cursor to the end of the text"  # End alone only scrolls on a Mac
    assert macax.key("TextEdit", "ctrl+home") == "Moved the cursor to the start of the text"
    assert macax.key("TextEdit", "cmd+a") == "Selected all the text in the field"
    assert macax.key("TextEdit", "end") == "Moved the cursor to the end of the line"  # before the line break
    assert sel == [(23, 0), (0, 0), (0, 23), (10, 0)]
    assert mac_front["events"] == [] and mac_front["front"] == 100  # TextEdit never came forward

    vals["AXSelectedTextRange"] = (23, 0)  # on the empty line after the last line break: it stays there
    assert macax.key("TextEdit", "cmd+right") == "Moved the cursor to the end of the line" and sel[-1] == (23, 0)

    assert macax.key("TextEdit", "cmd+z") == ""  # no way around the front for this one: in front for a moment
    assert [e if isinstance(e, tuple) and e[0] == "key" else e[0] for e in mac_front["events"]] == \
        ["activate", ("key", "cmd+z"), "give back"]


@mac
def test_save_goes_through_the_apps_scripting_only_when_macos_allows_it(mac_front, monkeypatch, tmp_path):
    from argus import macax

    class Ra(_App):
        def bundleIdentifier(self):
            return "com.apple.TextEdit"

    calls, note = [], tmp_path / "note.txt"
    note.write_text("before")

    class Done:
        returncode, stdout = 0, "saved\n"

    def run(cmd, **kw):
        calls.append(cmd)
        note.write_text(f"saved {len(calls)} times")
        return Done()

    monkeypatch.setattr(macax, "running", lambda app: Ra(200))
    monkeypatch.setattr(macax, "doc_path", lambda app: str(note))
    monkeypatch.setattr(macax, "asks", lambda app: "")
    monkeypatch.setattr(macax.subprocess, "run", run)
    monkeypatch.setattr(desktopctl, "may_prompt", lambda: False)

    monkeypatch.setattr(macax, "automation_allowed", lambda bid: 0)
    assert macax.key("TextEdit", "cmd+s") == "Saved note.txt"
    assert macax.menu("TextEdit", ["File", "Save"]) == "Saved note.txt"
    assert calls[0][:4] == ["osascript", "-l", "JavaScript", "-e"] and calls[0][5] == "com.apple.TextEdit"
    assert str(note) in calls[0][6:] and mac_front["events"] == []

    monkeypatch.setattr(macax, "automation_allowed", lambda bid: -1744)  # macOS would ask, and Argus may not ask now
    assert macax.save_quietly("TextEdit") == "" and len(calls) == 2
    monkeypatch.setattr(macax, "automation_allowed", lambda bid: 0)
    monkeypatch.setattr(macax, "doc_path", lambda app: "")  # a new document: the real Save asks where to put it
    assert macax.save_quietly("TextEdit") == "" and len(calls) == 2


class _QuietPlat(_BgPlat):
    """Like the Mac: a cursor move or save can be done with the app left where it is, unless `loud` says the app
    won't let it this time."""

    def __init__(self):
        super().__init__()
        self.loud, self.up = False, False

    @contextmanager
    def front(self, app, give_back=False):
        self.fronts.append(give_back)
        self.up = True
        try:
            yield
        finally:
            self.up = not give_back

    def front_is(self, app):
        return self.up

    def may_be_quiet(self, keys):
        return keys in ("cmd+down", "cmd+s")

    def quiet_key(self, app, keys):
        if self.loud or not self.may_be_quiet(keys):
            return ""
        self.sent.append(f"quietly {keys}")
        return "done"


def test_cursor_moves_and_saves_in_a_batch_leave_the_app_where_it_is(monkeypatch):
    from argus import overlay

    plat = _QuietPlat()
    monkeypatch.setattr(screenctl, "platform", lambda: plat)
    monkeypatch.setattr(desktopctl, "_need", lambda app: None)
    monkeypatch.setattr(screenctl, "_awake", lambda: None)
    monkeypatch.setattr(overlay, "acting", lambda app: None)
    monkeypatch.setattr(overlay, "action", lambda *a: None)
    screenctl.reset()

    screenctl.run("TextEdit", screenctl.parse("key cmd+down\ntype second line\nkey cmd+s"))
    assert plat.fronts == [] and plat.sent == ["quietly cmd+down", "second line", "quietly cmd+s"]
    plat.loud = True  # the app said no this time: the real key, with the app in front just for it
    screenctl.run("TextEdit", screenctl.parse("key cmd+s"))
    assert plat.fronts == [True] and plat.sent[-1] == "cmd+s" and plat.up is False


@mac
def test_a_picture_of_an_app_behind_yours_brings_it_forward_just_for_the_picture(mac_front, monkeypatch, tmp_path):
    from argus import macax

    seen = iter([None, None, 77])  # not on screen (behind your app, another Space) until it comes forward
    shots = []
    monkeypatch.setattr(desktopctl, "mac_permissions", lambda ask=(): {"accessibility": True, "screen": True})
    monkeypatch.setattr(desktopctl.MacBackend, "_window_id", staticmethod(lambda app: next(seen, 77)))
    monkeypatch.setattr(desktopctl.MacBackend, "_capture", staticmethod(lambda wid, path: shots.append(wid) or path))
    desktopctl.MacBackend().screenshot("Keynote", tmp_path / "k.png")
    kinds = [e if isinstance(e, str) else e[0] for e in mac_front["events"]]
    assert shots == [77] and kinds == ["activate", "give back"] and mac_front["front"] == 100

    monkeypatch.setattr(desktopctl, "mac_permissions", lambda ask=(): {"accessibility": True, "screen": False})
    with pytest.raises(desktopctl.DesktopError, match="Screen Recording"):  # nothing moves for a picture that can't work
        desktopctl.MacBackend().screenshot("Keynote", tmp_path / "k2.png")
    assert len(mac_front["events"]) == 2
