// @ts-check
// core/decision.js — what the panel needs to let a person answer a `decision`: the statuses it
// may hold, the options it was filed with, and the write that answers it. No DOM.

export const DECISION_TYPE = "decision";

/** The three statuses the API accepts on a decision (`DECISION_STATUSES`). */
export const DECISION_STATUS_CHOICES = Object.freeze([
  { value: "pending", label: "pending" }, { value: "done", label: "done" }, { value: "cancelled", label: "cancelled" },
]);

/**
 * The options in the order they were filed, the recommended one marked.
 * @param {any} attributes
 * @returns {{id: string, label: string, detail: string, recommended: boolean, reason: string}[]}
 */
export function decisionOptions(attributes) {
  const list = attributes && Array.isArray(attributes.options) ? attributes.options : [];
  const rec = (attributes && attributes.recommendation) || {};
  return list.filter((/** @type {any} */ o) => o && o.label).map((/** @type {any} */ o) => {
    const recommended = !!rec.option && rec.option === o.id;
    return { id: String(o.id), label: String(o.label), detail: o.detail || "", recommended, reason: recommended ? rec.reason || "" : "" };
  });
}

/**
 * The PATCH that answers a decision: the text and `done` in one write, naming the question as
 * it was read. Null when there is no text to save.
 * @param {string} text @param {string} [revision]
 * @returns {Record<string, unknown>|null}
 */
export function answerFields(text, revision) {
  const result = text.trim();
  if (!result) return null;
  return revision ? { result, status: "done", question_revision: revision } : { result, status: "done" };
}
