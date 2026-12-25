import { test } from "node:test";
import assert from "node:assert/strict";
import box, { chart, decisionNumbers, agentRows } from "./flow.js";

const stats = (current, previous) => ({ as_of: "2026-01-14", window_days: 7, tasks_done_per_day: { current, previous } });

test("fourteen days, oldest first, today last, the current window marked", () => {
  const c = chart(stats([0, 1, 0, 0, 4, 0, 2], [0, 0, 0, 3, 0, 0, 0]));
  assert.equal(c.bars.length, 14);
  assert.match(c.bars[0].label, /Thu.* 1 Jan/);
  assert.match(c.bars[13].label, /Wed.* 14 Jan/);
  assert.deepEqual(c.bars.map((b) => b.now).lastIndexOf(false), 6);
  assert.equal(c.peak, 11);
  assert.ok(c.bars[11].h > c.bars[3].h && c.bars[3].h > c.bars[13].h);
  assert.equal(c.bars[0].h, 0, "a day with none has no bar");
  assert.ok(c.bars.every((b) => b.y >= 0 && b.x >= 0 && b.x + b.w <= 336));
});

test("the text equivalent says every day's number", () => {
  const c = chart(stats([0, 1, 0, 0, 4, 0, 2], [0, 0, 0, 3, 0, 0, 0]));
  assert.match(c.text, /Last 7 days: .*12 Jan 4.*14 Jan 2\. The 7 before: .*4 Jan 3/);
});

test("nothing done draws no bar and names no peak", () => {
  const c = chart(stats(Array(7).fill(0), Array(7).fill(0)));
  assert.equal(c.peak, -1);
  assert.ok(c.bars.every((b) => b.h === 0 && Number.isFinite(b.y)));
});

test("decision numbers: absent is not zero, and no wait is not a wait of zero", () => {
  assert.equal(decisionNumbers({ agents: [] }), null);
  assert.deepEqual(decisionNumbers({ decisions: { answered: { current: 0, previous: 0 }, median_wait_seconds: { current: null, previous: null } } }),
    { current: 0, previous: 0, wait: null, waitBefore: null });
  assert.deepEqual(decisionNumbers({ decisions: { answered: { current: 2, previous: 1 }, median_wait_seconds: { current: 7200, previous: 400000 } } }),
    { current: 2, previous: 1, wait: "2 h", waitBefore: "4 days" });
});

test("an agent that never wrote says so", () => {
  const rows = agentRows([{ agent: "bot-a", writes: 3, last_write_at: "2026-01-14T10:00:00+00:00" }, { agent: "bot-b", writes: 0, last_write_at: null }], Date.parse("2026-01-14T12:00:00Z"));
  assert.deepEqual(rows.map((r) => [r.agent, r.writes, r.last]), [["bot-a", 3, "2 h ago"], ["bot-b", 0, "never"]]);
});

test("a 403 is an answer, any other failure is a failure", async () => {
  const fail = (status) => ({ fetchJSON: async () => { throw Object.assign(new Error("x"), { status }); } });
  assert.deepEqual(await box.load(fail(403)), { noPerson: true });
  await assert.rejects(box.load(fail(500)));
});
