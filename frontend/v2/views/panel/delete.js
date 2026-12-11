// @ts-check
// views/panel/delete.js — the panel's "Delete…" confirmation dialog.
//
// What it decides (the children rule, the URL, the error text) is in
// delete-model.js, tested without a browser. This file only draws it.
// The modal chrome is the Settings overlay's (.settings-overlay, -sheet,
// -head, -close, -body in styles/overlays.css), as the crunch-week dialog
// reuses it; only what that chrome lacks lives in styles/panel.css (.pdel-*).
//
// On open it reads `/api/node/{id}/structure` (the node's children, which the
// bounded graph index may not all hold); until that answers, no delete is
// offered, and if it fails, none is.
//
// The server is the gate: `DELETE /api/node/{id}?cascade=1` goes through
// auth.guard_write (CSRF via core/api.js sendJSON), the visibility guard and
// project RBAC, and is audit-logged. A refusal is shown in the dialog in the
// server's own words, and nothing else changes.

import { fetchJSON, sendJSON } from "../../core/api.js";
import { el, button, iconSvg } from "../../ui/dom.js";
import { toast } from "../../ui/toast.js";
import { deletePlan, deleteUrl, structureUrl, linksText, allowText, refuseText, deleteErrorText } from "./delete-model.js";

/**
 * Open the dialog for `id`.
 * @param {import("../../core/store.js").Store} store
 * @param {import("../../core/graph-model.js").Index} ix
 * @param {string} id
 */
export function openDeleteDialog(store, ix, id) {
  const before = /** @type {HTMLElement|null} */ (document.activeElement);
  const overlay = el("div", "settings-overlay pdel");
  overlay.setAttribute("role", "alertdialog");
  overlay.setAttribute("aria-modal", "true");
  const titleId = "pdelTitle";
  overlay.setAttribute("aria-labelledby", titleId);
  const sheet = el("div", "settings-sheet pdel-sheet");
  const head = el("div", "settings-head");
  const h = el("h2", null, "Delete this node?");
  h.id = titleId;
  let busy = false;
  const close = () => { if (busy) return; overlay.remove(); if (before && before.isConnected && before.focus) before.focus(); };
  const x = button("×", close, "settings-close"); x.setAttribute("aria-label", "Cancel");
  head.append(h, x);

  const body = el("div", "settings-body pdel-body");
  const who = el("div", "pdel-node");
  const ty = el("div", "ptype");
  const nm = el("div", "pdel-name");
  who.append(ty, nm, el("div", "pid", id));
  const rest = el("div", "pdel-rest");
  body.append(who, rest);

  /** @param {import("./delete-model.js").DeletePlan} plan */
  function head0(plan) {
    ty.replaceChildren(iconSvg(plan.type, "ti"), plan.type);
    nm.textContent = plan.name;
  }

  /** The dialog once the children are known. @param {import("./delete-model.js").Structure|null} st */
  function draw(st) {
    const plan = deletePlan(ix, id, st);
    head0(plan);
    rest.replaceChildren();
    const btns = el("div", "pdel-btns");
    if (plan.refuse) {
      h.textContent = "This node cannot be deleted yet";
      rest.append(el("p", "pdel-text", refuseText(plan)));
      const ul = el("ul", "pdel-kids");
      for (const c of plan.children) {
        const li = el("li");
        const go = button(c.name, () => { overlay.remove(); store.set({ selected: c.id }); }, "linkbtn");
        go.title = "Open " + c.id;
        li.append(el("span", "pdel-ktype", c.type), go);
        ul.append(li);
      }
      if (plan.moreChildren) ul.append(el("li", "pdel-more", `and ${plan.moreChildren} more`));
      rest.append(ul);
      btns.append(button("Close", close, "btn"));
      rest.append(btns);
    } else {
      rest.append(el("p", "pdel-text", allowText(plan)));
      const err = el("p", "pdel-err"); err.setAttribute("role", "alert");
      const cancel = button("Cancel", close, "btn");
      const go = button("Delete", () => {
        err.textContent = "";
        busy = true; go.disabled = cancel.disabled = x.disabled = true;
        sendJSON("DELETE", deleteUrl(id), {}).then((r) => {
          busy = false;
          close();
          const n = r && typeof r.edges_deleted === "number" ? r.edges_deleted : plan.linkCount;
          toast(`Deleted ${plan.name}` + (n ? ` and ${linksText(n)}.` : "."));
          // Clear what points at the node first, so no pane reloads a node that
          // is gone; then ask app.js to refetch the graph, as every write does.
          const s = store.get();
          /** @type {Record<string, unknown>} */ const patch = {};
          if (s.selected === id) patch.selected = null;
          if (s.focus === id) patch.focus = null;
          if (s.scope === id) patch.scope = null;
          store.set(patch);
          store.set({ stale: Date.now() });
        }, (e) => {
          busy = false;
          go.disabled = cancel.disabled = x.disabled = false;
          err.textContent = deleteErrorText(e && e.status, e && e.message);
          cancel.focus();
        });
      }, "btn pdel-go");
      btns.append(cancel, go);
      rest.append(err, btns);
    }
    // Focus the safe choice, never the destructive one.
    /** @type {HTMLButtonElement|null} */ (btns.querySelector(".btn"))?.focus();
  }

  // At once, from the index: the name, and a note that the children are being checked.
  head0(deletePlan(ix, id));
  rest.append(el("p", "pdel-text", "Checking what this node contains…"));
  const wait = el("div", "pdel-btns"); wait.append(button("Cancel", close, "btn")); rest.append(wait);
  fetchJSON(structureUrl(id)).then((st) => { if (overlay.isConnected) draw(st); }, (e) => {
    if (!overlay.isConnected) return;
    rest.replaceChildren(el("p", "pdel-err", "Could not check what this node contains, so it cannot be deleted from here. (" + ((e && e.message) || "no answer") + ")"));
    const b = el("div", "pdel-btns"); b.append(button("Close", close, "btn")); rest.append(b);
  });

  sheet.append(head, body);
  overlay.append(sheet);
  overlay.addEventListener("keydown", (e) => { if (e.key === "Escape") { e.stopPropagation(); close(); } });
  overlay.addEventListener("click", (e) => { if (e.target === overlay) close(); });
  document.body.append(overlay);
  /** @type {HTMLButtonElement|null} */ (wait.querySelector(".btn"))?.focus();
}
