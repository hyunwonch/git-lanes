// Smoke test for the viewer without a browser: run the page script against a tiny DOM stand-in.
// Usage: node viewer_smoke.js <index.html>   Prints one JSON object with what it saw.
"use strict";
const fs = require("fs");
const vm = require("vm");

class TextNode {
  constructor(text) { this.text = String(text); this.parentNode = null; }
  get textContent() { return this.text; }
}

class El {
  constructor(tag) {
    this.tagName = tag.toUpperCase(); this.children = []; this.attrs = Object.create(null);
    this.listeners = Object.create(null); this.parentNode = null; this.hidden = false;
    const props = Object.create(null);
    this.style = { setProperty: (k, v) => { props[k] = v; }, getPropertyValue: (k) => props[k] || "" };
  }
  appendChild(c) { c.parentNode = this; this.children.push(c); return c; }
  removeChild(c) { this.children = this.children.filter((x) => x !== c); c.parentNode = null; return c; }
  get firstChild() { return this.children[0] || null; }
  get previousSibling() { const s = this.parentNode ? this.parentNode.children : []; return s[s.indexOf(this) - 1] || null; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  removeAttribute(k) { delete this.attrs[k]; }
  set className(v) { this.attrs.class = v; }
  get className() { return this.attrs.class || ""; }
  set textContent(v) { this.children = [new TextNode(v)]; }
  get textContent() { return this.children.map((c) => c.textContent).join(""); }
  addEventListener(t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); }
  fire(t, ev) { (this.listeners[t] || []).forEach((f) => f(Object.assign({ target: this, preventDefault() {}, altKey: false }, ev || {}))); }
  closest() { return null; }
  focus() {}
  all() { const out = []; const walk = (n) => n.children.forEach((c) => { if (c instanceof El) { out.push(c); walk(c); } }); walk(this); return out; }
  querySelectorAll(sel) { return this.all().filter((n) => matches(n, sel.trim().split(/\s+/).pop())); }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
}

function matches(n, simple) {
  const m = /^([a-z]*)((?:\.[\w-]+)*)(?:\[([\w-]+)="([^"]*)"\])?$/i.exec(simple);
  if (!m) return false;
  if (m[1] && n.tagName !== m[1].toUpperCase()) return false;
  const classes = n.className.split(/\s+/);
  if (m[2] && !m[2].split(".").filter(Boolean).every((c) => classes.includes(c))) return false;
  if (m[3] && n.getAttribute(m[3]) !== m[4]) return false;
  return true;
}

const html = fs.readFileSync(process.argv[2], "utf8");
const dataMatch = /<script id="git-lanes-data" type="application\/json">([\s\S]*?)<\/script>/.exec(html);
const code = /<script>\r?\n([\s\S]*?)<\/script>/.exec(html)[1];

const root = new El("html");
const body = root.appendChild(new El("body"));
const byId = Object.create(null);
const ids = ["title", "desc", "meta-line", "stats", "theme-btn", "lane-filter", "lanes-all", "lanes-none", "notices",
  "view-timeline", "view-lanes", "view-tags", "foot", "q", "f-tagged", "f-local", "f-merges", "f-local-wrap", "git-lanes-data"];
ids.forEach((id) => { const e = body.appendChild(new El(id === "q" ? "input" : "div")); e.setAttribute("id", id); byId[id] = e; });
byId["git-lanes-data"].textContent = dataMatch[1];
const tabs = body.appendChild(new El("nav")); tabs.className = "tabs";
["timeline", "lanes", "tags"].forEach((v) => { const a = tabs.appendChild(new El("a")); a.setAttribute("data-view", v); });

const errors = [];
const winListeners = Object.create(null);
const location = { hash: "" };
const document = {
  documentElement: root, title: "",
  createElement: (t) => new El(t), createElementNS: (_, t) => new El(t), createTextNode: (t) => new TextNode(t),
  getElementById: (id) => byId[id] || null,
  querySelectorAll: (s) => root.querySelectorAll(s), querySelector: (s) => root.querySelector(s),
  createRange: () => ({ selectNodeContents() {} }),
};
const window = {
  addEventListener: (t, f) => { (winListeners[t] = winListeners[t] || []).push(f); },
  getSelection: () => ({ removeAllRanges() {}, addRange() {} }),
};
const ctx = vm.createContext({
  window, document, location, navigator: {}, console, setTimeout: (f) => f(), clearTimeout() {}, Node: El,
  localStorage: { getItem: () => null, setItem() {} }, fetch: () => Promise.reject(new Error("no fetch")),
});
try { vm.runInContext(code, ctx); } catch (e) { errors.push("boot: " + e.message); }

function go(view) { location.hash = "#" + view; (winListeners.hashchange || []).forEach((f) => f()); }
const result = { errors };
try {
  result.title = byId.title.textContent;
  result.pressed = byId["lane-filter"].children.map((b) => [b.children[1].textContent, b.getAttribute("aria-pressed")]);
  const tl = byId["view-timeline"];
  result.rows = tl.querySelectorAll(".tl-row").length;
  result.nodes = tl.querySelectorAll(".node").length;
  result.labels = tl.querySelectorAll(".rail-label").map((n) => n.textContent);
  // open the first row, then search
  const first = tl.querySelector(".tl-row"); if (first) first.fire("click");
  result.detail = byId["view-timeline"].querySelectorAll(".detail").length;
  byId.q.value = process.argv[3] || ""; byId.q.fire("input");
  result.rowsAfterSearch = byId["view-timeline"].querySelectorAll(".tl-row").length;
  go("lanes"); result.cards = byId["view-lanes"].querySelectorAll(".card").length;
  byId.q.value = ""; byId.q.fire("input");
  result.cardsAll = byId["view-lanes"].querySelectorAll(".card").length;
  go("tags"); result.tagRows = byId["view-tags"].querySelectorAll("tr").length - 1;
  result.tagText = byId["view-tags"].textContent;
  byId["lanes-none"].fire("click"); byId["lanes-all"].fire("click");
  result.pressedAfterAll = byId["lane-filter"].children.map((b) => b.getAttribute("aria-pressed"));
} catch (e) { errors.push("run: " + e.stack); }
process.stdout.write(JSON.stringify(result));
