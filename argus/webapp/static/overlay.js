// The on-screen overlay: a transparent, click-through window over the whole screen (desktop app). It draws what
// /api/overlay says: Show-me marks (pointer, ring, arrow, caption), where Argus is clicking, and a glow while it
// works. Nothing here can be clicked, and the window is left out of screenshots.
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const layer = $("ov-layer"), arrows = $("ov-arrows"), glow = $("ov-glow"), caption = $("ov-caption"), pill = $("ov-pill");
  const NS = "http://www.w3.org/2000/svg";
  let state = null, skew = 0, timer = 0, drawnKey = "";

  const k = () => (state && state.units === "pixels" ? 1 / (window.devicePixelRatio || 1) : 1);
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text) e.textContent = text; return e; };

  function place(node, x, y) {
    const at = `translate(${x}px, ${y}px)`;
    node.style.setProperty("--at", at);
    node.style.transform = at;
  }

  // A label next to a point: to the right and a little below, flipped to stay on screen.
  function label(node, text, x, y, below) {
    if (!text) return;
    const l = el("div", "ov-label", text);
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

  function draw() {
    clearTimeout(timer);
    if (!state) return;
    const now = Date.now() / 1000 + skew, s = k();
    const marks = (state.marks || []).filter((m) => m.until > now);
    const act = state.action && state.action.until > now ? state.action : null;
    const key = JSON.stringify([marks, act, state.working, state.acting, state.note]);
    if (key !== drawnKey) {
      drawnKey = key;
      layer.replaceChildren(); arrows.replaceChildren();
      let cap = "";
      for (const m of marks) {
        const x = m.x * s, y = m.y * s;
        if (m.kind === "point") {
          const n = el("div", "ov-mark ov-point"); n.append(el("div", "pulse"), el("div", "dot"));
          place(n, x, y); layer.appendChild(n); label(n, m.text, x, y);
        } else if (m.kind === "circle") {
          const r = (m.r || 40) * s, n = el("div", "ov-mark ov-ring"), e = el("div", "edge");
          e.style.left = `${-r}px`; e.style.top = `${-r}px`; e.style.width = `${2 * r}px`; e.style.height = `${2 * r}px`;
          n.appendChild(e); place(n, x, y); layer.appendChild(n); label(n, m.text, x, y, r + 10);
        } else if (m.kind === "arrow") {
          const line = document.createElementNS(NS, "line");
          [["x1", x], ["y1", y], ["x2", m.x2 * s], ["y2", m.y2 * s]].forEach(([a, v]) => line.setAttribute(a, v));
          line.setAttribute("stroke", "#7c6cff"); line.setAttribute("stroke-width", "4");
          line.setAttribute("stroke-linecap", "round"); line.setAttribute("marker-end", "url(#ov-head)");
          arrows.appendChild(line);
          if (m.text) { const n = el("div", "ov-mark"); const mx = (x + m.x2 * s) / 2, my = (y + m.y2 * s) / 2;
            place(n, mx, my); layer.appendChild(n); label(n, m.text, mx, my, 14); }
        } else if (m.kind === "caption") cap = m.text;
      }
      caption.hidden = !cap; caption.textContent = cap;
      if (act && act.x != null) {
        const n = el("div", "ov-mark ov-act"); n.appendChild(el("div", "ring"));
        place(n, act.x * s, act.y * s); layer.appendChild(n); label(n, act.caption, act.x * s, act.y * s);
      }
      glow.classList.toggle("on", !!state.working || !!state.acting);
      pill.replaceChildren();
      const say = state.note || (state.acting
        ? [`${act && act.x == null ? act.caption : `Argus is using ${state.acting}`}`, "move the mouse or press Esc twice to stop"] : "");
      if (say) {
        pill.appendChild(el("span", "live"));
        if (Array.isArray(say)) { pill.appendChild(el("b", "", say[0])); pill.appendChild(el("span", "", say[1])); }
        else pill.appendChild(el("b", "", say));
      }
      pill.hidden = !say;
    }
    // Wake up when the next thing expires.
    const ends = [...marks.map((m) => m.until), act ? act.until : Infinity].filter((t) => t > now);
    if (ends.length) timer = setTimeout(draw, Math.max(50, (Math.min(...ends) - now) * 1000 + 30));
  }

  async function poll() {
    let since = -1;
    for (;;) {
      try {
        const r = await fetch(`/api/overlay?since=${since}`, { cache: "no-store" });
        if (!r.ok) throw new Error(String(r.status));
        state = await r.json();
        skew = state.now - Date.now() / 1000;
        since = state.v;
        draw();
      } catch (e) {
        since = -1;
        await new Promise((res) => setTimeout(res, 2500)); // not signed in yet, or Argus restarting
      }
    }
  }
  window.ovTest = (s) => { state = s; skew = s.now - Date.now() / 1000; drawnKey = ""; draw(); }; // for checking the look
  poll();
})();
