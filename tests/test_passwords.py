"""While you're asked for a password: Argus never types into that field, and never takes the keyboard away from it, because the
rest of what you type would then land in the app Argus works in."""
import sys
import time

import pytest

from argus import desktopctl, overlay, screenctl

mac = pytest.mark.skipif(sys.platform != "darwin", reason="macOS")


class _Plat(screenctl.Platform):
    def __init__(self):
        self.asked, self.keys, self.typed = [], [], []

    def secure_input(self):  # each look takes the next answer; the last one stays
        return self.asked.pop(0) if len(self.asked) > 1 else bool(self.asked and self.asked[0])

    def key(self, combo):
        self.keys.append(combo)

    def type_text(self, text):
        self.typed.append(text)


class _App:
    def __init__(self, pid=200, name="Notes"):
        self.pid, self.name = pid, name

    def processIdentifier(self): return self.pid
    def localizedName(self): return self.name
    def isHidden(self): return False


@pytest.fixture
def desk(monkeypatch):
    """A Mac where `field` has the cursor; `front` notes which apps Argus brought forward."""
    from argus import macax

    d = type("Desk", (), {})()
    d.plat, d.front, d.steps, d.field = _Plat(), [], [], None
    d.roles = {"secret": ("AXTextField", "AXSecureTextField"), "text": ("AXTextArea", None), "canvas": ("AXGroup", None)}

    def get(el, attr):
        if attr == "AXFocusedUIElement":
            return d.field
        return dict(zip(("AXRole", "AXSubrole"), d.roles.get(el, (None, None)))).get(attr)

    monkeypatch.setattr(screenctl, "platform", lambda: d.plat)
    monkeypatch.setattr(macax, "_get", get)
    monkeypatch.setattr(macax, "_app_el", lambda app: (_App(), "app"))
    monkeypatch.setattr(macax, "running", lambda app: _App())
    monkeypatch.setattr(macax, "keyboard_pid", lambda: None)
    monkeypatch.setattr(macax, "has_keys", lambda ra, sure=False: False)
    monkeypatch.setattr(macax, "is_front", lambda ra: False)
    monkeypatch.setattr(macax, "since_you", lambda kind="key": 99.0)
    monkeypatch.setattr(macax, "trusted", lambda: True)
    monkeypatch.setattr(macax, "front_pid", lambda: 1)
    monkeypatch.setattr(macax, "_bring", lambda ra, wait=1.5: d.front.append(ra.localizedName()) or True)
    monkeypatch.setattr(macax, "PASSWORD_WAIT", 0.4)
    monkeypatch.setattr(macax, "_LEFT_ON", {"on": False})
    monkeypatch.setattr(overlay, "action", lambda x, y, caption, kind="click", *a, **k: d.steps.append((caption, kind)))
    monkeypatch.setitem(screenctl.STATE, "stop", "")
    return d


@mac
def test_it_knows_a_password_field_from_an_app_that_forgot_to_let_go_of_the_keyboard(desk):
    from argus import macax

    assert macax.password_asked() == ("", False)
    desk.plat.asked = [True]
    desk.field = "secret"
    assert macax.password_asked() == ("something on this Mac", True)
    desk.field = "text"  # an ordinary field has the cursor
    assert macax.password_asked() == ("", False)
    desk.field = None  # macOS' own question, or an app that draws its own fields
    assert macax.password_asked() == ("something on this Mac", False)


@mac
def test_a_step_that_needs_the_front_waits_until_the_password_is_entered(desk):
    from argus import macax

    macax.PASSWORD_WAIT = 30  # a slow machine isn't a password that's never entered (desk puts it back)
    desk.field, desk.plat.asked = "secret", [True, True, True, False]
    with macax.front("Notes", "press keys"):
        assert desk.front == ["Notes"]
    assert desk.steps == [("Waiting until you’ve entered your password", "wait")]


@mac
def test_it_gives_up_rather_than_take_the_keyboard_from_a_password_field(desk):
    from argus import macax

    desk.field, desk.plat.asked = "secret", [True]
    with pytest.raises(macax.AXFail, match="^Something on this Mac is asking for a password, so Argus didn't bring Notes to the front"):
        with macax.front("Notes", "press keys"):
            pass
    assert macax.activate("Notes") is False and desk.front == []
    macax.ASKED["at"] = 5.0
    try:
        assert macax.show("Notes") is False and desk.front == []  # not even to show you its work
    finally:
        macax.ASKED["at"] = 0.0


@mac
def test_an_app_that_never_lets_go_is_waited_for_only_once(desk):
    from argus import macax

    desk.field, desk.plat.asked = None, [True]
    macax.wait_for_password("Notes")
    assert len(desk.steps) == 1 and macax._LEFT_ON["on"]
    macax.wait_for_password("Notes")
    assert len(desk.steps) == 1  # no second minute
    desk.field = "secret"  # but a real password field still counts
    with pytest.raises(macax.AXFail):
        macax.wait_for_password("Notes")
    desk.plat.asked = [False]
    assert macax.password_asked() == ("", False) and macax._LEFT_ON["on"] is False


@mac
def test_stopping_argus_ends_the_wait(desk, monkeypatch):
    from argus import macax

    desk.field, desk.plat.asked = "secret", [True]
    monkeypatch.setitem(screenctl.STATE, "stop", "you pressed Esc twice")
    with pytest.raises(screenctl.Stopped):
        macax.wait_for_password("Notes")


@mac
def test_real_keys_go_only_where_the_cursor_is_surely_not_in_a_password_field(desk, monkeypatch):
    from argus import macax

    monkeypatch.setattr(macax, "has_keys", lambda ra, sure=False: True)  # Notes is in front
    monkeypatch.setattr(macax, "_insert", lambda *a, **k: False)
    monkeypatch.setattr(macax, "_in_cells", lambda el: False)
    monkeypatch.setattr(macax, "_acts", lambda el: [])
    desk.plat.asked = [True]
    desk.field = "secret"
    with pytest.raises(macax.AXFail, match="password field"):
        macax.type_text("Notes", "hi")
    desk.field = "canvas"  # it draws its own fields: this could be one
    with pytest.raises(macax.AXFail, match="a password is being asked for on this Mac"):
        macax.type_text("Notes", "hi")
    assert desk.plat.typed == []
    desk.field = "text"  # another app keeps the keyboard to itself: this is an ordinary field
    macax.type_text("Notes", "hi")
    assert desk.plat.typed == ["hi"]


@mac
def test_an_app_is_opened_behind_the_password_question(desk, monkeypatch):
    from argus import macax

    ran = []
    monkeypatch.setattr(desktopctl, "_run", lambda cmd, **kw: ran.append(cmd) or "")
    monkeypatch.setattr(macax, "busy", lambda: False)
    monkeypatch.setattr(macax, "running", lambda app: None)
    monkeypatch.setattr(macax, "window_titles", lambda app: [])
    monkeypatch.setattr(macax, "wait_for_window", lambda *a, **k: "Untitled")
    desk.field, desk.plat.asked = "secret", [True]
    assert desktopctl.MacBackend().call("open", app="Notes")["background"] is True
    assert ran == [["open", "-g", "-a", "Notes"]]


@mac
def test_apps_built_like_a_web_page_are_known_to_be_in_front(monkeypatch):
    """macOS doesn't say who has the keyboard while Slack or VS Code is in front: waiting for that cost each step half a second."""
    from argus import macax

    says = {"AXFrontmost": True}
    monkeypatch.setattr(macax, "is_front", lambda ra: True)
    monkeypatch.setattr(macax, "keyboard_pid", lambda: None)
    monkeypatch.setattr(macax, "_get", lambda el, attr: says.get(attr))
    assert macax.has_keys(_App(), sure=True) and macax._wait_active(_App(), 1.0, keys=True)
    says["AXFrontmost"] = False
    assert not macax.has_keys(_App(), sure=True) and macax.has_keys(_App())
    says["AXFrontmost"] = True
    monkeypatch.setattr(macax, "keyboard_pid", lambda: 7)  # another app has it, whatever this one says
    assert not macax.has_keys(_App(), sure=True)


@mac
def test_a_locked_screen_is_said_at_once_and_not_waited_for_like_a_password(desk, monkeypatch):
    from argus import macax

    desk.plat.asked = [True]
    desk.field = "secret"
    monkeypatch.setattr(macax, "locked", lambda: True)
    t0 = time.time()
    with pytest.raises(macax.AXFail, match="Your Mac is locked"):
        with macax.front("TextEdit", "press keys"):
            pass
    assert time.time() - t0 < 0.3 and desk.front == []
