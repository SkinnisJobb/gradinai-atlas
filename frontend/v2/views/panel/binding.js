// @ts-check
/**
 * Changing what a workitem works on (TASK-1508). No DOM, so `node --test` covers it.
 *
 * The API holds at most one `works_on` binding per item (ADR 0028) and refuses
 * a second one with 409 `binding_exists` instead of replacing it. The owner
 * chose to keep that refusal, so the board changes a binding in two writes:
 * remove the old one, then set the new one. If the second write fails, the old
 * binding is written back, so a failed change never leaves the item unbound.
 * If that rollback fails too, the error says the item is now unbound.
 */

/**
 * @param {(fields: {binding: string|null}) => Promise<any>} patch  writes one PATCH /api/workitem/{id}
 * @param {string|null} from  the item's own binding before the change, or null
 * @param {string|null} to    the binding chosen, or null to remove it
 * @returns {Promise<void>}   rejects with an Error whose message is fit to show;
 *   `unbound: true` on it when the rollback failed and the item has no binding
 */
export async function changeBinding(patch, from, to) {
  from = from || null; to = to || null;
  if (from === to) return;
  // First binding, or removal: one write, as before.
  if (!from || !to) { await patch({ binding: to }); return; }
  await patch({ binding: null });
  try {
    await patch({ binding: to });
  } catch (e) {
    const why = errText(e);
    try {
      await patch({ binding: from });
    } catch (e2) {
      const err = new Error(`Could not change what this works on (${why}), and putting ${from} back failed too (${errText(e2)}): the item is now unbound.`);
      /** @type {any} */ (err).unbound = true;  // the caller shows the control as unbound
      throw err;
    }
    throw new Error(`Could not change what this works on (${why}); it still works on ${from}.`);
  }
}

/** @param {any} e */
function errText(e) {
  return (e && e.message) || String(e || "unknown error");
}
