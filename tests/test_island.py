"""The pill at the top of the screen (island.py, island_mac.py and its page): what it shows and when, its questions, its place
at the notch, and Argus' logo in it. No window opens here."""
import re
import sys
import time
from pathlib import Path

import pytest

from argus import ears, island, overlay, voice

from test_webapp import H, login, web  # noqa: F401

STATIC = Path(island.__file__).parent / "webapp" / "static"


class Window:
    """Stands in for the pill's window: notes what it's told."""

    def __init__(self):
        self.told, self.pointed_at = [], False

    def __getattr__(self, what):
        def tell(*args):
            self.told.append((what, *args))
        return tell

    def over(self):
        return self.pointed_at


@pytest.fixture
def pill(monkeypatch):
    w = Window()
    monkeypatch.setattr(island, "WINDOW", w)
    monkeypatch.setattr(island, "S", {**island.S, "on": False, "phase": "idle", "words": "", "speaking": False, "work": None, "asks": []})
    monkeypatch.setattr(island, "_EVENTS", [])
    monkeypatch.setattr(island, "_SEEN", {"at": 0.0, "job": 0})
    monkeypatch.setattr(island, "_in_front", lambda: False)
    w.said, w.did = [], []
    monkeypatch.setattr(ears, "say", lambda text, listen=0, question=False, update=False: w.said.append((text, listen, question, update)))
    for name in ("hush", "forget", "settled"):
        monkeypatch.setattr(ears, name, lambda name=name: w.did.append(name))
    monkeypatch.setattr(ears, "busy", lambda on: w.did.append(("busy", on)))
    overlay.clear()
    overlay.end(overlay.JOB["chat"])
    monkeypatch.setitem(island.S, "work", None)
    w.told.clear()
    yield w
    overlay.clear()
    overlay.end(overlay.JOB["chat"])


# --------------------------------------------------------------------------- the logo

def _shapes(svg):
    """Every shape with what says how it looks, in order."""
    out = []
    for tag, attrs in re.findall(r"<(path|rect|ellipse)\s([^>]*?)/?>", svg):
        out.append((tag, dict(re.findall(r'([\w-]+)="([^"]*)"', attrs))))
    return out


def test_the_logo_is_the_one_you_know():
    """owl.js draws what favicon.svg shows, not something like it: same shapes, colors and movements."""
    icon, page = (STATIC / "favicon.svg").read_text(), (STATIC / "owl.js").read_text()
    made = []
    for tag, attrs in re.findall(r'make\("(path|rect|ellipse)", \{([^}]*)\}', page):
        found = {k: str(v).strip('"') for k, v in re.findall(r'"?([\w-]+)"?: ("[^"]*"|[\d.]+)', attrs)}
        xs = re.search(r"\[(\d+), (\d+)\]\.map\(\(cx\) => make\(\"" + tag + r'", \{' + re.escape(attrs), page)
        made += [(tag, {"cx": x, **found}) for x in (xs.groups() if xs else [])] or [(tag, found)]
    made = [m for m in made if m[1].get("fill") != "#d98a06"]  # the lower half of the beak, only seen while it speaks
    same = {"path": ("d", "stroke", "fill", "stroke-width", "stroke-linecap"), "rect": ("x", "y", "width", "height", "rx", "fill"),
            "ellipse": ("cx", "cy", "rx", "ry", "fill")}

    def look(shapes):
        return [(t, *(a.get(k, "none" if k in ("stroke", "fill") else "") for k in same[t])) for t, a in shapes]

    theirs, ours = look(_shapes(icon)), look(made)
    assert len(theirs) == 7 and [s for s in ours if s in theirs] == theirs and len(ours) == 7
    times = {m.group(1) for m in re.finditer(r'dur="([\d.]+)s"', icon)}
    assert times == {"2.8", "4.2", "6"} and all(f"t % {x}" in page for x in times)  # floats, blinks, looks around
    blink = re.search(r'keyTimes="([^"]+)" dur="4.2s"', icon).group(1)
    assert [float(x) for x in blink.split(";")] == [0, 0.9, 0.94, 0.98, 1] and "[0, 0.9, 0.94, 0.98, 1], [1, 1, 0, 1, 1]" in page


def test_every_page_with_the_pill_uses_that_logo():
    html = (STATIC / "island.html").read_text()
    assert "/static/owl.js" in html and '<div id="owl"></div>' in html  # nothing else is drawn in its place
    assert not re.search(r"<script(?![^>]*src=)|<style|style=|onclick=", html)  # the page's rules allow no inline code


# --------------------------------------------------------------------------- what it shows

def test_the_page_hears_of_a_change_at_once_and_of_each_event_once(pill):
    v = island.wait(-1, timeout=0)["v"]
    island.put(words="draw a")
    got = island.wait(v, timeout=5)
    assert got["words"] == "draw a" and got["v"] > v and got["events"] == []
    island.put(words="draw a")  # nothing new
    assert island.S["v"] == got["v"]
    island.event("request", text="draw a fox")
    one = island.wait(got["v"], timeout=5)["events"]
    assert [e["text"] for e in one] == ["draw a fox"]
    assert island.wait(-1, 0, 0)["events"] == one  # until the page says it has dealt with it: none gets lost
    assert island.wait(-1, one[0]["id"], 0)["events"] == []
    island.event("stop")
    island._EVENTS[0]["at"] -= 61  # the page was gone for a minute: an old "stop" must not stop something new
    assert island.wait(-1, 0, 0)["events"] == []
    assert island.connected()


def test_a_job_in_your_apps_brings_it_out_once(pill, monkeypatch):
    monkeypatch.setattr(overlay, "settings", lambda: {"overlay": True})
    overlay.begin("chat1", "TextEdit", wish="Add eggs to my list")
    overlay.action(10, 10, "Typing “eggs”", kind="type", app="TextEdit")
    work = island.S["work"]
    assert work["on"] and work["wish"] == "Add eggs to my list" and work["app"] == "TextEdit" and work["chat"] == "chat1"
    assert work["steps"][-1]["text"].startswith("Typing") and pill.told.count(("show",)) == 1  # you may have closed it
    overlay.end("another chat")  # that one has nothing to say about it
    assert island.S["work"]["on"] is True
    overlay.end("chat1", "Added eggs.")
    assert island.S["work"]["on"] is False and island.S["work"]["here"] is False and island.S["work"]["news"]["text"] == "Added eggs."
    monkeypatch.setattr(island, "_in_front", lambda: True)
    overlay.begin("chat1", "TextEdit")
    overlay.end("chat1")
    assert island.S["work"]["here"] is True  # you're looking at the chat: the end needs no second place


def test_it_stays_away_when_you_dont_want_to_see_the_work(pill, monkeypatch):
    monkeypatch.setattr(overlay, "settings", lambda: {"overlay": False})
    overlay.begin("chat1", "TextEdit")
    assert island.S["work"] is None and pill.told == []
    overlay.end("chat1")
    overlay.begin("chat2", "TextEdit", via="voice")  # you asked it by voice: this is its only place
    assert island.S["work"]["via"] == "voice" and ("show",) in pill.told


def test_questions_come_one_after_the_other(pill):
    for n in ("a", "b"):
        island.ask({"id": n, "what": f"question {n}"})
    island.ask({"id": "a", "what": "question a, once more"})
    assert [q["id"] for q in island.S["asks"]] == ["b", "a"] and pill.told.count(("show",)) == 3
    island.answered("a")  # somewhere else, and not the one you're being asked
    assert pill.did == []
    island.answered("b")
    assert pill.did == ["settled"] and island.S["asks"] == []  # it stops listening for an answer


def test_what_the_page_may_ask_for(pill, monkeypatch):
    island.do({"do": "say", "text": "I'm on it.", "update": True})
    island.do({"do": "say", "text": "Shall I?", "listen": 99, "question": True})
    monkeypatch.setattr(voice, "settings", lambda: {**voice.DEFAULTS, "updates": False})
    island.do({"do": "say", "text": "Still working on it.", "update": True})  # you switched that off
    assert pill.said == [("I'm on it.", 0.0, False, True), ("Shall I?", 30.0, True, False)]
    island.do({"do": "size", "width": 300, "height": 52})
    island.do({"do": "busy", "on": True})
    island.do({"do": "open", "conversation_id": "c1"})
    assert pill.told == [("size", 300.0, 52.0), ("open_main", "c1")] and pill.did == [("busy", True)]
    assert island.do({"do": "anything else"}) == {}


def test_it_goes_only_when_nothing_is_left_to_see(pill):
    pill.pointed_at = True
    assert island.do({"do": "close", "soft": True}) == {"over": True} and pill.did == []  # you may be reading it
    assert island.do({"do": "close"}) == {} and pill.did == ["hush", "forget"]  # you pressed the x
    for busy in ({"phase": "listening"}, {"speaking": True}, {"asks": [{"id": "a"}]}):
        before = {k: island.S[k] for k in busy}
        island.put(**busy)
        assert island.do({"do": "gone"}) == {"stay": True}
        island.put(**before)
    assert island.do({"do": "gone", "busy": True}) == {"stay": True} and ("hide",) not in pill.told
    assert island.do({"do": "gone"}) == {} and pill.told[-1] == ("hide",)


def test_it_says_once_that_argus_stays_when_you_close_the_window(pill):
    island.goodbye()
    island.goodbye()
    assert [e["what"] for e in island._EVENTS] == ["note"] and "still here" in island._EVENTS[0]["text"]


def test_a_window_that_broke_doesnt_stop_the_voice(monkeypatch, pill):
    class Broken:
        def show(self):
            raise RuntimeError("no window")
    monkeypatch.setattr(island, "WINDOW", Broken())
    island.ask({"id": "a"})
    assert island.S["asks"] == [{"id": "a"}] and island.window("show") is None


# --------------------------------------------------------------------------- its place

def test_it_grows_out_of_the_notch():
    from argus import island_mac as m

    screen = (0, 0, 1470, 956)
    notch = m.notch_of(32, (0, 645.5), (824.5, 645.5))
    assert notch == (179, 32) and m.notch_of(0, (0, 1), (2, 1)) == m.notch_of(32, None, (2, 1)) == (0, 0)
    x, y, w, h = m.place_for(screen, 923, notch, 735)
    assert (x + w / 2, y + h) == (735, 956)  # in its middle, right up to the edge
    x, y, w, h = m.place_for((1470, -100, 1920, 1080), 955, (0, 0))  # a display without one
    assert (x + w / 2, y + h) == (1470 + 960, 955 - m.GAP)


def test_displays_beside_and_above_each_other():
    from argus import island_mac as m

    first, right, above = ((0, 0), (1470, 956)), ((1470, -124), (1920, 1080)), ((0, 956), (1280, 720))
    boxes = [m.from_top(f, first) for f in (first, right, above)]
    assert boxes == [[0, 0, 1470, 956], [1470, 0, 1920, 1080], [0, -720, 1280, 720]]
    assert [m.which(boxes, *p) for p in ((5, 5), (1470, 1000), (100, -3), (-1, 5), (1400, -5))] == [0, 1, 2, None, None]


# --------------------------------------------------------------------------- the server's side

def test_its_page_is_public_and_what_it_shows_is_yours(web, pill):  # noqa: F811
    for path in ("/island", "/static/island.js", "/static/islandview.js", "/static/island.css", "/static/owl.js", "/static/asks.js"):
        assert web.get(path).status_code == 200, path
    assert web.get("/api/island").status_code == 401 and web.get("/api/app-icon?name=Finder").status_code == 401
    assert web.post("/api/island", json={"do": "show"}, headers=H).status_code == 401 and pill.told == []
    login(web)
    assert web.get("/api/island").json()["phase"] == "idle"
    assert web.post("/api/island", json={"do": "show"}, headers=H).json() == {"ok": True} and pill.told == [("show",)]
    assert web.post("/api/island", json={"do": "show"}).status_code == 403  # another site's page can't
    assert web.post("/api/island", json={"do": "say", "listen": "soon"}, headers=H).status_code == 400


def test_icons_of_your_apps(web, pill, monkeypatch):  # noqa: F811
    login(web)
    if sys.platform != "darwin":  # the pill is in the Mac app only
        assert island.icon("Paint") == b"" and web.get("/api/app-icon?name=Paint").status_code == 404
        return
    monkeypatch.setattr(island, "_ICONS", {"Paint": b"\x89PNG", "Nothing": b""})
    r = web.get("/api/app-icon?name=Paint")
    assert r.content == b"\x89PNG" and r.headers["content-type"] == "image/png"
    assert web.get("/api/app-icon?name=Nothing").status_code == 404


def test_stop_ends_the_work_in_your_apps_wherever_you_asked(web, pill, monkeypatch):  # noqa: F811
    from argus import screenctl

    login(web)
    why = []
    monkeypatch.setattr(screenctl, "stop", why.append)
    in_apps, chatting = (type("A", (), {"in_apps": x})() for x in (True, False))
    monkeypatch.setattr(web.server, "RUNS", {"one": {"stop": False, "agent": in_apps}, "two": {"stop": False, "agent": chatting}})
    assert web.post("/api/stop", json={"apps": True}, headers=H).status_code == 200
    runs = web.server.RUNS
    assert runs["one"]["stop"] is True and runs["two"]["stop"] is False and why == ["you pressed Stop"]
    web.post("/api/stop", json={"conversation_id": "two"}, headers=H)
    assert runs["two"]["stop"] is True and len(why) == 1
    assert time.time() - island._SEEN["at"] >= 0


def test_closing_the_window_keeps_argus_listening_and_says_so(monkeypatch):
    from types import SimpleNamespace

    from argus import companion, voice

    hidden, said = [], []
    comp = object.__new__(companion.Companion)
    comp.quitting, comp.main = False, SimpleNamespace(hide=lambda: hidden.append(1))
    monkeypatch.setattr(island, "goodbye", lambda: said.append(1))
    monkeypatch.setattr(voice, "settings", lambda: {"wake": True})
    monkeypatch.setitem(island.S, "on", False)
    monkeypatch.setitem(island.S, "problem", "")
    assert comp._closing() is True and not hidden  # it isn't listening: closing the window ends Argus, as always
    monkeypatch.setitem(island.S, "on", True)
    assert comp._closing() is False and hidden == [1] and said == [1]
    comp.quitting = True  # ⌘Q
    assert comp._closing() is True and hidden == [1]
    comp.quitting = False
    monkeypatch.setitem(island.S, "on", False)
    monkeypatch.setitem(island.S, "problem", "The microphone is busy.")  # wanted, and it will try again
    assert comp._closing() is False
    monkeypatch.setattr(voice, "settings", lambda: {"wake": False})
    assert comp._closing() is True


def test_going_on_without_hey_argus_can_be_switched_off(isolated, monkeypatch):
    got = []
    monkeypatch.setattr(ears, "say", lambda text, listen, *a: got.append(listen))
    for on in (True, False):
        voice.save_settings({"follow": on})
        island.do({"do": "say", "text": "Done.", "listen": 8, "follow": True})
        island.do({"do": "say", "text": "Which one?", "listen": 9})
    assert got == [8, 9, 0, 9]
