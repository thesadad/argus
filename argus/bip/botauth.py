"""Signed agent identity (Web Bot Auth): Argus says who it is, with a signature sites can check.

Instead of hiding that it's automated, Argus signs its browser requests with a key of this install's own, and
publishes the public key at /.well-known/http-message-signatures-directory. Sites (and Cloudflare, once the
directory is registered as a verified bot) can then recognise Argus and choose to let it in.

Follows RFC 9421 (HTTP Message Signatures), draft-meunier-web-bot-auth-architecture-02 and
draft-meunier-http-message-signatures-directory-03, in the form Cloudflare verifies:

    Signature-Agent: "https://argus.example.com"
    Signature-Input: sig1=("@authority" "signature-agent");created=..;keyid="<JWK thumbprint>";alg="ed25519";
                     expires=..;nonce="..";tag="web-bot-auth"
    Signature: sig1=:<base64 Ed25519 signature>:

The private key never leaves this install's encrypted store. Each Argus install is its own agent with its own key.
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import time
import urllib.parse

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

STORE_KEY = "web_bot_auth"
DIRECTORY_PATH = "/.well-known/http-message-signatures-directory"
DIRECTORY_TYPE = "application/http-message-signatures-directory+json"
REQUEST_TTL = 60      # seconds a request signature stays valid (short: limits replay)
DIRECTORY_TTL = 300


def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _unb64u(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def thumbprint(x: str) -> str:
    """RFC 7638 JWK thumbprint of an Ed25519 public key: base64url(SHA-256 of the canonical JWK)."""
    canon = json.dumps({"crv": "Ed25519", "kty": "OKP", "x": x}, separators=(",", ":"), sort_keys=True)
    return b64u(hashlib.sha256(canon.encode()).digest())


class Identity:
    def __init__(self, private: Ed25519PrivateKey, created: float = 0):
        self.private = private
        raw = private.public_key().public_bytes_raw()
        self.x = b64u(raw)
        self.keyid = thumbprint(self.x)
        self.created = created

    @property
    def jwk(self) -> dict:
        return {"kty": "OKP", "crv": "Ed25519", "x": self.x, "kid": self.keyid, "use": "sig", "alg": "EdDSA"}

    def sign(self, base: str) -> str:
        return base64.b64encode(self.private.sign(base.encode())).decode()


def identity(store) -> Identity:
    """This install's signing key, made the first time it's needed (kept in the encrypted store)."""
    def make(rec):
        if not rec.get("d"):
            k = Ed25519PrivateKey.generate()
            rec["d"] = b64u(k.private_bytes_raw())
            rec["created"] = time.time()
        return rec
    rec = store.get(STORE_KEY) or {}
    if not rec.get("d"):
        rec = store.update(STORE_KEY, make, {})
    return Identity(Ed25519PrivateKey.from_private_bytes(_unb64u(rec["d"])), rec.get("created", 0))


def authority(url: str) -> str:
    """RFC 9421 @authority: the host (lowercase) and the port when it isn't the scheme's default."""
    p = urllib.parse.urlsplit(url)
    host = (p.hostname or "").lower()
    if ":" in host:  # IPv6
        host = f"[{host}]"
    default = {"http": 80, "https": 443}.get(p.scheme)
    return f"{host}:{p.port}" if p.port and p.port != default else host


def agent_url_ok(agent_url: str) -> str:
    """'' if usable as Signature-Agent, else why not (Cloudflare only accepts https)."""
    p = urllib.parse.urlsplit(agent_url or "")
    if p.scheme != "https" or not p.hostname:
        return "The address must start with https:// (sites only accept a signed agent served over HTTPS)."
    if p.path not in ("", "/") or p.query or p.fragment:
        return "Use just the address of your Argus, like https://argus.example.com (no path)."
    if '"' in agent_url or "\\" in agent_url:
        return "That address has characters that can't go in the header."
    return ""


def _params(components: str, ident: Identity, created: int, expires: int, tag: str, nonce: str) -> str:
    return (f'({components});created={created};keyid="{ident.keyid}";alg="ed25519";expires={expires};'
            f'nonce="{nonce}";tag="{tag}"')


def request_headers(ident: Identity, url: str, agent_url: str, now: float | None = None,
                    nonce: str | None = None) -> dict:
    """The three headers that sign one request to `url` as the agent published at `agent_url`."""
    created = int(now if now is not None else time.time())
    nonce = nonce or base64.b64encode(secrets.token_bytes(32)).decode()
    agent = f'"{agent_url.rstrip("/")}"'
    params = _params('"@authority" "signature-agent"', ident, created, created + REQUEST_TTL, "web-bot-auth", nonce)
    base = f'"@authority": {authority(url)}\n"signature-agent": {agent}\n"@signature-params": {params}'
    return {"Signature-Agent": agent, "Signature-Input": f"sig1={params}", "Signature": f"sig1=:{ident.sign(base)}:"}


def directory(ident: Identity, host: str, now: float | None = None) -> tuple[bytes, dict]:
    """The key directory and the headers that sign it (over "@authority";req, as the directory draft asks)."""
    body = json.dumps({"keys": [ident.jwk]}, separators=(",", ":")).encode()
    created = int(now if now is not None else time.time())
    nonce = base64.b64encode(secrets.token_bytes(32)).decode()
    params = _params('"@authority";req', ident, created, created + DIRECTORY_TTL,
                     "http-message-signatures-directory", nonce)
    base = f'"@authority";req: {host.lower()}\n"@signature-params": {params}'
    return body, {"Content-Type": DIRECTORY_TYPE, "Cache-Control": "max-age=60",
                  "Signature-Input": f"sig1={params}", "Signature": f"sig1=:{ident.sign(base)}:"}


def verify(headers: dict, url: str, keys: list[dict], now: float | None = None) -> str:
    """Check a signed request the way a site would. '' if valid, else why not. (Used by tests and the self-check.)"""
    h = {k.lower(): v for k, v in headers.items()}
    inp, sig, agent = h.get("signature-input", ""), h.get("signature", ""), h.get("signature-agent", "")
    if not (inp.startswith("sig1=") and sig.startswith("sig1=:") and sig.endswith(":")):
        return "missing or malformed signature headers"
    params = inp[len("sig1="):]
    if not params.startswith('("@authority" "signature-agent")'):
        return "unexpected components"
    fields = dict(p.split("=", 1) for p in params.split(")", 1)[1].strip(";").split(";"))
    if fields.get("tag") != '"web-bot-auth"' or fields.get("alg") != '"ed25519"':
        return "wrong tag or alg"
    t = now if now is not None else time.time()
    if not (int(fields["created"]) <= t + 5 and int(fields["expires"]) >= t):
        return "expired"
    keyid = fields["keyid"].strip('"')
    key = next((k for k in keys if thumbprint(k["x"]) == keyid), None)
    if not key:
        return "unknown key"
    base = f'"@authority": {authority(url)}\n"signature-agent": {agent}\n"@signature-params": {params}'
    try:
        Ed25519PublicKey.from_public_bytes(_unb64u(key["x"])).verify(base64.b64decode(sig[6:-1]), base.encode())
    except Exception:
        return "bad signature"
    return ""
