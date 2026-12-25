"""
STORY-oss-11 / ADR 0041 §1 and §3: with `ATLAS_RBAC=projects`, a project is
sealed from an account that holds no role on it, on every read path — and two
claims about what that took.

Configuration: an organisation install's (`ATLAS_RBAC=projects`,
`ATLAS_DEFAULT_PROJECT_VISIBILITY=private`, `ATLAS_SHARED_PROJECT_ROLE=viewer`),
set before `app` is imported, as a deployment would.

  A. ISOLATION over the API. Two private projects, iso-a and iso-b; Ann is
     `editor` of A, Ben of B. Project A holds a capability, a bound task, a
     served document, an intent, an ADR and graph events, all carrying one
     unusual word. For Ben every one of them is ABSENT: `GET /api/node/{id}`,
     `/structure` and `/doc` 404 exactly like an id that never existed;
     `/api/search` (atlas_node_search) and `/api/workitems?q=` (atlas_search)
     return no hit and a `total` that does not count them; `/api/graph/outline`
     and `/api/graph/tree` do not list them; `/api/events` serves none of A's
     events and its `total` does not move when A changes; `/api/intents` and
     `/api/adrs` (list and get) hide A's. Ann sees every one — the control that
     makes Ben's empty answers mean something.
  B. INHERITED, NOT WRITTEN. The ADR registry and search filter through
     `_visible_node_ids` and contain no RBAC code (asserted on their source),
     and flipping RBAC off in process makes Ben's ADR read succeed: their
     isolation is the resolver's, which is what "one resolver" promised.
  C. SHARED BY DEFAULT IS TODAY'S REACH (board criterion 4). With every other
     setting at its default (`shared`, `editor`, implicit owner), RBAC on gives
     every principal of today's model exactly the visible set it has today
     (against the frozen oracle), and the same write reach; the two expected
     differences are DELETE, which now needs `maintainer` (ADR 0041 Adoption
     §3), and a grant on a LINKED agent that its person does not hold, which
     adds nothing (rbac.py header §4). Both are asserted rather than hidden.

  D. LINKS ACROSS THE SEAL. Ben's task is linked to A's nodes in every
     direction. `GET /api/node/{id}` and the create and PATCH responses name
     only the ends he may see, with nothing said about the rest, for his session
     and his agent; the instance owner reads them all. A PATCH of `depends_on`
     from Ben replaces the edges he can see and keeps the one he cannot.

  E. HEALTH NAMES ONLY WHAT THE CALLER SEES. With a lowercase name and an
     undeclared edge pair in each project, `GET /api/health` names Ben's own to
     Ben and his agent and both to the instance owner, and counts for Ben only
     the edges he may see. `token_warnings` names a person's own agents, an
     agent itself, and everything to the owner and the owner's admin-scoped
     agent.

  F. AN ANSWER DOES NOT DEPEND ON WHAT THE CALLER CANNOT SEE. Ben's health
     warnings are the same before and after A gains an undeclared edge type, a
     first row of a declared one and an architecture document naming the board's
     files. A create or an ADR write that is refused anyway is refused in the
     same words whether or not the id or the prefix is A's. An instance owner
     with no role on A reads of a setup answer recorded there only that it exists.

    python verify_project_isolation.py
"""
from __future__ import annotations

import base64
import json
import os
import sys
import tempfile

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
os.environ.pop("ATLAS_INSTANCE_ADMIN_IMPLICIT_PROJECT_OWNER", None)

import dataclasses  # noqa: E402

from sqlalchemy import select  # noqa: E402

import app  # noqa: E402
from models_graph import Node, NodeDoc  # noqa: E402
import deps  # noqa: E402
import rbac  # noqa: E402
import settings  # noqa: E402
from rbac_testkit import (  # noqa: E402
    acting, bind, build_today_model, check, client, finish, mint, mk_edge, mk_node, mk_user,
    oracle_visible, resolver, sign_in,
)

WORD = "zirconquartz"
OWNER, ANN, BEN = "u-iso-owner", "u-iso-ann", "u-iso-ben"
A_IDS = ("iso-a", "iso-a-cap", "iso-a-epic")
DOC = "docs/nodes/iso-a-cap/notes.md"


def build() -> dict:
    mk_user(OWNER, "iso-owner", "owner")
    mk_user(ANN, "iso-ann")
    mk_user(BEN, "iso-ben")
    with app.session() as s:
        mk_node(s, "iso-a", "project", f"Project A {WORD}")
        mk_node(s, "iso-a-cap", "capability", f"Capability {WORD}",
                summary=f"the {WORD} capability", attributes={"docs": [{"path": DOC, "kind": "architecture",
                                                                 "title": "Notes"}]})
        mk_node(s, "iso-b", "project", "Project B")
        mk_node(s, "iso-b-cap", "capability", "Capability B")
        s.flush()
        mk_edge(s, "iso-a", "iso-a-cap")
        mk_edge(s, "iso-b", "iso-b-cap")
        s.commit()
    bind("iso-a", "user", ANN, "editor")
    bind("iso-b", "user", BEN, "editor")

    owner, ocsrf = sign_in("iso-owner")
    out = {}
    r = owner.put(f"/api/node/iso-a-cap/doc", json={"path": DOC, "content": f"# Notes\n\n{WORD} lives here.",
                                                     "csrf_token": ocsrf})
    check("setup: the owner (implicit project owner) writes A's document", r.status_code in (200, 201),
          f"{r.status_code} {r.text[:160]}")
    r = owner.post("/api/workitem", json={"type": "task", "name": f"Task {WORD}", "binding": "iso-a-cap",
                                          "csrf_token": ocsrf})
    check("setup: a task bound to A's capability", r.status_code == 201, f"{r.status_code} {r.text[:160]}")
    out["task"] = r.json().get("id")
    r = owner.post("/api/workitem", json={"type": "epic", "id": "iso-a-epic", "name": f"Epic {WORD}",
                                          "binding": "iso-a", "csrf_token": ocsrf})
    check("setup: an epic bound to A", r.status_code == 201, f"{r.status_code} {r.text[:160]}")
    r = owner.post("/api/node/iso-a-cap/intent", json={"slug": "iso-intent", "kind": "principle",
                                                      "title": f"Intent {WORD}", "statement": WORD,
                                                      "csrf_token": ocsrf})
    check("setup: an intent on A", r.status_code == 201, f"{r.status_code} {r.text[:160]}")
    r = owner.put("/api/adrs/new", json={"project": "iso-a", "title": f"Decision {WORD}", "prefix": "ISA",
                                         "content": f"# Decision\n\n{WORD}", "csrf_token": ocsrf})
    check("setup: an ADR in A", r.status_code in (200, 201), f"{r.status_code} {r.text[:160]}")
    out["adr"] = (r.json() or {}).get("id")
    out["owner"], out["ocsrf"] = owner, ocsrf
    return out


def _ids_in(payload) -> str:
    return json.dumps(payload)


def section_a(ctx) -> None:
    print("\n-- A. project A is absent for Ben on every read path, present for Ann --")
    ann, _ = sign_in("iso-ann")
    ben, _ = sign_in("iso-ben")
    a_nodes = list(A_IDS) + [ctx["task"]]

    never = ben.get("/api/node/iso-never-existed")
    for nid in a_nodes:
        r = ben.get(f"/api/node/{nid}")
        check(f"GET /api/node/{nid}: Ben 404, same shape as a nonexistent id",
              r.status_code == 404 and set(r.json()) == set(never.json()), f"{r.status_code}")
        check(f"...Ann 200", ann.get(f"/api/node/{nid}").status_code == 200)
        r = ben.get(f"/api/node/{nid}/structure")
        check(f"GET /api/node/{nid}/structure: Ben 404", r.status_code == 404, str(r.status_code))
    r = ben.get("/api/node/iso-a-cap/doc", params={"path": DOC})
    check("GET /api/node/iso-a-cap/doc: Ben 404", r.status_code == 404, str(r.status_code))
    check("...Ann 200", ann.get("/api/node/iso-a-cap/doc", params={"path": DOC}).status_code == 200)

    for label, url in (("/api/search (atlas_node_search)", f"/api/search?q={WORD}"),
                       ("/api/workitems?q= (atlas_search)", f"/api/workitems?q={WORD}")):
        rb, ra = ben.get(url).json(), ann.get(url).json()
        check(f"{label}: Ben gets no hit and total 0", rb.get("total") == 0 and not rb.get("items"),
              f"total={rb.get('total')}")
        check(f"{label}: Ann finds them", (ra.get("total") or 0) > 0, f"total={ra.get('total')}")

    for url in ("/api/graph/outline?families=object,bridge,workitem", "/api/graph/tree"):
        tb, ta = ben.get(url), ann.get(url)
        check(f"{url}: no A node for Ben", tb.status_code == 200 and "iso-a" not in tb.text,
              str(tb.status_code))
        check(f"{url}: Ann sees A", "iso-a-cap" in ta.text)
        check(f"{url}: Ben still sees his own project", "iso-b-cap" in tb.text)

    ev_b, ev_a = ben.get("/api/events?page_size=200").json(), ann.get("/api/events?page_size=200").json()
    check("/api/events: none of A's events reach Ben",
          all(i not in _ids_in(ev_b.get("items")) for i in a_nodes), f"total={ev_b.get('total')}")
    check("/api/events: Ann reads them", "iso-a-cap" in _ids_in(ev_a.get("items")))
    before = ev_b.get("total")
    r = ctx["owner"].patch("/api/node/iso-a-cap", json={"name": f"Capability {WORD} renamed",
                                                        "csrf_token": ctx["ocsrf"]})
    after = ben.get("/api/events?page_size=200").json().get("total")
    check("/api/events: Ben's TOTAL does not move when A changes (not countable either)",
          r.status_code == 200 and before == after, f"{before} -> {after}")

    ib = ben.get("/api/intents").text
    check("/api/intents: A's intent hidden from Ben", "iso-intent" not in ib)
    check("/api/intents: Ann reads it", "iso-intent" in ann.get("/api/intents").text)

    lb = ben.get("/api/adrs?page_size=200").json()
    check("/api/adrs: A's ADR absent from Ben's list", ctx["adr"] and ctx["adr"] not in _ids_in(lb),
          f"total={lb.get('total')}")
    check("/api/adrs/{id}: Ben 404", ben.get(f"/api/adrs/{ctx['adr']}").status_code == 404)
    check("/api/adrs/{id}: Ann 200", ann.get(f"/api/adrs/{ctx['adr']}").status_code == 200)
    sb = ben.get(f"/api/search?q={ctx['adr']}").json()
    check("search by ADR id finds nothing for Ben", sb.get("total") == 0, f"total={sb.get('total')}")


def section_d(ctx) -> None:
    print("\n-- D. a link to a node the caller may not see is left out --")
    ben, bcsrf = sign_in("iso-ben")
    mk_user("u-iso-ben-bot", "bot-iso-ben", is_service=True, person=BEN)
    bot = client(mint("u-iso-ben-bot", ["read", "write"], "iso-ben-bot"))
    made = []
    for name in ("Ben one", "Ben two", "Ben three"):
        r = ben.post("/api/workitem", json={"type": "task", "name": name, "binding": "iso-b-cap",
                                            "depends_on": made[:1], "csrf_token": bcsrf})
        check(f"setup: {name}", r.status_code == 201, f"{r.status_code} {r.text[:160]}")
        made.append(r.json().get("id"))
    check("the create response names the visible ends",
          r.json().get("binding") == "iso-b-cap" and r.json().get("depends_on") == made[:1], r.text[:200])
    one, two, three = made
    hidden = ctx["task"]
    with app.session() as s:
        mk_edge(s, two, hidden, "depends_on")
        mk_edge(s, hidden, two, "depends_on")
        mk_edge(s, three, two, "depends_on")
        mk_edge(s, two, "iso-a-cap", "serves")
        s.commit()

    def ends(c) -> dict:
        d = c.get(f"/api/node/{two}").json()
        return {k: [e["id"] for e in d[k]] for k in ("parents", "bindings", "dependencies", "dependants")}

    seen = {"parents": [], "bindings": ["iso-b-cap"], "dependencies": [one], "dependants": [three]}
    for who, c in (("Ben", ben), ("Ben's agent", bot)):
        got = ends(c)
        check(f"GET /api/node: {who} gets the visible ends only", got == seen, str(got))
        text = c.get(f"/api/node/{two}").text
        check(f"...and no id or name of A's ({who})", hidden not in text and "iso-a" not in text
              and WORD not in text)
    got = ends(ctx["owner"])
    check("the instance owner gets every end", hidden in got["dependencies"] and hidden in got["dependants"]
          and "iso-a-cap" in got["bindings"], str(got))

    r = bot.patch(f"/api/workitem/{two}", json={"name": "Ben two, renamed"})
    check("a PATCH response names the visible ends only", r.status_code == 200
          and r.json().get("depends_on") == [one] and hidden not in r.text, f"{r.status_code} {r.text[:200]}")
    r = bot.patch(f"/api/workitem/{two}", json={"depends_on": []})
    check("clearing depends_on clears what the caller can see", r.status_code == 200
          and r.json().get("depends_on") == [], f"{r.status_code} {r.text[:200]}")
    got = ends(ctx["owner"])["dependencies"]
    check("...and keeps the edge it was not shown", got == [hidden], str(got))


def section_e(ctx) -> None:
    print("\n-- E. /api/health names only what the caller may see --")
    ben, _ = sign_in("iso-ben")
    ann, _ = sign_in("iso-ann")
    mk_user("u-iso-ann-bot", "bot-iso-ann", is_service=True, person=ANN)
    mk_user("u-iso-owner-bot", "bot-iso-owner", is_service=True, person=OWNER)
    # The labelled tokens are never presented, so each one is a `never_used` warning.
    for uid, label in (("u-iso-ann-bot", "iso-ann-label"), ("u-iso-ben-bot", "iso-ben-label"),
                       ("u-iso-owner-bot", "iso-owner-label")):
        mint(uid, ["read"], label)
    bot = client(mint("u-iso-ben-bot", ["read"], "iso-ben-used"))
    owner_bot = client(mint("u-iso-owner-bot", ["read", "admin"], "iso-owner-used"))
    with app.session() as s:
        mk_node(s, "iso-a-low", "capability", f"lowercase {WORD}")
        mk_node(s, "iso-b-low", "capability", "lowercase b")
        mk_node(s, "iso-b-epic", "epic", "Epic B")
        s.flush()
        mk_edge(s, "iso-a", "iso-a-low")
        mk_edge(s, "iso-b", "iso-b-low")
        mk_edge(s, "iso-b-epic", "iso-b-cap", "works_on")
        # `contains` from a workitem to an object: declared for neither hierarchy.
        mk_edge(s, ctx["task"], "iso-a-low")
        s.commit()

    def pair(body) -> dict:
        return next((w for w in body["edge_type_warnings"] if w["reason"] == "pair_not_declared"
                     and (w["edge_type"], w["src_family"]) == ("contains", "workitem")), {})

    def names(body) -> set:
        return {w["id"] for w in body["name_register_warnings"]} & {"iso-a-low", "iso-b-low"}

    def labels(body) -> set:
        return {w["label"] for w in body["token_warnings"] if (w["label"] or "").endswith("-label")}

    owner_body = ctx["owner"].get("/api/health").json()
    check("the owner: both names, the example edge", names(owner_body) == {"iso-a-low", "iso-b-low"}
          and (pair(owner_body).get("example_edge") or {}).get("dst") == "iso-a-low",
          str(pair(owner_body))[:200])
    check("the owner: every token", labels(owner_body) == {"iso-ann-label", "iso-ben-label", "iso-owner-label"},
          str(labels(owner_body)))
    check("...and so does the owner's admin-scoped agent", labels(owner_bot.get("/api/health").json())
          == labels(owner_body))
    for who, c in (("Ben", ben), ("Ben's agent", bot)):
        r = c.get("/api/health")
        body = r.json()
        check(f"{who}: the same fields as the owner", set(body) == set(owner_body), str(sorted(body)))
        check(f"{who}: only the name in his project", names(body) == {"iso-b-low"}, str(names(body)))
        w = pair(body)
        check(f"{who}: a drift made only of edges he may not see is not reported", w == {}, str(w)[:200])
        check(f"{who}: nothing of A's in the response", "iso-a" not in r.text and WORD not in r.text
              and ctx["task"] not in r.text)
        check(f"{who}: only his own agent's token", labels(body) == {"iso-ben-label"}, str(labels(body)))
    check("Ann: her own agent's token", labels(ann.get("/api/health").json()) == {"iso-ann-label"})
    with app.session() as s:
        mk_edge(s, "iso-b-epic", "iso-b-low")
        s.commit()
    w = pair(ben.get("/api/health").json())
    got = w.get("example_edge") or {}
    check("with an edge Ben can see, it is counted alone", w.get("count") == 1, str(w)[:200])
    check("with an edge Ben can see, that one is his example",
          (got.get("src"), got.get("dst")) == ("iso-b-epic", "iso-b-low"), str(got))


def section_f(ctx) -> None:
    print("\n-- F. an answer does not depend on what the caller cannot see --")
    ben, bcsrf = sign_in("iso-ben")
    bot = client(mint("u-iso-ben-bot", ["read", "write"], "iso-ben-f"))
    doc = "docs/nodes/iso-a-cap/board.md"

    def drift(c) -> dict:
        body = c.get("/api/health").json()
        return {k: body[k] for k in ("edge_type_warnings", "undocumented_assets", "name_register_warnings")}

    owner_before, before = drift(ctx["owner"]), {"Ben": drift(ben), "Ben's agent": drift(bot)}
    unused = next(w["edge_type"] for w in owner_before["edge_type_warnings"]
                  if w["reason"] == "declared_active_zero_rows")
    with app.session() as s:
        n = s.get(Node, "iso-a-cap")
        n.attributes = {**n.attributes, "docs": [*n.attributes["docs"],
                                                 {"path": doc, "kind": "architecture", "title": "Board"}]}
        s.add(NodeDoc(node_id="iso-a-cap", path=doc,
                      content=" ".join(owner_before["undocumented_assets"])))
        mk_edge(s, "iso-a", "iso-a-low", unused)
        mk_edge(s, "iso-a", "iso-a-low", "iso_undeclared")
        s.commit()
    after = drift(ctx["owner"])
    check("the owner's warnings follow: a new type, a type now used, every file documented",
          "iso_undeclared" in str(after) and after["undocumented_assets"] == []
          and owner_before["undocumented_assets"] != [], str(after)[:300])
    for who, c in (("Ben", ben), ("Ben's agent", bot)):
        check(f"{who}: the same warnings as before", drift(c) == before[who], str(drift(c))[:300])

    def same(label: str, make, a: str, b: str, status: int) -> None:
        """`make(id)` answers `status` for both ids, in the same words."""
        for who, c, tok in (("Ben", ben, {"csrf_token": bcsrf}), ("Ben's agent", bot, {})):
            ra, rb = (c.request(m, u, json={**j, **tok}) for m, u, j in (make(a), make(b)))
            check(f"{who}: {label}", ra.status_code == rb.status_code == status
                  and ra.text.replace(a, "ID") == rb.text.replace(b, "ID"),
                  f"{ra.status_code} {ra.text[:160]} / {rb.status_code} {rb.text[:160]}")

    hidden, unused_id = "iso-a-epic", "iso-z-epic"
    node = lambda **kw: lambda i: ("POST", "/api/node", {"id": i, "name": "x", **kw})
    epic = lambda **kw: lambda i: ("POST", "/api/workitem", {"id": i, "type": "epic", "name": "x", **kw})
    for label, make, status in (
            ("a node of an unknown type", node(type="no-such-type"), 400),
            ("a node with invalid attributes", node(type="epic", attributes={"status": 5}), 400),
            ("an epic with invalid attributes", epic(attributes={"status": 5}), 400),
            ("an epic with an unknown binding", epic(binding="iso-nowhere"), 404),
            ("an epic with an unknown dependency", epic(depends_on=["iso-nowhere"]), 404),
            ("an epic with an unknown assignee", epic(assignee="iso-nobody"), 400),
            ("an epic bound to an epic", epic(binding="iso-b-epic"), 409)):
        same(f"{label} is refused the same for a hidden id and an unused one", make, hidden, unused_id, status)
    adr = lambda **kw: lambda p: ("PUT", f"/api/adrs/{p}001", {"project": "iso-b", "title": "T", **kw})
    same("an ADR write to an id that is not allocated is refused the same for A's prefix and an unused one",
         adr(source="atlas"), "ISA", "ISZ", 400)
    r = ben.put("/api/adrs/new", json={"project": "iso-b", "title": "T", "prefix": "ISA", "csrf_token": bcsrf})
    check("a write that is otherwise good is told the prefix is taken, and not by whom",
          r.json().get("error") == "prefix_taken" and "iso-a" not in r.text, r.text[:200])

    topic = {"id": "iso_probe", "title": "Probe", "summary": "s", "questions": [
        {"id": "q", "prompt": "Q?", "type": "text"}],
        "adr": {"title": "Probe", "context": "c", "decision": "{q}", "consequences": "c"}}
    mk_user("u-iso-owner2", "iso-owner2", "owner")
    owner2, csrf2 = sign_in("iso-owner2")
    prev, had = rbac.SETTINGS, os.environ.get("ATLAS_SETUP_QUESTIONS_FILE")
    with tempfile.TemporaryDirectory(prefix="atlas-iso-setup-") as tmp:
        path = os.path.join(tmp, "probe.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"version": "iso-1", "topics": [topic]}, fh)
        os.environ["ATLAS_SETUP_QUESTIONS_FILE"] = path
        try:
            r = ctx["owner"].post("/api/setup/answers", json={
                "topic": "iso_probe", "answers": {"q": WORD}, "project": "iso-a", "csrf_token": ctx["ocsrf"]})
            check("an owner records a setup answer in A", r.status_code == 201, r.text[:200])
            made = r.json().get("adr_id", "?")
            rbac.use(dataclasses.replace(prev, instance_admin_implicit_project_owner=False))
            check("a second owner has no access to A", owner2.get("/api/node/iso-a").status_code == 404)
            r = owner2.get("/api/setup")
            got = next(t for t in r.json()["topics"] if t["id"] == "iso_probe")
            check("...and reads that the topic is answered, not where or what",
                  got["answered"] is True and got["adr_id"] is None and got["answers"] is None
                  and WORD not in r.text and made not in r.text and "iso-a" not in r.text, r.text[-600:])
            for label, answers in (("the same answer", {"q": WORD}), ("another", {"q": "other"})):
                r = owner2.post("/api/setup/answers", json={
                    "topic": "iso_probe", "answers": answers, "csrf_token": csrf2})
                check(f"...{label} from them is a 409 that names neither",
                      r.status_code == 409 and r.json().get("error") == "topic_recorded_elsewhere"
                      and "iso-a" not in r.text and made not in r.text, r.text[:200])
            ra, rb = (owner2.post(f"/api/setup/adrs/{i}/accept", json={"csrf_token": csrf2})
                      for i in (made, "ISZ001"))
            check("...and its ADR is unknown to them", ra.status_code == rb.status_code == 404
                  and ra.text.replace(made, "ID") == rb.text.replace("ISZ001", "ID"), ra.text[:200])
        finally:
            rbac.use(prev)
            os.environ.pop("ATLAS_SETUP_QUESTIONS_FILE", None)
            if had is not None:
                os.environ["ATLAS_SETUP_QUESTIONS_FILE"] = had


def section_b(ctx) -> None:
    print("\n-- B. the ADR registry and search inherit RBAC from the resolver --")
    here = os.path.dirname(os.path.abspath(__file__))
    for mod in ("routers/adrs.py", "routers/search.py"):
        with open(os.path.join(here, mod), encoding="utf-8") as fh:
            src = fh.read()
        if mod.endswith("adrs.py"):
            # the one write route checks a role; the READ paths must not mention rbac at all
            src = src.split('@router.put("/api/adrs/{adr_id}")')[0]
        # The module imports rbac for its one write route; no READ code may USE it.
        uses = [ln.strip() for ln in src.splitlines()
                if ("rbac." in ln or "_require_project_role(" in ln) and not ln.lstrip().startswith("#")]
        check(f"{mod}: its read paths contain no RBAC code", not uses, "; ".join(uses)[:200])
        check(f"{mod}: ...and filter through _visible_node_ids", "_visible_node_ids" in src)
    ben, _ = sign_in("iso-ben")
    prev = rbac.use(dataclasses.replace(rbac.SETTINGS, mode="off"))
    try:
        off = ben.get(f"/api/adrs/{ctx['adr']}").status_code
        hits = ben.get(f"/api/search?q={WORD}").json().get("total")
    finally:
        rbac.use(prev)
    check("RBAC flipped OFF in process: Ben reads the ADR (nothing is marked private)", off == 200, str(off))
    check("...and search finds A's rows", (hits or 0) > 0, f"total={hits}")
    check("flipped back ON: 404 again", ben.get(f"/api/adrs/{ctx['adr']}").status_code == 404)


def section_c() -> None:
    print("\n-- C. RBAC on with shared-by-default = today's reach (board criterion 4) --")
    principals = build_today_model()
    defaults = settings.RbacSettings(mode="projects")  # shared, editor, implicit owner
    prev = rbac.use(defaults)
    try:
        with app.session() as s:
            all_ids = set(s.scalars(select(Node.id)).all())
        for name, p in principals.items():
            with app.session() as s:
                want = oracle_visible(s, p)
            got = resolver(p)
            norm = (lambda v: all_ids if v is None else v)
            # The isolation fixture above lives in the same database: its two
            # PRIVATE-by-binding projects are out of scope for this comparison.
            scope = {i for i in all_ids if not i.startswith("iso-") and not i.startswith("TASK-")}
            if name.startswith("alice-bot"):
                # Granted to the agent and not to Alice: today's reach, not RBAC's.
                own = {"t-other-private", "t-other-cap"}
                check(f"{name}: a grant its person does not hold adds nothing",
                      own <= norm(want) and not own & norm(got), str(sorted(own & norm(got))))
                scope -= own
            check(f"{name}: visible set equals today's", norm(got) & scope == norm(want) & scope,
                  f"diff {sorted((norm(got) ^ norm(want)) & scope)[:6]}")
        alice = principals["alice"]
        with acting(alice), app.session() as s:
            w = deps._require_project_role(s, ["t-shared-cap"], rbac.EDITOR)
            d = deps._require_project_role(s, ["t-shared-cap"], rbac.MAINTAINER)
            g = deps._require_project_role(s, ["t-private-cap"], rbac.EDITOR)
        check("a member writes in a shared project (shared role editor = today)", w is None)
        check("a member writes in a private project she is GRANTED (grant = editor)", g is None)
        check("THE EXPECTED DIFFERENCE: deleting now needs maintainer (403 with RBAC on)",
              d is not None and d.status_code == 403)
        bot = principals["alice-bot read+write"]
        with acting(bot), app.session() as s:
            w = deps._require_project_role(s, ["t-shared-cap"], rbac.EDITOR)
        check("her write-token agent writes there too", w is None)
    finally:
        rbac.use(prev)


if __name__ == "__main__":
    app.startup()
    check("this process runs with RBAC on (the env above reached settings)", rbac.enabled(),
          str(rbac.SETTINGS))
    ctx = build()
    section_a(ctx)
    section_b(ctx)
    section_c()
    section_d(ctx)
    section_e(ctx)
    section_f(ctx)
    finish()
