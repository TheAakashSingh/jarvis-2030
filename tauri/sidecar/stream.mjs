// Doing things while they're still talking. The words so far come in again and again, a little longer each time (and
// sometimes rewritten); this cuts them into small steps ("open Gmail", "write a mail", "to Rahul", "say I'm late") and
// runs each one as soon as it's clear, in order. What isn't one of the known steps is left for the model, at the end.
//
// When a step runs: `soon` after its words have stood still for that long, or at once when the next step has begun.
// `closed` steps (closing, sending) only run once the sentence has moved on or ended, since they can't be taken back.
import { matchInstant } from './instant.mjs';
import { siteUrl } from './browser.mjs';

const VERB = 'open|launch|start|go to|switch to|search|look up|find|google|write|compose|draft|type|dictate|use|click|tap|press|hit|scroll|page (?:up|down)|go back|go forward|reload|refresh|play|pause|resume|close|minimi[sz]e|maximi[sz]e|save|copy|paste|cut|select all|undo|redo|new (?:tab|window)|next|previous|volume|mute|unmute|increase|decrease|turn (?:up|down|it)|set|send|zoom|show desktop|full ?screen|exit full ?screen|skip|clear|erase';
// Words between two steps. A bare "and" only counts when an order follows it.
const JOIN = new RegExp(`(?:\\s*[.,;!?]+\\s*(?:and then|then|and|also|now|after that|next,?)?\\s*|\\s+(?:and then|then|after that|and also|and|also)\\s+)(?=(?:please\\s+|just\\s+|(?:you\\s+)?(?:can|could)\\s+(?:you\\s+)?)?(?:${VERB}|to|subject|say|saying|tell|no|not|sorry|actually|i mean)\\b)`, 'i');
const BARE = new RegExp(`\\s+(?=(?:${VERB})\\b)`, 'i');
const LEAD = /^(?:(?:you (?:can|should|have to|need to)|i need (?:you )?to|i wanna|kindly|go and|try to|help me(?: to)?|hey|hi|ok|okay|so|um+|uh+|well|now|then|and|also|please|just|jarvis|(?:you )?can(?: you)?|(?:you )?could(?: you)?|will you|would you|i want you to|i want to|let's|go ahead and)[\s,.!]+)+/i;
const TAIL = /(?:[\s,]+(?:please|right now|now|for me|thanks|thank you))+$/i;
const tidy = (s) => String(s ?? '').replace(/\s+/g, ' ').trim();
const bare = (s) => tidy(s).replace(/[.,;!?]+$/, '').replace(TAIL, '').trim();

const FOLDERS = { downloads: '~/Downloads', download: '~/Downloads', documents: '~/Documents', desktop: '~/Desktop', pictures: '~/Pictures', photos: '~/Pictures', music: '~/Music', videos: '~/Videos', home: '~' };
const NUM = { ten: 10, twenty: 20, thirty: 30, forty: 40, fifty: 50, sixty: 60, seventy: 70, eighty: 80, ninety: 90, hundred: 100, 'a hundred': 100, 'one hundred': 100, full: 100, maximum: 100, max: 100, half: 50 };
const pct = (s) => { const t = bare(s).toLowerCase().replace(/\s*(?:%|percent)$/, ''); return /^\d{1,3}$/.test(t) ? Math.min(100, +t) : NUM[t] ?? null; };

// Letters said one by one: "double a k a s h" is "aakash". Names the recogniser gives letters count only among others.
const HEARD = { kay: 'k', okay: 'k', see: 'c', sea: 'c', bee: 'b', be: 'b', are: 'r', you: 'u', why: 'y', tea: 't', tee: 't', pee: 'p', ess: 's', ex: 'x', gee: 'g', jay: 'j', eye: 'i', oh: 'o', queue: 'q', cue: 'q', en: 'n', em: 'm', el: 'l', aitch: 'h', zed: 'z', zee: 'z', dee: 'd', eff: 'f', vee: 'v', zero: '0', one: '1', two: '2', three: '3', four: '4', five: '5', six: '6', seven: '7', eight: '8', nine: '9' };
const letter = (w) => (/^[a-z0-9]$/i.test(w ?? '') ? w : null);
/** Joins runs of spelled letters (3 or more) in a text and leaves every other word alone. */
export function joinSpelled(text, { loose = false } = {}) {
  const words = tidy(text).split(' '), out = [];
  for (let i = 0; i < words.length;) {
    let run = '', real = 0, j = i;
    while (j < words.length) {
      const w = words[j].toLowerCase(), many = { double: 2, triple: 3 }[w], next = many ? letter(words[j + 1]) ?? HEARD[words[j + 1]?.toLowerCase()] : null;
      if (many && next) { run += next.repeat(many); real += many; j += 2; } else if (letter(w)) { run += words[j]; real++; j++; } else if (HEARD[w] && (run || loose)) { run += HEARD[w]; j++; } else break;
    }
    // "I", "a" and one lone letter are words; so is a number word at the end of a run of words.
    if (real >= 3) { out.push(run); i = j; } else { out.push(words[i]); i++; }
  }
  return out.join(' ');
}
// An address said out loud: "rahul at gmail dot com", "double a k a s h at the rate gmail dot com".
export const spokenAddress = (s) => {
  let t = joinSpelled(bare(s), { loose: true });
  if (!/\s(?:at|@)\s|@/i.test(t)) return t;
  t = t.toLowerCase().replace(/\s*(?:\bat(?: the rate(?: of)?)?\b|@)\s*/, '@').replace(/\s*\bdot\b\s*/g, '.').replace(/\s*\bunderscore\b\s*/g, '_').replace(/\s*\b(?:dash|hyphen|minus)\b\s*/g, '-');
  const [who, host = ''] = t.split('@');
  const mail = `${who.replace(/\s+/g, '')}@${host.replace(/\s+/g, '')}`;
  return /^[\w.+-]+@[\w-]+(?:\.[\w-]+)+$/.test(mail) ? mail : bare(s);
};
// "A, A, K, A" and "A-A-K-A" are the same letters as "A A K A".
const plainLetters = (s) => s.replace(/(?<![\w'])(?:[a-z0-9](?:[,\-]\s*|\.\s*|\s+)){3,}[a-z0-9](?![\w'])/gi, (m) => m.replace(/[,.\-\s]+/g, ' '));

const key = (k, extra = {}) => ({ kind: 'key', key: k, ...extra });
const FIXED = [
  [/^(?:(?:clear|erase)(?:\s+(?:it|this|that|all|everything|the (?:text|field|box)))?|(?:delete|remove)\s+(?:that|this|the) text|(?:delete|remove|erase) what (?:you|i) (?:typed|wrote|said)|start (?:it |that )?over)$/i, { kind: 'clear', closed: true }],
  [/^skip(?:\s+(?:the|this|that))?\s+(?:ad|ads|advert|advertisement)$/i, { kind: 'skipAd' }],
  [/^(?:close|exit|quit)\s+(?:this\s+|the\s+|current\s+)?tab$/i, { kind: 'closeTab', closed: true }],
  [/^(?:close|exit|quit)\s+(?:this|it|that|the (?:window|app)|this (?:window|app)|window)$/i, key('alt+F4', { closed: true })],
  [/^minimi[sz]e(?:\s+(?:it|this|that|the window|this window|window))?$/i, key('super+h')],
  [/^(?:maximi[sz]e)(?:\s+(?:it|this|that|the window|this window|window))?$/i, key('super+Up')],
  [/^(?:show|go to)\s+(?:the\s+|my\s+)?desktop$/i, key('super+d')],
  [/^(?:switch|next)\s+(?:the\s+)?(?:window|app)$/i, key('alt+Tab')],
  [/^(?:exit\s+)?(?:full ?screen)$/i, key('F11')],
  [/^save(?:\s+(?:it|this|that|the file|file|the document|this file))?$/i, key('ctrl+s', { app: true })],
  [/^copy(?:\s+(?:it|this|that))?$/i, key('ctrl+c', { app: true })],
  [/^paste(?:\s+(?:it|this|that|here|it here))?$/i, key('ctrl+v', { app: true, closed: true })],
  [/^cut(?:\s+(?:it|this|that))?$/i, key('ctrl+x', { app: true, closed: true })],
  [/^select\s+(?:all|everything)$/i, key('ctrl+a', { app: true })],
  [/^redo(?:\s+(?:it|this|that))?$/i, key('ctrl+shift+z', { app: true })],
  [/^new\s+window$/i, key('ctrl+n', { app: true })],
  [/^(?:new|create a new|open a new)\s+(?:file|document)$/i, key('ctrl+n', { app: true })],
  [/^(?:volume up|(?:increase|raise|turn up)\s+(?:the\s+)?(?:volume|sound)|turn (?:it|the (?:volume|sound)) up|louder)$/i, { kind: 'system', action: 'volume_up', value: 10 }],
  [/^(?:volume down|(?:decrease|reduce|lower|turn down)\s+(?:the\s+)?(?:volume|sound)|turn (?:it|the (?:volume|sound)) down|quieter)$/i, { kind: 'system', action: 'volume_down', value: 10 }],
  [/^mute(?:\s+(?:it|this|the (?:sound|volume|computer)))?$/i, { kind: 'system', action: 'mute' }],
  [/^unmute(?:\s+(?:it|this|the (?:sound|volume|computer)))?$/i, { kind: 'system', action: 'unmute' }],
  [/^(?:next|skip(?: this)?)\s+(?:song|track)$/i, { kind: 'system', action: 'media_next' }],
  [/^(?:previous|last)\s+(?:song|track)$/i, { kind: 'system', action: 'media_previous' }],
];
const MAIL = /^(?:write|compose|draft|send|start|create|new)\s+(?:(?:a|an|the|one|my|that|this|him an?|her an?|them an?)\s+)?(?:new\s+|quick\s+|short\s+)?(?:e-?\s?mail|mail|gmail)\b\s*/i;
const SAY = /^(?:(?:and\s+)?(?:say(?:ing)?|that says|tell(?:ing)? (?:him|her|them)|the message is|message is|body is|with the message|write|type|dictate))(?:\s+that|\s*[:,])?\s+/i;
const SEND = /^(?:send)(?:\s+(?:it|this|that|the (?:mail|e-?mail|message)|mail|e-?mail|message))?$/i;
const SENT = /(?:[\s,.;]+(?:and(?: then)?|then|now|please|ok(?:ay)?))*[\s,.;]+send\s+(?:it|the (?:mail|e-?mail|message)|this (?:mail|e-?mail|message))(?:\s+(?:now|please))*[\s.!]*$/i;
// What a dictation ends on: an order after "then", never a plain "and" (that's part of what's being written).
const AFTER = new RegExp(`[\\s,.;]+(?:and then|then)\\s+(?=(?:${VERB})\\b)`, 'i');
// "Write a story", "type a reply to Anna": something to be composed, which is the model's job.
const TO_MAKE = /^(?:(?:me|him|her|them)\s+)?(?:a|an|some|the|my|about|this|that)\s+(?:\w+\s+){0,3}?(?:letter|essay|code|poem|story|report|message|reply|script|document|summary|post|note|program|function|article|application|proposal|answer|list|song|paragraph|response|resume|book|line)s?\b/i;

/** Cuts the words so far into steps: [{ kind, …, src }]. `rest` is what no step covers, from its first word on. */
export function parseSteps(text, ctx = {}) {
  const steps = [];
  let left = plainLetters(tidy(text)).replace(LEAD, ''), mail = !!ctx.mail;
  const push = (s, src) => steps.push({ ...s, src });
  const body = (raw, how) => {
    // Everything from here is what they want written, until "send it" or "then …".
    let t = raw, after = '';
    const cut = t.match(AFTER);
    if (cut) { after = t.slice(cut.index + cut[0].length); t = t.slice(0, cut.index); }
    const sent = (' ' + t).match(SENT);
    if (sent) t = t.slice(0, Math.max(0, sent.index - 1));
    if (t.trim()) push({ kind: 'dictate', into: how, text: joinSpelled(t.trim()), raw: t.trim(), ended: !!(cut || sent) }, t);
    if (sent) push({ kind: 'send', closed: true }, 'send it');
    return after;
  };
  // They stopped for breath while dictating: what comes next, unless it's an order, is more of the same.
  if (ctx.dictating && left && !new RegExp(`^(?:${VERB}|to|subject|say|saying|jarvis|what|who|when|where|why|how|is|are|do|does|did|can|could|should|will|stop|cancel|no|thanks|thank|okay)\\b`, 'i').test(left)) {
    left = body(left, ctx.dictating === 'cursor' ? 'mail' : ctx.dictating); steps[0] && (steps[0].more = true);
  }
  for (let guard = 0; left && guard < 30; guard++) {
    left = left.replace(LEAD, '').replace(/^[\s,.;!?]+/, '');
    if (!left) break;
    let m;
    // Mail: the parts can come in one breath ("write a mail to Rahul saying I'm late").
    if ((m = left.match(MAIL)) && !/^(?:write|compose|draft|send|start|create|new)\s+(?:(?:a|an|the|one|my)\s+)?(?:new\s+)?(?:mail|email)\s+(?:app|client|server|address)\b/i.test(left)) {
      push({ kind: 'compose' }, m[0]); mail = true; left = left.slice(m[0].length); continue;
    }
    if (mail && (m = left.match(/^(?:and\s+)?(?:to|address(?:ed)? to|send (?:it )?to)\s+(.+?)(?=[\s,.;]+(?:(?:with\s+|and\s+)?(?:the\s+)?subject|(?:and\s+)?(?:say(?:ing)?|that says|tell(?:ing)? (?:him|her|them)|the message is|write|type|dictate)|about|(?:and\s+)?then|and send|send it)\b|[,;]|[.!?](?:\s|$)|$)/i))) {
      push({ kind: 'to', who: spokenAddress(m[1]) }, m[0]); left = left.slice(m[0].length); continue;
    }
    if (mail && (m = left.match(/^(?:(?:with|and)\s+)?(?:the\s+)?subject(?:\s+(?:is|line|as|to))*[\s:,]+(.+?)(?=[\s,.;]+(?:(?:and\s+)?(?:say(?:ing)?|that says|tell(?:ing)? (?:him|her|them)|the message is|(?:the\s+)?body is|write|type|dictate)|(?:and\s+)?then|send it)\b|[.!?](?:\s|$)|$)/i))) {
      push({ kind: 'subject', text: bare(m[1]) }, m[0]); left = left.slice(m[0].length); continue;
    }
    if (mail && (m = left.match(SAY))) { left = body(left.slice(m[0].length), /^(?:type|dictate)/i.test(m[0]) ? 'cursor' : 'mail'); continue; }
    // "Type …" / "write …" anywhere else: their words, letter by letter, where the cursor is.
    if ((m = left.match(/^(?:type|dictate|write(?:\s+down)?)(?:\s*[:,])?\s+/i)) && !TO_MAKE.test(left.slice(m[0].length))) { left = body(left.slice(m[0].length), 'here'); continue; }
    if (/^(?:type|dictate|write)[\s.]*$/i.test(left)) return { steps, rest: left, waiting: true };
    // One clause: up to the next order.
    const j = left.match(JOIN);
    let clause = j ? left.slice(0, j.index) : left, next = j ? left.slice(j.index + j[0].length) : '';
    let step = oneStep(clause, ctx, steps);
    // Orders with nothing between them ("open Gmail scroll down"), but never inside words to look for.
    if (!step || step.open) {
      const b = clause.slice(1).match(BARE);
      if (b) { const first = oneStep(clause.slice(0, b.index + 1), ctx, steps); if (first && !first.free) { step = first; next = clause.slice(b.index + 1).trim() + (j ? left.slice(j.index) : ''); clause = clause.slice(0, b.index + 1); } }
    }
    if (!step) return { steps, rest: left };
    const { open, free, over, ...s } = step;
    if (over) { push(s, `open ${s.target}`); return { steps, rest: over + (j ? left.slice(j.index) : '') }; }
    if (s.kind === 'swap') {
      const last = steps.findLast((x) => x.kind === 'open' || x.kind === 'search');
      if (last) { if (last.kind === 'open') { last.target = s.to; last.known = knownTarget(s.to, ctx); } else last.query = s.to; last.src += ` ${clause}`; }
      else if (!steps.length) return { steps, rest: left };
    } else if (!(s.kind === 'open' && steps.at(-1)?.kind === 'open' && steps.at(-1).target.toLowerCase() === s.target.toLowerCase())) push(s, clause); // said twice, done once
    if (s.kind === 'open' && !/mail/i.test(s.target)) mail = false;
    left = next;
  }
  return { steps, rest: '' };
}
// A dictation that could still turn out to be a request ("type a … reply"): not typed until it's clearly their words.
const vague = (t) => /^(?:a|an|the|my|some|me|about|this|that|him|her|them)\b/i.test(t) && t.split(' ').length < 6;

const knownTarget = (t, ctx) => !!siteUrl(t) || !!FOLDERS[t.toLowerCase()] || !!ctx.apps?.has(t.toLowerCase());
/** Something longer they may still be saying: "google" could become "google docs". */
const mayGrow = (t, ctx) => { const p = `${t.toLowerCase()} `; for (const n of ctx.apps ?? []) if (n.startsWith(p)) return true; return /^(?:google|whatsapp|visual|the|my|new)$/i.test(t); };

function oneStep(raw, ctx, before) {
  const t = bare(raw).replace(LEAD, '');
  if (!t) return null;
  let m;
  // "No, YouTube" / "not Gmail, YouTube": the last thing opened was the wrong one.
  if ((m = t.match(/^(?:no|sorry|actually|i mean|i meant|not)\b[\s,]*(?:(?:not\s+)?(?:that|this|(?:the\s+)?\S+(?:\s\S+)?)\s*,\s*)?(?:i mean(?:t)?\s+|open\s+)?(.+)$/i)) && before.some((s) => s.kind === 'open' || s.kind === 'search')) {
    const to = bare(m[1]).replace(/^(?:the|my|a|an)\s+/i, '');
    if (before.findLast((s) => s.kind === 'open' || s.kind === 'search').kind === 'search' || knownTarget(to, ctx)) return { kind: 'swap', to };
  }
  for (const [re, s] of FIXED) if (re.test(t)) return { ...s };
  if (SEND.test(t) && (ctx.mail || before.some((s) => s.kind === 'compose'))) return { kind: 'send', closed: true };
  if ((m = t.match(/^(?:set\s+|turn\s+)?(?:the\s+)?(volume|sound|brightness)\s+(?:to\s+|at\s+)?(.+)$/i)) && pct(m[2]) != null) return { kind: 'system', action: /bright/i.test(m[1]) ? 'brightness_set' : 'volume_set', value: pct(m[2]) };
  if ((m = t.match(/^(?:open|use|switch to|go to|change to)\s+(?:(?:google\s+)?chrome\s+(?:with|in|as)\s+)?(?:the\s+|my\s+)?(?:chrome\s+)?profile\s+(?:called\s+|named\s+)?(.+)$/i) ?? t.match(/^(?:open|use|switch to|go to|change to)\s+(?:(?:google\s+)?chrome\s+(?:with|in|as)\s+)?(?:the\s+|my\s+)?(.+?)\s+(?:chrome\s+)?profile$/i)) && !/^(?:my|the|linkedin|github|facebook|instagram|twitter)$/i.test(m[1])) return { kind: 'profile', name: m[1] };
  if ((m = t.match(/^(?:switch|go)\s+to\s+(?:the\s+|my\s+)?(.+?)(?:\s+(?:app|window))?$/i)) && !/\b(?:tab|page|line|result|video|link)\b/i.test(m[1])) return { kind: ctx.apps?.has(m[1].toLowerCase()) ? 'switch' : 'open', target: m[1], known: knownTarget(m[1], ctx), grow: mayGrow(m[1], ctx), open: true };
  if ((m = t.match(/^(?:open|launch|start)\s+(?:up\s+)?(?:(?:the|my|a|an)\s+)*(.+)$/i))) {
    const folder = /\sfolder$/i.test(m[1]), target = m[1].replace(/\s+(?:in|on|with)\s+(?:(?:a|the|my|another)\s+)?(?:new\s+tab|(?:google\s+)?chrome|browser)$/i, '').replace(/\s+(?:app|application|folder|website|site|account|inbox|page|id)$/i, '').trim();
    const inst = matchInstant(t);
    if (inst && inst.kind !== 'open') return { ...inst, kind: inst.kind, ...(inst.kind === 'search' ? { free: true } : {}) };
    if (folder && !FOLDERS[target.toLowerCase()]) return null;
    if (/^(?:it|this|that|one|new)$/i.test(target)) return null;
    if (!knownTarget(target, ctx)) {
      // "github dot com"
      const site = target.toLowerCase().replace(/\s+dot\s+/g, '.');
      if (/^[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:com|in|org|net|io|ai|dev|co|gov|edu|app)(?:\.[a-z]{2})?$/.test(site)) return { kind: 'open', target: site, known: true, grow: false };
      // "Gmail no YouTube": they took it back in the same breath. "WhatsApp and message Rahul": the first part is clear.
      const swap = target.match(/^.+?\s(?:no|not|sorry|actually|i mean(?:t)?)\b.*?\b((?:\S+\s)?\S+)$/i), first = target.match(/^(.+?)\s+(?:and|then)\s+(.+)$/i);
      for (const w of swap ? [swap[1], swap[1].split(' ').pop()] : []) if (knownTarget(w, ctx)) return { kind: 'open', target: w, known: true, grow: false };
      if (first && knownTarget(first[1], ctx)) return { kind: 'open', target: first[1], known: true, grow: false, over: first[2] };
      if (!ctx.partial) return null; // not a name this computer knows ("the file I got yesterday"): the model finds it
    }
    return { kind: 'open', target, known: knownTarget(target, ctx), grow: mayGrow(target, ctx), open: true };
  }
  const hit = matchInstant(t, ctx.lastScroll);
  if (hit?.kind === 'type') return null;
  if (hit) return { ...hit, ...(['search', 'play'].includes(hit.kind) ? { free: true } : {}) };
  // "Search for …" with no place named: where they are, else Google. Files and mail are the model's.
  if ((m = t.match(/^(?:search|look|google)(?:\s+(?:for|up))?\s+(.+)$/i)) && !/\b(?:file|files|folder|computer|laptop|mail|mails|email|inbox|here|memory)\b/i.test(m[1])) {
    const site = before.findLast((s) => s.kind === 'open' && /^(?:youtube|github|amazon|flipkart|wikipedia|google maps)$/i.test(s.target))?.target ?? ctx.site ?? 'google';
    return { kind: 'search', query: m[1], site: site.toLowerCase().replace('google maps', 'maps'), free: true };
  }
  if ((m = t.match(/^(?:click|tap|press|hit)\s+(?:on\s+)?(?:the\s+)?(.+?)(?:\s+(?:button|link|icon|tab|menu|option))?$/i))) return { kind: 'press', label: m[1], free: true };
  return null;
}

const SOON = { profile: 700, skipAd: 200, key: 220, scroll: 220, system: 220, compose: 120, switch: 300, nth: 300, click: 700, move: 300, press: 750, search: 750, play: 750, to: 650, subject: 650, dictate: 0 };
/** How long a step's words must stand still before it runs, or null: only when the sentence moves on. */
export const waitFor = (s) => (s.closed ? null : s.kind === 'open' ? (s.known ? (s.grow ? 700 : 150) : null) : SOON[s.kind] ?? null);
const same = (a, b) => a.kind === b.kind && ['target', 'query', 'site', 'who', 'label', 'key', 'action', 'value', 'n', 'name', 'what', 'direction', 'amount'].every((k) => String(a[k] ?? '').toLowerCase() === String(b[k] ?? '').toLowerCase()) && (a.kind === 'subject' ? a.text === b.text : true);
const REDO = new Set(['open', 'search', 'play', 'to', 'subject']);

/**
 * One spoken order being carried out as it's heard.
 * run(step) does a step; typer(into) → { update(text, last) } writes a dictation as it grows.
 */
export function createStream({ run, typer, context = () => ({}), onStep = () => {}, schedule = setTimeout, cancel = clearTimeout, now = () => Date.now() } = {}) {
  let ran = [], timer = null, heardAt = 0, words = '', queue = Promise.resolve(), failed = null, writer = null, on = false, epoch = 0;

  const doStep = (i, step, again = false) => {
    ran[i] = { ...step };
    const mine = epoch, at = heardAt;
    queue = queue.then(async () => {
      if (mine !== epoch || failed) return;
      const t0 = now();
      try { await run(step, { again }); onStep({ kind: step.kind, after: t0 - at, ms: now() - t0 }); }
      catch (e) { failed = { i, step, error: e }; onStep({ kind: step.kind, error: String(e?.message ?? e).slice(0, 200) }); }
    });
  };
  const write = (i, step, last) => {
    ran[i] = { ...step };
    writer ??= { i, w: typer(step.into, { more: !!step.more }), want: '', busy: false };
    // The newest word is still being heard, so it waits for the next one (or the end).
    writer.want = last ? step.text : joinSpelled((step.raw ?? step.text).split(' ').slice(0, -1).join(' '));
    writer.raw = step.raw;
    writer.last = last;
    if (writer.busy) return;
    writer.busy = true;
    const mine = epoch, wr = writer;
    queue = queue.then(async () => {
      wr.busy = false;
      if (mine !== epoch || failed) return;
      try { await wr.w.update(wr.want, wr.last, wr.raw); if (wr.last) onStep({ kind: 'dictate', chars: wr.want.length }); }
      catch (e) { failed = { i, step, error: e }; onStep({ kind: 'dictate', error: String(e?.message ?? e).slice(0, 200) }); }
    });
  };

  /** Runs what is due. `done`: they've finished, so everything known is due. */
  function pump(done) {
    cancel(timer); timer = null;
    if (failed) return null;
    const { steps, rest } = parseSteps(words, { ...context(), partial: !done });
    const still = now() - heardAt;
    let next = Infinity;
    for (let i = 0; i < steps.length; i++) {
      const s = steps[i], over = done || i < steps.length - 1 || (!!rest && i === steps.length - 1);
      if (ran[i]) {
        if (s.kind === 'dictate' && writer?.i === i && (!writer.closed || (done && s.text !== writer.want))) { write(i, s, over); if (over) writer.closed = true; continue; }
        // They went on or took it back ("google" → "google docs", "no, YouTube"): do the new one instead.
        if (REDO.has(s.kind) && ran[i].kind === s.kind && !same(ran[i], s)) {
          const w = waitFor(s);
          if (over || (w != null && still >= Math.max(w, 300))) doStep(i, s, true); else if (w != null) next = Math.min(next, Math.max(w, 300) - still);
        }
        continue;
      }
      if (s.kind === 'dictate') { if (!over && s.into !== 'mail' && vague(s.text)) break; writer = null; write(i, s, over); if (over) writer.closed = true; continue; }
      const w = waitFor(s);
      if (over || (w != null && still >= w)) { doStep(i, s); continue; }
      if (w != null) next = Math.min(next, w - still);
      break; // in order: nothing after a step that isn't due
    }
    if (!done && next < Infinity) { timer = schedule(() => pump(false), Math.max(10, next)); timer?.unref?.(); }
    return { steps, rest };
  }

  return {
    get active() { return on && ran.length > 0; },
    get did() { return ran.filter(Boolean); },
    /** The words so far. */
    hear(text) {
      const t = tidy(text);
      if (!t || t === words) return;
      if (!on) { on = true; ran = []; failed = null; writer = null; }
      words = t; heardAt = now();
      pump(false);
    },
    /** The finished words. → { did, rest, error }: rest is what the model still has to do. */
    async done(text) {
      const t = tidy(text) || words;
      if (t !== words) { words = t; heardAt = now(); }
      if (!on) { on = true; ran = []; failed = null; writer = null; }
      const parsed = pump(true);
      await queue;
      const out = { did: ran.filter(Boolean), rest: failed ? '' : parsed?.rest ?? '', error: failed?.error ?? null, step: failed?.step ?? null };
      if (failed) { // what was left undone goes on too
        const all = parseSteps(words, context());
        out.rest = [...all.steps.slice(failed.i).map((s) => s.src), all.rest].filter(Boolean).join(', ').trim();
        out.did = ran.slice(0, failed.i).filter(Boolean);
      }
      this.reset();
      return out;
    },
    /** Forget it: Stop, or the mic gave up. Nothing more runs. */
    reset() { cancel(timer); timer = null; epoch++; on = false; ran = []; words = ''; failed = null; writer = null; queue = Promise.resolve(); },
  };
}

/** Writes a text that keeps changing: only what differs is erased and typed. type(text), erase(count). */
export function createTyper({ type, erase }) {
  let have = '';
  return {
    get text() { return have; },
    async update(want) {
      if (want === have) return;
      const a = [...have], b = [...want];
      let n = 0; while (n < a.length && n < b.length && a[n] === b[n]) n++;
      if (a.length > n) { await erase(a.length - n); have = a.slice(0, n).join(''); }
      if (b.length > n) { await type(b.slice(n).join('')); have = want; }
    },
  };
}
export { FOLDERS };
