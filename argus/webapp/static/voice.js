// Voice for the chat and the bar: push-to-talk (records only while the mic button is lit, stops by itself when you've
// finished your sentence), spoken answers with the computer's own voices, and live mode (OpenAI Realtime, which hands every task
// to Argus). Speech-to-text runs on the Argus server: on this computer by default.
(() => {
  "use strict";
  const H = { "x-argus": "1" };
  let cfg = null;

  async function settings(fresh) {
    if (cfg && !fresh) return cfg;
    try { const r = await fetch("/api/voice", { cache: "no-store" }); cfg = r.ok ? await r.json() : {}; } catch (e) { cfg = {}; }
    return cfg;
  }

  const pickMime = () => ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/ogg;codecs=opus"]
    .find((m) => window.MediaRecorder && MediaRecorder.isTypeSupported && MediaRecorder.isTypeSupported(m)) || "";

  function micError(e) {
    const n = e && e.name;
    if (n === "NotAllowedError" || n === "SecurityError") return "Argus isn't allowed to use the microphone. Allow it for Argus (macOS: System Settings → Privacy & Security → Microphone), then try again.";
    if (n === "NotFoundError") return "No microphone found.";
    return "Couldn't start the microphone: " + (e && e.message || e);
  }

  const HINT = 350;    // ms of quiet after which the words so far are turned into text, while Argus still listens
  const DONE = 1200;   // ms of quiet that end a sentence that sounds complete
  const MORE = 3000;   // … one that doesn't: "draw Leo Messi as a character in …"
  const SHORT = 650;   // … a short command like "scroll down"
  const UNSURE = 2500; // … while it isn't known yet what you said
  const NOTHING = 7000, LONGEST = 120000;

  /* One push-to-talk recording. start() → resolves with the text (or "" if nothing was said). onLevel(0..1) for the
     button; onPhase("listening" | "thinking"); onText(words so far). It ends when you've finished your sentence (see
     above), after 7 s if you never speak, after two minutes, or when stop() is called. */
  class Recorder {
    constructor(opts) { this.o = opts || {}; this.active = false; }
    async start() {
      if (this.active) return { text: "", stop: false };
      if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) throw new Error("This window can't use the microphone.");
      fetch("/api/voice/ready", { method: "POST", headers: H }).catch(() => {}); // load the speech model while you speak
      let stream;
      try { stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } }); }
      catch (e) { throw new Error(micError(e)); }
      this.active = true;
      const mime = pickMime();
      const rec = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined);
      const chunks = [];
      rec.ondataavailable = (e) => { if (e.data && e.data.size) chunks.push(e.data); };
      const ac = new (window.AudioContext || window.webkitAudioContext)();
      const an = ac.createAnalyser(); an.fftSize = 2048;
      ac.createMediaStreamSource(stream).connect(an);
      const buf = new Float32Array(an.fftSize);
      const t0 = performance.now(), id = Math.random().toString(36).slice(2, 10);
      let spoke = false, quietSince = t0, room = 0.006, n = 0;
      // The words so far, and whether they sound complete. If you go on, that's thrown away; if you were done, they are there.
      let early = null;
      const type = (mime || "audio/webm").split(";")[0];
      const toText = (signal) => fetch("/api/voice/transcribe", { method: "POST", signal, body: new Blob(chunks.slice(), { type }),
        headers: { ...H, "content-type": type, "x-argus-clip": `${id}-${++n}` } });
      const guess = () => {
        const g = { stop: new AbortController(), text: null };
        const all = new Promise((r) => { rec.addEventListener("dataavailable", r, { once: true }); try { rec.requestData(); } catch (e) { r(); } });
        g.p = all.then(() => toText(g.stop.signal)).then((r) => (r.ok ? r.json() : null)).then((j) => {
          if (g !== early || !j || j.skipped) return;
          if (j.quiet != null && j.quiet < 0.15) { early = null; quietSince = performance.now(); return; } // a soft word: still talking
          g.text = j;
          if (j.text && this.o.onText) this.o.onText(j.text);
        }).catch(() => {});
        return g;
      };
      const done = new Promise((res) => { rec.onstop = res; });
      this._stop = () => { if (rec.state !== "inactive") rec.stop(); };
      const tick = () => {
        an.getFloatTimeDomainData(buf);
        let sum = 0; for (let i = 0; i < buf.length; i++) sum += buf[i] * buf[i];
        const loud = Math.sqrt(sum / buf.length), now = performance.now();
        // How loud the room is by itself, learned as you go: a fixed limit cuts off a soft voice and never ends in a noisy room.
        room = loud < room ? room * 0.8 + loud * 0.2 : Math.min(0.05, room + (loud - room) * (spoke ? 0.002 : 0.01));
        if (this.o.onLevel) this.o.onLevel(Math.min(1, loud * 12));
        if (loud > Math.max(0.005, room * 2.5)) { spoke = true; quietSince = now; if (early) { early.stop.abort(); early = null; } }
        const quiet = now - quietSince, said = early && early.text;
        if (spoke && quiet > HINT && !early && chunks.length) early = guess();
        const enough = !said ? UNSURE : said.stop ? 0 : said.command ? SHORT : !said.text ? DONE : said.open ? MORE : DONE;
        if ((spoke && quiet > enough) || (!spoke && now - t0 > NOTHING) || now - t0 > LONGEST) this._stop();
      };
      rec.start(250);
      if (this.o.onPhase) this.o.onPhase("listening");
      const timer = setInterval(tick, 40); // not animation frames: those stop when the window is covered
      await done;
      clearInterval(timer);
      stream.getTracks().forEach((t) => t.stop());
      ac.close().catch(() => {});
      this.active = false;
      if (this.o.onLevel) this.o.onLevel(0);
      if (!spoke || !chunks.length) return { text: "", stop: false };
      if (this.o.onPhase) this.o.onPhase("thinking");
      if (early) { await early.p; if (early && early.text) return early.text; }
      const r = await toText();
      const j = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(j.error || "Couldn't turn that into text");
      return j; // {text, stop, open, engine, seconds}
    }
    stop() { if (this._stop) this._stop(); }
  }

  // ---- spoken answers: the computer's own voices, nothing leaves it
  function plain(md) {
    return String(md || "")
      .replace(/```[\s\S]*?```/g, " (code) ")
      .replace(/`([^`]+)`/g, "$1")
      .replace(/!\[[^\]]*\]\([^)]*\)/g, "")
      .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
      .replace(/https?:\/\/\S+/g, "a link")
      .replace(/^[#>\-*+\s]+/gm, "")
      .replace(/[*_~|]/g, "")
      .replace(/\s+/g, " ").trim();
  }
  async function speak(text, force) {
    const c = await settings();
    if ((!c.speak && !force) || !window.speechSynthesis) return;
    let t = plain(text);
    if (!t) return;
    if (t.length > 700) t = t.slice(0, 700).replace(/\s+\S*$/, "") + ". The rest is on screen.";
    speechSynthesis.cancel();
    const u = new SpeechSynthesisUtterance(t);
    const v = speechSynthesis.getVoices().find((x) => x.name === c.voice);
    if (v) u.voice = v;
    u.rate = c.rate || 1;
    speechSynthesis.speak(u);
  }
  const hush = () => { if (window.speechSynthesis) speechSynthesis.cancel(); };

  // ---- live mode: OpenAI Realtime over WebRTC with a short-lived key from Argus
  class Live {
    /* hooks: runTask(task, mode) → Promise<string>, stopTask(), frontApp(), onState(s), onSaid(who, text) */
    constructor(hooks) { this.h = hooks || {}; this.pc = null; }
    get on() { return !!this.pc; }
    state(s) { if (this.h.onState) this.h.onState(s); }
    async start() {
      if (this.pc) return;
      this.state("connecting");
      const r = await fetch("/api/voice/live", { method: "POST", headers: { ...H, "content-type": "application/json" },
        body: JSON.stringify({ front_app: this.h.frontApp ? this.h.frontApp() : "" }) });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) { this.state("off"); throw new Error(j.error || "Live mode didn't start"); }
      let mic;
      try { mic = await navigator.mediaDevices.getUserMedia({ audio: true }); }
      catch (e) { this.state("off"); throw new Error(micError(e)); }
      const pc = this.pc = new RTCPeerConnection();
      this.mic = mic;
      this.audio = document.createElement("audio"); this.audio.autoplay = true;
      pc.ontrack = (e) => { this.audio.srcObject = e.streams[0]; };
      mic.getTracks().forEach((t) => pc.addTrack(t, mic));
      const dc = this.dc = pc.createDataChannel("oai-events");
      dc.onmessage = (e) => { try { this.event(JSON.parse(e.data)); } catch (x) { /* not JSON */ } };
      dc.onopen = () => this.state("listening");
      pc.onconnectionstatechange = () => { if (["failed", "closed", "disconnected"].includes(pc.connectionState)) this.stop(); };
      const offer = await pc.createOffer();
      await pc.setLocalDescription(offer);
      const ans = await fetch("https://api.openai.com/v1/realtime/calls", { method: "POST", body: offer.sdp,
        headers: { Authorization: `Bearer ${j.key}`, "Content-Type": "application/sdp" } });
      if (!ans.ok) { this.stop(); throw new Error(`OpenAI didn't accept the call (${ans.status})`); }
      await pc.setRemoteDescription({ type: "answer", sdp: await ans.text() });
    }
    send(o) { if (this.dc && this.dc.readyState === "open") this.dc.send(JSON.stringify(o)); }
    reply(callId, output) {
      this.send({ type: "conversation.item.create", item: { type: "function_call_output", call_id: callId, output: JSON.stringify(output) } });
    }
    async event(ev) {
      switch (ev.type) {
        case "input_audio_buffer.speech_started": hush(); this.state("hearing"); break;
        case "input_audio_buffer.speech_stopped": this.state("thinking"); break;
        case "response.output_audio_transcript.done": if (this.h.onSaid) this.h.onSaid("argus", ev.transcript || ""); this.state("listening"); break;
        case "conversation.item.input_audio_transcription.completed": if (this.h.onSaid) this.h.onSaid("you", ev.transcript || ""); break;
        case "response.function_call_arguments.done": {
          let args = {};
          try { args = JSON.parse(ev.arguments || "{}"); } catch (e) { /* empty */ }
          if (ev.name === "ask_argus") {
            this.state("working");
            let out;
            try { out = { answer: await this.h.runTask(String(args.task || ""), args.mode === "show" ? "show" : "do") }; }
            catch (e) { out = { error: String(e.message || e) }; }
            this.reply(ev.call_id, out);
            this.send({ type: "response.create" });
          } else if (ev.name === "look_at_screen") {
            const app = this.h.frontApp ? this.h.frontApp() : "";
            const r = await fetch("/api/voice/look?app_name=" + encodeURIComponent(app), { cache: "no-store" });
            const j = await r.json().catch(() => ({}));
            if (!r.ok || !j.image) { this.reply(ev.call_id, { error: j.error || "can't see the screen" }); }
            else {
              this.reply(ev.call_id, { ok: true, note: `A picture of ${app || "the screen"} follows.` });
              this.send({ type: "conversation.item.create", item: { type: "message", role: "user", content: [
                { type: "input_text", text: `This is ${app || "my screen"} right now.` }, { type: "input_image", image_url: j.image }] } });
            }
            this.send({ type: "response.create" });
          } else if (ev.name === "stop_argus") {
            if (this.h.stopTask) await this.h.stopTask();
            this.reply(ev.call_id, { stopped: true });
            this.send({ type: "response.create" });
          }
          break;
        }
        case "error": if (this.h.onSaid) this.h.onSaid("error", (ev.error && ev.error.message) || "Live mode error"); break;
        default: break;
      }
    }
    stop() {
      if (this.mic) this.mic.getTracks().forEach((t) => t.stop());
      if (this.pc) { try { this.pc.close(); } catch (e) { /* closed */ } }
      if (this.audio) this.audio.srcObject = null;
      this.pc = this.dc = this.mic = null;
      this.state("off");
    }
  }

  window.ArgusVoice = { settings, Recorder, speak, hush, plain, Live };
})();
