"""Working in the app the user named ("make a slide in Keynote"): the app tools reach small models, a new deck opens
there, the reply sticks to what was made, and an empty reply gets one more try."""
import json
from types import SimpleNamespace

import pytest

from argus import desktopctl, documents, skills

APPS = ["Keynote", "Pages", "Numbers", "TextEdit", "Preview", "Blender", "Notes", "Finder", "Safari", "Mail", "Calendar", "Music"]


@pytest.fixture
def apps_here(monkeypatch):
    monkeypatch.setattr(desktopctl, "installed_apps", lambda: list(APPS))


@pytest.mark.parametrize("text, apps", [
    ("make a single page ppt in keynote on you", ["Keynote"]),
    ("open my report in Pages", ["Pages"]),
    ("put these numbers in the Numbers app", ["Numbers"]),
    ("Export the Keynote deck to PDF", ["Keynote"]),
    ("write it up in TextEdit", ["TextEdit"]),
    ("model a chair in blender", ["Blender"]),
    ("give a keynote speech", []),
    ("take notes while I talk", []),
    ("summarize these pages", []),
    ("make a powerpoint about cats", []),
    ("a word count, please", []),
    ("open Safari and go to apple.com", ["Safari"]),
    ("reply to Sam in Mail", ["Mail"]),
    ("check my mail", []),
    ("what's on my calendar today", []),
    ("play some music", []),
    ("add lunch tomorrow in the Calendar app", ["Calendar"]),
])
def test_names_the_app_only_when_the_user_means_it(isolated, apps_here, text, apps):
    assert desktopctl.named_apps(text) == apps


def test_a_blocked_app_is_never_named(isolated, apps_here):
    desktopctl.save_settings({"blocked": ["Keynote"]})
    assert desktopctl.named_apps("make a deck in Keynote") == []


def _agent(isolated, text, model="ollama_chat/qwen3:4b"):
    from argus.agent import Agent

    a = Agent({**isolated, "model": model}, approver=None)
    a.messages = [{"role": "user", "content": text}]
    return a


def test_small_models_get_the_app_tools_when_an_app_is_named(isolated, apps_here):
    desktopctl.save_settings({"enabled": True})
    a = _agent(isolated, "make a single page ppt in keynote on you. what are you capable? How you can add value? "
                         "make a beautiful design in that page.")
    names = {s["function"]["name"] for s in a._relevant_tools(skills.tool_schemas(a.cfg))}
    assert {"desktop_open", "desktop_look", "desktop_do", "make_pptx"} <= names
    assert "The user wants this done in Keynote" in a.system() and 'open_in "Keynote"' in a.system()


def test_with_apps_off_the_model_is_told_it_cannot_open_them(isolated, apps_here):
    a = _agent(isolated, "make a slide in Keynote")
    assert "Working in apps is off" in a.system() and "Don't say you opened" in a.system()
    names = {s["function"]["name"] for s in a._relevant_tools(skills.tool_schemas(a.cfg))}
    assert "make_pptx" in names and "desktop_do" not in names


def test_a_follow_up_is_still_about_the_named_app(isolated, apps_here):
    a = _agent(isolated, "make a slide in Keynote")
    a.messages += [{"role": "assistant", "content": "Done."}, {"role": "user", "content": "make it more colourful"}]
    assert a._named_apps() == ["Keynote"]
    filled = json.loads(a._fill_open_in("make_pptx", json.dumps({"title": "Argus", "slides": "# Argus"})))
    assert filled["open_in"] == "Keynote"
    assert a._fill_open_in("make_pptx", '{"title": "x", "open_in": "Microsoft PowerPoint"}').count("PowerPoint") == 1
    assert a._fill_open_in("make_docx", '{"title": "x"}') == '{"title": "x"}'  # Keynote doesn't open Word files
    a.cfg["team_agent"] = "sales"
    assert "open_in" not in a._fill_open_in("make_pptx", '{"title": "x"}')  # team agents never work in apps


def _deck(tmp_path, monkeypatch, **kw):
    cfg = dict(skills._cfg())
    cfg["output_dir"] = str(tmp_path / "out")
    skills.configure(cfg)
    return documents.make_pptx(**kw)


def test_a_single_page_deck_is_one_designed_slide(isolated, tmp_path, monkeypatch):
    from pptx import Presentation

    out = _deck(tmp_path, monkeypatch, title="Argus", theme="business professional, colourful", slides=(
        "# Argus: your AI assistant\n- **Sees everything**: web, news and X search\n- **Does the work**: code, "
        "PDFs and decks\n- **Works in your apps**: Keynote, Pages and Numbers"))
    assert "(1 slide)" in out and 'the "vivid" theme' in out and "3 cards" in out
    assert "No pictures, logos, charts or icons" in out and "Not opened" not in out  # nothing asked to open it
    prs = Presentation(str(tmp_path / "out" / "Argus.pptx"))
    assert len(prs.slides) == 1 and prs.slides[0].shapes.title.text == "Argus"
    text = " ".join(sh.text_frame.text for sh in prs.slides[0].shapes if sh.has_text_frame)
    assert "your AI assistant" in text and "Sees everything" in text and "Keynote, Pages and Numbers" in text


@pytest.mark.parametrize("words, theme", [("AI conference on a projector", "dark"), ("colourful", "vivid"),
                                          ("", "light"), ("clean and simple", "light"), ("night", "dark")])
def test_theme_words(words, theme):
    assert documents._slide_theme(words) == theme


def test_open_in_follows_the_desktop_rules(isolated, tmp_path, monkeypatch, apps_here):
    opened = []
    monkeypatch.setattr(desktopctl, "act", lambda verb, app, **kw: opened.append((verb, app, kw.get("file"))) or "ok")
    slides = "# One\n- a\n- b"
    assert "working in apps is off" in _deck(tmp_path, monkeypatch, title="A", slides=slides, open_in="Keynote")
    desktopctl.save_settings({"enabled": True, "ask_each_step": True})  # you OK each step: it says how to open it, and asks then
    out = _deck(tmp_path, monkeypatch, title="B", slides=slides, open_in="Keynote")
    assert "Not opened in Keynote yet" in out and "desktop_open" in out and opened == []
    desktopctl.save_settings({"enabled": True, "ask_each_step": False})
    assert "It's open in Keynote." in _deck(tmp_path, monkeypatch, title="C", slides=slides, open_in="Keynote")
    assert opened == [("open", "Keynote", str(tmp_path / "out" / "C.pptx"))]
    assert "Not opened in Terminal" in _deck(tmp_path, monkeypatch, title="D", slides=slides, open_in="Terminal")
    cfg = dict(skills._cfg())
    skills.configure({**cfg, "team_agent": "sales"})
    assert "Not opened in Keynote" in _deck(tmp_path, monkeypatch, title="E", slides=slides, open_in="Keynote")
    assert len(opened) == 1


def _stream(text="", tool=None, args=None):
    tc = [SimpleNamespace(id="c1", function=SimpleNamespace(name=tool, arguments=json.dumps(args)))] if tool else None
    msg = SimpleNamespace(content=text, tool_calls=tc, thinking_blocks=None)
    chunk = SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=text or None, reasoning_content=None))])
    return [chunk], SimpleNamespace(choices=[SimpleNamespace(message=msg)], usage=None)


def test_an_empty_reply_gets_one_more_try_not_a_blank_answer(isolated, monkeypatch, apps_here):
    import litellm

    from argus.agent import EMPTY_NUDGE, Agent

    script = [_stream(""), _stream("Here's the plan for your slide.")]
    seen, final = [], {}

    def completion(**kw):
        seen.append(kw["messages"])
        chunks, full = script.pop(0)
        final["full"] = full
        return iter(chunks)

    monkeypatch.setattr(litellm, "completion", completion)
    monkeypatch.setattr(litellm, "stream_chunk_builder", lambda chunks, messages=None: final["full"])
    a = Agent({**isolated, "model": "ollama_chat/qwen3:4b"}, approver=None)
    events = list(a.chat("make it more colourful"))
    assert [e["text"] for e in events if e["type"] == "text"] == ["Here's the plan for your slide."]
    assert not [e for e in events if e["type"] == "error"]
    assert seen[1][-1] == {"role": "user", "content": EMPTY_NUDGE}  # asked once more, as Argus, not as the user
    assert [m["role"] for m in a.messages] == ["user", "assistant"] and EMPTY_NUDGE not in json.dumps(a.messages)


def test_a_second_empty_reply_is_reported(isolated, monkeypatch):
    import litellm

    from argus.agent import Agent

    script = [_stream(""), _stream("")]
    final = {}

    def completion(**kw):
        chunks, full = script.pop(0)
        final["full"] = full
        return iter(chunks)

    monkeypatch.setattr(litellm, "completion", completion)
    monkeypatch.setattr(litellm, "stream_chunk_builder", lambda chunks, messages=None: final["full"])
    events = list(Agent({**isolated, "model": "ollama_chat/qwen3:4b"}, approver=None).chat("hello"))
    assert script == [] and any(e["type"] == "error" and "empty answer" in e["text"] for e in events)


def test_apps_that_are_open_count_wherever_they_are(monkeypatch):
    asked = []
    monkeypatch.setattr(desktopctl.sys, "platform", "darwin")
    monkeypatch.setattr(desktopctl, "_in_folders", lambda: ["TextEdit"])
    monkeypatch.setattr(desktopctl, "backend", lambda: type("B", (), {"call": lambda me, op, **a: asked.append(op) or {
        "apps": [{"name": "Homemade"}, {"name": "TextEdit"}]}})())
    monkeypatch.setitem(desktopctl._INSTALLED, "open_at", 0.0)
    assert desktopctl.installed_apps() == ["Homemade", "TextEdit"] == desktopctl.installed_apps()
    assert asked == ["list"]  # not again within a few seconds
    assert desktopctl.named_apps("draw a tree in Homemade") == ["Homemade"]

    def broken():
        raise desktopctl.DesktopError("no answer")
    monkeypatch.setattr(desktopctl, "backend", broken)
    monkeypatch.setitem(desktopctl._INSTALLED, "open_at", 0.0)
    assert desktopctl.installed_apps() == ["TextEdit"]


def test_an_app_is_named_once_by_the_name_it_has_here(monkeypatch):
    monkeypatch.setattr(desktopctl, "installed_apps", lambda: ["Adobe Photoshop 2026", "TextEdit", "Google Chrome"])
    assert desktopctl.named_apps("make the sky darker in Photoshop") == ["Adobe Photoshop 2026"]
    assert desktopctl.named_apps("copy the title from Chrome into TextEdit") == ["TextEdit", "Google Chrome"]  # where it's put comes first


@pytest.mark.parametrize("text, apps", [
    ("draw a tree in krita", ["Krita"]), ("open Sound Lab and make it louder", ["Sound Lab"]), ("use the Krita app", ["Krita"]),
    ("what's in the news today", []), ("open the News app", ["News"]), ("what does it say in News", ["News"]), ("I work from home", []),
    ("Krita is nice", []), ("reply with Sound Laboratory", []),
])
def test_any_app_you_have_can_be_named(monkeypatch, text, apps):
    """Nobody listed these: they're simply installed."""
    monkeypatch.setattr(desktopctl, "installed_apps", lambda: ["Krita", "Sound Lab", "News", "Home", "TextEdit"])
    assert desktopctl.named_apps(text) == apps


@pytest.mark.parametrize("text, apps", [
    ("Draw Leo Messi as a cartoon character in Oinkscape.", ["Inkscape"]), ("open inkscpae", ["Inkscape"]), ("start super colider", ["SuperCollider"]),
    ("draw a gear in the free cad", ["FreeCAD"]), ("put it into libra office, please", ["LibreOffice"]),
    ("write about lamps in dark tables", []), ("a call with keepers", []), ("open the previews", []), ("a meeting with the developer", []),
    ("what does it say in the Developer app", ["Developer"]), ("write it with", []), ("open", []), ("Oinkscape is a funny word", []),
])
def test_a_name_that_was_only_just_missed(monkeypatch, text, apps):
    """Misheard or mistyped; but no everyday word is taken for an app, nor "tables" for Darktable."""
    monkeypatch.setattr(desktopctl, "installed_apps", lambda: ["Inkscape", "SuperCollider", "FreeCAD", "LibreOffice", "darktable", "Keeper", "Preview",
                                                               "Developer", "TextEdit"])
    assert desktopctl.named_apps(text) == apps


def test_the_apps_you_added_are_told_apart_from_the_macs_own(monkeypatch):
    here = {"/Applications": ["krita.app", "Inkscape.app", "notes.txt"], "/System/Applications": ["TextEdit.app"],
            str(desktopctl.Path.home() / "Applications"): ["Homemade.app", "Inkscape.app"]}

    def listdir(d):
        if d not in here:
            raise FileNotFoundError(d)
        return here[d]
    monkeypatch.setattr(desktopctl.sys, "platform", "darwin")
    monkeypatch.setattr(desktopctl.os, "listdir", listdir)
    monkeypatch.setitem(desktopctl._INSTALLED, "at", 0.0)
    monkeypatch.setitem(desktopctl._INSTALLED, "names", [])
    monkeypatch.setitem(desktopctl._INSTALLED, "own", [])
    assert desktopctl.own_apps() == ["Homemade", "Inkscape", "krita"]
    assert desktopctl.installed_apps() == ["Finder", "Homemade", "Inkscape", "TextEdit", "krita"]
    monkeypatch.setattr(desktopctl.sys, "platform", "linux")
    monkeypatch.setitem(desktopctl._INSTALLED, "at", 0.0)
    assert desktopctl.own_apps() == [] == desktopctl.installed_apps()
