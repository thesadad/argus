"""Reminders and timers: "remind me to call Anna tomorrow at nine", "set a timer for ten minutes".

They're kept with the rest of your encrypted data. As long as Argus runs, it looks every other second whether one is due. Then it
shows a notification, puts it on the pill at the top of the screen, and says it out loud if "Hey Argus" is on. One that came due while
Argus was closed or the Mac was asleep comes up right afterwards, with the time it was meant for.
"""

from __future__ import annotations

import calendar
import re
import threading
import time
from datetime import datetime, timedelta

from .skills import skill, store

NAME = "reminders"
EVERY = 2.0  # seconds between two looks
LATE = 120.0  # after so many seconds it also says when it was due
MOST = 200
REPEATS = {"": "", "daily": "every day", "weekdays": "every weekday", "weekly": "every week", "monthly": "every month"}
HOW = 'give the time as "YYYY-MM-DD HH:MM" (local time) or "in 10 minutes"'
_DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_DAY = re.compile(rf"(?:on\s+)?(today|tomorrow|{'|'.join(_DAYS)}|\d{{4}}-\d\d-\d\d)?[,\s]*(?:at\s+)?(.*)")
_UNIT = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}
_SPAN = r"(\d+(?:\.\d+)?)\s*(seconds?|secs?|minutes?|mins?|hours?|hrs?|days?|weeks?|[smhdw])\b"
_ON: dict = {"thread": None}


def _clock(s: str) -> tuple[int, int] | None:
    """ "9:30", "9 am", "9:30pm"."""
    m = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?\s*([ap]m)?", s)
    if not m or not (m[2] or m[3]) or m[3] and not 1 <= int(m[1]) <= 12:
        return None
    return int(m[1]) % 12 + 12 * (m[3] == "pm") if m[3] else int(m[1]), int(m[2] or 0)


def moment(text: str, now: datetime) -> datetime:
    """The local time that "2026-12-25 09:00", "tomorrow at 9am", "friday 18:00", "09:00" (the next time it's nine) or
    "in 1 hour 30 minutes" means. A day without a time is that day at nine."""
    s = str(text or "").strip().lower()
    if re.fullmatch(rf"(?:in\s+)?(?:{_SPAN}[\s,]*(?:and\s+)?)+", s):
        return now + timedelta(seconds=sum(float(n) * _UNIT[unit[0]] for n, unit in re.findall(_SPAN, s)))
    day, rest = _DAY.fullmatch(s).groups()
    clock = _clock(rest)
    if clock or day and not rest:
        hour, minute = clock or (9, 0)
        at = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if day and day[0].isdigit():
            date = datetime.fromisoformat(day)
            return at.replace(year=date.year, month=date.month, day=date.day)
        if day in ("today", "tomorrow"):
            return at + timedelta(days=day == "tomorrow")
        if day:
            at += timedelta(days=(_DAYS.index(day) - at.weekday()) % 7)
        return at if at > now else at + timedelta(days=7 if day else 1)
    at = datetime.fromisoformat(s.upper())
    return at.astimezone().replace(tzinfo=None) if at.tzinfo else at


def _next(at: datetime, repeat: str, now: datetime, day: int) -> datetime:
    """The first time after `now`. `day`: the day of the month it was made for (the 31st is the 30th in April)."""
    while at <= now or repeat == "weekdays" and at.weekday() > 4:
        if repeat == "monthly":
            year, month = divmod(at.year * 12 + at.month, 12)
            at = at.replace(year=year, month=month + 1, day=min(day, calendar.monthrange(year, month + 1)[1]))
        else:
            at += timedelta(days=7 if repeat == "weekly" else 1)
    return at


def waiting() -> list[dict]:
    return sorted(store().get(NAME, []), key=lambda r: r["at"])


def add(text: str, when: str, repeat: str = "", now: datetime | None = None) -> dict:
    """Keep a reminder. ValueError says what is wrong with it."""
    now = now or datetime.now()
    text, repeat = " ".join(str(text or "").split())[:300], str(repeat or "").strip().lower()
    repeat = {"once": "", "none": "", **{v: k for k, v in REPEATS.items() if v}}.get(repeat, repeat)
    if not text:
        raise ValueError("say what to remind them of")
    if repeat not in REPEATS:
        raise ValueError('repeat is "", "daily", "weekdays", "weekly" or "monthly"')
    try:
        at = moment(when, now)
        day = at.day
        at = _next(at, repeat, now, day) if repeat else at
        due = at.timestamp()
    except (ValueError, OverflowError, OSError):
        raise ValueError(HOW) from None
    if at <= now:
        raise ValueError(f"{at:%A %d %B %Y, %H:%M} is already over; now it's {now:%A %d %B %Y, %H:%M}")

    def put(kept: list) -> dict:
        if len(kept) >= MOST:
            raise ValueError(f"there are {MOST} reminders already")
        kept.append({"id": max((r["id"] for r in kept), default=0) + 1, "text": text, "at": due, "repeat": repeat, "day": day})
        return kept[-1]

    return store().update(NAME, put, [])


def cancel(which: str) -> list[dict]:
    """Take away the one with this number, or "all". Returns what is gone."""
    which = str(which).strip().lower().lstrip("#")

    def drop(kept: list) -> list[dict]:
        gone = [r for r in kept if which == "all" or str(r["id"]) == which]
        kept[:] = [r for r in kept if r not in gone]
        return gone

    return store().update(NAME, drop, [])


def said(at: float, now: float | None = None) -> str:
    """ "today at 09:00", "tomorrow at 09:00", "on Friday 25 December at 09:00"."""
    t, today = datetime.fromtimestamp(at), datetime.fromtimestamp(time.time() if now is None else now).date()
    away = (t.date() - today).days
    day = {-1: "yesterday", 0: "today", 1: "tomorrow"}.get(away) or f"on {t:%A} {t.day} {t:%B}" + ("" if t.year == today.year else f" {t.year}")
    return f"{day} at {t:%H:%M}" + (f":{t:%S}" if abs(at - (time.time() if now is None else now)) < 3600 and t.second else "")


def line(r: dict) -> str:
    return f"#{r['id']} {said(r['at'])}{', ' + REPEATS[r['repeat']] if r['repeat'] else ''}: {r['text']}"


# --------------------------------------------------------------------------- when it's time

def due(now: float | None = None) -> list[dict]:
    """What is due by now. One that repeats moves on to its next time, the others are done."""
    now = time.time() if now is None else now
    if not any(r["at"] <= now for r in store().get(NAME, [])):
        return []

    def take(kept: list) -> list[dict]:  # locked: if Argus runs twice, each one still comes only once
        ready = [dict(r) for r in kept if r["at"] <= now]
        kept[:] = [r for r in kept if r["at"] > now or r["repeat"]]
        for r in kept:
            if r["at"] <= now:
                r["at"] = _next(datetime.fromtimestamp(r["at"]), r["repeat"], datetime.fromtimestamp(now), r["day"]).timestamp()
        return ready

    return store().update(NAME, take, [])


def ring(r: dict, now: float | None = None) -> str:
    from . import island, notify

    now = time.time() if now is None else now
    text = r["text"] + (f" (it was due {said(r['at'], now)})" if now - r["at"] > LATE else "")
    notify.send(text, "Reminder")
    island.remind(f"Reminder: {text}")
    return text


def _watch() -> None:
    from . import skills

    while True:
        time.sleep(EVERY)
        if skills._STORE is None:  # your data isn't open yet: opening it (and asking for its key) isn't up to a clock
            continue
        try:
            for r in due():
                ring(r)
        except Exception:  # noqa: BLE001 - the next look is in two seconds
            pass


def background() -> None:
    if _ON["thread"] is None:
        _ON["thread"] = threading.Thread(target=_watch, daemon=True, name="argus-reminders")
        _ON["thread"].start()


# --------------------------------------------------------------------------- the tools

@skill
def remind_me(text: str, when: str, repeat: str = "") -> str:
    """Set a reminder or a timer. When it's time, Argus shows these words on screen (and says them, if the user talks to Argus).
    Use it whenever they want to be reminded or woken: nothing else does that. It only repeats your words; at that time nothing
    is looked up or done. If they want that ("tell me the weather every morning"), say you can't yet, and offer a reminder to ask.

    Args:
        text: the words for them, short, e.g. "Call Anna", "Your pasta is ready"
        when: local time as "YYYY-MM-DD HH:MM", or "in 10 minutes", "in 1 hour 30 minutes"
        repeat: "" (once), "daily", "weekdays", "weekly" or "monthly"
    """
    try:
        r = add(text, when, repeat)
    except ValueError as e:
        return f"Not set: {e}."
    return (f"Set: {line(r)}\nThen Argus shows just these words; it looks nothing up. It has to be running; if it's closed, the reminder "
            "comes up when it's opened again.")


@skill
def my_reminders(remove: str = "") -> str:
    """The reminders and timers that are set. To change one, remove it and set a new one.

    Args:
        remove: take one away: its number from the list, or "all"
    """
    gone = cancel(remove) if str(remove).strip() else []
    left = "\n".join(map(line, waiting())) or "No reminders are set."
    if not str(remove).strip():
        return left
    return (f"Removed: {'; '.join(r['text'] for r in gone)}" if gone else f"There is no reminder {remove}.") + f"\nStill set:\n{left}"
