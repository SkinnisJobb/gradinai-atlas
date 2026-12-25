// @ts-check
// views/dashboard/waiting-on-decision.js — the "Waiting on a decision" box: the signed-in
// person's open work that depends on a pending decision, one row per pair. Not drawn when there
// is none, nor on a server without the decision type.
//
// It makes no request. `/api/workitems` carries no dependencies, so asking for them would take
// one read per task; the board has already loaded the graph with every edge this viewer may
// see, and `api.graph()` (app.js) hands that over. So the box and the cards always agree.

import { defineBox } from "../../core/dashboard.js";
import { waitOf } from "../../core/waiting.js";
import { DECISION_TYPE } from "../../core/decision.js";
import { el } from "../../ui/dom.js";
import { VISIBLE_ROWS, taskRows, selectOnClick } from "./my-tasks.js";

/**
 * @typedef {{task: {id: string, name: string}, decision: {id: string, name: string}}} Pair
 * @param {{ix: import("../../core/graph-model.js").Index, me: string|null}} graph
 * @returns {Pair[]}  in My tasks' order, then by decision
 */
export function pairs({ ix, me }) {
  if (!me || !ix.workTypes.has(DECISION_TYPE)) return [];
  const mine = [...ix.byId.values()].filter((n) => n.isWork && n.assignee && n.assignee.username === me);
  return taskRows(mine).flatMap((t) => (waitOf(ix, t.id, me)?.on || []).map((d) => (
    { task: { id: t.id, name: t.name }, decision: { id: d, name: ix.byId.get(d)?.name || d } })));
}

export default defineBox({
  id: "waiting-on-decision",
  title: "Waiting on a decision",
  load: (api) => api.graph().then(pairs),
  count: (rows) => rows.length,
  drawn: (rows) => rows.length > 0,
  render: (rows, body) => {
    const list = el("ul", "mt-list two-line");
    list.style.setProperty("--mt-visible", String(VISIBLE_ROWS));
    for (const p of /** @type {Pair[]} */ (rows)) {
      const li = el("li", "wd-pair");
      const task = selectOnClick(el("button", "mt-row"), p.task.id), question = selectOnClick(el("button", "mt-row wd-question"), p.decision.id);
      task.title = `${p.task.id}: ${p.task.name}`;
      task.append(el("span", "mt-id", p.task.id), el("span", "mt-name", p.task.name));
      question.title = `${p.decision.id}: ${p.decision.name}`;
      question.setAttribute("aria-label", `waits on: ${p.decision.name}`);
      question.append(el("span", "wd-arrow", "←"), el("span", "mt-name", p.decision.name));
      li.append(task, question);
      list.append(li);
    }
    body.append(list);
  },
});
