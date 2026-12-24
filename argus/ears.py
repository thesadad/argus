""""Hey Argus" (the Mac app, off until you turn it on): say it in any app, and the island at the top of the screen takes your
request, shows and says what Argus is doing, and goes away again.

What happens to the sound: macOS hands it over in slices of a tenth of a second, and they stay in memory. A small detector
notices that somebody speaks; only then the small speech model on this computer checks whether it began with "Hey Argus".
If it didn't, the sound is forgotten a few seconds later. If it did, the best speech model on this computer writes down
what follows. Nothing is stored, and no sound leaves this computer. macOS shows its orange dot while this is on.

It learns how you say it, if you like (Lesson): three times "Hey Argus" and one sentence, and from then on it knows how well your
voice fits. Two numbers and how the models write your "Argus" are kept, never the sound.

Without "Hey Argus" it only understands: your answer when Argus has just asked you something, and "stop" while it works or
speaks. While Argus speaks, its own voice is taken out of what the microphone hears (Echo), so you can always cut in.

What it hears and says is shown by the island (island.py), which sends your request to the same chat as everything else, with
the same rules about what needs your OK.
"""
from __future__ import annotations

import collections
import contextlib
import ctypes
import os
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time

from . import island, voice

RATE, BLOCK = voice.RATE, 512  # the detector takes 32 ms at a time
WAKE = (" Hey Argus", " Hey, Argus", " Hey Argos")  # how the models may spell it
STOP = (" Stop", " Stop.", " Stop!")
LIMIT = 0.1       # "Hey Argus" fits at least this well, for the small model
SURE = 0.05       # … and the large one, which has the last word, doesn't rule it out
LOOKS = (0.8, 1.2, 1.7, 2.3)  # seconds after somebody starts speaking at which it checks
START = 2.4       # seconds of the beginning it looks at
ALONE = 1.15      # shorter than this, with the 0.2 s before it: you said "Hey Argus" and nothing else yet
# The same as in voice.js: how long a pause ends what you're saying.
HINT, DONE, MORE, SHORT, UNSURE = 0.35, 1.2, 3.0, 0.65, 2.5
WAIT = 7.0        # seconds it waits for you to start, after "Hey Argus" or a question
LONGEST = 60.0
_BEGAN = " Hey Argus,"  # what the models are told about how the sound begins
_HEY, _ARGUS = r"(?:hey|hi|ok|okay)\W*", r"(?:a[rl]+g[uoe]s+|august|our guest)\b\W*"  # as it may be written
_AGAIN = re.compile(rf"^\W*(?:{_HEY}{_ARGUS})+", re.I)
_CALLED = re.compile(rf"^\W*(?:{_HEY})?{_ARGUS}(?:{_HEY}{_ARGUS})*", re.I)
_STOPS = re.compile(r"^\W*stop\b|\bstop\W*$", re.I)  # over Argus' own voice, words come out less clearly: "My best stop."
_YES = re.compile(r"^\W*(?:yes|yeah|yep|yup|sure|ok(?:ay)?|go ahead|do it|allow(?: it)?|send it|please do|of course)\b", re.I)
_NO = re.compile(r"^\W*(?:no|nope|don'?t|do not|not now|never ?mind|cancel|wait)\b", re.I)


_cv = threading.Condition()
_ON: dict = {"mic": None, "ear": None, "thread": None, "busy": False, "awake": None, "now": lambda: 0, "lesson": False}
# What it has learned about how you say "Hey Argus" (Lesson): how well it must fit at least, and how the models write it. `close`: the
# small model doesn't get your voice, so the best one listens as well.
_YOURS: dict = {"limit": LIMIT, "sure": SURE, "names": (), "close": False}


def busy(on: bool) -> None:
    """While Argus works, "stop" needs no "Hey Argus"."""
    _ON["busy"] = on
    if _ON["ear"]:
        _ON["ear"].busy = on


def forget() -> None:
    """Nobody is talking to Argus any more."""
    if _ON["ear"]:
        _ON["ear"].forget()


def settled() -> None:
    """The question Argus is asking was answered by a click, in the chat, or by the clock: it needn't be said to its end, and no
    yes or no is waited for any more."""
    with _cv:
        _SAY["next"] = [x for x in _SAY["next"] if not x["question"]]
        asking = bool(_SAY["now"] and _SAY["now"]["question"])
    if asking:
        hush()
    ear = _ON["ear"]
    if ear:
        with ear.lock:
            if ear.question:
                ear.forget()


# --------------------------------------------------------------------------- hearing

class Vad:
    """Does somebody speak in this block? The detector that comes with faster-whisper, one block after the other."""

    def __init__(self):
        import numpy as np
        from faster_whisper.vad import get_vad_model

        self.np, self.run = np, get_vad_model().session.run
        self.h = self.c = np.zeros((1, 1, 128), "float32")
        self.tail = np.zeros(64, "float32")

    def __call__(self, block) -> float:
        p, self.h, self.c = self.run(None, {"input": self.np.concatenate([self.tail, block])[None], "h": self.h, "c": self.c})
        self.tail = block[-64:]
        return float(p.reshape(-1)[0])


def fit(samples, name: str = "base") -> float:
    """How well "Hey Argus" fits the beginning of this sound, from 0 to 1."""
    from faster_whisper.audio import pad_or_trim

    e = voice._engine(name)
    m = e["model"]
    with e["lock"]:
        return voice.begins(m, _wake(), m.encode(pad_or_trim(m.feature_extractor(samples, chunk_length=30), 3000)))


def _wake() -> tuple[str, ...]:
    return (*WAKE, *(f" Hey {n}" for n in _YOURS["names"]))


class Echo:
    """Takes Argus' own voice out of what the microphone hears. Every sample it says is known: `said`, which began to play at
    the listener's sample `at`. How late it arrives, and how the loudspeaker and the room change it, shows in the sound."""

    TAPS, LATE, BACK = 3200, int(1.4 * RATE), 4 * RATE  # 0.2 s of room, arrives within 1.4 s, worked out from the last 4 s
    THERE = 40  # this clearly it must be heard, or there is nothing to take out (headphones)
    OVER = 0.25  # a person is at least this loud, next to Argus' own voice; what's left of that is quieter

    def __init__(self, said, at: int):
        self.said, self.at, self.late, self.sure, self.room, self.loud = said, at, 0, 0.0, None, 0.0

    def over(self) -> int:
        """The sample from which on it can't be heard any more."""
        return self.at + (self.late or RATE // 2) + len(self.said) + RATE // 4

    def cut(self, now: int) -> None:
        """It was silenced at this moment."""
        self.said = self.said[:max(0, now - self.at - self.late + RATE // 20)]

    @staticmethod
    def _crisp(x):  # speech is mostly low notes; what tells words apart is higher
        import numpy as np

        return np.concatenate([x[:1], x[1:] - 0.95 * x[:-1]])

    def clean(self, x, start: int):
        """The sound x, which begins at the listener's sample `start`, without Argus' voice."""
        import numpy as np

        T, said, fft, ifft = self.TAPS, self.said, np.fft.rfft, np.fft.irfft
        a = start - self.at - T - self.LATE  # what was played, from long enough before x on
        r = np.zeros(T + self.LATE + len(x), "float32")
        lo, hi = max(0, a), min(len(said), a + len(r))
        if hi <= lo or not len(x):
            return x
        r[lo - a:hi - a] = said[lo:hi]
        n = 1 << (len(x) + len(r)).bit_length()
        y = self._crisp(x)
        if self.sure < 5 * self.THERE:  # how late it arrives: where the two sounds fit together best
            c = fft(y, n) * np.conj(fft(self._crisp(r), n))
            fits = np.abs(ifft(c / (np.abs(c) ** 0.7 + 1e-9), n)[n - T - self.LATE:n - T])
            top = float(fits.max())
            sure = top / (float(np.median(fits)) + 1e-12)
            if sure > self.sure:
                self.late, self.sure, self.room = max(0, int(np.argmax(fits > 0.6 * top)) - 48), sure, None
        if self.sure < self.THERE:
            return x
        # The room as a filter: the one that explains most of the sound (least squares, by conjugate gradients).
        r = r[self.LATE - self.late:self.LATE - self.late + T + len(x)]
        n = 1 << (len(r) + T).bit_length()
        n = next(k for k in (n * 5 // 8, n * 3 // 4, n) if k >= len(r) + T)
        R = fft(self._crisp(r), n)

        def forth(h):
            return ifft(fft(h, n) * R, n)[T:T + len(x)]

        def back(e):
            return ifft(fft(np.concatenate([np.zeros(T), e]), n) * np.conj(R), n)[:T]
        weak = 1e-3 * float((self._crisp(r) ** 2).sum()) + 1e-6
        h = np.zeros(T) if self.room is None else self.room
        g = back(y - forth(h)) - weak * h
        step, size = g, float(g @ g)
        first = size
        for _ in range(25):
            if size <= 1e-6 * first:
                break
            f = forth(step)
            k = size / (float(f @ f) + weak * float(step @ step))
            h = h + k * step
            g = g - k * (back(f) + weak * step)
            size, was = float(g @ g), size
            step = g + size / was * step
        self.room = h
        echo = ifft(fft(h, n) * fft(r, n), n)[T:T + len(x)].astype("float32")
        level = echo[-2 * RATE:] ** 2
        self.loud = float(level[level > 0.05 * level.max()].mean() ** 0.5) if level.any() else 0.0
        return self._quiet(x - echo, echo)

    @staticmethod
    def _quiet(rest, echo):
        """What the filter leaves over (a loudspeaker isn't perfect) is turned down, note by note, where Argus was loud."""
        import numpy as np

        W, H = 512, 128
        window = np.hanning(W + 1)[:-1].astype("float32")

        def notes(x):
            x = np.concatenate([np.zeros(W, "float32"), x, np.zeros(W, "float32")])
            return np.fft.rfft(np.lib.stride_tricks.sliding_window_view(x, W)[::H] * window)

        def smooth(a, k, axis):
            pad = [(0, 0), (0, 0)]
            pad[axis] = (k // 2, k // 2)
            return np.lib.stride_tricks.sliding_window_view(np.pad(a, pad, "edge"), k, axis=axis).mean(-1)
        E = notes(rest)
        e, y = np.abs(E) ** 2, smooth(np.abs(notes(echo)) ** 2, 5, 0)
        loud = np.where(y > np.quantile(y, 0.6, axis=0), e / (y + 1e-12), np.nan)
        left = np.minimum(np.nanmedian(loud, axis=0), 0.15)  # more than that isn't left over: it's somebody else
        gain = np.clip(1 - 2 * smooth(left[None], 9, 1) * y / (e + 1e-12), 0.05, 1)
        frames = np.fft.irfft(E * np.sqrt(smooth(gain, 3, 1)), W) * window
        out, norm = np.zeros((len(E) + W // H) * H + W), np.zeros((len(E) + W // H) * H + W)
        for i in range(W // H):  # the frames that don't overlap, all at once
            part = frames[i::W // H]
            out[i * H:i * H + part.size] += part.reshape(-1)
            norm[i * H:i * H + part.size] += np.tile(window ** 2, len(part))
        return (out / np.maximum(norm, 1e-3))[W:W + len(rest)].astype("float32")


def judge(samples) -> tuple[float, float]:
    """The same for the best speech model on this computer, and for "stop": from the first word it's sure where the small one
    only guesses. Zeros where there is no better one."""
    from faster_whisper.audio import pad_or_trim

    name = voice.model_now()
    if name in ("tiny", "base") or not voice.on_disk(name):
        return 0.0, 0.0
    e = voice._engine(name)
    m = e["model"]
    with e["lock"]:
        heard = m.encode(pad_or_trim(m.feature_extractor(samples, chunk_length=30), 3000))
        return voice.begins(m, _wake(), heard), voice.begins(m, STOP, heard)


def _aside(fn) -> None:
    threading.Thread(target=fn, daemon=True, name="argus-ears-words").start()


def _wish(text: str, called: bool) -> str:
    """What you want, without "Hey Argus" before it: also when you said it twice."""
    return (_CALLED if called else _AGAIN).sub("", text)


class Listener:
    """Makes sense of the microphone, block by block: "Hey Argus", what you want, "stop", yes or no. All times are counted in
    the sound itself, so it does the same with a recording."""

    def __init__(self, tell=island.event, state=island.put, vad=None, fits=None, hear=None, aside=_aside, judge=judge):
        self.tell, self.state = tell, state
        self.vad, self.fits, self.hear, self.aside = vad or Vad(), fits or fit, hear or voice.hear, aside
        self.judge, self.judging, self.certain = judge, False, False
        self.sound: collections.deque = collections.deque()  # (where it starts, block)
        self.pos = self.last = self.seg = 0
        self.talk = False          # somebody speaks (or did so a moment ago)
        self.looks: list[float] = []
        self.start: int | None = None  # what you're saying to Argus began here; None: nobody is talking to it
        self.called = False        # … with "Hey Argus"
        self.until = 0             # up to here it listens without "Hey Argus"
        self.question = False      # … for the answer to a question
        self.job, self.early, self.words_at = 0, None, 0
        self.wave: collections.deque = collections.deque(maxlen=12)  # how loud the last blocks were, and how many there have been
        self.waves = 0
        self.busy = False          # Argus works for you: "stop" is enough
        self.speaking = False      # Argus speaks
        self.echoes: list[Echo] = []  # … and this is what of it can be heard here
        self.raw, self.todo = None, 0  # the sound with Argus' voice in it, and how much of its end isn't cleaned yet
        self.lock = threading.RLock()

    # ---- the sound
    def cut(self, a: int, b: int | None = None):
        import numpy as np

        got = [(at, x) for at, x in self.sound if at + len(x) > a and (b is None or at < b)]
        if not got:
            return np.zeros(BLOCK, "float32")
        whole = np.concatenate([x for _, x in got])
        return whole[max(0, a - got[0][0]):None if b is None else max(1, b - got[0][0])]

    def since(self, a: int) -> float:
        return (self.pos - a) / RATE

    def listen(self, secs: float = WAIT, question: bool = False) -> None:
        """What you say now is for Argus, without "Hey Argus"."""
        with self.lock:
            self.start, self.early, self.called = None, None, False
            self.until, self.question = self.pos + int(secs * RATE), question
            self.state(phase="listening", words="")
            if self.talk and self.since(self.seg) < 2.5:  # you were quicker than Argus' last word
                self._take(self.seg, False)
            else:
                self.talk = False

    def forget(self) -> None:
        """Nobody is talking to Argus (any more)."""
        with self.lock:
            self.job += 1
            self.start, self.early, self.until, self.called, self.question = None, None, 0, False, False
            self.state(phase="idle", words="")

    def anew(self) -> None:
        """The microphone was off for a while: what comes next has nothing to do with what was said before."""
        with self.lock:
            self.forget()
            self.sound.clear()
            self.echoes.clear()
            self.talk, self.speaking, self.looks, self.raw, self.todo = False, False, [], None, 0

    def says(self, said, at: int) -> None:
        """Argus says this from sample `at` on: take it out of the sound. None: there's no telling what it says."""
        self.speaking = True
        if said is not None and len(said):
            self.echoes.append(Echo(said, at))

    def yours(self) -> bool:
        """You're talking to Argus, or it's your turn."""
        return self.start is not None or self.until > self.pos

    def hushed(self, now: int) -> None:
        self.speaking = False
        for e in list(self.echoes):
            e.cut(now)

    def feed(self, block) -> None:
        import numpy as np

        with self.lock:
            if not self.echoes:
                if not self.speaking:  # speaking, and no telling what: that's only Argus' own voice
                    self._feed(block)
                return
            self.raw = block if self.raw is None else np.concatenate([self.raw[-Echo.BACK:], block])
            self.todo += len(block)
            echo, end = self.echoes[0], self.pos + self.todo
            if end < echo.over() and (self.todo < 8 * BLOCK or end - echo.at < 1.2 * RATE):
                return
            clean = echo.clean(self.raw, end - len(self.raw))[-self.todo:]
            quiet = echo.loud * Echo.OVER
            self.todo = 0
            if end >= echo.over():
                self.echoes.pop(0)
                if not self.echoes:
                    self.raw = None
            for i in range(0, len(clean), BLOCK):
                self._feed(clean[i:i + BLOCK], float((clean[max(0, i - BLOCK):i + 2 * BLOCK] ** 2).mean() ** 0.5) > quiet)

    def _feed(self, block, somebody: bool = True) -> None:
        self.sound.append((self.pos, block))
        self.pos += len(block)
        keep = self.start if self.start is not None else self.pos - 12 * RATE
        while self.sound and self.sound[0][0] + BLOCK < keep:
            self.sound.popleft()
        p = self.vad(block) * somebody
        if p > 0.5 and not self.talk:
            self.talk, self.seg, self.looks = True, max(0, self.pos - BLOCK - 3200), list(LOOKS)
            if self.start is None and self.until > self.pos:  # it's your turn: this is for Argus
                self._take(self.seg, False)
        if p > 0.35:
            self.last = self.pos
        if self.start is not None:
            self._taking(p, block)
        elif self.talk:
            self._waiting()
        if self.talk and self.since(self.last) > 0.6:
            self.talk = False
        if self.until and self.start is None and self.pos >= self.until:
            asked, self.until, self.question = self.question, 0, False
            self.state(phase="idle", words="")
            self.tell("silence", question=asked)

    # ---- nobody has called yet
    def _waiting(self) -> None:
        ended = self.since(self.last) > 0.4
        if self.looks and (self.since(self.seg) >= self.looks[0] or ended):
            while self.looks and (self.since(self.seg) >= self.looks[0] or ended):
                self.looks.pop(0)
            if self.fits(self.cut(self.seg, self.seg + int(START * RATE))) > _YOURS["limit"]:
                self._take(self.seg, True)
                return
        if ended and (self.busy or self.speaking):  # while Argus works or speaks, "stop" is enough
            self.talk = False
            long = self.since(self.seg)
            if long < 3.2:
                text = self.hear(self.cut(self.seg), "base").get("text", "")
                if voice.is_stop(text) or self.speaking and _STOPS.search(text) and len(text.split()) < 5:
                    self.tell("stop")
                    return
            if long < (6 if self.speaking else 1.8) and not self.judging:
                self._judge()
        elif ended and _YOURS["close"]:
            self.talk = False
            if not self.judging:
                self._judge()

    def _judge(self) -> None:
        """Somebody said something, and the small model made nothing of it: over Argus' voice, words come out rough. The best
        model listens again, on the side."""
        self.judging, seg, speaking, sound = True, self.seg, self.speaking, self.cut(self.seg, self.seg + int(START * RATE))
        alone = not (self.busy or speaking)

        def go():
            hey = stop = 0.0
            try:
                hey, stop = self.judge(sound)
            except Exception:  # noqa: BLE001 - then what the small model said counts
                pass
            with self.lock:
                self.judging = False
                if self.start is not None:  # you've said "Hey Argus" meanwhile
                    return
                if stop > (0.15 if speaking else 0.4) and not alone:
                    self.tell("stop")
                elif speaking and hey > 0.03 or _YOURS["close"] and hey > _YOURS["sure"]:
                    self._take(seg, True)
                    self.certain = True
        self.aside(go)

    # ---- somebody is talking to Argus
    def _take(self, start: int, called: bool) -> None:
        self.start, self.called, self.early, self.words_at, self.certain = start, called, None, self.pos, False
        self.job += 1
        self.state(phase="listening", words="")
        if called:
            self.question = False
            self.tell("called")

    def _taking(self, p: float, block) -> None:
        quiet = self.since(self.last)
        if p > 0.5 and self.early is not None:  # you went on
            self.early = None
            self.job += 1
        self.wave.append(round(float((block ** 2).mean() ** 0.5), 4))
        self.waves += 1
        if self.waves % 3 == 0:
            self.state(wave=[self.waves, list(self.wave)])
        if self.pos - self.words_at > 0.5 * RATE and quiet < 0.2:  # the words as you say them, from the small model
            self.words_at = self.pos
            long = self.since(self.start) > 28
            got = self.hear(self.cut(self.pos - 28 * RATE if long else self.start), "base", _BEGAN if self.called and not long else "")
            self.state(words=_wish(got.get("text", ""), self.called))
        if self.called and quiet > 0.6 and (self.last - self.start) / RATE < ALONE:  # it's your turn
            self.talk = False
            self.listen()
            self.tell("ready")
            return
        if quiet > HINT and self.early is None:
            self._write()
        said = self.early if self.early and self.early.get("ready") else None
        if said and said.get("failed"):
            self.talk = False  # or the same words would call it again
            self.forget()
            self.tell("problem", text=said["failed"])
            return
        text = said["text"] if said else ""
        enough = (UNSURE * 2 if not said else 0 if said["stop"] or said["wrong"] else SHORT if said.get("command") or not text and self.called
                  else 0 if not text else MORE if said["open"] else DONE)
        if quiet > enough or self.since(self.start) > LONGEST and said:
            self._finish(said)

    def _write(self) -> None:
        """Turn what was said so far into text, on the side: you may go on speaking meanwhile."""
        self.job += 1
        job, called, certain, sound = self.job, self.called, self.certain, self.cut(self.start)
        mine = self.early = {"ready": False, "text": ""}

        def go():
            try:
                got = self.hear(sound, prefix=_BEGAN if called else "", wanted=lambda: self.job == job)
                text = " ".join(_wish(got["text"], called).split())
                if re.fullmatch(r"\W*(?:you|thank you|thanks|you['’]?re welcome|bye)?\W*", text, re.I):  # what's written for silence
                    text = ""
                text = text[:1].upper() + text[1:]
                mine.update(got, text=text, stop=voice.is_stop(text), open=voice.unfinished(text), ready=True, again=bool(_AGAIN.match(got["text"])),
                            wrong=called and not certain and got.get("begins", 1) < _YOURS["sure"])  # the best model has the last word on "Hey Argus"
            except Exception as e:  # noqa: BLE001 - tell you, and go on listening
                mine.update(ready=True, failed=f"{type(e).__name__}: {str(e)[:200]}")
        self.aside(go)

    def _finish(self, said: dict | None) -> None:
        called, question, until = self.called, self.question, self.until
        text = said["text"] if said else ""
        self.start, self.early, self.talk = None, None, False
        self.job += 1
        if said and said.get("wrong"):  # it only sounded like "Hey Argus"
            self.forget()
            self.tell("nothing")
        elif not text and (called or said and said.get("again")):  # only "Hey Argus": now it's your turn
            self.listen()
            self.tell("ready")
        elif not text:  # a cough, a door: it's still your turn
            if self.pos >= until:
                self.forget()
                self.tell("silence", question=question)
        else:
            self.until, self.question, self.called = 0, False, False
            self.state(phase="idle", words=text)
            if said["stop"] and not question:
                self.tell("stop")
            elif question and (_YES.match(text) or _NO.match(text) or said["stop"]):
                yes = bool(_YES.match(text)) and not said["stop"]
                rest = "" if yes else re.sub(r"^\W+", "", _NO.sub("", text))
                self.tell("answer", yes=yes, text=text, rest=rest if len(rest.split()) > 2 else "", language=said.get("language", ""))
            else:
                self.tell("request", text=text, language=said.get("language", ""), question=question)


# --------------------------------------------------------------------------- learning your voice

class Lesson(Listener):
    """Teach Argus your voice (the set-up, or Settings → Voice): you say "Hey Argus" three times and then a whole sentence, which shows
    whether it understands you. Nothing you say here is a request. The page asks for state() several times a second; when it
    stops asking, the lesson is over (_listen)."""

    NEED, MOST = 3, 8  # so many good ones; after so many tries it makes do with what it has
    FLOOR, SOFT = 0.02, 0.025  # the limits never go below these (measured: below, "Hey August" and the like would call Argus too)
    FAINT = 0.004  # quieter than this, the microphone is too far away or turned down

    def __init__(self, **how):
        super().__init__(tell=lambda *_, **__: None, state=lambda **__: None, **how)
        self.step, self.good, self.tries, self.said, self.asked = "name", [], 0, None, time.time()
        self.thinking, self.level, self.deaf, self.first = False, 0.0, 0, 0
        self.queued: collections.deque = collections.deque()  # what you said and it hasn't looked at yet: (sound, step)
        self.marks = 0  # so the page can tell a new answer from the last one

    def yours(self) -> bool:
        return self.talk

    def says(self, said, at: int) -> None:  # its own voice isn't taken out here: it just doesn't listen while it speaks
        self.speaking = True

    def feed(self, block) -> None:
        with self.lock:
            if self.speaking:
                self.deaf, self.talk = self.pos + int(0.4 * RATE), False
            self.level = max(float((block ** 2).mean() ** 0.5), self.level * 0.8)
            self._feed(block)

    def _feed(self, block, somebody: bool = True) -> None:
        self.sound.append((self.pos, block))
        self.pos += len(block)
        while self.sound and self.sound[0][0] + BLOCK < self.pos - 16 * RATE:
            self.sound.popleft()
        p = self.vad(block)
        if self.pos < self.deaf or self.step == "done":
            self.talk = False
            return
        if p > 0.5 and not self.talk:
            self.talk, self.first = True, max(self.deaf, self.pos - BLOCK - 3200)
        if p > 0.35:
            self.last = self.pos
        if self.talk and (self.since(self.last) > (0.6 if self.step == "name" else 1.0) or self.since(self.first) > 12):
            self.talk = False
            self.queued.append((self.cut(self.first, self.last + RATE // 4), self.step))
            if not self.thinking:
                self.thinking = True
                self.aside(self._think)

    def _think(self) -> None:
        """What you said, one after the other: each takes a second or two, and you may already say the next one."""
        while True:
            with self.lock:
                if not self.queued:
                    self.thinking = False
                    return
                sound, step = self.queued.popleft()
            if step != self.step and len(sound) < 1.8 * RATE:  # one "Hey Argus" more than it needed
                continue
            try:
                (self._name if self.step == "name" else self._sentence)(sound)
            except Exception as e:  # noqa: BLE001 - say so, and go on
                self._mark(False, f"{type(e).__name__}: {str(e)[:160]}")

    def _mark(self, ok: bool, why: str = "", text: str = "") -> None:
        self.marks += 1
        self.said = {"n": self.marks, "ok": ok, "why": why, "text": text}

    def _name(self, sound) -> None:
        import numpy as np

        got = self.hear(sound, prefix=_BEGAN)
        if not got.get("speech", 1):  # a cough, a door
            return
        small, best = self.fits(sound[:int(START * RATE)]), float(got.get("begins", 0))
        wrote = [self.hear(sound, m).get("text", "") for m in ("base", "")]
        names = [n for n in map(_name_in, wrote) if n]
        called = any(_CALLED.match(t) and _HEY_FIRST.match(t) for t in wrote)
        self.tries += 1
        loud = float(np.sqrt(np.mean(np.sort(sound ** 2)[len(sound) // 2:])))
        if len(sound) > 3.2 * RATE:
            self._mark(False, "Only “Hey Argus” for now, please.")
        elif not (called or names or small > self.FLOOR or best > self.SOFT):
            other = next((t for t in reversed(wrote) if t), "")
            self._mark(False, f"I heard “{other.strip(' .!?')}”. Once more: “Hey Argus”." if other else "I didn’t catch that. Once more, a little louder.")
        else:
            self.good.append({"sound": sound, "best": best, "names": names, "loud": loud})
            self._mark(True, "You sound very quiet. Come a bit closer to the Mac, or turn up the input volume in System Settings → Sound."
                       if loud < self.FAINT else "")
            chime()
        if len(self.good) >= self.NEED or self.tries >= self.MOST and self.good:
            self._learn()
            self.step = "sentence"
        elif self.tries >= self.MOST:
            self.tries = 0
            self._mark(False, "I can’t make out “Hey Argus” yet. A quieter room or another microphone may help: System Settings → Sound → Input.")

    def _learn(self) -> None:
        """How the models write your "Argus" (what came up twice, or fits better than the usual), and how well it fits then."""
        names = collections.Counter(n for g in self.good for n in set(g["names"]))
        _YOURS.update(names=tuple(n for n, k in names.most_common(3) if k > 1))
        fits = sorted(self.fits(g["sound"][:int(START * RATE)]) for g in self.good)
        best = sorted(g["best"] for g in self.good)
        # Half as good as the weakest try is still you; a try that failed altogether doesn't count when the others were fine.
        low = fits[1] if len(fits) > 2 and fits[0] < 0.1 * fits[1] else fits[0]
        _YOURS.update(limit=round(min(LIMIT, max(self.FLOOR, low / 2)), 4), sure=round(min(SURE, max(self.SOFT, best[0] / 2)), 4),
                      close=low < self.FLOOR)
        self.good = [{k: v for k, v in g.items() if k != "sound"} for g in self.good]  # the sound is forgotten

    def _sentence(self, sound) -> None:
        got = self.hear(sound, prefix=_BEGAN)
        small, best = self.fits(sound[:int(START * RATE)]), float(got.get("begins", 0))
        text = " ".join(_wish(got.get("text", ""), True).split())
        text = text[:1].upper() + text[1:]
        if not got.get("speech", 1):
            return
        if small <= _YOURS["limit"] and best < _YOURS["sure"]:
            self._mark(False, "Begin with “Hey Argus”, and then what you want.")
        elif not text:
            self._mark(False, "And now “Hey Argus” together with what you want, in one breath.")
        else:
            if small <= _YOURS["limit"]:
                _YOURS.update(limit=round(max(self.FLOOR, small / 2), 4), close=_YOURS["close"] or small < self.FLOOR)
            self._mark(True, "", text)
            self.text = text

    def right(self) -> None:
        """You say it understood you: keep what it learned."""
        if self.step == "sentence":
            self.step = "done"
            voice.teach({**{k: _YOURS[k] for k in ("limit", "sure", "close")}, "names": list(_YOURS["names"]), "at": int(time.time())})

    def show(self) -> dict:
        return {"step": self.step, "good": min(len(self.good), self.NEED), "need": self.NEED, "talking": self.talk, "thinking": self.thinking,
                "level": round(min(1.0, (self.level / 0.06) ** 0.6), 2), "said": self.said}


_HEY_FIRST = re.compile(rf"^\W*{_HEY}", re.I)


def _name_in(text: str) -> str:
    """How your "Argus" was written, if it isn't one of the usual ways: "Hey Arghus." -> "Arghus". "" for something else."""
    from difflib import SequenceMatcher

    m = re.match(r"^\W*(?:hey|hi|hay|ok|okay|he|a)\W+([\w' ]{3,20}?)\W*$", text or "", re.I)
    if not m or re.fullmatch(_ARGUS, m[1] + " ", re.I):
        return ""
    plain = re.sub(r"[^a-z]", "", m[1].lower())
    return m[1].strip() if len(m[1].split()) < 4 and SequenceMatcher(None, "argus", plain).ratio() >= 0.6 else ""


def lesson(what: str = "") -> dict:
    """The lesson, as the page sees it. "start", "right" (that's what I said), "again" (the sentence once more), "end", "forget"
    (back to how it was before the first lesson)."""
    ear = _ON["ear"]
    if what == "start":
        if (cant := supported()):
            raise voice.VoiceError(cant)
        _YOURS.update(limit=LIMIT, sure=SURE, names=(), close=False)
        _ON["lesson"] = True
        hush()
        if voice.settings()["wake"]:
            sync()
            _ears()
        else:
            voice.save_settings({"wake": True})  # which starts listening
        voice.ready()
    elif what in ("end", "forget"):
        if what == "forget":
            voice.teach(None)
        _ON["lesson"] = False
        _learned()
        _ears()
    elif isinstance(ear, Lesson):
        if what == "right":
            ear.right()
            if ear.step == "done":  # from now on it listens for you as usual, and as it learned
                _ON["lesson"] = False
                _learned()
                _ears()
        elif what == "again":
            ear.said = None
    ear = _ON["ear"]
    out = {"on": island.S["on"], "problem": island.S["problem"], "locked": island.S["locked"], "speaking": island.S["speaking"],
           "allowed": allowed(), "taught": voice.settings()["taught"]}
    if isinstance(ear, Lesson):
        ear.asked = time.time()
        out.update(ear.show())
    return out


def _ears() -> None:
    """The right pair of ears for now: the ones for a lesson, or the ones that wait for "Hey Argus"."""
    old = _ON["ear"]
    if old is None or isinstance(old, Lesson) == _ON["lesson"]:
        return
    new = Lesson() if _ON["lesson"] else Listener(tell=_heard)
    new.busy, new.pos, new.speaking = _ON["busy"], old.pos, old.speaking
    new.last = new.seg = old.pos
    old.forget()
    _ON["ear"] = new


def _learned() -> None:
    """Use what was learned about your voice."""
    t = voice.settings()["taught"] or {}
    _YOURS.update(limit=min(LIMIT, max(Lesson.FLOOR, float(t.get("limit", LIMIT)))), sure=min(SURE, max(Lesson.SOFT, float(t.get("sure", SURE)))),
                  names=tuple(str(n)[:24] for n in t.get("names", ())[:3]), close=bool(t.get("close")))


# --------------------------------------------------------------------------- the microphone (macOS)

class _Format(ctypes.Structure):
    _fields_ = [("rate", ctypes.c_double), *((n, ctypes.c_uint32) for n in (
        "id", "flags", "bytes_packet", "frames_packet", "bytes_frame", "channels", "bits", "reserved"))]


class _Buffer(ctypes.Structure):
    _fields_ = [("capacity", ctypes.c_uint32), ("data", ctypes.c_void_p), ("size", ctypes.c_uint32), ("user", ctypes.c_void_p),
                ("packets_capacity", ctypes.c_uint32), ("packets", ctypes.c_void_p), ("packets_count", ctypes.c_uint32)]


class _Address(ctypes.Structure):
    _fields_ = [("selector", ctypes.c_uint32), ("scope", ctypes.c_uint32), ("element", ctypes.c_uint32)]


def _code(four: str) -> int:
    return int.from_bytes(four.encode(), "big")


class Mic:
    """The microphone as 16 kHz mono, through macOS' AudioQueue. take(samples) gets a tenth of a second at a time."""

    def __init__(self, take):
        self.take, self.queue, self.at = take, ctypes.c_void_p(), 0.0
        self.lib = ctypes.CDLL("/System/Library/Frameworks/AudioToolbox.framework/AudioToolbox")
        kind = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(_Buffer), ctypes.c_void_p,
                                ctypes.c_uint32, ctypes.c_void_p)
        self.back = kind(self._got)  # must live as long as the queue
        for name in ("AudioQueueNewInput", "AudioQueueAllocateBuffer", "AudioQueueEnqueueBuffer", "AudioQueueStart", "AudioQueueStop",
                     "AudioQueueDispose", "AudioQueueSetProperty"):
            getattr(self.lib, name).restype = ctypes.c_int32
        self.lib.AudioQueueNewInput.argtypes = [ctypes.POINTER(_Format), kind, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                                ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)]
        self.lib.AudioQueueAllocateBuffer.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.POINTER(_Buffer))]
        self.lib.AudioQueueEnqueueBuffer.argtypes = [ctypes.c_void_p, ctypes.POINTER(_Buffer), ctypes.c_uint32, ctypes.c_void_p]
        self.lib.AudioQueueStart.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        self.lib.AudioQueueStop.argtypes = self.lib.AudioQueueDispose.argtypes = [ctypes.c_void_p, ctypes.c_uint8]
        self.lib.AudioQueueSetProperty.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32]

    def _got(self, _user, q, buf, _time, _n, _packets) -> None:
        import numpy as np

        b = buf.contents
        if b.size:
            self.at = time.time()
            self.take(np.frombuffer(ctypes.string_at(b.data, b.size), np.int16).astype("float32") / 32768)
        if self.queue:
            self.lib.AudioQueueEnqueueBuffer(q, buf, 0, None)

    def start(self) -> None:
        f = _Format(RATE, _code("lpcm"), 0x4 | 0x8, 2, 1, 2, 1, 16, 0)  # whole numbers with a sign, packed
        q = ctypes.c_void_p()
        err = self.lib.AudioQueueNewInput(ctypes.byref(f), self.back, None, None, None, 0, ctypes.byref(q))
        if err:
            raise OSError(f"macOS didn't open the microphone ({err})")
        self.queue, uid = q, _quiet_input()
        if uid:
            self.lib.AudioQueueSetProperty(q, _code("aqcd"), ctypes.byref(uid), ctypes.sizeof(uid))
        for _ in range(4):
            buf = ctypes.POINTER(_Buffer)()
            self.lib.AudioQueueAllocateBuffer(q, BLOCK * 3 * 2, ctypes.byref(buf))
            self.lib.AudioQueueEnqueueBuffer(q, buf, 0, None)
        self.at = time.time()
        err = self.lib.AudioQueueStart(q, None)
        if err:
            self.stop()
            raise OSError(f"macOS didn't start the microphone ({err})")

    def stop(self) -> None:
        q, self.queue = self.queue, ctypes.c_void_p()
        if q:
            self.lib.AudioQueueStop(q, 1)
            self.lib.AudioQueueDispose(q, 1)


def _quiet_input() -> ctypes.c_void_p | None:
    """The Mac's own microphone (its UID) while Bluetooth headphones are the chosen one: listening through those all the time
    would turn your music into a phone call. None: the chosen microphone is fine."""
    try:
        ca = ctypes.CDLL("/System/Library/Frameworks/CoreAudio.framework/CoreAudio")
        ca.AudioObjectGetPropertyData.argtypes = [ctypes.c_uint32, ctypes.POINTER(_Address), ctypes.c_uint32, ctypes.c_void_p,
                                                  ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p]
        ca.AudioObjectGetPropertyDataSize.argtypes = [ctypes.c_uint32, ctypes.POINTER(_Address), ctypes.c_uint32, ctypes.c_void_p,
                                                      ctypes.POINTER(ctypes.c_uint32)]

        def read(thing: int, what: str, into, scope: str = "glob"):
            size = ctypes.c_uint32(ctypes.sizeof(into))
            a = _Address(_code(what), _code(scope), 0)
            return None if ca.AudioObjectGetPropertyData(thing, ctypes.byref(a), 0, None, ctypes.byref(size), ctypes.byref(into)) else into

        chosen = read(1, "dIn ", ctypes.c_uint32())
        kind = read(chosen.value, "tran", ctypes.c_uint32()) if chosen else None
        if not kind or kind.value not in (_code("blue"), _code("blea")):
            return None
        size, a = ctypes.c_uint32(), _Address(_code("dev#"), _code("glob"), 0)
        ca.AudioObjectGetPropertyDataSize(1, ctypes.byref(a), 0, None, ctypes.byref(size))
        for dev in read(1, "dev#", (ctypes.c_uint32 * (size.value // 4))()) or ():
            own, n, streams = read(dev, "tran", ctypes.c_uint32()), ctypes.c_uint32(), _Address(_code("stm#"), _code("inpt"), 0)
            ca.AudioObjectGetPropertyDataSize(dev, ctypes.byref(streams), 0, None, ctypes.byref(n))
            if own and own.value == _code("bltn") and n.value:
                return read(dev, "uid ", ctypes.c_void_p())
    except Exception:  # noqa: BLE001 - then the chosen one
        pass
    return None


def allowed() -> str:
    """What macOS says about the microphone: "yes", "no" or "ask" (it will ask you the first time)."""
    if sys.platform != "darwin":
        return "yes"
    try:
        import objc
        from Foundation import NSBundle

        NSBundle.bundleWithPath_("/System/Library/Frameworks/AVFoundation.framework").load()
        said = objc.lookUpClass("AVCaptureDevice").authorizationStatusForMediaType_("soun")
        return {3: "yes", 0: "ask"}.get(int(said), "no")
    except Exception:  # noqa: BLE001 - can't tell: starting it will show
        return "ask"


def ask() -> bool | None:
    """Have macOS ask whether Argus may use the microphone, and wait for your answer."""
    from .desktopctl import may_prompt

    if allowed() != "ask" or not may_prompt():
        return {"yes": True, "no": False}.get(allowed())
    import objc

    objc.registerMetaDataForSelector(b"AVCaptureDevice", b"requestAccessForMediaType:completionHandler:", {"arguments": {3: {"callable": {
        "retval": {"type": b"v"}, "arguments": {0: {"type": b"^v"}, 1: {"type": b"Z"}}}}}})
    done = threading.Event()
    objc.lookUpClass("AVCaptureDevice").requestAccessForMediaType_completionHandler_("soun", lambda yes: done.set())
    done.wait(120)
    return {"yes": True, "no": False}.get(allowed())


# --------------------------------------------------------------------------- on and off

def _heard(what: str, **more) -> None:
    """What the listener noticed, on its way to the island."""
    if what in ("called", "stop"):  # whatever Argus is saying: you come first
        hush()
    if what == "called":  # the best model gets ready while you speak, and the island comes out at once
        from .companion import _front_app

        voice.ready()
        name, pid = _front_app()
        island.put(app="" if pid == os.getpid() else name)
        island.window("show")
    elif what == "ready":
        chime()
    island.event(what, **({"app": island.S["app"]} if what == "request" else {}), **more)


NOT_ALLOWED = "macOS doesn't let Argus use the microphone. Turn Argus on in System Settings → Privacy & Security → Microphone."


def supported() -> str:
    """Why "Hey Argus" can't work here, or ""."""
    from .webapp import server

    if sys.platform != "darwin":
        return "“Hey Argus” works in the Mac app only, for now."
    if not server.STATE.get("desktop"):
        return "“Hey Argus” works in the Argus app, not in a browser."
    return voice.local_missing()


def on() -> bool:
    return _ON["ear"] is not None


def sync() -> None:
    """Listen or stop listening, as the settings say. Called at the start and after every change."""
    want = bool(voice.settings()["wake"]) and not supported()
    if want and not _ON["thread"]:
        _ON["thread"] = threading.Thread(target=_listen, daemon=True, name="argus-ears")
        _ON["thread"].start()
    elif not want and _ON["thread"]:
        stop()


def stop() -> None:
    """The microphone is off when this returns."""
    _ON["thread"] = None
    mic, _ON["mic"], _ON["ear"] = _ON["mic"], None, None
    if mic:
        mic.stop()
    hush()
    token, _ON["awake"] = _ON["awake"], None
    if token is not None:
        from Foundation import NSProcessInfo

        NSProcessInfo.processInfo().endActivity_(token)
    voice.PINNED.discard("base")
    island.put(on=False, phase="idle", words="", problem="", locked=False)


def _awake():
    """Keep macOS from putting the app to sleep while it listens in the background; the Mac itself may sleep."""
    try:
        from Foundation import NSProcessInfo

        return NSProcessInfo.processInfo().beginActivityWithOptions_reason_(0x00EFFFFF, "Listening for “Hey Argus”")
    except Exception:  # noqa: BLE001 - it listens anyway
        return None


def _locked() -> bool:
    """While the screen is locked, whoever is in the room may not be you: Argus hears nothing then, and says nothing."""
    if sys.platform != "darwin":
        return False
    from . import macax

    return macax.locked()


def _again(mic) -> None:
    """Start the microphone anew."""
    mic.stop()
    mic.start()
    if _ON["thread"] is not threading.current_thread():  # switched off in this very moment
        mic.stop()


def _pause(mic, ear, blocks: queue.Queue) -> None:
    """The microphone is off until you unlock the screen. What Argus would have said meanwhile stays on the island for you."""
    me = threading.current_thread()
    mic.stop()
    hush()
    if ear.yours():
        island.event("silence", question=False)
    ear.anew()
    island.put(locked=True)
    while _ON["thread"] is me and _locked():
        time.sleep(0.5)
    while not blocks.empty():
        blocks.get_nowait()
    island.put(locked=False)
    if _ON["thread"] is me:
        with contextlib.suppress(OSError):  # then _listen tries again in a moment
            _again(mic)


def _listen() -> None:
    me = threading.current_thread()
    _ON["awake"] = _awake()
    blocks: queue.Queue = queue.Queue(maxsize=600)

    def take(samples) -> None:
        try:
            blocks.put_nowait(samples)
        except queue.Full:  # this computer can't keep up: drop the oldest second
            for _ in range(10):
                blocks.get_nowait()
    while allowed() == "no":  # wait for you to turn it on, without the microphone
        island.put(on=False, problem=NOT_ALLOWED)
        time.sleep(2)
        if _ON["thread"] is not me:
            return
    try:
        if not voice.on_disk("base"):
            island.put(problem="Getting the speech model (140 MB). “Hey Argus” works once it's here.")
        voice.PINNED.add("base")
        if not _ON["lesson"]:
            _learned()
        ear = _ON["ear"] = Lesson() if _ON["lesson"] else Listener(tell=_heard)
        ear.busy = _ON["busy"]

        def now() -> int:  # how far the sound has come, never too far
            e = _ON["ear"] or ear
            return e.pos + e.todo + blocks.qsize() * 3 * BLOCK
        _ON["now"] = now
        voice._engine("base")
        fit(ear.cut(0))  # the first time is slow: not when you call
        mic = _ON["mic"] = Mic(take)
        mic.start()
        island.put(on=True, problem="")
    except Exception as e:  # noqa: BLE001 - say what's wrong in the settings
        _ON["thread"] = None
        island.put(on=False, problem=f"The microphone didn't start: {str(e)[:200]}")
        return
    while _ON["thread"] is me:
        ear = _ON["ear"] or ear
        if isinstance(ear, Lesson) and time.time() - ear.asked > 12:  # you closed the lesson's page
            lesson("end")
            continue
        if _locked():
            _pause(mic, ear, blocks)
            continue
        try:
            got = blocks.get(timeout=2)
        except queue.Empty:
            got = None
        if _ON["thread"] is not me:
            break
        if got is None:  # another microphone was plugged in, or the Mac slept: start again
            if time.time() - mic.at > 4:
                island.put(problem={"no": NOT_ALLOWED, "ask": "macOS is asking whether Argus may use the microphone."}.get(allowed(), ""))
                try:
                    _again(mic)
                except OSError as e:
                    island.put(problem=str(e))
                    time.sleep(3)
            continue
        if island.S["problem"]:
            island.put(problem="")
        for i in range(0, len(got) - BLOCK + 1, BLOCK):
            try:
                ear.feed(got[i:i + BLOCK])
            except Exception as e:  # noqa: BLE001 - one bad moment must not end the listening
                ear.forget()
                island.put(problem=f"{type(e).__name__}: {str(e)[:160]}")


# --------------------------------------------------------------------------- speaking

_FIRST = ("Ava", "Zoe", "Tara", "Evan", "Jamie", "Serena")  # when several are equally good
_NATURAL: dict = {"at": 0.0, "voices": []}


def natural() -> list[dict]:
    """The Mac's voices that sound like a person (Premium, Siri and Enhanced ones), best first. The others are the small robotic ones."""
    if sys.platform != "darwin" or _NATURAL["at"] and time.time() - _NATURAL["at"] < 300:
        return _NATURAL["voices"]
    found = []
    try:
        from AppKit import NSSpeechSynthesizer as Speech

        for vid in map(str, Speech.availableVoices()):
            good = 2 if "premium" in vid.lower() else 1 if "enhanced" in vid.lower() else 0
            if good:
                about = Speech.attributesForVoice_(vid)
                found.append({"id": vid, "good": good, "name": str(about.get("VoiceName") or vid).split(" (")[0],
                              "lang": str(about.get("VoiceLocaleIdentifier") or "").replace("_", "-")})
    except Exception:  # noqa: BLE001 - then it's the Mac's normal voice
        pass
    found.sort(key=lambda v: (-v["good"], _FIRST.index(v["name"]) if v["name"] in _FIRST else 99, v["name"]))
    _NATURAL.update(at=time.time(), voices=found)
    return found


def _voice_for(text: str, name: str) -> list[str]:
    """`say` options: the voice from the settings, or one that can read this script (a Bangla answer needs a Bangla voice)."""
    letters = [c for c in text if c.isalpha()]
    foreign = [c for c in letters if ord(c) > 0x24F]
    if len(foreign) * 2 < len(letters):
        name = name or next((v["id"] for v in natural() if v["lang"].startswith("en")), "")
        return ["-v", name] if name else []
    want = {0x980: "bn", 0x900: "hi", 0x600: "ar", 0x400: "ru", 0x4E00: "zh", 0x3040: "ja", 0xAC00: "ko", 0x370: "el", 0x590: "he",
            0xE00: "th", 0xB80: "ta"}
    code = max((k for k in want if k <= ord(foreign[0])), default=0)
    if ord(foreign[0]) - code > 0x100 and code not in (0x4E00, 0xAC00):
        return []
    try:
        for line in subprocess.run(["/usr/bin/say", "-v", "?"], capture_output=True, text=True, timeout=5).stdout.splitlines():
            m = re.match(r"(.+?)\s+([a-z]{2,3})_\w+\s+#", line)
            if m and m.group(2) == want.get(code):
                return ["-v", m.group(1)]
    except (OSError, subprocess.SubprocessError):
        pass
    return []


_SAY: dict = {"next": [], "now": None, "thread": None, "proc": None, "turn": 0, "n": 0}


def say(text: str, listen: float = 0, question: bool = False, update: bool = False) -> None:
    """Say it out loud with the Mac's own voice, after what is being said right now. News from the work (`update`) is only
    worth hearing while it's new: whatever comes next replaces it. `listen`: the seconds in which you can answer without
    "Hey Argus" afterwards, `question` when it's a yes or no."""
    text = " ".join(re.sub(r"\[\[|\]\]", " ", str(text or "")).split())[:1200]
    if sys.platform != "darwin" or not text:
        if listen and _ON["ear"]:
            _ON["ear"].listen(listen, question)
        return
    if _locked():  # it waits on the island until you're back
        return
    with _cv:
        _SAY["next"] = [x for x in _SAY["next"] if not x["update"]] + [
            {"text": text, "listen": listen, "question": question, "update": update}]
        if _SAY["thread"] is None:
            _SAY["thread"] = threading.Thread(target=_speak, daemon=True, name="argus-says")
            _SAY["thread"].start()


def _speak() -> None:
    after, ear = None, _ON["ear"]
    island.put(speaking=True)
    while True:
        with _cv:
            turn = _SAY["turn"]
            if not _SAY["next"]:
                _SAY["thread"] = None
                break
            now = _SAY["now"] = _SAY["next"].pop(0)
        _aloud(now["text"], turn, now["update"])
        after = now if turn == _SAY["turn"] else None
    if turn == _SAY["turn"] and not (ear and ear.echoes):
        time.sleep(0.2)  # the last of it in the room
    if _SAY["thread"] is None:
        if ear:
            ear.speaking = False
        island.put(speaking=False, saying=None)
        ear = _ON["ear"]
        if after and after["listen"] and ear and turn == _SAY["turn"]:
            ear.listen(after["listen"], after["question"])
            if turn != _SAY["turn"] and ear.question:  # answered in this very moment
                ear.forget()
        if _SAY["thread"] is None:
            _SAY["now"] = None


def _parts(text: str) -> list[str]:
    """A few sentences at a time: the next ones are made while you hear these."""
    parts: list[str] = []
    for x in re.split(r"(?<=[.!?…।])\s+", text):
        if parts and len(parts[-1]) + len(x) < 200:
            parts[-1] += " " + x
        else:
            parts.append(x)
    return parts


def _aloud(text: str, turn: int, update: bool = False) -> None:
    ready: queue.Queue = queue.Queue(maxsize=1)

    def make() -> None:
        for part in _parts(text):
            if turn == _SAY["turn"]:
                ready.put((_sound(part), part))
        ready.put(None)
    threading.Thread(target=make, daemon=True, name="argus-says-next").start()
    while (one := ready.get()) is not None:
        path, part = one
        try:
            if path and _my_turn(turn, update):
                _play(path, turn, part)
        finally:
            if path:
                os.unlink(path)


def _sound(text: str) -> str:
    """The Mac's own voice as a sound file: only so Argus knows exactly what it is about to say, and can hear you over it."""
    cfg = voice.settings()
    rate = ["-r", str(int(178 * float(cfg["rate"] or 1)))] if cfg["rate"] != 1 else []
    fd, path = tempfile.mkstemp(prefix="argus-says-", suffix=".wav")
    os.close(fd)
    for name in (_voice_for(text, cfg["voice"]), []):  # a voice that was removed: the normal one
        try:
            done = subprocess.run(["/usr/bin/say", *name, *rate, "-o", path, "--data-format=LEI16@22050", "-f", "-"],
                                  input=text.encode(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)
            if done.returncode == 0 and os.path.getsize(path) > 4096:
                return path
        except (OSError, subprocess.SubprocessError):
            break
    os.unlink(path)
    return ""


def _loud(said) -> list[float]:
    """How loud each thirtieth of a second of this is, from 0 to 1."""
    import numpy as np

    step = RATE // 30
    each = np.sqrt((said[:len(said) // step * step].reshape(-1, step) ** 2).mean(axis=1))
    return [round(float(x), 2) for x in np.minimum(1, each / (np.percentile(each, 95) or 1))] if len(each) else []


def _my_turn(turn: int, update: bool) -> bool:
    """You come first: while you talk to Argus it waits, and news is only shown, not said. Somebody else who is speaking gets a
    moment to finish, it could be the beginning of "Hey Argus"."""
    began = time.time()
    while (ear := _ON["ear"]) and turn == _SAY["turn"]:
        yours, waited = ear.yours(), time.time() - began
        if yours and update:
            return False
        if waited > (WAIT + LONGEST if ear.start is not None else WAIT if yours else 1.5 if ear.talk else 0):
            break
        time.sleep(0.05)
    return turn == _SAY["turn"]


def _play(path: str, turn: int, text: str = "") -> None:
    ear = _ON["ear"]
    try:
        said = voice._decode(path)
        loud = _loud(said)
    except Exception:  # noqa: BLE001 - then it can't hear you while it speaks
        said, loud = None, []
    with _cv:
        if turn != _SAY["turn"]:
            return
        if ear:
            ear.says(said, _ON["now"]())
        try:
            p = _SAY["proc"] = subprocess.Popen(["/usr/bin/afplay", path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            return
        _SAY["n"] += 1
        island.put(saying={"n": _SAY["n"], "text": text, "secs": round(len(loud) / 30, 2), "loud": loud, "at": time.time()})
    p.wait()


def hush() -> None:
    """Stop speaking at once."""
    with _cv:
        _SAY["turn"] += 1
        _SAY["next"], p, _SAY["proc"] = [], _SAY["proc"], None
    if p and p.poll() is None:
        p.kill()
    if _ON["ear"]:
        _ON["ear"].hushed(_ON["now"]())


def chime() -> None:
    """A soft sound: it's your turn."""
    if sys.platform == "darwin":
        try:
            subprocess.Popen(["/usr/bin/afplay", "-v", "0.35", "/System/Library/Sounds/Tink.aiff"], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
        except OSError:
            pass


voice.HOOKS.append(sync)
