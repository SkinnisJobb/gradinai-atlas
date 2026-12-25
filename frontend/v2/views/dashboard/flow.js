// @ts-check
// views/dashboard/flow.js — the "Flow and agents" box, from `GET /api/me/stats`: tasks done in
// the last 7 days against the 7 before with one bar per day, decisions answered and how long
// they waited, and what each linked agent wrote. The counting is the server's
// (backend/routers/stats.py).

import { defineBox } from "../../core/dashboard.js";
import { age, duration } from "../../core/waiting.js";
import { el, svgEl } from "../../ui/dom.js";

export const LOAD_URL = "/api/me/stats";
/** Shown when the account is linked to no person, so it has no numbers. */
export const NO_PERSON = "These numbers belong to a person, and this account is not linked to one.";

const DAY_MS = 86400000;
const dayName = new Intl.DateTimeFormat("en-GB", { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" });
const tasks = (/** @type {number} */ n) => `${n} task${n === 1 ? "" : "s"}`;

// The drawing's own units; the browser scales it to the box.
const W = 336, H = 72, TOP = 16, GAP = 6;

/**
 * The chart: one bar per day, the earlier window first, today last.
 * @param {{as_of: string, tasks_done_per_day: {current: number[], previous: number[]}}} s
 */
export function chart(s) {
  const { current, previous } = s.tasks_done_per_day;
  const values = [...previous, ...current], max = Math.max(1, ...values), step = W / values.length;
  const last = Date.parse(s.as_of + "T00:00:00Z");
  const bars = values.map((n, i) => {
    const h = n ? Math.max(3, ((H - TOP) * n) / max) : 0;
    return { n, now: i >= previous.length, label: dayName.format(last - (values.length - 1 - i) * DAY_MS), x: i * step + GAP / 2, w: step - GAP, y: H - h, h };
  });
  const said = (/** @type {typeof bars} */ list) => list.map((b) => `${b.label} ${b.n}`).join(", ");
  return {
    step, bars,
    /** The one bar that carries its number: the latest of the highest. */
    peak: values.some(Boolean) ? values.lastIndexOf(max) : -1,
    text: `Tasks done per day. Last ${current.length} days: ${said(bars.filter((b) => b.now))}. The ${previous.length} before: ${said(bars.filter((b) => !b.now))}.`,
  };
}

/**
 * The decision numbers, or null when the server did not send them: absent is not zero.
 * @param {any} s
 * @returns {{current: number, previous: number, wait: string|null, waitBefore: string|null}|null}
 */
export function decisionNumbers(s) {
  const d = s && s.decisions;
  if (!d || !d.answered) return null;
  const wait = d.median_wait_seconds || {};
  const said = (/** @type {unknown} */ v) => (typeof v === "number" ? duration(v) : null);
  return { current: d.answered.current, previous: d.answered.previous, wait: said(wait.current), waitBefore: said(wait.previous) };
}

/** @param {any[]} agents @param {number} [now] @returns {{agent: string, writes: number, last: string, at: string|null}[]} */
export const agentRows = (agents, now) => (agents || []).map((a) => (
  { agent: a.agent, writes: a.writes, last: a.last_write_at ? `${age(a.last_write_at, now)} ago` : "never", at: a.last_write_at || null }));

/** @param {ReturnType<typeof chart>} c */
function drawChart(c) {
  const svg = svgEl("svg", { viewBox: `0 0 ${W} ${H + 1}`, role: "img", "aria-label": c.text, class: "flow-chart" });
  c.bars.forEach((b, i) => {
    const day = svgEl("g", { class: b.now ? "now" : "before" }), tip = svgEl("title");
    tip.textContent = `${b.label}: ${tasks(b.n)}`;
    // The whole column answers a pointer, not only the bar.
    day.append(tip, svgEl("rect", { class: "hit", x: i * c.step, y: 0, width: c.step, height: H }));
    if (b.h) {
      const r = Math.min(4, b.h);
      day.append(svgEl("path", { class: "bar", d: `M${b.x} ${H}V${b.y + r}q0 ${-r} ${r} ${-r}h${b.w - 2 * r}q${r} 0 ${r} ${r}V${H}z` }));
    }
    if (i === c.peak) { const t = svgEl("text", { x: b.x + b.w / 2, y: b.y - 4, "text-anchor": "middle" }); t.textContent = String(b.n); day.append(t); }
    svg.append(day);
  });
  svg.append(svgEl("line", { x1: 0, x2: W, y1: H + 0.5, y2: H + 0.5 }));
  return svg;
}

/** @param {string} label @param {number} now @param {string} rest */
function figure(label, now, rest) {
  const p = el("p", "flow-fig");
  p.append(el("b", null, now), el("span", "flow-label", label), el("span", "flow-rest", rest));
  return p;
}

export default defineBox({
  id: "flow",
  title: "Flow and agents",
  load: (api) => api.fetchJSON(LOAD_URL, { on403: "throw" }).catch((/** @type {any} */ e) => {
    if (e && e.status === 403) return { noPerson: true };
    throw e;
  }),
  render: (s, body) => {
    if (s.noPerson) { body.append(el("p", "dash-none", NO_PERSON)); return; }
    const days = s.window_days, keys = el("div", "flow-keys");
    keys.append(el("span", "before", `${days} days before`), el("span", "now", `last ${days} days`));
    body.append(figure(`task${s.tasks_done.current === 1 ? "" : "s"} done in ${days} days`, s.tasks_done.current, `${s.tasks_done.previous} in the ${days} days before`), drawChart(chart(s)), keys);

    const d = decisionNumbers(s);
    if (d) {
      body.append(figure(`decision${d.current === 1 ? "" : "s"} answered in ${days} days`, d.current, `${d.previous} in the ${days} days before`));
      if (d.wait) body.append(el("p", "flow-note", `Median wait for an answer: ${d.wait}` + (d.waitBefore ? ` (${d.waitBefore} in the ${days} days before)` : "")));
    }

    const rows = agentRows(s.agents);
    if (!rows.length) { body.append(el("p", "flow-note", "No agent is linked to you.")); return; }
    const table = el("table", "flow-agents"), head = el("tr"), tb = el("tbody"), th = el("thead");
    for (const [text, cls] of [["Agent", ""], [`Writes, ${days} days`, "num"], ["Last write", "num"]]) { const c = el("th", cls, text); c.setAttribute("scope", "col"); head.append(c); }
    for (const r of rows) {
      const tr = el("tr"), name = el("td", "agent", r.agent), last = el("td", "num", r.last);
      name.title = r.agent;
      if (r.at) last.title = new Date(r.at).toLocaleString();
      tr.append(name, el("td", "num", r.writes), last);
      tb.append(tr);
    }
    th.append(head); table.append(th, tb); body.append(table);
  },
});
