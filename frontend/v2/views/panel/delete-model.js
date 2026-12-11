// @ts-check
// views/panel/delete-model.js — what the panel's "Delete…" dialog decides,
// with no DOM, so it is tested beside it (delete-model.test.js).
//
// THE CHILDREN RULE. A node that CONTAINS other nodes is never deleted from
// the board: the dialog lists the children and asks for them to be moved or
// deleted first. `DELETE /api/node/{id}?cascade=1` would take the `contains`
// edges with it and leave every child orphaned (a world node turned into a
// root, a story with no epic) — a quiet reshaping of the tree that one click
// should not do. Every OTHER edge is fine to cascade: a workitem's `works_on`
// binding, a dependency, a cross-link, the node's own `contains` edge from its
// parent. Those describe this node, and go with it.
//
// WHERE THE CHILDREN COME FROM. The board's index is one BOUNDED graph read
// (app.js `GRAPH_URL`: a depth and a cap), so it may not hold every child. The
// dialog therefore reads `GET /api/node/{id}/structure` when it opens, which
// lists the node's visible `contains` children and their total, and this
// module takes the union of that answer and the index. Both see only what this
// caller may see; the server stays the gate (RBAC, visibility, the audit log
// are all `routers/nodes.delete_node`'s), and nothing here relaxes it.

/** How many children the dialog names before "and N more". */
export const CHILD_LIST_MAX = 10;

/**
 * @typedef {{id: string, name: string, type: string}} NodeRef
 * @typedef {{
 *   node?: NodeRef, ancestors?: Array<NodeRef & {depth?: number}>,
 *   children?: NodeRef[], children_total?: number,
 *   dependencies?: NodeRef[], dependants?: NodeRef[], bindings?: NodeRef[],
 * }} Structure  the `/api/node/{id}/structure` answer
 * @typedef {{
 *   id: string, name: string, type: string,
 *   linkCount: number,
 *   children: NodeRef[], moreChildren: number, childCount: number,
 *   refuse: boolean,
 * }} DeletePlan
 */

/** The structure read the dialog makes. @param {string} id */
export const structureUrl = (id) => `/api/node/${encodeURIComponent(id)}/structure?children_limit=${CHILD_LIST_MAX}`;

/**
 * Decide what the dialog offers for `id`.
 * - `children`: the nodes `id` contains (outgoing `contains` edges), from the
 *   structure read and the index together, up to CHILD_LIST_MAX, ordered by
 *   name; `childCount` is the total, `moreChildren` the ones not named.
 * - `refuse`: true when there is at least one child. No delete is offered.
 * - `linkCount`: the edges touching `id` that this caller can see — what the
 *   server's cascade removes with it. The larger of the index's count and the
 *   structure read's, as each may miss some (the index is bounded; the
 *   structure read names only parents, children, dependencies and bindings).
 * @param {import("../../core/graph-model.js").Index} ix
 * @param {string} id
 * @param {Structure|null} [st]
 * @returns {DeletePlan}
 */
export function deletePlan(ix, id, st = null) {
  const n = ix.byId.get(id);
  const adj = ix.adj.get(id) || [];
  // A self-loop is listed twice in `adj` (once out, once in) but is one edge.
  const self = adj.filter((a) => a.o === id).length;
  const ixLinks = adj.length - self + self / 2;
  /** @type {Map<string, NodeRef>} */
  const kids = new Map();
  for (const c of (st && st.children) || []) {
    if (c && c.id && c.id !== id) kids.set(c.id, { id: c.id, name: c.name || c.id, type: c.type || "node" });
  }
  for (const a of adj) {
    if (a.t !== "contains" || !a.out || a.o === id || kids.has(a.o)) continue;
    const c = ix.byId.get(a.o);
    kids.set(a.o, { id: a.o, name: c ? c.name : a.o, type: c ? c.type : "node" });
  }
  const all = [...kids.values()].sort((x, y) => x.name.localeCompare(y.name) || x.id.localeCompare(y.id));
  const childCount = Math.max(all.length, Number(st && st.children_total) || 0);
  const len = (/** @type {unknown[]|undefined} */ xs) => (Array.isArray(xs) ? xs.length : 0);
  const stLinks = st
    ? (st.ancestors || []).filter((a) => a && a.depth === 1).length
      + (Number(st.children_total) || len(st.children))
      + len(st.dependencies) + len(st.dependants) + len(st.bindings)
    : 0;
  const shown = all.slice(0, CHILD_LIST_MAX);
  const named = st && st.node;
  return {
    id,
    name: n ? n.name : (named && named.name) || id,
    type: n ? n.type : (named && named.type) || "node",
    linkCount: Math.max(ixLinks, stLinks),
    children: shown,
    moreChildren: childCount - shown.length,
    childCount,
    refuse: childCount > 0,
  };
}

/** The request the dialog sends. Always cascades: the children rule has already run. @param {string} id */
export const deleteUrl = (id) => `/api/node/${encodeURIComponent(id)}?cascade=1`;

/** "1 link" / "3 links". @param {number} n */
export const linksText = (n) => (n === 1 ? "1 link" : `${n} links`);

/** The sentence under the node's name when the delete is allowed. @param {DeletePlan} p */
export function allowText(p) {
  if (!p.linkCount) return "It has no links. This cannot be undone.";
  return `${linksText(p.linkCount)} to other nodes will be removed with it. This cannot be undone.`;
}

/** The sentence above the child list when the delete is refused. @param {DeletePlan} p */
export function refuseText(p) {
  const what = p.childCount === 1 ? "1 node" : `${p.childCount} nodes`;
  return `It contains ${what}. Move or delete ${p.childCount === 1 ? "it" : "them"} first, then delete this one.`;
}

/**
 * What the dialog says when the server refuses. The server's own words are
 * always shown; the status only adds a plain lead-in.
 * @param {number|undefined} status  the HTTP status, if known
 * @param {string|undefined} message  the server's `detail` or `error`
 */
export function deleteErrorText(status, message) {
  const said = (message || "").trim();
  const lead = status === 403 ? "You may not delete this node."
    : status === 404 ? "This node no longer exists, or you cannot see it."
    : status === 409 ? "The server refused the delete."
    : status && status >= 500 ? "The server failed."
    : "The node was not deleted.";
  return said ? `${lead} (${said})` : lead;
}
