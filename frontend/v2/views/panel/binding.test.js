import { test } from "node:test";
import assert from "node:assert/strict";
import { changeBinding } from "./binding.js";

/** A fake PATCH that records each write and fails the writes named in `failOn` (1-based). */
function recorder(failOn = []) {
  const calls = [];
  const patch = async (fields) => {
    calls.push(fields);
    if (failOn.includes(calls.length)) throw new Error(`write ${calls.length} refused`);
    return {};
  };
  return { calls, patch };
}

test("a first binding is one write", async () => {
  const r = recorder();
  await changeBinding(r.patch, null, "node-a");
  assert.deepEqual(r.calls, [{ binding: "node-a" }]);
});

test("removing a binding is one write", async () => {
  const r = recorder();
  await changeBinding(r.patch, "node-a", null);
  assert.deepEqual(r.calls, [{ binding: null }]);
});

test("choosing the binding it already has writes nothing", async () => {
  const r = recorder();
  await changeBinding(r.patch, "node-a", "node-a");
  assert.deepEqual(r.calls, []);
});

test("changing A to B is one write that says it replaces", async () => {
  const r = recorder();
  await changeBinding(r.patch, "node-a", "node-b");
  assert.deepEqual(r.calls, [{ binding: "node-b", replace_binding: true }]);
});

test("a refused change writes nothing else and surfaces the error", async () => {
  const r = recorder([1]);
  await assert.rejects(changeBinding(r.patch, "node-a", "node-b"), /write 1 refused/);
  assert.equal(r.calls.length, 1);
});
