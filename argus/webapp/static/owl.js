// Argus' logo, alive: exactly the shapes, colours and movements of favicon.svg (what you see in the chat). It floats, blinks and
// looks around. On top of that it looks where Argus works, and its beak moves while Argus speaks. tests/test_island.py checks
// that the two stay the same.
//
//   const owl = ArgusOwl(box); owl.mood("listen"); owl.look(-0.4, 1); owl.level = 0.6; owl.tick(secondsSinceTheLastFrame);
window.ArgusOwl = (box) => {
  "use strict";
  const make = (tag, attrs, parent) => {
    const e = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const k in attrs) e.setAttribute(k, attrs[k]);
    if (parent) parent.append(e);
    return e;
  };
  const svg = make("svg", { viewBox: "0 0 64 64", "aria-hidden": "true" }), all = make("g", {}, svg);
  make("path", { d: "M14 18l6 6M50 18l-6 6", stroke: "#7c6cff", "stroke-width": 4, "stroke-linecap": "round" }, all);
  make("rect", { x: 10, y: 18, width: 44, height: 40, rx: 20, fill: "#7c6cff" }, all);
  const whites = [23, 41].map((cx) => make("ellipse", { cx, cy: 34, rx: 9, ry: 9, fill: "#fff" }, all));
  const gaze = make("g", {}, all), pupils = [24, 42].map((cx) => make("ellipse", { cx, cy: 35, rx: 4.4, ry: 4.4, fill: "#1e1b4b" }, gaze));
  const jaw = make("path", { d: "M29 45h6l-3 0z", fill: "#d98a06" }, all); // only seen while it speaks
  const beak = make("path", { d: "M29 45l3 3 3-3z", fill: "#fbbf24" }, all);
  box.append(svg);

  // ---- the movements of favicon.svg, moment by moment
  const between = (t, times, values) => {
    let i = 1;
    while (i < times.length - 1 && t > times[i]) i++;
    return values[i - 1] + (values[i] - values[i - 1]) * Math.min(1, Math.max(0, (t - times[i - 1]) / (times[i] - times[i - 1])));
  };
  const floats = (t) => -1.25 * (1 - Math.cos((t % 2.8) / 2.8 * 2 * Math.PI));
  const lids = (t) => between((t % 4.2) / 4.2, [0, 0.9, 0.94, 0.98, 1], [1, 1, 0, 1, 1]);
  const around = [0, 0.3, 0.4, 0.55, 0.65, 0.8, 1];
  const glance = (t) => [between((t % 6) / 6, around, [0, 0, 2.2, 2.2, -2.2, -2.2, 0]), between((t % 6) / 6, around, [0, 0, -1, -1, 0, 0, 0])];

  let mood = "rest", t = 0, at = null, wink = 9, hop = 9;
  const now = { x: 0, y: 0, wide: 0, open: 0, dip: 0 };
  const soft = (name, to, dt, fast) => { now[name] += (to - now[name]) * Math.min(1, dt * fast); return now[name]; };
  const me = {
    svg, level: 0, // how loud you are, or it is: 0 to 1
    mood(m) {
      if (m === mood) return;
      mood = m;
      if (m === "called" || m === "done") hop = 0;
      if (m === "done") wink = 0;
    },
    look(x, y) { at = x == null ? null : [Math.max(-1, Math.min(1, x)), Math.max(-1, Math.min(1, y))]; }, // where on the screen, -1 to 1; null: around
    nod() { hop = 0.12; },
    tick(dt) {
      t += dt; wink += dt; hop += dt;
      const lv = Math.min(1, Math.max(0, me.level || 0)), hears = mood === "listen" || mood === "called";
      const [gx, gy] = at ? [at[0] * 3.1, at[1] * 2.5] : hears ? [2.4, 0] : mood === "talk" || mood === "ask" || mood === "done" ? [0, 0] : mood === "bad" ? [0, 2.6] : glance(t);
      const x = soft("x", gx, dt, 11), y = soft("y", gy, dt, 11);
      const wide = soft("wide", hears ? 0.55 + lv * 0.7 : 0, dt, 14), open = soft("open", mood === "talk" ? Math.min(1, lv * 1.25) : 0, dt, 26);
      const jump = hop < 0.5 ? Math.sin(hop / 0.5 * Math.PI) * 4.6 : hop < 0.8 && mood === "done" ? Math.sin((hop - 0.5) / 0.3 * Math.PI) * 2 : 0;
      const up = (mood === "bad" ? 0 : floats(t)) - jump + soft("dip", mood === "bad" ? 2 : 0, dt, 5) - open * 0.7;
      const shut = Math.min(lids(t), wink < 0.34 ? Math.abs(wink / 0.17 - 1) : 1, mood === "bad" ? 0.62 : 1), tip = (3 - open * 0.9).toFixed(2);
      all.setAttribute("transform", `translate(0 ${up.toFixed(2)})`);
      gaze.setAttribute("transform", `translate(${x.toFixed(2)} ${y.toFixed(2)})`);
      whites.forEach((e) => e.setAttribute("ry", (1 + 8 * shut).toFixed(2)));
      pupils.forEach((e) => { e.setAttribute("rx", (4.4 + wide).toFixed(2)); e.setAttribute("ry", (0.4 + (4 + wide) * shut).toFixed(2)); });
      beak.setAttribute("d", `M29 45l3 ${tip} 3-${tip}z`);
      jaw.setAttribute("d", `M29.4 45h5.2L32 ${(47.6 + open * 5.4).toFixed(2)}z`);
    },
  };
  return me;
};
