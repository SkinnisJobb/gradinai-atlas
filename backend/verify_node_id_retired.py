"""
A deleted node's id is not used again, and nobody's access to the node stays behind.

What is kept under a node's id after a delete (`graph_event`, `adr_record`,
`acceptance_proposal`) is the record of THAT node, so a new node never takes the id.

  A. DELETE takes the node's grants and project role bindings with it, each audited in
     `auth_event`; another node's rows are untouched. With RBAC off as well as on. Events,
     decision records and proposals stay, and so does the visibility mark: the events of the
     only private node are not readable by a member once it is deleted.
  B. POST /api/node and POST /api/workitem refuse a deleted node's id with a 409 and create
     nothing. An instance owner is told the node was deleted; an id never used is still 201.
  C. A caller who may not know which it is gets one answer, the same for a node hidden from
     them and for a deleted one. A node they can see is still "already exists".
  D. The minters skip a deleted node's id, for `TASK-` and for a project's own key.
  E. With `ATLAS_RBAC=projects`: a member who held a role on the old node holds none
     afterwards, and nobody can take the id, the previous owner included.

    python verify_node_id_retired.py
"""
from __future__ import annotations

import base64
import dataclasses
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testdb  # noqa: E402

DB = testdb.start()
os.environ["ATLAS_DB_URL"] = DB.url
os.environ["ATLAS_RESEED"] = "1"
os.environ.setdefault(
    "ATLAS_FRONTEND_DIR",
    os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "frontend"),
)
os.environ.setdefault("ATLAS_PASSWORD_PEPPER", base64.b64encode(os.urandom(32)).decode())
os.environ.setdefault("ATLAS_TOKEN_PEPPER", base64.b64encode(os.urandom(32)).decode())
os.environ.setdefault("ATLAS_BREACH_CHECK", "bundled")
os.environ.setdefault("ATLAS_LOGIN_ORIGINS", "https://testserver")
for _k in ("ATLAS_RBAC", "ATLAS_DEFAULT_PROJECT_VISIBILITY", "ATLAS_SHARED_PROJECT_ROLE",
           "ATLAS_INSTANCE_ADMIN_IMPLICIT_PROJECT_OWNER"):
    os.environ.pop(_k, None)  # sections A-D are about the default; E switches RBAC on itself

from sqlalchemy import func, select  # noqa: E402

import app  # noqa: E402
import models_graph  # noqa: E402
import rbac  # noqa: E402
from models_adr import AdrRecord  # noqa: E402
from models_auth import AuthEvent, NodeGrant, NodeVisibility, ProjectRoleBinding  # noqa: E402
from models_graph import AcceptanceProposal, GraphEvent, Node  # noqa: E402
from rbac_testkit import (  # noqa: E402
    bind, check, client, finish, group, mint, mk_node, mk_user, sign_in,
)

OWNER, ANN, BEN, BOT = "u-ir-owner", "u-ir-ann", "u-ir-ben", "u-ir-bot"


def add(*nodes, private=(), grants=()) -> None:
    with app.session() as s:
        for nid, ntype in nodes:
            mk_node(s, nid, ntype)
        for nid in private:
            s.add(NodeVisibility(node_id=nid, visibility="private"))
        for nid, uid in grants:
            s.add(NodeGrant(node_id=nid, user_id=uid))
        s.commit()


def access_rows(nid: str) -> tuple[int, int, int]:
    with app.session() as s:
        return tuple(s.scalar(select(func.count()).select_from(m).where(col == nid)) for m, col in (
            (NodeVisibility, NodeVisibility.node_id), (NodeGrant, NodeGrant.node_id),
            (ProjectRoleBinding, ProjectRoleBinding.project_id)))


def exists(nid: str) -> bool:
    with app.session() as s:
        return s.get(Node, nid) is not None


def remove(c, csrf: str, nid: str) -> None:
    r = c.request("DELETE", f"/api/node/{nid}?cascade=1", json={"csrf_token": csrf})
    check(f"DELETE {nid}: 200", r.status_code == 200, f"{r.status_code} {r.text[:160]}")


def post_node(c, csrf: str, nid: str):
    return c.post("/api/node", json={"id": nid, "type": "project", "name": "New", "csrf_token": csrf})


def post_epic(c, csrf: str, nid: str):
    return c.post("/api/workitem", json={"id": nid, "type": "epic", "name": "New", "csrf_token": csrf})


def answer(r, nid: str) -> tuple:
    """A response with the asked-for id taken out, so two ids can be compared."""
    return r.status_code, r.text.replace(nid, "ID")


def section_a(owner, oc) -> None:
    print("\n-- A. a delete takes the node's access rows, and keeps its history --")
    add(("ir-a", "project"), ("ir-keep", "project"), private=("ir-a",),
        grants=(("ir-a", ANN), ("ir-keep", ANN)))
    group("g-ir", "ir-group", [BEN])
    for nid in ("ir-a", "ir-keep"):
        bind(nid, "user", ANN, "editor")
        bind(nid, "group", "g-ir", "viewer")
    r = owner.put("/api/adrs/new", json={"project": "ir-a", "title": "Kept", "content": "# Kept\n\nText.",
                                         "prefix": "IR",
                                         "csrf_token": oc})
    check("a decision record on the node", r.status_code in (200, 201), f"{r.status_code} {r.text[:160]}")
    with app.session() as s:
        s.add(AcceptanceProposal(node_id="ir-a", proposed=["x"], base=[]))
        s.commit()
    check("before: one mark, one grant, two bindings", access_rows("ir-a") == (1, 1, 2), str(access_rows("ir-a")))
    remove(owner, oc, "ir-a")
    check("after: the mark alone", access_rows("ir-a") == (1, 0, 0), str(access_rows("ir-a")))
    check("...and another node's are untouched", access_rows("ir-keep") == (0, 1, 2), str(access_rows("ir-keep")))
    with app.session() as s:
        got = {(e.event, e.user_id, e.actor) for e in s.scalars(
            select(AuthEvent).where(AuthEvent.detail.like("%ir-a %"),
                                    AuthEvent.detail.like("%(node deleted)")))}
        check("each removal is audited, naming the account it was about and who did it",
              got == {("node_grant_removed", ANN, "ir-owner"),
                      ("project_role_unbound", ANN, "ir-owner"), ("project_role_unbound", None, "ir-owner")},
              str(got))
        n_events = s.scalar(select(func.count()).select_from(GraphEvent).where(GraphEvent.node_id == "ir-a"))
        n_adr = s.scalar(select(func.count()).select_from(AdrRecord).where(AdrRecord.project_node_id == "ir-a"))
        n_prop = s.scalar(select(func.count()).select_from(AcceptanceProposal).where(
            AcceptanceProposal.node_id == "ir-a"))
    check("events, the decision record and the proposal stay", n_events >= 1 and n_adr == 1 and n_prop == 1,
          f"{n_events} {n_adr} {n_prop}")
    for who in ("ir-ann", "ir-ben"):
        r = sign_in(who)[0].get("/api/events?entity_id=ir-a")
        check(f"{who} reads no event about the deleted private node", r.json().get("total") == 0, r.text[:160])


def section_b(owner, oc) -> None:
    print("\n-- B. the create routes refuse a deleted node's id --")
    for name, post in (("POST /api/node", post_node), ("POST /api/workitem", post_epic)):
        r = post(owner, oc, "ir-a")
        body = r.json()
        check(f"{name}: 409 node_id_retired, naming the field and the id",
              r.status_code == 409 and body.get("error") == "node_id_retired" and body.get("field") == "id"
              and "ir-a" in body.get("detail", "") and "deleted" in body.get("detail", ""),
              f"{r.status_code} {r.text[:200]}")
        check("...and no node was created", not exists("ir-a"))
        fresh = "ir-fresh-" + ("n" if post is post_node else "w")
        r = post(owner, oc, fresh)
        check("...an id never used is still 201", r.status_code == 201, f"{r.status_code} {r.text[:160]}")
        remove(owner, oc, fresh)
        r = post(owner, oc, fresh)
        check("...and 409 once that node is deleted through the API", r.status_code == 409, str(r.status_code))
        r = post(owner, oc, "ir-keep")
        check("...a node that exists is still 409 node_exists, already exists",
              r.status_code == 409 and r.json() == {"error": "node_exists",
                                                    "detail": "node 'ir-keep' already exists"}, r.text[:200])


def section_c() -> None:
    print("\n-- C. one answer for a node the caller cannot see and one that is gone --")
    add(("ir-hidden", "project"), ("ir-open", "project"), private=("ir-hidden",))
    ben, bc = sign_in("ir-ben")
    agent = client(mint(BOT, ["read", "write"], "ir-ben-agent"))
    check("the node is hidden from the member", ben.get("/api/node/ir-hidden").status_code == 404)
    for who, c, csrf in (("a member", ben, bc), ("the member's agent", agent, "")):
        for name, post in (("POST /api/node", post_node), ("POST /api/workitem", post_epic)):
            hidden, gone = post(c, csrf, "ir-hidden"), post(c, csrf, "ir-a")
            check(f"{who}, {name}: 409, the same for both",
                  hidden.status_code == 409 and answer(hidden, "ir-hidden") == answer(gone, "ir-a"),
                  f"{hidden.text[:160]} / {gone.text[:160]}")
            check("...and it says to choose another id", "choose another id" in gone.text, gone.text[:160])
            r = post(c, csrf, "ir-open")
            check("...a node they can see: already exists",
                  r.status_code == 409 and "already exists" in r.text, r.text[:160])


def section_d(owner, oc) -> None:
    print("\n-- D. a minted id is never a deleted node's --")
    def mint_task(**kw) -> str:
        r = owner.post("/api/workitem", json={"type": "task", "name": "t", "csrf_token": oc, **kw})
        check("a task is filed: 201", r.status_code == 201, f"{r.status_code} {r.text[:160]}")
        return r.json().get("id", "")

    n = models_graph._task_number(mint_task())
    ahead = models_graph.format_task_id(n + 1)
    r = post_epic(owner, oc, ahead)
    check(f"{ahead} is taken by a caller-supplied id", r.status_code == 201, r.text[:160])
    remove(owner, oc, ahead)
    got = mint_task()
    check("...so the next minted id is the one after it", got == models_graph.format_task_id(n + 2), got)

    add(("ir-keyed", "project"))
    r = owner.patch("/api/node/ir-keyed", json={"key": "IRK", "csrf_token": oc})
    check("a project gets a key", r.status_code == 200, r.text[:160])
    check("...its first task is IRK-1", (got := mint_task(binding="ir-keyed")) == "IRK-1", got)
    r = post_epic(owner, oc, "IRK-2")
    check("IRK-2 is taken by a caller-supplied id", r.status_code == 201, r.text[:160])
    remove(owner, oc, "IRK-2")
    check("...so the next is IRK-3", (got := mint_task(binding="ir-keyed")) == "IRK-3", got)


def section_e() -> None:
    print("\n-- E. ATLAS_RBAC=projects --")
    prev = rbac.use(dataclasses.replace(rbac.SETTINGS, mode="projects", default_project_visibility="private",
                                        instance_admin_implicit_project_owner=False))
    try:
        ann, ac = sign_in("ir-ann")
        ben, bc = sign_in("ir-ben")
        r = post_node(ann, ac, "ir-proj")
        check("a member creates a project", r.status_code == 201, f"{r.status_code} {r.text[:160]}")
        bind("ir-proj", "user", BEN, "editor")
        check("...a colleague with a role reads it", ben.get("/api/node/ir-proj").status_code == 200)
        remove(ann, ac, "ir-proj")
        check("...no role is left on it", access_rows("ir-proj") == (0, 0, 0), str(access_rows("ir-proj")))
        for who, c, csrf in (("the colleague", ben, bc), ("the previous owner", ann, ac)):
            for post in (post_node, post_epic):
                r = post(c, csrf, "ir-proj")
                check(f"{who} cannot take the id: 409", r.status_code == 409, f"{r.status_code} {r.text[:160]}")
        check("...and nothing was created or bound", not exists("ir-proj")
              and access_rows("ir-proj") == (0, 0, 0))
    finally:
        rbac.use(prev)


if __name__ == "__main__":
    app.startup()
    mk_user(OWNER, "ir-owner", "owner")
    mk_user(ANN, "ir-ann")
    mk_user(BEN, "ir-ben")
    mk_user(BOT, "bot-ir-ben", is_service=True, person=BEN)
    owner, oc = sign_in("ir-owner")
    section_a(owner, oc)
    section_b(owner, oc)
    section_c()
    section_d(owner, oc)
    section_e()
    finish()
