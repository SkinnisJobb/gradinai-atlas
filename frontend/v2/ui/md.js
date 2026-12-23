// @ts-check
// ui/md.js — prose renders as markdown, and ```mermaid fences as diagrams, as
// they do everywhere in the legacy board (`renderMarkdown` in panel.js).
//
// marked is the vendored global from `/assets/marked.min.js`, loaded by
// index.html. mermaid is 3 MB, so it is loaded on first use, never on boot.
//
// Prose is markdown ONLY. `toHtml` takes raw HTML out of the grammar instead of
// escaping it afterwards: marked's own `tag` rule stops escaping the text that
// follows a raw <code>, <kbd>, <pre> or <script>, so overriding the `html`
// renderer alone does not cover it. With no tag rule, "<" is text everywhere.
// It returns a string and touches no DOM, so `md.test.js` can test it.

import { el } from "./dom.js";

/** The raw tags prose may still use: inline, and only without attributes. */
const PLAIN_TAG = /^<(\/?)(br|sub|sup|kbd)\s*\/?>/i;
const COMMENT = /^<!--[\s\S]*?-->/;

/**
 * May this address be a link, or an image's source? Relative addresses and the
 * listed schemes. marked leaves character references in an address for the
 * browser to decode, so one before the first "/" or "?" could spell a scheme:
 * that is refused, as is every scheme not listed.
 * @param {string} href @param {boolean} [image]
 */
export function allowedAddress(href, image = false) {
  const s = String(href).replace(/[\u0000-\u0020]+/g, "");
  if ((image ? /^(https?:|data:image\/)/i : /^(https?:|mailto:)/i).test(s)) return true;
  return !/[:&]/.test(s.split(/[/?]/, 1)[0].replace(/(^|[^&])#.*/, "$1"));
}

/** @type {{ lib: any, parser: any }|null} */
let configured = null;

/** Markdown to HTML holding only what marked itself writes. @param {any} lib the vendored marked @param {string} text */
export function toHtml(lib, text) {
  if (!configured || configured.lib !== lib) {
    // Its own instance: the global one is left as it was.
    const parser = new lib.Marked({
      gfm: true,
      breaks: false,
      // `undefined` is "no match here", so the text goes on to the next rule.
      // (`false` would run marked's own rule.)
      tokenizer: {
        html(/** @type {string} */ src) {
          const m = COMMENT.exec(src);
          return m ? { type: "space", raw: m[0] } : undefined;
        },
        tag(/** @type {string} */ src) {
          const c = COMMENT.exec(src);
          if (c) return { type: "html", raw: c[0], text: "", block: false };
          const m = PLAIN_TAG.exec(src);
          return m ? { type: "html", raw: m[0], text: `<${m[1]}${m[2].toLowerCase()}>`, block: false } : undefined;
        },
      },
      // `false` is "render it as usual"; a refused address leaves its text.
      renderer: {
        link: (/** @type {string} */ href, /** @type {any} */ _title, /** @type {string} */ inner) => allowedAddress(href) ? false : inner,
        image: (/** @type {string} */ href, /** @type {any} */ _title, /** @type {string} */ alt) => allowedAddress(href, true) ? false : alt,
      },
    });
    configured = { lib, parser };
  }
  return configured.parser.parse(text);
}

/** @param {string|null|undefined} text */
export function md(text) {
  const box = el("div", "md");
  if (!text) return box;
  const marked = /** @type {any} */ (window).marked;
  try {
    if (!marked) throw new Error("marked missing");
    box.innerHTML = toHtml(marked, text);
  } catch {
    box.textContent = text;
    return box;
  }
  for (const code of box.querySelectorAll("pre > code.language-mermaid")) {
    const pre = el("pre", "mermaid");
    pre.textContent = code.textContent;
    /** @type {HTMLElement} */ (code.parentNode).replaceWith(pre);
  }
  for (const a of box.querySelectorAll("a[href]")) { a.setAttribute("target", "_blank"); a.setAttribute("rel", "noopener"); }
  return box;
}

/** @type {Promise<any>|null} */
let loading = null;
function loadMermaid() {
  const w = /** @type {any} */ (window);
  if (w.mermaid) return Promise.resolve(w.mermaid);
  if (!loading) {
    loading = new Promise((resolve, reject) => {
      const s = document.createElement("script");
      s.src = "/assets/mermaid.min.js";
      s.onload = () => {
        const root = document.documentElement, theme = root.getAttribute("data-theme");
        const dark = theme === "dark" || (!theme && window.matchMedia("(prefers-color-scheme: dark)").matches);
        w.mermaid.initialize({ startOnLoad: false, theme: dark ? "dark" : "neutral", securityLevel: "strict" });
        resolve(w.mermaid);
      };
      s.onerror = () => reject(new Error("mermaid did not load"));
      document.head.append(s);
    });
  }
  return loading;
}

/** Draw any diagrams inside `scope` that are not drawn yet. @param {ParentNode} scope */
export function runDiagrams(scope) {
  const nodes = [...scope.querySelectorAll("pre.mermaid:not([data-processed])")];
  if (!nodes.length) return;
  loadMermaid().then((m) => m.run({ nodes })).catch(() => {
    for (const n of nodes) n.classList.add("mermaid-failed");
  });
}
