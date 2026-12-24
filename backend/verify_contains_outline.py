"""
Verification for the size of the two `contains` renderings, `GET /api/graph/outline` and
`GET /api/graph/tree`: a node with several parents is listed under each, its children once,
through the real routes against a real disposable Postgres via `testdb`.

SECTIONS:
  A. Twelve layers of two nodes, each layer contained by both nodes of the one above: both
     answers have one entry per root plus one per `contains` edge, name every node, and are not
     truncated. The entries without the children say so.
  B. `max_depth` with a node reachable by a long and a short route: everything within the limit
     is in the answer, wherever the long route is cut.
  C. The caps: reaching the entry cap or the depth cap sets `truncated` in both answers.
  D. A plain tree carries no marker, and an existing loop does not repeat.

    python verify_contains_outline.py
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

import app  # noqa: E402
import rbac_testkit as kit  # noqa: E402
from rbac_testkit import check, mk_edge, mk_node  # noqa: E402
from routers import graph as graph_routes  # noqa: E402

LAYERS = 12
MARK = "(children shown elsewhere)"


def build() -> None:
    with app.session() as s:
        mk_node(s, "co-root", "project")
        for i in range(LAYERS):
            mk_node(s, f"co-{i:02d}a")
            mk_node(s, f"co-{i:02d}b")
        # Section B: long route first in id order (cs-root > cs-a > cs-b > cs-x), short one second.
        mk_node(s, "cs-root", "project")
        for nid in ("cs-a", "cs-b", "cs-x", "cs-y"):
            mk_node(s, nid)
        # Section D: a loop, planted straight in the table.
        for nid in ("cl-a", "cl-b"):
            mk_node(s, nid)
        # Section D: a plain tree.
        mk_node(s, "ct-root", "project")
        mk_node(s, "ct-kid")
        s.flush()
        for side in "ab":
            mk_edge(s, "co-root", f"co-00{side}")
            for i in range(1, LAYERS):
                mk_edge(s, f"co-{i - 1:02d}a", f"co-{i:02d}{side}")
                mk_edge(s, f"co-{i - 1:02d}b", f"co-{i:02d}{side}")
        for src, dst in (("cs-root", "cs-a"), ("cs-a", "cs-b"), ("cs-b", "cs-x"),
                         ("cs-root", "cs-x"), ("cs-x", "cs-y"),
                         ("cl-a", "cl-b"), ("cl-b", "cl-a"), ("ct-root", "ct-kid")):
            mk_edge(s, src, dst)
        s.commit()


def flat(node: dict) -> list[dict]:
    return [node] + [x for kid in node["children"] for x in flat(kid)]


def ids(text: str) -> list[str]:
    return [ln.lstrip("│├└─ ").split(" [")[0] for ln in text.splitlines()]


def main() -> None:
    app.startup()
    kit.mk_user("u-co-owner", "verify-contains-owner", "owner")
    build()
    c, _ = kit.sign_in("verify-contains-owner")

    def outline(root, **params):
        return c.get("/api/graph/outline", params={"root": root, **params}).json()

    def tree_root(nid):
        body = c.get("/api/graph/tree").json()
        return next(r for r in body["roots"] if r["id"] == nid), body["truncated"]

    layered = {"co-root"} | {f"co-{i:02d}{x}" for i in range(LAYERS) for x in "ab"}
    entries = 1 + 2 + 4 * (LAYERS - 1)  # the root, then one per `contains` edge

    print("-- A. shared layers --")
    o = outline("co-root")
    lines = o["text"].splitlines()
    check("the outline has one line per edge plus the root", len(lines) == entries,
          f"{len(lines)} lines, want {entries}")
    check("it names every node, and `count` counts each once",
          set(ids(o["text"])) == layered and o["count"] == len(layered), str(o["count"]))
    check("it is not truncated", o["truncated"] is False)
    # Every layer but the last has one repeat of each of its nodes; the first has one parent.
    check("each repeat of a node with children is marked, and nothing else",
          sum(MARK in ln for ln in lines) == 2 * (LAYERS - 2), str(sum(MARK in ln for ln in lines)))
    top, truncated = tree_root("co-root")
    nodes = flat(top)
    check("the tree has the same entries", len(nodes) == entries, str(len(nodes)))
    check("the tree names every node and is not truncated",
          {n["id"] for n in nodes} == layered and truncated is False)
    check("a tree entry without its children says so",
          sum(n.get("children_elsewhere") is True for n in nodes) == 2 * (LAYERS - 2)
          and all(not n["children"] for n in nodes if n.get("children_elsewhere")))

    print("\n-- B. max_depth and two routes --")
    o = outline("cs-root", max_depth=3)
    check("a node within the limit by its short route keeps its children",
          set(ids(o["text"])) == {"cs-root", "cs-a", "cs-b", "cs-x", "cs-y"}, o["text"])
    o = outline("cs-root", max_depth=2)
    check("max_depth=2 lists two levels and says it stopped",
          set(ids(o["text"])) == {"cs-root", "cs-a", "cs-x"} and o["truncated"] is True, o["text"])

    print("\n-- C. the caps --")
    for name, value in (("CONTAINS_ENTRY_CAP", 10), ("CONTAINS_DEPTH_CAP", 4)):
        saved = getattr(graph_routes, name)
        setattr(graph_routes, name, value)
        try:
            o, t = outline("co-root"), c.get("/api/graph/tree").json()
        finally:
            setattr(graph_routes, name, saved)
        n_lines, n_nodes = len(o["text"].splitlines()), sum(len(flat(r)) for r in t["roots"])
        check(f"{name} sets `truncated` in both answers", o["truncated"] is True and t["truncated"] is True)
        check(f"{name}: the outline is shorter, and its count is what it lists",
              n_lines < entries and o["count"] == len(set(ids(o["text"]))), f"{n_lines} lines")
        if name == "CONTAINS_ENTRY_CAP":
            check("neither answer passes the entry cap", n_lines == 10 and n_nodes == 10,
                  f"{n_lines} lines, {n_nodes} nodes")

    print("\n-- D. a plain tree, and a loop --")
    o = outline("ct-root")
    check("a plain tree reads exactly as it did", o["text"] == "ct-root [project]\n└─ ct-kid [capability]",
          o["text"])
    top, _ = tree_root("ct-root")
    check("...and its tree entries carry no marker", not any("children_elsewhere" in n for n in flat(top)))
    check("a loop is walked once", ids(outline("cl-a")["text"]) == ["cl-a", "cl-b", "cl-a"],
          outline("cl-a")["text"])

    kit.finish()


if __name__ == "__main__":
    try:
        main()
    except testdb.TestDatabaseUnavailable as e:
        print(f"FATAL: {e}")
        sys.exit(1)
