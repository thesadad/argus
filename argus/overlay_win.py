"""The on-screen overlay on Windows: a layered, click-through, capture-proof window drawn with Pillow.

`render()` turns overlay.py's state into a transparent picture (pure, so it is tested on any computer). `Layered`
shows that picture over the whole screen with UpdateLayeredWindow: per-pixel transparency, clicks pass through
(WS_EX_TRANSPARENT), never takes focus (WS_EX_NOACTIVATE), and WDA_EXCLUDEFROMCAPTURE keeps it out of screenshots,
so Argus never sees its own marks.
"""
from __future__ import annotations

import ctypes
import threading
import time

from PIL import Image, ImageDraw, ImageFont

from . import overlay

ACCENT, TEAL, INK, PANEL = (124, 108, 255), (45, 212, 191), (240, 242, 248), (16, 19, 26)


def _font(px: int):
    for name in ("segoeui.ttf", "seguisb.ttf", "arial.ttf", "DejaVuSans.ttf", "Helvetica.ttc"):
        try:
            return ImageFont.truetype(name, px)
        except OSError:
            continue
    return ImageFont.load_default()


def _bubble(d: ImageDraw.ImageDraw, x: float, y: float, text: str, font, size, s: float, center=False) -> None:
    if not text:
        return
    W, H = size
    l, t, r, b = d.textbbox((0, 0), text, font=font)
    w, h = r - l + 24 * s, b - t + 14 * s
    bx = x - w / 2 if center else x
    bx, by = max(8, min(W - w - 8, bx)), max(8, min(H - h - 8, y))
    d.rounded_rectangle((bx, by, bx + w, by + h), radius=h / 2, fill=PANEL + (235,), outline=ACCENT + (180,),
                        width=max(1, int(1.5 * s)))
    d.text((bx + 12 * s - l, by + 7 * s - t), text, font=font, fill=INK + (255,))


def render(state: dict, size: tuple[int, int], scale: float = 1.0) -> Image.Image:
    """overlay.snapshot() -> an RGBA picture of the whole screen (transparent where nothing is drawn)."""
    W, H = size
    s = scale
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    font = _font(max(11, int(15 * s)))
    now = state.get("now") or time.time()
    if state.get("working"):  # a soft glow along the edges
        for i in range(int(10 * s)):
            a = int(110 * (1 - i / (10 * s)))
            d.rectangle((i, i, W - 1 - i, H - 1 - i), outline=ACCENT + (a,))
    for m in state.get("marks", []):
        if m.get("until", now + 1) <= now:
            continue
        x, y, text = m.get("x", 0), m.get("y", 0), m.get("text", "")
        if m["kind"] == "point":
            r = 20 * s
            d.ellipse((x - r, y - r, x + r, y + r), outline=ACCENT + (255,), width=max(2, int(3 * s)))
            d.ellipse((x - 6 * s, y - 6 * s, x + 6 * s, y + 6 * s), fill=ACCENT + (255,))
            _bubble(d, x + 28 * s, y + 8 * s, text, font, (W, H), s)
        elif m["kind"] == "circle":
            r = m.get("r", 40)
            d.ellipse((x - r, y - r, x + r, y + r), outline=TEAL + (255,), width=max(2, int(3 * s)))
            _bubble(d, x, y + r + 8 * s, text, font, (W, H), s, center=True)
        elif m["kind"] == "arrow":
            x2, y2 = m["x2"], m["y2"]
            d.line((x, y, x2, y2), fill=ACCENT + (255,), width=max(3, int(4 * s)))
            import math

            ang, ln = math.atan2(y2 - y, x2 - x), 16 * s
            pts = [(x2, y2), (x2 - ln * math.cos(ang - 0.45), y2 - ln * math.sin(ang - 0.45)),
                   (x2 - ln * math.cos(ang + 0.45), y2 - ln * math.sin(ang + 0.45))]
            d.polygon(pts, fill=ACCENT + (255,))
            _bubble(d, (x + x2) / 2, (y + y2) / 2 + 10 * s, text, font, (W, H), s, center=True)
        elif m["kind"] == "caption":
            _bubble(d, W / 2, 56 * s, text, font, (W, H), s, center=True)
    act = state.get("action")
    if act and act.get("x") is not None:
        r = 16 * s
        d.ellipse((act["x"] - r, act["y"] - r, act["x"] + r, act["y"] + r), outline=TEAL + (255,), width=max(2, int(3 * s)))
        _bubble(d, act["x"] + 24 * s, act["y"] + 10 * s, act.get("caption", ""), font, (W, H), s)
    pill = state.get("note") or (f"Argus is using {state['acting']} · move the mouse or press Esc twice to stop"
                                 if state.get("acting") else "")
    if act and act.get("x") is None and state.get("acting"):
        pill = f"{act.get('caption', '')} · press Esc twice to stop"
    _bubble(d, W / 2, 14 * s, pill, font, (W, H), s, center=True)
    return im


class Layered:
    """The overlay window. start() / stop(); it follows overlay.py's state on its own thread."""

    def __init__(self):
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, daemon=True, name="argus-overlay")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:  # pragma: no cover - Windows only
        from ctypes import wintypes

        u, g, k = ctypes.windll.user32, ctypes.windll.gdi32, ctypes.windll.kernel32
        try:
            u.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))  # per-monitor v2: real pixels, like screenctl
        except Exception:
            pass
        LRESULT = ctypes.c_ssize_t
        WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
        u.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u.DefWindowProcW.restype = LRESULT
        proc = WNDPROC(lambda h, m, w, l: u.DefWindowProcW(h, m, w, l))

        class WNDCLASSEXW(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT), ("style", wintypes.UINT), ("lpfnWndProc", WNDPROC),
                        ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE),
                        ("hIcon", wintypes.HICON), ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                        ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR),
                        ("hIconSm", wintypes.HICON)]

        hinst = k.GetModuleHandleW(None)
        wc = WNDCLASSEXW(ctypes.sizeof(WNDCLASSEXW), 0, proc, 0, 0, hinst, None, None, None, None, "ArgusOverlay", None)
        u.RegisterClassExW(ctypes.byref(wc))
        W, H = u.GetSystemMetrics(0), u.GetSystemMetrics(1)
        ex = 0x80000 | 0x20 | 0x8 | 0x80 | 0x08000000  # LAYERED | TRANSPARENT | TOPMOST | TOOLWINDOW | NOACTIVATE
        u.CreateWindowExW.restype = wintypes.HWND
        hwnd = u.CreateWindowExW(ex, "ArgusOverlay", "Argus overlay", 0x80000000, 0, 0, W, H, None, None, hinst, None)
        if not hwnd:
            return
        u.SetWindowDisplayAffinity(hwnd, 0x11)  # WDA_EXCLUDEFROMCAPTURE
        u.ShowWindow(hwnd, 4)  # SW_SHOWNOACTIVATE
        scale = max(1.0, u.GetDpiForWindow(hwnd) / 96.0) if hasattr(u, "GetDpiForWindow") else 1.0

        class BLEND(ctypes.Structure):
            _fields_ = [("op", ctypes.c_ubyte), ("flags", ctypes.c_ubyte), ("alpha", ctypes.c_ubyte),
                        ("fmt", ctypes.c_ubyte)]

        class BMIH(ctypes.Structure):
            _fields_ = [("biSize", wintypes.DWORD), ("biWidth", ctypes.c_long), ("biHeight", ctypes.c_long),
                        ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                        ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", ctypes.c_long),
                        ("biYPelsPerMeter", ctypes.c_long), ("biClrUsed", wintypes.DWORD),
                        ("biClrImportant", wintypes.DWORD)]

        g.CreateDIBSection.restype = wintypes.HBITMAP
        screen_dc = u.GetDC(None)
        mem_dc = g.CreateCompatibleDC(screen_dc)

        def show(img: Image.Image) -> None:
            bits = ctypes.c_void_p()
            bmi = BMIH(ctypes.sizeof(BMIH), W, -H, 1, 32, 0, 0, 0, 0, 0, 0)
            bmp = g.CreateDIBSection(screen_dc, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
            data = img.convert("RGBa").tobytes("raw", "BGRa")  # premultiplied, as Windows wants
            ctypes.memmove(bits, data, len(data))
            old = g.SelectObject(mem_dc, bmp)
            pt, src, sz = wintypes.POINT(0, 0), wintypes.POINT(0, 0), wintypes.SIZE(W, H)
            u.UpdateLayeredWindow(hwnd, screen_dc, ctypes.byref(pt), ctypes.byref(sz), mem_dc, ctypes.byref(src), 0,
                                  ctypes.byref(BLEND(0, 0, 255, 1)), 2)  # AC_SRC_OVER, AC_SRC_ALPHA, ULW_ALPHA
            g.SelectObject(mem_dc, old)
            g.DeleteObject(bmp)

        since, shown_key = -1, None
        msg = wintypes.MSG()
        while not self._stop.is_set():
            st = overlay.wait(since, 0.1)
            since = st["v"]
            key = (st["v"], tuple(m["until"] > time.time() for m in st["marks"]), bool(st["action"]), bool(st["note"]))
            if key != shown_key:
                shown_key = key
                show(render(st, (W, H), scale))
            while u.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):  # PM_REMOVE
                u.TranslateMessage(ctypes.byref(msg))
                u.DispatchMessageW(ctypes.byref(msg))
        u.DestroyWindow(hwnd)
        g.DeleteDC(mem_dc)
        u.ReleaseDC(None, screen_dc)
