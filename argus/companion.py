"""The Argus bar and the on-screen overlay, in the desktop app.

* **The bar** is a small window near the top of the screen that you open from any app with a hotkey (⌘⇧Space on a
  Mac, Ctrl+Alt+Space on Windows; Settings → Desktop apps changes it). It remembers which app you were in, so "Show me how
  to export this" or "Do it" is about that app. It steps aside while Argus moves the pointer, and comes back after.
* **The island** (macOS, island.py, island_mac.py) comes out of the camera notch when you say "Hey Argus" and while Argus works
  in your apps. With "Hey Argus" turned on, closing the main window only hides it: Argus stays and listens until you quit it (⌘Q).
* **The overlay** is a transparent window over the whole screen. Clicks go straight through it, and it is left out
  of screenshots and screen sharing. It draws only what overlay.py says: a frame around the window Argus works in, its
  pointer and the keys it presses, and rings, arrows and a caption when it shows you how something is done.

macOS: all are web pages in native windows (WebKit), the island and the overlay in panels that show over full-screen apps too
(island_mac.py); the hotkey is a Carbon hot key, which needs no permission. Windows: the bar is a WebView2 window; the overlay is a
layered window drawn with Pillow (overlay_win.py); the hotkey is RegisterHotKey. Linux: the bar opens from the
File menu; no overlay or global hotkey yet.
"""
from __future__ import annotations

import ctypes
import json
import os
import sys
import threading

from . import ears, island, overlay, screenctl, voice

BAR_W, BAR_H, BAR_MAX = 680, 84, 600
MAC, WIN = sys.platform == "darwin", sys.platform == "win32"


def _main_thread(fn) -> None:
    """Run fn on the GUI thread (AppKit must only be touched there)."""
    if MAC:
        from PyObjCTools import AppHelper

        AppHelper.callAfter(fn)
    else:
        fn()


class BarApi:
    """What the bar page may call (window.pywebview.api.*). Names starting with _ aren't exposed."""

    def __init__(self, comp: "Companion"):
        self._c = comp

    def hide(self, give_back: bool = True):
        self._c.hide_bar(give_back=bool(give_back))

    def show(self):
        self._c.show_bar()

    def grow(self, height):
        self._c.grow(int(height or BAR_H))

    def step_aside(self, on):
        self._c.step_aside(bool(on))

    def open_main(self, cid=""):
        self._c.open_main(str(cid or ""))

    def info(self):
        return self._c.info()


class Companion:
    def __init__(self, webview, base: str, main):
        self.wv, self.base, self.main = webview, base.rstrip("/"), main
        self.front_app, self.front_pid = "", 0
        self.visible = self.aside = False
        self.height = BAR_H
        self.overlay_win = None  # macOS: island_mac.SheetWindow; Windows: overlay_win.Layered
        self._unbind = None
        self._hwnd = 0
        self.bar = webview.create_window("Argus bar", f"{self.base}/bar{'?t=1' if MAC else ''}", js_api=BarApi(self),
                                         width=BAR_W, height=BAR_H, frameless=True, on_top=True, hidden=True,
                                         resizable=False, transparent=MAC, easy_drag=False,
                                         background_color="#10131a")
        if WIN and overlay.settings()["overlay"]:
            self._make_overlay()
        overlay.HOOKS.append(self.settings_changed)
        self.quitting = False
        if MAC:
            _mac_delegate(self)
            voice.HOOKS.append(self.voice_changed)
            overlay.ASIDE.append(lambda on: island.window("through", on))
            main.events.closing += self._closing
        main.events.closed += self._quit  # the app ends when its main window closes, not when the last one does

    # ------------------------------------------------------------------ windows

    def _make_overlay(self) -> None:
        if MAC:
            from .island_mac import SheetWindow

            self.overlay_win = SheetWindow(f"{self.base}/overlay", overlay.on_screen)
            overlay.DISPLAY[:] = [self.overlay_win.to]
        elif WIN:
            from . import overlay_win

            self.overlay_win = overlay_win.Layered()
            self.overlay_win.start()

    def _mac_bar(self) -> None:
        import AppKit

        w = self.bar.native
        w.setSharingType_(AppKit.NSWindowSharingNone)
        w.setLevel_(AppKit.NSStatusWindowLevel)
        w.setCollectionBehavior_((1 << 0) | (1 << 6) | (1 << 8))
        w.setHidesOnDeactivate_(False)
        w.setHasShadow_(False)  # the page draws its own

    def _win_bar(self) -> None:
        try:
            self._hwnd = self.bar.native.Handle.ToInt64()
            ctypes.windll.user32.SetWindowDisplayAffinity(self._hwnd, 0x11)  # WDA_EXCLUDEFROMCAPTURE
        except Exception:
            pass

    def started(self) -> None:
        """webview.start(func): runs on its own thread once the windows exist."""
        self.bar.events.loaded.wait(20)
        if MAC:
            _main_thread(self._mac_bar)
            if overlay.settings()["overlay"]:
                self._make_overlay()
            self.voice_changed()
        elif WIN:
            self._win_invoke(self._win_bar)
        self.bind()

    def _drop_overlay(self) -> None:
        w, self.overlay_win = self.overlay_win, None
        overlay.DISPLAY.clear()
        if w is not None:
            w.close() if MAC else w.stop()

    def _win_invoke(self, fn) -> None:
        try:
            from System import Action

            self.bar.native.Invoke(Action(fn))
        except Exception:
            fn()

    def _closing(self) -> bool:
        """The main window's red button. While Argus listens for "Hey Argus" the window goes and Argus stays."""
        if self.quitting or not (island.S["on"] or island.S["problem"] and voice.settings()["wake"]):
            return True
        self.main.hide()
        island.goodbye()
        return False

    def voice_changed(self) -> None:
        """"Hey Argus" was turned on or off."""
        self._island(bool(voice.settings()["wake"]) and not ears.supported() or overlay.settings()["overlay"])
        ears.sync()

    def _island(self, on: bool) -> None:
        if on and island.WINDOW is None:
            from .island_mac import IslandWindow

            island.WINDOW = IslandWindow(f"{self.base}/island", self.open_main)
        elif not on and island.WINDOW is not None:
            island.WINDOW.close()
            island.WINDOW = None

    def _quit(self) -> None:
        ears.stop()
        self._island(False)
        try:
            self.bar.destroy()
        except Exception:
            pass
        self._drop_overlay()
        if self._unbind:
            self._unbind()

    # ------------------------------------------------------------------ the bar

    def info(self) -> dict:
        s = overlay.settings()
        return {"front_app": self.front_app, "hotkey": s["hotkey"], "platform": sys.platform,
                "overlay": self.overlay_win is not None}

    def toggle(self) -> None:
        if self.visible and not self.aside:
            self.hide_bar()
            return
        app, pid = _front_app()
        if app and pid != os.getpid():
            self.front_app, self.front_pid = app, pid
        sw, sh = screenctl.platform().screen_size() if (MAC or WIN) else (1280, 800)
        if WIN:  # screen pixels -> the window's own units
            sw, sh = sw / _win_scale(), sh / _win_scale()
        self.bar.move(int((sw - BAR_W) / 2), int(sh * 0.16))
        self.show_bar()
        self.bar.run_js(f"window.barOpened && barOpened({json.dumps(self.info())})")

    def show_bar(self) -> None:
        self.visible, self.aside = True, False
        self.bar.show()

    def hide_bar(self, give_back: bool = True) -> None:
        self.visible = False
        self.bar.hide()
        if give_back and self.front_pid and MAC:  # back to the app you were in
            def back():
                import AppKit

                a = AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(self.front_pid)
                if a:
                    a.activateWithOptions_(0)
            _main_thread(back)

    def grow(self, height: int) -> None:
        h = max(BAR_H, min(BAR_MAX, height))
        if h != self.height:
            self.height = h
            self.bar.resize(BAR_W, h)

    def step_aside(self, on: bool) -> None:
        """Out of the way while Argus moves the pointer (without taking focus back afterwards)."""
        if not self.visible or on == self.aside:
            return
        self.aside = on
        if MAC:
            _main_thread(lambda: self.bar.native.orderOut_(None) if on else self.bar.native.orderFrontRegardless())
        elif WIN and self._hwnd:
            ctypes.windll.user32.ShowWindow(self._hwnd, 0 if on else 4)  # SW_HIDE / SW_SHOWNOACTIVATE

    def open_main(self, cid: str) -> None:
        self.hide_bar(give_back=False)
        self.main.show()
        if cid:
            self.main.run_js(f"window.showView && showView('chat'); window.openConv && openConv({json.dumps(cid)})")

    # ------------------------------------------------------------------ hotkey and settings

    def bind(self) -> None:
        if self._unbind:
            self._unbind()
            self._unbind = None
        try:
            parsed = overlay.parse_hotkey(overlay.settings()["hotkey"])
        except Exception:
            parsed = None
        if not parsed:
            return
        fire = lambda: threading.Thread(target=self.toggle, daemon=True).start()  # noqa: E731
        try:
            if MAC:
                done = threading.Event()

                def reg():
                    self._unbind = _mac_hotkey(*parsed, fire)
                    done.set()
                _main_thread(reg)
                done.wait(5)
            elif WIN:
                self._unbind = _win_hotkey(*parsed, fire)
        except Exception as e:
            print(f"Argus: couldn't set the bar's shortcut ({e})", file=sys.stderr)

    def settings_changed(self) -> None:
        self.bind()
        on = overlay.settings()["overlay"]
        if on and self.overlay_win is None:
            self._make_overlay()
        elif not on:
            self._drop_overlay()
        if MAC:
            self.voice_changed()


def _mac_delegate(comp: Companion) -> None:
    """Tell ⌘Q (quit) from the red button (the window), and bring the window back when you click Argus in the Dock."""
    import objc
    from webview.platforms import cocoa

    class ArgusAppDelegate(cocoa.BrowserView.AppDelegate):
        def applicationShouldTerminate_(self, app):
            comp.quitting = True
            comp.quitting = bool(objc.super(ArgusAppDelegate, self).applicationShouldTerminate_(app))
            return comp.quitting

        def applicationWillTerminate_(self, note):
            from . import updater

            ears.stop()
            updater.install_on_quit()

        def applicationShouldHandleReopen_hasVisibleWindows_(self, app, visible):
            comp.main.show()
            return False

    cocoa.BrowserView.AppDelegate = ArgusAppDelegate


# --------------------------------------------------------------------------- which app you were in

def _front_app() -> tuple[str, int]:
    try:
        if MAC:
            import AppKit

            a = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
            return str(a.localizedName() or ""), int(a.processIdentifier())
        if WIN:
            u, k = ctypes.windll.user32, ctypes.windll.kernel32
            pid = ctypes.c_ulong()
            u.GetWindowThreadProcessId(u.GetForegroundWindow(), ctypes.byref(pid))
            h = k.OpenProcess(0x1000, False, pid.value)
            buf, n = ctypes.create_unicode_buffer(512), ctypes.c_ulong(512)
            name = ""
            if h and k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
                name = os.path.splitext(os.path.basename(buf.value))[0]
            k.CloseHandle(h)
            return name, int(pid.value)
    except Exception:
        pass
    return "", 0


def _win_scale() -> float:
    try:
        return ctypes.windll.user32.GetDpiForSystem() / 96.0
    except Exception:
        return 1.0


# --------------------------------------------------------------------------- global hotkeys

MAC_MODS = {"cmd": 0x100, "shift": 0x200, "alt": 0x800, "ctrl": 0x1000}  # Carbon cmdKey, shiftKey, optionKey, controlKey
WIN_MODS = {"alt": 0x1, "ctrl": 0x2, "shift": 0x4}
_KEEP: list = []  # ctypes callbacks must outlive the registration


def _mac_hotkey(mods: list[str], key: str, fire):
    """A Carbon hot key (what Spotlight-style launchers use): works from any app, needs no permission. Main thread."""
    from ctypes import CFUNCTYPE, POINTER, Structure, byref, c_int32, c_uint32, c_void_p

    carbon = ctypes.CDLL("/System/Library/Frameworks/Carbon.framework/Carbon")

    class EventTypeSpec(Structure):
        _fields_ = [("eventClass", c_uint32), ("eventKind", c_uint32)]

    class EventHotKeyID(Structure):
        _fields_ = [("signature", c_uint32), ("id", c_uint32)]

    Handler = CFUNCTYPE(c_int32, c_void_p, c_void_p, c_void_p)
    carbon.GetApplicationEventTarget.restype = c_void_p
    carbon.InstallEventHandler.argtypes = [c_void_p, Handler, c_uint32, POINTER(EventTypeSpec), c_void_p,
                                           POINTER(c_void_p)]
    carbon.InstallEventHandler.restype = c_int32
    carbon.RegisterEventHotKey.argtypes = [c_uint32, c_uint32, EventHotKeyID, c_void_p, c_uint32, POINTER(c_void_p)]
    carbon.RegisterEventHotKey.restype = c_int32
    carbon.UnregisterEventHotKey.argtypes = [c_void_p]
    carbon.RemoveEventHandler.argtypes = [c_void_p]

    def on_key(_call, _event, _data):
        fire()
        return 0

    cb = Handler(on_key)
    spec = EventTypeSpec(int.from_bytes(b"keyb", "big"), 5)  # kEventClassKeyboard, kEventHotKeyPressed
    target = carbon.GetApplicationEventTarget()
    handler_ref, hotkey_ref = c_void_p(), c_void_p()
    err = carbon.InstallEventHandler(target, cb, 1, byref(spec), None, byref(handler_ref))
    if err:
        raise OSError(f"InstallEventHandler failed ({err})")
    code = screenctl.MAC_CODES.get(key)
    flags = sum(MAC_MODS[m] for m in mods)
    err = carbon.RegisterEventHotKey(code, flags, EventHotKeyID(int.from_bytes(b"ARGS", "big"), 1), target, 0,
                                     byref(hotkey_ref))
    if err:
        carbon.RemoveEventHandler(handler_ref)
        raise OSError(f"macOS refused the shortcut ({err}); another app may use it")
    _KEEP.append(cb)

    def unbind():
        def go():
            carbon.UnregisterEventHotKey(hotkey_ref)
            carbon.RemoveEventHandler(handler_ref)
        _main_thread(go)
    return unbind


def _win_hotkey(mods: list[str], key: str, fire):
    """RegisterHotKey on a thread with its own message loop."""
    from ctypes import wintypes

    u, k = ctypes.windll.user32, ctypes.windll.kernel32
    vk = screenctl.WIN_VK.get(key)
    flags = sum(WIN_MODS[m] for m in mods) | 0x4000  # MOD_NOREPEAT
    state = {"tid": 0, "err": ""}
    ready = threading.Event()

    def loop():
        state["tid"] = k.GetCurrentThreadId()
        if not u.RegisterHotKey(None, 1, flags, vk):
            state["err"] = "Windows refused the shortcut; another app may use it"
            ready.set()
            return
        ready.set()
        msg = wintypes.MSG()
        while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == 0x0312:  # WM_HOTKEY
                fire()
        u.UnregisterHotKey(None, 1)

    threading.Thread(target=loop, daemon=True, name="argus-hotkey").start()
    ready.wait(5)
    if state["err"]:
        raise OSError(state["err"])
    return lambda: u.PostThreadMessageW(state["tid"], 0x0012, 0, 0)  # WM_QUIT


def attach(webview, base: str, main) -> Companion | None:
    """Create the bar (and overlay) next to the main window. None where it can't work."""
    try:
        return Companion(webview, base, main)
    except Exception as e:
        print(f"Argus: the bar and overlay aren't available ({e})", file=sys.stderr)
        return None

