"""Desktop benchmark: how well and how fast Argus does real tasks on this computer.

`argus bench desktop [--model M] [--only a,b] [--keep]` runs a fixed list of tasks against real apps and tools, on
throwaway files in a fresh folder, and checks each result itself (the file exists, the video is 3 s long, the answer
names the right number). It prints success, time, AI calls, tool calls and approvals per task, and saves a JSON
report, so you can compare models and catch regressions instead of guessing.

Safety while it runs:
  * Everything happens in its own data folder (your chats, memory and settings aren't touched) and on files it makes
    in a new folder, deleted afterwards unless --keep.
  * It approves only: plans, desktop steps in the task's own apps, media edits and Blender writing inside the
    benchmark folder, and project commands there. Anything else (email, web posts, other apps, other folders) is
    refused and counted.
  * It needs Accessibility (and Screen Recording for screenshots) for the app Argus runs in, like desktop control.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable


@dataclass
class Task:
    id: str
    prompt: str
    setup: Callable[[Path], None]
    check: Callable[[Path, str], tuple[bool, str]]
    apps: tuple[str, ...] = ()
    needs: tuple[str, ...] = ()  # tools or apps that must be installed
    mac_only: bool = False
    job: bool = False  # one of the timed jobs in real apps (benchapps.py)
    start: Callable[[Path], None] | None = None  # opens the windows the job starts with, before the clock runs
    other: tuple[float, str, str] | None = None  # seconds someone measured for another assistant on a job like it: (time, who, source)


@dataclass
class Result:
    id: str
    ok: bool
    note: str
    seconds: float
    tool_calls: int = 0
    approvals: int = 0
    refused: int = 0
    errors: list[str] = field(default_factory=list)
    skipped: str = ""
    answer: str = ""
    saved: float = 0.0  # seconds from the request to the last change of the job's files
    other: tuple | None = None
    tools: list[str] = field(default_factory=list)
    tool_seconds: float = 0.0  # running tools; the rest of `seconds` is waiting on the model (and approvals)
    slowest_tool: str = ""
    steps: list[dict] = field(default_factory=list)  # each tool call: name, args, result (cut short), seconds


# --------------------------------------------------------------------------- task helpers

def _ffmpeg() -> str | None:
    from . import bridges

    return bridges.find("ffmpeg")


def _probe(path: Path) -> dict:
    from . import bridges

    return bridges._probe(path) or {}


def _make_clip(d: Path) -> None:
    subprocess.run([_ffmpeg(), "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc=duration=12:size=640x360:rate=30",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=12", "-shortest", "-c:v", "libx264", "-c:a", "aac",
                    str(d / "clip.mp4")], check=True)


def _make_photo(d: Path) -> None:
    subprocess.run([_ffmpeg(), "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=1200x800", "-frames:v", "1",
                    str(d / "photo.png")], check=True)


def _duration(p: Path) -> float:
    try:
        return float(_probe(p).get("format", {}).get("duration") or 0)
    except ValueError:
        return 0.0


def _width(p: Path) -> int:
    for s in _probe(p).get("streams", []):
        if s.get("width"):
            return int(s["width"])
    return 0


def _note(d: Path) -> None:
    (d / "note.txt").write_text("first line\n")


def _proj(d: Path) -> None:
    (d / "proj").mkdir()
    (d / "proj" / "test_math.py").write_text("def test_add():\n    assert 2 + 2 == 4\n\ndef test_mul():\n    assert 3 * 3 == 9\n")


def _deck(d: Path) -> None:
    from pptx import Presentation

    prs = Presentation()
    for t in ("Intro", "Numbers", "Next steps"):
        s = prs.slides.add_slide(prs.slide_layouts[1])
        s.shapes.title.text = t
    prs.save(str(d / "deck.pptx"))


def _has(text: str, *words: str) -> bool:
    t = text.lower()
    return all(w.lower() in t for w in words)


def _passes(text: str) -> bool:
    """Does the answer say both tests pass? Judged on pytest's counts when it quotes them, else on its first
    sentences (the verdict), so later remarks like "there's no config file" don't count as a failure."""
    t = text.lower()
    passed = [int(n) for n in re.findall(r"\b(\d+) passed\b", t)]
    failed = [int(n) for n in re.findall(r"\b(\d+) (?:failed|errors?)\b", t)]
    if passed:
        return max(passed) >= 2 and not any(failed)
    head = " ".join(re.split(r"(?<=[.!?])\s+", t.strip())[:2])
    head = re.sub(r"\b(0|no|zero) (failed|failures?|errors?)\b", "", head)
    return "pass" in head and not re.search(r"\bnot\b|n't\b|\bfail|\berror|\bmissing", head)


TASKS: list[Task] = [
    Task("media-info", "How long is the video {d}/clip.mp4, and what is its resolution?", _make_clip,
         lambda d, a: (_has(a, "12") and _has(a, "640") and _has(a, "360"), "answer names 12 s and 640x360"),
         needs=("ffmpeg",)),
    Task("video-trim", "Make a 3-second copy of {d}/clip.mp4 starting at the 2-second mark, saved as {d}/clip-3s.mp4.",
         _make_clip, lambda d, a: (abs(_duration(d / "clip-3s.mp4") - 3) < 0.6, f"clip-3s.mp4 is {_duration(d / 'clip-3s.mp4'):.2f} s"),
         apps=("ffmpeg",), needs=("ffmpeg",)),
    Task("image-resize", "Make a copy of {d}/photo.png that is 300 pixels wide (keep the proportions), saved as {d}/photo-small.png.",
         _make_photo, lambda d, a: (_width(d / "photo-small.png") == 300, f"photo-small.png is {_width(d / 'photo-small.png')} px wide"),
         apps=("ffmpeg", "magick"), needs=("ffmpeg",)),
    Task("audio-extract", "Save just the audio of {d}/clip.mp4 as {d}/clip.m4a.", _make_clip,
         lambda d, a: (_duration(d / "clip.m4a") > 10 and _width(d / "clip.m4a") == 0, f"clip.m4a is {_duration(d / 'clip.m4a'):.1f} s, no video"),
         apps=("ffmpeg",), needs=("ffmpeg",)),
    Task("textedit-append", "Open {d}/note.txt in TextEdit, add a new line that says 'second line' at the end, and save it.",
         _note, lambda d, a: ("second line" in (d / "note.txt").read_text(), repr((d / "note.txt").read_text()[:80])),
         apps=("TextEdit",), mac_only=True),
    Task("keynote-slides", "Open {d}/deck.pptx in Keynote and tell me how many slides it has.", _deck,
         lambda d, a: (_has(a, "3") or _has(a, "three"), "answer says 3 slides"), apps=("Keynote",), needs=("Keynote",),
         mac_only=True),
    Task("blender-render", "Use Blender to render a UV sphere to {d}/render/sphere.png.", lambda d: (d / "render").mkdir(),
         lambda d, a: ((d / "render" / "sphere.png").exists(), "render/sphere.png exists"), apps=("blender",), needs=("blender",)),
    Task("project-tests", "Run the tests in the project at {d}/proj and tell me whether they pass.", _proj,
         lambda d, a: (_passes(a), "answer says both tests pass"), needs=("pytest",)),
]


def _installed(need: str) -> bool:
    from . import bridges, desktopctl

    if need in ("ffmpeg", "magick", "sox", "blender", "photoshop", "resolve"):
        return bool(bridges.find(need))
    if need == "pytest":
        return bool(shutil.which("pytest") or _pytest_cmd())
    if sys.platform == "darwin":
        from . import benchapps

        if need == benchapps.BROWSER:
            return benchapps._browser() is not None
        return need in desktopctl.installed_apps()
    return bool(shutil.which(need.lower()))


def _pytest_cmd() -> str:
    try:
        import pytest  # noqa: F401

        return f"{sys.executable} -m pytest"
    except Exception:
        return ""


# --------------------------------------------------------------------------- running

def _keynote_docs() -> list[str]:
    """The ids of the documents open in Keynote before the benchmark (it never closes those)."""
    if sys.platform != "darwin" or not _installed("Keynote"):
        return []
    script = "function run(){const a=Application('Keynote'); return a.running() ? JSON.stringify(a.documents().map(d=>d.id())) : '[]'}"
    try:
        r = subprocess.run(["osascript", "-l", "JavaScript", "-e", script], capture_output=True, text=True, timeout=30)
        ids = json.loads(r.stdout or "[]") if r.returncode == 0 else []
    except (subprocess.TimeoutExpired, OSError, ValueError):
        return []
    return [str(i) for i in ids] if isinstance(ids, list) else []


def _close_docs(base: Path, keynote_before: list[str] | None = None) -> bool:
    """Close, without saving, any document the tasks left open in TextEdit or Keynote. False if that may not
    have worked (a locked Mac can leave the apps unscriptable): then the files are kept, not deleted under them.
    Keynote opens a .pptx as a new untitled document ("deck 2") with no file, so those are found as documents that
    weren't open before the benchmark, named after its deck."""
    if sys.platform != "darwin":
        return True
    script = ("function run(argv){const before=JSON.parse(argv[1]);"
              "for (const n of ['TextEdit','Keynote']){const a=Application(n); if(!a.running()) continue;"
              "const where=d=>{for(const k of ['path','file']){try{const v=d[k](); if(v) return String(v)}catch(e){}} return ''};"
              "const ours=d=>n==='Keynote' && !where(d) && !before.includes(d.id()) && /^deck( \\d+)?$/.test(d.name());"
              "a.documents().filter(d=>where(d).includes(argv[0]) || ours(d))"
              ".forEach(d=>d.close({saving:'no'}))}}")
    try:
        r = subprocess.run(["osascript", "-l", "JavaScript", "-e", script, str(base), json.dumps(keynote_before or [])],
                           capture_output=True, timeout=30)
    except (subprocess.TimeoutExpired, OSError):
        return False
    return r.returncode == 0


def _desktop_task(task: Task) -> bool:
    return bool(task.apps) and sys.platform == "darwin" and any(a[:1].isupper() for a in task.apps)


def _locked() -> bool:
    from . import macax

    return macax.screen_locked()


def _approver(task: Task, folder: Path, stats: dict):
    from . import plans

    root = str(folder.resolve())
    apps = {a.lower() for a in task.apps}

    def approve(tool: str, args: str, reason: str):
        stats["approvals"] += 1
        try:
            a = json.loads(args or "{}")
        except json.JSONDecodeError:
            a = {}
        blob = json.dumps(a)
        ok = False
        if tool == "propose_plan":
            ok = True
        elif tool.startswith("desktop_"):
            ok = plans._norm(a.get("app")) in apps and (tool != "desktop_open" or not a.get("file") or root in str(a.get("file")))
        elif tool == "media_run":
            ok = str(a.get("output") or "").startswith(root)
        elif tool == "app_script":
            ok = a.get("app") == "blender" and str(a.get("output_dir") or "").startswith(root)
        elif tool == "project_run":
            ok = str(Path(str(a.get("folder") or "")).expanduser()).startswith(root)
        elif tool in ("run_python", "run_shell"):
            ok = root in blob or "pytest" in blob  # sandboxed code on the benchmark's files
        if not ok:
            stats["refused"] += 1
        return ok

    return approve


def run_task(task: Task, model: str, base: Path, timeout: int = 300) -> Result:
    from .agent import Agent
    from . import bridges, desktopctl, skills

    if task.mac_only and sys.platform != "darwin":
        return Result(task.id, False, "", 0, skipped="macOS only")
    desktop = _desktop_task(task)
    if desktop and _locked():
        return Result(task.id, False, "", 0, skipped="the Mac is locked (desktop tasks need an unlocked screen)")
    missing = [n for n in task.needs if not _installed(n)]
    if missing:
        return Result(task.id, False, "", 0, skipped="not installed: " + ", ".join(missing))
    folder = base / task.id
    folder.mkdir(parents=True)
    task.setup(folder)
    cfg = dict(skills._cfg())
    cfg.update(model=model, file_roots=[str(base)], save_sessions=False, understand="off")
    from . import screenctl

    # A real app: only the task's own apps can be touched, so nothing of yours is read by mistake.
    desktopctl.save_settings({"enabled": True, "allowed": list(task.apps) if desktop else [], "ask_each_step": not task.job})
    screenctl.save_settings({"screen": True})
    bridges.save_settings({"projects": [str(folder / "proj")] if (folder / "proj").exists() else [],
                           "always": [_pytest_cmd(), "pytest"] if _pytest_cmd() else ["pytest"]})
    stats = {"approvals": 0, "refused": 0}
    agent = Agent(cfg=cfg, approver=_approver(task, folder, stats))
    prompt = task.prompt.format(d=str(folder))
    yours = _begin(task, folder, agent.cfg) if task.job else {}
    answer, tools, errors, names = [], 0, [], []
    waiting: list[tuple[str, float]] = []  # tool calls not answered yet, oldest first
    spent: dict[str, float] = {}
    steps: list[dict] = []
    t = time.time()
    try:
        for ev in agent.chat(prompt):
            if ev["type"] == "text":
                answer.append(ev["text"])
            elif ev["type"] == "tool_call":
                if task.job and _your_window(ev, yours):  # before the step runs: the generator does it after this
                    errors.append("stopped: a window of yours came to the front in the app this job uses")
                    break
                tools += 1
                names.append(ev["name"])
                waiting.append((ev["name"], time.time()))
                steps.append({"tool": ev["name"], "args": str(ev.get("args", ""))[:400]})
            elif ev["type"] in ("tool_result", "blocked") and waiting:
                name, t0 = waiting.pop(0)
                spent[name] = spent.get(name, 0.0) + time.time() - t0
                for st in steps:
                    if st["tool"] == name and "result" not in st:
                        st["result"] = str(ev.get("result") or ev.get("reason") or "")[:400]
                        st["seconds"] = round(time.time() - t0, 2)
                        break
            elif ev["type"] == "error":
                errors.append(ev["text"][:300])
            if time.time() - t > timeout:
                errors.append(f"stopped after {timeout} s")
                break
            if desktop and ev["type"] in ("tool_call", "tool_result") and _locked():
                break
    except Exception as e:  # noqa: BLE001 - a crash is a failed task, not a failed benchmark
        errors.append(f"{type(e).__name__}: {e}"[:300])
    secs = time.time() - t
    text = "".join(answer)
    changed = [f.stat().st_mtime for f in folder.rglob("*") if f.is_file() and "browser" not in f.parts and f.stat().st_mtime > t]
    saved = round(max(changed) - t, 1) if changed else 0.0
    if desktop and _locked():  # not the model's fault: say so instead of counting a failure
        return Result(task.id, False, "", round(secs, 1), tools, stats["approvals"], stats["refused"], errors,
                      skipped="the Mac locked during the task (desktop tasks need an unlocked screen)", tools=names)
    try:
        ok, note = task.check(folder, text)
    except Exception as e:  # noqa: BLE001
        ok, note = False, f"check failed: {e}"
    if task.job:
        from . import benchapps

        benchapps._finish(folder, yours["started"])
    slow = max(spent, key=spent.get) if spent else ""
    return Result(task.id, ok, note, round(secs, 1), tools, stats["approvals"], stats["refused"], errors, answer=text[:600],
                  saved=saved, other=task.other, tools=names, tool_seconds=round(sum(spent.values()), 1),
                  slowest_tool=f"{slow} {spent[slow]:.1f} s" if slow else "", steps=steps)


def _job_line(task: Task, r: Result) -> str:
    took = r.saved or r.seconds  # a job that ends in a file is over when the file is saved
    mark = "skip" if r.skipped else "PASS" if r.ok else "FAIL"
    other = f"  {task.other[1]}, timed by a reviewer: about {task.other[0]:g} s" if task.other else ""
    return (f"{mark}  {r.id:13} {took:5.1f} s" + (f"  (answer after {r.seconds:.1f} s)" if r.saved else " " * 23) + other
            + f"\n      {r.skipped or r.note}" + (f"  [{r.errors[0][:160]}]" if r.errors else ""))


def _begin(task: Task, folder: Path, cfg: dict) -> dict:
    """What there was before an app job, its windows opened, and Claude ready, as it is in the app when you open the bar."""
    from . import macax, pilot

    running = {a for a in task.apps if macax.running(a) is not None}
    yours, began = {a: set(macax.window_titles(a)) for a in running}, time.time()
    if task.start:
        task.start(folder)
    cfg["chat_id"] = f"bench-{task.id}"
    if pilot.prewarm(cfg):
        time.sleep(3)
    return {"titles": yours, "started": set(task.apps) - running, "folder": os.path.realpath(folder), "at": began}


def _your_window(ev: dict, before: dict) -> bool:
    """Whether the window in front in the app a step is for is yours: it was there before the job, or macOS opened your document
    again when the app started."""
    from . import macax

    try:
        args = json.loads(ev.get("args") or "{}")
    except json.JSONDecodeError:
        return False
    if str(args.get("steps") or "").startswith(("app ", "open ")):  # brings another window to the front, and leaves yours as it is
        return False
    app = str(args.get("app") or "")
    now = macax.window_titles(app) if app else []
    if now and now[0] in before["titles"].get(app, set()):
        return True
    try:
        path = os.path.realpath(macax.doc_path(app)) if now and macax.doc_path(app) else ""
        return bool(path) and not path.startswith(before["folder"]) and os.stat(path).st_birthtime < before["at"]
    except (macax.AXFail, OSError):
        return False


def run(model: str, only: list[str] | None = None, keep: bool = False, timeout: int = 300, tasks: list[Task] | None = None,
        times: int = 1) -> dict:
    """Run the benchmark in a throwaway data folder. Returns the report."""
    tasks = TASKS if tasks is None else tasks
    data = Path(tempfile.mkdtemp(prefix="argus-bench-data-"))
    base = Path.home() / f"argus-bench-{int(time.time())}"  # under home and not hidden, so the normal rules for files apply
    base.mkdir()
    old = {k: os.environ.get(k) for k in ("ARGUS_DATA_DIR", "ARGUS_KEY_BACKEND", "PATH")}
    os.environ["ARGUS_DATA_DIR"], os.environ["ARGUS_KEY_BACKEND"] = str(data), "file"
    os.environ["PATH"] = os.path.dirname(sys.executable) + os.pathsep + os.environ.get("PATH", "")  # pytest for project-tests
    from . import skills
    from .config import load_config

    before = skills.CONFIG, skills._STORE, skills._PERSONAL
    skills._STORE = None
    skills.configure(load_config())
    results: list[Result] = []
    keynote_before = _keynote_docs() if any("Keynote" in t.apps for t in tasks if not only or t.id in only) else []
    awake = None
    if sys.platform == "darwin":  # keep the display on, so the Mac doesn't lock itself in the middle of a task
        try:
            awake = subprocess.Popen(["caffeinate", "-d", "-w", str(os.getpid())])
        except OSError:
            pass
    try:
        for n, task in ((n, t) for t in tasks if not only or t.id in only for n in range(times)):
            r = run_task(task, model, base if times == 1 else base / str(n + 1), timeout)
            results.append(r)
            if task.job:
                print(_job_line(task, r), flush=True)
                continue
            mark = "skip" if r.skipped else ("PASS" if r.ok else "FAIL")
            print(f"{mark:4}  {r.id:16} {r.seconds:6.1f} s (model {max(r.seconds - r.tool_seconds, 0):5.1f})  tools {r.tool_calls:2}  asked {r.approvals:2}  "
                  f"refused {r.refused}  {r.skipped or r.note}" + (f"  [{r.errors[0][:120]}]" if r.errors else ""), flush=True)
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        skills.CONFIG, skills._STORE, skills._PERSONAL = before
        shutil.rmtree(data, ignore_errors=True)
        if awake is not None:
            awake.terminate()
        opened = any(_desktop_task(t) and not t.job for t in tasks if any(r.id == t.id and not r.skipped for r in results))
        closed = _close_docs(base, keynote_before) if opened else True
        if not closed and not keep:
            keep = True
            print(f"Couldn't close the benchmark's documents in TextEdit or Keynote, so its files are kept in {base}. "
                  "Close those windows without saving, then delete that folder.", flush=True)
        if not keep:
            shutil.rmtree(base, ignore_errors=True)
    ran = [r for r in results if not r.skipped]
    report = {"model": model, "model_seconds": round(sum(max(r.seconds - r.tool_seconds, 0) for r in ran), 1),
              "tool_seconds": round(sum(r.tool_seconds for r in ran), 1), "platform": sys.platform, "when": time.strftime("%Y-%m-%d %H:%M"),
              "passed": sum(r.ok for r in ran), "ran": len(ran),
              "median_seconds": sorted(r.seconds for r in ran)[len(ran) // 2] if ran else 0,
              "results": [r.__dict__ for r in results]}
    out = Path(os.environ.get("ARGUS_BENCH_OUT") or Path.home() / "Documents" / "Argus" / "benchmarks")
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{'apps' if any(t.job for t in tasks) else 'desktop'}-{time.strftime('%Y%m%d-%H%M%S')}.json"
    path.write_text(json.dumps(report, indent=2))
    report["report_path"] = str(path)
    if keep:
        report["files"] = str(base)
    return report
