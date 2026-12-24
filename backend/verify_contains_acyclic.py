"""
Verification that `contains` never gains a loop: no write makes a node its own ancestor,
through the real routes against a real disposable Postgres via `testdb`.

SECTIONS:
  A. `POST /api/edge`: the node itself, a direct loop and a longer one are each 409
     `contains_cycle` and write nothing; a second parent is still accepted, and so is the same
     pair of nodes with another edge type. The refusal names only the two ids sent.
  B. `PATCH /api/workitem` with `parent` and the system node set's seeding use the same rule.
  C. Two requests at once that would close a loop together: exactly one is accepted.
  D. A loop already in the table is reported on `/api/health` as `contains_cycle` with the
     edge ids of the loop and no node id, and deleting one of those edges clears it.
  E. The same under `ATLAS_RBAC=projects` with the instance owner's implicit project role off
     (deploy/openshift/base/atlas.env), where nobody sees a node in a loop: an instance owner
     may still delete an edge of the loop, and only that. Any other hidden edge is a 404 to
     them, and a member gets the same 404 for a loop edge as for an id that does not exist.

    python verify_contains_acyclic.py
"""
from __future__ import annotations

import base64
import dataclasses
import os
import sys
import threading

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

from sqlalchemy import func, select, text  # noqa: E402

import app  # noqa: E402
import models_graph  # noqa: E402
import rbac  # noqa: E402
import rbac_testkit as kit  # noqa: E402
import system_node  # noqa: E402
from models_graph import Edge, GraphEvent  # noqa: E402
from rbac_testkit import check, mk_edge, mk_node  # noqa: E402


def edge_count() -> int:
    with app.session() as s:
        return s.scalar(select(func.count()).select_from(Edge))


def cycle_warnings(c) -> list[dict]:
    return [w for w in c.get("/api/health").json()["edge_type_warnings"]
            if w["reason"] == "contains_cycle"]


def section_e(owner, csrf: str, implicit: bool) -> None:
    print(f"\n-- E. ATLAS_RBAC=projects, implicit project owner {'on' if implicit else 'off'} --")
    tag = "cj" if implicit else "ci"
    kit.mk_user("u-ca-member", "verify-acyclic-member", "member")
    member, member_csrf = kit.sign_in("verify-acyclic-member")
    with app.session() as s:
        for nid in ("a", "b", "below"):
            mk_node(s, f"{tag}-{nid}")
        s.flush()
        for src, dst in (("a", "b"), ("b", "a"), ("b", "below")):
            mk_edge(s, f"{tag}-{src}", f"{tag}-{dst}")
        mk_edge(s, f"{tag}-a", f"{tag}-b", "uses")
        s.commit()
        by_ends = {(e.src, e.dst, e.edge_type): e.id for e in s.scalars(
            select(Edge).where(Edge.src.like(f"{tag}-%"))).all()}

    def delete(c, eid, token):
        return c.request("DELETE", f"/api/edge/{eid}", json={"csrf_token": token})

    prev = rbac.use(dataclasses.replace(
        rbac.SETTINGS, mode="projects", default_project_visibility="private",
        instance_admin_implicit_project_owner=implicit))
    try:
        got = cycle_warnings(owner)
        check("the loop is reported", len(got) == 1 and len(got[0]["edge_ids"]) == 2, str(got))
        loop_id = got[0]["edge_ids"][0]
        if not implicit:
            check("the owner does not see its nodes",
                  owner.get(f"/api/node/{tag}-a").status_code == 404)
            for label, key in (("an edge below the loop", (f"{tag}-b", f"{tag}-below", "contains")),
                               ("another edge type in the loop", (f"{tag}-a", f"{tag}-b", "uses"))):
                r = delete(owner, by_ends[key], csrf)
                check(f"{label} is a 404 to the owner", r.status_code == 404, f"{r.status_code} {r.text[:150]}")
        hidden, absent = delete(member, loop_id, member_csrf), delete(member, 99999999, member_csrf)
        check("a member gets the same 404 for a loop edge as for an absent one",
              hidden.status_code == absent.status_code == 404
              and hidden.text.replace(str(loop_id), "N") == absent.text.replace("99999999", "N"),
              f"{hidden.status_code} {hidden.text[:100]} / {absent.text[:100]}")
        r = delete(owner, loop_id, csrf)
        check("the owner deletes an edge of the loop, and the answer names no node",
              r.status_code == 200 and r.json() == {"deleted": loop_id}, f"{r.status_code} {r.text[:150]}")
        check("...and the warning is gone", cycle_warnings(owner) == [], str(cycle_warnings(owner)))
        with app.session() as s:
            n = s.scalar(select(func.count()).select_from(GraphEvent).where(
                GraphEvent.action == "edge.delete", GraphEvent.entity_id == str(loop_id)))
        check("...and it is recorded as edge.delete", n == 1, str(n))
    finally:
        rbac.use(prev)


def main() -> None:
    app.startup()
    kit.mk_user("u-ca-owner", "verify-acyclic-owner", "owner")
    kit.mk_user("u-ca-bot", "verify-acyclic-bot", "member", is_service=True)
    token = kit.mint("u-ca-bot", ["read", "write"], "verify-acyclic")
    owner, csrf = kit.sign_in("verify-acyclic-owner")
    with app.session() as s:
        mk_node(s, "ca-root", "project")
        for nid in ("ca-a", "ca-b", "ca-c", "ca-p", "ca-q", "ca-x", "ca-y", "ca-z", "ca-below"):
            mk_node(s, nid)
        mk_node(s, "ca-epic", "epic")
        mk_node(s, "ca-story", "story")
        s.flush()
        for src, dst in (("ca-root", "ca-a"), ("ca-a", "ca-b"), ("ca-b", "ca-c"),
                         ("ca-root", "ca-p"), ("ca-root", "ca-q")):
            mk_edge(s, src, dst)
        s.commit()

    def post(src, dst, edge_type="contains", c=None):
        return (c or kit.client(token)).post(
            "/api/edge", json={"src": src, "dst": dst, "edge_type": edge_type})

    print("-- A. POST /api/edge --")
    for label, src, dst in (("a node in itself", "ca-a", "ca-a"),
                            ("a direct loop", "ca-b", "ca-a"),
                            ("a longer loop", "ca-c", "ca-root")):
        before = edge_count()
        r = post(src, dst)
        check(f"{label} -> 409 contains_cycle",
              r.status_code == 409 and r.json().get("error") == "contains_cycle",
              f"{r.status_code} {r.text[:200]}")
        check("...and nothing was written", edge_count() == before)
    check("the refusal names the two ids sent and no node between them",
          "'ca-c'" in r.text and "'ca-root'" in r.text and "ca-a" not in r.text and "ca-b" not in r.text,
          r.text)
    check("a second parent is still accepted", post("ca-p", "ca-c").status_code == 201)
    check("another edge type between the same nodes is still accepted",
          post("ca-b", "ca-a", "uses").status_code == 201)

    print("\n-- B. the other writers --")
    # The type order alone keeps the work hierarchy free of loops, so the shared rule is what is
    # exercised here: with the order check out of the way, it still refuses.
    from routers import workitems
    with app.session() as s:
        mk_edge(s, "ca-story", "ca-epic")
        s.commit()
    saved, workitems._check_work_parent = workitems._check_work_parent, lambda *a, **k: None
    try:
        r = kit.client(token).patch("/api/workitem/ca-story", json={"parent": "ca-epic"})
    finally:
        workitems._check_work_parent = saved
    check("PATCH /api/workitem parent -> 409 contains_cycle",
          r.status_code == 409 and r.json().get("error") == "contains_cycle", f"{r.status_code} {r.text[:200]}")
    with app.session() as s:
        s.delete(s.scalar(select(Edge).where(Edge.src == "ca-story", Edge.dst == "ca-epic")))
        s.commit()
    r = kit.client(token).patch("/api/workitem/ca-story", json={"parent": "ca-epic"})
    check("an ordinary move is accepted", r.status_code == 200, f"{r.status_code} {r.text[:200]}")

    # Seeding, on an install that turned one handbook edge around and lost another node of the
    # set: the lost node comes back with its edge, the turned edge stays as the install has it.
    top = next(n["id"] for n in system_node.NODES if not n["parent"])
    mid = next(n["id"] for n in system_node.NODES if n["parent"] == top)
    contains = [(src, dst) for src, etype, dst in system_node.ALL_EDGES if etype == "contains"]
    parents = {src for src, _ in contains}
    lost_parent, lost = next((src, dst) for src, dst in contains
                             if dst in system_node.BASELOAD_IDS and dst not in parents)

    def has(s, src, dst):
        return s.scalar(select(func.count()).select_from(Edge).where(
            Edge.src == src, Edge.dst == dst, Edge.edge_type == "contains")) > 0

    with app.session() as s:
        s.execute(text("DELETE FROM edge WHERE src = :a AND dst = :b AND edge_type = 'contains'"),
                  {"a": top, "b": mid})
        s.execute(text("DELETE FROM edge WHERE src = :n OR dst = :n"), {"n": lost})
        s.execute(text("DELETE FROM node_doc WHERE node_id = :n"), {"n": lost})
        s.execute(text("DELETE FROM node_intent WHERE node_id = :n"), {"n": lost})
        s.execute(text("DELETE FROM node_visibility WHERE node_id = :n"), {"n": lost})
        s.execute(text("DELETE FROM node WHERE id = :n"), {"n": lost})
        mk_edge(s, mid, top)
        s.flush()
        added = system_node.seed(s)
        s.flush()
        state = (added == [lost], has(s, lost_parent, lost), has(s, top, mid), has(s, mid, top))
        s.rollback()
    check("seeding restores a lost node and does not close a loop over a turned edge",
          state == (True, True, False, True), f"{lost}; {mid} contains {top}: {state}")

    print("\n-- C. two requests at once --")
    results: list[int] = []
    # Hold the lock until both requests wait on it, so they overlap for certain.
    gate = app.engine.connect()
    gate.execute(text("SELECT pg_advisory_lock(:k)"), {"k": models_graph.CONTAINS_LOCK_KEY})
    threads = [threading.Thread(target=lambda a=a, b=b: results.append(post(a, b).status_code))
               for a, b in (("ca-p", "ca-q"), ("ca-q", "ca-p"))]
    for t in threads:
        t.start()
    waiting = 0
    with app.engine.connect() as probe:
        for _ in range(100):
            waiting = probe.execute(text(
                "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND objid = :k "
                "AND NOT granted"), {"k": models_graph.CONTAINS_LOCK_KEY}).scalar()
            if waiting == 2:
                break
            threading.Event().wait(0.1)
    gate.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": models_graph.CONTAINS_LOCK_KEY})
    gate.close()
    for t in threads:
        t.join(30)
    check("both requests were waiting on the lock at the same time", waiting == 2, str(waiting))
    check("one is accepted and the other refused", sorted(results) == [201, 409], str(results))

    print("\n-- D. a loop already in the table --")
    check("no loop, no warning", cycle_warnings(owner) == [], str(cycle_warnings(owner)))
    with app.session() as s:
        for src, dst in (("ca-x", "ca-y"), ("ca-y", "ca-z"), ("ca-z", "ca-x"), ("ca-z", "ca-below")):
            mk_edge(s, src, dst)
        s.commit()
        loop_ids = {e.id for e in s.scalars(select(Edge).where(
            Edge.src.in_(("ca-x", "ca-y", "ca-z")), Edge.dst != "ca-below")).all()}
    got = cycle_warnings(owner)
    check("the loop is reported once, with exactly its own edges",
          len(got) == 1 and set(got[0]["edge_ids"]) == loop_ids and len(got[0]["edge_ids"]) == 3, str(got))
    check("the count includes the node below it", bool(got) and got[0]["count"] == 4, str(got))
    check("it names no node", "ca-" not in str(got), str(got))
    r = owner.request("DELETE", f"/api/edge/{got[0]['edge_ids'][0]}", json={"csrf_token": csrf})
    check("an owner deletes one of those edges", r.status_code == 200, f"{r.status_code} {r.text[:150]}")
    check("...and the warning is gone", cycle_warnings(owner) == [], str(cycle_warnings(owner)))

    for implicit in (False, True):  # each leaves the graph free of loops
        section_e(owner, csrf, implicit)

    kit.finish()


if __name__ == "__main__":
    try:
        main()
    except testdb.TestDatabaseUnavailable as e:
        print(f"FATAL: {e}")
        sys.exit(1)
