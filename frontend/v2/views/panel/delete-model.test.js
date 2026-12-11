// @ts-check
import { test } from "node:test";
import assert from "node:assert/strict";
import { buildIndex } from "../../core/graph-model.js";
import { deletePlan, deleteUrl, structureUrl, linksText, allowText, refuseText, deleteErrorText, CHILD_LIST_MAX } from "./delete-model.js";

// An invented world. No real node ids.
//   proj ─contains─ comp ─contains─ cap
//   epic ─works_on─ comp ; epic ─contains─ story ─contains─ task
//   task ─depends_on─ cap ; lone (no edges)
const N = (id, type) => ({ id, type, name: id });
const E = (src, dst, edge_type) => ({ src, dst, edge_type });
function world(extraNodes = [], extraEdges = []) {
  return buildIndex({
    nodes: [N("proj", "project"), N("comp", "component"), N("cap", "capability"),
      N("epic", "epic"), N("story", "story"), N("task", "task"), N("lone", "component"), ...extraNodes],
    edges: [E("proj", "comp", "contains"), E("comp", "cap", "contains"),
      E("epic", "comp", "works_on"), E("epic", "story", "contains"), E("story", "task", "contains"),
      E("task", "cap", "depends_on"), ...extraEdges],
  });
}

test("a node that contains others is refused, and its children are named", () => {
  const p = deletePlan(world(), "comp");
  assert.equal(p.refuse, true);
  assert.deepEqual(p.children, [{ id: "cap", name: "cap", type: "capability" }]);
  assert.equal(p.childCount, 1);
  assert.equal(p.moreChildren, 0);
  assert.match(refuseText(p), /contains 1 node\. Move or delete it first/);
});

test("a workitem with children is refused too (epic over story)", () => {
  const p = deletePlan(world(), "epic");
  assert.equal(p.refuse, true);
  assert.deepEqual(p.children.map((c) => c.id), ["story"]);
});

test("its own parent's contains edge and its works_on binding do not refuse", () => {
  const p = deletePlan(world(), "task");
  assert.equal(p.refuse, false);
  assert.equal(p.children.length, 0);
  assert.equal(p.linkCount, 2); // story contains task, task depends_on cap
  assert.equal(allowText(p), "2 links to other nodes will be removed with it. This cannot be undone.");
  const leaf = deletePlan(world(), "cap");
  assert.equal(leaf.refuse, false);
  assert.equal(leaf.linkCount, 2); // comp contains cap, task depends_on cap
});

test("a story bound with works_on and no children may be deleted", () => {
  const ix = world([N("s2", "story")], [E("s2", "comp", "works_on")]);
  const p = deletePlan(ix, "s2");
  assert.equal(p.refuse, false);
  assert.equal(p.linkCount, 1);
});

test("a node with no edges says so", () => {
  const p = deletePlan(world(), "lone");
  assert.equal(p.linkCount, 0);
  assert.equal(allowText(p), "It has no links. This cannot be undone.");
});

test("more than the limit: the first ten by name, then a count", () => {
  const kids = Array.from({ length: 13 }, (_, i) => N("k" + String(i).padStart(2, "0"), "capability"));
  const ix = world(kids, kids.map((k) => E("lone", k.id, "contains")));
  const p = deletePlan(ix, "lone");
  assert.equal(p.children.length, CHILD_LIST_MAX);
  assert.equal(p.children[0].id, "k00");
  assert.equal(p.moreChildren, 3);
  assert.equal(p.childCount, 13);
  assert.match(refuseText(p), /contains 13 nodes\. Move or delete them first/);
});

test("a self-contains loop is not a child, and counts as one link", () => {
  const ix = world([], [E("lone", "lone", "contains")]);
  const p = deletePlan(ix, "lone");
  assert.equal(p.refuse, false);
  assert.equal(p.linkCount, 1);
});

test("a node the index does not hold still gets a plan with its id", () => {
  const p = deletePlan(world(), "missing");
  assert.deepEqual([p.name, p.type, p.refuse, p.linkCount], ["missing", "node", false, 0]);
});

test("children the bounded index misses still refuse, from the structure read", () => {
  // `lone` has no children in the index, but the server says it has 12.
  const st = { node: { id: "lone", name: "lone", type: "component" },
    children: [{ id: "far1", name: "Far one", type: "capability" }], children_total: 12 };
  const p = deletePlan(world(), "lone", st);
  assert.equal(p.refuse, true);
  assert.equal(p.childCount, 12);
  assert.deepEqual(p.children.map((c) => c.id), ["far1"]);
  assert.equal(p.moreChildren, 11);
  assert.equal(p.linkCount, 12);
});

test("structure and index children are merged without duplicates", () => {
  const st = { children: [{ id: "cap", name: "cap", type: "capability" }], children_total: 1 };
  const p = deletePlan(world(), "comp", st);
  assert.equal(p.childCount, 1);
  assert.equal(p.children.length, 1);
});

test("a leaf's structure read never refuses, and counts its links", () => {
  const st = { node: { id: "task", name: "task", type: "task" }, ancestors: [{ id: "story", depth: 1 }, { id: "epic", depth: 2 }],
    children: [], children_total: 0, dependencies: [{ id: "cap" }], dependants: [], bindings: [] };
  const p = deletePlan(world(), "task", st);
  assert.equal(p.refuse, false);
  assert.equal(p.linkCount, 2);
});

test("a node outside the index takes its name and type from the structure read", () => {
  const st = { node: { id: "TASK-9", name: "Far task", type: "task" }, ancestors: [], children: [], children_total: 0,
    bindings: [{ id: "comp", edge_type: "works_on" }] };
  const p = deletePlan(world(), "TASK-9", st);
  assert.deepEqual([p.name, p.type, p.refuse, p.linkCount], ["Far task", "task", false, 1]);
  assert.equal(structureUrl("TASK-9"), "/api/node/TASK-9/structure?children_limit=10");
});

test("the URL always cascades and encodes the id", () => {
  assert.equal(deleteUrl("TASK-1"), "/api/node/TASK-1?cascade=1");
  assert.equal(deleteUrl("a b/c"), "/api/node/a%20b%2Fc?cascade=1");
});

test("links are counted in words", () => {
  assert.equal(linksText(1), "1 link");
  assert.equal(linksText(0), "0 links");
});

test("a refusal shows the server's own words after a plain lead-in", () => {
  assert.equal(deleteErrorText(403, "This needs the project role 'maintainer' on 'p'; you hold 'editor' there."),
    "You may not delete this node. (This needs the project role 'maintainer' on 'p'; you hold 'editor' there.)");
  assert.equal(deleteErrorText(404, "unknown node 'x'"), "This node no longer exists, or you cannot see it. (unknown node 'x')");
  assert.equal(deleteErrorText(500, ""), "The server failed.");
  assert.equal(deleteErrorText(undefined, "Failed to fetch"), "The node was not deleted. (Failed to fetch)");
  assert.equal(deleteErrorText(409, "node_has_edges"), "The server refused the delete. (node_has_edges)");
});
