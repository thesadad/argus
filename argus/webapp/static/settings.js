"use strict";
/* Argus Settings: everything you set up once, in one place. The engine (goals, watches, evidence, the knowledge
   graph, learning, models, desktop apps, the browser) runs by itself; this is where you tune it.
   Reuses the panels from autopilot.js (apModels, apLearning, apMemory, apEvidence, apFactory, apApps, apWatches)
   and helpers from app.js / team.js (h, icon, api, toast, modal, pageHead, switchEl, openCompany, openDrawer). */

// On small screens Settings is a list, and a section opens full screen with a back button (SET.detail).
const SET = { sec: store.get("setSec", "general"), detail: false };
const SET_SECTIONS = [
  ["You", [["general", "General", "user"], ["company", "Company and connections", "building"], ["security", "Security and privacy", "shield"], ["people", "People", "users"], ["pages", "Shared pages", "globe"]]],
  ["Engine", [["briefing", "Daily briefing", "sun"], ["models", "Models", "cpu"], ["learning", "Learning", "brain"],
    ["memory", "Memory", "search"], ["knowledge", "Knowledge graph", "share"], ["evidence", "Evidence", "shield"],
    ["watches", "Watches", "radar"]]],
  ["Abilities", [["mcp", "Connected apps", "plug"], ["skills", "Skills", "sparkles"], ["browser", "Browser", "globe"], ["browserapi", "Browser API", "code"], ["apps", "Desktop apps", "monitor"], ["tools", "Projects and tools", "layers"], ["voice", "Voice", "mic"]]],
];

function settingsOpen(sec) {
  SET.sec = sec; SET.detail = true; store.set("setSec", sec);
  if (T.view === "settings") renderSettings().then(() => { $("page").scrollTop = 0; }); else showView("settings");
}
function settingsHome() { SET.detail = false; if (T.view === "settings") renderSettings(); else showView("settings"); }
window.settingsHome = settingsHome;
window.settingsOpen = settingsOpen;

// Members and viewers get their own account page only: everything else is for the owner and admins (the server refuses it too).
const MEMBER_SECTIONS = [["You", [["account", "My account", "user"]]]];
const isManager = () => ["owner", "admin"].includes((S.state?.me || { role: "owner" }).role);

async function renderSettings(soft) {
  AP.host = renderSettings;
  const sections = isManager() ? SET_SECTIONS : MEMBER_SECTIONS;
  if (!sections.some(([, i]) => i.some(([k]) => k === SET.sec))) SET.sec = sections[0][1][0][0];
  const fn = SET_FN[SET.sec] || SET_FN.general;
  const body = await fn(soft);
  if (body === null || T.view !== "settings") return;
  const nav = h("nav", { class: "set-nav" }, ...sections.map(([group, items]) => h("div", { class: "set-group" },
    h("div", { class: "set-group-t", text: group }),
    ...items.map(([k, l, ic]) => h("button", { class: "set-item" + (SET.sec === k ? " active" : ""), onclick: () => settingsOpen(k) }, icon(ic, "sm"), h("span", { text: l }))))));
  const title = sections.flatMap(([, i]) => i).find(([k]) => k === SET.sec)?.[1] || "Settings";
  $("page").replaceChildren(h("div", { class: "page-inner" }, pageHead("Settings", "How Argus works for you. The engine runs by itself; tune it here."),
    h("div", { class: "set-grid" + (SET.detail ? " detail" : "") }, nav, h("div", { class: "set-body" },
      h("button", { class: "set-back", onclick: () => { settingsHome(); $("page").scrollTop = 0; } }, icon("back", "sm"), "Settings"),
      h("h2", { class: "set-title", text: title }), body))));
}
window.renderSettings = renderSettings;

const setRow = (title, text, ...right) => h("div", { class: "set-row" }, h("div", { class: "set-row-t" }, h("b", { text: title }), text ? h("small", { class: "muted", text }) : null), h("div", { class: "set-row-r" }, ...right));
const setBtn = (label, ic, fn, primary) => h("button", { class: "btn small " + (primary ? "primary" : "ghost"), onclick: fn }, ic ? icon(ic, "sm") : null, label);

const mb = (n) => (n >= 1000 ? `${(n / 1000).toFixed(1)} GB` : `${n} MB`);
// Which model turns your voice into text now, and whether a better one is there for the taking.
function speechModel(d) {
  const name = (n) => (n ? n[0].toUpperCase() + n.slice(1) : "");
  const g = d.getting, now = `In use: ${name(d.model)}, an open Whisper model that runs on this computer.`;
  if (g && g.error) return `${now} The download of ${name(g.name)} stopped: ${g.error}`;
  if (g) return `${now} Getting ${name(g.name)}: ${g.mb} of ${g.of} MB…`;
  if (d.better) return `${now} ${name(d.better)} makes fewer than half as many mistakes and is still quick on this computer.`;
  return `${now} Bigger ones understand names, accents and noise better, but are slower without a fast graphics chip.`;
}

const SET_FN = {
  async general() {
    const theme = document.documentElement.dataset.theme;
    return h("div", {},
      setRow("Profile", "Your name, timezone, how you like answers. Argus and your teammates use it.", setBtn("Open", "user", () => openDrawer("profile"))),
      setRow("Memory and notes", "What Argus remembers about you, and your own notes and documents.", setBtn("Memory", "bookmark", () => openDrawer("memory")), setBtn("Notes", "book", () => openDrawer("notes"))),
      setRow("Theme", null, switchEl(theme !== "light", (v) => applyTheme(v ? "dark" : "light")), h("span", { class: "muted small", text: "Dark" })),
      setRow("Menu", "Choose which pages are in the sidebar, and add your own chats, teammates or project boards.", setBtn("Customize menu", "sliders", () => openMenuEditor())),
      await setUpdates(),
      setRow("Engine pages", "The full views behind the engine, if you want them.", setBtn("Autopilot", "radar", () => showView("autopilot")), setBtn("Graph", "share", () => showView("graph")), setBtn("Browser", "globe", () => showView("browser"))));
  },
  async company() {
    return h("div", {},
      setRow("Company", "What you sell, to whom, your tone and goals. Every teammate reads it.", setBtn("Edit", "building", () => openCompany("company"))),
      setRow("Email", "The mailbox your Inbox Manager reads and sends from (always after your OK).", setBtn("Set up", "mail", () => openCompany("email"))),
      setRow("Connections", "GitHub, Stripe, Slack, your calendar, Reddit, X, Facebook and Instagram.", setBtn("Open", "plug", () => openCompany("connections"))),
      setRow("Team settings", "Brain, how much your team may do alone, notifications, the 24/7 service.", setBtn("Open", "sliders", () => openCompany("team"))));
  },
  async security() {
    const d = await api("/api/security/key");
    const key = h("select", { class: "input ap-time" }, h("option", { value: "keyring", text: "Keychain (asks for your password after updates)" }), h("option", { value: "file", text: "Protected file (never asks)" }));
    key.value = d.backend || "keyring";
    key.onchange = async () => {
      if (key.value === "file" && !confirm("Keep the key in a protected file in your Argus folder instead of the keychain? Argus won't ask for your password any more. Anyone who can read your Argus folder as you (or a backup of it) could then decrypt it, so keep FileVault on.")) { key.value = d.backend; return; }
      const r = await api("/api/security/key", { method: "POST", body: { backend: key.value } });
      toast(r.error || "Saved", !!r.error); T.sig.x = ""; renderSettings();
    };
    return h("div", {},
      setRow("Where the data key lives", d.backend === "keyring"
        ? "Your data is encrypted with a key in the macOS keychain, in an item Argus created itself, so macOS doesn't ask for your password when Argus opens. After an update macOS asks once (press Allow), because the app isn't signed with a paid Apple certificate yet."
        : "Your data is encrypted with a key in a protected file (only your user account can read it).", key),
      setRow("Security and privacy", "Sandbox, approvals, what leaves your computer, the audit log.", setBtn("Open", "shield", () => openSecurity())));
  },
  async briefing() {
    const d = await api("/api/briefing");
    const st = d.settings;
    const patch = async (body) => { const r = await api("/api/briefing", { method: "PATCH", body }); toast(r.error || "Saved", !!r.error); };
    const time = h("input", { class: "input ap-time", type: "time", value: st.time, onchange: (e) => patch({ time: e.target.value }) });
    const day = h("select", { class: "input ap-time", onchange: (e) => patch({ weekly_day: e.target.value }) }, h("option", { value: "", text: "No weekly review" }),
      ...["mon", "tue", "wed", "thu", "fri", "sat", "sun"].map(x => h("option", { value: x, text: { mon: "Monday", tue: "Tuesday", wed: "Wednesday", thu: "Thursday", fri: "Friday", sat: "Saturday", sun: "Sunday" }[x] })));
    day.value = st.weekly_day || "";
    return h("div", {},
      setRow("Daily briefing", "Every morning: meetings with prep, what needs you, deadlines at risk, hot alerts. It's on the Board's Today tab.", switchEl(st.enabled, (v) => patch({ enabled: v }))),
      setRow("Time", null, time), setRow("Weekly review", "Adds the week's numbers on this day.", day),
      setRow("Notify me", "A notification when it's ready.", switchEl(st.notify, (v) => patch({ notify: v }))),
      setRow("Summary paragraph", "A short summary written by a private-routed model.", switchEl(st.summary, (v) => patch({ summary: v }))),
      setRow("Calendar", d.calendar ? "Connected." : "Connect your calendar's private iCal link for meetings and prep.", setBtn("Connections", "calendar", () => openCompany("connections"))),
      setRow("See today's briefing", null, setBtn("Open", "sun", () => boardTab("today"), true)));
  },
  models: (soft) => apModels(soft),
  learning: (soft) => apLearning(soft),
  memory: (soft) => apMemory(soft),
  evidence: (soft) => apEvidence(soft),
  watches: (soft) => apWatches(soft),
  apps: (soft) => apApps(soft),
  async tools() {
    const d = await api("/api/bridges");
    if (d.error) return h("p", { class: "muted", text: d.error });
    const save = async (patch) => { const r = await api("/api/bridges", { method: "PATCH", body: patch }); toast(r.error || "Saved", !!r.error); if (!r.error) renderSettings(true); };
    const list = (items, key, empty) => items.length ? h("div", { class: "set-list" }, ...items.map((x) => h("div", { class: "set-row" },
      h("div", { class: "set-row-t" }, h("code", { text: x })),
      h("div", { class: "set-row-r" }, setBtn("Remove", "x", () => save({ [key]: items.filter((y) => y !== x) })))))) : h("p", { class: "muted small", text: empty });
    const adder = (ph, key, items) => {
      const i = h("input", { class: "input", placeholder: ph, style: "flex:1" });
      const add = () => { const v = i.value.trim(); if (v) save({ [key]: [...items, v] }); };
      i.onkeydown = (e) => { if (e.key === "Enter") add(); };
      return h("div", { style: "display:flex;gap:8px;margin:6px 0 14px" }, i, setBtn("Add", "plus", add, true));
    };
    return h("div", {},
      h("p", { class: "muted", text: "Argus edits media and scripts creative apps with their own tools instead of clicking through them: one exact command instead of dozens of clicks. It asks before running one. If it may work in your apps without asking (Desktop apps), it asks only when a file would be replaced or a script could reach outside its app." + (d.sandbox ? " Media tools and Blender run in a sandbox with no network that can read only the files named and write only the output." : "") }),
      h("h3", { class: "set-sub", text: "Tools on this computer" }),
      ...d.tools.map((t) => setRow(t.name, t.found ? null : "Install: " + t.install, h("span", { class: "small", style: "font-weight:600;color:var(" + (t.found ? "--ok" : "--muted") + ")", text: t.found ? "✓ Found" : "Missing" }))),
      h("h3", { class: "set-sub", text: "Project folders" }),
      h("p", { class: "muted small", text: "Argus can run build and test commands (npm test, pytest, cargo build…) in these folders and read the output. They run with your normal permissions, so each one asks first." }),
      list(d.projects, "projects", "No project folders yet."),
      adder("Full path, e.g. ~/code/my-app", "projects", d.projects),
      h("h3", { class: "set-sub", text: "Always allow" }),
      h("p", { class: "muted small", text: "Commands that may run in your project folders without asking, matched at the start (\"npm test\" allows \"npm test -- --watch=false\"). Argus asks again after it reads outside content." }),
      list(d.always, "always", "Nothing is always allowed."),
      adder("e.g. pytest or npm test", "always", d.always));
  },
  async voice() {
    const d = await api("/api/voice");
    const save = async (patch) => { const r = await api("/api/voice", { method: "PATCH", body: patch }); toast(r.error || "Saved", !!r.error); if (window.ArgusVoice) window.ArgusVoice.settings(true); renderSettings(true); };
    const sel = (opts, value, key) => { const e = h("select", { class: "input ap-time" }, ...opts.map(([v, t]) => h("option", { value: v, text: t }))); e.value = value; e.onchange = () => save({ [key]: e.value }); return e; };
    const stt = sel([["auto", "Automatic"], ["local", "On this computer"], ["cloud", "Your AI provider"]], d.stt, "stt");
    const where = d.local ? "Your voice never leaves this computer."
      : (d.local_missing || "On-device speech-to-text isn't available.") + (d.cloud ? ` Until then Argus uses your ${d.cloud} key.` : "");
    if (d.getting && !d.getting.error || d.wake && !d.wake_cant && !d.wake_on) setTimeout(() => { if (SET.sec === "voice" && T.view === "settings") renderSettings(true); }, 2000);
    const voices = window.speechSynthesis ? speechSynthesis.getVoices() : [];
    if (window.speechSynthesis && !voices.length) speechSynthesis.addEventListener("voiceschanged", () => { if (SET.sec === "voice" && T.view === "settings") renderSettings(true); }, { once: true });
    const vsel = h("select", { class: "input ap-time" }, h("option", { value: "", text: d.natural && d.natural.length ? `Most natural (${d.natural[0].name})` : "System default" }),
      ...(d.natural || []).map((v) => h("option", { value: v.id, text: `${v.name}, natural (${v.lang})` })),
      ...voices.filter((v) => !d.language || v.lang.toLowerCase().startsWith(d.language)).map((v) => h("option", { value: v.name, text: `${v.name} (${v.lang})` })));
    vsel.value = d.voice || ""; vsel.onchange = () => save({ voice: vsel.value });
    const lang = h("input", { class: "input ap-time", value: d.language || "", placeholder: "auto", maxlength: 3, style: "width:70px" });
    lang.onchange = () => save({ language: lang.value.trim() });
    return h("div", {},
      h("p", { class: "muted", text: "Press the mic (or ⌘M / Ctrl+M) in the chat or the Argus bar and speak. Argus starts when you've finished your sentence. Say “stop” to stop whatever it's doing." }),
      setRow("“Hey Argus”", d.wake_cant || "Say it in any app, and what you want. A small window shows what Argus does, tells you how it's going, and goes away again. The microphone stays on for this (macOS shows an orange dot), except while the screen is locked; the listening happens on this Mac. Closing Argus' window then keeps it running.",
        d.wake_cant ? null : switchEl(!!d.wake, (v) => save({ wake: v }))),
      d.wake && !d.wake_cant && !d.wake_on ? h("p", { class: d.wake_problem ? "small wake-bad" : "small muted", text: d.wake_problem || "“Hey Argus” is starting…" }) : null,
      d.wake_cant ? null : setRow("Your voice", d.taught ? `Argus learned how you say “Hey Argus” on ${new Date(d.taught.at * 1000).toLocaleDateString()}. No sound was kept.` : "Say “Hey Argus” three times and one sentence, so Argus knows how you sound.",
        setBtn(d.taught ? "Teach again" : "Teach Argus", "mic", () => window.openSetup("voice"), !d.taught),
        d.taught ? setBtn("Forget", "trash", async () => { await api("/api/voice/lesson", { method: "POST", body: { do: "forget" } }); renderSettings(true); }) : null),
      d.wake_cant ? null : setRow("Say how it's going", "After “Hey Argus”, Argus also says what it's working on. Off: it only shows it, and says the answer.", switchEl(!!d.updates, (v) => save({ updates: v }))),
      d.wake_cant ? null : setRow("Keep the conversation going", "After an answer, Argus listens for a few seconds more, so you can go on without “Hey Argus”. Say “thanks” or nothing to end it.", switchEl(!!d.follow, (v) => save({ follow: v }))),
      setRow("Speech to text", where, stt),
      d.local ? setRow("Speech model", speechModel(d), sel([["auto", "Best for this computer"], ...["large", "small", "base", "tiny"].map((n) => [n, `${n[0].toUpperCase()}${n.slice(1)} (${mb(d.models[n].mb)}${d.models[n].here ? "" : ", not downloaded"})`])], d.local_model, "local_model")) : null,
      d.better && !(d.getting && !d.getting.error) ? h("div", { class: "row gap" }, setBtn(`Get the better model (${mb(d.models[d.better].mb)})`, "download", async () => {
        const r = await api("/api/voice/model", { method: "POST", body: { name: d.better } }); if (r.error) toast(r.error, true); renderSettings(true); })) : null,
      setRow("Language", "A code like en, bn or de. Empty: Argus finds out, starting with the languages this computer is set to.", lang),
      setRow("Speak answers", "Read answers aloud after you talk to Argus, with your computer's own voices (nothing leaves it).", switchEl(!!d.speak, (v) => save({ speak: v }))),
      setRow("Voice", null, vsel, setBtn("Try", "play", () => window.ArgusVoice && window.ArgusVoice.speak("Hi, I'm Argus. This is how I sound.", true))),
      setRow("Live conversation", d.live
        ? "In the Argus bar, Live starts a continuous voice conversation through OpenAI's Realtime model (uses your OpenAI key, billed by OpenAI). It hands every task to Argus, which still asks before anything that sends, buys or deletes."
        : "Connect an OpenAI key in Settings → Models to talk with Argus continuously in the Argus bar.",
        d.live ? sel(d.live_voices.map((v) => [v, v[0].toUpperCase() + v.slice(1)]), d.live_voice, "live_voice") : null));
  },
  mcp: () => setMcp(),
  pages: () => setPages(),
  people: () => setPeople(),
  account: () => setAccount(),
  async knowledge() {
    const d = await api("/api/graph?limit=1");
    const s = d.stats || {};
    return h("div", {},
      h("p", { class: "muted", text: "The knowledge graph is part of how Argus learns: people, companies, projects, documents, facts and events from your CRM, memories, notes, reports, browsing and chats, each with where it came from. Your teammates use it on their own; open it to look around or correct it." }),
      h("div", { class: "br-stats" }, ...Object.entries(s.by_type || {}).slice(0, 6).map(([k, v]) => grStat(v, k)), grStat(s.edges ?? s.relations ?? 0, "connections")),
      setRow("Browse and correct", "Rename, merge, link, unlink or delete. Your corrections stick.", setBtn("Open the graph", "share", () => showView("graph"), true)),
      setRow("Learn from my chats", "Let the helper model pick out people, companies and facts from your recent chats.", setBtn("Learn now", "sparkles", async () => { const r = await api("/api/graph/learn", { method: "POST", body: {} }); toast(r.error || "Learning from your chats", !!r.error); })));
  },
  async skills(soft) {
    return h("div", {}, await setSkills(), h("div", { class: "section-title", text: "Skill factory" }), await apFactory(soft) || h("div"));
  },
  async browser() {
    const d = await api("/api/browser/settings");
    const patch = async (body) => { const r = await api("/api/browser/settings", { method: "PATCH", body }); toast(r.error || "Saved", !!r.error); T.sig.x = ""; renderSettings(); };
    const max = h("input", { class: "input ap-time", type: "number", min: 1, max: d.max_cap || 200, value: d.max_sessions, onchange: (e) => patch({ max_sessions: +e.target.value }) });
    const eng = h("select", { class: "input ap-time", onchange: (e) => patch({ channel: e.target.value }) },
      ...d.channels.map(c => h("option", { value: c.id, text: c.label + (c.available ? "" : " (not installed)"), disabled: !c.available })));
    eng.value = d.channel;
    return h("div", {},
      h("p", { class: "muted", text: "Your teammates and the chat share one browser. It opens by itself when someone needs it; you can watch live, pause and take over." }),
      setRow("Which browser", "Your installed Google Chrome is the most like your own browsing; sites treat it as a normal visitor.", eng),
      setRow("Stay signed in", "Sign in to a site once (Facebook, LinkedIn, your bank's read-only view…) and every teammate can use it. Sign-ins are kept encrypted in Argus's own profile, separate from your everyday Chrome.", setBtn("Sign in to a site", "key", () => browserSignIn())),
      setRow("Sessions at the same time", `How many tabs agents may have open at once, up to ${d.max_cap || 200}. Each needs about 70 MB for a simple page, 150-250 MB for most sites and 350 MB or more for heavy news or shopping sites. Extra requests wait in line.`, max),
      setRow("Memory to keep free", `Argus pauses its idlest session, or says no to a new one, when less than this is free.${d.free_mb != null ? ` Free now: ${(d.free_mb / 1024).toFixed(1)} GB.` : ""}`,
        h("span", { class: "row-inline" }, h("input", { class: "input ap-time", type: "number", min: 0, step: 100, value: d.min_free_mb, onchange: (e) => patch({ min_free_mb: +e.target.value }) }), h("span", { class: "muted small", text: "MB" }))),
      setRow("Pace per site", "Argus uses your own internet connection, no proxies. It waits this many seconds between page loads on the same site, and backs off by itself when a site says it's getting too many requests.",
        h("input", { class: "input ap-time", type: "number", min: 0, max: 30, step: 0.5, value: d.site_gap_s, onchange: (e) => patch({ site_gap_s: +e.target.value }) })),
      setRow("Keep a browser ready", "Starts the browser in the background so the first page opens at once. Uses about 200 MB of memory while Argus runs.", switchEl(d.prewarm, (v) => patch({ prewarm: v }))),
      setRow("Agents may click and type on their own", "Reading, scrolling, searching and ordinary clicks always run. Buying, sending, posting, deleting or submitting forms: when you're not watching, agents don't do these; they describe what they'd do in their report or ask you. Switch this on and teammates with \"Full authority\" go ahead.", switchEl(d.autonomous, (v) => patch({ autonomous: v }))),
      setRow("Watch the browser", null, setBtn("Open", "globe", () => showView("browser"), true)),
      h("div", { class: "section-title", text: "Signed agent identity" }),
      signedAgent(d.signed_agent, patch));
  },
  async browserapi() {
    const d = await api("/api/bip/keys");
    if (d.error) return h("p", { class: "muted", text: "Only the owner can manage Browser API keys: they reach the owner's browser and sign-ins." });
    const when = (t) => t ? new Date(t).toLocaleDateString(undefined, { month: "short", day: "numeric" }) : "never";
    const scopeText = (k) => [k.scopes.act ? "click and type" : "read only", k.scopes.consequential ? "may buy/send/submit" : null,
      k.scopes.cdp ? "DevTools" : null, k.scopes.share ? "links" : null].filter(Boolean).join(" · ");
    const row = (k) => h("div", { class: "set-row" },
      h("div", { class: "set-row-t" }, h("b", { text: k.name + (k.disabled ? " (off)" : "") }),
        h("small", { class: "muted", text: `…${k.hint} · ${scopeText(k)} · ${k.limits.sessions} at once · ${k.limits.hours_per_day ? k.limits.hours_per_day + " h a day" : "no daily cap"}${k.profiles.length ? " · sign-ins: " + k.profiles.join(", ") : ""} · used ${when(k.last_used)}` })),
      h("div", { class: "set-row-r" },
        setBtn("Edit", "edit", () => keyEditor(d, k)),
        setBtn("Revoke", "trash", async () => {
          if (!confirm(`Revoke "${k.name}"? Anything using it stops working at once, and its open browsers close.`)) return;
          const r = await api(`/api/bip/keys/${k.id}`, { method: "DELETE" }); toast(r.error || "Revoked", !!r.error); renderSettings();
        })));
    return h("div", {},
      h("p", { class: "muted", text: "Let your own code and other AI tools (Claude Code, Cursor, ChatGPT…) use Argus' browser: open pages, read them, fill forms, extract and crawl. They follow the same rules as Argus: no passwords or card numbers typed, your blocked sites stay blocked, and CAPTCHAs are never solved or worked around. A person solves those through a link." }),
      h("div", { class: "ap-bar" }, h("span", { class: "spacer" }), setBtn("New key", "plus", () => keyEditor(d), true)),
      d.keys.length ? h("div", {}, ...d.keys.map(row)) : h("p", { class: "muted", text: "No keys yet." }),
      h("div", { class: "section-title", text: "Connect" }),
      setRow("MCP server", `For Claude Code, Cursor, ChatGPT and other MCP clients: ${d.base}/mcp with the header Authorization: Bearer <your key>.`,
        setBtn("Copy setup", "copy", () => { navigator.clipboard.writeText(mcpSnippet(d.base)); toast("Copied"); })),
      setRow("REST API", `${d.base}/bip/v1: sessions, act, extract, scrape, crawl, search, files, links. Same key.`,
        setBtn("Copy example", "copy", () => { navigator.clipboard.writeText(restSnippet(d.base)); toast("Copied"); })),
      d.base.startsWith("http://127.0.0.1") ? h("p", { class: "muted small", text: "Reachable from this computer only. To use it from elsewhere, run Argus on a server with --public-url (docs/REMOTE.md)." }) : null,
      h("div", { class: "section-title", text: "Workers" }),
      await workersPanel());
  },
};

const mcpSnippet = (base) => `claude mcp add --transport http argus-browser ${base}/mcp --header "Authorization: Bearer YOUR_KEY"\n\n` +
  JSON.stringify({ mcpServers: { "argus-browser": { type: "http", url: `${base}/mcp`, headers: { Authorization: "Bearer YOUR_KEY" } } } }, null, 2);
const restSnippet = (base) => `curl -s ${base}/bip/v1/extract \\\n  -H "Authorization: Bearer YOUR_KEY" -H "content-type: application/json" \\\n  -d '{"url": "https://example.com"}'`;

function keyEditor(d, k) {
  modal((box, close) => {
    const sc = { ...(k?.scopes || { act: true, consequential: false, cdp: false, share: true }) };
    const name = h("input", { class: "input", value: k?.name || "", placeholder: "e.g. Claude Code on my laptop" });
    const sessions = h("input", { class: "input ap-time", type: "number", min: 1, max: 50, value: k?.limits.sessions ?? 3 });
    const hours = h("input", { class: "input ap-time", type: "number", min: 0, max: 24, step: 0.5, value: k?.limits.hours_per_day ?? 4 });
    const profs = new Set(k?.profiles || []);
    let untrusted = k ? k.untrusted !== false : true;
    const sw = (key) => switchEl(!!sc[key], (v) => { sc[key] = v; });
    const save = h("button", { class: "btn primary", onclick: async () => {
      const body = { name: name.value, scopes: sc, limits: { sessions: +sessions.value, hours_per_day: +hours.value }, profiles: [...profs], untrusted };
      const r = await api(k ? `/api/bip/keys/${k.id}` : "/api/bip/keys", { method: k ? "PATCH" : "POST", body });
      if (r.error) return toast(r.error, true);
      close(); renderSettings();
      if (!k) showKey(r.token, d.base);
    } }, k ? "Save" : "Create key");
    box.append(h("h2", { text: k ? "Edit key" : "New Browser API key" }),
      apField("Name", name),
      setRow("Click and type", "Off: it can only open and read pages.", sw("act")),
      setRow("Buy, send, post, submit", "What Argus asks you about first. Off: the key is refused and gets a link for a person to do it.", sw("consequential")),
      setRow("Links", "May make watch links, and links for a person to sign in or solve a CAPTCHA.", sw("share")),
      setRow("DevTools (Playwright / CDP)", "Full control of its own browser, outside Argus' page rules. Only for your own code.", sw("cdp")),
      setRow("An AI uses this key", "Typing after reading a page asks first, like in Argus' own chats. Turn off only for your own scripts.", switchEl(untrusted, (v) => { untrusted = v; })),
      setRow("Browsers at once", null, sessions),
      setRow("Browser hours a day", "0 = no daily cap.", hours),
      d.profiles.length ? h("div", {}, h("div", { class: "section-title", text: "Saved sign-ins it may use" }),
        ...d.profiles.map(p => setRow(p, null, switchEl(profs.has(p), (v) => v ? profs.add(p) : profs.delete(p))))) : null,
      h("div", { class: "modal-actions" }, h("button", { class: "btn ghost", onclick: close }, "Cancel"), save));
    if (!k) name.focus();
  });
}

function showKey(token, base) {
  modal((box, close) => {
    const code = h("code", { class: "mono key-once", text: token });
    box.append(h("h2", { text: "Your new key" }),
      h("p", { class: "sub", text: "Copy it now: Argus keeps only a fingerprint, so it can't show it again." }),
      h("div", { class: "key-box" }, code, h("button", { class: "btn small", onclick: () => { navigator.clipboard.writeText(token); toast("Copied"); } }, icon("copy", "sm"), "Copy")),
      h("p", { class: "muted small", text: `MCP: ${base}/mcp · REST: ${base}/bip/v1` }),
      h("div", { class: "modal-actions" }, h("button", { class: "btn primary", onclick: close }, "Done")));
  });
}

// ---------------------------------------------------------------- skills: installed, your own, add
async function setSkills() {
  const d = await api("/api/skills");
  const all = d.skills || [];
  const mine = all.filter(s => s.custom), pinned = all.filter(s => !s.custom);
  const card = (s) => h("div", { class: "skill-card" }, h("div", {}, h("b", { text: s.name }), s.custom ? h("span", { class: "pilltag allow", text: "yours" }) : null),
    h("small", { class: "muted", text: s.description || "" }),
    s.custom ? h("button", { class: "btn tiny ghost", onclick: async () => { if (!confirm(`Remove the skill ${s.name}?`)) return;
      const r = await api(`/api/skills/${encodeURIComponent(s.name)}`, { method: "DELETE" }); toast(r.error || "Removed", !!r.error); renderSettings(); } }, icon("trash", "sm"), "Remove") : null);
  return h("div", {},
    h("p", { class: "muted", text: "Skills are instructions (and optional helper scripts) Argus and your teammates load when a task needs them. Add your own: write one, upload a SKILL.md, or let the Skill factory draft and test one from a finished job or a browser recording." }),
    h("div", { class: "ap-bar" }, h("span", { class: "spacer" }), setBtn("Write a skill", "edit", () => skillEditor(), true), setBtn("Upload SKILL.md", "upload", () => skillUpload())),
    h("div", { class: "section-title", text: `Your skills (${mine.length})` }),
    mine.length ? h("div", { class: "skill-grid" }, ...mine.map(card)) : h("p", { class: "muted", text: "None yet." }),
    h("div", { class: "section-title", text: `Built in (${pinned.length})` }),
    h("div", { class: "skill-grid" }, ...pinned.map(card)));
}

function skillEditor() {
  modal((box, close) => {
    const name = h("input", { class: "input", placeholder: "short-name, e.g. weekly-invoice-check" });
    const desc = h("input", { class: "input", placeholder: "When should it be used? e.g. Use when the owner asks to check this week's invoices" });
    const body = h("textarea", { class: "input mono", rows: 12, placeholder: "# Steps\n1. ...\n2. ...\n\nRules: ..." });
    const save = h("button", { class: "btn primary", onclick: async () => {
      const r = await api("/api/skills", { method: "POST", body: { name: name.value, description: desc.value, instructions: body.value } });
      if (r.error) return toast(r.error, true);
      toast("Skill added: your teammates can use it now"); close(); renderSettings();
    } }, "Add skill");
    box.append(h("h2", { text: "Write a skill" }), h("p", { class: "sub", text: "Plain instructions in markdown. Argus loads them only when a task matches the description." }),
      apField("Name", name), apField("Description", desc), apField("Instructions", body),
      h("div", { class: "modal-actions" }, h("button", { class: "btn ghost", onclick: close }, "Cancel"), save));
    name.focus();
  });
}
function skillUpload() {
  const inp = h("input", { type: "file", accept: ".md,text/markdown" });
  inp.onchange = async () => {
    const f = inp.files[0]; if (!f) return;
    const text = await f.text();
    const r = await api("/api/skills", { method: "POST", body: { skill_md: text } });
    toast(r.error || `Skill added: ${r.name}`, !!r.error); if (!r.error) renderSettings();
  };
  inp.click();
}

function browserSignIn() {
  modal((box, close) => {
    const url = h("input", { class: "input", placeholder: "facebook.com" });
    const go = h("button", { class: "btn primary", onclick: async () => {
      if (!url.value.trim()) return;
      go.disabled = true; go.textContent = "Opening…";
      const r = await api("/api/browser/new", { method: "POST", body: { url: url.value.trim(), task: "you're signing in", profile: "default" } });
      if (r.error) { toast(r.error, true); go.disabled = false; go.textContent = "Open"; return; }
      close(); showView("browser");
    } }, "Open");
    box.append(h("h2", { text: "Sign in to a site" }),
      h("p", { class: "sub", text: "Argus opens the site in its browser and hands it to you. Sign in yourself (Argus never sees or types your password), then press \"Hand back\". The sign-in stays, encrypted, for every teammate." }),
      apField("Site", url), h("div", { class: "modal-actions" }, h("button", { class: "btn ghost", onclick: close }, "Cancel"), go));
    url.focus();
  });
}

// ---------------------------------------------------------------- connected apps (MCP servers)
/* Popular servers, as starting points: picking one fills in the form; you can change anything before adding.
   [id, name, what it does, spec, fields you must fill ([key, label, "env"|"header", prefix])] */
const MCP_CATALOG = [
  ["context7", "Context7", "Up-to-date docs and code examples for thousands of libraries.", { url: "https://mcp.context7.com/mcp" }, []],
  ["github", "GitHub", "Repositories, issues, pull requests, Actions and code search.", { url: "https://api.githubcopilot.com/mcp/" },
    [["Authorization", "GitHub personal access token", "header", "Bearer "]]],
  ["notion", "Notion", "Search, read and edit your Notion pages and databases. You sign in with your Notion account.", { url: "https://mcp.notion.com/mcp" }, []],
  ["linear", "Linear", "Issues, projects and cycles in Linear. You sign in with your Linear account.", { url: "https://mcp.linear.app/mcp" }, []],
  ["atlassian", "Jira and Confluence", "Atlassian's own server for Jira issues and Confluence pages. You sign in with your Atlassian account.", { url: "https://mcp.atlassian.com/v2/mcp" }, []],
  ["stripe", "Stripe", "Customers, payments, invoices, products and subscriptions.", { url: "https://mcp.stripe.com" },
    [["Authorization", "Stripe secret or restricted key", "header", "Bearer "]]],
  ["brave-search", "Brave Search", "Web, news and local search with Brave's index.", { command: "npx", args: ["-y", "@brave/brave-search-mcp-server"] },
    [["BRAVE_API_KEY", "Brave Search API key", "env", ""]]],
  ["airtable", "Airtable", "Read and write your Airtable bases and records.", { command: "npx", args: ["-y", "airtable-mcp-server"] },
    [["AIRTABLE_API_KEY", "Airtable personal access token", "env", ""]]],
  ["filesystem", "Files on this computer", "Read and write files in one folder you choose.", { command: "npx", args: ["-y", "@modelcontextprotocol/server-filesystem", "~/Documents"] }, []],
  ["time", "Time zones", "Current time and conversions between time zones.", { command: "uvx", args: ["mcp-server-time"] }, []],
];
const MCP_MODES = [["ask", "Ask before changes"], ["auto", "Run without asking"], ["read", "Read only"]];

async function setMcp() {
  const d = await api("/api/mcp");
  const list = d.servers || [];
  const total = list.reduce((n, x) => n + (x.enabled ? x.tools.filter(t => t.on).length : 0), 0);
  return h("div", {},
    h("p", { class: "muted", text: "Connect Argus to other apps through MCP, the open standard thousands of apps support (Notion, GitHub, Stripe, Airtable, Linear, databases, design tools and more). Their tools become tools your assistant and teammates can use. Anything that may change something in an app asks you first, unless you say otherwise." }),
    h("div", { class: "ap-bar" }, h("span", { class: "muted small", text: list.length ? `${list.length} app${list.length === 1 ? "" : "s"} · ${total} tools available` : "" }), h("span", { class: "spacer" }),
      setBtn("Add an app", "plus", () => mcpAdd(), true), setBtn("Paste a config", "clipboard", () => mcpPaste())),
    list.length ? h("div", { class: "mcp-list" }, ...list.map(mcpCard)) : h("div", { class: "mcp-empty" },
      h("b", { text: "No apps connected yet" }), h("small", { class: "muted", text: "Pick a popular one below, or paste the JSON snippet from any MCP server's instructions." })),
    mcpDirectory(),
    h("div", { class: "section-title", text: "Popular apps" }),
    h("div", { class: "mcp-catalog" }, ...MCP_CATALOG.map(([id, name, what, spec, need]) =>
      h("button", { class: "mcp-cat", onclick: () => mcpAdd({ name: id, ...spec }, need, name) },
        h("b", { text: name }), h("small", { class: "muted", text: what }),
        h("span", { class: "pilltag", text: spec.url ? "Remote" : "Local" })))),
    h("p", { class: "muted small mcp-more" }, "Not in the directory? Copy a server's JSON snippet from its instructions and use Paste a config. Only add servers you trust: a local server is a program that runs on this computer."));
}

/* Search the official MCP Registry (thousands of apps). Picking a result opens the Add form, filled in. */
function mcpDirectory() {
  const q = h("input", { class: "input", type: "search", placeholder: "Search thousands of apps: Figma, HubSpot, Postgres, Shopify…", autocomplete: "off" });
  const out = h("div", { class: "mcp-catalog mcp-dir" });
  const more = h("div", { class: "mcp-dir-more" });
  let timer = 0, seq = 0;
  const card = (e) => h("button", { class: "mcp-cat", onclick: () => mcpAdd({ name: e.suggested_name, ...e.spec }, e.need, e.title, e) },
    h("div", { class: "mcp-dir-head" }, h("b", { text: e.title })),
    h("small", { class: "muted", text: e.description || "No description." }),
    h("div", { class: "mcp-dir-tags" }, h("span", { class: "pilltag", text: e.transport === "http" ? "Remote" : `Local · ${e.runtime}` }),
      h("span", { class: "pilltag" + (e.official ? " allow" : ""), title: e.official ? "The publisher proved it owns this domain, and the server runs on it." : "The server doesn't run on a domain its publisher proved it owns. Check who made it before adding.", text: (e.official ? "✓ " : "") + e.by })));
  const run = async (cursor) => {
    const my = ++seq;
    if (!cursor) { out.replaceChildren(h("small", { class: "muted", text: "Searching…" })); more.replaceChildren(); }
    const r = await api(`/api/mcp/directory?q=${encodeURIComponent(q.value)}${cursor ? "&cursor=" + encodeURIComponent(cursor) : ""}`);
    if (my !== seq) return;
    if (!cursor) out.replaceChildren();
    if (r.error) { out.replaceChildren(h("small", { class: "mcp-err", text: r.error })); return; }
    out.append(...r.items.map(card));
    if (!out.children.length) out.append(h("small", { class: "muted", text: "Nothing found. Try another word, or paste the server's config." }));
    more.replaceChildren(r.next ? setBtn("Load more", "plus", () => run(r.next)) : h("span"));
  };
  q.addEventListener("input", () => { clearTimeout(timer); if (!q.value.trim()) { seq++; out.replaceChildren(); more.replaceChildren(); return; } timer = setTimeout(() => run(), 350); });
  return h("div", { class: "mcp-dir-box" }, h("div", { class: "section-title", text: "App directory" }),
    h("p", { class: "muted small", text: "From the official MCP Registry. ✓ domain: the publisher proved it owns that domain and runs the server there. Check it's the app's own (linear.app for Linear). Others are community servers." }),
    q, out, more);
}

function mcpCard(x) {
  const on = x.tools.filter(t => t.on).length;
  const patch = async (body) => { const r = await api(`/api/mcp/${encodeURIComponent(x.name)}`, { method: "PATCH", body }); toast(r.error || "Saved", !!r.error); renderSettings(); };
  const mode = h("select", { class: "input ap-time", onchange: (e) => patch({ mode: e.target.value }) }, ...MCP_MODES.map(([v, l]) => h("option", { value: v, text: l })));
  mode.value = x.mode || "ask";
  const signIn = async (e) => {
    const b = e.target.closest("button"); b.disabled = true; b.lastChild.textContent = "Opening sign-in…";
    const r = await api(`/api/mcp/${encodeURIComponent(x.name)}/signin`, { method: "POST" });
    if (r.error) { b.disabled = false; b.lastChild.textContent = "Sign in"; return toast(r.error, true); }
    if (r.url) { location.href = r.url; return; }  // the app's own sign-in page; it sends you back here
    toast("Signed in"); renderSettings();
  };
  const signBtn = x.transport !== "http" ? null
    : x.needs_signin ? setBtn("Sign in", "key", signIn, true)
    : x.signed_in ? setBtn("Sign out", "key", async () => { if (!confirm(`Sign out of ${x.name}? Its tools stop working until you sign in again.`)) return;
        const r = await api(`/api/mcp/${encodeURIComponent(x.name)}/signout`, { method: "POST" }); toast(r.error || "Signed out", !!r.error); renderSettings(); })
    : null;
  const status = x.needs_signin ? h("small", { class: "muted", text: "This app asks you to sign in with your account. Press Sign in: its sign-in page opens, then you come back here." })
    : x.error ? h("small", { class: "mcp-err", text: x.error })
    : h("small", { class: "muted", text: `${on} of ${x.tools.length} tools on` + (x.server_info?.name ? ` · ${x.server_info.name} ${x.server_info.version || ""}` : "") + (x.checked ? ` · checked ${new Date(x.checked * 1000).toLocaleString()}` : "") });
  const where = x.transport === "http" ? x.url : [x.command, ...(x.args || [])].join(" ");
  return h("div", { class: "mcp-card" + (x.enabled ? "" : " off") },
    h("div", { class: "mcp-head" },
      h("div", { class: "mcp-title" }, h("b", { text: x.name }), h("span", { class: "pilltag", text: x.transport === "http" ? "Remote" : "Local" }),
        x.signed_in ? h("span", { class: "pilltag allow", text: "Signed in" }) : null,
        x.needs_signin ? h("span", { class: "pilltag ask", text: "Sign-in needed" }) : x.error ? h("span", { class: "pilltag deny", text: "Not connected" }) : null),
      switchEl(x.enabled, (v) => patch({ enabled: v }), "On or off")),
    h("code", { class: "mcp-where", text: where }), status,
    h("div", { class: "mcp-actions" }, signBtn, mode,
      setBtn("Tools", "sliders", () => mcpTools(x)), setBtn("Check again", "activity", async (e) => {
        e.target.closest("button").disabled = true; const r = await api(`/api/mcp/${encodeURIComponent(x.name)}/refresh`, { method: "POST" });
        const s = (r.servers || []).find(y => y.name === x.name); toast(r.error || (s?.error ? "Couldn't connect" : `Connected: ${s?.tools.length || 0} tools`), !!(r.error || s?.error)); renderSettings(); }),
      setBtn("Log", "file", async () => { const r = await api(`/api/mcp/${encodeURIComponent(x.name)}/log`);
        modal((box, close) => box.append(h("h2", { text: `${x.name}: log` }), h("pre", { class: "mcp-log", text: r.log || r.error || "" }),
          h("div", { class: "modal-actions" }, h("button", { class: "btn ghost", onclick: close }, "Close")))); }),
      setBtn("Remove", "trash", async () => { if (!confirm(`Disconnect ${x.name}? Its tools disappear from Argus and your teammates.`)) return;
        const r = await api(`/api/mcp/${encodeURIComponent(x.name)}`, { method: "DELETE" }); toast(r.error || "Removed", !!r.error); renderSettings(); })));
}

function mcpTools(x) {
  modal((box, close) => {
    const off = new Set(x.tools.filter(t => !t.on).map(t => t.name));
    const rows = x.tools.map(t => {
      const sw = switchEl(t.on, (v) => { v ? off.delete(t.name) : off.add(t.name); });
      return h("div", { class: "mcp-tool" }, h("div", {}, h("b", { text: t.title || t.name }),
        h("span", { class: "pilltag" + (t.read_only ? " allow" : ""), text: t.read_only ? "reads" : (x.mode === "auto" ? "changes" : "asks you") }),
        h("small", { class: "muted", text: t.description })), sw);
    });
    const save = h("button", { class: "btn primary", onclick: async () => {
      const r = await api(`/api/mcp/${encodeURIComponent(x.name)}`, { method: "PATCH", body: { disabled_tools: [...off] } });
      toast(r.error || "Saved", !!r.error); close(); renderSettings(); } }, "Save");
    box.append(h("h2", { text: `${x.name}: tools` }),
      h("p", { class: "sub", text: "Turn off tools you don't want Argus to use. Fewer tools also make answers faster and cheaper. \"Reads\" tools run without asking; the others ask you first (unless the app is set to run without asking)." }),
      x.tools.length ? h("div", { class: "mcp-tools" }, ...rows) : h("p", { class: "muted", text: "No tools yet: press Check again." }),
      h("div", { class: "modal-actions" }, h("button", { class: "btn ghost", onclick: close }, "Cancel"), save));
  });
}

function mcpAdd(pre = {}, need = [], label = "", from = null) {
  modal((box, close) => {
    let kind = pre.url ? "http" : "stdio";
    const name = h("input", { class: "input", placeholder: "notion", value: pre.name || "" });
    const command = h("input", { class: "input mono", placeholder: "npx", value: pre.command || "" });
    const args = h("input", { class: "input mono", placeholder: "-y @notionhq/notion-mcp-server", value: (pre.args || []).map(a => /\s/.test(a) ? JSON.stringify(a) : a).join(" ") });
    const url = h("input", { class: "input mono", placeholder: "https://example.com/mcp", value: pre.url || "" });
    const kv = h("textarea", { class: "input mono", rows: 3, placeholder: "NAME=value, one per line" });
    const needInputs = need.map(([key, lab, where, prefix, o = {}]) => [key, where, prefix,
      h("input", { class: "input", type: o.secret === false ? "text" : "password", placeholder: lab, autocomplete: "off" }), !!o.optional]);
    const mode = h("select", { class: "input" }, ...MCP_MODES.map(([v, l]) => h("option", { value: v, text: l })));
    const tabs = h("div", { class: "seg" }, ...[["stdio", "Local (a command)"], ["http", "Remote (a URL)"]].map(([k, l]) =>
      h("button", { class: "seg-b" + (kind === k ? " on" : ""), onclick: (e) => { kind = k; tabs.querySelectorAll(".seg-b").forEach(b => b.classList.toggle("on", b === e.target)); sync(); } }, l)));
    const localBox = h("div", {}, apField("Command", command, "Usually npx (needs Node.js) or uvx (needs uv)."), apField("Arguments", args));
    const clientId = h("input", { class: "input mono", placeholder: "Only if the app's docs say to register an OAuth app", value: pre.oauth_client?.client_id || "" });
    const clientSecret = h("input", { class: "input", type: "password", autocomplete: "off", placeholder: "Client secret (if it has one)" });
    const own = h("details", { class: "mcp-own" }, h("summary", { text: "Sign-in uses my own OAuth app (advanced)" }),
      apField("Client ID", clientId, `Register the app with this redirect address: ${location.origin}/api/oauth/mcp/callback`), apField("Client secret", clientSecret));
    const remoteBox = h("div", {}, apField("Server URL", url, "Apps that ask you to sign in show a Sign in button after you add them."), own);
    const kvField = apField("", kv);
    const sync = () => { localBox.hidden = kind !== "stdio"; remoteBox.hidden = kind !== "http";
      kvField.querySelector("label").textContent = kind === "stdio" ? "Environment variables (optional)" : "HTTP headers (optional)";
      kv.placeholder = kind === "stdio" ? "NAME=value, one per line" : "Authorization: Bearer your-token"; };
    const parseKv = () => Object.fromEntries(kv.value.split("\n").map(l => l.trim()).filter(Boolean).map(l => {
      const i = kind === "stdio" ? l.indexOf("=") : l.indexOf(":"); return i < 0 ? [l, ""] : [l.slice(0, i).trim(), l.slice(i + 1).trim()]; }));
    const splitArgs = (s) => (s.match(/"[^"]*"|\S+/g) || []).map(a => a.startsWith('"') ? a.slice(1, -1) : a);
    const go = h("button", { class: "btn primary", onclick: async () => {
      const extra = parseKv();
      for (const [key, where, prefix, inp, optional] of needInputs) {
        if (!inp.value.trim()) { if (optional) continue; return toast(`${inp.placeholder} is needed`, true); }
        if ((where === "env") === (kind === "stdio")) extra[key] = prefix + inp.value.trim();
      }
      const body = kind === "stdio" ? { name: name.value, command: command.value, args: splitArgs(args.value), env: extra, mode: mode.value }
        : { name: name.value, url: url.value, headers: extra, mode: mode.value,
            ...(clientId.value.trim() ? { oauth_client: { client_id: clientId.value.trim(), client_secret: clientSecret.value.trim() } } : {}) };
      go.disabled = true; go.textContent = "Connecting…";
      const r = await api("/api/mcp", { method: "POST", body });
      go.disabled = false; go.textContent = "Add and connect";
      if (r.error) return toast(r.error, true);
      const s = (r.servers || []).find(y => r.added?.includes(y.name));
      toast(s?.needs_signin ? "Added. Press Sign in to connect your account." : s?.error ? `Added, but it couldn't connect yet: ${s.error}` : `Connected: ${s?.tools.length || 0} tools ready`, !!s?.error && !s?.needs_signin);
      close(); renderSettings();
    } }, "Add and connect");
    box.append(h("h2", { text: label ? `Connect ${label}` : "Add an app" }),
      h("p", { class: "sub", text: "Argus starts a local server for you, or connects to a remote one, and reads which tools it offers. Secrets are encrypted and never shown to a model." }),
      ...(label ? [] : [tabs]), apField("Name", name),
      from ? h("p", { class: "small " + (from.official ? "muted" : "mcp-warn"), text: (from.official ? `Run by ${from.by} (verified domain). Make sure that's the company you expect.` : `Community server, published by ${from.by}. Add it only if you trust them.`)
        + (from.transport === "stdio" ? ` It runs on this computer with ${from.runtime}.` : "") }) : null,
      ...needInputs.map(([key, , , inp, optional]) => apField(inp.placeholder + (optional ? " (optional)" : ""), inp, `${key} · kept encrypted on this computer.`)),
      localBox, remoteBox, kvField, apField("When a tool may change something", mode, "Tools that only read always run. Ask before changes is safest."),
      h("div", { class: "modal-actions" }, h("button", { class: "btn ghost", onclick: close }, "Cancel"), go));
    sync(); (label && need.length ? needInputs[0][3] : name).focus();
  });
}

function mcpPaste() {
  modal((box, close) => {
    const ta = h("textarea", { class: "input mono", rows: 12, placeholder: '{\n  "mcpServers": {\n    "notion": {\n      "command": "npx",\n      "args": ["-y", "@notionhq/notion-mcp-server"],\n      "env": { "NOTION_TOKEN": "ntn_..." }\n    }\n  }\n}' });
    const mode = h("select", { class: "input" }, ...MCP_MODES.map(([v, l]) => h("option", { value: v, text: l })));
    const go = h("button", { class: "btn primary", onclick: async () => {
      go.disabled = true; go.textContent = "Connecting…";
      const r = await api("/api/mcp", { method: "POST", body: { config: ta.value, mode: mode.value } });
      go.disabled = false; go.textContent = "Add and connect";
      if (r.error) return toast(r.error, true);
      const added = (r.servers || []).filter(y => r.added?.includes(y.name));
      const bad = added.filter(y => y.error);
      toast(bad.length ? `Added ${added.length}; ${bad.map(y => y.name).join(", ")} couldn't connect yet` : `Connected ${added.length} app${added.length === 1 ? "" : "s"}`, !!bad.length);
      close(); renderSettings();
    } }, "Add and connect");
    box.append(h("h2", { text: "Paste a config" }),
      h("p", { class: "sub", text: "Paste the JSON from a server's instructions: the mcpServers block for Claude Desktop or Cursor, or the servers block for VS Code. Several servers at once is fine." }),
      ta, apField("When a tool may change something", mode),
      h("div", { class: "modal-actions" }, h("button", { class: "btn ghost", onclick: close }, "Cancel"), go));
    ta.focus();
  });
}

// Back from an app's sign-in page (/#settings?mcp=<name>&ok=<tools> or &error=...).
window.mcpAfterSignIn = (params) => {
  history.replaceState(null, "", "#settings");
  const name = params.get("mcp");
  if (params.get("error")) toast(`${name ? name + ": " : ""}sign-in didn't work: ${params.get("error")}`, true);
  else toast(`Signed in to ${name}: ${params.get("ok") || 0} tools ready`);
  setTimeout(() => settingsOpen("mcp"), 200);
};

// ---------------------------------------------------------------- shared pages
/* A shareable page's controls: copy link, open, download, on/off. Used by recipes, Drive reports and Settings. */
function pageLinks(p, after) {
  const copy = async () => { try { await navigator.clipboard.writeText(p.url); toast("Link copied"); } catch (_) { prompt("Copy the link:", p.url); } };
  const patch = async (body, msg) => { const r = await api(`/api/pages/${p.id}`, { method: "PATCH", body }); toast(r.error || msg, !!r.error); after?.(); };
  return h("div", { class: "pg-links" },
    h("span", { class: "pilltag" + (p.enabled ? " allow" : ""), text: p.enabled ? `Page on · ${p.views || 0} view${p.views === 1 ? "" : "s"}` : "Page off" }),
    p.enabled ? setBtn("Copy link", "copy", copy) : null,
    p.enabled ? h("a", { class: "btn small ghost", href: p.url, target: "_blank", rel: "noopener" }, icon("globe", "sm"), "Open") : null,
    h("a", { class: "btn small ghost", href: `/api/pages/${p.id}/download` }, icon("download", "sm"), "Download"),
    setBtn(p.enabled ? "Turn off" : "Turn on", "lock", () => patch({ enabled: !p.enabled }, p.enabled ? "Page turned off: the link stops working" : "Page is on again")));
}
window.pageLinks = pageLinks;

async function setPages() {
  const d = await api("/api/pages");
  const list = d.pages || [];
  const rows = list.map(p => h("div", { class: "mcp-card" + (p.enabled ? "" : " off") },
    h("div", { class: "mcp-head" }, h("div", { class: "mcp-title" }, h("b", { text: p.title }),
      h("span", { class: "pilltag", text: p.kind === "recipe" ? "Recipe, updates each run" : "Report" })),
      h("small", { class: "muted", text: `updated ${ago(p.updated)}` })),
    pageLinks(p, renderSettings),
    h("div", { class: "mcp-actions" },
      setBtn("New link", "key", async () => { if (!confirm("Make a new link? The old one stops working.")) return;
        const r = await api(`/api/pages/${p.id}`, { method: "PATCH", body: { new_link: true } }); toast(r.error || "New link made", !!r.error); renderSettings(); }),
      setBtn("Delete", "trash", async () => { if (!confirm(`Delete the page "${p.title}"? Its link stops working.`)) return;
        const r = await api(`/api/pages/${p.id}`, { method: "DELETE" }); toast(r.error || "Deleted", !!r.error); renderSettings(); }))));
  return h("div", {},
    h("p", { class: "muted", text: "Reports you turned into pages. Anyone with a page's link can read it; nobody can guess one. Pages have no scripts and load nothing from other sites. Turn a page off, or make a new link, whenever you like." }),
    d.public ? null : h("p", { class: "mcp-warn small", text: "Argus only runs on this computer, so links open here only. To share, use Download and send the file, or run Argus with a public address (argus-web --public-url, e.g. behind Tailscale)." }),
    list.length ? h("div", { class: "mcp-list" }, ...rows) : h("div", { class: "mcp-empty" }, h("b", { text: "No shared pages" }),
      h("small", { class: "muted", text: "Make one from a report in Drive (Share as page), or let a recipe publish its result after every run." })));
}

// ---------------------------------------------------------------- people (shared team mode)
const ROLE_TEXT = { owner: "Everything.", admin: "Everything except the owner's password and data key. Approves what the team sends out.",
  member: "Private chats, gives teammates jobs, Board, Drive, goals and recipes. No settings or connections.",
  viewer: "Reads the Board, Drive, reports and pages." };

async function setPeople() {
  const d = await api("/api/people");
  if (d.error) return h("p", { class: "muted", text: d.error });
  const me = S.state?.me || { role: "owner" };
  const edit = async (u, body, msg) => { const r = await api(`/api/people/${u.id}`, { method: "PATCH", body }); toast(r.error || msg, !!r.error); renderSettings(); };
  const card = (u) => {
    const owner = u.role === "owner", locked = owner || (u.role === "admin" && me.role !== "owner") || u.id === me.id;
    const role = h("select", { class: "input ap-time", disabled: locked, onchange: (e) => edit(u, { role: e.target.value }, "Role changed") },
      ...(owner ? ["owner"] : d.roles).map(r => h("option", { value: r, text: ROLE_LABEL[r] })));
    role.value = u.role;
    return h("div", { class: "mcp-card" + (u.disabled ? " off" : "") },
      h("div", { class: "mcp-head" }, h("div", { class: "mcp-title" }, h("b", { text: u.name + (u.id === me.id ? " (you)" : "") }),
        u.disabled ? pill("Turned off", "ask") : null, u.role === "member" && u.can_approve ? pill("Can approve", "allow") : null),
        role),
      h("small", { class: "muted", text: ROLE_TEXT[u.role] + (u.last_login ? ` Last signed in ${ago(u.last_login)}.` : owner ? "" : " Hasn't signed in yet.") }),
      locked ? null : h("div", { class: "mcp-actions" },
        u.role === "member" ? h("label", { class: "ap-check" }, h("input", { type: "checkbox", checked: !!u.can_approve,
          onchange: (e) => edit(u, { can_approve: e.target.checked }, e.target.checked ? "Can approve now" : "Can't approve now") }), " Can approve what the team sends out") : null,
        setBtn(u.disabled ? "Turn on" : "Turn off", u.disabled ? "play" : "pause", () => edit(u, { disabled: !u.disabled }, u.disabled ? "Turned on" : "Turned off and signed out")),
        setBtn("Remove", "trash", async () => { if (!confirm(`Remove ${u.name}? They're signed out and can't sign in again. Their chats stay stored but nobody can open them.`)) return;
          const r = await api(`/api/people/${u.id}`, { method: "DELETE" }); toast(r.error || "Removed", !!r.error); renderSettings(); })));
  };
  const invRole = h("select", { class: "input ap-time" }, ...d.roles.filter(r => r !== "admin" || me.role === "owner").map(r => h("option", { value: r, text: ROLE_LABEL[r] })));
  invRole.value = "member";
  const invApprove = h("input", { type: "checkbox" });
  const linkBox = h("div", {});
  const invite = async () => {
    const r = await api("/api/people/invite", { method: "POST", body: { role: invRole.value, can_approve: invApprove.checked } });
    if (r.error) return toast(r.error, true);
    linkBox.replaceChildren(h("div", { class: "mcp-card" }, h("b", { text: "Send this link to the person you're inviting" }),
      h("small", { class: "muted", text: "It works once, for 7 days. They choose their own name and password. Send it privately: whoever opens it first joins." }),
      h("div", { class: "pg-links" }, h("code", { class: "inv-link", text: r.url }),
        setBtn("Copy link", "copy", async () => { await navigator.clipboard.writeText(r.url).catch(() => {}); toast("Copied"); }, true))));
    setTimeout(renderSettings, 60000);
  };
  const invites = (d.invites || []).map(i => h("div", { class: "set-row" },
    h("div", { class: "set-row-t" }, h("b", { text: `Invite as ${ROLE_LABEL[i.role]}${i.role === "member" && i.can_approve ? ", can approve" : ""}` }),
      h("small", { class: "muted", text: `made ${ago(i.created)}, not used yet, ends ${new Date(i.expires * 1000).toLocaleDateString()}` })),
    h("div", { class: "set-row-r" }, setBtn("Cancel", "trash", async () => { await api(`/api/people/invites/${i.id}`, { method: "DELETE" }); renderSettings(); }))));
  return h("div", {},
    h("p", { class: "muted", text: "Invite people to work with your Argus. They share the Board, Drive, CRM, goals, recipes and the AI team. Each has their own sign-in and private chats. Your personal side (profile, memory, notes, inbox, calendar, this computer's files and your browser logins) stays yours: their chats run without it." }),
    d.public ? null : h("p", { class: "mcp-warn small", text: "Argus only runs on this computer, so invite links open here only. For people on other computers, run Argus with a public address (argus-web --public-url, e.g. behind Tailscale)." }),
    h("div", { class: "mcp-list" }, ...d.people.map(card)),
    h("h3", { class: "set-sub", text: "Invite someone" }),
    setRow("Role", "You can change it later.", invRole),
    h("label", { class: "ap-check" }, invApprove, " Members can approve what the team sends out (admins always can)"),
    h("div", { class: "mcp-actions" }, setBtn("Make invite link", "share", invite, true)),
    linkBox, ...invites);
}

async function setAccount() {
  const me = S.state?.me || {};
  const cur = h("input", { class: "input", type: "password", autocomplete: "current-password", placeholder: "Current password" });
  const nw = h("input", { class: "input", type: "password", autocomplete: "new-password", placeholder: "New password (12+ characters)" });
  return h("div", {},
    setRow("Signed in as", `${me.name} · ${ROLE_LABEL[me.role] || me.role}. ${ROLE_TEXT[me.role] || ""}${me.role === "member" ? (me.can_approve ? " You can approve what the team sends out." : " Outward actions wait for the owner or an admin.") : ""}`),
    h("p", { class: "muted", text: "Your chats are private to you. The owner's personal memory, inbox and calendar aren't available in them." }),
    h("h3", { class: "set-sub", text: "Change your password" }),
    h("small", { class: "muted", text: "Changing it signs you out everywhere else." }),
    h("div", { class: "acct-pw" }, cur, nw, setBtn("Change password", "key", async () => {
      const r = await api("/api/me/password", { method: "POST", body: { current: cur.value, new: nw.value } });
      toast(r.error || "Password changed", !!r.error); if (!r.error) { cur.value = nw.value = ""; } }, true)),
    setRow("Sign out", "", setBtn("Sign out", "logout", async () => { await api("/api/logout", { method: "POST", body: {} }); location.href = "/login"; })));
}

// ---------------------------------------------------------------- updates
async function setUpdates() {
  const d = await api("/api/update");
  const sel = h("select", { class: "input ap-time", onchange: async (e) => {
    const r = await api("/api/update", { method: "PATCH", body: { mode: e.target.value } }); toast(r.error || "Saved", !!r.error); renderSettings(); } },
    h("option", { value: "ask", text: "Tell me, I'll press Update" }), h("option", { value: "auto", text: "Install automatically" }), h("option", { value: "off", text: "Don't check" }));
  sel.value = d.mode || "ask";
  const when = d.checked ? new Date(d.checked * 1000).toLocaleString() : "not yet";
  const state = d.available ? `Argus ${d.latest} is available.` : d.latest ? "You have the latest version." : "";
  const text = `You have ${d.current}. ${state} Last checked: ${when}.` + (d.check_error ? " (The last check failed; Argus tries again later.)" : "")
    + (d.kind === "source" ? " You run Argus from source: update with git pull." : d.cannot ? " " + d.cannot : "")
    + (d.mode === "auto" ? " New versions download in the background and install when you quit Argus." : "")
    + " Each download is checked against the release's checksums before it installs. Your data is never touched.";
  return setRow("Updates", text, sel, setBtn("Check now", "activity", async (e) => {
    e.target.closest("button").disabled = true; const r = await api("/api/update/check", { method: "POST" });
    toast(r.error || (r.available ? `Argus ${r.latest} is available` : r.check_error ? "Couldn't reach GitHub. Try again later." : "You have the latest version"), !!(r.error || r.check_error));
    updateBar(r); renderSettings(); }));
}


// Settings > Browser > Signed agent identity (Web Bot Auth): sites can check that requests come from this Argus.
function signedAgent(sa, patch) {
  const url = h("input", { class: "input", placeholder: "https://argus.example.com", value: sa.url || sa.suggested || "", spellcheck: false });
  const result = h("p", { class: "muted small", "aria-live": "polite" });
  const check = async () => {
    result.textContent = "Checking with Cloudflare…";
    const r = await api("/api/browser/signed-agent/check", { method: "POST", body: {} });
    result.textContent = r.error ? r.error : `Cloudflare answered ${r.status}: ${r.verdict}.`;
  };
  return h("div", {},
    h("p", { class: "muted", text: "Instead of hiding that it's automated, Argus can sign every request it makes with a key of this Argus's own. Sites and Cloudflare can then check it's really your Argus and choose to let it in. Nothing about your browsing is faked." }),
    setRow("Address of this Argus", "Sites fetch your public key from here, so it must be https:// and reachable from the internet.",
      h("span", { class: "row-inline" }, url, setBtn("Save", "check", () => patch({ signed_agent_url: url.value.trim() })))),
    setRow("Sign requests as this Argus", sa.url ? "Adds Signature, Signature-Input and Signature-Agent headers to the browser's requests." : "Save the address first.",
      switchEl(sa.on, (v) => patch({ signed_agent: v }))),
    sa.url ? setRow("Your public key", null, h("span", { class: "sa-key" },
      h("code", { class: "small", text: sa.keyid, title: "Key ID (JWK thumbprint)" }),
      h("a", { href: sa.directory, target: "_blank", rel: "noopener", class: "small", text: "Key directory" }))) : null,
    sa.url && !sa.served_here ? h("p", { class: "muted small warn-text", text: "That address isn't this server's own, so the key directory must be reachable there (for example through your reverse proxy)." }) : null,
    sa.on ? setRow("Check it", "Sends one signed request to Cloudflare's checker. Until you register, the right answer is 401: signed correctly, key not registered yet.", setBtn("Check", "shield", check)) : null,
    result,
    h("details", { class: "small" }, h("summary", { text: "Register with Cloudflare so sites let Argus in" }),
      h("ol", {},
        h("li", { text: "Switch on signing above and make sure the Key directory link opens from the internet." }),
        h("li", { text: "In the Cloudflare dashboard, open BotBase > Submission form. Choose Web Bot Auth and paste the Key directory link as the Signature URL." }),
        h("li", { text: "When approved (it can take a day), sites on Cloudflare that allow verified bots let Argus in. Each site can still say no." }))));
}


// Settings > Browser API > Workers: more Argus servers for more browsers at once.
async function workersPanel() {
  const d = await api("/api/bip/workers");
  if (d.error) return h("p", { class: "muted", text: d.error });
  const cap = (c) => !c ? "paused" : !c.ok ? (c.error || "can't reach it") :
    `${c.live}/${c.max} browsers${c.free_mb != null ? ` · ${(c.free_mb / 1024).toFixed(1)} GB free` : ""}${c.low_memory ? " · low on memory" : ""}`;
  const row = (w) => h("div", { class: "set-row" },
    h("div", { class: "set-row-t" }, h("b", { text: w.name }),
      h("small", { class: "muted", text: `${w.url} · ${cap(w.capacity)}${w.from_env ? " · from ARGUS_POOL_WORKERS" : ""}` })),
    w.from_env ? null : h("div", { class: "set-row-r" },
      switchEl(w.enabled, async (v) => { const r = await api(`/api/bip/workers/${w.id}`, { method: "PATCH", body: { enabled: v } }); toast(r.error || (v ? "Using it again" : "Paused: no new sessions go there"), !!r.error); renderSettings(); }, "Use this worker"),
      setBtn("Remove", "trash", async () => {
        if (!confirm(`Remove "${w.name}"? Sessions already open there keep running until they close, but Argus stops sending calls to them.`)) return;
        const r = await api(`/api/bip/workers/${w.id}`, { method: "DELETE" }); toast(r.error || "Removed", !!r.error); renderSettings();
      })));
  const here = d.here || {};
  return h("div", {},
    h("p", { class: "muted", text: "One Argus runs as many browsers as its memory allows. For more, run extra Argus servers as workers. Keys and limits stay here; new sessions open here while there's room, then on the worker with the most room. Sessions with saved sign-ins or DevTools always stay here." }),
    setRow("This Argus", `${here.live || 0}/${here.max || 0} browsers${here.free_mb != null ? ` · ${(here.free_mb / 1024).toFixed(1)} GB free` : ""}`, null),
    ...d.workers.map(row),
    h("div", { class: "ap-bar" }, h("span", { class: "spacer" }), setBtn("Add a worker", "plus", addWorker, true)));
}

function addWorker() {
  modal((box, close) => {
    const name = h("input", { class: "input", placeholder: "worker 1" });
    const url = h("input", { class: "input", placeholder: "http://worker1:7860", spellcheck: false });
    const key = h("input", { class: "input", type: "password", placeholder: "argus_bk_…", autocomplete: "off", spellcheck: false });
    const save = h("button", { class: "btn", onclick: async () => {
      save.disabled = true; save.textContent = "Checking…";
      const r = await api("/api/bip/workers", { method: "POST", body: { name: name.value, url: url.value, key: key.value } });
      save.disabled = false; save.textContent = "Add";
      if (r.error) return toast(r.error, true);
      toast("Worker added"); close(); renderSettings();
    } }, "Add");
    box.append(h("h2", { text: "Add a worker" }),
      h("p", { class: "muted", text: "Another Argus server, started with ARGUS_WORKER_KEY (see deploy/docker/compose.pool.yaml), or one where you made a Browser API key for this Argus." }),
      h("div", { class: "field" }, h("label", { text: "Name" }), name),
      h("div", { class: "field" }, h("label", { text: "Address" }), url),
      h("div", { class: "field" }, h("label", { text: "Its Browser API key" }), key),
      h("div", { class: "modal-actions" }, h("button", { class: "btn ghost", onclick: close }, "Cancel"), save));
  });
}
