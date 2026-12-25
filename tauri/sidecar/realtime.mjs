// GPT-Live (OpenAI): hear, talk and delegate desktop work over one WebSocket. Used when a platform API key
// (sk-…) is saved. ChatGPT sign-in tokens are not Live keys. Without a key, Jarvis stays on the local Live loop.

export const LIVE_URL = 'wss://api.openai.com/v1/live/sessions';
export const LIVE_MODEL = 'gpt-live-1.2';
export const LIVE_RATE = 16_000;

export const isLiveApiKey = (key) => typeof key === 'string' && /^sk-/.test(key.trim());

export function sessionStart({ instructions, voice = 'marin' } = {}) {
  return {
    type: 'session.start',
    event_id: 'jarvis_live_start',
    session: {
      model: LIVE_MODEL,
      instructions: String(instructions || 'You are Jarvis on this computer. Be concise. Delegate any request that needs the screen, apps, files or the web.'),
      audio: { format: { type: 'audio/pcm', rate: LIVE_RATE }, output: { voice } },
      delegation: { type: 'client', acknowledgement_delay_ms: 800 },
    },
  };
}

export function evenPcm(buf) {
  const b = Buffer.isBuffer(buf) ? buf : Buffer.from(buf ?? []);
  return b.length % 2 ? b.subarray(0, b.length - 1) : b;
}

export function createRealtime({
  WebSocketImpl = globalThis.WebSocket,
  url = LIVE_URL,
  now = () => Date.now(),
} = {}) {
  let ws = null, started = false, closing = false, key = '';
  let input = '', output = '', idSeq = 0;
  const handlers = { audio: () => {}, transcript: () => {}, delegation: () => {}, started: () => {}, closed: () => {}, error: () => {} };
  const eid = (p) => `${p}_${++idSeq}_${now()}`;

  const send = (o) => {
    if (!ws || ws.readyState !== 1) return false;
    ws.send(JSON.stringify(o));
    return true;
  };

  function onMessage(raw) {
    let ev;
    try { ev = JSON.parse(typeof raw === 'string' ? raw : raw?.data ?? raw); } catch { return; }
    if (!ev || typeof ev !== 'object') return;
    if (ev.type === 'session.started') { started = true; handlers.started(ev); }
    else if (ev.type === 'session.output_audio.delta' && ev.delta) handlers.audio(Buffer.from(ev.delta, 'base64'));
    else if (ev.type === 'session.input_transcript.delta' && ev.delta) { input += ev.delta; handlers.transcript({ role: 'user', text: input, delta: ev.delta }); }
    else if (ev.type === 'session.output_transcript.delta' && ev.delta) { output += ev.delta; handlers.transcript({ role: 'assistant', text: output, delta: ev.delta }); }
    else if (ev.type === 'session.delegation.created') handlers.delegation(ev);
    else if (ev.type === 'session.closed') { handlers.closed(ev); started = false; }
    else if (ev.type === 'error') handlers.error(ev);
  }

  return {
    get active() { return started && !!ws; },
    get input() { return input; },
    get output() { return output; },
    on(name, fn) { if (handlers[name]) handlers[name] = fn; },
    resetTurn() { input = ''; output = ''; },
    async connect(apiKey, { instructions } = {}) {
      if (!isLiveApiKey(apiKey)) throw new Error('GPT-Live needs an OpenAI API key.');
      if (!WebSocketImpl) throw new Error('This Node build has no WebSocket.');
      this.close();
      key = apiKey.trim();
      started = false; closing = false; input = ''; output = '';
      await new Promise((resolve, reject) => {
        const sock = new WebSocketImpl(url, { headers: { Authorization: `Bearer ${key}` } });
        ws = sock;
        const fail = (e) => { reject(e instanceof Error ? e : new Error(String(e?.message ?? e ?? 'GPT-Live connection failed'))); };
        sock.addEventListener('open', () => {
          send(sessionStart({ instructions }));
        });
        sock.addEventListener('message', (m) => {
          onMessage(m.data);
          if (started) resolve();
        });
        sock.addEventListener('error', (e) => { handlers.error(e); if (!started) fail(e); });
        sock.addEventListener('close', () => { if (!started && !closing) fail(new Error('GPT-Live closed before it started')); started = false; });
        setTimeout(() => { if (!started) fail(new Error('GPT-Live did not start')); }, 12_000).unref?.();
      });
      return true;
    },
    appendPcm(data) {
      if (!started) return false;
      const pcm = evenPcm(typeof data === 'string' ? Buffer.from(data, 'base64') : data);
      if (!pcm.length) return false;
      return send({ type: 'session.input_audio.append', audio: pcm.toString('base64') });
    },
    quiet(delegationId) {
      return send({ type: 'session.thinking.append', event_id: eid('quiet'), delegation_id: delegationId, content: '' });
    },
    progress(delegationId, content) {
      return send({ type: 'session.thinking.append', event_id: eid('think'), delegation_id: delegationId ?? null, content: String(content ?? '').slice(0, 1500) });
    },
    speak(delegationId, content) {
      return send({ type: 'session.commentary.append', event_id: eid('say'), delegation_id: delegationId, content: String(content ?? '').slice(0, 1500) });
    },
    close() {
      closing = true;
      if (ws && ws.readyState === 1 && started) send({ type: 'session.close' });
      try { ws?.close(); } catch { /* already closed */ }
      ws = null; started = false;
    },
  };
}
