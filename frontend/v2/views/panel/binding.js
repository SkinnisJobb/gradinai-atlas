// @ts-check
/**
 * Changing what a workitem works on (TASK-1508). No DOM, so `node --test` covers it.
 *
 * The API holds at most one `works_on` binding per item (ADR 0028) and refuses
 * a second one with 409 `binding_exists` unless the request says
 * `replace_binding`. A change says so: one write, so a refused change leaves the
 * item on the node it was on.
 */

/**
 * @param {(fields: {binding: string|null, replace_binding?: boolean}) => Promise<any>} patch  writes one PATCH /api/workitem/{id}
 * @param {string|null} from  the item's own binding before the change, or null
 * @param {string|null} to    the binding chosen, or null to remove it
 * @returns {Promise<void>}   rejects with the write's own error, which is fit to show
 */
export async function changeBinding(patch, from, to) {
  from = from || null; to = to || null;
  if (from === to) return;
  await patch(from && to ? { binding: to, replace_binding: true } : { binding: to });
}
