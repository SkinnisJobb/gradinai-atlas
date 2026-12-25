// @ts-check
// views/dashboard/my-decisions.js — the "Waiting on you" box: the pending decisions assigned to
// the signed-in person, the one that has waited longest first. With none it is still drawn,
// because "nothing waits on you" is worth knowing.
//
// One read. Who may see a decision is the server's rule; nothing is filtered on access here.

import { defineBox } from "../../core/dashboard.js";
import { age } from "../../core/waiting.js";
import { el } from "../../ui/dom.js";
import { VISIBLE_ROWS, selectOnClick } from "./my-tasks.js";

/** `include_ancestors` names the item each one concerns, `include_status_since` when it was asked. */
export const LOAD_URL = "/api/workitems?type=decision&status=pending&assignee=me&include_ancestors=1&include_status_since=1&page_size=200";

/**
 * @typedef {{id: string, question: string, about: {id: string, name: string}|null, since: string|null}} DecisionRow
 * @param {{items?: any[], total?: number}} data  the `/api/workitems` response
 * @returns {{rows: DecisionRow[], count: number}}  longest wait first; one with no known start last
 */
export function model(data) {
  const items = (data && data.items) || [];
  const at = (/** @type {DecisionRow} */ r) => (r.since ? Date.parse(r.since) : Infinity);
  const rows = items.map((i) => {
    // Root first, so the last one is what the decision sits directly under.
    const up = (i.ancestors || []).at(-1);
    return { id: String(i.id), question: String(i.name || i.id), about: up ? { id: String(up.id), name: String(up.name || "") } : null, since: i.status_since || null };
  }).sort((a, b) => (at(a) === at(b) ? 0 : at(a) - at(b)) || a.id.localeCompare(b.id, undefined, { numeric: true }));
  return { rows, count: Math.max(rows.length, (data && data.total) || 0) };
}

export default defineBox({
  id: "my-decisions",
  title: "Waiting on you",
  load: (api) => api.fetchJSON(LOAD_URL).then(model),
  count: (m) => m.count,
  render: (m, body) => {
    if (!m.rows.length) { body.append(el("p", "dash-none", "Nothing waits on you.")); return; }
    const list = el("ul", "mt-list two-line");
    list.style.setProperty("--mt-visible", String(VISIBLE_ROWS));
    for (const r of /** @type {DecisionRow[]} */ (m.rows)) {
      const li = el("li"), row = selectOnClick(el("button", "mt-row"), r.id), sub = el("span", "mt-sub");
      row.title = `${r.id}: ${r.question}` + (r.about ? `\nConcerns ${r.about.id}: ${r.about.name}` : "");
      if (r.about) sub.append(el("span", "mt-id", r.about.id), el("span", "mt-name", r.about.name));
      const waited = age(r.since);
      if (waited) { const a = el("span", "mt-age", waited); a.setAttribute("aria-label", `waiting for ${waited}`); sub.append(a); }
      row.append(el("span", "mt-name", r.question), sub);
      li.append(row);
      list.append(li);
    }
    body.append(list);
  },
});
