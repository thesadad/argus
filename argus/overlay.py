"""What Argus draws on top of your screen (desktop control, part 2).

The desktop app keeps a transparent window over the whole screen. Clicks go straight through it, it is left out of
screenshots and screen sharing, and it only ever draws what this module says:

  * marks the AI places when you ask to be shown how ("Show me"): a pointer with a short instruction, a ring, an
    arrow, a caption. They come from `desktop_show` and replace each other; nothing on screen is touched;
  * where each pointer step of `desktop_do` lands and what it does ("Clicking "New Note""), while Argus acts;
  * a soft glow at the screen's edge while Argus works from the bar, and a pill that says how to stop it.

When you click on (or right next to) the pointer Argus showed you, that step counts as done: the bar asks for the
next one by itself, so "Show me" walks you through a task one click at a time.

State lives here, in the Argus process. The overlay page long-polls /api/overlay; the bar reads the same state.
"""
from __future__ import annotations

import json
import re
import threading
import time

from . import desktopctl, screenctl, skills
from .desktopctl import DesktopError
from .skills import skill

MARK_TTL = 180  # seconds a Show-me mark stays up if nobody clears it
ACTION_TTL = 1.8  # seconds the "Clicking …" ring of an action stays
NOTE_TTL = 5
MAX_MARKS = 8
FOLLOW_PX = 36  # a click this close to a pointer mark counts as "done"

# The hotkey that opens the bar from any app. macOS 15 refuses hotkeys whose only modifiers are Option (or
# Option+Shift), so the defaults use Command or Control.
DEFAULT_HOTKEY = {"darwin": "cmd+shift+space", "win32": "ctrl+alt+space"}
HOTKEY_KEYS = {"space", *"abcdefghijklmnopqrstuvwxyz0123456789", *(f"f{i}" for i in range(1, 13))}

_cv = threading.Condition()
S: dict = {"v": 0, "marks": [], "action": None, "working": False, "app": "", "acting": "", "note": "",
           "note_at": 0.0, "followed": 0, "seen": 0.0, "watch": None}


# With Claude Code as the brain the tools run in Argus' MCP server, a process with no screen window of its own. What they
# draw is passed on to the app (mcp_server.py sets RELAY, the approval bridge hands it to receive()).
RELAY = None
DRAWS = ("set_marks", "clear", "acting", "action", "note")


def _passed_on(what: str, *args) -> bool:
    if RELAY is None:
        return False
    try:
        if RELAY(what, list(args)):
            S["seen"] = time.time()  # the app has a drawing window open
    except Exception:  # noqa: BLE001 - a drawing that doesn't arrive must never stop the step it belongs to
        pass
    return True


def receive(what: str, args: list) -> bool:
    """In the app: draw what the MCP server asked for. Whether a window is there to draw it."""
    if what in DRAWS:
        globals()[what](*args)
    return connected()


def _bump() -> None:
    """Call with _cv held: wake the overlay page and the bar."""
    S["v"] += 1
    _cv.notify_all()


def snapshot() -> dict:
    now = time.time()
    with _cv:
        marks = [m for m in S["marks"] if m["until"] > now]
        act = S["action"] if S["action"] and S["action"]["until"] > now else None
        return {"v": S["v"], "now": now, "marks": marks, "action": act, "working": S["working"], "app": S["app"],
                "acting": S["acting"], "note": S["note"] if now - S["note_at"] < NOTE_TTL else "",
                "followed": S["followed"],
                "units": "pixels" if screenctl.sys.platform == "win32" else "points"}


def wait(since: int, timeout: float = 25) -> dict:
    """Long poll: return as soon as something changed after version `since` (or after `timeout` seconds)."""
    with _cv:
        S["seen"] = time.time()
        _cv.wait_for(lambda: S["v"] != since, timeout)
        S["seen"] = time.time()
    return snapshot()


def connected() -> bool:
    """Is an overlay window drawing right now (it polls at least every 25 seconds)?"""
    return time.time() - S["seen"] < 40


def set_marks(marks: list[dict], app: str = "") -> None:
    if _passed_on("set_marks", marks, app):
        return
    with _cv:
        until = time.time() + MARK_TTL
        S["marks"] = [{**m, "until": until} for m in marks[:MAX_MARKS]]
        S["app"] = app or S["app"]
        _bump()
    if any(m["kind"] == "point" for m in marks):
        _watch_follow()


def clear() -> None:
    if _passed_on("clear"):
        return
    with _cv:
        if S["marks"] or S["action"]:
            S["marks"], S["action"] = [], None
            _bump()


def working(on: bool, app: str = "") -> None:
    """Argus is (or stopped) working on something you asked from the bar: the edge glow."""
    with _cv:
        S["working"], S["app"] = bool(on), (app or S["app"]) if on else S["app"]
        if not on:
            S["acting"], S["action"] = "", None
        _bump()


def acting(app: str | None) -> None:
    """A desktop_do batch starts (app) or ends (None). The bar steps aside while the pointer moves."""
    if _passed_on("acting", app):
        return
    with _cv:
        S["acting"] = app or ""
        if app:
            S["marks"] = []  # Show-me marks would only be in the way now
        _bump()


def action(x: float | None, y: float | None, caption: str) -> None:
    if _passed_on("action", x, y, caption):
        return
    with _cv:
        S["action"] = {"x": x, "y": y, "caption": caption[:90], "until": time.time() + ACTION_TTL}
        _bump()


def note(text: str) -> None:
    if _passed_on("note", text):
        return
    with _cv:
        S["note"], S["note_at"] = text[:140], time.time()
        _bump()


# --------------------------------------------------------------------------- settings: the bar's hotkey, the overlay

def parse_hotkey(text: str, plat: str | None = None) -> tuple[list[str], str] | None:
    """"cmd+shift+space" -> (["cmd", "shift"], "space"); None for "off". Raises DesktopError if it can't work."""
    plat = plat or screenctl.sys.platform
    t = desktopctl._combo(str(text or "").strip().lower().replace("option", "alt").replace("control", "ctrl")
                          .replace("command", "cmd"))
    if t in ("", "off", "none"):
        return None
    *mods, key = t.split("+")
    mods = sorted(set(mods), key=["cmd", "ctrl", "alt", "shift"].index) if set(mods) <= {"cmd", "ctrl", "alt", "shift"} else None
    if mods is None or key not in HOTKEY_KEYS:
        raise DesktopError(f"{text!r} isn't a shortcut Argus can use: modifiers (cmd, ctrl, alt, shift) plus a "
                           "letter, digit, F-key or space")
    if plat != "darwin" and "cmd" in mods:
        raise DesktopError("cmd is a Mac key: use ctrl or alt")
    if not {"cmd", "ctrl", "alt"} & set(mods):
        raise DesktopError("a shortcut needs cmd, ctrl or alt, or it would get in the way of typing")
    if plat == "darwin" and not {"cmd", "ctrl"} & set(mods):
        raise DesktopError("macOS doesn't allow shortcuts that use only Option (and Shift): add Command or Control")
    return mods, key


def settings() -> dict:
    saved = skills.store().get("desktop_settings", {}) or {}
    hk = saved.get("hotkey")
    if hk is None:
        hk = DEFAULT_HOTKEY.get(screenctl.sys.platform, "off")
    return {"hotkey": hk, "overlay": bool(saved.get("overlay", True)),
            "bar_ready": screenctl.sys.platform in ("darwin", "win32")}


def save_settings(patch: dict) -> dict:
    cur = skills.store().get("desktop_settings", {}) or {}
    if "hotkey" in patch:
        parsed = parse_hotkey(patch["hotkey"])  # raises if it can't work
        cur["hotkey"] = "off" if parsed is None else "+".join([*parsed[0], parsed[1]])
    if "overlay" in patch:
        cur["overlay"] = bool(patch["overlay"])
    skills.store().put("desktop_settings", cur)
    for fn in HOOKS:  # the desktop app re-binds the hotkey / shows or hides the overlay at once
        try:
            fn()
        except Exception:
            pass
    return settings()


HOOKS: list = []


def bar_prompt(mode: str, app: str) -> str:
    """What the AI is told when you ask from the bar."""
    where = f"over {app}" if app else "from another app"
    if mode == "show":
        return (f"The user opened the Argus bar {where} and wants to be SHOWN how, not to have it done for them. "
                f"Use desktop_look{f'({app!r}, screen=True)' if app else ''} to see the window, then desktop_show to "
                "point at exactly ONE next thing: a pointer whose label is a short instruction (\"Click Export\"). "
                "Reply in one or two short sentences. Never click or type for them. When they click it you'll get "
                "\"Done. What's next?\": look again and show the next step. When the task is finished, say so and "
                "clear the screen with desktop_show(app, \"clear\").")
    return (f"The user opened the Argus bar {where} and wants it done. Read the app's controls first "
            f"(desktop_look{f'({app!r})' if app else ''}); for things you can only see, batch pointer steps with "
            "desktop_do. Keep replies short: what you did, and anything you need from them.")


# --------------------------------------------------------------------------- following along in "Show me"

def _watch_follow() -> None:
    if S["watch"] is not None and S["watch"].is_alive():
        return
    S["watch"] = threading.Thread(target=_follow_loop, daemon=True, name="argus-follow")
    S["watch"].start()


def _follow_loop() -> None:
    """While a pointer mark is up, a click of yours on it means "done": the mark goes and the bar asks what's next."""
    plat, was_down = screenctl.platform(), False
    while True:
        with _cv:
            points = [m for m in S["marks"] if m["kind"] == "point" and m["until"] > time.time()]
        if not points:
            return
        try:
            down = plat.button_down()
        except Exception:
            return
        if down and not was_down and not S["acting"]:
            try:
                cx, cy = plat.cursor()
            except DesktopError:
                return
            hit = next((m for m in points if abs(m["x"] - cx) <= FOLLOW_PX + m.get("r", 0)
                        and abs(m["y"] - cy) <= FOLLOW_PX + m.get("r", 0)), None)
            if hit:
                with _cv:
                    S["marks"] = []
                    S["followed"] += 1
                    _bump()
        was_down = down
        time.sleep(0.03)


# --------------------------------------------------------------------------- the tool

_NUM = r"-?\d+(?:\.\d+)?"


def _label(rest: str) -> str:
    t = re.sub(r"\s+", " ", rest).strip()
    if len(t) >= 2 and t[0] in "\"“" and t[-1] in "\"”":  # the whole label in quotes
        t = t[1:-1].strip()
    return t[:80]


def parse(app: str, marks: str | list) -> list[dict]:
    """Marks from the AI (pixels in the latest screenshot of `app`) -> marks in screen coordinates."""
    if isinstance(marks, str) and marks.strip().startswith("["):
        try:
            marks = json.loads(marks)
        except ValueError:
            pass
    lines = marks if isinstance(marks, list) else [ln for ln in str(marks).splitlines() if ln.strip()]
    out = []
    for raw in lines[:MAX_MARKS + 1]:
        line = str(raw).strip()
        op, _, rest = line.partition(" ")
        op = op.lower()
        nums = re.match(rf"\s*((?:{_NUM}\s+){{0,4}})(.*)$", rest + " ")
        vals = [float(v) for v in (nums.group(1).split() if nums else [])]
        text = _label(nums.group(2) if nums else rest)
        if op == "clear":
            return []
        if op == "caption":
            out.append({"kind": "caption", "text": _label(rest)})
            continue
        shot = screenctl._shot(app)
        scale = shot.w / shot.iw
        if op in ("point", "pointer") and len(vals) >= 2:
            x, y = shot.to_screen(vals[0], vals[1])
            out.append({"kind": "point", "x": round(x, 1), "y": round(y, 1), "text": text})
        elif op in ("circle", "ring", "box") and len(vals) >= 2:
            x, y = shot.to_screen(vals[0], vals[1])
            r = max(14.0, min(400.0, (vals[2] if len(vals) >= 3 else 40) * scale))
            out.append({"kind": "circle", "x": round(x, 1), "y": round(y, 1), "r": round(r, 1), "text": text})
        elif op == "arrow" and len(vals) >= 4:
            x, y = shot.to_screen(vals[0], vals[1])
            x2, y2 = shot.to_screen(vals[2], vals[3])
            out.append({"kind": "arrow", "x": round(x, 1), "y": round(y, 1), "x2": round(x2, 1), "y2": round(y2, 1),
                        "text": text})
        else:
            raise DesktopError(f"can't read the mark {line[:60]!r}: use point X Y label, circle X Y [R] label, "
                               "arrow X1 Y1 X2 Y2 label, caption text, or clear")
    if len(out) > MAX_MARKS:
        raise DesktopError(f"at most {MAX_MARKS} marks at once: show one step at a time")
    return out


@skill
def desktop_show(app: str, marks: str) -> str:
    """Point something out on the user's screen without touching anything, for when they ask to be SHOWN how.

    Call desktop_look(app, screen=True) first: coordinates are pixels in that screenshot. One mark per line:
      point 412 230 Click "Export"        a pointer with a short instruction (the next thing they should do)
      circle 412 230 60 The export menu   a ring around something (radius in picture pixels)
      arrow 100 400 412 230 Drag it here  an arrow
      caption Step 2 of 4: name the file  a line of text at the top of the screen
    The marks replace what you showed before; `clear` alone removes everything. Show ONE step at a time. When the
    user clicks your pointer, you'll get a message that they did: look again and show the next step.
    """
    try:
        screenctl._need_screen(app)
        found = parse(app, marks)
    except DesktopError as e:
        return f"Couldn't show that: {e}"
    if not found:
        clear()
        return "Cleared what was shown on screen."
    set_marks(found, app)
    words = "; ".join(f"{m['kind']} {m.get('text') or ''}".strip() for m in found)
    tail = "" if connected() else (" (No overlay window is open, so the user can't see it: describe the step in words "
                                   "too. The overlay comes with the Argus desktop app.)")
    return f"Showing on screen over {app}: {words}.{tail}"
