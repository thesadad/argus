"""Reading the text in a picture of a window, on this computer.

Many apps draw their own window (3D, photo, video and sound tools, games, remote desktops) and tell the system nothing
about their buttons. The labels are still there to see. macOS reads them in about a twentieth of a second, and nothing
leaves the computer; on Windows and Linux Argus uses Tesseract if it's installed. So `click "Export"` works in any window,
a model that can't look at pictures still knows what's in it, and a button that says Delete asks first in every app.
"""

from __future__ import annotations

import io
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path

GAP = 0.6  # of the text's height: words further apart than this are separate labels ("File   Edit   View")
_VISION: dict = {}


@dataclass
class Label:
    text: str
    x: float  # left, top, width and height, in the pixels of the picture it was asked for
    y: float
    w: float
    h: float

    @property
    def middle(self) -> tuple[float, float]:
        return self.x + self.w / 2, self.y + self.h / 2


def read(picture, size: tuple[int, int]) -> list[Label]:
    """The labels in a picture (a PIL image), placed in a picture of `size` pixels. [] when none can be read here."""
    try:
        lines = _mac(picture) if sys.platform == "darwin" else _tesseract(picture)
    except Exception:  # noqa: BLE001 - reading along is a help, never a reason to stop
        return []
    fx, fy = size[0] / picture.width, size[1] / picture.height
    out = []
    for words in lines:
        for g in _labels(words):
            x, y = min(w[1] for w in g), min(w[2] for w in g)
            right, low = max(w[1] + w[3] for w in g), max(w[2] + w[4] for w in g)
            out.append(Label(" ".join(w[0] for w in g), x * fx, y * fy, (right - x) * fx, (low - y) * fy))
    return out


def _labels(words: list[tuple]) -> list[list[tuple]]:
    """A line of words, (text, x, y, w, h) each, cut where the gap is wider than a space."""
    out: list[list[tuple]] = []
    for w in sorted(words, key=lambda w: w[1]):
        if out and w[1] - (out[-1][-1][1] + out[-1][-1][3]) <= GAP * max(w[4], out[-1][-1][4]):
            out[-1].append(w)
        else:
            out.append([w])
    return out


def _mac(picture) -> list[list[tuple]]:
    import objc
    import Quartz  # noqa: F401 - so a CGRect comes back as one
    from Foundation import NSData

    if not _VISION:
        objc.loadBundle("Vision", _VISION, bundle_path="/System/Library/Frameworks/Vision.framework")
    buf = io.BytesIO()
    picture.convert("RGB").save(buf, "JPEG", quality=92)
    raw = buf.getvalue()
    ask = _VISION["VNRecognizeTextRequest"].alloc().init()
    ask.setRecognitionLevel_(1)  # the quick way: ready at once and good with labels (the careful one loads for half a minute)
    ask.setUsesLanguageCorrection_(False)
    _VISION["VNImageRequestHandler"].alloc().initWithData_options_(NSData.dataWithBytes_length_(raw, len(raw)), None) \
        .performRequests_error_([ask], None)
    lines = []
    for seen in ask.results() or []:
        best = (seen.topCandidates_(1) or [None])[0]
        if best is None:
            continue
        text, words = str(best.string()), []
        units = lambda s: len(s.encode("utf-16-le")) // 2  # noqa: E731 - as macOS counts characters
        for m in re.finditer(r"\S+", text):
            got = best.boundingBoxForRange_error_((units(text[:m.start()]), units(m.group())), None)
            got = got[0] if isinstance(got, tuple) else got
            if got is not None:
                b = got.boundingBox()  # 0 to 1, from the bottom left
                words.append((m.group(), b.origin.x * picture.width, (1 - b.origin.y - b.size.height) * picture.height,
                              b.size.width * picture.width, b.size.height * picture.height))
        lines.append(words)
    return lines


def _tesseract(picture) -> list[list[tuple]]:
    exe = shutil.which("tesseract")
    if not exe:
        return []
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "window.png"
        picture.convert("L").save(p)
        tsv = subprocess.run([exe, str(p), "stdout", "--psm", "11", "tsv"], capture_output=True, text=True, timeout=20).stdout
    lines: dict[tuple, list[tuple]] = {}
    for row in tsv.splitlines()[1:]:
        c = row.split("\t")
        if len(c) >= 12 and c[11].strip() and float(c[10]) > 40:
            lines.setdefault(tuple(c[2:5]), []).append((c[11].strip(), *(float(n) for n in c[6:10])))
    return list(lines.values())


def plain(text: str) -> str:
    return re.sub(r"[\s….:]+", " ", str(text or "").lower().replace("...", " ")).strip()


def letters(text: str) -> str:
    """Only letters and digits, in small ones: what survives when text is read from a picture."""
    return re.sub(r"[\W_]+", "", text.lower())


def says(line: str, text: str) -> bool:
    """Whether a line that was read has this text in it, give or take a letter: a cursor next to an "a" makes it a "4"."""
    want = letters(text)
    if not want or want in line:
        return bool(want)
    n = len(want)
    return any(SequenceMatcher(None, want, line[i:i + n], autojunk=False).ratio() >= 0.78 for i in range(max(1, len(line) - n + 1)))


def lines(labels: list[Label]) -> list[str]:
    """What stands side by side in a window, as letters()."""
    rows: list[list[Label]] = []
    for t in sorted(labels, key=lambda t: t.middle[1]):
        if rows and abs(t.middle[1] - rows[-1][0].middle[1]) < 0.5 * t.h:
            rows[-1].append(t)
        else:
            rows.append([t])
    return [letters("".join(t.text for t in sorted(r, key=lambda t: t.x))) for r in rows]


def find(labels: list[Label], want: str) -> list[Label]:
    """The labels that say this: the very words if there are any, else those that start with them, else those that have
    them inside."""
    w = plain(want)
    if not w:
        return []
    for test in (lambda t: t == w, lambda t: t.startswith(w + " "), lambda t: re.search(rf"(?<!\w){re.escape(w)}(?!\w)", t)):
        hit = [x for x in labels if test(plain(x.text))]
        if hit:
            return hit
    return []


_NUMBER = re.compile(r"\d|\b[oO][.,][oO]")  # 0.00 is often read as O.OO


def fields(labels: list[Label], want: str) -> list[tuple[float, float]]:
    """Where to click to type into the field with this label: on the value next to it, or beside the label when the field is empty.
    Only for what looks like a field's label, with a colon behind it ("Name:") or a number next to it ("Width 120"): the title of a
    tab or a button has neither."""
    out = []
    words = r"\W+".join(re.escape(w) for w in plain(want).split())
    for t in find(labels, want):
        m = re.search(rf"(?<!\w){words}(?!\w)\s*(:?)\s*(\S*)", t.text, re.I)
        if not m:
            continue
        end, y = t.x + t.w, t.middle[1]

        def value(text: str) -> bool:
            return bool(_NUMBER.search(text) or m[1] and len(re.findall(r"\w", text)) > 1)
        if re.search(r"\w", m[2]):  # both were read as one piece
            if value(m[2]):
                out.append((t.x + t.w * (m.start(2) + len(m[2]) / 2) / len(t.text), y))
            continue
        row = [o for o in labels if end - 0.3 * t.h < o.x < end + 20 * t.h and abs(o.middle[1] - y) < 0.6 * max(t.h, o.h) and re.search(r"\w", o.text)]
        after = min(row, key=lambda o: o.x, default=None)
        if after and not after.text.rstrip().endswith(":"):
            if value(after.text):
                out.append(after.middle)
        elif m[1] and (not after or after.x - end > 2.5 * t.h):  # an empty field, up to the next label
            out.append((end + min(2.5 * t.h, (after.x - end) / 2 if after else 2.5 * t.h), y))
    return out


def at(labels: list[Label], x: float, y: float) -> str:
    """What it says at a spot. A button is a little larger than the words on it."""
    near = [t for t in labels if t.x - t.h <= x <= t.x + t.w + t.h and t.y - 0.7 * t.h <= y <= t.y + 1.7 * t.h]
    return min(near, key=lambda t: abs(t.middle[1] - y) + max(t.x - x, 0, x - t.x - t.w)).text if near else ""
