"""App bridges: the reliable way to edit media, script creative apps and run project commands.

Clicking through a video editor is slow and fragile; "cut the first 10 seconds and add subtitles" is one exact
ffmpeg command. Argus picks the most reliable route for a task:

1. the app's own command-line tool or scripting (this module),
2. otherwise reading the app's controls (desktopctl / macax),
3. otherwise looking at the screen and clicking (screenctl).

Tools here:

* ``media_info`` — what a video, audio or image file is (ffprobe / ImageMagick). Reads only.
* ``media_run`` — ffmpeg, ImageMagick (``magick``) or SoX with an argument list (never a shell). Every file it
  touches must be named and inside your allowed folders; URLs, pipes and other protocols are refused; it may not
  replace an existing file unless you say so. On macOS it runs in a sandbox that can't reach the network, can read
  only the files named, and can write only the output.
* ``app_script`` — a script for Blender (run headless, sandboxed on macOS like media_run), Photoshop (ExtendScript in
  the running app) or DaVinci Resolve (its Python API, in the running app).

  Both ask first, showing the command or the script. Once Argus may work in your apps without asking at each step,
  what can only add something new doesn't (``contained``): a file that isn't there yet, a render in a folder of its
  own, a script that stays inside its app.
* ``project_run`` — build and test commands in a project folder you added in Settings → Projects and tools. Runs
  with your normal permissions (builds need your toolchain and the network), so it always asks unless the command
  starts with one you chose to always allow (e.g. ``pytest``). The output comes back to Argus to check.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

from . import security, skills
from .skills import skill

MEDIA = ("ffmpeg", "magick", "sox")
SCRIPT_APPS = ("blender", "photoshop", "resolve")
SCRIPT_APPS_SAID = {"blender": "Blender", "photoshop": "Photoshop", "resolve": "DaVinci Resolve"}
DEFAULTS = {"projects": [], "always": [], "timeout": 600}
MAX_OUT = 12000

# Protocols and pseudo-files that reach the network, other files or programs. Never allowed in an argument.
_PROTO = re.compile(r"(?i)(?<![\w])(https?|rtmpt?[es]?|rtsp|rtp|srtp?|tcp|udp|tls|ftp|sftp|gopher|smb|unix|pipe|fd|"
                    r"concat|subfile|data|file|crypto|async|cache|hls|icecast|mmsh?|zmq|ipfs|ipns|libssh|amqp|bluray|"
                    r"msl|ephemeral|url|mvg|inline|text|label|caption|fd|tee|lavfi-movie)\s*:")
# A path written inside an argument (also inside filter strings like subtitles=/path/a.srt).
_PATH_START = r"(?:[A-Za-z]:[/\\]|\\\\|~?[/\\])" if sys.platform == "win32" else "~?/"  # C:\… and \\server\… on Windows
_PATH_IN = re.compile(r"(?:(?<=^)|(?<=[=:,;'\"\s(]))(" + _PATH_START + r"[^\s:,;'\"()\[\]=]+)")


class BridgeError(RuntimeError):
    pass


# --------------------------------------------------------------------------- settings and discovery

def settings() -> dict:
    cur = skills.store().get("bridges_settings", {}) or {}
    return {**DEFAULTS, **{k: v for k, v in cur.items() if k in DEFAULTS}}


def save_settings(patch: dict) -> dict:
    cur = settings()
    if "projects" in patch:
        out = []
        for p in patch["projects"] or []:
            real = Path(str(p)).expanduser().resolve()
            if not real.is_dir():
                raise BridgeError(f"{p} isn't a folder")
            if real == Path.home().resolve() or len(real.parts) < 3:
                raise BridgeError("pick a project folder, not your whole home folder or a top-level folder")
            security._deny_check(str(real), str(p))  # never a secrets folder
            if str(real) not in out:
                out.append(str(real))
        cur["projects"] = out[:30]
    if "always" in patch:
        out = []
        for c in patch["always"] or []:
            c = " ".join(str(c).split())
            if not c:
                continue
            if re.search(r"[;&|`$<>]", c):
                raise BridgeError(f"'{c}': an always-allowed command is a plain command start like 'pytest' or 'npm test'")
            out.append(c[:80])
        cur["always"] = out[:30]
    if "timeout" in patch:
        cur["timeout"] = max(30, min(3600, int(patch["timeout"])))
    skills.store().put("bridges_settings", cur)
    return settings()


def _mac_app(*names: str) -> Path | None:
    for base in ("/Applications", str(Path.home() / "Applications")):
        try:
            entries = sorted(os.listdir(base), reverse=True)  # newest version first ("Adobe Photoshop 2026")
        except OSError:
            continue
        for e in entries:
            for n in names:
                if e.lower().startswith(n.lower()):
                    p = Path(base) / e
                    if p.suffix == ".app":
                        return p
                    inner = sorted(p.glob("*.app"), reverse=True)
                    if inner:
                        return inner[0]
    return None


def find(tool: str) -> str | None:
    """Where a tool is, or None."""
    if tool in ("ffmpeg", "ffprobe", "sox"):
        return shutil.which(tool) or next((p for p in (f"/opt/homebrew/bin/{tool}", f"/usr/local/bin/{tool}")
                                           if os.access(p, os.X_OK)), None)
    if tool == "magick":
        return shutil.which("magick") or next((p for p in ("/opt/homebrew/bin/magick", "/usr/local/bin/magick")
                                               if os.access(p, os.X_OK)), None)
    if tool == "blender":
        if sys.platform == "darwin":
            app = _mac_app("Blender")
            exe = app / "Contents" / "MacOS" / "Blender" if app else None
            return str(exe) if exe and exe.exists() else shutil.which("blender")
        if sys.platform == "win32":
            pf = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Blender Foundation"
            hits = sorted(pf.glob("Blender*/blender.exe"), reverse=True)
            return str(hits[0]) if hits else shutil.which("blender")
        return shutil.which("blender")
    if tool == "photoshop":
        if sys.platform == "darwin":
            app = _mac_app("Adobe Photoshop")
            return str(app) if app else None
        if sys.platform == "win32":
            pf = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Adobe"
            hits = sorted(pf.glob("Adobe Photoshop*/Photoshop.exe"), reverse=True)
            return str(hits[0]) if hits else None
        return None
    if tool == "resolve":
        mod = _resolve_paths()
        return mod[0] if mod and Path(mod[0]).is_dir() and Path(mod[1]).exists() else None
    return None


def _resolve_paths() -> tuple[str, str] | None:
    """(scripting modules folder, fusionscript library) for DaVinci Resolve."""
    if sys.platform == "darwin":
        return ("/Library/Application Support/Blackmagic Design/DaVinci Resolve/Developer/Scripting/Modules",
                "/Applications/DaVinci Resolve/DaVinci Resolve.app/Contents/Libraries/Fusion/fusionscript.so")
    if sys.platform == "win32":
        pd = os.environ.get("PROGRAMDATA", r"C:\ProgramData")
        return (pd + r"\Blackmagic Design\DaVinci Resolve\Support\Developer\Scripting\Modules",
                r"C:\Program Files\Blackmagic Design\DaVinci Resolve\fusionscript.dll")
    return ("/opt/resolve/Developer/Scripting/Modules", "/opt/resolve/libs/Fusion/fusionscript.so")


INSTALL = {"ffmpeg": "brew install ffmpeg (macOS) · winget install ffmpeg (Windows) · apt install ffmpeg (Linux)",
           "magick": "brew install imagemagick · winget install ImageMagick.ImageMagick · apt install imagemagick",
           "sox": "brew install sox · winget install ChrisBagwell.SoX · apt install sox",
           "blender": "blender.org/download",
           "photoshop": "Adobe Creative Cloud",
           "resolve": "blackmagicdesign.com (in Resolve: Preferences → System → General → External scripting: Local)"}
LABEL = {"ffmpeg": "ffmpeg (video and audio)", "magick": "ImageMagick (images)", "sox": "SoX (audio)",
         "blender": "Blender (3D)", "photoshop": "Photoshop", "resolve": "DaVinci Resolve"}


def install_hint(tool: str) -> str:
    """The install line for this computer's system."""
    parts = INSTALL[tool].split(" · ")
    if len(parts) == 3:
        return parts[0 if sys.platform == "darwin" else 1 if sys.platform == "win32" else 2].split(" (")[0]
    return INSTALL[tool]


def status() -> dict:
    return {**settings(), "tools": [{"id": t, "name": LABEL[t], "found": bool(find(t)), "install": install_hint(t)}
                                    for t in (*MEDIA, *SCRIPT_APPS)], "sandbox": sys.platform == "darwin"}


# --------------------------------------------------------------------------- checking arguments

def _roots() -> list[str]:
    return skills._roots()


def _input(path: str) -> Path:
    try:
        return security.check_path(path, _roots(), skills._cfg()["data_dir"])
    except security.SecurityError as e:
        raise BridgeError(str(e))


def _output(path: str, overwrite: bool) -> Path:
    p = Path(str(path)).expanduser()
    if not p.is_absolute():
        raise BridgeError("give the output as a full path, e.g. ~/Movies/clip-short.mp4")
    security._deny_check(str(p.absolute()), path)
    parent = p.parent.resolve()
    if not parent.is_dir():
        raise BridgeError(f"the folder for {path} doesn't exist")
    allowed = [Path(security._expand(r)).resolve() for r in _roots()]
    if not any(parent == r or r in parent.parents for r in allowed):
        raise BridgeError(f"{path} is outside the folders Argus may use {_roots()}")
    d = Path(skills._cfg()["data_dir"]).resolve()
    if (d == parent or d in parent.parents) and not any((d / ok) in [parent, *parent.parents] for ok in ("images", "workspace")):
        raise BridgeError("can't write into Argus' own data folder")
    real = parent / p.name
    if real.exists() and not overwrite:
        raise BridgeError(f"{path} already exists. Pick a new name, or set overwrite only if the user asked to replace it.")
    return real


def check_args(program: str, args: list, output: str = "", overwrite: bool = False) -> tuple[list[str], list[Path], Path | None]:
    """(clean args, files read, output) or BridgeError. Never runs anything."""
    if program not in MEDIA:
        raise BridgeError(f"program must be one of {', '.join(MEDIA)}")
    if not isinstance(args, list) or not all(isinstance(a, (str, int, float)) for a in args):
        raise BridgeError("args must be a list of strings, one per argument (no shell)")
    args = [str(a) for a in args]
    if len(args) > 200 or sum(len(a) for a in args) > 20000:
        raise BridgeError("too many arguments")
    out = _output(output, overwrite) if output else None
    reads: list[Path] = []
    for a in args:
        if _PROTO.search(a):
            raise BridgeError(f"'{a[:60]}': URLs, pipes and other protocols aren't allowed; use files on this computer")
        if a.startswith(("|", "@")) or "\x00" in a:
            raise BridgeError(f"'{a[:60]}': pipes and file lists aren't allowed")
        if program == "ffmpeg" and a in ("-dump_attachment", "-attach", "-filter_script", "-filter_complex_script", "-/filter"):
            raise BridgeError(f"{a} isn't allowed")
        for m in _PATH_IN.finditer(a):
            p = m.group(1)
            if out and Path(p).expanduser() == Path(output).expanduser():
                continue
            reads.append(_input(p))
        if not a.startswith("-") and not _PATH_IN.match(a) and ("/" in a or "\\" in a) and re.search(r"\.\w{2,5}$", a) \
                and not re.search(r"[=:]", a):
            raise BridgeError(f"'{a[:60]}': use full paths (starting with / or ~/)")
    if program == "ffmpeg" and "-i" not in args and "lavfi" not in args:
        raise BridgeError("ffmpeg needs at least one input (-i /path/to/file)")
    return args, reads, out


def _sb(path: str) -> str:
    return '"' + path.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _profile(reads: list[Path], write_prefix: str | None, tmp: Path, extra_reads: list[str] = ()) -> str:
    """macOS sandbox for a media job: no network, home unreadable except the named files, writes only the output."""
    home = str(Path.home().resolve())
    allow_r = " ".join([f"(literal {_sb(str(p))})" for p in reads] + [f"(subpath {_sb(p)})" for p in [str(tmp), *extra_reads]])
    allow_w = f"(subpath {_sb(str(tmp))})"
    if write_prefix:
        allow_w += f' (regex #"^{re.escape(write_prefix)}")'
        allow_r += f' (regex #"^{re.escape(write_prefix)}")'
    return f"""(version 1)
(allow default)
(deny network*)
(deny file-read-data (subpath {_sb(home)}) (subpath "/Volumes") (subpath "/private/var/root"))
(allow file-read-data {allow_r})
(deny file-write*)
(allow file-write* {allow_w} (literal "/dev/null") (regex #"^/dev/tty") (regex #"^/dev/fd/"))
(deny mach-lookup (global-name "com.apple.SecurityServer") (global-name "com.apple.securityd")
      (global-name "com.apple.secd") (global-name "com.apple.pasteboard.1"))
(deny process-exec (literal "/usr/bin/security") (literal "/usr/bin/osascript") (literal "/usr/bin/open")
      (literal "/usr/bin/curl") (literal "/usr/bin/pbcopy") (literal "/usr/bin/pbpaste") (literal "/usr/sbin/screencapture"))
"""


def _tmp() -> Path:
    t = Path(tempfile.gettempdir()).resolve() / f"argus-bridge-{uuid.uuid4().hex[:10]}"
    t.mkdir(mode=0o700)
    return t


def _env(tmp: Path) -> dict:
    keep = {k: v for k, v in os.environ.items() if k in ("PATH", "LANG", "LC_ALL", "SYSTEMROOT", "WINDIR", "PATHEXT")}
    return {**keep, "TMPDIR": str(tmp), "TMP": str(tmp), "TEMP": str(tmp), "HOME": str(tmp),
            "MAGICK_TEMPORARY_PATH": str(tmp)}


def _run(cmd: list[str], *, reads: list[Path], write_prefix: str | None, timeout: int, extra_reads=()) -> tuple[int, str, str]:
    """Run a tool sandboxed where possible. (exit code, output, how)."""
    tmp = _tmp()
    try:
        how = "no sandbox on this system"
        if sys.platform == "darwin" and shutil.which("sandbox-exec"):
            cmd = ["sandbox-exec", "-p", _profile(reads, write_prefix, tmp, list(extra_reads)), *cmd]
            how = "sandboxed: no network, only the named files"
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=timeout, cwd=tmp,
                               env=_env(tmp), stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            return 124, f"stopped after {timeout} s", how
        return r.returncode, (r.stdout + ("\n" if r.stdout and r.stderr else "") + r.stderr).strip(), how
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _tail(text: str, n: int = MAX_OUT) -> str:
    return text if len(text) <= n else "…" + text[-n:]


# --------------------------------------------------------------------------- media

_FILTERS: dict[str, set] = {}


def _ffmpeg_has(name: str) -> bool:
    exe = find("ffmpeg")
    if not exe:
        return False
    if exe not in _FILTERS:
        try:
            out = subprocess.run([exe, "-hide_banner", "-filters"], capture_output=True, text=True, timeout=20).stdout
        except Exception:
            out = ""
        _FILTERS[exe] = {ln.split()[1] for ln in out.splitlines() if len(ln.split()) > 2 and ln.startswith(" ")}
    return name in _FILTERS[exe]


def _probe(path: Path) -> dict | None:
    fp = find("ffprobe")
    if not fp:
        return None
    rc, out, _ = _run([fp, "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)],
                      reads=[path], write_prefix=None, timeout=60)
    if rc != 0:
        return None
    try:
        return json.loads(out)
    except json.JSONDecodeError:
        return None


def _describe(path: Path) -> str:
    d = _probe(path)
    if d:
        f = d.get("format", {})
        lines = [f"{path.name}: {f.get('format_long_name') or f.get('format_name', '?')}, "
                 f"{float(f.get('duration') or 0):.2f} s, {int(f.get('size') or 0) / 1e6:.1f} MB"]
        for s in d.get("streams", []):
            t = s.get("codec_type")
            if t == "video":
                fps = s.get("avg_frame_rate", "0/1")
                try:
                    n, dd = fps.split("/")
                    fps = f"{int(n) / int(dd):.2f}" if int(dd) else fps
                except ValueError:
                    pass
                lines.append(f"  video #{s.get('index')}: {s.get('codec_name')} {s.get('width')}x{s.get('height')} {fps} fps")
            elif t == "audio":
                lines.append(f"  audio #{s.get('index')}: {s.get('codec_name')} {s.get('sample_rate')} Hz, "
                             f"{s.get('channels')} ch" + (f", {s['tags']['language']}" if s.get("tags", {}).get("language") else ""))
            elif t == "subtitle":
                lines.append(f"  subtitles #{s.get('index')}: {s.get('codec_name')}")
        return "\n".join(lines)
    mg = find("magick")
    if mg:
        rc, out, _ = _run([mg, "identify", str(path)], reads=[path], write_prefix=None, timeout=60)
        if rc == 0:
            return out.replace(str(path), path.name)
    return f"{path.name}: {path.stat().st_size / 1e6:.1f} MB (install ffmpeg to see details: {install_hint('ffmpeg')})"


@skill
def media_info(path: str) -> str:
    """What a video, audio or image file is: format, length, size, resolution, frame rate, audio and subtitle
    tracks. Use before editing media with media_run.

    Args:
        path: full path to the file
    """
    try:
        return _describe(_input(path))
    except BridgeError as e:
        return f"media_info: {e}"


@skill
def media_run(program: str, args: list, output: str, overwrite: bool = False) -> str:
    """Edit video, audio or images exactly with ffmpeg, ImageMagick or SoX instead of clicking through an editor.
    Far faster and more reliable than desktop_* for trims, cuts, joins, converting, resizing, cropping, subtitles,
    watermarks, audio levels, noise and effects. Use full paths for every file. Write to a NEW output file next to the
    original (e.g. clip-short.mp4) unless the user asked to replace it. Argus adds the output path at the end.

    Examples:
      ffmpeg ["-ss","10","-i","/Users/me/Movies/a.mp4","-c","copy"]  output /Users/me/Movies/a-from10s.mp4
      ffmpeg ["-i","/Users/me/v.mp4","-vf","subtitles=/Users/me/v.srt"]  output /Users/me/v-subs.mp4
      magick ["/Users/me/p.jpg","-resize","1600x","-quality","85"]  output /Users/me/p-small.jpg
      sox ["/Users/me/voice.wav"]  output /Users/me/voice-norm.wav  (with effects after: ["...","norm","-1"]) — for sox,
      effects come after the output, so put them in args after a "--effects" marker: ["/in.wav","--effects","norm","-1"]

    Args:
        program: ffmpeg, magick or sox
        args: the arguments, one list item each, without the program name and without the output
        output: full path of the file to write
        overwrite: true only if the user asked to replace an existing file
    """
    try:
        clean, reads, out = check_args(program, args, output, overwrite)
    except BridgeError as e:
        return f"media_run refused: {e}"
    exe = find(program)
    if not exe:
        return f"{LABEL[program]} isn't installed. Install it: {install_hint(program)}"
    effects: list[str] = []
    if program == "sox" and "--effects" in clean:
        i = clean.index("--effects")
        clean, effects = clean[:i], clean[i + 1:]
    if program == "ffmpeg":
        cmd = [exe, "-nostdin", "-hide_banner", "-loglevel", "error", "-y" if overwrite else "-n", *clean, str(out)]
    elif program == "magick":
        cmd = [exe, *clean, str(out)]
    else:
        cmd = [exe, *clean, str(out), *effects]
    stem = str(out.parent / out.stem)
    t = time.time()
    rc, text, how = _run(cmd, reads=reads, write_prefix=stem, timeout=settings()["timeout"])
    took = time.time() - t
    if rc != 0:
        hint = ""
        for f in ("subtitles", "ass", "drawtext"):
            if program == "ffmpeg" and any(re.search(rf"(^|[,;\[\]]){f}=", a) for a in clean) and not _ffmpeg_has(f):
                hint = (f"\nThis ffmpeg was built without the {f} filter. "
                        + ("Add the subtitles as a track instead: [\"-i\",VIDEO,\"-i\",SRT,\"-c\",\"copy\",\"-c:s\",\"mov_text\"] "
                           "(.mp4) or \"-c:s\",\"srt\" (.mkv), or install an ffmpeg with libass/freetype "
                           "(brew install ffmpeg-full)." if f != "drawtext" else "Install an ffmpeg with freetype (brew install ffmpeg-full)."))
                break
        return f"{program} failed (exit {rc}, {how}):\n{_tail(text, 4000)}{hint}"
    if not out.exists():
        made = sorted(out.parent.glob(out.stem + "*"))
        return f"{program} finished in {took:.1f} s but {out.name} wasn't written. Files made: {[m.name for m in made][:20]}"
    return f"Made {out} in {took:.1f} s ({how}).\n{_describe(out)}" + (f"\n{_tail(text, 2000)}" if text else "")


# --------------------------------------------------------------------------- scripting creative apps

def _blender(script: str, file: str, output_dir: str) -> str:
    exe = find("blender")
    if not exe:
        return f"Blender isn't installed ({INSTALL['blender']})."
    reads: list[Path] = []
    cmd = [exe, "--background", "--factory-startup"]
    if file:
        try:
            f = _input(file)
        except BridgeError as e:
            return f"app_script refused: {e}"
        reads.append(f)
        cmd.append(str(f))
    if not output_dir:
        return "app_script: give output_dir, the folder Blender may write renders and saved files to"
    od = Path(output_dir).expanduser()
    try:
        _output(str(od / ".argus-check"), overwrite=True)
    except BridgeError as e:
        return f"app_script refused: {e}"
    od = od.resolve()
    _own_folder(od, remember=True)
    prelude = f"import bpy, os\nOUT = {str(od)!r}\nos.makedirs(OUT, exist_ok=True)\n"
    cmd += ["--python-expr", prelude + script]
    app_root = str(Path(exe).resolve().parents[1]) if sys.platform == "darwin" else str(Path(exe).resolve().parent)
    rc, text, how = _run(cmd, reads=reads, write_prefix=str(od) + "/", timeout=settings()["timeout"],
                         extra_reads=[app_root])
    keep = [ln for ln in text.splitlines() if not re.match(r"^(Blender \d|Read prefs|Color management|Warning: Unable)", ln)]
    made = sorted(p.name for p in od.iterdir())[:30] if od.is_dir() else []
    return f"Blender exit {rc} ({how}). Files in {od}: {made}\n{_tail(chr(10).join(keep), 6000)}"


def _photoshop(script: str) -> str:
    if not find("photoshop"):
        return f"Photoshop isn't installed ({INSTALL['photoshop']})."
    if sys.platform == "darwin":
        app = find("photoshop")
        bid = subprocess.run(["mdls", "-raw", "-name", "kMDItemCFBundleIdentifier", app], capture_output=True, text=True).stdout.strip()
        if not re.fullmatch(r"com\.adobe\.[\w.]+", bid or ""):
            bid = "com.adobe.Photoshop"
        cmd = ["osascript", "-e", "on run argv", "-e", f'tell application id "{bid}" to do javascript (item 1 of argv)',
               "-e", "end run", script]
    elif sys.platform == "win32":
        tmp = _tmp()
        f = tmp / "s.jsx"
        f.write_text(script, encoding="utf-8")
        cmd = ["powershell", "-NoProfile", "-Command",
               f"$ps = New-Object -ComObject Photoshop.Application; $ps.DoJavaScript([IO.File]::ReadAllText('{f}'))"]
    else:
        return "Photoshop scripting works on macOS and Windows."
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=settings()["timeout"])
    except subprocess.TimeoutExpired:
        return "Photoshop didn't answer in time."
    return f"Photoshop exit {r.returncode}:\n{_tail((r.stdout + r.stderr).strip(), 6000)}"


def _resolve(script: str) -> str:
    paths = _resolve_paths()
    if not find("resolve"):
        return f"DaVinci Resolve's scripting isn't installed ({INSTALL['resolve']})."
    py = shutil.which("python3") or shutil.which("python")
    if getattr(sys, "frozen", False) is False:
        py = sys.executable
    if not py:
        return "DaVinci Resolve scripting needs Python 3 on this computer."
    wrapper = ("import sys\nimport DaVinciResolveScript as dvr\nresolve = dvr.scriptapp('Resolve')\n"
               "if resolve is None:\n    sys.exit('Resolve is not running, or External scripting is off "
               "(Preferences → System → General → External scripting using: Local)')\n"
               "pm = resolve.GetProjectManager()\nproject = pm.GetCurrentProject()\n") + script
    env = {**os.environ, "RESOLVE_SCRIPT_API": str(Path(paths[0]).parent), "RESOLVE_SCRIPT_LIB": paths[1],
           "PYTHONPATH": paths[0] + os.pathsep + os.environ.get("PYTHONPATH", "")}
    for k in list(env):
        if k.endswith(("_API_KEY", "_TOKEN", "_SECRET")):
            env.pop(k)
    try:
        r = subprocess.run([py, "-c", wrapper], capture_output=True, text=True, errors="replace", env=env,
                           timeout=settings()["timeout"], stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return "DaVinci Resolve didn't answer in time."
    return f"DaVinci Resolve exit {r.returncode}:\n{_tail((r.stdout + r.stderr).strip(), 6000)}"


@skill
def app_script(app: str, script: str, file: str = "", output_dir: str = "") -> str:
    """Script a creative app exactly instead of clicking through it. The user is asked first when the script reaches further than its app.

    - blender: Python (bpy), run headless. Optional file = a .blend to open. output_dir = the only folder it may write
      (renders, saved .blend); the script gets it as OUT. E.g. render: bpy.context.scene.render.filepath = OUT + "/frame";
      bpy.ops.render.render(write_still=True). On macOS it runs sandboxed: no network, reads only the named file.
    - photoshop: ExtendScript (JavaScript) in the running Photoshop, e.g. app.activeDocument.resizeImage(UnitValue(1600,"px")).
      Runs inside the app with the user's permissions.
    - resolve: Python with the DaVinci Resolve API in the running Resolve; `resolve`, `pm` (project manager) and
      `project` (current project) are ready. Needs Preferences → System → General → External scripting: Local.

    Args:
        app: blender, photoshop or resolve
        script: the script
        file: (blender) a .blend file to open first
        output_dir: (blender) folder it may write to
    """
    app = str(app or "").lower().strip()
    if app not in SCRIPT_APPS:
        return f"app must be one of {', '.join(SCRIPT_APPS)}"
    if not script.strip() or len(script) > 100_000:
        return "app_script: the script is empty or too long"
    from . import overlay

    overlay.action(None, None, f"Running {script.strip().count(chr(10)) + 1} lines of code", "code", app=SCRIPT_APPS_SAID[app])
    if app == "blender":
        return _blender(script, file, output_dir)
    if app == "photoshop":
        return _photoshop(script)
    return _resolve(script)


# --------------------------------------------------------------------------- project commands

def _project(folder: str) -> Path:
    real = Path(str(folder or "")).expanduser().resolve()
    for p in settings()["projects"]:
        root = Path(p)
        if real == root or root in real.parents:
            return real
    raise BridgeError(f"{folder} isn't in a project folder you added (Settings → Projects and tools)")


def always_allowed(command: str) -> bool:
    c = " ".join(str(command).split())
    if re.search(r"[;&|`$<>\n]", c):
        return False
    return any(c == a or c.startswith(a + " ") for a in settings()["always"])


@skill
def project_run(command: str, folder: str) -> str:
    """Run a build, test, lint or other project command in one of the user's project folders (Settings → Projects
    and tools) and get the output, to check work instead of typing into a terminal app. E.g. "pytest -q", "npm test",
    "npm run build", "cargo build", "xcodebuild -scheme App build", "make". Asks the user first unless they chose to
    always allow that command. Runs with the user's normal permissions and network.

    Args:
        command: the command line
        folder: the project folder (or a folder inside one)
    """
    try:
        where = _project(folder)
    except BridgeError as e:
        return f"project_run refused: {e}"
    if not where.is_dir():
        return f"project_run: {folder} isn't a folder"
    env = {k: v for k, v in os.environ.items() if not k.endswith(("_API_KEY", "_TOKEN", "_SECRET")) and k != "ARGUS_PASSWORD"}
    shell = ["cmd", "/c", command] if sys.platform == "win32" else ["/bin/sh", "-c", command]
    t = time.time()
    try:
        r = subprocess.run(shell, cwd=where, capture_output=True, text=True, errors="replace", env=env,
                           timeout=settings()["timeout"], stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return f"stopped after {settings()['timeout']} s: {command}"
    out = (r.stdout + ("\n" if r.stdout and r.stderr else "") + r.stderr).strip()
    return f"exit {r.returncode} in {time.time() - t:.1f} s ({where})\n{_tail(out)}"


# --------------------------------------------------------------------------- approvals

def _own_folder(folder: Path, remember: bool = False) -> bool:
    """Whether nothing of yours can be replaced in this folder: it was new or empty when Argus first used it."""
    mine = list(skills.store().get("bridge_folders", []) or [])
    if str(folder) in mine:
        return True
    try:
        new = not folder.exists() or not any(p.name != ".DS_Store" for p in folder.iterdir())
    except OSError:
        return False
    if new and remember:
        skills.store().put("bridge_folders", [*mine, str(folder)][-200:])
    return new


def contained(tool: str, args_json: str) -> bool:
    """Whether this can only add something new: a file that isn't there yet, a render in a folder of its own, or a script that
    stays inside its app. When you let Argus work without asking each step, such a call doesn't ask either."""
    try:
        args = json.loads(args_json or "{}")
        if tool == "media_run":
            return bool(args.get("output")) and not Path(str(args["output"])).expanduser().exists()
        if tool == "app_script" and args.get("app") == "blender" and sys.platform == "darwin":  # runs in the sandbox
            return bool(args.get("output_dir")) and _own_folder(Path(str(args["output_dir"])).expanduser().resolve())
        if tool == "app_script":
            from .desktopctl import code_does

            return not code_does(str(args.get("script") or ""))
    except (json.JSONDecodeError, AttributeError, OSError, ValueError):
        pass
    return False


def review(tool: str, args_json: str, tainted: bool) -> tuple[str, str] | None:
    """("deny"|"ask"|"allow", why) for security.decide. Never runs anything."""
    try:
        args = json.loads(args_json or "{}")
    except json.JSONDecodeError:
        return "deny", "bad arguments"
    if not isinstance(args, dict):
        return "deny", "bad arguments"
    if tool == "media_run":
        try:
            clean, _, out = check_args(str(args.get("program") or ""), args.get("args") or [], str(args.get("output") or ""),
                                       bool(args.get("overwrite")))
        except BridgeError as e:
            return "deny", f"media_run refused: {e}"
        verb = "replace" if args.get("overwrite") and out and out.exists() else "make"
        cmd = " ".join(shlex.quote(a) for a in [args.get("program"), *clean])
        return "ask", f"run {cmd[:300]} to {verb} {out}" + (" (after reading outside content)" if tainted else "")
    if tool == "app_script":
        app, after = str(args.get("app") or ""), " after reading outside content: check it carefully" if tainted else ""
        if app == "blender":  # a Blender of its own, without a window
            where = f"sandboxed, writing only to {args.get('output_dir') or '?'}" if sys.platform == "darwin" else "with your permissions"
            return "ask", f"run a Blender script ({where}){after}"
        from . import desktopctl

        code = str(args.get("script") or "")
        return "ask", desktopctl.ask_to_type(SCRIPT_APPS_SAID.get(app, app), code, desktopctl.code_does(code) or desktopctl.CODE_WHY) + after
    if tool == "project_run":
        cmd = str(args.get("command") or "")
        try:
            where = _project(str(args.get("folder") or ""))
        except BridgeError as e:
            return "deny", str(e)
        if always_allowed(cmd) and not tainted:
            return "allow", f"'{cmd}' is always allowed in your project folders"
        return "ask", f"run `{cmd[:300]}` in {where}" + (" (after reading outside content)" if tainted else "")
    return None
