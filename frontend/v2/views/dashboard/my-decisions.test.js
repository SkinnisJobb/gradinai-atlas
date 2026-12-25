import { test } from "node:test";
import assert from "node:assert/strict";
import box, { model, LOAD_URL } from "./my-decisions.js";
import { BOXES } from "./boxes.js";

const item = (id, since, ancestors = []) => ({ id, name: `Question ${id}?`, type: "decision", status: "pending", status_since: since, ancestors });

test("the longest wait first, one with no known start last, then by id", () => {
  const { rows } = model({ items: [item("TASK-10", null), item("TASK-9", null), item("TASK-3", "2026-01-03T00:00:00Z"), item("TASK-4", "2026-01-01T00:00:00Z")], total: 4 });
  assert.deepEqual(rows.map((r) => r.id), ["TASK-4", "TASK-3", "TASK-9", "TASK-10"]);
});

test("a row names the item the decision sits directly under, if it can be seen", () => {
  const up = [{ id: "EPIC-a", type: "epic", name: "Epic" }, { id: "STORY-b", type: "story", name: "Story" }];
  assert.deepEqual(model({ items: [item("TASK-1", "2026-01-01T00:00:00Z", up)] }).rows[0],
    { id: "TASK-1", question: "Question TASK-1?", about: { id: "STORY-b", name: "Story" }, since: "2026-01-01T00:00:00Z" });
  assert.equal(model({ items: [item("TASK-1", null)] }).rows[0].about, null);
});

test("the count is the API's total, and with nothing pending the box is still drawn, first", () => {
  assert.equal(model({ items: [item("TASK-1", null)], total: 250 }).count, 250);
  assert.deepEqual(model(/** @type {any} */ (null)), { rows: [], count: 0 });
  assert.equal(box.drawn, undefined);
  assert.equal(BOXES[0], box);
});

test("it asks for my pending decisions, in one read", async () => {
  /** @type {string[]} */ const asked = [];
  await box.load({ fetchJSON: async (/** @type {string} */ u) => { asked.push(u); return { items: [], total: 0 }; } });
  assert.deepEqual(asked, [LOAD_URL]);
  const q = new URL(LOAD_URL, "https://example.com").searchParams;
  assert.deepEqual([q.get("type"), q.get("status"), q.get("assignee")], ["decision", "pending", "me"]);
});
