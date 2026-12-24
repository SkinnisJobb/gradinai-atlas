// @ts-check
// core/shortlabel.js — a short name for a small node (TASK-1288).
//
// DERIVED, NEVER STORED IN CODE. Writing a short name per node in a module would
// encode the graph. The rules below work from the node's own name and id.
//
// One node on its own (`shortLabel`):
// - A task is its number: `#1287`.
// - An identifier-style name (`atlas-backend`) drops the prefix it shares with
//   the node it was reached from, so under `atlas` it reads `backend`.
// - A prose name keeps its first significant words, up to 12 characters.
// - An optional `attributes.short_name`, if the data ever carries one, wins
//   (the caller passes it as `override`) and is shown as written.
//
// Several nodes together (`uniqueShorts`): those that would read the same drop the
// words they share and keep the ones that set them apart. "Atlas backend" and
// "Atlas board" read `backend` and `board`; a node named just "Atlas" keeps `Atlas`.
// A label with nothing like it on screen is left alone, so a node only changes its
// label when others that would read the same come on screen or leave it. The order of the nodes never matters.
//
// The CASE of a name is never changed (the `render-names-verbatim` intent).

/** @typedef {{id: string, name: string, isWork?: boolean, override?: string|null, parent?: string|null}} Item */

const STOP = new Set(["the", "a", "an", "and", "of", "for", "to", "in", "on", "&", "with"]);
/** The longest label of a node on its own, of one told from others, and of one that also carries its first word. */
const MAX = 14, WIDE = 18, LED = 24;
/** The longest id shown whole, before a number is used. The map cuts full names at the same length. */
const WHOLE = 36;

// Cut by code point, so a character outside the basic plane is never halved.
const len = (/** @type {string} */ s) => [...s].length;
const clip = (/** @type {string} */ s, max = MAX) => (len(s) > max ? [...s].slice(0, max - 1).join("") + "…" : s);
const idSegs = (/** @type {string} */ id) => id.replace(/^(EPIC|STORY)-/, "").split("-");
const isStop = (/** @type {string} */ w) => STOP.has(w.toLowerCase());
const nameWords = (/** @type {string} */ name) => name.split(/[\s/·:—–]+/).filter(Boolean);
const isTask = (/** @type {string} */ id) => /^TASK-\d+$/.test(id);
// A project-keyed task id (STORY-oss-12: `ABC-12`) is already short, and its key is what
// tells two projects' #12 apart, so it is shown whole rather than prefix-stripped.
const isKeyed = (/** @type {string} */ id) => /^(?!EPIC-|STORY-)[A-Z][A-Z0-9]{1,9}-\d+$/.test(id);
/** Named by its id's segments rather than by the words of its name. @param {Item} n */
const byId = (n) => !!n.isWork || /^[a-z0-9][a-z0-9._-]*$/.test(n.name);

/**
 * @param {Item} n
 * @param {string|null} [parentId]  the node this one was reached from
 */
export function shortLabel(n, parentId) {
  if (n.override) return n.override;
  if (isTask(n.id)) return "#" + n.id.slice(5);
  if (isKeyed(n.id)) return clip(n.id);
  if (byId(n)) {
    let segs = idSegs(n.id);
    if (parentId) {
      const ps = idSegs(parentId);
      let i = 0;
      while (i < ps.length && i < segs.length - 1 && segs[i] === ps[i]) i++;
      segs = segs.slice(i);
    }
    return clip(segs.join("-"));
  }
  const words = nameWords(n.name).filter((w) => !isStop(w));
  let out = words[0] || n.name;
  for (let j = 1; j < words.length && len(out + " " + words[j]) <= 12; j++) out += " " + words[j];
  return clip(out);
}

/** @typedef {{id: string, words: string[], sep: string}} Told  a node as the words it can be told apart by */
/**
 * - `ending`: keep the words the group shares at its end.
 * - `lead`: always start with the name's first word.
 * - `bare`: never do, drop a shared ending even where nothing is shared at the start,
 *   and leave the label empty for a node that is only what the group shares.
 * @typedef {{ending?: boolean, lead?: boolean, bare?: boolean}} How
 */

/** @param {Item} n @returns {Told} */
function told(n) {
  if (byId(n)) return { id: n.id, words: idSegs(n.id), sep: "-" };
  const words = nameWords(n.name);
  while (words.length > 1 && isStop(words[0])) words.shift();
  return { id: n.id, words: words.length ? words : [n.name], sep: " " };
}

const same = (/** @type {string} */ a, /** @type {string} */ b) => a.normalize("NFC").toLowerCase() === b.normalize("NFC").toLowerCase();

/** How many words every node of the group has in common, from the start or the end. @param {Told[]} group @param {number} max @param {boolean} [fromEnd] */
function shared(group, max, fromEnd) {
  const at = (/** @type {Told} */ t, /** @type {number} */ i) => t.words[fromEnd ? t.words.length - 1 - i : i];
  let i = 0;
  while (i < max && group.every((t) => same(at(t, i), at(group[0], i)))) i++;
  return i;
}

/** As many whole words as fit, always the first. @param {string[]} words @param {string} sep @param {number} max */
function fit(words, sep, max) {
  const significant = words.filter((w) => !isStop(w)), use = sep === " " && significant.length ? significant : words;
  let out = use[0];
  for (let j = 1; j < use.length && len(out + sep + use[j]) <= max; j++) out += sep + use[j];
  return clip(out, max);
}

/** @template T @param {T[]} items @param {(t: T) => string} key @returns {Map<string, T[]>} */
function groupBy(items, key) {
  /** @type {Map<string, any[]>} */ const out = new Map();
  for (const it of items) { const k = key(it), at = out.get(k); if (at) at.push(it); else out.set(k, [it]); }
  return out;
}

/**
 * A label for each node of a group from what sets it apart. A node that its words cannot
 * tell from another gets none.
 * @param {Told[]} group @param {How} how @returns {Map<string, string>}
 */
function tellApart(group, how) {
  const least = Math.min(...group.map((t) => t.words.length));
  const start = shared(group, least);
  // An identifier keeps its ending: without it `atlas-map-api` would read as its parent, `atlas-map`.
  const cutEnd = how.bare || (start > 0 && !how.ending && group.every((t) => t.sep === " "));
  const end = cutEnd ? shared(group, least - start, true) : 0;
  const own = new Map(group.map((t) => [t.id, t.words.slice(start, t.words.length - end)]));
  const label = (/** @type {Told} */ t) => {
    const mine = /** @type {string[]} */ (own.get(t.id));
    // It is only what the group shares, so its name stays that, and its id has nothing to add.
    if (!mine.length) return how.bare ? "" : fit(t.words, t.sep, LED);
    const text = fit(mine, t.sep, WIDE);
    // "v2" or "3" says nothing alone: name what it is a version of.
    const weak = !/\p{L}{2}/u.test(text);
    if (!start || how.bare || !(weak || how.lead)) return text;
    const gap = start > 1 ? t.sep + "…" : t.sep;
    const first = clip(t.words[0], WIDE - 4);
    return first + gap + fit(mine, t.sep, Math.max(6, LED - len(first + gap)));
  };
  const out = new Map();
  for (const [text, sub] of groupBy(group, label)) {
    if (sub.length === 1) out.set(sub[0].id, text);
    // Fewer nodes share more words, so the next round starts at a later one.
    else if (sub.length < group.length) for (const [id, s] of tellApart(sub, how)) out.set(id, s);
    else for (const [id, s] of cutInside(sub, own)) out.set(id, s);
  }
  return out;
}

/** Words too long to show whole that differ late: keep the start, and the part from where they differ. @param {Told[]} group @param {Map<string, string[]>} own */
function cutInside(group, own) {
  const chars = group.map((t) => ({ id: t.id, s: [...(own.get(t.id) || []).join(t.sep)] }));
  const least = Math.min(...chars.map((c) => c.s.length));
  let i = 0;
  while (i < least && chars.every((c) => c.s[i] === chars[0].s[i])) i++;
  const out = new Map();
  for (const c of chars) {
    const tail = c.s.slice(i, i + 9).join("");
    const text = tail ? c.s.slice(0, Math.min(i, WIDE - 1 - len(tail))).join("") + "…" + tail : clip(c.s.join(""), WIDE);
    if (chars.every((d) => d === c || d.s.join("") !== c.s.join(""))) out.set(c.id, text);
  }
  return out;
}

/**
 * Short labels for every node on screen, unique among them. Only a `short_name` that is
 * the same as another's is shown twice, because it is always shown as written.
 *
 * Nodes that would read the same try, in turn: the words that set them apart; those with
 * the words shared at the end; those after the first word; then their ids. A number
 * (`·2`) is left for nodes that neither their names nor their ids can tell apart.
 * @param {Item[]} items
 * @returns {Map<string, string>}
 */
export function uniqueShorts(items) {
  const alike = new Map(items.map((it) => [it.id, shortLabel(it, it.parent)]));
  const base = (/** @type {Item} */ it) => alike.get(it.id) || it.id;
  const isFixed = (/** @type {Item} */ it) => !!it.override || isTask(it.id) || isKeyed(it.id);
  /** @type {Map<string, string>} */ const done = new Map();
  /** @type {Set<string>} */ const used = new Set();
  const settle = (/** @type {string} */ id, /** @type {string} */ text) => { done.set(id, text); used.add(text); };
  for (const it of items) if (isFixed(it)) settle(it.id, base(it));

  // Nodes that would read the same, with those whose label only goes on from that one:
  // beside `backend` and `gateway`, "Atlas board" reads `board` too. One name cut to
  // "Atlas" beside "Atlas board" is a clash as well, since it would read as their parent.
  const count = groupBy(items, base);
  const isCut = (/** @type {Item} */ it) => !isFixed(it) && !byId(it) && nameWords(it.name).filter((w) => !isStop(w)).join(" ") !== base(it);
  const goesOn = (/** @type {string} */ text) => items.some((it) => !isFixed(it) && !byId(it) && base(it).startsWith(text + " "));
  const clashes = [...count].filter(([text, who]) => who.length > 1 || (who.some(isCut) && goesOn(text))).map(([text]) => text).sort((a, b) => a.length - b.length);
  const clash = (/** @type {Item} */ it) => {
    const text = base(it);
    return clashes.find((c) => c === text || (!isFixed(it) && !byId(it) && text.startsWith(c + " ")));
  };
  const groups = [...groupBy(items.filter((it) => clash(it) !== undefined), (it) => /** @type {string} */ (clash(it))).values()];
  const alone = new Map(items.filter((it) => clash(it) === undefined).map((it) => [it.id, base(it)]));
  /** @param {How} how @returns {Map<string, string>} */
  const byWords = (how) => new Map(groups.flatMap((g) => [...tellApart(g.map(told), how)]));
  /** The name's short form with the part of the id that differs, or the whole id where the id is the name. */
  const byIds = () => {
    const out = new Map();
    for (const g of groups) {
      const parts = tellApart(g.map((it) => ({ id: it.id, words: idSegs(it.id), sep: "-" })), { bare: true });
      for (const it of g) {
        const part = parts.get(it.id);
        if (byId(it)) { if (len(it.id) <= WHOLE) out.set(it.id, it.id); }
        else if (part !== undefined) out.set(it.id, base(it) + (part && ` (${part})`));
      }
    }
    return out;
  };
  // Every node still without a label tries at the same time, and a label two of them want
  // goes to neither: that is what makes the result independent of the order.
  for (const attempt of [() => alone, () => byWords({}), () => byWords({ ending: true }), () => byWords({ lead: true }), byIds]) {
    const left = items.filter((it) => !done.has(it.id));
    if (!left.length) break;
    const tries = attempt();
    for (const [text, who] of groupBy(left.filter((it) => tries.has(it.id)), (it) => /** @type {string} */ (tries.get(it.id))))
      if (who.length === 1 && !used.has(text)) settle(who[0].id, text);
  }
  for (const it of items.filter((n) => !done.has(n.id)).sort((a, b) => (a.id < b.id ? -1 : 1))) {
    let text = base(it);
    for (let n = 2; used.has(text); n++) text = base(it) + "·" + n;
    settle(it.id, text);
  }
  return new Map(items.map((it) => [it.id, /** @type {string} */ (done.get(it.id))]));
}
