"""macOS app control through the Accessibility API directly (pyobjc), instead of AppleScript one property at a time.

Why: the AppleScript route took ~2 s to read a small window and much longer for big ones, garbled anything beyond
plain ASCII when typing (it types by key code, so "ünïcødé ✓" came out wrong), dropped line breaks, couldn't see a
window on another Space, and re-found every control by its position at each step, so a window that changed in
between could send a click to the wrong control. Here:

* **Reading** asks for all of an element's attributes in one call, so a window reads in a fraction of a second.
* **The controls you read are the ones you act on:** Argus keeps the elements from the last read and checks each is
  still there and still the same control before it clicks or types; if the window changed, it finds the control
  again by its role and name, or says the window changed.
* **Typing** sends text as Unicode, with real Return keys for line breaks, after making sure the app is in front.
  It refuses while macOS reports secure input (a password field anywhere has the keyboard).
* **Windows** on another Space or minimised are brought forward; an app with no window says so plainly.
* **Menus** match names loosely ("Open..." finds "Open…") and say which items exist when one isn't found.

Same rules as before: desktopctl checks the switch, the blocked list and approvals before anything here runs.
"""

from __future__ import annotations

import re
import time

import ApplicationServices as AS  # pyobjc-framework-ApplicationServices (a dependency on macOS)

ATTRS = ["AXRole", "AXSubrole", "AXTitle", "AXDescription", "AXValue", "AXEnabled", "AXFocused", "AXChildren",
         "AXPosition", "AXSize", "AXHelp", "AXPlaceholderValue", "AXRoleDescription"]
_ERR_INVALID = -25202  # kAXErrorInvalidUIElement: the element is gone
_NOISE_VALUES = {"AXScrollBar", "AXValueIndicator", "AXSplitter", "AXGrowArea"}
_SKIP = {"AXRuler", "AXRulerMarker", "AXScrollBar", "AXValueIndicator", "AXGrowArea", "AXSplitter"}  # not worth a line
_CACHE: dict[str, dict] = {}  # app key -> {"pid", "els": {id: AXUIElement}, "meta": {id: (role, name)}}


class AXFail(RuntimeError):
    pass


def _v(x):
    """An attribute value as plain Python: None for AX errors, tuples for points and sizes."""
    if x is None:
        return None
    if type(x).__name__ == "AXValueRef":
        t = AS.AXValueGetType(x)
        if t == AS.kAXValueCGPointType:
            p = AS.AXValueGetValue(x, t, None)[1]
            return (float(p.x), float(p.y))
        if t == AS.kAXValueCGSizeType:
            s = AS.AXValueGetValue(x, t, None)[1]
            return (float(s.width), float(s.height))
        return None
    return x


def _attrs(el) -> dict:
    err, vals = AS.AXUIElementCopyMultipleAttributeValues(el, ATTRS, 0, None)
    if err == _ERR_INVALID:
        raise AXFail("gone")
    if err or vals is None:
        return {}
    return {a: _v(v) for a, v in zip(ATTRS, vals)}


def _get(el, attr):
    err, v = AS.AXUIElementCopyAttributeValue(el, attr, None)
    return None if err else _v(v)


def _norm(s: str) -> str:
    s = str(s or "").replace("…", "...").casefold()
    return re.sub(r"[\s.]+", " ", s).strip()


# --------------------------------------------------------------------------- apps and windows

def running(app: str):
    from AppKit import NSWorkspace

    from . import desktopctl

    want = desktopctl._key(app)
    for a in NSWorkspace.sharedWorkspace().runningApplications():
        if a.activationPolicy() == 0 and desktopctl._key(str(a.localizedName() or "")) == want:
            return a
    for a in NSWorkspace.sharedWorkspace().runningApplications():  # bundle id or a prefix ("Microsoft Word")
        name = desktopctl._key(str(a.localizedName() or ""))
        if a.activationPolicy() == 0 and (desktopctl._key(str(a.bundleIdentifier() or "")) == want or
                                          (len(want) >= 4 and name.startswith(want))):
            return a
    return None


def _app_el(app: str):
    ra = running(app)
    if ra is None:
        raise AXFail(f"{app} isn't running. Open it with desktop_open first.")
    el = AS.AXUIElementCreateApplication(ra.processIdentifier())
    AS.AXUIElementSetMessagingTimeout(el, 4.0)  # a busy app answers "timed out" instead of hanging Argus
    return ra, el


def screen_locked() -> bool:
    """True while the Mac is locked or the screen saver is up: then no app can come to the front."""
    from AppKit import NSWorkspace

    try:
        front = NSWorkspace.sharedWorkspace().frontmostApplication()
        if front is not None and str(front.bundleIdentifier() or "") in ("com.apple.loginwindow", "com.apple.ScreenSaver.Engine"):
            return True
        import Quartz

        d = Quartz.CGSessionCopyCurrentDictionary() or {}
        return bool(d.get("CGSSessionScreenIsLocked"))
    except Exception:  # noqa: BLE001 - unknown means "not locked": the normal error still explains
        return False


def _not_front(app: str, what: str, extra: str = "") -> AXFail:
    if screen_locked():
        return AXFail(f"Your Mac is locked (or the screen saver is on), so Argus can't {what} in {app}. Unlock it, "
                      "then ask again.")
    return AXFail(f"macOS kept another app in front, so Argus couldn't {what} in {app}. Click {app}'s window once, "
                  "then ask again" + extra + ".")


def activate(app: str, wait: float = 1.5) -> bool:
    """Bring the app to the front (switching Space if its window is on another one). True once it's in front."""
    from AppKit import NSApplicationActivateAllWindows, NSApplicationActivateIgnoringOtherApps

    ra = running(app)
    if ra is None:
        return False
    if ra.isHidden():
        ra.unhide()
    ra.activateWithOptions_(NSApplicationActivateIgnoringOtherApps | NSApplicationActivateAllWindows)
    if _wait_active(ra, 0.4):
        return True
    # macOS 14+ only lets the app in front hand over activation, so a background Argus asks the app itself to come
    # forward (an Apple Event, as "tell application … to activate" does). That also switches to its Space.
    bid = str(ra.bundleIdentifier() or "")
    if re.fullmatch(r"[A-Za-z0-9.\-]+", bid):
        import subprocess

        subprocess.run(["osascript", "-e", f'tell application id "{bid}" to activate'], capture_output=True, timeout=10)
    if _wait_active(ra, min(wait, 0.6)):
        return True
    # macOS 26+ can refuse even that while you're working in another app. System Events (which you allowed when
    # Argus first pressed a key) can still bring it forward.
    pid = int(ra.processIdentifier())
    import subprocess

    try:
        subprocess.run(["osascript", "-e", f"tell application \"System Events\" to set frontmost of (first process "
                        f"whose unix id is {pid}) to true"], capture_output=True, timeout=10)
    except (subprocess.TimeoutExpired, OSError):
        pass
    return _wait_active(ra, wait)


def _pump() -> None:
    """Let AppKit catch up: without a running event loop (Argus's server and tools have none), isActive and the
    frontmost app keep their old values and a successful switch looks like a failure."""
    try:
        from AppKit import NSDate, NSRunLoop

        NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(0.02))
    except Exception:  # noqa: BLE001
        pass


def front_pid() -> int | None:
    """The process that owns the frontmost window, straight from the window server. AppKit's own answer
    (frontmostApplication, isActive) only updates on the main thread's event loop, which Argus's server threads
    don't run, so a successful switch could look like a failure there."""
    try:
        import Quartz as Q

        opts = Q.kCGWindowListOptionOnScreenOnly | Q.kCGWindowListExcludeDesktopElements
        for w in Q.CGWindowListCopyWindowInfo(opts, Q.kCGNullWindowID) or []:
            if w.get("kCGWindowLayer", 1) == 0 and w.get("kCGWindowAlpha", 1) > 0:
                return int(w.get("kCGWindowOwnerPID", 0)) or None
    except Exception:  # noqa: BLE001
        pass
    return None


def is_front(ra) -> bool:
    pid = front_pid()
    if pid is not None:
        return pid == int(ra.processIdentifier())
    _pump()
    return bool(ra.isActive())


def _wait_active(ra, wait: float) -> bool:
    end = time.time() + wait
    while time.time() < end:
        if is_front(ra):
            time.sleep(0.08)
            return True
        time.sleep(0.04)
    return is_front(ra)


def windows(app: str, retry: bool = True) -> list:
    ra, el = _app_el(app)
    def real():  # a window on another Space can come back as the app element itself: keep real windows only
        return [w for w in (_get(el, "AXWindows") or []) if _get(w, "AXRole") == "AXWindow"]

    wins = real()
    if not wins and retry:
        # On another Space or the app is hidden: bring it forward, then look again.
        activate(app)
        end = time.time() + 1.2
        while time.time() < end and not wins:
            time.sleep(0.15)
            wins = real()
    for w in wins:
        if _get(w, "AXMinimized"):
            AS.AXUIElementSetAttributeValue(w, "AXMinimized", False)
    # Real document windows first; an open sheet or dialog stays with its window.
    return wins


def window(app: str, index: int = 0):
    wins = windows(app)
    if not wins:
        raise AXFail(f"{app} is open but has no window. Open a document with desktop_open(\"{app}\", file=...), "
                     f"or create one with desktop_menu(\"{app}\", \"File > New\").")
    if index >= len(wins):
        raise AXFail(f"{app} has {len(wins)} window(s); there's no window {index}")
    return wins[index]


# --------------------------------------------------------------------------- reading

def read(app: str, window_index: int = 0, depth: int = 8, max_items: int = 250) -> dict:
    from . import desktopctl

    w = window(app, window_index)
    items, els, meta = [], {}, {}

    def walk(e, id_, d):
        if len(items) >= max_items or d > depth:
            return
        try:
            a = _attrs(e)
        except AXFail:
            return
        role = str(a.get("AXRole") or "")
        if role in _SKIP and d > 0:
            return
        sub = str(a.get("AXSubrole") or "")
        name = str(a.get("AXTitle") or "") or str(a.get("AXDescription") or "") or str(a.get("AXPlaceholderValue") or "")
        val = a.get("AXValue")
        if role in _NOISE_VALUES or not isinstance(val, (str, int, float)) or isinstance(val, bool):
            val = "" if not isinstance(val, bool) or role not in ("AXCheckBox", "AXRadioButton") else int(val)
        secure = "SecureTextField" in role + sub
        items.append({"id": id_, "role": role, "subrole": "AXSecureTextField" if secure else sub,
                      "name": name[:120], "description": str(a.get("AXDescription") or "")[:120],
                      "value": "" if secure else str(val)[:200], "enabled": a.get("AXEnabled") is not False,
                      "focused": a.get("AXFocused") is True, "depth": d,
                      "frame": (a.get("AXPosition") or ()) + (a.get("AXSize") or ())})
        els[id_] = e
        meta[id_] = (role, name[:120])
        for i, c in enumerate(a.get("AXChildren") or []):
            walk(c, f"{id_}.{i}", d + 1)

    walk(w, "0", 0)
    ra = running(app)
    _CACHE[desktopctl._key(app)] = {"pid": ra.processIdentifier() if ra else 0, "els": els, "meta": meta,
                                    "window": window_index}
    return {"title": str(_get(w, "AXTitle") or ""), "items": items}


def element(app: str, id_: str):
    """The element a read gave this id, checked to still be there and still the same control."""
    from . import desktopctl

    k = desktopctl._key(app)
    c = _CACHE.get(k)
    if not c or id_ not in c["els"]:
        read(app, (c or {}).get("window", 0))
        c = _CACHE.get(k)
        if id_ not in c["els"]:
            raise AXFail(f"there's no control [{id_}] in {app}'s window. Read the window again.")
        return c["els"][id_]
    el, (role, name) = c["els"][id_], c["meta"][id_]
    try:
        a = _attrs(el)
        now = (str(a.get("AXRole") or ""), (str(a.get("AXTitle") or "") or str(a.get("AXDescription") or "")
                                           or str(a.get("AXPlaceholderValue") or ""))[:120])
        if now[0] == role and (now[1] == name or role in ("AXTextArea", "AXTextField", "AXComboBox", "AXStaticText")):
            return el
    except AXFail:
        pass
    # The window changed since it was read: find the same control again by role and name.
    read(app, c.get("window", 0))
    c = _CACHE[k]
    same = [i for i, m in c["meta"].items() if m == (role, name)]
    if len(same) == 1:
        return c["els"][same[0]]
    raise AXFail(f"{app}'s window changed since it was read, so [{id_}] may be a different control now. "
                 "Read the window again and use the new ids.")


def frame(el) -> tuple[float, float, float, float] | None:
    p, s = _get(el, "AXPosition"), _get(el, "AXSize")
    return (p + s) if p and s else None


# --------------------------------------------------------------------------- acting

def click(app: str, id_: str) -> str:
    el = element(app, id_)
    err, actions = AS.AXUIElementCopyActionNames(el, None)
    actions = list(actions or [])
    for act in ("AXPress", "AXConfirm", "AXPick", "AXOpen"):
        if act in actions:
            e = AS.AXUIElementPerformAction(el, act)
            if e == 0:
                time.sleep(0.15)
                return "pressed"
    role = _get(el, "AXRole")
    if role in ("AXRow", "AXCell", "AXOutlineRow") and AS.AXUIElementSetAttributeValue(el, "AXSelected", True) == 0:
        return "selected"
    if role in ("AXTextField", "AXTextArea", "AXComboBox", "AXSearchField") and \
            AS.AXUIElementSetAttributeValue(el, "AXFocused", True) == 0:
        return "focused"
    # No accessibility action: click the middle of it with the pointer.
    f = frame(el)
    if not f:
        raise AXFail(f"[{id_}] can't be pressed and has no position on screen")
    from . import screenctl

    activate(app)
    x, y = f[0] + f[2] / 2, f[1] + f[3] / 2
    p = screenctl.platform()
    p.move(x, y)
    time.sleep(0.05)
    p.button(x, y, True)
    p.button(x, y, False)
    time.sleep(0.15)
    return "clicked"


def focused_is_secure() -> bool:
    sw = AS.AXUIElementCreateSystemWide()
    el = _get(sw, "AXFocusedUIElement")
    if el is None:
        return False
    return "SecureTextField" in str(_get(el, "AXRole") or "") + str(_get(el, "AXSubrole") or "")


def value_of(app: str, id_: str) -> str | None:
    """A field's text now (to check what typing did), or None when it has none to show."""
    try:
        v = _get(element(app, id_), "AXValue")
    except AXFail:
        return None
    return v if isinstance(v, str) else None


def _secure(el) -> bool:
    return "SecureTextField" in str(_get(el, "AXRole") or "") + str(_get(el, "AXSubrole") or "")


def _insert(el, text: str, at_end: bool) -> bool:
    """Put text into a text control through Accessibility, without keys or focus: at the cursor, or at the end.
    True when the control's text shows it afterwards."""
    before = _get(el, "AXValue")
    if not isinstance(before, str):
        return False
    if at_end:
        rng = AS.AXValueCreate(AS.kAXValueCFRangeType, (len(before), 0))
        if AS.AXUIElementSetAttributeValue(el, "AXSelectedTextRange", rng) != 0:
            return False
    if AS.AXUIElementSetAttributeValue(el, "AXSelectedText", text) != 0:
        return False
    after = _get(el, "AXValue")
    return isinstance(after, str) and text.replace("\r", "") in after and after != before


def type_text(app: str, text: str, id_: str | None = None, replace: bool = False) -> str:
    """Type into a control by id, or wherever the app's cursor is. Prefers Accessibility (works while the app is in
    the background and keeps every character exact); falls back to real keystrokes with the app in front."""
    from . import screenctl

    if id_:
        el = element(app, id_)
    else:
        _, appel = _app_el(app)
        el = _get(appel, "AXFocusedUIElement")
    if el is not None and _secure(el):
        raise AXFail("refused: that's a password field")
    if el is not None:
        if replace and AS.AXUIElementSetAttributeValue(el, "AXValue", text) == 0 and _get(el, "AXValue") == text:
            return "replaced"
        if not replace and _insert(el, text, at_end=bool(id_) and _get(el, "AXFocused") is not True):
            return "inserted"
    if not activate(app):
        raise _not_front(app, "type")
    if el is not None and id_:
        if AS.AXUIElementSetAttributeValue(el, "AXFocused", True) != 0:
            click(app, id_)
        time.sleep(0.1)
    p = screenctl.platform()
    if p.secure_input() or focused_is_secure():
        raise AXFail("refused: a password field has the keyboard")
    if replace:
        p.key("cmd+a")
        time.sleep(0.05)
    before = _get(el, "AXValue") if el is not None else None
    p.type_text(text)
    time.sleep(0.15)
    if isinstance(before, str) and _get(el, "AXValue") == before:
        # The keys went nowhere (macOS can leave the keyboard with another window): try System Events, then say so
        # rather than report typing that didn't happen.
        if _keystroke(text):
            time.sleep(0.15)
        if _get(el, "AXValue") == before:
            raise AXFail(f"the typing didn't reach {app} (macOS kept the keyboard elsewhere). Click {app}'s window "
                         "once, then ask again")
    return "typed"


def _keystroke(text: str) -> bool:
    import subprocess

    try:
        r = subprocess.run(["osascript", "-e", "on run argv", "-e",
                            'tell application "System Events" to keystroke (item 1 of argv)', "-e", "end run", text],
                           capture_output=True, timeout=10)
    except (subprocess.TimeoutExpired, OSError):
        return False
    return r.returncode == 0


def key(app: str, combo: str) -> None:
    from . import screenctl

    if not activate(app):
        raise _not_front(app, "press keys", " (menus, clicks and typing into fields work without that)")
    screenctl.platform().key(combo)
    time.sleep(0.1)


def _menu_children(el) -> list:
    kids = _get(el, "AXChildren") or []
    if len(kids) == 1 and _get(kids[0], "AXRole") == "AXMenu":  # a menu bar item or submenu holds one AXMenu
        kids = _get(kids[0], "AXChildren") or []
    return list(kids)


def _pick(items: list, want: str, where: str):
    names = [(it, str(_get(it, "AXTitle") or "")) for it in items]
    names = [(it, n) for it, n in names if n]
    w = _norm(want)
    for test in (lambda n: n == want, lambda n: _norm(n) == w, lambda n: _norm(n).startswith(w)):
        hit = [it for it, n in names if test(n)]
        if hit:
            return hit[0]
    raise AXFail(f"there's no \"{want}\" in {where}. It has: " + ", ".join(n for _, n in names[:40]))


def menu(app: str, path: list[str]) -> None:
    ra, el = _app_el(app)
    front = activate(app)
    bar = _get(el, "AXMenuBar")
    if bar is None:
        raise AXFail(f"{app} has no menu bar")
    node, where = bar, "the menu bar"
    for part in path:
        node = _pick(_menu_children(node), part, where)
        where = f"the {part} menu"
    if _get(node, "AXEnabled") is False:
        if not front:
            raise AXFail(f"{' > '.join(path)} isn't available while {app} is in the background, and macOS kept another "
                         f"app in front. Click {app}'s window once, then ask again.")
        raise AXFail(f"{' > '.join(path)} is greyed out in {app} right now (select something it applies to first)")
    if AS.AXUIElementPerformAction(node, "AXPress") != 0:
        raise AXFail(f"{app} didn't respond to {' > '.join(path)}")
    time.sleep(0.2)


def wait_for_window(app: str, timeout: float = 10.0) -> str:
    """After opening: wait until the app has a window. Its title, or "" if none appeared in time."""
    end = time.time() + timeout
    while time.time() < end:
        try:
            wins = windows(app, retry=False)
            if wins:
                return str(_get(wins[0], "AXTitle") or "untitled")
        except AXFail:
            pass
        time.sleep(0.25)
    return ""
