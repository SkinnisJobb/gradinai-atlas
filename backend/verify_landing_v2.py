"""The two pages a stranger can meet: an install's front page, and the product website in `site/`,
which no install carries (docs/oss/adr/0006). No database.

  A. AN INSTALL'S `/`. GET and HEAD serve `frontend/landing.html` byte for byte with exactly the
     pinned header set (`private, no-cache`, `Vary: Cookie`); `auth.PUBLIC_ROUTES` is the
     documented default set; there is no `/site/` route and every `/site/` path is gated like any
     other. The removed setting ATLAS_LANDING changes none of it, whatever its value, and does
     not stop the boot. The page has no script, form or handler and requests nothing.
  B. THE WEBSITE LOADS NOTHING FROM ANYONE ELSE AND RUNS NO INLINE SCRIPT. No address off the site
     but the exact links to the source repository and the one link-preview picture; the page
     carries its own Content-Security-Policy as a meta tag (static hosting sends no header of
     ours), with no `'unsafe-*'`; every <script> has a src and no body; no inline style, handler,
     form or frame; every picture has alt text and a size; one h1 and no skipped heading level.
     Every file it names is in `site/`, by a RELATIVE path, so it works at any path of a domain.
  C. WHAT THE WEBSITE SAYS IS IN THE HTML, script or not: what Atlas is, what is not built, its
     limits.
  D. NO INSTALL CARRIES IT: no code, image or setting under backend/, frontend/ or deploy/ names it.

A runs one child process per value of the old setting (settings are read at import), with an
unreachable database URL. The signed-in and machine branches of `/` need a database:
verify_object_graph.py covers them.

    python verify_landing_v2.py               # everything
    python verify_landing_v2.py --site-only   # B to D: standard library only (site.yml)
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import subprocess
import sys
from html.parser import HTMLParser
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
FRONT = REPO / "frontend" / "landing.html"
SITE = REPO / "site"
SHOTS = ("board-whole", "decision-item", "fresh-seed-graph")
#: Every file the site is made of. A file not named here fails the check, and so does a missing one.
SITE_FILES = {"index.html", "landing.css", "landing.js", "favicon.svg", "img/preview.png", "img/map/terrain.svg"} | {
    f"img/shots/{s}{v}.png" for s in SHOTS for v in ("", "-390", "-dark", "-390-dark")}
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'none'; "
       "object-src 'none'; base-uri 'none'; form-action 'none'")

failures: list[str] = []


def check(label: str, condition: bool, detail: str = "") -> None:
    print(f"[{'PASS' if condition else 'FAIL'}] {label}" + (f" - {detail}" if detail else ""))
    if not condition:
        failures.append(label)


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


BASE_ENV = {k: v for k, v in os.environ.items()
            if k not in ("ATLAS_LANDING", "ATLAS_PUBLIC_DOCS", "ATLAS_TEST_DB_URL")}
BASE_ENV.update({
    # Unreachable on purpose: nothing below may need the database.
    "ATLAS_DB_URL": "postgresql+psycopg2://atlas:unused@127.0.0.1:1/unused",
    "ATLAS_PASSWORD_PEPPER": base64.b64encode(os.urandom(32)).decode(),
    "ATLAS_TOKEN_PEPPER": base64.b64encode(os.urandom(32)).decode(),
    "ATLAS_LOGIN_ORIGINS": "https://testserver",
    "ATLAS_BREACH_CHECK": "bundled",
    "ATLAS_SEED": "none",
    "ATLAS_LEGACY_V0": "0",
    "ATLAS_FRONTEND_DIR": str(REPO / "frontend"),
})

CHILD = r'''
import base64, hashlib, json, sys
cfg = json.loads(sys.stdin.read())
import app, auth, route_table
from fastapi.testclient import TestClient
c = TestClient(app.app, base_url="https://testserver", follow_redirects=False)
out = {"public": sorted(auth.PUBLIC_ROUTES), "req": [],
       "site_routes": sorted({getattr(r, "path", "") for r in route_table.live_routes(app.app)
                              if getattr(r, "path", "").startswith("/site")})}
for method, path, headers in cfg["reqs"]:
    r = c.request(method, path, headers=headers)
    out["req"].append({"method": method, "path": path, "status": r.status_code,
                       "headers": {k.lower(): v for k, v in r.headers.items()},
                       "sha": hashlib.sha256(r.content).hexdigest(), "len": len(r.content)})
print("CHILD " + json.dumps(out))
'''


def child(env: dict, reqs: list) -> dict:
    e = dict(BASE_ENV)
    e.update(env)
    p = subprocess.run([sys.executable, "-c", CHILD], cwd=HERE, env=e, input=json.dumps({"reqs": reqs}),
                       capture_output=True, text=True, timeout=300)
    line = next((ln for ln in p.stdout.splitlines() if ln.startswith("CHILD ")), None)
    if line is None:
        print(f"  child env={env} exited {p.returncode}")
        print("  stderr: " + p.stderr[-2000:].replace("\n", "\n  "))
        return {}
    return json.loads(line[len("CHILD "):])


JSON = {"Accept": "application/json"}
HTML = {"Accept": "text/html"}
DEFAULT_PUBLIC = {"/", "/healthz", "/readyz", "/auth/login", "/auth/password/change", "/auth/denied",
                  "/auth/privacy", "/favicon.ico"}
#: The headers `/` answers a stranger with (unchanged since 2026-11-01). The
#: values that vary per file (length, date, etag) are compared to the file, not pinned.
FRONT_HEADER_NAMES = {"cache-control", "vary", "content-type", "accept-ranges", "content-length",
                   "last-modified", "etag"}


def front_page() -> None:
    print("=" * 78)
    print("A. an install's `/`: the small front page, whatever the removed ATLAS_LANDING says")
    print("=" * 78)
    front = FRONT.read_bytes()
    reqs = [["GET", "/", HTML], ["HEAD", "/", HTML], ["GET", "/", JSON],
            ["GET", "/site/landing.css", JSON], ["GET", "/site/index.html", JSON],
            ["GET", "/site/landing.css", HTML], ["POST", "/site/landing.css", JSON]]
    for name, env in (("unset", {}), ("v2", {"ATLAS_LANDING": "v2"}), ("nonsense", {"ATLAS_LANDING": "v3"})):
        out = child(env, reqs)
        r = out.get("req") or []
        check(f"[{name}] the app boots and answers", len(r) == len(reqs))
        if len(r) != len(reqs):
            continue
        get, head, getj = r[:3]
        check(f"[{name}] GET / is 200 and frontend/landing.html byte for byte",
              get["status"] == 200 and get["sha"] == sha(front) and get["len"] == len(front))
        check(f"[{name}] GET / for a JSON client is the same page", getj["sha"] == sha(front))
        for label, x in (("GET", get), ("HEAD", head)):
            h = x["headers"]
            check(f"[{name}] {label} / carries exactly the pinned header set",
                  set(h) == FRONT_HEADER_NAMES, str(sorted(set(h) ^ FRONT_HEADER_NAMES)))
            check(f"[{name}] {label} / is `private, no-cache` + `Vary: Cookie`, text/html, the file's length",
                  h.get("cache-control") == "private, no-cache" and h.get("vary") == "Cookie"
                  and h.get("content-type") == "text/html; charset=utf-8"
                  and h.get("content-length") == str(len(front)))
        check(f"[{name}] HEAD / sends no body", head["status"] == 200 and head["len"] == 0)
        check(f"[{name}] PUBLIC_ROUTES is the documented default set", set(out["public"]) == DEFAULT_PUBLIC,
              str(sorted(set(out["public"]) ^ DEFAULT_PUBLIC)))
        check(f"[{name}] no /site/ route is registered", out["site_routes"] == [], str(out["site_routes"]))
        check(f"[{name}] /site/ paths are gated like any other (401, 302 for a browser, a POST refused)",
              [x["status"] for x in r[3:6]] == [401, 401, 302] and r[6]["status"] in (401, 405),
              str([x["status"] for x in r[3:]]))
    text = front.decode("utf-8")
    check("the front page has no script, form, frame, handler or stylesheet link",
          not re.search(r"(?i)<(script|form|iframe|object|embed|base)\b|\son\w+\s*=|javascript:|rel=.stylesheet", text))
    check("the front page's only links are sign-in and the privacy notice",
          re.findall(r'<a [^>]*href="([^"]*)"', text) == ["/auth/login", "/auth/privacy"])
    check("the front page requests nothing: no src, no url(), no @import, its icon is a data: URI",
          not re.search(r"(?i)\ssrc(set)?\s*=|url\(|@import", text)
          and re.findall(r'<link [^>]*href="([^"]{0,5})', text) == ["data:"])


if "--site-only" not in sys.argv[1:]:
    front_page()

on_disk = {str(f.relative_to(SITE)).replace(os.sep, "/") for f in SITE.rglob("*") if f.is_file()}
check("site/ holds exactly the listed files", on_disk == SITE_FILES, str(sorted(on_disk ^ SITE_FILES)))

print("=" * 78)
print("B. the website: no third party, no inline script")
print("=" * 78)
#: An absolute or protocol-relative URL with a host. A bare `https://` in prose ("one published
#: https:// port") names a scheme, not a place, and is allowed.
OFF_ORIGIN = re.compile(r"(?i)\b(?:https?|ftp|wss?)://[\w.-]|(?<![:\w/])//[\w-]+(?:\.[\w-]+)+")
#: The only addresses off this origin the page may name, as whole strings: links a reader clicks,
#: and the og:image a preview service reads. Neither is fetched by a browser showing the page.
REPO_URL = "https://github.com/SkinnisJobb/gradinai-atlas"
REPO_LINKS = {REPO_URL} | {f"{REPO_URL}/blob/master/{p}" for p in (
    "CONTRIBUTING.md", "docs/oss/README.md", "docs/oss/INSTALL.md", "docs/oss/CONFIG.md",
    "docs/oss/RELEASES.md")}
PREVIEW_FILE = "site/img/preview.png"
PREVIEW_IMAGE = "https://github.com/SkinnisJobb/gradinai-atlas/raw/master/" + PREVIEW_FILE
URL_ATTRS = {"href", "src", "srcset", "poster", "action", "data", "formaction", "xlink:href", "background",
             "cite", "longdesc", "manifest", "ping"}
BANNED_TAGS = {"iframe", "frame", "object", "embed", "form", "base", "applet", "portal", "style"}


class Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.problems: list[str] = []
        self.loads: list[str] = []        # files the browser fetches
        self.links: list[str] = []        # navigation targets
        self.previews: list[str] = []     # og:image, read by preview services only
        self.imgs: list[dict] = []
        self.sources: list[dict] = []
        self.headings: list[tuple[int, str]] = []
        self.ids: set[str] = set()
        self.text: list[str] = []
        self._h: list = []
        self._script = False

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if "id" in a:
            self.ids.add(a["id"])
        for k, v in a.items():
            if k.startswith("on"):
                self.problems.append(f"<{tag} {k}=...> inline handler")
            if k == "style":
                self.problems.append(f"<{tag} style=...> inline style")
            if k in URL_ATTRS and re.match(r"\s*(javascript|vbscript|data):", v, re.I):
                self.problems.append(f"<{tag} {k}={v[:30]!r}> script or data URL")
            if k == "hidden":
                self.problems.append(f"<{tag} hidden> content hidden without script")
        if tag in BANNED_TAGS:
            self.problems.append(f"<{tag}> is not allowed on this page")
        if tag == "meta" and a.get("http-equiv", "").lower() == "refresh":
            self.problems.append("<meta http-equiv=refresh>")
        if tag == "meta" and "noindex" in a.get("content", "").lower():
            self.problems.append("noindex")
        if tag == "meta" and a.get("property") == "og:image":
            self.previews.append(a.get("content", ""))
        if tag == "script":
            if not a.get("src"):
                self.problems.append("<script> without src (inline script)")
            else:
                self.loads.append(a["src"])
            self._script = True
        if tag == "link":
            if a.get("href"):
                self.loads.append(a["href"])
        if tag == "img":
            self.imgs.append(a)
            if a.get("src"):
                self.loads.append(a["src"])
        if tag == "source":
            self.sources.append(a)
            for part in a.get("srcset", "").split(","):
                if part.strip():
                    self.loads.append(part.strip().split()[0])
        if tag == "a" and "href" in a:
            self.links.append(a["href"])
        if re.fullmatch(r"h[1-6]", tag):
            self._h.append([int(tag[1]), ""])

    def handle_endtag(self, tag):
        if tag == "script":
            self._script = False
        if re.fullmatch(r"h[1-6]", tag) and self._h:
            lvl, txt = self._h.pop()
            self.headings.append((lvl, " ".join(txt.split())))

    def handle_data(self, data):
        if self._script and data.strip():
            self.problems.append("<script> with a body (inline script)")
        for h in self._h:
            h[1] += data
        self.text.append(data)


html_text = (SITE / "index.html").read_text(encoding="utf-8")
page = Page()
page.feed(html_text)
check("index.html: no inline script, inline style, handler, script URL, banned element or noindex",
      not page.problems, "; ".join(page.problems[:8]))
# Remove exactly the allowed attributes, then the old rule holds for everything that is left.
own_text = html_text.replace(f'<meta property="og:image" content="{PREVIEW_IMAGE}">', "")
for u in REPO_LINKS:
    own_text = own_text.replace(f'<a href="{u}">', "<a>").replace(f'<a class="button" href="{u}">', "<a>")
    for cls in ("second", "login"):
        own_text = own_text.replace(f'<a class="{cls}" href="{u}">', "<a>")
own_text = own_text.replace(f"\ngit clone {REPO_URL} atlas\n", "\n")  # text in the install commands
check("index.html: no URL off this origin (comments included) but the listed repository links and og:image",
      not OFF_ORIGIN.search(own_text), str(OFF_ORIGIN.findall(own_text)[:5]))
check("the page links to the source repository, and every linked file is in this tree",
      REPO_URL in page.links and all((REPO / u.split("/blob/master/")[1]).is_file()
                                     for u in REPO_LINKS if "/blob/master/" in u))
check("the link preview is one og:image, a picture that is in this tree",
      page.previews == [PREVIEW_IMAGE] and (REPO / PREVIEW_FILE).is_file(), str(page.previews))
check("no {{PLACEHOLDER}} is left on the page", not re.search(r"\{\{\w+\}\}", html_text))
check("the page carries the Content-Security-Policy, before anything it loads",
      f'<meta http-equiv="Content-Security-Policy" content="{CSP}">' in html_text
      and html_text.index("Content-Security-Policy") < html_text.index("<link"))
bad_loads = [u for u in page.loads if u not in SITE_FILES]
check("every file the page loads is a listed file, by a relative path",
      not bad_loads and page.loads, str(bad_loads))
check("it loads exactly one script and one stylesheet",
      [u for u in page.loads if u.endswith(".js")] == ["landing.js"]
      and [u for u in page.loads if u.endswith(".css")] == ["landing.css"])
bad_links = [u for u in page.links if not (u.startswith("#") and u[1:] in page.ids) and u not in REPO_LINKS]
check("every link is an in-page anchor that exists, or a listed repository link",
      not bad_links, str(bad_links))
check("every image has a non-empty alt, a width and a height (no layout jump, no silent picture)",
      page.imgs and all(i.get("alt", "").strip() and i.get("width", "").isdigit() and i.get("height", "").isdigit()
                        for i in page.imgs))
check("every <source> has a width and a height too",
      all(s.get("width", "").isdigit() and s.get("height", "").isdigit() for s in page.sources))
levels = [lvl for lvl, _ in page.headings]
check("exactly one h1, and it comes first", levels.count(1) == 1 and levels[0] == 1)
check("no heading skips a level going down", all(b <= a + 1 for a, b in zip(levels, levels[1:])), str(levels))
check('<html lang="en">', '<html lang="en">' in html_text)

css = (SITE / "landing.css").read_text(encoding="utf-8")
css_urls = re.findall(r"url\(\s*['\"]?([^'\")]+)", css)
check("landing.css: no @import, and no url() except a listed site file",
      "@import" not in css and all(u in SITE_FILES for u in css_urls), str(css_urls))
check("landing.css: no URL off this origin", not OFF_ORIGIN.search(css), str(OFF_ORIGIN.findall(css)[:5]))
check("landing.css: no expression() or behavior: (old script-in-CSS)", not re.search(r"expression\(|(?<![\w-])behavior\s*:|-moz-binding", css, re.I))


def strip_js_comments(src: str) -> str:
    """Drops /* */ and // comments outside string literals (the file uses no regex literals)."""
    out, i, n, q = [], 0, len(src), None
    while i < n:
        c = src[i]
        if q:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(src[i + 1]); i += 2; continue
            if c == q:
                q = None
            i += 1
        elif c in "\"'`":
            q = c; out.append(c); i += 1
        elif src.startswith("/*", i):
            j = src.find("*/", i + 2); i = n if j < 0 else j + 2
        elif src.startswith("//", i):
            j = src.find("\n", i); i = n if j < 0 else j
        else:
            out.append(c); i += 1
    return "".join(out)


js = strip_js_comments((SITE / "landing.js").read_text(encoding="utf-8"))
JS_BANNED = {
    "eval": r"\beval\s*\(", "new Function": r"\bnew\s+Function\b|\bFunction\s*\(",
    "a string timer": r"set(?:Timeout|Interval)\s*\(\s*['\"`]",
    "innerHTML/outerHTML/insertAdjacentHTML": r"\b(?:inner|outer)HTML\b|insertAdjacentHTML",
    "document.write": r"document\.write", "fetch": r"\bfetch\s*\(", "XMLHttpRequest": r"XMLHttpRequest",
    "sendBeacon": r"sendBeacon", "WebSocket": r"WebSocket", "EventSource": r"EventSource",
    "dynamic import()": r"\bimport\s*\(", "a static import": r"^\s*import\s", "a worker": r"\bWorker\s*\(",
    "storage": r"localStorage|sessionStorage|indexedDB", "cookies": r"document\.cookie",
    "the URL": r"location\.(?:search|hash|href|pathname)|URLSearchParams|document\.referrer|window\.name",
    "setAttribute('style')": r"setAttribute\(\s*['\"]style", "an <a> or <img> built in script":
        r"createElement\(\s*['\"](?:a|img|script|iframe|link|style)['\"]",
}
hits = [k for k, rx in JS_BANNED.items() if re.search(rx, js, re.M)]
check("landing.js: none of eval, new Function, string timers, HTML injection, requests, storage, "
      "cookies or URL reads", not hits, str(hits))
check("landing.js: no URL off this origin", not OFF_ORIGIN.search(js), str(OFF_ORIGIN.findall(js)[:5]))
node = subprocess.run(["node", "--check", str(SITE / "landing.js")], capture_output=True, text=True) \
    if any((Path(p) / ("node.exe" if os.name == "nt" else "node")).is_file()
           for p in os.environ.get("PATH", "").split(os.pathsep)) else None
check("landing.js parses (node --check)", node is not None and node.returncode == 0,
      "node not found" if node is None else node.stderr[-300:])

svgs = sorted(SITE.rglob("*.svg"))
for svg in svgs:
    t = svg.read_text(encoding="utf-8", errors="replace")
    body = re.sub(r"\sxmlns(?::\w+)?\s*=\s*(['\"])[^'\"]*\1", "", t)  # namespace names are not requests
    body = re.sub(r"<!DOCTYPE[^>]*>", "", body, flags=re.I)
    refs = re.findall(r"(?:href|src)\s*=\s*['\"]([^'\"]*)", body) + re.findall(r"url\(\s*['\"]?([^'\")]+)", body)
    probs = []
    if re.search(r"<script\b", body, re.I):
        probs.append("<script>")
    if re.search(r"\son\w+\s*=", body, re.I):
        probs.append("on*= handler")
    if re.search(r"<foreignObject\b", body, re.I) and re.search(r"<(iframe|object|embed)\b", body, re.I):
        probs.append("embedded document")
    probs += [f"ref {u!r}" for u in refs if not (u.startswith("#") or u.startswith("data:image/"))]
    if OFF_ORIGIN.search(body):
        probs.append("off-origin URL " + OFF_ORIGIN.search(body).group(0))
    check(f"drawing {svg.name}: no script, no handler, no reference outside the file", not probs, "; ".join(probs))
print(f"  note: {len(svgs)} drawing(s) on disk checked")
# A drawing's frame is its own viewBox: the img/source width and height reserve exactly the
# drawing's shape, so the text below never moves when it arrives.
frames = {}
for a in page.imgs + page.sources:
    url = a.get("src") or a.get("srcset", "").split()[0] if (a.get("src") or a.get("srcset")) else ""
    if url.startswith("img/map/"):
        frames[url] = (a.get("width"), a.get("height"))
mismatch = []
for svg in svgs:
    vb = re.search(r'viewBox\s*=\s*"\s*[\d.]+\s+[\d.]+\s+([\d.]+)\s+([\d.]+)', svg.read_text(encoding="utf-8"))
    want = (str(int(float(vb.group(1)))), str(int(float(vb.group(2))))) if vb else None
    got = frames.get("img/map/" + svg.name)
    if got is not None and got != want:
        mismatch.append(f"{svg.name}: page {got}, viewBox {want}")
check("each drawing's width and height on the page are its viewBox",
      not mismatch and frames, "; ".join(mismatch) or str(len(frames)))

# --------------------------------------------------------------------------- #
print("=" * 78)
print("C. the website: the content is in the HTML without script")
print("=" * 78)


def norm(s: str) -> str:
    return " ".join(s.replace("\u2019", "'").replace("\u201c", '"').replace("\u201d", '"').split())


page_text = norm(" ".join(page.text))
# What Atlas is, and the claims a reader must never lose: that it is alpha and still changes, what
# Atlas does not protect against. Changing one of these is a decision, not a copy edit.
for phrase in ("Atlas is where a team and its AI agents plan and track the work together",
               "What is MCP?", "In alpha.", "settings and APIs still change between releases",
               "Atlas cannot protect you from someone with root on the machine",
               "What your agent sends to its own model provider is up to the agent"):
    check(f"the static text says: {phrase[:60]!r}", phrase in page_text)
check("no copyright line", not re.search(r"(?i)copyright|©|&copy;", html_text))
loads = set(page.loads)
unused = sorted(SITE_FILES - loads - {"index.html", "img/preview.png"})
check("every listed file is used on the page", not unused, str(unused))
check("each <figure> has one caption", html_text.count("<figure") == html_text.count("<figcaption>") >= len(SHOTS))

print("=" * 78)
print("D. no install carries the site")
print("=" * 78)
carriers = [str(p.relative_to(REPO)) for d in ("backend", "frontend", "deploy") for p in (REPO / d).rglob("*")
            if p.is_file() and p != Path(__file__).resolve()
            and p.name != "baseload_data.py"  # the handbook: it quotes the release notes
            and p.suffix in {".py", ".js", ".html", ".yml", ".yaml", ""}
            and re.search(r"ATLAS_LANDING|landing-v2|COPY\s+site\b", p.read_text(encoding="utf-8", errors="replace"))]
check("no code, image or setting of an install names the site", not carriers, str(carriers[:5]))

print("=" * 78)
if failures:
    print(f"{len(failures)} FAILED:")
    for f in failures:
        print(f"  - {f}")
    sys.exit(1)
print("ALL PASSED")
