"""What Argus draws on top of your screen (desktop control, part 2).

The desktop app keeps a transparent window over the whole screen. Clicks go straight through it, it is left out of
screenshots and screen sharing, and it only ever draws what this module says:

  * marks the AI places when you ask to be shown how ("Show me"): a pointer with a short instruction, a ring, an
    arrow, a caption. They come from `desktop_show` and replace each other; nothing on screen is touched;
  * the work itself, while Argus is at it: a frame around the window it's using, Argus' own pointer where each step lands with what
    it does ("Clicking "New Note""), and the keys it presses. (Windows, for now: a ring, a glow along the screen's edges and a line
    that says how to stop it.)

It also keeps account of the job Argus is doing in your apps, whoever gave it (the chat, the bar, "Hey Argus", Claude Code):
the app, the last steps, what Argus says about it. On the Mac the island at the top of the screen shows it (island.py).

When you click on (or right next to) the pointer Argus showed you, that step counts as done: the bar asks for the
next one by itself, so "Show me" walks you through a task one click at a time.

State lives here, in the Argus process. The overlay page long-polls /api/overlay; the bar reads the same state.
"""
from __future__ import annotations

import itertools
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
STEPS = 6       # how many of the last steps of a job are kept
ALONE = 20      # a job nobody says the end of is over after this many seconds without a step
ACTS = 8        # how many of the last things to draw are kept, so that quick ones aren't missed

# The hotkey that opens the bar from any app. macOS 15 refuses hotkeys whose only modifiers are Option (or
# Option+Shift), so the defaults use Command or Control.
DEFAULT_HOTKEY = {"darwin": "cmd+shift+space", "win32": "ctrl+alt+space"}
HOTKEY_KEYS = {"space", *"abcdefghijklmnopqrstuvwxyz0123456789", *(f"f{i}" for i in range(1, 13))}

_cv = threading.Condition()
S: dict = {"v": 0, "marks": [], "action": None, "acts": [], "frame": None, "screen": None, "working": False, "app": "", "acting": "",
           "note": "", "note_at": 0.0, "followed": 0, "seen": 0.0, "watch": None, "frames": None}


# With Claude Code as the brain the tools run in Argus' MCP server, a process with no screen window of its own. What they
# draw is passed on to the app (mcp_server.py sets RELAY, the approval bridge hands it to receive()).
RELAY = None
DRAWS = ("set_marks", "clear", "acting", "action", "note", "looking", "writing")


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
                "followed": S["followed"], "acts": list(S["acts"]), "frame": S["frame"], "screen": S["screen"],
                "job": {**{k: JOB[k] for k in ("id", "on", "app", "hands")}, "bad": bool((JOB["news"] or {}).get("bad"))},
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
    _on_display(next(((m["x"], m["y"]) for m in marks if "x" in m), None))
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


ASIDE: list = []  # told when Argus begins (True) and stops (False) using the pointer, before it does


def acting(app: str | None) -> None:
    """A desktop_do batch starts (app) or ends (None). The bar steps aside while the pointer moves."""
    if _passed_on("acting", app):
        return
    for fn in ASIDE:
        try:
            fn(bool(app))
        except Exception:  # noqa: BLE001 - a window's trouble must not stop the work
            pass
    if app:
        begin(app=app)
    with _cv:
        S["acting"] = app or ""
        if app:
            S["marks"] = []  # Show-me marks would only be in the way now
        JOB.update(hands=bool(app), at=time.time())
        _bump()
    _tell()


def action(x: float | None, y: float | None, caption: str, kind: str = "click", keys: str = "", app: str = "", mouse: bool = False) -> None:
    """The step Argus takes now: where on the screen (if it has a place), in words, what kind it is, and which keys it presses.
    `mouse`: your own pointer goes there, so Argus' isn't drawn as well."""
    if _passed_on("action", x, y, caption, kind, keys, app, mouse):
        return
    one = {"id": next(_IDS), "x": x, "y": y, "caption": caption[:90], "kind": kind, "keys": caps(keys), "mouse": bool(mouse),
           "until": time.time() + ACTION_TTL}
    with _cv:
        S["action"], S["acts"] = one, [*S["acts"][1 - ACTS:], one]
        _bump()
    _step(app or S["acting"], kind, caption, x, y, keys)


def looking(app: str, what: str = "") -> None:
    """Argus reads the app's window. `what`: what it does there, when that says more than "Looking at Notes"."""
    if desktopctl.blocked(app) or _passed_on("looking", app, what):  # the looking itself says that it isn't allowed
        return
    what = what or f"Looking at {app}"
    with _cv:
        S["acts"] = [*S["acts"][1 - ACTS:], {"id": next(_IDS), "x": None, "y": None, "caption": what, "kind": "look",
                                              "keys": [], "mouse": False, "until": time.time() + ACTION_TTL}]
        _bump()
    _step(app, "look", what)


def writing(app: str, lines: int, code: bool = False) -> None:
    """The AI is writing something longer that will be typed into the app: how far it is, in one step that counts up."""
    if desktopctl.blocked(app) or _passed_on("writing", app, lines, code):
        return
    text = f"{'Writing code' if code else 'Writing'} · {lines} lines"
    with _cv:
        last = JOB["steps"][-1] if JOB["on"] and JOB["steps"] else None
        if last is not None and last["kind"] == "write":
            JOB["steps"] = [*JOB["steps"][:-1], {**last, "text": text, "at": time.time()}]
            JOB["at"] = time.time()
    if last is not None and last["kind"] == "write":
        _tell()
    else:
        _step(app, "write", text)


def note(text: str) -> None:
    if _passed_on("note", text):
        return
    with _cv:
        S["note"], S["note_at"] = text[:140], time.time()
        _bump()
    if JOB["on"]:
        news(text)


# --------------------------------------------------------------------------- the job Argus is doing in your apps

JOB: dict = {"id": 0, "on": False, "chat": "", "via": "", "wish": "", "app": "", "since": 0.0, "at": 0.0, "hands": False, "steps": [],
             "news": None}
FEED: list = []  # told about every change of it (island.py)
_IDS = itertools.count(1)
_CAPS = {"cmd": "⌘", "ctrl": "⌃", "alt": "⌥", "shift": "⇧", "return": "↩", "enter": "↩", "delete": "⌫", "backspace": "⌫",
         "forwarddelete": "⌦", "escape": "esc", "tab": "⇥", "space": "space", "left": "←", "right": "→", "up": "↑", "down": "↓",
         "pageup": "⇞", "pagedown": "⇟", "home": "↖", "end": "↘"}


def caps(keys: str) -> list[str]:
    """"cmd+shift+s" -> what is printed on those keys."""
    parts = [k for k in re.split(r"\+(?=.)", str(keys or "").strip()) if k]
    return [_CAPS.get(k.lower(), k.upper() if len(k) == 1 else k.removeprefix("numpad")) if screenctl.sys.platform == "darwin"
            else k.upper() if len(k) == 1 else k.capitalize() for k in parts][:6]


def job() -> dict:
    with _cv:
        return {**JOB, "steps": list(JOB["steps"])}


def _tell() -> None:
    for fn in FEED:
        try:
            fn(job())
        except Exception:  # noqa: BLE001 - showing the work must never stop it
            pass


def begin(chat: str = "", app: str = "", via: str = "", wish: str = "") -> None:
    """Argus starts working in your apps, or goes on with it. `chat`: the conversation it does that for, if there is one, and
    `via` where you asked ("voice", "bar" or "chat"); `wish`: what you asked for."""
    now = time.time()
    with _cv:
        if not JOB["on"] or chat and JOB["chat"] not in ("", chat) or not JOB["chat"] and now - JOB["at"] > ALONE:
            JOB.update(id=next(_IDS), on=True, chat=chat, via=via, wish="", app="", since=now, hands=False, steps=[], news=None)
        JOB.update(chat=chat or JOB["chat"], via=via or JOB["via"], wish=" ".join(wish.split())[:300] or JOB["wish"], app=app or JOB["app"], at=now)
    _watch_window()
    _tell()


def _step(app: str, kind: str, text: str, x: float | None = None, y: float | None = None, keys: str = "") -> None:
    begin(app=app)
    with _cv:
        one = {"id": next(_IDS), "kind": kind, "text": " ".join(text.split())[:120], "app": app or JOB["app"], "x": x, "y": y,
               "keys": caps(keys), "at": time.time()}
        JOB["steps"] = [*JOB["steps"][1 - STEPS:], one]
    _tell()


def news(text: str) -> None:
    """What Argus says about the job while it's at it."""
    text = str(text or "").strip()
    if not text or not JOB["on"]:
        return
    with _cv:
        JOB.update(news={"id": next(_IDS), "text": text[:600], "bad": False}, at=time.time())
    _tell()


def end(chat: str = "", text: str = "", bad: bool = False) -> None:
    """The job is done (or given up): `text` is what Argus says at the end. Only for the chat that has it."""
    with _cv:
        if not JOB["on"] or JOB["chat"] != chat:
            return
        JOB.update(on=False, hands=False, at=time.time(),
                   news={"id": next(_IDS), "text": text.strip()[:1200], "bad": bad} if text.strip() and JOB["steps"] else None)
        _bump()
    _tell()


# --------------------------------------------------------------------------- the window Argus is using

DISPLAY: list = []  # told where on the screens something is drawn, so that the window for it is on the right one (companion.py)


def _on_display(at: tuple[float, float] | None) -> None:
    for fn in DISPLAY if at else ():
        try:
            fn(*at)
        except Exception:  # noqa: BLE001 - then it stays on the display it's on
            pass


def on_screen(box: list[float] | None) -> None:
    """The display the drawing window covers now: what's drawn is placed from its top left corner."""
    with _cv:
        if box != S["screen"]:
            S["screen"] = box
            _bump()


def _at_work() -> bool:
    return JOB["on"] and (bool(JOB["chat"]) or time.time() - JOB["at"] < ALONE)


def _watch_window() -> None:
    """While Argus works in an app, know where its window is, so that what's drawn around it stays with it."""
    with _cv:
        if S["frames"] is not None or not connected():
            return
        S["frames"] = threading.Thread(target=_window_loop, daemon=True, name="argus-frame")
    S["frames"].start()


def _window_loop() -> None:
    plat, moved = screenctl.platform(), 0.0
    while True:
        with _cv:
            if not (_at_work() and connected()):
                S["frames"] = None
                if S["frame"] is not None:
                    S["frame"] = None
                    _bump()
                return
        try:
            box = plat.in_sight(JOB["app"]) if JOB["app"] else None
        except Exception:  # noqa: BLE001 - no frame then; the work goes on
            box = None
        if box is not None and box != S["frame"]:
            _on_display((box[0] + box[2] / 2, box[1] + box[3] / 2))
        with _cv:
            if box != S["frame"]:
                S["frame"], moved = box, time.time()
                _bump()
        time.sleep(0.03 if time.time() - moved < 0.5 else 0.1)  # you're moving it: keep up


def follow(events, chat: str, via: str = "chat", wish: str = ""):
    """Pass on what happens in a chat, and keep account of the work in apps in it."""
    said, bad = "", False
    try:
        for ev in events:
            kind = ev["type"]
            if kind == "tool_call" and str(ev["name"]).startswith("desktop_") and ev["name"] not in ("desktop_apps", "desktop_show"):
                try:
                    app = str(json.loads(ev["args"] or "{}").get("app") or "")
                except (ValueError, AttributeError):
                    app = ""
                begin(chat, "" if desktopctl.blocked(app) else app, via, wish)
            if kind in ("tool_call", "writing") and said.strip() or kind == "text" and ev.get("say"):  # what it says on the way
                if JOB["chat"] == chat:
                    news(ev["text"] if kind == "text" else said)
                said = ""
            elif kind in ("text", "error"):
                said, bad = said + ev["text"], bad or kind == "error"
            yield ev
    finally:
        end(chat, said, bad)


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


def bar_prompt(mode: str, app: str, aloud: bool = False, deep: bool = False) -> str:
    """What the AI is told when you ask from the bar, or out loud with "Hey Argus"."""
    if app and desktopctl.blocked(app):  # a terminal, a password manager, …
        return (f"The user {'said this to Argus' if aloud else 'opened the Argus bar'} while {app} was in front. Argus has to leave that app alone: "
                "don't look at it or work in it. They want this done, not explained, with whatever else fits.")
    if aloud and deep:
        return (f"The user said this to Argus out loud{f' while {app} was in front' if app else ''}. It asks for thorough work, so take the steps it "
                "needs with every tool that fits: deep_search and the web, files and documents, their notes and inbox, the team (delegate, "
                "start_goal). Look at the app in front only if they mean what is on their screen. Answer in two parts. First, one paragraph "
                "of two or three short, friendly everyday sentences with what you found or did: only this part is read out loud. Then an "
                "empty line and the complete answer for the screen, well structured, with sources where you used any.")
    if aloud:
        return (f"The user said this to Argus while {f'{app} was' if app else 'another app was'} in front, and wants it done, not explained. "
                f"If it's about what is on their screen, look at that app first (desktop_look{f'({app!r})' if app else ''}) and do it "
                "there with desktop_do; otherwise leave that app alone and use what fits: the web, files, reminders, their inbox, the team. Your answer is read out loud in a conversation: "
                "talk like a warm, friendly person, in one to three short everyday sentences, without lists, symbols or stiff phrases.")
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
