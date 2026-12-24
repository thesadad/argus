"""Voice: push-to-talk speech-to-text, the "stop" phrase, settings, and minting live-mode keys."""

import shutil
import subprocess
import sys
import threading
import time

import pytest

from argus import voice

from test_webapp import H, login, web  # noqa: F401  (fixture)


def test_stop_phrases():
    for t in ("stop", "Stop.", "  cancel!", "stop it", "That's enough", "abort", "Hey Argus, stop.", "Okay August, stop it now", "Please stop",
              "Never mind."):
        assert voice.is_stop(t), t
    for t in ("stop the music in Spotify", "don't stop", "cancel my 3pm meeting", "", "Hey Argus", "Hey Argus, stop the music"):
        assert not voice.is_stop(t), t


@pytest.mark.parametrize("text", ["Draw Leo Messi as a character in", "Send it to", "Make a list with eggs and", "Hey Argus.", "Can you please",
                                  "Hey Argus, I want to", "Open Notes,", "Write a letter to my", "Um", "Okay", "Name it something like"])
def test_a_sentence_that_goes_on(text):
    assert voice.unfinished(text), text


@pytest.mark.parametrize("text", ["Draw Leo Messi as a character in Blender.", "Zoom in", "Scroll down", "Turn it on", "Where is it from?",
                                  "Please log me in", "What is this about?", "Delete it.", "Move it over", "Stop"])
def test_a_sentence_that_is_whole(text):
    assert not voice.unfinished(text), text


# --------------------------------------------------------------------------- which model, and which language

@pytest.fixture
def here(monkeypatch):
    """A computer with what each test puts on it."""
    it = {"models": {"base"}, "chip": ("mps", "float16"), "memory": 24}
    monkeypatch.setattr(voice, "on_disk", lambda name: "/models/" + name if name in it["models"] else "")
    monkeypatch.setattr(voice, "_chip", lambda: it["chip"])
    monkeypatch.setattr(voice, "_memory", lambda: it["memory"])
    monkeypatch.setattr(voice, "local_available", lambda: True)
    return it


def test_the_best_model_that_is_quick_here(isolated, here):
    assert (voice.model_now(), voice.better()) == ("base", "large")  # it says there's a better one, and downloads nothing by itself
    here["models"].add("large")
    assert (voice.model_now(), voice.better()) == ("large", "")
    here["memory"] = 8  # there it would slow everything else down
    assert (voice.model_now(), voice.better()) == ("base", "")
    here.update(memory=24, chip=None)  # on the processor alone you'd wait four seconds
    assert voice.model_now() == "base"
    voice.save_settings({"local_model": "small"})
    assert voice.model_now() == "small"  # your own choice counts


def test_the_old_default_was_never_a_choice(isolated, here):
    from argus import skills

    here["models"].add("large")
    skills.store().put("voice_settings", {"local_model": "base", "speak": True})  # what 0.5.1 saved with any other switch
    assert voice.settings()["local_model"] == "auto" and voice.model_now() == "large" and voice.settings()["speak"] is True
    voice.save_settings({"local_model": "base"})
    assert voice.settings()["local_model"] == "base" and voice.model_now() == "base"


def test_a_bigger_model_comes_only_when_you_say_so(isolated, here, monkeypatch):
    import huggingface_hub

    got = []
    monkeypatch.setattr(voice, "_GETTING", {})
    monkeypatch.setattr(huggingface_hub, "snapshot_download", lambda repo, allow_patterns: got.append(repo) or here["models"].add("large"))
    voice.status(), voice.ready(), voice.model_now()
    assert got == []
    with pytest.raises(voice.VoiceError, match="no such"):
        voice.get_model("someone/else")
    voice.get_model("large")
    end = time.time() + 3
    while voice._GETTING and time.time() < end:
        time.sleep(0.01)
    assert got == ["mobiuslabsgmbh/faster-whisper-large-v3-turbo"] and voice.getting() is None and voice.model_now() == "large"

    def fails(repo, allow_patterns):
        raise OSError("No space left on device")
    here["models"].discard("large")
    monkeypatch.setattr(huggingface_hub, "snapshot_download", fails)
    voice.get_model("large")
    while not voice._GETTING.get("error") and time.time() < end:
        time.sleep(0.01)
    assert "No space left" in voice.getting()["error"] and voice.model_now() == "base"


class Whisper:
    """Knows how sure the model is of each language."""

    def __init__(self, **sure):
        import numpy as np

        self.sure, self.model = sure, self
        self.feature_extractor = type("F", (), {"nb_max_frames": 3000, "__call__": lambda me, samples: np.zeros((80, 100), "float32")})()

    def encode(self, features):
        return features

    def detect_language(self, heard):
        return [[(f"<|{k}|>", v) for k, v in self.sure.items()]]


def test_it_expects_the_languages_of_this_computer(monkeypatch):
    pytest.importorskip("faster_whisper")
    monkeypatch.setattr(voice, "languages", lambda: ["bn", "en"])
    assert voice._which_language(Whisper(ms=0.5, en=0.3, bn=0.1), None) == "en"  # a short English sentence isn't Malay
    assert voice._which_language(Whisper(ar=0.6, en=0.05, bn=0.2), None) == "bn"
    assert voice._which_language(Whisper(de=0.95, en=0.04), None) == "de"  # you really speak German now
    monkeypatch.setattr(voice, "languages", lambda: ["xx"])
    assert voice._which_language(Whisper(ms=0.5, en=0.3), None) == "ms"


def test_languages_of_this_computer(monkeypatch):
    if sys.platform == "linux":
        monkeypatch.setenv("LANGUAGE", "nb_NO:de_DE.UTF-8")
        assert voice.languages() == ["no", "de", "en"]
    assert "en" in voice.languages() and all(len(x) in (2, 3) for x in voice.languages())


def test_the_language_of_a_request():
    for t in ("Draw Leo Messi as a character", "put a table with three rows into it", "make it bold"):
        assert voice.language_of(t) == "English", t
    for t in ("Zeichne Leo Messi als Figur", "Leo Messi", "", "আমাকে একটা ছবি আঁকো", "Mach das Fenster zu"):
        assert voice.language_of(t) == "", t  # it isn't English; the model follows it by itself
    assert voice.language_of("anything", "bn") == "Bangla" and voice.language_of("anything", "de-DE") == "German"
    assert voice.language_of("anything", "xx") == ""


def test_what_the_model_is_told_about_a_spoken_request(isolated):
    assert voice.told({}) == ""
    typed_answer = voice.told({"spoken": True, "spoken_in": "en"})
    assert "Leo Messi" in typed_answer and "Answer in English." in typed_answer and "hear your answer" not in typed_answer
    heard = voice.told({"spoken": True, "spoken_in": "bn", "aloud": True}, app_work=True)
    assert "one or two short" in heard and '"say"' in heard and "Answer in" not in heard  # app work names the language itself
    voice.save_settings({"updates": False})
    assert '"say"' not in voice.told({"spoken": True, "aloud": True}, app_work=True)


def test_what_is_written_for_noise_is_nothing():
    for t in ("", "Thank you.", "you", "[Music]", "Thanks for watching!"):
        assert voice._nothing(t, 0.3), t
    assert not voice._nothing("Thank you.", 1.1) and not voice._nothing("Undo", 0.3)


class Model:
    """Speech-to-text that writes what it's told to, and notes who was asked."""

    def __init__(self, name, texts, asked):
        self.name, self.texts, self.asked, self.heard, self.model = name, texts, asked, (None, None), self

    def transcribe(self, said, language, prefix=None, **more):
        self.asked.append((self.name, language, prefix))
        text = self.texts[self.name]
        if isinstance(text, Exception):
            raise text
        return [type("S", (), {"text": " " + text, "avg_logprob": -0.1})()], None


@pytest.fixture
def heard(isolated, here, monkeypatch):
    np = pytest.importorskip("numpy")
    here["models"].add("large")
    it = {"texts": {}, "asked": [], "secs": 1.0, "sound": np.zeros(voice.RATE * 3, "float32")}
    made = {}

    def engine(name):
        device = "cpu" if voice._CHIP["off"] else "mps"
        return made.setdefault((name, device), {"model": Model(name, it["texts"], it["asked"]), "device": device, "lock": threading.Lock()})
    monkeypatch.setattr(voice, "_CHIP", {"off": False})
    monkeypatch.setattr(voice, "_ENGINES", {})
    monkeypatch.setattr(voice, "_engine", engine)
    monkeypatch.setattr(voice, "_spoken", lambda s: [{"start": 0, "end": int(it["secs"] * voice.RATE)}] if it["secs"] else [])
    monkeypatch.setattr(voice, "_since_last_word", lambda s: 0.5)
    monkeypatch.setattr(voice, "_which_language", lambda m, s: "en")
    return it


def test_short_commands_come_from_the_quick_model(heard):
    heard["texts"].update(base="Scroll down.", large="Scroll down.")
    got = voice.hear(heard["sound"])
    assert got["command"] and got["text"] == "Scroll down." and [a[0] for a in heard["asked"]] == ["base"]
    heard["asked"].clear()
    heard["texts"].update(base="Draw Liu Misi.", large="Draw Leo Messi.")
    assert voice.hear(heard["sound"])["text"] == "Draw Leo Messi." and [a[0] for a in heard["asked"]] == ["base", "large"]
    heard["asked"].clear()
    heard["secs"] = 4.0  # nobody says a short command for four seconds
    voice.hear(heard["sound"])
    assert [a[0] for a in heard["asked"]] == ["large"]
    heard["secs"] = 0
    assert voice.hear(heard["sound"])["text"] == "" and len(heard["asked"]) == 1  # nobody spoke: no model writes anything


def test_when_the_graphics_chip_gives_up_the_processor_does_it(heard):
    heard["texts"].update(large=RuntimeError("out of memory"), base="Make a list with milk and eggs.")
    heard["secs"] = 4.0
    assert voice.hear(heard["sound"])["text"] == "Make a list with milk and eggs."
    assert [a[0] for a in heard["asked"]] == ["large", "base"] and voice._CHIP["off"]  # the small one, or you'd wait too long
    heard["texts"]["base"] = RuntimeError("broken")
    with pytest.raises(RuntimeError, match="broken"):  # the processor can't do it either: say so
        voice.hear(heard["sound"], "base")


def test_the_best_model_is_told_how_your_apps_are_spelled(heard, monkeypatch):
    """"Open Critter" was Krita. The small model glues words together when it's told, and Bangla came out in Latin letters."""
    from argus import desktopctl

    told, write = [], Model.transcribe
    monkeypatch.setattr(Model, "transcribe", lambda self, *a, **more: told.append((self.name, more["initial_prompt"])) or write(self, *a, **more))
    monkeypatch.setattr(desktopctl, "own_apps", lambda: ["Inkscape", "Krita"])
    heard["texts"].update(base="Open critter.", large="Open Krita.")
    assert voice.hear(heard["sound"])["text"] == "Open Krita." and told == [("base", None), ("large", "Open Inkscape and Krita and draw a cat.")]
    monkeypatch.setattr(voice, "_which_language", lambda m, s: "bn")
    voice.hear(heard["sound"], "large")
    monkeypatch.setattr(voice, "_which_language", lambda m, s: "en")
    monkeypatch.setattr(desktopctl, "own_apps", lambda: [])
    voice.hear(heard["sound"], "large")
    monkeypatch.setattr(desktopctl, "own_apps", lambda: 1 / 0)
    assert voice.hear(heard["sound"], "large")["text"] == "Open Krita." and told[2:] == [("large", None)] * 3
    monkeypatch.setattr(desktopctl, "own_apps", lambda: ["Audacity", "Blender", "FreeCAD", "Inkscape", "Krita"])
    assert voice._app_names("large", "en") == "Open Audacity, Blender, FreeCAD and Inkscape and draw a cat. Did you like Krita?"


def test_only_the_newest_part_of_a_recording_is_worth_it(isolated, monkeypatch):
    monkeypatch.setattr(voice, "local_available", lambda: True)
    monkeypatch.setattr(voice, "_NEWEST", {})
    asked = []

    def local(path, cfg, wanted):
        asked.append(wanted)
        return {"text": "Draw a", "language": "en", "sure": 0.9, "quiet": 0.5}
    monkeypatch.setattr(voice, "_local", local)
    r = voice.transcribe(b"x", "audio/webm", "abc-1")
    assert r["open"] and r["language"] == "en" and asked[0]()
    voice.transcribe(b"x", "audio/webm", "abc-2")
    voice.transcribe(b"x", "audio/webm", "other-1")
    voice.transcribe(b"x", "audio/webm", "no number")
    assert [w() for w in asked] == [False, True, True, True]  # you've said more meanwhile
    for n in range(40):
        voice.transcribe(b"x", "audio/webm", f"r{n}-1")
    assert len(voice._NEWEST) <= 22


def test_the_model_for_hey_argus_stays_loaded(monkeypatch):
    old = time.time() - voice.KEEP - 5
    monkeypatch.setattr(voice, "_ENGINES", {"base": {"at": old}, "large": {"at": old}})
    monkeypatch.setattr(voice, "PINNED", {"base"})
    monkeypatch.setattr(voice.time, "sleep", lambda s: None)
    voice._unload_later("large")  # returns once it's gone
    assert list(voice._ENGINES) == ["base"]
    voice.PINNED.clear()
    voice._unload_later("base")
    assert voice._ENGINES == {}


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

    def fake_local(path, cfg, wanted):
        seen["path"] = path
        assert open(path, "rb").read() == b"RIFF" and wanted()
        return {"text": "Stop.", "quiet": 0.7}

    monkeypatch.setattr(voice, "local_available", lambda: True)
    monkeypatch.setattr(voice, "_local", fake_local)
    r = voice.transcribe(b"RIFF", "audio/wav")
    assert r["text"] == "Stop." and r["stop"] is True and r["engine"] == "on this computer" and r["quiet"] == 0.7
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
    monkeypatch.setattr(voice, "transcribe", lambda b, m, clip="": {"text": "hi " + m, "stop": False, "engine": "x", "seconds": 0})
    r = web.post("/api/voice/transcribe", content=b"abc", headers={**H, "content-type": "audio/ogg"})
    assert r.json()["text"] == "hi audio/ogg"
    assert {"wake", "updates", "wake_cant", "wake_on", "wake_problem", "model", "better", "getting", "models"} <= set(d) and d["wake"] is None
    done = []
    monkeypatch.setattr(voice, "ready", lambda: done.append("ready"))
    monkeypatch.setattr(voice, "get_model", lambda name: done.append(name))
    assert web.post("/api/voice/ready", headers=H).json() == {"ok": True}
    assert web.post("/api/voice/model", json={"name": "large"}, headers=H).json()["stt"] == "auto" and done == ["ready", "large"]
    assert web.post("/api/voice/model", json={"name": "large"}).status_code == 403  # another site's page can't start a download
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
