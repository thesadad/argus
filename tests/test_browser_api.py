"""Browser API: keys, the /bip/v1 gateway, the /mcp endpoint, shared-browser links, CAPTCHA pauses and pacing.
No real browser: a fake BIP stands in for the host (live browser tests are in test_browser.py, ARGUS_LIVE_BROWSER=1)."""

import asyncio
import time

import pytest
from fastapi.testclient import TestClient

from argus.bip.engine import BipError

ORIGIN = "http://testserver"
H = {"X-Argus": "1", "Origin": ORIGIN}


class FakeBIP:
    """Just enough of bip.client.BIP. One shared world, so a test can look at what the gateway did."""
    world = {"sessions": {}, "acts": [], "next": 0, "check": None, "outcome": "content_ok", "live": 0, "short_lite": False}

    def __init__(self, agent="owner", autostart=False):
        self.agent = agent

    def sessions(self, all=False):
        return [dict(s) for s in self.world["sessions"].values()]

    def session(self, sid):
        if sid not in self.world["sessions"]:
            raise BipError("No browser session " + sid)
        return dict(self.world["sessions"][sid])

    def create(self, name="", profile="default", engine="", headless=None, task="", devtools=False, ttl_minutes=0,
               lite=False):
        self.world["next"] += 1
        sid = f"{self.world['next']:012x}"
        self.world["sessions"][sid] = {"id": sid, "owner": self.agent, "status": "active", "url": "https://example.com/",
                                       "last_used": time.time(), "profile": profile, "devtools": devtools,
                                       "downloads": [], "holder": self.agent, "lease_left": 600,
                                       "ttl_minutes": ttl_minutes, "task": task, "lite": lite}
        return dict(self.world["sessions"][sid])

    def act(self, sid, action, **args):
        self.world["acts"].append((self.agent, sid, action, args))
        if action == "read":
            if self.world["short_lite"] and self.world["sessions"][sid].get("lite"):
                return {"ok": True, "text": "Example (https://example.com/)\n\nLoading…"}
            return {"ok": True, "text": "Example (https://example.com/)\n\n# Hello\n\n" + "Body text. " * 40}
        if action == "links":
            return {"ok": True, "text": '[{"url": "https://example.com/a", "text": "A"}]'}
        if action == "fields":
            return {"ok": True, "text": '{"price": "9 EUR", "tags": ["a", "b"]}'}
        out = {"ok": True, "text": f"did {action}", "session": sid, "url": "https://example.com/"}
        if action == "open" and self.world["check"]:
            out["human_check"] = {"kind": self.world["check"], "host": "example.com"}
        if action == "open":
            out["outcome"] = "challenge" if self.world["check"] else self.world["outcome"]
        return out

    def close(self, sid, save_profile=True):
        self.world["sessions"][sid]["status"] = "closed"
        return dict(self.world["sessions"][sid])

    def ref_meta(self, sid, ref):
        return {"role": "button", "name": "Buy now" if ref == 9 else "Next"}

    def element_at(self, sid, x, y):
        return {"role": "button", "name": "Next"}

    def element_focused(self, sid):
        return {"role": "textbox", "name": "Search"}

    def usage(self, days=1):
        return {}

    def take_over(self, sid):
        self.world["sessions"][sid]["status"] = "taken_over"
        return dict(self.world["sessions"][sid])

    def hand_back(self, sid):
        self.world["sessions"][sid]["status"] = "active"
        return dict(self.world["sessions"][sid])

    def human_input(self, sid, **ev):
        self.world["acts"].append(("person", sid, "human_" + ev.get("type", ""), ev))
        return dict(self.world["sessions"][sid])

    def frame(self, sid):
        return b"\xff\xd8jpeg", dict(self.world["sessions"][sid])

    def profiles(self):
        return []

    def metrics(self):
        return {"sessions_live": self.world["live"], "max_sessions": 10, "free_mb": 4000, "low_memory": False}


@pytest.fixture
def api(isolated, monkeypatch):
    from argus import skills
    from argus.bip import gateway
    from argus.webapp import server

    FakeBIP.world = {"sessions": {}, "acts": [], "next": 0, "check": None, "outcome": "content_ok", "live": 0,
                     "short_lite": False}
    monkeypatch.setattr(gateway, "BIP", FakeBIP)
    monkeypatch.setattr(server, "_bip", lambda autostart=False: FakeBIP("owner"))
    server.STATE["hosts"] = {"testserver"}
    server.STATE["origins"] = {ORIGIN}
    server.LOGIN_FAILS.clear()
    gateway.BASE["url"] = ORIGIN
    c = TestClient(server.app, follow_redirects=False)
    c.password = skills.store().secret("web_password")
    return c


def owner(c):
    assert c.post("/api/login", json={"password": c.password}, headers=H).status_code == 200


def new_key(c, **body):
    owner(c)
    r = c.post("/api/bip/keys", json={"name": "test", **body}, headers=H)
    assert r.status_code == 200, r.text
    return r.json()["token"], r.json()["key"]


def auth(token):
    return {"Authorization": f"Bearer {token}"}


# ------------------------------------------------------------------ keys

def test_keys_are_stored_hashed_and_shown_once(api):
    from argus import skills

    token, k = new_key(api)
    assert token.startswith("argus_bk_") and k["hint"] == token[-4:]
    raw = str(skills.store().get("bip_keys"))
    assert token not in raw
    listed = api.get("/api/bip/keys").json()["keys"]
    assert listed[0]["id"] == k["id"] and "hash" not in listed[0] and token not in str(listed)


def test_api_needs_a_valid_key(api):
    assert api.get("/bip/v1/usage").status_code == 401
    assert api.get("/bip/v1/usage", headers=auth("argus_bk_nope")).status_code == 401
    assert api.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).status_code == 401
    token, _ = new_key(api)
    r = api.get("/bip/v1/usage", headers=auth(token))
    assert r.status_code == 200 and r.json()["key"] == "test"


def test_revoked_and_disabled_keys_stop_working(api):
    token, k = new_key(api)
    api.patch(f"/api/bip/keys/{k['id']}", json={"disabled": True}, headers=H)
    assert api.get("/bip/v1/usage", headers=auth(token)).status_code == 401
    api.patch(f"/api/bip/keys/{k['id']}", json={"disabled": False}, headers=H)
    assert api.get("/bip/v1/usage", headers=auth(token)).status_code == 200
    assert api.delete(f"/api/bip/keys/{k['id']}", headers=H).status_code == 200
    assert api.get("/bip/v1/usage", headers=auth(token)).status_code == 401


def test_only_the_owner_manages_keys(api):
    from argus import people

    for role in ("admin", "member", "viewer"):
        assert not people.allowed({"role": role}, "GET", "/api/bip/keys")
        assert not people.allowed({"role": role}, "POST", "/api/bip/keys")
        assert not people.allowed({"role": role}, "DELETE", "/api/bip/keys/abc123")
    assert people.allowed({"role": "owner"}, "POST", "/api/bip/keys")
    assert api.get("/api/bip/keys").status_code == 401  # signed out


def test_cookies_alone_never_reach_the_api(api):
    owner(api)  # a signed-in browser has a cookie, but the API wants a key
    assert api.get("/bip/v1/sessions").status_code == 401


# ------------------------------------------------------------------ sessions, limits, scopes

def test_sessions_are_per_key(api):
    a, _ = new_key(api)
    b, _ = new_key(api)
    sid = api.post("/bip/v1/sessions", json={}, headers=auth(a)).json()["id"]
    assert [s["id"] for s in api.get("/bip/v1/sessions", headers=auth(a)).json()] == [sid]
    assert api.get("/bip/v1/sessions", headers=auth(b)).json() == []
    assert api.get(f"/bip/v1/sessions/{sid}", headers=auth(b)).status_code == 404
    r = api.post(f"/bip/v1/sessions/{sid}/act", json={"action": "open", "args": {"url": "https://example.com"}}, headers=auth(b))
    assert r.status_code == 404


def test_concurrency_limit(api):
    token, _ = new_key(api, limits={"sessions": 2})
    for _ in range(2):
        assert api.post("/bip/v1/sessions", json={}, headers=auth(token)).status_code == 200
    r = api.post("/bip/v1/sessions", json={}, headers=auth(token))
    assert r.status_code == 429 and "2 browsers" in r.json()["error"]


def test_profiles_and_devtools_need_permission(api):
    token, _ = new_key(api, profiles=["work"])
    assert api.post("/bip/v1/sessions", json={"profile": "bank"}, headers=auth(token)).status_code == 403
    assert api.post("/bip/v1/sessions", json={"profile": "work"}, headers=auth(token)).status_code == 200
    assert api.post("/bip/v1/sessions", json={"devtools": True}, headers=auth(token)).status_code == 403
    cdp, _ = new_key(api, scopes={"cdp": True})
    assert api.post("/bip/v1/sessions", json={"devtools": True}, headers=auth(cdp)).status_code == 200


def test_read_only_key_cannot_click(api):
    token, _ = new_key(api, scopes={"act": False})
    sid = api.post("/bip/v1/sessions", json={}, headers=auth(token)).json()["id"]
    ok = api.post(f"/bip/v1/sessions/{sid}/act", json={"action": "read"}, headers=auth(token))
    assert ok.status_code == 200
    r = api.post(f"/bip/v1/sessions/{sid}/act", json={"action": "click", "args": {"ref": 3}}, headers=auth(token))
    assert r.status_code == 403


def test_private_addresses_blocked(api):
    token, _ = new_key(api)
    sid = api.post("/bip/v1/sessions", json={}, headers=auth(token)).json()["id"]
    for url in ("http://127.0.0.1:7860/api/state", "http://192.168.1.1", "file:///etc/passwd"):
        r = api.post(f"/bip/v1/sessions/{sid}/act", json={"action": "open", "args": {"url": url}}, headers=auth(token))
        assert r.status_code == 403, url


def test_consequential_needs_scope_and_offers_a_person_link(api, monkeypatch):
    from argus.bip import policy

    monkeypatch.setattr(policy, "review", lambda tool, args, meta, host, tainted, bcfg:
                        ("ask", "click \"Buy now\" on example.com") if meta and meta.get("name") == "Buy now" else None)
    token, _ = new_key(api)
    sid = api.post("/bip/v1/sessions", json={}, headers=auth(token)).json()["id"]
    r = api.post(f"/bip/v1/sessions/{sid}/act", json={"action": "click", "args": {"ref": 9}}, headers=auth(token))
    assert r.status_code == 403 and "/watch/" in r.json()["person_url"]
    assert not [a for a in FakeBIP.world["acts"] if a[2] == "click"]
    assert api.post(f"/bip/v1/sessions/{sid}/act", json={"action": "click", "args": {"ref": 2}}, headers=auth(token)).status_code == 200
    bold, _ = new_key(api, scopes={"consequential": True})
    sid2 = api.post("/bip/v1/sessions", json={}, headers=auth(bold)).json()["id"]
    assert api.post(f"/bip/v1/sessions/{sid2}/act", json={"action": "click", "args": {"ref": 9}}, headers=auth(bold)).status_code == 200


def test_never_types_passwords(api, monkeypatch):
    token, _ = new_key(api, untrusted=False)
    sid = api.post("/bip/v1/sessions", json={}, headers=auth(token)).json()["id"]
    monkeypatch.setattr(FakeBIP, "ref_meta", lambda self, sid, ref: {"role": "textbox", "name": "Password", "password": True})
    r = api.post(f"/bip/v1/sessions/{sid}/act", json={"action": "type", "args": {"ref": 4, "text": "hunter2"}}, headers=auth(token))
    assert r.status_code == 403


def test_actions_are_audited(api, monkeypatch):
    from argus import security, skills
    from argus.bip import policy

    monkeypatch.setattr(policy, "review", lambda *a: ("deny", "nope"))
    token, _ = new_key(api)
    sid = api.post("/bip/v1/sessions", json={}, headers=auth(token)).json()["id"]
    api.post(f"/bip/v1/sessions/{sid}/act", json={"action": "click", "args": {"ref": 1}}, headers=auth(token))
    events = [e["event"] for e in security.AuditLog(skills.store()).entries()]
    assert "browser_api_key_created" in events and "browser_api_session" in events and "browser_api_refused" in events


# ------------------------------------------------------------------ CAPTCHAs: a person solves them

def test_human_check_returns_a_solve_link_and_never_retries(api):
    FakeBIP.world["check"] = "reCAPTCHA"
    token, _ = new_key(api)
    sid = api.post("/bip/v1/sessions", json={}, headers=auth(token)).json()["id"]
    r = api.post(f"/bip/v1/sessions/{sid}/act", json={"action": "open", "args": {"url": "https://example.com"}}, headers=auth(token)).json()
    assert r["human_check"]["kind"] == "reCAPTCHA" and "/watch/" in r["solve_url"]
    assert [a[2] for a in FakeBIP.world["acts"]].count("open") == 1


def test_extract_stops_at_a_human_check(api):
    FakeBIP.world["check"] = "hCaptcha"
    token, _ = new_key(api)
    r = api.post("/bip/v1/extract", json={"url": "https://example.com"}, headers=auth(token)).json()
    assert not r["ok"] and r["human_check"]["kind"] == "hCaptcha" and r["session"] and r["solve_url"]


def test_engine_pauses_and_refuses_agents_until_handed_back(isolated):
    from argus import skills
    from argus.bip.engine import Engine, Session

    eng = Engine(isolated["data_dir"], isolated, skills.store())
    s = Session("abcdef123456", "chat-1", "t", "default", "auto", True)
    eng.sessions[s.id] = s

    class Page:
        url = "https://shop.example/checkout"

        def is_closed(self):
            return False
    s.page = Page()
    msg = eng._paused_for_check(s, ["reCAPTCHA"])
    assert s.status == "paused" and s.waiting_for == "reCAPTCHA on shop.example"
    assert "never solves" in msg
    with pytest.raises(BipError, match="solve"):
        eng._claim(s, "chat-1")


# ------------------------------------------------------------------ direct connection: pacing and backoff

def test_pacing_spaces_page_loads_per_site(isolated):
    from argus import skills
    from argus.bip.engine import Engine

    eng = Engine(isolated["data_dir"], isolated, skills.store())
    eng._gap = lambda: 0.2

    async def go():
        t0 = time.monotonic()
        await eng._pace("https://a.example/1")
        await eng._pace("https://a.example/2")
        await eng._pace("https://b.example/1")  # another site: no wait
        return time.monotonic() - t0
    took = asyncio.run(go())
    assert 0.15 < took < 0.6


def test_backoff_after_429(isolated):
    from argus import skills
    from argus.bip.engine import Engine

    eng = Engine(isolated["data_dir"], isolated, skills.store())
    eng._cool_down("https://busy.example/x", 429, "120")
    with pytest.raises(BipError, match="429"):
        asyncio.run(eng._pace("https://busy.example/y"))
    asyncio.run(eng._pace("https://other.example/"))  # other sites unaffected
    eng._cool_down("https://busy2.example/", 503, "")  # no Retry-After: a default pause
    assert eng.site_cool["busy2.example"][0] > time.time() + 20


# ------------------------------------------------------------------ extract / crawl / search

def test_extract_returns_markdown_and_closes(api):
    token, _ = new_key(api)
    r = api.post("/bip/v1/scrape", json={"url": "https://example.com"}, headers=auth(token)).json()
    assert r["ok"] and r["title"] == "Example" and "# Hello" in r["content"] and r["links"][0]["url"].endswith("/a")
    assert all(s["status"] == "closed" for s in FakeBIP.world["sessions"].values())


def test_crawl_follows_robots(api, monkeypatch):
    import urllib.robotparser

    from argus.bip import gateway

    rp = urllib.robotparser.RobotFileParser()
    rp.parse(["User-agent: *", "Disallow: /a"])
    monkeypatch.setattr(gateway, "_robots", lambda url: rp)
    token, _ = new_key(api)
    r = api.post("/bip/v1/crawl", json={"url": "https://example.com/", "max_pages": 5}, headers=auth(token)).json()
    assert r["ok"] and len(r["pages"]) == 1
    assert r["skipped"] == [{"url": "https://example.com/a", "why": "robots.txt"}]


# ------------------------------------------------------------------ uploads and downloads

def test_upload_then_put_into_page(api, isolated):
    token, _ = new_key(api)
    sid = api.post("/bip/v1/sessions", json={}, headers=auth(token)).json()["id"]
    r = api.post(f"/bip/v1/sessions/{sid}/files", files={"file": ("../../cv.pdf", b"%PDF-1", "application/pdf")}, headers=auth(token))
    assert r.status_code == 200 and r.json()["file"] == "cv.pdf"
    ok = api.post(f"/bip/v1/sessions/{sid}/act", json={"action": "upload", "args": {"ref": 5, "file": "cv.pdf"}}, headers=auth(token))
    assert ok.status_code == 200
    path = FakeBIP.world["acts"][-1][3]["path"]
    assert path.replace("\\", "/").endswith(f"bip/uploads/{sid}/cv.pdf")
    bad = api.post(f"/bip/v1/sessions/{sid}/act", json={"action": "upload", "args": {"ref": 5, "file": "../../../etc/passwd"}}, headers=auth(token))
    assert bad.status_code == 400


def test_downloads_only_from_own_session(api, isolated):
    from pathlib import Path

    token, _ = new_key(api)
    sid = api.post("/bip/v1/sessions", json={}, headers=auth(token)).json()["id"]
    d = Path(isolated["data_dir"]) / "workspace" / "downloads"
    d.mkdir(parents=True, exist_ok=True)
    (d / "report.csv").write_text("a,b")
    (d / "secret.txt").write_text("not yours")
    FakeBIP.world["sessions"][sid]["downloads"] = ["report.csv"]
    assert api.get(f"/bip/v1/sessions/{sid}/downloads", headers=auth(token)).json() == {"files": ["report.csv"]}
    assert api.get(f"/bip/v1/sessions/{sid}/downloads/report.csv", headers=auth(token)).text == "a,b"
    assert api.get(f"/bip/v1/sessions/{sid}/downloads/secret.txt", headers=auth(token)).status_code == 404


# ------------------------------------------------------------------ MCP

def rpc(c, token, method, params=None, id_=1):
    return c.post("/mcp", json={"jsonrpc": "2.0", "id": id_, "method": method, "params": params or {}}, headers=auth(token)).json()


def test_mcp_lists_and_calls_tools(api):
    token, _ = new_key(api)
    init = rpc(api, token, "initialize", {"protocolVersion": "2025-06-18"})
    assert init["result"]["serverInfo"]["name"] == "argus-browser"
    names = [t["name"] for t in rpc(api, token, "tools/list")["result"]["tools"]]
    assert {"browser_open", "browser_click", "web_extract", "web_crawl", "web_search", "browser_link"} <= set(names)
    r = rpc(api, token, "tools/call", {"name": "browser_open", "arguments": {"url": "https://example.com"}})
    assert not r["result"]["isError"] and "did open" in r["result"]["content"][0]["text"]
    assert "untrusted" in r["result"]["content"][0]["text"].lower()
    assert api.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"}, headers=auth(token)).status_code == 202


def test_mcp_errors_are_tool_errors(api):
    token, _ = new_key(api, scopes={"act": False})
    r = rpc(api, token, "tools/call", {"name": "browser_click", "arguments": {"ref": 1}})
    assert r["result"]["isError"] and "read pages only" in r["result"]["content"][0]["text"]


# ------------------------------------------------------------------ shared-browser links

def test_view_link_shows_but_cannot_touch(api):
    from argus.bip import gateway

    token, _ = new_key(api)
    sid = api.post("/bip/v1/sessions", json={}, headers=auth(token)).json()["id"]
    url = api.post(f"/bip/v1/sessions/{sid}/links", json={"mode": "view"}, headers=auth(token)).json()["url"]
    t = url.rsplit("/", 1)[1]
    api.cookies.clear()  # someone without an Argus account
    assert api.get(f"/watch/{t}").status_code == 200
    assert api.get(f"/watch/{t}/frame").status_code == 200
    assert api.post(f"/watch/{t}/start", json={}, headers=H).status_code == 403
    assert gateway.link_info(t)["mode"] == "view"


def test_control_link_lets_a_person_solve_and_hand_back(api):
    token, _ = new_key(api)
    sid = api.post("/bip/v1/sessions", json={}, headers=auth(token)).json()["id"]
    url = api.post(f"/bip/v1/sessions/{sid}/links", json={"mode": "control"}, headers=auth(token)).json()["url"]
    t = url.rsplit("/", 1)[1]
    api.cookies.clear()
    assert api.post(f"/watch/{t}/start", json={}, headers=H).json()["status"] == "taken_over"
    assert api.post(f"/watch/{t}/input", json={"type": "click", "x": 10, "y": 20}, headers=H).status_code == 200
    assert api.post(f"/watch/{t}/input", json={"type": "open", "url": "https://evil.example"}, headers=H).status_code == 403
    assert api.post(f"/watch/{t}/input", json={"type": "click", "x": 1, "y": 1}).status_code == 403  # no CSRF header
    assert api.post(f"/watch/{t}/done", json={}, headers=H).json()["status"] == "active"
    assert api.get(f"/watch/{t}").status_code == 404  # used up


def test_links_expire(api, monkeypatch):
    from argus.bip import gateway

    url = gateway.make_link("abcdef123456", "control", minutes=1)
    t = url.rsplit("/", 1)[1]
    assert gateway.link_info(t)
    real = time.time
    monkeypatch.setattr(gateway.time, "time", lambda: real() + 120)
    assert gateway.link_info(t) is None
    assert gateway.link_info("x" * 500) is None


def test_link_tokens_are_stored_hashed(api):
    from argus import skills
    from argus.bip import gateway

    t = gateway.make_link("abcdef123456").rsplit("/", 1)[1]
    assert t not in str(skills.store().get("bip_links"))


def test_share_scope_off_means_no_links(api):
    FakeBIP.world["check"] = "reCAPTCHA"
    token, _ = new_key(api, scopes={"share": False})
    sid = api.post("/bip/v1/sessions", json={}, headers=auth(token)).json()["id"]
    assert api.post(f"/bip/v1/sessions/{sid}/links", json={}, headers=auth(token)).status_code == 403
    r = api.post(f"/bip/v1/sessions/{sid}/act", json={"action": "open", "args": {"url": "https://example.com"}}, headers=auth(token)).json()
    assert r["human_check"] and "solve_url" not in r


def test_daily_hours_limit(api, monkeypatch):
    from datetime import datetime

    token, k = new_key(api, limits={"hours_per_day": 1})
    day = datetime.now().strftime("%Y-%m-%d")
    monkeypatch.setattr(FakeBIP, "usage", lambda self, days=1: {day: {f"key-{k['id']}": {"browser_seconds": 3700}}})
    r = api.post("/bip/v1/sessions", json={}, headers=auth(token))
    assert r.status_code == 429 and "browser hours" in r.json()["error"]
    assert api.get("/bip/v1/usage", headers=auth(token)).json()["browser_hours_today"] == 1.028


def test_owner_makes_share_links_from_the_live_view(api):
    owner(api)
    sid = FakeBIP("owner").create()["id"]
    r = api.post(f"/api/browser/{sid}/link", json={"mode": "control"}, headers=H)
    assert r.status_code == 200 and "/watch/" in r.json()["url"] and r.json()["mode"] == "control"
    assert api.post("/api/browser/nothex/link", json={}, headers=H).status_code == 404


# ------------------------------------------------------------------ outcomes, ttl, idempotency, fields

def test_extract_says_when_the_page_is_a_block_not_content(api):
    FakeBIP.world["outcome"] = "blocked"
    token, _ = new_key(api)
    r = api.post("/bip/v1/extract", json={"url": "https://example.com"}, headers=auth(token)).json()
    assert not r["ok"] and r["outcome"] == "blocked" and "content" not in r
    assert all(s["status"] == "closed" for s in FakeBIP.world["sessions"].values())


def test_crawl_stops_knocking_when_refused(api, monkeypatch):
    from argus.bip import gateway

    monkeypatch.setattr(gateway, "_robots", lambda url: None)
    FakeBIP.world["outcome"] = "rate_limited"
    token, _ = new_key(api)
    r = api.post("/bip/v1/crawl", json={"url": "https://example.com/", "max_pages": 5}, headers=auth(token)).json()
    assert r["pages"] == [] and r["skipped"][0]["why"] == "rate_limited"
    assert sum(1 for a in FakeBIP.world["acts"] if a[2] == "open") == 1


def test_crawl_keeps_the_session_at_a_human_check(api, monkeypatch):
    from argus.bip import gateway

    monkeypatch.setattr(gateway, "_robots", lambda url: None)
    FakeBIP.world["check"] = "Cloudflare check"
    token, _ = new_key(api)
    r = api.post("/bip/v1/crawl", json={"url": "https://example.com/"}, headers=auth(token)).json()
    assert not r["ok"] and r["session"]
    assert FakeBIP.world["sessions"][r["session"]]["status"] != "closed"  # left open for the person to solve


def test_extract_with_fields(api):
    token, _ = new_key(api)
    r = api.post("/bip/v1/extract", json={"url": "https://example.com", "fields": {"price": ".price"}},
                 headers=auth(token)).json()
    assert r["ok"] and r["outcome"] == "content_ok" and r["data"]["price"] == "9 EUR"
    act = [a for a in FakeBIP.world["acts"] if a[2] == "fields"][0]
    assert act[3]["fields"] == {"price": ".price"}


def test_idempotency_key_returns_the_same_session(api):
    token, _ = new_key(api, limits={"sessions": 5})
    h = {**auth(token), "Idempotency-Key": "job-42"}
    a = api.post("/bip/v1/sessions", json={"ttl_minutes": 15}, headers=h).json()
    b = api.post("/bip/v1/sessions", json={"ttl_minutes": 15}, headers=h).json()
    c = api.post("/bip/v1/sessions", json={}, headers=auth(token)).json()
    assert a["id"] == b["id"] != c["id"]
    assert FakeBIP.world["sessions"][a["id"]]["ttl_minutes"] == 15
    other, _ = new_key(api, name="other")  # another key with the same Idempotency-Key gets its own
    d = api.post("/bip/v1/sessions", json={}, headers={**auth(other), "Idempotency-Key": "job-42"}).json()
    assert d["id"] != a["id"]


def test_temporary_reads_get_a_time_limit(api):
    token, _ = new_key(api)
    api.post("/bip/v1/extract", json={"url": "https://example.com"}, headers=auth(token))
    assert all(s["ttl_minutes"] == 30 for s in FakeBIP.world["sessions"].values())


def test_engine_outcomes_and_site_table(isolated):
    from argus import skills
    from argus.bip.engine import Engine, Session

    eng = Engine(isolated["data_dir"], isolated, skills.store())
    s = Session("abcdef123456", "chat-1", "t", "default", "auto", True)
    cases = [(200, [], True, "content_ok"), (403, [], True, "blocked"), (429, [], True, "rate_limited"),
             (404, [], True, "not_found"), (502, [], True, "server_error"), (200, ["reCAPTCHA"], True, "challenge"),
             (None, [], False, "error")]
    for status, check, ok, want in cases:
        s.doc = (status, "https://shop.example/") if status else None
        assert eng._outcome(s, ok, check, "https://shop.example/p") == want
    row = eng.sites()[0]
    assert row["host"] == "shop.example" and row["loads"] == 7 and row["blocked"] == 1
    assert row["ok_rate"] == round(1 / 7, 3)


def test_engine_closes_sessions_when_time_is_up(isolated):
    from argus import skills
    from argus.bip.engine import Engine, Session

    eng = Engine(isolated["data_dir"], isolated, skills.store())
    old = Session("aaaaaaaaaaaa", "k", "t", "", "auto", True)
    old.expires = time.time() - 1
    fresh = Session("bbbbbbbbbbbb", "k", "t", "", "auto", True)
    fresh.expires = time.time() + 600
    eng.sessions = {old.id: old, fresh.id: fresh}
    closed = []

    async def close(sid, save_profile=True):
        closed.append(sid)
    eng.close = close
    assert asyncio.run(eng.reap_expired()) == 1 and closed == [old.id]


def test_chrome_error_page_still_counts_as_the_sites_answer(isolated):
    """An empty 403 makes Chrome show its own error page (and goto fail): still 'blocked', under the real site."""
    from argus import skills
    from argus.bip.engine import Engine, Session

    eng = Engine(isolated["data_dir"], isolated, skills.store())
    s = Session("abcdef123456", "chat-1", "t", "default", "auto", True)
    s.doc = (403, "https://api.example/x")
    assert eng._outcome(s, False, [], "chrome-error://chromewebdata/") == "blocked"
    assert [r["host"] for r in eng.sites()] == ["api.example"]
