// What the island looks like (Mac app): a black pill at the top of the screen that comes out of the camera notch and takes the
// form of what Argus is doing: a small one (dot), one line, a pill with a few words and a line below them, and open, for when
// there is more to read or the pointer rests on it. Everything that moves is a spring, so nothing jumps: a new form begins
// wherever the old one is. island.js says what to show; nothing here knows why.
//
//   const view = ArgusIslandView({ size(width, height), gone() });
//   view.show({ look: "none" | "dot" | "line" | "pill" | "open", … }); // see EMPTY
//   view.wave([count, values]);                                     // how loud you are: 31.25 values a second
//   view.saying({ n, text, secs, loud, at });                       // what Argus says, and how loud each thirtieth of a second is
//   view.notch(width, height); view.pointer(x, y);
window.ArgusIslandView = (on) => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const { el } = window.ArgusAsk;
  const root = document.body, calm = matchMedia("(prefers-reduced-motion: reduce)"), NS = "http://www.w3.org/2000/svg";
  const island = $("island"), glow = $("glow"), tintGlow = glow.querySelector(".tint"), hair = $("hair"), rim = $("rim"), comet = [...$("comet").querySelectorAll("path")], spark = $("spark"),
    word = $("word"), time = $("time"), x = $("x"), line = $("line"), panel = $("panel"), main = $("main"), wait = $("wait"), steps = $("steps"), foot = $("foot"), room = $("room"),
    owlBox = $("owl"), app = $("app"), ring = $("ring"), turn = ring.querySelector(".turn"), face = $("face"), glyph = $("glyph"), bars = $("bars");
  const owl = window.ArgusOwl(owlBox);

  const MID = 340, OPEN = 440, PILL = 456, TALL = 600; // the middle of the panel (island_mac.WIDE / 2), how wide it is, and the most it may grow
  const HEAD = 38, GAP = 8;                 // on a screen without a notch: where the panel begins, and how far below the edge the pill floats
  const SIDE = 30;                          // from the pill's edge to what's in it
  const EMPTY = {
    look: "none", tone: "work",             // the form, and the colour: hear, work, ask, done, bad
    mood: "rest", target: null,             // the owl's face, and where on the screen it looks
    word: "", since: 0,                     // beside the notch: "Listening", and how long it has been working
    lane: "",                               // beside the owl: "you" or "argus" (the voice), else the request
    request: "", before: "", text: "", waiting: false,
    app: "", turning: false, glyph: "",     // the app it's in (or a symbol of what it does), with the ring turning round it
    steps: [], now: false, line: null,      // the last steps, whether the last one is still going on, and the one for the line
    ask: null, next: "", hint: "", stop: false, open: false,
  };
  let M = EMPTY, notch = [0, 0], lineWide = 0, sized = "", touched = false;

  // ---------------------------------------------------------------- small drawings
  const ICON = {
    click: "M5 3.6l14.4 7.6-6.3 1.9-2.7 6.1z", type: "M9 4h1c1.2 0 2 .8 2 2v12c0 1.2-.8 2-2 2H9M15 4h-1c-1.2 0-2 .8-2 2v12c0 1.2.8 2 2 2h1M10 12h4",
    key: "M5 6h14a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2zM8 14.5h8M7 10h.01M11 10h.01M15 10h.01", menu: "M5 7h14M5 12h14M5 17h9",
    scroll: "M12 4v16M8 8l4-4 4 4M8 16l4 4 4-4", drag: "M12 3v18M3 12h18M9 6l3-3 3 3M9 18l3 3 3-3M6 9l-3 3 3 3M18 9l3 3-3 3",
    open: "M14 4h6v6M20 4l-9 9M18 14v4a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4", look: "M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12zM12 9a3 3 0 1 1 0 6 3 3 0 0 1 0-6z",
    wait: "M12 3a9 9 0 1 1 0 18 9 9 0 0 1 0-18zM12 7.5V12l3 2", select: "M4 6l1.6 1.6L8.5 5M4 13.500l1.6 1.600L8.500 12.500M12.500 7H20M12.500 14H20M5 20h15",
    write: "M4 20l1-4.200L15.900 4.900a1.900 1.900 0 0 1 2.700 0l.5.5a1.900 1.900 0 0 1 0 2.700L8.200 19zM14 6.800l3.200 3.200M13 20h7",
    code: "M8 7l-5 5 5 5M16 7l5 5-5 5M13.500 5l-3 14", stop: "M8 7h8a1 1 0 0 1 1 1v8a1 1 0 0 1-1 1H8a1 1 0 0 1-1-1V8a1 1 0 0 1 1-1z", web: "M12 3a9 9 0 1 1 0 18 9 9 0 0 1 0-18zM3 12h18M12 3c5 5 5 13 0 18M12 3c-5 5-5 13 0 18",
    file: "M7 3h7l5 5v11a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2zM14 3v5h5", tool: "M12 3l1.900 5.600L19.500 10.500l-5.600 1.900L12 18l-1.900-5.600L4.500 10.500l5.600-1.900zM19 16v5M16.500 18.500h5",
    mail: "M4 5h16a1.500 1.500 0 0 1 1.500 1.500v11A1.500 1.500 0 0 1 20 19H4a1.500 1.500 0 0 1-1.500-1.500v-11A1.500 1.500 0 0 1 4 5zM3 7l9 6.500L21 7", yes: "M5 12.500l4.500 4.500L19 7.500", no: "M7 7l10 10M17 7L7 17",
  };
  ICON.draw = ICON.write;
  ICON.size = "M14 4h6v6M20 4l-7 7M10 20H4v-6M4 20l7-7";
  function icon(kind) {
    const s = document.createElementNS(NS, "svg"), p = document.createElementNS(NS, "path");
    s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("class", "icon"); p.setAttribute("d", ICON[kind] || ICON.tool); s.append(p);
    return s;
  }
  // "Pressing ⌘S": the keys as they look on the keyboard.
  function wording(step) {
    if (!step.keys || !step.keys.length) return [el("span", "", step.text)];
    const keys = el("span", "keys"); keys.append(...step.keys.map((k) => el("kbd", "", k)));
    return [el("span", "", "Pressing"), keys];
  }

  // ---------------------------------------------------------------- springs
  const S = {};
  const spring = (name, v, k, c) => { S[name] = { v, d: 0, to: v, k, c }; };
  spring("w", 120, 330, 26); spring("h", 0, 285, 24); spring("r", 10, 300, 32); spring("y", 0, 300, 30); // the pill: width, lower edge, corners, upper edge
  spring("ox", MID, 310, 27); spring("oy", 0, 310, 27); spring("os", 4, 300, 25);                         // the owl: middle and size
  spring("ax", MID, 310, 27); spring("ay", 0, 310, 27); spring("as", 0, 300, 22);                         // the app
  spring("tx", 66, 310, 30); spring("ty", 0, 310, 30);                                                    // the line: how far from the pill's end, and its top
  spring("glow", 0, 90, 19);
  function move(dt) {
    let busy = false;
    for (const k in S) {
      const a = S[k];
      if (Math.abs(a.to - a.v) < 0.04 && Math.abs(a.d) < 0.4) { a.v = a.to; a.d = 0; continue; }
      busy = true;
      if (calm.matches) { a.v += (a.to - a.v) * Math.min(1, dt * 18); a.d = 0; continue; }
      const n = Math.ceil(dt / 0.005), closing = M.look === "none" || M.look === "dot" ? 1.35 : 1; // it opens with a little swing, and closes calmly
      for (let i = 0; i < n; i++) { a.d += (a.k * (a.to - a.v) - a.c * closing * a.d) * dt / n; a.v += a.d * dt / n; }
    }
    return busy;
  }

  // The outline: a pill, round at both ends. Beside the notch it hangs from it, and the two flow into each other.
  const curve = (w, h, r, y) => Math.max(0, Math.min(r * 1.28, w / 2, (h - y) / 2)); // how far from a corner it begins to bend
  function outline(w, h, r, y, closed) {
    const a = MID - w / 2, b = MID + w / 2, f = (v) => v.toFixed(2), half = Math.max(0, (h - y) / 2);
    const k = curve(w, h, r, y), full = Math.min(1, Math.max(0, (k / (half || 1) - 0.6) / 0.4));
    const c = k * (0.34 + 0.108 * full * full * (3 - 2 * full)); // a half circle at the ends of a pill, a softer corner where it's open
    const side = `L${f(a + k)} ${f(y)}C${f(a + c)} ${f(y)} ${f(a)} ${f(y + c)} ${f(a)} ${f(y + k)}L${f(a)} ${f(h - k)}C${f(a)} ${f(h - c)} ${f(a + c)} ${f(h)} ${f(a + k)} ${f(h)}`
      + `L${f(b - k)} ${f(h)}C${f(b - c)} ${f(h)} ${f(b)} ${f(h - c)} ${f(b)} ${f(h - k)}L${f(b)} ${f(y + k)}C${f(b)} ${f(y + c)} ${f(b - c)} ${f(y)} ${f(b - k)} ${f(y)}`;
    if (!notch[0] || y <= 0) return `M${MID} ${f(y)}${side}Z`;
    const n = Math.max(0, Math.min(notch[0] / 2, w / 2 - k - y)), m = MID - n, e = MID + n; // where the notch comes down, with a small curve into the pill
    return `M${f(m)} 0C${f(m)} ${f(y * 0.55)} ${f(m - y * 0.45)} ${f(y)} ${f(m - y)} ${f(y)}${side}L${f(e + y)} ${f(y)}C${f(e + y * 0.45)} ${f(y)} ${f(e)} ${f(y * 0.55)} ${f(e)} 0${closed ? "Z" : ""}`;
  }

  const voice = () => M.look !== "open" && (M.lane === "you" || M.lane && M.tone !== "work"); // the voice has the place of the app
  // Where everything goes in this form.
  function aim() {
    const [nw, nh] = notch, y = nw ? 5 : GAP, head = root.dataset.form === "pill" ? nh || y + 6 : nh || HEAD, to = (o) => { for (const k in o) S[k].to = o[k]; };
    panel.style.top = `${head}px`;
    if (M.look === "open") {
      const h = Math.min(TALL, head + panel.offsetHeight), a = MID - OPEN / 2, b = MID + OPEN / 2;
      to({ w: OPEN, h, r: 44, y, ox: a + SIDE + 21, oy: head + 38, os: 58, ax: b - SIDE - 11, ay: (y + head) / 2 + 2, as: M.app ? 20 : 0, glow: 1 });
    } else if (M.look === "pill") {
      const h = Math.min(TALL, head + panel.offsetHeight), a = MID - PILL / 2, b = MID + PILL / 2, mid = (y + h) / 2;
      to({ w: PILL, h, r: 56, y, ox: a + 46, oy: mid, os: Math.min(54, h - y - 13), ax: b - 46, ay: mid, as: M.ask ? 0 : voice() ? 32 : 28, tx: 84, ty: head + room.offsetTop - 2, glow: 1 });
      panel.style.setProperty("--mid", `${mid - head}px`);
      line.style.width = `${PILL - 84 - 78}px`;
    } else if (M.look === "line") {
      const h = nw ? nh + 37 : y + 48, end = (h - y) / 2, big = nw ? 44 : 34, tx = end + big / 2 + 11, bars = voice() ? 9 : 0, w = Math.max(nw ? nw + 164 : 320, lineWide + tx + end + 30 + bars * 2);
      to({ w, h, r: end, y, ox: MID - w / 2 + end + 1, oy: y + end, os: big, ax: MID + w / 2 - end - 1 - bars, ay: y + end, as: nw ? 27 : 22, tx, ty: nw ? nh + 2 : y + end - 13, glow: 0.8 });
      line.style.width = `${w - tx - end - 24 - bars * 2}px`;
    } else if (M.look === "dot") {
      const w = (nw || 40) + 92, h = nw ? nh + 4 : y + 34, end = (h - y + (nw ? 1 : 0)) / 2, top = nw ? 4 : y;
      to({ w, h, r: end, y: top, ox: MID - w / 2 + end + 3, oy: (top + h) / 2, os: 25, ax: MID + w / 2 - end - 3, ay: (top + h) / 2, as: 15, glow: 0.4 });
    } else if (nw) to({ w: nw, h: nh, r: 9, y: 0, ox: MID, oy: nh / 2, os: 4, ax: MID, ay: nh / 2, as: 0, glow: 0 });
    else to({ w: 90, h: -8, r: 17, y: -42, ox: MID, oy: -25, os: 4, ax: MID, ay: -25, as: 0, glow: 0 }); // up and away
    const size = M.look === "none" ? [0, 0] : [Math.ceil(S.w.to), Math.ceil(S.h.to)];
    if (sized !== String(size)) { sized = String(size); on.size(...size); }
  }

  // ---------------------------------------------------------------- one frame
  let going = 0, last = 0, spin = 0, run = 0, light = { rim: 0, comet: 0, tint: 0 }, level = 0, odd = false, clock = "", drawn = "";
  const soft = (was, to, dt, fast = 9) => was + (to - was) * Math.min(1, dt * fast);

  function frame(t) {
    const dt = Math.min(0.05, Math.max(0.001, (t - last) / 1000));
    if (odd && !M.lane) { odd = false; going = requestAnimationFrame(frame); return; } // nothing moves but the owl: half the frames do
    last = t;
    const busy = move(dt);
    odd = !busy;
    level = sound(dt);

    const w = Math.max(20, S.w.v), y = notch[0] ? Math.max(0, S.y.v) : S.y.v, h = Math.max(y, S.h.v), a = MID - w / 2, b = MID + w / 2, shape = outline(w, h, S.r.v, y, true);
    if (shape !== drawn) {
      drawn = shape;
      island.style.clipPath = `path("${shape}")`;
      const edge = outline(w, h, S.r.v, y, false);
      for (const p of [hair, rim, ...comet]) p.setAttribute("d", edge);
      Object.assign(glow.style, { transform: `translate(${a}px, ${y}px)`, width: `${w}px`, height: `${h - y}px`, borderRadius: `${curve(w, h, S.r.v, y)}px` });
      const mid = (y + (notch[1] || HEAD)) / 2 + 2;
      word.style.transform = `translate(${a + SIDE}px, ${mid - 10}px)`;
      time.style.transform = `translate(${b - 60 - SIDE - (M.app ? 30 : 0)}px, ${mid - 10}px)`;
      x.style.transform = `translate(${b - SIDE - 23}px, ${mid - 12}px)`;
    }
    if (busy) line.style.transform = `translate(${(a + S.tx.v).toFixed(2)}px, ${S.ty.v.toFixed(2)}px)`;

    // the light around it: your voice, its voice, a question; and while it works something that runs along the edge
    const beat = Math.sin(t / 420) * 0.5 + 0.5, tone = M.tone, voiced = M.lane === "you" || M.lane === "argus";
    const shine = tone === "ask" ? 0.6 + beat * 0.4 : voiced ? 0.32 + level * 0.68 : tone === "done" || tone === "bad" ? 0.75 : 0.1;
    light.rim = soft(light.rim, shine, dt, 12); light.tint = soft(light.tint, tone === "work" && !voiced ? 0.34 + beat * 0.12 : shine * 0.8, dt, 10);
    light.comet = soft(light.comet, tone === "work" && M.turning ? 1 : 0, dt, 5);
    glow.style.opacity = Math.min(1, Math.max(0, S.glow.v)).toFixed(3); tintGlow.style.opacity = light.tint.toFixed(3);
    hair.style.opacity = Math.min(1, S.glow.v).toFixed(2); rim.style.opacity = (light.rim * Math.min(1, S.glow.v)).toFixed(3);
    if (light.comet > 0.01) {
      run = (run + dt / 2.5) % 1;
      const head = (run < 0.88 ? run / 0.88 : 1) * 134;
      comet.forEach((p, i) => { const long = [32, 21, 12, 4][i]; p.setAttribute("stroke-dasharray", `${long} 300`); p.setAttribute("stroke-dashoffset", (long - head).toFixed(2)); });
      const at = hair.getPointAtLength(hair.getTotalLength() * Math.min(1, head / 100));
      spark.setAttribute("cx", at.x.toFixed(1)); spark.setAttribute("cy", at.y.toFixed(1)); spark.style.opacity = head <= 100 ? 1 : Math.max(0, 1 - (head - 100) / 12);
    }
    comet[0].parentNode.style.opacity = (light.comet * Math.min(1, S.glow.v)).toFixed(3);

    // the owl and the app
    const o = Math.max(0.01, S.os.v / 64), i = Math.max(0.01, S.as.v / 32);
    owlBox.style.transform = `translate(${(S.ox.v - 32 * o).toFixed(2)}px, ${(S.oy.v - 36 * o).toFixed(2)}px) scale(${o.toFixed(4)})`;
    owlBox.style.opacity = Math.min(1, Math.max(0, (S.os.v - 5) / 14)).toFixed(2);
    app.style.transform = `translate(${(S.ax.v - 16 * i).toFixed(2)}px, ${(S.ay.v - 16 * i).toFixed(2)}px) scale(${i.toFixed(4)})`;
    app.style.opacity = Math.min(1, Math.max(0, S.as.v / 10)).toFixed(2);
    spin = (spin + dt * 250) % 360;
    turn.setAttribute("transform", `rotate(${spin.toFixed(1)} 24 24)`);
    ring.style.opacity = M.turning && M.look !== "open" ? "1" : "0";
    owl.level = voiced ? level : 0;
    owl.tick(dt);

    const secs = M.since ? Math.max(0, Math.floor((Date.now() - M.since) / 1000)) : 0, said = secs >= 2 ? `${Math.floor(secs / 60)}:${String(secs % 60).padStart(2, "0")}` : "";
    if (said !== clock) time.textContent = clock = said;
    follow(dt);

    if (M.look === "none" && !busy) { going = 0; on.gone(); } else going = requestAnimationFrame(frame);
  }
  const wake = () => { if (!going) { last = performance.now(); odd = false; going = requestAnimationFrame(frame); } };

  // ---------------------------------------------------------------- the voice, as a line of bars: yours flows into the owl, its own flows out
  const trace = $("trace"), pen = trace.getContext("2d"), WIDE = 306, HIGH = 46, BAR = 6, small = bars.getContext("2d");
  const you = { from: 0, all: [], head: 0, gain: 0.02 }, tall = new Array(9).fill(4);
  let says = null;
  trace.width = WIDE * 2; trace.height = HIGH * 2; pen.scale(2, 2); bars.width = 192; bars.height = 132; small.scale(3, 3);
  const paint = (on, wide, ...colours) => { const g = on.createLinearGradient(0, 0, wide, 0); colours.forEach((c, i) => g.addColorStop(i / (colours.length - 1), c)); return g; };
  const YOU = paint(pen, WIDE, "#8f80ff", "#5eead4"), ARGUS = paint(pen, WIDE, "#b3a9ff", "#7c6cff");
  const YOURS = paint(small, 64, "#8f80ff", "#5eead4", "#5eead4", "#c084fc"), ITS = paint(small, 64, "#6d5cf5", "#c9c2ff", "#6d5cf5");

  function wave([count, values]) {
    if (count < you.from + you.all.length - 400 || count > you.from + you.all.length + 60) { you.from = Math.max(0, count - values.length); you.all = []; you.head = count - 5; }
    for (let i = Math.max(you.from + you.all.length, count - values.length); i < count; i++) {
      const v = values[values.length - (count - i)] || 0;
      you.all.push(v);
      you.gain = Math.max(0.012, v, you.gain * 0.995); // loud and soft voices fill the same height
    }
    if (you.all.length > 700) { you.from += 350; you.all.splice(0, 350); }
  }
  const mine = (i) => { const v = you.all[i - you.from]; return v == null ? 0 : Math.pow(Math.min(1, v / you.gain), 0.8); };
  const its = (i) => (says && says.loud[i]) || 0;

  function sound(dt) { // draws the line, and says how loud it is right now
    let head = 0, value = null;
    if (M.lane === "you") {
      const newest = you.from + you.all.length;
      you.head = Math.min(newest, you.head + dt * 31.25 * (newest - you.head > 9 ? 1.3 : newest - you.head < 3 ? 0.85 : 1)); // a little behind, so it flows evenly
      if (newest - you.head > 25) you.head = newest - 5;
      head = you.head; value = mine;
    } else if (M.lane === "argus" && says) { head = Math.max(0, (Date.now() / 1000 - says.at - 0.12) * 30); value = its; }
    if (!value) return 0;
    const loud = Math.max(value(Math.floor(head)), value(Math.floor(head) - 1) * 0.8);
    if (M.look !== "open") { // nine bars at the end of the pill: the newest in the middle, and it spreads from there
      small.clearRect(0, 0, 64, 44);
      small.fillStyle = M.lane === "you" ? YOURS : ITS;
      for (let i = -4; i <= 4; i++) {
        const out = Math.abs(i), at = Math.floor(head - out * 1.7), v = Math.min(1, Math.max(value(at), value(at - 1)) * (1.04 - out * out * 0.043) * (0.86 + 0.14 * Math.sin(at * 1.9 + i * 2.3)));
        tall[i + 4] = soft(tall[i + 4], 4 + 36 * v, dt, 24);
        small.beginPath(); small.roundRect(32 + i * 6.4 - 1.8, 22 - tall[i + 4] / 2, 3.6, tall[i + 4], 1.8); small.fill();
      }
      return loud;
    }
    pen.clearRect(0, 0, WIDE, HIGH);
    pen.fillStyle = M.lane === "you" ? YOU : ARGUS;
    const newest = Math.floor(head / 2), out = M.lane === "argus";
    for (let k = newest; ; k--) {
      const age = head / 2 - k, away = age * BAR;
      if (away > WIDE) break;
      const v = Math.max(value(2 * k), value(2 * k + 1)), h = 3 + (HIGH - 5) * v * Math.min(1, 0.35 + age * 0.5);
      pen.globalAlpha = Math.min(1, age * 0.8 + 0.1) * Math.min(1, (WIDE - away) / (out ? 170 : 46)) * (0.34 + 0.66 * Math.min(1, v * 2.4));
      pen.beginPath(); pen.roundRect(out ? away : WIDE - away - 3, (HIGH - h) / 2, 3, h, 1.5); pen.fill();
    }
    pen.globalAlpha = 1;
    return loud;
  }

  // ---------------------------------------------------------------- words that come one by one
  const key = (w) => w.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, "");
  let words = [];
  function tokens(text) {
    const all = [];
    text.split(/\n+/).forEach((row, i) => { if (i) all.push({ br: true, text: "", key: "\n" }); for (const w of row.split(/\s+/)) if (w) all.push({ text: w, key: key(w) || w }); });
    return all;
  }
  // Which of the words on screen each new one is, or -1: a word that stays doesn't move, even when one before it was corrected.
  function kept(old, next) {
    const n = old.length, m = next.length, keep = new Array(m).fill(-1);
    let a = 0;
    while (a < n && a < m && old[a].key === next[a].key) { keep[a] = a; a++; }
    if (a === n || (n - a) * (m - a) > 40000) return keep;
    const wide = m - a + 1, best = new Uint16Array((n - a + 1) * wide);
    for (let i = n - 1; i >= a; i--) for (let j = m - 1; j >= a; j--) {
      const at = (i - a) * wide + j - a;
      best[at] = old[i].key === next[j].key ? best[at + wide + 1] + 1 : Math.max(best[at + wide], best[at + 1]);
    }
    for (let i = a, j = a; i < n && j < m;) {
      const at = (i - a) * wide + j - a;
      if (old[i].key === next[j].key) keep[j++] = i++;
      else if (best[at + wide] >= best[at + 1]) i++; else j++;
    }
    return keep;
  }
  function write(text) {
    const next = tokens(text), keep = kept(words, next), gone = new Set(words);
    let fresh = 0, before = null;
    const now = next.map((t, i) => {
      const w = keep[i] >= 0 ? words[keep[i]] : { ...t, el: el(t.br ? "i" : "span", t.br ? "br" : "w new", t.text) };
      if (keep[i] >= 0) { gone.delete(w); if (w.text !== t.text) { w.text = t.text; w.el.textContent = t.text; } }
      else if (!t.br) w.el.style.animationDelay = `${Math.min(fresh++ * 24, 460)}ms`;
      return w;
    });
    gone.forEach((w) => w.el.remove());
    for (const w of now) { const place = before ? before.nextSibling : main.firstChild; if (place !== w.el) main.insertBefore(w.el, place); before = w.el; }
    words = now;
    now.forEach((w, i) => { w.seen = keep[i] >= 0 ? (w.seen || 0) + 1 : 0; w.el.classList.toggle("maybe", M.tone === "hear" && !w.seen); }); // it isn't sure yet of what it just heard
    if (says) align();
  }

  // What it says lights up word by word. The sound is known before it plays: its words are spread over the moments with a voice in them.
  function align() {
    const spoken = says.text.split(/\s+/).filter(Boolean), a = spoken.map(key), shown = words.map((w) => w.key);
    says.marks = null; says.first = 0;
    let at = -1;
    for (const from of [says.from, 0]) {
      for (let i = from; i < shown.length && at < 0; i++) if (shown[i] === a[0] && (a.length < 2 || i + 1 >= shown.length || shown[i + 1] === a[1] || !a[1])) at = i;
      if (at >= 0) break;
    }
    if (at < 0) return; // it says something else than what's on screen
    says.first = at;
    const voiced = [0]; says.loud.forEach((v) => voiced.push(voiced[voiced.length - 1] + (v > 0.07 ? 1 : 0)));
    const all = voiced[voiced.length - 1] || 1, long = spoken.reduce((n, w) => n + w.length + 1.2, 0);
    let sum = 0, i = 0;
    says.marks = spoken.map((w, n) => {
      const part = sum / long * all; sum += w.length + 1.2;
      while (i < voiced.length - 1 && voiced[i + 1] <= part) i++;
      for (let k = at; k < Math.min(shown.length, at + 5); k++) if (shown[k] === a[n]) { at = k + 1; break; }
      return { secs: i / 30, word: at - 1 };
    });
  }
  function saying(s) {
    if ((s ? s.n : 0) === (says ? says.n : 0)) return;
    const from = s && says && says.marks ? says.marks[says.marks.length - 1].word + 1 : 0;
    says = s ? { ...s, from: Math.min(from, words.length), lit: -1 } : null;
    if (says) align();
    main.classList.toggle("told", !!(says && says.marks));
    if (!says) words.forEach((w) => w.el.classList.remove("lit", "at"));
    wake();
  }

  // Follow what's being said, or written; you can scroll yourself while the pointer is on it.
  function follow(dt) {
    let to = null;
    if (says && says.marks) {
      const secs = Date.now() / 1000 - says.at - 0.12;
      let now = -1;
      for (const m of says.marks) if (m.secs <= secs) now = m.word; else break;
      if (now !== says.lit) {
        says.lit = now;
        words.forEach((w, i) => { w.el.classList.toggle("lit", i <= now); w.el.classList.toggle("at", i === now); });
      }
      if (now >= 0 && words[now]) to = words[now].el.offsetTop - main.offsetTop - main.clientHeight * 0.45;
    } else if (M.tone === "hear" || M.now) to = main.scrollHeight;
    const most = main.scrollHeight - main.clientHeight;
    if (most > 1 && to != null && !touched) { const at = main.scrollTop, goal = Math.max(0, Math.min(most, to)); if (Math.abs(goal - at) > 1) main.scrollTop = at + (goal - at) * Math.min(1, dt * 8) + Math.sign(goal - at) * 0.5; }
    main.classList.toggle("up", most > 1 && main.scrollTop > 2); main.classList.toggle("down", most > 1 && main.scrollTop < most - 2);
  }

  // ---------------------------------------------------------------- the parts
  const put = (e, text) => { if (e.textContent !== text) e.textContent = text; };

  function drawSteps() {
    const want = M.steps.slice(-3);
    steps.hidden = !want.length;
    for (const li of [...steps.children]) if (!want.some((s) => String(s.id) === li.dataset.id)) li.remove();
    want.forEach((s, n) => {
      let li = [...steps.children].find((e) => e.dataset.id === String(s.id));
      if (!li) {
        li = el("li", "new"); li.dataset.id = s.id;
        const dot = el("span", "dot"), what = el("span", "what"); dot.append(icon(s.bad ? "no" : s.kind)); what.append(...(s.keys && s.keys.length ? [document.createTextNode("Pressing "), wording(s)[1]] : [s.text]));
        li.append(dot, what, el("span", "end"));
      }
      else if (s.kind === "write") put(li.querySelector(".what"), s.text); // it counts up
      if (steps.children[n] !== li) steps.insertBefore(li, steps.children[n] || null);
      const now = M.now && n === want.length - 1 && !s.bad, end = li.lastChild;
      li.classList.toggle("now", now); li.classList.toggle("no", !!s.bad);
      li.querySelector(".what").classList.toggle("shimmer", now);
      if (now || s.bad) end.replaceChildren(); else if (!end.firstChild) end.append(icon("yes"));
    });
  }

  let ticked = "", tickOf = null;
  function drawLine() {
    const s = M.line, is = s ? `${s.id} ${s.text} ${(s.keys || []).join()}` : "";
    let now = line.querySelector(".tick.in");
    if (!s || (is === ticked && now && lineWide)) return;
    const up = now && tickOf && tickOf.id === s.id && tickOf.kind === s.kind && s.kind === "write" && now.querySelector("span");
    if (up) { if (is !== ticked) up.textContent = s.text; } // it only counts up
    else if (is !== ticked || !now) {
      line.querySelectorAll(".out").forEach((e) => e.remove());
      line.querySelectorAll(".tick").forEach((e) => { e.className = "tick out"; setTimeout(() => e.remove(), 230); });
      now = el("div", "tick in");
      const parts = wording(s);
      if (M.turning || M.waiting) parts[0].className = s.keys && s.keys.length ? "" : "shimmer";
      now.append(...(s.kind ? [icon(s.kind)] : []), ...parts); line.append(now);
    }
    ticked = is; tickOf = s;
    now.style.right = "auto"; now.style.width = "max-content";
    const wide = Math.min(350, now.offsetWidth + 6);
    now.style.right = ""; now.style.width = "";
    lineWide = Math.max(lineWide, wide); // it grows with a longer step, and doesn't shrink and grow all the time
  }

  let shownApp = "";
  function drawApp() {
    const is = voice() ? "voice" : M.app ? `app ${M.app}` : M.glyph ? `is ${M.glyph}` : "";
    if (is === shownApp) return;
    if (shownApp && is) S.as.v *= 0.45; // the new one pops up
    shownApp = is;
    bars.hidden = !voice(); face.hidden = !M.app || voice(); glyph.replaceChildren();
    if (voice()) return;
    if (M.app) face.src = `/api/app-icon?name=${encodeURIComponent(M.app)}`; else if (M.glyph) glyph.append(icon(M.glyph));
  }
  face.onerror = () => { face.hidden = true; glyph.replaceChildren(icon("open")); };

  function show(what) {
    const was = M;
    M = { ...EMPTY, ...what };
    const form = M.look === "pill" || M.look === "open" ? M.look : root.dataset.form;
    if (form !== root.dataset.form && (was.look === "pill" || was.look === "open")) { panel.classList.remove("melt"); void panel.offsetWidth; panel.classList.add("melt"); }
    Object.assign(root.dataset, { look: M.look, form, tone: M.tone, lane: M.lane, row: M.look === "pill" && M.tone === "work" && M.line && M.line.text !== M.text ? "yes" : "" });
    if (M.look === "none") { // what was on it stays until it's gone
      if (was.look !== "none") { ticked = ""; lineWide = 0; aim(); wake(); }
      return;
    }
    if (was.look !== "line" && M.look === "line") lineWide = 0;
    if (M.word !== was.word || !word.firstChild) word.replaceChildren(el("span", "", M.word));
    put($("request"), M.request); put($("before"), M.before); $("before").hidden = !M.before;
    wait.hidden = !M.waiting; if (M.waiting) put(wait, M.text);
    main.hidden = M.waiting || !M.text;
    const text = M.waiting ? "" : M.text;
    if (text !== main.dataset.text) { main.dataset.text = text; write(text); if (was.tone !== M.tone) main.scrollTop = 0; }
    else if (was.tone === "hear" && M.tone !== "hear") words.forEach((w) => w.el.classList.remove("maybe"));
    drawSteps(); drawLine(); drawApp();
    if ($("asks").firstChild !== M.ask) $("asks").replaceChildren(...(M.ask ? [M.ask] : []));
    $("asks").hidden = !M.ask;
    put($("next"), M.next); $("next").hidden = !M.next;
    put($("hint"), M.hint); $("stop").hidden = !M.stop; $("open").hidden = !M.open; foot.hidden = !(M.hint || M.stop || M.open);
    owl.mood(M.mood);
    const at = M.target; // from the top of the screen's middle, where the owl sits
    owl.look(...(at ? [(at[0] - screen.width / 2) / (screen.width * 0.36), at[1] / (screen.height * 0.5) - 0.15] : [null]));
    if (M.steps.length > was.steps.length && was.steps.length) owl.nod();
    aim(); wake();
  }

  // ---------------------------------------------------------------- the pointer (the app tells where it is: this window is never the active one)
  function pointer(px, py) {
    const hit = px < 0 ? null : (document.elementFromPoint(px, py) || root).closest("button");
    touched = px >= 0;
    root.classList.toggle("touched", touched);
    document.querySelectorAll("button.over").forEach((b) => { if (b !== hit) b.classList.remove("over"); });
    if (hit) hit.classList.add("over");
  }

  new ResizeObserver(() => { if (M.look === "open" || M.look === "pill") { aim(); wake(); } }).observe(panel);
  aim(); for (const k in S) S[k].v = S[k].to;
  return { show, wave, saying, pointer, notch(w, h) { if (notch[0] === w && notch[1] === h) return; notch = [w, h]; drawn = ""; aim(); if (M.look === "none") for (const k in S) { S[k].v = S[k].to; S[k].d = 0; } wake(); } };
};
