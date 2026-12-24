"""Prove every id a tool puts into an API path is exactly one path segment.

No network, no database, no `mcp` package: the tools are registered on a fake `mcp`, and the
real AtlasClient sends through an httpx.MockTransport, so what is compared is the raw path
httpx would put on the wire, after its own normalising.

  A. a table of ids through every tool that has one in its path;
  B. values that cannot be one segment are refused with the usual envelope, nothing sent;
  C. a source scan of mcp/app: a path placeholder that skips `path_segment`, a path built by
     concatenation, or a query string inside a path fails here, so a new tool cannot forget.

    python mcp/verify_path_segments.py      # needs only httpx installed
"""

import ast
import os
import sys
from pathlib import Path
from urllib.parse import unquote

os.environ["ATLAS_MCP_ENABLE_DELETE"] = "1"  # so atlas_delete is registered; it is off by default

from verify_atlas_tree import FakeMCP, check, failures  # noqa: E402  (sets the stub env)
import httpx  # noqa: E402
from app import (client as client_mod, tools_comments, tools_graph, tools_read,  # noqa: E402
                 tools_work)

DOC = "docs/nodes/x/a b&c.md"

#: id -> the one segment it must be sent as.
IDS = {
    "TASK-1200": "TASK-1200",
    "service-new_thing.v2~x": "service-new_thing.v2~x",
    "ADR 0041": "ADR%200041",
    "ns:thing@1": "ns%3Athing%401",
    "a.b..c": "a.b..c",
    "...": "...",
    ".hidden": ".hidden",
    "what?x=1&y=2": "what%3Fx%3D1%26y%3D2",
    "part#two": "part%23two",
    "100%": "100%25",
    "a%2Fb": "a%252Fb",
    "%2e%2e": "%252e%252e",
    "a\\b": "a%5Cb",
    "a;b+c": "a%3Bb%2Bc",
    "åäö-日本": "%C3%A5%C3%A4%C3%B6-%E6%97%A5%E6%9C%AC",
    " pad ": "%20pad%20",
    "line\nbreak": "line%0Abreak",
}
REFUSED = ["", ".", "..", "/", "a/b", "../x", "x/", "/x", "nul\x00", "\ud800"]

NODE = {"id": "x", "body": "b", "acceptance": [], "attributes": {"docs": [{"path": DOC}]},
        "nodes": [], "edges": [], "workitem_types": ["task"], "workitem_ladder": ["task"]}

#: (tool, keyword arguments given the id, the requests that carry the id in their path)
CASES = [
    ("atlas_get", lambda i: {"id": i}, ["GET /api/node/{}"]),
    ("atlas_doc_read", lambda i: {"node_id": i, "path": DOC}, ["GET /api/node/{}/doc"]),
    ("atlas_structure", lambda i: {"node_id": i}, ["GET /api/node/{}/structure"]),
    ("atlas_adr_get", lambda i: {"id": i}, ["GET /api/adrs/{}"]),
    ("atlas_comments", lambda i: {"id": i}, ["GET /api/workitem/{}/comments"]),
    ("atlas_comment_write", lambda i: {"id": i, "body": "b"}, ["POST /api/workitem/{}/comments"]),
    ("atlas_comment_write", lambda i: {"comment_id": i, "body": "b"}, ["PATCH /api/comment/{}"]),
    ("atlas_node_write", lambda i: {"id": i, "name": "n"},
     ["GET /api/node/{}", "PATCH /api/node/{}"]),
    ("atlas_edge_delete", lambda i: {"edge_id": i}, ["DELETE /api/edge/{}"]),
    ("atlas_doc_write",
     lambda i: {"node_id": i, "path": "docs/nodes/new.md", "content": "c", "publish": True},
     ["GET /api/node/{}", "PUT /api/node/{}/doc", "PATCH /api/node/{}"]),
    ("atlas_intent_write",
     lambda i: {"node_id": i, "slug": "s", "kind": tools_graph.INTENT_KINDS[0], "title": "t",
                "statement": "s"}, ["POST /api/node/{}/intent"]),
    ("atlas_intent_write", lambda i: {"intent_id": i, "title": "t"}, ["PATCH /api/intent/{}"]),
    ("atlas_intent_delete", lambda i: {"intent_id": i}, ["DELETE /api/intent/{}"]),
    ("atlas_delete", lambda i: {"kind": "node", "node_id": i, "expected_edge_count": 0},
     ["DELETE /api/node/{}"]),
    ("atlas_delete", lambda i: {"kind": "doc", "node_id": i, "path": DOC},
     ["GET /api/node/{}", "PATCH /api/node/{}", "DELETE /api/node/{}/doc"]),
    ("atlas_update_work",
     lambda i: {"id": i, "body": "b", "set_body": True, "acceptance": ["a"],
                "propose_acceptance": True},
     ["GET /api/node/{}", "PATCH /api/workitem/{}", "POST /api/workitem/{}/acceptance-proposal"]),
]

sent: list = []


def _answer(request: httpx.Request) -> httpx.Response:
    raw = request.url.raw_path.decode("ascii")
    # The envelope's own deploy check, and reads that take the id as a parameter.
    if raw.partition("?")[0] not in ("/api/health", "/api/vocabulary", "/api/graph"):
        sent.append((f"{request.method} {raw.partition('?')[0]}", dict(request.url.params)))
    return httpx.Response(200, json=NODE)


def call(tool, kwargs: dict) -> dict:
    """One tool call; an exception that escapes the envelope is a failed answer, not a crash."""
    sent.clear()
    try:
        return tool(**kwargs)
    except Exception as exc:  # noqa: BLE001
        return {"ok": None, "error": {"type": type(exc).__name__, "message": str(exc)}}


def scan(source: str, name: str) -> list:
    """The places in `source` that build an API path without `path_segment`."""
    bad = []
    tree = ast.parse(source)
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}

    def is_path(node) -> bool:
        return isinstance(node, ast.Constant) and isinstance(node.value, str) \
            and node.value.startswith("/api/")

    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr) and node.values and is_path(node.values[0]):
            for part in node.values:
                if isinstance(part, ast.FormattedValue):
                    v = part.value
                    if not (isinstance(v, ast.Call) and isinstance(v.func, ast.Name)
                            and v.func.id == "path_segment"):
                        bad.append(f"{name}:{node.lineno} placeholder {{{ast.unparse(v)}}}")
                elif "?" in part.value:
                    bad.append(f"{name}:{node.lineno} query string in a path; use params=")
        elif is_path(node):
            up = parents.get(node)
            if isinstance(up, ast.BinOp) or (isinstance(up, ast.Attribute) and up.attr != "startswith"):
                bad.append(f"{name}:{node.lineno} path built by concatenation or formatting")
            elif "?" in node.value and not isinstance(up, ast.JoinedStr):
                bad.append(f"{name}:{node.lineno} query string in a path; use params=")
        # What is handed to the client must be a literal or an f-string, so that the rules
        # above see it. client.py and the request helpers only pass a `path` on.
        if isinstance(node, ast.Call):
            f, args = node.func, node.args
            helper = isinstance(f, ast.Name) and f.id in ("_post", "_patch", "_put", "_delete", "_raw")
            verb = isinstance(f, ast.Attribute) and ast.unparse(f.value).split(".")[-1] in (
                "client", "_client") and f.attr in (
                "get", "post", "patch", "put", "delete", "request", "_request")
            if helper or verb:
                at = 1 if (f.id == "_raw" if helper else f.attr in ("request", "_request")) else 0
                arg = args[at] if len(args) > at else None
                if isinstance(arg, ast.Name) and arg.id == "path":
                    fn = node
                    while fn is not None and not isinstance(fn, ast.FunctionDef):
                        fn = parents.get(fn)
                    if (name, fn and fn.name) in PASS_ON:
                        continue
                if not (is_path(arg) or isinstance(arg, ast.JoinedStr) and is_path(arg.values[0])):
                    bad.append(f"{name}:{node.lineno} path is not a literal or an f-string")
    return bad


PASS_ON = {("client.py", "_request"), *(("tools_graph.py", f) for f in
                                        ("_post", "_patch", "_put", "_delete", "_raw"))}


def main() -> None:
    fake_mcp = FakeMCP()
    client_mod.client._client = httpx.Client(
        base_url=client_mod.ATLAS_BASE_URL, auth=client_mod._CallerAuth(),
        transport=httpx.MockTransport(_answer))
    for module in (tools_read, tools_comments, tools_graph, tools_work):
        module.client = client_mod.client
        module.register(fake_mcp)

    with client_mod.as_caller("atlas_svc_test"):
        print("-- A. every id is sent as exactly one segment --")
        for tool, kwargs, expected in CASES:
            wrong = []
            for id_, segment in IDS.items():
                out = call(fake_mcp.tools[tool], kwargs(id_))
                got = [line for line, _ in sent]
                if not out.get("ok") or got != [e.format(segment) for e in expected]:
                    wrong.append((id_, out.get("error"), got))
            check(f"{tool}: {', '.join(expected)}", not wrong, str(wrong[:2]) if wrong else "")
        check("each expected segment decodes back to its id",
              all(unquote(seg) == id_ for id_, seg in IDS.items()))
        sent.clear()
        fake_mcp.tools["atlas_edge_delete"](edge_id=7)
        check("a numeric id is sent as its digits", [s[0] for s in sent] == ["DELETE /api/edge/7"],
              str(sent))
        sent.clear()
        fake_mcp.tools["atlas_doc_read"](node_id="x", path=DOC)
        check("a document path stays a query parameter", sent[0][1] == {"path": DOC}, str(sent))

        print("-- B. what cannot be one segment is refused, and nothing is sent --")
        for tool, kwargs, expected in CASES:
            wrong = []
            for id_ in REFUSED:
                out = call(fake_mcp.tools[tool], kwargs(id_))
                if (out.get("ok") is not False or out["error"]["type"] != "invalid_request"
                        or sent
                        # atlas_delete has its own message for a missing node_id.
                        or (id_ and "cannot be used as an id" not in out["error"]["message"])):
                    wrong.append((id_, out, list(sent)))
            check(f"{tool}: {expected[0]}", not wrong, ascii(wrong[:2]) if wrong else "")

    print("-- C. no path in mcp/app is built without path_segment --")
    app_dir = Path(__file__).resolve().parent / "app"
    sources = {p.name: p.read_text(encoding="utf-8") for p in sorted(app_dir.glob("*.py"))}
    found = [hit for name, text in sources.items() for hit in scan(text, name)]
    check(f"{len(sources)} files scanned, none found", not found, "; ".join(found))
    for label, line in (
        ("a bare placeholder", 'client.get(f"/api/node/{id}")'),
        ("one bare placeholder after an escaped one", 'client.get(f"/api/a/{path_segment(a)}/{b}")'),
        ("concatenation", 'client.get("/api/node/" + id)'),
        (".format()", 'client.get("/api/node/{}".format(id))'),
        ("% formatting", 'client.get("/api/node/%s" % id)'),
        ("a path held in a variable", "client.get(url)"),
        ("a query string", 'client.get(f"/api/graph?focus={path_segment(id)}")'),
        ("a bare placeholder through a helper", '_raw("DELETE", f"/api/node/{id}")'),
    ):
        check(f"the scan catches {label}", bool(scan(line, "sample.py")))
    check("the scan accepts an escaped placeholder",
          scan('client.get(f"/api/node/{path_segment(id)}/doc", params={"path": path})', "s.py") == [])

    if failures:
        print(f"\n{len(failures)} FAILED")
        sys.exit(1)
    print("\nall checks passed")


if __name__ == "__main__":
    main()
