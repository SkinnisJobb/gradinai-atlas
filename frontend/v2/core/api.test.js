import { test } from "node:test";
import assert from "node:assert/strict";
import { safeLocalPath, authDestination, setStatus, fetchJSON } from "./api.js";

test("a redirect target from a response body is used only if it is a local path", () => {
  assert.equal(safeLocalPath("/auth/password/change", "/x"), "/auth/password/change");
  for (const bad of ["https://evil.example/", "//evil.example/", "/\\evil.example", "javascript:alert(1)", 42, null]) {
    assert.equal(safeLocalPath(bad, "/fallback"), "/fallback", String(bad));
  }
});

test("an expired session goes to login and comes back to this page", () => {
  assert.equal(authDestination(null, "/board/v2?node=a b"), "/auth/login?next=%2Fboard%2Fv2%3Fnode%3Da%20b");
});

test("a forced password change goes to the change form, never off-site", () => {
  assert.equal(authDestination({ error: "password_change_required" }, "/board/v2"), "/auth/password/change");
  assert.equal(authDestination({ change_password: "/auth/password/change?x=1" }, "/"), "/auth/password/change?x=1");
  assert.equal(authDestination({ change_password: "https://evil.example" }, "/"), "/auth/password/change");
});

test("an answer to a decision names the question that was read, and a refusal keeps its code", async (t) => {
  /** @type {any[]} */
  const sent = [];
  let reply = { ok: true, status: 200, json: async () => ({}) };
  t.mock.method(globalThis, "fetch", async (/** @type {any} */ url, /** @type {any} */ init) => { sent.push([url, JSON.parse(init.body)]); return reply; });
  await setStatus("TASK-1", "done", "abc");
  await setStatus("TASK-2", "done");
  assert.equal(sent[0][0], "/api/node/TASK-1/status");
  assert.equal(sent[0][1].question_revision, "abc");
  assert.ok(!("question_revision" in sent[1][1]), "other items send no revision");
  reply = /** @type {any} */ ({ ok: false, status: 409, json: async () => ({ error: "question_changed", detail: "read it again" }) });
  await assert.rejects(setStatus("TASK-1", "done", "old"), { code: "question_changed", status: 409, message: "read it again" });
});

test("a caller that expects a 403 gets it as an error, and nobody is sent to log in", async (t) => {
  t.mock.method(globalThis, "fetch", async () => ({ ok: false, status: 403, json: async () => ({ error: "forbidden", detail: "linked to none" }) }));
  await assert.rejects(fetchJSON("/api/me/stats", { on403: "throw" }), { status: 403, message: "linked to none" });
});
