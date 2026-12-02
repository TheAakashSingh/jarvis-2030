// Meeting notes: records the meeting audio playing on this computer (the default output's monitor, through parec), cuts
// it into 10-second chunks, transcribes each one and keeps a transcript. JARVIS does not join the call. JARVIS's own
// voice is left out: a chunk that overlaps its speech is dropped. Recording is never silent: the caller says when it
// starts, and the overlay shows it is on. The recorder and the transcriber are passed in, so this is testable.
import { spawn as nodeSpawn, execFile } from 'node:child_process';
import fs from 'node:fs/promises';
import path from 'node:path';
import crypto from 'node:crypto';

export const RATE = 16000; // Hz, mono, 16-bit: what the speech model takes
export const CHUNK_SECONDS = 10;
const BYTES_PER_SECOND = RATE * 2;
const MIN_TAIL = BYTES_PER_SECOND; // a last piece under a second is not worth transcribing

// A WAV file (44-byte header) around raw 16-bit mono PCM.
export function wavFrom(pcm, rate = RATE) {
  const h = Buffer.alloc(44);
  h.write('RIFF', 0); h.writeUInt32LE(36 + pcm.length, 4); h.write('WAVE', 8);
  h.write('fmt ', 12); h.writeUInt32LE(16, 16); h.writeUInt16LE(1, 20); h.writeUInt16LE(1, 22);
  h.writeUInt32LE(rate, 24); h.writeUInt32LE(rate * 2, 28); h.writeUInt16LE(2, 32); h.writeUInt16LE(16, 34);
  h.write('data', 36); h.writeUInt32LE(pcm.length, 40);
  return Buffer.concat([h, pcm]);
}

// The monitor of the default output: what the computer is playing (the other side of the call).
export function defaultMonitor(exec = execFile) {
  return new Promise((resolve, reject) => {
    exec('pactl', ['get-default-sink'], { timeout: 5000 }, (err, out) => {
      const sink = String(out ?? '').trim();
      if (err || !sink) return reject(new Error("I can't find the sound output to listen to. Check that PulseAudio or PipeWire is running."));
      resolve(`${sink}.monitor`);
    });
  });
}

export function createNotes({
  dataDir, transcribe, summarize = null, spawnImpl = nodeSpawn, source = null, exec = execFile,
  isSpeaking = () => false, now = () => Date.now(), log = () => {}, chunkSeconds = CHUNK_SECONDS,
}) {
  let run = null; // { id, title, dir, proc, startedAt, buf, speechInChunk, queue, lines, stopping }

  const chunkBytes = chunkSeconds * BYTES_PER_SECOND;
  const append = async (r, entry) => {
    r.lines.push(entry);
    await fs.appendFile(path.join(r.dir, 'transcript.jsonl'), `${JSON.stringify(entry)}\n`);
  };
  // Chunks are transcribed one at a time, in order.
  const enqueue = (r, pcm, index, speech) => {
    r.queue = r.queue.then(async () => {
      if (speech) { log('notes_dropped', { index }); return; } // JARVIS was talking: its own voice is not kept
      const file = path.join(r.dir, 'chunks', `${String(index).padStart(4, '0')}.wav`);
      await fs.writeFile(file, wavFrom(pcm));
      const text = String((await transcribe(file)) ?? '').trim();
      if (text) await append(r, { t: now(), at: index * chunkSeconds, text });
      await fs.rm(file, { force: true }); // the audio is not kept, only the words
    }).catch((e) => log('notes_error', { index, message: String(e?.message ?? e).slice(0, 160) }));
    return r.queue;
  };

  const status = () => (run ? { on: !run.stopping, id: run.id, title: run.title, startedAt: run.startedAt } : { on: false });

  return {
    status,
    get dir() { return run?.dir ?? null; },

    async start({ title = 'Meeting' } = {}) {
      if (run) throw new Error('Notes are already on for this meeting.');
      const src = source ?? await defaultMonitor(exec);
      const id = `${new Date(now()).toISOString().slice(0, 16).replace(/[:T]/g, '-')}-${crypto.randomBytes(3).toString('hex')}`;
      const dir = path.join(dataDir, 'meetings', id);
      await fs.mkdir(path.join(dir, 'chunks'), { recursive: true, mode: 0o700 });
      await fs.writeFile(path.join(dir, 'meta.json'), JSON.stringify({ id, title: String(title).slice(0, 200), startedAt: new Date(now()).toISOString(), source: src }, null, 2), { mode: 0o600 });
      const proc = spawnImpl('parec', ['-d', src, '--format=s16le', `--rate=${RATE}`, '--channels=1', '--raw'], { stdio: ['ignore', 'pipe', 'ignore'] });
      const r = { id, title: String(title).slice(0, 200), dir, proc, startedAt: new Date(now()).toISOString(), buf: [], size: 0, speechInChunk: false, index: 0, queue: Promise.resolve(), lines: [], stopping: false };
      run = r;
      proc.stdout.on('data', (d) => {
        if (r.stopping) return;
        if (isSpeaking()) r.speechInChunk = true;
        r.buf.push(d); r.size += d.length;
        while (r.size >= chunkBytes) {
          const all = Buffer.concat(r.buf);
          const piece = all.subarray(0, chunkBytes);
          const rest = all.subarray(chunkBytes);
          r.buf = rest.length ? [rest] : []; r.size = rest.length;
          enqueue(r, piece, r.index++, r.speechInChunk);
          // The next chunk is speech only if its own audio (the rest of this read) arrived while JARVIS was talking.
          r.speechInChunk = rest.length > 0 && isSpeaking();
        }
      });
      proc.on('error', (e) => log('notes_recorder_error', { message: String(e?.message ?? e).slice(0, 160) }));
      log('notes_start', { id, source: src });
      return { id, dir, source: src };
    },

    // Stops the recorder, transcribes what's left, and returns the finished meeting: { id, title, lines, text }.
    async stop() {
      const r = run;
      if (!r) throw new Error('No notes are running.');
      r.stopping = true;
      try { r.proc.kill(); } catch { /* already stopped */ }
      const tail = Buffer.concat(r.buf);
      r.buf = []; r.size = 0;
      if (tail.length >= MIN_TAIL) enqueue(r, tail, r.index++, r.speechInChunk);
      await r.queue;
      run = null;
      const text = r.lines.map((l) => l.text).join(' ');
      await fs.writeFile(path.join(r.dir, 'meta.json'), JSON.stringify({ id: r.id, title: r.title, startedAt: r.startedAt, endedAt: new Date(now()).toISOString(), chunks: r.index, words: text.split(/\s+/).filter(Boolean).length }, null, 2), { mode: 0o600 });
      log('notes_stop', { id: r.id, chunks: r.index });
      return { id: r.id, title: r.title, lines: r.lines, text };
    },

    // A summary of a finished meeting (through the model passed in). Empty transcripts are not summarised.
    async summarizeMeeting(meeting) {
      if (!summarize) throw new Error('No model is set up to write the summary.');
      if (!meeting.text) return 'There was nothing to write up: no speech was heard during the meeting.';
      return summarize(meeting);
    },

    // Deletes everything kept for one meeting (chunks are already gone; this removes the transcript and details).
    async remove(id) {
      if (!/^[A-Za-z0-9-]+$/.test(String(id))) throw new Error('That meeting id is not valid.');
      await fs.rm(path.join(dataDir, 'meetings', id), { recursive: true, force: true });
    },

    // Meetings still on disk: id, title, started/ended, word count. Used by the Privacy page.
    async list() {
      const root = path.join(dataDir, 'meetings');
      let names = [];
      try { names = await fs.readdir(root); } catch { return []; }
      const out = [];
      for (const id of names) {
        if (!/^[A-Za-z0-9-]+$/.test(id)) continue;
        try {
          const meta = JSON.parse(await fs.readFile(path.join(root, id, 'meta.json'), 'utf8'));
          out.push({
            id,
            title: String(meta.title || id).slice(0, 200),
            startedAt: meta.startedAt || null,
            endedAt: meta.endedAt || null,
            words: meta.words ?? null,
            keeps: 'transcript only (audio chunks are deleted after each one is transcribed)',
          });
        } catch { /* incomplete folder */ }
      }
      return out.sort((a, b) => String(b.startedAt || '').localeCompare(String(a.startedAt || '')));
    },
  };
}
