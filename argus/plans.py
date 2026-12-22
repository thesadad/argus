"""Plan first, then do.

For a task with several steps in desktop apps, Argus first shows a numbered plan: the goal, the steps, the apps it
will use and anything it will send, buy or delete. You approve it once. After that, the plan's ordinary steps in
those apps run without asking again, so a 20-step task is one OK, not twenty.

What a plan never covers (these still ask, every time):
  * anything that sends, buys, pays, deletes or publishes (desktopctl / screenctl flag those buttons and keys);
  * typing after Argus has read outside content (possible prompt injection);
  * apps the plan didn't name;
  * replacing an existing file with media_run;
  * scripts in creative apps and project commands (they run with your permissions), email, MCP tools, code.

A plan lasts for the message it was made for (a new message from you needs a new plan), at most 30 minutes and
80 actions.
"""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, field

from .skills import skill

TTL = 30 * 60
MAX_ACTIONS = 80
COVERED_DESKTOP = {"desktop_click", "desktop_type", "desktop_key", "desktop_menu", "desktop_open", "desktop_do",
                   "desktop_click_at"}
ALIASES = {"imagemagick": "magick", "image magick": "magick", "convert": "magick", "sox": "sox", "ffmpeg": "ffmpeg"}


@dataclass
class Plan:
    goal: str
    steps: list[str]
    apps: set[str]
    sends: str = ""
    at: float = field(default_factory=time.time)
    used: int = 0

    def active(self) -> bool:
        return time.time() - self.at < TTL and self.used < MAX_ACTIONS


def _norm(app: str) -> str:
    a = re.sub(r"\s+", " ", str(app or "")).strip().lower()
    a = re.sub(r"\.app$", "", a)
    return ALIASES.get(a, a)


def parse(args_json: str) -> Plan | None:
    try:
        a = json.loads(args_json or "{}")
    except json.JSONDecodeError:
        return None
    if not isinstance(a, dict):
        return None
    steps = [str(s).strip()[:300] for s in (a.get("steps") or []) if str(s).strip()][:40]
    apps = {_norm(x) for x in (a.get("apps") or []) if _norm(x)}
    if not steps or not apps:
        return None
    return Plan(goal=str(a.get("goal") or "").strip()[:300], steps=steps, apps=apps,
                sends=str(a.get("will_send") or "").strip()[:300])


def describe(args_json: str) -> str:
    p = parse(args_json)
    if not p:
        return "propose a plan (it has no steps or apps, so it can't be approved)"
    lines = [f"follow this plan{': ' + p.goal if p.goal else ''}"]
    lines += [f"{i}. {s}" for i, s in enumerate(p.steps, 1)]
    lines.append("Apps: " + ", ".join(sorted(p.apps)))
    lines.append("Sends, buys or deletes: " + (p.sends or "nothing"))
    lines.append("Steps in these apps won't ask again. Anything that sends, buys or deletes still asks.")
    return "\n".join(lines)


def covers(plan: Plan | None, tool: str, args_json: str, tainted: bool, seen: dict | None = None) -> str:
    """Why an approved plan covers this action ("" if it doesn't). Never acts. `seen`: as in security.decide."""
    if not plan or not plan.active():
        return ""
    try:
        args = json.loads(args_json or "{}")
    except json.JSONDecodeError:
        return ""
    if not isinstance(args, dict):
        return ""
    if tool in COVERED_DESKTOP:
        app = _norm(args.get("app"))
        if app not in plan.apps:
            return ""
        from . import desktopctl

        r = seen["review"] if seen and "review" in seen else desktopctl.review(tool, args_json, tainted)
        if r is not None:  # a send/delete button, a risky key, typing after outside content
            return ""
        return f"part of the plan you approved ({app})"
    if tool == "media_run":
        prog = _norm(args.get("program"))
        if prog not in plan.apps or args.get("overwrite") or tainted:
            return ""
        from . import bridges

        r = bridges.review(tool, args_json, tainted)
        return f"part of the plan you approved ({prog})" if r and r[0] == "ask" else ""
    return ""


@skill
def propose_plan(goal: str, steps: list, apps: list, will_send: str = "") -> str:
    """Before a task with several actions in desktop apps (desktop_* tools) or media edits (media_run), show the user
    a short numbered plan and wait for their OK. Once approved, the plan's ordinary steps in the named apps run
    without asking again; anything that sends, buys, pays, deletes or publishes still asks. Keep steps concrete
    ("Open report.key in Keynote", "Export as PDF to ~/Desktop/report.pdf"). Don't use it for a single action.

    Args:
        goal: the task in one line
        steps: the steps, in order, one short sentence each
        apps: every app or tool the plan uses, e.g. ["Keynote", "Finder"] or ["ffmpeg"]
        will_send: anything that will be sent, bought, paid, deleted or published, or empty for nothing
    """
    n = len([s for s in steps or [] if str(s).strip()])
    from . import desktopctl

    where = f"{n} steps in {', '.join(str(a) for a in apps)}"
    alone = desktopctl.works_alone()  # you let Argus work without asking each step: the plan shows, nothing waits
    head = (f"Plan shown to the user ({where}); they let Argus work without asking each step" if alone
            else f"The user approved the plan ({where})")
    if os.environ.get("ARGUS_PLAN_HANDOFF") == "1":  # Claude Code: a faster model carries it out (agent.action_model)
        return (head + ". Don't start the steps yourself: end your turn now with one short line saying you're "
                "starting. Argus carries out the steps right after this, with a faster model.")
    return (head + (", so go ahead now" if alone else ". Do the steps now without asking again") +
            ", each app's steps in one desktop_do call where you can; steps that send, buy, pay, delete or publish "
            "will still ask. If something unexpected comes up that the plan didn't cover, stop and tell the user.")


PROMPT = """## Desktop tasks
When a task needs several actions in desktop apps (desktop_* tools) or media edits (media_run), call propose_plan
first with concrete numbered steps, the apps, and anything you'll send, buy or delete. After the user approves, do the
steps without asking them again (sending, buying and deleting still asks by itself), each app's steps in one desktop_do
call where you can (open a document, keys, typing, menu items). Prefer exact tools over clicking:
media_run for video, audio and images; app_script for Blender, Photoshop and DaVinci Resolve; make documents with the
document tools and open them with desktop_open(app, file=...). After acting, check the result (desktop_read or
desktop_look) before saying it's done."""
