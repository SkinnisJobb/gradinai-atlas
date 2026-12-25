import { test } from "node:test";
import assert from "node:assert/strict";
import { buildIndex } from "../../core/graph-model.js";
import box, { pairs } from "./waiting-on-decision.js";

const VOCAB = { workitem_types: ["epic", "story", "task", "decision"], workitem_ladder: ["epic", "story", "task"] };
const alex = { username: "alex" }, sam = { username: "sam" };
const node = (id, type, status, assignee, extra = {}) => ({ id, type, status, name: `${id} name`, assignee, ...extra });
const dep = (src, dst) => ({ src, dst, edge_type: "depends_on" });
const graph = (vocab = VOCAB) => buildIndex({
  nodes: [
    node("TASK-1", "task", "pending", alex), node("TASK-2", "task", "in_progress", alex), node("TASK-3", "task", "pending", sam),
    node("TASK-4", "task", "done", alex), node("TASK-5", "task", "pending", alex),
    node("TASK-20", "decision", "pending", alex), node("TASK-21", "decision", "pending", alex), node("TASK-22", "decision", "done", alex),
  ],
  edges: [dep("TASK-1", "TASK-21"), dep("TASK-1", "TASK-20"), dep("TASK-2", "TASK-20"), dep("TASK-3", "TASK-20"), dep("TASK-4", "TASK-20"), dep("TASK-5", "TASK-22")],
}, vocab);

test("one row per pair of my open work and a pending decision, in My tasks' order", () => {
  const rows = pairs({ ix: graph(), me: "alex" });
  assert.deepEqual(rows.map((p) => [p.task.id, p.decision.id]), [["TASK-2", "TASK-20"], ["TASK-1", "TASK-20"], ["TASK-1", "TASK-21"]]);
  assert.deepEqual(rows[0].decision, { id: "TASK-20", name: "TASK-20 name" });
});

test("none, nobody signed in, or a server without decisions: nothing is drawn and nothing fails", async () => {
  const old = graph({ workitem_types: ["epic", "story", "task"], workitem_ladder: ["epic", "story", "task"] });
  for (const g of [{ ix: buildIndex({ nodes: [], edges: [] }, VOCAB), me: "alex" }, { ix: graph(), me: null }, { ix: old, me: "alex" }]) {
    const rows = await box.load({ graph: async () => g });
    assert.equal(box.drawn(rows), false);
  }
});

test("it uses the graph already loaded and makes no request of its own", async () => {
  const rows = await box.load({ graph: async () => ({ ix: graph(), me: "alex" }), fetchJSON: () => { throw new Error("no request"); } });
  assert.equal(box.count(rows), 3);
  assert.equal(box.drawn(rows), true);
});
