"""Voice: talk to Argus, hear it answer, and a live voice mode.

* **Push-to-talk.** The chat and the bar record your voice in the page (the microphone is only on while the mic
  button is lit) and send the clip here. Speech-to-text runs **on this computer** by default (faster-whisper, in
  every download; from source, requirements-voice.lock; the model downloads once, ~140 MB). If that isn't
  installed, or you choose it, the clip goes to your own OpenAI or Groq key instead. Clips are never stored.
* **"Stop".** Saying just "stop" (or "cancel", "stop it", "that's enough") stops whatever Argus is doing, like
  pressing Stop or Esc twice.
* **Spoken answers** use your computer's own voices in the page (speechSynthesis): nothing leaves the computer.
* **Live mode** (optional, needs an OpenAI key): a continuous voice conversation with OpenAI's Realtime model, the
  closest thing to talking to a person. The live model never acts on its own: it hands each task to Argus
  (`ask_argus`), which runs it with the usual tools and approvals, and it can look at the app in front only when the
  screen switch is on (`look_at_screen`). Argus mints a short-lived key for the page; your API key never reaches it.
"""

from __future__ import annotations

import os
import re
import tempfile
import threading
import time

from . import runtime, skills

DEFAULTS = {"stt": "auto", "speak": False, "voice": "", "rate": 1.0, "local_model": "base", "language": "",
            "live_model": "gpt-realtime-2.1", "live_voice": "marin"}
STT_CHOICES = ("auto", "local", "cloud")
LOCAL_MODELS = ("tiny", "base", "small")
LIVE_VOICES = ("marin", "cedar", "alloy", "ash", "ballad", "coral", "echo", "sage", "shimmer", "verse")
MAX_CLIP = 25 * 1024 * 1024
STOP_RE = re.compile(r"^\W*(stop|cancel|stop it|stop now|that'?s enough|enough|abort|halt)\W*$", re.I)

_MODEL = {"name": None, "model": None}
_LOCK = threading.Lock()


class VoiceError(RuntimeError):
    pass


def settings() -> dict:
    cur = skills.store().get("voice_settings", {}) or {}
    return {**DEFAULTS, **{k: v for k, v in cur.items() if k in DEFAULTS}}


def save_settings(patch: dict) -> dict:
    cur = settings()
    if "stt" in patch:
        if patch["stt"] not in STT_CHOICES:
            raise VoiceError("stt must be auto, local or cloud")
        cur["stt"] = patch["stt"]
    if "speak" in patch:
        cur["speak"] = bool(patch["speak"])
    if "voice" in patch:
        cur["voice"] = str(patch["voice"] or "")[:120]
    if "rate" in patch:
        cur["rate"] = max(0.5, min(2.0, float(patch["rate"])))
    if "local_model" in patch:
        if patch["local_model"] not in LOCAL_MODELS:
            raise VoiceError("local_model must be tiny, base or small")
        cur["local_model"] = patch["local_model"]
    if "language" in patch:
        lang = str(patch["language"] or "").strip().lower()
        if lang and not re.fullmatch(r"[a-z]{2,3}", lang):
            raise VoiceError("language is a code like en, bn or de, or empty to detect it")
        cur["language"] = lang
    if "live_voice" in patch:
        if patch["live_voice"] not in LIVE_VOICES:
            raise VoiceError("unknown live voice")
        cur["live_voice"] = patch["live_voice"]
    if "live_model" in patch:
        m = str(patch["live_model"] or "")
        if not re.fullmatch(r"gpt-realtime[\w.\-]*", m):
            raise VoiceError("live_model must be an OpenAI realtime model, e.g. gpt-realtime-2.1")
        cur["live_model"] = m
    skills.store().put("voice_settings", cur)
    return settings()


def _load_error() -> Exception | None:
    """Why on-device speech-to-text can't run here (not installed, or a library in it won't load), or None."""
    try:
        import faster_whisper  # noqa: F401
    except Exception as e:  # noqa: BLE001 - a missing package and a library that won't load both mean "not here"
        return e
    return None


def local_available() -> bool:
    return _load_error() is None


def local_missing() -> str:
    """What to tell you when on-device speech-to-text can't run here, or "" when it can. The desktop app has no pip and
    every download includes it, so app users are sent to the download. From source it's the lock file: `pip install
    'argus[voice]'` in a Python without Argus installs an unrelated PyPI package that is also called argus."""
    err = _load_error()
    if err is None:
        return ""
    why = f"couldn't start ({type(err).__name__}: {str(err)[:160]})"
    if runtime.FROZEN:
        from .updater import RELEASES

        why = "isn't in this copy of Argus" if isinstance(err, ModuleNotFoundError) else why
        return (f"On-device speech-to-text {why}. Every download includes it: download Argus again from "
                f"{RELEASES}/latest and install it over this one.")
    why = "isn't installed" if isinstance(err, ModuleNotFoundError) else why
    return (f"On-device speech-to-text {why}. Install it in your Argus folder with: "
            ".venv/bin/pip install -r requirements-voice.lock (the model downloads once, about 140 MB).")


def cloud_engine() -> tuple[str, str] | None:
    """(litellm model, provider name) for speech-to-text through your own key, or None."""
    if os.environ.get("OPENAI_API_KEY"):
        return "whisper-1", "OpenAI"
    if os.environ.get("GROQ_API_KEY"):
        return "groq/whisper-large-v3-turbo", "Groq"
    return None


def status() -> dict:
    c = cloud_engine()
    missing = local_missing()
    return {**settings(), "local": not missing, "local_missing": missing, "cloud": c[1] if c else "",
            "live": bool(os.environ.get("OPENAI_API_KEY")), "live_voices": list(LIVE_VOICES)}


def is_stop(text: str) -> bool:
    return bool(STOP_RE.match(text or ""))


def _suffix(mime: str) -> str:
    m = (mime or "").split(";")[0].strip().lower()
    return {"audio/webm": ".webm", "audio/ogg": ".ogg", "audio/mp4": ".m4a", "audio/mpeg": ".mp3", "audio/wav": ".wav",
            "audio/x-wav": ".wav", "audio/aiff": ".aiff", "audio/x-aiff": ".aiff"}.get(m, ".webm")


def _decode(path: str):
    """The clip as 16 kHz mono float32 samples. Done here rather than by faster-whisper, whose decoder breaks with
    newer PyAV releases."""
    import av
    import numpy as np

    out = []
    rs = av.audio.resampler.AudioResampler(format="s16", layout="mono", rate=16000)
    with av.open(path, mode="r") as c:
        for frame in c.decode(audio=0):
            for f in rs.resample(frame) or []:
                out.append(f.to_ndarray().reshape(-1))
        for f in rs.resample(None) or []:
            out.append(f.to_ndarray().reshape(-1))
    if not out:
        raise VoiceError("the recording had no sound")
    return np.concatenate(out).astype(np.float32) / 32768.0


def _local(path: str, cfg: dict) -> str:
    from faster_whisper import WhisperModel

    with _LOCK:
        if _MODEL["name"] != cfg["local_model"]:
            _MODEL["model"] = WhisperModel(cfg["local_model"], device="cpu", compute_type="int8")
            _MODEL["name"] = cfg["local_model"]
        segs, _info = _MODEL["model"].transcribe(_decode(path), language=cfg["language"] or None, beam_size=1,
                                                 vad_filter=True)
        return " ".join(s.text.strip() for s in segs).strip()


def _cloud(path: str, cfg: dict) -> str:
    import litellm

    eng = cloud_engine()
    if not eng:
        raise VoiceError("no OpenAI or Groq key is connected for speech-to-text")
    with open(path, "rb") as f:
        r = litellm.transcription(model=eng[0], file=f, language=cfg["language"] or None)
    return str(getattr(r, "text", "") or (r.get("text") if isinstance(r, dict) else "")).strip()


def transcribe(audio: bytes, mime: str = "audio/webm") -> dict:
    """Speech to text. {"text", "engine", "stop", "seconds"}. The clip is deleted right after."""
    if not audio:
        raise VoiceError("the recording was empty")
    if len(audio) > MAX_CLIP:
        raise VoiceError("the recording is too long (over 25 MB)")
    cfg = settings()
    mode = cfg["stt"]
    if mode == "auto":
        mode = "local" if local_available() else ("cloud" if cloud_engine() else "")
    if not mode:
        raise VoiceError(f"{local_missing()} Or connect an OpenAI or Groq key and choose 'Your AI provider' in "
                         "Settings → Voice.")
    if mode == "local" and not local_available():
        raise VoiceError(local_missing())
    t = time.time()
    fd, path = tempfile.mkstemp(suffix=_suffix(mime), prefix="argus-voice-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(audio)
        text = _local(path, cfg) if mode == "local" else _cloud(path, cfg)
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
    engine = "on this computer" if mode == "local" else (cloud_engine() or ("", "cloud"))[1]
    return {"text": text, "engine": engine, "stop": is_stop(text), "seconds": round(time.time() - t, 2)}


# --------------------------------------------------------------------------- live mode (OpenAI Realtime)

LIVE_INSTRUCTIONS = """You are Argus's voice. Speak briefly and naturally, like a helpful colleague at the user's desk.
You can't act yourself. For anything that needs doing or looking up (apps on this computer, files, email, the web,
documents), call ask_argus with the task in the user's words plus anything you learned; Argus does it with its tools and
asks the user before anything that sends, buys, deletes or changes things. While it works, say one short line such as
"On it". When it answers, tell the user the result in a sentence or two. If the user wants you to see their screen, call
look_at_screen. If the user says stop, call stop_argus. Never read out long text, IDs or links; summarise."""

LIVE_TOOLS = [
    {"type": "function", "name": "ask_argus",
     "description": "Hand a task or question to Argus, which can use the apps on this computer, files, email, calendar, "
                    "the web and documents, asking the user before consequential steps. Returns Argus's answer.",
     "parameters": {"type": "object", "properties": {
         "task": {"type": "string", "description": "What to do or find out, with every detail the user gave"},
         "mode": {"type": "string", "enum": ["do", "show"],
                  "description": "do: Argus does it. show: Argus points on screen and the user clicks"}},
         "required": ["task"]}},
    {"type": "function", "name": "look_at_screen",
     "description": "See the app window the user is working in (only when they have allowed Argus to see the screen).",
     "parameters": {"type": "object", "properties": {}}},
    {"type": "function", "name": "stop_argus", "description": "Stop whatever Argus is doing right now.",
     "parameters": {"type": "object", "properties": {}}},
]


def live_session(front_app: str = "") -> dict:
    """Mint a short-lived OpenAI Realtime key for the page. Your API key stays here."""
    import httpx

    key = os.environ.get("OPENAI_API_KEY")
    if not key:
        raise VoiceError("live mode needs an OpenAI API key (Settings → Models)")
    cfg = settings()
    instr = LIVE_INSTRUCTIONS + (f"\nThe user is working in {front_app}." if front_app else "")
    body = {"expires_after": {"anchor": "created_at", "seconds": 600},
            "session": {"type": "realtime", "model": cfg["live_model"], "instructions": instr, "tools": LIVE_TOOLS,
                        "tool_choice": "auto",
                        "audio": {"output": {"voice": cfg["live_voice"]},
                                  "input": {"turn_detection": {"type": "server_vad", "silence_duration_ms": 600}}}}}
    try:
        r = httpx.post("https://api.openai.com/v1/realtime/client_secrets", json=body, timeout=20,
                       headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    except httpx.HTTPError as e:
        raise VoiceError(f"couldn't reach OpenAI: {type(e).__name__}")
    if r.status_code >= 400:
        try:
            msg = r.json().get("error", {}).get("message", "")
        except Exception:
            msg = ""
        raise VoiceError(f"OpenAI refused the live session ({r.status_code}){': ' + msg[:200] if msg else ''}")
    d = r.json()
    if not str(d.get("value", "")).startswith("ek_"):
        raise VoiceError("OpenAI didn't return a live key")
    return {"key": d["value"], "expires_at": d.get("expires_at"), "model": cfg["live_model"]}
