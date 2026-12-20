// A watch or control link for one Argus browser session (/watch/<token>). View: a live picture. Control: the person
// takes over, clicks and types into the page, then hands it back to the agent.
(() => {
  const token = location.pathname.split("/")[2] || "";
  const base = `/watch/${encodeURIComponent(token)}`;
  const $ = (id) => document.getElementById(id);
  const img = $("w-frame");
  let meta = {}, url = "", controlling = false, ended = false, natural = { w: 1280, h: 860 };

  const post = (op, body) => fetch(`${base}/${op}`, {
    method: "POST", headers: { "content-type": "application/json", "x-argus": "1" }, body: JSON.stringify(body || {}),
  }).then(async (r) => { const j = await r.json().catch(() => ({})); if (!r.ok) throw new Error(j.error || r.statusText); return j; });

  function render() {
    $("w-title").textContent = meta.title || meta.url || "Shared browser";
    let host = ""; try { host = new URL(meta.url).hostname; } catch (_) {}
    const left = Math.max(0, Math.round((meta.expires * 1000 - Date.now()) / 60000));
    $("w-sub").textContent = [host, meta.by ? `shared by ${meta.by}` : "", `link ends in ${left} min`].filter(Boolean).join(" · ");
    const badge = $("w-badge");
    badge.textContent = controlling ? "You're in control" : meta.mode === "control" ? "Needs you" : "Watching";
    badge.className = "watch-badge " + (controlling ? "on" : meta.mode === "control" ? "ask" : "");
    if (meta.mode === "control" && !controlling && !ended) {
      $("w-ask").hidden = false;
      $("w-ask-text").textContent = meta.waiting_for ? `The agent stopped at a ${meta.waiting_for}. Take control, solve it, then hand it back.`
        : meta.purpose ? `The agent needs a person to: ${meta.purpose}. Take control, do it, then hand it back.`
        : "Take control to sign in or finish a step yourself, then hand it back.";
    } else $("w-ask").hidden = true;
    $("w-tools").hidden = !controlling;
    img.classList.toggle("live", controlling);
  }

  async function tick() {
    if (ended) return;
    try {
      const r = await fetch(`${base}/frame`, { cache: "no-store" });
      if (r.status === 404) { end("This link has ended."); return; }
      const h = r.headers.get("x-session");
      if (h) { meta = JSON.parse(h); }
      if (r.status === 200) {
        const blob = await r.blob();
        if (url) URL.revokeObjectURL(url);
        url = URL.createObjectURL(blob); img.src = url; $("w-empty").hidden = true;
      }
      if (meta.status === "closed") { end("The session was closed."); return; }
      render();
    } catch (_) {}
    setTimeout(tick, controlling ? 400 : 900);
  }

  function end(msg) {
    ended = true; controlling = false; render();
    $("w-ask").hidden = true; $("w-tools").hidden = true;
    $("w-empty").hidden = false; $("w-empty").textContent = msg; img.removeAttribute("src");
    $("w-badge").textContent = "Ended"; $("w-badge").className = "watch-badge";
  }

  img.addEventListener("load", () => { natural = { w: img.naturalWidth || 1280, h: img.naturalHeight || 860 }; });
  img.addEventListener("click", (e) => {
    if (!controlling) return;
    const r = img.getBoundingClientRect();
    const x = ((e.clientX - r.left) / r.width) * natural.w, y = ((e.clientY - r.top) / r.height) * natural.h;
    post("input", { type: "click", x, y }).catch(() => {});
  });
  img.addEventListener("wheel", (e) => {
    if (!controlling) return; e.preventDefault();
    post("input", { type: "scroll", dy: e.deltaY }).catch(() => {});
  }, { passive: false });

  $("w-start").addEventListener("click", async () => {
    try { await post("start"); controlling = true; render(); } catch (e) { $("w-ask-text").textContent = e.message; }
  });
  $("w-type").addEventListener("keydown", (e) => {
    if (e.key !== "Enter") return;
    const text = e.target.value; e.target.value = "";
    (text ? post("input", { type: "type", text }) : post("input", { type: "key", key: "Enter" })).catch(() => {});
  });
  document.querySelectorAll("[data-key]").forEach((b) => b.addEventListener("click", () => post("input", { type: "key", key: b.dataset.key }).catch(() => {})));
  document.querySelector("[data-back]").addEventListener("click", () => post("input", { type: "back" }).catch(() => {}));
  $("w-done").addEventListener("click", async () => {
    try { await post("done"); end("Thanks. The agent has the browser again; you can close this tab."); } catch (e) { alert(e.message); }
  });
  tick();
})();
