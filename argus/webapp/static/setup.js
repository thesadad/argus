/* The one set-up (Mac app), in three steps: what macOS must allow, how you say "Hey Argus", and what you can say.
   It opens by itself the first time, and later from Settings → Desktop apps and Settings → Voice. */
"use strict";

const SU_ACCESS = [["accessibility", "Accessibility", "Click, type and read in your apps"],
  ["screen", "Screen Recording", "See the window it works in"],
  ["automation", "Automation", "Use keys and menus"],
  ["files", "Files and folders", "Your Documents, Desktop and Downloads"],
  ["microphone", "Microphone", "Hear “Hey Argus”"],
  ["notifications", "Notifications", "Tell you when something is done (optional)"]];
const SU_NEEDED = SU_ACCESS.slice(0, 5).map(([k]) => k);
const SU_SWITCH = { files: "the folders under ", automation: "System Events under " }; // the others have one switch: Argus

window.openSetup = (from) => {
  if (document.querySelector(".setup")) return;
  const post = (what) => api("/api/setup", { method: "POST", body: { do: what } });
  let over = false, step = "", stopStep = () => {};
  const close = modal((box) => {
    box.classList.add("setup");
    const owlBox = h("div", { class: "su-owl" }, h("i"), h("i")), dots = h("div", { class: "su-dots" }, h("i"), h("i"), h("i")), body = h("div", { class: "su-body" });
    box.append(h("div", { class: "su-top" }, owlBox, dots), body);
    const owl = window.ArgusOwl(owlBox);
    // ---- the logo: it floats and blinks, listens while you talk, and moves its beak while it speaks
    let last = performance.now(), level = 0, shown = 0;
    const draw = (now) => {
      if (over || !box.isConnected) return;
      shown += (level - shown) * 0.25; owl.level = shown; owl.tick(Math.min(0.1, (now - last) / 1000)); last = now;
      owlBox.style.setProperty("--loud", shown.toFixed(3));
      requestAnimationFrame(draw);
    };
    requestAnimationFrame(draw);
    const face = (mood, loud) => { owl.mood(mood); owlBox.dataset.mood = mood; level = loud || 0; };
    const show = (n, title, sub, ...rest) => {
      [...dots.children].forEach((d, i) => d.classList.toggle("on", i <= n));
      body.replaceChildren(h("h2", { text: title }), h("p", { class: "sub", text: sub }), ...rest.filter(Boolean));
    };
    const buttons = (...b) => h("div", { class: "modal-actions" }, ...b);
    // One action at a time: these buttons get another one later, and h() would keep the first as well.
    const btn = (text, does, main) => { const b = h("button", { class: "btn" + (main ? " primary" : "") }, text); b.onclick = does; return b; };
    const go = async (to) => { stopStep(); stopStep = () => {}; step = to; face("rest"); await steps[to](); };

    const steps = {
      // ---------------------------------------------------------------- 1. what macOS must allow
      async access() {
        const rows = {}, hint = h("p", { class: "su-hint" }), next = btn("Allow everything", () => begin(), true), later = btn("Skip", () => go("voice"));
        const list = h("div", { class: "su-rows" }, ...SU_ACCESS.map(([k, name, why]) => rows[k] = h("div", { class: "su-row" }, h("span", { class: "su-mark" }),
          h("div", { class: "grow" }, h("b", { text: macPage(k, name) }), h("small", { text: why })), h("button", { class: "btn small hidden", onclick: () => post("ask:" + k) }, "Open"))));
        show(0, "Let Argus use your apps", "macOS asks once for each of these. After that, Argus works in your apps on its own, and only asks before things like sending, buying or deleting.",
          list, hint, buttons(later, h("span", { class: "spacer" }), next));
        let began = false, alive = true;
        const begin = async () => { began = true; next.disabled = true; paint(await post("allow")); };
        const paint = (d) => {
          if (d.error || !alive) return d.error && toast(d.error, true);
          for (const [k] of SU_ACCESS) {
            const ok = d.access[k] === true, now = d.now === k;
            rows[k].dataset.is = ok ? "ok" : now ? "now" : d.access[k] === false && (began || d.step) ? "no" : "";
            rows[k].querySelector("button").classList.toggle("hidden", ok || !!d.now || !(began || d.step));
          }
          const left = SU_NEEDED.filter((k) => d.access[k] !== true), sw = d.now && d.switch;
          hint.replaceChildren(...(sw ? [h("b", { text: `System Settings is open: turn on ${SU_SWITCH[d.now] || ""}${d.app}. ` }), "This page goes on by itself. Not in the list? Press + below it and choose Argus in Applications, or ",
            h("button", { class: "link", onclick: () => post("reveal") }, "show me Argus"), " and drag it in. On already? Take Argus out with − and add it again."]
            : d.now ? [h("b", { text: "macOS is asking: " }), "press Allow or OK."]
            : !left.length ? [h("b", { text: "That’s everything. " }), "You won’t be asked again."]
            : began || d.step === "access" ? ["Still off: " + SU_ACCESS.filter(([k]) => left.includes(k)).map((x) => macPage(x[0], x[1])).join(", ") + ". You can go on and do it later; Argus tells you when it needs it."] : []));
          face(d.now ? "ask" : left.length ? "rest" : "done");
          next.disabled = !!d.now;
          next.replaceChildren(...(d.now ? [h("span", { class: "spin" }), sw ? "Waiting for the switch…" : "Answer macOS…"] : [!left.length ? "Continue" : began ? "Try again" : "Allow everything"]));
          next.onclick = !left.length ? () => go("voice") : begin;
          later.classList.toggle("hidden", !left.length); later.textContent = began ? "Continue anyway" : "Skip";
        };
        const look = async () => { while (alive && !over) { paint(await api("/api/setup")); await new Promise((r) => setTimeout(r, 1000)); } };
        stopStep = () => { alive = false; };
        look();
      },
      // ---------------------------------------------------------------- 2. how you say "Hey Argus"
      async voice() {
        const d = await post("voice");
        if (d.wake_cant) return go("ready");
        const say = h("div", { class: "su-say", text: "“Hey Argus”" }), checks = h("div", { class: "su-checks" }), react = h("p", { class: "su-react" });
        const left = btn("Skip", () => go("ready")), main = btn("Start", () => start(), true);
        show(1, "Teach Argus your voice", "Say “Hey Argus” three times and then one sentence, so Argus knows how you sound.",
          h("div", { class: "su-stage" }, say, checks, react), buttons(left, h("span", { class: "spacer" }), main),
          h("p", { class: "su-note", text: "This turns on “Hey Argus”: the microphone stays on (macOS shows an orange dot), except while the screen is locked. All of it happens on this Mac. No sound is kept, only how well your voice fits." }));
        let alive = true, going = false, seen = 0;
        const lesson = (what) => api("/api/voice/lesson", what === undefined ? {} : { method: "POST", body: { do: what } });
        stopStep = () => { alive = false; if (going) lesson("end"); };
        const start = async () => {
          main.disabled = true; main.replaceChildren(h("span", { class: "spin" }), "Starting…");
          const r = await lesson("start");
          if (r.error) { toast(r.error, true); main.disabled = false; main.textContent = "Start"; return; }
          going = true; seen = 0; main.classList.add("hidden"); left.textContent = "Skip";
          while (alive && !over && going) { paint(await lesson()); await new Promise((f) => setTimeout(f, 110)); }
        };
        const paint = (s) => {
          if (!alive || s.error) return;
          if (!s.step && s.on) return; // it's about to begin
          if (s.problem) {
            const soon = s.problem.startsWith("Getting"); // the speech model, the first time
            say.textContent = soon ? "One moment…" : "The microphone isn’t on"; react.textContent = s.problem; face(soon ? "rest" : "bad"); return;
          }
          if (!s.on) { say.textContent = "One moment…"; react.textContent = s.allowed === "ask" ? "macOS is asking whether Argus may use the microphone." : "Getting the microphone ready."; face("rest"); return; }
          const name = s.step === "name";
          checks.replaceChildren(...Array.from({ length: s.need }, (_, i) => h("i", { class: !name || i < s.good ? "on" : i === s.good && s.talking ? "now" : "" }, icon("check", "sm"))));
          checks.classList.toggle("hidden", !name);
          face(s.speaking ? "talk" : s.thinking ? "think" : s.talking ? "listen" : s.said && !s.said.ok ? "ask" : "listen", s.speaking ? 0.5 : s.level);
          say.textContent = name ? (s.good ? ["", "Again: “Hey Argus”", "Once more: “Hey Argus”"][s.good] : "Say “Hey Argus”") : s.said && s.said.ok && s.said.text ? `“${s.said.text}”` : "“Hey Argus, what’s the weather tomorrow?”";
          const said = s.said || {};
          react.classList.toggle("bad", said.ok === false);
          if (name) react.textContent = s.talking ? "Listening…" : s.thinking ? "One moment…" : said.why || (said.ok ? "Good." : "");
          else react.textContent = s.talking ? "Listening…" : s.thinking ? "One moment…" : said.ok && said.text ? "Is that what you said?" : said.why || "Now a whole sentence: this one, or anything you like.";
          const asks = !name && said.ok && said.text && !s.talking && !s.thinking;
          if (asks && seen !== said.n) {
            seen = said.n;
            main.classList.remove("hidden"); main.disabled = false; main.textContent = "Yes, that’s it";
            main.onclick = async () => { await lesson("right"); going = false; go("ready"); };
            left.textContent = "No, once more"; left.onclick = async () => { await lesson("again"); main.classList.add("hidden"); left.textContent = "Skip"; left.onclick = () => go("ready"); };
          }
        };
        if (from === "voice") start();
      },
      // ---------------------------------------------------------------- 3. what you can say
      async ready() {
        const d = await post("ready"), on = d.wake && !d.wake_cant;
        const line = (say, does) => h("div", { class: "su-line" }, h("b", { text: say }), h("span", { text: does }));
        show(2, "You’re all set", on ? "Try it right now, or in any app. Argus comes out at the top of the screen, shows what it does and tells you how it’s going." : "You can turn on “Hey Argus” any time in Settings → Voice.",
          h("div", { class: "su-lines" },
            line("“Hey Argus, open Blender and draw Leo Messi”", "Argus works in the app, and you can watch"),
            line("“Hey Argus, what’s in the news today?”", "It looks it up and answers out loud"),
            line("“Yes” or “No”", "When Argus asks you something. No “Hey Argus” needed"),
            line("“Stop”", "Stops at once, whatever it’s doing"),
            line("Move the mouse", "Argus waits, and goes on when you’re done")),
          h("p", { class: "su-note", text: "Argus has to be running for this. You can close its window; to quit it, right-click its icon in the Dock." }),
          buttons(h("span", { class: "spacer" }), btn("Done", async () => { await post("done"); finish(); }, true)));
        face("done");
      },
    };
    const first = async () => {
      const d = await api("/api/setup");
      if (d.error) { toast(d.error, true); return finish(); }
      const all = SU_NEEDED.every((k) => d.access[k] === true);
      go(from === "voice" ? "voice" : !all || from === "settings" ? "access" : d.step === "ready" ? "ready" : "voice");
    };
    first();
  });
  const back = document.querySelector(".setup").parentElement;
  const finish = () => { if (over) return; over = true; stopStep(); close(); loadState().then(() => { if (!S.conv) renderWelcome(); }); if (T.view === "settings") renderSettings(); };
  back.onclick = null; // a click next to it doesn't close it
  // The x: not now. It stays reachable from the welcome page until it's done.
  back.querySelector(".close").onclick = async () => { if (!from) await post("later"); finish(); };
};
