import { test } from "node:test";
import assert from "node:assert/strict";
import { buildIndex } from "./graph-model.js";
import { waitOf, waitLabel, duration, age } from "./waiting.js";

const VOCAB = { workitem_types: ["epic", "story", "task", "decision"], workitem_ladder: ["epic", "story", "task"] };
const who = (username) => ({ id: "u-" + username, username, name: username });
const node = (id, type, status, assignee = null) => ({ id, type, status, name: id, assignee });
const dep = (src, dst) => ({ src, dst, edge_type: "depends_on" });
const index = (nodes, edges, vocab = VOCAB) => buildIndex({ nodes, edges }, vocab);

test("open work that depends on a pending decision waits, and so does the decision", () => {
  const ix = index([node("T1", "task", "in_progress"), node("D1", "decision", "pending", who("alex")), node("T2", "task", "pending")],
    [dep("T1", "D1"), dep("T2", "T1")]);
  assert.deepEqual(waitOf(ix, "T1", "alex"), { mine: true, on: ["D1"] });
  assert.deepEqual(waitOf(ix, "D1", "alex"), { mine: true, on: ["D1"] });
  assert.deepEqual(waitOf(ix, "T1", "sam"), { mine: false, on: ["D1"] });
  assert.equal(waitOf(ix, "T2", "alex"), null, "only a direct dependency on the decision counts");
  assert.equal(waitLabel({ mine: true }), "Waiting on you");
  assert.equal(waitLabel({ mine: false }), "Waiting on an answer");
});

test("nobody signed in: an unassigned decision is never 'yours'", () => {
  const ix = index([node("D1", "decision", "pending")], []);
  assert.deepEqual(waitOf(ix, "D1", null), { mine: false, on: ["D1"] });
});

test("the state clears when the decision is done or cancelled, or the work is closed", () => {
  for (const st of ["done", "cancelled"]) {
    const ix = index([node("T1", "task", "pending"), node("D1", "decision", st, who("alex"))], [dep("T1", "D1")]);
    assert.equal(waitOf(ix, "T1", "alex"), null, st);
    assert.equal(waitOf(ix, "D1", "alex"), null, st);
  }
  const ix = index([node("T1", "task", "done"), node("D1", "decision", "pending", who("alex"))], [dep("T1", "D1")]);
  assert.equal(waitOf(ix, "T1", "alex"), null);
});

test("a decision the server did not send leaves no trace, even if an edge to it did arrive", () => {
  const ix = index([node("T1", "task", "blocked")], [dep("T1", "D-HIDDEN")]);
  assert.equal(waitOf(ix, "T1", "alex"), null);
  assert.equal(waitOf(ix, "D-HIDDEN", "alex"), null);
});

test("one of several pending decisions being yours is enough, and an answered one is left out", () => {
  const ix = index([node("T1", "task", "pending"), node("D3", "decision", "pending", who("alex")), node("D2", "decision", "pending", who("sam")),
    node("D1", "decision", "done", who("alex"))], [dep("T1", "D3"), dep("T1", "D2"), dep("T1", "D1")]);
  assert.deepEqual(waitOf(ix, "T1", "alex"), { mine: true, on: ["D2", "D3"] });
});

test("only depends_on, and only from the waiting side", () => {
  const ix = index([node("S1", "story", "pending"), node("D1", "decision", "pending", who("alex")), node("T1", "task", "pending")],
    [{ src: "S1", dst: "D1", edge_type: "contains" }, dep("D1", "T1")]);
  assert.equal(waitOf(ix, "S1", "alex"), null);
  assert.equal(waitOf(ix, "T1", "alex"), null);
});

test("a server without the decision type marks nothing", () => {
  const ix = index([node("T1", "task", "pending"), node("D1", "decision", "pending", who("alex"))], [dep("T1", "D1")],
    { workitem_types: ["epic", "story", "task"], workitem_ladder: ["epic", "story", "task"] });
  assert.equal(waitOf(ix, "T1", "alex"), null);
  assert.equal(waitOf(ix, "D1", "alex"), null);
});

test("durations and ages", () => {
  assert.deepEqual([0, 59, 60, 3599, 3600, 47 * 3600, 48 * 3600, 20 * 86400].map(duration),
    ["<1 min", "<1 min", "1 min", "59 min", "1 h", "47 h", "2 days", "20 days"]);
  const now = Date.parse("2026-01-10T12:00:00Z");
  assert.equal(age("2026-01-10T09:00:00+00:00", now), "3 h");
  assert.equal(age("2026-01-10T12:05:00Z", now), "<1 min", "a clock ahead of ours is not a negative age");
  assert.equal(age(null, now), "");
  assert.equal(age("nonsense", now), "");
});
