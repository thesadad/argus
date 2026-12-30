"""Work you can watch: the app opens before the model has said a word, you see that it is writing, and your mouse only makes it wait."""

import json

import pytest

from argus import desktopctl, overlay, pilot, screenctl
from argus.agent import Agent

from test_pilot import ask, desk  # noqa: F401

FOX = "import canvas\nfor n in range(3):\n    canvas.circle(n)\n\ncanvas.show()"


@pytest.fixture(autouse=True)
def fresh():
    overlay.clear()
    overlay.end()
    yield
    screenctl.reset()
    overlay.end()


@pytest.mark.parametrize("text, app, order", [
    ("Draw Leo Messi as a character in Blender.", "Blender", True), ("open Blender and make a fox", "Blender", True), ("Use Numbers for my budget", "Numbers", True),
    ("In TextEdit, make a list with milk and eggs", "TextEdit", True), ("make a presentation about owls in Keynote", "Keynote", True), ("start Blender", "Blender", True),
    ("How do I bevel an edge in Blender?", "Blender", False), ("What is Blender?", "Blender", False), ("write a document about modelling in Blender", "Blender", False),
    ("the best blender for smoothies", "Blender", False), ("compare Blender with Maya", "Blender", False), ("research owls and open Blender later", "Blender", False), ("draw a house", "", False),
])
def test_what_is_an_order_for_an_app(text, app, order):
    assert pilot.is_order(text, app) is order


def test_the_app_opens_before_the_model_is_asked(desk, isolated, monkeypatch):  # noqa: F811
    _, events, brain, asked = ask(desk, isolated, monkeypatch, "In the Notes app, write eggs", "type eggs\ndone Written.")
    assert events[0] == {"type": "tool_call", "name": "desktop_do", "args": '{"app": "Notes", "steps": "app Notes"}'}
    opened = desk.calls.index(("open", "Notes"))
    assert opened < desk.calls.index(("read", "Notes")) and asked == []
    assert "isn't open yet" not in brain.got[0] and "The app in front is Notes." in brain.got[0]  # its first look is at the open app


def test_it_isnt_opened_for_a_question_or_when_you_want_to_be_asked(desk, isolated, monkeypatch):  # noqa: F811
    ask(desk, isolated, monkeypatch, "How do I share a note in the Notes app?", "pass")
    assert ("open", "Notes") not in desk.calls
    desktopctl.save_settings({"ask_each_step": True})
    _, _, brain, _ = ask(desk, isolated, monkeypatch, "In the Notes app, write eggs", "done I did nothing.")
    assert ("open", "Notes") not in desk.calls and "Notes isn't open yet" in brain.got[0]


def test_an_app_that_wont_open_is_left_to_the_model(desk, isolated, monkeypatch):  # noqa: F811
    real = desk.call

    def call(op, **a):
        if op == "open":
            raise desktopctl.DesktopError("Notes is damaged and can't be opened")
        return real(op, **a)

    monkeypatch.setattr(desk, "call", call)
    answer, events, brain, _ = ask(desk, isolated, monkeypatch, "In the Notes app, write eggs", "done Notes doesn't open.")
    assert "damaged" in json.dumps(events[1]) and "Notes isn't open yet" in brain.got[0] and answer.strip() == "Notes doesn't open."


def test_you_see_how_far_a_longer_script_is(desk, isolated, monkeypatch):  # noqa: F811
    seen, clock = [], [1000.0]
    monkeypatch.setattr(overlay, "writing", lambda app, lines, code=False: seen.append((app, lines, code)))
    monkeypatch.setattr(pilot, "COUNTS", -1)  # not 0: Windows' clock can stand still
    pieces = [f"{x}\n" for x in ("say Here comes a fox.", "type <<<", *FOX.split("\n"), ">>>", "done Drawn.")]
    ask(desk, isolated, monkeypatch, "In the Memo app, draw a fox", pieces)
    assert seen == [("Memo", 3, True), ("Memo", 4, True), ("Memo", 5, True)] and FOX in desk.text and clock


def test_the_count_is_one_step_that_changes():
    overlay.begin("Memo", "draw a fox")
    overlay.writing("Memo", 3, True)
    first = overlay.JOB["steps"][-1]
    overlay.writing("Memo", 12, True)
    steps = overlay.JOB["steps"]
    assert steps[-1]["text"] == "Writing code · 12 lines" and steps[-1]["id"] == first["id"] and len([s for s in steps if s["kind"] == "write"]) == 1
    overlay.action(None, None, "Typing", "type", app="Memo")
    overlay.writing("Memo", 4)
    assert [s["text"] for s in overlay.JOB["steps"] if s["kind"] == "write"] == ["Writing code · 12 lines", "Writing · 4 lines"]
    overlay.writing("Terminal", 9)  # a blocked app never shows up there
    assert overlay.JOB["steps"][-1]["text"] == "Writing · 4 lines"


def test_a_block_that_never_ends_is_still_typed():
    told = []
    out = list(pilot._lines(iter(["type <<<\none\n", "two\nthr", "ee\n"]), lambda block: told.append(len(block))))
    assert len(out) == 1 and "one\ntwo\nthree" in str(out[0].text if hasattr(out[0], "text") else out[0]) and told == [1, 2, 3]


def test_after_you_used_the_app_yourself_it_looks_again(desk, isolated, monkeypatch):  # noqa: F811
    real, times = screenctl.Hold.step, []

    def step(self, app, s):
        times.append(s["op"])
        if len(times) <= 5:  # more often than MAX_FAILS: it isn't counted as a failure
            raise screenctl.Disturbed("step 1 (press cmd+down): you clicked in Memo")
        return real(self, app, s)

    monkeypatch.setattr(screenctl.Hold, "step", step)
    answer, events, brain, _ = ask(desk, isolated, monkeypatch, "In the Memo app add eggs", *["key cmd+down\ntype eggs"] * 5, "key cmd+down\ntype eggs\ndone Added.")
    assert answer.strip() == "Added." and desk.text.endswith("eggs") and len(brain.got) == 6
    assert "you clicked in Memo" in brain.got[1] and "Nothing after it ran" in brain.got[1]
    assert not [e for e in events if e["type"] in ("error", "blocked")]


def test_a_stop_is_told_in_a_few_words(desk, isolated, monkeypatch):  # noqa: F811
    def step(self, app, s):
        e = screenctl.Stopped("you pressed Esc twice, so control went back to you. Argus won't touch the screen again until you send a message.")
        e.short = "you pressed Esc twice"
        raise e

    monkeypatch.setattr(screenctl.Hold, "step", step)
    answer, events, _, _ = ask(desk, isolated, monkeypatch, "In the Memo app add eggs", "key cmd+down\ntype eggs\ndone Added.")
    assert "you pressed Esc twice" in answer and "won't touch the screen" not in answer and desk.text == "milk\nbread"


def test_the_model_is_told_how_to_work_so_you_can_watch():
    s = pilot.SYSTEM
    assert "show something new every few seconds" in s and "from the front" in s and "cartoon figure" in s
    assert len(pilot.system_prompt()) < 7500  # it is read again for each new request


def test_which_app_comes_first(desk, isolated):  # noqa: F811
    assert desktopctl.named_apps("In the Memo app, draw the page that is open in Safari") == ["Memo", "Safari"]
    assert desktopctl.named_apps("From the Safari window, copy the title into Keynote") == ["Keynote", "Safari"]
    assert pilot.target(Agent({**isolated, "model": "claude-code/opus"}), "take the text from Slack and put it into my note in Notes") == "Notes"


# ---- the lid is closed, the network is gone, the screen locks

def test_a_broken_connection_is_picked_up_where_it_broke(desk, isolated, monkeypatch):  # noqa: F811
    def broken():
        yield "key cmd+down\ntype , eg"  # half a line is never run
        raise pilot.BrainError("Connection error.")

    class Halfway(list):
        def __iter__(self):
            return broken()

    answer, _, brain, _ = ask(desk, isolated, monkeypatch, "In the Memo app add eggs", Halfway(), "type , eggs\ndone Added eggs.")
    assert answer.strip() == "Added eggs." and desk.text == "milk\nbread, eggs"
    again = brain.got[1]
    assert "Request: In the Memo app add eggs" in again and "You have done this for it already: key cmd+down." in again and "bread" in again


def test_no_answer_is_not_an_answer(desk, isolated, monkeypatch):  # noqa: F811
    answer, *_ = ask(desk, isolated, monkeypatch, "In the Memo app add eggs", "key cmd+down\nlook", *[""] * 6)
    assert answer.startswith("I stopped halfway: no answer came back. Done so far: key cmd+down")
    assert ask(desk, isolated, monkeypatch, "In the Memo app add eggs", "", "")[0] == "(the chat's own model)"  # nothing done yet: the usual way


def test_what_claude_code_calls_an_error_is_one(tmp_path, monkeypatch):
    brain = pilot.ClaudeBrain.__new__(pilot.ClaudeBrain)
    brain.turns, brain._late, brain.proc = 0, False, type("P", (), {"stdin": type("I", (), {"write": lambda s, x: 0, "flush": lambda s: 0})()})()
    for ev, why in (({"type": "result", "subtype": "error_during_execution", "is_error": False, "errors": ["socket closed"]}, "socket closed"),
                    ({"type": "result", "subtype": "success", "is_error": True, "result": "API Error: Connection error."}, "Connection error"),
                    ({"type": "result", "subtype": "error_max_turns"}, "couldn't answer")):
        monkeypatch.setattr(brain, "_next", lambda wait, ev=ev: ev, raising=False)
        with pytest.raises(pilot.BrainError, match=why):
            list(brain.say("hi"))


@pytest.mark.parametrize("said, answer", [
    ("done The page shows:\n\n1. Milk\n2. Bread\n   - white\n", "The page shows:\n\n1. Milk\n2. Bread\n   - white"),
    ("done\nYour Mac is locked, so I stopped.\nUnlock it.", "Your Mac is locked, so I stopped.\nUnlock it."),
    ("```\ndone All good.\n```", "All good."), ("done Use this:\n```\nopen x\n```", "Use this:\n```\nopen x\n```"),
    ("- ask Which one?\n- a.txt\n- b.txt", "Which one?\n- a.txt\n- b.txt"), ("done It's `x`.", "It's `x`."),
])
def test_an_answer_may_have_more_than_one_line(desk, isolated, monkeypatch, said, answer):  # noqa: F811
    for pieces in ([said], list(said)):  # in one piece, or letter by letter
        assert ask(desk, isolated, monkeypatch, "In the Memo app add eggs", pieces)[0].strip() == answer


class Locks:
    """The screen, locked for as many looks at it as it says."""
    def __init__(self, monkeypatch, looks):
        self.left, self.now = looks, 1000.0
        monkeypatch.setattr(type(screenctl.platform()), "locked", lambda p: self.look(), raising=False)
        monkeypatch.setattr(screenctl.time, "sleep", self.sleep)
        monkeypatch.setattr(screenctl.time, "time", lambda: self.now)

    def look(self):
        self.left -= 1
        return self.left >= 0

    def sleep(self, seconds):
        self.now += seconds


def test_it_waits_while_the_screen_is_locked_and_looks_again(desk, isolated, monkeypatch):  # noqa: F811
    shown = []
    monkeypatch.setattr(overlay, "action", lambda x, y, text, *a, **k: shown.append(text))
    Locks(monkeypatch, 20)
    answer, events, brain, _ = ask(desk, isolated, monkeypatch, "In the Memo app add eggs", "key cmd+down\ntype , eggs\ndone Added.",
                                   "key cmd+down\ntype , eggs\ndone Added.")
    assert answer.strip() == "Added." and desk.text == "milk\nbread, eggs" and "Waiting until you unlock the screen" in shown
    assert "wasn't done: the screen was locked for a while" in brain.got[1] and "Didn't work" not in json.dumps(events)


def test_it_doesnt_go_on_by_itself_an_hour_later(desk, isolated, monkeypatch):  # noqa: F811
    lock = Locks(monkeypatch, 10**9)
    monkeypatch.setattr(screenctl.time, "sleep", lambda s: setattr(lock, "now", lock.now + 3600))  # it slept, with the lid closed
    answer, _, brain, _ = ask(desk, isolated, monkeypatch, "In the Memo app add eggs", "key cmd+down\ntype , eggs\ndone Added.")
    assert answer.strip() == "Stopped: the screen was locked." and desk.text == "milk\nbread" and len(brain.got) == 1


def test_nothing_is_ever_typed_into_a_locked_screen(monkeypatch):
    if screenctl.sys.platform != "darwin":
        pytest.skip("Mac only")
    from argus import macax

    mac, sent = screenctl.MacPlatform(), []
    Q = mac.Q
    monkeypatch.setattr(Q, "CGEventPost", lambda tap, ev: sent.append(Q.CGEventGetType(ev)))
    monkeypatch.setattr(mac, "_keys_arrive", lambda: True)
    monkeypatch.setattr(macax, "locked", lambda: True)
    for act in (lambda: mac.key("return"), lambda: mac.key("cmd+a"), lambda: mac.type_text("secret"), lambda: mac.type_text("x" * 90),
                lambda: mac.button(5, 5, True), lambda: mac.move(5, 5), lambda: mac.scroll(5, 5, 3)):
        with pytest.raises(screenctl.Disturbed, match="locked"):
            act()
    ran = []
    monkeypatch.setattr("subprocess.run", lambda *a, **k: ran.append(a))
    assert macax._keystroke("secret") is False and sent == ran == []  # nor the long way round, through System Events
    mac.button(5, 5, False)  # but what was held down is let go of
    assert sent == [Q.kCGEventLeftMouseUp]


def test_esc_counts_and_the_display_stays_on_for_the_whole_request(monkeypatch):
    seen = []

    class Quiet(screenctl.Platform):
        @screenctl.contextmanager
        def lit(self):
            seen.append("on")
            yield
            seen.append("off")

        def esc_down(self):
            seen.append("esc?")
            if len(seen) > 5:
                screenctl.STATE["busy"] = 0
            return False

    monkeypatch.setattr(screenctl, "_PLATFORM", Quiet())
    monkeypatch.setattr(screenctl.time, "sleep", lambda s: None)
    monkeypatch.setitem(screenctl.STATE, "active", 0.0)  # the last step is long ago: the model is thinking
    monkeypatch.setitem(screenctl.STATE, "busy", 1)
    screenctl._watch_esc()
    assert seen[0] == "on" and seen[-1] == "off" and seen.count("esc?") >= 4


def test_a_drawing_needs_no_image_generator(isolated):
    """"Hey Argus, draw Leo Messi": without an image model Argus once asked whether it may make an image, and then couldn't."""
    from argus import skills

    cfg = {**isolated, "model": "claude-code/opus", "image_model": None, "pollinations_fallback": False}
    assert "generate_image" not in skills.enabled_skills(cfg)
    told = Agent(cfg).system()
    assert "draw it yourself as an SVG" in told and "generate_image" not in told
    cfg["image_model"] = "openai/gpt-image-1"
    assert "generate_image" in skills.enabled_skills(cfg)
    told = Agent(cfg).system()
    assert "-> generate_image" in told and "draw it yourself" not in told
