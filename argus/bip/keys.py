"""API keys for using Argus' browsers from outside Argus: your scripts, Claude Code, Codex, ChatGPT or any MCP client.

A key is shown once when you create it; Argus keeps only its SHA-256 hash. Each key has:

    limits   sessions (browsers at once), hours_per_day (browser time), 0 = no daily limit
    scopes   act          click, type, select, press (off: the key can only open and read pages)
             consequential  do what Argus would otherwise ask you about (buy, send, submit...). Off by default:
                          those actions are refused and the caller is told to hand the session to you.
             cdp          connect Playwright or raw Chrome DevTools to its own sessions. That skips Argus' safety
                          rules for those sessions, so it's off by default and only for code you wrote.
             share        make links to watch a session, or to let a person sign in / solve a check in it
    profiles saved sign-ins the key may start from. Empty by default: a key never gets your logins unless you
             name a profile here.

Keys never see passwords: Argus never types them, and a person signs in through a sign-in link instead.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import time
from datetime import datetime

PREFIX = "argus_bk_"
DEFAULT_SCOPES = {"act": True, "consequential": False, "cdp": False, "share": True}
DEFAULT_LIMITS = {"sessions": 3, "hours_per_day": 4}
MAX_SESSIONS = 200
ENV_KEY_ID = "envworkerkey"  # the key a pool's main Argus uses on a worker, set with ARGUS_WORKER_KEY
_TOUCH: dict[str, float] = {}


def _store():
    from .. import skills

    return skills.store()


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _all() -> list[dict]:
    return _store().get("bip_keys", []) or []


def _save(rows: list[dict]) -> None:
    _store().put("bip_keys", rows)


def public(k: dict) -> dict:
    return {x: k.get(x) for x in ("id", "name", "created", "last_used", "scopes", "limits", "profiles", "hint",
                                  "disabled", "untrusted")}


def keys() -> list[dict]:
    return [public(k) for k in _all()]


def _clean_profiles(profiles) -> list[str]:
    return [p for p in (str(x).strip().lower() for x in (profiles or [])) if re.fullmatch(r"[a-z0-9_-]{1,40}", p)][:10]


def _clean_scopes(scopes: dict | None) -> dict:
    return {k: bool((scopes or {}).get(k, v)) for k, v in DEFAULT_SCOPES.items()}


def _clean_limits(limits: dict | None) -> dict:
    out = {}
    for k, v in DEFAULT_LIMITS.items():
        try:
            n = float((limits or {}).get(k, v))
        except (TypeError, ValueError):
            n = v
        out[k] = max(0, min(n, MAX_SESSIONS if k == "sessions" else 24))
        if k == "sessions":
            out[k] = max(1, int(out[k]))
    return out


def create(name: str, scopes: dict | None = None, limits: dict | None = None, profiles=None,
           untrusted: bool = True) -> tuple[str, dict]:
    """Make a key. Returns (the key, shown only now; its public record).

    untrusted: the caller is an AI that reads pages (an MCP client), so typing after reading a page asks first,
    as it does in Argus' own chats. Turn off only for your own scripts."""
    name = re.sub(r"\s+", " ", str(name or "").strip())[:60] or "API key"
    token = PREFIX + secrets.token_urlsafe(32)
    rec = {"id": secrets.token_hex(6), "name": name, "hash": _hash(token), "hint": token[-4:],
           "created": datetime.now().isoformat(timespec="seconds"), "last_used": None,
           "scopes": _clean_scopes(scopes), "limits": _clean_limits(limits), "profiles": _clean_profiles(profiles),
           "untrusted": bool(untrusted), "disabled": False}
    _save(_all() + [rec])
    return token, public(rec)


def update(kid: str, **changes) -> dict | None:
    rows = _all()
    for k in rows:
        if k["id"] == kid:
            if "name" in changes:
                k["name"] = re.sub(r"\s+", " ", str(changes["name"] or "").strip())[:60] or k["name"]
            if "scopes" in changes:
                k["scopes"] = _clean_scopes({**k["scopes"], **(changes["scopes"] or {})})
            if "limits" in changes:
                k["limits"] = _clean_limits({**k["limits"], **(changes["limits"] or {})})
            if "profiles" in changes:
                k["profiles"] = _clean_profiles(changes["profiles"])
            if "disabled" in changes:
                k["disabled"] = bool(changes["disabled"])
            if "untrusted" in changes:
                k["untrusted"] = bool(changes["untrusted"])
            _save(rows)
            return public(k)
    return None


def revoke(kid: str) -> bool:
    rows = _all()
    left = [k for k in rows if k["id"] != kid]
    _save(left)
    return len(left) != len(rows)


def verify(token: str) -> dict | None:
    """The key's full record for a presented token, or None. Constant-time over every key."""
    token = (token or "").strip()
    if not token.startswith(PREFIX) or len(token) > 200:
        return None
    h = _hash(token)
    found = None
    for k in _all():
        if hmac.compare_digest(k["hash"], h):
            found = k
    if not found or found.get("disabled"):
        return None
    now = time.time()
    if now - _TOUCH.get(found["id"], 0) > 60:  # last_used, at most once a minute
        _TOUCH[found["id"]] = now
        update_last_used(found["id"])
    return found


def update_last_used(kid: str) -> None:
    rows = _all()
    for k in rows:
        if k["id"] == kid:
            k["last_used"] = datetime.now().isoformat(timespec="seconds")
    _save(rows)


def agent_of(k: dict) -> str:
    """The name the browser engine knows this key's sessions by."""
    return f"key-{k['id']}"


def from_bearer(header: str) -> dict | None:
    m = re.fullmatch(r"Bearer\s+(\S+)", (header or "").strip())
    return verify(m.group(1)) if m else None


def ensure_env_key() -> dict | None:
    """On a pool worker: make sure the key in ARGUS_WORKER_KEY works (the main Argus calls this worker with it).

    The key can open and read pages and act, but not do consequential things on its own, use DevTools or any
    saved sign-ins. Set it to a long random value starting with argus_bk_ (python -c "import secrets;
    print('argus_bk_' + secrets.token_urlsafe(32))"). Unset it to remove the key."""
    import os

    token = os.environ.get("ARGUS_WORKER_KEY", "").strip()
    rows = [k for k in _all() if k["id"] != ENV_KEY_ID]
    if not token:
        if len(rows) != len(_all()):
            _save(rows)
        return None
    if not token.startswith(PREFIX) or len(token) < len(PREFIX) + 32:
        raise ValueError("ARGUS_WORKER_KEY must start with argus_bk_ and have at least 32 random characters after it.")
    rec = {"id": ENV_KEY_ID, "name": "Pool (ARGUS_WORKER_KEY)", "hash": _hash(token), "hint": token[-4:],
           "created": datetime.now().isoformat(timespec="seconds"), "last_used": None,
           "scopes": _clean_scopes({"act": True, "consequential": False, "cdp": False, "share": True}),
           "limits": _clean_limits({"sessions": MAX_SESSIONS, "hours_per_day": 0}), "profiles": [],
           "untrusted": True, "disabled": False}
    old = next((k for k in _all() if k["id"] == ENV_KEY_ID), None)
    if old and old["hash"] == rec["hash"]:
        return public(old)
    _save(rows + [rec])
    return public(rec)
