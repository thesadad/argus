"""Voice: talk to Argus, hear it answer, and a live voice mode.

* **Push-to-talk.** The chat and the bar record your voice in the page (the microphone is only on while the mic
  button is lit) and send the clip here. Clips are never stored.
* **"Hey Argus"** (ears.py, off until you turn it on): the Mac app listens for those two words, on this computer only,
  and shows a small voice window over whatever you're doing.
* **Which speech model.** OpenAI's open Whisper models, run **on this computer** by faster-whisper (in every download;
  from source, requirements-voice.lock). "auto" takes the best one that is quick here: the large one (1.6 GB, about 7
  in 100 words wrong in our test) where the graphics chip can run it and it has been downloaded, otherwise the small
  "base" (140 MB, about 16 in 100). The large one is only downloaded when you say so. If on-device speech isn't
  installed, or you choose it, the clip goes to your own OpenAI or Groq key instead.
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
import platform
import re
import sys
import tempfile
import threading
import time
from pathlib import Path

from . import runtime, skills

# wake: listen for "Hey Argus" (None: you haven't been asked yet). updates: say out loud what it's doing then.
# follow: after an answer you can go on talking without "Hey Argus".
DEFAULTS = {"stt": "auto", "speak": False, "voice": "", "rate": 1.0, "local_model": "auto", "language": "",
            "live_model": "gpt-realtime-2.1", "live_voice": "marin", "wake": None, "updates": True, "follow": True,
            "taught": None,  # what a lesson learned about how you say "Hey Argus" (ears.Lesson): numbers and spellings, no sound
            "stays": False}  # wake: None until you've decided about "Hey Argus"; stays: you know that Argus runs on without its window
STT_CHOICES = ("auto", "local", "cloud")
# Where each model comes from, best source first, and the megabytes to download.
MODELS = {"tiny": (("Systran/faster-whisper-tiny",), 75), "base": (("Systran/faster-whisper-base",), 140),
          "small": (("Systran/faster-whisper-small",), 480),
          "large": (("mobiuslabsgmbh/faster-whisper-large-v3-turbo", "deepdml/faster-whisper-large-v3-turbo-ct2"), 1600)}
LOCAL_MODELS = ("auto", *MODELS)
RATE = 16000  # samples a second, what the models work with
KEEP = 600  # seconds a loaded model stays ready after its last use
FOREIGN = 0.9  # how sure the model must be of a language this computer isn't set to
LIVE_VOICES = ("marin", "cedar", "alloy", "ash", "ballad", "coral", "echo", "sage", "shimmer", "verse")
MAX_CLIP = 25 * 1024 * 1024
_NAME = r"(?:(?:hey|hi|ok|okay)\W+)?(?:(?:a[rl]+g[uoe]s+|august)\W+)?"  # "Hey Argus", as it may be heard
STOP_RE = re.compile(rf"^\W*{_NAME}(?:please\W+)?(?:stop|cancel|that'?s enough|enough|abort|halt|never\s?mind)"
                     r"(?:\W+(?:it|that|this|now|please|argus))*\W*$", re.I)

_ENGINES: dict[str, dict] = {}  # name -> {"model", "device", "at", "lock"}
_LOAD = threading.Lock()
_CHIP: dict = {"off": False}  # the graphics chip failed once: the processor does it from then on
_NEWEST: dict[str, int] = {}  # recording -> its latest clip: an older one still waiting isn't worth the time
_GETTING: dict = {}  # the download that is running: {"name", "error"}
HOOKS: list = []  # called after a change of settings (ears.py starts and stops listening)
PINNED: set[str] = set()  # models that stay loaded: the one that listens for "Hey Argus"


class VoiceError(RuntimeError):
    pass


def settings() -> dict:
    cur = skills.store().get("voice_settings", {}) or {}
    if cur.get("local_model") == "base" and not cur.get("v"):  # until 0.5.1 this was the default, saved with any other choice
        cur = {**cur, "local_model": "auto"}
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
            raise VoiceError("local_model must be auto, tiny, base, small or large")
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
    for k in ("wake", "updates", "follow", "stays"):
        if k in patch:
            cur[k] = bool(patch[k])
    skills.store().put("voice_settings", {**cur, "v": 2})
    for fn in list(HOOKS):
        try:
            fn()
        except Exception:  # noqa: BLE001 - a listener that fails must not undo your choice
            pass
    return settings()


def teach(learned: dict | None) -> None:
    """Keep what the lesson learned about your voice; None: forget it."""
    skills.store().put("voice_settings", {**settings(), "taught": learned, "v": 2})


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
            ".venv/bin/pip install -r requirements-voice.lock (its small model downloads once, about 140 MB).")


def cloud_engine() -> tuple[str, str] | None:
    """(litellm model, provider name) for speech-to-text through your own key, or None."""
    if os.environ.get("OPENAI_API_KEY"):
        return "whisper-1", "OpenAI"
    if os.environ.get("GROQ_API_KEY"):
        return "groq/whisper-large-v3-turbo", "Groq"
    return None


def status() -> dict:
    from . import ears, island

    c = cloud_engine()
    missing = local_missing()
    return {**settings(), "wake_cant": ears.supported(), "wake_on": island.S["on"], "wake_problem": island.S["problem"],
            "local": not missing, "local_missing": missing, "cloud": c[1] if c else "",
            "live": bool(os.environ.get("OPENAI_API_KEY")), "live_voices": list(LIVE_VOICES), "natural": ears.natural(),
            "model": "" if missing else model_now(), "better": "" if missing else better(), "getting": getting(),
            "models": {n: {"mb": mb, "here": bool(on_disk(n))} for n, (_, mb) in MODELS.items()}}


# --------------------------------------------------------------------------- which model, and getting it

def on_disk(name: str) -> str:
    """The folder this model is in if it's already on this computer, else ""."""
    try:
        from huggingface_hub import try_to_load_from_cache

        for repo in MODELS[name][0]:
            f = try_to_load_from_cache(repo, "model.bin")
            if isinstance(f, str) and os.path.exists(f):
                return os.path.dirname(f)
    except Exception:  # noqa: BLE001 - no download library, or a cache it can't read: then it isn't here
        pass
    return ""


def _chip() -> tuple[str, str] | None:
    """The graphics chip that can do this here, as (device, number format), or None."""
    if _CHIP["off"]:
        return None
    try:
        import ctranslate2

        if sys.platform == "darwin" and platform.machine() == "arm64":
            return ("mps", "float16") if "float16" in ctranslate2.get_supported_compute_types("mps") else None
        if ctranslate2.get_cuda_device_count():
            return "cuda", "float16"
    except Exception:  # noqa: BLE001 - an older version that doesn't know this chip
        pass
    return None


def _memory() -> float:
    """Gigabytes of memory in this computer (0: can't tell)."""
    try:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1e9
    except (AttributeError, ValueError, OSError):  # Windows
        return 0


def _quick_large() -> bool:
    """Can the large model keep up with you here? About a second for a sentence on an Apple chip, most of a gigabyte or two of
    memory; on a processor alone it takes three to four."""
    chip = _chip()
    return bool(chip) and (chip[0] == "cuda" or _memory() >= 15)


def model_now(cfg: dict | None = None) -> str:
    """The model that turns your words into text at the moment."""
    want = (cfg or settings())["local_model"]
    if want != "auto":
        return want
    return "large" if on_disk("large") and _quick_large() else "base"


def better() -> str:
    """A model that would understand you better here and isn't downloaded yet, or ""."""
    return "large" if model_now() in ("tiny", "base") and _quick_large() and not on_disk("large") else ""


def getting() -> dict | None:
    """The download that runs (or just failed): {"name", "mb", "of", "error"}."""
    name = _GETTING.get("name")
    if not name:
        return None
    done = 0
    try:
        from huggingface_hub.constants import HF_HUB_CACHE

        blobs = Path(HF_HUB_CACHE) / f"models--{MODELS[name][0][0].replace('/', '--')}" / "blobs"
        done = sum(f.stat().st_size for f in blobs.glob("*")) // 1_000_000
    except Exception:  # noqa: BLE001 - only the number for the progress line
        pass
    return {"name": name, "mb": min(done, MODELS[name][1]), "of": MODELS[name][1], "error": _GETTING.get("error", "")}


def get_model(name: str) -> dict | None:
    """Download a model, because you asked for it. Goes on in the background; getting() says how far it is."""
    if name not in MODELS:
        raise VoiceError("no such speech model")
    if not local_available():
        raise VoiceError(local_missing())
    if on_disk(name) or (_GETTING.get("name") and not _GETTING.get("error")):
        return getting()
    _GETTING.update(name=name, error="")

    def go():
        try:
            from huggingface_hub import snapshot_download

            snapshot_download(MODELS[name][0][0], allow_patterns=["config.json", "preprocessor_config.json", "model.bin",
                                                                  "tokenizer.json", "vocabulary.*"])
            _GETTING.clear()
        except Exception as e:  # noqa: BLE001 - no connection, a full disk: say so in the settings
            _GETTING["error"] = f"{type(e).__name__}: {str(e)[:160]}"

    threading.Thread(target=go, daemon=True, name="argus-speech-model").start()
    return getting()


# --------------------------------------------------------------------------- from sound to words

def languages() -> list[str]:
    """The languages this computer is set to, and English: what you most likely speak to it. Whisper otherwise takes a short
    English sentence for Arabic or Malay now and then."""
    found: list[str] = []
    try:
        if sys.platform == "darwin":
            from Foundation import NSLocale

            found = [str(x) for x in NSLocale.preferredLanguages()]
        elif sys.platform == "win32":
            import ctypes
            import locale

            found = [locale.windows_locale.get(ctypes.windll.kernel32.GetUserDefaultUILanguage(), "")]
        else:
            found = next((v for v in map(os.environ.get, ("LANGUAGE", "LC_ALL", "LANG")) if v), "").split(":")
    except Exception:  # noqa: BLE001 - then it's English, and any language the model is very sure of
        pass
    codes = [re.split(r"[-_.@]", x)[0].lower() for x in found]
    return list(dict.fromkeys([{"nb": "no", "fil": "tl", "iw": "he", "in": "id"}.get(c, c) for c in codes
                               if re.fullmatch(r"[a-z]{2,3}", c)] + ["en"]))


def _engine(name: str) -> dict:
    """The model, loaded. It stays ready for ten minutes after its last use."""
    with _LOAD:
        e = _ENGINES.get(name)
        if e is None:
            from faster_whisper import WhisperModel

            class Once(WhisperModel):
                """Finding out the language and writing down the words listen to the same sound: once is enough."""
                heard: tuple = (None, None)

                def encode(self, features):
                    key = (features.shape, features.tobytes())
                    if self.heard[0] != key:
                        self.heard = (key, super().encode(features))
                    return self.heard[1]

            where, chip = on_disk(name) or MODELS[name][0][0], _chip()
            for device, kind in [*([chip] if chip else []), ("cpu", "int8")]:
                try:
                    e = {"model": Once(where, device=device, compute_type=kind), "device": device, "lock": threading.Lock()}
                    break
                except Exception:  # noqa: BLE001 - the graphics chip won't do it: the processor will
                    if device == "cpu":
                        raise
                    _CHIP["off"] = True
            _ENGINES[name] = e
            threading.Thread(target=_unload_later, args=(name,), daemon=True, name="argus-speech-idle").start()
        e["at"] = time.time()
        return e


def _unload_later(name: str) -> None:
    while name in _ENGINES:
        time.sleep(30)
        with _LOAD:
            if name in _ENGINES and name not in PINNED and time.time() - _ENGINES[name]["at"] > KEEP:
                del _ENGINES[name]


def ready() -> None:
    """You're about to speak: load the model meanwhile, so the first sentence doesn't wait for it."""
    cfg = settings()
    if cfg["stt"] == "cloud" or not local_available():
        return
    name = model_now(cfg)
    if name not in _ENGINES and on_disk(name):
        threading.Thread(target=lambda: _quietly(_engine, name), daemon=True, name="argus-speech-load").start()


def _quietly(fn, *args):
    try:
        return fn(*args)
    except Exception:  # noqa: BLE001 - it will say what's wrong when it's needed
        return None


def _spoken(samples) -> list[dict]:
    """Where in the recording somebody speaks, as [{"start", "end"}] in samples."""
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    return get_speech_timestamps(samples, VadOptions(min_silence_duration_ms=400, speech_pad_ms=200))


def _since_last_word(samples) -> float:
    """Seconds since somebody last spoke, to a thirtieth: how loud it is can't tell a soft last word from the room."""
    import numpy as np
    from faster_whisper.vad import get_vad_model

    n = len(samples) // 512 * 512
    if not n:
        return 0.0
    heard = np.flatnonzero(get_vad_model()(np.ascontiguousarray(samples[-n:])).reshape(-1) > 0.4)
    return (n // 512 - 1 - int(heard[-1])) * 512 / RATE if len(heard) else len(samples) / RATE


def _which_language(m, samples) -> str:
    from faster_whisper.audio import pad_or_trim

    f = m.feature_extractor(samples)
    # exactly the part transcribe() starts with, so it finds this sound already worked through
    part = pad_or_trim(f[:, :min(m.feature_extractor.nb_max_frames, f.shape[-1] - 1)], m.feature_extractor.nb_max_frames)
    sure = {t[2:-2]: p for t, p in m.model.detect_language(m.encode(part))[0]}
    top = max(sure, key=sure.get)
    mine = [x for x in languages() if x in sure]
    return top if top in mine or sure[top] >= FOREIGN or not mine else max(mine, key=sure.get)


_YES_NO = re.compile(r"^\W*(?:yes|yeah|yep|sure|ok(?:ay)?|go ahead|do it|allow(?: it)?|no|nope|don'?t(?: do it| allow it)?)(?:\W+please)?\W*$", re.I)


def begins(m, phrases, heard) -> float:
    """How well one of these phrases fits the beginning of a sound this model has worked through, from 0 to 1."""
    import numpy as np
    from faster_whisper.tokenizer import Tokenizer

    tok, best = Tokenizer(m.hf_tokenizer, True, task="transcribe", language="en"), 0.0
    for words in phrases:
        ids = tok.encode(words)
        probs = m.model.align(heard, tok.sot_sequence, [ids], [1500])[0].text_token_probs[:len(ids)]
        best = max(best, float(np.exp(np.mean(np.log(np.maximum(probs, 1e-9))))))
    return best


# What the best model reads before it listens: four of your apps in each. It takes in about 220 tokens, so 40 names just fit.
_SAID = ("Open {} and draw a cat.", "Did you like {}?", "I wrote a letter with {} yesterday.", "Please close {}.", "She uses {} at work.",
         "Go to {} and look for the numbers.")


def _app_names(model: str, language: str) -> str:
    """How your apps are spelled, for the best model to go by: "open Critter" becomes "open Krita". In whole sentences, each a different
    one: after a bare list it wrote down an accent like a list ("OpenBlenderRound, DrawLiuMessy"), and when they were all alike it
    repeated them. The small models glue words together when they're told ("OpenKrita"), and Bangla came out in Latin letters."""
    if model != "large" or language not in ("en", "de", "es", "fr", "it", "nl", "pt"):
        return ""
    from . import desktopctl

    names = _quietly(desktopctl.own_apps) or []
    fours = [names[i:i + 4] for i in range(0, len(names), 4)]
    return " ".join(_SAID[i % len(_SAID)].format(" and ".join([", ".join(four[:-1])] * bool(four[1:]) + four[-1:])) for i, four in enumerate(fours))


def _short_command(text: str) -> bool:
    """"Stop", "scroll down", "yes": what the small model hears right in a tenth of a second."""
    if is_stop(text) or _YES_NO.match(text):
        return True
    from .pilot import instant

    return instant(text, "this app", here=True) is not None


def hear(samples, model: str = "", prefix: str = "", cfg: dict | None = None, wanted=lambda: True) -> dict:
    """What was said: {"text", "language", "sure", "quiet", "speech"}. `quiet`: seconds since the last word; `speech`: how many
    seconds of it were words. `prefix`: how the recording is known to begin; `begins` in the answer says how well that fits.
    `wanted`: False once nobody needs this any more. `command`: it's a short command, which needs no time to think it over."""
    import numpy as np

    cfg = cfg or settings()
    parts = _spoken(samples)
    if not parts:
        return {"text": "", "language": "", "sure": 0.0, "quiet": len(samples) / RATE, "speech": 0.0}
    out = {"quiet": round(_since_last_word(samples), 2), "speech": round(sum(p["end"] - p["start"] for p in parts) / RATE, 2)}
    said = np.ascontiguousarray(samples[parts[0]["start"]:parts[-1]["end"]])
    name = model or model_now(cfg)
    if name == "large" and not model and not prefix and out["speech"] < 1.6 and on_disk("base"):
        quick = hear(samples, "base", cfg=cfg, wanted=wanted)
        if quick["text"] and _short_command(quick["text"]):
            return {**quick, "command": True}
    for last in (False, True):
        e = _engine(name)
        try:
            with e["lock"]:
                if not wanted():
                    return {"text": "", "language": "", "sure": 0.0, "skipped": True, **out}
                lang = cfg["language"] or _which_language(e["model"], said)
                segs = list(e["model"].transcribe(said, language=lang, beam_size=5 if name == "large" else 1, prefix=prefix or None,
                                                  initial_prompt=_app_names(name, lang) or None, condition_on_previous_text=False, without_timestamps=len(said) < 28 * RATE)[0])
                if prefix and len(said) < 28 * RATE and e["model"].heard[1] is not None:
                    out["begins"] = begins(e["model"], (prefix.rstrip(",. "),), e["model"].heard[1])
            break
        except Exception:  # noqa: BLE001 - the graphics chip gave up half way: once more on the processor
            if last or e["device"] == "cpu":
                raise
            _CHIP["off"] = True
            _ENGINES.clear()
            name = name if name in ("tiny", "base") else "base"
    text = " ".join(x.text.strip() for x in segs).strip()
    sure = float(np.exp(sum(x.avg_logprob for x in segs) / len(segs))) if segs else 0.0
    return {"text": "" if _nothing(text, out["speech"]) else text, "language": lang, "sure": round(sure, 2), **out}


# What the models are told about a request you said out loud.
SPOKEN = ("The user said this out loud and speech-to-text wrote it down, so names and single words can be wrong. Go by what they most "
          "likely said (\"draw Liu Misi as a character\" is Leo Messi, \"text edit\" is TextEdit) and use the right name. Ask only if "
          "you really can't tell.")
# … and when they hear the answer while they look at something else (the voice window).
ALOUD = ("They hear your answer instead of reading it: one or two short, natural sentences, without lists, links, markdown or file "
         "paths. If you need something from them, end with one short question; they can answer it right away.")
UPDATES = ("They also hear how it's going. When something takes more than a few steps, first tell them in at most ten words what you're "
           "about to do, and tell them again when the next part begins or when there is something to see. Talk like a person at work, "
           "not about tools, menus, keys or code.")


def told(cfg: dict, app_work: bool = False) -> str:
    """What the model has to know about a request you said out loud, or ""."""
    if not cfg.get("spoken"):
        return ""
    tongue = "" if app_work else language_of("", cfg.get("spoken_in") or "")  # (pilot.py names it itself)
    answer_in = f"Answer in {tongue}." if tongue else ""
    if not cfg.get("aloud"):
        return " ".join(x for x in (SPOKEN, answer_in, "Keep the answer short: it may be read out loud.") if x)
    news = UPDATES + (" Use \"say\" for that; \"done\" and \"ask\" are read out, too." if app_work else "") if settings()["updates"] else ""
    return " ".join(x for x in (SPOKEN, answer_in, ALOUD, news) if x)

# The model answered one English request in five in German when it was only told "in the user's language" (note fields and names
# in the window were enough to mislead it); told the language by name, none of 52.
_NAMES = dict(p.split(":") for p in (
    "en:English bn:Bangla de:German fr:French es:Spanish it:Italian pt:Portuguese nl:Dutch hi:Hindi ur:Urdu ar:Arabic tr:Turkish "
    "ru:Russian uk:Ukrainian pl:Polish zh:Chinese ja:Japanese ko:Korean sv:Swedish da:Danish no:Norwegian fi:Finnish cs:Czech "
    "el:Greek he:Hebrew id:Indonesian ms:Malay th:Thai vi:Vietnamese ta:Tamil te:Telugu mr:Marathi pa:Punjabi gu:Gujarati "
    "fa:Persian ro:Romanian hu:Hungarian").split())
_ENGLISH = set("the and with what make write this please into from then that how when put add draw its your you are does could should "
               "which where who create change delete send turn move type read give tell show close save remove".split())
_ENGLISH_TOO = set("a an as in on for to of is it me my do can open find all new one be not up down more some at by or".split())


def language_of(text: str, heard: str = "") -> str:
    """The language a request is in, by its English name; "" when that isn't sure. `heard`: what speech-to-text found, as a code
    like "bn". A written request is only checked for English: any other language the model follows by itself."""
    if heard:
        return _NAMES.get(str(heard).lower()[:2], "")
    words = re.findall(r"[^\W\d_]+", str(text or "").lower())
    strong = sum(w in _ENGLISH for w in words)
    return "English" if strong and (strong + sum(w in _ENGLISH_TOO for w in words)) >= max(2, len(words) / 4) else ""


# What Whisper writes when there is only noise.
_NOTHING = re.compile(r"^\W*(?:you|thank you(?: (?:so|very) much)?|thanks(?: for watching)?|bye|\[.*\]|\(.*\))?\W*$", re.I)


def _nothing(text: str, speech: float) -> bool:
    return bool(_NOTHING.match(text)) and speech < 0.7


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


# A sentence that ends like this goes on: "Draw Leo Messi as a character in …"
_JOINS = {"in", "on", "at", "by", "about", "over", "under", "through", "like", "to", "into", "onto", "for", "from", "with", "without",
          "of", "as", "between"}
_GOES_ON = _JOINS | set("a an the my your his its our their and or but because if while which whose is are was were be can could will "
                        "would should called named titled saying than not some any very every each using make create write draw open "
                        "find show insert send tell put add um uh hmm hey".split())
_WHOLE = re.compile(r"\b(?:zoom|log|sign|come|go|move|turn|switch|carry|keep|hold|scroll|bring)\b(?:\s+\w+){0,3}\s+(?:in|on|over|through|by)$")
_STARTS = re.compile(r"(?:(?:please|can|could|would|will|now|okay|ok|so|well|and|then|you|just|i|we|want|need|let|me|like|to)\s*)+")
_CALLED = re.compile(r"^(?:hey|hi|ok|okay)\s+(?:a[rl]*[gu]\w*|our guest)\b\s*")


def unfinished(text: str) -> bool:
    """Does this sound as if you'll say more? Then a pause doesn't end it yet."""
    t = " ".join(text.split())
    if re.search(r"(?:\.\.\.|…|,|-|—|:)$", t):
        return True
    words = _CALLED.sub("", re.sub(r"[^\w' ]", "", t.lower()))
    if not words or _STARTS.fullmatch(words):  # only "Hey Argus", or "can you please"
        return True
    last = words.split()[-1]
    return last in _GOES_ON and not _WHOLE.search(words) and not (t.endswith("?") and last in _JOINS)  # "Where is it from?"


def _local(path: str, cfg: dict, wanted=lambda: True) -> dict:
    return hear(_decode(path), cfg=cfg, wanted=wanted)


def _cloud(path: str, cfg: dict) -> str:
    import litellm

    eng = cloud_engine()
    if not eng:
        raise VoiceError("no OpenAI or Groq key is connected for speech-to-text")
    with open(path, "rb") as f:
        r = litellm.transcription(model=eng[0], file=f, language=cfg["language"] or None)
    return str(getattr(r, "text", "") or (r.get("text") if isinstance(r, dict) else "")).strip()


def transcribe(audio: bytes, mime: str = "audio/webm", clip: str = "") -> dict:
    """Speech to text: {"text", "engine", "stop", "open", "quiet", "seconds"}. `open`: you'll probably say more. The clip is
    deleted right after. `clip` ("recording-number"): the page sends what you said so far each time you pause; of one
    recording only the newest is worth working on."""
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
    who, _, n = clip.rpartition("-")
    if who and n.isdigit():
        for old in list(_NEWEST)[:-20]:
            del _NEWEST[old]
        _NEWEST[who] = max(_NEWEST.get(who, 0), int(n))
    wanted = (lambda: int(n) >= _NEWEST.get(who, 0)) if who and n.isdigit() else (lambda: True)
    t = time.time()
    fd, path = tempfile.mkstemp(suffix=_suffix(mime), prefix="argus-voice-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(audio)
        got = _local(path, cfg, wanted) if mode == "local" else {"text": _cloud(path, cfg)}
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
    engine = "on this computer" if mode == "local" else (cloud_engine() or ("", "cloud"))[1]
    text = got["text"]
    return {"text": text, "engine": engine, "stop": is_stop(text), "open": unfinished(text), "seconds": round(time.time() - t, 2),
            **{k: got[k] for k in ("quiet", "sure", "language", "skipped", "command") if k in got}}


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
