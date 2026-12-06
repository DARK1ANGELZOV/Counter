"use strict";
/* «Енот» — voice assistant of Prilavok.
   Wake word: recognized IN THE BROWSER by Vosk (WASM, small Russian model, grammar ["енот"]): audio does not leave the
   device until «Енот» is heard. Then one phrase is recorded (until a pause) and sent as WAV to /api/voice/stt
   (faster-whisper on our server, not stored). The answer goes through the usual search/agent and is spoken with
   /api/voice/tts (dialogs-ru-vits2). Push-to-talk (mic button) works without the wake word. */
const V = {
  available: false, stream: null, ctx: null, node: null, model: null, rec: null, wakeOn: false,
  state: "off", ring: [], ringMax: 0, capturing: false, cap: [], heard: false, quiet: 0, waited: 0, floor: 0.01,
  total: 0, recStart: 0,
  busy: false, audio: null, onDone: null,
};
/* Wake word settings, measured by bench/wake_eval.py (3 runs × 45 phrases without «Енот»: 0 false alarms;
   with «Енот»: 41 of 45). Similar-sounding words in the grammar absorb «нет», «ещё нет», «Енисей»… The wake fires
   only on a finished phrase that STARTS with «енот»: said alone — with confidence ≥ WAKE_CONF; said in one breath
   with the request — with confidence ≥ WAKE_CONF_BREATH (stricter: that is where false alarms come from). */
// «надо» added after «Не надо, спасибо» woke the assistant twice in one run; detection unchanged (39/45 in 3 runs).
const WAKE_GRAMMAR = ["енот", "нет", "вот", "кот", "тот", "нот", "енисей", "иной", "он", "это", "ещё", "нету", "надо", "[unk]"];
const WAKE_CONF = 0.9;
const WAKE_CONF_BREATH = 0.97;
const WAKE_MIN_S = 0.34;  // a real «Енот» lasted 0.36–0.54 s; «ещё нет» misheard as «енот» — 0.22–0.33 s
const STATES = { off: "", idle: "Скажите «Енот», а после сигнала — просьбу", loading: "Загружаю распознавание слова «Енот»…",
  listen: "Слушаю…", stt: "Распознаю…", think: "Ищу…", speak: "Отвечаю", error: "" };

function vState(st, text) {
  V.state = st;
  const orb = $("#enot");
  if (!orb) return;
  orb.dataset.state = st;
  orb.hidden = ["off", "idle", "loading"].includes(st) && !text;  // waiting for «Енот»: only the mic shows it
  $("#enotText").textContent = text ?? STATES[st] ?? "";
  $("#micBtn")?.classList.toggle("on", ["listen", "stt"].includes(st));
  const mic = $("#micBtn");
  if (mic) { mic.classList.toggle("wake", V.wakeOn && ["idle", "loading"].includes(st)); mic.title = V.wakeOn ? "Скажите «Енот» — и просьбу. Или нажмите и говорите" : "Нажмите и говорите"; }
}

async function startMic() {
  if (V.stream) { if (V.ctx.state === "suspended") await V.ctx.resume(); return; }
  V.stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, channelCount: 1 } });
  V.ctx = new (window.AudioContext || window.webkitAudioContext)();
  const src = V.ctx.createMediaStreamSource(V.stream);
  V.node = V.ctx.createScriptProcessor(4096, 1, 1);
  V.ringMax = Math.round(12 * V.ctx.sampleRate / 4096);  // 12 s: a command said in one breath with «Енот» is kept
  V.node.onaudioprocess = (e) => {
    const data = new Float32Array(e.inputBuffer.getChannelData(0));
    const rms = Math.sqrt(data.reduce((a, x) => a + x * x, 0) / data.length);
    V.ring.push({ data, rms, at: V.total }); if (V.ring.length > V.ringMax) V.ring.shift();
    V.total += data.length;
    if (!V.capturing) V.floor = 0.95 * V.floor + 0.05 * Math.min(rms, 0.05);
    if (V.capturing) return capture(data, rms);
    if (V.wakeOn && V.rec && !V.busy) { try { V.rec.acceptWaveform(e.inputBuffer); } catch (err) { /* model not ready */ } }
  };
  src.connect(V.node); V.node.connect(V.ctx.destination);
}

function capture(data, rms) {
  V.cap.push(data);
  const chunkS = data.length / V.ctx.sampleRate;
  const speaking = rms > Math.max(0.012, V.floor * 3);
  if (speaking) { V.heard = true; V.quiet = 0; } else if (V.heard) V.quiet += chunkS; else V.waited += chunkS;
  const total = V.cap.length * chunkS;
  if ((V.heard && V.quiet > 1.1) || total > 14) finishCapture();
  else if (!V.heard && V.waited > 6) { V.capturing = false; V.cap = []; say("Я вас не расслышал.").then(resume); }
}

/* «Енот» ended at sample `end`. If the person kept talking (one breath: «Енот, найди дрель»), that command is
   already in the ring buffer: take everything after the wake word. Otherwise beep and record the next phrase.
   The wake word itself is never sent for recognition. */
function afterWake(end) {
  const thr = Math.max(0.012, V.floor * 3);
  const chunks = [];
  for (const c of V.ring) {
    if (c.at + c.data.length <= end) continue;
    chunks.push(c.at >= end ? c.data : c.data.subarray(end - c.at));
  }
  const spoken = V.ring.some((c) => c.at >= end + 0.15 * V.ctx.sampleRate && c.rms > thr);
  return spoken ? chunks : null;
}
function beginCapture(pre) {
  V.cap = pre || []; V.heard = !!pre; V.quiet = 0; V.waited = 0; V.capturing = true;
  vState("listen"); if (!pre) beep();
}

async function finishCapture() {
  V.capturing = false; V.busy = true;
  const wav = encodeWav(V.cap, V.ctx.sampleRate);
  V.cap = [];
  vState("stt");
  let text = "";
  try {
    const r = await fetch("/api/voice/stt", { method: "POST", headers: { "Content-Type": "audio/wav" }, body: wav });
    const j = await r.json();
    if (!r.ok) throw new Error(j.detail || "ошибка распознавания");
    text = (j.text || "").replace(/^[\s,.!]*енот[\s,.!:—-]*/i, "").trim();
  } catch (err) { vState("error", "Не получилось распознать: " + err.message); V.busy = false; return setTimeout(resume, 2500); }
  if (text.replace(/[^а-яёa-z0-9]/gi, "").length < 3) { await say("Слушаю. Что найти?"); V.busy = false; return beginCapture(null); }
  vState("think", "«" + text + "»");
  const reply = await window.voiceQuery(text);
  await say(speakable(reply));
  resume();
}

function resume() {
  V.busy = false;
  if (V.wakeOn) makeRec();  // a fresh recognizer: the sample counter must match what it has heard
  if (V.onDone) { const f = V.onDone; V.onDone = null; f(); }
  vState(V.wakeOn ? "idle" : "off");
}

/* ---------- speech out */
function speakable(t) {
  let s = String(t || "").replace(/https?:\/\/\S+/g, "ссылка на экране").replace(/\*\*|__|`|#+\s/g, "")
    .replace(/^\s*\d+[.)]\s*/gm, "").replace(/^\s*[-•*]\s*/gm, "").replace(/₽/g, " рублей").replace(/\s+/g, " ").trim();
  if (s.length > 320) { const cut = s.slice(0, 320); const end = Math.max(cut.lastIndexOf(". "), cut.lastIndexOf("! "), cut.lastIndexOf("? ")); s = end > 80 ? cut.slice(0, end + 1) : cut + "…"; }
  return s;
}
async function say(text) {
  if (!text) return;
  vState("speak", text.length > 90 ? text.slice(0, 90) + "…" : text);
  try {
    const r = await fetch("/api/voice/tts", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text, speaker: 0 }) });
    if (!r.ok) throw new Error("tts");
    const url = URL.createObjectURL(await r.blob());
    V.audio = V.audio || new Audio();
    V.audio.src = url;
    await V.audio.play();
    track("voice_reply_played", { chars: text.length });
    await new Promise((res) => { V.audio.onended = res; V.audio.onerror = res; });
    URL.revokeObjectURL(url);
  } catch (err) { /* text is on the screen anyway */ }
}
function beep() {
  try { const o = V.ctx.createOscillator(), g = V.ctx.createGain(); o.frequency.value = 880; g.gain.value = 0.06;
    o.connect(g); g.connect(V.ctx.destination); o.start(); o.stop(V.ctx.currentTime + 0.12); } catch (e) { /* no audio */ }
}

/* ---------- WAV 16 kHz mono */
function encodeWav(chunks, rate) {
  const len = chunks.reduce((a, c) => a + c.length, 0), input = new Float32Array(len);
  let o = 0; for (const c of chunks) { input.set(c, o); o += c.length; }
  const ratio = rate / 16000, n = Math.floor(len / ratio), pcm = new Int16Array(n);
  for (let i = 0; i < n; i++) {
    const a = Math.floor(i * ratio), b = Math.min(len, Math.floor((i + 1) * ratio)); let s = 0;
    for (let j = a; j < b; j++) s += input[j];
    const v = Math.max(-1, Math.min(1, s / Math.max(1, b - a))); pcm[i] = v < 0 ? v * 0x8000 : v * 0x7fff;
  }
  const buf = new ArrayBuffer(44 + pcm.length * 2), dv = new DataView(buf);
  const w = (p, s) => { for (let i = 0; i < s.length; i++) dv.setUint8(p + i, s.charCodeAt(i)); };
  w(0, "RIFF"); dv.setUint32(4, 36 + pcm.length * 2, true); w(8, "WAVE"); w(12, "fmt "); dv.setUint32(16, 16, true);
  dv.setUint16(20, 1, true); dv.setUint16(22, 1, true); dv.setUint32(24, 16000, true); dv.setUint32(28, 32000, true);
  dv.setUint16(32, 2, true); dv.setUint16(34, 16, true); w(36, "data"); dv.setUint32(40, pcm.length * 2, true);
  new Int16Array(buf, 44).set(pcm);
  return buf;
}

/* ---------- wake word «Енот» (in the browser) */
function loadScript(src) { return new Promise((res, rej) => { const s = document.createElement("script"); s.src = src; s.onload = res; s.onerror = rej; document.head.appendChild(s); }); }
async function enableWake() {
  vState("loading");
  try {
    await startMic();
    if (!V.model) {
      if (!window.Vosk) await loadScript("/voice-assets/vosk.js");
      V.model = await window.Vosk.createModel("/voice-assets/vosk-model-small-ru.tar.gz");
    }
    makeRec();
    V.wakeOn = true; localStorage.setItem("prilavok_wake", "1"); vState("idle");
    track("voice_enabled", { wake: true });
  } catch (err) {
    V.wakeOn = false; vState("error", "Микрофон недоступен: " + (err.message || err)); setTimeout(() => vState("off"), 4000);
  }
  renderWakeBtn();
}
function disableWake() {
  V.wakeOn = false; localStorage.removeItem("prilavok_wake");
  if (V.stream && !V.capturing && !V.busy) { V.stream.getTracks().forEach((t) => t.stop()); V.stream = null; V.ctx.close(); V.ctx = null; V.rec?.remove(); V.rec = null; }
  vState("off"); renderWakeBtn();
}
function makeRec() {
  if (!V.model || !V.ctx) return;
  try { V.rec?.remove(); } catch (e) { /* already gone */ }
  V.rec = new V.model.KaldiRecognizer(V.ctx.sampleRate, JSON.stringify(WAKE_GRAMMAR));
  V.rec.setWords(true);
  V.recStart = V.total;  // word timings of this recognizer count from here
  V.rec.on("result", (m) => {
    const w = (m.result && m.result.result) || [];
    if (V.busy || V.capturing || !w.length || w[0].word !== "енот") return;
    if (w[0].conf < (w.length === 1 ? WAKE_CONF : WAKE_CONF_BREATH) || w[0].end - w[0].start < WAKE_MIN_S) return;
    wake(V.recStart + Math.round(w[0].end * V.ctx.sampleRate), w[0].conf);
  });
}
function wake(end, conf) {
  try { V.rec?.remove(); } catch (e) { /* already gone */ }
  V.rec = null;
  track("voice_wake", { conf: Math.round(conf * 100) / 100 });
  beginCapture(afterWake(end));
}

async function pushToTalk() {
  if (V.capturing) return finishCapture();
  if (V.busy) return;
  try { await startMic(); } catch (err) { vState("error", "Микрофон недоступен: " + (err.message || err)); return setTimeout(() => vState("off"), 4000); }
  beginCapture(null);
}
function renderWakeBtn() {
  const b = $("#wakeBtn"); if (!b) return;
  b.classList.toggle("on", V.wakeOn); b.setAttribute("aria-pressed", String(V.wakeOn));
  b.textContent = V.wakeOn ? "«Енот» слушает" : "Слушать «Енот»";
}

async function initVoice(available) {
  V.available = !!available;
  $("#voiceRow").hidden = !V.available;
  if (!V.available) return;
  $("#micBtn").hidden = false;
  $("#micBtn").onclick = pushToTalk;
  $("#wakeBtn").onclick = () => { if (V.wakeOn) disableWake(); else { enableWake(); closeSheets(); } };
  $("#enotStop").onclick = () => { V.capturing = false; V.cap = []; V.audio?.pause(); resume(); };
  renderWakeBtn();
  const qp = new URLSearchParams(location.search);
  if (qp.get("voice") === "1") { history.replaceState(null, "", location.pathname); vState("idle", "Нажмите на микрофон и говорите"); }
  else if (localStorage.getItem("prilavok_wake") === "1") enableWake();
}
window.initVoice = initVoice;
