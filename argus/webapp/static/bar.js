// The Argus bar: opened from any app with a hotkey (desktop app). "Show me" = Argus points on screen and you click;
// "Do it" = Argus does it, asking first where it matters. Answers stream from /api/chat like the main chat.
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const inp = $("b-in"), out = $("b-out"), ctx = $("b-ctx"), foot = $("b-foot"), stopB = $("b-stop"), eye = $("b-eye"),
    card = $("b-card"), keys = $("b-keys");
  const api = () => (window.pywebview && window.pywebview.api) || null;
  const params = new URLSearchParams(location.search);
  const transparent = !!params.get("t");
  if (transparent) document.body.classList.add("t");
  const MAX_AUTO = 15; // "Show me" follows your clicks for at most this many steps in a row

  let mode = localStorage.getItem("argus-bar-mode") === "show" ? "show" : "do";
  let info = { front_app: params.get("app") || "", hotkey: "" }, desk = null;
  let cid = null, busy = false, pending = 0, autoSteps = 0, lastFollowed = null, ctrl = null;
  let answer = null, answerText = "", status = null;

  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  const post = (url, body) => fetch(url, { method: "POST", headers: { "content-type": "application/json", "x-argus": "1" }, body: JSON.stringify(body) });
  const label = (t) => (typeof window.toolLabel === "function" ? window.toolLabel(t) : String(t || "").replace(/_/g, " "));
  const prettyKey = (k) => String(k || "").split("+").map((p) => ({ cmd: "⌘", ctrl: navigator.platform.startsWith("Mac") ? "⌃" : "Ctrl+", alt: navigator.platform.startsWith("Mac") ? "⌥" : "Alt+", shift: navigator.platform.startsWith("Mac") ? "⇧" : "Shift+", space: "Space" }[p] || p.toUpperCase())).join("");

  function grow() {
    const a = api();
    if (a) a.grow(Math.ceil(card.offsetHeight + (transparent ? 22 : 0)));
  }
  new ResizeObserver(grow).observe(card);

  function setMode(m) {
    mode = m;
    localStorage.setItem("argus-bar-mode", m);
    document.querySelectorAll(".seg button").forEach((b) => { const on = b.dataset.mode === m; b.classList.toggle("on", on); b.setAttribute("aria-checked", String(on)); });
    const app = info.front_app;
    inp.placeholder = m === "show" ? (app ? `What do you want to do in ${app}? Argus will point the way` : "What do you want to do? Argus will point the way")
      : (app ? `What should Argus do in ${app}?` : "What should Argus do?");
    renderCtx();
  }

  function renderCtx() {
    ctx.replaceChildren();
    if (info.front_app) ctx.append(el("span", "chip", info.front_app));
    let hint = mode === "show" ? "Argus points, you click. It shows the next step when you do." : "Argus does it and asks before anything that sends, buys or deletes.";
    if (desk && !desk.enabled) hint = "App control is off: turn it on in Argus → Settings → Desktop apps to let Argus see this window.";
    else if (desk && !desk.screen && mode === "show") hint = "Turn on “screen and pointer” in Settings → Desktop apps so Argus can point at things.";
    ctx.append(el("span", "", hint));
    keys.replaceChildren();
    if (info.hotkey && info.hotkey !== "off") { keys.append(el("kbd", "", prettyKey(info.hotkey))); keys.append(" opens · "); }
    keys.append(el("kbd", "", "Tab")); keys.append(" switches · "); keys.append(el("kbd", "", navigator.platform.startsWith("Mac") ? "⌘M" : "Ctrl+M")); keys.append(" talk · "); keys.append(el("kbd", "", "Esc")); keys.append(" closes");
  }

  async function loadDesk() {
    try { const r = await fetch("/api/desktop/status", { cache: "no-store" }); if (r.ok) desk = await r.json(); } catch (e) { /* offline */ }
    renderCtx();
  }

  function setBusy(on) {
    busy = on;
    eye.classList.toggle("busy", on);
    stopB.hidden = !on;
    inp.disabled = on;
    if (!on) inp.focus();
  }

  function renderAnswer() {
    if (!answer) return;
    answer.replaceChildren(...answerText.replace(/\*\*/g, "").split(/\n{2,}/).filter((p) => p.trim()).map((p) => el("p", "", p.trim())));
  }

  function setStatus(text, blocked) {
    if (!status) { status = el("div", "bar-step"); out.appendChild(status); }
    status.className = "bar-step" + (blocked ? " blocked" : "");
    status.textContent = text;
  }

  function approvalCard(ev) {
    pending++;
    const a = api(); if (a) a.show();
    const box = el("div", "bar-ask");
    if (ev.tool === "propose_plan") {
      let o = {}; try { o = JSON.parse(ev.args) || {}; } catch (e) { /* shown as text */ }
      const ol = el("ol", "plan-steps"); (o.steps || []).forEach((s) => ol.appendChild(el("li", "", String(s))));
      box.append(el("b", "", o.goal ? `Plan: ${o.goal}` : "Argus has a plan"), ol,
        el("div", "why", `Apps: ${(o.apps || []).join(", ")} · Sends, buys or deletes: ${o.will_send || "nothing"}. Approve once; sending, buying and deleting still ask.`));
    } else box.append(el("b", "", ev.tool === "use_claude_for_apps" ? "Use Claude for app work?" : `Allow: ${label(ev.tool)}?`), el("div", "why", ev.reason || ""), ...codeOf(ev));
    const acts = el("div", "acts"), yes = el("button", "bar-btn primary", ev.tool === "propose_plan" ? "Approve plan" : "Allow"), no = el("button", "bar-btn", ev.tool === "propose_plan" ? "Not this plan" : "Don't allow");
    const answer = async (allow) => {
      acts.replaceChildren(el("span", "bar-hint", allow ? "Allowed." : "Not allowed."));
      pending = Math.max(0, pending - 1);
      try { await post("/api/approve", { id: ev.id, allow }); } catch (e) { /* the request expires by itself */ }
    };
    yes.onclick = () => answer(true); no.onclick = () => answer(false);
    acts.append(yes, no); box.append(acts);
    box.dataset.id = ev.id;
    out.appendChild(box);
    yes.focus();
  }

  // Code or a longer text that would go into an app: shown before you allow it.
  function codeOf(ev) {
    try { const s = JSON.parse(ev.args).steps; const t = Array.isArray(s) ? s.map((x) => x.text || "").join("\n") : ""; return t.includes("\n") ? [el("pre", "bar-code", t.slice(0, 4000))] : []; } catch (e) { return []; }
  }

  // "TextEdit: type milk", so you can follow what happens step by step.
  function stepText(ev) {
    if (ev.name !== "desktop_do") return "";
    try { const o = JSON.parse(ev.args); return o.app ? `${o.app}: ${String(o.steps).split("\n").join(" · ").slice(0, 90)}` : ""; } catch (e) { return ""; }
  }

  function handle(ev) {
    switch (ev.type) {
      case "conversation": cid = ev.id; break;
      case "text": answerText += ev.text; renderAnswer(); break;
      case "tool_call": setStatus(stepText(ev) || `${label(ev.name)}…`); break;
      case "tool_result": if (status) status.textContent = label(ev.name); break;
      case "blocked": setStatus(ev.reason || "Blocked", true); break;
      case "approval": approvalCard(ev); break;
      case "approval_done": {
        const box = out.querySelector(`.bar-ask[data-id="${ev.id}"] .acts`);
        if (box && box.querySelector("button")) { box.replaceChildren(el("span", "bar-hint", ev.allow ? "Allowed." : "Not allowed (no answer in time).")); pending = Math.max(0, pending - 1); }
        break;
      }
      case "error": out.appendChild(el("div", "bar-err", ev.text)); break;
      default: break;
    }
    grow();
  }

  async function send(text, quiet, spoken) {
    text = String(text || "").trim();
    if (!text || busy) return "";
    if (!quiet) autoSteps = 0;
    setBusy(true);
    out.hidden = false; foot.hidden = false;
    if (!cid) out.replaceChildren();
    if (status) { status.remove(); status = null; }
    out.appendChild(el("div", "bar-msg-you", quiet ? "✓ Done. Next step…" : text));
    answer = el("div", "bar-answer"); answerText = ""; out.appendChild(answer);
    inp.value = "";
    ctrl = new AbortController();
    try {
      const r = await fetch("/api/chat", { method: "POST", signal: ctrl.signal, headers: { "content-type": "application/json", "x-argus": "1" },
        body: JSON.stringify({ message: text, conversation_id: cid, bar: true, mode, front_app: info.front_app }) });
      if (r.status === 401) throw new Error("Open Argus and sign in first.");
      if (!r.ok) { const j = await r.json().catch(() => ({})); throw new Error(j.error || `Argus answered ${r.status}`); }
      const reader = r.body.getReader(), dec = new TextDecoder();
      let buf = "";
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        let i;
        while ((i = buf.indexOf("\n")) >= 0) {
          const line = buf.slice(0, i).trim(); buf = buf.slice(i + 1);
          if (line) { try { handle(JSON.parse(line)); } catch (e) { /* a partial line */ } }
        }
      }
    } catch (e) {
      if (e.name !== "AbortError") out.appendChild(el("div", "bar-err", e.message || String(e)));
    } finally {
      if (status) { status.remove(); status = null; }
      if (mode === "show" && answerText && autoSteps < MAX_AUTO) out.appendChild(el("div", "bar-hint", "Click where the pointer shows. Argus shows the next step when you do."));
      setBusy(false);
      grow();
      if (spoken && answerText && !(live && live.on) && window.ArgusVoice) window.ArgusVoice.speak(answerText);
    }
    return answerText;
  }

  // ---- voice: push-to-talk and live mode
  const micB = $("b-mic"), liveB = $("b-live");
  let rec = null, live = null;
  function micState(s) {
    micB.classList.toggle("on", s === "listening");
    micB.classList.toggle("wait", s === "thinking");
    micB.setAttribute("aria-pressed", String(s === "listening"));
    if (s === "listening") inp.placeholder = "Listening… pause when you're done";
    else if (s === "thinking") inp.placeholder = "Turning your words into text…";
    else setMode(mode);
  }
  async function talk() {
    if (!window.ArgusVoice) return;
    if (rec && rec.active) { rec.stop(); return; }
    window.ArgusVoice.hush();
    ready();
    rec = new window.ArgusVoice.Recorder({ onPhase: micState, onLevel: (l) => micB.style.setProperty("--lvl", l.toFixed(2)) });
    try {
      const r = await rec.start();
      micState("idle");
      if (r.stop) { if (busy) stopB.onclick(); return; }
      if (!r.text) return;
      if (busy) { inp.value = r.text; return; }
      send(r.text, false, true);
    } catch (e) {
      micState("idle");
      out.hidden = false; out.appendChild(el("div", "bar-err", e.message || String(e))); grow();
    }
  }
  micB.onclick = talk;
  async function toggleLive() {
    if (!window.ArgusVoice) return;
    if (live && live.on) { live.stop(); return; }
    live = new window.ArgusVoice.Live({
      frontApp: () => info.front_app,
      runTask: async (task, m) => { if (m && m !== mode) setMode(m); while (busy) await new Promise((r) => setTimeout(r, 300)); return (await send(task)) || "Done."; },
      stopTask: async () => { if (busy) await stopB.onclick(); },
      onState: (s) => { liveB.classList.toggle("on", s !== "off"); liveB.setAttribute("aria-pressed", String(s !== "off"));
        liveB.textContent = { off: "Live", connecting: "Connecting…", listening: "Live · listening", hearing: "Live · hearing you", thinking: "Live · thinking", working: "Live · Argus is on it" }[s] || "Live"; },
      onSaid: (who, text) => { if (who === "error") { out.hidden = false; out.appendChild(el("div", "bar-err", text)); grow(); } },
    });
    try { await live.start(); } catch (e) { out.hidden = false; out.appendChild(el("div", "bar-err", e.message || String(e))); grow(); }
  }
  liveB.onclick = toggleLive;
  if (window.ArgusVoice) window.ArgusVoice.settings().then((c) => { liveB.hidden = !c.live; });

  // Follow along: when you click the pointer Argus showed, ask for the next step (even with the bar closed).
  async function follow() {
    let since = -1;
    for (;;) {
      try {
        const r = await fetch(`/api/overlay?since=${since}`, { cache: "no-store" });
        if (!r.ok) throw new Error(String(r.status));
        const st = await r.json();
        since = st.v;
        if (lastFollowed === null) lastFollowed = st.followed;
        if (st.followed > lastFollowed) {
          lastFollowed = st.followed;
          if (mode === "show" && cid && !busy && autoSteps < MAX_AUTO) { autoSteps++; send("Done. What's next?", true); }
        }
        const a = api(); if (a) a.step_aside(!!st.acting);
      } catch (e) {
        since = -1;
        await new Promise((res) => setTimeout(res, 3000));
      }
    }
  }

  function hide(giveBack) { const a = api(); if (a) a.hide(giveBack); }

  // Get the model for app work ready while you type or talk.
  function ready() { if (mode === "do" && !busy) post("/api/desktop/ready", {}).catch(() => {}); }

  window.barOpened = (i) => {
    ready();
    info = Object.assign(info, i || {});
    setMode(mode);
    loadDesk();
    inp.disabled = busy;
    inp.focus(); inp.select();
    grow();
  };

  inp.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); send(inp.value); }
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { e.preventDefault(); if (rec && rec.active) rec.stop(); else if (live && live.on) live.stop(); else hide(true); }
    else if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "m") { e.preventDefault(); talk(); }
    else if (e.key === "Tab" && !e.shiftKey && document.activeElement === inp) { e.preventDefault(); setMode(mode === "show" ? "do" : "show"); }
  });
  document.querySelectorAll(".seg button").forEach((b) => (b.onclick = () => { setMode(b.dataset.mode); inp.focus(); }));
  stopB.onclick = async () => {
    if (cid) { try { await post("/api/stop", { conversation_id: cid }); } catch (e) { /* stopping anyway */ } }
    if (ctrl) ctrl.abort();
  };
  $("b-new").onclick = () => { cid = null; autoSteps = 0; out.replaceChildren(); out.hidden = true; foot.hidden = true; post("/api/overlay/clear", {}).catch(() => {}); inp.focus(); grow(); };
  $("b-open").onclick = () => { const a = api(); if (a) a.open_main(cid || ""); else window.open("/", "_blank"); };
  // Clicking into another app closes the bar when Argus isn't working or waiting for you (the pointer stays up).
  window.addEventListener("blur", () => { setTimeout(() => { if (!busy && !pending && !document.hasFocus()) hide(false); }, 150); });
  window.addEventListener("pywebviewready", () => { const a = api(); if (a) a.info().then((i) => { info = Object.assign(info, i || {}); setMode(mode); }); });

  setMode(mode);
  loadDesk();
  follow();
})();
