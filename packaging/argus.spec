# PyInstaller recipe for the one-click desktop app. Build with:  python packaging/build.py
# macOS: dist/Argus.app (put in a .dmg)   Windows: dist/Argus/Argus.exe   Linux: dist/Argus/ (put in an AppImage)
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

ROOT = Path(SPECPATH).parent
ICON = {"darwin": "argus.icns", "win32": "argus.ico"}.get(sys.platform, "argus.png")

datas = [
    (str(ROOT / "argus" / "webapp" / "static"), "argus/webapp/static"),
    (str(ROOT / "sandbox"), "sandbox"),
    (str(ROOT / "argus.example.yaml"), "."),
]
hidden = []
# data files the libraries load at runtime: model lists, tokenizers, Word/PowerPoint templates, PDF fonts, the
# file-type model markitdown uses, certificates, and the voice-activity model on-device speech-to-text needs
for pkg in ("litellm", "tiktoken", "tokenizers", "ddgs", "trafilatura", "justext", "certifi", "mcp", "docx", "pptx",
            "openpyxl", "fpdf", "magika", "markitdown", "courlan", "htmldate", "dateparser", "tld",
            "playwright",  # playwright: its driver (Node + the Playwright server) that drives Chrome
            "faster_whisper"):  # requirements-voice.lock: without its assets every clip fails with NoSuchFile
    try:
        datas += collect_data_files(pkg)
    except Exception:
        pass
# python-docx and python-pptx find their templates as <package>/<subfolder>/../templates/x.xml. In the built app the
# subfolder's code lives in the archive, so the folder doesn't exist on disk and the OS can't resolve the "..":
# speaker notes, Word headers, footers, styles and comments then fail. Put a file in each subfolder so it exists.
import importlib.util as _ilu  # noqa: E402
for _sub in ("pptx.oxml", "pptx.shapes", "docx.parts"):
    _spec = _ilu.find_spec(_sub)
    if _spec and _spec.origin:
        datas.append((_spec.origin, _sub.replace(".", "/")))
# On-device speech-to-text (requirements-voice.lock): CTranslate2 runs the speech model, av (FFmpeg) decodes the clip.
# Each loads its shared libraries from where its wheel put them, so they must keep that place in the app. On Windows
# ctranslate2 loads every DLL in its own folder (ctranslate2.dll, the OpenMP runtime): collect them there. The others
# are found by PyInstaller's dependency analysis, which keeps their folders: macOS <package>/.dylibs, Linux
# ctranslate2.libs and av.libs. On Windows the av hook collects av.libs. packaging/smoke.py loads all of them.
binaries = collect_dynamic_libs("ctranslate2") if _ilu.find_spec("ctranslate2") else []
for pkg in ("argus", "litellm", "uvicorn", "keyring.backends", "tiktoken_ext", "ddgs", "mcp", "markitdown", "magika",
            "playwright", "webview", "websockets", "UserNotifications", "ApplicationServices", "Quartz"):
    try:
        hidden += collect_submodules(pkg)
    except Exception:
        pass

a = Analysis(
    [str(ROOT / "packaging" / "launch.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hidden,
    excludes=["tkinter", "pytest", "IPython", "PyInstaller"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [("X utf8_mode=1", None, "OPTION")],  # UTF-8 everywhere, also on Windows
    exclude_binaries=True,
    name="Argus",
    icon=str(ROOT / "packaging" / ICON),
    console=sys.platform == "win32",  # Windows: a small window shows the sign-in link; close it to stop Argus
    argv_emulation=False,
    target_arch=None,
)
coll = COLLECT(exe, a.binaries, a.datas, name="Argus")
if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name="Argus.app",
        icon=str(ROOT / "packaging" / "argus.icns"),
        bundle_identifier="dev.argus.desktop",
        info_plist={"CFBundleName": "Argus", "CFBundleDisplayName": "Argus",
                    "CFBundleShortVersionString": __import__("argus").__version__,
                    "CFBundleVersion": __import__("argus").__version__,
                    "NSHumanReadableCopyright": "Argus · open source (AGPL-3.0)",
                    "LSApplicationCategoryType": "public.app-category.productivity",
                    "NSHighResolutionCapable": True, "LSMinimumSystemVersion": "11.0",
                    "NSUserNotificationAlertStyle": "banner",
                    "NSMicrophoneUsageDescription": "Argus listens while the mic button is lit and, if you turn it on, for "
                                                    "“Hey Argus”. It turns what you say into text and stores no recordings.",
                    "NSAppleEventsUsageDescription": "Argus presses keys and chooses menu items in the apps you allow in "
                                                     "Settings → Desktop apps. Anything that sends, buys, deletes or "
                                                     "publishes asks you first.",
                    "NSDocumentsFolderUsageDescription": "Argus opens and saves the documents you ask it to work on.",
                    "NSDesktopFolderUsageDescription": "Argus opens and saves the files you ask it to work on.",
                    "NSDownloadsFolderUsageDescription": "Argus opens the downloads you ask it to work on."},
    )
