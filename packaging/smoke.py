"""Smoke-test a built desktop app before it's published: each role starts and answers.

    python packaging/smoke.py dist/Argus.app/Contents/MacOS/Argus     (macOS)
    python packaging/smoke.py dist/Argus/Argus.exe                    (Windows)
    python packaging/smoke.py dist/Argus/Argus                        (Linux)

Every download includes on-device speech-to-text (requirements-voice.lock), so a build without it fails. Add
--no-voice to test a build you made without it on purpose.
Uses a throwaway data folder and a file key, never your real ~/.argus or keychain.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

app = str(Path(sys.argv[1]).resolve())
want_voice = "--no-voice" not in sys.argv[2:]
tmp = Path(tempfile.mkdtemp(prefix="argus-smoke-"))
env = {**os.environ, "ARGUS_DATA_DIR": str(tmp / "data"), "ARGUS_KEY_BACKEND": "file", "ARGUS_CONFIG": str(tmp / "none.yaml")}


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'ok  ' if ok else 'FAIL'} {name} {detail}", flush=True)
    if not ok:
        sys.exit(1)


out = subprocess.run([app, "--argus-python", "-I", "-"], input="import argus, numpy, litellm; print('python', argus.__version__)",
                     capture_output=True, text=True, env=env, timeout=180)
check("python mode", out.returncode == 0 and "python" in out.stdout, (out.stdout + out.stderr)[-300:])

docs = f"""
from pathlib import Path
import docx, pptx, openpyxl, fpdf
from markitdown import MarkItDown
d = docx.Document(); d.add_paragraph("Hello from Argus"); d.save({str(tmp / 'a.docx')!r})
pptx.Presentation().save({str(tmp / 'a.pptx')!r})
p = fpdf.FPDF(); p.add_page(); p.set_font("helvetica", size=12); p.cell(text="Hello"); p.output({str(tmp / 'a.pdf')!r})
text = MarkItDown().convert({str(tmp / 'a.docx')!r}).text_content
print("docs", "Hello from Argus" in text)
"""
out = subprocess.run([app, "--argus-python", "-I", "-"], input=docs, capture_output=True, text=True, env=env, timeout=180)
check("documents (Word, PowerPoint, PDF, reading files)", "docs True" in out.stdout, (out.stdout + out.stderr)[-400:])

# On-device speech-to-text the way a clip goes through it in the app, short of downloading a speech model:
# CTranslate2's library (it runs the model), FFmpeg through av (Argus decodes the clip and resamples it to 16 kHz
# mono) and the voice-activity model on onnxruntime (without its file every clip fails with NoSuchFile).
voice = f"""
try:
    import av, ctranslate2, faster_whisper
except ImportError as e:
    raise SystemExit("voice not included: " + repr(e))
import math, struct, wave
from faster_whisper.vad import get_speech_timestamps, get_vad_model
from argus.voice import _decode
kinds = ctranslate2.get_supported_compute_types("cpu")
assert "int8" in kinds, kinds  # Argus runs the model in int8 on the CPU
with wave.open({str(tmp / 'tone.wav')!r}, "wb") as w:  # 1 s of a 440 Hz tone, 44.1 kHz stereo, like a microphone
    w.setnchannels(2); w.setsampwidth(2); w.setframerate(44100)
    w.writeframes(b"".join(struct.pack("<hh", v, v) for v in (int(8000 * math.sin(2 * math.pi * 440 * i / 44100))
                                                              for i in range(44100))))
samples = _decode({str(tmp / 'tone.wav')!r})
assert 15800 <= len(samples) <= 16200, len(samples)
get_vad_model()
get_speech_timestamps(samples)
print("voice ok: CTranslate2", ctranslate2.__version__, "av", av.__version__,
      "faster-whisper", faster_whisper.__version__)
"""
out = subprocess.run([app, "--argus-python", "-I", "-"], input=voice, capture_output=True, text=True, env=env, timeout=180)
if not want_voice and "voice not included" in out.stderr:
    print("skip voice (not in this build: --no-voice)", flush=True)
else:
    check("voice", "voice ok" in out.stdout, (out.stdout + out.stderr)[-400:])

out = subprocess.run([app, "audit"], capture_output=True, text=True, env=env, timeout=180)
check("cli", out.returncode == 0, (out.stdout + out.stderr)[-300:])

mcp = subprocess.Popen([app, "--argus-mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, env=env)
mcp.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
    "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "smoke", "version": "1"}}}) + "\n")
mcp.stdin.flush()
line = mcp.stdout.readline()
mcp.kill()
check("mcp server", '"serverInfo"' in line, line[:200])

web = subprocess.Popen([app, "--port", "7899", "--no-browser"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
code = 0
for _ in range(90):
    try:
        req = urllib.request.Request("http://127.0.0.1:7899/login", headers={"Host": "127.0.0.1:7899"})
        code = urllib.request.urlopen(req, timeout=2).status
        break
    except Exception:
        time.sleep(1)
web.kill()
check("web app", code == 200, f"(HTTP {code})" + ("" if code == 200 else (web.stdout.read() or "")[-500:]))
print("all good")
