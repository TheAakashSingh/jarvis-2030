// Aku 3D face for Jarvis: Idle / Wave / Walk / Dance / Talk from aku.glb.
// Drawn over the LED body; agent.js drives which clip plays.
import * as THREE from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';

const CLIP = { idle: 'Idle', wave: 'Wave', walk: 'Walk', dance: 'Dance', talk: 'Talk' };
const SIZE = 256;

const state = {
  ready: false,
  needsPaint: true,
  clip: 'idle',
  renderer: null,
  scene: null,
  camera: null,
  mixer: null,
  actions: {},
  current: null,
  clock: new THREE.Clock(),
  canvas: null,
  root: null,
  // The face: meshes with the mouthOpen / mouthSmile shapes, and where each shape is now and is heading.
  morphs: [],
  face: { open: 0, smile: 0, wantOpen: 0, wantSmile: 0.15, laughAt: 0 },
};

// How much each feeling (speech.mjs FEELS, or a bubble's mood) smiles. Laughing also pulses the mouth.
const SMILE = { joy: 0.75, laugh: 1, warm: 0.45, smug: 0.5, curious: 0.2, surprised: 0.1, determined: 0.15, happy: 0.6, sad: 0, cry: 0, angry: 0, shout: 0, scared: 0, flat: 0.05, tired: 0.05, concerned: 0 };

function makeRenderer() {
  const canvas = document.createElement('canvas');
  canvas.width = SIZE;
  canvas.height = SIZE;
  // preserveDrawingBuffer: required so drawImage(webglCanvas) onto the overlay 2D canvas isn't empty.
  const renderer = new THREE.WebGLRenderer({
    canvas, alpha: true, antialias: true, premultipliedAlpha: false, preserveDrawingBuffer: true,
  });
  renderer.setPixelRatio(Math.min(2, window.devicePixelRatio || 1));
  renderer.setSize(SIZE, SIZE, false);
  renderer.setClearColor(0x000000, 0);
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  return { canvas, renderer };
}

function play(name, { fade = 0.25, loop = true } = {}) {
  const next = state.actions[name];
  if (!next || state.current === next) return;
  if (state.current) state.current.fadeOut(fade);
  next.reset().setEffectiveTimeScale(1).setEffectiveWeight(1).fadeIn(fade).play();
  next.setLoop(loop ? THREE.LoopRepeat : THREE.LoopOnce, Infinity);
  if (!loop) next.clampWhenFinished = true;
  state.current = next;
  state.clip = name;
  state.needsPaint = true;
}

function glbUrl() {
  try {
    return new URL('jarvis/assets/aku.glb', location.href).href;
  } catch {
    return 'jarvis/assets/aku.glb';
  }
}

async function boot(url = glbUrl()) {
  if (state.renderer) return state;
  const { canvas, renderer } = makeRenderer();
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(28, 1, 0.1, 100);
  camera.position.set(0, 1.15, 3.2);
  camera.lookAt(0, 0.95, 0);

  scene.add(new THREE.AmbientLight(0xffffff, 0.75));
  const key = new THREE.DirectionalLight(0xffffff, 1.1);
  key.position.set(2, 4, 3);
  scene.add(key);
  const fill = new THREE.DirectionalLight(0x88ccff, 0.35);
  fill.position.set(-2, 1, -1);
  scene.add(fill);

  console.info('[aku] loading', url);
  const gltf = await new GLTFLoader().loadAsync(url);
  console.info('[aku] loaded clips', gltf.animations.map((a) => a.name));
  const root = gltf.scene;
  root.traverse((o) => {
    if (o.isMesh) {
      o.castShadow = false;
      o.receiveShadow = false;
      if (o.material) {
        o.material.side = THREE.FrontSide;
        o.material.transparent = false;
      }
    }
  });
  // Fit height ~2 units tall in frame.
  const box = new THREE.Box3().setFromObject(root);
  const size = box.getSize(new THREE.Vector3());
  const scale = 1.85 / Math.max(size.y, 0.001);
  root.scale.setScalar(scale);
  box.setFromObject(root);
  const center = box.getCenter(new THREE.Vector3());
  root.position.sub(center);
  root.position.y += (box.max.y - box.min.y) * 0.5 * 0.15;
  scene.add(root);

  root.traverse((o) => { if (o.isMesh && o.morphTargetDictionary && o.morphTargetInfluences) state.morphs.push(o); });
  console.info('[aku] face shapes on', state.morphs.length, 'meshes');
  const mixer = new THREE.AnimationMixer(root);
  const actions = {};
  for (const [keyName, clipName] of Object.entries(CLIP)) {
    const clip = THREE.AnimationClip.findByName(gltf.animations, clipName);
    if (clip) actions[keyName] = mixer.clipAction(clip);
  }
  Object.assign(state, { ready: true, renderer, scene, camera, mixer, actions, canvas, root });
  play('idle', { fade: 0 });
  return state;
}

/** Lip sync and expression: level is the voice's loudness (0..1), feel the feeling of what's said (or the mood). */
function setFace({ talking = false, level = 0, feel = null } = {}) {
  const f = state.face;
  f.wantSmile = SMILE[feel] ?? 0.15;
  // Loud syllables open the mouth; a little floor while talking so quiet words still move it.
  f.wantOpen = talking ? Math.min(1, 0.08 + level * 1.35) : 0;
  if (feel === 'laugh') f.laughAt = performance.now();
}

/** Ease the face toward where it's heading, then write the shapes (after the clip, which doesn't animate them). */
function applyFace(dt) {
  const f = state.face;
  const laughing = performance.now() - f.laughAt < 1200;
  const open = laughing ? Math.max(f.wantOpen, 0.35 + 0.3 * Math.abs(Math.sin(performance.now() / 90))) : f.wantOpen;
  // Mouths open fast and close a bit slower, like speech; a smile comes and goes slowly.
  f.open += (open - f.open) * Math.min(1, dt * (open > f.open ? 28 : 16));
  f.smile += (f.wantSmile - f.smile) * Math.min(1, dt * 4);
  for (const m of state.morphs) {
    const d = m.morphTargetDictionary;
    if (d.mouthOpen != null) m.morphTargetInfluences[d.mouthOpen] = f.open;
    if (d.mouthSmile != null) m.morphTargetInfluences[d.mouthSmile] = f.smile;
  }
}

/** Pick a clip from agent status. */
function syncFromAgent(k, flags = {}) {
  if (!state.ready) return;
  setFace(flags);
  let want = 'idle';
  if (flags.dance) want = 'dance';
  else if (flags.talk) want = 'talk';
  else if (flags.wave) want = 'wave';
  else if (flags.walk) want = 'walk';
  if (want !== state.clip) play(want);
}

function tick() {
  if (!state.ready) return;
  const dt = Math.min(0.05, state.clock.getDelta());
  state.mixer?.update(dt);
  applyFace(dt);
  state.renderer.render(state.scene, state.camera);
  state.needsPaint = true;
}

/** Draw the avatar onto the overlay canvas, centered on the creature. */
function blit(ctx, k, poseOx = 0, poseOy = 0) {
  if (!state.ready) return;
  tick();
  const R = k.R || 40;
  const x = k.m.x + poseOx;
  const y = k.m.y + poseOy;
  const w = R * 3.4;
  const h = R * 3.4;
  ctx.save();
  ctx.imageSmoothingEnabled = true;
  ctx.drawImage(state.canvas, x - w / 2, y - h * 0.58, w, h);
  ctx.restore();
  state.needsPaint = false;
}

/** Clear LED cells under the avatar so the 3D face reads cleanly. */
function clearBodyLeds(k) {
  if (!state.ready) return;
  const { setPx, P, R: rad, m } = k;
  const cx = Math.round(m.x / P);
  const cy = Math.round(m.y / P);
  const rr = Math.ceil((rad * 1.55) / P);
  const rr2 = rr * rr;
  for (let gy = cy - rr; gy <= cy + rr; gy++) {
    for (let gx = cx - rr; gx <= cx + rr; gx++) {
      const d = (gx - cx) * (gx - cx) + (gy - cy) * (gy - cy);
      if (d <= rr2) setPx(gx, gy, [0, 0, 0], 0);
    }
  }
}

window.Jarvis = window.Jarvis || {};
window.Jarvis.akuAvatar = {
  get ready() { return state.ready; },
  // Always repaint while the avatar is up so Idle/Talk loops stay alive.
  get needsPaint() { return state.ready; },
  boot,
  play,
  syncFromAgent,
  setFace,
  blit,
  clearBodyLeds,
  CLIP,
};

boot().catch((e) => console.error('aku avatar', e));
