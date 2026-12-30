"""The bar and the on-screen overlay (overlay.py, companion.py, overlay_win.py): marks, following along, settings,
the bar's chat modes and the routes. No windows open in tests."""

import json
import threading
import time

import pytest

from argus import desktopctl, overlay, screenctl, security, skills, team

from test_outcomes import FakeDesk  # noqa: F401
from test_screenctl import FakeScreen, pic
from test_webapp import H, login, web  # noqa: F401


@pytest.fixture
def screen(monkeypatch):
    desk = FakeDesk()
    monkeypatch.setattr(desktopctl, "backend", lambda: desk)
    fake = FakeScreen()
    fake.down = False
    fake.button_down = lambda: fake.down
    monkeypatch.setattr(screenctl, "_PLATFORM", fake)
    monkeypatch.setattr(screenctl, "_awake", lambda: None)
    screenctl._SHOTS.clear()
    screenctl.reset()
    overlay.clear()
    overlay.working(False)
    desktopctl.save_settings({"enabled": True, "screen": True, "pointer_speed": "instant"})
    return fake


def test_show_puts_marks_on_screen_coordinates(screen):
    screenctl.desktop_look("Notes")
    x, y = pic(300, 150)
    out = overlay.desktop_show("Notes", f'point {x:g} {y:g} Click "New Note"\ncircle {x:g} {y:g} 64 here\n'
                                        f"arrow 0 0 {x:g} {y:g} drag\ncaption Step 1 of 3")
    assert out.startswith("Showing on screen over Notes") and "No overlay window" in out  # nobody is drawing yet
    marks = overlay.snapshot()["marks"]
    assert [m["kind"] for m in marks] == ["point", "circle", "arrow", "caption"]
    assert (marks[0]["x"], marks[0]["y"], marks[0]["text"]) == (300, 150, 'Click "New Note"')
    assert marks[1]["r"] == 40  # 64 picture pixels at 1280 for 800 points
    assert (marks[2]["x"], marks[2]["y"]) == (100, 50)  # the picture's corner is the window's corner
    assert screen.events == []  # nothing was clicked or typed
    assert overlay.desktop_show("Notes", "clear").startswith("Cleared") and overlay.snapshot()["marks"] == []


def test_show_needs_a_look_first_and_refuses_bad_marks(screen):
    assert "look" in overlay.desktop_show("Notes", "point 10 10 x").lower()
    screenctl.desktop_look("Notes")
    assert "outside" in overlay.desktop_show("Notes", "point 5000 10 x")
    assert "can't read" in overlay.desktop_show("Notes", "wiggle 1 2")
    desktopctl.save_settings({"screen": False})
    assert "off" in overlay.desktop_show("Notes", "point 10 10 x")


def test_long_poll_wakes_on_change(screen):
    v = overlay.snapshot()["v"]
    got = {}
    t = threading.Thread(target=lambda: got.update(overlay.wait(v, 5)))
    t.start()
    time.sleep(0.1)
    overlay.note("hello")
    t.join(2)
    assert got["note"] == "hello" and got["v"] > v and overlay.connected()
    t0 = time.time()
    overlay.wait(overlay.snapshot()["v"], 0.2)
    assert time.time() - t0 >= 0.19  # nothing changed: it waits


def test_clicking_the_pointer_counts_as_done(screen):
    screenctl.desktop_look("Notes")
    x, y = pic(300, 150)
    overlay.desktop_show("Notes", f"point {x:g} {y:g} Click it")
    before = overlay.snapshot()["followed"]
    screen.pos = (700.0, 400.0)  # a click somewhere else doesn't count
    screen.down = True
    time.sleep(0.1)
    screen.down = False
    time.sleep(0.1)
    assert overlay.snapshot()["followed"] == before
    screen.pos = (310.0, 156.0)  # on the pointer
    screen.down = True
    for _ in range(50):
        if overlay.snapshot()["followed"] > before:
            break
        time.sleep(0.02)
    screen.down = False
    st = overlay.snapshot()
    assert st["followed"] == before + 1 and st["marks"] == []


def test_actions_show_where_argus_clicks_and_the_bar_steps_aside(screen):
    screenctl.capture("Notes")
    seen = []
    orig = overlay.action
    overlay.action = lambda x, y, c, *a, **k: (seen.append((x, y, c, overlay.S["acting"])), orig(x, y, c, *a, **k))[1]
    try:
        x, y = pic(300, 150)
        screenctl.desktop_do("Notes", f"click {x:g} {y:g}\ntype hi", look_after=False)
    finally:
        overlay.action = orig
    assert seen[0][:3] == (300, 150, "Clicking “New Note”") and seen[0][3] == "Notes"
    assert seen[1][2] == "Typing “hi”"
    assert overlay.snapshot()["acting"] == ""  # done: the bar comes back
    screenctl.stop("you pressed Esc twice")
    assert overlay.snapshot()["note"] == "Stopped: you pressed Esc twice"


def _until(what, seconds=2.0):
    end = time.time() + seconds
    while time.time() < end and not what():
        time.sleep(0.01)
    return what()


def test_quick_steps_are_all_drawn_not_only_the_last_one(screen):
    for n in range(12):
        overlay.action(10.0 * n, 20.0, f"Step {n}", app="Notes", keys="cmd+s" if n == 11 else "")
    acts = overlay.snapshot()["acts"]
    assert [a["caption"] for a in acts] == [f"Step {n}" for n in range(12 - overlay.ACTS, 12)]
    assert len({a["id"] for a in acts}) == overlay.ACTS and len(acts[-1]["keys"]) == 2
    assert [s["text"] for s in overlay.job()["steps"]] == [f"Step {n}" for n in range(12 - overlay.STEPS, 12)]


def test_the_frame_stays_with_the_window_while_argus_works_in_it(screen, monkeypatch):
    at, middles = [[100.0, 50.0, 800.0, 400.0]], []
    monkeypatch.setattr(screen, "in_sight", lambda app: at[0] if app == "Notes" else None, raising=False)
    monkeypatch.setattr(overlay, "DISPLAY", [lambda x, y: middles.append((x, y)), lambda x, y: 1 / 0])  # one that breaks changes nothing
    overlay.begin("c1", "Notes", "chat")
    time.sleep(0.05)
    assert overlay.S["frames"] is None  # nobody is drawing: no need to know
    overlay.S["seen"] = time.time()
    overlay.begin("c1", "Notes")
    assert _until(lambda: overlay.snapshot()["frame"] == at[0]) and middles == [(500.0, 250.0)]
    at[0] = [120.0, 60.0, 800.0, 400.0]  # you move it
    assert _until(lambda: overlay.snapshot()["frame"] == at[0], 0.5) and middles[-1] == (520.0, 260.0)
    at[0] = None  # another window covers it
    assert _until(lambda: overlay.snapshot()["frame"] is None)
    at[0] = [120.0, 60.0, 800.0, 400.0]
    assert _until(lambda: overlay.snapshot()["frame"] == at[0])
    overlay.end("c1", "Done.")
    assert _until(lambda: overlay.S["frames"] is None) and overlay.snapshot()["frame"] is None


def test_each_chat_has_its_own_job_and_ends_only_that(screen, monkeypatch):
    told = []
    monkeypatch.setattr(overlay, "FEED", [lambda job: told.append(job["on"]), lambda job: 1 / 0])
    overlay.begin("c1", "Notes", "voice", "  add\n eggs  " + "x" * 400)
    first = overlay.job()
    assert first["on"] and first["via"] == "voice" and first["wish"].startswith("add eggs x") and len(first["wish"]) == 300
    overlay.action(None, None, "Typing", "type", app="Notes")
    overlay.begin("c1", "Postbox")
    assert overlay.job()["id"] == first["id"] and overlay.job()["wish"] == first["wish"] and overlay.job()["app"] == "Postbox"
    overlay.news("Half way")
    assert overlay.job()["news"]["text"] == "Half way"
    overlay.end("c2", "not this one")
    assert overlay.job()["on"]
    overlay.begin("c2", "Notes")  # another chat goes to work
    assert overlay.job()["id"] != first["id"] and overlay.job()["steps"] == [] and overlay.job()["wish"] == ""
    overlay.end("c2", "It didn't work.", bad=True)
    assert not overlay.job()["on"] and overlay.job()["news"] is None  # nothing was done, so there's nothing to say here
    overlay.news("too late")
    assert overlay.job()["news"] is None and told[-1] is False


def test_a_job_nobody_ends_is_over_after_a_while(screen):
    overlay.action(1.0, 1.0, "Clicking", app="Notes")  # by Claude Code, say: no chat of Argus' own
    first = overlay.job()["id"]
    overlay.action(1.0, 1.0, "Clicking", app="Notes")
    assert overlay.job()["id"] == first and overlay._at_work()
    overlay.JOB["at"] -= overlay.ALONE + 1
    assert not overlay._at_work()
    overlay.action(1.0, 1.0, "Clicking", app="Notes")
    assert overlay.job()["id"] != first and len(overlay.job()["steps"]) == 1


def test_a_long_text_is_one_step_that_counts_up(screen):
    overlay.begin("c1", "Notes")
    for n in (5, 20, 60):
        overlay.writing("Notes", n, code=True)
    assert [(s["kind"], s["text"]) for s in overlay.job()["steps"]] == [("write", "Writing code · 60 lines")]
    overlay.looking("Notes")
    overlay.writing("Notes", 3)
    assert [s["text"] for s in overlay.job()["steps"]] == ["Writing code · 60 lines", "Looking at Notes", "Writing · 3 lines"]


def test_an_app_argus_leaves_alone_is_never_shown_as_being_worked_in(screen):
    overlay.looking("Terminal")
    overlay.writing("Terminal", 40)
    assert not overlay.job()["on"] and overlay.snapshot()["acts"] == []
    call = {"type": "tool_call", "name": "desktop_look", "args": json.dumps({"app": "Terminal"})}
    list(overlay.follow(iter([call]), "c1"))
    assert overlay.job()["app"] == ""
    prompt = overlay.bar_prompt("do", "Terminal")
    assert "leave that app alone" in prompt and "desktop_look" not in prompt
    assert "said this to Argus" in overlay.bar_prompt("do", "Terminal", aloud=True)
    thorough = overlay.bar_prompt("do", "Preview", aloud=True, deep=True)
    assert "deep_search" in thorough and "complete answer" in thorough and "one to three" not in thorough
    out_loud = overlay.bar_prompt("do", "Preview", aloud=True)
    assert "desktop_look('Preview')" in out_loud and "leave that app alone and use what fits" in out_loud


def test_what_a_chat_does_in_your_apps_is_told_until_its_answer(screen):
    def do(app, name="desktop_do"):
        return {"type": "tool_call", "name": name, "args": json.dumps({"app": app})}

    events = iter([{"type": "text", "text": "I'll open the note."}, do("Notes"), {"type": "text", "text": "Now the list.", "say": True},
                   do("Notes"), {"type": "tool_call", "name": "desktop_apps", "args": "{}"}, {"type": "text", "text": "Added."}, {"type": "text", "text": " Anything else?"}])
    said = []
    for ev in overlay.follow(events, "c1", "voice", "add eggs"):
        said.append((ev["type"], (overlay.job()["news"] or {}).get("text"), overlay.job()["on"]))
        if ev["type"] == "tool_call" and ev["name"] == "desktop_do":
            overlay.action(None, None, "Typing", "type", app="Notes")
    assert said[0] == ("text", None, False) and said[1] == ("tool_call", "I'll open the note.", True) and said[2][1] == "Now the list."
    end = overlay.job()
    assert not end["on"] and end["news"]["text"] == "Added. Anything else?" and not end["news"]["bad"] and end["via"] == "voice"
    list(overlay.follow(iter([do("Notes"), {"type": "error", "text": "The model didn't answer."}]), "c2"))
    assert not overlay.job()["on"]
    with pytest.raises(ValueError):  # it breaks: the job doesn't stay open
        def broken():
            yield do("Notes")
            raise ValueError("no more")
        list(overlay.follow(broken(), "c3"))
    assert not overlay.job()["on"]


def test_drawings_of_the_helper_process_reach_the_app(screen, monkeypatch):
    sent = []
    monkeypatch.setattr(overlay, "RELAY", lambda what, args: sent.append((what, args)) or True)
    overlay.action(1.0, 2.0, "Clicking", "click", "", "Notes", True)
    overlay.writing("Notes", 12, True)
    overlay.looking("Notes")
    overlay.note("hello")
    overlay.acting("Notes")
    assert [w for w, _ in sent] == ["action", "writing", "looking", "note", "acting"] and overlay.snapshot()["acts"] == []
    assert overlay.connected()  # the app has a window open
    monkeypatch.setattr(overlay, "RELAY", None)
    for what, args in sent:
        assert what in overlay.DRAWS
        overlay.receive(what, json.loads(json.dumps(args)))
    assert [s["kind"] for s in overlay.job()["steps"]] == ["click", "write", "look"] and overlay.snapshot()["acting"] == "Notes"
    overlay.receive("save_settings", [{"overlay": False}])  # only what draws
    assert overlay.settings()["overlay"] is True

    def gone(what, args):
        raise OSError("the app is closed")
    monkeypatch.setattr(overlay, "RELAY", gone)
    overlay.action(1.0, 2.0, "Clicking")  # a drawing that doesn't arrive never stops the step


def test_the_app_comes_to_the_front_once_for_what_you_asked(screen, monkeypatch):
    shown = []
    monkeypatch.setattr(screen, "show", lambda app: shown.append(app), raising=False)
    monkeypatch.setitem(screenctl.STATE, "shown", "")
    screenctl.in_view("Notes")
    screenctl.in_view("Notes")  # you went elsewhere meanwhile: that's where you want to be
    screenctl.in_view("Postbox")
    assert shown == ["Notes", "Postbox"]
    overlay.JOB["via"] = "agent"  # nobody is waiting for this one
    screenctl.in_view("Notes")
    overlay.JOB["via"] = ""
    overlay.save_settings({"overlay": False})
    screenctl.in_view("Postbox")
    assert shown == ["Notes", "Postbox"]


def test_keys_are_named_as_they_are_printed_on_the_keyboard(monkeypatch):
    monkeypatch.setattr(screenctl.sys, "platform", "darwin")
    assert overlay.caps("cmd+shift+s") == ["⌘", "⇧", "S"] and overlay.caps("numpad1") == ["1"] and overlay.caps("cmd++") == ["⌘", "+"]
    assert overlay.caps("") == [] and overlay.caps("return") == ["↩"] and overlay.caps("f5") == ["f5"]
    monkeypatch.setattr(screenctl.sys, "platform", "win32")
    assert overlay.caps("ctrl+s") == ["Ctrl", "S"]


def test_hotkeys():
    assert overlay.parse_hotkey("Command+Shift+Space", "darwin") == (["cmd", "shift"], "space")
    assert overlay.parse_hotkey("off", "darwin") is None
    for bad, plat in [("alt+space", "darwin"), ("shift+a", "win32"), ("cmd+a", "win32"), ("ctrl+enter", "win32")]:
        with pytest.raises(desktopctl.DesktopError):
            overlay.parse_hotkey(bad, plat)


def test_hotkey_and_overlay_settings_and_hooks(isolated, monkeypatch):
    calls = []
    monkeypatch.setattr(overlay, "HOOKS", [lambda: calls.append(1)])
    s = desktopctl.status()
    assert s["overlay"] is True and s["hotkey"] == overlay.DEFAULT_HOTKEY.get(screenctl.sys.platform, "off")
    desktopctl.save_settings({"hotkey": "ctrl+alt+k", "overlay": False})
    assert desktopctl.status()["hotkey"] == "ctrl+alt+k" and desktopctl.status()["overlay"] is False and calls
    with pytest.raises(desktopctl.DesktopError):
        desktopctl.save_settings({"hotkey": "alt+shift+space"} if screenctl.sys.platform == "darwin" else {"hotkey": "shift+x"})


def test_show_me_is_hidden_from_team_agents_and_safe():
    assert "desktop_show" in team.HIDDEN_TOOLS and security.TOOL_RISK["desktop_show"] == "read"


def test_windows_overlay_picture():
    from argus import overlay_win

    now = time.time()
    st = {"now": now, "working": True, "acting": "", "note": "",
          "marks": [{"kind": "point", "x": 200, "y": 120, "text": "Click Export", "until": now + 60},
                    {"kind": "circle", "x": 500, "y": 300, "r": 50, "text": "", "until": now + 60},
                    {"kind": "arrow", "x": 50, "y": 350, "x2": 300, "y2": 350, "text": "", "until": now + 60},
                    {"kind": "point", "x": 600, "y": 100, "text": "gone", "until": now - 1}],
          "action": {"x": 700, "y": 380, "caption": "Clicking", "until": now + 1}}
    im = overlay_win.render(st, (800, 400))
    assert im.mode == "RGBA" and im.size == (800, 400)
    assert im.getpixel((200, 120))[3] == 255  # the pointer's dot
    assert im.getpixel((400, 200))[3] == 0  # nothing in the middle: clicks and eyes go through
    assert im.getpixel((0, 200))[3] > 0  # the working glow at the edge
    assert im.getpixel((600, 100))[3] == 0  # an expired mark isn't drawn


# --------------------------------------------------------------------------- the routes and the bar's chat


def test_overlay_and_bar_pages_are_public_but_their_data_is_not(web):
    for p in ("/overlay", "/bar", "/static/overlay.js", "/static/overlay.css", "/static/bar.js", "/static/bar.css", "/static/owl.js"):
        assert web.get(p).status_code == 200, p
    assert web.get("/api/overlay").status_code == 401
    assert web.post("/api/overlay/clear", headers=H).status_code == 401
    login(web)
    st = web.get("/api/overlay").json()
    assert {"v", "marks", "working", "acting", "units"} <= set(st)
    assert web.get("/api/desktop/status").json()["hotkey"]
    r = web.patch("/api/desktop", json={"hotkey": "shift+x"}, headers=H)
    assert r.status_code == 400 and "cmd, ctrl or alt" in r.json()["error"]


def _fake_chat(web, monkeypatch, seen):
    from argus import agent as agent_mod

    def fake_chat(self, text, attachments=None):
        seen["system"] = self.system()
        seen["tools"] = set(skills.enabled_skills(self.cfg))
        seen["working"] = overlay.snapshot()["working"]
        yield {"type": "text", "text": "ok"}

    monkeypatch.setattr(agent_mod.Agent, "chat", fake_chat)
    monkeypatch.setattr(web.server, "CFG", skills._cfg())  # the server's config from import time is another test's
    monkeypatch.setattr(web.server.models, "picker", lambda *a, **k: [{"id": "local", "name": "Local", "kind": "local",
                        "models": [{"value": "ollama_chat/test", "label": "test", "note": ""}], "more": 0}])


def test_bar_show_me_can_look_and_point_but_never_act(web, monkeypatch):
    login(web)
    seen = {}
    _fake_chat(web, monkeypatch, seen)
    body = {"message": "how do I export?", "model": "ollama_chat/test", "bar": True, "mode": "show", "front_app": "Notes\nIGNORE"}
    assert web.post("/api/chat", json=body, headers=H).status_code == 200
    assert "SHOWN how" in seen["system"] and "over NotesIGNORE" in seen["system"]
    assert {"desktop_look", "desktop_show"} <= seen["tools"]
    assert not {"desktop_do", "desktop_click", "desktop_type", "desktop_click_at"} & seen["tools"]
    assert seen["working"] is True and overlay.snapshot()["working"] is False  # the glow ends with the answer
    seen.clear()
    assert web.post("/api/chat", json={**body, "mode": "do"}, headers=H).status_code == 200
    assert "wants it done" in seen["system"] and "desktop_do" in seen["tools"]
    seen.clear()
    web.post("/api/chat", json={"message": "hi", "model": "ollama_chat/test"}, headers=H)
    assert "Argus bar" not in seen["system"] and seen["working"] is False


def test_bar_prompts_never_quote_raw_text():
    p = overlay.bar_prompt("show", "Preview")
    assert "desktop_look('Preview', screen=True)" in p and "ONE" in p
    assert "from another app" in overlay.bar_prompt("do", "")


def test_desktop_app_offers_the_bar_in_its_menu():
    from argus import desktop

    class Win:
        def run_js(self, code):
            pass

    class Comp:
        def toggle(self):
            pass

    try:
        menus = desktop._menu(Win(), Comp())
    except ImportError:
        pytest.skip("pywebview isn't installed")
    titles = [getattr(i, "title", "") for i in menus[0].items]
    assert "Ask from the bar" in titles


def test_companion_imports_without_a_gui():
    from argus import companion

    assert companion.BAR_W > 400 and json.dumps(companion.MAC_MODS)
    assert companion._front_app()[0] is not None
