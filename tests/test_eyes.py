"""Reading the text in a picture of a window (eyes.py), and working in apps that draw their own window with it."""
import contextlib
import sys

import pytest

from argus import desktopctl, eyes, pilot, screenctl

from test_pilot import Screen, Script, ask, desk  # noqa: F401

REAL_READ = eyes.read  # conftest.py puts an empty one in its place for every test


def label(text, x, y, w=60, h=16):
    return eyes.Label(text, x - w / 2, y - h / 2, w, h)


def test_words_far_apart_are_separate_labels():
    line = [("Edit", 60, 5, 30, 16), ("File", 0, 5, 30, 16), ("Save", 140, 5, 34, 16), ("As", 180, 5, 16, 16)]
    assert [" ".join(w[0] for w in g) for g in eyes._labels(line)] == ["File", "Edit", "Save As"]


def test_finding_a_label_and_what_is_under_a_spot():
    L = [label("Export", 100, 50), label("Export As…", 100, 80), label("Delete all", 300, 50), label("Transport", 500, 50)]
    said = lambda want: [t.text for t in eyes.find(L, want)]
    assert said("export") == ["Export"] and said("Export as...") == ["Export As…"] and said("all") == ["Delete all"]
    assert said("port") == [] and said("") == []
    assert eyes.at(L, 338, 55) == "Delete all" and eyes.at(L, 100, 300) == ""


def row(*texts):
    """Words side by side as they'd be read in a picture, each beginning at its x."""
    return [eyes.Label(t, x, 10, 8 * len(t), 12) for t, x in texts]


@pytest.mark.parametrize("labels, want, at", [
    (row(("Width:", 10), ("80", 80)), "Width", 88), (row(("Width: 80", 10)), "width", 74), (row(("Width", 10), ("80 mm", 80)), "Width:", 100),
    (row(("Change: W:", 10), ("O.OOO", 110), ("H:", 200), ("3", 240)), "W", 130),  # zeros read as letters
    (row(("RGBA:", 10), ("f0c49aff", 80)), "RGBA", 112), (row(("Object name:", 10), ("Cube", 120)), "Object name", 136),
    (row(("Name:", 10), ("Kind:", 300)), "Name", 80), (row(("Name:", 10)), "Name", 80), (row(("X:", 10), ("Y:", 60)), "X", 43),  # empty ones
    (row(("Fill and Stroke", 10)), "Fill", None), (row(("Fill", 10), ("Stroke paint", 60)), "Fill", None), (row(("Cancel", 10)), "Cancel", None),  # tabs, buttons
    (row(("Fill:", 10), ("a", 60)), "Fill", None), (row(("Width:", 10), ("80", 80)), "Height", None),
])
def test_a_field_is_found_by_the_word_beside_it(labels, want, at):
    assert [(round(x), round(y)) for x, y in eyes.fields(labels, want)] == ([(at, 16)] if at else [])


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS reads text by itself")
def test_a_mac_reads_the_words_in_a_picture():
    from PIL import Image, ImageDraw, ImageFont

    im = Image.new("RGB", (1200, 300), "#333333")
    d, f = ImageDraw.Draw(im), ImageFont.load_default(size=34)
    for text, x in (("File", 40), ("Edit", 200), ("Export Video", 700)):
        d.text((x, 100), text, fill="white", font=f)
    seen = {t.text: t for t in REAL_READ(im, (600, 150))}  # asked for in a picture half the size
    assert {"File", "Edit", "Export Video"} <= set(seen)
    x, y = seen["Export Video"].middle
    assert abs(x - (350 + d.textlength("Export Video", font=f) / 4)) < 8 and abs(y - 60) < 10


def test_elsewhere_tesseract_reads_if_it_is_there(monkeypatch, tmp_path):
    from PIL import Image

    head = "level\tpage\tblock\tpar\tline\tword\tleft\ttop\twidth\theight\tconf\ttext\n"
    rows = "5\t1\t1\t1\t1\t1\t10\t20\t40\t16\t91\tSave\n5\t1\t1\t1\t1\t2\t56\t20\t20\t16\t90\tAs\n5\t1\t2\t1\t1\t1\t200\t20\t9\t16\t12\t~\n"
    monkeypatch.setattr(eyes.shutil, "which", lambda n: "/usr/bin/tesseract")
    monkeypatch.setattr(eyes.subprocess, "run", lambda *a, **k: type("R", (), {"stdout": head + rows}))
    monkeypatch.setattr(eyes.sys, "platform", "linux")
    got = REAL_READ(Image.new("RGB", (400, 100)), (400, 100))
    assert [(t.text, t.x, t.w) for t in got] == [("Save As", 10, 66)]
    monkeypatch.setattr(eyes.shutil, "which", lambda n: None)
    assert REAL_READ(Image.new("RGB", (9, 9)), (9, 9)) == []


# ----------------------------------------------------------------------------- an app that draws its own window

class Canvas(Screen):
    """The system knows nothing about this app's buttons, but their words can be read in a picture."""
    words = {"Export": (100, 50), "Delete": (300, 50), "Layer 1": (700, 400), "Layer 2": (700, 440)}

    def __init__(self, desk):
        super().__init__(desk)
        self.clicks, self.pos = [], (0.0, 0.0)

    def screen_size(self):
        return 1000.0, 800.0

    def window_bounds(self, app):
        return 0.0, 0.0, 800.0, 600.0

    def front(self, app, give_back=False):
        return contextlib.nullcontext(True)

    def front_is(self, app):
        return True

    def grab(self, x, y, w, h):
        from PIL import Image

        return Image.new("RGB", (800, 600), "white")

    def at(self, x, y):
        return {"app": "Canvas", "role": "AXWindow", "label": "Untitled", "secure": False}

    def move(self, x, y):
        self.pos = (x, y)

    def cursor(self):
        return self.pos

    def button(self, x, y, down, which="left", count=1):
        self.clicks += [(round(x), round(y))] if down else []


@pytest.fixture
def canvas(desk, monkeypatch):  # noqa: F811
    screen, real = Canvas(desk), desk.call
    desk.running.append("Canvas")
    monkeypatch.setattr(desk, "call", lambda op, **a: {"title": "Untitled", "items": [{"id": "0", "role": "AXWindow", "name": "Untitled"}]}
                        if op == "read" and a.get("app") == "Canvas" else {"menus": []} if op == "menus" else real(op, **a))
    monkeypatch.setattr(desktopctl, "installed_apps", lambda: ["Canvas", "Memo"])
    monkeypatch.setattr(screenctl, "_PLATFORM", screen)
    monkeypatch.setattr(eyes, "read", lambda picture, size: [label(t, *at) for t, at in screen.words.items()])
    screenctl._SHOTS.clear()
    screenctl._GLANCES.clear()
    screenctl.STATE["acted"] = 0.0
    desktopctl.save_settings({"screen": True, "pointer_speed": "instant"})
    return screen


@pytest.mark.parametrize("how", ['"Export"', "[Export]"])
def test_buttons_are_clicked_by_the_words_on_them(canvas, desk, isolated, monkeypatch, how):  # noqa: F811
    answer, _, brain, asked = ask(desk, isolated, monkeypatch, "Export it in Canvas", f"click {how}\ndone Exported.")
    assert canvas.clicks == [(100, 50)] and answer == "Exported." and asked == []
    assert "Words in the picture, each with its middle: Export (100 50) · Delete (300 50)" in brain.got[0]


def notes(canvas, monkeypatch, **words):  # noqa: F811
    """What Argus does in the drawn window, in order, when these words are in it too."""
    did = []
    monkeypatch.setattr(canvas, "words", {**canvas.words, **{k + ":": v for k, v in words.items()}})
    monkeypatch.setattr(canvas, "button", lambda x, y, down, which="left", count=1: did.append(("click", round(x), round(y), count)) if down else None)
    monkeypatch.setattr(canvas, "quiet_key", lambda app, k: did.append(("key", desktopctl._combo(k))) or f"pressed {k}")
    monkeypatch.setattr(canvas, "type_into", lambda app, text: did.append(("type", text)))
    return did


ALL = "cmd+a" if sys.platform == "darwin" else "ctrl+a"


def test_a_drawn_field_is_filled_by_the_word_beside_it(canvas, desk, isolated, monkeypatch):  # noqa: F811
    did, said = notes(canvas, monkeypatch, Width=(100, 200)), []
    monkeypatch.setattr(screenctl.overlay, "action", lambda x, y, text, *a, **k: said.append(text))
    _, events, _, asked = ask(desk, isolated, monkeypatch, "Make it 120 wide in Canvas", "type [Width] 120\nkey return\ndone Set.")
    assert did == [("click", 170, 200, 1), ("key", ALL), ("type", "120"), ("key", "return")] and asked == []
    assert events[1]["result"] == 'Done in Canvas: typed 120 into "Width".'
    assert said[0] == "Clicking into “Width”" and said[-2] == "Typing “120” in “Width”"


def test_select_all_that_means_the_whole_page_is_left_alone(canvas, desk, isolated, monkeypatch):  # noqa: F811
    """In Inkscape it picked every shape on the page, and the number for one of them moved them all away."""
    did = notes(canvas, monkeypatch, Width=(100, 200))
    monkeypatch.setattr(desktopctl, "menu_items", lambda app: [{"path": ["Edit", "Select All"], "keys": ALL, "sub": False}])
    ask(desk, isolated, monkeypatch, "Make it 120 wide in Canvas", "type [Width] 120\ndone Set.")
    assert did == [("click", 170, 200, 1), ("click", 170, 200, 2), ("click", 170, 200, 3), ("type", "120")]


def test_nothing_is_typed_on_the_page_when_there_is_no_such_field(canvas, desk, isolated, monkeypatch):  # noqa: F811
    did = notes(canvas, monkeypatch, Width=(100, 200), Height=(100, 230))
    canvas.words["Height :"] = (500, 230)
    _, _, brain, _ = ask(desk, isolated, monkeypatch, "Make it red in Canvas", "type [RGBA] f0c49aff\nkey return", "type [Height] 5\nkey return", "done No.")
    assert did == [] and 'no field "RGBA" can be made out in Canvas' in brain.got[1]
    assert '"Height" is there 2 times, with fields at 170 230, 570 230' in brain.got[2]
    ask(desk, isolated, monkeypatch, "Add milk in Canvas", "type [x] milk\ntype [ ] eggs\ndone Added.")  # the boxes of a list
    assert did == [("type", "[x] milk"), ("type", "[ ] eggs")]


def test_brackets_stay_in_a_text_unless_a_field_has_that_name(desk, isolated, monkeypatch):  # noqa: F811
    ask(desk, isolated, monkeypatch, "In the Memo app, add a task", "key cmd+n\ntype [TODO] call Anna\ndone Added.")
    assert desk.text == "[TODO] call Anna"
    typed, real = [], desk.call
    monkeypatch.setattr(desk, "call", lambda op, **a: typed.append((a["element"], a["text"])) or {"ok": True} if op == "type" else real(op, **a))
    ask(desk, isolated, monkeypatch, "In the Memo app, save it as plan", "key cmd+s\ntype [Save As] plan\ndone Saved.")
    assert typed == [("0.3.1", "plan")]


def small(monkeypatch):
    """The app's window is small until somebody enlarges it."""
    made = []
    monkeypatch.setattr(desktopctl, "cramped", lambda app: not made)
    monkeypatch.setattr(desktopctl, "enlarge", lambda app: made.append(app) or "made the window larger")
    return made


def test_a_small_window_is_enlarged_before_the_work_begins(canvas, desk, isolated, monkeypatch):  # noqa: F811
    made, said = small(monkeypatch), []
    monkeypatch.setattr(screenctl.overlay, "action", lambda x, y, text, *a, **k: said.append(text))
    _, events, brain, asked = ask(desk, isolated, monkeypatch, "Draw a house in Canvas", "done Drawn.")
    assert made == ["Canvas"] and said == ["Making the window larger"] and asked == []
    assert events[0]["args"] == '{"app": "Canvas", "steps": "enlarge"}' and events[1]["result"] == "Done in Canvas: made the window larger."
    assert "The app in front is Canvas." in brain.got[0]  # and it can do that itself, for a window that opens later
    made.clear()
    ask(desk, isolated, monkeypatch, "What is on the page in Canvas?", "enlarge\ndone Nothing.")
    assert made == ["Canvas"]


def test_a_window_stays_as_it_is_when_nothing_has_to_be_drawn_there(canvas, desk, isolated, monkeypatch):  # noqa: F811
    made = small(monkeypatch)
    ask(desk, isolated, monkeypatch, "What is on the page in Canvas?", "done Nothing.")  # a question
    ask(desk, isolated, monkeypatch, "In the Memo app, add eggs", "done Added.")  # what it says can be read, whatever its size
    desktopctl.save_settings({"ask_each_step": True})
    ask(desk, isolated, monkeypatch, "Draw a house in Canvas", "done Drawn.")
    assert made == []


def test_a_window_with_one_size_doesnt_hold_the_work_up(canvas, desk, isolated, monkeypatch):  # noqa: F811
    small(monkeypatch)

    def fixed(app):
        raise desktopctl.DesktopError("this window can't be made larger")
    monkeypatch.setattr(desktopctl, "enlarge", fixed)
    answer, events, _, _ = ask(desk, isolated, monkeypatch, "Draw a house in Canvas", "done Drawn.")
    assert "can't be made larger" in events[1]["result"] and answer.strip() == "Drawn."


def test_the_pointer_rests_on_a_button_before_it_is_pressed(canvas, desk, isolated, monkeypatch):  # noqa: F811
    """Blender lost three of four clicks on a tab: with the first move it only lets go of the button that was under the pointer before."""
    did, clock = [], [0.0]
    monkeypatch.setattr(screenctl.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s))
    monkeypatch.setattr(canvas, "move", lambda x, y: (setattr(canvas, "pos", (x, y)), did.append(("move", x, clock[0]))))
    monkeypatch.setattr(canvas, "button", lambda x, y, down, which="left", count=1: did.append(("down" if down else "up", x, clock[0])))
    ask(desk, isolated, monkeypatch, "Export it in Canvas", "click \"Export\"\ndone Exported.")
    down, up = (next(i for i, d in enumerate(did) if d[0] == what) for what in ("down", "up"))
    first = next(d for d in did if d[0] == "move" and d[1] == 100)
    assert len({round(t, 3) for what, x, t in did[:down] if what == "move"}) >= 2  # moves the app can't take for one
    assert did[down][2] - first[2] >= 0.08 and did[up][2] - did[down][2] >= 0.02 and did[down - 1][1] == 100


@pytest.mark.parametrize("words, shown", [
    ("Export", True), ("Smooth Shading…", True), ("7", True), ("Save As", True), ("(0.025,0.025,0.11),", False), ("!iewpoint", False),
    ("import bpy, math", False), ("o.name = name", False), ("…", False),
])
def test_what_is_read_under_the_pointer_is_shown_when_it_is_a_button(canvas, desk, isolated, monkeypatch, words, shown):  # noqa: F811
    said = []
    monkeypatch.setattr(canvas, "words", {words: (100, 50)})
    monkeypatch.setattr(screenctl.overlay, "action", lambda x, y, text, *a, **k: said.append(text))
    ask(desk, isolated, monkeypatch, "Export it in Canvas", "click 100 50\ndone Exported.")
    assert said == ([f"Clicking “{words}”"] if shown else ["Clicking in Canvas"])


SCRIPT = "type <<<\nimport canvas\nfor n in range(3):\n    canvas.circle(n)\n>>>\n"


def builds(monkeypatch, desk, isolated, *replies, sees=True, screen=True):  # noqa: F811
    monkeypatch.setattr(Script, "sees", sees)
    desktopctl.save_settings({"screen": screen})
    typed = []
    monkeypatch.setattr(Canvas, "type_into", lambda self, app, text: typed.append(text), raising=False)
    looks = []
    monkeypatch.setattr(pilot.overlay, "looking", lambda app, what="": looks.extend([what] if what else []))
    return (*ask(desk, isolated, monkeypatch, "In the Canvas app, draw Leo Messi", *replies), typed, looks)


def test_what_it_built_is_looked_at_before_it_says_done(canvas, desk, isolated, monkeypatch):  # noqa: F811
    answer, _, brain, _, typed, looks = builds(monkeypatch, desk, isolated, SCRIPT + "done A footballer, framed in full.", SCRIPT + "done Messi, legs and all.",
                                               "done Here is Leo Messi.")
    assert answer.strip() == "Here is Leo Messi." and len(typed) == 2 and looks == ["Checking the result"] * 2
    assert "Not done yet: look at the result first" in brain.got[1] and "A footballer, framed in full." in brain.got[1]
    assert 'They asked: "In the Canvas app, draw Leo Messi"' in brain.got[1]  # … so it's called what you called it
    assert "legs and all" in brain.got[2] and "never typed" not in brain.got[1]


def test_nothing_changed_since_the_check_means_done(canvas, desk, isolated, monkeypatch):  # noqa: F811
    answer, _, brain, _, _, _ = builds(monkeypatch, desk, isolated, SCRIPT + "done Drawn.", "done Messi with his ball.")
    assert answer.strip() == "Messi with his ball." and len(brain.got) == 2
    strokes = "\n".join(f"drag {n}0 100 {n}0 200" for n in range(1, 7))  # by hand too
    answer, _, brain, _, _, _ = builds(monkeypatch, desk, isolated, strokes + "\ndone Drawn.", "done Six lines.")
    assert answer.strip() == "Six lines." and "Not done yet" in brain.got[1]


@pytest.mark.parametrize("sees, screen, steps", [(False, True, SCRIPT), (True, False, SCRIPT), (True, True, 'click "Export"\ndrag 10 10 50 50\n')])
def test_small_jobs_and_models_without_eyes_arent_held_up(canvas, desk, isolated, monkeypatch, sees, screen, steps):  # noqa: F811
    answer, _, brain, _, _, _ = builds(monkeypatch, desk, isolated, steps + "done Ready.", sees=sees, screen=screen)
    assert answer.strip() == "Ready." and len(brain.got) == 1


def test_a_script_that_never_got_typed_isnt_passed_over(canvas, desk, isolated, monkeypatch):  # noqa: F811
    real, times = screenctl.Hold.step, []

    def step(self, app, s):
        times.append(s["op"])
        if times == ["type"]:
            raise desktopctl.DesktopError("\"import canvas\" doesn't show up as text in the window")
        return real(self, app, s)

    monkeypatch.setattr(screenctl.Hold, "step", step)
    answer, _, brain, _, typed, _ = builds(monkeypatch, desk, isolated, SCRIPT, 'click "Export"\ndone Drawn.', SCRIPT + "done Now it is.", "done It's there.")
    assert "never typed, so what it was for is missing: type import canvas … (3 lines)" in brain.got[2]
    assert len(typed) == 1 and "never typed" not in brain.got[3] and answer.strip() == "It's there."


@pytest.mark.parametrize("how", ['click "Delete"', "click 300 50", "click 332 57"])
def test_a_delete_button_that_is_only_drawn_asks_too(canvas, desk, isolated, monkeypatch, how):  # noqa: F811
    _, _, brain, asked = ask(desk, isolated, monkeypatch, "In the Canvas app, delete the layer", how + "\ndone Deleted.", "done You said no.")
    assert canvas.clicks == [] and len(asked) == 1 and "Delete" in asked[0] and "Not allowed" in brain.got[1]


def test_words_that_are_there_twice_are_not_guessed(canvas, desk, isolated, monkeypatch):  # noqa: F811
    _, _, brain, _ = ask(desk, isolated, monkeypatch, "In the Canvas app, pick the layer", "click \"Layer\"", "click 700 440\ndone Picked.")
    assert "is there 2 times, at 700 400, 700 440" in brain.got[1] and canvas.clicks == [(700, 440)]


def test_what_a_button_says_is_read_again_after_every_step(canvas, desk, isolated, monkeypatch):  # noqa: F811
    real = canvas.button

    def button(x, y, down, which="left", count=1):  # the first click turns "Export" into "Delete"
        real(x, y, down, which, count)
        canvas.words = {**canvas.words, "Export": (1, 1), "Delete": (100, 50)}

    monkeypatch.setattr(canvas, "button", button)
    _, _, _, asked = ask(desk, isolated, monkeypatch, "In the Canvas app, click twice", "click 100 50\nclick 100 50\ndone Ok.", "done Stopped.")
    assert canvas.clicks == [(100, 50)] and len(asked) == 1 and "Delete" in asked[0]


# ----------------------------------------------------------------------------- long text and code

CODE = "import canvas\nfor i in range(3):\n    canvas.line(i, \"a\\nb\")"


@pytest.mark.parametrize("each_step", [False, True])
def test_a_block_is_typed_exactly_and_code_that_stays_in_its_app_is_part_of_the_work(desk, isolated, monkeypatch, each_step):  # noqa: F811
    first = "key cmd+n\ntype <<<\n" + CODE + "\n>>>\nlook"
    second = "type <<<\n\ncanvas.fill(2)\n>>>\nsee"
    if each_step:
        desktopctl.save_settings({"ask_each_step": True})
        isolated = {**isolated, "policy": {"desktop": "allow"}}  # so that only the code is what it asks about
    answer, events, brain, asked = ask(desk, isolated, monkeypatch, "In the Memo app, draw three lines", first, second, "done Drawn.", yes=True)
    assert desk.text == CODE + "\ncanvas.fill(2)" and answer == "Drawn."  # indentation and the \\n in the code untouched
    asked = [a for a in asked if "follow this plan" not in a]
    assert len(asked) == (1 if each_step else 0) and (not each_step or "run this code in Memo" in asked[0])
    shown = [e["args"] for e in events if e["type"] == "tool_call" and "import canvas" in e["args"]]
    assert len(shown) == 1 and "(3 lines)" in shown[0] and "range" not in shown[0]
    assert "canvas" not in pilot.recall("Memo", "draw three lines")  # what was typed isn't kept


REACHES = "import canvas\nimport os\nos.remove(\"a\")"


def test_code_that_reaches_outside_the_app_asks_every_time(desk, isolated, monkeypatch):  # noqa: F811
    out = "type <<<\n" + REACHES + "\n>>>\nlook"
    _, _, _, asked = ask(desk, isolated, monkeypatch, "In the Memo app, tidy up", "type <<<\n" + CODE + "\n>>>\nlook", out, out, "done Ok.", yes=True)
    assert len(asked) == 2 and "can reach your files, other programs or the internet (os, os.remove)" in asked[0] and asked[0] == asked[1]


def test_no_to_code_means_nothing_is_typed(desk, isolated, monkeypatch):  # noqa: F811
    _, _, brain, asked = ask(desk, isolated, monkeypatch, "In the Memo app, draw", "type <<<\n" + REACHES + "\n>>>\nkey cmd+s\ndone Ok.", "done You said no.")
    assert len(asked) == 1 and desk.text == "milk\nbread" and "Not allowed" in brain.got[1] and not desk.dialog


class Editor:
    """An editor that indents by itself, as most do, or one that doesn't."""

    def __init__(self, indents, *lines):
        self.lines, self.indents = list(lines) or [""], indents

    def type_text(self, text):
        assert len(text) <= 60 and "\n" not in text
        self.lines[-1] += text

    def key(self, k):
        last = self.lines[-1]
        if k == "return":
            own = last[:len(last) - len(last.lstrip())] + ("    " if last.rstrip().endswith((":", "{")) else "")
            self.lines.append(own if self.indents else "")
        elif k == "backspace":
            assert last.strip()  # among the spaces at the start of a line it may take four at once, or join it to the one before
            self.lines[-1] = last[:-1]
        elif k.endswith("backspace"):
            assert last and not last.strip()  # at the start of a line it would join it to the one before
            self.lines[-1] = ""


@pytest.mark.parametrize("indents", [True, False])
def test_code_comes_out_the_same_in_an_editor_that_indents_by_itself(indents):
    code = "def go(n):\n    for i in range(n):\n        print(i)\n\n    return n\n\ngo(3)  # " + "x" * 90 + "\nlast"
    e = Editor(indents)
    screenctl.type_lines(e, code)
    assert "\n".join(x.rstrip() for x in e.lines) == code


MORE = ["for s in (-1, 1):", "    boot(s)"]


@pytest.mark.parametrize("reads", [True, False])
@pytest.mark.parametrize("indents", [True, False])
@pytest.mark.parametrize("begins", ["return", "blank line"])
def test_more_code_below_an_indented_line_starts_where_it_should(monkeypatch, indents, reads, begins):
    """The editor goes on under "    boot(s)" with four spaces: everything up to the next loop belonged to the loop above it."""
    code = "# the ball\nball = add(1)\nfor x in (0, 1):\n    stripe(x)\nlight()"
    e = Editor(indents, *MORE)
    monkeypatch.setattr(screenctl, "_lines_in", lambda app: [eyes.letters(x) for x in e.lines] if reads else [])
    monkeypatch.setattr(screenctl, "settings", lambda: {"screen": True})
    monkeypatch.setattr(screenctl, "point_again", lambda *a: None)
    monkeypatch.setattr(screenctl, "check", lambda: False)
    monkeypatch.setattr(screenctl.time, "sleep", lambda s: None)
    monkeypatch.setitem(screenctl.STATE, "new_line", "")
    if begins == "return":
        e.key("return")
        screenctl.STATE["new_line"] = "canvas"
        screenctl.type_lines(e, code, "Canvas")
    else:
        screenctl.type_lines(e, "\n" + code, "Canvas")
    assert "\n".join(e.lines) == "\n".join([*MORE, code])


def test_text_put_into_a_line_doesnt_touch_what_stands_before_it(monkeypatch):
    e = Editor(True, "    total = ")
    monkeypatch.setattr(screenctl, "check", lambda: False)
    screenctl.type_lines(e, "add(1,\n            2)")
    assert e.lines == ["    total = add(1,", "            2)"]


def test_only_a_return_of_its_own_begins_a_line(canvas, monkeypatch):
    monkeypatch.setattr(canvas, "key", lambda k: None, raising=False)
    monkeypatch.setattr(canvas, "type_into", lambda app, text: "typed", raising=False)
    after = lambda *lines: (screenctl.run("Canvas", [screenctl.parse(x) if isinstance(x, str) else x for x in lines]), screenctl.STATE["new_line"])[1]
    assert after({"op": "key", "keys": "return"}) == "canvas"
    assert after({"op": "key", "keys": "return"}, {"op": "wait", "seconds": 0}) == "canvas"
    assert after({"op": "key", "keys": "return"}, {"op": "type", "text": "x"}) == ""
    assert after({"op": "key", "keys": "cmd+return"}) == "" and after({"op": "type", "text": "x\n"}) == "canvas"
    screenctl.reset()
    assert screenctl.STATE["new_line"] == ""


@pytest.mark.parametrize("editor", [True, False])
def test_long_text_goes_on_only_once_its_beginning_shows(canvas, monkeypatch, editor):
    """Over a drawing, every letter would be a shortcut: "x" deletes."""
    typed = []
    monkeypatch.setattr(canvas, "type_text", lambda t: typed.append(t), raising=False)
    monkeypatch.setattr(canvas, "key", lambda k: typed.append(k), raising=False)
    monkeypatch.setattr(screenctl.time, "sleep", lambda s: None)
    monkeypatch.setattr(eyes, "read", lambda picture, size: [label("Export", 100, 50)] + (
        [label("import", 300, 200), label("canvas", 380, 201)] if editor and typed else []))
    if editor:
        screenctl.type_lines(canvas, "import canvas\ncanvas.draw()", "Canvas")
        bs = "cmd+backspace" if sys.platform == "darwin" else "ctrl+backspace"
        assert "".join(typed) == f"import canvasreturn {bs}canvas.draw()"
    else:
        with pytest.raises(desktopctl.DesktopError, match="isn't a text field"):
            screenctl.type_lines(canvas, "import canvas\ncanvas.draw()", "Canvas")
        assert typed == ["import canvas"]


def test_typing_a_long_paragraph_can_be_stopped_and_interrupted(canvas, monkeypatch):
    typed, back = [], []

    def type_text(text):
        typed.append(text)
        if len(typed) == 3:
            screenctl.stop("you pressed Esc twice")
    monkeypatch.setattr(canvas, "type_text", type_text, raising=False)
    monkeypatch.setattr(screenctl, "_lines_in", lambda app: [])
    monkeypatch.setattr(screenctl, "point_again", lambda app, plat: back.append("pointer"))
    monkeypatch.setattr(screenctl, "in_front_again", lambda app, plat: back.append("app"))
    with pytest.raises(screenctl.Stopped, match="Esc twice"):
        screenctl.type_lines(canvas, "A long story. " * 40)
    assert len(typed) == 3 and len("".join(typed)) == 180
    screenctl.reset()
    typed.clear()
    monkeypatch.setattr(canvas, "type_text", typed.append, raising=False)
    monkeypatch.setattr(screenctl, "check", lambda: len(typed) == 2)  # you had the mouse for a moment: the app and the pointer are fetched again
    screenctl.type_lines(canvas, "A long story. " * 40, "Canvas")
    assert "".join(typed) == "A long story. " * 40 and back == ["app", "pointer"]


def test_text_from_a_picture_may_be_a_letter_off():
    assert eyes.says("limportbpym4", "import bpy, ma") and eyes.says("viewtextimportcanvas", "import canvas")
    assert not eyes.says("importantnews", "import bpy, ma") and not eyes.says("", "import") and not eyes.says("abc", " ,")


def test_half_a_block_is_never_typed(desk, isolated, monkeypatch):  # noqa: F811
    _, _, brain, asked = ask(desk, isolated, monkeypatch, "In the Memo app, draw", "type <<<\nimport canvas\ncanvas.cl", "done Sorry.", yes=True)
    assert desk.text == "milk\nbread" and asked == [] and "never ended" in brain.got[1]


@pytest.mark.parametrize("app, text, risk", [
    ("Some 3D App", "import scene\nscene.add()", True), ("Some 3D App", "Cube 7", False), ("Some Editor", "x = draw(3)", True),
    ("Some Editor", "Dear Sam,\n\nsee you at 5 (or later). Bring cake!\n\nBest, Kim", False), ("Notes", "import scene", False),
    ("Microsoft Excel", "=SUM(A1:A9)", False), ("Microsoft Excel", "Sub Go()\n  Range(\"A1\").Value = 1\nEnd Sub", True),
    ("Some Console", "rm -rf build", True), ("Some Editor", "Plan: grow = more users", False),
])
def test_code_is_told_from_text(app, text, risk):
    assert bool(desktopctl.runs_there(app, text)) is risk


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS only")
def test_pasting_puts_back_what_you_had_copied(monkeypatch):
    from AppKit import NSPasteboard

    from argus import macax

    mine, seen = NSPasteboard.pasteboardWithUniqueName(), []  # not the clipboard you use
    mine.setString_forType_("copied before", "public.utf8-plain-text")
    keys = type("P", (), {"key": lambda self, k: seen.append((k, str(mine.stringForType_("public.utf8-plain-text"))))})()
    monkeypatch.setattr(screenctl, "_PLATFORM", keys)
    monkeypatch.setattr(macax.time, "sleep", lambda s: None)
    assert macax.paste("def go():\n    pass", board=mine) == "pasted"
    assert seen == [("cmd+v", "def go():\n    pass")] and str(mine.stringForType_("public.utf8-plain-text")) == "copied before"
