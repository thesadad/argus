"""While a model writes a long text into a tool call, you see it grow; and Claude thinks as hard as the moment asks for."""

import json
import random
import shutil
import subprocess
import sys
import types
from pathlib import Path

import pytest

from argus import agent as agent_mod
from argus import overlay
from argus.agent import Agent, Writing

STATIC = Path(agent_mod.__file__).parent / "webapp" / "static"
PAGE = "<h1>Tom's \"game\"</h1>\n" + "\n".join(f"line {i}: C:\\new\\\\n \\n é 🎮\t" for i in range(200))


@pytest.fixture
def clock(monkeypatch):
    now = [1000.0]

    def tick():
        now[0] += 1
        return now[0]

    monkeypatch.setattr(agent_mod, "time", types.SimpleNamespace(time=tick, monotonic=tick, sleep=lambda s: None))
    return now


def pieces(text: str, longest: int, seed: int = 1) -> list[str]:
    rnd, out = random.Random(seed), []
    while text:
        n = rnd.randint(1, longest)
        out.append(text[:n])
        text = text[n:]
    return out


@pytest.mark.parametrize("longest", [1, 3, 40])
def test_the_lines_are_counted_right_however_the_text_is_cut(clock, longest):
    w, told = Writing("save_file"), []
    for part in pieces(json.dumps({"filename": "game.html", "content": PAGE}), longest):
        told += w.more(part)
    lines = [e["lines"] for e in told]
    assert lines == sorted(lines) and lines[-1] == len(PAGE.split("\n"))  # "\\n" in the text itself isn't a new line
    assert {(e["type"], e["name"], e["file"]) for e in told} == {("writing", "save_file", "game.html")}


def test_you_hear_of_it_twice_a_second_at_most_and_only_for_long_texts(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(agent_mod, "time", types.SimpleNamespace(time=lambda: now[0]))
    w = Writing("run_python")
    assert list(w.more('{"code": "print(1)"}')) == []  # over before you could read it
    w, told = Writing("run_python"), 0
    for _ in range(100):  # a second
        now[0] += 0.01
        told += len(list(w.more("x = 1\\n" * 5)))
    assert told == 2
    steps = Writing("desktop_do")  # what it does in an app shows on the screen itself
    assert list(steps.more(json.dumps({"app": "Memo", "steps": "click ok\n" * 200}))) == []


CLAUDE = '''
import json, sys
def out(**k): print(json.dumps(k), flush=True)
def event(**k): out(type="stream_event", event=k)
def tool(name, args, index):
    event(type="content_block_start", index=index, content_block={"type": "tool_use", "id": "t", "name": name, "input": {}})
    text = json.dumps(args)
    for i in range(0, len(text), 97): event(type="content_block_delta", index=index, delta={"type": "input_json_delta", "partial_json": text[i:i+97]})
    out(type="assistant", message={"content": [{"type": "tool_use", "id": "t", "name": name, "input": args}]})
    out(type="user", message={"content": [{"type": "tool_result", "tool_use_id": "t", "content": "Saved"}]})
event(type="content_block_delta", index=0, delta={"type": "thinking_delta", "thinking": ""})
event(type="content_block_delta", index=0, delta={"type": "text_delta", "text": "I'll write it."})
tool("mcp__argus__save_file", {"filename": "a.html", "content": "x\\n" * 300}, 1)
tool("mcp__argus__save_file", {"filename": "b.html", "content": "y\\n" * 100}, 1)
event(type="content_block_delta", index=0, delta={"type": "text_delta", "text": "Done."})
out(type="result", result="Done.", session_id="s")
'''


def test_a_file_claude_code_writes_grows_before_your_eyes(isolated, tmp_path, clock, monkeypatch):
    exe = tmp_path / "claude"
    exe.write_text(CLAUDE)
    real = subprocess.Popen
    env, started = {}, []

    def popen(cmd, **kw):
        if cmd[0] != str(exe):
            return real(cmd, **kw)
        env.update(kw["env"])
        started.append(cmd)
        return real([sys.executable, *cmd], **kw)

    monkeypatch.setattr(subprocess, "Popen", popen)
    agent = Agent({**isolated, "model": "claude-code/opus"})
    said = []
    monkeypatch.setitem(overlay.JOB, "chat", "c1")
    monkeypatch.setattr(overlay, "news", said.append)
    monkeypatch.setattr(overlay, "end", lambda *a: None)
    events = [e for e in overlay.follow(agent._claude_run(str(exe), "hi", "claude-code/opus", []), "c1") if e["type"] in ("writing", "tool_call", "reasoning")]
    calls = [i for i, e in enumerate(events) if e["type"] == "tool_call"]
    first, second = events[:calls[0]], events[calls[0] + 1:calls[1]]
    assert {e["file"] for e in first} == {"a.html"} and first[-1]["lines"] == 301
    assert {e["file"] for e in second} == {"b.html"} and second[-1]["lines"] == 101  # counted afresh
    assert said == ["I'll write it."]  # you hear that when it starts to write, not when the file is done
    assert "reasoning" not in {e["type"] for e in events}  # no "Thought process" with nothing in it
    assert env["CLAUDE_CODE_ENABLE_FINE_GRAINED_TOOL_STREAMING"] == "1"  # without it the whole text comes at the end
    # Claude Code brings a scheduler and twenty more tools of its own. They pass Argus by, and its reminders end with the answer.
    assert started[0][started[0].index("--tools") + 1] == "" and "WebSearch" in started[0][started[0].index("--disallowedTools") + 1]
    list(Agent({**isolated, "model": "claude-code/opus", "claude_code": {"allow_builtin_tools": ["WebSearch", "Bash(git log:*)"]}})._claude_run(
        str(exe), "hi", "claude-code/opus", []))
    after = lambda flag: started[1][started[1].index(flag) + 1].split(",")  # noqa: E731
    assert after("--tools") == ["Bash", "WebSearch"] and {"WebSearch", "Bash(git log:*)"} <= set(after("--allowedTools"))
    assert not {"WebSearch", "Bash"} & set(after("--disallowedTools")) and "Write" in after("--disallowedTools")


def test_an_api_models_long_text_grows_too(isolated, clock, monkeypatch):
    import litellm

    def chunk(content=None, calls=None):
        return types.SimpleNamespace(choices=[types.SimpleNamespace(delta=types.SimpleNamespace(content=content, tool_calls=calls))])

    def call(index, name, arguments):
        return types.SimpleNamespace(index=index, id="t" if name else None, function=types.SimpleNamespace(name=name, arguments=arguments))

    text = json.dumps({"filename": "a.html", "content": "x\n" * 300})
    parts = [text[i:i + 90] for i in range(0, len(text), 90)]
    chunks = [chunk(calls=[call(0, "save_file", "")]), *[chunk(calls=[call(0, None, p)]) for p in parts]]
    answers = [chunks, [chunk("Done.")]]
    full = [types.SimpleNamespace(content=None, tool_calls=[types.SimpleNamespace(id="t", type="function", function=types.SimpleNamespace(name="save_file", arguments=text))]),
            types.SimpleNamespace(content="Done.", tool_calls=None)]
    monkeypatch.setattr(litellm, "completion", lambda **kw: iter(answers.pop(0)))
    monkeypatch.setattr(litellm, "stream_chunk_builder", lambda c, messages=None: types.SimpleNamespace(choices=[types.SimpleNamespace(message=full.pop(0))], usage=None))
    monkeypatch.setattr(Agent, "_run_tool", lambda self, *a, **k: iter([]), raising=False)
    events = []
    for e in Agent({**isolated, "model": "openai/gpt-big"}, approver=lambda *a: True).chat("make a page"):
        events.append(e)
        if e["type"] == "tool_call":
            break
    writing = [e for e in events if e["type"] == "writing"]
    assert writing[-1]["lines"] == 301 and writing[-1]["file"] == "a.html" and events[-1]["name"] == "save_file"


@pytest.mark.parametrize("cfg, handoff, effort", [
    ({}, False, "medium"), ({"aloud": True}, False, "low"), ({"think": True}, False, "high"),
    ({"effort": "max", "aloud": True}, False, "max"), ({"effort": "--yolo"}, False, "medium"),
    ({}, True, "low"), ({"effort": "max"}, True, "low"),  # carrying out a plan that's already made
    ({"team_agent": "scout"}, False, ""), ({"team_agent": "scout", "effort": "low"}, False, "low")])
def test_claude_thinks_as_hard_as_the_moment_asks_for(isolated, monkeypatch, cfg, handoff, effort):
    seen = []

    class Stop(Exception):
        pass

    def popen(cmd, **kw):
        seen.extend(cmd)
        raise Stop

    agent = Agent({**isolated, "model": "claude-code/opus", **cfg})
    monkeypatch.setattr(subprocess, "Popen", popen)
    with pytest.raises(Stop):
        list(agent._claude_run("/usr/bin/claude", "hi", "claude-code/opus", [], handoff=handoff))
    assert [a for a in seen if a.startswith("--effort")] == ([f"--effort={effort}"] if effort else [])


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_every_script_of_the_app_can_be_read_by_a_browser():
    for f in sorted(STATIC.glob("*.js")):
        out = subprocess.run(["node", "--check", str(f)], capture_output=True, text=True)
        assert out.returncode == 0, f"{f.name}: {out.stderr[:400]}"
