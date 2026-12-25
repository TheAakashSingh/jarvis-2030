// Instant desktop commands, after Freefall: a closed phrase runs without a model call.
// Anything longer ("scroll down and click play", "open chrome and search") returns null and goes to the planner.

const POLITE = /^(?:please\s+|hey\s+jarvis[,\s]+|jarvis[,\s]+|can you\s+|could you\s+|okay\s+|ok\s+)+/i;
const TAIL = /\s+(?:please|now|thanks|thank you)[.!]*$/i;
const TASKY = /\b(and|then|into|onto|with|for|from|about|after|before|until|which)\b|[,;:]/;

const clean = (text) => String(text ?? '').trim().replace(POLITE, '').replace(TAIL, '').replace(/[.!?]+$/, '').trim();

const SCROLL = /^(?:please\s+)?scroll\s+(up|down|left|right)(?:\s+(?:by\s+)?(\d{1,2})(?:\s+(?:times|notches|steps))?)?(?:\s+(?:a\s+(?:little\s+)?bit|a\s+little|a\s+lot|more))?$/i;
const PAGE = /^(?:page\s+(up|down)|(?:scroll|go)\s+(up|down)\s+(?:a\s+|one\s+)?page)$/i;
const TAB = /^(?:(?:go|switch)\s+to\s+)?(?:the\s+)?(next|previous|prev)\s+tab$/i;
const ZOOM = /^zoom\s+(in|out)$/i;
const SHORTCUT = /^(reload(?:\s+(?:the|this)\s+page)?|refresh(?:\s+(?:the|this)\s+page)?|go\s+back|go\s+forward|new\s+tab|undo(?:\s+(?:that|it|this))?|find(?:\s+(?:on|in)\s+(?:this\s+|the\s+)?page)?|(?:open|show)\s+(?:the\s+)?find(?:\s+bar)?)$/i;
const MEDIA = /^(pause(?:\s+(?:that|it|this|the\s+(?:video|music|song)))?|play(?:\s+(?:that|it|this))?|resume)$/i;
const OPEN = /^(?:open|launch|start)\s+(.+)$/i;
const MOVE = /^(?:move(?:\s+the)?\s+(?:mouse|pointer|cursor)|point)\s+(?:to\s+)?(?:the\s+)?(?:middle|center|centre)(?:\s+of\s+(?:the\s+)?screen)?$/i;
const CLICK = /^(?:(double|right)[\s-]+)?click(?:\s+(?:here|there|it|that))?$/i;
const PRESS = /^(?:press|hit)\s+(?:the\s+)?(enter|return|escape|esc|tab|space|backspace|delete)$/i;
const TYPE = /^type\s+(.+)$/i;
const REPEAT = /^(?:again|once more|one more time|keep going|keep scrolling|scroll more|more|(?:a\s+)?(?:little|tiny|bit)\s+more)$/i;

const quoted = (s) => {
  const t = String(s ?? '').trim();
  if (t.length >= 2 && ((t[0] === '"' && t.endsWith('"')) || (t[0] === "'" && t.endsWith("'")))) return t.slice(1, -1);
  return null;
};

/** A closed spoken or typed command, or null when the planner should handle it. */
export function matchInstant(text, last = null) {
  const raw = clean(text);
  if (!raw || TASKY.test(raw)) return null;
  let m;
  if ((m = raw.match(SCROLL))) {
    const amount = m[2] ? Math.min(20, Math.max(1, +m[2])) : (/\b(a lot|more)\b/i.test(raw) ? 8 : /\b(bit|little)\b/i.test(raw) ? 2 : 3);
    return { kind: 'scroll', direction: m[1].toLowerCase(), amount, say: `Scrolled ${m[1].toLowerCase()}.` };
  }
  if ((m = raw.match(PAGE))) {
    const dir = (m[1] || m[2] || 'down').toLowerCase();
    return { kind: 'scroll', direction: dir, amount: 10, say: `Scrolled ${dir} a page.` };
  }
  if ((m = raw.match(TAB))) {
    const prev = /prev/i.test(m[1]);
    return { kind: 'key', key: prev ? 'ctrl+shift+tab' : 'ctrl+tab', say: prev ? 'Previous tab.' : 'Next tab.' };
  }
  if ((m = raw.match(ZOOM))) {
    return { kind: 'key', key: m[1].toLowerCase() === 'in' ? 'ctrl+equal' : 'ctrl+minus', say: `Zoomed ${m[1].toLowerCase()}.` };
  }
  if ((m = raw.match(SHORTCUT))) {
    const w = m[1].toLowerCase();
    if (w.startsWith('reload') || w.startsWith('refresh')) return { kind: 'key', key: 'ctrl+r', say: 'Reloaded.' };
    if (w === 'go back') return { kind: 'key', key: 'alt+left', say: 'Went back.' };
    if (w === 'go forward') return { kind: 'key', key: 'alt+right', say: 'Went forward.' };
    if (w === 'new tab') return { kind: 'key', key: 'ctrl+t', say: 'New tab.' };
    if (w.startsWith('find') || w.includes('find')) return { kind: 'key', key: 'ctrl+f', say: 'Opened find.' };
    return { kind: 'key', key: 'ctrl+z', say: 'Undid that.' };
  }
  if ((m = raw.match(MEDIA))) {
    const pause = /^pause/i.test(m[1]);
    return { kind: 'key', key: 'k', say: pause ? 'Paused.' : 'Playing.' };
  }
  if (MOVE.test(raw)) return { kind: 'move', say: 'Moved to the middle of the screen.' };
  if ((m = raw.match(CLICK))) {
    const right = /right/i.test(m[1] || '');
    const twice = /double/i.test(m[1] || '');
    return { kind: 'click', button: right ? 3 : 1, count: twice ? 2 : 1, say: right ? 'Right-clicked.' : twice ? 'Double-clicked.' : 'Clicked.' };
  }
  if ((m = raw.match(PRESS))) {
    const key = /^(enter|return)$/i.test(m[1]) ? 'Return' : /^(escape|esc)$/i.test(m[1]) ? 'Escape' : m[1].toLowerCase();
    return { kind: 'key', key, say: `Pressed ${m[1].toLowerCase()}.` };
  }
  if ((m = raw.match(TYPE))) {
    const q = quoted(m[1]);
    const body = q ?? m[1].trim();
    if (!body || body.length > 80 || /^(a|an|the|my)\b/i.test(body) || TASKY.test(body)) return null;
    return { kind: 'type', text: body, say: 'Typed that.' };
  }
  if (REPEAT.test(raw) && last?.kind === 'scroll' && Date.now() - (last.at || 0) < 15_000) {
    const half = /\b(little|tiny|bit)\b/i.test(raw);
    return { kind: 'scroll', direction: last.direction, amount: Math.max(1, Math.round((last.amount || 3) * (half ? 0.5 : 1))), say: 'Scrolled again.' };
  }
  if ((m = raw.match(OPEN))) {
    const target = m[1].replace(/^(?:the|my)\s+/i, '').replace(/\s+(?:app|application|folder|browser)$/i, '').trim();
    if (!target || target.length > 80 || /\b(and|then)\b/i.test(target)) return null;
    return { kind: 'open', target, say: `Opened ${target}.` };
  }
  return null;
}

/** Closed commands that are safe to run from a live partial, before they finish talking. */
export function instantOnPartial(text, last = null) {
  const hit = matchInstant(text, last);
  if (!hit) return null;
  // Open and click wait: the next words may turn "open chrome" into a search, or "click" into "click Settings".
  return hit.kind === 'open' || hit.kind === 'click' || hit.kind === 'type' ? null : hit;
}
