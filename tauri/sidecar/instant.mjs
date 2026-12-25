// Instant desktop commands, after Freefall: a closed phrase runs without a model call.
// Anything longer ("scroll down and click play", "open chrome and search") returns null and goes to the planner.

const POLITE = /^(?:please\s+|hey\s+jarvis[,\s]+|jarvis[,\s]+|can you\s+|could you\s+|okay\s+|ok\s+)+/i;
const TAIL = /(?:\s+(?:please|right now|now|for me|thanks|thank you|again))+[.!]*$/i;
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

// A search that names where: "search youtube for spa music", "search for flights on google", "google best laptops",
// "open chrome and search for cats". Without a place ("search my files") it stays with the planner.
const PLACE = '(youtube|google|chrome|the web|the internet|web|internet|online|github|amazon|flipkart|wikipedia|maps)';
const SEARCHES = [
  new RegExp(`^(?:open|go to|launch|start)\\s+(?:the\\s+|a\\s+)?${PLACE}\\s+(?:and|then|and then)\\s+(?:search|look|find)(?:\\s+(?:for|up))?\\s+(?<q>.+)$`, 'i'),
  new RegExp(`^(?:search|look|find)\\s+(?:on\\s+|in\\s+)?${PLACE}\\s+for\\s+(?<q>.+)$`, 'i'),
  new RegExp(`^(?:search|look|find)(?:\\s+(?:for|up))?\\s+(?<q>.+?)\\s+(?:on|in)\\s+${PLACE}$`, 'i'),
  /^(google)\s+(?<q>.+)$/i,
];
const PLACES = new RegExp(`^${PLACE}$`, 'i');
function matchSearch(raw) {
  for (const re of SEARCHES) {
    const m = raw.match(re); if (!m) continue;
    const q = m.groups.q.trim(), where = m[0] === q ? '' : [...m].slice(1).find((x) => x && x !== m.groups.q && PLACES.test(x)) ?? '';
    // "...and play the first one" is a longer job, and "google chrome" or "search youtube" names no words to look for.
    if (!q || q.length > 100 || PLACES.test(q) || /\b(?:and|then)\s+(?:play|click|open|send|download|buy|tell|read|show|copy|write)\b/i.test(q) || /^(?:drive|docs|maps|calendar|meet|sheets)\b/i.test(q)) return null;
    const site = /youtube|github|amazon|flipkart|wikipedia|maps/i.test(where) ? where.toLowerCase() : 'google';
    return { kind: 'search', query: q, site, say: `Searching ${site === 'google' ? 'Google' : site === 'youtube' ? 'YouTube' : site} for ${q}.` };
  }
  return null;
}

// "Click the first video", "open the second result", "play the last one": done on the page itself, no model.
const NTH = { first: 1, '1st': 1, top: 1, second: 2, '2nd': 2, third: 3, '3rd': 3, fourth: 4, '4th': 4, fifth: 5, '5th': 5, sixth: 6, seventh: 7, eighth: 8, ninth: 9, tenth: 10, last: -1 };
const PICK = new RegExp(`^(?:click|tap|open|play|watch|select|choose|start|go to|press)(?:\\s+on)?(?:\\s+(?:the|a))?\\s+(${Object.keys(NTH).join('|')})(?:\\s+(videos?|results?|links?|songs?|items?|articles?|products?|options?|one|story|post|website|site))?$`, 'i');
const PLAY = /^(?:play|watch|put on)\s+(?<q>.+?)\s+(?:on|in|from)\s+(?:youtube|you tube)$/i;
const ITEM = (w, verb) => (/^(video|song)/i.test(w ?? '') || (/^(play|watch)$/i.test(verb) && !w) ? 'video' : /^link/i.test(w ?? '') ? 'link' : 'item');
function matchPick(raw) {
  let m = raw.match(PICK);
  if (m) { const kind = ITEM(m[2], raw.split(/\s/)[0]); return { kind: 'nth', what: kind, n: NTH[m[1].toLowerCase()], say: kind === 'video' ? 'Playing it.' : 'Opened it.' }; }
  m = raw.match(PLAY);
  if (m && m.groups.q.length <= 100 && !/^(?:it|that|this|something|(?:the|a)\s+(?:first|next|last)\b)/i.test(m.groups.q)) return { kind: 'play', query: m.groups.q.trim(), say: `Playing ${m.groups.q.trim()}.` };
  return null;
}

const quoted = (s) => {
  const t = String(s ?? '').trim();
  if (t.length >= 2 && ((t[0] === '"' && t.endsWith('"')) || (t[0] === "'" && t.endsWith("'")))) return t.slice(1, -1);
  return null;
};

/** A closed spoken or typed command, or null when the planner should handle it. */
export function matchInstant(text, last = null) {
  const raw = clean(text);
  if (!raw) return null;
  const search = matchSearch(raw);
  if (search) return search;
  const pick = matchPick(raw);
  if (pick) return pick;
  if (TASKY.test(raw)) return null;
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
    const target = m[1].replace(/^(?:up\s+)?(?:(?:the|my|a|an)\s+)*/i, '').replace(/\s+(?:app|application|folder|browser)$/i, '').trim();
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
