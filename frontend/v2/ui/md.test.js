// node --test: prose renders as markdown only (ui/md.js), against the vendored
// marked. Every output is read back with a strict scanner: it may hold only the
// tags and attributes marked itself writes, and no other "<".
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { test } from "node:test";
import { allowedAddress, toHtml } from "./md.js";

const marked = createRequire(import.meta.url)("../../vendor/marked.min.js");
const html = (/** @type {string} */ s) => toHtml(marked, s);

const TAGS = new Set(("p h1 h2 h3 h4 h5 h6 ul ol li blockquote pre code em strong del hr br a img input " +
  "table thead tbody tr th td sub sup kbd").split(" "));
/** @type {Record<string, RegExp>} */
const ATTRS = { "a href": /./, "a title": /./, "img src": /./, "img alt": /./, "img title": /./,
  "code class": /^language-/, "ol start": /^\d+$/, "th align": /^(left|right|center)$/, "td align": /^(left|right|center)$/,
  "input checked": /^$/, "input disabled": /^$/, "input type": /^checkbox$/ };

/** What a browser makes of the character references an address can hold. @param {string} s */
const decode = (s) => s.replace(/&#x([0-9a-f]+);?/gi, (_, n) => String.fromCodePoint(parseInt(n, 16)))
  .replace(/&#(\d+);?/g, (_, n) => String.fromCodePoint(Number(n)))
  .replace(/&(colon|tab|newline|amp|quot);/gi, (_, n) => (/** @type {any} */ ({ colon: ":", tab: "\t", newline: "\n", amp: "&", quot: '"' }))[n.toLowerCase()]);

/** @param {string} source */
function assertMarkdownOnly(source) {
  const out = html(source);
  const rest = out.replace(/<(\/?)([a-z0-9]+)((?: [a-z]+="[^"<>]*")*)>/g, (_, _close, tag, attrs) => {
    assert.ok(TAGS.has(tag), `<${tag}> from ${JSON.stringify(source)}: ${out}`);
    for (const [, name, value] of attrs.matchAll(/ ([a-z]+)="([^"]*)"/g)) {
      const rule = ATTRS[`${tag} ${name}`];
      assert.ok(rule && (value === "" || rule.test(value)), `${tag} ${name}="${value}" from ${JSON.stringify(source)}`);
      if (name === "href" || name === "src") {
        const scheme = new URL(decode(value), "https://atlas.example.com/board").protocol;
        assert.ok(["https:", "http:", "mailto:", "data:"].includes(scheme), `${scheme} from ${JSON.stringify(source)}`);
      }
    }
    return "";
  });
  assert.ok(!rest.includes("<"), `a stray "<" from ${JSON.stringify(source)}: ${out}`);
  return out;
}

const RAW = ['<img src=x onerror="a()">', "<svg onload=a()></svg>", "<img/src=x/onerror=a()>", "<b onclick=a()>b</b>",
  "<div id=x style=\"position:fixed\">\n\ntext\n\n</div>", "<style>p{color:red}</style>", "<script>a()</script>",
  '<iframe srcdoc="x"></iframe>', "<form action=/x><input name=y></form>", "<details><summary>s</summary>t</details>",
  "<?php x ?>", "<!DOCTYPE html>", "<![CDATA[<img src=x>]]>", "<br onclick=a()>", "<kbd title=x>k</kbd>", "<img src=x", "<!-- <img src=x>"];

test("raw HTML is shown as text, wherever markdown can hold it", () => {
  for (const raw of RAW) {
    for (const wrap of [(/** @type {string} */ r) => r, (r) => `text ${r} text`, (r) => `- ${r}`, (r) => `> ${r}`, (r) => `# ${r}`,
      (r) => `*${r}*`, (r) => `~~${r}~~`, (r) => `[${r}](/x)`, (r) => `![${r}](/x)`, (r) => `[a](/x '${r}')`, (r) => `[a](<${r}>)`,
      (r) => `| a |\n|---|\n| ${r} |`, (r) => `[a]\n\n[a]: /x '${r}'`, (r) => `\`\`\`${r}\n${r}\n\`\`\``, (r) => `    ${r}`, (r) => `\`${r}\``,
      (r) => `text\n${r}`, (r) => `<!-- c -->${r}`, (r) => `\\${r}`,
      ...["code", "kbd", "pre", "script"].map((t) => (/** @type {string} */ r) => `a <${t}>${r}</${t}> ${r}`)]) {
      assertMarkdownOnly(wrap(raw));
    }
  }
  assert.equal(html("Use <name> here"), "<p>Use &lt;name&gt; here</p>\n");
});

test("links and images keep only listed schemes", () => {
  const refused = ["javascript:a()", "JaVaScRiPt:a()", "java&#10;script:a()", "javascript&#58;a()", "javascript&#x3a;a()", "javascript&colon;a()",
    "&#106;avascript:a()", "&#1;javascript:a()", "vbscript:a", "data:text/html,x", "file:///x", "blob:x", "javascript\\:a()", "#&#10;javascript:a"];
  for (const u of refused.slice(0, -1)) {
    assert.equal(allowedAddress(u), false, u);
    for (const s of [`[t](${u})`, `[t](<${u}>)`, `![t](${u})`, `[t][r]\n\n[r]: ${u}`, `<${u}>`, `[![t](${u})](${u})`]) {
      assert.doesNotMatch(assertMarkdownOnly(s), /<(a|img) /, s);
    }
  }
  for (const u of refused) assertMarkdownOnly(`[t](${u})`);
  for (const u of ["https://example.com/a?b=c:d&e=f", "http://example.com", "mailto:a@example.com", "docs/x.md", "x.md#a:b", "../x.md#a:b", "/board?node=x&pane=y", "#part:1", "?a=b:c"]) {
    assert.equal(allowedAddress(u), true, u);
    assert.match(assertMarkdownOnly(`[t](${u})`), /<a href="/, u);
  }
  assert.match(html("![d](data:image/png;base64,AAAA)"), /<img src="data:image\/png/);
  assert.match(html("https://example.com and a@example.com"), /<a href="https:\/\/example.com">.*<a href="mailto:/);
  assert.equal(html('[a](/x \'" onclick="b\')'), '<p><a href="/x" title="&quot; onclick=&quot;b">a</a></p>\n');
});

test("plain br, sub, sup and kbd still work, and comments stay hidden", () => {
  assert.equal(html("a<br>b<br/>c H<sub>2</sub>O <kbd>Ctrl</kbd>"), "<p>a<br>b<br>c H<sub>2</sub>O <kbd>Ctrl</kbd></p>\n");
  assert.equal(html("<!-- generated -->\n\n# T"), "<h1>T</h1>\n");
  assert.equal(html("a <!-- c -->b"), "<p>a b</p>\n");
});

test("ordinary markdown renders as marked renders it, and the global marked is untouched", () => {
  const s = "# T\n\nA *b* **c** `d<e>` ~~f~~ 1 < 2 & 3 https://example.com\n\n1. x\n   - [x] y\n\n> q\n\n| a | b |\n|:-:|---|\n| 1 | [l](/m \"t\") |\n\n" +
    "```mermaid\ngraph TD; A[\"x<br/>y\"]-->B\n```\n\n    code <b>\n\n![i](/j.png)\n\n---\n[r]\n\n[r]: https://example.com 'z'\n";
  assert.equal(html(s), marked.parse(s, { gfm: true, breaks: false }));
  assert.equal(marked.parse("<i>x</i>"), "<p><i>x</i></p>\n");
});
