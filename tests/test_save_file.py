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
    assert f"Saved a web page ({len(GAME)} bytes): ~/{where}/bouncing-ball.html" in out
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
