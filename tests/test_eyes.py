"""Reading the text in a picture of a window (eyes.py), and working in apps that draw their own window with it."""
import contextlib
import sys

import pytest

from argus import desktopctl, eyes, pilot, screenctl

from test_pilot import Screen, ask, desk  # noqa: F401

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


def test_buttons_are_clicked_by_the_words_on_them(canvas, desk, isolated, monkeypatch):  # noqa: F811
    answer, _, brain, asked = ask(desk, isolated, monkeypatch, "Export it in Canvas", "click \"Export\"\ndone Exported.")
    assert canvas.clicks == [(100, 50)] and answer == "Exported." and asked == []
    assert "Words in the picture, each with its middle: Export (100 50) · Delete (300 50)" in brain.got[0]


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


def test_a_block_is_typed_exactly_and_code_asks_once(desk, isolated, monkeypatch):  # noqa: F811
    first = "key cmd+n\ntype <<<\n" + CODE + "\n>>>\nlook"
    second = "type <<<\n\ncanvas.fill(2)\n>>>\nsee"
    answer, events, brain, asked = ask(desk, isolated, monkeypatch, "In the Memo app, draw three lines", first, second, "done Drawn.", yes=True)
    assert desk.text == CODE + "\ncanvas.fill(2)" and answer == "Drawn."  # indentation and the \\n in the code untouched
    assert len(asked) == 1 and desktopctl.CODE_WHY in asked[0]
    shown = [e["args"] for e in events if e["type"] == "tool_call" and "import canvas" in e["args"]]
    assert len(shown) == 1 and "(3 lines)" in shown[0] and "range" not in shown[0]
    assert "canvas" not in pilot.recall("Memo", "draw three lines")  # what was typed isn't kept


def test_code_that_reaches_outside_the_app_asks_every_time(desk, isolated, monkeypatch):  # noqa: F811
    out = "type <<<\nimport canvas\nimport os\nos.remove(\"a\")\n>>>\nlook"
    _, _, _, asked = ask(desk, isolated, monkeypatch, "In the Memo app, tidy up", "type <<<\n" + CODE + "\n>>>\nlook", out, out, "done Ok.", yes=True)
    assert len(asked) == 3 and "reaches outside Memo: import os, os.remove" in asked[1] and asked[1] == asked[2]


def test_no_to_code_means_nothing_is_typed(desk, isolated, monkeypatch):  # noqa: F811
    _, _, brain, asked = ask(desk, isolated, monkeypatch, "In the Memo app, draw", "type <<<\n" + CODE + "\n>>>\nkey cmd+s\ndone Ok.", "done You said no.")
    assert len(asked) == 1 and desk.text == "milk\nbread" and "Not allowed" in brain.got[1] and not desk.dialog


class Editor:
    """An editor that indents by itself, as most do, or one that doesn't."""

    def __init__(self, indents):
        self.lines, self.indents = [""], indents

    def type_text(self, text):
        assert len(text) <= 60 and "\n" not in text
        self.lines[-1] += text

    def key(self, k):
        last = self.lines[-1]
        if k == "return":
            own = last[:len(last) - len(last.lstrip())] + ("    " if last.rstrip().endswith((":", "{")) else "")
            self.lines.append(own if self.indents else "")
        elif k.endswith("backspace"):
            assert last and not last.strip()  # at the start of a line it would join it to the one before
            self.lines[-1] = ""


@pytest.mark.parametrize("indents", [True, False])
def test_code_comes_out_the_same_in_an_editor_that_indents_by_itself(indents):
    code = "def go(n):\n    for i in range(n):\n        print(i)\n\n    return n\n\ngo(3)  # " + "x" * 90 + "\nlast"
    e = Editor(indents)
    screenctl.type_lines(e, code)
    assert "\n".join(x.rstrip() for x in e.lines) == code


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
        assert "".join(typed) == "import canvasreturncanvas.draw()"
    else:
        with pytest.raises(desktopctl.DesktopError, match="isn't a text field"):
            screenctl.type_lines(canvas, "import canvas\ncanvas.draw()", "Canvas")
        assert typed == ["import canvas"]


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
