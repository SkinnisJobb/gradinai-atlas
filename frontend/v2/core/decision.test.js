// @ts-check
import test from "node:test";
import assert from "node:assert/strict";
import { decisionOptions, answerFields, DECISION_STATUS_CHOICES } from "./decision.js";

test("a decision offers its three statuses and no others", () => {
  assert.deepEqual(DECISION_STATUS_CHOICES.map((c) => c.value), ["pending", "done", "cancelled"]);
});

test("the options keep their order and the recommended one carries its reason", () => {
  const got = decisionOptions({
    options: [{ id: "a", label: "30 days" }, { id: "b", label: "90 days", detail: "Costs more." }],
    recommendation: { option: "b", reason: "Audits look back a quarter." },
  });
  assert.deepEqual(got, [
    { id: "a", label: "30 days", detail: "", recommended: false, reason: "" },
    { id: "b", label: "90 days", detail: "Costs more.", recommended: true, reason: "Audits look back a quarter." },
  ]);
});

test("no attributes, no options, or an unknown recommendation is not an error", () => {
  assert.deepEqual(decisionOptions(null), []);
  assert.deepEqual(decisionOptions({}), []);
  assert.equal(decisionOptions({ options: [{ id: "a", label: "A" }], recommendation: { option: "z" } })[0].recommended, false);
});

test("an answer is the text and done in one write, for the question as it was read", () => {
  assert.deepEqual(answerFields("  90 days \n", "r1"), { result: "90 days", status: "done", question_revision: "r1" });
  assert.deepEqual(answerFields("90 days"), { result: "90 days", status: "done" });
  assert.equal(answerFields("  \n"), null);
});
