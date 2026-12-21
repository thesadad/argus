"""Build the one-click desktop download for this computer's platform.

    python packaging/build.py

Output in dist/ (the names the README download links point to):
    macOS Apple Silicon  Argus-macOS-AppleSilicon.dmg
    macOS Intel          Argus-macOS-Intel.dmg
    Windows              Argus-Windows-Setup.exe   (needs Inno Setup's iscc on PATH)
    Linux                Argus-Linux-x86_64.AppImage (needs appimagetool on PATH)

Each platform is built on that platform (the release workflow does all four on GitHub's machines).

On macOS, Argus.app is signed with your Apple Development identity when your keychain has one, so macOS keeps the
permissions you gave Argus (Accessibility, Screen Recording, Automation, folders) across rebuilds. Pick another
identity with ARGUS_SIGN_IDENTITY=<SHA-1 or part of its name> (`security find-identity -v -p codesigning` lists
them), or ARGUS_SIGN_IDENTITY=- for ad-hoc. Without an identity, as on GitHub's machines, the app stays ad-hoc signed.
"""
from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"
ENTITLEMENTS = ROOT / "packaging" / "entitlements.plist"
sys.path.insert(0, str(ROOT))
VERSION = __import__("argus").__version__


def run(*cmd: str, **kw) -> None:
    print("+", " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True, **kw)


def pyinstaller() -> None:
    run(sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--distpath", str(DIST),
        "--workpath", str(ROOT / "build"), str(ROOT / "packaging" / "argus.spec"))


def signing_identities(listing: str) -> list[tuple[str, str]]:
    """(SHA-1, name) of each identity in the output of `security find-identity -v -p codesigning`."""
    return re.findall(r'^\s*\d+\)\s+([0-9A-Fa-f]{40})\s+"(.*)"\s*$', listing, re.M)


def pick_identity(wanted: str, identities: list[tuple[str, str]]) -> str | None:
    """The SHA-1 of the identity that signs the Mac app, or None to keep PyInstaller's ad-hoc signature.

    `wanted` is ARGUS_SIGN_IDENTITY: "-" means ad-hoc, anything else the first identity whose SHA-1 it is or whose name
    contains it. Empty: the first Apple Development identity, or None when there is none (GitHub's machines).
    """
    if wanted == "-":
        return None
    if not wanted:
        return next((sha for sha, name in identities if name.startswith("Apple Development:")), None)
    for sha, name in identities:
        if wanted.upper() == sha.upper() or wanted in name:
            return sha
    # never echo the value: an identity's name holds the owner's name or email address
    sys.exit("ARGUS_SIGN_IDENTITY matches no valid code-signing identity in your keychain. "
             "`security find-identity -v -p codesigning` lists them; ARGUS_SIGN_IDENTITY=- signs ad-hoc.")


def _redact(text: str) -> str:
    """codesign's messages can quote a certificate's name ("Apple Development: <name or email> (<id>)")."""
    return re.sub(r"((?:Apple|Developer ID|Mac Developer|3rd Party Mac Developer)[A-Za-z ]*): [^\"\n]*", r"\1: …",
                  text)


def _is_macho(path: Path) -> bool:
    """A Mach-O binary, thin or universal (a Java class file starts with the same bytes as a universal binary)."""
    with open(path, "rb") as f:
        head = f.read(8)
    if head[:4] in (b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe", b"\xfe\xed\xfa\xcf", b"\xfe\xed\xfa\xce"):
        return True
    return head[:4] in (b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf") and 0 < int.from_bytes(head[4:8], "big") < 20


def _nested_code(app: Path) -> tuple[list[Path], list[Path]]:
    """The Mach-O files inside the app (but its own executable), and its nested bundles, deepest first."""
    files, bundles = [], []
    for folder, dirs, names in os.walk(app / "Contents"):
        for name in dirs:
            d = Path(folder, name)
            if d.is_symlink():  # PyInstaller links Resources/X to Frameworks/X: sign the real one
                continue
            if d.suffix == ".framework":  # each real version (Versions/Current is a link)
                versions = d / "Versions"
                bundles += [v for v in versions.iterdir() if v.is_dir() and not v.is_symlink()] \
                    if versions.is_dir() else [d]
            elif d.suffix in (".app", ".appex", ".xpc", ".bundle", ".plugin") \
                    and (d / "Contents" / "Info.plist").exists():
                bundles.append(d)
        for name in names:
            f = Path(folder, name)
            if not f.is_symlink() and f.parent != app / "Contents" / "MacOS" and _is_macho(f):
                files.append(f)
    return files, sorted(bundles, key=lambda b: len(b.parts), reverse=True)


def _codesign(identity: str, paths: list[Path]) -> None:
    """Sign with the hardened runtime and the app's entitlements, replacing PyInstaller's ad-hoc signatures.

    No timestamp: it needs Apple's server and only notarized downloads use it."""
    for i in range(0, len(paths), 100):
        p = subprocess.run(["codesign", "--force", "--sign", identity, "--timestamp=none", "--options", "runtime",
                            "--entitlements", str(ENTITLEMENTS), *map(str, paths[i:i + 100])],
                           capture_output=True, text=True)
        if p.returncode:
            sys.exit("codesign failed:\n" + _redact(p.stdout + p.stderr)[-3000:])


def sign_mac(app: Path) -> None:
    """Sign the app with a stable identity, so macOS keeps its permissions across rebuilds.

    macOS ties Accessibility, Screen Recording, Automation and folder access to the app's signature. PyInstaller signs
    ad-hoc, and an ad-hoc signature changes with every build, so each rebuild asked for them all again. An identity's
    stays the same. Nested code is signed first, then the nested bundles (Python.framework), then the app.
    """
    listing = subprocess.run(["security", "find-identity", "-v", "-p", "codesigning"],
                             capture_output=True, text=True).stdout
    identity = pick_identity(os.environ.get("ARGUS_SIGN_IDENTITY", "").strip(), signing_identities(listing))
    if not identity:
        print("Ad-hoc signed (no Apple Development identity, or ARGUS_SIGN_IDENTITY=-): after a rebuild macOS asks "
              "again for the permissions you gave Argus", flush=True)
        return
    files, bundles = _nested_code(app)
    print(f"+ codesign {len(files)} binaries, {len(bundles)} nested bundles, then {app.name}, "
          f"with identity {identity} and the hardened runtime", flush=True)
    _codesign(identity, files)
    for bundle in bundles:
        _codesign(identity, [bundle])
    _codesign(identity, [app])
    run("codesign", "--verify", "--deep", "--strict", str(app))
    info = subprocess.run(["codesign", "-dvv", str(app)], capture_output=True, text=True).stderr
    team = re.search(r"^TeamIdentifier=(\S+)", info, re.M)
    print(f"Signed {app.name}: team {team.group(1) if team else '?'}, "
          f"{'hardened runtime' if '(runtime)' in info else 'no hardened runtime'}", flush=True)


def mac() -> Path:
    arch = "AppleSilicon" if platform.machine() == "arm64" else "Intel"
    out = DIST / f"Argus-macOS-{arch}.dmg"
    stage = DIST / "dmg"
    shutil.rmtree(stage, ignore_errors=True)
    stage.mkdir()
    run("ditto", str(DIST / "Argus.app"), str(stage / "Argus.app"))
    os.symlink("/Applications", stage / "Applications")
    out.unlink(missing_ok=True)
    run("hdiutil", "create", "-volname", "Argus", "-srcfolder", str(stage), "-ov", "-format", "UDZO", str(out))
    shutil.rmtree(stage)
    return out


def windows() -> Path:
    iscc = shutil.which("iscc") or r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
    run(iscc, f"/DVersion={VERSION}", f"/DSource={DIST / 'Argus'}", f"/O{DIST}", str(ROOT / "packaging" / "windows.iss"))
    return DIST / "Argus-Windows-Setup.exe"


def linux() -> Path:
    appdir = DIST / "Argus.AppDir"
    shutil.rmtree(appdir, ignore_errors=True)
    shutil.copytree(DIST / "Argus", appdir / "usr" / "lib" / "argus")
    shutil.copy(ROOT / "packaging" / "argus.png", appdir / "argus.png")
    (appdir / "argus.desktop").write_text(
        "[Desktop Entry]\nType=Application\nName=Argus\nGenericName=Personal Digital Workforce\n"
        "Comment=Your own AI team on your computer\nExec=argus\nIcon=argus\nStartupWMClass=Argus\n"
        "Categories=Office;Utility;\nTerminal=false\n")
    apprun = appdir / "AppRun"
    apprun.write_text('#!/bin/sh\nHERE="$(dirname "$(readlink -f "$0")")"\nexec "$HERE/usr/lib/argus/Argus" "$@"\n')
    apprun.chmod(0o755)
    out = DIST / "Argus-Linux-x86_64.AppImage"
    run(shutil.which("appimagetool") or "appimagetool", str(appdir), str(out), env={**os.environ, "ARCH": "x86_64"})
    return out


if __name__ == "__main__":
    pyinstaller()
    if sys.platform == "darwin":
        sign_mac(DIST / "Argus.app")
    if "--app-only" in sys.argv:
        sys.exit(0)
    made = {"darwin": mac, "win32": windows}.get(sys.platform, linux)()
    print(f"\nBuilt {made} ({made.stat().st_size / 1e6:.0f} MB)")
