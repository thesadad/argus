// The island (Mac app): Argus' place at the top of the screen. It comes out when you say "Hey Argus", and while Argus works in
// your apps, whoever asked for that. This is what it does; what it looks like is islandview.js, what it hears and says ears.py,
// its window island_mac.py. What you ask for goes to /api/chat like everything else, so the same things need your OK.
(() => {
  "use strict";
  const { post, label, card: askCard, question } = window.ArgusAsk;

  const GOES_ON = 600e3;  // for ten minutes the next request belongs to the same chat: "and now make it bigger"
  const READ = 500;       // characters of an answer that are read out; the rest is on screen
  const ON_IT = 1200;     // no sign of life after this many ms: it says "On it"
  const NEWS = 15e3;      // nothing said for this long while it works: it says that it's still at it
  const FRESH = 4500;     // news keeps the island open this long; then it's one line again
  const STAYS = 5000;     // how long it stays after the last word
  const ANSWER = 9;       // seconds in which you can answer a question without "Hey Argus"
  const TALK = 8;         // … and go on talking after any other answer
  const BYE = /^\W*(?:(?:no|ok(?:ay)?|alright|great)\W+)*(?:no|thanks?|thank you|that(?:[’']?s| is| will be) (?:all|it)|nothing(?: else)?|(?:good)?bye|i[’']?m (?:good|done))(?:\W+(?:thanks?|thank you|so much|very much|for now|argus|bye))*\W*$/i;
  const ALONE = 20;       // work that belongs to no chat (Claude Code) is over after so many seconds without a step
  const LISTENS = { id: "ear", kind: "", text: "I’m listening…" };
  const INSTEAD = /^\W*(?:no|not|wait|actually|instead|rather|i meant?)\b/i; // you correct what it's doing: it changes course at once

  let ear = { v: -1, phase: "idle", words: "", wave: [0, []], speaking: false, saying: null, app: "", work: null, asks: [], events: [] };
  let run = null;      // what it's doing for you, asked out loud
  let was = null;      // … and what it has just done
  const told = [];     // … whose answers it still says while it's at the next one already: { me, words, at, heard }
  let ask = null;      // the question that is open
  let mine = false;    // it's your turn to speak
  let note = "", bad = false, cid = null, last = 0, closing = 0, done = 0, called = 0;
  let over = false;    // the pointer rests on the island
  let quiet = null;    // the work you closed the island for: only a sign of it stays
  let heardNews = { id: 0, at: 0 };
  const later = [];    // what you asked for meanwhile
  const dealt = new Set(); // questions that are answered

  const tell = (what, more) => post("/api/island", Object.assign({ do: what }, more)).then((r) => r.json()).catch(() => ({}));
  const view = window.ArgusIslandView({ size: (width, height) => tell("size", { width, height }), gone: () => tell("gone", { busy: !!(run || ask) }) });

  // What an answer sounds like: no markdown, no paths, and not longer than you want to listen to.
  function aloud(text, max = READ) {
    let t = window.ArgusVoice.plain(text).replace(/(?:~|\/(?:Users|home)\/[^/\s]+)(?:\/[^/\s]+)*\/([^/\s]+)/g, "$1");
    if (t.length <= max) return t;
    const cut = t.slice(0, max), end = Math.max(cut.lastIndexOf(". "), cut.lastIndexOf("! "), cut.lastIndexOf("? "));
    t = end > max / 3 ? cut.slice(0, end + 1) : cut.replace(/\s+\S*$/, "") + ".";
    return max < READ ? t : `${t} The rest is on screen.`;
  }
  function short(me, text) { // thorough work: the summary it opens with is said, the whole of it is on screen
    if (!me || !me.deep) return text;
    const parts = text.split(/\n\s*\n/), n = parts.findIndex((p) => /^\s*(?:#|\||>|[*-]\s|\d+[.)]\s|---|```)/.test(p));
    return n > 0 ? `${parts.slice(0, n).join(" ").trim()} The full answer is on screen.` : text;
  }
  const say = (text, more) => tell("say", Object.assign({ text: aloud(text, more && more.update ? 160 : READ) }, more));

  // … and what it looks like: the words, without the marks around them.
  const tidy = (text) => String(text || "").replace(/```\w*\n?/g, "").replace(/!?\[([^\]]*)\]\([^)]*\)/g, "$1").replace(/^\s*#+\s*/gm, "")
    .replace(/^\s*[-*+]\s+/gm, "• ").replace(/\*\*|__|`/g, "").trim().slice(0, 1200);

  // ---------------------------------------------------------------- what you see
  const hearing = () => mine || ear.phase === "listening";
  const talking = () => ear.speaking && !!ear.saying;
  const asked = (me) => { const m = /([^.!?\n]*\?)\W*$/.exec(tidy(me.buf)); return m ? m[1].trim() : ""; }; // the question at the end of an answer
  // as much room as the words need: one line, the pill, or open; pointing at it opens it
  const form = (text, more = "") => (over || text.length > 150 || text.split("\n").length > 3 ? "open" : text.length < 40 && !/[\n?]/.test(text) && !more ? "line" : "pill");
  const small = (card) => !card.el.querySelector("pre, .why, ol") && card.el.querySelectorAll("button").length < 3; // a question with yes and no, and nothing to read
  const same = (a, b) => { const w = (t) => t.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, ""); return w(a).includes(w(b)); };
  const ends = (job) => (job.on ? 0 : 5 + Math.min(12, job.news ? job.news.text.length * 0.045 : 0));

  // Work in your apps that somebody else asked for: the chat, a scheduled agent, the bar, Claude Code.
  function others() {
    const j = ear.work;
    if (!j || j.chat && j.chat === (run || was || {}).cid || j.via === "voice" && !j.on) return null;
    const age = Date.now() / 1000 - j.at;
    if (j.on) return j.chat || age < ALONE ? j : null;
    return j.news && j.via !== "bar" && !j.here && quiet !== j.id && (over && age < 60 || age < ends(j)) ? j : null; // how it ended, for a moment
  }

  function doing(steps, busy) { // the part that is the same whoever asked
    const step = steps[steps.length - 1], app = step ? step.app : "";
    return {
      steps, now: busy, line: step || { id: 0, kind: "wait", text: "Thinking…" }, app, glyph: step && !app ? step.kind : "", turning: true,
      target: step && step.x != null ? [step.x, step.y] : null, tone: "work", stop: true,
      mood: talking() ? "talk" : !step || !busy ? "think" : step.kind === "look" ? "look" : "act", word: talking() ? "Speaking" : step ? "Working" : "Thinking",
    };
  }

  const empty = (me) => (me && me.count ? "Done." : "No answer came back. Please ask again.");
  function answer(me, says, note, bad) { // … and how it ended
    const text = tidy(note || me.buf || me.news) || empty(me), stopped = me && me.stopped;
    return { look: form(text), line: { id: text, kind: "", text }, glyph: bad ? "no" : stopped ? "stop" : "yes", tone: bad ? "bad" : me && !stopped ? "done" : "work", lane: says ? "argus" : "",
      mood: says ? "talk" : bad ? "bad" : stopped ? "rest" : "done", word: says ? "Speaking" : bad ? "Not done" : !me ? "" : stopped ? "Stopped" : "Done", request: me ? me.text : "", text, open: !!(me && cid) };
  }

  function telling(now, says) { // the earlier answer it's saying, or is about to say
    const is = says && told.find((o) => same(o.words, ear.saying.text));
    if (is) { while (told[0] !== is) told.shift(); is.heard = true; return is; }
    while (told.length && (told[0].heard || now - told[0].at > 2500)) { told.shift(); if (told.length) told[0].at = now; }
    return says ? null : told[0];
  }

  function model() {
    const now = Date.now(), says = talking(), hears = hearing() && !says, job = others(), lane = says ? "argus" : hears ? "you" : "";
    const next = later.length ? `Next: ${later.map((o) => o.text).join(" · ")}` : "";
    if (ask) {
      const q = ask.ev, work = run ? run.steps : job ? job.steps : [], app = (work[work.length - 1] || {}).app || "";
      return { look: small(ask) ? "pill" : "open", tone: "ask", mood: says ? "talk" : hears ? "listen" : "ask", word: "Question", lane, app, request: run ? run.text : job ? job.wish : "",
        text: question(q), ask: ask.el, hint: !ask.aloud ? "" : q.by_hand ? "Paying needs your click" : hears && ear.words ? `“${ear.words}”` : "Say “yes” or “no”" };
    }
    if (hearing() && !mine && !run && was && !tidy(ear.words)) { const a = answer(was, false, note, bad); return { ...a, look: a.look === "line" ? "pill" : a.look, lane: "you", mood: "listen", word: "Listening", hint: "Go on, I’m listening" }; } // the answer stays while it's your turn
    if (hearing()) {
      const text = tidy(ear.words).replace(/[\s.!…–-]+$/, "").replace(/^\p{Ll}/u, (c) => c.toUpperCase()), before = !run && was ? asked(was) : "";
      return { look: text || before ? "pill" : "line", line: LISTENS, tone: "hear", mood: now - called < 700 ? "called" : "listen", word: "Listening", lane: "you", text: text || LISTENS.text, waiting: !text,
        before, next: run ? `Still working on: ${run.text}` : next };
    }
    const first = telling(now, says);
    if (first) return { ...answer(first.me, says, "", false), next: run ? `Next: ${run.text}` : "", stop: !!run };
    if (run && run.stopped && !over) return { ...doing(run.steps, false), look: "line", line: { id: "stop", kind: "", text: "Stopping…" }, mood: "rest", app: "", glyph: "stop", turning: false, waiting: true };
    if (run) {
      const said = says ? tidy(ear.saying.text) : "", own = tidy(run.buf) || tidy(run.news);
      const text = note || (said && !said.startsWith("On it.") && !same(own, said) ? said : own); // what it says is what you see
      const look = over ? "open" : quiet === run ? "dot" : says || now - run.at < FRESH || !run.steps.length ? "pill" : "line";
      return { ...doing(run.steps, !run.buf.trim()), look, lane, since: run.began, request: run.text, text: text || (look === "open" ? "On it…" : run.text), waiting: look === "open" && !text, next, hint: "Say “stop”, or press Esc twice" };
    }
    if (was || note) return answer(was, says, note, bad);
    if (job) {
      if (job.news && job.news.id !== heardNews.id) heardNews = { id: job.news.id, at: now };
      const fresh = job.news && now - heardNews.at < FRESH, text = job.news ? tidy(job.news.text) : "";
      if (job.on) return { ...doing(job.steps, true), look: over ? "open" : quiet === job.id ? "dot" : fresh && job.via !== "bar" ? "pill" : "line", since: job.since * 1000,
        request: job.wish, text, hint: "Press Esc twice to stop", open: !!job.chat };
      return { look: form(text), line: { id: text, kind: "", text }, glyph: job.news.bad ? "no" : "yes", tone: job.news.bad ? "bad" : "done", mood: job.news.bad ? "bad" : "done", word: job.news.bad ? "Not done" : "Done", request: job.wish, text, open: !!job.chat };
    }
    return { look: "none" };
  }
  function draw() {
    view.show(model());
    view.saying(ear.speaking ? ear.saying : null);
  }

  // ---------------------------------------------------------------- what it does for you
  const KINDS = { Research: "web", Browser: "web", Social: "web", Documents: "file", Code: "code", Projects: "code", "Your knowledge": "look", "Email and calendar": "mail" };
  const IN_APPS = /^(?:desktop_(?!apps|show)|app_script$|use_claude_for_apps$|propose_plan$)/; // these steps come from the work itself, see fed()
  function step(me, one) { me.steps.push(one); if (me.steps.length > 12) me.steps.shift(); }
  function fed() {
    const j = ear.work;
    if (!run || !run.cid || !j || j.chat !== run.cid) return;
    for (const s of j.steps) {
      if (s.id > run.fed) { run.fed = s.id; step(run, s); }
      else { const i = run.steps.findIndex((o) => o.id === s.id); if (i >= 0) run.steps[i] = s; } // one that counts up, like the lines it has written
    }
  }

  function news(me, text) {
    me.news = text.trim(); me.said = me.at = Date.now(); note = "";
    say(me.news, { update: true });
  }

  function goesOn(me) { if (me.buf.trim()) { news(me, me.buf); me.buf = ""; } } // it said this before it went on: news, not the answer

  function handle(me, ev) {
    me.alive = true;
    switch (ev.type) {
      case "conversation": me.alive = false; me.cid = cid = ev.id; me.deep = !!ev.deep; break;
      case "text": if (ev.say) news(me, ev.text); else me.buf += ev.text; break;
      case "writing": { // a long text on its way into a tool: one step that counts up
        const id = `w${me.count}`, i = me.steps.findIndex((s) => s.id === id), one = { id, kind: "write", text: writingText(ev), app: "" };
        goesOn(me);
        if (i < 0) step(me, one); else me.steps[i] = one;
        break;
      }
      case "tool_call":
        goesOn(me); me.count++;
        if (!IN_APPS.test(ev.name)) step(me, { id: `t${me.count}`, kind: KINDS[typeof toolGroup === "function" ? toolGroup(ev.name) : ""] || "tool", text: label(ev.name), app: "" });
        break;
      case "blocked": step(me, { id: `t${++me.count}`, kind: "no", bad: true, text: ev.reason || "Not allowed", app: "" }); break;
      case "error": me.error = ev.text || "Something went wrong."; break;
      default: break; // questions come with the state, for every kind of work: see questions()
    }
    draw();
  }

  function questions() {
    if (ask && !ear.asks.some((q) => q.id === ask.id)) { dealt.add(ask.id); ask = null; if (run) run.said = Date.now(); }
    const q = ask ? null : ear.asks.find((one) => !dealt.has(one.id));
    if (!q) return;
    const card = ask = askCard(q, () => { dealt.add(q.id); if (ask === card) ask = null; if (run) run.said = Date.now(); draw(); }, true);
    card.aloud = q.via === "voice";
    if (card.aloud) sayQuestion(q);
  }
  const sayQuestion = (q) => say(question(q) + (q.by_hand ? " Paying needs your click." : ""), { listen: ANSWER, question: true });

  function back() { // you've unlocked the Mac: what it didn't say out loud meanwhile gets the time to be read
    if (ask) { if (ask.aloud) sayQuestion(ask.ev); }
    else if (!run && (was || note)) rest(Math.min(24e3, tidy(note || was.buf).length * 45));
  }

  function whatNow(at) { // it's on the same thing for a while: what that is
    const file = /^Writing (.+?)(?:…| · \d+ lines)$/.exec(at ? at.text : "");
    if (file) return `Still on it, writing ${file[1]}${at.app ? " in " + at.app : ""}.`;
    if (!at || !at.app) return "Still working on it.";
    return `Still on it, ${{ write: "writing", draw: "drawing", look: "checking how it looks" }[at.kind] || "working"} in ${at.app}.`;
  }

  async function start(text, app, language) {
    const now = Date.now(), steps = ear.work ? ear.work.steps : [];
    const me = run = { text, app, buf: "", news: "", steps: [], count: 0, fed: steps.length ? steps[steps.length - 1].id : 0, began: now, at: now, said: now,
      cid: null, alive: false, error: "", stopped: false, ctrl: new AbortController() };
    if (now - last > GOES_ON) cid = null;
    was = null; note = ""; bad = false; mine = false; closing = 0; quiet = null;
    draw();
    tell("busy", { on: true }); tell("show");
    let gap = NEWS;
    const early = setTimeout(() => { if (run === me && !me.alive) say(me.deep ? "On it. This can take a few minutes." : "On it.", { update: true }); }, ON_IT);
    const still = setInterval(() => {
      const at = me.steps[me.steps.length - 1];
      if (at && at.kind === "wait" && /\byou\b/.test(at.text)) me.said = Date.now(); // it waits for you, to let go of the mouse or unlock the Mac
      if (run !== me || ask || ear.speaking || hearing() || Date.now() - me.said < gap) return;
      gap = Math.min(gap * 2, 60e3); me.said = Date.now();
      say(whatNow(at), { update: true });
    }, 1000);
    try {
      const r = await fetch("/api/chat", { method: "POST", signal: me.ctrl.signal, headers: { "content-type": "application/json", "x-argus": "1" },
        body: JSON.stringify({ message: text, conversation_id: cid, bar: true, mode: "do", front_app: app || "", spoken: true, aloud: true, language: language || "" }) });
      if (r.status === 401) throw new Error("Open Argus and sign in first.");
      if (!r.ok) { const j = await r.json().catch(() => ({})); throw new Error(j.error || `Argus answered ${r.status}`); }
      const reader = r.body.getReader(), dec = new TextDecoder();
      for (let buf = ""; ;) {
        const { value, done: end } = await reader.read();
        if (end) break;
        buf += dec.decode(value, { stream: true });
        for (let i; (i = buf.indexOf("\n")) >= 0; buf = buf.slice(i + 1)) { if (buf.slice(0, i).trim()) handle(me, JSON.parse(buf.slice(0, i))); }
      }
    } catch (e) { if (e.name !== "AbortError") me.error = e.message || String(e); }
    clearTimeout(early); clearInterval(still);
    ended(me);
  }

  function ended(me) {
    if (run !== me) return;
    run = null; was = me; last = Date.now(); quiet = null;
    tell("busy", { on: false });
    const text = me.buf.trim();
    if (me.stopped) { note = "Stopped."; if (!later.length) say("Stopped."); }
    else if (me.error) { note = me.error; bad = true; say(`That didn’t work. ${me.error}`, { listen: TALK, follow: true }); }
    else { note = ""; say(short(me, text) || empty(me), later.length ? {} : /\?\W*$/.test(text) ? { listen: ANSWER } : { listen: TALK, follow: true }); }
    if (later.length) {
      const n = later.shift();
      if (!me.stopped && !me.error) told.push({ me, words: aloud(short(me, text) || empty(me)), at: Date.now(), heard: false });
      start(n.text, n.app, n.language);
      return;
    }
    rest(Math.min(24e3, Math.max(0, text.length - READ) * 45));
    draw();
  }

  async function stop() {
    const me = run, job = me ? null : others();
    tell("hush"); told.length = 0;
    if (!me) { await post("/api/stop", { conversation_id: job ? job.chat : "", apps: true }).catch(() => {}); return; } // something you started elsewhere
    me.stopped = true; note = "Stopping…"; draw();
    await post("/api/stop", { conversation_id: me.cid || "", apps: true }).catch(() => {});
    setTimeout(() => { if (run === me) { me.ctrl.abort(); ended(me); } }, 2500); // it doesn't have to finish its sentence
  }

  // ---------------------------------------------------------------- it comes and goes
  const rest = (more = 0) => { closing = Date.now() + STAYS + more; };
  async function close(soft = false) { // soft: not while the pointer is on it, you may be reading
    closing = 0;
    if ((await tell("close", { soft })).over) { rest(-2500); return; }
    if (run || ask || mine) return; // you said something in the meantime
    was = null; note = ""; bad = false; draw();
  }
  setInterval(() => {
    if (closing) {
      if (run || ask || ear.speaking || ear.locked || hearing()) closing = Math.max(closing, Date.now() + 2500);
      else if (Date.now() > closing) close(true);
    }
    if (run || was || note || ask || mine || ear.work) draw(); // some of it only lasts for a while
  }, 300);

  // ---------------------------------------------------------------- what Argus heard
  function heard(e) {
    switch (e.what) {
      case "called": mine = true; closing = 0; called = Date.now(); if (!run) { was = null; note = ""; bad = false; } break;
      case "ready": mine = true; break;
      case "nothing": case "silence": mine = false; if (!run && !ask) (was || note ? rest(-2500) : close()); break;
      case "stop": mine = false; if (ask) ask.answer(false, { spoken: true }); if (run) stop(); else { stop(); close(); } break;
      case "note": if (!run && !ask) { mine = false; was = null; note = e.text; bad = false; say(e.text, {}); rest(4000); } break;
      case "remind": // a reminder is due: it waits until you've finished speaking, and goes in between while Argus works
        if (hearing()) { setTimeout(() => heard(e), 1000); break; }
        if (e.aloud) say(e.text, {});
        if (!run && !ask) { was = null; note = e.text; bad = false; draw(); rest(15e3); }
        break;
      case "problem": mine = false; note = `I couldn’t turn that into text: ${e.text}`; bad = true; say("Sorry, I couldn’t turn that into text."); rest(); break;
      case "answer":
        mine = false;
        if (!ask) { start(e.text, ear.app, e.language); break; }
        if (e.rest) later.unshift({ text: e.rest, app: ear.app, language: e.language }); // "no, call it Plan B"
        ask.answer(e.yes, { spoken: true }).then((ok) => { if (!ok) say("For paying I need your click. Press Yes if it’s right."); });
        break;
      case "request":
        mine = false;
        if (ask && e.question) { say("Just yes or no, please.", { listen: ANSWER, question: true }); break; }
        if (!run && !ask && was && BYE.test(e.text)) { close(); break; }
        if (!run) { start(e.text, e.app, e.language); break; }
        if (INSTEAD.test(e.text)) { later.unshift({ text: e.text, app: e.app, language: e.language }); stop(); break; }
        later.push({ text: e.text, app: e.app, language: e.language });
        say("OK, after this.", { update: true });
        break;
      default: break;
    }
  }

  async function listen() {
    for (;;) {
      try {
        const r = await fetch(`/api/island?since=${ear.v}&done=${done}`, { cache: "no-store" });
        if (!r.ok) throw new Error(String(r.status));
        const away = ear.locked;
        ear = await r.json();
        fed();
        for (const e of ear.events) if (e.id > done) { done = e.id; heard(e); }
        questions();
        if (away && !ear.locked) back();
        view.wave(ear.wave);
        draw();
      } catch (e) {
        ear.v = -1;
        await new Promise((res) => setTimeout(res, 2000));
      }
    }
  }

  // ---------------------------------------------------------------- your hands
  const $ = (id) => document.getElementById(id);
  $("stop").onclick = stop;
  $("open").onclick = () => { const job = run || was ? null : others(); tell("open", { conversation_id: job ? job.chat : cid || "" }); if (job) quiet = job.id; else close(); };
  $("x").onclick = () => {
    const job = others();
    over = false;
    if (ask) ask.answer(false);
    else if (run) { quiet = run; tell("hush"); }                       // it goes on working; a question opens it again
    else if (was || note) close();
    else if (job) quiet = job.id;
    draw();
  };

  let resting = 0, native = false;
  function pointer(x, y) { // resting on it for a moment opens it; passing by doesn't
    view.pointer(x, y);
    if (x < 0) { clearTimeout(resting); resting = 0; if (over) { over = false; draw(); } }
    else if (!over && !resting) resting = setTimeout(() => { resting = 0; over = true; draw(); }, 160);
  }
  window.island = { // the app calls these
    shown: ([w, h]) => { view.notch(w, h); draw(); },
    pointer: (x, y) => { native = true; pointer(x, y); },
  };
  document.addEventListener("mousemove", (e) => { if (!native) pointer(...(document.elementFromPoint(e.clientX, e.clientY).closest("#island") ? [e.clientX, e.clientY] : [-1, -1])); });

  draw();
  listen();
})();
