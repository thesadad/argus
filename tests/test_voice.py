"""Voice: push-to-talk speech-to-text, the "stop" phrase, settings, and minting live-mode keys."""

import shutil
import subprocess
import sys

import pytest

from argus import voice

from test_webapp import H, login, web  # noqa: F401  (fixture)


def test_stop_phrases():
    for t in ("stop", "Stop.", "  cancel!", "stop it", "That's enough", "abort"):
        assert voice.is_stop(t), t
    for t in ("stop the music in Spotify", "don't stop", "cancel my 3pm meeting", ""):
        assert not voice.is_stop(t), t


def test_settings_validate(isolated):
    assert voice.settings()["stt"] == "auto" and voice.settings()["speak"] is False
    s = voice.save_settings({"stt": "cloud", "speak": True, "language": "BN", "rate": 9, "live_voice": "cedar"})
    assert (s["stt"], s["speak"], s["language"], s["rate"], s["live_voice"]) == ("cloud", True, "bn", 2.0, "cedar")
    for bad in ({"stt": "shell"}, {"local_model": "huge"}, {"language": "english!"}, {"live_voice": "x"},
                {"live_model": "gpt-4o; rm"}):
        with pytest.raises(voice.VoiceError):
            voice.save_settings(bad)


def test_transcribe_without_any_engine_says_how(isolated, monkeypatch):
    monkeypatch.setattr(voice, "_load_error", lambda: ModuleNotFoundError("No module named 'faster_whisper'"))
    monkeypatch.setattr(voice.runtime, "FROZEN", False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    # from source: the pinned lock file, not `pip install 'argus[voice]'`, which in a Python without Argus installs an
    # unrelated PyPI package also called argus
    with pytest.raises(voice.VoiceError,
                       match=r"isn't installed.*pip install -r requirements-voice\.lock.*Your AI provider"):
        voice.transcribe(b"abc", "audio/webm")
    with pytest.raises(voice.VoiceError, match="empty"):
        voice.transcribe(b"", "audio/webm")
    with pytest.raises(voice.VoiceError, match="too long"):
        voice.transcribe(b"x" * (voice.MAX_CLIP + 1), "audio/webm")


def test_app_users_are_sent_to_the_download_not_pip(isolated, monkeypatch):
    """The desktop app can't pip install anything; every download includes on-device speech-to-text."""
    monkeypatch.setattr(voice.runtime, "FROZEN", True)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.setattr(voice, "_load_error", lambda: ModuleNotFoundError("No module named 'faster_whisper'"))
    voice.save_settings({"stt": "local"})
    with pytest.raises(voice.VoiceError) as e:
        voice.transcribe(b"abc", "audio/webm")
    msg = str(e.value)
    assert "isn't in this copy of Argus" in msg and "releases/latest" in msg and "pip" not in msg
    d = voice.status()
    assert d["local"] is False and d["local_missing"] == msg

    # Included but a library won't load (an old OS, a damaged install): say why, and still no pip.
    monkeypatch.setattr(voice, "_load_error", lambda: ImportError("dlopen(libavcodec.dylib): image not found"))
    msg = voice.local_missing()
    assert "couldn't start" in msg and "libavcodec" in msg and "releases/latest" in msg and "pip" not in msg

    monkeypatch.setattr(voice, "_load_error", lambda: None)
    assert voice.local_missing() == "" and voice.status()["local"] is True


def test_transcribe_routes_and_deletes_the_clip(isolated, monkeypatch):
    seen = {}

    def fake_local(path, cfg):
        seen["path"] = path
        assert open(path, "rb").read() == b"RIFF"
        return "Stop."

    monkeypatch.setattr(voice, "local_available", lambda: True)
    monkeypatch.setattr(voice, "_local", fake_local)
    r = voice.transcribe(b"RIFF", "audio/wav")
    assert r["text"] == "Stop." and r["stop"] is True and r["engine"] == "on this computer"
    assert seen["path"].endswith(".wav")
    import os

    assert not os.path.exists(seen["path"])  # never stored

    # Cloud only when chosen (or nothing local), through your own key.
    monkeypatch.setenv("GROQ_API_KEY", "x")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr(voice, "_cloud", lambda path, cfg: "hello")
    voice.save_settings({"stt": "cloud"})
    assert voice.transcribe(b"RIFF", "audio/webm")["engine"] == "Groq"


@pytest.mark.skipif(sys.platform != "darwin" or not shutil.which("say") or not voice.local_available(),
                    reason="needs macOS 'say' and faster-whisper")
def test_real_speech_on_this_computer(isolated, tmp_path):
    clip = tmp_path / "c.aiff"
    subprocess.run(["say", "-o", str(clip), "Open Notes and make a shopping list."], check=True)
    voice.save_settings({"local_model": "tiny"})
    r = voice.transcribe(clip.read_bytes(), "audio/aiff")
    assert "shopping list" in r["text"].lower()


def test_live_session_keeps_your_key(isolated, monkeypatch):
    import httpx

    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(voice.VoiceError, match="OpenAI API key"):
        voice.live_session()
    monkeypatch.setenv("OPENAI_API_KEY", "sk-real-key")
    sent = {}

    def fake_post(url, json, timeout, headers):
        sent.update(url=url, body=json, auth=headers["Authorization"])
        return httpx.Response(200, json={"value": "ek_short", "expires_at": 123})

    monkeypatch.setattr(httpx, "post", fake_post)
    r = voice.live_session("Keynote")
    assert r == {"key": "ek_short", "expires_at": 123, "model": "gpt-realtime-2.1"}
    assert sent["url"].endswith("/v1/realtime/client_secrets") and sent["auth"] == "Bearer sk-real-key"
    sess = sent["body"]["session"]
    assert {t["name"] for t in sess["tools"]} == {"ask_argus", "look_at_screen", "stop_argus"}
    assert "Keynote" in sess["instructions"] and sent["body"]["expires_after"]["seconds"] <= 600
    monkeypatch.setattr(httpx, "post", lambda *a, **k: httpx.Response(401, json={"error": {"message": "bad key"}}))
    with pytest.raises(voice.VoiceError, match="401.*bad key"):
        voice.live_session()


def test_voice_endpoints(web, monkeypatch):  # noqa: F811
    assert web.get("/api/voice").status_code == 401
    login(web)
    d = web.get("/api/voice").json()
    assert d["stt"] == "auto" and "local" in d and "live_voices" in d
    assert web.patch("/api/voice", json={"speak": True}, headers=H).json()["speak"] is True
    assert web.patch("/api/voice", json={"stt": "nope"}, headers=H).status_code == 400
    monkeypatch.setattr(voice, "transcribe", lambda b, m: {"text": "hi " + m, "stop": False, "engine": "x", "seconds": 0})
    r = web.post("/api/voice/transcribe", content=b"abc", headers={**H, "content-type": "audio/ogg"})
    assert r.json()["text"] == "hi audio/ogg"
    monkeypatch.setattr(voice, "live_session", lambda front="": {"key": "ek_1", "expires_at": 1, "model": "m", "front": front})
    r = web.post("/api/voice/live", json={"front_app": "Pages<script>"}, headers=H)
    assert r.headers["cache-control"] == "no-store" and r.json()["front"] == "Pagesscript"


def test_page_may_reach_openai_realtime_only(web):  # noqa: F811
    csp = web.get("/login").headers["content-security-policy"]
    connect = [p for p in csp.split(";") if "connect-src" in p][0]
    assert connect.split() == ["connect-src", "'self'", "https://api.openai.com"]


def test_desktop_app_declares_microphone_use():
    from pathlib import Path

    spec = (Path(__file__).resolve().parent.parent / "packaging" / "argus.spec").read_text()
    assert "NSMicrophoneUsageDescription" in spec


def test_desktop_app_carries_the_voice_activity_model():
    """faster-whisper loads its voice-activity model from a file next to its code; a build that leaves the file out
    fails on every clip ("couldn't turn that into text (NoSuchFile)")."""
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    spec = (root / "packaging" / "argus.spec").read_text()
    data = spec[spec.index("for pkg in ("):spec.index("datas += collect_data_files(pkg)")]
    assert '"faster_whisper"' in data
    assert "get_vad_model()" in (root / "packaging" / "smoke.py").read_text()


def test_downloads_include_on_device_speech_to_text():
    """The release workflow installs the pinned voice packages with the rest, the build keeps their libraries, and the
    smoke test fails a build without them, so no download ships without on-device speech-to-text."""
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    lock = (root / "requirements-voice.lock").read_text()
    pins = dict(line.split("==") for line in lock.splitlines() if line.strip() and not line.startswith("#"))
    assert set(pins) == {"av", "ctranslate2", "faster-whisper"}
    # faster-whisper's other dependencies are pinned in the main lock, so the install is the same every time
    main = (root / "requirements.lock").read_text().lower()
    for dep in ("huggingface_hub==", "tokenizers==", "onnxruntime==", "tqdm==", "numpy==", "pyyaml=="):
        assert dep in main, dep
    release = (root / ".github" / "workflows" / "release.yml").read_text()
    assert "pip install -r requirements.lock -r requirements-voice.lock" in release
    assert '"requirements-voice.lock"' in release  # changing it builds and smoke-tests the downloads
    assert 'collect_dynamic_libs("ctranslate2")' in (root / "packaging" / "argus.spec").read_text()
    smoke = (root / "packaging" / "smoke.py").read_text()
    assert "--no-voice" in smoke and "get_supported_compute_types" in smoke and "_decode(" in smoke
