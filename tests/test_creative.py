"""Creative work (drawing, design, 3D) goes to Claude Haiku, which is several times faster: which requests count, who does them, and what
happens when Claude Code is too old for the newest Haiku. Nothing here calls a model."""

import json
import stat
import sys

import pytest

from argus import desktopctl, models, pilot, router
from argus.agent import Agent

HAIKU = "claude-code/claude-haiku-9-9"


@pytest.fixture(autouse=True)
def newest(isolated, monkeypatch):
    monkeypatch.setattr(models, "_newest_claudes", lambda: {"haiku": "claude-haiku-9-9", "opus": "claude-opus-9-9"})
    monkeypatch.setattr(models, "_TOO_NEW", set())


@pytest.mark.parametrize("text", [
    "Draw Leo Messi as a cartoon character in Inkscape.", "Hey Argus, please draw a house", "can you paint a sunset?", "design a logo for my bakery",
    "Open Blender and make a 3D character while I watch", "Make an SVG drawing of a red apple with a leaf.", "create a birthday card for my sister",
    "build me a small cartoon mascot", "make a picture of a cat", "In Krita, sketch a tree", "I want you to design a poster for the concert",
    "Zeichne ein Haus", "Dessine un chat", "I'm planning a party. Create a flyer for it", "make a poster with a list of our events",
    "একটা বিড়াল আঁকো", "একটা লোগো ডিজাইন করো", "আঁকো একটা বিড়াল"])
def test_drawing_and_designing_is_creative(text):
    assert router.creative(text)


@pytest.mark.parametrize("text", [
    "", "what's the weather tomorrow?", "how do I draw a circle in Inkscape?", "add a note that says buy milk", "draw up a contract for the flat",
    "draw a conclusion from these numbers", "design a database schema for orders", "design a small workflow for invoices", "make a small web page with a stopwatch",
    "write a poem about rain", "make a presentation about our sales", "make the font bigger", "open my drawing", "which model is best?", "Should I draw it again?",
    "remind me to buy milk and paint the fence", "add to my list: buy milk and paint the fence", "male voices are lower than female ones",
    "Summarize this email: we have to create a new logo for the shop.", "কিভাবে ছবি আঁকব?"])
def test_the_rest_is_not(text):
    assert not router.creative(text)


def test_in_an_app_building_something_new_is_creative_but_a_note_is_not():
    assert router.creative("build a snowman in Blender", in_app=True) and router.creative("make a wooden chair in FreeCAD", in_app=True)
    for text in ("make a new note in Notes", "create an event for tomorrow at 9", "make a new folder called Trips", "create a budget sheet in Numbers",
                 "in Numbers make a table with 3 columns"):
        assert not router.creative(text, in_app=True), text
    assert not router.creative("build a snowman")  # with no app it could be a question for the chat


def test_a_change_goes_on_with_the_drawing():
    assert router.creative("make him taller", ["draw Leo Messi as a cartoon"]) and router.creative("and add a ball", ["bigger", "draw a dog"])
    assert not router.creative("make him taller", ["who is Leo Messi?"]) and not router.creative("what does it show?", ["draw a dog"])
    assert router.creative("now add a ball", ["bigger", "make it brown", "draw a dog"])  # one change after the other
    assert not router.creative("add milk to my list", ["draw a dog"]) and not router.creative("make it bold", ["what's on my list?", "thanks", "draw a dog"])


def test_haiku_does_it_only_where_claude_would_have():
    assert router.creative_model("claude-code/opus") == HAIKU and router.creative_model("claude-code") == HAIKU
    assert router.creative_model("openai/gpt-big") == "openai/gpt-big" and router.creative_model("ollama_chat/qwen3:4b") == "ollama_chat/qwen3:4b"
    desktopctl.save_settings({"fast_creative": False})
    assert router.creative_model("claude-code/opus") == "claude-code/opus"


def _runs(agent, monkeypatch):
    runs = []

    def run(exe, text, model, answer, handoff=False, fast_next=False):
        runs.append((model, fast_next))
        yield {"type": "text", "text": "ok"}

    monkeypatch.setattr(agent, "_claude_run", run)
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/claude")
    return runs


def test_in_the_chat_a_drawing_goes_to_haiku_and_the_rest_stays(isolated, monkeypatch):
    agent = Agent({**isolated, "model": "claude-code/opus", "understand": "off"})
    runs = _runs(agent, monkeypatch)
    for text in ("draw a dog", "make it brown", "what's 17% of 340?"):
        list(agent._chat_claude_code(text, []))
    assert runs == [(HAIKU, False), (HAIKU, False), ("claude-code/opus", True)]  # Haiku makes and carries out its own plan
    scout = Agent({**isolated, "model": "claude-code/opus", "team_agent": "scout"})
    runs = _runs(scout, monkeypatch)
    list(scout._chat_claude_code("draw a dog", []))
    assert runs[0][0] == "claude-code/opus"  # nobody is waiting for it


CLAUDE = '''#!%s
import json, sys
model = next((a[8:] for a in sys.argv if a.startswith("--model=")), "")
print(json.dumps(sys.argv[1:]), file=open(%r, "a"))
def out(**k): print(json.dumps(k), flush=True)
def answer():
    out(type="system", subtype="init", model={"haiku": "claude-haiku-4-5-20251001"}.get(model, model), session_id="s-" + model)
    if model == "claude-haiku-9-9":
        why = "API Error: 400 Claude Code 2.1.0 does not support this model; version 9 or newer is required."
        out(type="assistant", error="invalid_request", message={"content": [{"type": "text", "text": why}]})
        return out(type="result", subtype="success", is_error=True, result=why)
    out(type="stream_event", event={"type": "content_block_delta", "delta": {"type": "text_delta", "text": "done Drawn."}})
    out(type="stream_event", event={"type": "message_stop"}); out(type="result", result="done Drawn.", session_id="s-" + model)
if "--input-format" in sys.argv:
    for line in sys.stdin: answer()
else:
    sys.stdin.read(); answer()
'''


@pytest.fixture
def old_claude(tmp_path, monkeypatch):
    """A Claude Code that doesn't know the newest Haiku yet. Returns how it was started, each time."""
    if sys.platform == "win32":
        pytest.skip("the stand-in for claude is a script")
    exe, log = tmp_path / "claude", tmp_path / "log"
    exe.write_text(CLAUDE % (sys.executable, str(log)))
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setattr("shutil.which", lambda name: str(exe))
    return lambda: [json.loads(line) for line in log.read_text().splitlines()]


def test_an_older_claude_code_draws_with_the_haiku_it_knows(isolated, tmp_path, old_claude):
    agent = Agent({**isolated, "model": "claude-code/opus"})
    (tmp_path / "workspace").mkdir(exist_ok=True)
    agent.cfg["data_dir"], agent.claude_session = str(tmp_path), "s-before"
    events = list(agent._claude_run(str(tmp_path / "claude"), "draw a dog", HAIKU, []))
    assert [e for e in events if e["type"] == "error"] == [] and "".join(e["text"] for e in events if e["type"] == "text").strip() == "done Drawn."
    assert [e["model"] for e in events if e["type"] == "model"][-1] == "claude-code/claude-haiku-4-5-20251001"  # what really drew it
    tried = [[a for a in argv if a.startswith(("--model=", "--effort=", "s-"))] for argv in old_claude()]
    assert tried == [["--model=claude-haiku-9-9", "--effort=medium", "s-before"], ["--model=haiku", "--effort=medium", "s-before"]]
    assert models.newest_claude("haiku") == "claude-code/haiku"  # remembered


def test_so_does_the_quick_way_in_apps(tmp_path, old_claude):
    b = pilot.ClaudeBrain(HAIKU, "SYSTEM", tmp_path, "medium")
    assert "".join(b.say("draw")) == "done Drawn." and (b.model, b.used) == ("claude-code/haiku", "claude-haiku-4-5-20251001")
    assert "".join(b.say("again")) == "done Drawn."
    b.close()
    assert len(old_claude()) == 2 and all("--effort=medium" in argv for argv in old_claude())


def test_other_errors_are_still_told(isolated, tmp_path, old_claude):
    assert models.turned_down(HAIKU, "usage limit reached") == "" and models.turned_down("claude-code/opus", "does not support this model") == ""
    assert models.newest_claude("haiku") == HAIKU


def test_the_menu_says_what_claude_code_really_uses():
    names = models._claude_versions()
    assert names["opus"] == "Opus 9.9"
    assert models.claude_used("claude-code/opus", "claude-opus-5") == "claude-code/claude-opus-5"
    assert models._claude_versions()["opus"] == "Opus 5" and models._claude_versions()["haiku"] == "Haiku 9.9"
    assert models.claude_used("claude-code/opus", None) == "claude-code/opus" and models.claude_used("claude-code/opus", "gpt") == "claude-code/opus"
    models.claude_used(HAIKU, "claude-haiku-9-9")  # asked for by its full name: says nothing about "haiku"
    assert "haiku" not in (router.skills.store().get("claude_used") or {})
