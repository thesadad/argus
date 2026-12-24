"""macOS app control through the Accessibility API directly (pyobjc), instead of AppleScript one property at a time.

Why: the AppleScript route took ~2 s to read a small window and much longer for big ones, garbled anything beyond
plain ASCII when typing (it types by key code, so "ünïcødé ✓" came out wrong), dropped line breaks, couldn't see a
window on another Space, and re-found every control by its position at each step, so a window that changed in
between could send a click to the wrong control. Here:

* **Reading** asks for all of an element's attributes in one call, so a window reads in a fraction of a second.
* **The controls you read are the ones you act on:** Argus keeps the elements from the last read and checks each is
  still there and still the same control before it clicks or types; if the window changed, it finds the control
  again by its role and name, or says the window changed.
* **Typing** goes into the control through Accessibility (exact, and the app can stay in the background); real keys
  only as the fallback. It refuses while macOS reports secure input (a password field anywhere has the keyboard).
* **You keep your Mac.** Reading, typing and most clicks work with the app in the background, without switching
  Spaces. A step that needs the app in front (keys, some menus) waits until you pause typing, so your keystrokes
  can't land in it; if you were working in another app, Argus gives the front back right after.
* **Windows** on another Space or minimised are brought forward; an app with no window says so plainly.
* **Menus** match names loosely ("Open..." finds "Open…") and say which items exist when one isn't found.

Same rules as before: desktopctl checks the switch, the blocked list and approvals before anything here runs.
"""

from __future__ import annotations

import atexit
import os
import re
import subprocess
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import ApplicationServices as AS  # pyobjc-framework-ApplicationServices (a dependency on macOS)

ATTRS = ["AXRole", "AXSubrole", "AXTitle", "AXDescription", "AXValue", "AXEnabled", "AXFocused", "AXChildren",
         "AXPosition", "AXSize", "AXHelp", "AXPlaceholderValue", "AXRoleDescription", "AXSelected"]
_ERR_INVALID = -25202  # kAXErrorInvalidUIElement: the element is gone
_NOISE_VALUES = {"AXScrollBar", "AXValueIndicator", "AXSplitter", "AXGrowArea"}
_SKIP = {"AXRuler", "AXRulerMarker", "AXScrollBar", "AXValueIndicator", "AXGrowArea", "AXSplitter"}  # not worth a line
_CACHE: dict[str, dict] = {}  # app key -> {"pid", "els": {id: AXUIElement}, "meta": {id: (role, name)},
#   "rows": {id: the words in its row, for a control without a name}}
_BARE = {"AXCheckBox", "AXRadioButton", "AXButton", "AXMenuButton", "AXPopUpButton", "AXDisclosureTriangle", "AXSlider"}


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
        if t == AS.kAXValueCFRangeType:  # a span of text: (start, length) in UTF-16 units
            r = AS.AXValueGetValue(x, t, None)[1]
            return (int(r.location), int(r.length)) if hasattr(r, "location") else (int(r[0]), int(r[1]))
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

class _Restarted:
    """An app that macOS quit by itself while it had no window, and that is running again. AppKit goes on saying that it has
    no process, so this one knows its number; the rest is as AppKit says."""

    def __init__(self, app, pid: int):
        self._app, self._pid = app, pid

    def processIdentifier(self) -> int:  # noqa: N802 - AppKit's name
        return self._pid

    def isActive(self) -> bool:  # noqa: N802
        return _get(AS.AXUIElementCreateApplication(self._pid), "AXFrontmost") is True

    def __getattr__(self, name):
        return getattr(self._app, name)


def _just_opened() -> list:
    """Apps with a window that AppKit's own list doesn't have yet: it's only brought up to date by an event loop, which
    Argus's server and tools don't have, so an app that was just opened looked as if it weren't running."""
    try:
        import Quartz
        from AppKit import NSRunningApplication, NSWorkspace

        known = {int(a.processIdentifier()) for a in NSWorkspace.sharedWorkspace().runningApplications()}
        pids = {int(w["kCGWindowOwnerPID"]) for w in Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionAll, Quartz.kCGNullWindowID)
                if w.get("kCGWindowLayer", 1) == 0}
        found = [(p, NSRunningApplication.runningApplicationWithProcessIdentifier_(p)) for p in pids - known]
        return [a if a.processIdentifier() > 0 else _Restarted(a, p) for p, a in found
                if a is not None and not a.isTerminated() and a.activationPolicy() == 0]
    except Exception:  # noqa: BLE001 - then only AppKit's list counts
        return []


def from_menu_bar() -> list:
    """Apps that live in the menu bar and have a window open now: you can work in those as in any other. None of the system's own:
    what they show are its questions to you, such as a password or a permission."""
    try:
        import Quartz
        from AppKit import NSWorkspace

        some = [a for a in NSWorkspace.sharedWorkspace().runningApplications() if a.activationPolicy() == 1 and a.processIdentifier() > 0
                and a.localizedName() and a.bundleURL() and not str(a.bundleURL().path()).startswith(("/System/", "/usr/", "/Library/"))]
        shown = {int(w["kCGWindowOwnerPID"]) for w in Quartz.CGWindowListCopyWindowInfo(
            Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements, Quartz.kCGNullWindowID)
            if w.get("kCGWindowLayer", 1) == 0 and w["kCGWindowBounds"]["Width"] >= 200 and w["kCGWindowBounds"]["Height"] >= 100} if some else ()
        return [a for a in some if int(a.processIdentifier()) in shown]
    except Exception:  # noqa: BLE001 - then only the apps in the Dock count
        return []


def running(app: str):
    from . import desktopctl

    want = desktopctl._key(app)
    return _running(app) or next((a for a in [*_just_opened(), *from_menu_bar()] if want in (
        desktopctl._key(str(a.localizedName() or "")), desktopctl._key(str(a.bundleIdentifier() or "")))), None) or _by_id(app)


def icon(app: str, size: int = 96) -> bytes:
    """The app's icon as a PNG."""
    import AppKit
    import Quartz

    ws, a = AppKit.NSWorkspace.sharedWorkspace(), running(app)
    path = a.bundleURL().path() if a is not None and a.bundleURL() is not None else ws.fullPathForApplication_(app)
    if not path:
        return b""
    whole = ws.iconForFile_(path).CGImageForProposedRect_context_hints_(None, None, None)
    ctx = Quartz.CGBitmapContextCreate(None, size, size, 8, 0, Quartz.CGColorSpaceCreateWithName(Quartz.kCGColorSpaceSRGB),
                                       Quartz.kCGImageAlphaPremultipliedLast)
    Quartz.CGContextSetInterpolationQuality(ctx, Quartz.kCGInterpolationHigh)
    Quartz.CGContextDrawImage(ctx, Quartz.CGRectMake(0, 0, size, size), whole[0] if isinstance(whole, tuple) else whole)
    rep = AppKit.NSBitmapImageRep.alloc().initWithCGImage_(Quartz.CGBitmapContextCreateImage(ctx))
    return bytes(rep.representationUsingType_properties_(AppKit.NSBitmapImageFileTypePNG, None) or b"")


def draw(svg, out, longest: int = 1000) -> bool:
    """A drawing (SVG) as a PNG on white paper, to look at. The Mac draws it itself and loads nothing the drawing points to."""
    import AppKit
    import objc

    with objc.autorelease_pool():
        im = AppKit.NSImage.alloc().initWithContentsOfFile_(str(svg))
        if im is None or not im.isValid():
            return False
        size = im.size()
        k = longest / max(size.width, size.height, 1)
        w, h = (max(1, round(x * k)) for x in (size.width, size.height))
        rep = AppKit.NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
            None, w, h, 8, 4, True, False, AppKit.NSDeviceRGBColorSpace, 0, 0)
        paper = ((0, 0), (w, h))
        AppKit.NSGraphicsContext.saveGraphicsState()
        AppKit.NSGraphicsContext.setCurrentContext_(AppKit.NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep))
        AppKit.NSColor.whiteColor().set()
        AppKit.NSRectFill(paper)
        im.drawInRect_(paper)
        AppKit.NSGraphicsContext.restoreGraphicsState()
        return bool(rep.representationUsingType_properties_(AppKit.NSBitmapImageFileTypePNG, {}).writeToFile_atomically_(str(out), True))


_IDS: dict[str, str] = {}  # app key -> its bundle id


def _by_id(app: str):
    """An app that is only just starting: it has no window yet and isn't in AppKit's list, but macOS finds it by its id."""
    from . import desktopctl

    try:
        from AppKit import NSBundle, NSRunningApplication, NSWorkspace

        key = desktopctl._key(app)
        if key not in _IDS:
            path = NSWorkspace.sharedWorkspace().fullPathForApplication_(app)
            bundle = NSBundle.bundleWithPath_(path) if path else None
            _IDS[key] = str(bundle.bundleIdentifier() or "") if bundle is not None else ""
        if not _IDS[key]:
            _IDS.pop(key)  # it may be installed later
            return None
        return next((a for a in NSRunningApplication.runningApplicationsWithBundleIdentifier_(_IDS[key])
                     if not a.isTerminated() and a.processIdentifier() > 0 and a.activationPolicy() != 2), None)
    except Exception:  # noqa: BLE001 - then it counts as not running
        return None


def trusted() -> bool:
    """Whether macOS lets Argus read and use the windows of other apps. While it doesn't, every question about an app comes
    back empty, which looks just like an app without windows and menus."""
    try:
        return bool(AS.AXIsProcessTrusted())
    except Exception:  # noqa: BLE001 - it can't say
        return True


START = 60.0  # an app that is still starting gets this long to show its first window


def starting(app: str, within: float = 2 * START) -> bool:
    """Is the app still starting? macOS says so until the app is ready for you. Until then it doesn't answer and has no menus.
    Not for one that was opened more than `within` seconds ago, whatever else it says."""
    ra = running(app)
    if ra is None:
        return False
    try:
        began = ra.launchDate()
        if began is None or -began.timeIntervalSinceNow() > within:
            return False
        if not ra.isFinishedLaunching():
            return True
        el = AS.AXUIElementCreateApplication(ra.processIdentifier())
        AS.AXUIElementSetMessagingTimeout(el, 1.0)
        return trusted() and _get(el, "AXMenuBar") is None
    except Exception:  # noqa: BLE001 - it can't be told: then it counts as ready
        return False


def _somewhere(app: str) -> bool:
    """Has the app a window that isn't on the Space you look at? macOS lists it, while Accessibility says there is none."""
    try:
        import Quartz as Q

        pid = int(running(app).processIdentifier())
        return any(int(w.get("kCGWindowOwnerPID", 0)) == pid and w.get("kCGWindowLayer", 1) == 0 and w.get("kCGWindowAlpha", 1) > 0
                   and (w.get("kCGWindowBounds") or {}).get("Width", 0) >= 200 and (w.get("kCGWindowBounds") or {}).get("Height", 0) >= 100
                   for w in Q.CGWindowListCopyWindowInfo(Q.kCGWindowListOptionAll, Q.kCGNullWindowID) or [])
    except Exception:  # noqa: BLE001
        return False


def no_window(app: str) -> str:
    """The app lists no window. Waits while it is still starting, and fetches a window from another Space. "" once there is
    one to work in; otherwise why there is none and what helps."""
    if not trusted():
        from . import desktopctl

        raise AXFail(desktopctl.perm_msg("accessibility"))
    if wait_for_window(app, 0.3):
        return ""
    if starting(app):
        return f"{app} is still starting and has no window yet. Wait 10 seconds, then look again."
    if _somewhere(app) and windows(app):
        return ""
    return (f"{app} is running and ready, but it has no window. Make one with its own menus or their shortcut (often File > New), or open "
            "a file in it.")


def _running(app: str):
    from AppKit import NSWorkspace

    from . import desktopctl

    want = desktopctl._key(app)
    # The list can still hold an app that has quit: it has no process any more.
    apps = [a for a in NSWorkspace.sharedWorkspace().runningApplications() if a.activationPolicy() == 0 and a.processIdentifier() > 0]
    for a in apps:
        if desktopctl._key(str(a.localizedName() or "")) == want:
            return a
    for a in apps:  # bundle id or a prefix ("Microsoft Word")
        if desktopctl._key(str(a.bundleIdentifier() or "")) == want or (
                len(want) >= 4 and desktopctl._key(str(a.localizedName() or "")).startswith(want)):
            return a
    return None


def _app_el(app: str):
    if not trusted():
        from . import desktopctl

        raise AXFail(desktopctl.perm_msg("accessibility"))
    ra = running(app)
    if ra is None:
        raise AXFail(f"{app} isn't running. Open it with desktop_open first.")
    el = AS.AXUIElementCreateApplication(ra.processIdentifier())
    AS.AXUIElementSetMessagingTimeout(el, 4.0)  # a busy app answers "timed out" instead of hanging Argus
    return ra, el


def locked() -> bool:
    """True while the Mac is locked. Quick (0.1 ms) and always as it is now, also in a helper program."""
    try:
        import Quartz

        return bool((Quartz.CGSessionCopyCurrentDictionary() or {}).get("CGSSessionScreenIsLocked"))
    except Exception:  # noqa: BLE001 - unknown means "not locked": the normal error still explains
        return False


def screen_locked() -> bool:
    """True while the Mac is locked or the screen saver is up: then no app can come to the front."""
    from AppKit import NSWorkspace

    try:
        front = NSWorkspace.sharedWorkspace().frontmostApplication()
        if front is not None and str(front.bundleIdentifier() or "") in ("com.apple.loginwindow", "com.apple.ScreenSaver.Engine"):
            return True
    except Exception:  # noqa: BLE001
        pass
    return locked()


def _not_front(app: str, what: str, extra: str = "") -> AXFail:
    if screen_locked():
        return AXFail(f"Your Mac is locked (or the screen saver is on), so Argus can't {'work' if what == 'use' else what} in {app}. "
                      "Unlock it, then ask again.")
    return AXFail(f"macOS kept another app in front, so Argus couldn't {what} in {app}. Click {app}'s window once, "
                  "then ask again" + extra + ".")


def _room(x: float, y: float) -> tuple[float, float, float, float]:
    """What windows may fill of the screen with this spot, without its menu bar and Dock: (x, y, width, height) from the top left corner."""
    import AppKit

    screens = list(AppKit.NSScreen.screens())
    top = screens[0].frame().size.height  # AppKit counts from the bottom of the first screen

    def has(s) -> bool:
        f = s.frame()
        return f.origin.x <= x < f.origin.x + f.size.width and f.origin.y < top - y <= f.origin.y + f.size.height
    v = next((s for s in screens if has(s)), screens[0]).visibleFrame()
    return v.origin.x, top - v.origin.y - v.size.height, v.size.width, v.size.height


def _to_enlarge(app: str):
    """The window that is worked in and the room there is for it. None when it fills the screen already or has one size only."""
    for w in windows(app, retry=False):
        if _get(w, "AXSubrole") not in ("AXStandardWindow", None):
            continue
        at, size = _get(w, "AXPosition"), _get(w, "AXSize")
        if not at or not size or _get(w, "AXFullScreen") or not _settable(w, "AXSize"):
            return None
        return w, size, _room(at[0] + size[0] / 2, at[1] + size[1] / 2)
    return None


def cramped(app: str) -> bool:
    """Whether its window is much smaller than it could be."""
    found = _to_enlarge(app)
    return bool(found) and (found[1][0] < 0.75 * found[2][2] or found[1][1] < 0.75 * found[2][3])


def enlarge(app: str) -> str:
    """Give the app's window all the room there is on the screen, without going to full screen."""
    found = _to_enlarge(app)
    if found is None:
        raise AXFail("this window can't be made larger")
    w, size, (x, y, wide, high) = found
    now = size
    for n in range(6):  # an app that draws its own window takes its new place first and then the size, bit by bit
        for attr, kind, value in (("AXPosition", AS.kAXValueCGPointType, (x, y)), ("AXSize", AS.kAXValueCGSizeType, (wide, high))):
            AS.AXUIElementSetAttributeValue(w, attr, AS.AXValueCreate(kind, value))
            time.sleep(0.12)
        before, now = now, _get(w, "AXSize") or now
        if now[0] > 0.98 * wide and now[1] > 0.98 * high or n and tuple(now) == tuple(before):
            break
    if now[0] <= size[0] + 1 and now[1] <= size[1] + 1:
        raise AXFail("this window can't be made larger")
    time.sleep(0.3)  # until it has drawn itself in the new size
    return "made the window larger"


def activate(app: str, wait: float = 1.5) -> bool:
    """Bring the app to the front (switching Space if its window is on another one). True once it's in front."""
    ra = running(app)
    if ra is None:
        return False
    if password_asked()[1] and not has_keys(ra, sure=True):
        return False
    if ra.isHidden():
        ra.unhide()
    return _bring(ra, wait)


def _bring(ra, wait: float = 1.5) -> bool:
    if not has_keys(ra, sure=True):
        _BROUGHT["at"] = time.time() + 0.3  # about when it's there
    from AppKit import NSApplicationActivateAllWindows, NSApplicationActivateIgnoringOtherApps

    # Accessibility may do it at any time (you allowed that in setup), it takes a twentieth of a second, and the keyboard
    # comes along. The other ways are for apps that don't answer it.
    try:
        el = AS.AXUIElementCreateApplication(ra.processIdentifier())
        AS.AXUIElementSetMessagingTimeout(el, 1.0)
        if AS.AXUIElementSetAttributeValue(el, "AXFrontmost", True) == 0 and _wait_active(ra, 0.5, keys=True):
            return True
    except Exception:  # noqa: BLE001
        pass
    ra.activateWithOptions_(NSApplicationActivateIgnoringOtherApps | NSApplicationActivateAllWindows)
    if _wait_active(ra, 0.4):
        return True
    import subprocess

    # macOS 14+ only lets the app in front hand over activation, so a background Argus asks the app itself to come
    # forward (an Apple Event, as "tell application … to activate" does). That also switches to its Space.
    bid = str(ra.bundleIdentifier() or "")
    if re.fullmatch(r"[A-Za-z0-9.\-]+", bid):
        try:
            subprocess.run(["osascript", "-e", f'tell application id "{bid}" to activate'], capture_output=True, timeout=10)
        except (subprocess.TimeoutExpired, OSError):
            pass
        if _wait_active(ra, min(wait, 0.6)):
            return True
    # macOS 26+ can refuse even that while you're working in another app. System Events (which you allowed when
    # Argus first pressed a key) can still bring it forward.
    pid = int(ra.processIdentifier())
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
            if w.get("kCGWindowLayer", 1) == 0 and w.get("kCGWindowAlpha", 1) > 0 \
                    and "savepanel" not in str(w.get("kCGWindowOwnerName", "")).replace(" ", "").lower():  # a service that shows an app's file dialog
                return int(w.get("kCGWindowOwnerPID", 0)) or None
    except Exception:  # noqa: BLE001
        pass
    return None


def keyboard_pid() -> int | None:
    """The app that gets what is typed right now, by macOS' own account. None when it doesn't say."""
    try:
        app = _get(AS.AXUIElementCreateSystemWide(), "AXFocusedApplication")
        return int(AS.AXUIElementGetPid(app, None)[1]) if app is not None else None
    except Exception:  # noqa: BLE001
        return None


def has_keys(ra, sure: bool = False) -> bool:
    """In front and with the keyboard. An app's window can be the frontmost one while key presses still go to another app
    (it was opened from behind, or a panel of another app has the cursor): a shortcut would then go astray. When macOS
    doesn't say who has the keyboard, that counts, unless you want to be `sure`."""
    if not is_front(ra):
        return False
    who = keyboard_pid()
    if who is None and sure:  # apps built like a web page (Slack, VS Code) leave that open: then the app itself says whether it's active
        el = AS.AXUIElementCreateApplication(ra.processIdentifier())
        AS.AXUIElementSetMessagingTimeout(el, 0.5)
        return _get(el, "AXFrontmost") is True
    return who in (None, int(ra.processIdentifier()))


def is_front(ra) -> bool:
    pid = front_pid()
    if pid is not None:
        return pid == int(ra.processIdentifier())
    _pump()
    return bool(ra.isActive())


def _wait_active(ra, wait: float, keys: bool = False) -> bool:
    """Until the app is in front. With `keys`: and the keyboard is surely with it."""
    pid, end, since = int(ra.processIdentifier()), time.time() + wait, 0.0
    while time.time() < end:
        if is_front(ra):
            if keyboard_pid() == pid:
                time.sleep(0.02)
                return True
            if not keys:
                time.sleep(0.08)
                return True
            since = (since or time.time()) if has_keys(ra, sure=True) else 0.0  # it says so itself, and macOS never does
            if since and time.time() - since > 0.1:
                return True
        time.sleep(0.01)
    return is_front(ra) and not keys


# --------------------------------------------------------------------------- sharing the Mac with you
# Argus presses keys through System Events and types through Accessibility, and neither counts as hardware input, so
# the hardware event state tells your own typing apart from Argus's. Events Argus posts itself (the pointer, the typing
# fallback) do count there: screenctl notes when it posts one, and those moments are left out.
OWN = {"at": 0.0}
QUIET = 1.0         # you count as typing until this long after your last key press
TYPING_WAIT = 8.0   # how long a step that needs the front waits for you to pause
PASSWORD_WAIT = 60.0  # … and for you to enter a password you're being asked for
BUSY = 20.0         # you count as working in another app if you typed or clicked this recently


def since_you(kind: str = "key") -> float:
    """Seconds since you last pressed a key ("key") or a mouse button ("click"), or moved the mouse ("move"); inf when that can't be told."""
    try:
        import Quartz as Q

        types = (Q.kCGEventKeyDown,) if kind == "key" else (Q.kCGEventLeftMouseDown, Q.kCGEventRightMouseDown, Q.kCGEventOtherMouseDown) \
            if kind == "click" else (Q.kCGEventMouseMoved, Q.kCGEventLeftMouseDragged, Q.kCGEventRightMouseDragged, Q.kCGEventOtherMouseDragged)
        idle = min(float(Q.CGEventSourceSecondsSinceLastEventType(Q.kCGEventSourceStateHIDSystemState, t)) for t in types)
    except Exception:  # noqa: BLE001
        return float("inf")
    if abs((time.time() - idle) - OWN["at"]) < 0.3:  # that event was Argus's own
        return float("inf")
    return idle


ASKED = {"at": 0.0}  # when you asked for what is being done: what you typed or clicked before that was the asking


def busy() -> bool:
    """Are you working in an app right now (typed or clicked in the last BUSY seconds)? Asking Argus for something isn't that:
    then you're waiting to see it happen."""
    idle = min(since_you("key"), since_you("click"))
    return idle < BUSY and time.time() - idle > ASKED["at"] + 0.5


def _still_wanted() -> None:
    """While waiting for an app: not after you stopped Argus."""
    from . import screenctl

    if screenctl.STATE["stop"]:
        screenctl.check()


def wait_for_pause(app: str) -> None:
    """Before bringing app to the front: wait until you stop typing, so your keystrokes can't land in it."""
    wait_for_password(app)
    end = time.time() + TYPING_WAIT
    while since_you("key") < QUIET:
        if time.time() > end:
            raise AXFail(f"you're typing, so Argus didn't bring {app} to the front (your typing would have gone into "
                         f"{app}). This step needs {app} in front: ask again when you pause")
        time.sleep(0.1)


class _Notes(threading.local):
    def __init__(self):
        self.items: list[str] = []


NOTES = _Notes()  # what the tool should tell you about this step (read by desktopctl._safe)


def take_notes() -> str:
    out = " ".join(dict.fromkeys(NOTES.items))
    NOTES.items = []
    return out


def show(app: str) -> bool:
    """Bring app to the front for you to watch Argus work in it, and leave it there. Not while you're busy in another app or
    asked for a password there, and not for work nobody is waiting for. Whether it's in front now."""
    ra = running(app)
    if ra is None or not trusted():
        return False
    return is_front(ra) or bool(ASKED["at"]) and not busy() and not password_asked()[0] and activate(app, 0.6)


_LEFT_ON = {"on": False}  # an app forgot to let go of the keyboard, as far as can be told: no waiting for that again


def password_asked() -> tuple[str, bool]:
    """(the app where you're asked for a password right now, whether that's sure), or ("", False). macOS only says that some app
    keeps the keyboard to itself, not which one or why, and apps forget to let go of it: the field with the cursor tells."""
    from . import screenctl

    if not screenctl.platform().secure_input():
        _LEFT_ON["on"] = False
        return "", False
    el = _get(AS.AXUIElementCreateSystemWide(), "AXFocusedUIElement")
    if _plain_field(el):
        return "", False
    name = ""
    try:
        from AppKit import NSRunningApplication

        ra = NSRunningApplication.runningApplicationWithProcessIdentifier_(keyboard_pid() or 0)
        name = str(ra.localizedName() or "") if ra is not None else ""
    except Exception:  # noqa: BLE001 - macOS' own question belongs to no app
        pass
    return name or "something on this Mac", el is not None and _secure(el)


def wait_for_password(app: str) -> None:
    """Never take the keyboard away while you're asked for a password: the rest of it would be typed into app."""
    who, sure = password_asked()
    if not who or _LEFT_ON["on"] and not sure:
        return
    from . import overlay

    overlay.action(None, None, "Waiting until you’ve entered your password", "wait")
    end = time.time() + PASSWORD_WAIT
    while who:
        if locked():  # it's the sign-in window that has the keyboard
            raise _not_front(app, "use")
        if time.time() > end:
            if not sure:
                _LEFT_ON["on"] = True
                return
            raise AXFail(f"{who[0].upper()}{who[1:]} is asking for a password, so Argus didn't bring {app} to the front (what you type would have gone "
                         f"into {app}). Ask again when you're done there")
        _still_wanted()
        time.sleep(0.15)
        who, sure = password_asked()


@contextmanager
def front(app: str, what: str, give_back: bool = True, required: bool = True):
    """Have the app in front for the steps inside. If it isn't already: wait for a pause in your typing, bring it
    forward, and afterwards give the front back to the app you were working in (if you were). Yields True when the
    app is in front (False only when required=False and macOS kept another app there)."""
    ra = running(app)
    if ra is not None and has_keys(ra, sure=True):
        yield True
        return
    prev, was_busy = front_pid(), busy()
    wait_for_pause(app)
    t0 = time.time()
    if not activate(app):
        if required:
            raise _not_front(app, what)
        yield False
        return
    ra = running(app)
    hand_back = give_back and was_busy and prev and ra is not None and prev != int(ra.processIdentifier())
    try:
        yield True
    finally:
        hand_back = hand_back and is_front(ra)  # if you went to another app meanwhile, that's where you want to be
        if hand_back:
            time.sleep(0.25)  # let the app take in what it was sent while it's still in front
        if since_you("key") < time.time() - t0:
            NOTES.items.append(f"Heads-up: you typed while {app} was in front, so some of your keystrokes may have "
                               f"gone into {app}. Read its window to check before going on.")
        if hand_back:
            _give_back(prev)


def _give_back(pid: int) -> None:
    try:
        from AppKit import NSRunningApplication

        ra = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        if ra is not None and not ra.isTerminated():
            _bring(ra, 1.0)
    except Exception:  # noqa: BLE001 - handing the front back is a courtesy, never a failure
        pass


def windows(app: str, retry: bool = True) -> list:
    ra, el = _app_el(app)
    def real():  # a window on another Space can come back as the app element itself: keep real windows only
        return [w for w in (_get(el, "AXWindows") or []) if _get(w, "AXRole") == "AXWindow"]

    wins = real()
    if not wins:
        # AXWindows lists only windows on the Space you're looking at, but the app still names its main and focused
        # windows wherever they are: use those rather than pull you over to another Space.
        for attr in ("AXMainWindow", "AXFocusedWindow"):
            w = _get(el, attr)
            if w is not None and _get(w, "AXRole") == "AXWindow" and not any(w == x for x in wins):
                wins.append(w)
    if not wins and retry:
        # Hidden, or no window it will name: bring it forward (once you pause typing), then look again.
        wait_for_pause(app)
        activate(app)
        end = time.time() + 1.2
        while time.time() < end and not wins:
            time.sleep(0.15)
            wins = real()
    for w in wins:
        if _get(w, "AXMinimized"):
            AS.AXUIElementSetAttributeValue(w, "AXMinimized", False)
    # Real windows and dialogs first; an open sheet stays with its window.
    return sorted(wins, key=_beside) if len(wins) > 1 else wins


def _beside(w) -> int:
    """0 for a window that is worked in and for a dialog, 1 for what may only float over it (a tip about a button, an open list), 2 for a
    panel next to it (the editor of a formula, a palette)."""
    kind = _get(w, "AXSubrole")
    if kind in ("AXStandardWindow", "AXDialog", "AXSystemDialog") or _get(w, "AXMain") is True:
        return 0
    return 2 if kind not in ("AXUnknown", None) else 0 if _get(w, "AXFocused") is True else 1


def window(app: str, index: int = 0):
    wins = windows(app, retry=not starting(app))
    if not wins and starting(app) and wait_for_window(app, 0.3):
        wins = windows(app)
    if not wins and starting(app):
        raise AXFail(f"{app} is still starting: it has no window yet. Wait 10 seconds, then try again")
    if not wins:
        raise AXFail(f"{app} is open but has no window. Open a document with desktop_open(\"{app}\", file=...), "
                     f"or create one with desktop_menu(\"{app}\", \"File > New\").")
    if index >= len(wins):
        raise AXFail(f"{app} has {len(wins)} window(s); there's no window {index}")
    return wins[index]


# --------------------------------------------------------------------------- reading

# Apps that are described in full for now, as they are for VoiceOver: pid -> {"el", "on": the switches Argus turned, "timer"}.
# None instead: asking changed nothing there.
_SHOWN: dict[int, dict | None] = {}
_THINGS = {"AXTable", "AXCell", "AXRow", "AXImage", "AXGroup", "AXLayoutItem", "AXUnknown"}  # what a click selects
_PLAIN = {"AXWindow", "AXScrollArea", "AXGroup", "AXUnknown", "AXLayoutArea", "AXSplitGroup", "AXSheet"}  # boxes: they say nothing themselves
_SHOW = ("AXEnhancedUserInterface", "AXManualAccessibility")  # the second is for apps built on Electron
_SHOWN_FOR = 90.0  # seconds after the last look: then the app is left as it was


def _hollow(items: list[dict]) -> bool:
    """Whether a window tells nothing about most of what it shows: only boxes there. Numbers, browsers and many other apps
    say what is in them only when a screen reader asks."""
    f = items[0].get("frame") if items else None
    if not f or len(f) != 4 or min(f[2:]) < 100:
        return False
    told = [i["frame"] for i in items if i["role"] not in _PLAIN and len(i.get("frame") or ()) == 4]
    spots = [(f[0] + f[2] * (c + 0.5) / 12, f[1] + f[3] * (r + 0.5) / 12) for c in range(12) for r in range(12)]
    empty = sum(1 for x, y in spots if not any(a <= x <= a + w and b <= y <= b + h for a, b, w, h in told))
    return empty > 0.55 * len(spots)


def _is_web_app(ra) -> bool:
    """Whether an app is built like a browser (Chrome, Edge, Slack, VS Code): those need about two seconds to describe a page."""
    try:
        inside = os.listdir(os.path.join(str(ra.bundleURL().path()), "Contents", "Frameworks"))
    except (OSError, AttributeError, TypeError):
        return False
    return any(n.endswith(" Framework.framework") for n in inside)


def _show_all(ra, el) -> bool:
    """Ask an app to describe everything in its windows, as it does for VoiceOver. False when it was asked before and is
    done, or when asking changes nothing."""
    pid = int(ra.processIdentifier())
    if pid in _SHOWN:
        return bool(_SHOWN[pid]) and time.time() < _SHOWN[pid]["ready"]
    on = []
    for a in _SHOW:
        if not _get(el, a):
            AS.AXUIElementSetAttributeValue(el, a, True)  # some apps answer "not implemented" and do it all the same
            if _get(el, a):
                on.append(a)
    _SHOWN[pid] = {"el": el, "on": on, "timer": None, "ready": time.time() + (4.0 if _is_web_app(ra) else 0.8)} if on else None
    return bool(on)


def wake(app: str) -> None:
    """Before the first look into a browser or an app built like one: ask now, so the page is described when it's needed."""
    ra = running(app)
    if ra is not None and _is_web_app(ra):
        _show_all(ra, _app_el(app)[1])
        _shown_until(int(ra.processIdentifier()))


def _shown_until(pid: int) -> None:
    """Keep an app described for a while longer. After that it's as it was: some apps are slower that way."""
    import threading

    s = _SHOWN.get(pid)
    if not s:
        return
    if s["timer"]:
        s["timer"].cancel()
    s["timer"] = threading.Timer(_SHOWN_FOR, as_before, (pid,))
    s["timer"].daemon = True
    s["timer"].start()


def as_before(pid: int | None = None) -> None:
    """Switch the full description off again where Argus switched it on: in one app, or in all when Argus quits."""
    for p in [pid] if pid is not None else list(_SHOWN):
        s = _SHOWN.pop(p, None)
        if s:
            if s["timer"]:
                s["timer"].cancel()
            for a in s["on"]:
                AS.AXUIElementSetAttributeValue(s["el"], a, False)


atexit.register(as_before)


def read(app: str, window_index: int = 0, depth: int = 24, max_items: int = 400) -> dict:
    out = _read(app, window_index, depth, max_items)
    ra, el = _app_el(app)
    n = len(out["items"])
    while _hollow(out["items"]) and _show_all(ra, el):  # until it has told everything
        time.sleep(0.08)
        out = _read(app, window_index, depth, max_items)
    if len(out["items"]) != n:
        time.sleep(0.1)  # a page comes in pieces
        out = _read(app, window_index, depth, max_items)
    _shown_until(int(ra.processIdentifier()))
    return out


def _rows_in_view(el, kids: list) -> tuple[list[tuple[int, object]], dict]:
    """Of a long list only the rows that can be seen, with their places; and how many there are."""
    seen = _get(el, "AXVisibleRows") or []
    first = next((n for n, k in enumerate(kids) if seen and k == seen[0]), 0)
    rows = sum(1 for k in kids[-8:] if _get(k, "AXRole") != "AXRow")  # what comes after the rows: columns, headers
    total, last = len(kids) - rows, first + max(len(seen), 1) if seen else 40
    keep = [(n, kids[n]) for n in range(first, min(last, total))]
    if first and _get(el, "AXRole") == "AXTable":
        keep.insert(0, (0, kids[0]))  # what the columns are called
    return keep, {"from": first + 1, "to": min(last, total), "of": total}


def _read(app: str, window_index: int, depth: int, max_items: int) -> dict:
    from . import desktopctl

    w = window(app, window_index)
    items, els, meta, rows = [], {}, {}, {}
    cursor = _get(_app_el(app)[1], "AXFocusedUIElement")
    dialogs: list[str] = []  # the ids of Save and Open dialogs

    def walk(e, id_, d, row=None):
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
                      # Finder says that every row has the cursor: only the control that really has it counts
                      "focused": a.get("AXFocused") is True if cursor is None else e == cursor,
                      "selected": a.get("AXSelected") is True, "depth": d,
                      "frame": (a.get("AXPosition") or ()) + (a.get("AXSize") or ())})
        els[id_] = e
        meta[id_] = (role, name[:120])
        if role in ("AXWindow", "AXSheet") and _get(e, "AXIdentifier") in FILE_DIALOGS:
            items[-1]["dialog"] = _get(e, "AXIdentifier")
            dialogs.append(id_)
        if role == "AXOutline" and str(_get(e, "AXIdentifier") or "").startswith("_NS:") and any(id_.startswith(x + ".") for x in dialogs):
            return  # the places in its sidebar, forty of them: a path gets there quicker
        row = e if role == "AXRow" else row
        if row is not None and role in _BARE and not name and len(rows) < 80:
            rows[id_] = _says(row)
        kids = a.get("AXChildren") or []
        some, me = list(enumerate(kids)), items[-1]
        if role in ("AXWindow", "AXSheet"):  # a sheet has to be answered before anything else, so it comes first
            some.sort(key=lambda x: _get(x[1], "AXRole") != "AXSheet")
        if role in _LISTS and len(kids) > 60:
            some, me["rows"] = _rows_in_view(e, kids)
        room = len(items) + max_items // 2 if role in _LISTS else max_items  # a big table leaves room for the rest of the window
        for n, (i, c) in enumerate(some):
            if len(items) >= room:
                if room < max_items:
                    first = (me.get("rows") or {}).get("from", 1)
                    me["rows"] = {"from": first, "to": first + n - 1, "of": (me.get("rows") or {}).get("of", len(kids)), "cut": True}
                break
            walk(c, f"{id_}.{i}", d + 1, row)

    walk(w, "0", 0)
    ra = running(app)
    _CACHE[desktopctl._key(app)] = {"pid": ra.processIdentifier() if ra else 0, "els": els, "meta": meta,
                                    "rows": rows, "window": window_index}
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
    el, (role, name), row = c["els"][id_], c["meta"][id_], c["rows"].get(id_)
    try:
        a = _attrs(el)
        now = (str(a.get("AXRole") or ""), (str(a.get("AXTitle") or "") or str(a.get("AXDescription") or "")
                                           or str(a.get("AXPlaceholderValue") or ""))[:120])
        if now[0] == role and (now[1] == name or role in ("AXTextArea", "AXTextField", "AXComboBox", "AXStaticText")) \
                and (not row or set(row) & set(_says(_around(el, ("AXRow",))))):  # lists use the same checkbox for another row
            return el
    except AXFail:
        pass
    # The window changed since it was read: find the same control again by role and name, or by the words in its row.
    read(app, c.get("window", 0))
    c = _CACHE[k]
    same = [i for i, m in c["meta"].items() if m == (role, name) and (not row or c["rows"].get(i) == row)]
    if len(same) == 1:
        return c["els"][same[0]]
    raise AXFail(f"{app}'s window changed since it was read, so [{id_}] may be a different control now. "
                 "Read the window again and use the new ids.")


def frame(el) -> tuple[float, float, float, float] | None:
    p, s = _get(el, "AXPosition"), _get(el, "AXSize")
    return (p + s) if p and s else None


# --------------------------------------------------------------------------- acting

def _acts(el) -> list[str]:
    return list(AS.AXUIElementCopyActionNames(el, None)[1] or [])


def _in_list(el):
    """The item of a list this control is part of (a file's name in its row), when that item can be selected. Else None."""
    e = el
    for _ in range(4):
        if e is None or _get(e, "AXRole") in ("AXWindow", "AXApplication", *_LISTS):
            return None
        if _get(e, "AXRole") in ("AXRow", "AXCell", "AXGroup", "AXImage") and _settable(e, "AXSelected"):
            return e
        e = _get(e, "AXParent")
    return None


def _around(el, roles: tuple[str, ...], up: int = 6):
    """The nearest thing with one of these roles that this is in, or this itself. None in a web page."""
    for _ in range(up):
        role = _get(el, "AXRole") if el is not None else None
        if role is None or role in ("AXWebArea", "AXWindow", "AXApplication"):
            return None
        if role in roles:
            return el
        el = _get(el, "AXParent")
    return None


def _in_cells(el) -> bool:
    """Whether what has the keyboard is a sheet or a cell in one: there a tab or a new line goes to another cell. The cells of
    an ordinary list can't be pressed, a sheet's can."""
    at = _around(el, ("AXCell", "AXTable"), 4)
    return at is not None and "AXPress" in _acts(at)


def _cell_of(el) -> tuple | None:
    """Where a sheet's cell is: (table, row, column), counted from 0. Without a cell: the one that's selected in the table."""
    table = _around(el, ("AXTable",))
    cell = _around(el, ("AXCell",), 4) or next(iter(_get(table, "AXSelectedCells") or []), None) if table is not None else None
    row = _around(cell, ("AXRow",), 3) if cell is not None else None
    if row is None:
        return None
    rows = [k for k in _get(table, "AXChildren") or [] if _get(k, "AXRole") == "AXRow"]
    at = [n for n, k in enumerate(rows) if k == row], [n for n, k in enumerate(_get(row, "AXChildren") or []) if k == cell]
    return (table, at[0][0], at[1][0]) if all(at) else None


def _cell_in(table, row: int, column: int):
    rows = [k for k in _get(table, "AXChildren") or [] if _get(k, "AXRole") == "AXRow"]
    cells = (_get(rows[row], "AXChildren") or []) if row < len(rows) else []
    return cells[column] if column < len(cells) else None


def _pick_cell(cell) -> bool:
    """Select a sheet's cell, as a click does: what is typed next replaces what it holds. (Pressing it goes into its text.)"""
    table = _around(cell, ("AXTable",))
    if table is None or not _settable(table, "AXSelectedCells") or AS.AXUIElementSetAttributeValue(table, "AXSelectedCells", [cell]) != 0:
        return False
    end = time.time() + 0.3
    while time.time() < end:
        if any(c == cell for c in _get(table, "AXSelectedCells") or []):
            return True
        time.sleep(0.01)
    return False


def _take_keyboard(app: str, el) -> None:
    """Before something on a page or sheet is selected: let the page have the keyboard, as a real click does. Selecting alone
    leaves it with the sidebar's field that was typed in before, and what is typed next goes there."""
    _, appel = _app_el(app)
    at = _get(appel, "AXFocusedUIElement")
    if at is None or _get(at, "AXRole") not in _TEXT_ROLES or _in_cells(at):
        return
    e = el
    for _ in range(6):
        e = _get(e, "AXParent")
        if e is None or _get(e, "AXRole") in ("AXWindow", "AXSheet", "AXApplication"):
            return
        if _settable(e, "AXFocused") and AS.AXUIElementSetAttributeValue(e, "AXFocused", True) == 0:
            time.sleep(0.02)
            now = _get(appel, "AXFocusedUIElement")
            if now is not None and _get(now, "AXRole") not in (*_TEXT_ROLES, "AXWindow"):
                return


def _act(app: str, el, act: str) -> bool:
    """Do this to a control: whether the app took it. macOS also reports an error for some that did work, like a Save where the
    app then asks about replacing a file. Believing it meant one more click with the pointer: on Send, that sends twice."""
    before, began = pulse(app), time.time()
    code = AS.AXUIElementPerformAction(el, act)
    if code in (0, -25206):  # -25206: it can't do that
        return code == 0
    if time.time() - began > 1.0:
        return True  # the app got it, and is still at it
    while time.time() - began < 0.6:
        if _get(el, "AXRole") is None or pulse(app) != before:
            return True
        time.sleep(0.03)
    return False


def click(app: str, id_: str, how: str = "click") -> str:
    """Press a control, or select an item of a list. how="double" opens it, how="right" shows its menu. A plain click never
    opens anything by itself: in Finder that could start a program."""
    el = element(app, id_)
    actions, role = _acts(el), _get(el, "AXRole")
    if how == "click":
        if role in _THINGS and _around(el, ("AXLayoutArea", "AXTable")) is not None:
            _take_keyboard(app, el)
        if role == "AXCell" and "AXPress" in actions and _pick_cell(el):
            return "selected"
        saved = confirming(app, el) if role == "AXButton" else None
        for act in ("AXPress", "AXPick"):
            if act in actions and _act(app, el, act):
                time.sleep(0.05)
                if saved:
                    return saved() or "pressed"
                if role in _THINGS and _get(el, "AXSelected") is False and _settable(el, "AXSelected"):
                    AS.AXUIElementSetAttributeValue(el, "AXSelected", True)  # a table on a page takes the press and ignores it
                    return "selected"
                return "pressed"
        item = _in_list(el)
        if item is not None and AS.AXUIElementSetAttributeValue(item, "AXSelected", True) == 0:
            return "selected"
        if role in ("AXTextField", "AXTextArea", "AXComboBox", "AXSearchField") and \
                AS.AXUIElementSetAttributeValue(el, "AXFocused", True) == 0:
            return "focused"
    elif how == "double":
        if role == "AXCell" and "AXPress" in actions and _act(app, el, "AXPress"):
            return "opened"  # a sheet's cell: into its text
        line = [(el, 0)]
        while line:  # the row, or what in it can be opened
            e, d = line.pop(0)
            if "AXOpen" in _acts(e) and _act(app, e, "AXOpen"):
                return "opened"
            line += [(c, d + 1) for c in (_get(e, "AXChildren") or [])[:8]] if d < 2 else []
    elif "AXShowMenu" in actions and _act(app, el, "AXShowMenu"):
        return "menu shown"
    # No accessibility action: click the middle of it with the pointer.
    f = frame(el)
    if not f:
        raise AXFail(f"[{id_}] can't be pressed and has no position on screen")
    from . import screenctl

    with front(app, "click", give_back=False):
        x, y = f[0] + f[2] / 2, f[1] + f[3] / 2
        p = screenctl.platform()
        p.move(x, y)
        time.sleep(0.05)
        p.move(x, y)  # see screenctl._rest: with the first move some apps only let go of what was under the pointer before
        time.sleep(0.03)
        screenctl._press(p, x, y, "right" if how == "right" else "left", 2 if how == "double" else 1)
        time.sleep(0.15)
    return "clicked"


def file_at(app: str, id_: str) -> str:
    """The file an item in Finder's window stands for, by its [id]. "" when it's something else."""
    try:
        return _file_of(element(app, id_))
    except AXFail:
        return ""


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


def _plain_field(el) -> bool:
    """A field for text that isn't a password."""
    return el is not None and _get(el, "AXRole") in _TEXT_ROLES and not _secure(el)


def at_password(app: str) -> bool:
    """Whether the app's cursor is in a password field."""
    try:
        el = _get(_app_el(app)[1], "AXFocusedUIElement")
    except AXFail:
        return False
    return el is not None and _secure(el)


def _insert(el, text: str, at_end: bool) -> bool:
    """Put text into a text control through Accessibility, without keys or focus: at the cursor, or at the end.
    True when the control's text shows it afterwards."""
    before = _get(el, "AXValue")
    if not isinstance(before, str):
        return False
    if at_end and not _select(el, _units(el, before)):
        return False
    if AS.AXUIElementSetAttributeValue(el, "AXSelectedText", text) != 0:
        return False
    after = _get(el, "AXValue")
    return isinstance(after, str) and text.replace("\r", "") in after and after != before


def _units(el, text: str) -> int:
    """The control's text length as Accessibility counts it (UTF-16 units), so emoji don't throw positions off."""
    n = _get(el, "AXNumberOfCharacters")
    return int(n) if isinstance(n, int) else len(text.encode("utf-16-le")) // 2


def _settable(el, attr: str) -> bool:
    try:
        err, ok = AS.AXUIElementIsAttributeSettable(el, attr, None)
    except Exception:  # noqa: BLE001 - a control without it
        return False
    return not err and bool(ok)


def _param(el, attr: str, arg):
    try:
        err, v = AS.AXUIElementCopyParameterizedAttributeValue(el, attr, arg, None)
    except Exception:  # noqa: BLE001 - a control without it
        return None
    return None if err else _v(v)


def _select(el, start: int, length: int = 0) -> bool:
    """Put the cursor (or a selection) in a text control through Accessibility: works with the app in the background."""
    rng = AS.AXValueCreate(AS.kAXValueCFRangeType, (start, length))
    return AS.AXUIElementSetAttributeValue(el, "AXSelectedTextRange", rng) == 0


def _text_el(app: str):
    """The text control holding the app's cursor (it keeps it while the app is in the background), or None."""
    _, appel = _app_el(app)
    el = _get(appel, "AXFocusedUIElement")
    if el is None or _secure(el) or not isinstance(_get(el, "AXValue"), str):
        return None
    return el if _settable(el, "AXSelectedTextRange") else None


# Keys whose job Argus does itself, so the app can stay behind the one you're using: cursor moves and select-all
# through Accessibility (they also mean the same in every app; in Mac text views End only scrolls), save through
# the app's own scripting. Any other key needs the app in front for a moment.
CURSOR_KEYS = {"cmd+down": "end", "cmd+end": "end", "ctrl+end": "end", "cmd+up": "start", "cmd+home": "start",
               "ctrl+home": "start", "cmd+a": "all", "cmd+right": "line end", "end": "line end",
               "cmd+left": "line start", "home": "line start"}
SAVE_KEYS = {"cmd+s"}
_SAID = {"end": "Moved the cursor to the end of the text", "start": "Moved the cursor to the start of the text",
         "all": "Selected all the text in the field", "line end": "Moved the cursor to the end of the line",
         "line start": "Moved the cursor to the start of the line"}


def _combo(keys: str) -> str:
    from .desktopctl import _combo as norm

    return norm(keys)


def cursor(app: str):
    """The control that has the app's cursor."""
    return _get(_app_el(app)[1], "AXFocusedUIElement")


def _caret(el) -> tuple[float, float] | None:
    """Where the typing goes: the text cursor itself if the control says so, else the start of a big field or the middle of a small one."""
    box = frame(el) if el is not None else None
    if not box or min(box[2:]) <= 0:
        return None
    x, y, w, h = box
    err, at = AS.AXUIElementCopyAttributeValue(el, "AXSelectedTextRange", None)
    if not err and at is not None:
        err, mark = AS.AXUIElementCopyParameterizedAttributeValue(el, "AXBoundsForRange", at, None)
        if not err and type(mark).__name__ == "AXValueRef" and AS.AXValueGetType(mark) == AS.kAXValueCGRectType:
            r = AS.AXValueGetValue(mark, AS.kAXValueCGRectType, None)[1]
            cx, cy = float(r.origin.x + r.size.width), float(r.origin.y + r.size.height / 2)
            if x - 2 <= cx <= x + w + 2 and y - 2 <= cy <= y + h + 2 and r.size.height > 0:
                return cx, cy
    return (x + min(w / 2, 60), y + h / 2) if h < 60 else (x + min(w / 2, 60), y + 30)


def spot(app: str, element_: str = "", menu: str = "") -> tuple[float, float] | None:
    """Where on the screen something is about to happen, so that Argus can show it there: at a control, at a menu's name, or at the app's
    text cursor. None when that can't be told, or the app is behind another one."""
    ra = running(app)
    if ra is None or not is_front(ra):
        return None
    try:
        if menu:
            box = frame(_pick(_menu_children(_get(_app_el(app)[1], "AXMenuBar")), menu, "the menu bar"))
        elif element_:
            box = frame(element(app, element_))
        else:
            return _caret(cursor(app))
    except AXFail:
        return None
    return (box[0] + box[2] / 2, box[1] + box[3] / 2) if box and min(box[2:]) > 0 else None


def may_be_quiet(keys: str) -> bool:
    """Whether this key might be done without the app in front (decided for real when it's pressed)."""
    c = _combo(keys)
    return c in CURSOR_KEYS or c in SAVE_KEYS


def quiet_key(app: str, keys: str) -> str:
    """Do a key's job with the app left where it is: what was done, or "" when the real key is needed."""
    c = _combo(keys)
    if c in SAVE_KEYS:  # scripting is slower than the key: only while you're working in another app
        ra = running(app)
        return save_quietly(app) if ra is not None and busy() and not is_front(ra) else ""
    what = CURSOR_KEYS.get(c)
    el = _text_el(app) if what else None
    if el is None:
        return ""
    text = _get(el, "AXValue")
    n = _units(el, text)
    cur = _get(el, "AXSelectedTextRange")
    idx = cur[0] + (cur[1] if what == "line end" else 0) if isinstance(cur, tuple) else -1
    if what in ("end", "start", "all"):
        ok = _select(el, n if what == "end" else 0, n if what == "all" else 0)
    elif idx >= n and (n == 0 or text.endswith(("\n", "\r"))):  # on the empty line after the last line break
        ok = _select(el, n)
    else:
        line = _param(el, "AXLineForIndex", idx) if idx >= 0 else None
        rng = _param(el, "AXRangeForLine", line) if isinstance(line, int) else None
        if not isinstance(rng, tuple):
            return ""
        at = rng[0]
        if what == "line end":
            at = rng[0] + rng[1]
            last = _param(el, "AXStringForRange", AS.AXValueCreate(AS.kAXValueCFRangeType, (at - 1, 1))) if at else ""
            at -= 1 if last in ("\n", "\r", "\u2028", "\u2029") else 0
        ok = _select(el, at)
    return _SAID[what] if ok else ""


_SAVE_JXA = """function run(argv) {
  var a = Application(argv[0]), wants = argv.slice(1).map(function (w) { return w.normalize("NFC"); });
  var ds = a.documents();
  for (var i = 0; i < ds.length; i++) {
    var p = "";
    try { p = ds[i].path() || ""; } catch (e) {}
    if (!p) { try { var f = ds[i].file(); p = f ? f.toString() : ""; } catch (e) {} }
    if (p && wants.indexOf(p.normalize("NFC")) >= 0) { ds[i].save(); return "saved"; }
  }
  return "none";
}"""


def doc_path(app: str) -> str:
    """The file of the document in the app's main window ("" for a new, unsaved one, or no document)."""
    from urllib.parse import unquote, urlparse

    _, appel = _app_el(app)
    for attr in ("AXMainWindow", "AXFocusedWindow"):
        w = _get(appel, attr)
        url = str(_get(w, "AXDocument") or "") if w is not None else ""
        if url.startswith("file://"):
            return unquote(urlparse(url).path)
    return ""


def window_of(app: str, path: str) -> int | None:
    """Which of the app's windows shows this document (its number, 0 is the front one)."""
    from urllib.parse import unquote, urlparse

    for n, w in enumerate(windows(app, retry=False)):
        url = str(_get(w, "AXDocument") or "")
        if url.startswith("file://") and _same_file(unquote(urlparse(url).path), path):
            return n
    return None


_TYPED: dict[str, float] = {}  # app -> when Argus last changed text in it


def _typed(app: str, how: str) -> str:
    from .desktopctl import _key

    _TYPED[_key(app)] = time.time()
    return how


def _stamp(path: str) -> tuple:
    try:
        s = os.stat(path)
        return s.st_mtime_ns, s.st_size, s.st_ino
    except OSError:
        return ()


def asks(app: str) -> str:
    """What a sheet on the app's window says ("" when there is none): it has to be answered before anything else happens."""
    _, el = _app_el(app)
    sheet = None
    for w in (_get(el, "AXFocusedWindow"), _get(el, "AXMainWindow")):
        if w is None:
            continue
        sheet = w if _get(w, "AXRole") == "AXSheet" else next((c for c in (_get(w, "AXChildren") or [])[:40] if _get(c, "AXRole") == "AXSheet"), None)
        if sheet is not None:
            break
    if sheet is None:
        return ""
    if {_get(sheet, "AXIdentifier"), _norm(_get(sheet, "AXDescription") or "")} & {"save-panel", "save"}:
        return WHERE
    return _message(sheet) or "a question"


WHERE = "under which name and where to save it"


def _message(box) -> str:
    said: list[str] = []

    def walk(e, d: int) -> None:
        for c in (_get(e, "AXChildren") or [])[:30]:
            role = _get(c, "AXRole")
            if role == "AXStaticText":
                said.append(str(_get(c, "AXValue") or ""))
            elif role in ("AXGroup", "AXSplitGroup") and d < 3:
                walk(c, d + 1)

    walk(box, 0)
    return " ".join(" ".join(said).split())[:240]


def alert(app: str) -> str:
    """What a message box of the app says ("" when there is none): a short text with a button or two and nothing to fill in.
    While it's there the app does nothing else."""
    for w in windows(app, retry=False)[:3]:
        if _get(w, "AXSubrole") in ("AXDialog", "AXSystemDialog") and _get(w, "AXMinimizeButton") is None:
            roles = [_get(c, "AXRole") for c in (_get(w, "AXChildren") or [])[:30]]
            if "AXButton" in roles and not {"AXTextField", "AXProgressIndicator", "AXBusyIndicator", "AXTable", "AXOutline", "AXBrowser",
                                            "AXScrollArea"} & set(roles):
                return _message(w)
    return ""


def saving(app: str):
    """Call before saving: a function for afterwards that says "Saved note.txt" once the file on disk has really changed. An
    app can miss the key, ask something first or fail to write, and "saved" would then be a lie. None for a document that
    has no file yet, or an app that doesn't say which file its window shows."""
    from . import desktopctl

    path = doc_path(app)
    if not path:
        return None
    was, name = _stamp(path), os.path.basename(path)

    def changed(seconds: float) -> bool:
        end = time.time() + seconds
        while _stamp(path) in (was, ()):
            if time.time() > end or asks(app):
                return False
            time.sleep(0.02)
        return True

    def check() -> str:
        if changed(1.0):
            return f"Saved {name}"
        if not asks(app):  # the key may have gone unheard: the app's own menu item does the same
            item = next((i["path"] for i in desktopctl.menu_items(app) if i.get("keys") == "cmd+s"), None)
            try:
                if item:
                    with front(app, "save"):
                        _press_menu(app, item, True)
            except AXFail:
                item = None  # greyed out: nothing new to save
            if item and changed(2.0):
                return f"Saved {name}"
        if asks(app):
            raise AXFail(f"{name} has no file of its own yet, so {app} asks {WHERE}" if asks(app) == WHERE else
                         f"{name} isn't saved yet, {app} asks first: “{asks(app)}”")
        if _TYPED.get(desktopctl._key(app), 0) > (was[0] / 1e9 if was else 0) + 0.01:
            raise AXFail(f"{name} isn't saved: its file on disk hasn't changed since the text was typed")
        return f"{name} had nothing new to save"

    return check


def confirming(app: str, el):
    """Call before a Save dialog's own button is pressed (`el`, or whatever has the cursor for return): a function for afterwards
    that says "Saved plan.pdf" once the file is there. An app can take seconds to write it, or ask something first. None when this
    doesn't save anything."""
    from .desktopctl import _key

    box, button = _panel_around(el), _get(el, "AXRole") == "AXButton"
    if box is None or _get(box, "AXIdentifier") != "save-panel":
        return None
    question = _sheet_of(box)  # "already exists. Do you want to replace it?", or the field for a folder
    if question is None and button and _get(el, "AXIdentifier") != "OKButton" or question is not None and not button:
        return None
    name = str(_get(_part(box, "saveAsNameTextField"), "AXValue") or "").replace("/", ":")
    folder, sent, where = _SENT_TO.get(_key(app), ("", None, None))
    known = bool(name) and sent == box and where == _get(_part(box, "where popup"), "AXValue")  # else only its display name is
    path = os.path.join(folder, name) if known else ""
    was, asked = _stamp(path), _message(question) if question is not None else ""

    def check() -> str:
        began = time.time()
        while time.time() - began < 6.0:
            if path and _stamp(path) not in (was, ()):
                size = ()
                while size != _stamp(path) and time.time() - began < 6.0:  # a long one appears before it's complete
                    size = _stamp(path)
                    time.sleep(0.1)
                return f"Saved {name}" if size == _stamp(path) else f"{app} is still writing {name}"
            now = file_dialog(app)
            sheet = _sheet_of(now) if now is not None else _sheet_of(_get(_app_el(app)[1], "AXFocusedWindow"))
            if sheet is not None and not _working(sheet) and (_message(sheet) or asked) != asked:
                raise AXFail(f"{name or 'the file'} isn't saved yet, {app} asks first: “{_message(sheet)}”")
            if now is None and sheet is None and (not path or not os.path.splitext(name)[1] and time.time() - began > 1.0):
                return ""  # done with, as far as can be told: the app adds an ending, or chose the folder itself
            if now is not None and question is not None and sheet is None and time.time() - began > 1.0:
                return ""  # that question was answered with no
            time.sleep(0.03)
        if file_dialog(app) is not None:
            raise AXFail("the dialog is still open: nothing is saved yet")
        raise AXFail(f"{name or 'the file'} isn't there yet. A large one takes a while: wait, then look again")

    return check


def _working(sheet, depth: int = 4) -> bool:
    """Whether it only shows how far the app is, and asks nothing."""
    return any(_get(c, "AXRole") in ("AXProgressIndicator", "AXBusyIndicator") or depth > 0 and _working(c, depth - 1)
               for c in (_get(sheet, "AXChildren") or [])[:30])


_NO_ANSWER: dict[str, float] = {}  # apps macOS didn't answer for, and when


def automation_allowed(bundle_id: str, wait: float = 1.5) -> int:
    """macOS's answer, without asking you, to whether Argus may control this app with Apple Events: 0 yes,
    -1743 you said no, -1744 macOS would ask you first; anything else, it couldn't tell. macOS sometimes never answers
    (an app that doesn't respond, or a question still open on your screen), so this waits only a moment."""
    if time.time() - _NO_ANSWER.get(bundle_id, 0) < 120:
        return -1
    got: list[int] = []
    t = threading.Thread(target=lambda: got.append(_automation_allowed(bundle_id)), daemon=True, name="argus-automation")
    t.start()
    t.join(wait)
    if not got:
        _NO_ANSWER[bundle_id] = time.time()
    return got[0] if got else -1


def _automation_allowed(bundle_id: str) -> int:
    import ctypes

    class AEDesc(ctypes.Structure):
        _fields_ = [("descriptorType", ctypes.c_uint32), ("dataHandle", ctypes.c_void_p)]

    def code(s: str) -> int:
        return int.from_bytes(s.encode("ascii"), "big")

    try:
        cs = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreServices.framework/CoreServices")
        cs.AECreateDesc.argtypes = [ctypes.c_uint32, ctypes.c_char_p, ctypes.c_long, ctypes.POINTER(AEDesc)]
        cs.AEDisposeDesc.argtypes = [ctypes.POINTER(AEDesc)]
        ask = cs.AEDeterminePermissionToAutomateTarget
        ask.argtypes = [ctypes.POINTER(AEDesc), ctypes.c_uint32, ctypes.c_uint32, ctypes.c_bool]
        ask.restype = ctypes.c_int32
    except (OSError, AttributeError):
        return -1
    raw, desc = bundle_id.encode(), AEDesc()
    if cs.AECreateDesc(code("bund"), raw, len(raw), ctypes.byref(desc)) != 0:
        return -1
    try:
        return int(ask(ctypes.byref(desc), code("****"), code("****"), False))
    finally:
        cs.AEDisposeDesc(ctypes.byref(desc))


def save_quietly(app: str) -> str:
    """Save the document in the app's main window through the app's own scripting, so it stays in the background:
    what was done, or "" when that can't be done here (a new document that needs a name and place, an app without
    scripting, or macOS doesn't let Argus control the app; then the real keys or menu are used)."""
    from .desktopctl import may_prompt

    ra, path = running(app), doc_path(app)
    bid = str(ra.bundleIdentifier() or "") if ra is not None else ""
    if not path or not bid:
        return ""
    allowed = automation_allowed(bid)
    if allowed != 0 and not (allowed == -1744 and may_prompt()):  # -1744: macOS asks you once, like any app would
        return ""
    wants = list(dict.fromkeys([path, os.path.realpath(path)]))
    try:
        r = subprocess.run(["osascript", "-l", "JavaScript", "-e", _SAVE_JXA, bid, *wants], capture_output=True,
                           text=True, timeout=10)
    except (subprocess.TimeoutExpired, OSError):
        return ""
    return f"Saved {os.path.basename(path)}" if r.returncode == 0 and r.stdout.strip() == "saved" else ""


# Every Mac app shows the same dialog to save, export, open or import something. Getting to a folder in it takes a shortcut, a second
# sheet that comes and goes, and then the name: for a full path all of that is one step here.
FILE_DIALOGS = {"save-panel", "open-panel"}
_PLACE = re.compile(r"(?:/|~/)[^\n\t]{0,900}\n?")


def _sheet_of(el):
    return next((c for c in (_get(el, "AXChildren") or [])[:60] if _get(c, "AXRole") == "AXSheet"), None)


def file_dialog(app: str):
    """The Save or Open dialog in front in this app, or None."""
    _, el = _app_el(app)
    box = _panel_around(_get(el, "AXFocusedUIElement"))
    if box is not None:
        return box
    for w in (_get(el, "AXFocusedWindow"), _get(el, "AXMainWindow")):
        while w is not None:
            if _get(w, "AXIdentifier") in FILE_DIALOGS:
                return w
            w = _sheet_of(w)
    return None


def _panel_around(el):
    """The Save or Open dialog this control is in, or None."""
    for _ in range(14):
        if el is None or _get(el, "AXRole") == "AXApplication":
            return None
        if _get(el, "AXIdentifier") in FILE_DIALOGS:
            return el
        el = _get(el, "AXParent")
    return None


_SENT_TO: dict[str, tuple] = {}  # the folder an app's Save dialog was sent to, that dialog, and what it calls the folder


def _part(el, ident: str, depth: int = 7):
    """The control with this identifier in a dialog, or None. Its lists of files aren't searched."""
    if _get(el, "AXIdentifier") == ident:
        return el
    if depth == 0 or _get(el, "AXRole") in ("AXOutline", "AXBrowser", "AXList", "AXTable", "AXScrollArea"):
        return None
    return next((f for f in (_part(c, ident, depth - 1) for c in (_get(el, "AXChildren") or [])[:60]) if f is not None), None)


def _until(look, seconds: float):
    """What `look` finds, as soon as it finds something (None when it doesn't in time)."""
    end = time.time() + seconds
    while True:
        found = look()
        if found is not None and found is not False:
            return found
        if time.time() > end:
            return None
        time.sleep(0.02)


def _exists(path: str, folder: bool = False) -> bool:
    """Whether it's there, as far as can be told: a folder that macOS keeps from Argus counts."""
    try:
        os.stat(path)
        return not folder or os.path.isdir(path)
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError:
        return True


def to_place(app: str, text: str) -> str:
    """A full path for the Save or Open dialog in front: goes to its folder and fills in its name. What was done."""
    from . import screenctl
    from .desktopctl import _key

    box = file_dialog(app)
    saving, path = _get(box, "AXIdentifier") == "save-panel", os.path.expanduser(text.strip())
    whole = path.endswith("/") or os.path.isdir(path) and not os.path.splitext(path)[1]  # a folder and no name
    folder, name = (path.rstrip("/") or "/", "") if whole else os.path.split(path)
    if not _exists(folder, folder=True):
        raise AXFail(f"there's no folder {folder}")
    if name and not saving and not _exists(path):
        raise AXFail(f"there's no file {path}")
    place = path if name and not saving else folder.rstrip("/") + "/"
    with front(app, "type", give_back=False):
        plat, own = screenctl.platform(), _sheet_of(box)
        if own is None:
            plat.key("cmd+shift+g")
        goto = own if own is not None else _until(lambda: _sheet_of(box), 2.5)
        field = _until(lambda: _part(goto, "PathTextField"), 1.0) if goto is not None else None
        if field is None or AS.AXUIElementSetAttributeValue(field, "AXValue", place) != 0:
            raise AXFail(f"the dialog's own field for a folder didn't open. Choose {folder} in it by clicking")
        if own is not None and whole and not text.endswith("\n"):
            return _typed(app, "typed")  # that field was opened by hand: return comes by hand, too
        plat.key("return")
        if _until(lambda: _sheet_of(box) is None, 2.5) is None:
            raise AXFail(f"the dialog can't go to {place}")
        if not saving:
            return _typed(app, f"Chose {path}")
        _SENT_TO[_key(app)] = (folder, box, _get(_part(box, "where popup"), "AXValue"))
        if not name:
            return _typed(app, f"Went to {folder}")
        field = _until(lambda: _part(box, "saveAsNameTextField"), 1.0)
        if field is None or AS.AXUIElementSetAttributeValue(field, "AXValue", name) != 0 or _get(field, "AXValue") != name:
            raise AXFail(f"the dialog is at {folder} now, but its field for the name doesn't take \"{name}\"")
    return _typed(app, f"Went to {folder} and filled in the name \"{name}\"")


def type_text(app: str, text: str, id_: str | None = None, replace: bool = False) -> str:
    """Type into a control by id, or wherever the app's cursor is. Prefers Accessibility (works while the app is in
    the background and keeps every character exact); falls back to real keystrokes with the app in front."""
    from . import screenctl

    if id_:
        el = element(app, id_)
    else:
        _, appel = _app_el(app)
        el = _get(appel, "AXFocusedUIElement")
    if _PLACE.fullmatch(text) and (not id_ or _get(el, "AXIdentifier") in ("saveAsNameTextField", "PathTextField")) and file_dialog(app) is not None:
        return to_place(app, text)
    if el is not None and _secure(el):
        raise AXFail("refused: that's a password field")
    cells = _in_cells(el)
    if el is not None and not cells:
        if replace and AS.AXUIElementSetAttributeValue(el, "AXValue", text) == 0 and _get(el, "AXValue") == text:
            return _typed(app, "replaced")
        if not replace and _insert(el, text, at_end=bool(id_) and _get(el, "AXFocused") is not True):
            return _typed(app, "inserted")
    with front(app, "type"):
        if el is not None and id_:
            if cells and _get(el, "AXRole") not in _TEXT_ROLES or AS.AXUIElementSetAttributeValue(el, "AXFocused", True) != 0:
                click(app, id_)
            time.sleep(0.1)
        p = screenctl.platform()
        screenctl.point_again(app, p)
        if focused_is_secure():
            raise AXFail(f"refused: a password field in {app} has the keyboard (Argus never types there)")
        if p.secure_input() and not _plain_field(_get(_app_el(app)[1], "AXFocusedUIElement")):  # it draws its own fields
            raise AXFail(f"refused: a password is being asked for on this Mac, and {app} doesn't say whether that's where its cursor is. "
                         "Try again once that's done")
        if cells:
            _type_cells(p, text, _cell_of(_get(_app_el(app)[1], "AXFocusedUIElement")))
            return _typed(app, "typed")
        if replace:
            p.key("cmd+a")
            time.sleep(0.05)
        before = _get(el, "AXValue") if el is not None else None
        if "\n" in text or len(text) > 80:
            if str(_get(el, "AXRole") if el is not None else "") not in _TEXT_ROLES:  # it draws its own window
                try:
                    screenctl.type_lines(p, text, app)
                except (screenctl.Stopped, screenctl.Disturbed):
                    raise
                except screenctl.DesktopError as e:
                    raise AXFail(str(e)) from None
                return _typed(app, "typed")
            how = paste(text)  # an editor that doesn't take text directly: whole, without its own indentation and suggestions
            if not isinstance(before, str) or _get(el, "AXValue") != before:
                return _typed(app, how)
        p.type_text(text)

        def arrived(seconds: float) -> bool:
            end = time.time() + seconds
            while _get(el, "AXValue") == before:
                if time.time() > end:
                    return False
                time.sleep(0.01)
            time.sleep(0.02)
            return True

        if not isinstance(before, str):
            time.sleep(0.1)
            if len(text.strip()) > 3:  # a formula, a canvas: an app may make something else of the keys
                return _typed(app, f"Typed \"{' '.join(text.split())[:40]}\" ({app} doesn't say what it made of it: see shows it)")
        elif not arrived(0.3):
            # The keys went nowhere (macOS can leave the keyboard with another window): try System Events, then say
            # so rather than report typing that didn't happen.
            if not _keystroke(text) or not arrived(0.4):
                raise AXFail(f"the typing didn't reach {app} (macOS kept the keyboard elsewhere). Click {app}'s "
                             "window once, then ask again")
    return _typed(app, "typed")


def _type_cells(p, text: str, start: tuple | None = None) -> None:
    """Into a sheet from the selected cell on: a tab goes to the next cell, a new line to the next row, below the first cell.
    (Return alone would go to the sheet's first column in some apps.)"""
    from . import screenctl

    for n, line in enumerate(text.replace("\r\n", "\n").split("\n")):
        if n:
            p.key("return")
            below = _cell_in(start[0], start[1] + n, start[2]) if start else None
            if below is not None:
                time.sleep(0.03)
                _pick_cell(below)
        for k, cell in enumerate(line.split("\t")):
            screenctl.check()
            if k:
                p.key("tab")
            for i in range(0, len(cell), 60):
                p.type_text(cell[i:i + 60])
    if re.search(r"[\t\n].*[^\n]$", text, re.S):  # the last one of several cells: done, as the others are
        p.key("return")


_TEXT_ROLES = ("AXTextArea", "AXTextField", "AXSearchField", "AXComboBox")


def paste(text: str, board=None) -> str:
    """Put a longer text into the app in front through the clipboard: whole, at once and exactly, where typing would garble it
    (editors that indent and complete by themselves). What you had copied is put back, unless macOS would ask you before
    letting Argus read it: then the clipboard keeps the new text."""
    from AppKit import NSPasteboard, NSPasteboardItem

    from . import screenctl

    pb = board or NSPasteboard.generalPasteboard()
    free = board is not None or not pb.respondsToSelector_("accessBehavior") or int(pb.accessBehavior()) == 2
    kept = [[(t, i.dataForType_(t)) for t in i.types()] for i in pb.pasteboardItems() or []] if free else None
    item = NSPasteboardItem.alloc().init()
    item.setString_forType_(text, "public.utf8-plain-text")
    item.setString_forType_("", "org.nspasteboard.TransientType")  # clipboard managers leave it out of their history
    pb.clearContents()
    pb.writeObjects_([item])
    screenctl.platform().key("cmd+v")
    time.sleep(0.4)  # the app fetches the text when it handles the key
    if kept is None:
        return "pasted (the clipboard now has this text)"
    back = []
    for types in kept:
        new = NSPasteboardItem.alloc().init()
        for t, data in types:
            if data is not None:
                new.setData_forType_(data, t)
        back.append(new)
    pb.clearContents()
    if back:
        pb.writeObjects_(back)
    return "pasted"


def _keystroke(text: str) -> bool:
    import subprocess

    if locked():
        return False
    try:
        r = subprocess.run(["osascript", "-e", "on run argv", "-e",
                            'tell application "System Events" to keystroke (item 1 of argv)', "-e", "end run", text],
                           capture_output=True, timeout=10)
    except (subprocess.TimeoutExpired, OSError):
        return False
    return r.returncode == 0


def key(app: str, combo: str) -> str:
    """Keys go to the app in front, so the app comes forward for them (once you pause typing) and, if you were
    working in another app, goes back behind it right after. Cursor moves, select-all and save are done without
    that (see quiet_key): what was done then, or "" after a real key press."""
    from . import screenctl

    if not running(app):
        raise AXFail(f"{app} isn't running. Open it with desktop_open first.")
    check = saving(app) if _combo(combo) in SAVE_KEYS else None
    how = quiet_key(app, combo)
    if how:
        return check() if check else how
    try:
        with front(app, "press keys"):
            screenctl.platform().key(combo)
            if check:
                return check()
            time.sleep(0.1)
    except AXFail as e:
        if "kept another app in front" in str(e):
            raise AXFail(str(e).rstrip(".") + " (menus, clicks and typing into fields work without that).") from None
        raise
    return ""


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


_BROUGHT = {"at": 0.0}  # an app that just got the keyboard brings its menus up to date half a second to a second later


def _press_menu(app: str, path: list[str], in_front: bool) -> None:
    _, el = _app_el(app)
    bar = _get(el, "AXMenuBar")
    if bar is None and starting(app):
        wait_for_window(app, 0.3)
        bar = _get(el, "AXMenuBar")
    if bar is None:
        raise AXFail(f"{app} is still starting: it has no menus yet. Wait 10 seconds, then try again" if starting(app) else f"{app} has no menu bar")
    end = max(time.time() + 0.7, min(_BROUGHT["at"], time.time()) + 1.6)
    while True:
        node, where = bar, "the menu bar"
        for part in path:
            node = _pick(_menu_children(node), part, where)
            where = f"the {part} menu"
        if _get(node, "AXEnabled") is not False or time.time() > end:
            break
        time.sleep(0.05)  # apps bring their menus up to date a moment after something was selected
    if _get(node, "AXEnabled") is False:
        if not in_front:
            raise AXFail(f"{' > '.join(path)} isn't available while {app} is in the background, and macOS kept "
                         f"another app in front. Click {app}'s window once, then ask again.")
        first = asks(app)
        raise AXFail(f"{' > '.join(path)} is greyed out in {app} right now "
                     + (f"(a dialog is open and has to be answered first: {first})" if first else "(select something it applies to first)"))
    if not _act(app, node, "AXPress"):
        raise AXFail(f"{app} didn't respond to {' > '.join(path)}")


def _saves(app: str, path: list[str]) -> bool:
    """Whether this menu item is Save, in whatever language: the one with cmd+S next to it."""
    from . import desktopctl

    want = [_norm(p) for p in path]
    return want == ["file", "save"] or any(i.get("keys") == "cmd+s" and [_norm(p) for p in i["path"]] == want
                                           for i in desktopctl.menu_items(app))


def menu(app: str, path: list[str]) -> str:
    """Press a menu item. What was done, when that says more than the item itself ("Saved note.txt"), or ""."""
    _app_el(app)
    check = saving(app) if _saves(app, path) else None
    if check:
        how = quiet_key(app, "cmd+s")
        if how:
            return check()
    dialog = path[-1].rstrip().endswith(("…", "..."))  # it opens a dialog you'll answer: keep the app in front for it
    with front(app, "use the menus", give_back=not dialog, required=False) as in_front:
        _press_menu(app, path, in_front)
        if check:
            return check()
        time.sleep(0.05)
    return ""


# --------------------------------------------------------------------------- selecting things by what they say

_LISTS = ("AXOutline", "AXTable", "AXList", "AXGrid", "AXBrowser")


def _says(el, depth: int = 3, limit: int = 8) -> list[str]:
    """The texts on an item of a list: its own name and what is written in it."""
    out: list[str] = []
    if el is None:
        return out

    def walk(e, d: int) -> None:
        if len(out) >= limit:
            return
        for a in ("AXTitle", "AXValue", "AXDescription", "AXFilename"):
            v = _get(e, a)
            if isinstance(v, str) and v.strip():
                out.append(" ".join(v.split()))
        if d < depth:
            for c in (_get(e, "AXChildren") or [])[:12]:
                walk(c, d + 1)

    walk(el, 0)
    return out


def _like(want: str):
    """A test for a name as you'd write it: "*" stands for anything, big and small letters are the same."""
    return re.compile(".*".join(re.escape(p) for p in " ".join(want.casefold().split()).split("*")) + r"\Z", re.S).match


def _lists(app: str) -> list[tuple]:
    """The lists in the app's window whose items can be selected, the biggest first: (list, attribute, its items)."""
    found = []

    def walk(e, d: int) -> None:
        if d > 11:
            return
        if _get(e, "AXRole") in _LISTS:
            how = next((a for a in ("AXSelectedRows", "AXSelectedChildren") if _settable(e, a)), None)
            if how:
                kids = list(_get(e, "AXRows") or [] if how == "AXSelectedRows" else _get(e, "AXChildren") or [])
                if how == "AXSelectedChildren":  # a grid can keep its items in sections
                    kids = [x for k in kids for x in ((_get(k, "AXChildren") or []) if _get(k, "AXRole") in ("AXList", "AXGroup")
                                                      and _get(k, "AXSubrole") == "AXSectionList" else [k])]
                f = frame(e) or (0, 0, 0, 0)
                found.append((f[2] * f[3], e, how, kids[:3000]))
                return
        for c in (_get(e, "AXChildren") or [])[:200]:
            walk(c, d + 1)

    walk(window(app), 0)
    return [(e, how, kids) for _, e, how, kids in sorted(found, key=lambda x: -x[0])]


def page(app: str, quick: bool = False) -> str | None:
    """The address of the web page in the app's window ("about:" when it doesn't say). None: it shows none. Only looks. quick: only in apps
    that are built like a browser, without going through the window of any other."""
    ra, _ = _app_el(app)
    built = _is_web_app(ra)
    if quick and not built:
        return None
    line, seen, end = [window(app)], 0, time.time() + 0.4
    while line and seen < 500 and time.time() < end:
        e = line.pop(0)
        seen += 1
        if _get(e, "AXRole") == "AXWebArea":
            u = _get(e, "AXURL")
            return str(u.absoluteString() if hasattr(u, "absoluteString") else u or "") or "about:"
        line += list(_get(e, "AXChildren") or [])[:60]
    return "about:" if built else None


_XATTR = None


def _mark(path: str, name: str) -> bytes:
    """One of the marks macOS puts on a file (an extended attribute), or b""."""
    global _XATTR
    import ctypes

    if _XATTR is None:
        _XATTR = ctypes.CDLL(None, use_errno=True).getxattr
        _XATTR.restype = ctypes.c_ssize_t
        _XATTR.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32, ctypes.c_int]
    buf = ctypes.create_string_buffer(4096)
    n = _XATTR(os.fsencode(path), name.encode(), buf, len(buf), 0, 0)
    return buf.raw[:n] if n > 0 else b""


def came_from_elsewhere(app: str) -> bool:
    """Whether the document in the app's window was downloaded or sent to you."""
    from Foundation import NSURL

    url = NSURL.URLWithString_(str(_get(window(app), "AXDocument") or ""))
    path = str(url.path() or "") if url is not None and url.isFileURL() else ""
    return bool(path) and from_elsewhere(path)


def from_elsewhere(path: str) -> bool:
    """Whether this file was downloaded or sent to you: browsers, mail and AirDrop note where a file is from. macOS' own mark alone
    doesn't say so: apps that run in a sandbox, like TextEdit, put one on whatever they save."""
    from . import desktopctl

    if _mark(path, "com.apple.metadata:kMDItemWhereFroms"):
        return True
    flags, *more = _mark(path, "com.apple.quarantine").decode("utf-8", "replace").split(";")  # 0083;65a1b2c3;Safari;…
    if not flags:
        return False
    by = more[1].replace("\\x20", " ") if len(more) > 1 else ""
    try:
        return bool(int(flags, 16) & 1) or desktopctl.is_one_of(by, desktopctl.BROWSERS + desktopctl.MAIL_APPS + desktopctl.CHAT_APPS)
    except ValueError:
        return True  # 1 is "downloaded", 2 "written in a sandbox" (WebKit's QuarantineSPI.h); this is neither


def _file_of(item) -> str:
    """The path of the file an item in Finder stands for."""
    from Foundation import NSURL

    line = [(item, 0)]
    while line:
        e, d = line.pop(0)
        u = _get(e, "AXURL")
        if u is not None:
            url = NSURL.URLWithString_(str(u.absoluteString() if hasattr(u, "absoluteString") else u))
            real = url.filePathURL() if url is not None else None
            return str(real.path()) if real is not None else ""
        if d < 3:
            line += [(c, d + 1) for c in (_get(e, "AXChildren") or [])[:6]]
    return ""


def selected_files(app: str = "Finder") -> list[str] | None:
    """What is selected in Finder's window, as paths. None when that can't be told."""
    try:
        chosen = [k for box, how, _ in _lists(app) for k in (_get(box, how) or [])[:300]]
    except AXFail:
        return None
    files = [f for f in map(_file_of, chosen) if f]
    return files if files or not chosen else None


def _select_in_text(app: str, words: str) -> bool:
    """Select these words in the text the app's cursor is in, or in the window's largest text."""
    el = _text_el(app)
    if el is None:
        texts = [(x["frame"][2] * x["frame"][3], x["id"]) for x in read(app)["items"] if x["role"] == "AXTextArea" and len(x["frame"]) == 4]
        el = element(app, max(texts)[1]) if texts else None
    text = _get(el, "AXValue") if el is not None else None
    if not isinstance(text, str):
        return False
    n = text.count(words)
    if n > 1:
        raise AXFail(f"“{words[:60]}” is in the text {n} times: give more of the words around the one you mean")
    if not n:
        return False
    at = len(text[:text.index(words)].encode("utf-16-le")) // 2
    AS.AXUIElementSetAttributeValue(el, "AXFocused", True)
    return _select(el, at, len(words.encode("utf-16-le")) // 2)


def select(app: str, names: list[str]) -> str:
    """Select items of a list by what they say (files, messages, layers, rows), or words in a text. In any app that says
    what is in its lists and texts. "invoice-*" takes all that begin like that."""
    names = [n.strip() for n in names if n.strip()]
    if not names:
        raise AXFail("say what to select")
    shown: list[str] = []
    with front(app, "select", give_back=False, required=False):
        lists = _lists(app)
        for exact in (True, False):
            for box, how, kids in lists:
                said = [[x.casefold() for x in _says(k)] for k in kids]
                hits = []
                for want in names:
                    test, bare = _like(want), _like(want.rsplit(".", 1)[0] if "." in want else want)
                    hit = [n for n, texts in enumerate(said) if any(test(t) or not exact and bare(t.rsplit(".", 1)[0]) for t in texts)]
                    if len(hit) > 1 and "*" not in want:
                        hit = [n for n in hit if any(test(t) for t in said[n][:2])][:1] or hit[:1]
                    if not hit:
                        break
                    hits += hit
                else:
                    AS.AXUIElementSetAttributeValue(box, "AXFocused", True)
                    chosen = [kids[n] for n in dict.fromkeys(hits)]
                    if AS.AXUIElementSetAttributeValue(box, how, chosen) != 0:
                        continue
                    time.sleep(0.05)
                    now = len(_get(box, how) or [])
                    if now != len(chosen):
                        raise AXFail(f"{app} selected {now} of {len(chosen)} items")
                    return f"Selected {now} item{'s' if now > 1 else ''}"
                shown += [t[0] for t in (_says(k) for k in kids[:40]) if t] if exact else []
            if len(names) == 1 and _select_in_text(app, names[0]):
                return f"Selected “{names[0][:40]}” in the text"
    raise AXFail(f"not everything of {', '.join(names)[:120]} is in a list or text of {app}'s window" + (
        ". It shows: " + ", ".join(dict.fromkeys(shown))[:600] if shown else ""))


def window_titles(app: str) -> list[str]:
    """The titles of the app's windows ([] if it isn't running or shows none)."""
    try:
        return [str(_get(w, "AXTitle") or "") for w in windows(app, retry=False)]
    except AXFail:
        return []


def _same_file(a: str, b: str) -> bool:
    import unicodedata

    def norm(p: str) -> str:
        return unicodedata.normalize("NFC", os.path.realpath(p))
    return norm(a) == norm(b)


def wait_for_window(app: str, timeout: float = 10.0, file: str = "", before: list[str] | None = None) -> str:
    """After opening: wait until the app has a window, and with `file`, until its front window is that document, so
    steps right after go into it rather than into one that was open before. Its title, or "" if none came up in time.
    `before`: the window titles from just before opening (window_titles). An app that is still starting gets longer (START):
    a big one takes half a minute, and until then it looks as if it had no window and no menus."""
    names = {Path(file).name.lower(), Path(file).stem.lower()} if file else set()
    t0 = time.time()
    end, last, look, slow = t0 + timeout, t0 + max(timeout, START), t0 + 0.6, False
    while True:
        now = time.time()
        if now >= end:
            if now < last and starting(app, START):
                end, slow = min(now + 0.5, last), True
            elif slow:
                end, slow = min(now + 4.0, last), False  # it's ready now: its window takes a moment more
            else:
                break
        _still_wanted()
        said = ""
        try:
            wins = windows(app, retry=False)
            if wins:
                title = str(_get(wins[0], "AXTitle") or "")
                if not file:
                    return title or "untitled"
                path = doc_path(app)
                if path:  # the app says which file its window shows
                    if _same_file(path, file):
                        return title or Path(file).name
                elif title.lower() in names or title not in (before or []) and not alert(app):  # imported (Keynote opening a .pptx)
                    return title or "untitled"
                said = alert(app) if time.time() > look else ""
        except AXFail:
            pass
        if said:
            raise AXFail(f"{app} shows a message instead: “{said}”. Press its button first")
        time.sleep(0.05)
    return ""


# --------------------------------------------------------------------------- what an app offers and where it stands

def keyboard(app: str) -> dict:
    """Where the app's keyboard is and which button Return presses (desktopctl.keyboard). Only looks."""
    _, el = _app_el(app)
    f = _get(el, "AXFocusedUIElement")
    web, up, holders = False, f, []
    for _ in range(60):  # up to the window: is it inside a web page, or in a sheet with its own default button?
        role = _get(up, "AXRole") if up is not None else None
        if role in (None, "AXApplication"):
            break
        web = web or role == "AXWebArea"
        if role in ("AXSheet", "AXWindow", "AXDialog"):
            holders.append(up)
        up = _get(up, "AXParent")
    holders += [w for w in (_get(el, "AXFocusedWindow"),) if w is not None]
    presses = ""
    for h in holders:
        b = _get(h, "AXDefaultButton")
        if b is not None:
            presses = str(_get(b, "AXTitle") or _get(b, "AXDescription") or "")
            break
    name = "" if f is None else str(_get(f, "AXTitle") or _get(f, "AXDescription") or _get(f, "AXPlaceholderValue") or "")
    return {"role": str(_get(f, "AXRole") or "") if f is not None else "", "web": web, "return": presses[:120],
            "subrole": str(_get(f, "AXSubrole") or "") if f is not None else "", "name": name[:120]}


def pulse(app: str) -> list:
    """A few quick facts that change when the app reacts: its windows, the one in front, a sheet on it, what has the
    keyboard (its role comes fourth), and the first texts in the window."""
    _, el = _app_el(app)
    w, f = _get(el, "AXFocusedWindow"), _get(el, "AXFocusedUIElement")
    kids = list(_get(w, "AXChildren") or []) if w is not None else []
    spot = [str(_get(f, a) or "")[:80] for a in ("AXRole", "AXTitle", "AXDescription")] if f is not None else ["", "", ""]
    return [len(_get(el, "AXWindows") or []), str(_get(w, "AXTitle") or "") if w is not None else "",
            sum(_get(c, "AXRole") == "AXSheet" for c in kids[:40]), *spot, str(frame(f) or "") if f is not None else "",
            _glimpse(f), _glimpse(*kids)]


def _glimpse(*start) -> str:
    """The first texts from here on down, cut short: enough to tell that something changed, in a few thousandths of a second."""
    out, line, seen = [], [e for e in start if e is not None][:40], 0
    while line and seen < 60 and len(out) < 25:
        e = line.pop(0)
        seen += 1
        role = str(_get(e, "AXRole") or "")
        if role in ("AXTextArea", "AXWebArea"):  # may be long: its length and where the cursor is
            out.append(f"{_get(e, 'AXNumberOfCharacters')} {_get(e, 'AXSelectedTextRange')}")
        elif role in ("AXStaticText", "AXTextField", "AXCheckBox", "AXRadioButton", "AXPopUpButton", "AXComboBox", "AXCell"):
            out.append(str(_get(e, "AXValue") or "")[:60])
        elif role not in ("AXButton", "AXImage", "AXMenuButton", "AXScrollBar", "AXSheet"):
            line += list(_get(e, "AXChildren") or [])[:30]
    return "|".join(out)


def ready_to_type(now: list) -> bool:
    """Whether a pulse shows a text field or a text with the cursor in it."""
    return len(now) > 3 and now[3] in _TEXT_ROLES


_GLYPHS = {2: "tab", 4: "return", 9: "space", 10: "forwarddelete", 11: "return", 23: "delete", 27: "escape", 98: "pageup",
           100: "left", 101: "right", 102: "home", 104: "up", 105: "end", 106: "down", 107: "pagedown"}


def shortcut(char: str, mods: int, glyph: int = 0) -> str:
    """A menu item's shortcut the way steps write it: "cmd+shift+n". AX counts Command as there unless bit 8 is set."""
    key = _GLYPHS.get(glyph) or {" ": "space", "\r": "return", "\t": "tab", "\x1b": "escape", "\x7f": "delete", "\x08": "delete"}.get(
        char, char.lower())
    if not key or (len(key) == 1 and not key.isprintable()):
        return ""
    names = (("ctrl", mods & 4), ("alt", mods & 2), ("shift", mods & 1), ("cmd", not mods & 8))
    return "+".join([n for n, on in names if on] + [key])


def menus(app: str, limit: int = 600) -> list[dict]:
    """The app's own menus with their shortcuts, read from the app: [{"path": ["File", "Save"], "keys": "cmd+s"}]. The
    menus aren't opened. Whatever its language or version, this is what the app can do."""
    _, el = _app_el(app)
    bar = _get(el, "AXMenuBar")
    out: list[dict] = []

    def walk(node, path, depth):
        for it in _menu_children(node):
            if len(out) >= limit:
                return
            name = str(_get(it, "AXTitle") or "").strip()
            if not name:
                continue
            kids = _get(it, "AXChildren") or []
            if kids and depth < 3:
                out.append({"path": [*path, name], "keys": "", "sub": True})
                walk(it, [*path, name], depth + 1)
                continue
            ch, mods, gl = (_get(it, a) for a in ("AXMenuItemCmdChar", "AXMenuItemCmdModifiers", "AXMenuItemCmdGlyph"))
            keys = shortcut(str(ch or ""), int(mods or 0), int(gl or 0)) if ch or gl else ""
            out.append({"path": [*path, name], "keys": keys, "sub": False})

    if bar is not None:
        for top in _menu_children(bar)[1:]:  # not the Apple menu
            name = str(_get(top, "AXTitle") or "").strip()
            if name:
                walk(top, [name], 1)
    return out


def before_cursor(app: str) -> str | None:
    """The character before the cursor in the text that has the keyboard: "" at its very beginning, None when unknown."""
    _, el = _app_el(app)
    f = _get(el, "AXFocusedUIElement")
    r = _get(f, "AXSelectedTextRange") if f is not None else None
    text = _get(f, "AXValue") if f is not None else None
    if not isinstance(text, str) or not r:
        return None
    at = int(r[0])  # counted in UTF-16 units, as AppKit does
    return text.encode("utf-16-le")[2 * (at - 1):2 * at].decode("utf-16-le", "ignore") if at > 0 else ""
