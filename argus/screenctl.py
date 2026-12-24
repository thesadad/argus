"""Seeing the screen and using the pointer: Argus operates any app, also ones whose controls it can't read.

desktopctl.py reads an app's controls as text (fast, exact, never moves your mouse). Many apps draw their own
interface (photo, video and sound editors, design tools, games, Electron apps with poor accessibility), so this module
adds the other half: look at the app's window, then click, drag, scroll and type at positions in that picture.

* **Text first.** `desktop_look` reads the controls; it adds a screenshot only when they aren't enough (or when asked).
* **Several actions per AI call.** `desktop_do` runs a short list of steps ("click 412 230", "type Hello",
  "key cmd+s") in one go, so a form takes one round trip instead of ten.
* **You stay in charge.** When you use the mouse, Argus waits until you're done, looks at the window again if you changed
  something there, and goes on by itself. Pressing Esc twice stops everything, until you send a new message.

Safety, on top of desktopctl's rules (off by default, desktopctl.blocked apps, what sends, buys or deletes asks first):
* **Off by default, separately** from app control: Settings → Desktop apps → "Let Argus see the screen and use the pointer".
* Before every click Argus checks what is under that spot: it must be the app you approved, never a desktopctl.blocked app
  (a terminal, settings, a password manager…). A button that sends, buys, pays, deletes or publishes is never
  clicked inside a batch: Argus stops and asks you for that one click.
* It never types while macOS reports a password field (secure input), never types secrets, and treats everything it
  sees on screen as untrusted, like a web page.
* Screenshots stay in a private folder in Argus' data and only the last few are kept. A cloud AI model receives the
  ones it looks at; with a local model nothing leaves the computer. Claude Code also keeps them with its chat history.
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from pathlib import Path

from . import desktopctl, eyes, security, skills
from .desktopctl import DesktopError  # desktopctl imports this module at its very end
from .skills import skill

MAX_SIDE = 1280          # the long side of a screenshot the model sees (sharper costs more and isn't more accurate)
MAX_PATCHES = 1568       # Claude counts 28×28-pixel squares and shrinks a bigger picture, which shifts every position in it
MAX_STEPS = 25
LINE_BREAK = "a line break that sends"  # what you approve when typed text would send a message by itself
CODE = "code"  # … and when what is typed can run in the app
KEEP_SHOTS = 6
SPEEDS = {"instant": 0.0, "fast": 0.12, "watch": 0.45}  # seconds a pointer move takes
TAKEOVER_PX = 6          # the mouse moved this far from where Argus left it: you have it now
REST = 1.2               # … and Argus goes on once it has been still for this long (longer if you take it again soon)
REST_CLICK = 2.5         # … or this long after you clicked or typed
PATIENCE = 180           # seconds it waits for you like that before it gives up
LOCKED_WAIT = 600        # … and while the screen is locked

_SHOTS: dict[str, "Shot"] = {}       # app key -> the last picture the model saw of it
_APPROVED: dict[str, set[str]] = {}  # hash of a desktop_do/desktop_click_at call -> labels you approved for it
STATE = {"stop": "", "last": None, "active": 0.0, "esc": None, "acted": 0.0, "trail": [], "trail_at": 0.0, "shown": "",
         "app": "", "home": {}, "rest": REST, "went_on": 0.0,  # home: where Argus last used the pointer in each app
         "new_line": "",  # the app in which its last step was a Return: before the cursor there is only what the editor put there
         "busy": 0, "waited": 0.0}  # requests being worked on, and how long the current one has waited for you
_LOCK = threading.Lock()


class Stopped(DesktopError):
    """You stopped Argus. `short` is what you're told; the whole text is for the model, so it doesn't try on."""
    short = ""


class Disturbed(DesktopError):
    """You did something in the app Argus is working in. Nothing went wrong: it has to look again before it goes on."""


# --------------------------------------------------------------------------- settings

def settings() -> dict:
    s = desktopctl.settings()
    saved = skills.store().get("desktop_settings", {}) or {}
    speed = str(saved.get("pointer_speed") or "fast")
    return {"screen": bool(saved.get("screen", False)), "pointer_speed": speed if speed in SPEEDS else "fast",
            "enabled": s["enabled"]}


def save_settings(patch: dict) -> dict:
    cur = skills.store().get("desktop_settings", {}) or {}
    if "screen" in patch:
        cur["screen"] = bool(patch["screen"])
    if patch.get("pointer_speed") in SPEEDS:
        cur["pointer_speed"] = patch["pointer_speed"]
    skills.store().put("desktop_settings", cur)
    return settings()


def _need_screen(app: str) -> None:
    desktopctl._need(app)
    if not settings()["screen"]:
        raise DesktopError("seeing the screen and using the pointer is off. Only the owner can turn it on, in this Argus app: "
                           "Settings → Desktop apps → 'Let Argus see the screen and use the pointer'.")


# --------------------------------------------------------------------------- pictures and coordinates

@dataclass
class Shot:
    app: str
    x: float   # the captured area, in screen coordinates (points on macOS, pixels on Windows/Linux)
    y: float
    w: float
    h: float
    iw: int    # the picture the model sees, in pixels
    ih: int
    path: str = ""
    at: float = 0.0
    win: int = 0  # the window's number, to find it again after it was moved; 0 where that can't be told
    img: object = field(default=None, repr=False)  # as taken, until its text has been read
    read: list | None = field(default=None, repr=False)

    def labels(self) -> list:
        """The words in the picture with their places (eyes.py), read on this computer when they're first needed."""
        if self.read is None:
            self.read = eyes.read(self.img, (self.iw, self.ih)) if self.img is not None else []
            self.img = None
        return self.read

    def to_screen(self, px: float, py: float) -> tuple[float, float]:
        if not (0 <= px <= self.iw and 0 <= py <= self.ih):
            raise DesktopError(f"({px:g}, {py:g}) is outside the {self.iw}×{self.ih} picture of {self.app}")
        return self.x + px * self.w / self.iw, self.y + py * self.h / self.ih


def _folder() -> Path:
    d = Path(skills._cfg()["data_dir"]) / "screens"
    d.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(d, 0o700)
    except OSError:
        pass
    return d


def _prune(folder: Path) -> None:
    files = sorted(folder.glob("screen-*.jpg"), key=lambda p: p.stat().st_mtime)
    for p in files[:-KEEP_SHOTS]:
        p.unlink(missing_ok=True)


def _fit(w: int, h: int) -> tuple[int, int]:
    """The size of the picture the model gets: small enough that no model shrinks it again, so the positions it gives
    are positions in this very picture."""
    scale = min(1.0, MAX_SIDE / max(w, h))
    while True:
        iw, ih = max(1, round(w * scale)), max(1, round(h * scale))
        if -(-iw // 28) * -(-ih // 28) <= MAX_PATCHES:
            return iw, ih
        scale *= 0.99


def _take(app: str) -> Shot:
    """The app's front window as it is now, not saved anywhere."""
    _need_screen(app)
    plat, k = platform(), desktopctl._key(app)
    if plat.front_is(app) is False:  # a picture of the screen shows what's on top: the app has to be
        with plat.front(app):
            time.sleep(0.15)
    before = max((s for s in (_SHOTS.get(k), _GLANCES.get(k)) if s), key=lambda s: s.at, default=None)
    for _ in range(4):
        x, y, w, h = box = plat.window_now(app, (before.x, before.y, before.w, before.h) if before else None)
        win, img = plat.window_id(app), plat.picture(app, x, y, w, h)
        if not plat.gone(app, box):
            break  # otherwise it moved while the picture was taken: that one shows a part of what's behind it
        before = None
    else:
        raise DesktopError(f"{app}'s window keeps moving or changing its size, so there is no picture of it yet. Wait a moment, then look again")
    return Shot(app, x, y, w, h, *_fit(img.width, img.height), at=time.time(), win=win, img=img)


def capture(app: str) -> Shot:
    """A picture of the app's window for the model, scaled for it. Positions the model gives are in this picture."""
    shot = _take(app)
    img, iw, ih = shot.img, shot.iw, shot.ih
    if (iw, ih) != (img.width, img.height):
        from PIL import Image

        img = img.resize((iw, ih), Image.LANCZOS)
    folder = _folder()
    path = folder / f"screen-{desktopctl._key(app).replace(' ', '-')[:30]}-{int(time.time() * 1000)}.jpg"
    img.convert("RGB").save(path, "JPEG", quality=72)
    _prune(folder)
    shot.path = str(path)
    _SHOTS[desktopctl._key(app)] = shot
    return shot


_GLANCES: dict[str, Shot] = {}


def glance(app: str) -> Shot:
    """The window as it is right now, only to read what it says: nobody is shown this picture and it isn't kept. The last
    one is used again as long as nothing was done since."""
    k = desktopctl._key(app)
    last = max((s for s in (_SHOTS.get(k), _GLANCES.get(k)) if s), key=lambda s: s.at, default=None)
    if last is None or last.at <= STATE["acted"] or time.time() - last.at > 5:
        last = _GLANCES[k] = _take(app)
    return last


def _labels_now(app: str) -> list[eyes.Label]:
    k, now = desktopctl._key(app), glance(app)
    shown = _SHOTS.get(k)
    if shown is None or (shown.x, shown.y, shown.w, shown.h) != (now.x, now.y, now.w, now.h):
        _SHOTS[k] = now  # it moved or changed its size: positions in the old picture mean nothing any more
    return now.labels()


def find_text(app: str, label: str) -> list[tuple[str, float, float]]:
    """Where the app's window says this: (the words there, x, y), positions as for a click."""
    return [(t.text, *t.middle) for t in eyes.find(_labels_now(app), label)]


def find_field(app: str, label: str) -> list[tuple[float, float]]:
    """Where to click to type into the field with this label, positions as for a click."""
    return eyes.fields(_labels_now(app), label)


# What the system says about a spot in a window that draws its own buttons: nothing useful.
_BLANK = ("", "AXWindow", "AXGroup", "AXUnknown", "AXImage", "AXScrollArea", "AXSplitGroup", "AXLayoutArea", "AXLayoutItem", "AXWebArea",
          "AXApplication", "ControlType.Window", "ControlType.Pane", "ControlType.Custom", "ControlType.Group", "ControlType.Image")


def _shot(app: str) -> Shot:
    """The picture the model's positions are in, at the place where that window is now: you may have moved it."""
    s = _SHOTS.get(desktopctl._key(app))
    if not s:
        raise DesktopError(f"look at {app} first (desktop_look with screen=true): positions are in that picture")
    box = platform().window_box(s.win) if s.win else None
    if box:
        if abs(box[2] - s.w) > 1 or abs(box[3] - s.h) > 1:
            raise Disturbed(f"{app}'s window has another size now, so positions in the last picture don't fit any more: look at it again")
        s.x, s.y = box[:2]
    return s


# --------------------------------------------------------------------------- platforms

class Platform:
    name = "none"

    def unsupported(self, what="this") -> DesktopError:
        return DesktopError(f"{what} isn't supported on {sys.platform} yet")

    def screen_size(self) -> tuple[float, float]: raise self.unsupported("seeing the screen")
    def window_bounds(self, app: str): return None
    def window_now(self, app: str, last=None):
        """Where the app's window is, for a picture of it; `last` is where it was in the picture before. The whole screen where that can't be told."""
        return self.window_bounds(app) or (0.0, 0.0, *self.screen_size())
    def gone(self, app: str, box) -> bool: return False  # is its window somewhere else now, or away
    def picture(self, app: str, x, y, w, h): return self.grab(x, y, w, h)
    def window_id(self, app: str) -> int: return 0  # the number of that window, 0 where windows have none
    def window_box(self, win: int): return None  # where the window with that number is now
    def in_sight(self, app: str): return None  # [x, y, width, height] of the app's window if you can see all of it
    def show(self, app: str) -> bool: return False  # bring the app to the front for you to watch, unless you're busy elsewhere
    def spot(self, app: str, step: dict): return None  # where a step without coordinates happens, if you can see that
    def grab(self, x, y, w, h): raise self.unsupported("seeing the screen")
    def cursor(self) -> tuple[float, float]: raise self.unsupported("using the pointer")
    def move(self, x, y): raise self.unsupported("using the pointer")
    def button(self, x, y, down: bool, which: str = "left", count: int = 1): raise self.unsupported("clicking")
    def drag_to(self, x, y): self.move(x, y)
    def scroll(self, x, y, dy: int, dx: int = 0): raise self.unsupported("scrolling")
    def type_text(self, text: str): raise self.unsupported("typing")
    def key(self, combo: str): raise self.unsupported("pressing keys")
    def at(self, x, y) -> dict: return {"app": "", "role": "", "label": "", "secure": False}
    def esc_down(self) -> bool: return False
    def since_you(self, what: str) -> float: return float("inf")  # seconds since your last "click", "key" or "move"; inf: it can't be told
    def touched(self, app: str, since: float) -> bool: return True  # did you click or type in the app since then? True when it can't be told
    def knows_cursor(self, app: str) -> bool: return True  # does the app say what has its keyboard? Those that draw their own window don't
    def button_down(self) -> bool: return False  # is your left mouse button down right now (no permission needed)
    def secure_input(self) -> bool: return False
    def locked(self) -> bool: return False  # is the screen locked, so that keys would go to the sign-in window
    def lit(self): return nullcontext()  # while this is open the display stays on: a dark one locks, and then nothing can be clicked
    def activate(self, app: str): desktopctl.backend().call("focus", app=app)
    def front_is(self, app: str) -> bool | None: return None  # None: this platform can't tell
    background_typing = False  # can type_into reach the app without it being in front?

    def may_be_quiet(self, keys: str) -> bool: return False  # might this key be done without the app in front?
    def quiet_key(self, app: str, keys: str) -> str: return ""  # do it so: what was done, or "" to press it
    def saving(self, app: str, keys: str): return None  # before a save key: a function that says afterwards whether it saved

    def at_password(self, app: str) -> bool:
        """Whether the app's cursor is in a password field."""
        return self.secure_input()

    def type_into(self, app: str, text: str):
        """Type where the app's cursor is. Keys go to whatever is in front, so never unless the app is."""
        if self.front_is(app) is False:
            raise _not_front(app)
        self.type_text(text)

    @contextmanager
    def front(self, app: str, give_back: bool = False):
        """The app in front for the steps inside (or a DesktopError)."""
        if self.activate(app) is False:
            raise _not_front(app)
        yield


MAC_CODES = {**{c: i for c, i in zip("asdfhgzxcv", [0, 1, 2, 3, 4, 5, 6, 7, 8, 9])}, "b": 11, "q": 12, "w": 13,
             "e": 14, "r": 15, "y": 16, "t": 17, "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23, "=": 24,
             "9": 25, "7": 26, "-": 27, "8": 28, "0": 29, "]": 30, "o": 31, "u": 32, "[": 33, "i": 34, "p": 35,
             "l": 37, "j": 38, "'": 39, "k": 40, ";": 41, "\\": 42, ",": 43, "/": 44, "n": 45, "m": 46, ".": 47,
             **{f"numpad{n}": c for n, c in zip("0123456789", (82, 83, 84, 85, 86, 87, 88, 89, 91, 92))}, "numpadperiod": 65, "numpadplus": 69,
             "numpadminus": 78, "numpadslash": 75, "numpadstar": 67,
             "`": 50, **desktopctl.KEYS, "backspace": 51, "f6": 97, "f7": 98, "f8": 100, "f9": 101, "f10": 109,
             "f11": 103, "f12": 111}


_SHIFTED = dict(zip("~!@#$%^&*()_+{}|:\"<>?", "`1234567890-=[]\\;',./"))  # the key under each shifted character
_WITH_SHIFT = {key: ch for ch, key in _SHIFTED.items()}

_LAYOUT: dict = {"id": "", "keys": {}, "at": 0.0}
_LAYOUT_JXA = """ObjC.import("AppKit"); ObjC.import("CoreGraphics")
var out = []
for (var c = 0; c < 51; c++) {
  var e = $.NSEvent.eventWithCGEvent($.CGEventCreateKeyboardEvent($(), c, true)), dead = !ObjC.unwrap(e.characters)
  out.push([0, 1 << 17].map(function (m) { return !dead && ObjC.unwrap(e.charactersByApplyingModifiers(m)) || "" }))
}
JSON.stringify(out)"""


def _alike(a, b) -> bool:
    """Do two pictures show the same thing (whatever moved or blinked in between)?"""
    a, b = (im.convert("L").resize((24, 24)).tobytes() for im in (a, b))
    return sum(abs(p - q) > 24 for p, q in zip(a, b)) < 0.12 * len(a)


def _layout() -> dict[str, tuple[int, bool]]:
    """The key for each character on the user's own Mac keyboard, and whether Shift goes with it: a German one has y and z the
    other way round and = above the 0. macOS tells that only to a program's first thread, so a short script asks. Empty for a
    US keyboard and when it can't be told: MAC_CODES are a US keyboard's keys."""
    if time.time() - _LAYOUT["at"] > 2:
        from Foundation import CFPreferencesAppSynchronize, CFPreferencesCopyAppValue

        CFPreferencesAppSynchronize("com.apple.HIToolbox")
        now = str(CFPreferencesCopyAppValue("AppleCurrentKeyboardLayoutInputSourceID", "com.apple.HIToolbox") or "")
        if now != _LAYOUT["id"]:
            _LAYOUT.update(id=now, keys={} if now in ("com.apple.keylayout.US", "com.apple.keylayout.ABC") else _ask_layout())
        _LAYOUT["at"] = time.time()
    return _LAYOUT["keys"]


def _ask_layout() -> dict[str, tuple[int, bool]]:
    try:
        r = subprocess.run(["osascript", "-l", "JavaScript", "-e", _LAYOUT_JXA], capture_output=True, text=True, timeout=5)
        rows = json.loads(r.stdout)
    except (subprocess.TimeoutExpired, OSError, ValueError):
        return {}
    keys: dict[str, tuple[int, bool]] = {}
    for shift in (False, True):
        for code, row in enumerate(rows):
            if len(row[shift]) == 1 and row[shift].isprintable():
                keys.setdefault(row[shift], (code, shift))
    return keys


def _your_key(last: str, mods: list[str]) -> tuple[int, list[str]]:
    """The key and modifiers on the user's own keyboard for a shortcut as it is on a US one, the way models write them."""
    here, others = _layout(), [m for m in mods if m != "shift"]
    if last in _WITH_SHIFT and not last.isdigit():  # these sit elsewhere, often with Shift: cmd+/ is cmd+shift+7 on a German one
        zoom = last == "=" and others and here.get("=", (0, False))[1]  # cmd+= is there for its +
        want = _WITH_SHIFT[last] if "shift" in mods or zoom else last
        if want in here:
            return here[want][0], others + ["shift"] * here[want][1]
    return here[last][0] if last in here else MAC_CODES[last], mods


class MacPlatform(Platform):
    name = "macos"

    def __init__(self):
        import Quartz

        self.Q = Quartz

    def screen_size(self):
        b = self.Q.CGDisplayBounds(self.Q.CGMainDisplayID())
        return float(b.size.width), float(b.size.height)

    def _windows(self, hidden=False):
        """The windows on the screen from front to back; with `hidden` all there are, on the screen or not."""
        Q = self.Q
        return Q.CGWindowListCopyWindowInfo(Q.kCGWindowListOptionAll if hidden else Q.kCGWindowListOptionOnScreenOnly
                                            | Q.kCGWindowListExcludeDesktopElements, Q.kCGNullWindowID) or []

    @staticmethod
    def _whose(pid: int) -> str:
        """The app a process belongs to. "" for the service that shows open and save dialogs inside other apps."""
        from AppKit import NSRunningApplication

        a = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        return "" if a is None or "savepanel" in str(a.bundleIdentifier() or "").lower() else str(a.localizedName() or "")

    @staticmethod
    def _box(w):
        b = w.get("kCGWindowBounds") or {}
        return tuple(float(b.get(k, 0)) for k in ("X", "Y", "Width", "Height"))

    def _front_window(self, app):
        """The app's window in front, or None: (its number, where it is, is it only passing through). A panel that floats only for an app
        that has nothing else. While a window changes to full screen or back, macOS shows a nameless one as large as the screen instead."""
        key, windows = desktopctl._key(app), self._windows()
        own = [w for w in windows if desktopctl._key(str(w.get("kCGWindowOwnerName", ""))) == key and w.get("kCGWindowAlpha", 1)
               and min(self._box(w)[2:]) > 40]
        w = next((w for w in own if w.get("kCGWindowLayer", 1) == 0), None) or max(
            (w for w in own if 0 < w.get("kCGWindowLayer", 0) < 1000), key=lambda w: self._box(w)[2] * self._box(w)[3], default=None)
        if w is None:
            return None
        wide, high = self.screen_size()
        return *self._whole(w, windows), not w.get("kCGWindowName") and self._box(w)[2] >= wide - 1 and self._box(w)[3] >= high - 1

    def _whole(self, w, windows):
        """A window with its other piece: in full screen the toolbar can be a window of its own above the page, or over the top of it."""
        x, y, wide, high = self._box(w)
        for o in windows:
            ox, oy, ow, oh = self._box(o)
            if (o.get("kCGWindowOwnerPID") == w.get("kCGWindowOwnerPID") and o.get("kCGWindowLayer", 1) == 0 and o.get("kCGWindowAlpha", 1)
                    and abs(ox - x) <= 2 and abs(ow - wide) <= 2 and 10 < min(oh, high) <= 160 and oy <= y + high + 2 and y <= oy + oh + 2):
                if oh > high:
                    w = o  # the number of the bigger one: that is the window
                y, high = min(y, oy), max(y + high, oy + oh) - min(y, oy)
        return int(w.get("kCGWindowNumber", 0)), (x, y, wide, high)

    def window_bounds(self, app):
        found = self._front_window(app)
        return found[1] if found else None

    def window_id(self, app):
        found = self._front_window(app)
        return found[0] if found else 0

    def window_box(self, win):
        windows = self._windows()
        w = next((w for w in windows if int(w.get("kCGWindowNumber", -1)) == win), None)
        return self._whole(w, windows)[1] if w is not None else None

    def window_now(self, app, last=None):
        """Once it stays where it is: a window that opens, goes to full screen or changes its size is away for a moment, or only
        passing through. Never the whole screen instead: that would show everything else you have open."""
        found = self._front_window(app)
        since = began = time.time()
        while found is None or found[1] != last:
            now = time.time()
            if found is not None and now - since >= (1.0 if found[2] else 0.06):
                break  # it has been there for a while: it is what the app shows, like a presentation
            if now - began > 3.0:
                if found is None:
                    raise DesktopError(f"{app} has no window on the screen right now")
                break
            time.sleep(0.07)
            was, found = found, self._front_window(app)
            if found != was:
                since = time.time()
        return found[1]

    def gone(self, app, box):
        return self.window_bounds(app) != box

    def _parts(self, app, area):
        """What belongs into a picture of the app's window: the numbers of its own windows there, with its helpers' and what macOS draws
        in them for it (a save dialog comes from a service, whose window isn't even listed as being on the screen). And the places of
        what lies over them: a notification, a floating panel, another app."""
        from . import macax

        ra, key = macax.running(app), desktopctl._key(app)
        pid, home = (int(ra.processIdentifier()), str(ra.bundleURL().path() if ra.bundleURL() else "")) if ra is not None else (0, "")
        wide, high = self.screen_size()
        x, y, w, h = area
        own, over, boxes, mine = [], [], [], {}  # mine: does what this process shows belong to the app
        for win in self._windows():  # front to back
            b, owner, who = self._box(win), int(win.get("kCGWindowOwnerPID", 0)), str(win.get("kCGWindowOwnerName", ""))
            if not win.get("kCGWindowAlpha", 1) or not win.get("kCGWindowSharingState", 1) or not (
                    b[0] < x + w and x < b[0] + b[2] and b[1] < y + h and y < b[1] + b[3]):
                continue  # elsewhere, or in no picture anyway, like what Argus itself draws on the screen
            if owner not in mine:
                mine[owner] = owner == pid or desktopctl._key(who) == key or self._helps(owner, home)
            if mine[owner]:
                own.append(int(win.get("kCGWindowNumber", 0)))
                boxes.append(b)
                if win.get("kCGWindowLayer", 1) == 0 and b[2] * b[3] >= 0.5 * w * h:
                    break  # the window itself: all that comes now is behind it
            elif not (who in ("Dock", "WindowManager", "Window Server") and b[2] >= 0.95 * wide and b[3] >= 0.95 * high):  # an invisible cover
                over.append(b)
        drawn = [int(win.get("kCGWindowNumber", 0)) for win in self._windows(hidden=True)
                 if self._box(win) in boxes and win.get("kCGWindowAlpha", 1) and win.get("kCGWindowSharingState", 1)
                 and int(win.get("kCGWindowOwnerPID", 0)) not in mine and self._serves(int(win.get("kCGWindowOwnerPID", 0)))]
        return [*drawn, *own], over

    @staticmethod
    def _process(pid: int):
        from AppKit import NSRunningApplication

        return NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)

    def _helps(self, pid: int, home: str) -> bool:
        """A helper from inside the app, or the service of macOS that shows open and save dialogs in it."""
        a = self._process(pid)
        at = str(a.bundleURL().path() if a.bundleURL() else "") if a is not None else ""
        return bool(home) and at.startswith(home + "/") or a is not None and "savepanel" in str(a.bundleIdentifier() or "").lower()

    def _serves(self, pid: int) -> bool:
        """A service that has no windows of its own: it draws in the windows of apps."""
        a = self._process(pid)
        return a is not None and a.activationPolicy() == 2

    def picture(self, app, x, y, w, h):
        """The app's window with its dialogs and menus, and nothing else you have open: no notification, no other app, not what is behind."""
        own, over = self._parts(app, (x, y, w, h))
        if own and MacPlatform._quick is None:
            self.grab(x, y, w, h)  # finds out which way works on this Mac
        img = self._quick_grab(x, y, w, h, own) if own and MacPlatform._quick else None
        if img is not None:
            return img
        img = self.grab(x, y, w, h)  # macOS' own tool takes the area as it is: what lies over the window is covered
        for bx, by, bw, bh in [*over, *(b for b in self._parts(app, (x, y, w, h))[1] if b not in over)]:
            sx, sy = img.width / w, img.height / h
            img.paste((128, 128, 128), (max(0, int((bx - x - 1) * sx)), max(0, int((by - y - 1) * sy)),
                                        min(img.width, int((bx + bw - x + 1) * sx) + 1), min(img.height, int((by + bh - y + 1) * sy) + 1)))
        return img

    def in_sight(self, app):
        """The window app works in, with its dialogs: the first one from the front, or the bigger one behind it that it belongs to
        (a full-screen window can come in pieces, one for the toolbar and one for the page). None when another app's window covers
        any of it."""
        from . import macax

        ra = macax.running(app)
        pid, key = int(ra.processIdentifier()) if ra is not None else 0, desktopctl._key(app)
        wide, high = self.screen_size()
        box, others = None, []

        def meets(a, b, by=0):
            return a[0] < b[0] + b[2] + by and b[0] < a[0] + a[2] + by and a[1] < b[1] + b[3] + by and b[1] < a[1] + a[3] + by
        for w in self._windows():  # front to back
            b, who = w.get("kCGWindowBounds") or {}, str(w.get("kCGWindowOwnerName", ""))
            at = [float(b.get(k, 0)) for k in ("X", "Y", "Width", "Height")]
            if w.get("kCGWindowLayer", 1) != 0 or not w.get("kCGWindowAlpha", 1) or min(at[2:]) <= 40 or "savepanel" in who.replace(" ", "").lower():
                continue
            if who in ("Dock", "WindowManager", "Window Server") and at[2] >= 0.95 * wide and at[3] >= 0.95 * high:
                continue  # an invisible cover
            if int(w.get("kCGWindowOwnerPID", 0)) != pid and desktopctl._key(who) != key:
                others.append(at)
            elif any(meets(at, o) for o in others):
                if box is None:
                    return None
            elif box is None:
                box = at
            elif meets(at, box, 2):
                if abs(at[0] - box[0]) <= 2 and abs(at[2] - box[2]) <= 2:  # pieces of one window
                    top = min(at[1], box[1])
                    box = [box[0], top, box[2], max(at[1] + at[3], box[1] + box[3]) - top]
                elif at[2] * at[3] > box[2] * box[3]:
                    box = at
        return box

    def show(self, app):
        from . import macax

        try:
            return macax.show(app)
        except Exception:  # noqa: BLE001 - then the work goes on behind the others
            return False

    def spot(self, app, step):
        from . import macax

        try:
            return macax.spot(app, element_=str(step["element"]) if "element" in step else "", menu=step["path"][0] if step.get("path") else "")
        except Exception:  # noqa: BLE001 - only for showing it
            return None

    _quick: bool | None = None  # does the quick way below show the same as macOS' own tool? Not known yet: None

    def grab(self, x, y, w, h):
        quick = self._quick_grab(x, y, w, h) if MacPlatform._quick is not False else None
        if quick is not None and MacPlatform._quick:
            return quick
        im = self._slow_grab(x, y, w, h)
        if quick is not None:
            MacPlatform._quick = _alike(quick, im)
        return im

    def _quick_grab(self, x, y, w, h, only=None):
        """The picture straight from the window server: in a few milliseconds, and without what Argus itself draws on the screen
        (since macOS 15.4 its screencapture tool shows that). `only`: just the windows with these numbers. None when that isn't possible."""
        from PIL import Image

        Q = self.Q
        try:
            if not Q.CGPreflightScreenCaptureAccess():  # without permission this gives an empty desktop instead of an error
                return None
            area = Q.CGRectMake(x, y, w, h)
            im = Q.CGWindowListCreateImageFromArray(area, only, Q.kCGWindowImageDefault) if only else Q.CGWindowListCreateImage(
                area, Q.kCGWindowListOptionOnScreenOnly, Q.kCGNullWindowID, Q.kCGWindowImageDefault)
            if im is None or Q.CGImageGetBitsPerPixel(im) != 32:
                return None
            wide, high = Q.CGImageGetWidth(im), Q.CGImageGetHeight(im)
            data = Q.CGDataProviderCopyData(Q.CGImageGetDataProvider(im))
            order = Q.CGImageGetBitmapInfo(im) & Q.kCGBitmapByteOrderMask
            return Image.frombuffer("RGB", (wide, high), bytes(data), "raw", "BGRX" if order == Q.kCGBitmapByteOrder32Little else "XRGB",
                                    Q.CGImageGetBytesPerRow(im), 1).copy()
        except Exception:  # noqa: BLE001 - not on this macOS: its own tool does it
            return None

    def _slow_grab(self, x, y, w, h):
        from PIL import Image

        fd, tmp = tempfile.mkstemp(suffix=".png", dir=_folder())
        os.close(fd)
        try:
            p = subprocess.run(["screencapture", "-x", "-t", "png", f"-R{x:g},{y:g},{w:g},{h:g}", tmp],
                               capture_output=True, text=True, timeout=20)
            if p.returncode != 0 or os.path.getsize(tmp) < 1000:
                raise DesktopError(desktopctl.perm_msg("screen"))
            with Image.open(tmp) as im:
                return im.copy()
        finally:
            Path(tmp).unlink(missing_ok=True)

    def cursor(self):
        p = self.Q.CGEventGetLocation(self.Q.CGEventCreate(None))
        return float(p.x), float(p.y)

    def since_you(self, what):
        from . import macax

        ago = macax.since_you(what)
        if what != "move" and time.time() - ago <= macax.ASKED["at"] + 0.3:  # that was you asking for this, or answering Argus' question
            return float("inf")
        return ago

    def touched(self, app, since):
        now = time.time()
        if now - self.since_you("key") > since and self.front_is(app) is not False:
            return True
        return now - self.since_you("click") > since and desktopctl._key(self.at(*self.cursor()).get("app") or app) == desktopctl._key(app)

    def knows_cursor(self, app):
        from . import macax

        try:
            return macax.keyboard(app).get("role", "") not in _BLANK
        except Exception:  # noqa: BLE001 - then nothing is known about it
            return False

    def _not_locked(self) -> None:
        if self.locked():  # what Argus types would go into the password field you unlock the Mac with
            raise Disturbed("the screen was locked just then")

    def _post(self, ev):
        from . import macax

        Q = self.Q
        if Q.CGEventGetType(ev) not in (Q.kCGEventKeyUp, Q.kCGEventLeftMouseUp, Q.kCGEventRightMouseUp, Q.kCGEventFlagsChanged):
            self._not_locked()  # letting go of a key or a button is always right
        macax.OWN["at"] = time.time()  # Argus's own input: not yours (see macax.since_you)
        self.Q.CGEventPost(self.Q.kCGHIDEventTap, ev)

    def move(self, x, y):
        Q = self.Q
        self._post(Q.CGEventCreateMouseEvent(None, Q.kCGEventMouseMoved, (x, y), Q.kCGMouseButtonLeft))

    def button(self, x, y, down, which="left", count=1):
        Q = self.Q
        kinds = {"left": (Q.kCGEventLeftMouseDown, Q.kCGEventLeftMouseUp, Q.kCGMouseButtonLeft),
                 "right": (Q.kCGEventRightMouseDown, Q.kCGEventRightMouseUp, Q.kCGMouseButtonRight)}
        d, u, b = kinds.get(which, kinds["left"])
        ev = Q.CGEventCreateMouseEvent(None, d if down else u, (x, y), b)
        Q.CGEventSetIntegerValueField(ev, Q.kCGMouseEventClickState, count)
        self._post(ev)

    def drag_to(self, x, y):
        Q = self.Q
        self._post(Q.CGEventCreateMouseEvent(None, Q.kCGEventLeftMouseDragged, (x, y), Q.kCGMouseButtonLeft))

    def scroll(self, x, y, dy, dx=0):
        Q = self.Q
        self.move(x, y)
        self._post(Q.CGEventCreateScrollWheelEvent(None, Q.kCGScrollEventUnitLine, 2, int(dy), int(dx)))

    def _press_char(self, ch: str) -> None:
        """One character as its own key press, with the key it has on this keyboard: apps without a text field, like a
        calculator or a drawing tool, look at every key and take only the first character of a longer piece."""
        Q = self.Q
        us = MAC_CODES.get("space" if ch == " " else "tab" if ch == "\t" else _SHIFTED.get(ch, ch.lower()), 0)
        code, shifted = _layout().get(ch) or (us, ch in _SHIFTED or (ch.isupper() and ch.lower() != ch))
        shift = Q.kCGEventFlagMaskShift if shifted else 0
        for down in (True, False):
            ev = Q.CGEventCreateKeyboardEvent(None, code, down)
            Q.CGEventKeyboardSetUnicodeString(ev, len(ch.encode("utf-16-le")) // 2, ch)
            Q.CGEventSetFlags(ev, shift if down else 0)  # let go of Shift too, or the Return after a ")" is a Shift+Return
            self._post(ev)
        time.sleep(0.004)

    def type_text(self, text):
        Q = self.Q
        for line_no, line in enumerate(text.split("\n")):
            if line_no:
                self.key("return")
            if len(text) <= 80:
                for ch in line:
                    self._press_char(ch)
                continue
            for i in range(0, len(line), 16):
                chunk = line[i:i + 16]
                for down in (True, False):
                    ev = Q.CGEventCreateKeyboardEvent(None, 0, down)
                    Q.CGEventKeyboardSetUnicodeString(ev, len(chunk), chunk)
                    self._post(ev)
                time.sleep(0.008)

    def key(self, combo):
        Q = self.Q
        *mods, last = desktopctl._combo(combo).split("+")
        if last not in MAC_CODES:
            raise DesktopError(f"unknown key {last}")
        char = "" if len(last) > 1 or set(mods) - {"shift"} else _WITH_SHIFT.get(last, last.upper()) if mods else last
        code, mods = _your_key(last, mods)
        if code == MAC_CODES["escape"]:
            STATE["own_esc"] = time.time()  # not you pressing it (see _watch_esc)
        self._not_locked()
        if not self._keys_arrive() and self._se_key(code, mods):
            return
        held, own = 0, {"cmd": (55, Q.kCGEventFlagMaskCommand), "ctrl": (59, Q.kCGEventFlagMaskControl),
                        "alt": (58, Q.kCGEventFlagMaskAlternate), "shift": (56, Q.kCGEventFlagMaskShift)}

        def press(key, down, char=""):
            ev = Q.CGEventCreateKeyboardEvent(None, key, down)
            if char:  # shift+6 is meant as a US keyboard's ^
                Q.CGEventKeyboardSetUnicodeString(ev, 1, char)
            Q.CGEventSetFlags(ev, held)
            self._post(ev)

        mods = [own[m] for m in mods if m in own]
        try:
            for key, flag in mods:  # as your fingers do it: apps that read the keyboard themselves wait for ⌘ itself to go down
                held |= flag
                press(key, True)
            press(code, True, char)
            press(code, False, char)
        finally:
            for key, flag in reversed(mods):
                held &= ~flag
                press(key, False)

    @staticmethod
    def _keys_arrive() -> bool:
        """Whether keys Argus posts itself reach the app in front: macOS says the keyboard is with it. That takes a
        fiftieth of the time System Events needs."""
        from . import macax

        pid = macax.keyboard_pid()
        return pid is not None and pid == macax.front_pid()

    _se = True  # System Events answered (or not yet tried)

    def _se_key(self, code: int, mods: list[str]) -> bool:
        """Press a key through System Events. On recent macOS, key events Argus posts itself can be dropped when the
        app came forward at Argus's request but its window never got the keyboard; System Events delivers them to the
        app in front. False (then Argus posts the key itself) if System Events isn't allowed."""
        if not MacPlatform._se:
            return False
        using = [{"cmd": "command down", "ctrl": "control down", "alt": "option down", "shift": "shift down"}[m]
                 for m in mods if m in ("cmd", "ctrl", "alt", "shift")]
        script = f'tell application "System Events" to key code {int(code)}' + (
            " using {" + ", ".join(using) + "}" if using else "")
        try:
            r = subprocess.run(["osascript", "-e", script], capture_output=True, timeout=5)
        except (subprocess.TimeoutExpired, OSError):
            return False
        if r.returncode != 0:
            MacPlatform._se = False
            return False
        return True

    def at(self, x, y):
        out = {"app": "", "role": "", "label": "", "secure": False}
        wide, high = self.screen_size()
        for w in self._windows():  # front to back
            b = w.get("kCGWindowBounds") or {}
            who = str(w.get("kCGWindowOwnerName", ""))
            if who in ("Dock", "WindowManager", "Window Server") and b.get("Width", 0) >= 0.95 * wide and b.get("Height", 0) >= 0.95 * high:
                continue  # an invisible cover macOS keeps over the whole screen: clicks go straight through it
            if w.get("kCGWindowAlpha", 1) and b.get("X", 0) <= x < b.get("X", 0) + b.get("Width", 0) \
                    and b.get("Y", 0) <= y < b.get("Y", 0) + b.get("Height", 0) and w.get("kCGWindowLayer", 0) < 1000:
                out["app"] = who
                break
        try:
            import ApplicationServices as AX

            err, el = AX.AXUIElementCopyElementAtPosition(AX.AXUIElementCreateSystemWide(), x, y, None)
            if not err and el is not None and AX.AXUIElementGetPid(el, None)[1] == os.getpid():
                el = None  # Argus's own overlay: the window list above already says what's really there
            if not err and el is not None:  # macOS itself says whom a click here would hit: surer than the list of windows
                out["app"] = self._whose(AX.AXUIElementGetPid(el, None)[1]) or out["app"]
            texts = []
            for _ in range(3):  # the element and up to two parents: a label inside a button names the button
                if err or el is None:
                    break
                get = lambda a: (AX.AXUIElementCopyAttributeValue(el, a, None) or (1, None))  # noqa: E731
                role = str(get("AXRole")[1] or "")
                sub = str(get("AXSubrole")[1] or "")
                if not out["role"]:
                    out["role"] = role
                out["secure"] = out["secure"] or "SecureTextField" in role + sub
                texts += [str(get(a)[1] or "") for a in ("AXTitle", "AXDescription", "AXHelp")]
                if role not in ("AXStaticText", "AXImage", "AXGroup", "AXUnknown"):
                    break
                err, el = get("AXParent")
            out["label"] = " ".join(t for t in texts if t)[:120]
        except Exception:
            pass
        return out

    def esc_down(self):
        Q = self.Q
        return bool(Q.CGEventSourceKeyState(Q.kCGEventSourceStateHIDSystemState, 53))

    def button_down(self):
        Q = self.Q
        return bool(Q.CGEventSourceButtonState(Q.kCGEventSourceStateHIDSystemState, Q.kCGMouseButtonLeft))

    def locked(self):
        from . import macax

        return macax.locked()

    @contextmanager
    def lit(self):
        from Foundation import NSProcessInfo

        info = NSProcessInfo.processInfo()  # as while a film plays: user-initiated, and the display doesn't sleep
        token = info.beginActivityWithOptions_reason_(0x00FFFFFF | 1 << 40, "Working in your apps")
        try:
            yield
        finally:
            info.endActivity_(token)

    def secure_input(self):
        try:
            carbon = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/Carbon.framework/Carbon")
            return bool(carbon.IsSecureEventInputEnabled())
        except OSError:
            return False

    def at_password(self, app):
        from . import macax

        return macax.at_password(app)

    def activate(self, app):
        """True once the app is in front. macOS 14+ often refuses a background process's request, so this waits
        and falls back to asking the app itself (macax.activate) instead of hoping."""
        from . import macax

        try:
            return macax.activate(app)
        except Exception:  # noqa: BLE001
            return self.front_is(app)

    background_typing = True

    def may_be_quiet(self, keys):
        from . import macax

        return macax.may_be_quiet(keys)

    def quiet_key(self, app, keys):
        from . import macax

        try:
            return macax.quiet_key(app, keys)
        except macax.AXFail:
            return ""

    def saving(self, app, keys):
        from . import macax

        combo = macax._combo(keys)
        try:
            check = macax.saving(app) if combo in macax.SAVE_KEYS else macax.confirming(app, macax.cursor(app)) if combo in ("return", "enter") else None
        except macax.AXFail:
            return None

        def told() -> str:
            try:
                return check()
            except macax.AXFail as e:
                raise DesktopError(str(e)) from None
        return told if check else None

    def type_into(self, app, text):
        """Into the app's own text control through Accessibility (can't land in another app, every character is
        exact, and the app can stay in the background); real keystrokes only as the fallback, checked afterwards."""
        from . import macax

        try:
            return macax.type_text(app, text)
        except macax.AXFail as e:
            raise DesktopError(str(e)) from None

    @contextmanager
    def front(self, app, give_back=False):
        from . import macax

        try:
            with macax.front(app, "use", give_back=give_back):
                yield
        except macax.AXFail as e:
            raise DesktopError(str(e)) from None

    def front_is(self, app):
        try:
            from . import macax

            ra = macax.running(app)
            return False if ra is None else macax.has_keys(ra)
        except Exception:  # noqa: BLE001
            return None


WIN_VK = {**{c: ord(c.upper()) for c in "abcdefghijklmnopqrstuvwxyz0123456789"}, "return": 0x0D, "enter": 0x0D,
          "tab": 0x09, "space": 0x20, "escape": 0x1B, "esc": 0x1B, "delete": 0x08, "backspace": 0x08,
          "forwarddelete": 0x2E, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28, "home": 0x24, "end": 0x23,
          "pageup": 0x21, "pagedown": 0x22, **{f"f{i}": 0x6F + i for i in range(1, 13)}, **{f"numpad{i}": 0x60 + i for i in range(10)},
          "numpadperiod": 0x6E, "numpadplus": 0x6B, "numpadminus": 0x6D, "numpadslash": 0x6F, "numpadstar": 0x6A}
WIN_MOD = {"ctrl": 0x11, "alt": 0x12, "shift": 0x10, "win": 0x5B, "cmd": 0x11}


class WinPlatform(Platform):
    name = "windows"

    def __init__(self):
        self.u = ctypes.windll.user32
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)  # real pixels, so pictures and clicks line up
        except Exception:
            self.u.SetProcessDPIAware()

    def screen_size(self):
        return float(self.u.GetSystemMetrics(0)), float(self.u.GetSystemMetrics(1))

    def window_bounds(self, app):
        try:
            out = desktopctl._run(["powershell", "-NoProfile", "-Command",
                                   "Add-Type -AssemblyName UIAutomationClient;"
                                   "$p = Get-Process -Name $env:ARGUS_APP | ? { $_.MainWindowHandle -ne 0 } | select -First 1;"
                                   "$r = [System.Windows.Automation.AutomationElement]::FromHandle($p.MainWindowHandle).Current.BoundingRectangle;"
                                   "\"$($r.X) $($r.Y) $($r.Width) $($r.Height)\""], env={"ARGUS_APP": app}, timeout=15)
            x, y, w, h = (float(v) for v in out.split())
            return (x, y, w, h) if w > 40 and h > 40 else None
        except (DesktopError, ValueError):
            return None

    def grab(self, x, y, w, h):
        from PIL import ImageGrab

        return ImageGrab.grab(bbox=(int(x), int(y), int(x + w), int(y + h)), all_screens=True)

    def cursor(self):
        class P(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]
        p = P()
        self.u.GetCursorPos(ctypes.byref(p))
        return float(p.x), float(p.y)

    def move(self, x, y):
        self.u.SetCursorPos(int(x), int(y))

    def button(self, x, y, down, which="left", count=1):
        self.move(x, y)
        flag = {("left", True): 0x2, ("left", False): 0x4, ("right", True): 0x8, ("right", False): 0x10}[(which if which in ("left", "right") else "left", down)]
        self.u.mouse_event(flag, 0, 0, 0, 0)

    def scroll(self, x, y, dy, dx=0):
        self.move(x, y)
        if dy:
            self.u.mouse_event(0x800, 0, 0, int(-dy * 120), 0)
        if dx:
            self.u.mouse_event(0x1000, 0, 0, int(dx * 120), 0)

    def type_text(self, text):
        class KI(ctypes.Structure):
            _fields_ = [("wVk", ctypes.c_ushort), ("wScan", ctypes.c_ushort), ("dwFlags", ctypes.c_ulong),
                        ("time", ctypes.c_ulong), ("dwExtraInfo", ctypes.c_size_t)]

        class U(ctypes.Union):
            _fields_ = [("ki", KI), ("pad", ctypes.c_byte * 32)]

        class INPUT(ctypes.Structure):
            _fields_ = [("type", ctypes.c_ulong), ("u", U)]

        for line_no, line in enumerate(text.replace("\r\n", "\n").split("\n")):
            if line_no:
                self.key("return")
            units = line.encode("utf-16-le")
            for i in range(0, len(units), 2):  # UTF-16 units: emoji and other scripts too
                code = int.from_bytes(units[i:i + 2], "little")
                for up in (0, 2):
                    inp = INPUT(type=1, u=U(ki=KI(0, code, 0x4 | up, 0, 0)))
                    self.u.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))
                time.sleep(0.003)

    def key(self, combo):
        parts = desktopctl._combo(combo).split("+")
        vk = WIN_VK.get(parts[-1])
        if vk is None:
            raise DesktopError(f"unknown key {parts[-1]}")
        mods = [WIN_MOD[m] for m in parts[:-1] if m in WIN_MOD]
        for m in mods:
            self.u.keybd_event(m, 0, 0, 0)
        self.u.keybd_event(vk, 0, 0, 0)
        self.u.keybd_event(vk, 0, 2, 0)
        for m in reversed(mods):
            self.u.keybd_event(m, 0, 2, 0)

    def at(self, x, y):
        out = {"app": "", "role": "", "label": "", "secure": False}

        class P(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]
        try:
            hwnd = self.u.GetAncestor(self.u.WindowFromPoint(P(int(x), int(y))), 2)
            pid = ctypes.c_ulong()
            self.u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            k = ctypes.windll.kernel32
            h = k.OpenProcess(0x1000, False, pid.value)
            buf, n = ctypes.create_unicode_buffer(512), ctypes.c_ulong(512)
            if h and k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
                out["app"] = Path(buf.value).stem
            k.CloseHandle(h)
        except Exception:
            pass
        try:
            raw = desktopctl._run(["powershell", "-NoProfile", "-Command",
                                   "Add-Type -AssemblyName UIAutomationClient, WindowsBase;"
                                   "$e = [System.Windows.Automation.AutomationElement]::FromPoint((New-Object System.Windows.Point $env:X, $env:Y)).Current;"
                                   "@{ role = $e.ControlType.ProgrammaticName; label = \"$($e.Name) $($e.HelpText)\"; secure = $e.IsPassword } | ConvertTo-Json -Compress"],
                                  env={"X": str(int(x)), "Y": str(int(y))}, timeout=10)
            d = json.loads(raw or "{}")
            out.update(role=str(d.get("role") or ""), label=str(d.get("label") or "").strip()[:120], secure=bool(d.get("secure")))
        except (DesktopError, ValueError):
            pass
        return out

    def esc_down(self):
        return bool(self.u.GetAsyncKeyState(0x1B) & 0x8000)

    def button_down(self):
        return bool(self.u.GetAsyncKeyState(0x01) & 0x8000)

    def secure_input(self):
        try:
            raw = desktopctl._run(["powershell", "-NoProfile", "-Command",
                                   "Add-Type -AssemblyName UIAutomationClient;"
                                   "[System.Windows.Automation.AutomationElement]::FocusedElement.Current.IsPassword"], timeout=10)
            return raw.strip().lower() == "true"
        except DesktopError:
            return False


class LinuxPlatform(Platform):
    name = "linux"

    def _x(self, *args) -> str:
        if os.environ.get("WAYLAND_DISPLAY") and not os.environ.get("DISPLAY"):
            raise DesktopError("using the pointer needs an X11 session (Wayland doesn't let apps control the mouse)")
        if not shutil.which("xdotool"):
            raise DesktopError("install xdotool to let Argus use the pointer on Linux")
        return desktopctl._run(["xdotool", *[str(a) for a in args]], timeout=15)

    def screen_size(self):
        w, h = self._x("getdisplaygeometry").split()
        return float(w), float(h)

    def window_bounds(self, app):
        try:
            wid = self._x("search", "--onlyvisible", "--class", app).split()[0]
            g = dict(line.split("=", 1) for line in self._x("getwindowgeometry", "--shell", wid).split())
            return float(g["X"]), float(g["Y"]), float(g["WIDTH"]), float(g["HEIGHT"])
        except (DesktopError, IndexError, KeyError, ValueError):
            return None

    def grab(self, x, y, w, h):
        from PIL import ImageGrab

        try:
            return ImageGrab.grab(bbox=(int(x), int(y), int(x + w), int(y + h)))
        except OSError as e:
            raise DesktopError(f"couldn't take a screenshot: {e}") from None

    def cursor(self):
        g = dict(line.split("=", 1) for line in self._x("getmouselocation", "--shell").split())
        return float(g["X"]), float(g["Y"])

    def move(self, x, y):
        self._x("mousemove", int(x), int(y))

    def button(self, x, y, down, which="left", count=1):
        self.move(x, y)
        self._x("mousedown" if down else "mouseup", 3 if which == "right" else 1)

    def scroll(self, x, y, dy, dx=0):
        self.move(x, y)
        if dy:
            self._x("click", "--repeat", abs(int(dy)), 5 if dy > 0 else 4)

    def type_text(self, text):
        self._x("type", "--delay", "8", "--", text)

    def key(self, combo):
        self._x("key", desktopctl._combo(combo).replace("cmd", "super").replace("return", "Return").replace("esc", "Escape"))

    def at(self, x, y):
        out = {"app": "", "role": "", "label": "", "secure": False}
        try:
            self.move(x, y)
            g = dict(line.split("=", 1) for line in self._x("getmouselocation", "--shell").split())
            pid = self._x("getwindowpid", g["WINDOW"]).strip()
            out["app"] = Path(f"/proc/{pid}/comm").read_text().strip()
        except (DesktopError, KeyError, OSError):
            pass
        return out


_PLATFORM: Platform | None = None


def platform() -> Platform:
    global _PLATFORM
    if _PLATFORM is None:
        try:
            _PLATFORM = MacPlatform() if sys.platform == "darwin" else WinPlatform() if sys.platform.startswith("win") \
                else LinuxPlatform() if sys.platform.startswith("linux") else Platform()
        except Exception:
            _PLATFORM = Platform()
    return _PLATFORM


# --------------------------------------------------------------------------- you stay in charge

def reset() -> None:
    """A new message from you: Argus may act again."""
    with _LOCK:
        STATE.update(stop="", last=None, trail=[], shown="", app="", home={}, rest=REST, went_on=0.0, new_line="", waited=0.0)


def stop(why: str) -> None:
    with _LOCK:
        STATE["stop"] = why
    overlay.note(f"Stopped: {why}")


def _watch_esc() -> None:
    """Esc twice within a second stops everything. Runs while a request is being worked on, and for a minute after a step.
    The display stays on for as long."""
    plat, prev, presses = platform(), False, []
    with plat.lit():
        while (STATE["busy"] or time.time() - STATE["active"] < 60) and not STATE["stop"]:
            down = plat.esc_down()
            if down and not prev and not STATE.get("own_keys") and time.time() - STATE.get("own_esc", 0.0) > 0.3:
                presses = [t for t in presses if time.time() - t < 1.0] + [time.time()]
                if len(presses) >= 2:
                    stop("you pressed Esc twice")
                    break
            prev = down
            time.sleep(0.04)
    STATE["esc"] = None


def _awake() -> None:
    STATE["active"] = time.time()
    if STATE["esc"] is None or not STATE["esc"].is_alive():
        STATE["esc"] = threading.Thread(target=_watch_esc, daemon=True, name="argus-esc")
        STATE["esc"].start()


def _yours(x: float, y: float) -> bool:
    """Whether the pointer is somewhere Argus didn't put it. For a second it may still be on its way there."""
    ours = [STATE["last"], *(STATE["trail"] if time.time() - STATE["trail_at"] < 1.0 else [])]
    return all(abs(x - px) > TAKEOVER_PX or abs(y - py) > TAKEOVER_PX for px, py in ours if px is not None)


@contextmanager
def working():
    """Around a whole request: Esc twice counts for all of it, also while the model thinks for longer than a minute."""
    STATE["busy"] += 1
    _awake()
    try:
        yield
    finally:
        STATE["busy"] -= 1


def unlocked() -> bool:
    """Wait while the screen is locked: nothing can be seen or clicked, and what Argus types would go into the password field.
    True when it had to wait. After LOCKED_WAIT it's over: nobody wants the pointer to move by itself when they come back later."""
    plat, t0 = platform(), time.time()
    if not plat.locked():
        return False
    overlay.action(None, None, "Waiting until you unlock the screen", "wait", app=STATE["app"])
    while plat.locked() and time.time() - t0 < LOCKED_WAIT:
        if STATE["stop"]:
            raise _stopped()
        STATE["active"] = time.time()
        time.sleep(0.2)
    STATE["waited"] += time.time() - t0
    if time.time() - t0 >= LOCKED_WAIT:  # also when it slept meanwhile
        stop("the screen was locked")
        raise _stopped()
    STATE["last"], STATE["trail"], STATE["new_line"] = None, [], ""
    time.sleep(0.8)  # the windows come back
    return True


def _stopped() -> Stopped:
    e = Stopped(f"Stopped: {STATE['stop']}. Argus won't touch the screen again until you send a message.")
    e.short = f"Stopped: {STATE['stop']}."
    return e


def check() -> bool:
    """Between steps: did you press Esc twice, or take the mouse? Then Argus keeps its hands off until you've let go of it, and goes on.
    True when it has waited: things may have moved meanwhile."""
    if STATE["stop"]:
        raise _stopped()
    if unlocked():
        STATE["acted"] = time.time()
        raise Disturbed("the screen was locked for a while, so the app may look different now: look at it again before you go on")
    if not STATE["last"]:
        return False
    try:
        x, y = platform().cursor()
        if _yours(x, y):  # look twice: in a busy app the pointer arrives a moment after Argus moved it
            time.sleep(0.05)
            x, y = platform().cursor()
    except DesktopError:
        return False
    if not _yours(x, y):
        return False
    _wait_for_you(x, y)
    return True


def _wait_for_you(x: float, y: float) -> None:
    """You have the mouse. Wait until it has been still for a moment, and a little longer after a click or a key."""
    plat, t0, app = platform(), time.time(), STATE["app"]
    if t0 - STATE["went_on"] > 20:
        STATE["rest"] = REST
    idle = plat.since_you("move")  # you may have let go of it long ago, while the model was thinking
    still, shown = t0 - (idle if idle < 3600 else 0.0), False
    while True:
        now = time.time()
        if now - still >= STATE["rest"] and min(plat.since_you("click"), plat.since_you("key")) >= REST_CLICK and not plat.button_down():
            break
        if not shown and now - t0 > 0.15:  # not for a pointer that was only pushed aside
            shown = True
            overlay.action(None, None, "Waiting while you use the mouse", "wait", app=app)
        if now - t0 > PATIENCE:
            stop("you were using the mouse, so I left it to you")
        if STATE["stop"]:
            raise _stopped()
        STATE["active"] = now  # Esc twice still counts
        time.sleep(0.04)
        try:
            x2, y2 = plat.cursor()
        except DesktopError:
            break
        if abs(x2 - x) > 1 or abs(y2 - y) > 1:
            x, y, still = x2, y2, time.time()
    STATE["last"], STATE["trail"], STATE["new_line"] = None, [], ""  # until Argus uses it again the mouse is yours, wherever you move it
    STATE["waited"] += time.time() - t0
    if shown:  # you're using it a lot: more time for you before Argus goes on
        STATE["rest"], STATE["went_on"] = min(STATE["rest"] * 2, 8.0), time.time()
    if app and _seen_at(app) and plat.touched(app, _seen_at(app)):
        STATE["acted"] = time.time()
        raise Disturbed(f"the user clicked or typed in {app} meanwhile, so it may look different now: look at it again before you go on")


def _seen_at(app: str) -> float:
    """When the model last saw this app's window, or Argus last did something in it."""
    k = desktopctl._key(app)
    return max(STATE["acted"], getattr(_SHOTS.get(k), "at", 0.0), float((desktopctl._TREES.get(k) or {}).get("at") or 0.0))


def _glide(x: float, y: float) -> bool:
    """Move the pointer there so your eye can follow. False when you took the mouse on the way: then it isn't there."""
    plat, secs = platform(), SPEEDS[settings()["pointer_speed"]]
    if secs:
        try:
            sx, sy = plat.cursor()
        except DesktopError:
            sx, sy = x, y
        n = max(2, int(secs / 0.016))
        STATE["trail"] = [(sx, sy)]
        for i in range(1, n):
            t = i / n
            t = t * t * (3 - 2 * t)  # ease in and out, so your eye can follow
            at = sx + (x - sx) * t, sy + (y - sy) * t
            plat.move(*at)
            time.sleep(secs / n)
            STATE["last"], STATE["trail_at"] = at, time.time()
            STATE["trail"].append(at)
            if check():
                return False
    plat.move(x, y)
    STATE["last"], STATE["trail_at"] = (x, y), time.time()
    return not check()


def _rest(x: float, y: float) -> bool:
    """Let the pointer rest there for a moment before a button goes down, as a hand does. An app that draws its own window looks at what is
    under the pointer when the pointer moves, and with the first move it only lets go of what was there before: a press that comes along with
    that one hits nothing, and the click is lost. False when you took the mouse meanwhile."""
    plat = platform()
    for at in ((x + 1, y), (x, y)):
        time.sleep(0.04)
        if check():  # you took it: don't pull it back out of your hand
            return False
        plat.move(*at)
        STATE["last"], STATE["trail_at"] = at, time.time()
    time.sleep(0.03)
    return not check()


def _press(plat: Platform, x: float, y: float, which: str = "left", count: int = 1) -> None:
    for c in range(1, count + 1):
        plat.button(x, y, True, which, c)
        time.sleep(0.03)  # an app that looks at the button once for each picture it draws would miss a shorter press
        plat.button(x, y, False, which, c)
        time.sleep(0.03)


def _like_a_button(label: str) -> bool:
    """Whether words read from the picture at a spot are worth showing you as what is clicked: a piece of code there isn't."""
    return bool(re.fullmatch(r"\w[\w .,:&/+%'’()…#-]*", label.strip())) and not desktopctl.is_code(label) and bool(eyes.letters(label))


def point_again(app: str, plat: Platform) -> None:
    """Apps that draw their own window (3D, editors, games) give keys to the part under the pointer. If you moved it since Argus clicked
    there, it goes back to that spot before anything is typed."""
    home = STATE["home"].get(desktopctl._key(app))
    try:
        x, y = plat.cursor() if home else (0.0, 0.0)
    except DesktopError:
        return
    if home and (abs(x - home[0]) > TAKEOVER_PX or abs(y - home[1]) > TAKEOVER_PX) and not plat.knows_cursor(app):
        for _ in range(5):
            if _glide(*home):
                break


def in_front_again(app: str, plat: Platform) -> None:
    """You went to another app while Argus waited: fetch this one again for what is still to be done in it."""
    if plat.front_is(app) is False:
        with plat.front(app, give_back=False):
            pass


def _point(app: str, s: dict, plat: Platform, show=None, approved: set | None = None) -> tuple[float, float]:
    """Bring the pointer to where a step happens. If you take the mouse on the way, things may have moved: then Argus looks again where
    that spot is, and starts over. approved: the labels you said yes to, for a step that presses something."""
    for _ in range(6):
        x, y, what = _target(app, s)
        _guard_spot(app, x, y, what)
        label = (what.get("label") or "").strip()
        if approved is not None and desktopctl.CONSEQUENTIAL.search(label) and label[:60] not in approved:
            raise DesktopError(f"stopped before pressing \"{label[:60]}\": that one needs your OK. Use desktop_click_at for it on its own")
        if show:
            show(x, y, label if not what.get("read") or _like_a_button(label) else "")
        if _glide(x, y) and (s["op"] == "scroll" or _rest(x, y)):
            return x, y
        in_front_again(app, plat)
    raise Disturbed("the user keeps using the mouse, so this wasn't done")


# --------------------------------------------------------------------------- steps

POINTER_OPS = ("click", "double", "right", "move", "drag", "scroll")
STEP = re.compile(r"^\s*(click|double|triple|right|move|drag|curve|scroll|type|key|wait|press|open|menu|select|enlarge)\b\s*(.*)$", re.I | re.S)
MAX_SPOTS = 200  # in one stroke


def parse(steps: str | list) -> list[dict]:
    """Steps as lines ("open ~/note.txt", "menu File > Save", "click 412 230", "type Hello", "key cmd+s",
    "click [0.3.1]", "type [0.2] Hello", "drag 10 20 300 20", "scroll 400 300 5", "wait 1") or as a JSON list of
    {"do": ..., ...}. A drag through more than two spots is one stroke, "curve" the same as a smooth line."""
    if isinstance(steps, str) and steps.strip().startswith("["):
        try:
            steps = json.loads(steps)
        except json.JSONDecodeError:
            pass
    lines = steps if isinstance(steps, list) else [s for s in str(steps or "").split("\n") if s.strip()]
    out = []
    for raw in lines:
        if isinstance(raw, dict) and raw.get("exact") and raw.get("do") == "type":  # text as it is, spaces and all
            el = str(raw.get("element") or "").strip("[] ")
            out.append({"op": "type", "text": str(raw.get("text") or ""), **({"element": el} if el else {})})
            continue
        if isinstance(raw, dict):
            if isinstance(raw.get("path"), list):  # a menu path as a list: ["File", "Save"]
                raw = {**raw, "path": " > ".join(str(x) for x in raw["path"])}
            if isinstance(raw.get("names"), list):
                raw = {**raw, "text": ", ".join(json.dumps(str(x), ensure_ascii=False) for x in raw["names"])}
            if isinstance(raw.get("points"), list):  # a stroke: [[10, 20], [30, 40]]
                raw = {**raw, "text": " ".join(str(n) for p in raw["points"] for n in (p if isinstance(p, list) else [p]))}
            raw = " ".join([str(raw.get("do") or raw.get("action") or "")] + [str(raw[k]) for k in ("element", "x", "y", "x2", "y2", "amount", "keys", "text", "seconds", "file", "path") if k in raw])
        m = STEP.match(str(raw))
        if not m:
            raise DesktopError(f"I don't understand the step {str(raw)[:60]!r}")
        op, rest = m.group(1).lower(), m.group(2)
        el = re.match(r"\[([\d.]+)\]\s*(.*)$", rest, re.S)
        nums = [float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", rest)]
        if op in ("click", "double", "right", "move") and el and op != "move":
            out.append({"op": op, "element": el.group(1)})
        elif op in ("click", "double", "triple", "right", "move"):
            if len(nums) < 2:
                raise DesktopError(f"{op} needs x and y: {raw!r}")
            out.append({"op": "click", "x": nums[0], "y": nums[1], "count": 3} if op == "triple" else {"op": op, "x": nums[0], "y": nums[1]})
        elif op in ("drag", "curve"):
            spots = list(zip(nums[::2], nums[1::2]))
            if len(spots) < 2:
                raise DesktopError(f"{op} needs x1 y1 x2 y2, or more spots: {str(raw)[:80]!r}")
            if len(spots) > MAX_SPOTS:
                raise DesktopError(f"at most {MAX_SPOTS} spots in one stroke: make several")
            (x, y), *via, (x2, y2) = spots
            out.append({"op": "drag", "x": x, "y": y, "x2": x2, "y2": y2, **({"via": via, "smooth": op == "curve"} if via else {})})
        elif op == "scroll":
            if len(nums) < 3:
                raise DesktopError(f"scroll needs x y and an amount (+ down, - up): {raw!r}")
            out.append({"op": "scroll", "x": nums[0], "y": nums[1], "amount": int(nums[2])})
        elif op == "type":
            text = el.group(2) if el else rest
            text = text[1:-1] if len(text) > 1 and text[0] == text[-1] and text[0] in "\"'" else text
            out.append({"op": "type", "text": text.replace("\\n", "\n"), **({"element": el.group(1)} if el else {})})
        elif op in ("key", "press"):
            out.append({"op": "key", "keys": rest.strip()})
        elif op == "enlarge":
            out.append({"op": "enlarge"})
        elif op == "wait":
            out.append({"op": "wait", "seconds": max(0.0, min(nums[0] if nums else 0.5, 5.0))})
        elif op == "open":  # open a document in the app (or just open the app)
            f = rest.strip()
            f = f[1:-1] if len(f) > 1 and f[0] == f[-1] and f[0] in "\"'" else f
            out.append({"op": "open", **({"file": f} if f else {})})
        elif op == "select":
            names = [next(x for x in m if x) for m in re.findall(r"\"([^\"]+)\"|“([^”]+)”|„([^“”]+)[“”]", rest)] or [
                n.strip() for n in rest.split(",") if n.strip()]
            if not names:
                raise DesktopError(f"say what to select, like select \"notes.txt\", \"photo-*\": {raw!r}")
            out.append({"op": "select", "names": names[:200]})
        elif op == "menu":
            parts = [p.strip() for p in rest.split(">") if p.strip()]
            if len(parts) < 2:
                raise DesktopError(f"menu needs a menu and an item, like \"menu File > Save\": {raw!r}")
            out.append({"op": "menu", "path": parts})
    if not out:
        raise DesktopError("no steps given")
    if len(out) > MAX_STEPS:
        raise DesktopError(f"at most {MAX_STEPS} steps at a time; look again in between")
    return out


def _call_id(app: str, steps) -> str:
    return hashlib.sha256(json.dumps([desktopctl._key(app), steps], sort_keys=True, default=str).encode()).hexdigest()[:24]


def _target(app: str, step: dict) -> tuple[float, float, dict]:
    """Where a pointer step lands on screen, and what is there."""
    x, y = _shot(app).to_screen(step["x"], step["y"])
    what = platform().at(x, y)
    if what.get("role", "") in _BLANK and desktopctl._key(what.get("app") or app) == desktopctl._key(app):
        try:  # the app doesn't say what this is, so read it: "Delete" asks first here too
            s = glance(app)
            said = eyes.at(s.labels(), (x - s.x) * s.iw / s.w, (y - s.y) * s.ih / s.h)
        except DesktopError:
            said = ""
        if said or what.get("role") in ("AXWindow", "AXWebArea"):  # these have a title: it doesn't say what is at this spot
            what = {**what, "label": said, "read": True}
    return x, y, what


def _guard_spot(app: str, x: float, y: float, what: dict) -> None:
    other = what.get("app") or ""
    if other:
        why = desktopctl.blocked(other)
        if why:
            raise DesktopError(f"refused: that spot is on {other}. {why}")
        if desktopctl._key(other) != desktopctl._key(app):
            raise DesktopError(f"that spot is on {other}, not {app} (something moved or is in front): look again")


def preview(app: str, steps: list[dict], spots: bool = False) -> list[str]:
    """What the steps would do, in words, with the label of what each click lands on (for the approval card). spots: with the position
    where nothing says what is there (for the model, which gave it)."""
    out = []
    for s in steps:
        if s["op"] in ("click", "double", "right") and "x" in s:
            try:
                x, y, what = _target(app, s)
                label = (what.get("label") or "").strip()
            except DesktopError:
                label = ""
            out.append(f"{s['op']} \"{label[:40]}\"" if label else f"{s['op']} at {s['x']:.0f} {s['y']:.0f}" if spots else f"{s['op']} a spot")
        elif s["op"] in ("click", "double", "right"):
            out.append(f"{s['op']} \"{(desktopctl.label_of(app, s['element']) or s['element'])[:40]}\"")
        elif s["op"] == "type":
            said, more = s["text"], s["text"].strip().count("\n")
            said = " ".join(said.split()) if more else said
            out.append(f"type \"{said[:30]}{'…' if len(said) > 30 else ''}\"" + (f" ({more + 1} lines)" if more else ""))
        elif s["op"] == "key":
            out.append(f"press {s['keys']}")
        elif s["op"] in ("drag", "scroll"):
            out.append("draw a line" if s.get("via") else s["op"])
        elif s["op"] == "open":
            out.append(f"open {Path(s['file']).name}" if s.get("file") else f"open {app}")
        elif s["op"] == "menu":
            out.append("choose " + " > ".join(s["path"]))
        elif s["op"] == "enlarge":
            out.append("make the window larger")
        elif s["op"] == "select":
            out.append("select " + ", ".join(f"\"{n[:40]}\"" for n in s["names"][:4]) + (f" and {len(s['names']) - 4} more" if len(s["names"]) > 4 else ""))
    return out


def review(tool: str, args: dict, tainted: bool) -> tuple[str, str] | None:
    """desktopctl.review hands pointer tools here: ("deny"|"ask", why) or None."""
    app = str(args.get("app") or "")
    if tool == "desktop_look":
        return None
    try:
        if tool == "desktop_click_at":
            steps = [{"op": {1: "click", 2: "double"}.get(int(args.get("count") or 1), "click")
                      if args.get("button", "left") != "right" else "right", "x": float(args["x"]), "y": float(args["y"])}]
        else:
            steps = parse(args.get("steps") or "")
    except (DesktopError, KeyError, TypeError, ValueError) as e:
        return "deny", f"can't run those steps: {e}"
    if not settings()["screen"] and any("x" in s for s in steps):  # keys, typing, menus and [ids] work without it
        return "deny", "seeing the screen and using the pointer is off (turn it on in Settings → Desktop apps)"
    risky, why = [], ""
    for s in steps:
        if "element" in s and desktopctl.seen_control(app, s["element"]) is None:
            return "deny", desktopctl.unread(app, s["element"])
        if s["op"] == "open" and s.get("file"):
            try:
                desktopctl.openable_file(s["file"])
            except DesktopError as e:
                return "deny", str(e)
        if s["op"] == "menu" and desktopctl.menu_why(app, s["path"]) is not None:
            risky.append(" > ".join(s["path"])[:60])
            why = why or desktopctl.menu_why(app, s["path"])
        if s["op"] in ("click", "double", "right") and "x" in s:
            try:
                x, y, what = _target(app, s)
                _guard_spot(app, x, y, what)
            except DesktopError as e:
                return "deny", str(e)
            if desktopctl.CONSEQUENTIAL.search(what.get("label") or ""):
                risky.append(what["label"].strip()[:60])
        elif s["op"] in ("click", "double", "right"):
            label = desktopctl.press_label(app, s["element"])
            if desktopctl.press_risk(app, label):
                risky.append(label.strip()[:60])
            if s["op"] == "double" and desktopctl.finder_opens(app, "double", s["element"]):
                risky.append(f"open [{s['element']}]")
                why = why or desktopctl.finder_opens(app, "double", s["element"])
        elif s["op"] == "key" and desktopctl.key_risk(app, s["keys"]):
            risky.append(f"press {s['keys']}")
            why = why or desktopctl.key_risk(app, s["keys"])
        elif s["op"] == "type" and desktopctl.typing_risk(app, s["text"], tainted):
            said = desktopctl.typing_risk(app, s["text"], tainted)
            risky.append(CODE if said == desktopctl.CODE_WHY else LINE_BREAK if said == desktopctl.SENDS_WHY else "typing")
            if said != desktopctl.CODE_WHY:
                why = why or said
    if risky and all(r == CODE for r in risky):
        why = desktopctl.CODE_WHY
    words = "; ".join(preview(app, steps))[:300]
    if risky:
        _APPROVED[_call_id(app, steps)] = set(risky)  # only used if you say yes
        if len(steps) == 1 and steps[0]["op"] == "type":
            return "ask", desktopctl.ask_to_type(app, steps[0]["text"], why)
        extra = why or ("" if len(steps) == 1 else f"includes \"{risky[0]}\"")  # one step says it already
        return "ask", f"{words} in {app}" + (f" ({extra})" if extra else "")
    return None


def _not_front(app: str) -> DesktopError:
    if sys.platform == "darwin":
        from . import macax

        if macax.screen_locked():
            return DesktopError(f"your Mac is locked, so Argus can't use {app}. Unlock it, then ask again")
    return DesktopError(f"{app} isn't in front (another app took over), so Argus stopped rather than type into the "
                        f"wrong app. Click {app}'s window once, then ask again")


def run(app: str, steps: list[dict], give_back: bool = True) -> list[str]:
    """Do the steps, checking before each one that you haven't taken over and that the spot is still right.
    give_back=False keeps the app in front afterwards (a picture of it comes next)."""
    _need_screen(app) if any("x" in s for s in steps) else desktopctl._need(app)
    approved = _APPROVED.pop(_call_id(app, steps), set())
    plat, done, STATE["app"] = platform(), [], app
    _awake()
    check()
    overlay.acting(app)
    lead = 0  # opening the document comes first: the app may not be running before it
    while lead < len(steps) and steps[lead]["op"] == "open":
        lead += 1
    if not lead:
        in_view(app, plat)
    rest = steps[lead:]
    pointer = any(s["op"] in POINTER_OPS and "element" not in s for s in rest)
    keys = any(s["op"] == "key" and not plat.may_be_quiet(s["keys"]) for s in rest)
    typing = any(s["op"] == "type" and "element" not in s for s in rest) and not plat.background_typing
    try:
        _steps(app, steps[:lead], approved, plat, done)
        if pointer or keys or typing:
            # The pointer needs the window in front and visible, so it stays there; keys only need it for a moment,
            # so if you were working in another app it goes back in front afterwards.
            with plat.front(app, give_back=give_back and not pointer):
                time.sleep(0.15)
                _steps(app, rest, approved, plat, done, borrowed=True, start=lead + 1)
        else:  # all through Accessibility and the app's own scripting: the app can stay where it is
            _steps(app, rest, approved, plat, done, start=lead + 1)
    finally:
        overlay.acting(None)
    return done


def _typing(text: str) -> tuple[str, str]:
    """What the screen says while this is typed, and what kind of step that is."""
    lines, said = sum(1 for x in text.splitlines() if x.strip()), " ".join(text.split())
    code = desktopctl.is_code(text)
    if lines > 2:
        return f"Writing {lines} lines of {'code' if code else 'text'}", "code" if code else "type"
    return f"Typing {chr(8220)}{said[:30]}{'…' if len(said) > 30 else ''}{chr(8221)}", "code" if code else "type"


def in_view(app: str, plat: Platform | None = None) -> None:
    """You asked for this work, so you get to see it: the app comes to the front when Argus starts in it, and stays there. Only
    once: if you go to another app meanwhile, that's where you want to be."""
    if STATE["shown"] != app:
        STATE["shown"] = app
        if overlay.settings()["overlay"] and overlay.JOB["via"] != "agent":
            (plat or platform()).show(app)


def place_of(app: str, s: dict, plat: Platform | None = None) -> tuple[float | None, float | None]:
    """Where on the screen a step without coordinates happens: (None, None) if that can't be told, or nobody sees it."""
    return (overlay.connected() and (plat or platform()).spot(app, s)) or (None, None)


def _show_control(app: str, s: dict, plat: Platform) -> None:
    """Say which control this step is for, and where it is when you can see the window."""
    el = desktopctl.seen_control(app, s["element"]) or {}
    spot, label = el.get("frame") or (), str(el.get("name") or el.get("description") or "")[:40]
    x, y = place_of(app, s, plat)
    if x is None and len(spot) == 4 and plat.front_is(app):
        x, y = spot[0] + spot[2] / 2, spot[1] + spot[3] / 2
    if s["op"] == "type":
        said, kind = _typing(s["text"])
        overlay.action(x, y, said + (f" in “{label}”" if label else ""), kind)
    else:
        overlay.action(x, y, ("Right-clicking" if s["op"] == "right" else "Clicking") + (f" “{label}”" if label else " here" if x is not None else " a control"),
                       "click")


def _told(how) -> str:
    """What typing did, when it was more than typing ("Went to ~/Documents and filled in the name"), or ""."""
    return how if isinstance(how, str) and how[:1].isupper() else ""


def _steps(app: str, steps: list[dict], approved: set, plat: Platform, done: list[str], borrowed: bool = False,
           start: int = 1) -> None:
    """borrowed: the app was brought in front for the whole batch. start: the number of the first of these steps in the batch."""
    for n, s in enumerate(steps, start):
        op = s["op"]
        said = ""  # what the step did, when that says more than the step itself ("Saved note.txt")
        try:
            if check() and borrowed:
                in_front_again(app, plat)
            if op in ("click", "double", "right") and "element" in s:
                if op == "double" and desktopctl.finder_opens(app, "double", s["element"]) and f"open [{s['element']}]" not in approved:
                    raise DesktopError(f"stopped: {desktopctl.finder_opens(app, 'double', s['element'])}, so that one needs your OK")
                _show_control(app, s, plat)
                said = _told(desktopctl.act("click", app, element=s["element"], how=op).get("how"))
            elif op == "move":
                STATE["last"] = STATE["home"][desktopctl._key(app)] = _point(app, s, plat)
            elif op in ("click", "double", "right"):
                verb = "Right-clicking" if op == "right" else "Clicking"
                x, y = _point(app, s, plat, lambda x, y, label: overlay.action(
                    x, y, f"Clicking into “{s['into'][:40]}”" if s.get("into") else f"{verb} “{label[:40]}”" if label else f"{verb} in {app}", "click",
                    mouse=True), approved)
                _press(plat, x, y, *(("right", 1) if op == "right" else ("left", 2 if op == "double" else s.get("count", 1))))
                STATE["last"] = STATE["home"][desktopctl._key(app)] = (x, y)
            elif op == "drag":
                x2, y2 = _shot(app).to_screen(s["x2"], s["y2"])
                for p in s.get("via", ()):  # refuse a spot outside the window before the line has begun
                    _shot(app).to_screen(*p)
                x, y = _point(app, s, plat, lambda *_: overlay.action(
                    x2, y2, *(("Drawing", "draw") if s.get("via") else ("Dragging here", "drag")), mouse=True))
                if s.get("via"):  # on the way there the window may have moved
                    x2, y2 = _shot(app).to_screen(s["x2"], s["y2"])
                    way, pause = _stroke([(x, y), *(_shot(app).to_screen(*p) for p in s["via"]), (x2, y2)], s.get("smooth")), 0.005
                else:
                    way, pause = [(x + (x2 - x) * i / 12, y + (y2 - y) * i / 12) for i in range(1, 13)], 0.015
                plat.button(x, y, True)
                try:
                    for at in way:
                        if STATE["stop"]:
                            break
                        plat.drag_to(*at)
                        time.sleep(pause)
                finally:  # whatever happens, the button doesn't stay down
                    plat.button(*(at if STATE["stop"] else (x2, y2)), False)
                if STATE["stop"]:
                    raise _stopped()
                time.sleep(0.08)
                try:  # many apps put the pointer back where a drag began (sliders, 3D views)
                    STATE["last"] = plat.cursor()
                except DesktopError:
                    STATE["last"] = (x2, y2)
                STATE["home"][desktopctl._key(app)] = STATE["last"]
            elif op == "scroll":
                x, y = _point(app, s, plat, lambda x, y, _: overlay.action(
                    x, y, f"Scrolling {'down' if s['amount'] > 0 else 'up'}", "scroll", mouse=True))
                plat.scroll(x, y, s["amount"])
                STATE["home"][desktopctl._key(app)] = (x, y)
            elif op == "type":
                text = s["text"]
                if security.find_secret(text):
                    raise DesktopError("refused: the text contains a secret")
                if "\n" in text and desktopctl.is_one_of(app, desktopctl.CHAT_APPS) and LINE_BREAK not in approved:
                    raise DesktopError("stopped before typing a line break: it sends the message, so that needs your OK")
                if desktopctl.code_risk(app, text) and not {CODE, "typing"} & approved:
                    raise DesktopError(f"stopped before typing code in {app}: {desktopctl.code_risk(app, text)}, so that needs your OK. "
                                       "Do it in a desktop_do of its own")
                if desktopctl.place_risk(app, text) and "typing" not in approved:
                    raise DesktopError(f"stopped before typing that path: {desktopctl.place_risk(app, text)}, so that needs your OK. "
                                       "Do it in a desktop_do of its own")
                if "element" in s:
                    _show_control(app, s, plat)
                    said = _told(desktopctl.act("type", app, text=text, element=s["element"]).get("how"))
                else:
                    if plat.at_password(app):
                        raise DesktopError("refused: a password field has the keyboard (Argus never types there)")
                    words, kind = _typing(text)
                    overlay.action(*place_of(app, s, plat), words + (f" in “{s['into'][:40]}”" if s.get("into") else ""), kind)
                    said = _told(plat.type_into(app, text))
            elif op == "open":
                overlay.action(None, None, f"Opening {Path(s['file']).name if s.get('file') else app}", "open")
                r = desktopctl.act("open", app, **({"file": s["file"]} if s.get("file") else {}))
                if s.get("file") and r.get("window") == "":  # never type into a document that was open before
                    raise DesktopError("it opened, but its window didn't come up yet (it may still be loading). "
                                       "Read the app with desktop_read in a moment")
            elif op == "menu":
                label = " > ".join(s["path"])
                if desktopctl.menu_why(app, s["path"]) is not None and label[:60] not in approved:
                    raise DesktopError(f"stopped before choosing \"{label[:60]}\": that one needs your OK. Use "
                                       f"desktop_menu for it on its own")
                overlay.action(*place_of(app, s, plat), f"Choosing {' › '.join(s['path'])[:60]}", "menu")
                said = desktopctl.act("menu", app, path=s["path"]).get("how") or ""
                desktopctl.remember_menu(app, s["path"])
            elif op == "select":
                overlay.action(None, None, f"Selecting {chr(8220)}{s['names'][0][:30]}{chr(8221)}" + (f" and {len(s['names']) - 1} more" if len(s["names"]) > 1 else ""), "select")
                said = desktopctl.act("select", app, names=s["names"]).get("how") or ""
            elif op == "key":
                risk = desktopctl.key_risk(app, s["keys"])  # again now: a dialog may have opened since it was reviewed
                if risk and f"press {s['keys']}" not in approved:
                    raise DesktopError(f"stopped before pressing {s['keys']}: {risk}, so that one needs your OK. Use "
                                       "desktop_key for it on its own")
                overlay.action(None, None, f"Pressing {''.join(overlay.caps(s['keys']))}", "key", s["keys"])
                saved = plat.saving(app, s["keys"])
                said = plat.quiet_key(app, s["keys"])
                if not said:  # not a cursor move or save that could be done with the app left where it is
                    # This key needs the front after all: borrow it for just this key, unless the batch already has it.
                    with nullcontext() if borrowed and plat.front_is(app) is not False else plat.front(app, give_back=True):
                        point_again(app, plat)
                        if plat.front_is(app) is False:  # keys go to whatever is in front: never to the wrong app
                            raise _not_front(app)
                        STATE["own_keys"] = True
                        try:
                            plat.key(s["keys"])
                        finally:
                            STATE["own_keys"] = False
                        if saved:
                            said, saved = saved(), None
                if saved:
                    said = saved()
            elif op == "enlarge":
                overlay.action(None, None, "Making the window larger", "size")
                said = desktopctl.enlarge(app)
            elif op == "wait":
                if s["seconds"] > 1:
                    overlay.action(None, None, f"Waiting for {app}", "wait")
                end = time.time() + s["seconds"]
                while time.time() < end:
                    check()
                    time.sleep(0.05)
        except Stopped:
            raise
        except DesktopError as e:
            raise (Disturbed if isinstance(e, Disturbed) else DesktopError)(
                f"step {n} ({(preview(app, [s], True) or [op])[0]}): {e}. Done before it: {'; '.join(done) or 'nothing'}") from None
        done.append(said[:1].lower() + said[1:] if said else preview(app, [s], True)[0] if op not in ("move", "wait") else op)
        if op != "wait":
            began = op == "key" and s["keys"].strip().lower() in ("return", "enter") or op == "type" and s["text"].endswith("\n")
            STATE["new_line"] = desktopctl._key(app) if began else ""
        STATE["active"] = STATE["acted"] = time.time()
        time.sleep(0.06 if op in POINTER_OPS else 0.02)  # let the app draw before the next step


def _stroke(spots: list[tuple], smooth: bool = False) -> list[tuple[float, float]]:
    """The way through these spots in small moves, as a hand draws it: straight from one to the next, or as one smooth line that
    goes through all of them. A line that ends where it began is closed without a corner; a spot given twice is a corner."""
    near = lambda a, b: math.dist(a, b) < 0.5
    closed = smooth and len(spots) > 3 and near(spots[0], spots[-1])
    lead = lambda a, b, c: tuple((c[k] - a[k]) * math.dist(b, c) / ((math.dist(a, b) + math.dist(b, c)) or 1) for k in (0, 1))
    out = []
    for i, (a, b) in enumerate(zip(spots, spots[1:])):
        if near(a, b):
            continue
        n = max(2, round(math.dist(a, b) / 7))
        if smooth:  # each piece leaves and arrives in the direction of the spots on either side
            before = spots[i - 1] if i else spots[-2] if closed else a
            after = spots[i + 2] if i + 2 < len(spots) else spots[1] if closed else b
            u = lead(before, a, b)
            v = lead(after, b, a)
        for k in range(1, n + 1):
            t = k / n
            if smooth:
                h = (2 * t**3 - 3 * t**2 + 1, t**3 - 2 * t**2 + t, 3 * t**2 - 2 * t**3, t**2 - t**3)
                out.append(tuple(h[0] * a[j] + h[1] * u[j] + h[2] * b[j] + h[3] * v[j] for j in (0, 1)))
            else:
                out.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
    return out


def _lines_in(app: str) -> list[str]:
    """The lines of words in the window right now, letters and digits only. [] when they can't be read."""
    try:
        return eyes.lines(glance(app).labels())
    except DesktopError:
        return []


def type_lines(plat: Platform, text: str, app: str = "") -> None:
    """Type a longer text key by key where the cursor is, for windows that don't say what they hold. An editor that indents
    new lines by itself would indent code twice, so what it put there is taken away first, also where a Return
    before it began a line below indented code. With `app`, it makes sure that the beginning shows up as text before it types the rest:
    elsewhere every letter could be a shortcut. Waits while you use the mouse."""
    lines = text.replace("\r\n", "\n").split("\n")
    before = None  # the line above, once it's known how far in it stands: the first one goes on from what is there already
    fresh = bool(app) and STATE["new_line"] == desktopctl._key(app)
    first = next((k for k, x in enumerate(lines) if x.strip()), 0)
    head = lines[first].strip()[:14]
    was = _lines_in(app) if app and settings()["screen"] and len(eyes.letters(head)) >= 5 else []
    for n, line in enumerate(lines):
        if n:
            if check() and app:
                in_front_again(app, plat)
                point_again(app, plat)
            plat.key("return")
        indented = (n or fresh) and n >= first and (
            before is None or before[:1] in (" ", "\t") or before.rstrip()[-1:] in (":", "{", "(", "[", ","))
        if n == first and was:
            head = head if indented else line[:14]
            plat.type_text(head)
            for _ in range(4):
                time.sleep(0.15)
                STATE["acted"] = time.time()
                now = _lines_in(app)
                if now != was and any(eyes.says(x, head) for x in now):
                    break
            else:
                raise DesktopError(f"\"{head.strip()}\" doesn't show up as text in the window, so Argus stopped there: what has the keyboard "
                                   "isn't a text field or editor. Those first keys may have worked as shortcuts: look, undo if "
                                   "something changed, click into the editor, then type it again")
            if indented:
                for _ in head:
                    plat.key("backspace")
            else:
                line = line[len(head):]
        if indented:
            plat.type_text(" ")  # so there is something to take away even when it didn't indent
            plat.key("cmd+backspace" if sys.platform == "darwin" else "ctrl+backspace")
        for i in range(0, len(line), 60):  # short pieces go as one key press for each character
            if i and check() and app:  # a paragraph is one long line: you can stop or interrupt that too
                in_front_again(app, plat)
                point_again(app, plat)
            plat.type_text(line[i:i + 60])
        if (n or fresh) and lines[n].strip():
            before = lines[n]


class Hold:
    """One step at a time, with the app kept in front between steps that need it there, instead of fetching it and
    handing it back for every key. The same checks as run(), which does a whole list."""

    def __init__(self) -> None:
        self.app, self._ctx = "", None

    def step(self, app: str, s: dict) -> str:
        """Do one parsed step and say what was done."""
        _need_screen(app) if "x" in s else desktopctl._need(app)
        approved = _APPROVED.pop(_call_id(app, [s]), set())
        plat, done, STATE["app"] = platform(), [], app
        _awake()
        check()
        if self._ctx is not None and (self.app != app or plat.front_is(app) is False):
            self.release()  # you went to another app meanwhile: fetched again below, and then the front goes back to where you are now
        overlay.acting(app)
        if s["op"] != "open":
            in_view(app, plat)
        if self._ctx is None and (
                (s["op"] in POINTER_OPS and "element" not in s) or (s["op"] == "key" and not plat.may_be_quiet(s["keys"]))
                or (s["op"] == "type" and "element" not in s and not plat.background_typing)):
            ctx = plat.front(app, give_back=True)
            ctx.__enter__()
            self.app, self._ctx = app, ctx
            time.sleep(0.03 if plat.front_is(app) else 0.12)
        _steps(app, [s], approved, plat, done, borrowed=self._ctx is not None)
        return done[0] if done else s["op"]

    def release(self) -> None:
        """Give the front back to the app you were working in."""
        ctx, self._ctx, self.app = self._ctx, None, ""
        if ctx is not None:
            ctx.__exit__(None, None, None)
        overlay.acting(None)


# --------------------------------------------------------------------------- tools

def _image_note(shot: Shot) -> str:
    return (f"Image saved: {shot.path}\nThis picture of {shot.app} is {shot.iw}×{shot.ih} pixels. Give positions "
            f"in these pixels (x from the left, y from the top) to desktop_do or desktop_click_at.")


def look(app: str, screen: bool = False) -> str:
    desktopctl._need(app)
    text, named = "", 0
    try:
        t = desktopctl.read(app)
        named = sum(1 for i in t["items"] if (i.get("name") or i.get("description")) and i.get("role") not in ("AXGroup",))
        text = desktopctl.format_tree(t)
    except DesktopError as e:
        text = f"(couldn't read {app}'s controls: {e})"
    parts = [text]
    if screen or named < 8:
        if settings()["screen"]:
            try:
                parts.append(_image_note(capture(app)))
            except DesktopError as e:
                if screen or not named:
                    raise
                parts.append(f"(No picture: {e})")  # what can be read is something to go by
        else:
            parts.append(("Few controls can be read here. " if named < 8 else "")
                         + "Seeing the screen is off (Settings → Desktop apps), so I can't look.")
    return security.wrap_untrusted("\n\n".join(parts), f"the {app} window")


@skill
def desktop_look(app: str, screen: bool = False) -> str:
    """Look at a desktop app: its controls as a numbered list, plus a screenshot when the controls aren't enough
    (apps that draw their own interface: photo, video and sound editors, design tools, games) or when screen=true.

    Args:
        app: the app's name as desktop_apps shows it
        screen: also take a screenshot (positions for desktop_do are in its pixels)
    """
    overlay.looking(app)
    return desktopctl._safe(lambda: look(app, bool(screen)))


@skill
def desktop_do(app: str, steps: str, look_after: bool = True) -> str:
    """Do several steps in one desktop app in one call, one step per line: open a document, choose menu items, press
    keys, type, click. Much faster than one tool call per step. On macOS, keys, typing and menus work while the owner
    is in another app (the app comes forward only for a moment if a key needs it).

    Steps:
        open ~/Documents/note.txt (opens that document in the app) · menu File > Export To > PDF…
        key cmd+down · type Hello there (where the cursor is; \\n starts a new line) · type [0.2] Hello (into that
        field)
        select "photo-*", "notes.txt" (in a list, by what they say; or words in a text) · click [0.3.1]
        click 412 230 · double 412 230 · right 412 230 · drag 100 200 400 200 (more spots: one stroke through all of them) · curve 100 200 150 160 200 200 (one smooth line through its spots) · scroll 400 300 5 (+ down, - up)
        wait 1 · enlarge (makes the window as large as the screen allows)
    [id] is a control from desktop_read or desktop_look. x y are pixels in the latest desktop_look picture of this
    app; those steps need "screen and pointer" on in Settings. Example, adding a line to a note and saving:
        open ~/notes/todo.txt
        key cmd+down
        type Buy milk
        key cmd+s
    After key cmd+down the cursor is after the last character: start the text with \\n only if the text doesn't
    already end with a line break (most files do), or you leave an empty line.
    Argus waits while the owner uses the mouse, stops when they press Esc twice, and stops before anything that sends, buys,
    deletes or publishes unless they approved it.

    Args:
        app: the app's name
        steps: the steps, one per line (at most 25)
        look_after: after steps at x y positions, take a new screenshot to check the result
    """
    def go():
        parsed = parse(steps)
        picture = bool(look_after) and settings()["screen"] and any("x" in s for s in parsed)
        done = run(app, parsed, give_back=not picture)  # a picture needs the app in front: then it stays there
        out = f"Done in {app}: " + "; ".join(done) + "."
        if picture:
            time.sleep(0.25)
            try:
                out += "\n\n" + security.wrap_untrusted(_image_note(capture(app)), f"the {app} window")
            except DesktopError as e:  # the steps happened: never let a missing picture make them look undone
                out += f"\n\n(No picture afterwards: {e}. The steps above were done: check with desktop_read, " \
                       "don't repeat them.)"
        return out
    return desktopctl._safe(go)


@skill
def desktop_click_at(app: str, x: float, y: float, button: str = "left", count: int = 1) -> str:
    """Click one spot in a desktop app, by its position in the latest desktop_look picture. Use this for a single
    button that sends, buys, deletes or publishes (it asks you first).

    Args:
        app: the app's name
        x: pixels from the left of the picture
        y: pixels from the top of the picture
        button: "left" or "right"
        count: 1 for a click, 2 for a double-click
    """
    op = "right" if button == "right" else ("double" if int(count or 1) == 2 else "click")
    step = {"op": op, "x": float(x), "y": float(y)}
    return desktopctl._safe(lambda: "Done in {}: {}.".format(app, "; ".join(run(app, [step]))))


from . import overlay  # noqa: E402  (what Argus draws on screen; it registers desktop_show)
