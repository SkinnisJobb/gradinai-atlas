#!/usr/bin/env python3
"""check_oss_headers.py: the public door's browser security headers (LCM patch round 1).

deploy/oss/caddy/Caddyfile's `(security_headers)` snippet sets the CSP, X-Frame-Options,
X-Content-Type-Options, Referrer-Policy and HSTS for every response of the public door. The
OpenShift front, deploy/openshift/base/caddy/Caddyfile (TASK-1490), carries a copy of it. This
checks both files, without Docker (H1-H4 on each):

  H1  the snippet exists and the public-door site imports it;
  H2  each header is set, with the value the Caddyfile's comment argues for;
  H3  neither CSP allows 'unsafe-inline' or 'unsafe-eval' in script-src, and both carry
      frame-ancestors 'none', object-src 'none' and base-uri 'self';
  H4  the legacy board's CSP lists exactly the sha256 of each inline <script> in
      frontend/board.html (computed here, CRLF normalised to LF and NUL to U+FFFD as the
      HTML parser does),
      so an edit to that file cannot silently break /board/legacy behind this proxy;
  H8  (the OSS file only) an operator's extra sites are imported exactly once, as the last
      directive of the file and outside every block, so no shipped site or snippet comes after
      them; the shipped sites/ directory holds none; and examples/tunnel.caddy, the site the
      guide tells an operator to copy, imports the same headers and body limit and refuses every
      peer but the tunnel. What an operator writes in a site of their own is theirs to check;
  H5  board v2 (frontend/v2/index.html) has no inline script, which its CSP relies on;
  H6  the OpenShift Caddyfile's snippet is the OSS one, line for line, so a header changed in
      one file cannot be forgotten in the other;
  H7  atlas-api sends the same two CSPs on the board pages itself (BOARD_CSP and
      BOARD_LEGACY_CSP in backend/routers/assets.py). A browser enforces both policies of a
      response that has two, so they must not differ.

tools/ci/oss_tls_front.sh reads the same headers off a live response (the OSS door), and the
atlas-tls:ubi check in .github/workflows/images.yml off the OpenShift one.

  python tools/ci/check_oss_headers.py
  python tools/ci/check_oss_headers.py --self-test

Stdlib only. Exit 0 clean, 1 findings or a failed self-test.
"""
from __future__ import annotations

import ast
import base64
import hashlib
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CADDYFILE = ROOT / "deploy" / "oss" / "caddy" / "Caddyfile"
OPENSHIFT = ROOT / "deploy" / "openshift" / "base" / "caddy" / "Caddyfile"
LEGACY = ROOT / "frontend" / "board.html"
V2 = ROOT / "frontend" / "v2" / "index.html"
ASSETS = ROOT / "backend" / "routers" / "assets.py"

INLINE_SCRIPT = re.compile(r"<script(?![^>]*\bsrc\s*=)[^>]*>(.*?)</script\s*>", re.S | re.I)
EXPECT = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
    "Strict-Transport-Security": "max-age=31536000",
}


def inline_hashes(html: str) -> list[str]:
    # What the HTML parser hands to the hash: LF line ends, and U+FFFD for a NUL (board.html has two).
    html = html.replace("\r\n", "\n").replace("\r", "\n").replace("\0", "\ufffd")
    return ["sha256-" + base64.b64encode(hashlib.sha256(m.group(1).encode("utf-8")).digest()).decode()
            for m in INLINE_SCRIPT.finditer(html)]


def snippet(caddy: str) -> str | None:
    m = re.search(r"^\(security_headers\)\s*\{\n(.*?)^\}", caddy, re.S | re.M)
    return m.group(1) if m else None


def directives(csp: str) -> dict[str, list[str]]:
    out = {}
    for part in csp.split(";"):
        words = part.split()
        if words:
            out[words[0]] = words[1:]
    return out


def check(caddy: str, legacy_html: str, v2_html: str) -> list[str]:
    bad = []
    body = snippet(caddy)
    if body is None:
        return ["H1 no (security_headers) snippet"]
    door = re.search(r"^\{\$CADDY_PUBLIC_HOST\}:8443\s*\{\n(.*?)^\}", caddy, re.S | re.M)
    if not door or not re.search(r"^\s*import security_headers\s*$", door.group(1), re.M):
        bad.append("H1 the public-door site ({$CADDY_PUBLIC_HOST}:8443) does not import security_headers")
    for name, value in EXPECT.items():
        if not re.search(rf'\b{re.escape(name)}\s+"{re.escape(value)}"', body):
            bad.append(f'H2 {name} "{value}" is not set in (security_headers)')
    csps = dict(re.findall(r'header\s+@(\w+)\s+Content-Security-Policy\s+"([^"]+)"', body))
    if set(csps) != {"board_legacy", "not_board_legacy"}:
        bad.append(f"H2 expected a CSP for @board_legacy and @not_board_legacy, found {sorted(csps)}")
    for which, csp in csps.items():
        d = directives(csp)
        script = d.get("script-src", d.get("default-src", []))
        for word in ("'unsafe-inline'", "'unsafe-eval'"):
            if word in script:
                bad.append(f"H3 {which}: script-src allows {word}")
        for name, want in (("frame-ancestors", ["'none'"]), ("object-src", ["'none'"]),
                           ("base-uri", ["'self'"])):
            if d.get(name) != want:
                bad.append(f"H3 {which}: {name} is {d.get(name)}, expected {want}")
    if "not_board_legacy" in csps:
        extra = [w for w in directives(csps["not_board_legacy"]).get("script-src", []) if w != "'self'"]
        if extra:
            bad.append(f"H3 not_board_legacy: script-src has more than 'self': {extra}")
    if "board_legacy" in csps:
        listed = sorted(w.strip("'") for w in directives(csps["board_legacy"]).get("script-src", [])
                        if w.startswith("'sha256-"))
        want = sorted(inline_hashes(legacy_html))
        if listed != want:
            bad.append(f"H4 the legacy CSP's script hashes {listed} != frontend/board.html's inline "
                       f"scripts {want}: copy the computed ones into the Caddyfile")
    if inline_hashes(v2_html):
        bad.append("H5 frontend/v2/index.html has an inline <script>; its CSP (script-src 'self') blocks it")
    return bad


SITES_IMPORT = "import /etc/caddy/sites/*.caddy"


def extra_sites(caddy: str, shipped: list[str], example: str) -> list[str]:
    def code(text: str) -> list[str]:
        return [ln.rstrip() for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    bad = []
    lines = code(caddy)
    if [ln for ln in lines if "/etc/caddy/sites" in ln] != [SITES_IMPORT] or lines[-1] != SITES_IMPORT:
        bad.append(f"H8 `{SITES_IMPORT}` must stand once, unindented, as the last line of the Caddyfile")
    if shipped:
        bad.append(f"H8 deploy/oss/caddy/sites/ ships {shipped}: every install would serve them")
    site = [ln.strip() for ln in code(example)]
    for want in ("import security_headers", "import body_limit", "handle @not_the_tunnel {",
                 "@not_the_tunnel not remote_ip {$CADDY_TUNNEL_ADDRESS}"):
        if want not in site:
            bad.append(f"H8 examples/tunnel.caddy lacks `{want}`")
    return bad


def self_test() -> int:
    page = "<html><script>a()</script><script src=x></script><script type=module>\r\nb()</script>"
    h = inline_hashes(page)
    good = (
        "(security_headers) {\n"
        '\theader {\n\t\tX-Content-Type-Options "nosniff"\n\t\tX-Frame-Options "DENY"\n'
        '\t\tReferrer-Policy "same-origin"\n\t}\n'
        "\theader @not_board_legacy Content-Security-Policy \"default-src 'self'; script-src 'self'; "
        "object-src 'none'; base-uri 'self'; frame-ancestors 'none'\"\n"
        f"\theader @board_legacy Content-Security-Policy \"script-src 'self' '{h[0]}' '{h[1]}'; "
        "object-src 'none'; base-uri 'self'; frame-ancestors 'none'\"\n"
        '\theader @hsts Strict-Transport-Security "max-age=31536000"\n'
        "}\n\n{$CADDY_PUBLIC_HOST}:8443 {\n\timport security_headers\n}\n"
    )
    ok = len(h) == 2 and check(good, page, "<script src=a></script>") == []
    r = check(good, page + "<script>c()</script>", "<script>x</script>")
    ok = ok and any(x.startswith("H4") for x in r) and any(x.startswith("H5") for x in r)
    r = check(good.replace("script-src 'self';", "script-src 'self' 'unsafe-inline';")
              .replace('"DENY"', '"SAMEORIGIN"').replace("\timport security_headers\n", ""), page, "")
    ok = ok and {x[:2] for x in r} == {"H1", "H2", "H3"}
    ok = ok and check("{$CADDY_PUBLIC_HOST}:8443 {\n}\n", page, "")[0].startswith("H1")
    ok = ok and same_snippet(good, "# another file\n" + good) == []
    ok = ok and same_snippet(good, good.replace("max-age=31536000", "max-age=60"))[0].startswith("H6")
    csps = dict(re.findall(r'header @(\w+) Content-Security-Policy "([^"]+)"', good))
    source = f"BOARD_CSP = {csps['not_board_legacy']!r}\nBOARD_LEGACY_CSP = {csps['board_legacy']!r}\n"
    ok = ok and same_csp(good, source) == [] and len(same_csp(good, "")) == 2
    ok = ok and [x[:12] for x in same_csp(good, source.replace("'none'", "'self'", 1))] == ["H7 BOARD_CSP"]
    ok = ok and inline_hashes("<script>\0</script>") == inline_hashes("<script>\ufffd</script>")
    site = ("a:1 {\n\timport security_headers\n\timport body_limit\n"
            "\t@not_the_tunnel not remote_ip {$CADDY_TUNNEL_ADDRESS}\n\thandle @not_the_tunnel {\n\t}\n}\n")
    ok = ok and extra_sites(good + SITES_IMPORT + "\n# prose\n", [], site) == []
    for caddy in (good, SITES_IMPORT + "\n" + good, good + "b:1 {\n\t" + SITES_IMPORT + "\n}\n"):
        ok = ok and len(extra_sites(caddy, [], site)) == 1
    ok = ok and len(extra_sites(good + SITES_IMPORT, ["x.caddy"], site.replace("import body_limit", ""))) == 2
    print("self-test", "passed" if ok else f"FAILED {r}")
    return 0 if ok else 1


def same_snippet(oss: str, openshift: str) -> list[str]:
    a, b = snippet(oss), snippet(openshift)
    if a is None or b is None or a.replace("\r\n", "\n") != b.replace("\r\n", "\n"):
        return ["H6 the (security_headers) snippet differs from deploy/oss/caddy/Caddyfile's: "
                "copy it over unchanged"]
    return []


def api_csps(source: str) -> dict[str, str]:
    """BOARD_CSP and BOARD_LEGACY_CSP of assets.py, read without importing the app."""
    return {n.targets[0].id: ast.literal_eval(n.value) for n in ast.parse(source).body
            if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name)
            and n.targets[0].id in ("BOARD_CSP", "BOARD_LEGACY_CSP")}


def same_csp(caddy: str, source: str) -> list[str]:
    front = dict(re.findall(r'header\s+@(\w+)\s+Content-Security-Policy\s+"([^"]+)"', snippet(caddy) or ""))
    api = api_csps(source)
    return [f"H7 {name} in backend/routers/assets.py is not the Caddyfile's @{which} CSP: "
            f"{api.get(name)!r} != {front.get(which)!r}"
            for name, which in (("BOARD_CSP", "not_board_legacy"), ("BOARD_LEGACY_CSP", "board_legacy"))
            if name not in api or api[name] != front.get(which)]


def main() -> int:
    if "--self-test" in sys.argv:
        return self_test()
    legacy = LEGACY.read_text(encoding="utf-8")
    v2 = V2.read_text(encoding="utf-8")
    oss = CADDYFILE.read_text(encoding="utf-8")
    openshift = OPENSHIFT.read_text(encoding="utf-8")
    api = same_csp(oss, ASSETS.read_text(encoding="utf-8"))
    api += extra_sites(oss, sorted(p.name for p in (CADDYFILE.parent / "sites").glob("*.caddy")),
                       (CADDYFILE.parent / "examples" / "tunnel.caddy").read_text(encoding="utf-8"))
    rc = 0
    for path, text, extra in ((CADDYFILE, oss, api), (OPENSHIFT, openshift, same_snippet(oss, openshift))):
        bad = check(text, legacy, v2) + extra
        for b in bad:
            print(f"::error file={path.relative_to(ROOT).as_posix()}::{b}")
        rc = rc or (1 if bad else 0)
    if not rc:
        print("check_oss_headers: the OSS and OpenShift public doors set every security header; "
              "legacy script hashes match, and atlas-api sends the same CSPs")
    return rc


if __name__ == "__main__":
    sys.exit(main())
