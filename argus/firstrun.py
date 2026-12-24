"""The one set-up in the Mac app: everything macOS must allow, asked for in one go, and then your "Hey Argus" (ears.Lesson).

macOS asks in two ways. Some things it asks in a question of its own (microphone, notifications, folders, keys and menus): those
come first, one after the other. For the other two you turn on a switch in System Settings: Argus opens the page, waits until
the switch is on, opens the next page, and comes back to the front when that's done. Nothing here allows anything by itself.
"""
from __future__ import annotations

import subprocess
import sys
import threading
import time
from pathlib import Path

from . import desktopctl, notify, skills

QUESTIONS = ("microphone", "notifications", "files", "automation")  # macOS asks these itself
SWITCHES = ("accessibility", "screen")  # these are switches in System Settings
NEEDED = ("accessibility", "screen", "automation", "files", "microphone")
PATIENCE = 600  # seconds it waits for one switch
NOT_ASKED = -1744  # errAEEventWouldRequireUserConsent
_WALK: dict = {"thread": None, "now": "", "switch": False, "seen": 0.0}  # switch: System Settings is open for it


def access() -> dict:
    """What macOS allows so far: True, False, or None when it hasn't been asked yet."""
    from . import ears

    got = desktopctl.access()
    if got["screen"] is False:  # a running program hears "no" until it starts again; a new one hears the truth
        got["screen"] = desktopctl.may_see_apps()
    if got["automation"] is False and desktopctl._macax().automation_allowed("com.apple.systemevents") == NOT_ASKED:
        got["automation"] = None  # nobody said no yet: macOS will ask
    return {**got, "microphone": {"yes": True, "no": False}.get(ears.allowed()), "notifications": notify.allowed()}


def _note(**new) -> dict:
    was = {**(skills.store().get("first_run", {}) or {}), **new}
    if new:
        skills.store().put("first_run", was)
    return was


def wanted(desktop: bool) -> str:
    """Should the set-up open by itself? "first": yes. "later": you closed it, and something is still missing. "": no."""
    if not desktop or sys.platform != "darwin":
        return ""
    was = _note()
    if was.get("done"):
        return ""
    return "later" if was.get("later") else "first"


def state() -> dict:
    from . import ears, voice

    _WALK["seen"] = time.time()
    cfg = voice.settings()
    return {"access": access(), "now": _WALK["now"], "switch": _WALK["switch"], "step": _note().get("step", ""), "app": desktopctl.host_app(), "taught": bool(cfg["taught"]),
            "wake": cfg["wake"], "wake_cant": ears.supported()}


def do(what: str) -> dict:
    if what == "allow":  # everything, one after the other
        desktopctl.save_settings({"enabled": True, "screen": True, "ask_each_step": False, "set_up": True})
        _note(step="access")
        if desktopctl.may_prompt() and not _WALK["thread"]:
            _WALK.update(now="start", seen=time.time())
            _WALK["thread"] = threading.Thread(target=_walk, daemon=True, name="argus-set-up")
            _WALK["thread"].start()
    elif what in ("voice", "ready"):  # where to go on if macOS closes Argus in between
        _WALK["now"] = ""
        _note(step=what)
    elif what == "done":
        _WALK["now"] = ""
        _note(done=True, step="")
    elif what == "later":
        _WALK["now"] = ""
        _note(later=True)
    elif what == "reveal":  # to drag Argus into the list, when it isn't there
        app = _bundle()
        if app and desktopctl.may_prompt():
            subprocess.run(["/usr/bin/open", "-R", str(app)], capture_output=True, timeout=10)
    elif what.startswith("ask:") and what[4:] in (*QUESTIONS, *SWITCHES):
        if desktopctl.may_prompt():
            _ask(what[4:])
    else:
        raise ValueError("what should the set-up do?")
    return state()


def _bundle() -> Path | None:
    for p in Path(sys.executable).parents:
        if p.suffix == ".app":
            return p
    return None


def _ask(what: str) -> bool | None:
    """Have macOS ask for one of them, or open its page when it won't ask (again)."""
    from . import ears

    if what == "microphone":
        ok = {"yes": True, "no": False}.get(ears.allowed()) if ears.allowed() != "ask" else ears.ask()
    elif what == "notifications":
        ok = notify.allowed(ask=True)
    elif what == "files":
        ok = desktopctl._files(True)
    elif what == "automation":
        ok = desktopctl._automation(True)
    else:
        ok = desktopctl.mac_permissions((what,)).get(what) or what == "screen" and desktopctl.may_see_apps()
    if ok is False:
        desktopctl.open_privacy_pane(what)
    return ok


def _walk() -> None:
    """One after the other: macOS' questions, then a switch for whatever is still off. Ends when you close the page (nobody
    asks for state() any more)."""
    def here() -> bool:
        return _WALK["now"] != "" and time.time() - _WALK["seen"] < 20
    try:
        got = access()
        for what in QUESTIONS:
            if got[what] is None:
                if not here():
                    return
                _WALK["now"] = what
                _ask(what)
                _WALK["seen"] = max(_WALK["seen"], time.time() - 10)  # the page may have waited behind macOS' question
        for what in (*SWITCHES, "automation", "files", "microphone"):
            if access()[what] in (True, None) and what not in SWITCHES:
                continue
            if not here():
                return
            _WALK.update(now=what, switch=True)
            if _ask(what) is not False:
                continue
            t0 = time.time()
            while access()[what] is not True:
                if not here() or time.time() - t0 > PATIENCE:
                    return
                time.sleep(0.5)
        _front()
    finally:
        _WALK.update(now="", switch=False, thread=None)


def _front() -> None:
    from . import island

    island.window("open_main", "")
