"""Reminders and timers: they come when they should, once, and also after Argus was closed."""

import json
import time
from datetime import datetime, timedelta

import pytest

from argus import island, notify, reminders, security, skills

NOW = datetime(2026, 12, 24, 14, 30, 20)


@pytest.mark.parametrize("said, meant", [
    ("2026-12-25 09:00", datetime(2026, 12, 25, 9)), ("2026-12-25T09:00:30", datetime(2026, 12, 25, 9, 0, 30)),
    ("2026-12-25", datetime(2026, 12, 25, 9)),
    ("15:00", datetime(2026, 12, 24, 15)), ("9:00", datetime(2026, 12, 25, 9)), ("14:30", datetime(2026, 12, 25, 14, 30)),
    ("tomorrow at 9am", datetime(2026, 12, 25, 9)), ("tomorrow 7:30am", datetime(2026, 12, 25, 7, 30)), ("tomorrow", datetime(2026, 12, 25, 9)),
    ("today at 3 pm", datetime(2026, 12, 24, 15)), ("9pm", datetime(2026, 12, 24, 21)), ("12:30 PM", datetime(2026, 12, 25, 12, 30)),
    ("12am", datetime(2026, 12, 25)), ("friday 18:00", datetime(2026, 12, 25, 18)), ("on Thursday at 15:00", datetime(2026, 12, 24, 15)),
    ("Thursday, 9:00", datetime(2026, 12, 31, 9)), ("2026-12-25 9:00 am", datetime(2026, 12, 25, 9)),
    ("in 10 minutes", NOW + timedelta(minutes=10)), ("10 min", NOW + timedelta(minutes=10)), ("90s", NOW + timedelta(seconds=90)),
    ("in 1 hour 30 minutes", NOW + timedelta(minutes=90)), ("in 1.5 hours", NOW + timedelta(minutes=90)),
    ("in 2 days and 1 hour", NOW + timedelta(days=2, hours=1)), ("In 1 Week", NOW + timedelta(days=7))])
def test_the_time_you_meant(said, meant):
    assert reminders.moment(said, NOW) == meant


def test_a_time_with_a_zone_is_turned_into_yours():
    at = datetime(2026, 12, 25, 9).astimezone()
    assert reminders.moment(at.isoformat(), NOW) == datetime(2026, 12, 25, 9)
    assert reminders.moment("2026-12-25T09:00:00Z", NOW).astimezone().timestamp() == datetime.fromisoformat("2026-12-25T09:00:00+00:00").timestamp()


@pytest.mark.parametrize("when, repeat, why", [
    ("tomorrow at nine", "", "YYYY-MM-DD"), ("tomorrow at 13pm", "", "YYYY-MM-DD"), ("9", "", "YYYY-MM-DD"),
    ("today at 9am", "", "already over"), ("2026-02-30", "", "YYYY-MM-DD"), ("1 month", "", "YYYY-MM-DD"), ("25:00", "", "YYYY-MM-DD"), ("", "", "YYYY-MM-DD"),
    ("in 99999999999 weeks", "", "YYYY-MM-DD"), ("2026-12-24 09:00", "", "already over"), ("15:00", "hourly", "weekdays")])
def test_what_it_cant_keep_it_says(isolated, when, repeat, why):
    with pytest.raises(ValueError, match=why):
        reminders.add("Call Anna", when, repeat, NOW)
    assert reminders.waiting() == []


@pytest.mark.parametrize("when, repeat, times", [
    ("2026-12-24 09:00", "daily", ["12-25 09", "12-26 09", "12-27 09"]),
    ("2026-12-26 09:00", "weekdays", ["12-28 09", "12-29 09", "12-30 09"]),  # the 26th is a Saturday
    ("2026-12-25 09:00", "weekdays", ["12-25 09", "12-28 09", "12-29 09"]),
    ("2026-12-25 09:00", "every week", ["12-25 09", "01-01 09", "01-08 09"]),
    ("2026-12-31 09:00", "monthly", ["12-31 09", "01-31 09", "02-28 09", "03-31 09"])])
def test_one_that_comes_again(isolated, when, repeat, times):
    seen, r = [], reminders.add("Pay the rent", when, repeat, NOW)
    for _ in times:
        at = reminders.waiting()[0]["at"]
        assert reminders.due(at - 1) == []
        assert [x["id"] for x in reminders.due(at)] == [r["id"]]
        seen.append(f"{datetime.fromtimestamp(at):%m-%d %H}")
    assert seen == times


def test_after_days_away_a_daily_one_comes_once(isolated):
    r = reminders.add("Water the plants", "2026-12-25 09:00", "daily", NOW)
    back = datetime(2026, 12, 29, 12).timestamp()
    assert [x["at"] for x in reminders.due(back)] == [r["at"]] and reminders.due(back) == []
    assert datetime.fromtimestamp(reminders.waiting()[0]["at"]) == datetime(2026, 12, 30, 9)


@pytest.fixture
def seen(monkeypatch):
    shown: list = []
    monkeypatch.setattr(notify, "send", lambda text, title="Argus": shown.append((title, text)))
    monkeypatch.setattr(island, "WINDOW", object())
    monkeypatch.setattr(island, "window", lambda what, *a: shown.append(what))
    monkeypatch.setattr(island, "_EVENTS", [])
    return shown


def test_a_due_one_is_shown_and_said(isolated, seen, monkeypatch):
    from argus import ears

    reminders.add("Call Anna", "in 10 minutes")
    now = time.time() + 601
    for r in reminders.due(now):
        reminders.ring(r, now)
    assert seen == [("Reminder", "Call Anna"), "show"] and reminders.waiting() == []
    assert [(e["what"], e["text"], e["aloud"]) for e in island._EVENTS] == [("remind", "Reminder: Call Anna", False)]
    monkeypatch.setitem(ears._ON, "ear", object())  # "Hey Argus" is on: it says it, too
    reminders.ring({"text": "Tea", "at": now}, now)
    assert island._EVENTS[-1]["aloud"] is True


def test_one_from_while_argus_was_closed_says_when_it_was_for(isolated, seen):
    r = reminders.add("Call Anna", "2026-12-25 09:00", "", NOW)
    reminders.ring(r, datetime(2026, 12, 25, 11).timestamp())
    reminders.ring(r, datetime(2026, 12, 27, 11).timestamp())
    assert [t for t in seen if t != "show"] == [("Reminder", "Call Anna (it was due today at 09:00)"),
                                                ("Reminder", "Call Anna (it was due on Friday 25 December at 09:00)")]


def test_the_clock_never_opens_your_data_by_itself(isolated, monkeypatch):
    naps = []

    class Over(Exception):
        pass

    def sleep(s):
        naps.append(s)
        if len(naps) > 3:
            raise Over

    monkeypatch.setattr(reminders.time, "sleep", sleep)
    monkeypatch.setattr(reminders, "store", lambda: pytest.fail("that could ask for the key"))
    monkeypatch.setattr(skills, "_STORE", None)
    with pytest.raises(Over):
        reminders._watch()


def test_the_tools(isolated):
    tomorrow = f"{datetime.now() + timedelta(days=1):%Y-%m-%d} 09:00"
    said = skills.call_skill("remind_me", json.dumps({"text": "Call Anna", "when": tomorrow}))
    assert said.startswith("Set: #1 tomorrow at 09:00: Call Anna") and "running" in said
    assert skills.call_skill("remind_me", json.dumps({"text": "Tea", "when": "soon"})).startswith("Not set: give the time")
    skills.call_skill("remind_me", json.dumps({"text": "Stand-up", "when": tomorrow, "repeat": "weekdays"}))
    assert skills.call_skill("my_reminders", "{}").splitlines()[0].endswith("Call Anna")
    assert "every weekday: Stand-up" in skills.call_skill("my_reminders", "{}")
    assert skills.call_skill("my_reminders", json.dumps({"remove": "1"})).startswith("Removed: Call Anna\nStill set:\n#2")
    assert "no reminder 7" in skills.call_skill("my_reminders", json.dumps({"remove": "7"}))
    assert skills.call_skill("my_reminders", json.dumps({"remove": "all"})).endswith("No reminders are set.")


def test_it_needs_no_ok_and_is_only_for_you(isolated):
    from argus import people

    for tainted in (False, True):  # also after a web page: it's a note to yourself
        assert security.decide("remind_me", '{"text": "Call Anna", "when": "15:00"}', isolated, tainted=tainted)[0] == "allow"
    assert not {"remind_me", "my_reminders"} & set(people.chat_tools(list(skills.SKILLS)))
