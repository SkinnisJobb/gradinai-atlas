// @ts-check
// core/waiting.js — which work waits on a person's answer, and how long ago something was.
// No DOM.
//
// Work waits when it is open and `depends_on` a `decision` that is still pending; a pending
// decision waits itself. Both are read from the index the board already holds, and so from
// what the server gave this viewer: a decision that is not theirs is in neither its nodes nor
// its edges, and the work that depends on it is drawn like any other. Never add a second
// source here, and never guess at one from a missing edge.

import { CLOSED } from "./graph-model.js";
import { DECISION_TYPE } from "./decision.js";

/** @typedef {{mine: boolean, on: string[]}} Wait  the pending decisions, and whether one is the viewer's to answer */

/**
 * What `id` waits for, or null when it waits for nobody's answer.
 * @param {import("./graph-model.js").Index} ix @param {string} id @param {string|null} me  username
 * @returns {Wait|null}
 */
export function waitOf(ix, id, me) {
  const n = ix.byId.get(id);
  if (!n || !n.isWork || CLOSED.has(n.status)) return null;
  const pending = (/** @type {string} */ d) => {
    const q = ix.byId.get(d);
    return !!q && q.isWork && q.type === DECISION_TYPE && q.status === "pending";
  };
  const on = n.type === DECISION_TYPE
    ? [id].filter(pending)
    : [...new Set((ix.adj.get(id) || []).filter((x) => x.t === "depends_on" && x.out && pending(x.o)).map((x) => x.o))].sort();
  if (!on.length) return null;
  return { mine: !!me && on.some((d) => ix.byId.get(d)?.assignee?.username === me), on };
}

/** The words that go with the colour. @param {{mine: boolean}} w */
export const waitLabel = (w) => (w.mine ? "Waiting on you" : "Waiting on an answer");

const MIN = 60, HOUR = 60 * MIN, DAY = 24 * HOUR;
/** A length of time in one unit: "<1 min", "12 min", "5 h", "3 days". @param {number} seconds */
export function duration(seconds) {
  const s = Math.max(0, seconds);
  if (s < MIN) return "<1 min";
  if (s < HOUR) return `${Math.floor(s / MIN)} min`;
  if (s < 2 * DAY) return `${Math.floor(s / HOUR)} h`;
  return `${Math.floor(s / DAY)} days`;
}
/** How long ago `iso` was, or "" when there is no such time. @param {string|null|undefined} iso @param {number} [now] */
export function age(iso, now = Date.now()) {
  const t = iso ? Date.parse(iso) : NaN;
  return Number.isNaN(t) ? "" : duration((now - t) / 1000);
}
