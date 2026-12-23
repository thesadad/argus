// What Argus asks you while it works, and the steps it takes: the same in the bar and in the island (Mac app).
window.ArgusAsk = (() => {
  "use strict";
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  const post = (url, body) => fetch(url, { method: "POST", headers: { "content-type": "application/json", "x-argus": "1" }, body: JSON.stringify(body) });
  const label = (t) => (typeof window.toolLabel === "function" ? window.toolLabel(t) : String(t || "").replace(/_/g, " "));
  const args = (ev) => { try { return JSON.parse(ev.args) || {}; } catch (e) { return {}; } };

  // "TextEdit: type milk", so you can follow what happens step by step.
  function stepText(ev) {
    const o = ev.name === "desktop_do" ? args(ev) : {};
    return o.app ? `${o.app}: ${String(o.steps).split("\n").join(" · ").slice(0, 90)}` : "";
  }

  // Code or a longer text that would go into an app: shown before you allow it, with what in it can reach further than that app.
  function codeOf(ev) {
    const a = args(ev), s = a.steps, t = Array.isArray(s) ? s.map((x) => x.text || "").join("\n") : "";
    const script = ev.tool === "app_script" ? String(a.script || "") : "";
    const uses = /^Argus wants to run code in [\s\S]+?\(([^()]+)\)(?: after reading [\s\S]+)?$/.exec(ev.reason || "");
    const after = / after reading outside content/.test(ev.reason || "") ? [el("div", "why", "I’ve read something others wrote for this, so check it first.")] : [];
    return [...after, ...(uses ? [el("div", "why", `It uses: ${uses[1]}`)] : []), ...(script || t.includes("\n") ? [el("pre", "bar-code", (script || t).slice(0, 4000))] : [])];
  }

  // One question. `answered` is called once, when you or the clock decided. `said`: the question itself is shown elsewhere already.
  // Returns { el, focus(), answer(allow, how), closed(allow) }.
  function card(ev, answered = () => {}, said = false) {
    const box = el("div", "bar-ask"), acts = el("div", "acts"), access = ev.tool === "desktop_access", plan = ev.tool === "propose_plan";
    const why = el("div", "why", ev.reason || "");
    const yes = el("button", "bar-btn primary", access ? "Set up" : plan ? "Approve plan" : said ? "Yes" : "Allow"); // "May I press Send in Mail?" – "Yes"
    const no = el("button", "bar-btn", access ? "Not now" : plan ? "Not this plan" : said ? "No" : "Don't allow");
    let open = true;
    box.dataset.id = ev.id;
    function close(said) { if (!open) return; open = false; acts.replaceChildren(el("span", "bar-hint", said)); answered(); }
    const me = { id: ev.id, ev, el: box, focus: () => yes.focus(), get open() { return open; },
      closed: (allow) => close(allow ? "Allowed." : "Not allowed (no answer in time)."),
      async answer(allow, how = {}) { // how: {always, spoken}
        if (!open) return true;
        if (access && allow) { // macOS asks you now. The question stays open: Argus goes on by itself once it's allowed.
          yes.disabled = true;
          await post("/api/desktop/setup", {}).catch(() => {});
          yes.disabled = false; yes.textContent = "Open System Settings again";
          why.textContent = "Turn on Argus in System Settings, and I’ll go on by myself. Not in the list? Press + and choose Argus.";
          return true;
        }
        const r = await post("/api/approve", Object.assign({ id: ev.id, allow }, how)).then((x) => x.json()).catch(() => ({})); // it expires by itself
        if (r.error && how.spoken) return false;
        close(access ? "Not now." : how.always ? "Argus now works in your apps on its own." : allow ? "Allowed." : "Not allowed.");
        return true;
      } };
    if (said && !plan) box.append(...(access ? [why] : codeOf(ev)));
    else if (access) box.append(el("b", "", "Let Argus work in your apps"), why);
    else if (plan) {
      const o = args(ev), ol = el("ol", "plan-steps");
      (o.steps || []).forEach((s) => ol.appendChild(el("li", "", String(s))));
      box.append(el("b", "", o.goal ? `Plan: ${o.goal}` : "Argus has a plan"), ol,
        el("div", "why", `Apps: ${(o.apps || []).join(", ")} · Sends, buys or deletes: ${o.will_send || "nothing"}. Approve once; sending, buying and deleting still ask.`));
    } else box.append(el("b", "", ev.tool === "use_claude_for_apps" ? "Use Claude for app work?" : `Allow: ${label(ev.tool)}?`), why, ...codeOf(ev));
    yes.onclick = () => me.answer(true); no.onclick = () => me.answer(false);
    acts.append(yes);
    if (ev.each_step) { const all = el("button", "bar-btn", "Allow, and don't ask again"); all.onclick = () => me.answer(true, { always: true }); acts.append(all); }
    acts.append(no); box.append(acts);
    return me;
  }

  // The same question said out loud: "Argus wants to press "Send" in Mail (…)" -> "May I press "Send" in Mail?"
  function question(ev) {
    if (ev.tool === "desktop_access") {
      const o = args(ev), whose = o.app ? `${o.app}'s window` : "the app's window";
      return o.need === "screen" ? "macOS has to let me see your windows once. Shall I open the setup?"
        : "macOS has to let me into your apps first. That's only once. Shall I open the setup?";
    }
    if (ev.tool === "use_claude_for_apps") return "May I use Claude for this? What the window shows then goes to Anthropic.";
    if (ev.tool === "propose_plan") return `I have a plan with ${(args(ev).steps || []).length} steps. It's on screen. Shall I go ahead?`;
    const m = /^Argus wants to ([\s\S]+)$/.exec(ev.reason || "");
    let what = m ? m[1].replace(/ \(?after reading outside content[\s\S]*$/, "").replace(/\s*\([^()]*\)\s*$/, "").replace(/\bcmd\+/gi, "Command ").replace(/\s+/g, " ").trim() : `use “${label(ev.tool)}”`;
    if (what.length > 140) what = `${what.slice(0, 120).replace(/\s+\S*$/, "")} and so on`;
    return `May I ${what}?`;
  }
  return { el, post, label, stepText, card, question };
})();
