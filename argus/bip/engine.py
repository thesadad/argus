"""The BIP engine: browsers, sessions and everything that happens in them. Async Playwright, one event loop.

A session is one isolated browser context (its own cookies and tabs) that belongs to an agent:

    created -> active <-> paused (you) <-> taken_over (you drive it)
                 |  \\-> suspended (state saved, no browser resources; resumes where it was)
                 |  \\-> crashed (browser died; resumes automatically from the last saved state)
                 \\-> closed

- Lease: one agent at a time acts in a session. Each action renews a 10-minute lease; another agent is refused until
  it expires or is handed over (handoff). Paused or taken-over sessions refuse every agent until you let go.
- Profiles: saved sign-ins (cookies, local storage), encrypted in Argus' store. A session starts from a profile and,
  when it closes or suspends, writes its sign-ins back.
- Capacity: at most `browser.max_sessions` live contexts (default 10, up to 200; Settings → Browser, or ARGUS_MAX_SESSIONS). When full, the idlest session whose lease has
  expired is suspended to make room; otherwise the request waits up to 30 s, then is refused.
- Recording: every action is appended to sessions/<id>/events.jsonl with timings, the page before and after, a
  stable description of the element (role, name, CSS path) and, by default, a small screenshot. Replays re-run them.
- Metering: browser-seconds, actions, navigations, bytes, errors and screenshots per agent per day (usage.json).
- Human checks: when a page shows a CAPTCHA or bot check, the session pauses and you're notified. Argus never
  solves or gets around these itself: you solve it in live view (or through a sign-in link), then hand it back.
- Direct connection, no proxies: Argus paces itself per site (browser.site_gap_s, default 1 s between page loads on
  one site) and backs off when a site answers 429 or 503, for as long as its Retry-After asks.
- DevTools sessions (create(..., devtools=True)): a browser of its own, so Playwright or raw CDP can connect to it
  through the API without seeing any other session.
"""
from __future__ import annotations

import asyncio
import base64
import collections
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import time
import urllib.parse
from datetime import datetime
from pathlib import Path

from .. import security
from . import botauth, policy, scripts

LEASE_S = 600
WAIT_S = 30
FRAME_S = 15  # live view: keep streaming this long after the last viewer request
LIVE = ("active", "paused", "taken_over")
MAX_CAP = 200                                # browser.max_sessions can go this high on a big server
LITE_SKIP = ("image", "media", "font")      # what a reading-only (lite) session doesn't download


_TWO_LEVEL = {"co", "com", "org", "net", "gov", "ac", "edu", "or", "ne", "go"}


def site_of(url: str) -> str:
    """The site a URL belongs to (example.co.uk for www.example.co.uk), roughly the registrable domain."""
    labels = (urllib.parse.urlsplit(url).hostname or "").lower().split(".")
    n = 3 if len(labels) >= 3 and len(labels[-1]) == 2 and labels[-2] in _TWO_LEVEL else 2
    return ".".join(labels[-n:])


def free_mb() -> int | None:
    """Memory this computer can still give out, in MB (None if unknown). Linux, macOS and Windows."""
    try:
        if os.path.exists("/proc/meminfo"):
            with open("/proc/meminfo") as f:
                for line in f:
                    if line.startswith("MemAvailable:"):
                        return int(line.split()[1]) // 1024
        if sys.platform == "darwin":
            out = subprocess.run(["vm_stat"], capture_output=True, text=True, timeout=3).stdout
            page = int(re.search(r"page size of (\d+)", out).group(1))
            n = sum(int(m) for k, m in re.findall(r"Pages (free|inactive|speculative|purgeable):\s+(\d+)", out))
            return n * page // 2**20
        if sys.platform == "win32":
            import ctypes

            class MS(ctypes.Structure):
                _fields_ = [("len", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong),
                            ("avail", ctypes.c_ulonglong)] + [(f"x{i}", ctypes.c_ulonglong) for i in range(5)]
            m = MS()
            m.len = ctypes.sizeof(MS)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return int(m.avail // 2**20)
    except Exception:
        return None
    return None
CHROMIUM = ("chrome", "msedge", "chromium")
CHECK_AFTER = ("open", "click", "click_xy", "type", "press", "back", "wait", "snapshot", "read")


class BipError(Exception):
    """Something the caller should be told in words (busy, paused, unknown session...)."""


def _now() -> float:
    return time.time()


def _safe_name(s: str) -> str:
    s = re.sub(r"[^a-z0-9_-]", "-", (s or "").lower())[:40].strip("-")
    return s or "default"


class Session:
    def __init__(self, sid: str, owner: str, name: str, profile: str, engine: str, headless: bool, task: str = ""):
        self.id, self.owner, self.name, self.profile, self.engine, self.headless, self.task = (
            sid, owner, name, profile, engine, headless, task)
        self.created = _now()
        self.status = "suspended"
        self.holder, self.lease_until = owner, 0.0
        self.ctx = None
        self.page = None
        self.urls: list[str] = []
        self.refs: dict[int, dict] = {}
        self.net: collections.deque = collections.deque(maxlen=200)
        self.console: collections.deque = collections.deque(maxlen=200)
        self.downloads: list[str] = []
        self.lock = asyncio.Lock()
        self.frame: bytes | None = None
        self.frame_t = 0.0
        self.viewer_until = 0.0
        self.cdp = None
        self.cast_page = None
        self.last_used = _now()
        self.live_since = 0.0
        self.step = 0
        self.saved_state_t = 0.0
        self.m = collections.Counter()  # this session's metrics
        self.load_ms: list[float] = []
        self.waiting_for = ""      # why it's paused for you (a CAPTCHA on a site, say)
        self.devtools = False      # its own browser that Playwright / CDP clients may connect to
        self.lite = False          # reading only: skip images, video and fonts (much less memory)
        self.dt_proc = None
        self.dt_port = 0
        self.dt_browser = None
        self.doc = None            # (status, url) of the last page the main tab loaded
        self.expires = 0.0         # close by itself at this time (0: never)

    def info(self) -> dict:
        return {"id": self.id, "name": self.name, "owner": self.owner, "holder": self.holder,
                "lease_left": max(0, int(self.lease_until - _now())), "status": self.status, "profile": self.profile,
                "engine": self.engine, "task": self.task, "url": self.page.url if self.page and not self.page.is_closed() else (self.urls[0] if self.urls else ""),
                "tabs": len([p for p in self.ctx.pages if not p.is_closed()]) if self.ctx else len(self.urls),
                "created": self.created, "last_used": self.last_used, "steps": self.step,
                "metrics": dict(self.m), "avg_load_ms": int(sum(self.load_ms) / len(self.load_ms)) if self.load_ms else None,
                "waiting_for": self.waiting_for, "devtools": self.devtools, "lite": self.lite,
                "expires": int(self.expires) if self.expires else None,
                "downloads": [os.path.basename(d) for d in self.downloads][-50:]}


class Engine:
    def __init__(self, data_dir: str | Path, cfg: dict, store=None):
        self.data = Path(data_dir)
        self.root = self.data / "bip"
        self.root.mkdir(parents=True, exist_ok=True)
        try:
            self.root.chmod(0o700)
        except OSError:
            pass
        self.cfg = cfg
        self.bcfg = policy.cfg_of(cfg)
        self.store = store
        self.pw = None
        self.browsers: dict[tuple[str, bool], object] = {}
        self.engine_used: dict[str, str] = {}
        self.sessions: dict[str, Session] = {}
        self.host_m = collections.Counter()
        self.usage = self._load_usage()
        self.site_next: dict[str, float] = {}   # host -> earliest next page load (pacing)
        self.site_cool: dict[str, tuple[float, str]] = {}  # host -> (until, why) after a 429 / 503
        self.site_stats: dict[str, collections.Counter] = {}  # host -> page outcomes (content_ok, blocked...)
        self._ident = None  # this install's signing key (signed agent identity), loaded when first needed
        self._load_sessions()

    # ------------------------------------------------------------------ config
    @property
    def max_sessions(self) -> int:
        n = self._settings().get("max_sessions") or os.environ.get("ARGUS_MAX_SESSIONS") or self.bcfg.get("max_sessions", 10)
        try:
            return max(1, min(MAX_CAP, int(n)))
        except (TypeError, ValueError):
            return 10

    def _settings(self) -> dict:
        """What you chose in Settings → Browser (overrides argus.yaml)."""
        try:
            return (self.store.get("browser_settings", {}) if self.store else {}) or {}
        except Exception:
            return {}

    def _downloads_dir(self) -> Path:
        d = self.data / "workspace" / "downloads"
        d.mkdir(parents=True, exist_ok=True)
        return d

    # ------------------------------------------------------------------ browsers
    async def start(self) -> None:
        if self.pw is None:
            from playwright.async_api import async_playwright

            self.pw = await async_playwright().start()

    async def stop(self) -> None:
        for s in list(self.sessions.values()):
            if s.status in LIVE:
                try:
                    await self.suspend(s.id, reason="host stopping")
                except Exception:
                    pass
        for b in list(self.browsers.values()):
            try:
                await b.close()
            except Exception:
                pass
        self.browsers.clear()
        self._save_usage()
        if self.pw:
            await self.pw.stop()
            self.pw = None

    def _kinds(self, engine: str) -> list[str | None]:
        e = (engine or self._settings().get("channel") or self.bcfg.get("engine") or "auto").lower()
        if e in ("firefox", "webkit"):
            return [e]
        if e == "chromium":
            return [None]
        if e in ("chrome", "msedge"):
            return [e]
        return ["chrome", "msedge", None]

    async def _browser(self, engine: str, headless: bool):
        await self.start()
        family = engine if engine in ("firefox", "webkit") else "chromium"
        key = (family, headless)
        b = self.browsers.get(key)
        if b is not None and b.is_connected():
            return b
        errors = []
        for kind in self._kinds(engine):
            try:
                if kind in ("firefox", "webkit"):
                    b = await getattr(self.pw, kind).launch(headless=headless)
                else:
                    b = await self.pw.chromium.launch(
                        channel=kind, headless=headless,
                        args=["--disable-blink-features=AutomationControlled", "--no-first-run",
                              "--no-default-browser-check"],
                        ignore_default_args=["--enable-automation"])
                self.engine_used[family] = kind or "chromium"
                break
            except Exception as e:
                errors.append(f"{kind or 'chromium'}: {str(e).strip().splitlines()[0][:200]}")
        else:
            (self.root / "launch-error.log").write_text(f"{datetime.now():%Y-%m-%d %H:%M:%S}\n" + "\n".join(errors))
            raise BipError("Couldn't start a browser. Install Google Chrome, or run `argus browser install`. "
                           f"Details: {' | '.join(errors)}")
        b.on("disconnected", lambda *_: self._crashed(key))
        self.browsers[key] = b
        self.host_m["launches"] += 1
        return b

    def _crashed(self, key) -> None:
        self.browsers.pop(key, None)
        for s in self.sessions.values():
            fam = s.engine if s.engine in ("firefox", "webkit") else "chromium"
            if (fam, s.headless) == key and s.status in LIVE:
                s.status, s.ctx, s.page, s.cdp = "crashed", None, None, None
                s.m["crashes"] += 1
                self.host_m["crashes"] += 1
                self._record(s, {"action": "crash", "ok": False, "error": "the browser stopped; resuming from the last saved state"})

    # ------------------------------------------------------------------ persistence
    def _sdir(self, sid: str) -> Path:
        d = self.root / "sessions" / sid
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _save_meta(self, s: Session) -> None:
        meta = {k: getattr(s, k) for k in ("id", "owner", "name", "profile", "engine", "headless", "task", "created",
                                           "status", "urls", "step", "devtools", "expires", "lite")}
        meta["metrics"] = dict(s.m)
        p = self._sdir(s.id) / "session.json"
        p.write_text(json.dumps(meta))

    def _load_sessions(self) -> None:
        base = self.root / "sessions"
        if not base.exists():
            return
        for f in base.glob("*/session.json"):
            try:
                m = json.loads(f.read_text())
            except (OSError, json.JSONDecodeError):
                continue
            if m.get("status") == "closed":
                continue
            s = Session(m["id"], m["owner"], m["name"], m["profile"], m["engine"], m.get("headless", True), m.get("task", ""))
            s.created, s.urls, s.step = m.get("created", _now()), m.get("urls", []), m.get("step", 0)
            s.devtools = bool(m.get("devtools"))
            s.expires = float(m.get("expires") or 0)
            s.lite = bool(m.get("lite"))
            s.m.update(m.get("metrics", {}))
            s.status = "suspended"  # the host restarted: everything resumes on demand
            self.sessions[s.id] = s

    def _state_key(self, kind: str, name: str) -> str:
        return f"bip_{kind}_{_safe_name(name)}"

    def _get_state(self, s: Session) -> dict | None:
        if not self.store:
            return None
        return self.store.get(self._state_key("session", s.id)) or (
            self.store.get(self._state_key("profile", s.profile)) if s.profile else None)

    async def _save_state(self, s: Session, to_profile: bool = False) -> None:
        if not (self.store and s.ctx):
            return
        try:
            state = await s.ctx.storage_state()
        except Exception:
            return
        self.store.put(self._state_key("session", s.id), state)
        if to_profile and s.profile:
            self.store.put(self._state_key("profile", s.profile), {**state, "_updated": _now()})
        s.saved_state_t = _now()

    def profiles(self) -> list[dict]:
        out = []
        for f in sorted((self.data / "store").glob("bip_profile_*")) if (self.data / "store").exists() else []:
            name = f.name.split(".")[0][len("bip_profile_"):]
            st = self.store.get(f"bip_profile_{name}") if self.store else None
            if st:
                sites = sorted({c.get("domain", "").lstrip(".") for c in st.get("cookies", [])})
                out.append({"name": name, "sites": sites[:40], "cookies": len(st.get("cookies", [])),
                            "updated": st.get("_updated")})
        return out

    def forget_profile(self, name: str) -> bool:
        if not self.store:
            return False
        key = self._state_key("profile", name)
        had = self.store.get(key) is not None
        self.store.put(key, None)
        return had

    # ------------------------------------------------------------------ usage metering
    def _load_usage(self) -> dict:
        try:
            return json.loads((self.root / "usage.json").read_text())
        except (OSError, json.JSONDecodeError):
            return {}

    def _save_usage(self) -> None:
        p = self.root / "usage.json"
        p.write_text(json.dumps(self.usage))
        try:
            p.chmod(0o600)
        except OSError:
            pass

    def _meter(self, agent: str, **counts) -> None:
        day = datetime.now().strftime("%Y-%m-%d")
        row = self.usage.setdefault(day, {}).setdefault(agent or "owner", {})
        for k, v in counts.items():
            row[k] = round(row.get(k, 0) + v, 2)

    def _meter_live_time(self, s: Session) -> None:
        if s.live_since:
            secs = _now() - s.live_since
            s.m["browser_seconds"] += int(secs)
            self._meter(s.holder or s.owner, browser_seconds=secs)
            s.live_since = _now() if s.status in LIVE else 0.0

    # ------------------------------------------------------------------ sessions
    def find(self, sid: str) -> Session:
        s = self.sessions.get(sid)
        if not s or s.status == "closed":
            raise BipError(f"No browser session {sid!r}. List them with browser_session(action='list').")
        return s

    def default_for(self, agent: str) -> Session | None:
        """The agent's own open session (the most recently used), if any."""
        mine = [s for s in self.sessions.values() if s.status != "closed" and (s.holder == agent or s.owner == agent)
                and (s.holder == agent or s.lease_until < _now())]
        return max(mine, key=lambda s: s.last_used) if mine else None

    async def create(self, owner: str, name: str = "", profile: str = "default", engine: str = "",
                     headless: bool | None = None, task: str = "", devtools: bool = False,
                     ttl_minutes: float = 0, lite: bool = False) -> Session:
        sid = secrets.token_hex(6)
        if headless is None:
            headless = bool(self.bcfg.get("headless", True))
        s = Session(sid, owner or "owner", name or f"{owner or 'owner'}-{sid[:4]}", _safe_name(profile) if profile else "",
                    (engine or self._settings().get("channel") or self.bcfg.get("engine") or "auto").lower(), headless, task)
        s.devtools = bool(devtools)
        s.lite = bool(lite)
        if ttl_minutes and float(ttl_minutes) > 0:
            s.expires = _now() + min(float(ttl_minutes), 7 * 24 * 60) * 60
        self.sessions[sid] = s
        await self._make_live(s)
        self._record(s, {"action": "create", "agent": owner, "ok": True, "profile": s.profile, "engine": s.engine})
        self.host_m["sessions_created"] += 1
        return s

    async def _make_live(self, s: Session) -> None:
        """Give a suspended or crashed session a browser context again (waiting for a free slot)."""
        if s.status in LIVE and s.ctx is not None:
            return
        deadline = _now() + WAIT_S
        while sum(1 for x in self.sessions.values() if x.status in LIVE) >= self.max_sessions:
            idle = [x for x in self.sessions.values() if x.status == "active" and x.lease_until < _now() and x is not s]
            if idle:
                await self.suspend(min(idle, key=lambda x: x.last_used).id, reason="making room")
                continue
            if _now() > deadline:
                self.host_m["refused_full"] += 1
                raise BipError(f"All {self.max_sessions} browser slots are busy. Try again shortly, or raise "
                               "browser.max_sessions.")
            self.host_m["queued"] += 1
            await asyncio.sleep(0.5)
        floor = int(self._settings().get("min_free_mb") or self.bcfg.get("min_free_mb", 700))
        free = free_mb()
        if free is not None and free < floor:
            idle = [x for x in self.sessions.values() if x.status == "active" and x.lease_until < _now() and x is not s]
            if idle:  # make room by pausing the idlest session (it resumes where it was)
                await self.suspend(min(idle, key=lambda x: x.last_used).id, reason="low memory")
            elif free < floor:
                self.host_m["refused_memory"] += 1
                raise BipError(f"This computer has only {free} MB of memory free (Argus keeps {floor} MB spare). "
                               "Close some sessions, add a worker (Settings > Browser API > Workers), or lower "
                               "Settings > Browser > Memory to keep free.")
        kw = {"viewport": {"width": 1280, "height": 860}, "accept_downloads": True, "locale": "en-US"}
        state = self._get_state(s)
        if state:
            kw["storage_state"] = {k: v for k, v in state.items() if not k.startswith("_")}
        if s.devtools:
            s.ctx = await self._devtools_context(s, kw.get("storage_state"))
        else:
            b = await self._browser(s.engine, s.headless)
            s.ctx = await b.new_context(**kw)
        s.ctx.set_default_timeout(15000)
        await s.ctx.route("**/*", lambda route: self._route(s, route))
        s.ctx.on("page", lambda p: self._watch(s, p))
        was_crashed = s.status == "crashed"
        s.status, s.live_since = "active", _now()
        urls = [u for u in s.urls if not policy.blocked_reason(u, self.bcfg)] or ["about:blank"]
        for u in urls:
            p = await s.ctx.new_page()
            if u != "about:blank":
                try:
                    await p.goto(u, wait_until="domcontentloaded", timeout=30000)
                except Exception:
                    pass
        s.page = s.ctx.pages[-1]
        if was_crashed:
            s.m["recoveries"] += 1
            self.host_m["recoveries"] += 1
        self._save_meta(s)

    async def _route(self, s: Session, route) -> None:
        url = route.request.url
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
        cached = policy._HOSTS.get(host)
        if cached and _now() - cached[0] < 300 and not (self.bcfg.get("allowed_domains") or self.bcfg.get("blocked_domains")):
            why = cached[1]
        else:  # may need DNS: off the event loop
            why = await asyncio.get_running_loop().run_in_executor(None, policy.blocked_reason, url, self.bcfg)
        if why:
            s.m["blocked_requests"] += 1
            s.net.append({"t": _now(), "method": route.request.method, "url": url[:300], "status": "blocked", "why": why})
            await route.abort("blockedbyclient")
            return
        if s.lite and self._lite_skip(route.request):
            s.m["lite_skipped"] += 1
            await route.abort("blockedbyclient")
            return
        signer = self._signer()
        if signer and url.startswith(("https://", "http://")):
            ident, agent_url = signer
            headers = {**route.request.headers, **botauth.request_headers(ident, url, agent_url)}
            await route.continue_(headers=headers)
        else:
            await route.continue_()

    @staticmethod
    def _lite_skip(req) -> bool:
        """Lite (reading-only) sessions skip images, video, fonts and other sites' requests (ads, trackers,
        widgets): on a news site that's about three quarters of the memory. Page navigations always go through."""
        if req.resource_type in LITE_SKIP:
            return True
        try:
            if req.is_navigation_request() and req.frame.parent_frame is None:
                return False
            home = req.frame.page.main_frame.url
        except Exception:
            return False
        return home.startswith("http") and site_of(req.url) != site_of(home)

    def _signer(self):
        """(identity, agent address) when Settings > Browser > Sign requests as this Argus is on."""
        st = self._settings()
        agent_url = str(st.get("signed_agent_url") or "").strip()
        if not st.get("signed_agent") or botauth.agent_url_ok(agent_url) or not self.store:
            return None
        if self._ident is None:
            self._ident = botauth.identity(self.store)
        return self._ident, agent_url.rstrip("/")

    def _watch(self, s: Session, page) -> None:
        starts: dict = {}

        def on_request(r):
            starts[r] = _now()

        def on_response(r):
            t0 = starts.pop(r.request, None)
            if r.status in (429, 503) and r.request.resource_type == "document":
                self._cool_down(r.url, r.status, r.headers.get("retry-after", ""))
            size = int(r.headers.get("content-length") or 0)
            s.m["bytes_in"] += size
            self._meter(s.holder or s.owner, bytes_in=size)
            if r.request.resource_type == "document":
                try:
                    if r.frame.parent_frame is None:
                        s.doc = (r.status, r.url)
                except Exception:
                    pass
            s.net.append({"t": _now(), "method": r.request.method, "url": r.url[:300], "status": r.status,
                          "type": r.request.resource_type, "size": size,
                          "ms": int((_now() - t0) * 1000) if t0 else None})

        def on_failed(r):
            starts.pop(r, None)
            s.net.append({"t": _now(), "method": r.method, "url": r.url[:300], "status": "failed",
                          "why": (r.failure or "")[:120], "type": r.resource_type})

        async def on_download(d):
            why = policy.download_reason(d.suggested_filename, None, self.bcfg)
            if why:
                await d.cancel()
                self._record(s, {"action": "download", "ok": False, "error": why})
                return
            name = re.sub(r"[^\w.\- ]", "_", d.suggested_filename)[:120] or "download"
            dest = self._downloads_dir() / name
            try:
                await d.save_as(str(dest))
            except Exception as e:
                self._record(s, {"action": "download", "ok": False, "error": str(e)[:200]})
                return
            why = policy.download_reason(name, dest.stat().st_size, self.bcfg)
            if why:
                dest.unlink(missing_ok=True)
                self._record(s, {"action": "download", "ok": False, "error": why})
                return
            s.downloads.append(str(dest))
            s.m["downloads"] += 1
            self._record(s, {"action": "download", "ok": True, "file": name})

        page.on("request", on_request)
        page.on("response", on_response)
        page.on("requestfailed", on_failed)
        page.on("console", lambda m: s.console.append({"t": _now(), "type": m.type, "text": m.text[:500]}))
        page.on("pageerror", lambda e: s.console.append({"t": _now(), "type": "pageerror", "text": str(e)[:500]}))
        page.on("dialog", lambda d: asyncio.ensure_future(d.dismiss()))  # alerts and confirms never block an agent
        page.on("download", lambda d: asyncio.ensure_future(on_download(d)))

    async def suspend(self, sid: str, reason: str = "") -> dict:
        s = self.find(sid)
        if s.status not in LIVE and s.status != "crashed":
            return s.info()
        if s.ctx:
            s.urls = [p.url for p in s.ctx.pages if not p.is_closed() and p.url != "about:blank"][:8]
            await self._save_state(s, to_profile=True)
            await self._stop_cast(s)
            try:
                await s.ctx.close()
            except Exception:
                pass
        await self._stop_devtools(s)
        self._meter_live_time(s)
        s.ctx, s.page, s.status, s.refs, s.live_since = None, None, "suspended", {}, 0.0
        self._record(s, {"action": "suspend", "ok": True, "reason": reason})
        self._save_meta(s)
        return s.info()

    async def close(self, sid: str, save_profile: bool = True) -> dict:
        s = self.find(sid)
        if s.ctx:
            await self._save_state(s, to_profile=save_profile)
            await self._stop_cast(s)
            try:
                await s.ctx.close()
            except Exception:
                pass
        await self._stop_devtools(s)
        self._meter_live_time(s)
        s.ctx, s.page, s.status, s.waiting_for = None, None, "closed", ""
        if self.store:
            self.store.put(self._state_key("session", s.id), None)
        self._record(s, {"action": "close", "ok": True})
        self._save_meta(s)
        self._save_usage()
        return s.info()

    # ------------------------------------------------------------------ leases, handoff, human control
    def _claim(self, s: Session, agent: str) -> None:
        if s.status == "paused" and s.waiting_for:
            raise BipError(f"Waiting for the owner to solve a {s.waiting_for}. Wait (browser_wait) until they hand it back; "
                           "don't try another way past it.")
        if s.status == "paused":
            raise BipError("Paused by the owner. Wait (browser_wait) or ask_owner; don't work around it.")
        if s.status == "taken_over":
            raise BipError("The owner is controlling this browser right now. Wait (browser_wait) until they hand it back.")
        if s.holder and s.holder != agent and s.lease_until > _now():
            raise BipError(f"This browser session is in use by {s.holder} for another {int(s.lease_until - _now())} s. "
                           "Ask them to hand it over (browser_session handoff), or open your own session.")
        if s.holder != agent:
            self._record(s, {"action": "lease", "agent": agent, "ok": True, "from": s.holder})
        s.holder, s.lease_until, s.last_used = agent, _now() + LEASE_S, _now()

    async def handoff(self, sid: str, from_agent: str, to_agent: str, note: str = "") -> dict:
        s = self.find(sid)
        if s.holder not in (from_agent, "", None) and s.lease_until > _now() and from_agent != "owner":
            raise BipError(f"Only {s.holder} (or the owner) can hand this session over.")
        await self._save_state(s)
        s.holder, s.lease_until = to_agent, _now() + LEASE_S
        self._record(s, {"action": "handoff", "agent": from_agent, "to": to_agent, "note": note[:300], "ok": True})
        self._save_meta(s)
        return s.info()

    async def release(self, sid: str, agent: str) -> dict:
        s = self.find(sid)
        if s.holder == agent:
            s.lease_until = 0.0
            self._record(s, {"action": "release", "agent": agent, "ok": True})
        return s.info()

    async def set_status(self, sid: str, status: str, by: str = "owner") -> dict:
        """You pause, resume, take over or hand back a session (live view)."""
        s = self.find(sid)
        if status not in ("active", "paused", "taken_over"):
            raise BipError("status must be active, paused or taken_over")
        if s.status not in LIVE:
            await self._make_live(s)
        prev, s.status = s.status, status
        if status == "active":
            s.waiting_for = ""
            await self._save_state(s, to_profile=True)  # what you signed in to or solved is kept
        self._record(s, {"action": {"active": "resume", "paused": "pause", "taken_over": "take_over"}[status],
                         "agent": by, "ok": True, "from": prev})
        self._save_meta(s)
        return s.info()

    # ------------------------------------------------------------------ agent actions
    async def act(self, sid: str, agent: str, action: str, args: dict) -> dict:
        s = self.find(sid)
        if action == "wait" and s.status in ("paused", "taken_over"):  # waiting is how an agent respects your pause
            end = _now() + min(float(args.get("seconds") or 10), 60)
            while s.status in ("paused", "taken_over") and _now() < end:
                await asyncio.sleep(0.5)
            if s.status in ("paused", "taken_over"):
                return {"ok": False, "text": (f"Still waiting for the owner to solve a {s.waiting_for}." if s.waiting_for else
                                              "Still paused by the owner.") + " Wait again later or ask_owner."}
        self._claim(s, agent)
        async with s.lock:
            if s.status not in LIVE:
                await self._make_live(s)
            t0 = _now()
            url_before = s.page.url if s.page and not s.page.is_closed() else ""
            target = None
            ref = args.get("ref")
            if ref is not None and action in ("click", "type", "select", "scroll"):
                target = {k: v for k, v in (s.refs.get(int(ref)) or {}).items()
                          if k in ("role", "name", "css", "type", "search", "formSearch", "inForm", "password")}
            entry = {"action": action, "agent": agent, "args": self._safe_args(s, action, args), "target": target,
                     "url_before": url_before}
            try:
                text = await self._do(s, action, args)
                ok, err = True, ""
            except BipError:
                raise
            except Exception as e:
                msg = str(e).strip().splitlines()[0][:300]
                ok, err = False, msg
                text = (f"That took too long ({msg})." if "Timeout" in msg else f"Browser error: {msg}") + \
                    " Take a browser_snapshot to see where the page is."
                s.m["errors"] += 1
                self._meter(agent, errors=1)
            ms = int((_now() - t0) * 1000)
            s.step += 1
            s.m["actions"] += 1
            nav = s.page is not None and not s.page.is_closed() and s.page.url != url_before
            if nav:
                s.m["navigations"] += 1
                s.load_ms = (s.load_ms + [ms])[-50:]
            self._meter(agent, actions=1, navigations=int(nav))
            s.urls = [p.url for p in s.ctx.pages if not p.is_closed() and p.url != "about:blank"][:8] if s.ctx else s.urls
            check = []
            if ok and action in CHECK_AFTER and s.page and not s.page.is_closed():
                check = await self._human_check(s)
                if check:
                    text = self._paused_for_check(s, check) + "\n\n" + text
            entry.update(ok=ok, error=err, ms=ms, url_after=s.page.url if s.page and not s.page.is_closed() else "")
            if self.bcfg.get("record", True) and self.bcfg.get("record_frames", True) and s.page and not s.page.is_closed():
                entry["frame"] = await self._frame_file(s)
            self._record(s, entry)
            if _now() - s.saved_state_t > 20:
                await self._save_state(s)
            self._save_meta(s)
            out = {"ok": ok, "text": text, "session": s.id, "step": s.step, "url": entry["url_after"]}
            if action in ("open", "back") or (nav and action in CHECK_AFTER):
                out["outcome"] = self._outcome(s, ok, check, entry["url_after"])
            if check:
                out["human_check"] = {"kind": check[0], "host": urllib.parse.urlsplit(entry["url_after"]).hostname or ""}
            return out

    def _safe_args(self, s: Session, action: str, args: dict) -> dict:
        a = policy.redact_args(action, args)
        if action == "type":  # keep what was typed only in search boxes
            meta = s.refs.get(int(args.get("ref", -1))) if str(args.get("ref", "")).lstrip("-").isdigit() else None
            if not (meta and (meta.get("search") or meta.get("formSearch"))):
                a["text"] = f"[{len(str(args.get('text', '')))} characters]"
        return a

    async def _do(self, s: Session, action: str, a: dict) -> str:
        pg = s.page
        if action == "open":
            url = str(a.get("url", "")).strip()
            if not re.match(r"^[a-z][a-z0-9+.-]*:", url, re.I):
                url = "https://" + url
            why = policy.blocked_reason(url, self.bcfg)
            if why:
                return f"browser_open blocked: {why}"
            await self._pace(url)
            s.doc = None
            if a.get("new_tab"):
                pg = s.page = await s.ctx.new_page()
            await pg.goto(url, wait_until="domcontentloaded", timeout=30000)
            return await self._snapshot(s)
        if action == "snapshot":
            return await self._snapshot(s)
        if action == "read":
            if a.get("format") == "text":
                await self._settle(pg)
                text = await pg.locator("body").inner_text(timeout=5000)
                cap = int(a.get("max_chars") or 12000)
                return f"{await pg.title()} ({pg.url})\n\n" + (text if len(text) <= cap else text[:cap] + "\n…(cut)")
            return await self._read(s, int(a.get("max_chars") or 12000))
        if action == "fields":  # structured data by CSS selector, no model needed
            await self._settle(pg, 2000)
            spec = a.get("fields")
            if not isinstance(spec, dict) or not spec or len(spec) > 50:
                raise BipError("fields: give {name: \"css selector\"} or {name: {selector, attr, all}} (up to 50).")
            return json.dumps(await pg.evaluate(scripts.FIELDS, spec))
        if action == "links":
            await self._settle(pg, 2000)
            return json.dumps(await pg.evaluate(scripts.LINKS, int(a.get("max") or 300)))
        if action == "upload":
            loc, meta = self._locator(s, a.get("ref"))
            path = Path(str(a.get("path", ""))).resolve()
            up = (self.root / "uploads").resolve()
            if up not in path.parents or not path.is_file():
                raise BipError("Upload a file through the API first; only those files can be put into a page.")
            await loc.set_input_files(str(path), timeout=10000)
            await self._settle(pg, 2000)
            return f"Put {path.name} into {meta.get('role', 'the field')} {str(meta.get('name', ''))[:60]!r}.\n\n" + await self._snapshot(s)
        if action in ("click", "type", "select"):
            loc, meta = self._locator(s, a.get("ref"))
            await loc.scroll_into_view_if_needed(timeout=5000)
            if action == "click":
                before = len(s.ctx.pages)
                await loc.click(timeout=10000)
                await self._settle(pg)
                if len(s.ctx.pages) > before:  # opened a new tab: follow it
                    s.page = s.ctx.pages[-1]
                    await self._settle(s.page)
            elif action == "type":
                text = str(a.get("text", ""))
                if meta.get("password") or policy.looks_like_card(text):
                    return "Not typed: Argus never types passwords or card numbers."
                try:
                    await loc.fill(text, timeout=8000)
                except Exception:
                    await loc.click(timeout=5000)
                    await loc.press_sequentially(text, delay=15)
                if a.get("submit"):
                    await loc.press("Enter")
                await self._settle(pg)
            else:
                try:
                    await loc.select_option(label=str(a.get("option", "")), timeout=8000)
                except Exception:
                    await loc.select_option(value=str(a.get("option", "")), timeout=8000)
                await self._settle(pg)
            return await self._snapshot(s)
        if action == "click_xy":
            await pg.mouse.click(float(a.get("x", 0)), float(a.get("y", 0)))
            await self._settle(pg)
            return await self._snapshot(s)
        if action == "press":
            key = str(a.get("key", ""))
            if not re.fullmatch(r"[A-Za-z0-9+]{1,30}", key):
                return "Use a key name like Enter, Escape, Tab, ArrowDown or Control+A."
            await pg.keyboard.press(key)
            await self._settle(pg)
            return await self._snapshot(s)
        if action == "scroll":
            if a.get("ref"):
                loc, _ = self._locator(s, a["ref"])
                await loc.scroll_into_view_if_needed(timeout=5000)
            else:
                js = {"down": "scrollBy(0, innerHeight * 0.85)", "up": "scrollBy(0, -innerHeight * 0.85)",
                      "top": "scrollTo(0, 0)", "bottom": "scrollTo(0, document.documentElement.scrollHeight)"}
                await pg.evaluate(js.get(str(a.get("direction", "down")), js["down"]))
                await pg.wait_for_timeout(600)
            return await self._snapshot(s)
        if action == "back":
            await pg.go_back(wait_until="domcontentloaded", timeout=20000)
            return await self._snapshot(s)
        if action == "wait":
            if a.get("text"):
                try:
                    await pg.get_by_text(str(a["text"]), exact=False).first.wait_for(timeout=30000)
                except Exception:
                    return f"{a['text']!r} didn't appear within 30 s.\n\n" + await self._snapshot(s)
            else:
                await pg.wait_for_timeout(int(min(max(float(a.get("seconds") or 2), 0), 30) * 1000))
            return await self._snapshot(s)
        if action == "tabs":
            tabs = [p for p in s.ctx.pages if not p.is_closed()]
            close, switch = int(a.get("close") or 0), int(a.get("switch_to") or 0)
            if close and 1 <= close <= len(tabs) and len(tabs) > 1:
                await tabs[close - 1].close()
                tabs = [p for p in s.ctx.pages if not p.is_closed()]
                s.page = tabs[-1]
            if switch and 1 <= switch <= len(tabs):
                s.page = tabs[switch - 1]
                await s.page.bring_to_front()
                return await self._snapshot(s)
            return "\n".join([f"{i}. {'(current) ' if p is s.page else ''}{(await p.title())[:80]} - {p.url[:120]}"
                              for i, p in enumerate(tabs, 1)])
        if action == "screenshot":
            path = await self._screenshot(s, bool(a.get("full_page")))
            return f"Screenshot of {(await pg.title())[:80]} ({pg.url[:150]}).\nImage saved: {path}"
        if action == "observe":
            return await self.observe(s, str(a.get("mode") or "accessibility"), int(a.get("max_chars") or 12000))
        raise BipError(f"Unknown browser action {action!r}")

    # ------------------------------------------------------------------ outcomes: did the page load give real content?
    def _outcome(self, s: Session, ok: bool, check: list, url: str) -> str:
        """content_ok, challenge, blocked, rate_limited, not_found, server_error or error. Counted per site."""
        status = s.doc[0] if s.doc else None
        if s.doc and s.doc[1].startswith("http"):
            url = s.doc[1]  # the address the site answered for, not Chrome's own error page
        if check:
            out = "challenge"
        elif not ok and not status:
            out = "error"
        elif status in (429,) or (status == 503 and url and (urllib.parse.urlsplit(url).hostname or "") in self.site_cool):
            out = "rate_limited"
        elif status in (401, 403, 407, 451):
            out = "blocked"
        elif status in (404, 410):
            out = "not_found"
        elif status and status >= 500:
            out = "server_error"
        elif not ok:
            out = "error"
        else:
            out = "content_ok"
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
        if host:
            if host not in self.site_stats and len(self.site_stats) >= 500:  # keep the table small
                self.site_stats.pop(next(iter(self.site_stats)))
            self.site_stats.setdefault(host, collections.Counter())[out] += 1
        self._meter(s.holder or s.owner, **{f"outcome_{out}": 1})
        return out

    def sites(self, limit: int = 50) -> list[dict]:
        rows = []
        for host, c in self.site_stats.items():
            total = sum(c.values())
            rows.append({"host": host, "loads": total, **dict(c),
                         "ok_rate": round(c.get("content_ok", 0) / total, 3) if total else None,
                         "cooling_down_s": max(0, int(self.site_cool.get(host, (0, ""))[0] - _now()))})
        return sorted(rows, key=lambda r: -r["loads"])[:limit]

    async def reap_expired(self) -> int:
        """Close sessions whose time (ttl) is up."""
        n = 0
        for s in list(self.sessions.values()):
            if s.expires and s.expires < _now() and s.status != "closed":
                await self.close(s.id, save_profile=bool(s.profile))
                n += 1
        return n

    # ------------------------------------------------------------------ direct connection: pacing and backoff
    def _gap(self) -> float:
        try:
            return max(0.0, min(float(self._settings().get("site_gap_s", self.bcfg.get("site_gap_s", 1.0))), 30.0))
        except (TypeError, ValueError):
            return 1.0

    def _cool_down(self, url: str, status: int, retry_after: str) -> None:
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
        if not host:
            return
        try:
            wait = float(retry_after)
        except (TypeError, ValueError):
            wait = 0.0
            if retry_after:
                try:
                    from email.utils import parsedate_to_datetime

                    wait = parsedate_to_datetime(retry_after).timestamp() - _now()
                except (TypeError, ValueError):
                    wait = 0.0
        prev = self.site_cool.get(host, (0.0, ""))[0]
        backoff = 30.0 if prev < _now() else min(600.0, max(60.0, (prev - _now()) * 2))  # grows when it repeats
        wait = max(5.0, min(wait or backoff, 3600.0))
        self.site_cool[host] = (_now() + wait, f"{host} answered {status} (too many requests)")
        self.host_m["throttled"] += 1

    async def _pace(self, url: str) -> None:
        """Wait our turn on this site: one page load per site_gap_s, and nothing while it asked us to back off."""
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
        if not host:
            return
        until, why = self.site_cool.get(host, (0.0, ""))
        left = until - _now()
        if left > 30:
            raise BipError(f"{why}. Argus is giving it a rest: try again in {int(left)} s. "
                           "Going slower is the fix here; Argus doesn't route around it.")
        if left > 0:
            await asyncio.sleep(left)
        gap = self._gap()
        nxt = self.site_next.get(host, 0.0)
        self.site_next[host] = max(nxt, _now()) + gap
        if nxt > _now():
            self.host_m["paced"] += 1
            await asyncio.sleep(nxt - _now())

    # ------------------------------------------------------------------ human checks (CAPTCHAs)
    async def _human_check(self, s: Session) -> list[str]:
        """The kinds of human check the page shows (empty: none). A Cloudflare "Just a moment" page that a real
        browser passes by itself gets a few seconds first."""
        try:
            kinds = await s.page.evaluate(scripts.HUMAN_CHECK)
            if kinds and set(kinds) <= {"Cloudflare check", "bot check"}:
                for _ in range(8):
                    await asyncio.sleep(1)
                    kinds = await s.page.evaluate(scripts.HUMAN_CHECK)
                    if not kinds:
                        break
            return list(kinds or [])
        except Exception:
            return []

    def _paused_for_check(self, s: Session, kinds: list[str]) -> str:
        host = urllib.parse.urlsplit(s.page.url).hostname or "the site"
        s.status, s.waiting_for = "paused", f"{kinds[0]} on {host}"
        s.m["human_checks"] += 1
        self.host_m["human_checks"] += 1
        self._record(s, {"action": "human_check", "agent": "argus", "ok": True, "kind": kinds[0], "url_after": s.page.url})
        self._save_meta(s)
        try:
            from .. import notify

            notify.send(f"{s.task or s.name}: {kinds[0]} on {host}. Open Browser in Argus to solve it, then hand it back.",
                        title="Argus needs you")
        except Exception:
            pass
        return (f"Stopped: {kinds[0]} on {host}. Argus never solves or gets around these itself. The owner has been "
                "asked to solve it in live view. Wait (browser_wait, up to 60 s at a time) and carry on once they hand "
                "the session back; don't try another way past it.")

    # ------------------------------------------------------------------ DevTools sessions (Playwright / CDP)
    @staticmethod
    def _chrome_path() -> str:
        for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "msedge", "chrome"):
            p = shutil.which(name)
            if p:
                return p
        for p in ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                  "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
                  "/Applications/Chromium.app/Contents/MacOS/Chromium",
                  r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                  r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
                  r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"):
            if os.path.exists(p):
                return p
        return ""

    async def _devtools_context(self, s: Session, state: dict | None):
        """Start a Chrome of its own for this session, listening for DevTools on 127.0.0.1 only."""
        await self.start()
        exe = self._chrome_path()
        if not exe:
            try:
                exe = self.pw.chromium.executable_path
            except Exception:
                exe = ""
        if not exe or not os.path.exists(exe):
            raise BipError("DevTools sessions need Google Chrome, Edge or Chromium installed (or `argus browser install`).")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        prof = self.root / "devtools" / s.id
        prof.mkdir(parents=True, exist_ok=True)
        args = [exe, f"--remote-debugging-port={port}", "--remote-debugging-address=127.0.0.1", f"--user-data-dir={prof}",
                "--no-first-run", "--no-default-browser-check", "--window-size=1280,860"]
        if s.headless:
            args.append("--headless=new")
        s.dt_proc = subprocess.Popen(args + ["about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        s.dt_port = port
        last = None
        for _ in range(60):
            try:
                s.dt_browser = await self.pw.chromium.connect_over_cdp(f"http://127.0.0.1:{port}", timeout=2000)
                break
            except Exception as e:
                last = e
                await asyncio.sleep(0.25)
        else:
            await self._stop_devtools(s)
            raise BipError(f"The DevTools browser didn't start: {str(last)[:200]}")
        ctx = s.dt_browser.contexts[0]
        if state and state.get("cookies"):
            try:
                await ctx.add_cookies(state["cookies"])
            except Exception:
                pass
        return ctx

    async def _stop_devtools(self, s: Session) -> None:
        if s.dt_browser is not None:
            try:
                await s.dt_browser.close()
            except Exception:
                pass
        if s.dt_proc is not None:
            try:
                s.dt_proc.terminate()
                s.dt_proc.wait(timeout=5)
            except Exception:
                try:
                    s.dt_proc.kill()
                except Exception:
                    pass
        s.dt_browser, s.dt_proc, s.dt_port = None, None, 0

    async def devtools_url(self, sid: str) -> str:
        """The local DevTools WebSocket of a DevTools session (only the gateway, behind a key, hands it out)."""
        s = self.find(sid)
        if not s.devtools:
            raise BipError("This session wasn't made for DevTools. Create one with devtools=true.")
        if s.status not in LIVE:
            await self._make_live(s)
        import httpx

        async with httpx.AsyncClient(timeout=5) as c:
            return (await c.get(f"http://127.0.0.1:{s.dt_port}/json/version")).json()["webSocketDebuggerUrl"]

    # ------------------------------------------------------------------ observing
    async def observe(self, s: Session, mode: str, max_chars: int = 12000) -> str:
        mode = mode.lower()
        if mode in ("accessibility", "a11y", "snapshot"):
            return await self._snapshot(s)
        if mode == "text":
            return await self._read(s, max_chars)
        if mode == "dom":
            await self._snapshot(s)  # so the DOM carries the same data-argus-ref numbers
            html = await s.page.evaluate(scripts.DOM, max_chars)
            return f"DOM of {s.page.url[:200]} (scripts, styles and most attributes removed):\n{html}"
        if mode == "screenshot":
            path = await self._screenshot(s, False)
            return f"Screenshot of {s.page.url[:150]}.\nImage saved: {path}"
        if mode == "network":
            rows = list(s.net)[-40:]
            if not rows:
                return "No network requests recorded yet in this session."
            return "Recent requests (newest last):\n" + "\n".join(
                f"{r.get('method', '')} {r.get('status')} {r.get('type', '') or ''} {r.get('size', '') or ''}B "
                f"{str(r.get('ms', '') or '') + 'ms' if r.get('ms') else ''} {r['url'][:160]}"
                + (f"  ({r['why']})" if r.get("why") else "") for r in rows)
        if mode == "console":
            rows = list(s.console)[-40:]
            return ("Console (newest last):\n" + "\n".join(f"[{r['type']}] {r['text'][:300]}" for r in rows)) if rows \
                else "The console is empty."
        if mode == "combined":
            snap = await self._snapshot(s)
            errs = [r for r in s.console if r["type"] in ("error", "pageerror")][-8:]
            bad = [r for r in s.net if r.get("status") in ("failed", "blocked") or (isinstance(r.get("status"), int) and r["status"] >= 400)][-8:]
            extra = ""
            if errs:
                extra += "\n\nConsole errors:\n" + "\n".join(f"- {r['text'][:200]}" for r in errs)
            if bad:
                extra += "\n\nFailed requests:\n" + "\n".join(f"- {r.get('status')} {r['url'][:150]}" for r in bad)
            return snap + extra
        raise BipError("mode must be accessibility, text, dom, screenshot, network, console or combined")

    async def _settle(self, pg, ms: int = 3000) -> None:
        try:
            await pg.wait_for_load_state("domcontentloaded", timeout=ms)
            await pg.wait_for_load_state("networkidle", timeout=ms)
        except Exception:
            pass

    async def _snapshot(self, s: Session, limit: int = 220) -> str:
        pg = s.page
        await self._settle(pg, 2000)
        s.refs, out, n, total, scroll = {}, [], 0, 0, [0, 0]
        for i, fr in enumerate(pg.frames):
            if i and (fr.is_detached() or policy.blocked_reason(fr.url or "about:blank", self.bcfg)):
                continue
            try:
                r = await fr.evaluate(scripts.SNAPSHOT, [n, max(0, limit - n)])
            except Exception:
                continue
            if i == 0:
                scroll = r["scroll"]
            elif r["lines"]:
                out.append(f"--- inside frame {urllib.parse.urlsplit(fr.url).hostname or ''} ---")
            out += r["lines"]
            total += r["total"]
            for k, v in r["info"].items():
                s.refs[int(k)] = {**v, "frame": i}
            n = r["next"]
        head = [f"Page: {(await pg.title())[:120]} ({pg.url[:200]})",
                f"Scrolled {scroll[0]}px of {max(scroll[1], 0)}px."
                + (" More below: browser_scroll(direction='down')." if scroll[0] < scroll[1] - 5 else "")]
        if total > n:
            head.append(f"Showing {n} of {total} elements; scroll to see others.")
        if s.downloads:
            head.append("Downloaded: " + ", ".join(Path(d).name for d in s.downloads[-5:]) + " (in your workspace/downloads)")
        tabs = [p for p in s.ctx.pages if not p.is_closed()]
        if len(tabs) > 1:
            head.append(f"{len(tabs)} tabs open (browser_tabs to list or switch).")
        return "\n".join(head + out)

    async def _read(self, s: Session, max_chars: int) -> str:
        pg = s.page
        await self._settle(pg)
        html = await pg.content()
        text = None
        try:
            import trafilatura

            text = await asyncio.get_running_loop().run_in_executor(None, lambda: trafilatura.extract(
                html, output_format="markdown", include_links=True, include_tables=True, url=pg.url))
        except Exception:
            pass
        text = text or await pg.locator("body").inner_text(timeout=5000)
        out = f"{await pg.title()} ({pg.url})\n\n{text}"
        return out if len(out) <= max_chars else out[:max_chars] + f"\n…(cut at {max_chars} characters)"

    def _locator(self, s: Session, ref):
        try:
            ref = int(ref)
        except (TypeError, ValueError):
            raise BipError("Give the element's number from the latest snapshot.") from None
        meta = s.refs.get(ref)
        if not meta:
            raise BipError(f"No element [{ref}] on the current page. Take a fresh browser_snapshot and use its numbers.")
        frames = s.page.frames
        fr = frames[meta["frame"]] if meta["frame"] < len(frames) else s.page.main_frame
        return fr.locator(f'[data-argus-ref="{ref}"]').first, meta

    async def element_at(self, sid: str, x: float, y: float) -> dict | None:
        s = self.sessions.get(sid)
        if not s or not s.page or s.page.is_closed():
            return None
        h = await s.page.evaluate_handle(f"document.elementFromPoint({float(x)}, {float(y)})?.closest("
                                         f"'a,button,input,select,textarea,[role],[onclick]') || document.elementFromPoint({float(x)}, {float(y)})")
        return await s.page.evaluate(scripts.META, h)

    async def element_focused(self, sid: str) -> dict | None:
        s = self.sessions.get(sid)
        if not s or not s.page or s.page.is_closed():
            return None
        return await s.page.evaluate(f"({scripts.META})(document.activeElement)")

    async def _screenshot(self, s: Session, full: bool) -> str:
        await self._snapshot(s)
        await s.page.evaluate(scripts.MARKS_ON)
        try:
            out = self.data / "images"
            out.mkdir(parents=True, exist_ok=True)
            path = out / f"browser-{datetime.now():%Y%m%d-%H%M%S-%f}.png"
            await s.page.screenshot(path=str(path), full_page=full)
        finally:
            await s.page.evaluate(scripts.MARKS_OFF)
        s.m["screenshots"] += 1
        self._meter(s.holder, screenshots=1)
        return str(path)

    # ------------------------------------------------------------------ recording and replay
    def _record(self, s: Session, entry: dict) -> None:
        if not self.bcfg.get("record", True):
            return
        entry = {"t": _now(), "step": s.step, **entry}
        with open(self._sdir(s.id) / "events.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, default=str) + "\n")

    async def _frame_file(self, s: Session) -> str:
        try:
            d = self._sdir(s.id) / "frames"
            d.mkdir(exist_ok=True)
            name = f"{s.step:04d}.jpg"
            await s.page.screenshot(path=str(d / name), type="jpeg", quality=45)
            return f"frames/{name}"
        except Exception:
            return ""

    def events(self, sid: str, since: int = 0) -> list[dict]:
        p = self.root / "sessions" / sid / "events.jsonl"
        if not p.exists():
            raise BipError(f"No recording for session {sid!r}.")
        out = []
        for line in p.read_text(encoding="utf-8").splitlines():
            try:
                e = json.loads(line)
            except json.JSONDecodeError:
                continue
            if e.get("step", 0) >= since:
                out.append(e)
        return out

    def frame_path(self, sid: str, name: str) -> Path | None:
        if not re.fullmatch(r"\d{4}\.jpg", name or "") or not re.fullmatch(r"[a-f0-9]{12}", sid or ""):
            return None
        p = self.root / "sessions" / sid / "frames" / name
        return p if p.is_file() else None

    async def replay(self, sid: str, agent: str = "owner", profile: str = "") -> dict:
        """Re-run a recording in a fresh session, stopping before anything that would need your approval. It's for
        debugging ("where did it go wrong?"); websites change, so it isn't guaranteed to reproduce."""
        events = [e for e in self.events(sid) if e.get("action") in
                  ("open", "click", "type", "select", "press", "scroll", "back", "wait", "click_xy")]
        new = await self.create(agent, name=f"replay-{sid[:6]}", profile=profile, task=f"replay of {sid}")
        report = []
        for e in events:
            act, a, tgt = e["action"], dict(e.get("args") or {}), e.get("target") or {}
            if act == "type" and str(a.get("text", "")).startswith("["):
                report.append({"step": e.get("step"), "action": act, "result": "skipped: what was typed isn't recorded"})
                continue
            meta = tgt or None
            rv = policy.review(f"browser_{act}", a, meta, urllib.parse.urlsplit(e.get("url_before") or "").hostname or "",
                               False, self.bcfg)
            if rv:
                report.append({"step": e.get("step"), "action": act, "result": f"stopped: would need your OK ({rv[1]})"})
                break
            if tgt and act in ("click", "type", "select"):
                ref = await self._ref_for(new, tgt)
                if ref is None:
                    report.append({"step": e.get("step"), "action": act, "result": f"element not found: {tgt.get('role')} {tgt.get('name')!r}"})
                    break
                a["ref"] = ref
            r = await self.act(new.id, agent, act, a)
            report.append({"step": e.get("step"), "action": act, "result": "ok" if r["ok"] else r["text"][:200],
                           "url": r.get("url"), "expected_url": e.get("url_after")})
            if not r["ok"]:
                break
        return {"session": new.id, "replayed_from": sid, "steps": report}

    async def _ref_for(self, s: Session, tgt: dict) -> int | None:
        await self._snapshot(s)
        for n, m in s.refs.items():
            if m.get("role") == tgt.get("role") and m.get("name") == tgt.get("name"):
                return n
        for n, m in s.refs.items():
            if tgt.get("css") and m.get("css") == tgt.get("css"):
                return n
        return None

    # ------------------------------------------------------------------ live view and your control
    async def frame(self, sid: str) -> tuple[bytes | None, dict]:
        """The latest picture of the session's current tab, for the live view (JPEG)."""
        s = self.find(sid)
        s.viewer_until = _now() + FRAME_S
        if s.status not in LIVE or not s.page or s.page.is_closed():
            return None, s.info()
        if s.page is not s.cast_page:
            await self._start_cast(s)
        if s.cdp is None and _now() - s.frame_t > 0.4:  # Firefox, WebKit: plain screenshots
            try:
                s.frame, s.frame_t = await s.page.screenshot(type="jpeg", quality=55), _now()
            except Exception:
                pass
        return s.frame, s.info()

    async def _start_cast(self, s: Session) -> None:
        await self._stop_cast(s)
        s.cast_page = s.page
        if self.engine_used.get("chromium") is None or s.engine in ("firefox", "webkit"):
            return
        try:
            cdp = await s.ctx.new_cdp_session(s.page)

            async def on_frame(p):
                s.frame, s.frame_t = base64.b64decode(p["data"]), _now()
                try:
                    await cdp.send("Page.screencastFrameAck", {"sessionId": p["sessionId"]})
                except Exception:
                    pass
                if _now() > s.viewer_until:
                    await self._stop_cast(s)

            cdp.on("Page.screencastFrame", lambda p: asyncio.ensure_future(on_frame(p)))
            await cdp.send("Page.startScreencast", {"format": "jpeg", "quality": 60, "maxWidth": 1280, "maxHeight": 860})
            s.cdp = cdp
        except Exception:
            s.cdp = None

    async def _stop_cast(self, s: Session) -> None:
        if s.cdp is not None:
            try:
                await s.cdp.send("Page.stopScreencast")
                await s.cdp.detach()
            except Exception:
                pass
        s.cdp, s.cast_page = None, None

    async def human_input(self, sid: str, ev: dict) -> dict:
        """Your mouse and keyboard in the live view. Only while you have taken the session over."""
        s = self.find(sid)
        if s.status != "taken_over":
            raise BipError("Take over the session first.")
        pg = s.page
        kind = ev.get("type")
        if kind == "click":
            await pg.mouse.click(float(ev["x"]), float(ev["y"]))
        elif kind == "scroll":
            await pg.mouse.wheel(0, float(ev.get("dy", 0)))
        elif kind == "key" and re.fullmatch(r"[A-Za-z0-9+]{1,30}", str(ev.get("key", ""))):
            await pg.keyboard.press(ev["key"])
        elif kind == "type":
            await pg.keyboard.type(str(ev.get("text", ""))[:2000])
        elif kind == "open":
            why = policy.blocked_reason(str(ev.get("url", "")), self.bcfg)
            if why:
                raise BipError(why)
            await pg.goto(str(ev["url"]), wait_until="domcontentloaded", timeout=30000)
        elif kind == "back":
            await pg.go_back()
        else:
            raise BipError("unknown input")
        s.refs = {}  # the page changed under the agent: it must look again
        await self._settle(pg, 2000)
        entry = {"action": f"human_{kind}", "agent": "owner", "ok": True, "url_after": pg.url}
        if self.bcfg.get("record", True) and self.bcfg.get("record_frames", True):
            s.step += 1
            entry["frame"] = await self._frame_file(s)
        self._record(s, entry)
        return s.info()

    # ------------------------------------------------------------------ overview
    def metrics(self) -> dict:
        live = [s for s in self.sessions.values() if s.status in LIVE]
        for s in live:
            self._meter_live_time(s)
        today = datetime.now().strftime("%Y-%m-%d")
        free = free_mb()
        floor = int(self._settings().get("min_free_mb") or self.bcfg.get("min_free_mb", 700))
        return {"sessions_live": len(live), "max_sessions": self.max_sessions, "free_mb": free,
                "low_memory": free is not None and free < floor,
                "signed_agent": bool(self._signer()),
                "sessions_total": sum(1 for s in self.sessions.values() if s.status != "closed"),
                "browsers": {f"{k[0]}{'' if k[1] else ' (visible)'}": self.engine_used.get(k[0]) for k in self.browsers},
                "host": dict(self.host_m), "today": self.usage.get(today, {}), "sites": self.sites(30),
                "load_ms_avg": (lambda xs: int(sum(xs) / len(xs)) if xs else None)(
                    [x for s in self.sessions.values() for x in s.load_ms])}

    def usage_report(self, days: int = 30) -> dict:
        for s in self.sessions.values():  # count open sessions' time up to now (limits read this)
            if s.status in LIVE:
                self._meter_live_time(s)
        keys = sorted(self.usage)[-days:]
        return {k: self.usage[k] for k in keys}


def default_engine(data_dir: str | None = None) -> Engine:
    from .. import skills

    cfg = skills._cfg()
    return Engine(data_dir or cfg["data_dir"], cfg, skills.store())


def security_wrap(text: str, source: str) -> str:
    return security.wrap_untrusted(security.redact(text), source)


os.environ.setdefault("PW_TEST_SCREENSHOT_NO_FONTS_READY", "1")  # screenshots don't wait for web fonts
