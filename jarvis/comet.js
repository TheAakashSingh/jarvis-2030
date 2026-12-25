// Jarvis's body: a smooth pointer, drawn as vectors at the screen's own sharpness. It glides to what it's working on
// with a short tail of light, and says what it's doing with small signs beside it: bars while it hears you or talks, a
// turning arc while it thinks, a ring where it clicks. Drawn by agent.js over a cleared body, like the 3D Aku.
(() => {
  const R = (window.Jarvis = window.Jarvis || {});
  const TAU = Math.PI * 2;
  const clamp = (v, a, b) => (v < a ? a : v > b ? b : v);
  const PALE = '#ffc48a', WARM = '#ff8a4c', DEEP = '#ff4f6d';
  const trail = [];
  let bars = [0, 0, 0, 0], ring = 0, wasPress = false, ringAt = -9;

  // The pointer, its tip at 0,0 and about 1 unit long: a rounded dart.
  const dart = () => { const p = new Path2D(); p.moveTo(0.05, 0.05); p.lineTo(0.93, 0.37); p.lineTo(0.53, 0.53); p.lineTo(0.37, 0.93); p.closePath(); return p; };
  let shape = null;

  function pointer(ctx, x, y, s, glow = 1) {
    shape ??= dart();
    ctx.save();
    ctx.translate(x, y); ctx.scale(s, s);
    ctx.lineJoin = 'round';
    ctx.shadowColor = 'rgba(0,0,0,0.38)'; ctx.shadowBlur = 9; ctx.shadowOffsetY = 3;
    ctx.strokeStyle = '#ffffff'; ctx.lineWidth = 0.23; ctx.stroke(shape); // the white rim, so it reads on any page
    ctx.shadowColor = `rgba(255,110,80,${0.55 * glow})`; ctx.shadowBlur = 12; ctx.shadowOffsetY = 0;
    const g = ctx.createLinearGradient(0, 0, 0.8, 0.8);
    g.addColorStop(0, PALE); g.addColorStop(0.5, WARM); g.addColorStop(1, DEEP);
    ctx.fillStyle = g; ctx.strokeStyle = g; ctx.lineWidth = 0.1; ctx.fill(shape); ctx.shadowBlur = 0; ctx.stroke(shape);
    ctx.restore();
  }

  R.comet = {
    SIZE: { default: 38, small: 30, cursor: 26 },
    /** The LED body under it goes dark. */
    clear(k) {
      const { setPx, P, R: rad, m } = k, cx = Math.round(m.x / P), cy = Math.round(m.y / P), rr = Math.ceil((rad * 1.7) / P);
      for (let y = cy - rr; y <= cy + rr; y++) for (let x = cx - rr; x <= cx + rr; x++) setPx(x, y, [0, 0, 0], 0);
    },
    /** Where the tip is for the body point: on the target at pointer size, else centred on the body. */
    tip(k, ox = 0, oy = 0) {
      const s = this.SIZE[k.form] ?? 38;
      if (k.form === 'cursor') return [k.m.x - k.tip[0], k.m.y - k.tip[1], s];
      return [k.m.x + ox - s * 0.42, k.m.y + oy - s * 0.42, s];
    },
    /** o: { mode: listen|think|talk|null, level 0..1, press, now (s), alpha, still } */
    draw(ctx, x, y, s, o = {}) {
      const { mode = null, level = 0, press = false, now = 0, alpha = 1, still = false } = o;
      ctx.save();
      ctx.globalAlpha *= alpha;
      if (!still) {
        const last = trail.at(-1);
        if (!last || Math.hypot(x - last[0], y - last[1]) > 1.5) trail.push([x, y, now]);
        while (trail.length && now - trail[0][2] > 0.28) trail.shift();
        if (trail.length > 2 && Math.hypot(x - trail[0][0], y - trail[0][1]) > s) {
          ctx.lineCap = 'round';
          for (let i = 1; i < trail.length; i++) {
            const u = i / trail.length;
            ctx.strokeStyle = `rgba(255,138,76,${0.34 * u * u})`; ctx.lineWidth = s * 0.34 * u;
            ctx.beginPath(); ctx.moveTo(trail[i - 1][0] + s * 0.2, trail[i - 1][1] + s * 0.2); ctx.lineTo(trail[i][0] + s * 0.2, trail[i][1] + s * 0.2); ctx.stroke();
          }
        }
      }
      if (press && !wasPress) ringAt = now;
      wasPress = press;
      ring = clamp((now - ringAt) / 0.45, 0, 1);
      if (ring < 1 && !still) {
        ctx.strokeStyle = `rgba(255,138,76,${0.85 * (1 - ring)})`; ctx.lineWidth = 2.5 * (1 - ring) + 0.5;
        ctx.beginPath(); ctx.arc(x, y, 5 + 20 * (1 - (1 - ring) ** 3), 0, TAU); ctx.stroke();
      }
      const dip = ring < 0.35 && !still ? 1 - 0.14 * Math.sin((ring / 0.35) * Math.PI) : 1;
      pointer(ctx, x, y, s * dip, mode ? 1.3 : 1);
      const bx = x + s * 0.98, by = y + s * 0.92;
      if (mode === 'think') {
        ctx.lineCap = 'round'; ctx.lineWidth = 2.6;
        ctx.strokeStyle = 'rgba(255,255,255,0.28)'; ctx.beginPath(); ctx.arc(bx, by, s * 0.19, 0, TAU); ctx.stroke();
        const a = still ? 0 : now * 6;
        ctx.strokeStyle = WARM; ctx.beginPath(); ctx.arc(bx, by, s * 0.19, a, a + 1.9); ctx.stroke();
      } else if (mode === 'listen' || mode === 'talk') {
        ctx.fillStyle = 'rgba(20,22,28,0.92)'; ctx.beginPath(); ctx.roundRect(bx - 8, by - 11, 34, 22, 11); ctx.fill();
        ctx.fillStyle = mode === 'listen' ? WARM : '#ffffff';
        for (let i = 0; i < 4; i++) {
          const want = clamp(0.16 + level * (0.65 + 0.5 * Math.sin(now * 13 + i * 1.7)), 0.16, 1);
          bars[i] += (want - bars[i]) * (still ? 1 : 0.35);
          const h = 14 * bars[i];
          ctx.beginPath(); ctx.roundRect(bx - 1 + i * 5, by - h / 2, 3, h, 1.5); ctx.fill();
        }
      }
      ctx.restore();
    },
    /** What's drawn, for the part of the screen to repaint. */
    box(x, y, s) {
      let b = [x - 30, y - 30, x + s + 48, y + s + 34];
      for (const [tx, ty] of trail) b = [Math.min(b[0], tx - s), Math.min(b[1], ty - s), Math.max(b[2], tx + s), Math.max(b[3], ty + s)];
      return b;
    },
  };
})();
