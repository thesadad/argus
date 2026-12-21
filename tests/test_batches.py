"""A plan's steps in one desktop_do call: open a document, keys, typing and menu items, with the app left behind
yours where it can be. Nothing here touches a real app."""

import json
import sys
from contextlib import contextmanager

import pytest

from argus import desktopctl, overlay, plans, screenctl

mac = pytest.mark.skipif(sys.platform != "darwin", reason="macOS Accessibility (pyobjc)")


def test_open_and_menu_steps_are_understood():
    steps = screenctl.parse('open "~/My Notes/todo.txt"\nmenu File > Export To > PDF…\nkey cmd+down\ntype \\nBuy milk')
    assert steps[0] == {"op": "open", "file": "~/My Notes/todo.txt"}
    assert steps[1] == {"op": "menu", "path": ["File", "Export To", "PDF…"]}
    assert steps[3] == {"op": "type", "text": "\nBuy milk"}
    assert screenctl.parse([{"do": "menu", "path": "File > Save"}, {"do": "open", "file": "/tmp/a.txt"},
                            {"do": "menu", "path": ["Format", "Font", "Bold"]}]) == [
        {"op": "menu", "path": ["File", "Save"]}, {"op": "open", "file": "/tmp/a.txt"},
        {"op": "menu", "path": ["Format", "Font", "Bold"]}]
    with pytest.raises(desktopctl.DesktopError, match="a menu and an item"):
        screenctl.parse("menu Save")
    assert screenctl.preview("TextEdit", steps[:2]) == ["open todo.txt", "choose File > Export To > PDF…"]


def test_keys_typing_and_menus_need_no_screen_and_pointer_setting(monkeypatch, tmp_path):
    monkeypatch.setattr(desktopctl, "settings", lambda: {"enabled": True, "allowed": [], "blocked": []})
    monkeypatch.setattr(screenctl, "settings", lambda: {"screen": False})
    note = tmp_path / "note.txt"
    note.write_text("first line\n")

    def review(steps):
        return desktopctl.review("desktop_do", json.dumps({"app": "TextEdit", "steps": steps}), False)

    batch = f"open {note}\nkey cmd+down\ntype x\nmenu Format > Make Plain Text\nkey cmd+s"
    assert review(batch) is None
    plan = plans.Plan(goal="add a line", steps=["Open note.txt", "Add the line", "Save"], apps={"textedit"})
    assert plans.covers(plan, "desktop_do", json.dumps({"app": "TextEdit", "steps": batch}), False)

    assert review("click 40 12")[0] == "deny"  # steps at positions still need the pointer setting
    script = tmp_path / "run.command"
    script.write_text("echo hi")
    assert review(f"open {script}") == ("deny", "refused: that file runs code; desktop_open only opens documents")
    verdict, why = review("menu Message > Send Again")
    assert verdict == "ask" and "Send Again" in why


def test_the_menu_name_itself_is_not_the_command(monkeypatch):
    monkeypatch.setattr(desktopctl, "settings", lambda: {"enabled": True, "allowed": [], "blocked": []})

    def menu(path):
        return desktopctl.review("desktop_menu", json.dumps({"app": "TextEdit", "path": path}), False)

    assert menu("Format > Font > Bold") is None  # formatting, not formatting a disk
    assert menu("Edit > Delete")[0] == "ask"
    assert menu("File > Share > Mail")[0] == "ask"


class _Mac(screenctl.Platform):
    """Like the Mac with you in another app: typing goes in through Accessibility, cursor moves and save are done
    with the app left where it is, other keys need the front."""
    background_typing = True

    def __init__(self):
        self.events, self.up = [], False

    @contextmanager
    def front(self, app, give_back=False):
        self.events.append(("front", give_back))
        self.up = True
        try:
            yield
        finally:
            self.up = not give_back

    def front_is(self, app):
        return self.up

    def may_be_quiet(self, keys):
        return keys in ("cmd+down", "cmd+s")

    def quiet_key(self, app, keys):
        if not self.may_be_quiet(keys):
            return ""
        self.events.append(("quiet", keys))
        return {"cmd+down": "Moved the cursor to the end of the text", "cmd+s": "Saved note.txt"}[keys]

    def key(self, combo):
        self.events.append(("key", combo))

    def type_into(self, app, text):
        self.events.append(("type", text))

    def secure_input(self):
        return False


@pytest.fixture
def batch(monkeypatch):
    plat, menus = _Mac(), []

    def act(op, app, **kw):
        plat.events.append((op, kw.get("file") or kw.get("path")))
        if op == "open":
            return {"ok": True, "window": "note.txt", "background": True}
        return {"ok": True, "how": ""}

    monkeypatch.setattr(screenctl, "platform", lambda: plat)
    monkeypatch.setattr(desktopctl, "_need", lambda app: None)
    monkeypatch.setattr(desktopctl, "act", act)
    monkeypatch.setattr(desktopctl, "remember_menu", lambda app, parts: menus.append((app, parts)))
    monkeypatch.setattr(screenctl, "_awake", lambda: None)
    monkeypatch.setattr(overlay, "acting", lambda app: None)
    monkeypatch.setattr(overlay, "action", lambda *a: None)
    screenctl.reset()
    return plat, menus


def test_a_whole_plan_in_one_batch_leaves_the_app_behind_yours(batch):
    plat, menus = batch
    done = screenctl.run("TextEdit", screenctl.parse(
        "open /tmp/note.txt\nkey cmd+down\ntype \\nsecond line\nmenu Format > Make Plain Text\nkey cmd+s"))
    assert plat.events == [("open", "/tmp/note.txt"), ("quiet", "cmd+down"), ("type", "\nsecond line"),
                           ("menu", ["Format", "Make Plain Text"]), ("quiet", "cmd+s")]  # never ("front", ...)
    assert done == ["open note.txt", "moved the cursor to the end of the text", 'type "\nsecond line"',
                    "choose Format > Make Plain Text", "saved note.txt"]
    assert menus == [("TextEdit", ["Format", "Make Plain Text"])]  # remembered for next time


def test_a_key_that_needs_the_front_borrows_it_after_the_document_is_open(batch):
    plat, _ = batch
    screenctl.run("TextEdit", screenctl.parse("open /tmp/note.txt\nkey cmd+b\ntype bold"))
    assert plat.events == [("open", "/tmp/note.txt"), ("front", True), ("key", "cmd+b"), ("type", "bold")]


def test_a_batch_stops_if_the_documents_window_doesnt_come_up(batch, monkeypatch):
    plat, _ = batch
    monkeypatch.setattr(desktopctl, "act", lambda op, app, **kw: {"ok": True, "window": "", "background": True})
    with pytest.raises(desktopctl.DesktopError, match="didn't come up"):
        screenctl.run("TextEdit", screenctl.parse("open /tmp/note.txt\ntype oops"))
    assert plat.events == []  # nothing typed into a document that was open before


def test_a_menu_item_that_sends_stops_the_batch(batch):
    plat, menus = batch
    with pytest.raises(desktopctl.DesktopError, match="needs your OK"):
        screenctl.run("Mail", screenctl.parse("key cmd+down\nmenu Message > Send"))
    assert plat.events == [("quiet", "cmd+down")] and menus == []


@mac
def test_opening_waits_for_that_documents_window_not_one_open_before(monkeypatch, tmp_path):
    from argus import macax

    a, b = tmp_path / "a.txt", tmp_path / "b.txt"
    a.write_text("a")
    b.write_text("b")
    now = {}

    def shows(*seq):
        it = iter(seq)

        def windows(app, retry=True):
            now["win"] = next(it, seq[-1])
            return ["window"]
        return windows

    monkeypatch.setattr(macax, "_get", lambda el, attr: now["win"][0] if attr == "AXTitle" else None)
    monkeypatch.setattr(macax, "doc_path", lambda app: now["win"][1])
    monkeypatch.setattr(macax.time, "sleep", lambda s: None)
    # TextEdit says which file its window shows: wait until that's the new one
    monkeypatch.setattr(macax, "windows", shows(("a.txt", str(a)), ("a.txt", str(a)), ("b.txt", str(b))))
    assert macax.wait_for_window("TextEdit", 5, file=str(b), before=["a.txt"]) == "b.txt"
    # Keynote opening deck.pptx makes an untitled "deck" without a file: a new window counts
    monkeypatch.setattr(macax, "windows", shows(("old talk", ""), ("old talk", ""), ("deck", "")))
    assert macax.wait_for_window("Keynote", 5, file=str(tmp_path / "deck.pptx"), before=["old talk"]) == "deck"
    assert now["win"][0] == "deck"
