// On-demand live screen watch: while a screen task is running, Jarvis keeps looking (accessibility + quiet
// frame refresh) and acting. Not 24/7 filming. Frames are not kept after a look. Esc / stop_watching / end of
// the request clears it. The overlay shows a Watching chip while it's on.

export function createLiveWatch({ ui = () => {}, now = () => Date.now() } = {}) {
  let state = null; // { target, startedAt, lastLookAt, looks }

  const status = () => (state ? { on: true, target: state.target, startedAt: state.startedAt, lastLookAt: state.lastLookAt, looks: state.looks } : { on: false });

  const emit = () => {
    if (state) ui({ kind: 'watch', on: true, target: state.target });
    else ui({ kind: 'watch', on: false });
  };

  return {
    status,
    get on() { return !!state; },
    get target() { return state?.target ?? null; },

    start(target = 'front') {
      const t = String(target || 'front').trim() || 'front';
      state = { target: t, startedAt: now(), lastLookAt: null, looks: 0 };
      emit();
      return status();
    },

    stop() {
      if (!state) return { on: false };
      state = null;
      emit();
      return { on: false };
    },

    /** Record that a look just happened (frame and/or window read). */
    notedLook() {
      if (!state) return status();
      state.lastLookAt = now();
      state.looks += 1;
      return status();
    },

    /** True when a fresh look is due after an action (or never looked yet). */
    needsRefresh(afterMs = 0) {
      if (!state) return false;
      if (state.lastLookAt == null) return true;
      return now() - state.lastLookAt >= afterMs;
    },
  };
}

/** Text the model sees for a live look (never “screenshot”). */
export function lookingText(target, { withFrame = false, withControls = false } = {}) {
  const where = target === 'screen' ? 'the whole desktop' : target === 'front' ? 'the front window' : `“${target}”`;
  const bits = [`Looking at ${where} (live watch).`];
  if (withControls) bits.push('Controls and text are listed below; use those ids for the next act_in_app steps.');
  if (withFrame) bits.push('A fresh frame is attached for layout and icons.');
  bits.push('Prefer click_text / read_window over guessing. Call stop_watching when the screen task is done.');
  return bits.join(' ');
}
