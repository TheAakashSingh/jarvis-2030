// Rebuilds jarvis/aku-avatar.bundle.js from jarvis/aku-avatar.js: one classic script (the overlay loads it before
// core.js), with three.js and its GLTF loader taken from jarvis/vendor. Run: node build-avatar.mjs
import { build } from 'esbuild';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const web = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../jarvis');
await build({
  entryPoints: [path.join(web, 'aku-avatar.js')],
  outfile: path.join(web, 'aku-avatar.bundle.js'),
  bundle: true, format: 'iife', minify: true, target: 'es2022', logLevel: 'warning',
  plugins: [{
    name: 'vendor-three',
    setup(b) {
      b.onResolve({ filter: /^three$/ }, () => ({ path: path.join(web, 'vendor/three.module.min.js') }));
      b.onResolve({ filter: /^three\/addons\// }, (a) => ({ path: path.join(web, 'vendor/addons', a.path.slice('three/addons/'.length)) }));
    },
  }],
});
console.log('built jarvis/aku-avatar.bundle.js');
