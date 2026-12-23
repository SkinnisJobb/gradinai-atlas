"""
An edit keeps every node in a project somebody holds a role on (ADR 0041, ADR 0051).

Configuration: the team install's, as `deploy/oss/.env.example` ships it (RBAC on,
private by default, no implicit instance owner), so a project without a role
holder is a project nobody can open.

  A. REPLACING A BINDING is one PATCH with `replace_binding: true`: `editor` on
     both projects, still at most one `works_on`, and 409 `binding_exists`
     without the flag. The board's and the MCP's remove-then-set still works.
  B. AN EDIT THAT MAKES A ROOT (binding or parent removed, edge deleted, the node
     above deleted) binds the acting PERSON `owner`, as creation does.
  C. AN EDIT THAT WOULD LEAVE NOBODY is a 409 that changes nothing.
  D. RETYPING to or from `project` takes `maintainer`; the person owns the result.
  E. RECOVERY: an instance owner sees a work-item root nobody holds a role on in
     GET /api/access/projects and can bind a role there.
  F. RBAC OFF: the same edits succeed and read no role table.

    python verify_keep_reachable.py
"""
from __future__ import annotations

import base64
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
os.environ["ATLAS_RBAC"] = "projects"
os.environ["ATLAS_DEFAULT_PROJECT_VISIBILITY"] = "private"
os.environ["ATLAS_SHARED_PROJECT_ROLE"] = "viewer"
os.environ["ATLAS_INSTANCE_ADMIN_IMPLICIT_PROJECT_OWNER"] = "0"

import dataclasses  # noqa: E402

from sqlalchemy import event, select  # noqa: E402

import app  # noqa: E402
import db  # noqa: E402
import rbac  # noqa: E402
from models_auth import ProjectRoleBinding  # noqa: E402
from models_graph import Edge, GraphEvent  # noqa: E402
from rbac_testkit import (  # noqa: E402
    bind, check, client, finish, mint, mk_edge, mk_node, mk_user, sign_in,
)

ROOT, ANN, BEN, ANN_BOT, LONE_BOT = "u-kr-root", "u-kr-ann", "u-kr-ben", "u-kr-ann-bot", "u-kr-lone-bot"


def build() -> None:
    mk_user(ROOT, "kr-root", "owner")
    mk_user(ANN, "kr-ann")
    mk_user(BEN, "kr-ben")
    mk_user(ANN_BOT, "bot-kr-ann", is_service=True, person=ANN)
    mk_user(LONE_BOT, "bot-kr-lone", is_service=True)
    with app.session() as s:
        for nid in ("kr-a", "kr-b", "kr-ro"):
            mk_node(s, nid, "project")
        for nid in ("kr-a-cap", "kr-a-cap2", "kr-a-hub", "kr-a-kid", "kr-a-grandkid"):
            mk_node(s, nid)
        for nid in ("kr-mv", "kr-two", "kr-un", "kr-bot", "kr-lone", "kr-stuck", "kr-on-hub", "kr-inherit"):
            mk_node(s, nid, "task")
        mk_node(s, "kr-epic", "epic")
        s.flush()
        for a, b in (("kr-a", "kr-a-cap"), ("kr-a", "kr-a-cap2"), ("kr-a", "kr-a-hub"),
                     ("kr-a-hub", "kr-a-kid"), ("kr-a-kid", "kr-a-grandkid"), ("kr-epic", "kr-inherit")):
            mk_edge(s, a, b)
        for nid in ("kr-mv", "kr-two", "kr-un", "kr-bot", "kr-lone", "kr-epic"):
            mk_edge(s, nid, "kr-a", "works_on")
        mk_edge(s, "kr-two", "kr-a-cap", "works_on")     # the pre-ADR-0028 double binding
        mk_edge(s, "kr-on-hub", "kr-a-hub", "works_on")
        s.commit()
    bind("kr-a", "user", BEN, "owner")
    bind("kr-a", "user", ANN, "editor")
    bind("kr-a", "user", LONE_BOT, "maintainer")
    bind("kr-b", "user", ANN, "editor")
    bind("kr-b", "user", BEN, "viewer")
    bind("kr-ro", "user", ANN, "viewer")


def works_on(nid: str) -> list[str]:
    with app.session() as s:
        return sorted(s.scalars(select(Edge.dst).where(Edge.src == nid, Edge.edge_type == "works_on")).all())


def roles(pid: str) -> dict:
    with app.session() as s:
        return {b.principal_id: b.role for b in s.scalars(
            select(ProjectRoleBinding).where(ProjectRoleBinding.project_id == pid)).all()}


def edge_id(src: str, dst: str) -> int:
    with app.session() as s:
        return s.scalar(select(Edge.id).where(Edge.src == src, Edge.dst == dst))


def events(nid: str) -> int:
    with app.session() as s:
        return len(s.scalars(select(GraphEvent.id).where(GraphEvent.node_id == nid)).all())


class Caller:
    """One signed-in person or one agent; `.patch(id, **fields)` and so on."""

    def __init__(self, username: str | None = None, token: str | None = None):
        self.c, self.csrf = sign_in(username) if username else (client(token), None)

    def send(self, method: str, path: str, **body):
        if self.csrf:
            body["csrf_token"] = self.csrf
        return self.c.request(method, path, json=body)

    def patch(self, nid: str, **fields):
        return self.send("PATCH", f"/api/workitem/{nid}", **fields)

    def sees(self, nid: str) -> bool:
        return self.c.get(f"/api/node/{nid}").status_code == 200


def show(r) -> str:
    return f"{r.status_code} {r.text[:220]}"


def section_a(ann: Caller, ann_bot: Caller) -> None:
    print("\n-- A. replacing a binding --")
    r = ann_bot.patch("kr-mv", binding="kr-b")
    check("a new binding without the flag is still 409 binding_exists",
          r.status_code == 409 and r.json()["error"] == "binding_exists", show(r))
    check("...and the refusal names the flag", "replace_binding" in r.json()["detail"], show(r))
    r = ann_bot.patch("kr-mv", binding="kr-ro", replace_binding=True)
    check("onto a project where the caller is only viewer: 403, still on the old one",
          r.status_code == 403 and works_on("kr-mv") == ["kr-a"], show(r))
    r = ann_bot.patch("kr-mv", binding="kr-b", replace_binding=True)
    check("with it, one PATCH moves the item: 200, one works_on edge",
          r.status_code == 200 and r.json()["binding"] == "kr-b" and works_on("kr-mv") == ["kr-b"], show(r))
    check("...and it made no project of its own on the way", roles("kr-mv") == {}, str(roles("kr-mv")))
    before = edge_id("kr-mv", "kr-b")
    r = ann.patch("kr-mv", binding="kr-b", replace_binding=True)
    check("replacing a binding by itself keeps the edge",
          r.status_code == 200 and edge_id("kr-mv", "kr-b") == before, show(r))
    r = ann.patch("kr-two", binding="kr-b", replace_binding=True)
    check("a doubly bound item ends with one binding", r.status_code == 200 and works_on("kr-two") == ["kr-b"], show(r))
    r = ann.patch("kr-mv", replace_binding=True)
    check("the flag without a binding changes nothing and is named in `warnings`",
          r.status_code == 200 and works_on("kr-mv") == ["kr-b"]
          and any(w.get("field") == "replace_binding" for w in r.json().get("warnings") or []), show(r))
    ben = Caller("kr-ben")
    r = ben.patch("kr-mv", binding="kr-a", replace_binding=True)
    check("a viewer of the old project cannot move the item out, owner of the new or not: 403",
          r.status_code == 403 and works_on("kr-mv") == ["kr-b"], show(r))


def section_b(ann: Caller, ben: Caller, ann_bot: Caller) -> None:
    print("\n-- B. an edit that makes a root gives it an owner --")
    r = ann.patch("kr-un", binding=None)
    check("a person removes the last binding: 200", r.status_code == 200, show(r))
    check("...they own the item and can open it", roles("kr-un") == {ANN: "owner"} and ann.sees("kr-un"),
          str(roles("kr-un")))
    r = ann.patch("kr-un", binding="kr-b")
    check("...and can set a new one (remove, then set, as an older board does)",
          r.status_code == 200 and works_on("kr-un") == ["kr-b"], show(r))
    r = ann_bot.patch("kr-bot", binding=None)
    check("a linked agent does the same: its PERSON owns the item, both can open it",
          r.status_code == 200 and roles("kr-bot") == {ANN: "owner"} and ann.sees("kr-bot")
          and ann_bot.sees("kr-bot"), show(r))
    r = ann_bot.patch("kr-bot", binding="kr-b")
    check("...and the agent can set a new binding", r.status_code == 200, show(r))
    r = ann.patch("kr-epic", binding=None)
    check("an epic unbound: its child without a binding goes with it",
          r.status_code == 200 and ann.sees("kr-inherit") and roles("kr-inherit") == {}, show(r))
    r = ann.patch("kr-inherit", parent=None)
    check("a parent removed: the child is the person's own",
          r.status_code == 200 and roles("kr-inherit") == {ANN: "owner"} and ann.sees("kr-inherit"), show(r))
    r = ben.send("DELETE", f"/api/edge/{edge_id('kr-a', 'kr-a-cap2')}")
    check("DELETE /api/edge on the last parent: the person owns the new root",
          r.status_code == 200 and roles("kr-a-cap2") == {BEN: "owner"} and ben.sees("kr-a-cap2"), show(r))


def section_c(lone: Caller, ben: Caller) -> None:
    print("\n-- C. an edit that would leave nobody is refused, and changes nothing --")
    for label, call, still in (
        ("an unlinked agent removes the last binding", lambda: lone.patch("kr-lone", binding=None),
         lambda: works_on("kr-lone") == ["kr-a"]),
        ("...deletes the last parent edge",
         lambda: lone.send("DELETE", f"/api/edge/{edge_id('kr-a', 'kr-a-cap')}"),
         lambda: edge_id("kr-a", "kr-a-cap") is not None),
        ("...deletes the node above", lambda: lone.send("DELETE", "/api/node/kr-a-hub?cascade=1"),
         lambda: edge_id("kr-a-hub", "kr-a-kid") is not None and works_on("kr-on-hub") == ["kr-a-hub"]),
        ("...retypes a node to project",
         lambda: lone.send("PATCH", "/api/node/kr-a-cap", type="project"),
         lambda: ben.c.get("/api/node/kr-a-cap").json().get("type") == "capability"),
    ):
        n = events("kr-lone")
        r = call()
        check(f"{label}: 409 would_be_unreachable, saying what to do instead",
              r.status_code == 409 and r.json().get("error") == "would_be_unreachable"
              and "replace_binding" in r.json()["detail"] and r.json()["nodes"], show(r))
        check("...nothing changed, no event", still() and events("kr-lone") == n)
    r = ben.send("DELETE", "/api/node/kr-a-hub?cascade=1")
    check("a person deletes the node above: 200", r.status_code == 200, show(r))
    check("...and owns what stood under it, and what worked on it",
          roles("kr-a-kid") == {BEN: "owner"} and roles("kr-on-hub") == {BEN: "owner"}
          and roles("kr-a-grandkid") == {} and all(map(ben.sees, ("kr-a-kid", "kr-a-grandkid", "kr-on-hub"))))


def section_d(ann: Caller, ben: Caller) -> None:
    print("\n-- D. retyping to and from project --")
    r = ann.send("PATCH", "/api/node/kr-a-cap", type="project")
    check("an editor may not: 403 naming maintainer",
          r.status_code == 403 and r.json().get("needed_role") == "maintainer", show(r))
    r = ann.send("PATCH", "/api/node/kr-a-cap", type="component")
    check("...any other type is still an editor's edit", r.status_code == 200, show(r))
    bind("kr-a", "user", ANN, "maintainer")
    r = ann.send("PATCH", "/api/node/kr-a-cap", type="project")
    check("a maintainer may: 200, and owns the new project",
          r.status_code == 200 and roles("kr-a-cap") == {ANN: "owner"} and ann.sees("kr-a-cap"), show(r))
    bind("kr-a", "user", ANN, "editor")
    r = ann.send("PATCH", "/api/node/kr-a-cap", type="capability")
    check("back again takes maintainer on the project it returns to: 403, still a project",
          r.status_code == 403 and ann.c.get("/api/node/kr-a-cap").json().get("type") == "project", show(r))
    bind("kr-a", "user", ANN, "maintainer")
    r = ann.send("PATCH", "/api/node/kr-a-cap", type="capability")
    check("...and with it: 200", r.status_code == 200 and ben.sees("kr-a-cap"), show(r))
    r = ben.send("PATCH", "/api/node/kr-a", type="org")
    check("a root project retyped stays the same project, same roles",
          r.status_code == 200 and roles("kr-a")[BEN] == "owner" and ann.sees("kr-a"), show(r))


def section_e(root: Caller, ann: Caller) -> None:
    print("\n-- E. a root nobody holds a role on can be found and given one --")
    check("nobody can open it", not root.sees("kr-stuck") and not ann.sees("kr-stuck"))
    listed = {p["id"]: p for p in root.c.get("/api/access/projects").json()["projects"]}
    check("the instance owner's project list has it", "kr-stuck" in listed, str(sorted(listed)))
    ids = {p["id"] for p in ann.c.get("/api/access/projects").json().get("projects") or []}
    check("...and nobody else's does", "kr-stuck" not in ids, str(ids))
    r = root.send("PUT", "/api/access/project/kr-stuck/bindings",
                  bindings=[{"principal_kind": "user", "principal_id": ANN, "role": "owner"}])
    check("they bind an owner: 200", r.status_code == 200, show(r))
    r = ann.patch("kr-stuck", binding="kr-b")
    check("...who can open it and give it a home", ann.sees("kr-stuck") and r.status_code == 200, show(r))


def section_f(lone: Caller) -> None:
    print("\n-- F. RBAC off --")
    seen: list[str] = []

    def spy(conn, cursor, statement, params, context, executemany):
        if "project_role_binding" in statement or "auth_group" in statement:
            seen.append(statement)

    prev = rbac.use(dataclasses.replace(rbac.SETTINGS, mode="off"))
    event.listen(db.engine, "before_cursor_execute", spy)
    try:
        r = lone.patch("kr-lone", binding=None)
        check("an unlinked agent removes the last binding: 200", r.status_code == 200, show(r))
        r = lone.send("PATCH", "/api/node/kr-a-cap", type="project")
        check("...and retypes a node to project: 200", r.status_code == 200, show(r))
        r = lone.patch("kr-mv", binding="kr-a")
        check("...a second binding is still 409", r.status_code == 409, show(r))
        r = lone.patch("kr-mv", binding="kr-a", replace_binding=True)
        check("...and replaced with the flag", r.status_code == 200 and works_on("kr-mv") == ["kr-a"], show(r))
    finally:
        event.remove(db.engine, "before_cursor_execute", spy)
        rbac.use(prev)
    check("no role table was read or written", seen == [] and roles("kr-lone") == {}, str(seen[:2]))


if __name__ == "__main__":
    app.startup()
    build()
    ann, ben, root = Caller("kr-ann"), Caller("kr-ben"), Caller("kr-root")
    ann_bot = Caller(token=mint(ANN_BOT, ["read", "write"], "kr-ann-write"))
    lone = Caller(token=mint(LONE_BOT, ["read", "write", "admin"], "kr-lone-admin"))
    section_a(ann, ann_bot)
    section_b(ann, ben, ann_bot)
    section_c(lone, ben)
    section_d(ann, ben)
    section_e(root, ann)
    section_f(lone)
    finish()
