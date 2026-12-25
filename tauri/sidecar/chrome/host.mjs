// Started by Chrome for the Jarvis extension (native messaging): passes messages between Chrome (length-prefixed JSON
// on stdin and stdout) and the running Jarvis (one JSON per line on a socket only this user can open). Ends with either.
import net from 'node:net';
const sock = net.connect(process.argv[2]);
const die = () => process.exit(0);
sock.on('error', die); sock.on('close', die); process.stdin.on('end', die); process.stdout.on('error', die);
let inb = Buffer.alloc(0), line = '';
process.stdin.on('data', (d) => {
  inb = Buffer.concat([inb, d]);
  while (inb.length >= 4) {
    const n = inb.readUInt32LE(0);
    if (n > 64 << 20) die();
    if (inb.length < 4 + n) break;
    sock.write(inb.subarray(4, 4 + n).toString('utf8').replace(/[\r\n]/g, ' ') + '\n');
    inb = inb.subarray(4 + n);
  }
});
sock.setEncoding('utf8');
sock.on('data', (d) => {
  line += d;
  for (let i; (i = line.indexOf('\n')) >= 0; line = line.slice(i + 1)) {
    const body = Buffer.from(line.slice(0, i), 'utf8'), head = Buffer.alloc(4);
    head.writeUInt32LE(body.length, 0);
    process.stdout.write(Buffer.concat([head, body]));
  }
});
