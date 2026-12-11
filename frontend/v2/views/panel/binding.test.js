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

test("changing A to B removes A, then sets B, in that order", async () => {
  const r = recorder();
  await changeBinding(r.patch, "node-a", "node-b");
  assert.deepEqual(r.calls, [{ binding: null }, { binding: "node-b" }]);
});

test("if setting B fails, A is written back and the error is surfaced", async () => {
  const r = recorder([2]);
  await assert.rejects(changeBinding(r.patch, "node-a", "node-b"), (e) => {
    assert.match(e.message, /write 2 refused/);
    assert.match(e.message, /still works on node-a/);
    assert.equal(e.unbound, undefined);
    return true;
  });
  assert.deepEqual(r.calls, [{ binding: null }, { binding: "node-b" }, { binding: "node-a" }]);
});

test("if the rollback fails too, the error says the item is unbound", async () => {
  const r = recorder([2, 3]);
  await assert.rejects(changeBinding(r.patch, "node-a", "node-b"), (e) => {
    assert.match(e.message, /write 2 refused/);
    assert.match(e.message, /write 3 refused/);
    assert.match(e.message, /now unbound/);
    assert.equal(e.unbound, true);
    return true;
  });
  assert.equal(r.calls.length, 3);
});

test("if removing A fails, nothing else is written and the error is surfaced", async () => {
  const r = recorder([1]);
  await assert.rejects(changeBinding(r.patch, "node-a", "node-b"), /write 1 refused/);
  assert.deepEqual(r.calls, [{ binding: null }]);
});
