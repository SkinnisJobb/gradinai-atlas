import { test } from "node:test";
import assert from "node:assert/strict";
import { parse, format, bindUrl } from "./router.js";
import { createStore, INITIAL } from "./store.js";

test("parse reads node, focus and a bounded steps", () => {
  assert.deepEqual(parse("?node=atlas-map&focus=atlas&steps=3"), { node: "atlas-map", focus: "atlas", steps: 3, open: null });
  assert.equal(parse("?steps=0").steps, null);
  assert.equal(parse("?steps=9").steps, 9);
  assert.equal(parse("?steps=65").steps, null);
  assert.equal(parse("?steps=2.5").steps, 2, "parseInt, as the slider only ever writes integers");
  assert.deepEqual(parse(""), { node: null, focus: null, steps: null, open: null });
});

test("a legacy deep link opens the same node", () => {
  assert.equal(parse("?tab=world&node=TASK-1287").node, "TASK-1287");
});

test("format keeps every parameter it does not own", () => {
  assert.equal(format("?tab=world&node=a", { node: "b", focus: null, steps: null }), "?tab=world&node=b");
  assert.equal(format("?node=a", { node: null }), "");
  assert.equal(format("", { node: "x", focus: "y", steps: 2 }), "?node=x&focus=y&steps=2");
});

test("bindUrl seeds the store from the URL and writes it back with replaceState", () => {
  const calls = [];
  const win = {
    location: { search: "?tab=world&node=n1&steps=4", pathname: "/board/v2", hash: "" },
    history: { replaceState: (_s, _t, url) => { calls.push(url); win.location.search = url.slice(url.indexOf("?")); } },
  };
  const store = createStore({ ...INITIAL });
  bindUrl(store, /** @type {any} */ (win));
  assert.equal(store.get().selected, "n1");
  assert.equal(store.get().steps, 4);
  store.set({ focus: "atlas" });
  assert.deepEqual(calls, ["/board/v2?tab=world&node=n1&steps=4&focus=atlas"]);
  store.set({ hover: "x" });
  assert.equal(calls.length, 1, "hover is not part of the URL");
});

test("`open` counts below the roots, `steps` below a focus, and an old link's steps never open the roots", () => {
  assert.equal(parse("?open=2").open, 2);
  assert.equal(parse("?open=0").open, null);
  assert.equal(format("?open=2", { open: 0, steps: 2 }), "?steps=2");
  const boot = (search) => {
    const win = { location: { search, pathname: "/board", hash: "" }, history: { replaceState: (_s, _t, url) => { win.location.search = url.slice(6); } } };
    const store = createStore({ ...INITIAL });
    bindUrl(store, /** @type {any} */ (win));
    return { store, win };
  };
  const old = boot("?steps=3").store.get();
  assert.deepEqual([old.rootSteps, old.steps], [0, 3]);
  const { store, win } = boot("?open=1&steps=3");
  assert.deepEqual([store.get().rootSteps, store.get().steps], [1, 3]);
  store.set({ focus: "atlas" });
  assert.equal(win.location.search, "?steps=3&focus=atlas", "it means nothing below a focus");
  store.set({ focus: null, rootSteps: 0 });
  assert.equal(win.location.search, "?steps=3");
});
