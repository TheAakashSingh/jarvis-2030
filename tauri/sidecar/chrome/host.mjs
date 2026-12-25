// Started by Chrome for the Jarvis extension (native messaging): passes messages between Chrome (length-prefixed JSON
// on stdin and stdout) and the running Jarvis (one JSON per line on a socket only this user can open). It ends with
// Chrome. When Jarvis closes it waits for it to come back, so their Chrome is connected again within a second.
import net from 'node:net';
const out = (text) => { const body = Buffer.from(text, 'utf8'), head = Buffer.alloc(4); head.writeUInt32LE(body.length, 0); process.stdout.write(Buffer.concat([head, body])); };
const die = () => process.exit(0);
let sock = null, hello = null, focus = null, inb = Buffer.alloc(0);
function join() {
  const s = net.connect(process.argv[2]); let line = '', up = false;
  s.setEncoding('utf8');
  s.on('connect', () => { up = true; sock = s; for (const m of [hello, focus]) if (m) s.write(m); });
  s.on('data', (d) => { line += d; for (let i; (i = line.indexOf('\n')) >= 0; line = line.slice(i + 1)) out(line.slice(0, i)); });
  s.on('error', () => {});
  s.on('close', () => { if (sock === s) sock = null; if (up) out('{"op":"lost"}'); setTimeout(join, 1000); });
}
join();
process.stdin.on('end', die); process.stdin.on('close', die); process.stdout.on('error', die);
process.stdin.on('data', (d) => {
  inb = Buffer.concat([inb, d]);
  while (inb.length >= 4) {
    const n = inb.readUInt32LE(0);
    if (n > 64 << 20) die();
    if (inb.length < 4 + n) break;
    const m = inb.subarray(4, 4 + n).toString('utf8').replace(/[\r\n]/g, ' ') + '\n';
    inb = inb.subarray(4 + n);
    // Who this profile is, kept for the next time Jarvis starts.
    if (/^\{[^{}]*"event":"hello"/.test(m)) hello = m; else if (/^\{[^{}]*"event":"focus"/.test(m)) focus = m;
    sock?.write(m);
  }
});
