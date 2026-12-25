"""
Verification for the `decision` workitem type (docs/oss/guides/concepts.md,
"Decisions"), against a real Postgres through the real gate:

  A. THE REGISTRY. `decision` is a workitem type off the ladder: in
     `workitem_types`, not in `workitem_ladder`, no rank, and epic > story >
     task is exactly what it was.
  B. CREATE, READ, LIST. An agent linked to a person creates one with every
     field; the id is minted, the assignee defaults to the agent's PERSON
     (ADR 0034), the status to `pending`, and every field reads back through
     GET /api/node/{id} (what `atlas_get` calls) and GET /api/workitems?type=decision.
  C. REFUSALS. No parent, a decision as a parent (create and move), a parent
     off the ladder, no assignee to default to, a status outside
     pending/done/cancelled (create, PATCH, the status route), an absolute
     `origin.cwd` (400 naming the field), a type change either way, the
     generic node route, and clearing the assignee or parent. A refused
     create leaves no row.
  D. NO ROLLUP. A pending decision changes neither its parent's completion,
     attention nor attention_count, nor the bound object's work load.
  E. EPIC/STORY/TASK UNCHANGED. The ladder refusal reads as before, and a
     decision is resolved with status and result alone, its attributes intact.
     An item with a decision under it can still change type.
  F. ACCESS. A decision follows its project: under a private one it is absent
     for a person without a grant, and for their agent, on read, list, write and
     as a target; an answer to somebody who may see it names no hidden node. Who
     reads and who answers one inside a project is verify_decision_access.py's.

Run (from an environment with SQLAlchemy/psycopg2/jsonschema installed):
    python verify_decision_type.py
"""
from __future__ import annotations

import base64
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testdb  # noqa: E402

try:
    DB = testdb.start()
except testdb.TestDatabaseUnavailable as e:
    print(f"FATAL: {e}")
    sys.exit(1)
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

TEST_ORIGIN = "https://testserver"

from sqlalchemy import func, select  # noqa: E402

import app  # noqa: E402
import attention  # noqa: E402
import auth  # noqa: E402
import node_types  # noqa: E402
import passwords  # noqa: E402
from models_auth import VISIBILITY_PRIVATE, AuthUser, NodeGrant, NodeVisibility  # noqa: E402
from models_graph import Edge, Node  # noqa: E402

failures: list[str] = []


def check(label: str, condition: bool, detail: str = "") -> None:
    print(f"[{'PASS' if condition else 'FAIL'}] {label}" + (f" — {detail}" if detail else ""))
    if not condition:
        failures.append(label)


PW = "Correct-Horse-Battery-Decision-9!"
OWNER_ID, PERSON_ID, OTHER_ID = "u-d-owner", "u-d-person", "u-d-other"
LINKED_BOT_ID, LOOSE_BOT_ID, OTHER_BOT_ID = "u-d-linked", "u-d-loose", "u-d-other-bot"


def mk_user(uid, username, role="member", is_service=False, person=None) -> None:
    with app.session() as s:
        if s.get(AuthUser, uid) is None:
            s.add(AuthUser(
                id=uid, subject=username, name=username.title(), role=role,
                is_service=is_service, must_change_password=False, label=username if is_service else None,
                password_hash=None if is_service else passwords.hash_password(PW),
                person_user_id=person, created_at=datetime.now(timezone.utc)))
            s.commit()


def sign_in(username: str):
    """A real signed-in client, cookie and CSRF token both (verify_assignment.py's shape)."""
    from fastapi.testclient import TestClient
    c = TestClient(app.app, base_url=TEST_ORIGIN)
    page = c.get("/auth/login")
    token = page.text.split('name="csrf_token" value="')[1].split('"')[0]
    c.post("/auth/login", data={"username": username, "password": PW, "csrf_token": token},
           headers={"Origin": TEST_ORIGIN}, follow_redirects=False)
    return c, c.get("/api/me").json()["csrf_token"]


def bearer(owner_id: str):
    """A real write-scoped service token for `owner_id`, presented as Bearer."""
    from fastapi.testclient import TestClient
    with app.session() as s:
        raw, _ = auth.mint_service_token(s, owner=s.get(AuthUser, owner_id), scopes=["read", "write"],
                                         label=f"{owner_id}-tok")
        s.commit()
    c = TestClient(app.app, base_url=TEST_ORIGIN)
    c.headers.update({"Authorization": "Bearer " + raw})
    return c


def decision_count() -> int:
    with app.session() as s:
        return s.scalar(select(func.count()).select_from(Node).where(Node.type == "decision"))


FULL_ATTRS = {
    "options": [{"id": "a", "label": "Keep it", "detail": "no change"},
                {"id": "b", "label": "Split it"}],
    "recommendation": {"option": "b", "reason": "smaller pieces"},
    "origin": {"agent": "bot-d-linked", "session_id": "sess-123",
               "cwd": "backend/routers", "project": "example-app"},
    "triggered_by": {"guardrail": "rule-7"},
    "proposed_node": {"parent": "STORY-D", "name": "Split the story", "type": "task"},
}
BODY = "## Summary\n\nWhat was done.\n\n## Impact\n\nWhat changes."


def seed() -> list[str | None]:
    """A project, an epic > story > two tasks bound to it, through the real route."""
    c, csrf = sign_in("d-owner")
    h = {"Origin": TEST_ORIGIN}
    with app.session() as s:
        if s.get(Node, "proj-d") is None:
            s.add(Node(id="proj-d", type="project", name="proj-d", attributes={},
                       attention_count=0, completion=0.0, origin="atlas"))
            s.commit()
    c.post("/api/workitem", json={"type": "epic", "id": "EPIC-D", "name": "epic d",
                                  "binding": "proj-d", "csrf_token": csrf}, headers=h)
    c.post("/api/workitem", json={"type": "story", "id": "STORY-D", "name": "story d",
                                  "parent": "EPIC-D", "csrf_token": csrf}, headers=h)
    ids = []
    for status in ("done", "pending"):
        r = c.post("/api/workitem", json={"type": "task", "name": f"task {status}", "status": status,
                                          "parent": "STORY-D", "csrf_token": csrf}, headers=h)
        ids.append(r.json().get("id"))
    return ids


# --------------------------------------------------------------------------- #
def section_a(c) -> None:
    print("\n-- A. the registry: a workitem type off the ladder --")
    v = c.get("/api/vocabulary").json()
    check("decision is in workitem_types", "decision" in v["workitem_types"], str(v["workitem_types"]))
    check("workitem_ladder is still epic, story, task", v["workitem_ladder"] == ["epic", "story", "task"],
          str(v["workitem_ladder"]))
    check("the decision node_type row is workitem-family with its own schema",
          v["node_types"].get("decision", {}).get("family") == "workitem"
          and "origin" in (v["node_types"]["decision"].get("attributes_schema") or {}).get("properties", {}),
          str(v["node_types"].get("decision"))[:160])
    check("no rank: WORK_HIERARCHY_RANK is still epic 0, story 1, task 2",
          app.WORK_HIERARCHY_RANK == {"epic": 0, "story": 1, "task": 2}
          and "rank" not in node_types.NODE_TYPE_SEEDS["decision"], str(app.WORK_HIERARCHY_RANK))


def section_b(agent, person_c) -> str | None:
    print("\n-- B. create, read, list --")
    r = agent.post("/api/workitem", json={
        "type": "decision", "name": "Should the story be split?", "parent": "STORY-D",
        "body": BODY, "attributes": FULL_ATTRS})
    d = r.json()
    did = d.get("id")
    check("an agent linked to a person creates a decision (201)", r.status_code == 201,
          f"{r.status_code} {str(d)[:200]}")
    if not did:
        return None
    check("its id is minted by the server", did.startswith("TASK-"), did)
    check("the assignee defaults to the agent's PERSON, not the agent (ADR 0034)",
          (d.get("assignee") or {}).get("id") == PERSON_ID, str(d.get("assignee")))
    check("the status defaults to pending", d.get("status") == "pending", str(d.get("status")))
    check("its parent is the story it concerns", d.get("parent") == "STORY-D", str(d.get("parent")))

    g = person_c.get(f"/api/node/{did}").json()
    attrs = g.get("attributes") or {}
    check("GET /api/node: type decision, the question is the name",
          g.get("type") == "decision" and g.get("name") == "Should the story be split?",
          f"{g.get('type')} {g.get('name')}")
    check("GET /api/node: summary and impact read back in the body",
          "## Summary" in (g.get("body") or "") and "## Impact" in (g.get("body") or ""),
          str(g.get("body"))[:80])
    for key in ("options", "recommendation", "origin", "triggered_by", "proposed_node"):
        check(f"GET /api/node: attributes.{key} reads back unchanged", attrs.get(key) == FULL_ATTRS[key],
              str(attrs.get(key))[:120])

    lst = person_c.get("/api/workitems?type=decision").json()
    check("GET /api/workitems?type=decision lists it, and only decisions",
          did in [i["id"] for i in lst["items"]] and all(i["type"] == "decision" for i in lst["items"]),
          str([(i["id"], i["type"]) for i in lst["items"]]))
    lst = person_c.get("/api/workitems?type=decision&status=pending").json()
    check("...and type=decision&status=pending too", did in [i["id"] for i in lst["items"]])

    r = person_c.post("/api/workitem", json={
        "type": "decision", "name": "Person files one", "parent": "EPIC-D", "csrf_token": PERSON_CSRF},
        headers={"Origin": TEST_ORIGIN})
    check("a signed-in person filing one is its default assignee",
          r.status_code == 201 and (r.json().get("assignee") or {}).get("id") == PERSON_ID,
          f"{r.status_code} {str(r.json())[:160]}")
    return did


def section_c(agent, loose, owner_c, owner_csrf, did, task_id) -> None:
    print("\n-- C. refusals --")
    h = {"Origin": TEST_ORIGIN}
    before = decision_count()

    def refused(label, r, error, field=None):
        b = r.json()
        ok = r.status_code == 400 and b.get("error") == error and (field is None or b.get("field") == field)
        check(label, ok, f"{r.status_code} {str(b)[:180]}")

    refused("no parent: 400 parent_required",
            agent.post("/api/workitem", json={"type": "decision", "name": "q"}), "parent_required", "parent")
    refused("a decision as the parent: 400 parent_is_leaf",
            agent.post("/api/workitem", json={"type": "decision", "name": "q", "parent": did}),
            "parent_is_leaf", "parent")
    refused("a task created under a decision: 400 parent_is_leaf",
            agent.post("/api/workitem", json={"type": "task", "name": "t", "parent": did}),
            "parent_is_leaf", "parent")
    refused("a task moved under a decision: 400 parent_is_leaf",
            agent.patch(f"/api/workitem/{task_id}", json={"parent": did}), "parent_is_leaf", "parent")
    refused("a parent off the ladder (a project): 400 parent_order",
            agent.post("/api/workitem", json={"type": "decision", "name": "q", "parent": "proj-d"}),
            "parent_order", "parent")
    refused("an unlinked agent with no assignee: 400 assignee_required",
            loose.post("/api/workitem", json={"type": "decision", "name": "q", "parent": "STORY-D"}),
            "assignee_required", "assignee")
    refused("an agent as the assignee: 400 invalid_assignee",
            loose.post("/api/workitem", json={"type": "decision", "name": "q", "parent": "STORY-D",
                                              "assignee": LINKED_BOT_ID}), "invalid_assignee", "assignee")
    for st in ("blocked", "in_progress", "analyze"):
        refused(f"create with status {st}: 400 unknown_status",
                agent.post("/api/workitem", json={"type": "decision", "name": "q", "parent": "STORY-D",
                                                  "status": st}), "unknown_status", "status")
    refused("create with attributes.status blocked: 400 unknown_status",
            agent.post("/api/workitem", json={"type": "decision", "name": "q", "parent": "STORY-D",
                                              "attributes": {"status": "blocked"}}), "unknown_status", "status")
    for cwd in ("/home/someone/app", "C:\\Users\\someone\\app", "\\\\host\\share",
                "c:/Projects/x"):
        r = agent.post("/api/workitem", json={"type": "decision", "name": "q", "parent": "STORY-D",
                                              "attributes": {"origin": {"cwd": cwd}}})
        refused(f"absolute origin.cwd {cwd!r}: 400 naming origin.cwd", r, "invalid_attributes", "origin.cwd")
        check("  ...and the refusal does not echo the path", cwd not in r.text)
    refused("an explicit id: 400 id_is_minted",
            agent.post("/api/workitem", json={"type": "decision", "id": "DEC-1", "name": "q",
                                              "parent": "STORY-D"}), "id_is_minted")
    check("none of the refused creates left a decision row", decision_count() == before,
          f"{before} -> {decision_count()}")

    refused("PATCH status in_progress: 400 unknown_status",
            agent.patch(f"/api/workitem/{did}", json={"status": "in_progress"}), "unknown_status", "status")
    refused("PATCH status null: 400 unknown_status",
            agent.patch(f"/api/workitem/{did}", json={"status": None}), "unknown_status", "status")
    refused("PATCH attributes with an absolute cwd: 400 naming origin.cwd",
            agent.patch(f"/api/workitem/{did}", json={"attributes": {"status": "pending",
                                                                     "origin": {"cwd": "/root"}}}),
            "invalid_attributes", "origin.cwd")
    refused("PATCH assignee null: 400 assignee_required",
            agent.patch(f"/api/workitem/{did}", json={"assignee": None}), "assignee_required", "assignee")
    refused("PATCH parent null: 400 parent_required",
            agent.patch(f"/api/workitem/{did}", json={"parent": None}), "parent_required", "parent")
    refused("PATCH a decision into a task: 400 decision_type_fixed",
            agent.patch(f"/api/workitem/{did}", json={"type": "task"}), "decision_type_fixed", "type")
    refused("PATCH a task into a decision: 400 decision_type_fixed",
            agent.patch(f"/api/workitem/{task_id}", json={"type": "decision"}), "decision_type_fixed", "type")
    r = agent.post(f"/api/node/{did}/status", json={"status": "blocked"})
    check("POST /api/node/{id}/status blocked on a decision: 400", r.status_code == 400, r.text[:160])
    r = owner_c.post("/api/node", json={"id": "DEC-X", "type": "decision", "name": "q",
                                        "attributes": {"status": "pending"}, "csrf_token": owner_csrf},
                     headers=h)
    refused("POST /api/node type decision: 400 decision_needs_workitem_route", r,
            "decision_needs_workitem_route", "type")
    r = owner_c.patch(f"/api/node/{task_id}", json={"type": "decision", "csrf_token": owner_csrf}, headers=h)
    refused("PATCH /api/node a task into a decision: 400", r, "decision_needs_workitem_route", "type")
    g = agent.get(f"/api/node/{did}").json()
    check("after every refused PATCH the decision is unchanged",
          g.get("status") == "pending" and (g.get("attributes") or {}).get("origin") == FULL_ATTRS["origin"]
          and (g.get("assignee") or {}).get("id") == PERSON_ID, str(g)[:200])


def section_d(person_c, did) -> None:
    print("\n-- D. no rollup --")
    # Measure the parents with the decisions present, then with every decision's
    # parent edge removed (which is the "without them" state), and compare.
    def story_numbers():
        n = person_c.get("/api/node/STORY-D").json()
        e = person_c.get("/api/node/EPIC-D").json()
        with app.session() as s:
            wl = attention.work_load(s).get("proj-d", {})
            derived = attention.derive(s)["STORY-D"]
        return (n.get("completion"), n.get("attention"), n.get("attention_count"),
                e.get("completion"), e.get("attention"), e.get("attention_count"),
                wl.get("count"), sorted(wl.get("workitem_ids", [])),
                derived["done"], derived["in_progress"], derived["todo"])

    with_decision = story_numbers()
    with app.session() as s:
        decision_ids = select(Node.id).where(Node.type == "decision")
        edges = s.scalars(select(Edge).where(Edge.dst.in_(decision_ids),
                                             Edge.edge_type == "contains")).all()
        saved = [(e.src, e.dst) for e in edges]
        for e in edges:
            s.delete(e)
        attention.recompute_derived(s)
    without = story_numbers()
    with app.session() as s:
        for src, dst in saved:
            s.add(Edge(src=src, dst=dst, edge_type="contains", directed=True, origin="atlas"))
        attention.recompute_derived(s)
    check("the story's and epic's completion, attention and attention_count, the project's "
          "work load and the story's done/in-progress/todo are identical with and without "
          "the pending decision", with_decision == without, f"with={with_decision} without={without}")
    check("  ...and the decision is not in the project's work load", did not in with_decision[7],
          str(with_decision[7]))
    check("  ...while the story still has work rolled up (the comparison is not vacuous)",
          with_decision[0] == 0.5, str(with_decision[0]))


def section_e(person_c, did) -> None:
    print("\n-- E. epic/story/task unchanged, and resolving --")
    h = {"Origin": TEST_ORIGIN}
    r = person_c.post("/api/workitem", json={"type": "story", "id": "STORY-D2", "name": "s2",
                                             "parent": "STORY-D", "csrf_token": PERSON_CSRF}, headers=h)
    b = r.json()
    check("a story under a story is still 400 parent_order with the ladder as before",
          r.status_code == 400 and b.get("error") == "parent_order"
          and b.get("order") == ["epic", "story", "task"] and "epic > story > task" in b.get("detail", ""),
          str(b)[:200])
    r = person_c.post("/api/workitem", json={"type": "task", "name": "t3", "parent": "STORY-D",
                                             "status": "blocked", "csrf_token": PERSON_CSRF}, headers=h)
    check("a task still takes any settable status (blocked)", r.status_code == 201 and
          r.json().get("status") == "blocked", f"{r.status_code} {r.text[:120]}")
    r = person_c.patch(f"/api/workitem/{did}", json={"status": "done", "result": "Split it (b).",
                                                     "question_revision": person_c.get(
                                                         f"/api/node/{did}").json()["question_revision"],
                                                     "csrf_token": PERSON_CSRF}, headers=h)
    b = r.json()
    check("resolving writes status and result only, and the decision's fields survive",
          r.status_code == 200 and b.get("status") == "done" and b.get("result") == "Split it (b)."
          and (b.get("attributes") or {}).get("options") == FULL_ATTRS["options"], str(b)[:200])

    # A decision may sit under any rung, so it never stops its parent's type change.
    r = person_c.post("/api/workitem", json={"type": "task", "name": "t4", "parent": "EPIC-D",
                                             "csrf_token": PERSON_CSRF}, headers=h)
    tid = r.json().get("id")
    person_c.post("/api/workitem", json={"type": "decision", "name": "q", "parent": tid,
                                         "csrf_token": PERSON_CSRF}, headers=h)
    r = person_c.patch(f"/api/workitem/{tid}", json={"type": "story", "csrf_token": PERSON_CSRF}, headers=h)
    check("a task with a decision under it can become a story", r.status_code == 200
          and r.json().get("type") == "story", f"{r.status_code} {r.text[:160]}")


def section_f(agent, other_c, other_csrf, other_bot, did) -> None:
    print("\n-- F. access: a decision follows its project --")
    h = {"Origin": TEST_ORIGIN}
    # A shared item the hidden work waits on, and that waits on hidden work.
    r = other_c.post("/api/workitem", json={"type": "story", "id": "STORY-OPEN", "name": "open",
                                            "csrf_token": other_csrf}, headers=h)
    shared = other_c.post("/api/workitem", json={"type": "decision", "name": "shared question",
                                                 "parent": "STORY-OPEN", "csrf_token": other_csrf},
                          headers=h).json().get("id")
    r2 = other_c.patch(f"/api/workitem/{shared}", json={"depends_on": ["STORY-D"], "csrf_token": other_csrf},
                       headers=h)
    check("(setup) a shared decision waits on an item in the project",
          r.status_code == 201 and r2.status_code == 200, f"{r.status_code} {r2.status_code} {r2.text[:120]}")
    with app.session() as s:
        s.add(NodeVisibility(node_id="proj-d", visibility=VISIBILITY_PRIVATE))
        s.add(NodeGrant(node_id="proj-d", user_id=PERSON_ID))
        s.commit()

    check("the granted person's agent still reads it", agent.get(f"/api/node/{did}").status_code == 200)
    for who, c, extra in (("a person without a grant", other_c, {"csrf_token": other_csrf}),
                          ("their agent", other_bot, {})):
        missing = c.get("/api/node/TASK-999999")
        r = c.get(f"/api/node/{did}")
        check(f"{who}: reading it is the 404 a missing node gives",
              r.status_code == missing.status_code == 404
              and r.text.replace(did, "X") == missing.text.replace("TASK-999999", "X"), r.text[:120])
        lst = c.get("/api/workitems?type=decision&page_size=200").json()
        check(f"{who}: the listing and its total hold only the shared one",
              [i["id"] for i in lst["items"]] == [shared] and lst["total"] == 1, str(lst.get("total")))
        r = c.patch(f"/api/workitem/{did}", json={"status": "cancelled", **extra}, headers=h)
        check(f"{who}: changing it is a 404", r.status_code == 404, f"{r.status_code} {r.text[:120]}")
        r = c.post("/api/workitem", json={"type": "decision", "name": "q", "parent": "STORY-D", **extra},
                   headers=h)
        check(f"{who}: filing one under a hidden item is 404 unknown_parent",
              r.status_code == 404 and r.json().get("error") == "unknown_parent", r.text[:120])
        r = c.post("/api/workitem", json={"type": "task", "name": "t", "parent": did, **extra}, headers=h)
        check(f"{who}: a hidden decision as the parent is unknown_parent, not parent_is_leaf",
              r.status_code == 404 and r.json().get("error") == "unknown_parent", r.text[:120])
        r = c.patch(f"/api/workitem/{shared}", json={"status": "pending", **extra}, headers=h)
        check(f"{who}: the answer to an edit names no hidden node",
              r.status_code == 200 and r.json().get("depends_on") == [] and "STORY-D" not in r.text,
              r.text[:160])


PERSON_CSRF = None


def main() -> int:
    global PERSON_CSRF
    app.startup()
    mk_user(OWNER_ID, "d-owner", role="owner")
    mk_user(PERSON_ID, "d-person")
    mk_user(LINKED_BOT_ID, "bot-d-linked", is_service=True, person=PERSON_ID)
    mk_user(LOOSE_BOT_ID, "bot-d-loose", is_service=True)
    mk_user(OTHER_ID, "d-other")
    mk_user(OTHER_BOT_ID, "bot-d-other", is_service=True, person=OTHER_ID)
    tasks = seed()
    owner_c, owner_csrf = sign_in("d-owner")
    person_c, PERSON_CSRF = sign_in("d-person")
    agent, loose = bearer(LINKED_BOT_ID), bearer(LOOSE_BOT_ID)

    section_a(person_c)
    did = section_b(agent, person_c)
    if did is None:
        print("\nFATAL: no decision was created; the later sections need one")
        return 1
    section_c(agent, loose, owner_c, owner_csrf, did, tasks[1])
    section_d(person_c, did)
    section_e(person_c, did)
    other_c, other_csrf = sign_in("d-other")
    section_f(agent, other_c, other_csrf, bearer(OTHER_BOT_ID), did)

    print("\n" + ("ALL PASS" if not failures else f"{len(failures)} FAILURE(S): {failures}"))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
