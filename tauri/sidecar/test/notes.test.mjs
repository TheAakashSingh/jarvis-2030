import assert from 'node:assert/strict';
import { EventEmitter } from 'node:events';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { createNotes, defaultMonitor, wavFrom, RATE } from '../notes.mjs';

// A recorder stand-in: the test pushes audio into it as if parec were reading the monitor.
function fakeRecorder() {
  const proc = new EventEmitter();
  proc.stdout = new EventEmitter();
  proc.killed = false;
  proc.kill = () => { proc.killed = true; };
  proc.spawned = null;
  return { proc, spawnImpl: (cmd, args) => { proc.spawned = { cmd, args }; return proc; } };
}
const second = (n = 1) => Buffer.alloc(RATE * 2 * n, 1); // n seconds of (quiet) PCM
const flush = () => new Promise((r) => setTimeout(r, 20));

// The WAV header: RIFF/WAVE, 16 kHz mono 16-bit, the data length.
{
  const w = wavFrom(Buffer.alloc(64));
  assert.equal(w.toString('ascii', 0, 4), 'RIFF');
  assert.equal(w.toString('ascii', 8, 12), 'WAVE');
  assert.equal(w.readUInt32LE(24), RATE);
  assert.equal(w.readUInt16LE(34), 16);
  assert.equal(w.readUInt32LE(40), 64);
  assert.equal(w.length, 44 + 64);
}

// Recording: parec reads the monitor; 1-second chunks are transcribed in order; a short tail is dropped on stop.
{
  const dataDir = await fs.mkdtemp(path.join(os.tmpdir(), 'notes-'));
  const rec = fakeRecorder();
  const seen = [];
  const notes = createNotes({
    dataDir, source: 'sink.monitor', spawnImpl: rec.spawnImpl, chunkSeconds: 1,
    transcribe: async (file) => { seen.push({ file, header: (await fs.readFile(file)).toString('ascii', 0, 4) }); return `words ${seen.length}`; },
  });
  const started = await notes.start({ title: 'Design review' });
  assert.equal(rec.proc.spawned.cmd, 'parec');
  assert.ok(rec.proc.spawned.args.includes('sink.monitor'));
  assert.ok(rec.proc.spawned.args.includes(`--rate=${RATE}`));
  assert.equal(notes.status().on, true);

  rec.proc.stdout.emit('data', second(2.5)); // two full chunks, half a second left over
  await flush();
  const meeting = await notes.stop();
  assert.equal(rec.proc.killed, true);
  assert.equal(seen.length, 2, 'two whole chunks, the half-second tail is too short to keep');
  assert.equal(seen[0].header, 'RIFF');
  assert.equal(meeting.lines.length, 2);
  assert.equal(meeting.lines[0].at, 0);
  assert.equal(meeting.lines[1].at, 1);
  assert.equal(meeting.text, 'words 1 words 2');
  assert.equal(notes.status().on, false);

  const transcript = (await fs.readFile(path.join(started.dir, 'transcript.jsonl'), 'utf8')).trim().split('\n');
  assert.equal(transcript.length, 2);
  const chunksLeft = await fs.readdir(path.join(started.dir, 'chunks'));
  assert.deepEqual(chunksLeft, [], 'the audio itself is not kept, only the words');
  await notes.remove(started.id);
  await assert.rejects(fs.stat(started.dir));
  await fs.rm(dataDir, { recursive: true, force: true });
}

// JARVIS speaking: a chunk that overlaps its own speech is dropped, not transcribed.
{
  const dataDir = await fs.mkdtemp(path.join(os.tmpdir(), 'notes-'));
  const rec = fakeRecorder();
  let talking = false;
  const transcribed = [];
  const logs = [];
  const notes = createNotes({
    dataDir, source: 'sink.monitor', spawnImpl: rec.spawnImpl, chunkSeconds: 1, isSpeaking: () => talking,
    log: (kind) => logs.push(kind),
    transcribe: async () => { transcribed.push(1); return 'ok'; },
  });
  await notes.start({ title: 'Echo test' });
  talking = true;
  rec.proc.stdout.emit('data', second(1)); // the first chunk is cut while JARVIS speaks
  await flush();
  talking = false;
  rec.proc.stdout.emit('data', second(1));
  await flush();
  const meeting = await notes.stop();
  assert.equal(transcribed.length, 1, 'only the chunk without JARVIS talking is transcribed');
  assert.ok(logs.includes('notes_dropped'));
  assert.equal(meeting.lines.length, 1);
  await fs.rm(dataDir, { recursive: true, force: true });
}

// Notes cannot start twice, and stopping with nothing running is refused.
{
  const dataDir = await fs.mkdtemp(path.join(os.tmpdir(), 'notes-'));
  const rec = fakeRecorder();
  const notes = createNotes({ dataDir, source: 'sink.monitor', spawnImpl: rec.spawnImpl, transcribe: async () => '' });
  await assert.rejects(notes.stop(), /No notes are running/);
  await notes.start({ title: 'One' });
  await assert.rejects(notes.start({ title: 'Two' }), /already on/);
  await notes.stop();
  await fs.rm(dataDir, { recursive: true, force: true });
}

// A meeting with no speech is not summarised; the summary goes through the model passed in.
{
  let asked = null;
  const notes = createNotes({ dataDir: os.tmpdir(), summarize: async (m) => { asked = m; return 'Summary.'; }, transcribe: async () => '' });
  assert.match(await notes.summarizeMeeting({ text: '' }), /nothing to write up/);
  assert.equal(asked, null);
  assert.equal(await notes.summarizeMeeting({ text: 'We agreed on X.' }), 'Summary.');
  assert.equal(asked.text, 'We agreed on X.');
}

// The monitor: the default output's name with ".monitor" on the end.
{
  const name = await defaultMonitor((cmd, args, opts, cb) => cb(null, 'alsa_output.speaker\n', ''));
  assert.equal(name, 'alsa_output.speaker.monitor');
  await assert.rejects(defaultMonitor((cmd, args, opts, cb) => cb(new Error('no pulse'), '', '')), /sound output/);
}

// Removal refuses anything that isn't a plain meeting id (no path tricks).
{
  const notes = createNotes({ dataDir: os.tmpdir(), transcribe: async () => '' });
  await assert.rejects(notes.remove('../../etc'), /not valid/);
}

// list() returns finished meetings for the Privacy page; remove clears them.
{
  const dataDir = await fs.mkdtemp(path.join(os.tmpdir(), 'notes-list-'));
  const rec = fakeRecorder();
  const notes = createNotes({
    dataDir, source: 'sink.monitor', spawnImpl: rec.spawnImpl, chunkSeconds: 1,
    transcribe: async () => 'hello there',
  });
  await notes.start({ title: 'Privacy check' });
  rec.proc.stdout.emit('data', second(1));
  await flush();
  await notes.stop();
  const listed = await notes.list();
  assert.equal(listed.length, 1);
  assert.equal(listed[0].title, 'Privacy check');
  assert.match(listed[0].keeps, /transcript only/);
  await notes.remove(listed[0].id);
  assert.equal((await notes.list()).length, 0);
  await fs.rm(dataDir, { recursive: true, force: true });
}

console.log('notes: ok');
