"""Prove atlas_request_decision and atlas_list_decisions end to end: the whole MCP server driven
over HTTP, its calls landing in the REAL atlas-api in process against a disposable Postgres, with
the harness verify_caller_auth_api.py builds (imported, not copied).

  A. an agent files one: it goes to the agent's person, waits, and reads back complete.
  B. blocks: each item gains the decision and keeps the dependencies it had.
  C. a link that fails is reported, on a decision that is filed.
  D. the API's refusals come through: an unknown parent, an agent with no person, a read token;
     and an agent cannot answer.
  E. the listing: pending first, oldest first, scoped to work and to a world node, cut out loud.
     Somebody else's agent sees none of it.
  F. with ATLAS_STRICT_API=1 on the API both tools still work: every field sent is one it reads.

Needs Docker (for the disposable Postgres) and both requirement files:
    pip install -r backend/requirements.txt -r mcp/requirements.txt
    python mcp/verify_decision_tools_api.py
"""

import os
import sys

import httpx
from fastapi.testclient import TestClient

import verify_caller_auth_api as h  # noqa: E402  (starts the disposable Postgres, loads both apps)
from models_graph import Node  # noqa: E402

check, failures = h.check, h.failures


def ask(parent: str, question: str = "Split the importer?", **more) -> dict:
    return {"question": question, "parent": parent,
            "options": [{"id": "split", "label": "Split it", "detail": "two modules"},
                        {"id": "keep", "label": "Keep it"}],
            "recommendation": {"option": "split", "reason": "smaller pieces"},
            "summary": "It does two jobs.", "impact": "One day of work.", **more}


def main() -> None:
    os.environ.pop("ATLAS_STRICT_API", None)
    h.api_app.startup()
    for who in ("a", "b"):
        h.mk_user(f"u-dt-{who}", f"dt-{who}")
        h.mk_user(f"u-dt-{who}-agent", f"bot-dt-{who}", is_service=True, person=f"u-dt-{who}")
    h.mk_user("u-dt-loose", "bot-dt-loose", is_service=True)
    write = ["read", "write"]
    tok, _ = h.mint("u-dt-a-agent", write, "dt-a")
    reader, _ = h.mint("u-dt-a-agent", ["read"], "dt-a-read")
    other, _ = h.mint("u-dt-b-agent", write, "dt-b")
    loose, _ = h.mint("u-dt-loose", write, "dt-loose")
    with h.api_app.session() as s:
        s.add(Node(id="dt-proj", type="project", name="dt-proj", attributes={}, origin="atlas"))
        s.add(Node(id="dt-other", type="project", name="dt-other", attributes={}, origin="atlas"))
        s.commit()

    h.mcp_gate.API_TRANSPORT = httpx.ASGITransport(app=h.api_app.app)
    h.mcp_client.client._client._transport = TestClient(h.api_app.app, base_url=h.TEST_ORIGIN)._transport

    with TestClient(h.mcp_main.app, base_url="http://localhost:8092") as http:
        sids = {t: h.session(http, t)[1] for t in (tok, reader, other, loose)}

        def call(name, args, who=tok):
            return h.call(http, who, sids[who], name, args)[1] or {}

        def res(name, args, who=tok):
            return call(name, args, who).get("result") or {}

        def file(**kw):
            return res("atlas_file_work", kw).get("id")

        def deps(item):
            return sorted(d["id"] for d in res("atlas_get", {"id": item}).get("dependencies") or [])

        file(type="epic", id="EPIC-dt", name="e", binding="dt-proj")
        file(type="story", id="STORY-dt", name="s", parent="EPIC-dt")
        file(type="story", id="STORY-dt-other", name="s2", binding="dt-other")
        before = file(type="task", name="before", parent="STORY-dt")
        waits = file(type="task", name="waits", parent="STORY-dt", depends_on=[before])
        free = file(type="task", name="free", parent="STORY-dt")
        check("(setup) work under a project", bool(before and waits and free) and deps(waits) == [before],
              str((before, waits, free)))

        print("-- A. filing --")
        out = call("atlas_request_decision", ask(
            "STORY-dt", session_id="s-1", cwd="/home/ada/projects/shop/backend",
            proposed_node={"parent": "STORY-dt", "name": "Split it", "type": "task"}, blocks=[waits, free]))
        got = out.get("result") or {}
        did = got.get("id")
        check("filed: pending, for the agent's person", out.get("ok") is True and got.get("status") == "pending"
              and (got.get("assignee") or {}).get("id") == "u-dt-a" and "warnings" not in got, str(out)[:300])
        node = res("atlas_get", {"id": did})
        at = node.get("attributes") or {}
        check("it reads back complete: name, body, parent", node.get("name") == "Split the importer?"
              and node.get("body") == "## Summary\n\nIt does two jobs.\n\n## Impact\n\nOne day of work.\n"
              and [p["id"] for p in node.get("parents") or []] == ["STORY-dt"], str(node)[:300])
        check("...options, recommendation, proposed node and origin", at.get("recommendation") == {
            "option": "split", "reason": "smaller pieces"} and len(at.get("options") or []) == 2
            and at.get("proposed_node", {}).get("type") == "task"
            and at.get("origin") == {"session_id": "s-1", "cwd": "backend"}, str(at)[:300])

        print("-- B. blocks keep what was there --")
        check("both are reported linked", got.get("linked") == [waits, free] and got.get("not_linked") == [],
              str(got))
        check("the item that already waited for something waits for both", deps(waits) == sorted([before, did]),
              str(deps(waits)))
        check("the one that waited for nothing waits for the decision", deps(free) == [did], str(deps(free)))

        print("-- C. a partial failure --")
        out = call("atlas_request_decision", ask("STORY-dt", "Second?", blocks=["TASK-404404", free]))
        got = out.get("result") or {}
        second = got.get("id")
        check("the call succeeds with the id, the good link made and the bad one explained",
              out.get("ok") is True and bool(second) and got.get("linked") == [free]
              and [n["id"] for n in got.get("not_linked", [])] == ["TASK-404404"]
              and got["not_linked"][0]["error"] == "not_found", str(out)[:300])
        check("...and the decision is there", res("atlas_get", {"id": second}).get("type") == "decision")

        print("-- D. the API's refusals --")
        out = call("atlas_request_decision", ask("STORY-nowhere"))
        check("an unknown parent", out.get("ok") is False and "unknown_parent" in str(out), str(out)[:200])
        out = call("atlas_request_decision", ask("STORY-dt"), loose)
        check("an agent linked to no person: assignee_required",
              out.get("ok") is False and "assignee_required" in str(out), str(out)[:200])
        out = call("atlas_request_decision", ask("STORY-dt"), reader)
        check("a read token cannot file one", h.err_type(out) in h.DENIED, str(out)[:200])
        out = call("atlas_update_work", {"id": second, "status": "done", "result": "split"})
        check("an agent cannot answer one", "decision_needs_a_person" in str(out), str(out)[:200])
        out = call("atlas_file_work", {"type": "decision", "name": "q", "parent": "STORY-dt"})
        check("atlas_file_work still refuses, naming the tool that files one",
              "atlas_request_decision" in str(out.get("error")), str(out)[:200])

        print("-- E. the listing --")
        third = res("atlas_request_decision", ask("STORY-dt-other", "Third?")).get("id")
        on_task = res("atlas_request_decision", ask(free, "On a task?")).get("id")
        # The oldest one is settled, which only its person can do; written straight to the row.
        with h.api_app.session() as s:
            n = s.get(Node, did)
            n.attributes = {**n.attributes, "status": "done"}
            s.commit()

        def ids(who=tok, **kw):
            return [d["id"] for d in res("atlas_list_decisions", kw, who).get("decisions", [])]

        check("pending first and oldest first, then the settled one", ids() == [second, third, on_task, did],
              str(ids()))
        rows = res("atlas_list_decisions", {})["decisions"]
        check("a row names the item it concerns and its date", rows[2]["concerns"]["id"] == free
              and rows[2]["question"] == "On a task?" and rows[2]["created_at"]
              and rows[2]["age_days"] == 0, str(rows[2]))
        check("status=done", ids(status="done") == [did], str(ids(status="done")))
        check("within a story: what is below it, at any depth", ids(within="STORY-dt") == [second, on_task, did],
              str(ids(within="STORY-dt")))
        check("within a project: what its work inherits from the epic's binding",
              ids(within="dt-proj") == [second, on_task, did], str(ids(within="dt-proj")))
        check("...and the other project has its own", ids(within="dt-other") == [third], str(ids(within="dt-other")))
        cut = res("atlas_list_decisions", {"limit": 2})
        check("a cut list says so, with the total", [d["id"] for d in cut["decisions"]] == [second, third]
              and cut["total"] == 4 and cut["truncated"] is True and "2 of 4" in cut["note"], str(cut)[:300])
        check("somebody else's agent sees none, and a total of 0",
              res("atlas_list_decisions", {}, other).get("total") == 0, str(call("atlas_list_decisions", {}, other)))
        out = call("atlas_list_decisions", {"within": "STORY-nowhere"})
        check("within an unknown node is not_found", h.err_type(out) == "not_found", str(out)[:200])

        print("-- F. ATLAS_STRICT_API=1 --")
        os.environ["ATLAS_STRICT_API"] = "1"
        try:
            out = call("atlas_request_decision", ask("STORY-dt", "Strict?", session_id="s", cwd="x", blocks=[free]))
            check("filing and linking under strict: ok", out.get("ok") is True
                  and out["result"]["linked"] == [free], str(out)[:300])
            check("listing under strict: ok", call("atlas_list_decisions", {}).get("ok") is True)
        finally:
            os.environ.pop("ATLAS_STRICT_API", None)

    print(f"\n{'FAILED: ' + str(len(failures)) if failures else 'ALL PASSED'}")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
