// What Argus draws on top of your screen: a transparent, click-through window over the whole display (Mac app). It shows what
// /api/overlay says: the work itself (a frame around the window it's using, its own pointer, the keys it presses, a light over
// what it reads), and the marks of "Show me" (pointer, ring, arrow, caption). Nothing here can be clicked, and the window is left
// out of screenshots.
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const NS = "http://www.w3.org/2000/svg";
  const OUT = 5, EDGE = 2;        // the frame is this far outside the window, and never closer to the screen's edge than this
  const GLIDE = 300, IDLE = 1500; // as in overlay.css; after this long without a step the pointer only says "Argus"
  const PILL = 236, LOW = 76;     // half the width of the island's pill at most, and how far down it comes
  const calm = matchMedia("(prefers-reduced-motion: reduce)");
  let state = null, skew = 0;

  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text) e.textContent = text; return e; };
  const now = () => Date.now() / 1000 + skew;
  const scale = () => (state && state.units === "pixels" ? 1 / (window.devicePixelRatio || 1) : 1);
  const spot = (x, y) => { const s = scale(), o = (state && state.screen) || [0, 0]; return { x: (x - o[0]) * s, y: (y - o[1]) * s }; };

  // ---------------------------------------------------------------- the window it's using
  const frame = $("frame"), scan = $("scan"), glow = $("glow");
  let box = null, whose = "", laps = [], swept = 0;

  function lap(w, h) { // a light that runs around the window, one side after the other
    laps.forEach((a) => a.cancel());
    laps = [];
    if (calm.matches) return;
    const all = 2 * (w + h), light = 190;
    let at = 0;
    [[w, "X", 1], [h, "Y", 1], [w, "X", -1], [h, "Y", -1]].forEach(([side, axis, way], n) => {
      const from = `translate${axis}(${way > 0 ? -light : side}px)`, to = `translate${axis}(${way > 0 ? side : -light}px)`;
      laps.push(frame.querySelectorAll(".run b")[n].animate(
        [{ transform: from, offset: 0 }, { transform: from, offset: at / all }, { transform: to, offset: (at += side) / all }, { transform: to, offset: 1 }],
        { duration: Math.max(2400, all / 0.8), iterations: Infinity }));
    });
  }

  function around(b, app) { // the frame, just outside the window but on the screen
    const x = Math.max(EDGE, b.x - OUT), y = Math.max(EDGE, b.y - OUT);
    const w = Math.min(innerWidth - EDGE, b.x + b.w + OUT) - x, h = Math.min(innerHeight - EDGE, b.y + b.h + OUT) - y;
    const same = box && Math.abs(box.w - b.w) < 1 && Math.abs(box.h - b.h) < 1;
    frame.style.transform = `translate(${x}px, ${y}px)`;
    scan.style.transform = `translate(${b.x}px, ${b.y}px)`;
    if (!same) {
      for (const [n, wide, high] of [[frame, w, h], [scan, b.w, b.h]]) { n.style.width = `${wide}px`; n.style.height = `${high}px`; }
      lap(w, h);
    }
    if (box && whose === app && hand) { hand.x += b.x - box.x; hand.y += b.y - box.y; } // you moved the window: the pointer goes with it
    box = b; whose = app;
  }

  function sweep() { // it reads the window
    if (!box || calm.matches || performance.now() - swept < 2200) return;
    swept = performance.now();
    scan.firstElementChild.animate([{ transform: "translateY(-190px)", opacity: 0 }, { opacity: 1, offset: .12 }, { opacity: 1, offset: .82 },
      { transform: `translateY(${box.h - 40}px)`, opacity: 0 }], { duration: 700 + box.h * .6, easing: "cubic-bezier(.45,.1,.45,.95)" });
  }

  // ---------------------------------------------------------------- Argus' pointer
  const body = $("hand"), tag = $("tag"), words = $("words"), taps = $("taps"), keys = $("keys");
  let hand = null, resting = 0, leaving = 0, keysGo = 0;

  function side(x, y) { // what it says goes beside the pointer: to the right and below, unless the screen ends there
    const put = () => {
      const w = tag.offsetWidth, h = tag.offsetHeight;
      const dx = Math.max(10 - x, x + 20 + w > innerWidth - 10 ? -w - 6 : 20), dy = y + 22 + h > innerHeight - 10 ? -h - 8 : 22;
      tag.style.transform = `translate(${dx}px, ${dy}px)`;
      return y + dy < LOW && Math.abs(x + dx + w / 2 - innerWidth / 2) < w / 2 + PILL;
    };
    tag.classList.remove("short");
    if (put()) { tag.classList.add("short"); put(); } // it would go under the island, which says the same
  }

  function say(text, busy) {
    if (words.textContent !== text) {
      words.textContent = text;
      words.classList.remove("new"); void words.offsetWidth; words.classList.add("new");
    }
    body.classList.toggle("busy", !!busy);
  }

  function go(to, mouse) {
    const fresh = !body.classList.contains("on");
    clearTimeout(leaving);
    body.classList.toggle("fresh", fresh); // it appears where it's needed, and glides from then on
    body.classList.toggle("mouse", mouse);
    hand = { x: to.x, y: to.y };
    body.style.transform = `translate(${hand.x}px, ${hand.y}px)`;
    side(hand.x, hand.y);
    body.classList.add("on");
    return fresh || mouse ? 0 : GLIDE * .62;
  }

  function leave(ms) {
    clearTimeout(leaving); clearTimeout(resting);
    leaving = setTimeout(() => { body.classList.remove("on", "busy"); hand = null; }, ms);
  }

  function tap(at, wait) {
    setTimeout(() => {
      const i = el("i");
      i.style.transform = `translate(${at.x}px, ${at.y}px)`;
      taps.append(i);
      setTimeout(() => i.remove(), 700);
      body.classList.remove("press"); void body.offsetWidth; body.classList.add("press");
    }, wait);
  }

  function press(caps) { // big keys, low in the window
    keys.replaceChildren(...caps.map((c, n) => { const k = el("kbd", c.length > 1 ? "word" : "", c); k.style.animationDelay = `${n * 45}ms`; return k; }));
    const mid = box ? box.x + box.w / 2 : innerWidth / 2, low = box ? Math.min(box.y + box.h, innerHeight) : innerHeight;
    keys.style.transform = `translate(${mid - keys.offsetWidth / 2}px, ${low - 54 - (box && box.h < 300 ? 18 : 54)}px)`;
    keys.classList.add("on");
    clearTimeout(keysGo);
    keysGo = setTimeout(() => keys.classList.remove("on"), 1150);
  }

  function play(a) {
    if (a.kind === "look") return sweep();
    const at = a.x == null ? null : spot(a.x, a.y);
    if (!at && !box) return; // behind another window: the island says what it does
    if (a.kind === "key" && a.keys.length) press(a.keys);
    const wait = go(at || hand || { x: box.x + box.w / 2, y: box.y + box.h * .58 }, !!a.mouse);
    say(a.caption, a.kind === "type" || a.kind === "code" || a.kind === "wait");
    side(hand.x, hand.y);
    if (at && ["click", "menu", "select", "drag", "draw"].includes(a.kind)) tap(at, wait);
    clearTimeout(resting);
    resting = setTimeout(() => { say("Argus", true); if (hand) side(hand.x, hand.y); }, Math.max(IDLE, a.kind === "wait" ? 4000 : 0)); // it thinks
  }

  // ---------------------------------------------------------------- a job, from its first step to its end
  let seen = 0, job = 0, ending = 0;

  function work() {
    const j = state.job || {}, b = j.on && state.frame;
    glow.classList.toggle("on", !b && !!(state.working || state.acting));
    if (j.on) {
      if (job !== j.id) { job = j.id; clearTimeout(ending); ending = 0; frame.className = ""; }
      if (b) { const at = spot(b[0], b[1]), s = scale(); around({ x: at.x, y: at.y, w: b[2] * s, h: b[3] * s }, j.app); }
      frame.classList.toggle("on", !!b);
      if (!b && box) { box = null; keys.classList.remove("on"); leave(1200); } // you can't see that window any more
      else if (b && hand) { body.style.transform = `translate(${hand.x}px, ${hand.y}px)`; }
    } else if (job && !ending) { // done: the frame says how it went, and goes
      ending = setTimeout(() => { frame.className = ""; job = 0; ending = 0; box = null; }, 1000);
      if (frame.classList.contains("on")) frame.className = j.bad ? "bad" : "done";
      leave(350);
    }
    for (const a of state.acts || []) {
      if (a.id <= seen) continue;
      seen = a.id;
      if (j.on && a.until > now()) play(a);
    }
  }

  // ---------------------------------------------------------------- "Show me"
  const layer = $("marks"), arrows = $("arrows"), caption = $("caption");
  let timer = 0, drawn = "";

  function place(node, x, y) {
    const at = `translate(${x}px, ${y}px)`;
    node.style.setProperty("--at", at);
    node.style.transform = at;
  }

  // A label next to a point: to the right and a little below, flipped to stay on screen.
  function label(node, text, x, y, below) {
    if (!text) return;
    const l = el("div", "label", text);
    node.appendChild(l);
    requestAnimationFrame(() => {
      const w = l.offsetWidth, h = l.offsetHeight, W = innerWidth, H = innerHeight;
      let lx = below ? -w / 2 : 28, ly = below ? below : 10;
      if (x + lx + w > W - 12) lx = below ? W - 12 - w - x : -28 - w;
      if (x + lx < 12) lx = 12 - x;
      if (y + ly + h > H - 12) ly = -h - (below || 18);
      l.style.left = `${lx}px`; l.style.top = `${ly}px`;
    });
  }

  function show() {
    clearTimeout(timer);
    const marks = (state.marks || []).filter((m) => m.until > now()), key = JSON.stringify([marks, state.screen]);
    if (key !== drawn) {
      drawn = key;
      layer.replaceChildren(); arrows.replaceChildren();
      let cap = "";
      for (const m of marks) {
        const { x, y } = m.x == null ? {} : spot(m.x, m.y);
        if (m.kind === "point") {
          const n = el("div", "mark point"); n.append(el("div", "pulse"), el("div", "dot"));
          place(n, x, y); layer.appendChild(n); label(n, m.text, x, y);
        } else if (m.kind === "circle") {
          const r = (m.r || 40) * scale(), n = el("div", "mark circle"), e = el("div", "edge");
          e.style.left = `${-r}px`; e.style.top = `${-r}px`; e.style.width = `${2 * r}px`; e.style.height = `${2 * r}px`;
          n.appendChild(e); place(n, x, y); layer.appendChild(n); label(n, m.text, x, y, r + 10);
        } else if (m.kind === "arrow") {
          const line = document.createElementNS(NS, "line"), to = spot(m.x2, m.y2);
          [["x1", x], ["y1", y], ["x2", to.x], ["y2", to.y]].forEach(([a, v]) => line.setAttribute(a, v));
          line.setAttribute("stroke", "#7c6cff"); line.setAttribute("stroke-width", "4");
          line.setAttribute("stroke-linecap", "round"); line.setAttribute("marker-end", "url(#head)");
          arrows.appendChild(line);
          if (m.text) { const n = el("div", "mark"), mx = (x + to.x) / 2, my = (y + to.y) / 2;
            place(n, mx, my); layer.appendChild(n); label(n, m.text, mx, my, 14); }
        } else if (m.kind === "caption") cap = m.text;
      }
      caption.hidden = !cap; caption.textContent = cap;
    }
    if (marks.length) timer = setTimeout(show, Math.max(50, (Math.min(...marks.map((m) => m.until)) - now()) * 1000 + 30)); // when the next one expires
  }

  // ---------------------------------------------------------------- what Argus says
  function take(s) {
    state = s;
    skew = s.now - Date.now() / 1000;
    show();
    work();
  }

  async function poll() {
    let since = -1;
    for (;;) {
      try {
        const r = await fetch(`/api/overlay?since=${since}`, { cache: "no-store" });
        if (!r.ok) throw new Error(String(r.status));
        const s = await r.json();
        since = s.v;
        take(s);
      } catch (e) {
        since = -1; seen = 0;
        await new Promise((res) => setTimeout(res, 2500)); // not signed in yet, or Argus restarting
      }
    }
  }
  window.ovTest = (s) => take({ now: Date.now() / 1000, marks: [], acts: [], job: {}, units: "points", ...s }); // for checking the look
  poll();
})();
