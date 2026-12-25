#!/bin/bash
# Bundles the sidekick brain into dist/ so the app ships one JS file instead of node_modules.
# Optional voice deps stay external (never loaded).
set -euo pipefail
cd "$(dirname "$0")"
# esbuild: $ESBUILD, then PATH, then the one `npm ci` installs here (a devDependency).
ES="${ESBUILD:-}"
if [ -z "$ES" ]; then
  ES="$(command -v esbuild || true)"
  [ -n "$ES" ] || { [ -x node_modules/.bin/esbuild ] && ES=node_modules/.bin/esbuild; } || true
fi
[ -x "$ES" ] || { echo "esbuild not found; set ESBUILD=/path/to/esbuild" >&2; exit 1; }
rm -rf dist && mkdir -p dist/node_modules
# The Chrome extension and its native messaging host (chromelink.mjs copies them into place).
cp -R chrome dist/chrome
# web_fetch (GG Coder's) loads its page and PDF readers by dynamic import, which a bundler can't follow: they stay
# external and are copied below. linkedom is also bundled, because web_search imports it directly.
WEB_EXT=(--external:@mozilla/readability --external:turndown --external:turndown-plugin-gfm --external:unpdf)
"$ES" sidekick.mjs --bundle --platform=node --format=esm --target=node22 --outfile=dist/sidekick.mjs \
  --external:@huggingface/transformers --external:ogg-opus-decoder "${WEB_EXT[@]}" \
  --banner:js="import { createRequire as __cr } from 'node:module'; const require = __cr(import.meta.url);" \
  --log-level=warning
# Each background agent runs in its own process (agents.mjs forks it from the same folder).
"$ES" agentrun.mjs --bundle --platform=node --format=esm --target=node22 --outfile=dist/agentrun.mjs \
  --external:@huggingface/transformers --external:ogg-opus-decoder "${WEB_EXT[@]}" \
  --banner:js="import { createRequire as __cr } from 'node:module'; const require = __cr(import.meta.url);" \
  --log-level=warning
# The free local voice runs in its own process (kokoro.mjs forks it from the same folder). transformers.js and the
# native ONNX runtime it loads can't be bundled: they are copied below, for this platform only.
"$ES" kokoro-worker.mjs --bundle --platform=node --format=esm --target=node22 --outfile=dist/kokoro-worker.mjs \
  --external:kokoro-js --external:@huggingface/transformers --external:onnxruntime-node --external:sharp \
  --banner:js="import { createRequire as __cr } from 'node:module'; const require = __cr(import.meta.url);" \
  --log-level=warning
# Recall's meaning model (semantic.mjs forks it the same way), on the same copied transformers.js.
"$ES" embed-worker.mjs --bundle --platform=node --format=esm --target=node22 --outfile=dist/embed-worker.mjs \
  --external:@huggingface/transformers --external:onnxruntime-node --external:sharp \
  --banner:js="import { createRequire as __cr } from 'node:module'; const require = __cr(import.meta.url);" \
  --log-level=warning
# Voice notes from the phone (voicenote.mjs forks it the same way).
"$ES" stt-worker.mjs --bundle --platform=node --format=esm --target=node22 --outfile=dist/stt-worker.mjs \
  --external:@huggingface/transformers --external:onnxruntime-node --external:sharp \
  --banner:js="import { createRequire as __cr } from 'node:module'; const require = __cr(import.meta.url);" \
  --log-level=warning
# The sign-in pages GG Coder's libraries show in the browser say Jarvis (rebrand.mjs); fails if their words moved.
node rebrand.mjs dist/sidekick.mjs dist/agentrun.mjs
# The readers and their dependencies, laid out as npm installed them (a nested copy travels with its parent).
# One that's missing only costs web_fetch its Markdown: it falls back to plain text.
node - linkedom @mozilla/readability turndown turndown-plugin-gfm unpdf <<'EOF'
const fs = require('node:fs'), path = require('node:path');
const done = new Set();
function copy(name, from) {
  for (let dir = from; ; dir = path.dirname(dir)) {
    const src = path.join(dir, 'node_modules', name);
    if (fs.existsSync(path.join(src, 'package.json'))) {
      if (dir !== process.cwd() || done.has(name)) return; // nested ones travel with their parent
      done.add(name);
      fs.cpSync(src, path.join('dist/node_modules', name), { recursive: true, dereference: true });
      const pkg = JSON.parse(fs.readFileSync(path.join(src, 'package.json'), 'utf8'));
      for (const dep of Object.keys({ ...pkg.dependencies, ...pkg.optionalDependencies })) copy(dep, src);
      return;
    }
    if (dir === process.cwd()) return console.error(`bundle: ${name} isn't installed; web_fetch will read pages as plain text`);
  }
}
for (const name of process.argv.slice(2)) copy(name, process.cwd());
EOF
# The voice runtime: transformers.js (its Node build already holds the web ONNX code, so onnxruntime-web isn't
# needed), the native onnxruntime-node and sharp, each with only this platform's binaries.
node - <<'VOICE'
const fs = require('node:fs'), path = require('node:path');
const dest = (n) => path.join('dist/node_modules', n);
const os = process.platform, arch = process.arch;
for (const name of ['kokoro-js', 'phonemizer', '@huggingface/transformers', '@huggingface/jinja', '@huggingface/tokenizers', 'onnxruntime-node', 'onnxruntime-common', 'sharp', 'detect-libc', 'semver']) {
  const src = path.join('node_modules', name);
  if (!fs.existsSync(path.join(src, 'package.json'))) { console.error(`bundle: ${name} isn't installed; the local voice won't start`); continue; }
  fs.cpSync(src, dest(name), { recursive: true, dereference: true });
}
// onnxruntime-node ships every OS and CPU: keep ours.
const bin = dest('onnxruntime-node/bin');
if (fs.existsSync(bin)) for (const napi of fs.readdirSync(bin)) {
  const dir = path.join(bin, napi);
  for (const o of fs.readdirSync(dir)) {
    if (o !== os) { fs.rmSync(path.join(dir, o), { recursive: true, force: true }); continue; }
    for (const a of fs.readdirSync(path.join(dir, o))) if (a !== arch) fs.rmSync(path.join(dir, o, a), { recursive: true, force: true });
  }
}
// sharp's native part (@img/sharp-<os>-<arch> and its libvips) for this platform.
if (fs.existsSync('node_modules/@img')) for (const n of fs.readdirSync('node_modules/@img')) {
  if (n === 'colour' || n.endsWith(`-${os}-${arch}`)) fs.cpSync(path.join('node_modules/@img', n), dest(`@img/${n}`), { recursive: true, dereference: true });
}
// A model cache must never ship: the app downloads into ~/Jarvis/Data/models/kokoro.
fs.rmSync(dest('@huggingface/transformers/.cache'), { recursive: true, force: true });
VOICE
# The recorded beats (beats/make.mjs): the audio and its index, not the script.
mkdir -p dist/beats && cp beats/index.json beats/*.pcm dist/beats/
echo '{"type":"module"}' > dist/package.json
# A bundle that still imports one of our own files (./x.mjs) fails at start with ERR_MODULE_NOT_FOUND on users' machines.
if grep -nE "(from|import\()\s*['\"]\./[a-z0-9_-]+\.mjs['\"]" dist/sidekick.mjs dist/agentrun.mjs | grep -v "agentrun.mjs['\"]" ; then
  echo "bundle: dist still imports local source files (above); they would be missing in the app" >&2; exit 1
fi
