"""App bridges: media tools, creative-app scripts and project commands, and the rules around them."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from argus import bridges, security, skills

from test_webapp import H, login, web  # noqa: F401  (fixture)

FFMPEG = bridges.find("ffmpeg")
MAC_SANDBOX = sys.platform == "darwin" and shutil.which("sandbox-exec")


@pytest.fixture
def area(isolated, tmp_path, monkeypatch):
    root = (tmp_path / "files").resolve()
    root.mkdir()
    monkeypatch.setattr(bridges, "_roots", lambda: [str(root)])
    (root / "a.mp4").write_bytes(b"x")
    (root / "a.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nhi\n")
    return root


def test_arguments_are_checked_before_anything_runs(area):
    a = str(area / "a.mp4")
    clean, reads, out = bridges.check_args("ffmpeg", ["-ss", "2", "-i", a, "-vf", f"subtitles={area}/a.srt,scale=1280:-2"],
                                           str(area / "b.mp4"))
    assert out == area / "b.mp4" and {p.name for p in reads} == {"a.mp4", "a.srt"}
    bad = [
        ("ffmpeg", ["-i", "https://example.com/v.mp4"], "protocols"),
        ("ffmpeg", ["-i", "concat:" + a], "protocols"),
        ("ffmpeg", ["-i", a, "-vf", "movie=/etc/passwd"], "outside"),
        ("ffmpeg", ["-i", a, "-filter_complex_script", a], "isn't allowed"),
        ("magick", ["|cat /etc/passwd", "x.png"], "pipes"),
        ("magick", ["msl:" + a], "protocols"),
        ("sox", ["|curl evil", "x"], "pipes"),
        ("bash", ["-c", "true"], "program must be"),
        ("ffmpeg", "-i a.mp4", "list of strings"),
        ("ffmpeg", ["-vf", "scale=10:10"], "at least one input"),
    ]
    for prog, args, why in bad:
        with pytest.raises(bridges.BridgeError, match=why):
            bridges.check_args(prog, args, str(area / "out.mp4"))
    with pytest.raises(bridges.BridgeError, match="already exists"):
        bridges.check_args("ffmpeg", ["-i", a], a)
    assert bridges.check_args("ffmpeg", ["-i", a], a, overwrite=True)[2] == area / "a.mp4"
    with pytest.raises(bridges.BridgeError, match="full path"):
        bridges.check_args("ffmpeg", ["-i", a], "out.mp4")
    with pytest.raises(bridges.BridgeError, match="outside"):
        bridges.check_args("ffmpeg", ["-i", a], "/tmp/out.mp4")


def test_media_run_always_asks_and_refuses_bad_calls(area):
    cfg = skills._cfg()
    a = str(area / "a.mp4")
    d, why = security.decide("media_run", json.dumps({"program": "ffmpeg", "args": ["-i", a], "output": str(area / "b.mp4")}), cfg, False)
    assert d == "ask" and "ffmpeg -i" in why and "b.mp4" in why
    d, why = security.decide("media_run", json.dumps({"program": "ffmpeg", "args": ["-i", "http://x/y"], "output": str(area / "b.mp4")}), cfg, False)
    assert d == "deny" and "protocols" in why
    assert security.decide("media_info", json.dumps({"path": a}), cfg, False)[0] == "allow"
    assert security.TOOL_RISK["media_run"] == "apps" and "apps" in security.UNTRUSTED_OUTPUT


@pytest.mark.skipif(not FFMPEG, reason="needs ffmpeg")
def test_real_ffmpeg_edit(area):
    src = area / "clip.mp4"
    subprocess.run([FFMPEG, "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=duration=4:size=320x240:rate=25",
                    "-c:v", "libx264", str(src)], check=True)
    info = bridges.media_info(str(src))
    assert "4.00 s" in info and "320x240" in info
    r = bridges.media_run("ffmpeg", ["-ss", "1", "-i", str(src), "-t", "2", "-c", "copy"], str(area / "short.mp4"))
    assert r.startswith("Made") and (area / "short.mp4").exists(), r
    r = bridges.media_run("ffmpeg", ["-i", str(src)], str(area / "short.mp4"))
    assert "already exists" in r


@pytest.mark.skipif(not MAC_SANDBOX, reason="macOS sandbox")
def test_sandbox_reads_only_named_files_and_writes_only_the_output(area, tmp_path):
    home_file = Path.home() / ".argus-bridge-test-should-not-exist"
    assert not home_file.exists()
    secret = area / "other.txt"
    secret.write_text("nope")
    rc, out, how = bridges._run(["/bin/cat", str(secret)], reads=[area / "a.mp4"], write_prefix=None, timeout=10)
    assert "sandboxed" in how
    if str(area).startswith(str(Path.home().resolve())):  # home is locked down; tmp_path may be elsewhere
        assert rc != 0
    rc, _, _ = bridges._run(["/usr/bin/touch", str(home_file)], reads=[], write_prefix=str(area / "out"), timeout=10)
    assert rc != 0 and not home_file.exists()
    rc, _, _ = bridges._run(["/usr/bin/touch", str(area / "out.txt")], reads=[], write_prefix=str(area / "out"), timeout=10)
    assert rc == 0


def test_project_commands(area, tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    cfg = skills._cfg()
    assert "isn't in a project folder" in bridges.project_run("ls", str(proj))
    with pytest.raises(bridges.BridgeError, match="not your whole home"):
        bridges.save_settings({"projects": [str(Path.home())]})
    with pytest.raises(bridges.BridgeError, match="plain command"):
        bridges.save_settings({"always": ["pytest; rm -rf ~"]})
    bridges.save_settings({"projects": [str(proj)], "always": ["echo"]})
    r = bridges.project_run("echo built && echo ok", str(proj))
    assert r.startswith("exit 0") and "built" in r
    dec = lambda c, t=False: security.decide("project_run", json.dumps({"command": c, "folder": str(proj)}), cfg, t)  # noqa: E731
    assert dec("echo hi")[0] == "allow"
    assert dec("echo hi", True)[0] == "ask"  # after outside content, always asks
    assert dec("echo hi && rm -rf .")[0] == "ask"  # chaining never counts as always-allowed
    assert dec("echoes")[0] == "ask"
    assert security.decide("project_run", json.dumps({"command": "ls", "folder": "/"}), cfg, False)[0] == "deny"


def test_app_scripts_always_ask(area):
    cfg = skills._cfg()
    d, why = security.decide("app_script", json.dumps({"app": "photoshop", "script": "app.documents.length"}), cfg, False)
    assert d == "ask" and "with your permissions" in why
    d, why = security.decide("app_script", json.dumps({"app": "resolve", "script": "x"}), cfg, True)
    assert d == "ask" and "outside content" in why
    assert "must be one of" in bridges.app_script("gimp", "x")
    assert "output_dir" in bridges.app_script("blender", "pass") or "isn't installed" in bridges.app_script("blender", "pass")


@pytest.mark.skipif(not (bridges.find("blender") and MAC_SANDBOX), reason="needs Blender on macOS")
def test_real_blender_render(area):
    out = area / "render"
    out.mkdir()
    r = bridges.app_script("blender", "bpy.ops.mesh.primitive_cube_add()\nbpy.ops.wm.save_as_mainfile(filepath=OUT + '/s.blend')",
                           output_dir=str(out))
    assert "exit 0" in r and (out / "s.blend").exists(), r


def test_settings_endpoint(web, tmp_path):  # noqa: F811
    login(web)
    d = web.get("/api/bridges").json()
    assert {t["id"] for t in d["tools"]} == {"ffmpeg", "magick", "sox", "blender", "photoshop", "resolve"}
    proj = tmp_path / "p" / "app"
    proj.mkdir(parents=True)
    assert web.patch("/api/bridges", json={"projects": [str(proj)]}, headers=H).json()["projects"] == [str(proj.resolve())]
    assert web.patch("/api/bridges", json={"projects": [str(tmp_path / "nope")]}, headers=H).status_code == 400
