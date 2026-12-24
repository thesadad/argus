"""The island (the Mac app): Argus' place at the top of the screen, grown out of the camera notch.

It comes out in two cases, and goes away again by itself:

  * you say "Hey Argus" (ears.py): it shows what it hears, what it does about it and what it answers, and says it out loud;
  * Argus works in your apps, whoever asked for it (the chat, a scheduled agent): it shows which app it's using and each step,
    because the app Argus works in covers Argus' own window. Settings → Desktop apps → "Show on screen what Argus does".

Whatever needs your OK in that work is asked there too, and an answer in one place counts in the other.

Everything it shows is one state, S. The page (webapp/static/island.js) reads it from /api/island (a long poll) and tells the
app what to do through do(); the window is island_mac.py. Nothing here decides what Argus may do: that's security.py.
"""
from __future__ import annotations

import itertools
import os
import sys
import threading
import time

from . import overlay, voice

_cv = threading.Condition()
S: dict = {"v": 0,
           "on": False, "problem": "",           # listening for "Hey Argus", or why it can't
           "locked": False,                      # … but not while the screen is locked
           "phase": "idle", "words": "",         # "listening": you're talking to Argus, and these are your words so far
           "wave": [0, []],                      # how loud you are: how many values there have been, and the last ones
           "app": "",                            # the app you were in when you called
           "speaking": False, "saying": None,    # what Argus says right now, and how loud each moment of it is
           "work": None, "asks": []}             # the job in your apps (overlay.JOB), and what needs your OK
WINDOW = None  # the window (island_mac.IslandWindow)
_EVENTS: list[dict] = []  # what the page hasn't dealt with yet
_NEXT = itertools.count(int(time.time() * 1000))
_SEEN = {"at": 0.0, "job": 0}


def put(**new) -> None:
    """Change what the island shows."""
    with _cv:
        if all(S.get(k) == v for k, v in new.items()):
            return
        S.update(new)
        S["v"] += 1
        _cv.notify_all()


def event(what: str, **more) -> None:
    """Something for the page to act on: a request, "stop", an answer."""
    with _cv:
        _EVENTS.append({"id": next(_NEXT), "what": what, "at": time.time(), **more})
        S["v"] += 1
        _cv.notify_all()


def wait(since: int, done: int = 0, timeout: float = 20) -> dict:
    """The state as soon as it differs from version `since`, or after `timeout` seconds. An event is handed out until the
    page says it has dealt with it (`done`: the last one), so none gets lost and none happens twice; an old one is dropped."""
    with _cv:
        _SEEN["at"] = time.time()
        _EVENTS[:] = [e for e in _EVENTS if e["id"] > done and time.time() - e["at"] < 60]
        _cv.wait_for(lambda: S["v"] != since, timeout)
        _SEEN["at"] = time.time()
        return {**S, "events": list(_EVENTS), "now": time.time()}


def connected() -> bool:
    """Is the page there and listening?"""
    return time.time() - _SEEN["at"] < 30


def window(what: str, *args):
    if WINDOW is not None:
        try:
            return getattr(WINDOW, what)(*args)
        except Exception:  # noqa: BLE001 - no window: the voice still answers
            pass
    return None


# --------------------------------------------------------------------------- the work in your apps, and its questions

def work(job: dict) -> None:
    """overlay.py tells every step of a job here. The first one brings the island out."""
    if WINDOW is None or not (job.get("via") == "voice" or overlay.settings()["overlay"]):
        return
    # how it ended needs no second place when you're looking at the chat already
    put(work={**{k: job[k] for k in ("id", "on", "chat", "via", "wish", "app", "since", "at", "steps", "news")},
              "here": not job["on"] and _in_front()})
    if job["on"] and job["id"] != _SEEN["job"]:
        _SEEN["job"] = job["id"]
        window("show")


def _in_front() -> bool:
    from . import companion

    try:
        return companion._front_app()[1] == os.getpid()
    except Exception:  # noqa: BLE001
        return False


def ask(question: dict) -> None:
    """Something in this work needs your OK: ask it on the island as well (the chat has the same question)."""
    if WINDOW is not None:
        put(asks=[*(q for q in S["asks"] if q["id"] != question["id"]), question])
        window("show")


def answered(rid: str) -> None:
    from . import ears

    asking = bool(S["asks"]) and S["asks"][0]["id"] == rid  # the page asks one after the other
    put(asks=[q for q in S["asks"] if q["id"] != rid])
    if asking:
        ears.settled()


# --------------------------------------------------------------------------- what the page asks for

def do(body: dict) -> dict:
    from . import ears

    what = str(body.get("do") or "")
    if what == "say":
        update = bool(body.get("update"))
        if not update or voice.settings()["updates"]:
            wait = 0 if body.get("follow") and not voice.settings()["follow"] else min(30.0, float(body.get("listen") or 0))
            ears.say(str(body.get("text") or ""), wait, bool(body.get("question")), update)
    elif what == "busy":  # while Argus works, "stop" needs no "Hey Argus"
        ears.busy(bool(body.get("on")))
    elif what == "hush":
        ears.hush()
    elif what == "size":
        window("size", float(body.get("width") or 0), float(body.get("height") or 0))
    elif what == "show":
        window("show")
    elif what == "close":  # done, or you pressed the x
        if body.get("soft") and window("over"):
            return {"over": True}  # you may be reading it
        ears.hush()
        ears.forget()
    elif what == "gone":  # it's back in the notch: nothing to see any more, unless something came up meanwhile
        if S["phase"] == "idle" and not S["asks"] and not S["speaking"] and not body.get("busy"):
            window("hide")
        else:
            return {"stay": True}
    elif what == "open":
        window("open_main", str(body.get("conversation_id") or ""))
    return {}


def goodbye() -> None:
    """The main window was closed and Argus stays: say so, the first time."""
    if not voice.settings()["stays"]:
        voice.save_settings({"stays": True})
        window("show")
        event("note", text="I’m still here: say “Hey Argus” whenever you need me. To quit me, right-click my icon in the Dock.")


def remind(text: str) -> None:
    """A reminder is due (reminders.py). It's said out loud if "Hey Argus" is on; the notification makes its own sound."""
    from . import ears

    if WINDOW is not None:
        window("show")
        event("remind", text=text, aloud=ears.on())


# --------------------------------------------------------------------------- what an app looks like

_ICONS: dict[str, bytes] = {}


def icon(app: str) -> bytes:
    """An app's icon as a PNG, b"" when there's none to be had."""
    if sys.platform != "darwin" or not app:
        return b""
    if app not in _ICONS:
        from . import macax

        try:
            _ICONS[app] = macax.icon(app)
        except Exception:  # noqa: BLE001 - the page draws a plain window then
            _ICONS[app] = b""
    return _ICONS[app]


overlay.FEED.append(work)
