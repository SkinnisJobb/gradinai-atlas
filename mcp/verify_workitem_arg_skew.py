"""Fail when an MCP work tool declares or forwards a key the workitem API refuses (TASK-1143, criterion 3).

`atlas_file_work` once declared an `owner` argument and forwarded it on every
call, `null` included, after atlas-api had retired the field: `POST`/`PATCH
/api/workitem` answer a payload that merely CARRIES `owner` with 400
`owner_retired`. Nothing in this repo noticed; callers did. This check is what
notices now, offline, from the source of both sides. No list of keys is kept
here, so a future skew turns it red without anyone remembering to edit it.

THE API SIDE, read from `backend/` with `ast` (no import, no database):
  * every `@router.<method>("/api/workitem...")` route and the class of its
    `body` parameter;
  * ACCEPTED = that class's declared fields, its in-repo base classes' included
    (Pydantic drops an undeclared key, or 422s it under ATLAS_STRICT_API);
  * REFUSED = every key the route turns away on presence, i.e. an
    `if "<key>" in <anything>:` whose whole body is one `return` (the shape of
    `if "owner" in body.model_fields_set: return owner_retired_refusal()`).
    A refused key is still declared on the model, so it is taken out of ACCEPTED.

THE MCP SIDE, read from `mcp/app/` the same way:
  * every `client.<method>(<path>, json=<payload>)` whose path is statically
    `/api/workitem...`; the non-literal parts of the path become `{}` and are
    matched against the route templates above;
  * FORWARDED = the payload's keys: a dict literal, or a local name built from
    dict literals and `name["<key>"] = ...`. Anything this cannot read (a
    computed key, `**spread`, `.update(...)`, a payload from elsewhere) is a
    failure, not a pass: an unreadable payload is exactly where a skew hides;
  * DECLARED = the parameters of every `@mcp.tool()` function that reaches such
    a call (through the module's own functions, e.g. `envelope(_file_work_impl)`),
    and of the forwarding function itself.

FAILS when a forwarded key is refused or not accepted, when a declared argument
is a key the route refuses, when an MCP workitem call matches no route, or when
`atlas_file_work`/`atlas_update_work` are no longer found forwarding to
`POST /api/workitem`/`PATCH /api/workitem/{}` (so the reader rotting cannot
read as green). Section B injects skews into copies of the real source,
`owner` first, and proves each one goes red.

    python mcp/verify_workitem_arg_skew.py      # stdlib only
"""

import ast
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
MCP_APP = HERE / "app"
BACKEND = HERE.parent / "backend"
PREFIX = "/api/workitem"
HTTP_METHODS = ("get", "post", "put", "patch", "delete")

#: The floor: these tools must be found, forwarding to these routes. Not the
#: thing checked; the proof that the AST reader still sees the code it checks.
EXPECTED = {"atlas_file_work": ("POST", "/api/workitem"),
            "atlas_update_work": ("PATCH", "/api/workitem/{}")}

failures: list = []


def check(label: str, condition: bool, detail: str = "") -> None:
    print(f"[{'PASS' if condition else 'FAIL'}] {label}" + (f" — {detail}" if detail else ""))
    if not condition:
        failures.append(label)


def load(directory: Path) -> dict:
    return {p.relative_to(directory.parent).as_posix(): p.read_text(encoding="utf-8")
            for p in sorted(directory.rglob("*.py")) if "verify_" not in p.name}


# --------------------------------------------------------------------------- #
# API side
# --------------------------------------------------------------------------- #

def _template(path: str) -> str:
    """`/api/workitem/{workitem_id}/x` -> `/api/workitem/{}/x`."""
    out, depth = [], 0
    for ch in path:
        if ch == "{":
            if depth == 0:
                out.append("{}")
            depth += 1
        elif ch == "}":
            depth -= 1
        elif depth == 0:
            out.append(ch)
    return "".join(out)


def _model_fields(cls: ast.ClassDef, classes: dict, seen=()) -> set:
    fields = set()
    for base in cls.bases:
        name = base.attr if isinstance(base, ast.Attribute) else getattr(base, "id", None)
        if name in classes and name not in seen:
            fields |= _model_fields(classes[name], classes, seen + (cls.name,))
    for stmt in cls.body:
        if (isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name)
                and not stmt.target.id.startswith("_")
                and "ClassVar" not in ast.unparse(stmt.annotation)):
            fields.add(stmt.target.id)
    return fields


def _presence_refusals(fn: ast.FunctionDef) -> set:
    keys = set()
    for node in ast.walk(fn):
        if not isinstance(node, ast.If):
            continue
        t = node.test
        if (isinstance(t, ast.Compare) and len(t.ops) == 1 and isinstance(t.ops[0], ast.In)
                and isinstance(t.left, ast.Constant) and isinstance(t.left.value, str)
                and len(node.body) == 1 and isinstance(node.body[0], ast.Return)):
            keys.add(t.left.value)
    return keys


def api_routes(backend_sources: dict) -> tuple[dict, list]:
    """{(METHOD, template): {"accepted", "refused", "model", "where"}}, problems."""
    trees = {name: ast.parse(src, filename=name) for name, src in backend_sources.items()}
    classes, problems, routes = {}, [], {}
    for tree in trees.values():
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                classes.setdefault(node.name, node)
    for name, tree in trees.items():
        for fn in ast.walk(tree):
            if not isinstance(fn, ast.FunctionDef):
                continue
            for dec in fn.decorator_list:
                if not (isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute)
                        and dec.func.attr in HTTP_METHODS and dec.args
                        and isinstance(dec.args[0], ast.Constant)
                        and isinstance(dec.args[0].value, str)
                        and dec.args[0].value.startswith(PREFIX)):
                    continue
                key = (dec.func.attr.upper(), _template(dec.args[0].value))
                body = next((a for a in fn.args.args if a.arg == "body"), None)
                if body is None or body.annotation is None:
                    routes[key] = {"accepted": set(), "refused": set(), "model": None,
                                   "where": f"{name}:{fn.name}"}
                    continue
                model = ast.unparse(body.annotation)
                if model not in classes:
                    problems.append(f"{key[0]} {key[1]} ({name}:{fn.name}): body model "
                                    f"{model!r} is not a class this check can find in backend/")
                    continue
                refused = _presence_refusals(fn)
                routes[key] = {"accepted": _model_fields(classes[model], classes) - refused,
                               "refused": refused, "model": model, "where": f"{name}:{fn.name}"}
    return routes, problems


# --------------------------------------------------------------------------- #
# MCP side
# --------------------------------------------------------------------------- #

def _static_path(expr) -> str | None:
    """The path with every non-literal part as `{}`; None if it does not start literally."""
    if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
        return expr.value
    if isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.Add):
        left = _static_path(expr.left)
        if left is None:
            return None
        right = _static_path(expr.right)
        return left + (right if right is not None else "{}")
    if isinstance(expr, ast.JoinedStr):
        return "".join(v.value if isinstance(v, ast.Constant) else "{}" for v in expr.values)
    return None


def _dict_keys(d: ast.Dict, where: str, problems: list) -> set:
    keys = set()
    for k in d.keys:
        if isinstance(k, ast.Constant) and isinstance(k.value, str):
            keys.add(k.value)
        else:
            problems.append(f"{where}: payload has a key this check cannot read "
                            f"({'**spread' if k is None else ast.unparse(k)})")
    return keys


def _payload_keys(fn: ast.FunctionDef, expr, where: str, problems: list) -> set:
    if isinstance(expr, ast.Dict):
        return _dict_keys(expr, where, problems)
    if not isinstance(expr, ast.Name):
        problems.append(f"{where}: payload {ast.unparse(expr)!r} is neither a dict literal "
                        f"nor a local name; this check cannot read its keys")
        return set()
    var, keys, built = expr.id, set(), False
    for node in ast.walk(fn):
        targets, value = [], None
        if isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets, value = [node.target], node.value
        for t in targets:
            if isinstance(t, ast.Name) and t.id == var:
                built = True
                if isinstance(value, ast.Dict):
                    keys |= _dict_keys(value, where, problems)
                else:
                    problems.append(f"{where}: `{var}` is assigned {ast.unparse(value)!r}, "
                                    f"not a dict literal; this check cannot read its keys")
            elif (isinstance(t, ast.Subscript) and isinstance(t.value, ast.Name)
                  and t.value.id == var):
                if isinstance(t.slice, ast.Constant) and isinstance(t.slice.value, str):
                    keys.add(t.slice.value)
                else:
                    problems.append(f"{where}: `{var}[{ast.unparse(t.slice)}]` is a key "
                                    f"this check cannot read")
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name) and node.func.value.id == var
                and node.func.attr in ("update", "setdefault", "__setitem__")):
            problems.append(f"{where}: `{var}.{node.func.attr}(...)` adds keys this check "
                            f"cannot read; build the payload with literal keys")
    if not built:
        problems.append(f"{where}: `{var}` is not built in this function (a parameter or "
                        f"global?); this check cannot read its keys")
    return keys


def _is_tool(fn) -> bool:
    for dec in fn.decorator_list:
        target = dec.func if isinstance(dec, ast.Call) else dec
        if isinstance(target, ast.Attribute) and target.attr == "tool":
            return True
    return False


def _params(fn) -> list:
    a = fn.args
    return [x.arg for x in a.posonlyargs + a.args + a.kwonlyargs]


def mcp_calls(mcp_sources: dict) -> tuple[dict, list]:
    """{tool: {"declared": [...], "calls": [(method, template, fn, keys, fn_params)]}}, problems."""
    problems, tools = [], {}
    for name, src in mcp_sources.items():
        tree = ast.parse(src, filename=name)
        fns = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
        by_name = {f.name: f for f in fns}
        calls = {}  # function name -> list of calls it makes itself
        for fn in fns:
            for node in ast.walk(fn):
                if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                        and node.func.attr in HTTP_METHODS and node.args):
                    continue
                path = _static_path(node.args[0])
                if path is None or not path.startswith(PREFIX):
                    continue
                if path != PREFIX and not path.startswith(PREFIX + "/"):
                    continue  # /api/workitems, a different route family
                payload = next((k.value for k in node.keywords if k.arg == "json"), None)
                where = f"{name}:{fn.name} {node.func.attr.upper()} {path}"
                keys = None if payload is None else _payload_keys(fn, payload, where, problems)
                calls.setdefault(fn.name, []).append(
                    (node.func.attr.upper(), path, fn.name, keys, _params(fn)))
        if not calls:
            continue
        for fn in fns:
            if not _is_tool(fn):
                continue
            reached, todo = set(), [fn.name]
            while todo:
                cur = todo.pop()
                if cur in reached or cur not in by_name:
                    continue
                reached.add(cur)
                todo += [n.id for n in ast.walk(by_name[cur]) if isinstance(n, ast.Name)]
            tool_calls = [c for f in sorted(reached) for c in calls.get(f, [])]
            if tool_calls:
                tools[fn.name] = {"declared": _params(fn), "calls": tool_calls, "module": name}
    return tools, problems


# --------------------------------------------------------------------------- #
# The comparison
# --------------------------------------------------------------------------- #

def skew(mcp_sources: dict, backend_sources: dict, verbose: bool = False) -> list:
    routes, problems = api_routes(backend_sources)
    tools, mcp_problems = mcp_calls(mcp_sources)
    problems += mcp_problems
    for tool, want in EXPECTED.items():
        found = {(m, p) for m, p, *_ in tools.get(tool, {}).get("calls", [])}
        if want not in found:
            problems.append(f"{tool}: not found forwarding to {want[0]} {want[1]} — the reader "
                            f"no longer sees the tool, so it cannot vouch for it (found {sorted(found)})")
    for tool, info in sorted(tools.items()):
        for method, path, fn_name, keys, fn_params in info["calls"]:
            route = routes.get((method, path))
            if route is None:
                problems.append(f"{tool} ({info['module']}:{fn_name}): {method} {path} matches no "
                                f"backend route")
                continue
            for arg in info["declared"]:
                if arg in route["refused"]:
                    problems.append(f"{tool}: DECLARES argument `{arg}`, which {method} {path} "
                                    f"refuses on presence ({route['where']})")
            for arg in fn_params:
                if arg in route["refused"]:
                    problems.append(f"{tool} ({fn_name}): takes `{arg}`, which {method} {path} "
                                    f"refuses on presence ({route['where']})")
            for key in sorted(keys or ()):
                if key in route["refused"]:
                    problems.append(f"{tool} ({fn_name}): FORWARDS `{key}`, which {method} {path} "
                                    f"refuses on presence ({route['where']})")
                elif key not in route["accepted"]:
                    problems.append(f"{tool} ({fn_name}): FORWARDS `{key}`, which {method} {path} "
                                    f"does not accept ({route['model']} has no such field)")
            if verbose:
                print(f"   {tool}: {method} {path} forwards {sorted(keys or ())}; "
                      f"{route['model']} refuses {sorted(route['refused'])}")
    return problems


# --------------------------------------------------------------------------- #
# Fault injection for the self-tests
# --------------------------------------------------------------------------- #

def _rewrite(sources: dict, suffix: str, fn_name: str, edit) -> dict:
    out = dict(sources)
    for name, src in sources.items():
        if not name.endswith(suffix):
            continue
        tree = ast.parse(src)
        for fn in ast.walk(tree):
            if isinstance(fn, ast.FunctionDef) and fn.name == fn_name:
                edit(fn)
                out[name] = ast.unparse(ast.fix_missing_locations(tree))
                return out
    raise SystemExit(f"self-test setup: no {fn_name} in *{suffix}")


def _add_kwarg(name: str):
    def edit(fn):
        fn.args.kwonlyargs.append(ast.arg(arg=name, annotation=ast.parse("str | None", mode="eval").body))
        fn.args.kw_defaults.append(ast.Constant(None))
    return edit


def _before_last(stmt: str):
    def edit(fn):
        fn.body.insert(len(fn.body) - 1, ast.parse(stmt).body[0])
    return edit


def _red(problems: list, *words) -> bool:
    return any(all(w in p for w in words) for p in problems)


def main() -> None:
    mcp_src, backend_src = load(MCP_APP), load(BACKEND)

    print("-- A. the tree as it stands: no skew --")
    real = skew(mcp_src, backend_src, verbose=True)
    for p in real:
        print("   SKEW:", p)
    check("no MCP work tool declares or forwards a key the workitem API refuses or lacks",
          real == [], f"{len(real)} problem(s)")
    routes, _ = api_routes(backend_src)
    check("the API side is read from code: POST /api/workitem refuses `owner` on presence",
          "owner" in routes.get(("POST", "/api/workitem"), {}).get("refused", set()),
          str(routes.get(("POST", "/api/workitem"), {}).get("refused")))
    check("...and so does PATCH /api/workitem/{}",
          "owner" in routes.get(("PATCH", "/api/workitem/{}"), {}).get("refused", set()))

    print("-- B. injected skews go red --")
    p = skew(_rewrite(mcp_src, "tools_work.py", "atlas_file_work", _add_kwarg("owner")), backend_src)
    check("a fake `owner` argument DECLARED on atlas_file_work is red, naming tool and argument",
          _red(p, "atlas_file_work", "DECLARES", "`owner`"), str(p))
    p = skew(_rewrite(mcp_src, "tools_work.py", "_file_work_impl",
                      _before_last('payload["owner"] = None')), backend_src)
    check("`owner` FORWARDED by atlas_file_work (even as null) is red",
          _red(p, "atlas_file_work", "FORWARDS", "`owner`", "refuses"), str(p))
    p = skew(_rewrite(mcp_src, "tools_work.py", "_file_work_impl", _add_kwarg("owner")), backend_src)
    check("`owner` taken by the forwarding function itself is red",
          _red(p, "atlas_file_work", "_file_work_impl", "`owner`"), str(p))
    p = skew(_rewrite(mcp_src, "tools_work.py", "_update_work_impl",
                      _before_last('patch["assigne"] = None')), backend_src)
    check("a key the PATCH model does not declare is red on atlas_update_work",
          _red(p, "atlas_update_work", "`assigne`", "does not accept"), str(p))
    p = skew(_rewrite(mcp_src, "tools_work.py", "_update_work_impl",
                      _before_last("patch.update(extra)")), backend_src)
    check("a payload this check cannot read is red, not silently green",
          _red(p, "patch.update"), str(p))
    p = skew(_rewrite(mcp_src, "tools_work.py", "_file_work_impl",
                      _before_last('payload["priority"] = payload["labels"] = None')), backend_src)
    check("...a chained assignment of accepted keys stays green", p == [], str(p))

    print("-- C. the API side moving turns it red with no edit here --")
    p = skew(mcp_src, _rewrite(backend_src, "workitems.py", "patch_workitem",
                               _before_last('if "status" in updates:\n    return owner_retired_refusal()')))
    check("the backend newly refusing `status` on PATCH turns atlas_update_work red",
          _red(p, "atlas_update_work", "`status`", "refuses"), str(p))
    p = skew(mcp_src, _rewrite(backend_src, "workitems.py", "create_workitem",
                               _before_last('if "type" in body.model_fields_set:\n    return None')))
    check("...and refusing `type` on POST turns atlas_file_work red (declared and forwarded)",
          _red(p, "atlas_file_work", "DECLARES", "`type`")
          and _red(p, "atlas_file_work", "FORWARDS", "`type`"), str(p))

    print("-- D. the reader cannot rot into a pass --")
    p = skew({k: v.replace('"/api/workitem"', '"/api/elsewhere"') for k, v in mcp_src.items()},
             backend_src)
    check("atlas_file_work no longer found forwarding to POST /api/workitem is red",
          _red(p, "atlas_file_work", "not found forwarding"), str(p))

    print(f"\n{'FAILED:' + str(len(failures)) if failures else 'ALL PASSED'}")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
