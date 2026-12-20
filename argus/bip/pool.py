"""A pool of browser workers: one main Argus spreads browser sessions over several Argus servers.

One Argus install runs up to browser.max_sessions browsers (200 at most, and memory decides before that). For more,
run extra Argus servers as workers (deploy/docker/compose.pool.yaml) and add them to the main Argus in
Settings > Browser API > Workers, or with ARGUS_POOL_WORKERS / ARGUS_POOL_KEY.

How it works:
- A worker is an ordinary Argus whose Browser API the main Argus calls with a key of the worker's (ARGUS_WORKER_KEY
  on the worker). The worker applies its own rules with that key, so a pooled session is never looser than a
  local one: the stricter of the two keys wins.
- Your keys and limits stay on the main Argus. When a key opens a session, the main Argus uses its own browser
  while it has room, then the worker with the most free room. Sessions that use saved sign-ins or DevTools always
  stay on the main Argus.
- The main Argus remembers which worker each session is on and passes every call for it through.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

STORE = "bip_workers"
MAP = "bip_pool_map"
_CAP: dict[str, tuple[float, dict]] = {}  # worker id -> (when, capacity)
CAP_TTL = 5.0


def _store():
    from .. import skills

    return skills.store()


class WorkerError(Exception):
    def __init__(self, msg: str, status: int = 502, body: dict | None = None):
        super().__init__(msg)
        self.status = status
        self.body = body or {}


class Worker:
    def __init__(self, rec: dict):
        self.id = rec["id"]
        self.name = rec.get("name") or rec["url"]
        self.url = rec["url"].rstrip("/")
        self.token = rec["token"]
        self.enabled = rec.get("enabled", True)
        self.from_env = rec.get("from_env", False)

    def call(self, method: str, path: str, body: dict | None = None, raw: bytes | None = None,
             content_type: str = "", timeout: float = 120, headers: dict | None = None):
        """One Browser API call on the worker. Returns parsed JSON, or bytes for images and files."""
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        h = {"Authorization": f"Bearer {self.token}", "Accept": "application/json", **(headers or {})}
        if data is not None:
            h["Content-Type"] = content_type or "application/json"
        req = urllib.request.Request(self.url + path, data=data, method=method, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                out = r.read()
                if "json" in (r.headers.get("content-type") or ""):
                    return json.loads(out or b"{}")
                return out
        except urllib.error.HTTPError as e:
            try:
                b = json.loads(e.read() or b"{}")
            except ValueError:
                b = {}
            raise WorkerError(b.get("error") or f"The worker {self.name} answered {e.code}.", e.code, b) from None
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise WorkerError(f"Can't reach the worker {self.name}: {getattr(e, 'reason', e)}", 502) from None

    def capacity(self, fresh: bool = False) -> dict:
        """{ok, live, max, free_mb, free}: how much room the worker has (cached for a few seconds)."""
        hit = _CAP.get(self.id)
        if hit and not fresh and time.time() - hit[0] < CAP_TTL:
            return hit[1]
        try:
            c = (self.call("GET", "/bip/v1/usage", timeout=6) or {}).get("capacity") or {}
            cap = {"ok": True, "live": int(c.get("live", 0)), "max": int(c.get("max", 0)), "free_mb": c.get("free_mb"),
                   "low_memory": bool(c.get("low_memory"))}
            cap["free"] = 0 if cap["low_memory"] else max(0, cap["max"] - cap["live"])
        except WorkerError as e:
            cap = {"ok": False, "error": str(e), "free": 0, "live": 0, "max": 0}
        _CAP[self.id] = (time.time(), cap)
        return cap

    def public(self) -> dict:
        return {"id": self.id, "name": self.name, "url": self.url, "enabled": self.enabled, "from_env": self.from_env,
                "hint": self.token[-4:]}


# --------------------------------------------------------------------------- the list of workers

def _env_workers() -> list[dict]:
    urls = [u.strip() for u in os.environ.get("ARGUS_POOL_WORKERS", "").split(",") if u.strip()]
    token = os.environ.get("ARGUS_POOL_KEY", "").strip()
    if not urls or not token:
        return []
    return [{"id": "env" + uuid.uuid5(uuid.NAMESPACE_URL, u).hex[:9], "name": urllib.parse.urlsplit(u).netloc or u,
             "url": u, "token": token, "enabled": True, "from_env": True} for u in urls]


def workers(enabled_only: bool = True) -> list[Worker]:
    rows = (_store().get(STORE, []) or []) + _env_workers()
    return [Worker(r) for r in rows if r.get("enabled", True) or not enabled_only]


def find(wid: str) -> Worker | None:
    return next((w for w in workers(False) if w.id == wid), None)


def url_ok(url: str) -> str:
    p = urllib.parse.urlsplit(url or "")
    if p.scheme not in ("http", "https") or not p.hostname:
        return "Give the worker's address, like https://worker1.example.com or http://worker1:7860."
    if p.path not in ("", "/") or p.query or p.fragment:
        return "Just the worker's address, without a path."
    return ""


def add(name: str, url: str, token: str) -> Worker:
    url = (url or "").strip().rstrip("/")
    why = url_ok(url)
    if why:
        raise ValueError(why)
    token = (token or "").strip()
    if not token.startswith("argus_bk_"):
        raise ValueError("Paste the worker's Browser API key (it starts with argus_bk_).")
    rec = {"id": secrets.token_hex(6), "name": re.sub(r"\s+", " ", (name or "").strip())[:60] or
           urllib.parse.urlsplit(url).netloc, "url": url, "token": token, "enabled": True}
    w = Worker(rec)
    w.call("GET", "/bip/v1/usage", timeout=10)  # check it works before saving
    _store().update(STORE, lambda rows: rows.append(rec), [])
    return w


def set_enabled(wid: str, on: bool) -> bool:
    def upd(rows):
        for r in rows:
            if r["id"] == wid:
                r["enabled"] = bool(on)
                return True
        return False
    return bool(_store().update(STORE, upd, []))


def remove(wid: str) -> bool:
    def upd(rows):
        n = len(rows)
        rows[:] = [r for r in rows if r["id"] != wid]
        return len(rows) != n
    return bool(_store().update(STORE, upd, []))


# --------------------------------------------------------------------------- which session is where

def remember(sid: str, worker: Worker, key_id: str) -> None:
    def upd(m):
        now = time.time()
        for k in [k for k, v in m.items() if v.get("closed") and now - v["closed"] > 86400 * 2]:
            m.pop(k, None)
        m[sid] = {"worker": worker.id, "key": key_id, "t0": now}
    _store().update(MAP, upd, {})


def where(sid: str) -> tuple[Worker | None, dict | None]:
    e = (_store().get(MAP, {}) or {}).get(sid)
    if not e or e.get("closed"):
        return None, None
    return find(e["worker"]), e


def mark_closed(sid: str) -> None:
    def upd(m):
        if sid in m and not m[sid].get("closed"):
            m[sid]["closed"] = time.time()
    _store().update(MAP, upd, {})


def open_for(key_id: str) -> dict[str, dict]:
    return {sid: e for sid, e in (_store().get(MAP, {}) or {}).items() if e["key"] == key_id and not e.get("closed")}


def seconds_today(key_id: str) -> float:
    """Browser time this key used on workers today (from the main Argus' own record)."""
    start = time.mktime(time.localtime()[:3] + (0, 0, 0, 0, 0, -1))
    now = time.time()
    total = 0.0
    for e in (_store().get(MAP, {}) or {}).values():
        if e["key"] != key_id:
            continue
        a, b = max(e["t0"], start), (e.get("closed") or now)
        total += max(0.0, b - a)
    return total


def pick(local_free: int, need_local: bool = False) -> Worker | None:
    """The worker to use, or None for this Argus: this Argus while it has room, then the roomiest worker."""
    if need_local or local_free > 0:
        return None
    best, room = None, 0
    for w in workers():
        c = w.capacity()
        if c.get("ok") and c["free"] > room:
            best, room = w, c["free"]
    return best


def multipart(field: str, filename: str, data: bytes) -> tuple[bytes, str]:
    boundary = "argus" + secrets.token_hex(12)
    safe = re.sub(r'["\r\n\\]', "_", filename)
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{field}\"; filename=\"{safe}\"\r\n"
            f"Content-Type: application/octet-stream\r\n\r\n").encode() + data + f"\r\n--{boundary}--\r\n".encode()
    return body, f"multipart/form-data; boundary={boundary}"
