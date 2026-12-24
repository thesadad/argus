import os
import sys

import pytest


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """Every test gets its own data dir and a file-based key, never your real keychain or ~/.argus."""
    data = tmp_path / "argusdata"
    monkeypatch.setenv("ARGUS_DATA_DIR", str(data))
    monkeypatch.setenv("ARGUS_KEY_BACKEND", "file")
    monkeypatch.setenv("ARGUS_CONFIG", str(tmp_path / "none.yaml"))
    from argus import skills
    from argus.config import load_config

    from argus import security

    skills._STORE = None
    security._REGISTERED.clear()
    from argus import router

    monkeypatch.setattr(router, "_available", lambda: [])  # no real Claude/Ollama checks: just the configured model
    from argus import team

    monkeypatch.setattr(team, "kick", lambda: None)  # never start a real `argus team drain` (it would run real brains)
    from argus import overlay

    monkeypatch.setattr(overlay, "RELAY", None)  # mcp_server.build_server() in a test must not redirect later drawings
    from argus import desktopctl, eyes, island, screenctl

    overlay.S.update(marks=[], action=None, acts=[], frame=None, screen=None, working=False, app="", acting="", note="", note_at=0.0, seen=0.0)
    overlay.JOB.update(on=False, chat="", via="", wish="", app="", at=0.0, hands=False, steps=[], news=None)  # an earlier test's work is over
    monkeypatch.setattr(overlay, "DISPLAY", [])
    monkeypatch.setattr(island, "WINDOW", None)
    island._EVENTS.clear()
    monkeypatch.setitem(screenctl.STATE, "busy", 0)
    monkeypatch.setitem(desktopctl._INSTALLED, "open_at", float("inf"))  # not the apps that happen to be open here
    monkeypatch.setitem(desktopctl._INSTALLED, "open", [])

    monkeypatch.setattr(desktopctl, "locked", lambda: False)  # tests also run while nobody is at the computer
    monkeypatch.setattr(desktopctl, "cramped", lambda app: False)  # nobody looks at, or resizes, the windows of an app that is really open here
    monkeypatch.setattr(desktopctl, "may_see_apps", lambda: True)  # whatever this Mac allows: tests of the asking say so
    monkeypatch.setattr(eyes, "read", lambda picture, size: [])  # tests that need words in a picture say which
    if sys.platform == "darwin":  # a test that goes wrong must not press keys, click or change the clipboard on the Mac it runs on
        try:
            import Quartz

            from argus import macax
        except ImportError:
            pass
        else:
            monkeypatch.setattr(Quartz, "CGEventPost", lambda where, event: None)
            monkeypatch.setattr(macax, "_keystroke", lambda text: False)
            monkeypatch.setattr(macax, "trusted", lambda: True)
            monkeypatch.setattr(macax, "locked", lambda: False)
            monkeypatch.setattr(screenctl.MacPlatform, "secure_input", lambda self: False)  # the sign-in window has the keyboard then
            monkeypatch.setitem(macax.ASKED, "at", 0.0)  # what an earlier test asked for doesn't count
            monkeypatch.setitem(macax._LEFT_ON, "on", False)
            monkeypatch.setattr(screenctl, "_layout", lambda: {})  # not this Mac's own keyboard
            paste = macax.paste
            monkeypatch.setattr(macax, "paste", lambda text, board=None: paste(text, board) if board is not None else "pasted")
    from argus import briefing, notify

    monkeypatch.setattr(briefing, "DEFAULTS", {**briefing.DEFAULTS, "notify": False})
    monkeypatch.setattr(notify, "send", lambda message, title="Argus": False)  # an Argus installed here would show it to whoever sits there
    cfg = load_config(model="test/model")
    skills.configure(cfg)
    yield cfg
    skills._STORE = None
