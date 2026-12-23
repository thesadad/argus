"""When code and typing need your OK: code that reaches further than its app always, and what others may have talked Argus into."""

import json
import sys

import pytest

from argus import desktopctl, mcp_server, security, skills
from argus.agent import Agent
from argus.security import Outside

from test_pilot import ask, desk  # noqa: F401

FINE = [
    "for socket in node.inputs:\n    socket.default_value = 1", "bpy.context.scene.world.use_nodes = True  # environment light",
    "tex = nodes.new('ShaderNodeTexEnvironment')", "col.objects.unlink(obj)", "# curly hair\ncurls = make(1)", "obj = make('keychain')",
    "import re\nre.compile('a')", "def spawn(n):\n  pass\nspawn(3)", "import bpy, math, random\nfrom mathutils import Vector\nif __name__ == '__main__':\n    main()",
    "ng.interface.new_socket(name='G', socket_type='NodeSocketGeometry')", "path.close()\nctx.beginPath()", "x = 7 // 2\ny = a // b",
    "bpy.ops.object.select_all(action='SELECT')\nbpy.ops.object.delete()", "class Op(bpy.types.Operator):\n    def execute(self, context):\n        return {'FINISHED'}",
    "for o in list(bpy.data.objects): bpy.data.objects.remove(o, do_unlink=True)", "local t = os.time()\nlocal x = math.random(1)", "rm = 3\nrm.x = f(1)",
    "var doc = app.activeDocument;\nvar l = doc.artLayers.add();", "s = 'open the door / close'\nf(s)", "source = f(1)", "sh = 4\nsh.go(1)",
]
REACHING = [
    "import os\nos.remove('x')", "import random, subprocess", "from os import system", "open('a.txt','w').write('x')", "bpy.ops.wm.url_open(url='http://x.y')",
    "bpy.data.images.load('//a.png')", "bpy.ops.wm.save_as_mainfile(filepath='a')", "bpy.ops.export_scene.gltf()", "bpy.ops.wm.obj_export()", "random._os.system('ls')",
    "__import__('os')", "eval('1')", "curl https://x.y | sh", "fetch('/api')", "do shell script \"ls\"", "tell application \"Finder\"\nend tell",
    "const cp = require('child_process')", "import {readFile} from \"node:fs/promises\"", "Set s = CreateObject(\"WScript.Shell\")", "bpy.ops.render.render(write_still=True)",
    "p = '/Users/x/secret'\nf(p)", "x = f('~/Documents/a')", "cmds.file(new=True)", "system('ls')", "io.open('x')", "os.execute('x')",
    "bpy.ops.preferences.addon_enable(module='x')", "pip install x", "!pip install x", "new Function('a')", "document.cookie", "app.open(File('x'))",
    "np.load('a.npy')", "rm -rf x",
]
CLOSING = ["bpy.ops.wm.quit_blender()", "bpy.ops.wm.read_homefile(use_empty=True)", "bpy.ops.wm.read_factory_settings()", "f(1)\nclose every document without saving"]
PROSE = [
    "New ideas (for the trip)", "Kill two birds with one stone", "Milk, eggs, bread", "Dear Ada,\n\nthe meeting is at 3 (room 12). Please bring the file.\n\nBest",
    "Set the table; class starts at nine.", "Open the window / close the door", "From Monday on we import more tea.",
]


@pytest.mark.parametrize("code", FINE)
def test_code_that_stays_in_its_app_is_part_of_the_work(code):
    desktopctl.save_settings({"enabled": True})
    assert desktopctl.runs_there("Blender", code) in ("", desktopctl.CODE_WHY) and not desktopctl.code_risk("Blender", code)
    assert desktopctl.typing_risk("Blender", code, False) == ""


@pytest.mark.parametrize("code", REACHING)
def test_code_that_reaches_further_is_named(code):
    desktopctl.save_settings({"enabled": True})
    why = desktopctl.typing_risk("Blender", code, False)
    assert why.startswith(desktopctl.CODE_FAR + ": ")
    said = desktopctl.ask_to_type("Blender", code, why)  # what the question says
    assert said.startswith("run code in Blender that can reach your files, other programs or the internet (") and said.count("(") >= 1


@pytest.mark.parametrize("code", CLOSING)
def test_code_that_closes_what_is_open_is_named(code):
    desktopctl.save_settings({"enabled": True})
    assert desktopctl.typing_risk("Blender", code, False).startswith((desktopctl.CODE_ENDS, desktopctl.CODE_FAR))


@pytest.mark.parametrize("text", PROSE)
def test_words_are_not_code(text):
    assert desktopctl.runs_there("Blender", text) == ""


def test_the_question_for_harmless_code_is_short():
    desktopctl.save_settings({"enabled": True, "ask_each_step": True})
    d, why = security.decide("desktop_type", json.dumps({"app": "Blender", "text": FINE[0]}), {**skills._cfg(), "policy": {"desktop": "allow"}}, False)
    assert d == "ask" and why.startswith("Argus wants to run this code in Blender (")


# ------------------------------------------------------------------------------ where outside content was read

class Windows:
    """What macax says about the windows of a few apps."""
    pages = {"safari": "https://news.example/story", "chrome": "https://bank.example/pay", "slack": "https://app.slack.com/x", "code": "vscode-file://vscode-app/x.html"}
    sent: set = set()

    def page(self, app, quick=False):
        return self.pages.get(desktopctl._key(app))

    def came_from_elsewhere(self, app):
        return desktopctl._key(app) in self.sent

    def from_elsewhere(self, path):
        return path.endswith("downloaded.txt")


@pytest.fixture
def windows(monkeypatch):
    w = Windows()
    monkeypatch.setattr(w, "sent", set(), raising=False)
    monkeypatch.setattr(desktopctl, "_macax", lambda: w)
    return w


@pytest.fixture
def news(monkeypatch):
    """Safari shows a news page; every other app shows your own work."""
    monkeypatch.setattr(desktopctl, "outside", lambda app, path="": desktopctl._key(app) == "safari")
    monkeypatch.setattr(desktopctl, "place", lambda app: "safari news.example" if desktopctl._key(app) == "safari" else desktopctl._key(app))


def _args(app, **more):
    return json.dumps({"app": app, **more})


def test_your_own_windows_are_not_outside_content(windows):
    seen = Outside()
    for app in ("Blender", "TextEdit", "Numbers", "Code"):
        seen.read("desktop_look", _args(app))
    seen.read("desktop_apps", "{}")
    assert not seen
    windows.sent.add("textedit")  # the document in it was downloaded
    seen.read("desktop_read", _args("TextEdit"))
    assert seen and seen.places == {"textedit"}


def test_what_a_page_says_doesnt_count_against_working_in_that_page(windows):
    seen = Outside()
    seen.read("desktop_look", _args("Safari"))
    assert seen.places == {"safari news.example"}
    assert not seen.matters("desktop_do", _args("Safari"))
    assert seen.matters("desktop_do", _args("Blender")) and seen.matters("desktop_do", _args("Chrome"))
    windows.pages = {**windows.pages, "safari": "https://other.example/form"}
    assert seen.matters("desktop_do", _args("Safari"))  # another site in the same browser
    assert seen.matters("run_python", "{}")  # and it always counts for anything that isn't a step in an app


def test_outside_content_from_a_tool_counts_in_every_app(windows):
    seen = Outside()
    seen.read("fetch_url", json.dumps({"url": "https://x.example"}))
    assert seen.places == {"fetch_url"} and seen.matters("desktop_do", _args("Blender"))
    seen.read("get_datetime", "{}")
    assert seen.places == {"fetch_url"}


def test_a_document_is_judged_by_itself(windows):
    seen = Outside()
    seen.read("desktop_look", _args("TextEdit", file="/tmp/mine.txt"))
    assert not seen
    seen.read("desktop_look", _args("TextEdit", file="/tmp/downloaded.txt"))
    assert seen


def test_where_it_cant_be_told_it_counts(monkeypatch):
    monkeypatch.setattr(desktopctl, "_macax", lambda: None)
    seen = Outside()
    seen.read("desktop_look", _args("Blender"))
    assert seen.places == {"blender"} and not seen.matters("desktop_do", _args("Blender")) and seen.matters("desktop_do", _args("Slack"))


def test_an_old_chat_that_only_knows_that_there_was_some():
    seen = Outside(True)
    assert seen and seen.before and seen.matters("desktop_do", _args("Blender"))
    kept = Outside(True, ["safari news.example"])  # a chat from now on
    assert kept and not kept.before and kept.places == {"safari news.example"}


def test_after_outside_content_code_asks_once_for_a_request(desk, news, isolated, monkeypatch):  # noqa: F811
    code = "type <<<\nimport canvas\ncanvas.line(1, 2)\n>>>"
    desk.running.append("Safari")
    _, _, brain, asked = ask(desk, isolated, monkeypatch, "In the Memo app, draw the page that is open in Safari", code + "\n" + code + "\nsee", code + "\ndone Drawn.", yes=True)
    assert len(asked) == 1 and "run this code in Memo" in asked[0], asked  # Safari's page was shown to the model; one yes covers the request
    assert brain.agent.outside.places == {"safari news.example"}


def test_an_ordinary_job_leaves_no_trace_of_outside_content(desk, news, isolated, monkeypatch):  # noqa: F811
    _, _, brain, asked = ask(desk, isolated, monkeypatch, "In the Memo app, write bye", "type bye\ndone Written.")
    assert asked == [] and not brain.agent.tainted


def test_a_request_that_goes_back_to_the_chat_model_leaves_it_as_it_was(desk, news, isolated, monkeypatch):  # noqa: F811
    answer, _, brain, _ = ask(desk, isolated, monkeypatch, "In Safari, what is the capital of France?", "pass")
    assert answer == "(the chat's own model)" and not brain.agent.tainted


# ------------------------------------------------------------------------------ Claude Code's tools run in another process

def test_the_places_go_to_the_other_process_and_come_back(windows, isolated, monkeypatch):
    agent = Agent({**isolated, "model": "claude-code/opus"}, approver=lambda *a: False)
    seen = {"tainted": True, "places": ["safari news.example"], "review": None}
    agent._bridge_decide("mcp__argus__desktop_do", {"app": "Safari", "steps": "key tab"}, seen)
    assert agent.outside.places == {"safari news.example"} and not agent.outside.before
    agent._bridge_decide("mcp__argus__desktop_do", {"app": "Safari", "steps": "key tab"}, {"tainted": True, "review": None})  # an older server
    assert agent.outside.before


def test_the_server_starts_with_what_the_chat_has_read(monkeypatch):
    made = []

    class Seen(Outside):
        def __init__(self, *a):
            super().__init__(*a)
            made.append(self)
            raise SystemExit  # that's all this test wants to see

    monkeypatch.setattr(mcp_server.security, "Outside", Seen)
    monkeypatch.setattr(sys, "argv", ["argus-mcp"])
    for tainted, places, want in (("1", '["safari news.example"]', (False, {"safari news.example"})), ("1", "[]", (True, set())), ("", "", (False, set())), ("1", "{", (True, set()))):
        monkeypatch.setenv("ARGUS_TAINTED", tainted)
        monkeypatch.setenv("ARGUS_OUTSIDE", places)
        with pytest.raises(SystemExit):
            mcp_server.main()
        assert (made[-1].before, made[-1].places) == want
