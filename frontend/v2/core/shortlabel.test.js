import { test } from "node:test";
import assert from "node:assert/strict";
import { shortLabel, uniqueShorts } from "./shortlabel.js";

test("a task is its number", () => {
  assert.equal(shortLabel({ id: "TASK-1287", name: "Graph: roots", isWork: true }), "#1287");
});

test("a project-keyed task keeps its whole id, even reached from a node sharing its prefix", () => {
  assert.equal(shortLabel({ id: "ABC-12", name: "Fix the thing", isWork: true }), "ABC-12");
  assert.equal(shortLabel({ id: "OPS2-7", name: "Fix the thing", isWork: true }, "OPS2-3"), "OPS2-7");
  assert.equal(shortLabel({ id: "TASK-12", name: "Fix the thing", isWork: true }), "#12", "TASK- unchanged");
});

test("an identifier drops the prefix it shares with the node it was reached from", () => {
  assert.equal(shortLabel({ id: "atlas-backend", name: "atlas-backend" }, "atlas"), "backend");
  assert.equal(shortLabel({ id: "atlas-backend", name: "atlas-backend" }), "atlas-backend");
  assert.equal(shortLabel({ id: "atlas", name: "atlas" }, "atlas"), "atlas", "never strips to nothing");
});

test("an epic or story uses its id without the EPIC-/STORY- prefix", () => {
  assert.equal(shortLabel({ id: "EPIC-atlas-work-board", name: "Board v2: the work board", isWork: true }, "atlas"), "work-board");
});

test("a prose name keeps its first significant words, case untouched", () => {
  assert.equal(shortLabel({ id: "market-experiments", name: "Market experiments" }), "Market");
  assert.equal(shortLabel({ id: "ai-dev-seat", name: "AI Developer Seat" }), "AI Developer");
  assert.equal(shortLabel({ id: "x", name: "The Model & memory platform" }), "Model memory");
});

test("long results are clipped, and an override wins", () => {
  assert.equal(shortLabel({ id: "a-very-long-identifier-name", name: "a-very-long-identifier-name" }).length, 14);
  assert.equal(shortLabel({ id: "x", name: "Something", override: "Sx" }), "Sx");
});

test("an override is shown as written, however long", () => {
  assert.equal(shortLabel({ id: "x", name: "Something", override: "The Billing Desk (new)" }), "The Billing Desk (new)");
});

/** Prose nodes from `id: name`. */
const named = (o) => Object.entries(o).map(([id, name]) => ({ id, name }));
/** Identifier nodes, whose name is their id. */
const ids = (...xs) => xs.map((id) => ({ id, name: id }));
const labels = (items) => Object.fromEntries(uniqueShorts(items));
/** Every order of a small group, else the reverse and each rotation. */
function orders(items) {
  if (items.length > 5) return [items.slice().reverse(), ...items.map((_, i) => [...items.slice(i), ...items.slice(0, i)])];
  if (items.length < 2) return [items];
  return items.flatMap((x, i) => orders([...items.slice(0, i), ...items.slice(i + 1)]).map((r) => [x, ...r]));
}

const GROUPS = [
  ["a shared beginning is dropped",
    named({ a: "Atlas backend", b: "Atlas board", c: "Atlas gateway" }), { a: "backend", b: "board", c: "gateway" }],
  ["a name that is only the shared part keeps it",
    named({ a: "Atlas", b: "Atlas backend", c: "Atlas board" }), { a: "Atlas", b: "backend", c: "board" }],
  ["a shared ending is dropped too",
    named({ a: "Atlas backend service", b: "Atlas board service" }), { a: "backend", b: "board" }],
  ["names that differ only at the end keep the end, after the first word",
    named({ a: "Atlas platform v1", b: "Atlas platform v2" }), { a: "Atlas …v1", b: "Atlas …v2" }],
  ["a number names what it counts",
    named({ a: "Environment 1", b: "Environment 2", c: "Environment A" }), { a: "Environment 1", b: "Environment 2", c: "Environment A" }],
  ["a group within the group is told apart by its own words",
    named({ a: "Atlas authentication gateway", b: "Atlas authentication service", c: "Atlas board" }), { a: "gateway", b: "service", c: "board" }],
  ["identical names are told apart by their ids",
    named({ "atlas-backend": "Backend", "billing-backend": "Backend" }), { "atlas-backend": "Backend (atlas)", "billing-backend": "Backend (billing)" }],
  ["an identical name whose id is the shared part stays plain",
    named({ backend: "Backend", "backend-east": "Backend" }), { backend: "Backend", "backend-east": "Backend (east)" }],
  ["non-English letters, case untouched",
    named({ a: "Örebro Åtkomst", b: "Örebro Ärenden", c: "Örebro" }), { a: "Åtkomst", b: "Ärenden", c: "Örebro" }],
  ["a long word that differs late keeps the part that differs",
    named({ a: "Energieversorgungsunternehmensnord", b: "Energieversorgungsunternehmenswest" }), { a: "Energieversor…nord", b: "Energieversor…west" }],
  ["identifiers reached from different parents keep what they are",
    [{ ...ids("a-api")[0], parent: "a" }, { ...ids("b-api")[0], parent: "b" }, ...ids("c")], { "a-api": "a-api", "b-api": "b-api", c: "c" }],
  ["an identifier is never labelled as its parent on screen",
    [...ids("atlas-x", "atlas-y").map((n) => ({ ...n, parent: "atlas" })), { ...ids("atlas-x-api")[0], parent: "atlas-x" }, { ...ids("atlas-y-api")[0], parent: "atlas-y" }],
    { "atlas-x": "x", "atlas-y": "y", "atlas-x-api": "x-api", "atlas-y-api": "y-api" }],
  ["long identifiers keep the segments that differ",
    ids("customer-platform-billing", "customer-platform-orders", "customer-platform-ledger"),
    { "customer-platform-billing": "billing", "customer-platform-orders": "orders", "customer-platform-ledger": "ledger" }],
  ["the same words in two groups get their first word back",
    named({ a: "Atlas backend", b: "Atlas board", c: "Billing backend", d: "Billing ledger" }), { a: "Atlas backend", b: "board", c: "Billing backend", d: "ledger" }],
  ["an epic and a story with one id between them show the whole id",
    [{ id: "EPIC-board", name: "Board", isWork: true }, { id: "STORY-board", name: "Board", isWork: true }], { "EPIC-board": "EPIC-board", "STORY-board": "STORY-board" }],
];

for (const [title, items, want] of GROUPS) {
  test(title + ", in any order", () => {
    for (const o of orders(items)) assert.deepEqual(labels(o), want);
  });
}

test("a shared override is shown as written on both, and a derived label yields to it", () => {
  const items = [{ id: "a", name: "One", override: "Atlas" }, { id: "b", name: "Two", override: "Atlas" }, { id: "c", name: "Atlas backend" }];
  for (const o of orders(items)) {
    const m = labels(o);
    assert.deepEqual([m.a, m.b], ["Atlas", "Atlas"]);
    assert.match(m.c, /backend/);
  }
});

test("tasks keep their number", () => {
  assert.deepEqual(labels([{ id: "TASK-1", name: "Atlas one", isWork: true }, { id: "TASK-2", name: "Atlas one", isWork: true }]), { "TASK-1": "#1", "TASK-2": "#2" });
});

test("a label nobody else has does not change when others come or go", () => {
  const some = named({ a: "Atlas backend", m: "Market experiments", s: "Search" });
  const before = labels(some), after = labels([...some, ...named({ b: "Atlas board", c: "Atlas gateway" })]);
  assert.equal(before.a, "Atlas");
  assert.equal(after.a, "backend");
  for (const id of ["m", "s"]) assert.equal(after[id], before[id]);
});

test("a number only where neither the name nor the id tells two nodes apart", () => {
  const long = "EPIC-an-identifier-that-goes-on-and-on-for-ever";
  const items = [long, long.replace("EPIC-", "STORY-")].map((id) => ({ id, name: "Same", isWork: true }));
  for (const o of orders(items)) assert.deepEqual(Object.values(labels(o)).sort(), ["an-identifier…", "an-identifier…·2"]);
});

test("a large mixed set is unique, bounded and independent of order", () => {
  const areas = ["Atlas", "Billing", "The market", "Örebro"], what = ["", "backend", "backend service", "backend service v2", "board", "configuration-management-database", "configuration-management-datastore"];
  const items = areas.flatMap((a, i) => what.map((w, j) => ({ id: `n${i}-${j}`, name: `${a} ${w}`.trim() })));
  const want = labels(items);
  assert.equal(new Set(Object.values(want)).size, items.length);
  assert.ok(Object.values(want).every((l) => l.length <= 36 && !l.includes("·")), JSON.stringify(want));
  for (const o of orders(items)) assert.deepEqual(labels(o), want);
});
