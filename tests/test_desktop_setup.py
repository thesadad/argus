"""Getting desktop control set up: the right place to switch it on, macOS permissions, opening files, the build."""

import importlib.util
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from argus import desktopctl, screenctl
from argus.webapp import server

from test_outcomes import FakeDesk, desk  # noqa: F401  (fixture)
from test_webapp import H, login, web  # noqa: F401  (fixture)

ROOT = Path(__file__).resolve().parent.parent


def test_messages_point_at_the_real_setting():
    """The switch lives in Settings → Desktop apps; an old name sent people (and the AI) looking for a page that
    doesn't exist."""
    for f in list((ROOT / "argus").rglob("*.py")) + list((ROOT / "argus" / "webapp" / "static").glob("*.js")):
        assert "Autopilot → Apps" not in f.read_text(encoding="utf-8"), f
    assert "Settings → Desktop apps" in desktopctl.OFF_MSG and "can't switch it on itself" in desktopctl.OFF_MSG
    assert "Settings → Desktop apps" in desktopctl.desktop_apps()  # off by default
    msg = desktopctl.perm_msg("accessibility")
    assert "Accessibility" in msg and "Set up" in msg and desktopctl.host_app() in msg
    assert "Screen Recording" in desktopctl.perm_msg("screen")


def test_host_app_names_what_macos_lists(monkeypatch):
    assert "Terminal" in desktopctl.host_app()
    monkeypatch.setattr(desktopctl.sys, "frozen", True, raising=False)
    assert desktopctl.host_app() == "Argus"


def test_no_os_prompts_during_tests():
    assert desktopctl.may_prompt() is False


def test_permissions_in_status_and_endpoint(web, desk, monkeypatch):  # noqa: F811
    asked = []
    monkeypatch.setattr(desktopctl, "may_prompt", lambda: True)
    monkeypatch.setattr(desktopctl, "mac_permissions",
                        lambda ask=(): asked.append(tuple(ask)) or {"accessibility": "accessibility" in ask, "screen": False})
    opened = []
    monkeypatch.setattr(desktopctl, "open_privacy_pane", lambda w: opened.append(w))
    login(web)
    d = web.get("/api/desktop/status").json()
    assert set(d["permissions"]) == {"accessibility", "screen"} and d["host_app"]
    # Switching control on asks macOS straight away, so Argus is listed in Privacy & Security.
    web.patch("/api/desktop", json={"enabled": True}, headers=H)
    assert ("accessibility",) in asked
    web.patch("/api/desktop", json={"screen": True}, headers=H)
    assert ("accessibility", "screen") in asked
    # "Open settings" next to a permission: ask, and open the System Settings page when it still isn't allowed.
    r = web.post("/api/desktop/permission", json={"which": "screen"}, headers=H).json()
    assert r["permissions"]["screen"] is False and opened == ["screen"]
    r = web.post("/api/desktop/permission", json={"which": "accessibility"}, headers=H).json()
    assert r["permissions"]["accessibility"] is True and opened == ["screen"]  # allowed: nothing to open
    assert web.post("/api/desktop/permission", json={"which": "camera"}, headers=H).status_code == 400


def test_mac_permissions_off_a_mac(monkeypatch):
    monkeypatch.setattr(desktopctl.sys, "platform", "linux")
    assert desktopctl.mac_permissions(("accessibility",)) == {"accessibility": None, "screen": None}


def test_open_a_document_in_an_app(desk, tmp_path):  # noqa: F811
    desktopctl.save_settings({"enabled": True})
    deck = tmp_path / "deck.pptx"
    deck.write_bytes(b"PK")
    out = desktopctl.desktop_open("Keynote", str(deck))
    assert out.startswith("Opened ") and "Keynote" in out
    assert desk.calls[-1] == ("open", {"app": "Keynote", "file": str(deck.resolve())})
    assert "no file" in desktopctl.desktop_open("Keynote", str(tmp_path / "missing.pptx"))
    script = tmp_path / "run.command"
    script.write_text("echo hi")
    assert "runs code" in desktopctl.desktop_open("Preview", str(script))
    assert desktopctl.desktop_open("Terminal", str(deck)).startswith("Error: Terminal is always blocked")
    assert desktopctl.desktop_open("Notes") == "Opened Notes."
    assert desk.calls[-1] == ("open", {"app": "Notes"})


def test_screen_off_message_says_who_turns_it_on(desk):  # noqa: F811
    desktopctl.save_settings({"enabled": True})
    try:
        screenctl._need_screen("Notes")
        raise AssertionError("seeing the screen should be off by default")
    except desktopctl.DesktopError as e:
        assert "Only the owner can turn it on" in str(e) and "Settings → Desktop apps" in str(e)


def test_build_keeps_folders_the_document_libraries_climb_out_of():
    """python-docx and python-pptx open <pkg>/<sub>/../templates/x.xml. In the built app <sub> must exist on disk,
    or speaker notes and Word headers, footers, styles and comments fail."""
    spec = (ROOT / "packaging" / "argus.spec").read_text(encoding="utf-8")
    for pkg in ("docx", "pptx"):
        base = Path(importlib.util.find_spec(pkg).origin).parent
        for f in base.rglob("*.py"):
            src = f.read_text(encoding="utf-8")
            if re.search(r"""["']\.\.["'],\s*["']templates["']""", src) and "abspath" not in src:
                sub = ".".join(f.relative_to(base.parent).parent.parts)
                assert f'"{sub}"' in spec, f"{sub} (from {f.name}) must be kept as a folder in packaging/argus.spec"


def test_key_names_people_and_models_use():
    assert desktopctl._combo("Command+Z") == "cmd+z"
    assert desktopctl._combo("⌘ ⇧ arrowleft") == "cmd+shift+left"
    assert desktopctl._combo("opt+pgdn") == "alt+pagedown"


def test_toggles_read_as_on_and_off():
    t = {"app": "Keynote", "title": "deck", "items": [
        {"id": "0.1", "role": "AXCheckBox", "name": "Title", "value": "1", "depth": 1},
        {"id": "0.2", "role": "AXCheckBox", "name": "Body", "value": "0", "depth": 1}]}
    out = desktopctl.format_tree(t)
    assert '"Title" (on)' in out and '"Body" (off)' in out


def test_open_reports_the_window_and_typing_shows_the_field(desk, monkeypatch, tmp_path):  # noqa: F811
    desktopctl.save_settings({"enabled": True})
    orig = desk.call

    def call(op, **a):
        if op == "open":
            desk.calls.append((op, a))
            return {"ok": True, "window": "deck" if a.get("file") else ""}
        if op == "type":
            desk.calls.append((op, a))
            return {"ok": True, "how": "inserted", "value": "Hello ✓"}
        return orig(op, **a)
    monkeypatch.setattr(desk, "call", call)
    deck = tmp_path / "deck.key"
    deck.write_bytes(b"PK")
    assert 'window "deck" is up' in desktopctl.desktop_open("Keynote", str(deck))
    assert "no window appeared yet" in desktopctl.desktop_open("Keynote")
    desktopctl.read("Notes")
    out = desktopctl.desktop_type("Notes", "Hello ✓", element="0.2")
    assert "Hello ✓" in out and "untrusted" in out.lower()


def test_mac_menus_match_loosely_and_list_what_exists(monkeypatch):
    import sys

    if sys.platform != "darwin":
        return
    from argus import macax

    items = ["New", "Open…", "Save As…", "Export as PDF…"]
    monkeypatch.setattr(macax, "_get", lambda el, attr: el if attr == "AXTitle" else None)
    assert macax._pick(items, "Open...", "the File menu") == "Open…"
    assert macax._pick(items, "save as", "the File menu") == "Save As…"
    assert macax._pick(items, "Export", "the File menu") == "Export as PDF…"
    try:
        macax._pick(items, "Print", "the File menu")
        raise AssertionError("should not find Print")
    except macax.AXFail as e:
        assert "Open…" in str(e) and "the File menu" in str(e)


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
@pytest.mark.parametrize("app, set_up, allowed, button", [
    (True, False, False, True), (True, True, False, True), (True, True, True, False),  # the Mac app: until everything is allowed
    (False, False, False, True), (False, True, False, False)])  # in a browser: once, then each switch by itself
def test_set_up_stays_within_reach_until_everything_is_allowed(app, set_up, allowed, button):
    page = (Path(server.__file__).parent / "static" / "autopilot.js").read_text(encoding="utf-8")
    card = page[page.index("const AP_ACCESS"):page.index("/* Check setup")]
    data = {"platform": "macos", "set_up": set_up, "host_app": "Argus", "access": dict.fromkeys(("accessibility", "automation", "screen", "files"), allowed)}
    out = subprocess.run(["node", "-e", f"""
        const S = {{ state: {{ desktop: {json.dumps(app)} }} }}, texts = [], macPage = (k, name) => name, window = {{ openSetup() {{}} }}, setTimeout = () => {{}};
        const h = (tag, attrs, ...kids) => {{ if (tag === "button") texts.push(kids.join("")); return {{ dataset: {{}}, append() {{}} }}; }};
        {card}
        apAccess({json.dumps(data)}); console.log(JSON.stringify(texts));"""], capture_output=True, text=True, timeout=20)
    assert ("Set up" in json.loads(out.stdout)) is button, out.stderr


def test_the_page_has_the_name_this_macos_gives_it(monkeypatch):
    monkeypatch.setattr(desktopctl, "_NAMES", {"accessibility": "Device Control and Data Access", "screen": "Screen Recording"})
    assert "Privacy & Security → Device Control and Data Access," in desktopctl.perm_msg("accessibility")
