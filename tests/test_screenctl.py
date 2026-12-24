"""Seeing the screen and using the pointer (screenctl.py), with a fake screen: no real mouse moves in tests."""

import json
import math
import threading
import time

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


@pytest.fixture
def hand(screen, monkeypatch):
    """You, with a hand on the mouse. Waiting for it to rest takes a moment instead of a second."""
    monkeypatch.setattr(screenctl, "REST", 0.1)
    monkeypatch.setattr(screenctl, "REST_CLICK", 0.1)
    monkeypatch.setattr(screen, "touched", lambda app, since: False, raising=False)
    screenctl.reset()
    screen.said = []
    monkeypatch.setattr(screenctl.overlay, "action", lambda *a, **k: screen.said.append(a[2]))
    return screen


def _grab(screen, monkeypatch, at=(1.0, 1.0), after=3, then=lambda: None):
    """After so many events you push the mouse away, once."""
    real, seen = screen._ev, []

    def ev(*e):
        real(*e)
        seen.append(e)
        if len(seen) == after:
            screen.pos = at
            then()
    monkeypatch.setattr(screen, "_ev", ev)


def test_while_you_use_the_mouse_argus_waits_and_then_goes_on(hand, monkeypatch):
    screenctl.capture("Notes")
    a, b = pic(300, 150), pic(400, 200)
    monkeypatch.setattr(screenctl, "REST", 0.3)
    screenctl.reset()
    _grab(hand, monkeypatch)  # you push the mouse away during the first click
    out = screenctl.desktop_do("Notes", f"click {a[0]:g} {a[1]:g}\nclick {b[0]:g} {b[1]:g}\ntype Hello", look_after=False)
    assert out.startswith("Done"), out
    assert [e[1:3] for e in hand.events if e[0] == "down"] == [(300, 150), (400, 200)] and ("type", "Hello") in hand.events
    assert any("Waiting while you use the mouse" in s for s in hand.said)  # and it says why nothing happens
    assert not screenctl.STATE["stop"]


def test_a_nudge_isnt_worth_a_word(hand, monkeypatch):
    screenctl.capture("Notes")
    _grab(hand, monkeypatch)
    a = pic(300, 150)
    assert screenctl.desktop_do("Notes", f"click {a[0]:g} {a[1]:g}\nkey tab", look_after=False).startswith("Done")
    assert not any("Waiting" in s for s in hand.said)


def test_the_window_can_be_made_larger(hand, monkeypatch):
    done = []
    monkeypatch.setattr(desktopctl, "enlarge", lambda app: done.append(app) or "made the window larger")
    out = screenctl.desktop_do("Notes", "enlarge", look_after=False)
    assert done == ["Notes"] and "made the window larger" in out and screenctl.preview("Notes", screenctl.parse("enlarge")) == ["make the window larger"]


def test_the_mouse_is_yours_until_argus_needs_it_again(hand):
    screenctl.capture("Notes")
    a = pic(300, 150)
    assert screenctl.desktop_do("Notes", f"click {a[0]:g} {a[1]:g}", look_after=False).startswith("Done")
    for at in ((10.0, 20.0), (900.0, 400.0), (400.0, 90.0)):  # reading, answering its question, looking around
        hand.pos = at
        t0 = time.time()
        assert screenctl.desktop_do("Notes", "key tab", look_after=False).startswith("Done")
        assert time.time() - t0 < 1.0


@pytest.mark.parametrize("now, clicked", [((110.0, 90.0, 800.0, 400.0), [(310, 190)]), ((110.0, 90.0, 640.0, 400.0), [])])
def test_a_spot_is_found_again_after_you_moved_the_window(hand, monkeypatch, now, clicked):
    box = [(100.0, 50.0, 800.0, 400.0)]
    monkeypatch.setattr(hand, "window_id", lambda app: 7)
    monkeypatch.setattr(hand, "window_box", lambda win: box[-1] if win == 7 else None)
    monkeypatch.setattr(hand, "at", lambda x, y: {"app": "Notes", "role": "AXTextArea", "label": "", "secure": False})
    screenctl.capture("Notes")
    a = pic(300, 150)
    _grab(hand, monkeypatch, after=2, then=lambda: box.append(now))  # while Argus is on its way there you drag the window elsewhere
    out = screenctl.desktop_do("Notes", f"click {a[0]:g} {a[1]:g}", look_after=False)
    assert [e[1:3] for e in hand.events if e[0] == "down"] == clicked  # never where it was
    assert out.startswith("Done") if clicked else "another size" in out and "look at it again" in out


def test_the_mouse_isnt_pulled_out_of_your_hand_before_a_click(hand, monkeypatch):
    """You take the mouse while the pointer rests on the button: nothing is pressed until it's back there."""
    screenctl.capture("Notes")
    a = pic(300, 150)
    for n in (1, 2, 3):  # after the first, second and third of its moves to the button
        hand.events.clear()
        screenctl.reset()
        with monkeypatch.context() as m:
            _grab(hand, m, at=(700.0, 500.0), after=n + 1)  # the app came to the front before
            assert screenctl.desktop_do("Notes", f"click {a[0]:g} {a[1]:g}", look_after=False).startswith("Done")
        moves = [e[1:3] for e in hand.events[:[e[0] for e in hand.events].index("down")] if e[0] == "move"]
        assert len(moves) == n + 3 and moves[-1] == (300, 150), moves  # it came back and rested there again
        assert [e[1:3] for e in hand.events if e[0] == "down"] == [(300, 150)]


def test_after_you_clicked_in_the_app_it_looks_again_first(hand, monkeypatch):
    screenctl.capture("Notes")
    monkeypatch.setattr(hand, "touched", lambda app, since: True)
    a, b = pic(300, 150), pic(400, 200)
    _grab(hand, monkeypatch, after=5)  # right after the first click
    out = screenctl.desktop_do("Notes", f"click {a[0]:g} {a[1]:g}\nclick {b[0]:g} {b[1]:g}", look_after=False)
    assert "clicked or typed in Notes meanwhile" in out and "look at it again" in out
    assert sum(1 for e in hand.events if e[0] == "down") == 1
    assert screenctl.desktop_do("Notes", "key tab", look_after=False).startswith("Done")  # it may go on, that wasn't a stop


def test_it_doesnt_wait_for_you_forever(hand, monkeypatch):
    screenctl.capture("Notes")
    monkeypatch.setattr(screenctl, "PATIENCE", 0.4)
    a, n = pic(300, 150), iter(range(100000))
    _grab(hand, monkeypatch, then=lambda: monkeypatch.setattr(hand, "cursor", lambda: (next(n) * 5.0, 3.0)))  # you're drawing something
    out = screenctl.desktop_do("Notes", f"click {a[0]:g} {a[1]:g}\nkey tab", look_after=False)
    assert "you were using the mouse, so I left it to you" in out and ("key", "tab") not in hand.events
    monkeypatch.setattr(hand, "cursor", lambda: hand.pos)
    assert "won't touch the screen" in screenctl.desktop_do("Notes", "key tab")  # stays stopped
    screenctl.reset()  # your next message
    assert screenctl.desktop_do("Notes", "key tab", look_after=False).startswith("Done")


def test_stop_works_while_it_waits_for_you(hand, monkeypatch):
    screenctl.capture("Notes")
    a = pic(300, 150)
    monkeypatch.setattr(screenctl, "REST", 5.0)
    screenctl.reset()
    _grab(hand, monkeypatch, then=lambda: threading.Timer(0.2, screenctl.stop, ("you pressed Esc twice",)).start())
    t0 = time.time()
    out = screenctl.desktop_do("Notes", f"click {a[0]:g} {a[1]:g}\nkey tab", look_after=False)
    assert "you pressed Esc twice" in out and time.time() - t0 < 2 and ("key", "tab") not in hand.events


def test_keys_go_where_argus_clicked_in_apps_that_draw_their_own_window(hand, monkeypatch):
    """A 3D or video editor gives keys to the part under the pointer: after you moved it away, they'd do something else."""
    screenctl.capture("Notes")
    a = pic(300, 150)
    for knows, back in ((True, []), (False, [("move", 300, 150)])):
        monkeypatch.setattr(hand, "knows_cursor", lambda app, knows=knows: knows)
        assert screenctl.desktop_do("Notes", f"click {a[0]:g} {a[1]:g}", look_after=False).startswith("Done")
        hand.pos = (900.0, 300.0)
        hand.events.clear()
        assert screenctl.desktop_do("Notes", "key cmd+a", look_after=False).startswith("Done")
        assert [e for e in hand.events if e[0] in ("move", "key")] == [*back, ("key", "cmd+a")]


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
    assert security.decide("desktop_do", json.dumps({"app": "Notes", "steps": "key cmd+delete"}), cfg, False)[0] == "ask"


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
    monkeypatch.setattr(screenctl, "REST", 0.05)
    screenctl.reset()
    out = screenctl.desktop_do("Notes", f"click {x:g} {y:g}\nkey cmd+s", look_after=False)
    assert "look at it again" in out and not screenctl.STATE["stop"]


# ---- strokes: drawing by hand

def _strokes(events):
    """What the button did: (from, [through], to) for each press."""
    out = []
    for e in events:
        if e[0] == "down":
            out.append([(e[1], e[2])])
        elif e[0] in ("drag", "up") and out:
            out[-1].append((e[1], e[2]))
    return out


def test_a_drag_through_more_spots_is_one_stroke(screen):
    screenctl.capture("Notes")
    spots = [(200, 100), (400, 100), (400, 300), (200, 300)]
    line = " ".join(f"{c:g}" for p in spots for c in pic(*p))
    out = screenctl.desktop_do("Notes", f"drag {line}", look_after=False)
    way, = _strokes(screen.events)
    assert out.startswith("Done in Notes: draw a line") and way[0] == spots[0] and way[-1] == spots[-1]
    assert all(p in way for p in spots) and all(x in (200, 400) or y in (100, 300) for x, y in way)  # straight from one to the next
    assert max(abs(a[0] - b[0]) + abs(a[1] - b[1]) for a, b in zip(way, way[1:])) <= 8  # small moves, as a hand makes them


def test_a_curve_is_round_and_closes_where_it_began():
    ring = [(100 + 50 * math.cos(math.radians(a)), 100 + 50 * math.sin(math.radians(a))) for a in range(0, 361, 45)]
    far = [math.dist(p, (100, 100)) for p in screenctl._stroke(ring, smooth=True)]
    assert 49 < min(far) and max(far) < 51  # eight spots are enough for a circle
    straight = [math.dist(p, (100, 100)) for p in screenctl._stroke(ring)]
    assert min(straight) < 47
    corner = screenctl._stroke([(0, 0), (100, 0), (100, 0), (100, 100)], smooth=True)  # the same spot twice
    assert (100, 0) in [(round(x), round(y)) for x, y in corner] and max(x for x, _ in corner) <= 100.01 and min(y for _, y in corner) >= -0.01
    uneven = screenctl._stroke([(0, 0), (10, 0), (200, 0), (200, 50)], smooth=True)  # no loops where spots lie close together
    assert max(x for x, _ in uneven) < 212 and min(y for _, y in uneven) > -12
    assert screenctl._stroke([(5, 5), (5, 5)]) == []


def test_strokes_as_they_are_written():
    one, two, three = screenctl.parse("curve 1 2 3 4 5 6\ndrag 1 2 3 4\ndrag 1 2, 3 4, 5 6")
    assert one == {"op": "drag", "x": 1.0, "y": 2.0, "x2": 5.0, "y2": 6.0, "via": [(3.0, 4.0)], "smooth": True}
    assert two == {"op": "drag", "x": 1.0, "y": 2.0, "x2": 3.0, "y2": 4.0} and three == {**one, "smooth": False}
    assert screenctl.parse('[{"do": "curve", "points": [[1, 2], [3, 4], [5, 6]]}]') == [one]
    assert screenctl.parse('[{"do": "drag", "x": 1, "y": 2, "x2": 3, "y2": 4}]') == [two]
    with pytest.raises(desktopctl.DesktopError, match="needs x1 y1 x2 y2"):
        screenctl.parse("curve 10 20")
    with pytest.raises(desktopctl.DesktopError, match="make several"):
        screenctl.parse("curve " + " ".join(["1 2"] * 201))


def test_a_stroke_outside_the_window_never_begins(screen):
    screenctl.capture("Notes")
    out = screenctl.desktop_do("Notes", "curve 100 100 5000 100 200 200", look_after=False)
    assert "Done before it: nothing" in out and not [e for e in screen.events if e[0] == "down"]


def test_the_button_is_let_go_when_you_stop_a_stroke(screen):
    screenctl.capture("Notes")
    real = screen.drag_to

    def drag_to(x, y):
        real(x, y)
        if len([e for e in screen.events if e[0] == "drag"]) == 5:
            screenctl.stop("you pressed Esc twice")

    screen.drag_to = drag_to
    out = screenctl.desktop_do("Notes", "curve 100 100 600 100 600 400 100 400", look_after=False)
    pointer = [e[0] for e in screen.events if e[0] in ("down", "drag", "up")]
    assert "you pressed Esc twice" in out and pointer == ["down", *["drag"] * 5, "up"]
