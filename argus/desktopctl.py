"""Desktop app control: Argus operates native apps the way BIP operates the browser.

Read an app's window as a numbered list of its controls (buttons, fields, menus, text), then click, type, press keys
or pick menu items, and take a screenshot of a window.

* **macOS:** the Accessibility API through System Events (JavaScript for Automation). macOS asks you once to allow
  Accessibility (and Screen Recording for screenshots) for the app Argus runs in.
* **Windows:** UI Automation through PowerShell (no extra install).
* **Linux:** listing windows, focusing, typing and keys through `wmctrl` and `xdotool` if installed; reading
  controls is not supported yet.

Safety, on top of the normal policy:
* **Off by default.** Turn it on in Settings → Desktop apps (or `desktop_apps.enabled: true`).
* **Blocked apps** can never be operated: terminals, system settings, password managers, keychains, script editors,
  Argus and Claude themselves; add your own. An optional allow-list limits control to the apps you name.
* Once you turned it on and macOS allows it, ordinary steps (click, type, key, menu, open) run without a question. Argus
  **asks you first** before anything that sends, buys, pays, deletes, submits, signs or publishes, before it replaces a
  file, and before it types code that reaches your files, other programs or the internet (`review`, `ask_to_type`).
  Set `ask_each_step` and it asks before every step.
* It never types into password fields, never types secrets, and team agents never operate apps unattended.
* What it reads from a window is untrusted (it can contain text from anywhere), like a web page.
"""

from __future__ import annotations

import difflib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from . import security, skills
from .skills import skill

ALWAYS_BLOCKED = {
    # terminals and shells
    "terminal", "iterm", "iterm2", "warp", "alacritty", "kitty", "hyper", "wezterm", "ghostty", "cmd", "powershell",
    "pwsh", "windowsterminal", "windows terminal", "conhost", "gnome-terminal", "konsole", "xterm", "tilix",
    # system settings, security and credentials
    "system settings", "system preferences", "keychain access", "passwords", "1password", "1password 7", "bitwarden",
    "lastpass", "dashlane", "keepassxc", "enpass", "proton pass", "securityagent", "systemsettings", "regedit",
    "registry editor", "taskmgr", "task manager", "mmc", "control panel", "gnome-control-center", "seahorse",
    # automation that could run anything
    "script editor", "automator", "shortcuts", "activity monitor",
    # ourselves
    "argus", "claude", "python", "python3",
}
CONSEQUENTIAL = re.compile(
    r"\b(send|submit|buy|purchase|pay|order|checkout|confirm|delete|remove|erase|empty|trash|to (?:the )?bin|transfer|sign|publish|"
    r"post|share|tweet|reply all|approve|accept|install|uninstall|format (?:disk|drive|volume)|overwrite|replace all|unsubscribe|"
    r"log ?out|sign ?out|quit|shut ?down|restart|don[’']t save|discard|revert)\b", re.I)
_OVERWRITES = re.compile(r"already exists|replace it|existing (?:file|item)|will be (?:replaced|overwritten)", re.I)
KEYS = {"return": 36, "enter": 76, "tab": 48, "space": 49, "delete": 51, "escape": 53, "esc": 53, "left": 123,
        "right": 124, "down": 125, "up": 126, "home": 115, "end": 119, "pageup": 116, "pagedown": 121,
        "forwarddelete": 117, "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96}
MODS = {"cmd": "command down", "command": "command down", "ctrl": "control down", "control": "control down",
        "alt": "option down", "option": "option down", "shift": "shift down"}
DANGEROUS_COMBOS = {"cmd+q", "cmd+w", "cmd+delete", "cmd+backspace", "ctrl+alt+delete", "alt+f4", "cmd+shift+delete",
                    "ctrl+w", "ctrl+q", "cmd+alt+esc", "alt+cmd+esc", "alt+cmd+escape", "cmd+alt+escape"}
# Closing a window or quitting: an app with something unsaved asks by itself, and its "Don't Save" is a button that asks you.
_CLOSES = {"cmd+w", "cmd+q", "ctrl+w", "ctrl+q", "alt+f4", "cmd+shift+w", "cmd+alt+w", "alt+cmd+w"}
# Apps where Return sends the message you wrote (so does a line break in typed text), mail apps with their send
# shortcuts, and browsers, where Return may submit a form or a comment. Names as they start.
CHAT_APPS = ("messages", "slack", "whatsapp", "telegram", "discord", "microsoft teams", "signal", "messenger", "wechat",
             "line", "viber", "skype", "zoom", "google chat", "beeper", "element", "mattermost", "webex", "facetime", "chatgpt")
MAIL_APPS = ("mail", "microsoft outlook", "spark", "mimestream", "airmail", "canary mail", "thunderbird", "superhuman",
             "proton mail", "missive", "front", "gmail")
BROWSERS = ("safari", "google chrome", "chrome", "chromium", "arc", "firefox", "microsoft edge", "brave browser", "opera",
            "vivaldi", "orion", "duckduckgo", "zen", "comet", "dia", "tor browser", "chatgpt atlas")
# Editors with a terminal inside, and launchers that run scripts: what is typed there can become a command.
CODE_APPS = ("visual studio code", "code", "vscodium", "cursor", "windsurf", "zed", "xcode", "intellij idea", "pycharm",
             "webstorm", "goland", "clion", "rider", "phpstorm", "rubymine", "android studio", "nova", "fleet", "rstudio",
             "matlab", "jupyterlab", "spyder", "raycast", "alfred", "shortcuts", "automator")
# Where code is only text. In every other app it may run: a console, a script or macro editor, a developer tool.
TEXT_APPS = ("textedit", "notes", "pages", "microsoft word", "keynote", "microsoft powerpoint", "obsidian", "notion", "bear", "stickies",
             "evernote", "microsoft onenote", "craft", "reminders", "calendar", "things", "todoist", "preview", "freeform", "ulysses",
             "scrivener", "logseq", "linear", "trello", "miro", "canva", "notepad", "wordpad")
CODE_WHY = "code in an app can do what you can do there; your yes covers this request"
COMMAND_WHY = "it can run as a command there, after reading outside content; your yes covers this request"
WEB_WHY = "into a web page, after reading outside content; your yes covers this page and this request"
ONE_YES = (CODE_WHY, COMMAND_WHY, WEB_WHY)  # asked about once for a request, not at every step
EACH_STEP = "you chose to be asked before each step (Settings → Desktop apps)"
SENDS_WHY = "a line break sends the message"
SEND_COMBOS = {"cmd+return", "cmd+enter", "ctrl+return", "ctrl+enter"}
MAIL_SEND_COMBOS = SEND_COMBOS | {"cmd+shift+d", "alt+s"}
_SEARCHY = re.compile(r"\b(search|find|filter|look up|address|url)\b", re.I)
MAX_ELEMENTS = 400
_TREES: dict[str, dict] = {}  # app (lowercase) -> {"at": t, "items": {id: element}}


class DesktopError(RuntimeError):
    pass


# --------------------------------------------------------------------------- settings and rules

def settings() -> dict:
    cfg = skills._cfg().get("desktop_apps") or {}
    saved = skills.store().get("desktop_settings", {}) or {}
    s = {"enabled": False, "allowed": [], "blocked": [], "fast_steps": True, "ask_each_step": False, "fast_apps": True,
         "fast_creative": True, "app_model": "", **{k: v for k, v in cfg.items() if k in ("enabled", "allowed", "blocked", "fast_apps", "app_model")}, **saved}
    s["allowed"] = [str(a).strip() for a in s.get("allowed") or [] if str(a).strip()]
    s["blocked"] = [str(a).strip() for a in s.get("blocked") or [] if str(a).strip()]
    return s


def save_settings(patch: dict) -> dict:
    cur = skills.store().get("desktop_settings", {}) or {}
    if "enabled" in patch:
        cur["enabled"] = bool(patch["enabled"])
    for k in ("fast_steps", "ask_each_step", "set_up", "fast_apps", "fast_creative"):
        if k in patch:
            cur[k] = bool(patch[k])
    if "app_model" in patch:  # "" automatic, "chat" the chat's own model, or a model's name (pilot.app_model)
        name = str(patch["app_model"] or "").strip()
        if len(name) > 120 or re.search(r"\s", name):
            raise ValueError("not a model name")
        cur["app_model"] = name
    for k in ("allowed", "blocked"):
        if k in patch:
            v = patch[k]
            items = v if isinstance(v, list) else re.split(r"[,\n]", str(v or ""))
            cur[k] = [str(x).strip()[:80] for x in items if str(x).strip()][:100]
    skills.store().put("desktop_settings", cur)
    if "screen" in patch or "pointer_speed" in patch:
        from . import screenctl

        screenctl.save_settings(patch)
    if "hotkey" in patch or "overlay" in patch:
        from . import overlay

        overlay.save_settings(patch)
    return settings()


def works_alone() -> bool:
    """Whether Argus works in your apps by itself: always once desktop apps are on, unless you switched "Ask before each
    step" on (Settings → Desktop apps). Steps that send, buy, pay, delete or publish, code that reaches outside its app, and
    typing after outside content still ask."""
    st = settings()
    return bool(st.get("enabled")) and not st.get("ask_each_step")


def _key(app: str) -> str:
    name = re.sub(r"\.(app|exe)$", "", (app or "").strip().lower())
    return name.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]


def blocked(app: str) -> str | None:
    """Why this app may not be operated, or None."""
    k = _key(app)
    if not k:
        return "no app given"
    st = settings()
    if k in ALWAYS_BLOCKED or any(k.startswith(b + " ") for b in ALWAYS_BLOCKED if len(b) > 4):
        return f"{app} is always blocked (terminals, settings, password managers and Argus itself can't be operated)"
    if k in {_key(b) for b in st["blocked"]}:
        return f"{app} is on your blocked list"
    if st["allowed"] and k not in {_key(a) for a in st["allowed"]}:
        return f"{app} isn't on your list of apps Argus may operate (Settings → Desktop apps)"
    return None


# Apps people ask Argus to work in, by name ("make a slide in Keynote"). Mentioning one gives a small local model the
# tools for working in apps (it only sees ~22 of Argus's tools), and makes a new deck, document or sheet open there.
WORK_APPS = ("Keynote", "Pages", "Numbers", "TextEdit", "Notes", "Preview", "Photos", "Freeform", "Finder", "iMovie",
             "GarageBand", "Final Cut Pro", "Logic Pro", "QuickTime Player", "Xcode", "Microsoft PowerPoint",
             "Microsoft Word", "Microsoft Excel", "Adobe Photoshop", "Adobe Illustrator", "Adobe Premiere Pro",
             "Adobe Lightroom", "Figma", "Sketch", "Blender", "DaVinci Resolve", "Pixelmator Pro", "Affinity Photo",
             "Affinity Designer", "Audacity", "Visual Studio Code", "Obsidian", "Notion", "Safari", "Google Chrome", "Arc",
             "Firefox", "Microsoft Edge", "Brave Browser", "Mail", "Microsoft Outlook", "Spark", "Messages", "Slack", "WhatsApp",
             "Telegram", "Discord", "Microsoft Teams", "Calendar", "Reminders", "Contacts", "Music", "Spotify", "Podcasts", "TV",
             "Books", "Maps", "Calculator", "Dictionary", "Stickies", "Voice Memos", "Weather", "Stocks", "Clock", "zoom.us", "VLC",
             "Canva", "Miro", "Trello", "Todoist", "Things", "Bear", "Evernote", "Microsoft OneNote", "Linear", "Craft", "HandBrake")
_APP_ALIASES = {"microsoft powerpoint": ("powerpoint",), "microsoft word": ("word",), "microsoft excel": ("excel",),
                "adobe photoshop": ("photoshop",), "adobe illustrator": ("illustrator",),
                "adobe premiere pro": ("premiere pro", "premiere"), "adobe lightroom": ("lightroom",),
                "visual studio code": ("vs code", "vscode"), "quicktime player": ("quicktime",),
                "final cut pro": ("final cut",), "davinci resolve": ("davinci",), "google chrome": ("chrome",),
                "microsoft edge": ("edge",), "microsoft outlook": ("outlook",), "microsoft teams": ("teams",),
                "microsoft onenote": ("onenote",), "zoom.us": ("zoom",), "brave browser": ("brave",)}
# Names that are also everyday words ("my keynote talk", "take notes", "a word count") count only after "in", "open",
# "using"... or before "app": "in Keynote", "open Pages", "the Numbers app".
_EVERYDAY = {"keynote", "pages", "numbers", "notes", "preview", "photos", "freeform", "finder", "word", "excel",
             "powerpoint", "sketch", "notion", "premiere", "logic pro", "blender", "obsidian"}
# Names for something you have rather than an app ("what's on my calendar", "check my mail"): only "in Calendar",
# "open Mail" or "the Music app" mean the app. The rest stays with Argus' own calendar, inbox and web tools.
_YOURS = {"safari", "arc", "edge", "brave", "mail", "outlook", "spark", "messages", "calendar", "reminders", "contacts", "music",
          "podcasts", "tv", "books", "maps", "calculator", "dictionary", "stickies", "voice memos", "weather", "stocks", "clock",
          "zoom", "teams", "things", "bear", "linear", "craft", "line", "canva", "slack", "discord", "trello"}
# App names that are everyday words as well: they count only with their capital letter ("in News") or before "app".
_WORDS = {"news", "home", "tips", "phone", "journal", "image capture", "siri", "chess", "mirror", "photo booth", "font book", "dashboard",
          "launchpad", "time machine", "games", "magnifier", "digital color meter", "screenshot", "console", "steam", "signal", "things", "line",
          "drafts", "flow", "focus", "sessions", "arcade", "wallet", "health", "fitness", "files", "find my", "shortcuts", "automator",
          "grapher", "front", "spark", "unity", "zoom", "loom", "notion", "sketch", "bear", "craft", "linear", "cursor", "windows app",
          "apps", "developer", "mission control", "screen sharing", "system information", "antigravity"}
_INSTALLED: dict = {"at": 0.0, "names": [], "own": [], "open_at": 0.0, "open": []}


def installed_apps() -> list[str]:
    """The apps on this Mac: the .app bundles in the usual folders, re-read every few minutes, and those that are open now, wherever
    they are. Elsewhere: []."""
    return sorted({*_in_folders(), *_open_now()})


def own_apps() -> list[str]:
    """The apps that were added to this Mac, at most 40: names you may mention that a speech model has never heard. Elsewhere: []."""
    _in_folders()
    return _INSTALLED["own"][:40]


def _open_now() -> list[str]:
    if sys.platform != "darwin":
        return []
    if time.time() - _INSTALLED["open_at"] > 5:
        try:
            _INSTALLED["open"] = [str(a["name"]) for a in backend().call("list").get("apps", [])]
        except Exception:  # noqa: BLE001 - then only those in the folders
            _INSTALLED["open"] = []
        _INSTALLED["open_at"] = time.time()
    return _INSTALLED["open"]


def _in_folders() -> list[str]:
    if time.time() - _INSTALLED["at"] < 300:
        return _INSTALLED["names"]
    names: list[str] = []
    own: list[str] = []
    if sys.platform == "darwin":
        for d in (str(Path.home() / "Applications"), "/Applications", "/Applications/Utilities", "/System/Applications",
                  "/System/Applications/Utilities"):
            try:
                names += [n[:-4] for n in os.listdir(d) if n.endswith(".app")]
            except OSError:
                pass
            if d == "/Applications":
                own = sorted(set(names), key=str.lower)
        names.append("Finder")  # it lives with the system's own parts, not in Applications
    _INSTALLED.update(at=time.time(), names=sorted(set(names)), own=own)
    return _INSTALLED["names"]


def as_written(text: str) -> str:
    """Speech becomes "text edit", "photo shop" or "git hub desktop": the names of apps in one's own spelling again. "In Oinkscape"
    and "in Inkscpae" are Inkscape, too."""
    names = {re.sub(r"[\W_]+", "", _key(n)): n for n in [*(a for al in _APP_ALIASES.values() for a in al), *WORK_APPS, *installed_apps()]}
    words, out, i = str(text or "").split(" "), [], 0
    while i < len(words):
        for n in (4, 3, 2):
            part = words[i:i + n]
            m = re.fullmatch(r"(.*?)([.,!?;:'’\"”)]*)", " ".join(part)) if len(part) == n else None
            name = names.get(re.sub(r"[\W_]+", "", m.group(1).lower())) if m and re.fullmatch(r"[\w' -]+", m.group(1)) else None
            # "in design" is hardly ever InDesign
            if name and part[0].lower() not in _LITTLE and _key(name) != m.group(1).lower():
                out.append(name + m.group(2))
                i += n
                break
        else:
            out.append(words[i])
            i += 1
    for i, w in enumerate(out):
        at = i + 1 + (out[i + 1:i + 2] in (["the"], ["my"]))
        for n in (2, 1) if w.lower() in _LEADS else ():  # "in oinkscape", "start super colider"
            m = re.fullmatch(r"([\w' -]{5,}?)([.,!?;:'’\"”)]*)", " ".join(out[at:at + n]))
            name = _nearly(re.sub(r"[\W_]+", "", m.group(1).lower())) if m else ""
            if name:
                out[at:at + n] = [name + m.group(2)]
                break
    return " ".join(out)


def _nearly(said: str) -> str:
    """The installed app whose name was only just missed, or "". Never one that's also an everyday word, nor for its plural."""
    best = (0.84, "")
    for name in installed_apps():
        k = re.sub(r"[\W_]+", "", _key(name))
        if k == said:
            return ""
        if len(k) >= 6 and abs(len(k) - len(said)) < 2 and said != k + "s" and _key(name) not in _EVERYDAY | _YOURS | _WORDS:
            best = max(best, (difflib.SequenceMatcher(None, k, said).ratio(), name))
    return best[1]


_LEADS = {"in", "into", "inside", "using", "via", "with", "open", "launch", "start"}
_LITTLE = {"a", "an", "the", "in", "on", "at", "to", "of", "for", "my", "your", "with", "and", "or", "is", "it", "i"}


def named_apps(text: str) -> list[str]:
    """The apps a message asks Argus to work in: "make a single page ppt in keynote" -> ["Keynote"]. Any app that's installed
    counts, common ones (WORK_APPS) also when they're named in passing; never blocked ones. In the order they're named, with
    those something is taken from last: "copy the table from Safari into Numbers" -> ["Numbers", "Safari"]."""
    text = as_written(text)
    low = " ".join(text.lower().split())
    if not low:
        return []
    have = {_key(n): n for n in installed_apps()}
    st = settings()
    names = [have.get(_key(a)) or next((n for k, n in have.items() if k.startswith(_key(a))), a) for a in WORK_APPS if not have or _key(a) in have
             or any(k.startswith(_key(a)) for k in have)]  # "Adobe Photoshop 2026"
    names += [have.get(k, k) for k in have for a in WORK_APPS if k.startswith(_key(a)) and k != _key(a)]
    names += [str(a) for a in st.get("allowed") or []]
    names += [n for n in have.values() if n not in names]  # and any other app that's installed, named plainly
    known = {_key(a) for a in WORK_APPS} | {_key(str(a)) for a in st.get("allowed") or []}
    found = []

    def named(m, name):
        found.append((bool(re.match("from\\b", m.group(0), re.I) or re.search(r"\bfrom (?:the |my |an? )?$", low[:m.start()])), m.start(), name))

    for name in dict.fromkeys(names):
        k = _key(name)
        if not k or blocked(name):
            continue
        base = next((_key(a) for a in WORK_APPS if k.startswith(_key(a))), k)
        for alias in dict.fromkeys((k, base, *_APP_ALIASES.get(base, ()))):
            a = re.escape(alias)
            if base not in known:  # "in Krita", "open Sound Lab", "the News app", but not "in the news" or "from home"
                said = re.escape(name) if name.lower() in _WORDS or len(name) < 4 else f"(?i:{re.escape(name)})"
                m = re.search(rf"\b(?i:in|into|inside|using|via|open|opens|opening|launch|start|with|switch to)\s+(?:(?i:the|my)\s+)?{said}(?![\w'’])|"
                              rf"(?<!\w)(?i:{re.escape(name)})\s+(?i:app|application|window)\b", " ".join(str(text).split()))
                if m:
                    named(m, name)
                break
            if alias in _YOURS or base in _YOURS:
                pat = (rf"\b(?:in|into|inside|using|via|open|opens|opening|launch|start|from|switch to)\s+{a}\b(?!['’])|"
                       rf"\b{a}\s+(?:app|application|window)\b")
            elif alias in _EVERYDAY or base in _EVERYDAY:
                pat = (rf"\b(?:in|into|inside|on|with|using|via|through|open|opens|opening|launch|start|from)\s+"
                       rf"(?:the\s+|my\s+|a\s+new\s+)?{a}\b|\b{a}\s+(?:app|application|window)\b")
                if base in ("keynote", "pages", "numbers"):  # "the Keynote deck" (but "a Word document" is any .docx)
                    pat += rf"|\b{a}\s+(?:deck|slides?|presentation|document|doc|spreadsheet|file)s?\b"
            else:
                pat = rf"(?<![\w.]){a}(?![\w])"
            m = re.search(pat, low)
            if m:
                named(m, name)
                break
    return [name for *_, name in sorted(found, key=lambda f: f[:2])]


def menu_risky(parts: list[str]) -> bool:
    """Whether a menu path sends, buys, deletes or publishes. The menu's own name isn't the command (Format > Bold
    is formatting), its items are: Edit > Delete, Message > Send, File > Share > Mail."""
    said = " > ".join(parts[1:] or parts)
    if re.match(r"quit\b", said, re.I) and works_alone():  # as with cmd+q (_CLOSES)
        said = said[4:]
    return bool(CONSEQUENTIAL.search(said))


def menu_why(app: str, parts: list[str]) -> str | None:
    """Whether choosing this menu item needs your OK: None if not, else why ("" when its name says it: Edit > Delete). In any
    language an item with a delete shortcut next to it deletes."""
    if menu_risky(parts):
        return ""
    want = [_norm_item(p) for p in parts]
    keys = next((_combo(i["keys"]) for i in menu_items(app) if i.get("keys") and [_norm_item(p) for p in i["path"]] == want), "")
    if keys.rpartition("+")[2] in ("delete", "backspace") and "cmd" in keys:
        return "it can close or delete things"
    return finder_opens(app, " > ".join(parts)) or None


def _norm_item(s: str) -> str:
    return " ".join(str(s).replace("…", "").replace("...", "").lower().split())


def is_one_of(app: str, names: tuple) -> bool:
    """Whether an app is one of these ("Google Chrome Canary" is Google Chrome)."""
    k = _key(app)
    return any(k == n or k.startswith((n + " ", n + ".")) for n in names)


def keyboard(app: str) -> dict:
    """Where the app's keyboard is, only by looking: {"role", "subrole", "name", "web": inside a web page, "return": the
    label of the button Return presses}. {} when it can't be told (not a Mac, or the app doesn't say)."""
    try:
        out = backend().call("keyboard", app=app)
    except Exception:  # noqa: BLE001 - not knowing is an answer: the caller then takes the careful way
        return {}
    return out if isinstance(out, dict) and "web" in out else {}


def pulse(app: str) -> list | None:
    """Quick facts that change when the app reacts to a step (macax.pulse), or None when they can't be had here."""
    try:
        return backend().call("pulse", app=app).get("pulse")
    except Exception:  # noqa: BLE001
        return None


def ready_to_type(now: list) -> bool:
    """Whether a pulse shows something to type into with the cursor in it."""
    ax = _macax()
    return bool(ax and ax.ready_to_type(now))


def locked() -> bool:
    """Whether the screen is locked: then no app shows a window, and nothing can be clicked or typed."""
    ax = _macax() if sys.platform == "darwin" else None
    return bool(ax and ax.screen_locked())


def window_count(app: str) -> int | None:
    """How many windows the app has, without bringing it forward to find out. None when it can't be told."""
    try:
        return int(backend().call("windows", app=app)["windows"])
    except Exception:  # noqa: BLE001
        return None


def cramped(app: str) -> bool:
    """Whether the app's window is much smaller than the screen has room for. False when it can't be told."""
    ax = _macax()
    try:
        return bool(ax and ax.cramped(app))
    except Exception:  # noqa: BLE001
        return False


def enlarge(app: str) -> str:
    """Make the app's window as large as the screen has room for, and say so."""
    _need(app)
    ax = _macax()
    if ax is None:
        raise DesktopError("Argus can't change the size of windows here: use the app's own menu or its maximize button")
    try:
        return ax.enlarge(app)
    except ax.AXFail as e:
        raise DesktopError(str(e)) from None


def no_window(app: str) -> str:
    """The app seems to have no window: waits for one that is still starting. "" once there is one, otherwise why not."""
    ax = _macax()
    if ax is None:
        return f"{app} is open but has no window. Make one with its menus, or open a file in it."
    try:
        return ax.no_window(app)
    except ax.AXFail as e:
        raise DesktopError(str(e)) from None


def may_use_apps() -> bool:
    """Whether macOS lets Argus read and use other apps' windows. True where nobody has to allow that."""
    ax = _macax()
    return ax is None or sys.platform != "darwin" or ax.trusted()


_SEES = {"at": 0.0, "ok": False}


def may_see_apps() -> bool:
    """Whether macOS lets Argus take a picture of another app's window. True where nobody has to allow that. A program that was
    running when you allowed it hears "no" until it starts again, but the programs it starts hear "yes", and one of those
    takes the pictures: so when this one hears "no", ask through another."""
    if sys.platform != "darwin" or _SEES["ok"] or _macax() is None:
        return True
    if mac_permissions().get("screen") is not False:
        return True
    if time.time() - _SEES["at"] > 2 and may_prompt():
        try:
            r = subprocess.run(["/usr/bin/osascript", "-l", "JavaScript", "-e",
                                "ObjC.import('CoreGraphics'); ObjC.bindFunction('CGPreflightScreenCaptureAccess', ['bool', []]); "
                                "$.CGPreflightScreenCaptureAccess()"], capture_output=True, text=True, timeout=10)
            _SEES["ok"] = r.stdout.strip() in ("true", "1")
        except (OSError, subprocess.SubprocessError):
            pass
        _SEES["at"] = time.time()
    return _SEES["ok"]


def asked() -> None:
    """You asked for something just now. What you typed or clicked before was the asking, so an app you want to see working may
    come forward."""
    ax = _macax()
    if ax is not None and hasattr(ax, "ASKED"):
        ax.ASKED["at"] = time.time()


def at_line_start(app: str) -> bool:
    """Whether the cursor is at the start of a line, so text meant for a new line needs no line break of its own."""
    try:
        return backend().call("before", app=app).get("before") in ("", "\n", "\r")
    except Exception:  # noqa: BLE001
        return False


def value(app: str, element) -> str:
    """The whole text of a control (a reading keeps only its beginning). "" when it can't be had."""
    try:
        return str(backend().call("value", app=app, element=str(element)).get("value") or "")
    except Exception:  # noqa: BLE001
        return ""


def document_text(app: str, path: str) -> str:
    """The text in the window that shows this document, as the app has it now. "" when it can't be read."""
    ax = _macax() if sys.platform == "darwin" else None
    try:
        n = ax.window_of(app, path) if ax else None
        if n is None:
            return ""
        t = read(app, window=n, depth=12)
    except Exception:  # noqa: BLE001 - then the model is told to look for itself
        return ""
    long = [value(app, i["id"]) for i in t["items"] if i.get("role") == "AXTextArea"]
    said = [str(i.get("value") or i.get("name") or "") for i in t["items"] if i.get("role") in ("AXStaticText", "AXTextField", "AXCell")]
    return "\n".join(x for x in (long if any(long) else said) if x.strip())


_MENUS: dict[str, tuple[float, list[dict]]] = {}  # app -> (when read, its menu items)


def menu_items(app: str) -> list[dict]:
    """The app's menus with their shortcuts, read from the app: [{"path": ["File", "Save"], "keys": "cmd+s", "sub": False}].
    [] when it has none that can be read (not a Mac)."""
    k = _key(app)
    at, items = _MENUS.get(k, (0.0, []))
    if time.time() - at > 900:
        try:
            items = backend().call("menus", app=app).get("menus") or []
        except Exception:  # noqa: BLE001 - it works without, just knowing less
            items = []
        _MENUS[k] = (time.time(), items)
    return items


def runs(path: str) -> bool:
    """Whether opening this file starts a program or a script instead of showing a document."""
    f = Path(path)
    return f.suffix.lower() in _RUNNABLE or (f.is_file() and f.suffix == "" and os.access(f, os.X_OK))


def finder_opens(app: str, how: str, element: str = "") -> str:
    """Why opening something in Finder needs your OK: it's a program, or it can't be told what it is. "" for documents and
    folders, for other apps, and for keys and menu items that open nothing. how: "cmd+o" or a menu item like "File > Open" for
    what is selected, "double" for the control with this [id]."""
    if _key(app) != "finder" or not re.fullmatch(r"double|(?:(?:cmd|alt|ctrl|shift)\+)+(?:o|down)|File > Open(?: With| in New Tab| and Close Window)?\b.*", how, re.I):
        return ""
    ax = _macax()
    files = ([ax.file_at(app, element)] if element else ax.selected_files(app)) if ax else None
    if files is None:
        return "it opens what is selected in Finder, which could be a program"
    program = next((f for f in files if runs(f)), "")
    return f"it starts a program: {os.path.basename(program)[:40]}" if program else ""


def key_risk(app: str, keys: str) -> str:
    """Why this key needs your OK ("" if it doesn't): it closes or deletes, sends what was written, or presses a button
    like Delete. What a shortcut does is looked up in the app's own menus, so it holds for apps nobody listed."""
    combo = _combo(keys)
    mods, _, key = combo.rpartition("+")
    if combo in _CLOSES and works_alone():
        return ""
    if combo in DANGEROUS_COMBOS or (key in ("delete", "backspace", "w", "q") and "cmd" in mods.split("+")):
        return "it can close or delete things"
    if finder_opens(app, combo):
        return finder_opens(app, combo)
    if mods:
        does = next((i["path"] for i in menu_items(app) if i.get("keys") and _combo(i["keys"]) == combo), None)
        if does and menu_risky(does):
            return f"it is {' > '.join(does)[:60]}"
    if combo in MAIL_SEND_COMBOS and is_one_of(app, MAIL_APPS):
        return "it sends the message"
    if combo in SEND_COMBOS and is_one_of(app, CHAT_APPS + BROWSERS):
        return "it sends what's written there"
    if combo not in ("return", "enter", "space"):
        return ""
    kb = keyboard(app)
    presses = kb.get("return") if combo != "space" else ""
    if kb.get("role") in ("AXButton", "AXMenuItem", "AXLink"):
        presses = kb.get("name") or presses
    if presses and CONSEQUENTIAL.search(presses):
        return f"it presses \"{presses[:60]}\""
    if combo == "space":
        return ""
    if is_one_of(app, CHAT_APPS):
        return "it sends the message"
    if is_one_of(app, BROWSERS) and kb.get("web") is not False and kb.get("role") not in ("AXButton", "AXLink") \
            and kb.get("subrole") != "AXSearchField" and not _SEARCHY.search(kb.get("name") or ""):
        return "it may submit or send what's written there"
    return ""


_CODE = re.compile(
    r"^\s*(?:import\s+[\w.]+|from\s+[\w.]+\s+import\b|(?:async\s+)?def\s+\w+\s*\(|class\s+\w+.*[:{]\s*$|(?:for|while|if|with|elif|else|try)\b.*:\s*$|"
    r"import\s*[{*\"'].*\bfrom\b|function\b.*[({]|(?:var|let|const|local|dim)\s+\w+\s*(?:=|as\b)|(?:public\s+|private\s+)?sub\s+\w+\s*\(|#!|#include\b|"
    r"tell\s+app|do\s+shell\s+script|set\s+\w+\s+to\s|set\s+\w+\s*=\s*\w+[.(]|sudo\s|[!%]?(?:pip3?|npm|brew)\s+install|new\s+function\s*\(|document\.\w+\s*;?\s*$)"
    r"|^\s*[A-Za-z_][\w.\[\]\"']*\s*[-+*/]?=(?!=)\s*\S+.*[()\[\]{}]"  # x = something(...)
    r"|[A-Za-z_]\w*(?:\.\w+)+\s*\(|^\s*[A-Za-z_]\w*\((?:[^()]|\([^()]*\))*\)\s*;?\s*$|\)\.\w+\(|__\w+__|\);\s*$|^\s*(?-i:(?:rm|mv|cp|curl|wget|chmod|ssh|git)\s+\S|kill\s+[-\d$%])", re.M | re.I)
# What code uses to reach outside the app it runs in, in the languages apps are scripted with: what it brings in, what it calls, and the
# paths and addresses it names. It tells you what you say yes to; it can't stop code that hides what it does, so after outside content all code asks.
_REACHES = re.compile("|".join((
    r"\b(?:import|from|require|using|library|include)\b[^\n;#]{0,80}?(?<![\w.])(?:os|subprocess|shutil|socket|pathlib|glob|io|tempfile|urllib\d?|requests|"
    r"httpx?|aiohttp|ftplib|smtplib|imaplib|telnetlib|paramiko|ssl|multiprocessing|ctypes|cffi|importlib|runpy|pty|webbrowser|builtins|pickle|marshal|"
    r"shelve|sqlite3|zipfile|tarfile|winreg|fs|net|dns|https|child_process|vm|System\.(?:IO|Net|Diagnostics))(?!\w)",
    r"(?<![\w])_?os\.(?!time\b|clock\b|date\b)\w+", r"\b(?:subprocess|shutil|pathlib|importlib|ctypes|builtins|webbrowser|child_process|urllib)\.\w+",
    r"\bsys\.(?:modules|path|executable|meta_path)\b", r"\bsocket\.(?:socket|create\w+|get\w+)", r"\bio\.(?:open|popen|lines|FileIO)\b",
    r"(?<![\w.])(?:eval|exec|execfile|open|file|folder|system|popen|fetch|evalfile|loadfile|dofile|loadstring|fopen|rmtree|unlink|shell|input)\s*\((?!\s*self\b)",
    r"\.(?:open|load|save|export|import|download|upload|file|urlopen|urlretrieve|system|popen|evalfile|callsystem|rmtree|(?:read|write)_(?:text|bytes))\w*\s*\(",
    r"\b(?:save|export|import)_?(?:as|file|copy|document|scene|mesh|anim|curve|image|project|mainfile|user)\w*", r"\b\w+_(?:export|import)\s*\(",
    r"\b(?:read|write|append|delete|remove|rename|move|copy|create|make)_?(?:file|dir|folder|directory|stream)\w*\s*\(",
    r"\b(?:filepath|file_path|filename|write_still|fileaccess|diraccess|imread|imsave|imwrite|savefig)\b",
    r"\bnew\s+function\s*\(|\bdocument\.cookie\b|\b(?:xmlhttp\w*|websocket|sendbeacon|httpclient|webclient|\w*webrequest)\b|\bprocess\.(?:start|env|exit)\b",
    r"\bdo\s+shell\b|\btell\s+app\w*|\b(?:createobject|getobject|filesystemobject|doscommand|hiddendoscommand|shelllaunch|osascript|powershell|getenv)\b|\bcmd\.exe\b",
    r"\b(?:externalobject|activexobject|bridgetalk|loadlibrary\w*|dlopen)\b",
    r"\benviron\s*[\[(]", r"\b(?:addon|extension|plugin|package)s?_?(?:install|enable|remove|disable)\w*\s*\(",
    r"(?m:^)[ \t]*[!%$]?[ \t]*(?-i:(?:sudo|curl|wget|ssh|scp|sftp|rsync|nc|rm|mv|cp|dd|chmod|chown|killall|git|brew|npm|npx|pip3?|python3?|bash|zsh|sh|"
    r"launchctl|crontab|diskutil)[ \t]+(?=[-\w~/.\"'$])|kill[ \t]+(?=[-\d$%])|(?:defaults|security)[ \t]+(?=[a-z]+[- ]))", r"\|\s*(?:sudo|bash|zsh|sh)\b",
    r"[\"'`]\s*(?:(?:https?|ftp|file|smb|wss?)://|~/|/(?:users|home|tmp|private|var|etc|opt|usr|applications|library|system|volumes|bin|dev|mnt|root)\b|"
    r"//\w|\.\.?/|[a-z]:\\)",
    r"__(?!(?:name|main|init|post_init|repr|str|len|iter|next|call|eq|hash|enter|exit|version|author|doc|slots|annotations|add|sub|mul|truediv|neg|lt|gt|"
    r"le|ge|getitem|setitem|contains)__)\w+__")), re.I)
# … and what closes or empties what is open there, saved or not, or deletes a whole project or document of the app.
_RESETS = re.compile(r"\b(?:quit\w*|exit|revert\w*|read_(?:homefile|factory\w*)|close_?(?:all|project|document|database)\w*|"
                     r"(?:delete|remove|purge)_?(?:project|document|database|timeline|sequence|preset)\w*|set_?current_?database)\s*\(|"
                     r"[\"']quit[\"']|\bwithout\s+saving\b|\bsaving\s+no\b|\bdonotsavechanges\b|\bdisplayalerts\s*=\s*false", re.I)


def runs_there(app: str, text: str) -> str:
    """Why typing this needs your OK because it's code and this app may run it: "" for ordinary text, and in apps where code
    is only text. Code that reaches outside the app (files, programs, the network) is named, and asked about each time."""
    if is_one_of(app, TEXT_APPS + CHAT_APPS + MAIL_APPS):
        return ""
    cells = [c.strip() for c in re.split(r"[\t\n]", text)]  # one cell of a sheet, or several
    formulas = [c for c in cells if c.startswith("=")]
    if formulas:
        from .documents import DANGEROUS_FORMULA

        if any(DANGEROUS_FORMULA.search(c) for c in formulas):
            return f"this formula can reach outside {app}"
        text = "\n".join(c for c in cells if not c.startswith("="))
    return code_does(text) or CODE_WHY if _CODE.search(text) else ""


CODE_FAR = "this code can reach your files, other programs or the internet"
CODE_ENDS = "this code closes or empties what is open there"


def code_does(code: str) -> str:
    """What you should know before this runs in an app: that it reaches outside it, or closes or empties what is open there. "" when neither."""
    if reaches(code):
        return f"{CODE_FAR}: {', '.join(reaches(code)[:4])}"
    m = _RESETS.search(code)
    return f"{CODE_ENDS}: {' '.join(m.group(0).split()).strip(' ()\"' + chr(39))}" if m else ""


def is_code(text: str) -> bool:
    return bool(_CODE.search(text))


def code_risk(app: str, text: str) -> str:
    """Why running this in the app always needs your OK. Code that stays inside its app is part of the work, unless you want to be asked
    before each step."""
    why = runs_there(app, text)
    return "" if why == CODE_WHY and works_alone() else why


def ask_to_type(app: str, text: str, why: str) -> str:
    """What you're asked before this is typed into an app. Code is shown with the question, so that only says what it can do."""
    for what in (CODE_FAR, CODE_ENDS):
        if why.startswith(what):
            return f"run code in {app} that {what.removeprefix('this code ')} ({why.removeprefix(what).lstrip(': ')})"
    if why == CODE_WHY:
        return f"run this code in {app} ({why})"
    said = " ".join(text.split())
    return f"type \"{said[:40]}{'…' if len(said) > 40 else ''}\" in {app}" + (f" ({why})" if why else "")


def reaches(code: str) -> list[str]:
    """What in this code reaches outside the app it runs in: files, other programs, the network."""
    said = (" ".join(m.group(0).split()).strip(" (\"'`.|!%$")[-60:] for m in _REACHES.finditer(code))
    return list(dict.fromkeys(re.split(r"[^\w.]+", s)[-1] if re.match(r"(?i)(?:import|from|require|using|library|include)\b", s) else s for s in said if s))


def outside(app: str, path: str = "") -> bool:
    """Whether the app's window shows what others wrote: a web page, mail, a chat, a document that was downloaded or sent to you. An
    ordinary window shows your own work. `path`: this document of the app, whichever window is in front. Where it can't be told, it counts."""
    if is_one_of(app, BROWSERS + MAIL_APPS + CHAT_APPS):
        return True
    ax = _macax()
    if ax is None or not hasattr(ax, "page"):
        return True
    try:
        if path:
            return ax.from_elsewhere(path)
        address = ax.page(app)
        return address is not None and not _OWN_PAGE.match(address) or ax.came_from_elsewhere(app)
    except Exception:  # noqa: BLE001 - it closed, or doesn't say
        return True


_OWN_PAGE = re.compile(r"(?i)https?://(?:localhost|127\.0\.0\.1|\[::1\]|[\w.-]+\.(?:localhost|test))(?:[:/]|$)|(?!https?:|about:|data:|blob:|applewebdata:|ftp:)[a-z][\w+.-]*:")


def place(app: str) -> str:
    """Where a window's content is from: the app, and in a browser the site too."""
    ax, site = _macax(), ""
    if ax is not None and hasattr(ax, "page"):
        try:
            site = urlsplit(ax.page(app, quick=not is_one_of(app, BROWSERS)) or "").hostname or ""
        except Exception:  # noqa: BLE001 - then the app alone has to do
            pass
    return f"{_key(app)} {site}".strip()


_FULL_PATH = re.compile(r"(?:~?/|[A-Za-z]:\\)[^\n\t]{1,900}")
_OPEN_PLACES = ("/Volumes/", "/tmp/", "/private/tmp/", "/private/var/folders/", "/Users/Shared/", "/mnt/", "/media/", "/home/", "/run/media/")
_CLOUD = ("Mobile Documents", "CloudStorage")  # iCloud Drive and the others keep your files in ~/Library


def place_risk(app: str, text: str) -> str:
    """Why this path in a Save or Open dialog needs your OK: "" for an ordinary folder. Programs read their settings, keys and
    start-up files from hidden folders and the system's own."""
    said = text.strip()
    path, hidden = _FULL_PATH.fullmatch(said), re.fullmatch(r"\.[^\s/]{1,80}", said)
    if not path and not hidden:
        return ""
    ax, dialog = _macax(), None  # None: it can't be told
    try:
        dialog = ax.file_dialog(app) is not None if ax else None
    except ax.AXFail:
        pass
    if dialog is False or hidden and not dialog:
        return ""  # only words in a document
    if hidden:
        return f"{said} would be a hidden file: programs keep their settings and start-up files in those"
    home, place = os.path.realpath(Path.home()), os.path.realpath(os.path.expanduser(said))
    inside = Path(os.path.relpath(place, home)).parts if place.startswith(home + os.sep) else ()
    if inside:
        odd = inside[0] == "AppData" or inside[0] == "Library" and inside[1:2] not in [(c,) for c in _CLOUD]
    elif sys.platform == "win32":
        odd = re.match(r"(?i)c:\\(windows|program files|programdata)", place) is not None
    else:
        odd = not place.startswith(_OPEN_PLACES)
    if odd or any(p.startswith(".") for p in inside or Path(place).parts):
        return f"{said[:80]} is where programs keep their settings, keys and start-up files"
    return ""


def typing_risk(app: str, text: str, tainted: bool) -> str:
    """Why typing this needs your OK: a line break sends the message, or, after reading outside content, the text goes
    into a web page. Typing in other apps stays on this computer until something is sent, and sending asks."""
    if place_risk(app, text):
        return place_risk(app, text)
    if "\n" in text and is_one_of(app, CHAT_APPS):
        return SENDS_WHY
    why = runs_there(app, text) if tainted else code_risk(app, text)
    if why:
        return why
    if tainted and is_one_of(app, CODE_APPS):
        return COMMAND_WHY
    if tainted and is_one_of(app, BROWSERS) and keyboard(app).get("web") is not False:
        return WEB_WHY
    return ""


def seen_control(app: str, element) -> dict | None:
    """The control that had this [id] when the app's window was last read in this process, or None."""
    return _TREES.get(_key(app), {}).get("items", {}).get(str(element))


def wake(apps: list[str]) -> None:
    """Tell browsers, and apps built like one, that Argus is about to read them: they take a moment to describe a page.
    Doesn't wait for it."""
    ax = _macax()
    if ax is None:
        return

    def ask() -> None:
        for app in apps:
            try:
                if app and not blocked(app):
                    ax.wake(app)
            except Exception:  # noqa: BLE001 - only gets things ready
                continue

    threading.Thread(target=ask, daemon=True).start()


def label_of(app: str, element) -> str:
    """What is written on a control: its name, or for a text, a row or a box without a name the words in it."""
    items = _TREES.get(_key(app), {}).get("items", {})
    el = items.get(str(element)) or {}
    own = " ".join(dict.fromkeys(str(el.get(k) or "").strip() for k in ("name", "description"))).strip()
    if own or str(el.get("role") or "") in ("AXTextField", "AXTextArea", "AXComboBox", "AXSearchField", "AXCheckBox", "AXSlider"):
        return own  # what is typed in a field isn't what it's called
    inside = [el, *(i for k, i in items.items() if k.startswith(f"{element}."))][:12]
    words = [" ".join(str(i.get("name") or i.get("value") or "").split()) for i in inside if i.get("role") != "AXImage"]
    return " ".join(dict.fromkeys(w for w in words if w))[:200]


def press_label(app: str, element) -> str:
    """What a press is judged by. A long text without a name is content, like a message in a list, and pressing it only
    selects it; a short one can be a button that a page or an app drew itself."""
    el = seen_control(app, element) or {}
    said = label_of(app, element)
    return said if el.get("name") or el.get("description") or len(said) <= 40 else ""


def press_risk(app: str, label: str) -> bool:
    """Whether pressing this needs your OK. "Replace" does when the window says a file is already there, not in Find."""
    if CONSEQUENTIAL.search(label):
        return True
    return bool(re.match(r"\s*(replace|overwrite)\b", label, re.I)) and any(
        _OVERWRITES.search(str(i.get("value") or "") + " " + str(i.get("name") or ""))
        for i in _TREES.get(_key(app), {}).get("items", {}).values())


def unread(app: str, element) -> str:
    """Why a step on an unknown [id] doesn't run: nobody can tell whether it says "Send"."""
    return (f"look at {app} first (desktop_look), then use an [id] from there: [{str(element)[:20]}] isn't a control "
            "in the last reading of its window")


def review(tool: str, args_json: str, tainted: bool) -> tuple[str, str] | None:
    """Extra rules for desktop actions: ("deny"|"ask", why) or None. Called by security.decide; never touches an app."""
    try:
        args = json.loads(args_json or "{}")
    except json.JSONDecodeError:
        return None
    if not isinstance(args, dict):
        return None
    if not settings()["enabled"]:
        return "deny", "desktop app control is off (turn it on in Settings → Desktop apps)"
    app = str(args.get("app") or "")
    why = blocked(app)
    if why:
        return "deny", why
    if tool in ("desktop_do", "desktop_click_at"):
        from . import screenctl

        return screenctl.review(tool, args, tainted)
    if tool == "desktop_key":
        why = key_risk(app, str(args.get("keys") or ""))
        return ("ask", f"press {args.get('keys')} in {app} ({why})") if why else None
    label = ""
    if tool in ("desktop_click", "desktop_type") and args.get("element"):
        el = seen_control(app, args["element"])
        if el is None:
            return "deny", unread(app, args["element"])
        if tool == "desktop_click":
            label = press_label(app, args["element"])
    elif tool == "desktop_menu":
        parts = [x.strip() for x in str(args.get("path") or "").split(">") if x.strip()]
        why = menu_why(app, parts)
        if why is not None:
            return "ask", f"choose \"{' > '.join(parts)[:60]}\" in {app}" + (f" ({why})" if why else "")
    if label and press_risk(app, label):
        return "ask", f"press \"{label.strip()[:60]}\" in {app}"
    if tool == "desktop_type":
        why = typing_risk(app, str(args.get("text") or ""), tainted)
        return ("ask", ask_to_type(app, str(args.get("text") or ""), why)) if why else None
    return None


_KEY_ALIASES = {"⌘": "cmd", "cmnd": "cmd", "meta": "cmd", "opt": "alt", "⌥": "alt", "ctl": "ctrl", "⌃": "ctrl",
                "⇧": "shift", "arrowleft": "left", "arrowright": "right", "arrowup": "up", "arrowdown": "down",
                "leftarrow": "left", "rightarrow": "right", "uparrow": "up", "downarrow": "down", "pgup": "pageup",
                "pgdn": "pagedown", "page_up": "pageup", "page_down": "pagedown", "bksp": "backspace", "del": "delete",
                "ret": "return", "spacebar": "space", "escape": "esc", "fwddelete": "forwarddelete", "plus": "=", "minus": "-"}


_PAD = {".": "period", "+": "plus", "-": "minus", "/": "slash", "*": "star"}


def _combo(keys: str) -> str:
    keys = re.sub(r"(?i)\b(?:numpad|keypad|num|kp)[ _-]?([0-9.+*/-])(?=$|[+\s])", lambda m: "numpad" + _PAD.get(m.group(1), m.group(1)), keys.strip())
    keys = re.sub(r"\+\s*\+$", "+plus", keys)  # cmd++
    parts = [_KEY_ALIASES.get(p.strip().lower(), p.strip().lower()) for p in re.split(r"[+\s]+", keys) if p.strip()]
    mods = sorted(p for p in parts if p in MODS or p in ("win", "super"))
    rest = [p for p in parts if p not in mods]
    norm = {"command": "cmd", "control": "ctrl", "option": "alt"}
    return "+".join([norm.get(m, m) for m in mods] + rest)


def _need(app: str) -> None:
    if not settings()["enabled"]:
        raise DesktopError(OFF_MSG)
    why = blocked(app)
    if why:
        raise DesktopError(why)


# --------------------------------------------------------------------------- backends

def _run(cmd: list[str], *, input_text: str | None = None, timeout: int = 40, env: dict | None = None) -> str:
    try:
        p = subprocess.run(cmd, input=input_text, capture_output=True, text=True, timeout=timeout,
                           env={**os.environ, **(env or {})})
    except subprocess.TimeoutExpired:
        raise DesktopError("the app didn't answer in time")
    except FileNotFoundError:
        raise DesktopError(f"{cmd[0]} isn't available on this computer")
    if p.returncode != 0:
        err = (p.stderr or p.stdout).strip()
        if "-1719" in err or "-25211" in err or "assistive access" in err.lower() or "not allowed" in err.lower():
            raise DesktopError(perm_msg("accessibility"))
        raise DesktopError(security.redact(err)[:300] or f"failed ({p.returncode})")
    return p.stdout


JXA = r"""
function run(argv) {
  const a = JSON.parse(argv[0]);
  const se = Application("System Events");
  const out = (o) => JSON.stringify(o);
  if (a.op === "list") {
    return out(se.processes.whose({backgroundOnly: false})().map(p => ({name: p.name(), front: p.frontmost()})));
  }
  const p = se.processes.byName(a.app);
  if (!p.exists()) return out({error: a.app + " isn't running"});
  const win = () => { const w = p.windows(); if (!w.length) throw new Error("no open window"); return w[a.window || 0]; };
  const attr = (e, f) => { try { const v = e[f](); return v === null || v === undefined ? "" : v; } catch (x) { return ""; } };
  const resolve = (path) => {
    let e = win();
    if (!path) return e;
    for (const i of String(path).split(".").slice(1)) e = e.uiElements()[parseInt(i)];
    return e;
  };
  if (a.op === "read") {
    const w = win(), items = [];
    const walk = (e, id, depth) => {
      if (items.length >= a.max || depth > a.depth) return;
      const role = attr(e, "role");
      let val = attr(e, "value");
      if (typeof val !== "string" && typeof val !== "number") val = "";
      items.push({id: id, role: role, subrole: attr(e, "subrole"), name: String(attr(e, "name")).slice(0, 120),
                  description: String(attr(e, "description")).slice(0, 120),
                  value: role === "AXSecureTextField" ? "" : String(val).slice(0, 200),
                  enabled: attr(e, "enabled") !== false, focused: attr(e, "focused") === true, depth: depth});
      let kids = [];
      try { kids = e.uiElements(); } catch (x) {}
      for (let i = 0; i < kids.length; i++) walk(kids[i], id + "." + i, depth + 1);
    };
    walk(w, "0", 0);
    return out({title: attr(w, "name"), items: items});
  }
  if (a.op === "click") {
    const e = resolve(a.element);
    try { e.actions.byName("AXPress").perform(); } catch (x) { e.click(); }
    return out({ok: true});
  }
  if (a.op === "type") {
    Application(a.app).activate(); delay(0.3);
    if (a.element) {
      const e = resolve(a.element);
      if (attr(e, "role") === "AXSecureTextField" || attr(e, "subrole") === "AXSecureTextField")
        return out({error: "refused: that's a password field"});
      try { e.focused = true; } catch (x) {}
      if (a.replace) { try { e.value = a.text; return out({ok: true}); } catch (x) {} }
    }
    se.keystroke(a.text);
    return out({ok: true});
  }
  if (a.op === "key") {
    Application(a.app).activate(); delay(0.3);
    if (a.code !== null) se.keyCode(a.code, {using: a.mods}); else se.keystroke(a.char, {using: a.mods});
    return out({ok: true});
  }
  if (a.op === "menu") {
    const parts = a.path;
    let m = p.menuBars[0].menuBarItems.byName(parts[0]).menus[0];
    for (let i = 1; i < parts.length - 1; i++) m = m.menuItems.byName(parts[i]).menus[0];
    m.menuItems.byName(parts[parts.length - 1]).click();
    return out({ok: true});
  }
  if (a.op === "focus") { Application(a.app).activate(); return out({ok: true}); }
  return out({error: "unknown op"});
}
"""

PS = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes, System.Windows.Forms
$a = $env:ARGUS_DESKTOP_ARGS | ConvertFrom-Json
function Out($o) { $o | ConvertTo-Json -Depth 6 -Compress }
$AE = [System.Windows.Automation.AutomationElement]
if ($a.op -eq 'list') {
  Out @(Get-Process | Where-Object { $_.MainWindowTitle } | ForEach-Object { @{ name = $_.ProcessName; title = $_.MainWindowTitle } }); exit
}
$proc = Get-Process -Name $a.app -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 } | Select-Object -First 1
if (-not $proc) { Out @{ error = "$($a.app) isn't running" }; exit }
$win = $AE::FromHandle($proc.MainWindowHandle)
$walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker
function Resolve($path) {
  $e = $win
  if ($path) { foreach ($i in ($path -split '\.' | Select-Object -Skip 1)) {
    $c = $walker.GetFirstChild($e); for ($k = 0; $k -lt [int]$i; $k++) { $c = $walker.GetNextSibling($c) }; $e = $c } }
  return $e
}
if ($a.op -eq 'read') {
  $items = New-Object System.Collections.ArrayList
  function Walk($e, $id, $d) {
    if ($items.Count -ge $a.max -or $d -gt $a.depth -or -not $e) { return }
    $c = $e.Current; $val = ''
    try { if (-not $c.IsPassword) { $val = $e.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).Current.Value } } catch {}
    [void]$items.Add(@{ id = $id; role = $c.ControlType.ProgrammaticName -replace 'ControlType\.', ''; name = "$($c.Name)";
      description = "$($c.HelpText)"; value = "$val"; enabled = $c.IsEnabled; focused = $c.HasKeyboardFocus;
      subrole = $(if ($c.IsPassword) { 'password' } else { '' }); depth = $d })
    $ch = $walker.GetFirstChild($e); $i = 0
    while ($ch) { Walk $ch "$id.$i" ($d + 1); $ch = $walker.GetNextSibling($ch); $i++ }
  }
  Walk $win '0' 0
  Out @{ title = $win.Current.Name; items = $items }; exit
}
if ($a.op -eq 'focus' -or $a.op -eq 'type' -or $a.op -eq 'key') { (New-Object -ComObject WScript.Shell).AppActivate($proc.Id) | Out-Null; Start-Sleep -Milliseconds 300 }
if ($a.op -eq 'click') {
  $e = Resolve $a.element
  try { $e.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke() }
  catch { $e.SetFocus(); [System.Windows.Forms.SendKeys]::SendWait(' ') }
  Out @{ ok = $true }; exit
}
if ($a.op -eq 'type') {
  if ($a.element) {
    $e = Resolve $a.element
    if ($e.Current.IsPassword) { Out @{ error = "refused: that's a password field" }; exit }
    $e.SetFocus()
    if ($a.replace) { try { $e.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).SetValue($a.text); Out @{ ok = $true }; exit } catch {} }
  }
  [System.Windows.Forms.SendKeys]::SendWait(($a.text -replace '([+^%~(){}\[\]])', '{$1}')); Out @{ ok = $true }; exit
}
if ($a.op -eq 'key') { [System.Windows.Forms.SendKeys]::SendWait($a.sendkeys); Out @{ ok = $true }; exit }
if ($a.op -eq 'menu') { Out @{ error = 'menus: use desktop_read and desktop_click on the menu items in Windows' }; exit }
if ($a.op -eq 'focus') { Out @{ ok = $true }; exit }
Out @{ error = 'unknown op' }
"""

WIN_KEYS = {"return": "{ENTER}", "enter": "{ENTER}", "tab": "{TAB}", "escape": "{ESC}", "esc": "{ESC}",
            "delete": "{BACKSPACE}", "forwarddelete": "{DELETE}", "up": "{UP}", "down": "{DOWN}", "left": "{LEFT}",
            "right": "{RIGHT}", "home": "{HOME}", "end": "{END}", "pageup": "{PGUP}", "pagedown": "{PGDN}",
            "space": " ", "f1": "{F1}", "f2": "{F2}", "f3": "{F3}", "f4": "{F4}", "f5": "{F5}"}


class Backend:
    name = "none"

    def call(self, op: str, **args) -> dict:
        raise DesktopError(f"desktop app control isn't supported on {sys.platform} yet")


NO_SELECT = ("selecting things by name isn't possible here yet: click the first one, then hold shift with the arrow keys, or "
             "ctrl while clicking the others")


def _macax():
    """The direct Accessibility backend (argus/macax.py), or None where pyobjc isn't there (then AppleScript)."""
    if os.environ.get("ARGUS_DESKTOP_JXA"):
        return None
    try:
        from . import macax

        return macax
    except Exception:
        return None


class MacBackend(Backend):
    name = "macos"

    def call(self, op: str, **args) -> dict:
        if op == "list":
            try:  # NSWorkspace needs no permission
                from AppKit import NSWorkspace

                ax = _macax()
                apps = [*NSWorkspace.sharedWorkspace().runningApplications(), *(ax._just_opened() if ax else [])]
                apps = [a for a in apps if a.activationPolicy() == 0 and a.localizedName()] + (ax.from_menu_bar() if ax else [])
                return {"apps": [{"name": str(a.localizedName()), "front": bool(a.isActive())} for a in apps]}
            except Exception:
                pass
        if op == "open":
            ax = _macax()
            # While you're working in another app, the app opens behind it (Argus reads and types into it there);
            # otherwise it comes to the front, once you pause typing.
            quiet = bool(ax) and (ax.busy() or bool(ax.password_asked()[0]))
            if ax and not quiet:
                try:
                    ax.wait_for_pause(args["app"])
                except ax.AXFail:
                    quiet = True
            before = ax.window_titles(args["app"]) if ax else []
            if before and not args.get("file"):  # it's open: bring that one forward, however many copies are installed
                try:
                    if not quiet:
                        ax.activate(args["app"])
                    return {"ok": True, "window": before[0] or "untitled", "background": quiet}
                except ax.AXFail:
                    pass
            ra = ax.running(args["app"]) if ax else None
            _run(["open", *(["-g"] if quiet else []), "-a", str(ra.bundleURL().path()) if ra is not None and ra.bundleURL() else args["app"]]
                 + ([args["file"]] if args.get("file") else []))
            if ax and not ax.trusted():  # it is open now, but that's all Argus can do or see there
                return {"ok": True, "why": perm_msg("accessibility")}
            if ax:  # with a file: wait for that document's window, not one that was open already
                try:
                    window = ax.wait_for_window(args["app"], 10.0 if args.get("file") else 5.0, file=args.get("file") or "", before=before)
                    if not window and ra is None and not args.get("file") and not ax.starting(args["app"]):
                        # It's ready but shows no window: ask for one, as a click on its icon in the Dock does.
                        _run(["open", *(["-g"] if quiet else []), "-a", args["app"]])
                        window = ax.wait_for_window(args["app"], 3.0, before=before)
                    return {"ok": True, "window": window, "background": quiet,
                            **({} if window or args.get("file") else {"why": ax.no_window(args["app"])})}
                except ax.AXFail as e:
                    raise DesktopError(str(e)) from None
            return {"ok": True}
        ax = _macax()
        if ax and op in ("read", "click", "type", "key", "menu", "focus", "keyboard", "menus", "pulse", "value", "windows", "before", "select"):
            try:
                if op == "keyboard":
                    return ax.keyboard(args["app"])
                if op == "menus":
                    return {"menus": ax.menus(args["app"])}
                if op == "pulse":
                    return {"pulse": ax.pulse(args["app"])}
                if op == "windows":  # only counts them: never brings the app forward to find one
                    return {"windows": len(ax.windows(args["app"], retry=False))}
                if op == "before":
                    return {"before": ax.before_cursor(args["app"])}
                if op == "value":
                    return {"value": ax.value_of(args["app"], str(args["element"]))}
                if op == "read":
                    return ax.read(args["app"], args.get("window", 0), args.get("depth", 24), args.get("max", MAX_ELEMENTS))
                if op == "click":
                    return {"ok": True, "how": ax.click(args["app"], str(args["element"]), str(args.get("how") or "click"))}
                if op == "type":
                    el = str(args.get("element") or "") or None
                    how = ax.type_text(args["app"], args["text"], el, bool(args.get("replace")))
                    return {"ok": True, "how": how, "value": ax.value_of(args["app"], el) if el else None}
                if op == "key":
                    return {"ok": True, "how": ax.key(args["app"], args["keys"])}
                if op == "menu":
                    return {"ok": True, "how": ax.menu(args["app"], list(args["path"]))}
                if op == "select":
                    return {"ok": True, "how": ax.select(args["app"], list(args["names"]))}
                ax.activate(args["app"])
                return {"ok": True}
            except ax.AXFail as e:
                raise DesktopError(str(e))
        if op == "select":
            raise DesktopError(NO_SELECT)
        if op == "key":
            combo = _combo(args["keys"]).split("+")
            key = combo[-1]
            args = {**args, "mods": [MODS[m] for m in combo[:-1] if m in MODS], "code": KEYS.get(key),
                    "char": key if key not in KEYS else ""}
            if args["code"] is None and len(key) != 1:
                raise DesktopError(f"unknown key {key}")
        if op in ("type", "key") and locked():
            raise DesktopError("your screen is locked")
        raw = _run(["osascript", "-l", "JavaScript", "-e", JXA, json.dumps({"op": op, **args})])
        out = json.loads(raw.strip() or "{}")
        if isinstance(out, list):
            return {"apps": out}
        if out.get("error"):
            raise DesktopError(out["error"])
        return out

    @staticmethod
    def _window_id(app: str):
        try:
            import Quartz

            for w in Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID):
                if str(w.get("kCGWindowOwnerName", "")).lower() == app.lower() and w.get("kCGWindowLayer", 1) == 0:
                    return w.get("kCGWindowNumber")
        except Exception:
            pass
        return None

    def screenshot(self, app: str, path: Path) -> Path:
        if mac_permissions().get("screen") is False:  # before moving anything: a picture can't work yet
            raise DesktopError(perm_msg("screen"))
        wid, ax = self._window_id(app), _macax()
        if wid is None and ax:  # opened behind your app (maybe on another Space): forward just for the picture
            try:
                with ax.front(app, "take a picture of its window"):
                    end = time.time() + 2.0
                    while wid is None and time.time() < end:
                        time.sleep(0.15)
                        wid = self._window_id(app)
                    if wid is not None:
                        time.sleep(0.2)  # let it finish drawing
                        return self._capture(wid, path)
            except ax.AXFail as e:
                raise DesktopError(str(e)) from None
        if wid is None:
            raise DesktopError(f"no visible window of {app} (desktop_read reads its window without a picture)")
        return self._capture(wid, path)

    @staticmethod
    def _capture(wid, path: Path) -> Path:
        _run(["screencapture", "-x", "-o", f"-l{wid}", str(path)])
        if not path.exists() or path.stat().st_size < 1000:
            raise DesktopError(perm_msg("screen"))
        return path


class WinBackend(Backend):
    name = "windows"

    def call(self, op: str, **args) -> dict:
        if op == "select":
            raise DesktopError(NO_SELECT)
        if op == "open":
            if args.get("file"):
                _run(["powershell", "-NoProfile", "-Command", "Start-Process -FilePath $env:ARGUS_APP -ArgumentList ('\"' + $env:ARGUS_FILE + '\"')"],
                     env={"ARGUS_APP": args["app"], "ARGUS_FILE": args["file"]})
            else:
                _run(["powershell", "-NoProfile", "-Command", "Start-Process -FilePath $env:ARGUS_APP"], env={"ARGUS_APP": args["app"]})
            return {"ok": True}
        if op == "key":
            combo = _combo(args["keys"]).split("+")
            pre = "".join({"ctrl": "^", "alt": "%", "shift": "+"}.get(m, "") for m in combo[:-1])
            key = combo[-1]
            args = {**args, "sendkeys": pre + WIN_KEYS.get(key, key if len(key) == 1 else "")}
            if args["sendkeys"] == pre:
                raise DesktopError(f"unknown key {key}")
        raw = _run(["powershell", "-NoProfile", "-NonInteractive", "-Command", PS],
                   env={"ARGUS_DESKTOP_ARGS": json.dumps({"op": op, **{k: v for k, v in args.items()}})})
        out = json.loads(raw.strip() or "{}")
        if isinstance(out, list):
            return {"apps": out}
        if out.get("error"):
            raise DesktopError(out["error"])
        return out

    def screenshot(self, app: str, path: Path) -> Path:
        script = (
            "Add-Type -AssemblyName System.Drawing, UIAutomationClient;"
            "$p = Get-Process -Name $env:ARGUS_APP | ? { $_.MainWindowHandle -ne 0 } | select -First 1;"
            "$r = [System.Windows.Automation.AutomationElement]::FromHandle($p.MainWindowHandle).Current.BoundingRectangle;"
            "$b = New-Object System.Drawing.Bitmap ([int]$r.Width), ([int]$r.Height);"
            "$g = [System.Drawing.Graphics]::FromImage($b); $g.CopyFromScreen([int]$r.X, [int]$r.Y, 0, 0, $b.Size);"
            "$b.Save($env:ARGUS_OUT)")
        _run(["powershell", "-NoProfile", "-Command", script], env={"ARGUS_APP": app, "ARGUS_OUT": str(path)})
        return path


class LinuxBackend(Backend):
    name = "linux"

    def call(self, op: str, **args) -> dict:
        if op == "select":
            raise DesktopError(NO_SELECT)
        if op == "list":
            if not shutil.which("wmctrl"):
                raise DesktopError("install wmctrl to list windows")
            rows = _run(["wmctrl", "-lx"]).splitlines()
            return {"apps": [{"name": r.split()[2].split(".")[-1], "title": " ".join(r.split()[4:])} for r in rows if len(r.split()) > 4]}
        if not shutil.which("xdotool"):
            raise DesktopError("install xdotool for desktop control on Linux")
        if op in ("focus", "type", "key"):
            _run(["xdotool", "search", "--onlyvisible", "--class", args["app"], "windowactivate", "--sync"])
        if op == "type":
            _run(["xdotool", "type", "--delay", "20", "--", args["text"]])
            return {"ok": True}
        if op == "key":
            _run(["xdotool", "key", _combo(args["keys"]).replace("cmd", "super")])
            return {"ok": True}
        if op == "focus":
            return {"ok": True}
        if op == "open":
            subprocess.Popen([args["app"]] + ([args["file"]] if args.get("file") else []), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return {"ok": True}
        raise DesktopError("reading and clicking controls isn't supported on Linux yet (it needs AT-SPI)")


def backend() -> Backend:
    if sys.platform == "darwin":
        return MacBackend()
    if sys.platform.startswith("win"):
        return WinBackend()
    if sys.platform.startswith("linux"):
        return LinuxBackend()
    return Backend()


# --------------------------------------------------------------------------- operations

def list_apps() -> list[dict]:
    if not settings()["enabled"]:
        raise DesktopError(OFF_MSG)
    apps = backend().call("list").get("apps", [])
    for a in apps:
        a["blocked"] = bool(blocked(a.get("name", "")))
    return sorted(apps, key=lambda a: (a.get("blocked"), not a.get("front"), a.get("name", "").lower()))


def read(app: str, window: int = 0, depth: int = 24) -> dict:
    _need(app)
    out = backend().call("read", app=app, window=int(window), depth=max(1, min(int(depth), 40)), max=MAX_ELEMENTS)
    items = out.get("items") or []
    _TREES[_key(app)] = {"at": time.time(), "items": {str(i["id"]): i for i in items}}
    return {"app": app, "title": out.get("title", ""), "items": items}


def format_tree(t: dict) -> str:
    lines = [f"{t['app']} — window \"{t['title']}\" ({len(t['items'])} controls). Use the [id] with desktop_click / desktop_type."]
    for i in t["items"]:
        role = re.sub(r"^AX", "", i.get("role") or "").lower() or "element"
        if role in ("group", "unknown", "layoutarea", "splitgroup", "scrollarea", "pane", "custom") and not (i.get("name") or i.get("value")):
            continue
        label = i.get("name") or i.get("description") or ""
        bits = [f"{'  ' * min(i.get('depth', 0), 6)}[{i['id']}] {role}"]
        if label:
            bits.append(f"\"{label}\"")
        if role in ("checkbox", "radiobutton", "switch", "toggle") and str(i.get("value")) in ("0", "1"):
            bits.append("(on)" if str(i.get("value")) == "1" else "(off)")
        elif i.get("value") not in ("", None) and str(i.get("value")) != label:
            bits.append(f"= {str(i['value'])[:120]!r}")
        if i.get("subrole") in ("AXSecureTextField", "password"):
            bits.append("(password field: Argus never types here)")
        if i.get("enabled") is False:
            bits.append("(disabled)")
        if i.get("focused"):
            bits.append("(focused)")
        lines.append(" ".join(bits))
    return "\n".join(lines)


# Files desktop_open won't hand to an app: they run code instead of being documents.
_RUNNABLE = {".app", ".command", ".sh", ".zsh", ".bash", ".tool", ".scpt", ".applescript", ".terminal", ".workflow",
             ".pkg", ".mpkg", ".dmg", ".exe", ".msi", ".bat", ".cmd", ".ps1", ".vbs", ".lnk", ".url", ".webloc",
             ".desktop", ".py", ".jar", ".appimage", ".scr", ".reg"}


def openable_file(path: str) -> str:
    """The absolute path of an existing document to open in an app, or a DesktopError."""
    f = Path(os.path.expanduser(str(path).strip())).resolve()
    if not f.is_file():
        raise DesktopError(f"there's no file at {path}")
    if f.suffix.lower() in _RUNNABLE or (os.access(f, os.X_OK) and f.suffix == ""):
        raise DesktopError("refused: that file runs code; desktop_open only opens documents")
    return str(f)


def act(op: str, app: str, **args) -> str:
    _need(app)
    if op == "open" and args.get("file"):
        args["file"] = openable_file(args["file"])
    if op == "type" and security.find_secret(str(args.get("text", ""))):
        raise DesktopError("refused: the text contains a secret")
    if op == "type" and args.get("element"):
        el = _TREES.get(_key(app), {}).get("items", {}).get(str(args["element"]))
        if el and el.get("subrole") in ("AXSecureTextField", "password"):
            raise DesktopError("refused: that's a password field")
    return backend().call(op, app=app, **args) or {"ok": True}


def screenshot(app: str) -> Path:
    _need(app)
    b = backend()
    if not hasattr(b, "screenshot"):
        raise DesktopError("screenshots of app windows aren't supported on this system yet")
    folder = Path(skills._cfg()["data_dir"]) / "images"
    folder.mkdir(parents=True, exist_ok=True)
    return b.screenshot(app, folder / f"app-{_key(app).replace(' ', '-')}-{int(time.time())}.png")


OFF_MSG = ("desktop app control is off. Only the owner can turn it on, in this Argus app: Settings → Desktop apps "
           "(Argus can't switch it on itself). Then macOS asks once to allow Accessibility for Argus.")


def perm_msg(which: str) -> str:
    """What to tell the owner when macOS hasn't allowed Accessibility or Screen Recording yet."""
    old, name = {"accessibility": "Accessibility", "screen": "Screen Recording"}[which], page_names()[which]
    also = f" (macOS called this page {old} before; tell the owner the new name)" if name != old else ""
    return (f"macOS hasn't allowed {name} for Argus yet{also}. In Argus, Settings → Desktop apps → Set up "
            f"opens the right page. Or: System Settings → Privacy & Security → {name}, "
            f"then turn on {host_app()}. If it isn't listed, press + below the list and choose it in Applications.")


_NAMES: dict[str, str] = {}


def page_names() -> dict[str, str]:
    """What this Mac calls the two pages in Privacy & Security. macOS 27 renamed Accessibility to "Device Control and Data
    Access", so the names come from System Settings itself."""
    if not _NAMES:
        import platform
        import plistlib

        new = int((platform.mac_ver()[0] or "0").split(".")[0]) >= 27
        got = {"accessibility": "Device Control and Data Access" if new else "Accessibility", "screen": "Screen Recording"}
        try:
            with open("/System/Library/ExtensionKit/Extensions/SecurityPrivacyExtension.appex/Contents/Resources/Localizable.loctable", "rb") as f:
                en = plistlib.load(f)["en"]
            for k, key in (("accessibility", "ACCESSIBILITY"), ("screen", "SCREENANDAUDIOCAPTURE")):
                if isinstance(en.get(key), str) and en[key]:
                    got[k] = en[key]
        except Exception:  # noqa: BLE001 - another system, or Apple moved the file
            pass
        _NAMES.update(got)
    return dict(_NAMES)


def host_app() -> str:
    """The name macOS lists in Privacy & Security for this process: Argus when it's the built app, otherwise
    the terminal or Python that started it."""
    if getattr(sys, "frozen", False):
        return "Argus"
    return "the app you started Argus from (Terminal, iTerm, VS Code or Python)"


def may_prompt() -> bool:
    """Whether Argus may show macOS's own permission prompts (never during tests)."""
    return sys.platform == "darwin" and "PYTEST_CURRENT_TEST" not in os.environ and not os.environ.get("ARGUS_NO_OS_PROMPTS")


_PANES = {"accessibility": "Privacy_Accessibility", "screen": "Privacy_ScreenCapture", "automation": "Privacy_Automation",
          "files": "Privacy_FilesAndFolders", "microphone": "Privacy_Microphone"}
_OTHER_PANES = {"notifications": "com.apple.Notifications-Settings.extension"}
FOLDERS = ("Documents", "Desktop", "Downloads")  # macOS asks once for each before an app may read it


def mac_permissions(ask: tuple[str, ...] = ()) -> dict:
    """macOS's answer for Accessibility and Screen Recording: True, False, or None when unknown (not a Mac).

    `ask` names the ones to request: macOS then shows its own prompt and, more usefully, adds Argus to that list in
    System Settings, so there is a switch to turn on. (macOS only lists an app after it asked once.)"""
    if sys.platform != "darwin":
        return {"accessibility": None, "screen": None}
    out: dict = {}
    try:
        import ApplicationServices as AS

        if "accessibility" in ask:
            out["accessibility"] = bool(AS.AXIsProcessTrustedWithOptions({AS.kAXTrustedCheckOptionPrompt: True}))
        else:
            out["accessibility"] = bool(AS.AXIsProcessTrusted())
    except Exception:
        out["accessibility"] = None
    try:
        import Quartz as Q

        ok = _SEES["ok"] or bool(Q.CGPreflightScreenCaptureAccess())
        if not ok and "screen" in ask:
            ok = bool(Q.CGRequestScreenCaptureAccess())
        out["screen"] = ok
    except Exception:
        out["screen"] = None
    return out


def _automation(ask: bool) -> bool | None:
    """Whether macOS lets Argus control System Events, which Argus's keys, menus and windows go through. With ask,
    macOS asks you once (its own prompt) if it hasn't yet."""
    if sys.platform != "darwin":
        return None
    ax = _macax()
    code = ax.automation_allowed("com.apple.systemevents") if ax else -1
    if code == -600:  # System Events isn't running (it quits when idle): start it, invisibly, then look again
        if not may_prompt():  # tests and headless runs never start apps
            return None
        try:
            subprocess.run(["open", "-g", "-j", "-b", "com.apple.systemevents"], capture_output=True, timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            return None
        for _ in range(10):
            time.sleep(0.2)
            code = ax.automation_allowed("com.apple.systemevents")
            if code != -600:
                break
    if code == -1744 and ask:  # not asked yet: the first real request makes macOS ask, and waits for your answer
        try:
            subprocess.run(["osascript", "-e", 'tell application "System Events" to count processes'],
                           capture_output=True, timeout=120)
        except subprocess.TimeoutExpired:
            return None
        code = ax.automation_allowed("com.apple.systemevents")
    return {0: True, -1743: False, -1744: False}.get(code)


def _files(ask: bool) -> bool | None:
    """Whether Argus may read your Documents, Desktop and Downloads folders. Checking a folder macOS hasn't asked about
    makes it ask, so without ask this only answers once Argus has asked (None before)."""
    if sys.platform != "darwin":
        return None
    cur = skills.store().get("desktop_settings", {}) or {}
    if not ask and not cur.get("files_asked"):
        return None
    from concurrent.futures import ThreadPoolExecutor, TimeoutError as Waited

    ok: bool | None = True
    pool = ThreadPoolExecutor(1)
    try:
        for name in FOLDERS:
            folder = Path.home() / name
            if not folder.is_dir():
                continue
            try:
                pool.submit(os.listdir, folder).result(timeout=120)  # waits while macOS shows its question
            except PermissionError:
                ok = False
            except Waited:
                return None  # no answer yet
            except OSError:
                pass
    finally:
        pool.shutdown(wait=False)
    if ask and not cur.get("files_asked"):
        skills.store().put("desktop_settings", {**cur, "files_asked": True})
    return ok


def access(ask: bool = False) -> dict:
    """Everything macOS must allow for Argus to work in your apps on its own: Accessibility (read and operate
    windows), Screen Recording (see the screen), Automation (System Events, for keys and menus) and Files (Documents,
    Desktop, Downloads). True, False, or None when unknown (not a Mac, or not asked yet). With ask, macOS asks for each
    one it hasn't asked about, once; the ones answered in its own dialogs first, then the System Settings switches."""
    if not ask:
        return {**mac_permissions(), "automation": _automation(False), "files": _files(False)}
    out = {"automation": _automation(True), "files": _files(True)}
    return {**mac_permissions(("accessibility", "screen")), **out}


def setup_access() -> dict:
    """Settings → Desktop apps → Set up: one time, turn on what Argus needs to work in your apps by itself and ask macOS
    for all of it at once, so nothing stops a task later to ask. Opens System Settings at the first switch still off."""
    save_settings({"enabled": True, "screen": True, "ask_each_step": False, "set_up": True})
    if not may_prompt():
        return access()
    got = access(ask=True)
    missing = next((k for k in ("accessibility", "screen", "automation", "files") if got.get(k) is False), "")
    if missing:
        open_privacy_pane(missing)
    return got


def open_privacy_pane(which: str) -> None:
    """Open System Settings at Privacy & Security → Accessibility, Screen Recording, Automation or Files and Folders
    (macOS only)."""
    if sys.platform != "darwin" or which not in {**_PANES, **_OTHER_PANES}:
        raise DesktopError("that settings page only exists on macOS")
    page = _OTHER_PANES.get(which) or f"com.apple.preference.security?{_PANES[which]}"
    subprocess.run(["open", f"x-apple.systempreferences:{page}"],
                   capture_output=True, timeout=10)


def self_test() -> dict:
    """Settings → Desktop apps → Check setup: does desktop control really work here? A live test with no AI:
    open a scratch file in TextEdit, type a line, save, read it back from disk, close it, delete it. Each step
    passes or says what to fix. Only TextEdit and a file in Argus's own data folder are touched."""
    steps: list[dict] = []

    def step(name: str, fn):
        t = time.time()
        try:
            detail = fn() or ""
            steps.append({"name": name, "ok": True, "detail": detail, "seconds": round(time.time() - t, 2)})
            return True
        except Exception as e:  # noqa: BLE001 - every failure becomes advice on the page
            steps.append({"name": name, "ok": False, "detail": str(e), "seconds": round(time.time() - t, 2)})
            return False

    st = settings()
    steps.append({"name": "Desktop app control is on", "ok": bool(st["enabled"]),
                  "detail": "" if st["enabled"] else "Turn on \u201cUse desktop apps\u201d above."})
    if sys.platform != "darwin":
        steps.append({"name": "Live test", "ok": None, "detail": "The live test runs on macOS for now. On this system, "
                      "ask Argus to open Notepad (Windows) or a text editor and type a line."})
        return {"ok": all(x["ok"] is not False or x.get("optional") for x in steps), "steps": steps}
    perms = mac_permissions()
    steps.append({"name": "macOS allows Accessibility", "ok": bool(perms.get("accessibility")),
                  "detail": "" if perms.get("accessibility") else "Press \u201cSet up\u201d above, turn on "
                  "Argus in System Settings, then run the check again."})
    from . import screenctl

    if screenctl.settings().get("screen"):
        steps.append({"name": "macOS allows Screen Recording", "ok": bool(perms.get("screen")),
                      "detail": "" if perms.get("screen") else "Needed only to see the screen and click by position. "
                      "Press \u201cSet up\u201d above.", "optional": True})
    if not all(x["ok"] or x.get("optional") for x in steps):
        return {"ok": False, "steps": steps}

    from . import macax

    folder = Path(skills._cfg()["data_dir"]) / "selftest"
    folder.mkdir(parents=True, exist_ok=True)
    f = folder / "argus-check.txt"
    f.write_text("Argus check\n")
    try:
        if not step("Open a scratch file in TextEdit", lambda: _selftest_open(f)):
            return {"ok": False, "steps": steps}
        step("Type a line", lambda: _selftest_type())
        step("Save with \u2318S", lambda: (macax.key("TextEdit", "cmd+s"), time.sleep(0.8), None)[2])
        step("Check the file on disk", lambda: _selftest_check(f))
    finally:
        _selftest_close(f)
        f.unlink(missing_ok=True)
    return {"ok": all(x["ok"] is not False or x.get("optional") for x in steps), "steps": steps}


def _selftest_open(f: Path) -> str:
    from . import macax

    _run(["open", "-a", "TextEdit", str(f)])
    end = time.time() + 8
    while time.time() < end:
        try:
            if any(_selftest_doc_window(w, f) for w in macax.windows("TextEdit", retry=False)):
                return ""
        except Exception:  # noqa: BLE001 - TextEdit still starting
            pass
        time.sleep(0.25)
    raise DesktopError("TextEdit didn't show the file within 8 seconds")


def _selftest_doc_window(w, f: Path) -> bool:
    from . import macax

    return f.name in str(macax._get(w, "AXTitle") or "")


def _selftest_type() -> str:
    from . import macax

    if not macax.activate("TextEdit"):
        raise DesktopError("macOS kept another app in front. Click TextEdit's window once, then run the check again")
    macax.key("TextEdit", "cmd+down")
    how = macax.type_text("TextEdit", "it works")
    return {"inserted": "through Accessibility", "typed": "with keystrokes"}.get(how, how)


def _selftest_check(f: Path) -> str:
    text = f.read_text(errors="replace")
    if "it works" not in text:
        raise DesktopError("the typed line didn't reach the file: macOS may have kept the keyboard in another "
                           "window. Click TextEdit once, then run the check again")
    return "the line is in the saved file"


def _selftest_close(f: Path) -> None:
    script = ("function run(argv){const a=Application('TextEdit'); if(!a.running()) return;"
              "a.documents().filter(d=>{try{return String(d.path()).includes(argv[0])}catch(e){return false}})"
              ".forEach(d=>d.close({saving:'no'}))}")
    try:
        subprocess.run(["osascript", "-l", "JavaScript", "-e", script, f.name], capture_output=True, timeout=15)
    except (subprocess.TimeoutExpired, OSError):
        pass


def status() -> dict:
    from . import screenctl

    from . import overlay

    sc = screenctl.settings()
    return {**settings(), "platform": backend().name, "always_blocked": sorted(ALWAYS_BLOCKED),
            "screen": sc["screen"], "pointer_speed": sc["pointer_speed"], **overlay.settings(),
            "permissions": mac_permissions(), "host_app": host_app()}


# --------------------------------------------------------------------------- tools

def _safe(fn):
    ax = _macax() if sys.platform == "darwin" else None
    if ax:
        ax.take_notes()  # notes left over from a step that failed before reporting
    try:
        out = fn()
    except DesktopError as e:
        out = f"Error: {e}"
    note = ax.take_notes() if ax else ""
    return f"{out}\n\n{note}" if note else out


@skill
def desktop_apps() -> str:
    """List the desktop apps that are open (native apps on this computer, not web pages). Blocked apps are marked."""
    def go():
        apps = list_apps()
        return "\n".join(f"- {a['name']}" + (" (in front)" if a.get("front") else "") + (" [blocked]" if a["blocked"] else "")
                         for a in apps) or "No apps with windows."
    return _safe(go)


@skill
def desktop_read(app: str, window: int = 0) -> str:
    """Read a desktop app's window as a numbered list of its controls (buttons, fields, text, menus) with [ids].

    Document apps draw their pages on a canvas that can't be read control by control (Keynote, Pages, Numbers, Word,
    PowerPoint, Excel). To make or change such a document, write the file with the document tools (slides, Word,
    spreadsheet) and open it with desktop_open(app, file=...); use the app's own controls only for small touches.

    Args:
        app: the app's name as desktop_apps shows it (e.g. "Notes", "Numbers", "Mail")
        window: which window (0 = front)
    """
    def go():
        _show(app, "look")
        text = format_tree(read(app, window))
        known = remembered_menus(app)
        if known:
            text += "\nMenu items that worked in this app before (desktop_menu): " + "; ".join(known)
        return security.wrap_untrusted(text, f"the {app} window")
    return _safe(go)


@skill
def desktop_click(app: str, element: str) -> str:
    """Click a control in a desktop app (by its [id] from desktop_read). Asks the owner first.

    Args:
        app: the app's name
        element: the control's id, e.g. "0.3.1"
    """
    def go():
        label = label_of(app, element)
        _show(app, "click", f"Clicking “{label[:40]}”" if label else "Clicking a control", step={"element": element})
        how = act("click", app, element=element).get("how") or "clicked"
        return f"{how.capitalize()} [{element}] in {app}. Read the window again to see the result."
    return _safe(go)


@skill
def desktop_type(app: str, text: str, element: str = "", replace: bool = False) -> str:
    """Type text into a desktop app: into a field by its [id], or wherever the cursor is. Never into password fields.

    Args:
        app: the app's name
        text: what to type
        element: optional field id from desktop_read
        replace: replace the field's content instead of typing at the cursor
    """
    def go():
        said, kind = screenctl._typing(text)
        _show(app, kind, said, step={"element": element} if element else {})
        r = act("type", app, text=text, element=element, replace=bool(replace))
        v = r.get("value")
        if isinstance(v, str):
            shown = v if len(v) <= 300 else "…" + v[-300:]
            return f"Typed into {app}. The field now reads:\n" + security.wrap_untrusted(shown, f"a field in {app}")
        return f"Typed into {app}."
    return _safe(go)


@skill
def desktop_key(app: str, keys: str) -> str:
    """Press a key or shortcut in a desktop app, e.g. "return", "tab", "cmd+s", "ctrl+f". On macOS, cursor moves
    (cmd+up, cmd+down, home, end), select all (cmd+a) and save (cmd+s) leave the app where it is; other keys bring
    it to the front for a moment.

    Args:
        app: the app's name
        keys: the key, with modifiers joined by +
    """
    def go():
        _show(app, "key", keys=keys)
        return f"{act('key', app, keys=keys).get('how') or 'Pressed ' + keys} in {app}."
    return _safe(go)


MENU_MEMORY = "desktop_menu_paths"
_DYNAMIC_MENUS = re.compile(r"^(window|history|bookmarks)$|recent|favorites", re.I)  # items that come and go


def remember_menu(app: str, parts: list[str]) -> None:
    """A menu path that worked in this app, so next time the model can go straight to it (desktop_read lists them).
    Menus whose items change (Window, Open Recent…) aren't kept."""
    if any(_DYNAMIC_MENUS.search(p) for p in parts[:-1]) or _DYNAMIC_MENUS.search(parts[0]):
        return
    try:
        mem = skills.store().get(MENU_MEMORY, {}) or {}
        paths = mem.get(_key(app), {})
        path = " > ".join(p.strip()[:60] for p in parts)
        paths[path] = {"n": int((paths.get(path) or {}).get("n", 0)) + 1, "at": int(time.time())}
        mem[_key(app)] = dict(sorted(paths.items(), key=lambda kv: (-kv[1]["n"], -kv[1]["at"]))[:20])
        if len(mem) > 60:  # the apps used longest ago go first
            mem = dict(sorted(mem.items(), key=lambda kv: -max(v["at"] for v in kv[1].values()))[:60])
        skills.store().put(MENU_MEMORY, mem)
    except Exception:  # noqa: BLE001 - remembering is a nicety; the menu was chosen either way
        pass


def remembered_menus(app: str, limit: int = 8) -> list[str]:
    try:
        paths = (skills.store().get(MENU_MEMORY, {}) or {}).get(_key(app), {})
    except Exception:  # noqa: BLE001
        return []
    return [p for p, _ in sorted(paths.items(), key=lambda kv: (-kv[1].get("n", 0), -kv[1].get("at", 0)))[:limit]]


@skill
def desktop_menu(app: str, path: str) -> str:
    """Choose a menu item in a desktop app's menu bar (macOS), e.g. "File > Export as PDF…".

    Args:
        app: the app's name
        path: menu names separated by >
    """
    parts = [p.strip() for p in path.split(">") if p.strip()]
    if len(parts) < 2:
        return "Error: give at least a menu and an item, like \"File > Save\""
    def go():
        _show(app, "menu", f"Choosing {' › '.join(parts)[:60]}", step={"path": parts})
        how = act("menu", app, path=parts).get("how")
        remember_menu(app, parts)
        return f"{how or 'Chose ' + ' > '.join(parts)} in {app}."
    return _safe(go)


@skill
def desktop_open(app: str, file: str = "") -> str:
    """Open (or bring to the front) a desktop app by name, optionally with a document in it.

    To open a file in an app (a deck you made in Keynote, a photo in Preview), pass `file`: much faster and surer than
    the app's File → Open dialog.

    Args:
        app: the app's name, e.g. "Notes", "Keynote", "Preview"
        file: optional path of a document to open in it, e.g. "~/Documents/Argus/deck.pptx"
    """
    def go():
        _show(app, "open", f"Opening {Path(file).name if file else app}")
        r = act("open", app, **({"file": file} if file else {}))
        what = f"Opened {file} in {app}" if file else f"Opened {app}"
        if r.get("background"):
            what += " behind the app the owner is working in (read and type into it as usual; it comes forward " \
                    "by itself for a step that needs it)"
        if r.get("window"):
            return f"{what}: its window \"{r['window']}\" is up. Read it with desktop_read."
        if r.get("why"):
            return f"{what}. But: {r['why']}"
        if "window" not in r:
            return what + "."
        return (f"{what}, but no window appeared yet (it may still be loading, or show its window on another Space). "
                "Try desktop_read in a moment.")
    return _safe(go)


@skill
def desktop_screenshot(app: str) -> str:
    """Take a screenshot of a desktop app's front window. Returns the image path (use describe_image to look at it).

    Args:
        app: the app's name
    """
    def go():
        _show(app, "look")
        return f"Saved a screenshot of {app}: {screenshot(app)}"
    return _safe(go)


def _show(app: str, kind: str, text: str = "", keys: str = "", step: dict | None = None) -> None:
    """Show on the screen what one of the tools above does: the app, the spot (`step` as in screenctl), and in words."""
    from . import overlay, screenctl

    if kind == "look":
        overlay.looking(app)
        return
    if kind != "open":
        screenctl.in_view(app)
    at = screenctl.place_of(app, step or {}) if step is not None else (None, None)
    overlay.action(*at, text or f"Pressing {''.join(overlay.caps(keys))}", kind, keys, app)


from . import screenctl  # noqa: E402,F401  (its tools: seeing the screen and using the pointer)
