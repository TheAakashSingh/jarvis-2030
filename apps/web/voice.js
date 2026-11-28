"use strict";
// Voice controls: push-to-talk, optional wake-word hands-free mode, spoken replies, barge-in.
// Shares helpers (api, post, setText, state) with app.js, which loads first.
// Privacy: the microphone is open only while the indicator is lit; audio is streamed to the
// local server, held in memory there and discarded when the utterance ends.
const voice = { status: null, rec: null, playback: null, handsFree: false, speakReplies: false };

async function loadVoiceStatus() {
  try {
    voice.status = await api("/v1/voice/status");
  } catch (error) { if (error instanceof AuthRequired) return; voice.status = null; }
  const s = voice.status;
  const ready = Boolean(s && s.enabled && s.stt_available && navigator.mediaDevices);
  $("#ptt").disabled = !ready || s.emergency_stop;
  $("#hands-free").disabled = !(ready && s.wake_word.available);
  $("#speak-replies").disabled = !(s && s.enabled && s.tts.available);
  setText("#voice-status", !s ? "Voice unavailable."
    : !s.enabled ? "Voice is disabled by the administrator."
    : s.emergency_stop ? "Voice paused by emergency stop."
    : !s.stt_available ? "Speech recognition is not installed."
    : "Hold the button to talk. Audio is not stored.");
}

function setIndicator(on, label) {
  $("#rec-indicator").hidden = !on;
  setText("#rec-indicator", label || "● MIC LIVE");
}

// ---------------------------------------------------------------- playback (TTS)
function stopPlayback(notifyServer = true) {
  const p = voice.playback;
  if (!p) return;
  voice.playback = null;
  p.abort.abort();
  p.sources.forEach((source) => { try { source.stop(); } catch (_) { /* already ended */ } });
  p.context.close().catch(() => {});
  // Aborting the request already ends the stream; the cancel call also stops synthesis that
  // is mid-sentence. It is skipped when a new utterance replaces this one, so the cancel
  // cannot race ahead and silence the replacement.
  if (notifyServer) {
    fetch("/v1/voice/speak/cancel", { method: "POST", credentials: "same-origin",
      headers: { "X-CSRF-Token": state.csrf || "" } }).catch(() => {});
  }
  setText("#voice-status", "Stopped speaking.");
}

async function speak(text) {
  stopPlayback(false);
  const abort = new AbortController();
  const context = new AudioContext();
  const playback = { abort, context, sources: [], next: context.currentTime + 0.05 };
  voice.playback = playback;
  const response = await fetch("/v1/voice/speak", {
    method: "POST", credentials: "same-origin", signal: abort.signal,
    headers: { "Content-Type": "application/json", "X-CSRF-Token": state.csrf },
    body: JSON.stringify({ text: text.slice(0, 1000) }),
  });
  if (!response.ok) { setText("#voice-status", "Could not speak the reply."); return; }
  setText("#voice-status", "Speaking… (talk to interrupt)");
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read().catch(() => ({ done: true }));
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let split;
    while ((split = buffer.indexOf("\n\n")) >= 0) {
      const block = buffer.slice(0, split);
      buffer = buffer.slice(split + 2);
      if (/^event: audio$/m.test(block) && voice.playback === playback) {
        const data = JSON.parse(/^data: (.+)$/m.exec(block)[1]);
        const bytes = Uint8Array.from(atob(data.pcm), (c) => c.charCodeAt(0));
        const samples = new Int16Array(bytes.buffer);
        const audio = context.createBuffer(1, samples.length, data.sample_rate);
        const channel = audio.getChannelData(0);
        for (let i = 0; i < samples.length; i += 1) channel[i] = samples[i] / 32768;
        const source = context.createBufferSource();
        source.buffer = audio;
        source.connect(context.destination);
        playback.next = Math.max(playback.next, context.currentTime);
        source.start(playback.next);
        playback.next += audio.duration;
        playback.sources.push(source);
      }
    }
  }
  // Synthesis outruns playback, so wait for the audio itself to finish (or be interrupted).
  while (voice.playback === playback && playback.next > context.currentTime) {
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  if (voice.playback === playback) {
    voice.playback = null;
    context.close().catch(() => {});
    setText("#voice-status", "Done speaking.");
  }
}

// ---------------------------------------------------------------- capture
async function openCapture(session, onStatus) {
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
  });
  const context = new AudioContext();
  await context.audioWorklet.addModule("/pcm-worklet.js");
  const source = context.createMediaStreamSource(stream);
  const node = new AudioWorkletNode(context, "pcm-capture");
  source.connect(node);
  const rec = { session, stream, context, node, queue: Promise.resolve(), closed: false };
  node.port.onmessage = (event) => {
    if (rec.closed) return;
    rec.queue = rec.queue.then(async () => {
      const response = await fetch(`/v1/voice/sessions/${session.id}/audio`, {
        method: "POST", credentials: "same-origin",
        headers: { "Content-Type": "application/octet-stream", "X-CSRF-Token": state.csrf },
        body: event.data,
      });
      if (response.status === 401) {
        stopCapture(rec);
        if (voice.rec === rec) voice.rec = null;
        pressed = false;
        $("#ptt").classList.remove("live");
        setIndicator(false);
        showLogin();
        onStatus({ error: "Session expired" });
        return;
      }
      if (!response.ok) { onStatus({ error: (await response.json().catch(() => ({}))).detail }); return; }
      const status = await response.json();
      if (status.barge_in) stopPlayback();
      onStatus(status);
    }).catch(() => {});
  };
  return rec;
}
function stopCapture(rec) {
  if (rec.closed) return;
  rec.closed = true;
  rec.stream.getTracks().forEach((track) => track.stop());
  rec.node.disconnect();
  rec.context.close().catch(() => {});
}
async function closeCapture(rec) {
  stopCapture(rec);
  await rec.queue;
}

async function deliverUtterance(sessionId) {
  const result = await post(`/v1/voice/sessions/${sessionId}/finish`);
  const text = (result.text || "").trim();
  setText("#voice-partial", "");
  if (!text) { setText("#voice-status", "Heard nothing."); return; }
  setText("#voice-status", `Heard: ${text}`);
  $("#chat-input").value = text;
  voice.awaitingReply = true;
  $("#chat-form").requestSubmit();
}

// ---------------------------------------------------------------- push to talk
let pressed = false;
async function pttDown() {
  if (pressed || voice.rec || $("#ptt").disabled) return;
  pressed = true;
  stopPlayback();
  try {
    const session = await post("/v1/voice/sessions", { mode: "push_to_talk" });
    if (!pressed) { await del(`/v1/voice/sessions/${session.id}`); return; }
    voice.rec = await openCapture(session, (s) => {
      if (s.error) setText("#voice-status", s.error);
      else if (s.partial) setText("#voice-partial", s.partial);
    });
    setIndicator(true);
    $("#ptt").classList.add("live");
    setText("#voice-status", "Listening…");
    if (!pressed) await pttUp();
  } catch (error) {
    pressed = false;
    if (voice.rec) { await closeCapture(voice.rec).catch(() => {}); voice.rec = null; }
    setIndicator(false);
    if (!(error instanceof AuthRequired)) setText("#voice-status", error.message || "Microphone unavailable");
  }
}
async function pttUp() {
  pressed = false;
  const rec = voice.rec;
  if (!rec) return;
  voice.rec = null;
  $("#ptt").classList.remove("live");
  stopCapture(rec);  // the microphone is off from this moment, so the indicator goes too
  setIndicator(false);
  try {
    await rec.queue;
    await deliverUtterance(rec.session.id);
  } catch (error) {
    setIndicator(false);
    if (!(error instanceof AuthRequired)) setText("#voice-status", error.message);
  }
}
const ptt = $("#ptt");
ptt.addEventListener("pointerdown", (event) => { event.preventDefault(); pttDown(); });
["pointerup", "pointerleave", "pointercancel"].forEach((name) => ptt.addEventListener(name, pttUp));
ptt.addEventListener("keydown", (event) => { if ((event.key === " " || event.key === "Enter") && !event.repeat) { event.preventDefault(); pttDown(); } });
ptt.addEventListener("keyup", (event) => { if (event.key === " " || event.key === "Enter") pttUp(); });

// ---------------------------------------------------------------- hands-free (wake word)
async function handsFreeLoop() {
  while (voice.handsFree) {
    let rec;
    let utterance = false;
    try {
      const session = await post("/v1/voice/sessions", { mode: "wake_word" });
      setIndicator(true, "● MIC LIVE — say the wake word");
      let ended;
      const done = new Promise((resolve) => { ended = resolve; });
      rec = await openCapture(session, (s) => {
        if (s.error) { setText("#voice-status", s.error); ended(); return; }
        if (s.events && s.events.includes("wake")) { setText("#voice-status", "Wake word heard — listening…"); setIndicator(true, "● MIC LIVE — listening"); }
        if (s.partial) setText("#voice-partial", s.partial);
        if (s.endpoint) { utterance = true; ended(); }
      });
      await Promise.race([done, new Promise((resolve) => { rec.stop = resolve; voice.stopHandsFree = resolve; })]);
      stopCapture(rec);
      setIndicator(false);
      await rec.queue;
      if (utterance) await deliverUtterance(session.id);
      else await del(`/v1/voice/sessions/${session.id}`).catch(() => {});
    } catch (error) {
      if (rec) await closeCapture(rec).catch(() => {});
      setIndicator(false);
      voice.handsFree = false;
      $("#hands-free").checked = false;
      if (!(error instanceof AuthRequired)) setText("#voice-status", error.message);
    }
  }
}
$("#hands-free").addEventListener("change", (event) => {
  voice.handsFree = event.target.checked;
  if (voice.handsFree) handsFreeLoop();
  else if (voice.stopHandsFree) voice.stopHandsFree();
});
$("#speak-replies").addEventListener("change", (event) => { voice.speakReplies = event.target.checked; });

// Speak each streamed chat reply when enabled (called by app.js after a reply completes).
window.onChatReply = (text) => { if (voice.speakReplies && text) speak(text).catch(() => {}); voice.awaitingReply = false; };
window.addEventListener("hashchange", () => { if (location.hash !== "#chat") stopPlayback(); });
window.addEventListener("hashchange", () => { if (location.hash === "#chat") loadVoiceStatus(); });
window.addEventListener("pagehide", () => { stopPlayback(); });
setInterval(() => { if (!$("#app-view").hidden) loadVoiceStatus(); }, 15000);
document.addEventListener("jarvis:ready", loadVoiceStatus);
