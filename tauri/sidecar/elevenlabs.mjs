// Spoken replies through ElevenLabs (api.elevenlabs.io): one streamed request per sentence, raw 16-bit mono PCM
// back for the overlay to play. Same contract as FishVoice (say / end / abort / rebind, onAudio / onEnd / onError),
// so the speaker plays both the same way. Sentences are sent one request at a time, in order, so audio never overlaps.

export const ELEVEN_API = 'https://api.elevenlabs.io';
// Flash is the low-latency model; the voice is the user's own (a voice id from their ElevenLabs library, not a secret).
export const ELEVEN_MODELS = ['eleven_flash_v2_5'];
export const ELEVEN_DEFAULT_VOICE = 'kFCe7jyOkkYKzOgpe2u0';
export const ELEVEN_RATE = 24000; // pcm_24000: raw 16-bit mono at 24 kHz (works on every plan)

// A voice ID as ElevenLabs shows it in the voice library: letters and digits, 12 to 40 of them.
export const isElevenVoiceId = (v) => typeof v === 'string' && /^[A-Za-z0-9]{12,40}$/.test(v.trim());

/** Is the key good, and how much is left this month? Never throws. */
export async function elevenAccount(key, { fetchImpl = fetch, timeout = 6000 } = {}) {
  try {
    const r = await fetchImpl(`${ELEVEN_API}/v1/user/subscription`, { headers: { 'xi-api-key': key }, signal: AbortSignal.timeout(timeout) });
    if (r.status === 401 || r.status === 403) {
      // A restricted key can speak without being allowed to read the account (missing_permissions): the key is
      // good, only the credit is unknown. Any other refusal is a bad key.
      const d = await r.json().catch(() => ({}));
      if (d?.detail?.status === 'missing_permissions') return { ok: true, credit: null };
      return { ok: false, reason: 'key' };
    }
    if (!r.ok) return { ok: false, reason: 'network' };
    const j = await r.json().catch(() => ({}));
    const left = Number(j.character_limit) - Number(j.character_count);
    return { ok: true, credit: Number.isFinite(left) ? left : null };
  } catch {
    return { ok: false, reason: 'network' };
  }
}

// ElevenLabs answers errors as JSON ({ detail: { message } } or { detail: 'text' }); the message is kept short.
export function elevenError(status, body = '') {
  let msg = '';
  try {
    const d = JSON.parse(body)?.detail;
    msg = typeof d === 'string' ? d : d?.message ?? d?.status ?? '';
  } catch { /* not JSON: no detail */ }
  const e = new Error(`ElevenLabs ${status}${msg ? `: ${String(msg).slice(0, 160)}` : ''}`);
  e.status = status;
  return e;
}

/**
 * One reply's voice. say() as many times as needed, then end(). abort() stops at once, silently.
 * onAudio(Uint8Array) gets PCM (whole 16-bit samples); onEnd() once after the last audio; onError(err) instead
 * of onEnd when it fails (heard = whether any audio had arrived).
 */
export class ElevenVoice {
  constructor({ key, voice = ELEVEN_DEFAULT_VOICE, model = ELEVEN_MODELS[0], rate = ELEVEN_RATE, fetchImpl = fetch, onAudio, onEnd, onError }) {
    Object.assign(this, { key, voice, model, rate, fetchImpl, onAudio, onEnd, onError });
    this.queue = []; // sentences waiting their turn, in order
    this.busy = false; // one request at a time
    this.state = 'new'; // new → open → ending → done
    this.heard = false;
    this.said = 0;
    this.odd = null; // a byte left over from a chunk with an odd length
    this.ctrl = null; // the request in flight
  }

  open() {
    if (this.state === 'new') this.state = 'open';
    return this;
  }

  say(text) {
    if (this.state === 'done' || this.state === 'ending' || !text) return;
    this.open();
    this.said++;
    this.queue.push(String(text));
    this.pump();
  }

  end() {
    if (this.state === 'done' || this.state === 'ending') return;
    if (!this.said) return this.close(), this.onEnd?.();
    this.state = 'ending';
    this.pump();
  }

  abort() { this.close(); }

  // Same as FishVoice: a voice made ahead of its reply takes the reply's callbacks. False once closed.
  rebind({ onAudio, onEnd, onError }) {
    if (this.state === 'done') return false;
    Object.assign(this, { onAudio, onEnd, onError });
    return true;
  }

  async pump() {
    if (this.busy || this.state === 'done') return;
    if (!this.queue.length) { if (this.state === 'ending') this.finish(); return; }
    const text = this.queue.shift();
    this.busy = true;
    try {
      await this.speak(text);
    } catch (e) {
      this.busy = false;
      if (this.state !== 'done') this.fail(e);
      return;
    }
    this.busy = false;
    this.pump();
  }

  async speak(text) {
    this.odd = null;
    this.ctrl = new AbortController();
    const url = `${ELEVEN_API}/v1/text-to-speech/${encodeURIComponent(this.voice)}/stream?output_format=pcm_${this.rate}`;
    const r = await this.fetchImpl(url, {
      method: 'POST',
      headers: { 'xi-api-key': this.key, 'Content-Type': 'application/json' },
      body: JSON.stringify({ text, model_id: this.model, voice_settings: { stability: 0.5, similarity_boost: 0.75 } }),
      signal: this.ctrl.signal,
    });
    if (!r.ok) throw elevenError(r.status, await r.text().catch(() => ''));
    const reader = r.body.getReader();
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      if (this.state === 'done') { reader.cancel().catch(() => {}); return; }
      if (value?.length) {
        this.heard = true;
        this.onAudio?.(this.whole(value));
      }
    }
  }

  // PCM samples are 2 bytes; a chunk can end mid-sample, so carry the odd byte into the next one.
  whole(bytes) {
    let b = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
    if (this.odd != null) { const c = new Uint8Array(b.length + 1); c[0] = this.odd; c.set(b, 1); b = c; this.odd = null; }
    if (b.length % 2) { this.odd = b[b.length - 1]; b = b.subarray(0, b.length - 1); }
    return b;
  }

  close() {
    if (this.state === 'done') return;
    this.state = 'done';
    this.queue.length = 0;
    try { this.ctrl?.abort(); } catch { /* already finished */ }
  }

  finish() { if (this.state === 'done') return; this.close(); this.onEnd?.(); }

  fail(err) {
    if (this.state === 'done') return;
    this.close();
    err.heard = this.heard;
    this.onError?.(err);
  }
}
