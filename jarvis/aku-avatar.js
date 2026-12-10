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
  face: { open: 0, smile: 0, wantOpen: 0, wantSmile: 0.15, laughAt: 0, feel: null, talking: false },
  // The rest of the face and the body language: eyelids (Lid_L / Lid_R, flattened to open), the bones a feeling bends,
  // each bone's pose before any clip (reset to it every frame, so the offsets never pile up), and where each part is now.
  lids: [],
  bones: {},
  rest: new Map(),
  emote: { lid: 0, tilt: 0, pitch: 0, roll: 0, neck: 0, spine: 0, shake: 0, bob: 0 },
  blink: { next: 2, t: -1 },
};

// How much each feeling (speech.mjs FEELS, or a bubble's mood) smiles. Laughing also pulses the mouth.
const SMILE = { love: 0.55,  joy: 0.75, laugh: 1, warm: 0.45, smug: 0.5, curious: 0.2, surprised: 0.1, determined: 0.15, happy: 0.6, sad: 0, cry: 0, angry: 0, shout: 0, scared: 0, flat: 0.05, tired: 0.05, concerned: 0 };

// How each feeling holds the face and body, beyond the smile. lid: 0 open … 1 shut. tilt: the lids' slant (+ frowns:
// inner corners down; − droops: outer corners down). pitch: head down (+) or up (−); roll: head to one side; neck and
// spine: a lean forward (+) or a slump; shake: an angry tremor; bob: a laugh's bounce. Any other feeling is calm.
const EMOTE = {
  angry: { lid: 0.42, tilt: 0.5, pitch: 0.22, roll: -0.04, neck: 0.16, spine: 0.14, shake: 0.022 },
  shout: { lid: 0.3, tilt: 0.45, pitch: -0.06, neck: 0.1, spine: 0.08, shake: 0.03 },
  sad: { lid: 0.42, tilt: -0.45, pitch: 0.3, roll: 0.08, neck: 0.12, spine: -0.1 },
  cry: { lid: 0.62, tilt: -0.55, pitch: 0.34, roll: 0.06, neck: 0.14, spine: -0.12, shake: 0.008 },
  concerned: { lid: 0.18, tilt: -0.3, pitch: 0.1, roll: 0.1, neck: 0.04 },
  tired: { lid: 0.6, tilt: -0.15, pitch: 0.16, roll: 0.05, spine: -0.08 },
  scared: { lid: -0.25, tilt: -0.25, pitch: 0.06, neck: -0.06, spine: -0.06, shake: 0.012 },
  surprised: { lid: -0.3, pitch: -0.12, neck: -0.08 },
  curious: { lid: 0.05, roll: 0.16, pitch: -0.03 },
  determined: { lid: 0.25, tilt: 0.25, pitch: 0.06, neck: 0.04, spine: 0.03 },
  smug: { lid: 0.3, tilt: 0.1, pitch: -0.08, roll: -0.08 },
  joy: { lid: 0.22, pitch: -0.08, roll: 0.05, bob: 0.02 },
  happy: { lid: 0.2, pitch: -0.06, roll: 0.04 },
  laugh: { lid: 0.45, pitch: -0.18, bob: 0.06 },
  warm: { lid: 0.18, roll: 0.12, pitch: 0.02 },
  love: { lid: 0.3, roll: 0.14, pitch: 0.04, bob: 0.01 },
};
// How far an eyelid flattened to "open" (its y scale in the model) opens and closes.
const LID_OPEN = 0.03, LID_SHUT = 1;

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
  // A page outside the app's root (the panel, in panel/) says where the model is.
  if (typeof window !== 'undefined' && window.AKU_GLB) return window.AKU_GLB;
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
  // Head-and-shoulders to mid-thigh: the model is fitted below to span about y -0.79..1.06, so aim at its chest.
  camera.position.set(0, 0.5, 3.4);
  camera.lookAt(0, 0.42, 0);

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
  root.traverse((o) => {
    if (/^Lid_[LR]$/.test(o.name)) { o.userData.y0 = o.position.y; o.userData.rz0 = o.rotation.z; state.lids.push(o); }
    if (o.isBone && ['Head', 'Neck', 'Spine2'].includes(o.name)) { state.bones[o.name] = o; state.rest.set(o, o.quaternion.clone()); }
  });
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
  f.feel = feel; f.talking = talking;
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
  applyEmote(dt, laughing);
}

// The pose each feeling bends is a rotation on top of the clip's (or the rest pose, for bones the clip leaves alone).
const _q = new THREE.Quaternion(), _e = new THREE.Euler();
function bend(name, x, y, z) {
  const b = state.bones[name];
  if (!b || (!x && !y && !z)) return;
  b.quaternion.multiply(_q.setFromEuler(_e.set(x, y, z)));
}

/** Eyelids (blinks, squints, droops) and body language for the feeling, eased so moods melt into each other. */
function applyEmote(dt, laughing) {
  const f = state.face, e = state.emote, want = EMOTE[laughing ? 'laugh' : f.feel] ?? {};
  const k = Math.min(1, dt * 5);
  for (const key of ['lid', 'tilt', 'pitch', 'roll', 'neck', 'spine', 'shake', 'bob']) e[key] += ((want[key] ?? 0) - e[key]) * k;
  const now = performance.now() / 1000;
  // Blink every 2–6 s (faster when scared), 150 ms shut.
  const bl = state.blink;
  bl.next -= dt;
  if (bl.next <= 0) { bl.t = 0; bl.next = (f.feel === 'scared' ? 1 : 2) + Math.random() * 4; }
  let blink = 0;
  if (bl.t >= 0) { bl.t += dt; blink = Math.max(0, 1 - Math.abs(bl.t - 0.075) / 0.075); if (bl.t > 0.15) bl.t = -1; }
  const shut = Math.min(1, Math.max(0, e.lid) + blink);
  const wide = Math.max(0, -e.lid);
  for (const l of state.lids) {
    const side = l.name.endsWith('_L') ? 1 : -1;
    l.scale.y = LID_OPEN + (LID_SHUT - LID_OPEN) * shut * 0.55;
    l.position.y = l.userData.y0 + wide * 0.006;
    l.rotation.z = l.userData.rz0 + side * e.tilt * 0.6 * (1 - blink);
  }
  // Talking nods a little; laughing bounces; anger trembles.
  const nod = f.talking ? Math.sin(now * 7.3) * 0.025 * (1 - Math.abs(e.pitch)) : 0;
  const bob = e.bob * Math.abs(Math.sin(now * 11));
  const shake = e.shake * Math.sin(now * 47);
  bend('Head', e.pitch + nod - bob, shake * 0.6, e.roll + shake);
  bend('Neck', e.neck, 0, 0);
  bend('Spine2', e.spine + bob * 0.5, 0, 0);
}

/** Put the bending bones back to their rest pose before the clip runs (a clip that doesn't move one leaves ours). */
function restBones() {
  for (const [b, q] of state.rest) b.quaternion.copy(q);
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
  restBones();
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

/** Draw the avatar into any 2D canvas box (the Appearance page's tile). */
function drawTo(ctx, x, y, w, h) {
  if (!state.ready) return false;
  tick();
  ctx.imageSmoothingEnabled = true;
  ctx.drawImage(state.canvas, x, y, w, h);
  return true;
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
  drawTo,
  clearBodyLeds,
  CLIP,
};

boot().catch((e) => console.error('aku avatar', e));
