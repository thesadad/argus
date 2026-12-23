"""Argus' two windows over the apps you're in (macOS).

**The island**: Argus' place at the top of the screen, grown out of the camera notch. On a screen without a notch it floats just
below the menu bar. This is only its window; what it shows and when it comes out is in island.py, which shows and hides it. The
window is larger than what you see and always the same size, so the page in it (/island, webapp/static/island.js) can move
smoothly; the page says how big the island is right now, and everything beside it is left to the app below. Clicks go through it
while Argus itself uses the pointer.

**The sheet**: a see-through window over the whole display, for the frame around the window Argus works in, its pointer and the
marks of "Show me" (/overlay, webapp/static/overlay.js). Clicks always go through it.

Both are panels: they never take the keyboard or the front place from the app you're in, and macOS shows them over full-screen
apps too, which it doesn't do for the windows of an ordinary app. They're left out of screenshots and screen sharing.
"""
from __future__ import annotations

import json
import threading

WIDE, TALL = 680, 620  # the panel; the island in it is smaller
GAP = 6                # below the menu bar, on a screen without a notch
_CLASSES: dict = {}


def _on_main(fn, wait: float = 0) -> None:
    """Run fn on the thread that owns the windows; `wait` seconds at most for it to be done."""
    from PyObjCTools import AppHelper

    if threading.current_thread() is threading.main_thread():
        fn()
        return
    done = threading.Event()

    def go():
        try:
            fn()
        finally:
            done.set()
    AppHelper.callAfter(go)
    if wait:
        done.wait(wait)


def _classes() -> dict:
    if not _CLASSES:
        import AppKit
        import WebKit

        class ArgusIslandPanel(AppKit.NSPanel):
            def canBecomeKeyWindow(self):  # what you type stays in the app you're in
                return False

            def canBecomeMainWindow(self):
                return False

            def constrainFrameRect_toScreen_(self, frame, screen):  # right up to the edge, over the menu bar
                return frame

        class ArgusIslandView(WebKit.WKWebView):
            def acceptsFirstMouse_(self, event):  # one click is enough, although the window is never the active one
                return True

        class ArgusIslandGuard(AppKit.NSObject):
            def webViewWebContentProcessDidTerminate_(self, web):
                web.reload()

        _CLASSES.update(panel=ArgusIslandPanel, view=ArgusIslandView, guard=ArgusIslandGuard)
    return _CLASSES


def notch_of(top: float, left, right) -> tuple[float, float]:
    """Width and height of the camera notch, from what macOS says about the free areas beside it (x, width); (0, 0) without one."""
    if top <= 0 or not left or not right or left[1] <= 0 or right[1] <= 0:
        return 0.0, 0.0
    return max(0.0, right[0] - (left[0] + left[1])), top


def from_top(frame, first) -> list[float]:
    """A display's place as [x, y, width, height] counted from the top left corner of the first one, as everything in Argus is;
    macOS counts a window's place from below."""
    (x, y), (w, h) = frame
    return [x, first[0][1] + first[1][1] - (y + h), w, h]


def which(boxes, x: float, y: float) -> int | None:
    """Which of these displays this spot is on."""
    return next((n for n, (bx, by, w, h) in enumerate(boxes) if bx <= x < bx + w and by <= y < by + h), None)


def place_for(screen, free_top: float, notch: tuple[float, float], middle: float | None = None) -> tuple[float, float, float, float]:
    """Where the panel goes: screen is (x, y, w, h) with y from below, as macOS counts; free_top is where the menu bar ends."""
    x, y, w, h = screen
    middle = x + w / 2 if middle is None else middle
    top = y + h if notch[0] else free_top - GAP
    return middle - WIDE / 2, top - TALL, WIDE, TALL


def _panel(url: str, title: str, box, above: int = 0):
    """A see-through panel over every app with one of Argus' pages in it: the panel, the page, and its helper (keep it)."""
    import AppKit
    import WebKit
    from Foundation import NSURL, NSURLRequest

    kind = _classes()
    conf = WebKit.WKWebViewConfiguration.alloc().init()  # the same sign-in as the main window
    if conf.preferences().respondsToSelector_("setInactiveSchedulingPolicy:"):
        conf.preferences().setInactiveSchedulingPolicy_(2)  # it has to hear what goes on while it's hidden
    web = kind["view"].alloc().initWithFrame_configuration_(((0, 0), (box[1][0], box[1][1])), conf)
    web.setValue_forKey_(False, "drawsBackground")
    web.setAutoresizingMask_(AppKit.NSViewWidthSizable | AppKit.NSViewHeightSizable)
    guard = kind["guard"].alloc().init()
    web.setNavigationDelegate_(guard)
    p = kind["panel"].alloc().initWithContentRect_styleMask_backing_defer_(
        box, AppKit.NSWindowStyleMaskBorderless | AppKit.NSWindowStyleMaskNonactivatingPanel, AppKit.NSBackingStoreBuffered, False)
    p.setTitle_(title)
    p.setReleasedWhenClosed_(False)
    p.setHidesOnDeactivate_(False)
    p.setFloatingPanel_(True)
    p.setLevel_(AppKit.NSScreenSaverWindowLevel + above)  # screenctl's "what's under this spot" skips these levels
    p.setSharingType_(AppKit.NSWindowSharingNone)  # left out of screenshots and screen sharing
    p.setCollectionBehavior_((1 << 0) | (1 << 4) | (1 << 6) | (1 << 8))  # all Spaces, stationary, no ⌘`, full screen
    p.setOpaque_(False)
    p.setBackgroundColor_(AppKit.NSColor.clearColor())
    p.setHasShadow_(False)  # the page draws its own
    p.setAnimationBehavior_(AppKit.NSWindowAnimationBehaviorNone)  # … and its own way of coming and going
    p.setIgnoresMouseEvents_(True)
    p.contentView().addSubview_(web)
    web.loadRequest_(NSURLRequest.requestWithURL_(NSURL.URLWithString_(url)))
    return p, web, guard


class SheetWindow:
    """What Argus draws on: one display at a time, the one it works on."""

    def __init__(self, url: str, moved=None):
        self.url, self._moved = url, moved
        self.panel = self.web = self.guard = None
        _on_main(self._make)

    def _make(self) -> None:
        import AppKit

        first = AppKit.NSScreen.screens()[0]  # the one whose top left corner is 0, 0
        self.panel, self.web, self.guard = _panel(self.url, "Argus overlay", first.frame())
        self._cover(first)
        self.panel.orderFrontRegardless()

    def _cover(self, screen) -> None:
        import AppKit

        self.panel.setFrame_display_(screen.frame(), True)
        if self._moved:
            self._moved(from_top(screen.frame(), AppKit.NSScreen.screens()[0].frame()))

    def to(self, x: float, y: float) -> None:
        """Be on the display with this spot. A window shows on one display at most."""
        def go():
            import AppKit

            if self.panel is None:
                return
            screens = list(AppKit.NSScreen.screens())
            n = which([from_top(s.frame(), screens[0].frame()) for s in screens], x, y)
            if n is not None and self.panel.frame() != screens[n].frame():
                self._cover(screens[n])
        _on_main(go)

    def close(self) -> None:
        def go():
            p, self.panel, self.web = self.panel, None, None
            if p is not None:
                p.orderOut_(None)
                p.close()
        _on_main(go)


class IslandWindow:
    def __init__(self, url: str, open_main):
        self.url, self._open_main = url, open_main
        self.panel = self.web = self.guard = self.timer = None
        self.island = (0.0, 0.0)  # how big the island is now
        self.notch = [0.0, 0.0]
        self.shown = self.passing = self.inside = False
        self.at = (0.0, 0.0)
        _on_main(self._make)

    def _make(self) -> None:
        self.panel, self.web, self.guard = _panel(self.url, "Argus island", ((0, 0), (WIDE, TALL)), above=1)  # above the sheet
        self._place()

    def _place(self) -> None:
        import AppKit
        from Foundation import NSMakeRect

        screen = AppKit.NSScreen.mainScreen() or (AppKit.NSScreen.screens() or [None])[0]
        if screen is None:
            return
        f, v, top, left, right = screen.frame(), screen.visibleFrame(), 0.0, None, None
        if screen.respondsToSelector_("safeAreaInsets"):  # macOS 12 and later
            top = float(screen.safeAreaInsets().top)
            left, right = ((a.origin.x, a.size.width) for a in (screen.auxiliaryTopLeftArea(), screen.auxiliaryTopRightArea()))
        w, h = notch_of(top, left, right)
        self.notch = [w, h]
        self.panel.setFrame_display_(NSMakeRect(*place_for(
            (f.origin.x, f.origin.y, f.size.width, f.size.height), v.origin.y + v.size.height, (w, h),
            left[0] + left[1] + w / 2 if w else None)), True)

    # ---- where the pointer is
    def _on_island(self) -> bool:
        import AppKit

        p, f, (w, h) = AppKit.NSEvent.mouseLocation(), self.panel.frame(), self.island
        x, down = p.x - f.origin.x, f.origin.y + f.size.height - p.y
        self.at = (x, down)
        return abs(x - f.size.width / 2) <= w / 2 and -2 <= down <= h

    def _look(self) -> None:
        """Beside the island, clicks belong to the app below. And a page in a window that is never the active one isn't told
        where the pointer is, so it's told here."""
        if self.panel is None:
            return
        was, before = self.inside, self.at
        self.inside = self.shown and self._on_island()
        away = self.passing or not self.inside
        if bool(self.panel.ignoresMouseEvents()) != away:
            self.panel.setIgnoresMouseEvents_(away)
        if self.inside and not self.passing and (self.at != before or not was):
            self._tell(f"pointer({self.at[0]:.0f}, {self.at[1]:.0f})")
        elif was and not self.inside:
            self._tell("pointer(-1, -1)")

    def _watch(self, on: bool) -> None:
        from Foundation import NSRunLoop, NSRunLoopCommonModes, NSTimer

        if self.timer is not None:
            self.timer.invalidate()
            self.timer = None
        if on:
            self.timer = NSTimer.timerWithTimeInterval_repeats_block_(1 / 30, True, lambda _t: self._look())
            NSRunLoop.mainRunLoop().addTimer_forMode_(self.timer, NSRunLoopCommonModes)

    def _tell(self, call: str) -> None:
        if self.web is not None:
            self.web.evaluateJavaScript_completionHandler_(f"window.island && island.{call}", None)

    # ---- for island.py, from any thread
    def show(self) -> None:
        def go():
            if self.panel is None:
                return
            if not self.shown:
                self.shown = True
                self._place()
                self.panel.orderFrontRegardless()  # in front, and the app you're in stays the active one
                self._watch(True)
            self._tell(f"shown({json.dumps(self.notch)})")
        _on_main(go)

    def hide(self) -> None:
        def go():
            self.shown = self.inside = False
            self._watch(False)
            if self.panel is not None:
                self.panel.setIgnoresMouseEvents_(True)
                self.panel.orderOut_(None)
        _on_main(go)

    def size(self, width: float, height: float) -> None:
        """How big the island is now, from the page."""
        self.island = (float(width), float(height))

    def over(self) -> bool:
        """Is the pointer on the island? Then you may be reading it."""
        got = []
        _on_main(lambda: got.append(bool(self.shown and self.panel is not None and self._on_island())), wait=0.5)
        return bool(got and got[0])

    def through(self, on: bool) -> None:
        """Argus uses the pointer now: its clicks go through the island to the app behind it."""
        def go():
            self.passing = bool(on)
            if self.panel is not None and on:
                self.panel.setIgnoresMouseEvents_(True)
        _on_main(go, wait=0.3)

    def open_main(self, conversation: str = "") -> None:
        self._open_main(conversation)

    def close(self) -> None:
        def go():
            self._watch(False)
            p, self.panel, self.web, self.shown = self.panel, None, None, False
            if p is not None:
                p.orderOut_(None)
                p.close()
        _on_main(go)
