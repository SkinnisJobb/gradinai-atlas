"""Prove what atlas_request_decision and atlas_list_decisions SEND, and what they refuse locally.

Same stubbed harness as verify_comment_tools.py: no network, no database, no `mcp` package.
That atlas-api takes it, keeps the dependencies and answers the listing is proven against a real
Postgres by verify_decision_tools_api.py.

  A. the two tools, and none that answers a decision;
  B. filing: one POST with everything in it, never a PATCH;
  C. `cwd`: relative to the project, and never the name of a home folder;
  D. `blocks`: one new edge each; a failed one is reported on a call that succeeded;
  E. local refusals, before anything is sent;
  F. the listing: pending first, cut out loud, and an atlas-api too old for it is refused.

    python mcp/verify_decision_tools.py      # needs only httpx installed
"""

import re
import sys

from verify_atlas_tree import FakeMCP, check, failures  # noqa: E402  (sets the stub env)
from app import tools_decisions  # noqa: E402
from app.descriptions import DESCRIPTIONS  # noqa: E402
from app.envelope import AtlasError  # noqa: E402

ASKER = {"id": "u-1", "username": "ada", "name": "Ada"}


class StubClient:
    def __init__(self):
        self.calls, self.broken, self.refuse_create = [], {}, None
        self.rows, self.old_api = [], False

    def post(self, path, json=None):
        self.calls.append(("POST", path, json))
        if path == "/api/workitem":
            if self.refuse_create:
                raise self.refuse_create
            return {"id": "TASK-9", "status": "pending", "assignee": ASKER, "body": json["body"]}
        if json["src"] in self.broken:
            raise self.broken[json["src"]]
        return {"id": 1}

    def get(self, path, params=None):
        self.calls.append(("GET", path, params))
        wanted = params["status"].split(",")
        hits = [r for r in self.rows if r["status"] in wanted]
        filters = {} if self.old_api else {k: params[k] for k in ("within", "sort") if k in params}
        return {"total": len(hits), "items": hits[:params["page_size"]], "filters": filters}

    def __getattr__(self, name):        # patch, put, delete: nothing here may use them
        raise AssertionError(f"client.{name} was used")


GOOD = {"question": "Split the importer?", "parent": "STORY-a",
        "options": [{"id": "split", "label": "Split it", "detail": "two modules"},
                    {"id": "keep", "label": "Keep it", "detail": None}],
        "recommendation": {"option": "split", "reason": "smaller pieces"},
        "summary": "It does two jobs.", "impact": "One day of work."}


def row(n: int, status: str) -> dict:
    return {"id": f"TASK-{n}", "name": f"q{n}", "status": status, "body": "prose", "abstract": "prose",
            "created_at": "2026-01-01T00:00:00+00:00",
            "ancestors": [{"id": "EPIC-a", "type": "epic", "name": "e"},
                          {"id": "STORY-a", "type": "story", "name": "s"}]}


def main() -> None:
    fake_mcp, stub = FakeMCP(), StubClient()
    tools_decisions.client = stub
    tools_decisions.register(fake_mcp)
    request, listing = fake_mcp.tools["atlas_request_decision"], fake_mcp.tools["atlas_list_decisions"]

    print("-- A. the two tools --")
    check("exactly atlas_request_decision and atlas_list_decisions are registered",
          sorted(fake_mcp.tools) == ["atlas_list_decisions", "atlas_request_decision"], sorted(fake_mcp.tools))
    check("both have a description", set(fake_mcp.tools) <= set(DESCRIPTIONS))
    others = [k for k in DESCRIPTIONS if "decision" in k and k not in fake_mcp.tools]
    check("no other tool is about decisions: none answers one", others == [], others)

    print("-- B. filing is one POST with everything in it --")
    out = request(**GOOD, proposed_node={"parent": "STORY-a", "name": "Split it", "type": "task"},
                  session_id="s-1", cwd="backend/routers")
    sent = stub.calls[0][2]
    check("one call, POST /api/workitem", out.get("ok") is True
          and [c[:2] for c in stub.calls] == [("POST", "/api/workitem")], str(out))
    check("the question is the name, under the item it concerns",
          (sent["type"], sent["name"], sent["parent"]) == ("decision", "Split the importer?", "STORY-a"))
    check("the prose is in ## Summary and ## Impact",
          sent["body"] == "## Summary\n\nIt does two jobs.\n\n## Impact\n\nOne day of work.\n", repr(sent["body"]))
    check("the attributes, a null detail left out", sent["attributes"] == {
        "options": [{"id": "split", "label": "Split it", "detail": "two modules"},
                    {"id": "keep", "label": "Keep it"}],
        "recommendation": {"option": "split", "reason": "smaller pieces"}, "triggered_by": "agent",
        "proposed_node": {"parent": "STORY-a", "name": "Split it", "type": "task"},
        "origin": {"session_id": "s-1", "cwd": "backend/routers"}}, str(sent["attributes"]))
    check("no assignee is sent: the server picks the person", "assignee" not in sent, str(sorted(sent)))
    check("the answer has the id, who it went to and what was linked, not the prose",
          out["result"] == {"id": "TASK-9", "status": "pending", "assignee": ASKER,
                            "origin": {"session_id": "s-1", "cwd": "backend/routers"},
                            "linked": [], "not_linked": []}, str(out["result"]))
    stub.calls.clear()
    request(**GOOD)
    check("without session_id and cwd there is no origin", "origin" not in stub.calls[0][2]["attributes"])

    print("-- C. cwd is relative to the project --")
    cases = {
        # already relative
        "backend/routers": "backend/routers", "backend\\routers\\": "backend/routers", ".": ".",
        "./src/users/list": "src/users/list",
        # the root is known: a projects folder at home or on a drive, a worktree, /workspaces
        "/home/ada/projects/shop/backend/api": "backend/api", "/home/ada/projects/shop": ".",
        "C:\\Users\\ada\\repos\\shop\\backend": "backend", "C:\\Projects\\shop\\backend\\api": "backend/api",
        "/c/Projects/shop/backend": "backend", "/mnt/c/Users/ada/source/repos/shop/web": "web",
        "~/projects/shop/web": "web", "/workspaces/shop/web/src": "web/src",
        "/srv/shop/.claude/worktrees/wt-1/backend/api": "backend/api",
        "\\\\wsl$\\Linux\\home\\ada\\projects\\shop\\web": "web", "file:///C:/Projects/shop/web": "web",
        # the root is not known: the last segment
        "/srv/shop/backend": "backend", "/home/ada/shop/backend": "backend", "D:\\shop\\backend": "backend",
        "/projects/team/ada/shop": "shop", "../../shop/web": "web",
        # nothing safe is left
        "/home/ada": None, "C:\\Users\\ada\\": None, "/Users/ada": None, "Users/ada": None, "~ada": None,
        "/home/ada/projects/x/ada": None, "/": None, "C:\\": None,
        "/home/ada/projects/x/ada/web": "web", "/home/ada/.cache/-home-ada-shop": None,
        "/home/bob/../ada/shop": "shop",
    }
    wrong = {p: tools_decisions.project_relative(p) for p, want in cases.items()
             if tools_decisions.project_relative(p) != want}
    check(f"{len(cases)} paths, Windows and POSIX, give what they should", wrong == {}, str(wrong))
    kept = [tools_decisions.project_relative(p) or "" for p in cases]
    check("...none is absolute", not [k for k in kept if re.match(r"[/\\]|[A-Za-z]:", k)], str(kept))
    check("...and none names the home folder's owner", not [k for k in kept if "ada" in k.lower()], str(kept))
    stub.calls.clear()
    out = request(**GOOD, cwd="C:\\Users\\ada\\repos\\shop\\backend")
    check("what is stored and what is returned is the relative path",
          stub.calls[0][2]["attributes"]["origin"] == out["result"]["origin"] == {"cwd": "backend"}, str(out))
    stub.calls.clear()
    out = request(**GOOD, cwd="/home/ada")
    check("a path with nothing safe in it is left out, and the decision is filed",
          out.get("ok") is True and "origin" not in stub.calls[0][2]["attributes"], str(out))

    print("-- D. blocks --")
    stub.calls.clear()
    out = request(**GOOD, blocks=["TASK-1", "TASK-2", "TASK-1"])
    check("one new depends_on edge per item, from it to the decision, a repeated id once",
          stub.calls[1:] == [("POST", "/api/edge", {"src": t, "dst": "TASK-9", "edge_type": "depends_on"})
                             for t in ("TASK-1", "TASK-2")], str(stub.calls[1:]))
    check("both are reported linked", out["result"]["linked"] == ["TASK-1", "TASK-2"]
          and out["result"]["not_linked"] == [] and "note" not in out["result"], str(out))
    stub.calls.clear()
    stub.broken = {"TASK-1": AtlasError("not_found", "unknown node id(s): ['TASK-1']"),
                   "TASK-2": ValueError("not JSON")}
    out = request(**GOOD, blocks=["TASK-1", "TASK-2", "TASK-3"])
    res = out.get("result") or {}
    check("a failed link does not fail the call: the id is there", out.get("ok") is True
          and res.get("id") == "TASK-9", str(out))
    check("...the ones after it are still linked", res.get("linked") == ["TASK-3"], str(res))
    check("...each failure has its item and its reason", res.get("not_linked") == [
        {"id": "TASK-1", "error": "not_found", "message": "unknown node id(s): ['TASK-1']"},
        {"id": "TASK-2", "error": "ValueError", "message": "not JSON"}], str(res))
    check("...and the note says not to file it again", "do not file it again" in res.get("note", ""), str(res))
    stub.broken = {}
    stub.calls.clear()
    stub.refuse_create = AtlasError("invalid_request", "assignee_required: linked to no person")
    out = request(**GOOD, blocks=["TASK-1"])
    check("a create the API refuses is the error, and nothing is linked",
          out.get("ok") is False and "assignee_required" in out["error"]["message"]
          and len(stub.calls) == 1, str(out))
    stub.refuse_create = None

    print("-- E. local refusals: nothing is sent --")
    opts = GOOD["options"]
    for label, change, code in (
        ("an empty question", {"question": " "}, "invalid_request"),
        ("a question longer than the column", {"question": "x" * 201}, "invalid_request"),
        ("no parent", {"parent": ""}, "invalid_request"),
        ("an empty summary", {"summary": ""}, "invalid_request"),
        ("an empty impact", {"impact": "\n"}, "invalid_request"),
        ("no options", {"options": []}, "invalid_request"),
        ("an option without a label", {"options": [{"id": "split"}]}, "invalid_request"),
        ("an option with a key nobody would see",
         {"options": [{"id": "split", "label": "x", "description": "lost"}]}, "invalid_request"),
        ("an option that is not an object", {"options": ["split"]}, "invalid_request"),
        ("an option id used twice", {"options": [opts[0], opts[0]]}, "duplicate_option"),
        ("a recommendation outside the options", {"recommendation": {"option": "other"}}, "unknown_option"),
        ("a recommendation without an option", {"recommendation": {"reason": "x"}}, "invalid_request"),
        ("a proposed node without a type", {"proposed_node": {"parent": "a", "name": "b"}}, "invalid_request"),
        ("a result section in the prose", {"impact": "x\n\n## Result\n\nyes"}, "result_in_body"),
        ("an empty id in blocks", {"blocks": ["TASK-1", ""]}, "invalid_request"),
    ):
        stub.calls.clear()
        out = request(**{**GOOD, **change})
        check(f"{label}: {code}", out.get("ok") is False and out["error"]["type"] == code
              and stub.calls == [], str(out)[:200])

    print("-- F. the listing --")
    stub.rows = [row(1, "pending"), row(2, "pending"), row(3, "done"), row(4, "cancelled")]
    stub.calls.clear()
    out = listing()
    res = out.get("result") or {}
    check("pending first, then the settled ones", [d["id"] for d in res.get("decisions", [])]
          == ["TASK-1", "TASK-2", "TASK-3", "TASK-4"], str(out)[:300])
    check("every read asks for decisions, oldest first",
          all(c[2]["type"] == "decision" and c[2]["sort"] == "created" for c in stub.calls), str(stub.calls))
    first = (res.get("decisions") or [{}])[0]
    check("a row is a pointer: no prose", set(first) == {"id", "question", "status", "concerns", "created_at",
                                                         "age_days"}, str(first))
    check("...naming the item it sits under, and its age",
          first.get("concerns") == {"id": "STORY-a", "type": "story", "name": "s"}
          and isinstance(first.get("age_days"), int), str(first))
    check("the whole list: not truncated, no note", res.get("total") == 4 and res.get("truncated") is False
          and "note" not in res, str(res)[:200])
    for limit in (1, 2, 3):
        res = listing(limit=limit)["result"]
        check(f"limit={limit}: cut, with the real total, and it says so",
              [d["id"] for d in res["decisions"]] == [f"TASK-{n}" for n in range(1, limit + 1)]
              and res["total"] == 4 and res["truncated"] is True and f"{limit} of 4" in res["note"], str(res)[:300])
    stub.calls.clear()
    res = listing(status="done", within="EPIC-a", limit=500)["result"]
    check("status= is one read, within= is the API's, limit stops at its page size",
          [d["id"] for d in res["decisions"]] == ["TASK-3"] and len(stub.calls) == 1
          and stub.calls[0][2]["within"] == "EPIC-a" and stub.calls[0][2]["page_size"] == 200, str(stub.calls))
    stub.calls.clear()
    out = listing(status="open")
    check("an unknown status is refused, not an empty list", out.get("ok") is False
          and out["error"]["type"] == "unknown_status" and stub.calls == [], str(out))
    stub.old_api = True
    out = listing(within="EPIC-a")
    check("an atlas-api that ignored sort and within is api_too_old, not an unscoped list",
          out.get("ok") is False and out["error"]["type"] == "api_too_old", str(out)[:200])

    print()
    if failures:
        print(f"RESULT: {len(failures)} FAILURE(S)")
        sys.exit(1)
    print("RESULT: ALL CHECKS PASSED")


if __name__ == "__main__":
    main()
