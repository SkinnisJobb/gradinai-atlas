"""
Verification for who may read and who may answer a `decision` (docs/oss/guides/
concepts.md, "Decisions"), over every /api route, against a real Postgres through
the real gate. All of it runs with project RBAC off and again with it on.

  A. EVERY ROUTE HAS A CASE. Each live /api route is in ROUTES or in NO_NODE with a
     reason; one that is in neither fails here until somebody classifies it.
  B. NOTHING CHANGES FOR ANYBODY ELSE. Every read is captured for another person, that
     person's agent, an unlinked agent, an instance owner and the owner's admin agent;
     then decisions with everything attached (parent, binding, work waiting on them,
     comment, document, intent, criteria, answer, proposal) are filed, answered and one
     deleted; then every read is captured again and is byte for byte the same.
  C. A HIDDEN ID IS A MISSING ID. Every route that takes an id, read or write, answers
     those callers for the decision exactly as for an id that was never used, and
     leaves the decision as it was.
  D. ITS PERSON AND THEIR AGENT read it on every one of those routes.
  E. ANSWERING. On each write path, the assignee's agent (admin scope) is refused and
     changes nothing, and the assignee in person succeeds. Their agent edits a waiting
     decision and cannot hand it on. Once answered, every write to it is refused to both,
     until its assignee reopens it, which removes the answer. An answer names the revision
     of the question its person read, and one that has changed since is refused.
  F. HANDING IT ON: filed for or reassigned to somebody else, a parent deleted, an
     assignee who could not answer, a disabled assignee.
  G. THE AUDIT READ: an owner in person with a purpose, recorded where the assignee
     reads it; nobody else, and no trace elsewhere for the owner.

Run (from an environment with SQLAlchemy/psycopg2/jsonschema installed):
    python verify_decision_access.py
"""
from __future__ import annotations

import base64
import dataclasses
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from types import SimpleNamespace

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

from anyio.from_thread import start_blocking_portal  # noqa: E402
from sqlalchemy import delete, select  # noqa: E402

import app  # noqa: E402
import audit_log  # noqa: E402
import auth  # noqa: E402
import passwords  # noqa: E402
import rbac  # noqa: E402
import settings  # noqa: E402
import setup_guide  # noqa: E402
from retrieval import reconciler  # noqa: E402
import route_table  # noqa: E402
from models_audit import AuditRead  # noqa: E402
from models_auth import AuthUser, NodeGrant, NodeVisibility, ProjectRoleBinding  # noqa: E402
from models_graph import (AcceptanceCriterion, AcceptanceProposal, Edge, GraphEvent, Node,  # noqa: E402
                          NodeDoc, NodeIntent, WorkitemComment, WorkitemResult)

failures: list[str] = []


def check(label: str, condition: bool, detail: str = "") -> None:
    print(f"[{'PASS' if condition else 'FAIL'}] {label}" + (f" — {detail}" if detail else ""))
    if not condition:
        failures.append(label)


PW = "Correct-Horse-Battery-Decision-Access-9!"
WORD = "zebrafinch"          # in the decision's text and nowhere else
MISSING, MISSING_N = "TASK-999999", 999999

#: Every /api route that can reach a node, with the requests that drive it. `{ID}` is the
#: decision in C and D and a node that never was next to it; `{CID}`/`{IID}`/`{EID}`/`{PID}` are
#: its comment, intent, parent edge and proposal. A GET's `other` URLs are captured in B.
ROUTES: dict[tuple[str, str], dict] = {
    ("GET", "/api/health"): {"other": ["/api/health"]},
    ("GET", "/api/graph"): {"by_id": ["/api/graph?focus={ID}"], "other": [
        "/api/graph?cap=5000", "/api/graph?focus=STORY-A&edges=contains,depends_on,works_on&depth=4",
        "/api/graph?families=workitem&unbound_work=1&cap=5000"]},
    ("GET", "/api/graph/tree"): {"other": ["/api/graph/tree?include_prose=1"]},
    ("GET", "/api/graph/outline"): {"by_id": ["/api/graph/outline?root={ID}&families=workitem"], "other": [
        "/api/graph/outline?root=EPIC-A&families=workitem&names=1"]},
    ("GET", "/api/graph/path"): {"by_id": ["/api/graph/path?from={ID}&to=STORY-A",
                                           "/api/graph/path?from=STORY-A&to={ID}"],
                                 "other": ["/api/graph/path?from={TASK}&to=proj-a"]},
    ("GET", "/api/node/{node_id}"): {"by_id": ["/api/node/{ID}"], "other": [
        "/api/node/STORY-A", "/api/node/{TASK}", "/api/node/{TASK2}", "/api/node/proj-a", "/api/node/EPIC-A"]},
    ("GET", "/api/node/{node_id}/structure"): {"by_id": ["/api/node/{ID}/structure"], "other": [
        "/api/node/STORY-A/structure", "/api/node/{TASK}/structure", "/api/node/EPIC-A/structure"]},
    ("GET", "/api/node/{node_id}/doc"): {"by_id": ["/api/node/{ID}/doc?path=docs/nodes/q/q.md"]},
    ("GET", "/api/workitems"): {"by_id": ["/api/workitems?within={ID}"], "other": [
        "/api/workitems?within=proj-a&sort=created&include_ancestors=1", "/api/workitems?within=STORY-A",
        "/api/workitems?page_size=200&include_prose=1&include_ancestors=1", "/api/workitems?type=decision",
        "/api/workitems?type=decision&status=pending", "/api/workitems?type=decision&assignee=u-a",
        "/api/workitems?parent=STORY-A", "/api/workitems?binding=proj-a", "/api/workitems?q=" + WORD,
        "/api/workitems?assignee=me", "/api/workitems?label=" + WORD]},
    ("GET", "/api/search"): {"other": ["/api/search?q=" + WORD, "/api/search?q=question",
                                       "/api/search?q=" + WORD + "&mode=semantic&expand=1"]},
    ("GET", "/api/context"): {"other": ["/api/context?about=" + WORD, "/api/context?about=story&impact_depth=3"]},
    ("GET", "/api/intents"): {"by_id": ["/api/intents?node_id={ID}"], "other": ["/api/intents"]},
    ("GET", "/api/adrs"): {"by_id": ["/api/adrs?project={ID}"], "other": ["/api/adrs"]},
    ("GET", "/api/events"): {"by_id": ["/api/events?node_id={ID}", "/api/events?entity_id={ID}"], "other": [
        "/api/events?page_size=200", "/api/events?node_id=STORY-A", "/api/events?node_id={TASK}",
        "/api/events?action=node.delete", "/api/events?responsible=u-a"]},
    ("GET", "/api/people"): {"by_id": ["/api/people?for={ID}"], "other": ["/api/people?for=STORY-A"]},
    ("GET", "/api/access"): {"other": ["/api/access"]},
    ("GET", "/api/access/projects"): {"other": ["/api/access/projects"]},
    ("GET", "/api/auth-events"): {"other": ["/api/auth-events"]},
    ("GET", "/api/audit/export"): {"other": ["/api/audit/export"]},
    ("GET", "/api/me/stats"): {"other": ["/api/me/stats"]},
    ("GET", "/api/setup"): {"other": ["/api/setup"]},
    ("GET", "/api/workitem/{workitem_id}/comments"): {"by_id": ["/api/workitem/{ID}/comments"],
                                                      "other": ["/api/workitem/STORY-A/comments"]},
    ("GET", "/api/workitem/{workitem_id}/acceptance-proposal"): {
        "by_id": ["/api/workitem/{ID}/acceptance-proposal"]},
    # Writes: (url, body), sent for the decision and for an id that never was.
    # An id that is otherwise good to take is C's last check.
    ("POST", "/api/node"): {"writes": [
        ("/api/node", {"id": "{ID}", "type": "no-such-type", "name": "x"}),
        ("/api/node", {"id": "{ID}", "type": "decision", "name": "x"}),
        ("/api/node", {"id": "{ID}", "type": "epic", "name": "x", "attributes": {"status": 5}})]},
    ("PATCH", "/api/node/{node_id}"): {"writes": [("/api/node/{ID}", {"name": "x"})]},
    ("DELETE", "/api/node/{node_id}"): {"writes": [("/api/node/{ID}", {}), ("/api/node/{ID}?cascade=1", {})]},
    ("POST", "/api/node/{node_id}/status"): {"writes": [("/api/node/{ID}/status", {"status": "done"}),
                                                        ("/api/node/{ID}/status", {"status": "blocked"})]},
    ("POST", "/api/edge"): {"writes": [
        ("/api/edge", {"src": "{ID}", "dst": "{TASK}", "edge_type": "depends_on"}),
        ("/api/edge", {"src": "{TASK}", "dst": "{ID}", "edge_type": "depends_on"}),
        ("/api/edge", {"src": "EPIC-A", "dst": "{ID}", "edge_type": "contains"})]},
    ("DELETE", "/api/edge/{edge_id}"): {"writes": [("/api/edge/{EID}", {})]},
    ("POST", "/api/workitem"): {"writes": [
        ("/api/workitem", {"type": "task", "name": "t", "parent": "{ID}"}),
        ("/api/workitem", {"type": "task", "name": "t", "binding": "{ID}"}),
        ("/api/workitem", {"type": "task", "name": "t", "depends_on": ["{ID}"]}),
        ("/api/workitem", {"type": "epic", "id": "{ID}", "name": "x", "parent": "NOPE"}),
        ("/api/workitem", {"type": "epic", "id": "{ID}", "name": "x", "binding": "NOPE"}),
        ("/api/workitem", {"type": "epic", "id": "{ID}", "name": "x", "assignee": "NOPE"}),
        ("/api/workitem", {"type": "story", "id": "{ID}", "name": "x", "attributes": {"status": 5}}),
        ("/api/workitem", {"type": "task", "id": "{ID}", "name": "x"})]},
    ("PATCH", "/api/workitem/{workitem_id}"): {"writes": [
        ("/api/workitem/{ID}", {"status": "done", "result": "x"}), ("/api/workitem/{ID}", {}),
        ("/api/workitem/{ID}", {"assignee": "u-b"}), ("/api/workitem/{ID}", {"type": "task"}),
        ("/api/workitem/{TASK}", {"parent": "{ID}"}), ("/api/workitem/{TASK}", {"depends_on": ["{ID}"]}),
        ("/api/workitem/{TASK}", {"binding": "{ID}", "replace_binding": True})]},
    ("POST", "/api/workitem/{workitem_id}/acceptance-proposal"): {
        "writes": [("/api/workitem/{ID}/acceptance-proposal", {"acceptance": ["x"]})]},
    ("POST", "/api/workitem/{workitem_id}/acceptance-proposal/{proposal_id}/approve"): {
        "writes": [("/api/workitem/{ID}/acceptance-proposal/{PID}/approve", {})]},
    ("POST", "/api/workitem/{workitem_id}/acceptance-proposal/{proposal_id}/reject"): {
        "writes": [("/api/workitem/{ID}/acceptance-proposal/{PID}/reject", {})]},
    ("POST", "/api/workitem/{workitem_id}/comments"): {"writes": [("/api/workitem/{ID}/comments", {"body": "x"})]},
    ("PATCH", "/api/comment/{comment_id}"): {"writes": [("/api/comment/{CID}", {"body": "x"})]},
    ("DELETE", "/api/comment/{comment_id}"): {"writes": [("/api/comment/{CID}", {})]},
    ("PUT", "/api/node/{node_id}/doc"): {"writes": [
        ("/api/node/{ID}/doc", {"path": "docs/nodes/q/q.md", "content": "x"})]},
    ("DELETE", "/api/node/{node_id}/doc"): {"writes": [("/api/node/{ID}/doc?path=docs/nodes/q/q.md", {})]},
    ("POST", "/api/node/{node_id}/intent"): {"writes": [
        ("/api/node/{ID}/intent", {"slug": "s", "kind": "principle", "title": "t", "statement": "s"})]},
    ("PATCH", "/api/intent/{intent_id}"): {"writes": [("/api/intent/{IID}", {"title": "x"})]},
    ("DELETE", "/api/intent/{intent_id}"): {"writes": [("/api/intent/{IID}", {})]},
    ("PUT", "/api/adrs/{adr_id}"): {"writes": [("/api/adrs/new", {"project": "{ID}", "title": "t"})]},
    ("PUT", "/api/access/node/{node_id}"): {"writes": [("/api/access/node/{ID}", {"grants": ["u-b"]})]},
    ("PUT", "/api/access/project/{project_id}/bindings"): {"writes": [
        ("/api/access/project/{ID}/bindings", {"bindings": [
            {"principal_kind": "user", "principal_id": "u-b", "role": "owner"}]})]},
    ("POST", "/api/workitem/{workitem_id}/audit-read"): {"writes": []},      # G
}

#: Every other /api route, and why no decision can be behind it.
_V0 = "the v0 component table, not `node`"
_ACCOUNT = "accounts and credentials; reads no node"
_CRUNCH = "crunch week's own tables and the system node"
NO_NODE: dict[tuple[str, str], str] = {
    ("GET", "/api/tree"): _V0, ("GET", "/api/summary"): _V0, ("GET", "/api/priority"): _V0,
    ("GET", "/api/goals"): _V0,
    ("GET", "/api/vocabulary"): "types, edges and statuses",
    ("GET", "/api/config"): "settings and the system node",
    ("GET", "/api/adrs/{ref}"): "one ADR record, through the project clause GET /api/adrs is driven with",
    ("GET", "/api/me"): _ACCOUNT, ("GET", "/api/me/agent-credentials"): _ACCOUNT,
    ("GET", "/api/me/github"): _ACCOUNT, ("GET", "/api/me/github/start"): _ACCOUNT,
    ("GET", "/api/me/github/callback"): _ACCOUNT, ("POST", "/api/me/github/unlink"): _ACCOUNT,
    ("POST", "/api/me/agent-credential"): _ACCOUNT, ("POST", "/api/me/agent/{agent}/credential"): _ACCOUNT,
    ("POST", "/api/me/agent-credential/{token_id}/revoke"): _ACCOUNT, ("POST", "/api/me/password"): _ACCOUNT,
    ("GET", "/api/access/groups"): _ACCOUNT, ("POST", "/api/access/groups"): _ACCOUNT,
    ("PUT", "/api/access/groups/{group_id}/members"): _ACCOUNT,
    ("DELETE", "/api/access/groups/{group_id}"): _ACCOUNT,
    ("PUT", "/api/access/github/{user_id}"): _ACCOUNT,
    ("POST", "/api/access/github/{user_id}/refresh"): _ACCOUNT,
    ("GET", "/api/crunch"): _CRUNCH, ("PUT", "/api/crunch"): _CRUNCH, ("POST", "/api/crunch/end"): _CRUNCH,
    ("GET", "/api/crunch/banner"): _CRUNCH,
    ("POST", "/api/setup/answers"): "writes an ADR through PUT /api/adrs's own function",
    ("POST", "/api/setup/adrs/{adr_id}/accept"): "the same",
}


# --------------------------------------------------------------------------- #
#: One event loop for every request. A TestClient makes one per request otherwise, and on
#: Windows each is a loopback TCP connection: this script makes thousands, and once the
#: machine is out of local ports the next one waits for ever.
PORTAL = None


class Caller:
    """One signed-in person or one agent token, sending what each needs to."""

    def __init__(self, name: str, uid: str, username: str, token: bool):
        from fastapi.testclient import TestClient
        self.name, self.csrf = name, None
        self.c = TestClient(app.app, base_url=TEST_ORIGIN, raise_server_exceptions=False)
        self.c.portal = PORTAL
        if token:
            with app.session() as s:
                raw, _ = auth.mint_service_token(s, owner=s.get(AuthUser, uid),
                                                 scopes=["read", "write", "admin"], label=uid)
                s.commit()
            self.c.headers.update({"Authorization": "Bearer " + raw})
        else:
            page = self.c.get("/auth/login")
            csrf = page.text.split('name="csrf_token" value="')[1].split('"')[0]
            self.c.post("/auth/login", data={"username": username, "password": PW, "csrf_token": csrf},
                        headers={"Origin": TEST_ORIGIN}, follow_redirects=False)
            self.csrf = self.c.get("/api/me").json()["csrf_token"]

    def send(self, method: str, url: str, body: dict | None = None):
        if method == "GET":
            return self.c.get(url)
        if self.csrf:
            body = {**(body or {}), "csrf_token": self.csrf}
        return self.c.request(method, url, json=body or {}, headers={"Origin": TEST_ORIGIN})


def mk_user(uid, username, role="member", is_service=False, person=None) -> None:
    with app.session() as s:
        s.add(AuthUser(
            id=uid, subject=username, name=username.title(), role=role, is_service=is_service,
            must_change_password=False, label=username if is_service else None,
            password_hash=None if is_service else passwords.hash_password(PW),
            person_user_id=person, created_at=datetime.now(timezone.utc)))
        s.commit()


def fill(value, subs: dict):
    text = json.dumps(value)
    for k, v in subs.items():
        text = text.replace("{%s}" % k, str(v))
    return json.loads(text)


def fingerprint(did: str) -> list:
    """Everything stored about the decision, to tell whether a refused write left a mark."""
    with app.session() as s:
        n = s.get(Node, did)
        out = [None if n is None else (n.name, n.type, n.body, n.assignee_user_id, n.attributes)]
        for M, col in ((WorkitemResult, "text"), (WorkitemComment, "body"), (AcceptanceCriterion, "text"),
                       (NodeDoc, "content"), (NodeIntent, "title")):
            out.append(sorted(str(getattr(r, col)) for r in s.scalars(select(M).where(M.node_id == did)).all()))
        out.append(sorted((e.src, e.dst, e.edge_type) for e in s.scalars(
            select(Edge).where((Edge.src == did) | (Edge.dst == did))).all()))
        out.append(sorted(e.id for e in s.scalars(select(GraphEvent).where(
            (GraphEvent.node_id == did) | (GraphEvent.related_node_id == did))).all()))
        return out


def file_decision(caller: Caller, **fields) -> str:
    r = caller.send("POST", "/api/workitem", {"type": "decision", "name": f"question {WORD}",
                                              "parent": "STORY-A", **fields})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def read(caller: Caller, did: str) -> dict:
    """What an answer has to say besides the answer: the question its person has read."""
    return {"question_revision": caller.send("GET", f"/api/node/{did}").json()["question_revision"]}


def section_a() -> None:
    print("\n-- A. every /api route has a case --")
    live = {(m, r.path) for r in route_table.live_routes(app.app) if getattr(r, "path", "").startswith("/api")
            for m in (r.methods or ()) if m not in ("HEAD", "OPTIONS")}
    known = set(ROUTES) | set(NO_NODE)
    check("every live /api route is in ROUTES or NO_NODE", live <= known, f"unclassified: {sorted(live - known)}")
    # With the `github_link` feature off its routes are not mounted, so their entries are not stale.
    off = set() if settings.feature_enabled("github_link") else {k for k in known if "/github" in k[1]}
    check("no entry names a route that is gone", known - off <= live, f"stale: {sorted(known - off - live)}")
    check("no route is in both", not set(ROUTES) & set(NO_NODE), str(set(ROUTES) & set(NO_NODE)))


def capture(caller: Caller, subs: dict) -> dict[str, tuple]:
    out = {}
    for spec in ROUTES.values():
        for url in spec.get("other", ()):
            url = fill(url, subs)
            r = caller.send("GET", url)
            out[url] = (r.status_code, r.text)
    return out


def section_b(who: dict, subs: dict, mode: str) -> dict:
    print(f"\n-- B. nothing changes for anybody else ({mode}) --")
    a, bot = who["assignee"], who["agent"]
    outsiders = [who[k] for k in ("other", "other_agent", "loose_agent", "owner", "owner_agent")]
    before = {c.name: capture(c, subs) for c in outsiders}
    health = json.loads(before[who["owner"].name]["/api/health"][1])
    unused = next(w["edge_type"] for w in health["edge_type_warnings"]
                  if w["reason"] == "declared_active_zero_rows")
    cfg = SimpleNamespace(scope="all", model="m", doc_prefix="")
    with app.session() as s:
        indexed = set(reconciler.collect_sources(s, cfg))
    seen_by_a = capture(a, subs)

    did = file_decision(bot, body=f"## Summary\n\n{WORD} background.", labels=[WORD],
                        acceptance=[f"{WORD} criterion"], binding="proj-a",
                        attributes={"options": [{"id": "x", "label": "X"}],
                                    "docs": [{"path": "docs/nodes/q/q.md", "title": "Q",
                                              "kind": "architecture"}]}, depends_on=[subs["TASK2"]])
    steps = [
        bot.send("PATCH", f"/api/workitem/{subs['TASK']}", {"depends_on": [subs["TASK2"], did]}),
        bot.send("POST", f"/api/workitem/{did}/comments", {"body": f"{WORD} comment"}),
        bot.send("PUT", f"/api/node/{did}/doc", {"path": "docs/nodes/q/q.md", "content": f"# {WORD}\n" + " ".join(health["undocumented_assets"]),
                                                 "title": "Q"}),
        bot.send("POST", f"/api/node/{did}/intent", {"slug": "why", "kind": "principle", "title": WORD,
                                                     "statement": f"{WORD} because"}),
        bot.send("POST", f"/api/workitem/{did}/acceptance-proposal", {"acceptance": [f"{WORD} other"]}),
        # The first edge of a type no other edge has, and one of a type nobody declared.
        bot.send("POST", "/api/edge", {"src": did, "dst": subs["TASK2"], "edge_type": unused}),
        bot.send("POST", "/api/edge", {"src": did, "dst": subs["TASK2"], "edge_type": "asks"}),
    ]
    own = json.loads(capture(a, subs)["/api/health"][1])
    check("(setup) its person's health follows it: the types, the documented files",
          health["undocumented_assets"] and not own["undocumented_assets"]
          and "asks" in str(own["edge_type_warnings"])
          and {"edge_type": unused, "reason": "declared_active_zero_rows"} not in own["edge_type_warnings"],
          str(own["edge_type_warnings"])[:200])
    r = bot.send("PUT", "/api/adrs/new", {"project": did, "title": WORD, "prefix": "QQ"})
    check("a decision holds no ADRs, so it takes no prefix", r.status_code == 400
          and r.json().get("error") == "not_a_project", f"{r.status_code} {r.text[:160]}")
    answered = file_decision(a, assignee="u-a")
    steps.append(a.send("PATCH", f"/api/workitem/{answered}", {"status": "done", "result": f"{WORD} yes",
                                                                 **read(a, answered)}))
    dropped = file_decision(a)
    steps.append(a.send("DELETE", f"/api/node/{dropped}?cascade=1"))
    bad = [r.text[:160] for r in steps if r.status_code >= 300]
    check("(setup) three decisions are filed, filled in, one answered and one deleted", not bad, str(bad))

    with app.session() as s:
        check("the retrieval index, and so its status counts, never hold a decision",
              indexed and set(reconciler.collect_sources(s, cfg)) == indexed)

    changed = sum(1 for k, v in capture(a, subs).items() if v != seen_by_a[k])
    check("(setup) the reads can tell: many of them change for the assignee", changed >= 12, str(changed))
    for c in outsiders:
        after = capture(c, subs)
        diff = [u for u, v in after.items() if v != before[c.name][u]]
        show = ""
        if diff:
            x, y = before[c.name][diff[0]][1], after[diff[0]][1]
            i = next((i for i, (p, q) in enumerate(zip(x, y)) if p != q), min(len(x), len(y)))
            show = f"{diff}: …{x[max(0, i - 80):i + 80]}… -> …{y[max(0, i - 80):i + 120]}…"
        check(f"{c.name}: all {len(after)} reads are the same bytes as before", not diff, show)

    with app.session() as s:
        ids = {"ID": did, "ANSWERED": answered, "DROPPED": dropped,
               "CID": s.scalar(select(WorkitemComment.id).where(WorkitemComment.node_id == did)),
               "IID": s.scalar(select(NodeIntent.id).where(NodeIntent.node_id == did)),
               "EID": s.scalar(select(Edge.id).where(Edge.dst == did, Edge.edge_type == "contains"))}
    ids["PID"] = a.send("GET", f"/api/workitem/{did}/acceptance-proposal").json()["pending"]["id"]
    return ids


def section_c(who: dict, subs: dict, ids: dict, mode: str) -> None:
    print(f"\n-- C. a hidden id is a missing id ({mode}) --")
    never = {"ID": MISSING, "CID": MISSING_N, "IID": MISSING_N, "EID": MISSING_N, "PID": MISSING_N}
    mark = fingerprint(ids["ID"])
    task = fingerprint(subs["TASK"])
    for key in ("other", "other_agent", "loose_agent", "owner", "owner_agent"):
        c, wrong, n = who[key], [], 0
        for (method, path), spec in ROUTES.items():
            cases = [(u, None) for u in spec.get("by_id", ())] + list(spec.get("writes", ()))
            for url, body in cases:
                got = []
                for sub in (ids, never):
                    m = {**subs, **{k: sub[k] for k in never}}
                    r = c.send(method, fill(url, m), fill(body, m) if body is not None else None)
                    text = r.text
                    for k in never:
                        if "{%s}" % k in url + json.dumps(body):
                            text = text.replace(str(sub[k]), f"<{k}>")
                    got.append((r.status_code, text))
                n += 1
                if got[0] != got[1] or WORD in got[0][1] or (method != "GET" and got[0][0] < 400):
                    wrong.append((method, url, got))
        check(f"{c.name}: {n} requests answer as for an id that never was", not wrong, str(wrong)[:600])
    check("the decision and all it holds are as they were", fingerprint(ids["ID"]) == mark,
          f"{mark} -> {fingerprint(ids['ID'])}")
    check("  ...and so is the task they tried to tie to it", fingerprint(subs["TASK"]) == task)

    owner = who["owner"]
    gone = owner.send("POST", "/api/workitem", {"type": "task", "name": "x", "parent": "STORY-A"}).json()["id"]
    owner.send("DELETE", f"/api/node/{gone}?cascade=1")
    for key in ("other", "other_agent", "loose_agent", "owner", "owner_agent"):
        for url, body in (("/api/node", {"type": "service", "name": "x"}),
                          ("/api/workitem", {"type": "epic", "name": "x"})):
            got = [who[key].send("POST", url, {**body, "id": i}) for i in (ids["ID"], ids["DROPPED"], gone)]
            texts = {r.text.replace(i, "X") for r, i in zip(got, (ids["ID"], ids["DROPPED"], gone))}
            check(f"{who[key].name}, POST {url}: one refusal for its id, a deleted decision's and a deleted task's",
                  {r.status_code for r in got} in ({409}, {403}) and len(texts) == 1, str(texts))

    topic = setup_guide.load_question_set()["topics"][0]
    answers = {q["id"]: {"text": "x", "choice": lambda q=q: q["options"][0]["value"],
                         "multi": lambda q=q: [q["options"][0]["value"]]}[q["type"]] for q in topic["questions"]}
    answers = {k: v() if callable(v) else v for k, v in answers.items()}
    mine = file_decision(owner, name="the owner's own")
    for label, pid, want in (("somebody else's decision", ids["ID"], 404), ("an id that never was", MISSING, 404),
                             ("their own decision", mine, 400)):
        r = owner.send("POST", "/api/setup/answers", {"topic": topic["id"], "answers": answers, "project": pid})
        check(f"an owner cannot record a setup answer on {label}", r.status_code == want, f"{r.status_code} {r.text[:160]}")
    check("  ...so the guide's state names none", mine not in owner.send("GET", "/api/setup").text)
    owner.send("DELETE", f"/api/node/{mine}?cascade=1")


def section_d(who: dict, subs: dict, ids: dict, mode: str) -> None:
    print(f"\n-- D. its person and their agent read it ({mode}) --")
    skip = {"/api/adrs?project={ID}"}
    for key in ("assignee", "agent"):
        c, wrong = who[key], []
        for (method, path), spec in ROUTES.items():
            for url in spec.get("by_id", ()):
                r = c.send("GET", fill(url, {**subs, **ids}))
                if r.status_code != 200 and url not in skip:
                    wrong.append((url, r.status_code, r.text[:120]))
        check(f"{c.name}: every read by id is a 200", not wrong, str(wrong))
        lst = c.send("GET", "/api/workitems?type=decision").json()
        check(f"{c.name}: both are listed, and counted",
              {i["id"] for i in lst["items"]} == {ids["ID"], ids["ANSWERED"]} and lst["total"] == 2, str(lst["total"]))
        deps = c.send("GET", f"/api/node/{subs['TASK']}").json()["dependencies"]
        check(f"{c.name}: the waiting task names the decision it waits on",
              ids["ID"] in [d["id"] for d in deps], str(deps))
        hits = c.send("GET", f"/api/search?q={WORD}").json()
        check(f"{c.name}: search finds it", ids["ID"] in json.dumps(hits), str(hits)[:120])
        ppl = c.send("GET", f"/api/people?for={ids['ID']}").json()["people"]
        check(f"{c.name}: the picker still offers the others it can be handed to",
              {"u-a", "u-b"} <= {p["id"] for p in ppl}, str(ppl))


def section_e(who: dict, subs: dict, ids: dict, mode: str) -> None:
    print(f"\n-- E. only its assignee, in person, answers ({mode}) --")
    a, bot = who["assignee"], who["agent"]
    paths = [
        ("PATCH status done", "PATCH", "/api/workitem/{ID}", {"status": "done"}),
        ("PATCH status cancelled", "PATCH", "/api/workitem/{ID}", {"status": "cancelled"}),
        ("PATCH result", "PATCH", "/api/workitem/{ID}", {"result": "yes"}),
        ("PATCH attributes.status", "PATCH", "/api/workitem/{ID}", {"attributes": {"status": "done"}}),
        ("the status route", "POST", "/api/node/{ID}/status", {"status": "done"}),
        ("PATCH /api/node attributes.status", "PATCH", "/api/node/{ID}", {"attributes": {"status": "done"}}),
        ("DELETE", "DELETE", "/api/node/{ID}?cascade=1", {}),
    ]
    for label, method, url, body in paths:
        did = file_decision(bot)
        u = fill(url, {"ID": did})
        mark = fingerprint(did)
        r = bot.send(method, u, body)
        check(f"{label}: the assignee's agent is refused (403) and changes nothing",
              r.status_code == 403 and r.json().get("error") == "decision_needs_a_person"
              and fingerprint(did) == mark, f"{r.status_code} {r.text[:160]}")
        if method != "DELETE":
            for rev, code, error in ((None, 400, "question_revision_required"), ("0" * 16, 409, "question_changed")):
                r = a.send(method, u, body if rev is None else {**body, "question_revision": rev})
                check(f"{label}: the assignee {'names no' if rev is None else 'names another'} revision: {code}, "
                      f"and nothing changes", (r.status_code, r.json().get("error")) == (code, error)
                      and fingerprint(did) == mark, f"{r.status_code} {r.text[:160]}")
            body = {**body, **read(a, did)}
        r = a.send(method, u, body)
        check(f"{label}: the assignee in person may", r.status_code == 200, f"{r.status_code} {r.text[:160]}")
    for label, extra in (("status done", {"status": "done"}), ("status cancelled", {"status": "cancelled"}),
                         ("attributes.status", {"attributes": {"status": "done"}}), ("a result", {"result": "yes"})):
        r = bot.send("POST", "/api/workitem", {"type": "decision", "name": "q", "parent": "STORY-A", **extra})
        check(f"create with {label}: an agent cannot file one already answered", r.status_code == 403,
              f"{r.status_code} {r.text[:120]}")
        r = a.send("POST", "/api/workitem", {"type": "decision", "name": "q", "parent": "STORY-A",
                                             "assignee": "u-b", **extra})
        check(f"  ...nor a person for somebody else ({label})", r.status_code == 403, f"{r.status_code} {r.text[:120]}")

    did = file_decision(bot)
    a.send("PATCH", f"/api/workitem/{did}", {"status": "done", "result": "the answer", **read(a, did)})
    for label, body in (("reopening it", {"status": "pending"}), ("rewriting the answer", {"result": "other"}),
                        ("clearing the answer", {"result": None}),
                        ("the same status again", {"status": "done"}),
                        ("reopening through attributes", {"attributes": {"status": "pending"}})):
        r = bot.send("PATCH", f"/api/workitem/{did}", body)
        check(f"answered, {label}: refused to the agent", r.status_code == 403, f"{r.status_code} {r.text[:120]}")
    r = bot.send("PATCH", f"/api/workitem/{ids['ID']}", {"status": "pending", "summary": "clearer"})
    check("an agent may edit a waiting decision's text", r.status_code == 200, r.text[:120])
    mark = fingerprint(ids["ID"])
    r = bot.send("PATCH", f"/api/workitem/{ids['ID']}", {"assignee": "u-b"})
    check("...and may not hand it to somebody else", r.status_code == 403
          and r.json().get("error") == "decision_needs_a_person" and fingerprint(ids["ID"]) == mark, r.text[:160])
    r = bot.send("PATCH", f"/api/workitem/{ids['ID']}", {"assignee": "u-a"})
    check("...naming the assignee it has is no change", r.status_code == 200, r.text[:120])

    # Asked one way, read, changed, answered: the answer is not taken. Then read again.
    did = file_decision(bot, acceptance=["c"], attributes={
        "options": [{"id": "x", "label": "Keep it"}], "docs": [{"path": "docs/nodes/q/q.md", "title": "Q"}]})
    w, n = f"/api/workitem/{did}", f"/api/node/{did}"
    put = {"path": "docs/nodes/q/q.md", "content": "one"}
    seen = read(a, did)
    check("reading it twice gives one revision", read(a, did) == seen == read(bot, did))
    for what, method, url, body in (
            ("name", "PATCH", w, {"name": "x"}), ("body", "PATCH", w, {"body": "x"}),
            ("options", "PATCH", n, {"attributes": {"status": "pending", "options": [{"id": "x", "label": "Drop it"}]}}),
            ("a document", "PUT", n + "/doc", put), ("the document's text", "PUT", n + "/doc", {**put, "content": "two"}),
            ("an intent", "POST", n + "/intent", {"slug": "w", "kind": "principle", "title": "t", "statement": "s"}),
            ("what it waits on", "PATCH", w, {"depends_on": [subs["TASK2"]]}),
            ("a binding edge", "POST", "/api/edge", {"src": did, "dst": "proj-a", "edge_type": "works_on"})):
        r = bot.send(method, url, body)
        mark = fingerprint(did)
        got = [a.send("PATCH", w, {"status": "done", "result": "yes", **seen}),
               a.send("POST", n + "/status", {"status": "done", **seen})]
        check(f"{what} changed after it was read: 409, read it again, nothing saved", r.status_code < 300
              and all(g.status_code == 409 and g.json()["error"] == "question_changed" for g in got)
              and fingerprint(did) == mark, f"{r.status_code} {[g.text[:120] for g in got]}")
        seen = read(a, did)
    a.send("PATCH", f"/api/workitem/{subs['TASK3']}", {"depends_on": [subs["TASK"], did]})
    a.send("POST", w + "/comments", {"body": "thinking"})
    r = a.send("PATCH", w, {"status": "done", "result": "yes", **seen})
    check("a comment and work that waits for it are not the question: answered", r.status_code == 200, r.text[:160])
    r = a.send("PATCH", f"/api/workitem/{subs['TASK3']}", {"name": "last", "question_revision": "x"})
    check("on any other item the field is named as not read", r.status_code == 200
          and [x["field"] for x in r.json().get("warnings", [])] == ["question_revision"]
          and "question_revision" not in {k for k in r.json() if k != "warnings"}, str(r.json().get("warnings")))

    # An edit that is under way when the answer comes: the answer waits for it, and is refused.
    did = file_decision(bot)
    seen = read(a, did)
    with app.session() as s, ThreadPoolExecutor(1) as pool:
        row = s.scalar(select(Node).where(Node.id == did).with_for_update())
        row.name = "changed meanwhile"
        s.flush()
        later = pool.submit(a.send, "PATCH", f"/api/workitem/{did}", {"status": "done", "result": "yes", **seen})
        time.sleep(1)
        waited = not later.done()
        s.commit()
        r = later.result(timeout=30)
    check("an edit under way when the answer arrives: the answer waits, then 409", waited and r.status_code == 409
          and r.json().get("error") == "question_changed", f"waited={waited} {r.status_code} {r.text[:120]}")

    # Answered: the question stays as it was asked.
    did = file_decision(bot, acceptance=["c"], attributes={
        "options": [{"id": "x", "label": "Keep it"}], "docs": [{"path": "docs/nodes/q/q.md", "title": "Q"}]})
    bot.send("PUT", f"/api/node/{did}/doc", {"path": "docs/nodes/q/q.md", "content": "asked"})
    iid = bot.send("POST", f"/api/node/{did}/intent", {"slug": "why", "kind": "principle", "title": "t",
                                                       "statement": "s"}).json()["id"]
    with app.session() as s:
        eid = s.scalar(select(Edge.id).where(Edge.dst == did, Edge.edge_type == "contains"))
    w, n, t2 = f"/api/workitem/{did}", f"/api/node/{did}", subs["TASK2"]
    opts = {"options": [{"id": "x", "label": "Drop it"}]}
    writes = [("PATCH", w, b) for b in (
        {"name": "x"}, {"body": "x"}, {"summary": "x"}, {"labels": ["x"]}, {"assignee": "u-b"},
        {"parent": "EPIC-A"}, {"binding": "proj-a"}, {"depends_on": [t2]}, {"result": "other"},
        {"attributes": {**opts, "status": "done"}}, {"status": "done"}, {"status": "cancelled"},
        {"status": "done", "name": "x"}, {"acceptance": ["x"]})] + [
        ("PATCH", n, {"name": "x"}), ("PATCH", n, {"attributes": {**opts, "status": "done"}}),
        ("POST", n + "/status", {"status": "done"}), ("POST", n + "/status", {"status": "cancelled"}),
        ("PUT", n + "/doc", {"path": "docs/nodes/q/q.md", "content": "x"}),
        ("DELETE", n + "/doc?path=docs/nodes/q/q.md", {}),
        ("POST", n + "/intent", {"slug": "b", "kind": "principle", "title": "t", "statement": "s"}),
        ("PATCH", f"/api/intent/{iid}", {"title": "x"}), ("DELETE", f"/api/intent/{iid}", {}),
        ("POST", w + "/acceptance-proposal", {"acceptance": ["x"]}),
        ("POST", "/api/edge", {"src": did, "dst": "proj-a", "edge_type": "works_on"}),
        ("POST", "/api/edge", {"src": did, "dst": t2, "edge_type": "depends_on"}),
        ("POST", "/api/edge", {"src": "EPIC-A", "dst": did, "edge_type": "contains"}),
        ("DELETE", f"/api/edge/{eid}", {})]
    for how, answer in (("answered", {"status": "done", "result": "the answer"}),
                        ("answered, not yet closed", {"result": "the answer"}),
                        ("cancelled", {"status": "cancelled"})):
        r = a.send("PATCH", w, {**answer, **read(a, did)})
        mark = fingerprint(did)
        for c in (bot, a):
            wrong = []
            for method, url, body in writes:
                if how == "answered, not yet closed" and set(body) == {"status"} and c is a:
                    continue   # closing it is the next step, below
                got = c.send(method, url, body)
                ok = (got.status_code == 409 and got.json().get("error") == "decision_answered") \
                    or (c is bot and got.status_code == 403)
                if not ok or fingerprint(did) != mark:
                    wrong.append((method, url, body, got.status_code, got.text[:120]))
                    break
            check(f"{how}: {c.name} changes nothing about it on any route", r.status_code == 200 and not wrong,
                  str(wrong)[:400])
        if how == "answered, not yet closed":
            r = a.send("PATCH", w, {"status": "done", **read(a, did)})
            check("...closing it keeps the answer", r.status_code == 200 and r.json()["result"] == "the answer",
                  r.text[:160])
        r = a.send("PATCH", w, {"status": "pending"})
        check(f"{how}: its assignee reopens it, and the answer goes", r.status_code == 200
              and r.json()["status"] == "pending" and r.json()["result"] is None, r.text[:200])
        r = bot.send("PATCH", w, {"name": f"asked again, {how}"})
        check("...and an agent edits it again", r.status_code == 200, r.text[:120])

    for label, method, url, body in (
            ("the status route", "POST", n + "/status", {"status": "pending"}),
            ("PATCH /api/node", "PATCH", n, {"attributes": {**opts, "status": "pending"}}),
            ("a PATCH that also rewrites it", "PATCH", w, {"status": "pending", "name": "new question"})):
        a.send("PATCH", w, {"status": "done", "result": "the answer", **read(a, did)})
        r = a.send(method, url, body)
        g = a.send("GET", n).json()
        check(f"reopening through {label} removes the answer too", r.status_code == 200
              and (g["status"], g["result"]) == ("pending", None), f"{r.status_code} {str(g)[:160]}")

    a.send("PATCH", w, {"status": "done", "result": "the answer", **read(a, did)})
    r = bot.send("POST", w + "/comments", {"body": "noted"})
    r2 = bot.send("PATCH", f"/api/workitem/{subs['TASK3']}", {"depends_on": [subs["TASK"], did]})
    check("answered, it can still be commented on and waited for", (r.status_code, r2.status_code) == (201, 200),
          f"{r.status_code} {r.text[:120]} {r2.status_code} {r2.text[:120]}")
    check("...and deleted by its assignee", a.send("DELETE", n + "?cascade=1").status_code == 200)


def section_f(who: dict, subs: dict, mode: str) -> None:
    print(f"\n-- F. handing it on ({mode}) --")
    a, bot, b, b_bot, owner = (who[k] for k in ("assignee", "agent", "other", "other_agent", "owner"))
    r = bot.send("POST", "/api/workitem", {"type": "decision", "name": "for b", "parent": "STORY-A",
                                           "assignee": "u-b", "body": WORD})
    did = r.json()["id"]
    check("filed for somebody else: the answer is a receipt, id and no content",
          r.status_code == 201 and r.json().get("visible") is False and "for b" not in r.text
          and WORD not in r.text, r.text[:200])
    check("  ...the person who filed it, and the agent, no longer see it",
          a.send("GET", f"/api/node/{did}").status_code == bot.send("GET", f"/api/node/{did}").status_code == 404)
    check("  ...its assignee and their agent do",
          b.send("GET", f"/api/node/{did}").status_code == b_bot.send("GET", f"/api/node/{did}").status_code == 200)

    r = b.send("PATCH", f"/api/workitem/{did}", {"assignee": "u-a"})
    check("reassigned: the one who handed it on gets the receipt, and then a 404",
          r.status_code == 200 and r.json().get("visible") is False and WORD not in r.text
          and b.send("GET", f"/api/node/{did}").status_code == 404, r.text[:200])
    ev = a.send("GET", f"/api/events?node_id={did}").json()
    check("  ...and the new assignee reads its whole history", {"node.create", "node.assignee"}
          <= {e["action"] for e in ev["items"]}, str(ev["total"]))
    check("  ...and answers it", a.send("PATCH", f"/api/workitem/{did}", {"status": "done", **read(a, did)}).status_code == 200)

    # A parent somebody else deletes: they are not told, and the decision stays.
    r = owner.send("POST", "/api/workitem", {"type": "task", "name": "short-lived", "parent": "STORY-A"})
    tid = r.json()["id"]
    did = file_decision(bot, parent=tid)
    r = owner.send("DELETE", f"/api/node/{tid}")
    n = owner.send("DELETE", f"/api/node/{tid}?cascade=1") if r.status_code == 409 else None
    check("deleting its parent: the refusal and the result count the one edge the owner sees",
          r.status_code == 409 and r.json()["edge_count"] == 1 and n.status_code == 200
          and n.json() == {"deleted": tid, "edges_deleted": 1}, f"{r.text[:160]} {n.text if n else ''}")
    ev = owner.send("GET", "/api/events?action=node.delete&page_size=1").json()["items"][0]
    check("  ...and so does the event", ev["entity_id"] == tid and ev["detail"]["edges_deleted"] == 1, str(ev["detail"]))
    r = a.send("GET", f"/api/node/{did}")
    check("  ...the decision is still its person's to read and answer", r.status_code == 200
          and r.json()["parents"] == []
          and a.send("PATCH", f"/api/workitem/{did}", {"status": "done", **read(a, did)}).status_code == 200, r.text[:160])
    check("  ...and is in neither access listing", did not in owner.send("GET", "/api/access").text
          and did not in owner.send("GET", "/api/access/projects").text)
    check("  ...nor in the account log", did not in owner.send("GET", "/api/auth-events?page_size=200").text)

    # Where the assignee could not answer.
    with app.session() as s:
        s.add(NodeVisibility(node_id="proj-p", visibility="private"))
        s.add(NodeGrant(node_id="proj-p", user_id="u-a"))
        s.commit()
    r = bot.send("POST", "/api/workitem", {"type": "decision", "name": "q", "parent": "STORY-P", "assignee": "u-b"})
    check("for somebody who cannot read the parent: 400 assignee_cannot_answer", r.status_code == 400
          and r.json().get("error") == "assignee_cannot_answer", f"{r.status_code} {r.text[:160]}")
    did = file_decision(bot, parent="STORY-P")
    r = a.send("PATCH", f"/api/workitem/{did}", {"assignee": "u-b"})
    check("  ...reassigning to them: the same, and nothing moved", r.status_code == 400
          and r.json().get("error") == "assignee_cannot_answer"
          and a.send("GET", f"/api/node/{did}").json()["assignee"]["id"] == "u-a", f"{r.status_code} {r.text[:160]}")
    # An object the agent was given and its person was not: no way of tying a decision to it.
    with app.session() as s:
        s.execute(delete(NodeGrant))
        s.add(NodeGrant(node_id="proj-p", user_id="u-a-bot"))
        s.commit()
    did = file_decision(bot)
    for label, method, url, body in (
            ("PATCH binding", "PATCH", f"/api/workitem/{did}", {"binding": "proj-p"}),
            ("POST /api/edge works_on", "POST", "/api/edge", {"src": did, "dst": "proj-p", "edge_type": "works_on"})):
        mark = fingerprint(did)
        r = bot.send(method, url, body)
        check(f"{label} out of its assignee's sight: refused, and they still read it",
              (r.status_code, r.json().get("error")) in ((400, "assignee_cannot_answer"), (404, "unknown_node"),
                                                         (404, "unknown_binding"))
              and fingerprint(did) == mark and a.send("GET", f"/api/node/{did}").status_code == 200,
              f"{r.status_code} {r.text[:160]}")
    with app.session() as s:
        s.execute(delete(NodeVisibility))
        s.execute(delete(NodeGrant))
        s.commit()

    # A disabled assignee: the decision waits, hidden, and comes back with the account.
    did = file_decision(bot, assignee="u-b")
    with app.session() as s:
        s.get(AuthUser, "u-b").disabled_at = datetime.now(timezone.utc)
        s.commit()
    codes = [who[k].send("GET", f"/api/node/{did}").status_code for k in ("assignee", "agent", "owner", "owner_agent")]
    check("a disabled assignee's decision is shown to nobody else", codes == [404] * 4, str(codes))
    with app.session() as s:
        s.get(AuthUser, "u-b").disabled_at = None
        s.get(Node, did).assignee_user_id = None
        s.commit()
    codes = [c.send("GET", f"/api/node/{did}").status_code for c in who.values()]
    check("one with no assignee is shown to nobody", codes == [404] * len(codes), str(codes))


def section_g(who: dict, ids: dict, mode: str) -> None:
    print(f"\n-- G. the audit read ({mode}) --")
    did, url = ids["ID"], f"/api/workitem/{ids['ID']}/audit-read"
    mark = fingerprint(did)
    for key in ("other", "other_agent", "loose_agent", "owner_agent", "agent", "assignee"):
        r = who[key].send("POST", url, {"purpose": "curious"})
        r0 = who[key].send("POST", url.replace(did, MISSING), {"purpose": "curious"})
        check(f"{who[key].name}: refused (403), the same for an id that never was",
              r.status_code == 403 and (r0.status_code, r0.text) == (403, r.text), f"{r.status_code} {r.text[:120]}")
    owner = who["owner"]
    for purpose in ("", "   ", "x" * 1001):
        r = owner.send("POST", url, {"purpose": purpose})
        check(f"an owner without a usable purpose ({len(purpose)} characters): 400", r.status_code == 400
              and r.json().get("field") == "purpose", r.text[:120])
    check("  ...and nothing was recorded for any refusal", fingerprint(did) == mark)
    r = owner.send("POST", url, {"purpose": "quarterly review"})
    check("an owner in person, with a purpose, reads it", r.status_code == 200 and r.json()["id"] == did
          and WORD in r.text, r.text[:160])
    for c in (who["assignee"], who["agent"]):
        ev = c.send("GET", f"/api/events?node_id={did}&action=node.decision.audit_read").json()["items"]
        check(f"{c.name}: sees who read it and why", len(ev) == 1 and ev[0]["actor"]["user_id"] == "u-o"
              and ev[0]["detail"] == {"purpose": "quarterly review"}, str(ev)[:200])
    check("the owner still cannot read it anywhere else", owner.send("GET", f"/api/node/{did}").status_code == 404
          and WORD not in owner.send("GET", "/api/audit/export").text)
    r = owner.send("POST", "/api/workitem/STORY-A/audit-read", {"purpose": "x"})
    check("an id that is not a decision: 404", r.status_code == 404, r.text[:120])

    # An agent read of the decision is audited as before; the export keeps the id from the owner.
    audit_log.READS_ENABLED = True
    try:
        who["agent"].send("GET", f"/api/node/{did}")
        who["agent"].send("GET", "/api/workitems?page_size=200")
    finally:
        audit_log.READS_ENABLED = False
    for c in (owner, who["owner_agent"]):
        lines = [json.loads(x) for x in c.send("GET", "/api/audit/export?kinds=audit_read").text.splitlines()]
        check(f"{c.name}: the exported agent reads name the rest and not the decision",
              any("STORY-A" in x["node_ids"] for x in lines)
              and not any(did in x["node_ids"] or not x["node_ids"] for x in lines), str(lines)[:200])


def world() -> None:
    """Each mode starts from an empty graph with two projects."""
    with app.session() as s:
        for M in (Edge, WorkitemComment, WorkitemResult, AcceptanceCriterion, NodeDoc, NodeIntent,
                  AcceptanceProposal, GraphEvent, AuditRead, ProjectRoleBinding, Node):
            s.execute(delete(M))
        s.commit()
        for nid in ("proj-a", "proj-p"):
            s.add(Node(id=nid, type="project", name=nid, attributes={}, attention_count=0, completion=0.0,
                       origin="atlas"))
        s.commit()
        if rbac.enabled():
            # Deleting anything takes `maintainer`, a decision included.
            for uid, role in (("u-a", "maintainer"), ("u-b", "editor")):
                s.add(ProjectRoleBinding(project_id="proj-a", principal_kind="user", principal_id=uid, role=role))
            s.commit()


def run(mode: str, users: dict) -> None:
    world()
    who = {k: Caller(name, uid, username, token) for k, (name, uid, username, token) in users.items()}
    owner = who["owner"]
    ids = {}
    for key, body in (
            ("EPIC", {"type": "epic", "id": "EPIC-A", "name": "epic", "binding": "proj-a"}),
            ("STORY", {"type": "story", "id": "STORY-A", "name": "story", "parent": "EPIC-A"}),
            ("STORYP", {"type": "story", "id": "STORY-P", "name": "p", "binding": "proj-p"}),
            ("TASK2", {"type": "task", "name": "first", "parent": "STORY-A"}),
            ("TASK", {"type": "task", "name": "waits", "parent": "STORY-A"}),
            ("TASK3", {"type": "task", "name": "last", "parent": "STORY-A"})):
        r = owner.send("POST", "/api/workitem", body)
        assert r.status_code == 201, r.text
        ids[key] = r.json()["id"]
    owner.send("PATCH", f"/api/workitem/{ids['TASK']}", {"depends_on": [ids["TASK2"]]})
    owner.send("PATCH", f"/api/workitem/{ids['TASK3']}", {"depends_on": [ids["TASK"]]})
    for c in who.values():
        c.send("GET", "/api/me")          # every credential has been used once
    d = section_b(who, ids, mode)
    section_c(who, ids, d, mode)
    section_d(who, ids, d, mode)
    section_e(who, ids, d, mode)
    section_f(who, ids, mode)
    section_g(who, d, mode)


def main() -> int:
    global PORTAL
    with start_blocking_portal() as PORTAL:
        return verify()


def verify() -> int:
    app.startup()
    users = {
        "assignee": ("the assignee", "u-a", "avery", False),
        "agent": ("the assignee's agent", "u-a-bot", "bot-avery", True),
        "other": ("another person", "u-b", "blake", False),
        "other_agent": ("another person's agent", "u-b-bot", "bot-blake", True),
        "loose_agent": ("an unlinked agent", "u-x-bot", "bot-loose", True),
        "owner": ("an instance owner", "u-o", "olive", False),
        "owner_agent": ("the owner's agent", "u-o-bot", "bot-olive", True),
    }
    person = {"u-a-bot": "u-a", "u-b-bot": "u-b", "u-o-bot": "u-o"}
    for _, uid, username, token in users.values():
        mk_user(uid, username, "owner" if uid == "u-o" else "member", token, person.get(uid))
    section_a()
    base = dataclasses.replace(rbac.SETTINGS, default_project_visibility="shared", shared_project_role="editor",
                               instance_admin_implicit_project_owner=True)
    for mode, cfg in (("RBAC off", dataclasses.replace(base, mode="off")),
                      ("RBAC on", dataclasses.replace(base, mode="projects")),
                      ("RBAC on, private by default", dataclasses.replace(
                          base, mode="projects", default_project_visibility="private"))):
        prev = rbac.use(cfg)
        try:
            run(mode, users)
        finally:
            rbac.use(prev)

    print("\n" + ("ALL PASS" if not failures else f"{len(failures)} FAILURE(S): {failures}"))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
