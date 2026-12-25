"""`edges` routes, split out of `app.py` (STORY-oss-04); the code is moved, not changed.
Registered on the app by `main.py` via `include_router`.
"""
from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

import auth         # THE GATE (TASK-967) + service tokens (TASK-968)
from models_graph import Edge as GraphEdge, Node as GraphNode, contains_would_loop
from db import session
from deps import (
    _graph_edge_json,
    record_graph_event,
    EDGE_FAMILY_RULES,
    _check_family,
    _refuse_contains_loop,
    _refuse_second_binding,
    EdgeDelete,
    _decision_assignee_refusal,
    _decision_frozen_refusal,
    _visible_node_ids,
    _require_project_role,
    _projects_before,
    _keep_reachable,
)
import rbac
from node_types import DECISION_TYPE

router = APIRouter()


def _decisions_changed_by(s: Session, src: str, dst: str, edge_type: str) -> list[str]:
    """The decisions an edge says something about: the one it starts from, or, for
    `contains`, the one it places. Work that waits for a decision (`depends_on` to it)
    changes that work, not the decision."""
    ends = [src, dst] if edge_type == "contains" else [src]
    return [i for i in ends if s.get(GraphNode, i).type == DECISION_TYPE]


class EdgeWrite(BaseModel):
    src: str
    dst: str
    edge_type: str
    directed: bool = True
    csrf_token: str | None = None


@router.post("/api/edge")
def create_edge(body: EdgeWrite, request: Request) -> JSONResponse:
    from attention import recompute_derived

    refused = auth.guard_write(request, body.csrf_token)
    if refused is not None:
        return refused

    with session() as s:
        src = s.get(GraphNode, body.src)
        dst = s.get(GraphNode, body.dst)
        # An endpoint the caller cannot see is reported as MISSING, not as
        # forbidden: otherwise POSTing an edge is a working existence oracle
        # for any id someone cares to guess.
        visible_ids = _visible_node_ids(s)
        if visible_ids is not None:
            if body.src not in visible_ids:
                src = None
            if body.dst not in visible_ids:
                dst = None
        missing = [nid for nid, n in ((body.src, src), (body.dst, dst)) if n is None]
        if missing:
            return JSONResponse(
                {"error": "unknown_node", "detail": f"unknown node id(s): {missing}"},
                status_code=404,
            )

        # ADR 0041 (RBAC on only): an edge is a change to both of its ends.
        refused = _require_project_role(s, [body.src, body.dst], rbac.EDITOR)
        if refused is not None:
            return refused

        decisions = _decisions_changed_by(s, body.src, body.dst, body.edge_type)
        refused = _decision_frozen_refusal(s, *decisions)
        if refused is not None:
            return refused

        fam_err = _check_family(s, body.edge_type, EDGE_FAMILY_RULES.get(body.edge_type), src, dst)
        if fam_err is not None:
            return fam_err

        # ADR 0028 §1 (TASK-1048): AT MOST ONE works_on binding, enforced here
        # too — not only in the higher-level /api/workitem routes — so this
        # generic construction-kit route cannot be used to build a shape the
        # ingest already refuses.
        if body.edge_type == "works_on":
            refuse = _refuse_second_binding(s, body.src)
            if refuse is not None:
                return refuse

        if body.edge_type == "contains":
            refuse = _refuse_contains_loop(s, body.src, body.dst)
            if refuse is not None:
                return refuse

        e = GraphEdge(src=body.src, dst=body.dst, edge_type=body.edge_type,
                      directed=body.directed, origin="atlas")
        s.add(e)
        s.flush()
        for did in decisions:
            # The same check PATCH /api/workitem makes when it moves or binds one.
            refused = _decision_assignee_refusal(s, s.get(GraphNode, did).assignee_user_id, [did])
            if refused is not None:
                s.rollback()
                return refused

        # TASK-1045 — after the flush, so `e.id` is the real autoincrement
        # value rather than None. Both endpoints are recorded as the governing
        # nodes: an edge into a private node is a statement about that node.
        record_graph_event(s, "edge.create", entity_type="edge", entity_id=e.id,
                           node_id=e.src, related_node_id=e.dst,
                           detail={"src": e.src, "dst": e.dst, "edge_type": e.edge_type})

        recompute_derived(s)
        s.refresh(e)
        return JSONResponse(_graph_edge_json(e), status_code=201)


def _owner_breaks_loop(s: Session, e: GraphEdge) -> bool:
    """Whether a signed-in instance owner may delete this edge WITHOUT seeing its ends: it is a
    `contains` edge that is itself part of a loop.

    The visibility rule fails closed on a loop, so with RBAC on and no implicit project role
    nobody sees those nodes, and nobody could remove the edge that hides them. Everything else
    an owner cannot see stays a 404, and so does this for everyone who is not an owner. The
    response is the id the caller sent, so no node is named.
    """
    principal = auth.current_principal.get()
    if principal is None or principal.is_service or not principal.is_owner:
        return False
    # The edge is there, so "would it close a loop" asks whether it is part of one.
    return e.edge_type == "contains" and contains_would_loop(s, e.src, e.dst)


@router.delete("/api/edge/{edge_id}")
def delete_edge(edge_id: int, request: Request, body: EdgeDelete = EdgeDelete()) -> JSONResponse:
    from attention import recompute_derived

    refused = auth.guard_write(request, body.csrf_token)
    if refused is not None:
        return refused

    with session() as s:
        e = s.get(GraphEdge, edge_id)
        # An edge id is a small integer, so this route is the cheapest thing to
        # enumerate in the whole API. An edge with an endpoint the caller
        # cannot see is reported exactly as a nonexistent one — otherwise
        # counting upwards from 1 maps the shape of every hidden subtree.
        breaks_loop = False
        if e is not None:
            _vis = _visible_node_ids(s)
            if _vis is not None and (e.src not in _vis or e.dst not in _vis):
                breaks_loop = _owner_breaks_loop(s, e)
                if not breaks_loop:
                    e = None
        if e is None:
            return JSONResponse({"error": f"unknown edge {edge_id}"}, status_code=404)
        # ADR 0041 §2 (RBAC on only): maintainer on BOTH ends' projects, so a
        # cross-project edge needs it in each. An edge of a loop has no project
        # to hold a role on.
        if not breaks_loop:
            refused = (_require_project_role(s, [e.src, e.dst], rbac.MAINTAINER)
                       or _decision_frozen_refusal(
                           s, *_decisions_changed_by(s, e.src, e.dst, e.edge_type)))
            if refused is not None:
                return refused
        # TASK-1045 — BEFORE the delete: an edge id is meaningless afterwards,
        # so `src`/`dst`/`edge_type` are copied into `detail` while they can
        # still be read. This is the one action where `entity_id` alone tells a
        # future reader nothing at all.
        record_graph_event(s, "edge.delete", entity_type="edge", entity_id=e.id,
                           node_id=e.src, related_node_id=e.dst,
                           detail={"src": e.src, "dst": e.dst, "edge_type": e.edge_type})
        projects_before = _projects_before(s)
        s.delete(e)
        s.flush()
        refused = _keep_reachable(s, projects_before, request)
        if refused is not None:
            return refused

        recompute_derived(s)
        return JSONResponse({"deleted": edge_id})
