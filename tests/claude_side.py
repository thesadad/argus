"""The other half of Argus when Claude Code is the brain: its MCP server, in a process of its own, on a stand-in
desktop. test_two_processes.py starts it and sends one JSON request per line; each gets one JSON answer."""
import asyncio
import json
import sys

from argus import desktopctl, mcp_server, screenctl
from test_outcomes import FakeDesk
from test_screenctl import FakeScreen


class Desk(FakeDesk):
    button = "Send"  # what the control [0.1] says

    def call(self, op, **args):
        out = super().call(op, **args)
        if op == "read":
            out["items"][1]["name"] = self.button
        return out


class Screen(FakeScreen):
    spot = "New Note"  # what is under (300, 150)

    def at(self, x, y):
        what = super().at(x, y)
        return {**what, "label": self.spot} if what["label"] == "New Note" else what


desk, screen = Desk(), Screen()
desktopctl.backend = lambda: desk
screenctl._PLATFORM, screenctl._awake = screen, lambda: None
server = mcp_server.build_server()


def call(name, args):
    out = asyncio.run(server.call_tool(name, args))
    return "".join(getattr(c, "text", "<picture>") for c in getattr(out, "content", out))


for line in sys.stdin:
    r = json.loads(line)
    if "claude" in r:  # as Claude Code does it: the permission prompt first, then the tool
        prompt = json.loads(call("approve_tool_use", {"tool_name": "mcp__argus__" + r["claude"], "input": r["args"]}))
        screen.spot = r.get("spot_then", screen.spot)  # the window changes between your yes and the step
        said = call(r["claude"], r["args"]) if prompt["behavior"] == "allow" else prompt["message"]
    else:
        said = call(r["tool"], r["args"])
    pressed = [a["element"] for op, a in desk.calls if op == "click"] + [e[1:3] for e in screen.events if e[0] == "down"]
    print(json.dumps({"said": said, "pressed": pressed}), flush=True)
