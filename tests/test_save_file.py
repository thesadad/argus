"""Argus saves the files it writes ("save the game in /download") instead of telling the user to copy code: only
text files that don't run code, only in its own folder or Downloads, Desktop and Documents, and never over a file."""
import json

import pytest

from argus import documents, security, skills

GAME = "<!DOCTYPE html>\n<html><body><canvas id=game></canvas><script>let score = 0;</script></body></html>\n"


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    for f in ("Downloads", "Desktop", "Documents"):
        (h / f).mkdir(parents=True)
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("USERPROFILE", str(h))  # Windows
    skills.configure({**skills._cfg(), "output_dir": str(tmp_path / "out")})
    return h


@pytest.mark.parametrize("folder, filename, where", [
    ("/download", "bouncing-ball.html", "Downloads"),  # the user's own words
    ("Downloads", "bouncing-ball.html", "Downloads"),
    ("~/Downloads/", "bouncing-ball.html", "Downloads"),
    ("my downloads folder", "bouncing-ball.html", "Downloads"),
    ("download folder", "bouncing-ball.html", "Downloads"),
    ("", "~/Downloads/bouncing-ball.html", "Downloads"),  # a small model put the folder in the name
    ("the desktop", "bouncing-ball.html", "Desktop"),
    ("Documents", "bouncing-ball.html", "Documents"),
])
def test_saves_where_the_user_asked(home, folder, filename, where):
    out = documents.save_file(filename, GAME, folder=folder)
    assert (home / where / "bouncing-ball.html").read_text() == GAME
    assert f"Saved a web page ({len(GAME)} bytes): ~/{where}/bouncing-ball.html" in out.replace("\\", "/")
    assert "double-click the file" in out and "/api/files/" not in out  # the web app only serves Argus' folder


def test_a_full_path_to_downloads_works_too(home):
    documents.save_file("game.html", GAME, folder=str(home / "Downloads"))
    assert (home / "Downloads" / "game.html").exists()


def test_with_no_folder_it_goes_to_the_argus_folder_with_a_link(home, tmp_path):
    out = documents.save_file("notes.md", "# Ideas\n- a star catcher\n")
    assert (tmp_path / "out" / "notes.md").read_text() == "# Ideas\n- a star catcher\n"
    assert "Saved a note" in out and "Download: [/api/files/notes.md](/api/files/notes.md)" in out


def test_it_never_replaces_a_file(home):
    (home / "Downloads" / "game.html").write_text("mine")
    out = documents.save_file("game.html", GAME, folder="Downloads")
    assert (home / "Downloads" / "game.html").read_text() == "mine"
    saved = [p for p in (home / "Downloads").iterdir() if p.name != "game.html"]
    assert len(saved) == 1 and saved[0].read_text() == GAME and saved[0].name in out


@pytest.mark.parametrize("name", ["run.sh", "Start.command", "tool.py", "Thing.app", "setup.exe", "do.scpt", "x.bat"])
def test_files_that_run_code_are_refused(home, name):
    assert "Not saved: Argus doesn't save" in documents.save_file(name, "echo hi\n", folder="Downloads")
    assert list((home / "Downloads").iterdir()) == []


@pytest.mark.parametrize("folder", ["/etc", "~/Library/LaunchAgents", "Downloads/games", "/Volumes/USB"])
def test_other_folders_are_refused(home, folder):
    assert "Not saved: Argus saves files in your Argus folder" in documents.save_file("a.txt", "hi", folder=folder)


def test_secrets_and_empty_files_are_refused(home):
    assert "looks like a secret (AWS_KEY)" in documents.save_file("keys.txt", "AKIA" + "ABCDEFGHIJKLMNOP")
    assert documents.save_file("empty.txt", "  \n") == "Not saved: the content is empty."


def test_a_missing_folder_falls_back_to_the_argus_folder(home, tmp_path):
    (home / "Desktop").rmdir()
    out = documents.save_file("game.html", GAME, folder="Desktop")
    assert "Not in Desktop: there's no such folder. Saved in your Argus folder instead." in out
    assert (tmp_path / "out" / "game.html").exists() and "/api/files/game.html" in out


def test_a_name_without_extension_and_fenced_code(home):
    out = documents.save_file("Star Catcher", "```html\n" + GAME + "```", folder="Downloads")
    assert (home / "Downloads" / "Star_Catcher.html").read_text() == GAME.rstrip("\n") and "web page" in out


def test_a_script_file_is_refused_on_windows(home, monkeypatch):
    monkeypatch.setattr("sys.platform", "win32")
    assert "runs when it's double-clicked" in documents.save_file("game.js", "let x = 1;", folder="Downloads")


def test_open_in_follows_the_desktop_rules(home):
    assert "working in apps is off" in documents.save_file("game.html", GAME, open_in="Safari")


def test_saving_outside_argus_asks_after_reading_outside_content(home):
    cfg = skills._cfg()
    desk = json.dumps({"filename": "page.html", "content": GAME, "folder": "Desktop"})
    assert security.decide("save_file", desk, cfg, False)[0] == "allow"
    decision, why = security.decide("save_file", desk, cfg, True)
    assert decision == "ask" and "Desktop folder" in why
    mine = json.dumps({"filename": "page.html", "content": GAME})  # Argus' own folder, like make_pdf
    assert security.decide("save_file", mine, cfg, True)[0] == "allow"


def _agent(cfg, *texts):
    from argus.agent import Agent

    a = Agent({**cfg, "model": "ollama_chat/qwen3:4b"}, approver=None)
    a.messages = [{"role": "user" if i % 2 == 0 else "assistant", "content": t} for i, t in enumerate(texts)]
    return a


def test_small_models_always_have_it_and_are_told_they_can_save(isolated):
    a = _agent(isolated, "make a small browser game. something fun with minimal effort", "Here's a game: ...",
               "save it as a game name in the /download", "Copy the code into a file...", "you do it")
    assert "save_file" in {t["function"]["name"] for t in a._relevant_tools(skills.tool_schemas(a.cfg))}
    prompt = a.system()
    assert "You can create files on the user's computer: save_file" in prompt and "make_pptx for documents" in prompt
    assert "Don't say you can't create files." in prompt


def test_no_such_promise_when_the_tool_is_off(isolated):
    assert "You can create files" not in _agent({**isolated, "disabled_tools": ["save_file"]}, "hi").system()
    team = {**isolated, "team_agent": "sales", "only_tools": ["make_pdf", "web_search"]}
    assert "You can create files" not in _agent(team, "hi").system()


def test_with_claude_code_argus_decides_each_save(isolated, home):
    from argus.agent import Agent

    prompts = []
    a = Agent({**isolated, "model": "claude-code"}, approver=lambda name, args, reason: prompts.append(reason) or True)
    desk = {"filename": "page.html", "content": GAME, "folder": "Desktop"}
    assert a._bridge_decide("mcp__argus__save_file", desk) is True and prompts == []  # no prompt for an ordinary save
    a.tainted = True
    assert a._bridge_decide("mcp__argus__save_file", desk) is True and "Desktop folder" in prompts[0]
    assert a._bridge_decide("mcp__argus__save_file", {"filename": "page.html", "content": GAME}) is True
    assert len(prompts) == 1  # Argus' own folder never asks


# --------------------------------------------------------------------------- a drawing is looked at before it's done

DRAWING = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 200"><circle cx="50" cy="50" r="40" fill="#f00"/></svg>'


@pytest.fixture
def drawn(home, tmp_path, monkeypatch):
    """Saving drawings for a model that can see; the pictures and the app they're opened in are stand-ins."""
    from argus import business

    opened, pictures = [], []

    def picture(path):
        pictures.append(path.read_text())
        p = tmp_path / f"drawing-{len(pictures)}.png"
        p.write_bytes(b"png")
        return p
    monkeypatch.setattr(documents, "_picture_of", picture)
    monkeypatch.setattr(documents, "_open_in", lambda app, path: opened.append((app, path.name)) or f"It's open in {app}.")
    monkeypatch.setattr(documents, "_DRAFTS", {})
    business.set_context(sees=True)
    yield {"opened": opened, "pictures": pictures, "folder": home / "Downloads"}
    business.set_context()


def test_a_drawing_is_looked_at_before_it_is_opened(drawn):
    out = documents.save_file("cat.svg", DRAWING, folder="Downloads", open_in="Inkscape")
    assert "Saved an image" in out and "\nImage saved: " in out and "correct=true" in out
    assert "not open in Inkscape yet" in out and 'desktop_open with app "Inkscape"' in out and drawn["opened"] == []
    better = DRAWING.replace("#f00", "#0f0")
    out = documents.save_file("cat.svg", better, folder="Downloads", open_in="Inkscape", correct=True)
    assert drawn["opened"] == [("Inkscape", "cat.svg")] and "It's open in Inkscape." in out and "not open" not in out
    assert [p.name for p in drawn["folder"].iterdir()] == ["cat.svg"] and (drawn["folder"] / "cat.svg").read_text() == better
    documents.save_file("cat.svg", DRAWING, folder="Downloads", correct=True)  # you may have it open: from now on it's yours
    assert (drawn["folder"] / "cat.svg").read_text() == better and len(list(drawn["folder"].iterdir())) == 2


def test_a_correction_never_replaces_what_you_have(drawn):
    f = drawn["folder"] / "cat.svg"
    f.write_text("mine")
    documents.save_file("cat.svg", DRAWING, folder="Downloads", correct=True)
    assert f.read_text() == "mine" and len(list(drawn["folder"].iterdir())) == 2
    first = next(p for p in drawn["folder"].iterdir() if p != f)
    documents.save_file("cat.svg", DRAWING.replace("40", "30"), folder="Downloads", correct=True)
    assert 'r="30"' in first.read_text() and f.read_text() == "mine"  # Argus' own version, whatever name it got
    first.write_text("changed by you")
    documents.save_file("cat.svg", DRAWING, folder="Downloads", correct=True)
    assert first.read_text() == "changed by you" and len(list(drawn["folder"].iterdir())) == 3
    for d in documents._DRAFTS.values():
        d["at"] -= documents.DRAFT_FOR + 1  # an hour later it's one of your files
    documents.save_file("cat.svg", DRAWING, folder="Downloads", correct=True)
    assert len(list(drawn["folder"].iterdir())) == 4


def test_a_correction_finds_the_first_version(drawn, home):
    (drawn["folder"] / "cat.svg").write_text("mine")
    out = documents.save_file("cat.svg", DRAWING, folder="Downloads")
    first = next(p for p in drawn["folder"].iterdir() if p.name != "cat.svg")
    assert f'as "{first.name}" with correct=true' in out
    documents.save_file(first.name, DRAWING.replace("40", "30"), folder="Downloads", correct=True)  # by the name it got
    assert 'r="30"' in first.read_text() and len(list(drawn["folder"].iterdir())) == 2
    call = {"filename": "cat.svg", "content": DRAWING.replace("40", "20"), "correct": True}  # it left the folder out this time
    assert documents.save_outside(json.dumps(call)) == "Downloads"  # so it asks, or doesn't, like the first time
    documents.save_file(**call)
    assert 'r="20"' in first.read_text() and len(list(drawn["folder"].iterdir())) == 2
    assert documents.save_outside(json.dumps({**call, "correct": False})) == ""  # a new file goes to the Argus folder


def test_the_next_request_doesnt_replace_the_last_drawing(drawn):
    from argus import business

    business.set_context(sees=True, turn="draw a cat")
    documents.save_file("cat.svg", DRAWING)
    business.set_context(sees=True, turn="draw another cat")
    out = documents.save_file("cat.svg", DRAWING.replace("40", "30"), correct=True)  # models say "correct" for a first version, too
    assert (documents.output_dir() / "cat.svg").read_text() == DRAWING and "cat.svg:" not in out
    assert len(list(documents.output_dir().glob("cat*.svg"))) == 2


def test_two_drawings_with_one_name_stay_apart(drawn):
    documents.save_file("cat.svg", DRAWING, folder="Downloads")  # one chat
    documents.save_file("cat.svg", DRAWING.replace("40", "30"), folder="Downloads")  # and another, at the same time
    second = next(p for p in drawn["folder"].iterdir() if p.name != "cat.svg")
    documents.save_file(second.name, DRAWING.replace("40", "31"), folder="Downloads", correct=True)
    assert (drawn["folder"] / "cat.svg").read_text() == DRAWING and 'r="31"' in second.read_text()
    documents.save_file("cat.svg", DRAWING.replace("40", "32"), folder="Downloads", correct=True)  # which of them? A new file, then
    assert (drawn["folder"] / "cat.svg").read_text() == DRAWING and 'r="31"' in second.read_text() and len(list(drawn["folder"].iterdir())) == 3


def test_it_doesnt_correct_a_drawing_forever(drawn):
    asked = []
    for n in range(5):
        asked.append("Compare it" in documents.save_file("cat.svg", DRAWING.replace("40", str(40 + n)), folder="Downloads", correct=n > 0))
    assert asked == [True, True, True, False, False] and len(drawn["pictures"]) == 5


def test_a_model_that_cant_see_opens_the_drawing_right_away(drawn):
    from argus import business

    business.set_context()
    out = documents.save_file("cat.svg", DRAWING, folder="Downloads", open_in="Inkscape")
    assert drawn["opened"] == [("Inkscape", "cat.svg")] and "Compare it" not in out and "Image saved: " in out  # you see it in the chat


def test_a_broken_drawing_isnt_saved(drawn):
    out = documents.save_file("cat.svg", DRAWING.replace("/></svg>", ""), folder="Downloads")
    assert out.startswith("Not saved: the drawing is broken (") and list(drawn["folder"].iterdir()) == []
    assert "there's no <svg> in it" in documents.save_file("cat.svg", "<p>a cat</p>", folder="Downloads")


def test_the_picture_of_a_drawing_reaches_the_model(home, tmp_path, monkeypatch):
    """The real picture on a Mac: red where the circle is, white paper elsewhere. Elsewhere there's no picture, only the file."""
    import sys
    import time

    since = time.time()
    out = documents.save_file("cat.svg", DRAWING, folder="Downloads")
    if sys.platform != "darwin":
        assert "Image saved" not in out
        return
    (picture,) = skills.pictures_taken("save_file", out, since)
    from PIL import Image

    im = Image.open(picture).convert("RGB")
    assert im.size == (1000, 500) and im.getpixel((900, 400)) == (255, 255, 255)
    r, g, b = im.getpixel((125, 125))
    assert r > 200 and g < 60 and b < 60
