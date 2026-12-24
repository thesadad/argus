"""Faster steps: your main model makes the plan; once you approve it, a faster model carries it out (per round with
API models; with Claude Code, the same session resumes on Claude Haiku). Nothing here calls a model."""

from argus import desktopctl, models, plans
from argus.agent import HANDOFF_PROMPT, Agent


def _plan():
    return plans.Plan(goal="add a line", steps=["Open note.txt", "Add the line", "Save"], apps={"textedit"})


def test_the_faster_model_takes_over_only_after_you_approve_a_plan():
    agent = Agent(model="openai/gpt-big", helper_model="openai/gpt-small")
    assert agent._completion_kwargs()["model"] == "openai/gpt-big"  # making the plan: your main model
    agent.plan = _plan()
    assert agent._completion_kwargs()["model"] == "openai/gpt-small"  # carrying it out: the faster one
    agent.plan.used = plans.MAX_ACTIONS  # a used-up plan no longer counts
    assert agent._completion_kwargs()["model"] == "openai/gpt-big"

    desktopctl.save_settings({"fast_steps": False})  # switched off in Settings → Desktop apps
    try:
        agent.plan = _plan()
        assert agent._completion_kwargs()["model"] == "openai/gpt-big"
    finally:
        desktopctl.save_settings({"fast_steps": True})


def test_which_faster_model():
    haiku = models.newest_claude("haiku")
    assert haiku.startswith("claude-code/") and "haiku" in haiku
    assert Agent(model="claude-code/opus").action_model() == haiku
    assert Agent(model="claude-code").action_model() == haiku  # Claude's default model
    assert Agent(model="claude-code/haiku").action_model() == ""  # already the fast one
    assert Agent(model="openai/gpt-big").action_model() == ""  # no helper model set: nothing to switch to
    assert Agent(model="openai/gpt-big", action_model="openai/gpt-mini").action_model() == "openai/gpt-mini"
    # Claude Code can't hand its session to an API model, nor an API model to Claude Code
    assert Agent(model="claude-code/opus", action_model="openai/gpt-mini").action_model() == ""
    assert Agent(model="openai/gpt-big", action_model="claude-code/haiku").action_model() == ""


def test_a_local_endpoint_is_kept_only_for_a_model_behind_it():
    agent = Agent(model="ollama/qwen3:32b", action_model="openai/gpt-mini", api_base="http://gpu-box:11434")
    agent.plan = _plan()
    kw = agent._completion_kwargs()
    assert kw["model"] == "openai/gpt-mini" and "api_base" not in kw


def _fake_runs(agent, monkeypatch, approve_plan=True, act=False):
    runs = []

    def run(exe, text, model, answer, handoff=False, fast_next=False):
        runs.append({"text": text, "model": model, "handoff": handoff, "fast_next": fast_next})
        if not handoff:
            agent.claude_session = "s1"
            if approve_plan:
                agent.plan = _plan()  # what the approval bridge does when you approve propose_plan
            if act:
                agent._acted = True
            answer.append("Starting now.")
            yield {"type": "text", "text": "Starting now."}
        else:
            answer.append(" Done: the line is saved.")
            yield {"type": "text", "text": " Done: the line is saved."}

    monkeypatch.setattr(agent, "_claude_run", run)
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/claude")
    return runs


def test_claude_code_hands_an_approved_plan_to_haiku_in_the_same_session(monkeypatch):
    agent = Agent(model="claude-code/opus", understand="off")
    runs = _fake_runs(agent, monkeypatch)
    out = "".join(e["text"] for e in agent._chat_claude_code("add a line to note.txt", []) if e["type"] == "text")
    haiku = models.newest_claude("haiku")
    assert [r["model"] for r in runs] == ["claude-code/opus", haiku]
    assert runs[0]["fast_next"]  # so propose_plan tells the main model to stop after the plan
    assert runs[1] == {"text": HANDOFF_PROMPT, "model": haiku, "handoff": True, "fast_next": False}
    assert out == "Starting now. Done: the line is saved."
    assert agent.messages[-1] == {"role": "assistant", "content": "Starting now. Done: the line is saved."}


def test_no_hand_over_without_an_approved_plan_or_once_the_main_model_acted(monkeypatch):
    agent = Agent(model="claude-code/opus", understand="off")
    runs = _fake_runs(agent, monkeypatch, approve_plan=False)
    list(agent._chat_claude_code("what's on my calendar?", []))
    assert [r["model"] for r in runs] == ["claude-code/opus"]

    agent = Agent(model="claude-code/opus", understand="off")
    runs = _fake_runs(agent, monkeypatch, act=True)  # it went ahead itself: steps must never run twice
    list(agent._chat_claude_code("add a line to note.txt", []))
    assert [r["model"] for r in runs] == ["claude-code/opus"]


def test_a_step_approved_in_the_same_message_as_the_plan_counts_as_acted(monkeypatch):
    # propose_plan and desktop_type sent together: the stream shows both before the approval, the bridge sees the order
    monkeypatch.setattr(desktopctl, "settings", lambda: {"enabled": True, "allowed": [], "blocked": [], "fast_steps": True,
                                                         "ask_each_step": True})
    agent = Agent(model="claude-code/opus", approver=lambda *a: True)
    plan = {"goal": "add a line", "steps": ["Open note.txt", "Add the line", "Save"], "apps": ["TextEdit"]}
    assert agent._bridge_decide("mcp__argus__propose_plan", plan) is True
    assert agent.plan is not None and not agent._acted
    assert agent._bridge_decide("mcp__argus__desktop_type", {"app": "TextEdit", "text": "second line"}) is True
    assert agent.plan.used == 1 and agent._acted  # covered by the plan; Haiku isn't asked to do it again


def test_the_plan_tells_the_main_model_to_stop_when_a_faster_one_takes_over(monkeypatch):
    args = dict(goal="add a line", steps=["Open", "Type", "Save"], apps=["TextEdit"])
    assert "Do the steps now" in plans.propose_plan(**args)
    monkeypatch.setenv("ARGUS_PLAN_HANDOFF", "1")
    said = plans.propose_plan(**args)
    assert "Don't start the steps yourself" in said and "Do the steps now" not in said


def test_menu_paths_that_worked_are_remembered_per_app(monkeypatch):
    monkeypatch.setattr(desktopctl, "act", lambda op, app, **kw: {"ok": True})
    for path in ("File > Export To > PDF…", "View > Show Slide Navigator", "File > Export To > PDF…",
                 "Window > deck.key", "File > Open Recent > plans.key"):  # the last two come and go: not kept
        assert desktopctl.desktop_menu("Keynote", path).startswith("Chose ")
    assert desktopctl.remembered_menus("Keynote") == ["File > Export To > PDF…", "View > Show Slide Navigator"]
    assert desktopctl.remembered_menus("TextEdit") == []

    def missing(op, app, **kw):
        raise desktopctl.DesktopError('there\'s no "Export" in the File menu')

    monkeypatch.setattr(desktopctl, "act", missing)
    assert desktopctl.desktop_menu("Keynote", "File > Export").startswith("Error")
    assert "File > Export" not in desktopctl.remembered_menus("Keynote")  # only paths that worked

    monkeypatch.setattr(desktopctl, "read", lambda app, window=0: {})
    monkeypatch.setattr(desktopctl, "format_tree", lambda tree: "Keynote — window \"deck\"")
    out = desktopctl.desktop_read("Keynote")
    assert "worked in this app before (desktop_menu): File > Export To > PDF…; View > Show Slide Navigator" in out
