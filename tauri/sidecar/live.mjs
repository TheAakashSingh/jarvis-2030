// Live mode: hear, see and act in one session. Partials start work while they are still talking; a correction
// steers; the latest screen frame rides with the request so the model sees while it clicks.
// Frames stay in memory and are never kept after the session.

const FILLER = /^(u+m+|u+h+|hmm+|mm+|ah+|oh+|er+|okay|ok|so|like|yeah|yes|no|please|just|can|you|the|a|an|to|and|uh|hey|hi|hello|jarvis)$/i;
const STEER = /\b(no|wait|stop|instead|actually|cancel|don't|dont|never ?mind|wrong|other one)\b/i;
// Said about the work, not a new order: it must not stop what's running.
const REMARK = /^(?:(?:ok(?:ay)?|oh|yes|yeah|wow|jarvis)[,\s]+)*(?:thanks?\b|thank you|great\b|nice\b|good\b|cool\b|perfect\b|awesome\b|very good|well done|that'?s\s|that is\s|it'?s (?:ok|good|fine|working))/i;
const ADDRESS = /^(?:(?:hey|hi|hello|ok|okay|yo)\s+)?jarvis[.!?]*$/i;

export const wordsOf = (text) => String(text ?? '').toLowerCase().replace(/[^a-z0-9\s']/g, ' ').split(/\s+/).filter(Boolean);

const overlap = (a, b) => {
  const aw = new Set(wordsOf(a)), bw = wordsOf(b);
  if (!bw.length) return 0;
  return bw.filter((w) => aw.has(w)).length / Math.max(aw.size, bw.length);
};

const contentWords = (text) => wordsOf(text).filter((w) => !FILLER.test(w));

/** Words in `next` that were not in `started`, ignoring filler. */
export function extraWords(started, next) {
  const had = new Set(contentWords(started));
  return contentWords(next).filter((w) => !had.has(w));
}

/** "Hey Jarvis" is how they call, not the order itself. */
export function addressOnly(text) {
  return ADDRESS.test(String(text ?? '').trim());
}

/** True when the mic mostly heard Jarvis's own last spoken line. */
export function heardSelf(said, spoken) {
  const a = String(said ?? '').trim(), b = String(spoken ?? '').trim();
  if (!a || !b) return false;
  if (overlap(b, a) >= 0.55) return true;
  const head = wordsOf(b).slice(0, 8).join(' ');
  return head.length >= 12 && wordsOf(a).join(' ').includes(head);
}

/** Enough of a request to start acting while they are still talking. */
export function actionable(text) {
  const t = String(text ?? '').trim();
  if (t.length < 8 || addressOnly(t)) return false;
  const words = wordsOf(t);
  if (words.length < 2) return false;
  if (contentWords(t).length < 2) return false;
  return true;
}

/** Same sentence still growing, or the recogniser rewriting the same words. */
export function sameRequest(started, next) {
  const a = String(started ?? '').trim(), b = String(next ?? '').trim();
  if (!a || !b) return false;
  const al = a.toLowerCase(), bl = b.toLowerCase();
  if (al === bl) return true;
  if (bl.startsWith(al) || al.startsWith(bl)) return true;
  return overlap(a, b) >= 0.55;
}

/** True when the new words are a correction or a different request, not the same sentence growing. */
export function steerNeeded(started, next) {
  const a = String(started ?? '').trim(), b = String(next ?? '').trim();
  if (!a || !b) return false;
  if (sameRequest(a, b)) return false;
  if (STEER.test(b) && !STEER.test(a)) return true;
  // A shorter partial is the recogniser rewriting, not a new request (28 chars then 6).
  if (wordsOf(b).length < wordsOf(a).length) return false;
  return overlap(a, b) < 0.45;
}

/** What a live partial or final should do. */
export function liveDecision({ started = '', text = '', done = false } = {}) {
  const t = String(text ?? '').trim();
  if (!t) return 'wait';
  if (!started) return actionable(t) ? 'start' : 'wait';
  // Always-on hearing picks up short fragments ("uh", "no", a half word). Those are not a new order.
  if (!actionable(t) && !(STEER.test(t) && wordsOf(t).length >= 2)) return 'hold';
  if (steerNeeded(started, t)) return 'steer';
  // A finished sentence that isn't the one under way is a new order, even a shorter one ("open the files app" after a
  // long search): it used to be held, so they were heard and never answered.
  if (done && !REMARK.test(t) && !sameRequest(started, t) && extraWords(started, t).length >= 2) return 'steer';
  // They kept talking after we started on a fragment: send the finished words after the current tools, without aborting.
  if (done && sameRequest(started, t) && extraWords(started, t).length) return 'extend';
  return 'hold';
}

export function createLive({
  now = () => Date.now(),
  wait = 60,
  every = 250,
  schedule = setTimeout,
  cancel = clearTimeout,
  startWork = async () => {},
  steerWork = async () => {},
  extendWork = async () => {},
  capture = async () => null,
  show = () => {},
  onStop = () => {},
  early = false, // start from half-heard words; off: act once they finish the sentence
  restAfter = 0, // stop looking at the screen this long after the last work or words (0: never)
  resting = () => true, // false while something still needs the session (working, speaking)
} = {}) {
  let nap = null;
  const wake = () => { cancel(nap); nap = null; };
  const rest = () => {
    wake();
    if (!on || !restAfter) return;
    nap = schedule(() => { if (!on || talking) return; if (!resting()) return rest(); api.stop(); }, restAfter);
    nap?.unref?.();
  };
  let on = false, talking = false, started = '', latest = null, grab = null, due = null, busyGrab = false;

  const status = () => ({ on, talking, started, frameAt: latest?.at ?? null });

  const paint = () => show({ on: on && (talking || !!started), target: 'Live' });

  async function look() {
    if (!on || busyGrab) return latest;
    busyGrab = true;
    try {
      const frame = await capture();
      if (frame?.data) latest = { ...frame, at: now() };
    } catch { /* a missed frame never stops the session */ }
    busyGrab = false;
    return latest;
  }

  function loop() {
    cancel(grab);
    if (!on) return;
    grab = schedule(() => { look().finally(loop); }, every);
    grab?.unref?.();
  }

  async function apply(text, done) {
    const decision = liveDecision({ started, text, done });
    const said = String(text ?? '').trim();
    if (decision === 'start') {
      started = said;
      await look();
      await startWork(started, latest);
    } else if (decision === 'steer') {
      started = said;
      await look();
      await steerWork(started, latest);
    } else if (decision === 'extend') {
      started = said;
      await look();
      await extendWork(started, latest);
    } else if (decision === 'hold' && said && sameRequest(started || said, said) && wordsOf(said).length >= wordsOf(started).length) {
      started = said;
    }
    return decision;
  }

  const api = {
    status,
    get on() { return on; },
    get talking() { return talking; },
    get started() { return started; },
    frame(maxAge = 2000) {
      if (!latest) return null;
      return now() - latest.at <= maxAge ? latest : latest;
    },
    fresh(maxAge = 2000) {
      return latest && now() - latest.at <= maxAge ? latest : null;
    },
    async begin() {
      wake();
      on = true; talking = true; started = '';
      paint();
      await look();
      loop();
      return status();
    },
    /** Another take while Live work is already running: keep the started request. */
    async listen() {
      if (!on) return this.begin();
      wake();
      talking = true;
      paint();
      return status();
    },
    partial(text) {
      if (!on) return;
      talking = true;
      wake();
      if (!early) return;
      cancel(due);
      const said = String(text ?? '').trim();
      due = schedule(() => { apply(said, false).catch(() => {}); }, wait);
      due?.unref?.();
    },
    async final(text) {
      if (!on) return 'off';
      talking = false;
      cancel(due); due = null;
      const said = String(text ?? '').trim();
      // A finished take with too little to act on is ignored so room noise cannot start or steer work.
      if (!started && !actionable(said)) {
        paint();
        rest();
        return 'wait';
      }
      const decision = await apply(said, true);
      paint();
      rest();
      return decision;
    },
    heardNothing() {
      talking = false;
      cancel(due); due = null;
      // Always-on Live keeps the session: silence is not a stop order.
      paint();
      rest();
    },
    /** A request ended. `more`: another is waiting its turn, so its words stay the ones under way. */
    workDone({ more = false } = {}) {
      talking = false;
      if (!more) started = ''; // the next thing they say is a new request, not a change to this one
      paint();
      rest();
    },
    stop() {
      on = false; talking = false; started = ''; latest = null;
      cancel(due); cancel(grab); due = grab = null;
      wake();
      paint();
      onStop();
      return status();
    },
  };
  return api;
}
