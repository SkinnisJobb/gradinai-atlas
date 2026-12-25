"""atlas_request_decision, atlas_list_decisions: a question that work waits on, put to a person.

A `decision` is a workitem that one person must answer (docs/oss/guides/concepts.md,
"Decisions"). An agent files one and reads the answer. There is deliberately NO tool that
answers, cancels or reopens one: atlas-api refuses that from every token, and the board is
where a person does it.

Thin over atlas-api like every module here: `POST /api/workitem` owns the rules of a decision,
`POST /api/edge` links the work that waits, `GET /api/workitems` decides order, scope and who
sees what. What is checked locally is what a caller can fix before anything is sent.

EVERYTHING IS WRITTEN AT CREATE. PATCH replaces `attributes` wholesale, so a second write of
the options could lose the rest; this module never PATCHes a decision.

No `from __future__ import annotations` (FastMCP reads the annotations at registration time).
"""

import re
from datetime import datetime, timezone
from typing import Any

from .client import client
from .envelope import AtlasError, envelope
from .tools_work import _body_has_result_section

#: `node.name` is a String(200) column (backend/models_graph.py); a longer question fails there.
QUESTION_MAX_CHARS = 200

#: backend/node_types.py (`DECISION_STATUSES`). Checked here so that a typo is refused rather
#: than read as "there are none".
DECISION_STATUSES = ("pending", "done", "cancelled")

LIST_DEFAULT_LIMIT = 50
#: backend/deps.py (`WORKITEM_LIST_MAX_PAGE_SIZE`), which clamps silently.
LIST_MAX_LIMIT = 200


# --------------------------------------------------------------------------- #
# origin.cwd: relative to the project, never a path that names a person
# --------------------------------------------------------------------------- #

#: The directory whose child is a person's home folder.
_HOME_PARENTS = ("home", "users")
#: Folder names that hold projects, one per child.
_PROJECT_PARENTS = ("projects", "repos", "workspace", "workspaces")


def _names_user(segment: str, user: str) -> bool:
    seg, user = segment.casefold(), user.casefold()
    return seg == user or (len(user) > 2 and user in seg)


def project_relative(cwd: str) -> str | None:
    """`cwd` relative to its project, or None when nothing safe is left of it.

    This service cannot see the caller's disk, so the project root is only known where the
    path itself says so: below `.claude/worktrees/<name>`, below a projects folder in a home
    directory or on a Windows drive, or below `/workspaces`. Otherwise the last segment is
    kept. A segment that carries the home folder's name never is."""
    text = re.sub(r"^file:/*", "/", cwd.strip(), flags=re.I)
    absolute = re.match(r"[/\\~]|[A-Za-z]:", text) is not None
    parts: list[str] = []
    for seg in re.split(r"[/\\]+", text):
        if seg == "..":
            if parts:
                parts.pop()
            else:
                absolute = True     # climbs out of a folder we do not know
        elif seg not in ("", ".", "?"):
            parts.append(seg)
    if not parts:
        return None if absolute or not text else "."

    drive = False
    if absolute and re.match(r"[A-Za-z]:", parts[0]):            # C:/x and C:x
        drive, parts = True, [p for p in (parts[0][2:], *parts[1:]) if p]
    elif absolute and re.fullmatch(r"[A-Za-z]", parts[0]):        # Git Bash: /c/x
        drive, parts = True, parts[1:]
    elif absolute and parts[0] == "mnt" and re.fullmatch(r"[A-Za-z]", "".join(parts[1:2])):  # WSL
        drive, parts = True, parts[2:]

    user, home = None, False
    if parts and parts[0].startswith("~"):
        home, user, parts = True, parts[0][1:] or None, parts[1:]
    else:
        at = next((i for i, p in enumerate(parts) if p.casefold() in _HOME_PARENTS
                   and (absolute or i == 0)), None)
        if at is not None:
            home, user, parts = True, "".join(parts[at + 1:at + 2]) or None, parts[at + 2:]
    if not (absolute or home):
        return "/".join(parts)      # already relative

    low = [p.casefold() for p in parts]
    below = None                    # the segments under the project root, once that is known
    for i in range(len(parts) - 2):
        if low[i:i + 2] == [".claude", "worktrees"]:
            below = parts[i + 3:]
            break
    if below is None:
        i = next((i for i, p in enumerate(low) if p in _PROJECT_PARENTS), None)
        if i is not None and i + 1 < len(parts) and (
                home or (i == 0 and (drive or low[0] == "workspaces"))):
            below = parts[i + 2:]
    if below is not None and not (user and any(_names_user(p, user) for p in below)):
        return "/".join(below) or "."
    if parts and not (user and _names_user(parts[-1], user)):
        return parts[-1]
    return None


# --------------------------------------------------------------------------- #
# atlas_request_decision
# --------------------------------------------------------------------------- #

def _text(field: str, value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise AtlasError("invalid_request", f"{field} must be non-empty text (field: {field})")
    return value.strip()


def _shape(field: str, value: Any, required: tuple, optional: tuple = ()) -> dict:
    """`value` as a dict with the required keys as text and no key that would be stored but
    never shown. A null optional key is left out."""
    if not isinstance(value, dict):
        raise AtlasError("invalid_request", f"{field} must be an object (field: {field})")
    unknown = sorted(set(value) - set(required) - set(optional))
    if unknown:
        raise AtlasError(
            "invalid_request",
            f"{field} has unknown key(s) {', '.join(map(str, unknown))}; it takes "
            f"{', '.join((*required, *optional))} (field: {field})")
    out = {k: _text(f"{field}.{k}", value.get(k)) for k in required}
    out.update({k: _text(f"{field}.{k}", value[k]) for k in optional if value.get(k) is not None})
    return out


def _request_decision_impl(question: str, options: list, recommendation: dict, summary: str,
                           impact: str, parent: str, proposed_node: dict | None,
                           session_id: str | None, cwd: str | None,
                           blocks: list | None) -> dict:
    question = _text("question", question)
    if len(question) > QUESTION_MAX_CHARS:
        raise AtlasError(
            "invalid_request",
            f"question is {len(question)} characters, at most {QUESTION_MAX_CHARS}: ask it in one "
            "sentence and put the background in summary (field: question)")
    parent = _text("parent", parent)

    if not isinstance(options, list) or not options:
        raise AtlasError("invalid_request", "options needs at least one {id, label, detail?} "
                                            "(field: options)")
    chosen = [_shape(f"options[{i}]", o, ("id", "label"), ("detail",)) for i, o in enumerate(options)]
    ids = [o["id"] for o in chosen]
    twice = sorted({i for i in ids if ids.count(i) > 1})
    if twice:
        raise AtlasError("duplicate_option", f"option id(s) used more than once: {', '.join(twice)}; "
                                             "each option needs its own (field: options)")
    advice = _shape("recommendation", recommendation, ("option",), ("reason",))
    if advice["option"] not in ids:
        raise AtlasError(
            "unknown_option",
            f"recommendation names option {advice['option']!r}, which is not among the options: "
            f"{', '.join(ids)} (field: recommendation.option)")

    body = f"## Summary\n\n{_text('summary', summary)}\n\n## Impact\n\n{_text('impact', impact)}\n"
    if _body_has_result_section(body):
        raise AtlasError(
            "result_in_body",
            "summary or impact contains a '## Result'/'## Outcome' heading. The result is the "
            "person's answer; remove the section.")
    waiting = list(dict.fromkeys(_text("blocks", b) for b in blocks or []))

    attributes: dict = {"options": chosen, "recommendation": advice, "triggered_by": "agent"}
    if proposed_node is not None:
        attributes["proposed_node"] = _shape("proposed_node", proposed_node, ("parent", "name", "type"))
    origin = {}
    if session_id and session_id.strip():
        origin["session_id"] = session_id.strip()
    where = project_relative(cwd) if cwd else None
    if where:
        origin["cwd"] = where
    if origin:
        attributes["origin"] = origin

    # No `assignee`: atlas-api gives it to the person linked to the calling account, and
    # refuses with `assignee_required` when there is none.
    created = client.post("/api/workitem", json={
        "type": "decision", "name": question, "body": body, "parent": parent,
        "attributes": attributes})

    # ONE NEW EDGE PER ITEM, never PATCH /api/workitem `depends_on`: that field is the whole
    # list, so a stale read of it would drop a dependency. The decision exists from here on, so
    # nothing below may turn into a failed call: the caller would file the question again.
    did = created["id"]
    linked, not_linked = [], []
    for item in waiting:
        try:
            client.post("/api/edge", json={"src": item, "dst": did, "edge_type": "depends_on"})
            linked.append(item)
        except Exception as e:  # noqa: BLE001
            not_linked.append({"id": item, "error": getattr(e, "error_type", type(e).__name__),
                               "message": str(e)})

    out = {"id": did, "status": created.get("status"), "assignee": created.get("assignee"),
           "origin": origin, "linked": linked, "not_linked": not_linked}
    if created.get("warnings"):
        out["warnings"] = created["warnings"]
    if not_linked:
        out["note"] = (
            f"{did} is filed; do not file it again. Link what is missing with atlas_edge_write("
            f"src=<item>, dst={did!r}, edge_type='depends_on') once the cause is fixed.")
    return out


# --------------------------------------------------------------------------- #
# atlas_list_decisions
# --------------------------------------------------------------------------- #

def _read(statuses: str, within: str | None, page_size: int) -> dict:
    params: dict = {"type": "decision", "status": statuses, "sort": "created",
                    "include_ancestors": 1, "page_size": page_size}
    if within is not None:
        params["within"] = within
    got = client.get("/api/workitems", params=params)
    # An atlas-api that does not know these parameters ignores them, and the answer would be
    # every decision in no order. It names in `filters` the ones it applied.
    applied = got.get("filters") or {}
    if applied.get("sort") != "created" or applied.get("within") != within:
        raise AtlasError("api_too_old", "this atlas-api cannot sort or scope decisions; it is older "
                                        "than atlas-mcp. Upgrade it, or use atlas_search(type=\"decision\").")
    return got


def _pointer(item: dict, now: datetime) -> dict:
    above = item.get("ancestors") or []
    created = item.get("created_at")
    return {
        "id": item["id"], "question": item.get("name"), "status": item.get("status"),
        "concerns": above[-1] if above else None,       # root first, so the last one is the parent
        "created_at": created,
        "age_days": (now - datetime.fromisoformat(created)).days if created else None,
    }


def _list_decisions_impl(status: str | None, within: str | None, limit: int | None) -> dict:
    if status is not None and status not in DECISION_STATUSES:
        raise AtlasError("unknown_status", f"{status!r} is not a decision's status: "
                                           f"{', '.join(DECISION_STATUSES)}, or omit it for all.")
    if within is not None:
        within = _text("within", within)
    limit = max(1, min(LIST_DEFAULT_LIMIT if limit is None else limit, LIST_MAX_LIMIT))

    if status is not None:
        first = _read(status, within, limit)
        items, total = first["items"], first["total"]
    else:
        # Pending first, then the settled ones in what room is left. At least one row is asked
        # for, because `total` comes with it.
        first = _read("pending", within, limit)
        rest = _read("done,cancelled", within, max(1, limit - len(first["items"])))
        items = (first["items"] + rest["items"])[:limit]
        total = first["total"] + rest["total"]

    now = datetime.now(timezone.utc)
    out: dict = {"decisions": [_pointer(i, now) for i in items], "count": len(items),
                 "total": total, "truncated": total > len(items)}
    if out["truncated"]:
        out["note"] = (f"The list was cut: {len(items)} of {total}. Raise limit (at most "
                       f"{LIST_MAX_LIMIT}), or narrow with status= or within=.")
    return out


def register(mcp) -> None:
    """Declare this module's tools on the shared FastMCP instance (see mcp_server.py)."""

    @mcp.tool()
    def atlas_request_decision(
        question: str,
        options: list[dict],
        recommendation: dict,
        summary: str,
        impact: str,
        parent: str,
        proposed_node: dict | None = None,
        session_id: str | None = None,
        cwd: str | None = None,
        blocks: list[str] | None = None,
    ) -> dict:
        return envelope(_request_decision_impl)(
            question, options, recommendation, summary, impact, parent, proposed_node,
            session_id, cwd, blocks)

    @mcp.tool()
    def atlas_list_decisions(status: str | None = None, within: str | None = None,
                             limit: int | None = None) -> dict:
        return envelope(_list_decisions_impl)(status, within, limit)
