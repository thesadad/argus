"""The one set-up in the Mac app (firstrun.py): what macOS is asked, in which order, and when the set-up opens by itself. macOS'
answers are pretend ones: nothing here shows a question or opens System Settings."""
import threading
import time
import types

import pytest

from argus import desktopctl, ears, firstrun, island, notify, voice

from test_webapp import H, login, web  # noqa: F401  (fixture)


@pytest.fixture
def mac(isolated, monkeypatch):
    """A pretend macOS: `allows` so far, your answers (`says`, otherwise yes), and in `log` what Argus asked for or opened."""
    m = types.SimpleNamespace(allows={"accessibility": False, "screen": False, "automation": None, "files": None, "microphone": None,
                                      "notifications": None}, says={}, log=[], there=threading.Event())
    m.there.set()  # you're at the Mac

    def answer(what, how):
        m.log.append(f"{how} {what}")
        m.there.wait(5)
        if m.allows[what] is not True:
            m.allows[what] = m.says.get(f"{how} {what}", True)
        return m.allows[what]

    def asks(what):
        return lambda ask=True: answer(what, "asks") if ask and m.allows[what] is None else m.allows[what]
    monkeypatch.setattr(desktopctl, "may_prompt", lambda: True)
    # As on a real Mac: "no" as long as macOS hasn't asked. Only its number tells that from your own no.
    monkeypatch.setattr(desktopctl, "_automation", lambda ask=True: bool(asks("automation")(ask)))
    monkeypatch.setattr(desktopctl, "_macax", lambda: types.SimpleNamespace(
        automation_allowed=lambda app: {True: 0, False: -1743, None: -1744}[m.allows["automation"]]))
    monkeypatch.setattr(desktopctl, "_files", asks("files"))
    monkeypatch.setattr(notify, "allowed", lambda ask=False: asks("notifications")(ask))
    monkeypatch.setattr(ears, "ask", asks("microphone"))
    monkeypatch.setattr(ears, "allowed", lambda: {True: "yes", False: "no", None: "ask"}[m.allows["microphone"]])
    monkeypatch.setattr(desktopctl, "mac_permissions", lambda ask=(): {k: m.allows[k] for k in ("accessibility", "screen")})
    monkeypatch.setattr(desktopctl, "may_see_apps", lambda: bool(m.allows["screen"]))
    monkeypatch.setattr(desktopctl, "open_privacy_pane", lambda what: answer(what, "opens"))
    monkeypatch.setattr(island, "window", lambda what, *a: m.log.append(what))
    monkeypatch.setattr(firstrun, "_WALK", {"thread": None, "now": "", "switch": False, "seen": 0.0})
    monkeypatch.setattr(firstrun, "time", types.SimpleNamespace(time=time.time, sleep=lambda s: time.sleep(0.005)))
    return m


def until(what, secs=5):
    end = time.time() + secs
    while not what() and time.time() < end:
        time.sleep(0.005)
    return what()


def test_everything_in_one_go(mac):
    mac.there.clear()
    assert firstrun.do("allow")["now"]  # the page sees at once that it has begun …
    assert until(lambda: firstrun.state()["now"] == "microphone") and not firstrun.state()["switch"]  # … and what macOS is asking
    mac.there.set()
    assert until(lambda: not firstrun._WALK["thread"])
    assert mac.log == ["asks microphone", "asks notifications", "asks files", "asks automation",  # macOS' own questions first …
                       "opens accessibility", "opens screen", "open_main"]  # … then the switches, and Argus comes back to the front
    d = firstrun.state()
    assert all(d["access"].values()) and d["now"] == "" and d["switch"] is False
    on = desktopctl.settings()
    assert on["enabled"] and on["screen"] and on["set_up"] and not on["ask_each_step"]
    mac.log.clear()
    firstrun.do("allow")
    assert until(lambda: not firstrun._WALK["thread"]) and mac.log == ["open_main"]  # nothing is asked twice


def test_a_no_leads_to_its_switch(mac):
    """macOS asks only once. After a "Don't Allow", the switch in System Settings is the only way."""
    mac.says["asks automation"] = False
    mac.allows["microphone"] = False  # from an earlier time
    firstrun.do("allow")
    assert until(lambda: not firstrun._WALK["thread"])
    assert mac.log == ["asks notifications", "asks files", "asks automation", "opens automation",
                       "opens accessibility", "opens screen", "opens microphone", "open_main"]
    assert all(mac.allows.values())


def test_it_waits_for_you_and_ends_with_the_page(mac):
    mac.says["opens accessibility"] = False  # you haven't turned it on yet
    firstrun.do("allow")
    assert until(lambda: firstrun._WALK["switch"]) and firstrun.state()["now"] == "accessibility"
    time.sleep(0.05)
    assert "opens screen" not in mac.log
    mac.allows["accessibility"] = True  # now you have
    assert until(lambda: not firstrun._WALK["thread"]) and mac.log[-2:] == ["opens screen", "open_main"]

    for end in (lambda: firstrun.do("later"), lambda: firstrun._WALK.update(seen=time.time() - 60)):  # the x, or the window is gone
        mac.allows.update(screen=False)
        mac.says["opens screen"] = False
        mac.log.clear()
        firstrun.do("allow")
        assert until(lambda: firstrun._WALK["switch"])
        end()
        assert until(lambda: not firstrun._WALK["thread"]) and mac.log == ["opens screen"]


def test_what_macos_allows(mac, monkeypatch):
    assert firstrun.access() == {"accessibility": False, "screen": False, "automation": None, "files": None, "microphone": None, "notifications": None}
    mac.allows.update(microphone=False, automation=True)
    assert firstrun.access()["microphone"] is False and firstrun.access()["automation"] is True
    # A running program hears "no" about the screen until it starts again; the programs it starts hear the truth.
    monkeypatch.setattr(desktopctl, "may_see_apps", lambda: True)
    assert firstrun.access()["screen"] is True


def test_when_it_opens_by_itself(mac, monkeypatch):
    monkeypatch.setattr(firstrun.sys, "platform", "darwin")
    assert firstrun.wanted(False) == ""  # in a browser there's nothing to allow
    assert firstrun.wanted(True) == "first"
    firstrun.do("later")
    assert firstrun.wanted(True) == "later"  # a card on the welcome page, no more
    assert firstrun.do("voice")["step"] == "voice"  # macOS may close Argus in between: it goes on from there
    firstrun.do("done")
    assert firstrun.wanted(True) == "" and firstrun.state()["step"] == ""
    monkeypatch.setattr(firstrun.sys, "platform", "win32")
    assert firstrun.wanted(True) == ""


def test_without_questions_nothing_is_asked(isolated, monkeypatch):
    """Tests and headless runs never make macOS ask."""
    monkeypatch.setattr(firstrun, "access", lambda: {})
    monkeypatch.setattr(firstrun, "_ask", lambda what: pytest.fail(f"asked for {what}"))
    monkeypatch.setattr(firstrun, "_WALK", {"thread": None, "now": "", "switch": False, "seen": 0.0})
    firstrun.do("allow")
    assert firstrun._WALK["thread"] is None and firstrun.state()["now"] == ""
    firstrun.do("ask:screen")
    with pytest.raises(ValueError):
        firstrun.do("ask:camera")


def test_the_page(web, mac, monkeypatch):  # noqa: F811
    from argus.webapp import server

    assert web.get("/api/setup").status_code == 401 and web.get("/api/voice/lesson").status_code == 401
    login(web)
    item = {}
    monkeypatch.setitem(server.PENDING, "q1", item)  # a question in the chat that waits for the same thing
    assert web.get("/api/setup").json()["access"]["screen"] is False
    assert web.post("/api/setup", json={"do": "allow"}).status_code == 403  # another site's page can't start it
    mac.there.clear()
    assert web.post("/api/setup", json={"do": "allow"}, headers=H).json()["now"]
    mac.there.set()
    assert until(lambda: not firstrun._WALK["thread"]) and item == {"set_up": True}
    assert web.post("/api/setup", json={"do": "nonsense"}, headers=H).status_code == 400
    monkeypatch.setattr(ears, "lesson", lambda what="": {"did": what})
    assert web.get("/api/voice/lesson").json() == {"did": ""}
    assert web.post("/api/voice/lesson", json={"do": "start"}, headers=H).json() == {"did": "start"}
    assert web.post("/api/voice/lesson", json={"do": "start"}).status_code == 403

    def cant(what=""):
        raise voice.VoiceError("only in the Mac app")
    monkeypatch.setattr(ears, "lesson", cant)
    assert "only in the Mac app" in web.post("/api/voice/lesson", json={"do": "start"}, headers=H).json()["error"]
    monkeypatch.setattr(server, "_mine", lambda request: "guest")  # somebody you invited
    for path in ("/api/setup", "/api/voice/lesson"):
        assert web.get(path).status_code == 403 and web.post(path, json={"do": "allow"}, headers=H).status_code == 403
