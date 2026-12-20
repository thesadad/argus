"""Signed agent identity (Web Bot Auth), lite (low-memory) reading, the memory guard and the worker pool.
No real browser or network: fakes stand in (live checks: crawltest.com answered 401 'unknown key' to a signed request)."""

import asyncio
import base64
import time

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import load_pem_private_key

from argus.bip import botauth
from argus.bip.engine import BipError

from test_browser_api import H, FakeBIP, api, auth, new_key, owner  # noqa: F401  (fixtures)

# RFC 9421 test-key-ed25519, and the key id Cloudflare's docs show for it
PEM = b"""-----BEGIN PRIVATE KEY-----
MC4CAQAwBQYDK2VwBCIEIJ+DYvh6SEqVTm50DFtMDoQikTmiCqirVv9mWG9qfSnF
-----END PRIVATE KEY-----"""


def test_key_id_matches_the_published_test_vector():
    ident = botauth.Identity(load_pem_private_key(PEM, None))
    assert ident.x == "JrQLj5P_89iXES9-vFgrIy29clF9CC_oPPsw3c5D0bs"
    assert ident.keyid == "poqkLGiymh_W0uP6PZFw-dvez3QJT5SolqXBCW38r0U"


def test_signed_requests_verify_only_for_their_site_and_time():
    ident = botauth.Identity(Ed25519PrivateKey.generate())
    h = botauth.request_headers(ident, "https://shop.example:8443/a?b=1", "https://argus.example.com")
    assert h["Signature-Agent"] == '"https://argus.example.com"'
    assert 'tag="web-bot-auth"' in h["Signature-Input"] and '("@authority" "signature-agent")' in h["Signature-Input"]
    assert botauth.verify(h, "https://shop.example:8443/other", [ident.jwk]) == ""
    assert botauth.verify(h, "https://shop.example/", [ident.jwk]) == "bad signature"  # port is part of @authority
    assert botauth.verify(h, "https://shop.example:8443/", [ident.jwk], now=time.time() + 120) == "expired"
    other = botauth.Identity(Ed25519PrivateKey.generate())
    assert botauth.verify(h, "https://shop.example:8443/", [other.jwk]) == "unknown key"


def test_agent_address_must_be_https_origin():
    assert botauth.agent_url_ok("https://argus.example.com") == ""
    assert "https" in botauth.agent_url_ok("http://argus.example.com")
    assert "path" in botauth.agent_url_ok("https://argus.example.com/x")


def test_key_is_made_once_and_kept(isolated):
    from argus import skills

    a = botauth.identity(skills.store())
    b = botauth.identity(skills.store())
    assert a.keyid == b.keyid and "d" not in a.jwk


def test_directory_is_off_until_switched_on_then_signed(api):
    from argus import skills

    assert api.get("/.well-known/http-message-signatures-directory").status_code == 404
    owner(api)
    r = api.patch("/api/browser/settings", json={"signed_agent": True}, headers=H)
    assert "https" in r.json()["error"]  # needs the address first
    assert "https" in api.patch("/api/browser/settings", json={"signed_agent_url": "http://x.example"}, headers=H).json()["error"]
    d = api.patch("/api/browser/settings", json={"signed_agent_url": "https://argus.example.com/"}, headers=H).json()
    assert d["signed_agent"]["url"] == "https://argus.example.com"
    d = api.patch("/api/browser/settings", json={"signed_agent": True}, headers=H).json()
    assert d["signed_agent"]["on"] and d["signed_agent"]["directory"].endswith(botauth.DIRECTORY_PATH)
    api.cookies.clear()
    r = api.get("/.well-known/http-message-signatures-directory")  # public: no sign-in
    assert r.status_code == 200 and r.headers["content-type"].startswith(botauth.DIRECTORY_TYPE)
    key = r.json()["keys"][0]
    assert set(key) >= {"kty", "crv", "x"} and "d" not in key
    params = r.headers["signature-input"][len("sig1="):]
    assert params.startswith('("@authority";req)') and 'tag="http-message-signatures-directory"' in params
    base = f'"@authority";req: testserver\n"@signature-params": {params}'
    Ed25519PublicKey.from_public_bytes(base64.urlsafe_b64decode(key["x"] + "==")).verify(
        base64.b64decode(r.headers["signature"][6:-1]), base.encode())
    from argus import security

    assert "signed_agent_on" in [e["event"] for e in security.AuditLog(skills.store()).entries()]


class Req:
    def __init__(self, url, rtype="document", nav=False, home="https://news.example.com/", frame_top=True):
        self.url, self.resource_type, self._nav = url, rtype, nav
        self.headers = {"accept": "*/*"}
        page = type("P", (), {"main_frame": type("F", (), {"url": home})()})()
        self.frame = type("Fr", (), {"parent_frame": None if frame_top else object(), "page": page})()

    def is_navigation_request(self):
        return self._nav


class Route:
    def __init__(self, req):
        self.request = req
        self.done = None

    async def abort(self, why=""):
        self.done = ("abort", why)

    async def continue_(self, headers=None):
        self.done = ("continue", headers)


def _engine(isolated, monkeypatch=None):
    from argus import skills
    from argus.bip import policy
    from argus.bip.engine import Engine, Session

    if monkeypatch:  # the made-up site names here don't resolve; the site rules have their own tests
        monkeypatch.setattr(policy, "blocked_reason", lambda url, cfg: "")

    eng = Engine(isolated["data_dir"], isolated, skills.store())
    s = Session("abcdef123456", "k", "t", "", "auto", True)
    eng.sessions[s.id] = s
    return eng, s


def test_engine_signs_requests_when_switched_on(isolated, monkeypatch):
    from argus import skills

    eng, s = _engine(isolated, monkeypatch)
    r = Route(Req("https://shop.example/p"))
    asyncio.run(eng._route(s, r))
    assert r.done == ("continue", None)  # off by default: nothing added
    skills.store().put("browser_settings", {"signed_agent": True, "signed_agent_url": "https://argus.example.com"})
    r = Route(Req("https://shop.example/p"))
    asyncio.run(eng._route(s, r))
    h = r.done[1]
    assert h["accept"] == "*/*" and h["Signature-Agent"] == '"https://argus.example.com"'
    assert botauth.verify(h, "https://shop.example/p", [botauth.identity(skills.store()).jwk]) == ""


def test_lite_skips_heavy_and_other_sites_requests_but_never_navigation(isolated, monkeypatch):
    eng, s = _engine(isolated, monkeypatch)
    s.lite = True
    cases = [(Req("https://news.example.com/a.jpg", "image"), "abort"),
             (Req("https://fonts.example.net/f.woff2", "font"), "abort"),
             (Req("https://ads.tracker.example/x.js", "script"), "abort"),
             (Req("https://static.news.example.com/app.js", "script"), "continue"),  # same site
             (Req("https://elsewhere.example.org/", "document", nav=True), "continue")]  # following a link
    for req, want in cases:
        r = Route(req)
        asyncio.run(eng._route(s, r))
        assert r.done[0] == want, req.url
    s.lite = False
    r = Route(Req("https://ads.tracker.example/x.js", "script"))
    asyncio.run(eng._route(s, r))
    assert r.done[0] == "continue"


def test_site_of_handles_country_domains():
    from argus.bip.engine import site_of

    assert site_of("https://www.bbc.co.uk/news") == "bbc.co.uk" == site_of("https://static.files.bbc.co.uk/x")
    assert site_of("https://a.b.example.com/") == "example.com"


def test_memory_guard_says_no_when_nothing_can_be_paused(isolated, monkeypatch):
    from argus.bip import engine as eng_mod

    eng, s = _engine(isolated)
    s.status = "suspended"
    monkeypatch.setattr(eng_mod, "free_mb", lambda: 200)
    with pytest.raises(BipError, match="memory"):
        asyncio.run(eng._make_live(s))
    assert eng.host_m["refused_memory"] == 1


def test_temporary_reads_are_lite_and_retry_in_full_when_empty(api):
    token, _ = new_key(api)
    r = api.post("/bip/v1/extract", json={"url": "https://example.com"}, headers=auth(token)).json()
    assert r["ok"] and all(s["lite"] for s in FakeBIP.world["sessions"].values())
    FakeBIP.world["short_lite"] = True
    r = api.post("/bip/v1/extract", json={"url": "https://example.com"}, headers=auth(token)).json()
    assert r["ok"] and r["lite"] is False and "Body text" in r["content"]
    assert all(s["status"] == "closed" for s in FakeBIP.world["sessions"].values())


# ------------------------------------------------------------------ the pool

class FakeWorkers:
    """Stands in for worker servers: records calls, answers like a worker's Browser API."""
    def __init__(self):
        self.calls, self.n, self.free = [], 0, {"w1": 5, "w2": 9}
        self.fail_create = False
        self.opened: dict[str, list[str]] = {}

    def call(self, w, method, path, body=None, raw=None, content_type="", timeout=120, headers=None):
        from argus.bip import pool

        self.calls.append((w.name, method, path, body))
        if path == "/bip/v1/usage":
            return {"capacity": {"live": 10 - self.free[w.name], "max": 10, "free_mb": 3000}}
        if method == "POST" and path == "/bip/v1/sessions":
            if self.fail_create:
                raise pool.WorkerError("full", 409)
            self.n += 1
            sid = f"{self.n:012x}".replace("0", "c")
            self.opened.setdefault(w.name, []).append(sid)
            return {"id": sid, "status": "active", "owner": "key-x"}
        if path.endswith("/act"):
            if body["action"] == "click" and body["args"].get("ref") == 9:
                raise pool.WorkerError("Argus asks a person before it would buy", 403,
                                       {"needs_person": "buy", "person_url": "http://w/watch/t"})
            return {"ok": True, "text": f"did {body['action']} on {w.name}"}
        if method == "GET" and path == "/bip/v1/sessions":
            return [{"id": sid, "status": "active"} for sid in self.opened.get(w.name, [])]
        if method == "GET" and path.startswith("/bip/v1/sessions/"):
            return {"id": path.rsplit("/", 1)[1], "status": "active"}
        if method == "DELETE":
            return {"id": path.rsplit("/", 1)[1], "status": "closed"}
        if path == "/bip/v1/extract":
            return {"ok": True, "content": f"read on {w.name}"}
        return {}


@pytest.fixture
def pooled(api, monkeypatch):
    from argus import skills
    from argus.bip import pool

    fw = FakeWorkers()
    monkeypatch.setattr(pool.Worker, "call", lambda self, *a, **k: fw.call(self, *a, **k))
    pool._CAP.clear()
    skills.store().put(pool.STORE, [{"id": "aaaaaaaaaaaa", "name": "w1", "url": "http://w1:7860", "token": "argus_bk_x"},
                                    {"id": "bbbbbbbbbbbb", "name": "w2", "url": "http://w2:7860", "token": "argus_bk_y"}])
    return fw


def test_sessions_open_here_while_there_is_room(api, pooled):
    token, _ = new_key(api)
    r = api.post("/bip/v1/sessions", json={}, headers=auth(token)).json()
    assert "worker" not in r and r["id"] in FakeBIP.world["sessions"]


def test_full_here_goes_to_roomiest_worker_and_calls_follow(api, pooled):
    from argus.bip import pool

    FakeBIP.world["live"] = 10  # this Argus is full
    token, _ = new_key(api, limits={"sessions": 10})
    r = api.post("/bip/v1/sessions", json={"ttl_minutes": 5}, headers=auth(token)).json()
    assert r["worker"] == "w2" and pool.where(r["id"])[1]
    sid = r["id"]
    a = api.post(f"/bip/v1/sessions/{sid}/act", json={"action": "open", "args": {"url": "https://example.com"}},
                 headers=auth(token)).json()
    assert a["text"] == "did open on w2"
    other, _ = new_key(api, name="other")  # another key can't reach it
    assert api.post(f"/bip/v1/sessions/{sid}/act", json={"action": "snapshot"}, headers=auth(other)).status_code == 404
    assert api.delete(f"/bip/v1/sessions/{sid}", headers=auth(token)).json()["status"] == "closed"
    assert pool.where(sid) == (None, None)


def test_workers_rules_and_person_links_pass_through(api, pooled):
    FakeBIP.world["live"] = 10
    token, _ = new_key(api)
    sid = api.post("/bip/v1/sessions", json={}, headers=auth(token)).json()["id"]
    r = api.post(f"/bip/v1/sessions/{sid}/act", json={"action": "click", "args": {"ref": 9}}, headers=auth(token))
    assert r.status_code == 403 and r.json()["person_url"] == "http://w/watch/t"
    ro, _ = new_key(api, name="ro", scopes={"act": False})
    sid2 = api.post("/bip/v1/sessions", json={}, headers=auth(ro)).json()["id"]
    r = api.post(f"/bip/v1/sessions/{sid2}/act", json={"action": "click", "args": {"ref": 1}}, headers=auth(ro))
    assert r.status_code == 403 and not any(c[2].endswith("/act") and c[3]["action"] == "click" and c[3]["args"] == {"ref": 1}
                                            for c in pooled.calls)


def test_sign_ins_and_devtools_stay_here(api, pooled):
    FakeBIP.world["live"] = 10
    token, _ = new_key(api, profiles=["work"], scopes={"cdp": True})
    r = api.post("/bip/v1/sessions", json={"profile": "work"}, headers=auth(token)).json()
    assert "worker" not in r
    r = api.post("/bip/v1/sessions", json={"devtools": True}, headers=auth(token)).json()
    assert "worker" not in r


def test_worker_that_says_no_falls_back_here(api, pooled):
    FakeBIP.world["live"] = 10
    pooled.fail_create = True
    token, _ = new_key(api)
    r = api.post("/bip/v1/sessions", json={}, headers=auth(token)).json()
    assert "worker" not in r and r["id"] in FakeBIP.world["sessions"]


def test_reads_go_to_a_worker_when_full(api, pooled):
    FakeBIP.world["live"] = 10
    token, _ = new_key(api)
    r = api.post("/bip/v1/extract", json={"url": "https://example.com"}, headers=auth(token)).json()
    assert r["content"] == "read on w2" and r["worker"] == "w2" and not FakeBIP.world["sessions"]


def test_key_limits_count_pooled_sessions(api, pooled):
    FakeBIP.world["live"] = 10
    token, _ = new_key(api, limits={"sessions": 1})
    first = api.post("/bip/v1/sessions", json={}, headers=auth(token)).json()
    assert first["worker"] == "w2"
    listed = api.get("/bip/v1/sessions", headers=auth(token)).json()
    assert [s["id"] for s in listed] == [first["id"]] and listed[0]["worker"] == "w2"
    r = api.post("/bip/v1/sessions", json={}, headers=auth(token))
    assert r.status_code == 429


def test_owner_manages_workers(api, monkeypatch):
    from argus.bip import pool

    monkeypatch.setattr(pool.Worker, "call", lambda self, *a, **k: {"capacity": {"live": 1, "max": 10}})
    owner(api)
    assert "argus_bk_" in api.post("/api/bip/workers", json={"url": "http://w1:7860", "key": "nope"}, headers=H).json()["error"]
    assert "address" in api.post("/api/bip/workers", json={"url": "ftp://w1", "key": "argus_bk_x"}, headers=H).json()["error"]
    w = api.post("/api/bip/workers", json={"name": "w1", "url": "http://w1:7860/", "key": "argus_bk_x"}, headers=H).json()["worker"]
    assert w["url"] == "http://w1:7860" and "token" not in w
    rows = api.get("/api/bip/workers").json()["workers"]
    assert rows[0]["capacity"]["free"] == 9 and "token" not in rows[0]
    assert api.patch(f"/api/bip/workers/{w['id']}", json={"enabled": False}, headers=H).json()["ok"]
    assert pool.workers() == []
    assert api.delete(f"/api/bip/workers/{w['id']}", headers=H).json()["ok"]


def test_worker_key_from_environment(isolated, monkeypatch):
    from argus.bip import keys

    monkeypatch.setenv("ARGUS_WORKER_KEY", "argus_bk_" + "x" * 20)
    with pytest.raises(ValueError):
        keys.ensure_env_key()
    tok = "argus_bk_" + "k" * 40
    monkeypatch.setenv("ARGUS_WORKER_KEY", tok)
    k = keys.ensure_env_key()
    assert keys.verify(tok)["id"] == k["id"] and k["limits"]["sessions"] == keys.MAX_SESSIONS
    assert not k["scopes"]["consequential"] and not k["scopes"]["cdp"] and k["profiles"] == []
    monkeypatch.delenv("ARGUS_WORKER_KEY")
    keys.ensure_env_key()
    assert keys.verify(tok) is None


def test_api_only_hosts_reach_the_api_and_nothing_else(api):
    from argus.webapp import server

    server.STATE["api_hosts"] = {"worker1:7860"}
    try:
        token, _ = new_key(api)
        h = {**auth(token), "Host": "worker1:7860"}
        assert api.get("/bip/v1/usage", headers=h).status_code == 200
        assert api.get("/", headers={"Host": "worker1:7860"}).status_code == 421
        assert api.get("/api/state", headers={"Host": "worker1:7860"}).status_code == 421
    finally:
        server.STATE["api_hosts"] = set()


def test_usage_reports_capacity_for_the_main_argus(api):
    token, _ = new_key(api)
    c = api.get("/bip/v1/usage", headers=auth(token)).json()["capacity"]
    assert c == {"live": 0, "max": 10, "free_mb": 4000, "low_memory": False, "free": 10}
