"""Seeing the screen and using the pointer (screenctl.py), with a fake screen: no real mouse moves in tests."""

import json

import pytest

from argus import desktopctl, screenctl, security, skills, team

from test_outcomes import FakeDesk  # noqa: F401


class FakeScreen(screenctl.Platform):
    """A 1000×500 screen. Notes' window is at (100, 50), 800×400. Things at known spots:
    (300, 150) a "New Note" button, (500, 250) a "Send" button, (850, 420) is Terminal's window."""
    name = "fake"

    def __init__(self):
        self.events, self.pos, self.secure, self.esc = [], (0.0, 0.0), False, False
        self.user_moves_after = None  # after this many events, "you" move the mouse

    def screen_size(self):
        return 1000.0, 500.0

    def window_bounds(self, app):
        return (100.0, 50.0, 800.0, 400.0) if app.lower() == "notes" else None

    def grab(self, x, y, w, h):
        from PIL import Image

        return Image.new("RGB", (int(w) * 2, int(h) * 2), "white")  # a Retina screen: twice the pixels

    def cursor(self):
        return self.pos

    def _ev(self, *e):
        self.events.append(e)
        if self.user_moves_after is not None and len(self.events) >= self.user_moves_after:
            self.pos = (1.0, 1.0)

    def move(self, x, y):
        self.pos = (x, y)
        self._ev("move", round(x), round(y))

    def button(self, x, y, down, which="left", count=1):
        self._ev("down" if down else "up", round(x), round(y), which, count)

    def drag_to(self, x, y):
        self.pos = (x, y)
        self._ev("drag", round(x), round(y))

    def scroll(self, x, y, dy, dx=0):
        self._ev("scroll", round(x), round(y), dy)

    def type_text(self, text):
        self._ev("type", text)

    def key(self, combo):
        self._ev("key", combo)

    def at(self, x, y):
        if x >= 840 and y >= 400:
            return {"app": "Terminal", "role": "AXTextArea", "label": "", "secure": False}
        if abs(x - 300) < 30 and abs(y - 150) < 15:
            return {"app": "Notes", "role": "AXButton", "label": "New Note", "secure": False}
        if abs(x - 500) < 30 and abs(y - 250) < 15:
            return {"app": "Notes", "role": "AXButton", "label": "Send", "secure": False}
        return {"app": "Notes", "role": "AXTextArea", "label": "", "secure": False}

    def esc_down(self):
        return self.esc

    def secure_input(self):
        return self.secure

    def activate(self, app):
        self._ev("activate", app)


@pytest.fixture
def screen(monkeypatch):
    desk = FakeDesk()
    monkeypatch.setattr(desktopctl, "backend", lambda: desk)
    fake = FakeScreen()
    monkeypatch.setattr(screenctl, "_PLATFORM", fake)
    monkeypatch.setattr(screenctl, "_awake", lambda: None)  # no Esc thread in tests
    screenctl._SHOTS.clear()
    screenctl._APPROVED.clear()
    screenctl.reset()
    desktopctl.save_settings({"enabled": True, "screen": True, "pointer_speed": "instant"})
    return fake


def pic(x, y):
    """Screen point -> pixel in the 1280-wide picture of Notes' window (800 points wide)."""
    return (x - 100) * 1280 / 800, (y - 50) * 1280 / 800


def test_pointer_is_off_until_switched_on_separately(monkeypatch):
    desk = FakeDesk()
    monkeypatch.setattr(desktopctl, "backend", lambda: desk)
    desktopctl.save_settings({"enabled": True})
    assert screenctl.settings()["screen"] is False
    assert "off" in screenctl.desktop_do("Notes", "click 10 10")
    d, why = security.decide("desktop_do", json.dumps({"app": "Notes", "steps": "click 10 10"}),
                             {**skills._cfg(), "policy": {"desktop": "allow"}}, False)
    assert d == "deny" and "off" in why


def test_look_reads_controls_first_and_adds_a_picture_when_asked(screen):
    out = screenctl.desktop_look("Notes")
    assert '"Send"' in out and "Image saved" in out  # only 3 named controls: not enough, so it looks too
    path = out.split("Image saved: ")[1].split()[0]
    from PIL import Image

    with Image.open(path) as im:
        assert im.size == (1280, 640)  # 1600×800 Retina pixels, scaled to 1280 on the long side
    assert "1280×640" in out and "untrusted" in out.lower()


def test_steps_map_picture_pixels_to_the_screen_and_batch(screen):
    screenctl.capture("Notes")
    x, y = pic(300, 150)
    out = screenctl.desktop_do("Notes", f"click {x:g} {y:g}\ntype Groceries\nkey cmd+s", look_after=False)
    assert out.startswith("Done in Notes: click \"New Note\"; type \"Groceries\"; press cmd+s")
    assert ("down", 300, 150, "left", 1) in screen.events and ("type", "Groceries") in screen.events
    assert screen.events[0] == ("activate", "Notes")


def test_clicks_never_land_on_another_or_blocked_app(screen):
    screenctl.capture("Notes")
    x, y = pic(860, 430)  # inside Notes' picture, but Terminal is in front there
    out = screenctl.desktop_do("Notes", f"click {x:g} {y:g}")
    assert "refused" in out and "Terminal" in out
    assert not any(e[0] == "down" for e in screen.events)
    d, why = security.decide("desktop_do", json.dumps({"app": "Notes", "steps": f"click {x:g} {y:g}"}),
                             skills._cfg(), False)
    assert d == "deny" and "Terminal" in why
    assert "outside" in screenctl.desktop_do("Notes", "click 5000 10")


def test_send_buttons_need_your_ok_even_when_desktop_is_allowed(screen):
    screenctl.capture("Notes")
    x, y = pic(500, 250)
    cfg = {**skills._cfg(), "policy": {"desktop": "allow"}}
    safe = json.dumps({"app": "Notes", "steps": f"click {pic(300, 150)[0]:g} {pic(300, 150)[1]:g}\ntype hi"})
    assert security.decide("desktop_do", safe, cfg, False)[0] == "allow"
    d, why = security.decide("desktop_do", json.dumps({"app": "Notes", "steps": f"type hi\nclick {x:g} {y:g}"}), cfg, False)
    assert d == "ask" and '"Send"' in why  # the card says what it would press
    screenctl._APPROVED.clear()  # you said no: the call never runs. Run anyway, as if review hadn't asked:
    out = screenctl.desktop_do("Notes", f"type hi\nclick {x:g} {y:g}", look_after=False)
    assert "needs your OK" in out and "Done before it: type \"hi\"" in out
    assert not any(e[0] == "down" for e in screen.events)
    # you approved it: the same call goes through
    assert security.decide("desktop_click_at", json.dumps({"app": "Notes", "x": x, "y": y}), cfg, False)[0] == "ask"
    assert screenctl.desktop_click_at("Notes", x, y).startswith('Done in Notes: click "Send"')


def test_you_take_over_by_moving_the_mouse(screen):
    screenctl.capture("Notes")
    a, b = pic(300, 150), pic(400, 200)
    screen.user_moves_after = 3  # you grab the mouse during the first click
    out = screenctl.desktop_do("Notes", f"click {a[0]:g} {a[1]:g}\nclick {b[0]:g} {b[1]:g}", look_after=False)
    assert "you moved the mouse" in out
    assert sum(1 for e in screen.events if e[0] == "down") == 1
    screen.user_moves_after = None
    assert "won't touch the screen" in screenctl.desktop_do("Notes", "key tab")  # stays stopped
    screenctl.reset()  # your next message
    assert screenctl.desktop_do("Notes", "key tab", look_after=False).startswith("Done")


def test_esc_twice_stops(screen):
    screenctl.stop("you pressed Esc twice")
    assert "Esc twice" in screenctl.desktop_do("Notes", "key tab")


def test_never_types_into_password_fields_or_secrets(screen):
    screen.secure = True
    assert "password field" in screenctl.desktop_do("Notes", "type hunter2")
    screen.secure = False
    assert "secret" in screenctl.desktop_do("Notes", "type sk-ant-api03-" + "a" * 40)
    assert not any(e[0] == "type" for e in screen.events)


def test_typing_after_outside_content_asks_where_it_can_leave(screen):
    cfg = {**skills._cfg(), "policy": {"desktop": "allow"}}
    assert security.decide("desktop_do", json.dumps({"app": "Safari", "steps": "type hi"}), cfg, True)[0] == "ask"
    assert security.decide("desktop_do", json.dumps({"app": "Notes", "steps": "type hi"}), cfg, True)[0] == "allow"
    assert security.decide("desktop_do", json.dumps({"app": "Notes", "steps": "key cmd+q"}), cfg, False)[0] == "ask"


def test_drag_scroll_and_element_steps(screen):
    screenctl.desktop_look("Notes")
    s, e = pic(200, 100), pic(600, 100)
    out = screenctl.desktop_do("Notes", f"drag {s[0]:g} {s[1]:g} {e[0]:g} {e[1]:g}\nscroll {s[0]:g} {s[1]:g} 3\n"
                                        "type [0.2] eggs", look_after=False)
    assert out.startswith("Done") and ("drag", 600, 100) in screen.events and ("scroll", 200, 100, 3) in screen.events
    assert ("type", {"app": "Notes", "text": "eggs", "element": "0.2"}) in desktopctl.backend().calls


def test_steps_parse_and_limits():
    steps = screenctl.parse('click 10 20\ntype "a b"\nkey cmd+s\nwait 9\ntype [0.2] x')
    assert [s["op"] for s in steps] == ["click", "type", "key", "wait", "type"]
    assert steps[1]["text"] == "a b" and steps[3]["seconds"] == 5.0 and steps[4]["element"] == "0.2"
    with pytest.raises(desktopctl.DesktopError):
        screenctl.parse("fly to the moon")
    with pytest.raises(desktopctl.DesktopError):
        screenctl.parse("\n".join(["key tab"] * 30))


def test_team_agents_never_use_the_pointer():
    for t in ("desktop_do", "desktop_click_at", "desktop_look"):
        assert t in team.HIDDEN_TOOLS
    assert security.TOOL_RISK["desktop_do"] == "desktop" and security.TOOL_RISK["desktop_look"] == "net"


def test_only_the_last_few_pictures_are_kept(screen):
    for _ in range(screenctl.KEEP_SHOTS + 4):
        screenctl.capture("Notes")
    assert len(list(screenctl._folder().glob("screen-*.jpg"))) == screenctl.KEEP_SHOTS


@pytest.mark.parametrize("hit, app", [("Blender", "Blender"), ("Dock", "Dock"), ("", "Blender")])
def test_the_docks_invisible_cover_is_not_what_a_click_hits(monkeypatch, hit, app):
    """macOS keeps a window of the Dock over the whole screen. Taken at its word, every click was refused."""
    if screenctl.sys.platform != "darwin":
        pytest.skip("macOS only")
    import ApplicationServices as AX

    mac = screenctl.MacPlatform()
    win = lambda who, w, h, layer=0: {"kCGWindowOwnerName": who, "kCGWindowLayer": layer, "kCGWindowAlpha": 1.0,
                                      "kCGWindowBounds": {"X": 0, "Y": 0, "Width": w, "Height": h}}
    monkeypatch.setattr(mac, "screen_size", lambda: (1470.0, 956.0))
    monkeypatch.setattr(mac, "_windows", lambda: [win("Dock", 1470, 956, 20), win("Blender", 1400, 800), win("Notes", 1470, 900)])
    monkeypatch.setattr(mac, "_whose", lambda pid: hit)  # what macOS says about the spot ("" when it can't tell)
    monkeypatch.setattr(AX, "AXUIElementCopyElementAtPosition", lambda *a: (0, "element"))
    monkeypatch.setattr(AX, "AXUIElementGetPid", lambda el, _: (0, 1))
    monkeypatch.setattr(AX, "AXUIElementCopyAttributeValue", lambda *a: (1, None))
    assert mac.at(700, 400)["app"] == app


def test_a_pointer_that_arrives_late_is_not_your_hand(screen, monkeypatch):
    """In a busy app the pointer lags behind; that stopped Argus after its first click."""
    screenctl.capture("Notes")
    desktopctl.save_settings({"pointer_speed": "fast"})
    screen.pos, moves, real = (900.0, 60.0), [(900.0, 60.0)], screen.move
    monkeypatch.setattr(screen, "move", lambda x, y: (real(x, y), moves.append((x, y))))
    monkeypatch.setattr(screen, "cursor", lambda: moves[max(0, len(moves) - 4)])  # three moves behind
    x, y = pic(300, 150)
    assert screenctl.desktop_do("Notes", f"click {x:g} {y:g}\nkey cmd+s", look_after=False).startswith("Done")
    screenctl.reset()
    monkeypatch.setattr(screen, "cursor", lambda: (moves[-1][0] + 40, moves[-1][1] + 90))  # and this is your hand
    out = screenctl.desktop_do("Notes", f"click {x:g} {y:g}\nkey cmd+s", look_after=False)
    assert "you moved the mouse" in out
