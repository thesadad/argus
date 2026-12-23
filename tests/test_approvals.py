"""The question in the chat: what it offers, and what a yes changes for the next time."""

import json
import threading

from argus import desktopctl, security, skills
from argus.webapp import server

from test_webapp import H, login, web  # noqa: F401  (fixture)


def _question(tool, reason, each_step):
    ev = threading.Event()
    server.PENDING["q1"] = {"event": ev, "allow": False, "conv": "c", "user": "owner", "each_step": each_step}
    return ev


def test_allow_and_dont_ask_again_turns_the_asking_off(web):  # noqa: F811
    login(web)
    desktopctl.save_settings({"enabled": True, "ask_each_step": True})
    ev = _question("propose_plan", "", True)
    assert web.post("/api/approve", json={"id": "q1", "allow": True, "always": True}, headers=H).json() == {"ok": True}
    assert ev.is_set() and server.PENDING.pop("q1")["allow"] is True
    assert desktopctl.works_alone()


def test_a_question_about_sending_never_turns_anything_off(web):  # noqa: F811
    """Only the server decides which questions can be answered for good: "always" on any other is just a yes to this one."""
    login(web)
    desktopctl.save_settings({"enabled": True, "ask_each_step": True})
    _question("desktop_click", "press Send", False)
    web.post("/api/approve", json={"id": "q1", "allow": True, "always": True}, headers=H)
    assert server.PENDING.pop("q1")["allow"] is True and not desktopctl.works_alone()
    _question("propose_plan", "", True)
    web.post("/api/approve", json={"id": "q1", "allow": False, "always": True}, headers=H)  # a no is a no
    assert server.PENDING.pop("q1")["allow"] is False and not desktopctl.works_alone()


def test_a_spoken_yes_never_pays(web):  # noqa: F811
    login(web)
    ev = _question("desktop_do", "Argus wants to press “Buy now” in Shop", False)
    server.PENDING["q1"]["by_hand"] = True
    r = web.post("/api/approve", json={"id": "q1", "allow": True, "spoken": True}, headers=H).json()
    assert "needs your click" in r["error"] and not ev.is_set() and server.PENDING["q1"]["allow"] is False
    assert web.post("/api/approve", json={"id": "q1", "allow": True}, headers=H).json() == {"ok": True}
    assert ev.is_set() and server.PENDING.pop("q1")["allow"] is True
    ev = _question("desktop_do", "Argus wants to press “Buy now” in Shop", False)
    server.PENDING["q1"]["by_hand"] = True
    web.post("/api/approve", json={"id": "q1", "allow": False, "spoken": True}, headers=H)  # but a spoken no counts
    assert ev.is_set() and server.PENDING.pop("q1")["allow"] is False
    for reason in ("Argus wants to press “Buy now” in Shop", "Argus wants to press “Pay $20” in Shop"):
        assert server._BY_HAND.search(reason), reason
    assert not server._BY_HAND.search("Argus wants to press “Send” in Postbox")


def test_the_chat_says_which_questions_can_be_answered_for_good(web, monkeypatch):  # noqa: F811
    login(web)
    desktopctl.save_settings({"enabled": True, "ask_each_step": True})
    asked = []

    class Asks:
        def __init__(self, cfg, approver):
            self.ask, self.messages, self.tainted, self.claude_session, self.claude_seen, self.app_work = approver, [], False, None, 0, {}

        def chat(self, text, files):
            for tool, args in (("propose_plan", {"goal": "g", "steps": ["a"], "apps": ["Notes"]}), ("run_python", {"code": "1"})):
                self.ask(tool, json.dumps(args), security.decide(tool, json.dumps(args), skills._cfg(), False)[1])
            yield {"type": "text", "text": "done"}

    class Answered(threading.Event):
        def wait(self, timeout=None):  # nobody clicks in this test
            return True

    monkeypatch.setattr(server, "Agent", Asks)
    monkeypatch.setattr(server.models, "is_allowed", lambda m: True)
    monkeypatch.setattr(server.threading, "Event", Answered)
    with web.stream("POST", "/api/chat", json={"message": "hi", "model": "test/model"}, headers=H) as r:
        for line in r.iter_lines():
            if '"approval"' in line:
                asked.append(json.loads(line[line.index("{"):]))
    assert [(a["tool"], a["each_step"]) for a in asked] == [("propose_plan", True), ("run_python", False)]
