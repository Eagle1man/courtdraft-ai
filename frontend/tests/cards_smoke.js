/**
 * DOM-stub smoke test for frontend/cards.js (+ autobuild button in pipeline.js)
 *
 * ??????: node frontend/tests/cards_smoke.js
 */
const fs = require("fs");
const path = require("path");
const vm = require("vm");
const assert = require("assert");

const CARDS_JS = fs.readFileSync(path.join(__dirname, "..", "cards.js"), "utf-8");
const PIPELINE_JS = fs.readFileSync(path.join(__dirname, "..", "pipeline.js"), "utf-8");

function makeClassList(el) {
  const set = new Set();
  return {
    add(...names) { names.forEach((n) => set.add(n)); },
    remove(...names) { names.forEach((n) => set.delete(n)); },
    toggle(name, force) {
      const on = force === undefined ? !set.has(name) : Boolean(force);
      if (on) set.add(name); else set.delete(name);
      return on;
    },
    contains(name) { return set.has(name); },
    toString() { return Array.from(set).join(" "); },
    _set: set,
  };
}

function makeEl(tag, id) {
  const el = {
    tagName: String(tag || "div").toUpperCase(),
    id: id || "",
    children: [],
    dataset: {},
    style: { setProperty() {}, removeProperty() {} },
    hidden: false,
    disabled: false,
    _textContent: "",
    value: "",
    type: "",
    title: "",
    href: "",
    _attrs: {},
    _listeners: {},
    scrollTop: 0,
    offsetHeight: 100,
    offsetWidth: 300,
    offsetLeft: 0,
    offsetTop: 0,
    parentNode: null,
    firstChild: null,
    nodeType: 1,
    ownerDocument: null,
    append(...nodes) {
      for (const n of nodes) {
        if (n == null) continue;
        if (typeof n === "string") {
          const t = makeEl("#text");
          t.nodeType = 3;
          t.textContent = n;
          t.parentNode = this;
          this.children.push(t);
          continue;
        }
        n.parentNode = this;
        this.children.push(n);
      }
      this.firstChild = this.children[0] || null;
    },
    appendChild(n) { this.append(n); return n; },
    remove() { if (this.parentNode) this.parentNode.children = this.parentNode.children.filter((c) => c !== this); },
    setAttribute(k, v) { this._attrs[k] = String(v); if (k === "id") this.id = String(v); if (k === "class") { this.className = String(v); this.classList._set.clear(); String(v).split(/\s+/).filter(Boolean).forEach((x) => this.classList._set.add(x)); } },
    getAttribute(k) { return Object.prototype.hasOwnProperty.call(this._attrs, k) ? this._attrs[k] : null; },
    hasAttribute(k) { return Object.prototype.hasOwnProperty.call(this._attrs, k); },
    removeAttribute(k) { delete this._attrs[k]; },
    addEventListener(type, fn) { (this._listeners[type] = this._listeners[type] || []).push(fn); },
    removeEventListener(type, fn) { this._listeners[type] = (this._listeners[type] || []).filter((f) => f !== fn); },
    dispatchEvent(ev) { const t = ev.type || ev; (this._listeners[t] || []).slice().forEach((fn) => fn(ev)); return true; },
    click() { (this._listeners.click || []).slice().forEach((fn) => fn({ type: "click", preventDefault() {}, stopPropagation() {}, target: this, currentTarget: this })); },
    focus() { this._focused = true; if (this.ownerDocument) this.ownerDocument.activeElement = this; },
    querySelector(sel) { return query(this, sel, true); },
    querySelectorAll(sel) { return query(this, sel, false); },
    closest(sel) { let cur = this; while (cur) { if (matches(cur, sel)) return cur; cur = cur.parentNode; } return null; },
    getBoundingClientRect() { return { left: 0, top: 0, width: 800, height: 500, right: 800, bottom: 500 }; },
    setPointerCapture() {},
    releasePointerCapture() {},
    scrollIntoView() {},
    cloneNode(deep) {
      const copy = makeEl(this.tagName.toLowerCase(), this.id);
      copy.nodeType = this.nodeType;
      copy.value = this.value;
      copy.type = this.type;
      copy.title = this.title;
      copy.href = this.href;
      copy.hidden = this.hidden;
      copy.disabled = this.disabled;
      copy.className = this.className;
      copy.textContent = this._textContent;
      copy._attrs = { ...this._attrs };
      copy.dataset = { ...this.dataset };
      if (deep) {
        for (const c of this.children) {
          if (c && typeof c.cloneNode === "function") copy.append(c.cloneNode(true));
          else if (c && c.nodeType === 3) { const t = makeEl("#text"); t.nodeType = 3; t.textContent = c.textContent; copy.append(t); }
        }
      }
      return copy;
    },
  };
  el.classList = makeClassList(el);
  Object.defineProperty(el, "className", {
    get() { return el.classList.toString(); },
    set(v) { el.classList._set.clear(); String(v || "").split(/\s+/).filter(Boolean).forEach((x) => el.classList._set.add(x)); },
    configurable: true,
  });
  Object.defineProperty(el, "textContent", {
    get() { return el._textContent; },
    set(v) { el._textContent = String(v ?? ""); el.children = []; el.firstChild = null; },
    configurable: true,
  });
  return el;
}

function matches(el, sel) {
  if (!el || !el.tagName) return false;
  const sels = String(sel).split(",").map((s) => s.trim()).filter(Boolean);
  return sels.some((s) => matchOne(el, s));
}
function matchOne(el, s) {
  if (s.startsWith("#")) return el.id === s.slice(1);
  let rest = s;
  let tag = null;
  const mTag = rest.match(/^([a-zA-Z0-9_-]+)/);
  if (mTag) { tag = mTag[1].toUpperCase(); rest = rest.slice(mTag[0].length); }
  if (tag && el.tagName !== tag) return false;
  while (rest.length) {
    if (rest.startsWith(".")) {
      const m = rest.match(/^\.([a-zA-Z0-9_-]+)/);
      if (!m) return false;
      if (!el.classList.contains(m[1])) return false;
      rest = rest.slice(m[0].length);
    } else if (rest.startsWith("[")) {
      const m = rest.match(/^\[([a-zA-Z0-9_-]+)(?:="([^"]*)")?\]/);
      if (!m) return false;
      let val = el.getAttribute(m[1]);
      if (val === null && m[1].startsWith("data-") && el.dataset) {
        const key = m[1].slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase());
        if (Object.prototype.hasOwnProperty.call(el.dataset, key)) val = String(el.dataset[key]);
      }
      if (m[2] === undefined) { if (val === null) return false; }
      else if (val !== m[2]) return false;
      rest = rest.slice(m[0].length);
    } else {
      return false;
    }
  }
  return tag !== null || s.startsWith(".") || s.startsWith("[");
}
function walk(node, fn) { fn(node); for (const c of (node.children || [])) walk(c, fn); }
function query(root, sel, first) {
  const out = [];
  walk(root, (node) => { if (node !== root && matches(node, sel)) out.push(node); });
  return first ? (out[0] || null) : out;
}
function textOf(node) {
  if (!node) return "";
  if (node.nodeType === 3) return node.textContent || "";
  let out = "";
  if (node._textContent && (!node.children || node.children.length === 0)) out += node._textContent + " ";
  for (const c of (node.children || [])) out += textOf(c) + " ";
  return out.replace(/\s+/g, " ").trim();
}
function hasRawHtml(node, needle) {
  let found = false;
  walk(node, (n) => {
    if (found) return;
    if (typeof n.innerHTML === "string" && n.innerHTML.includes(needle)) found = true;
    // our stub never parses HTML, but also ensure textContent is used (no element named script/img from quote)
    if (n.tagName === "IMG" || n.tagName === "SCRIPT") found = true;
  });
  return found;
}

function makeDocumentBase() {
  const doc = makeEl("document");
  doc.nodeType = 9;
  const body = makeEl("body"); body.id = "body";
  const html = makeEl("html");
  html.append(body); doc.append(html);
  doc.body = body; doc.documentElement = html; doc.activeElement = body;
  const ids = {};
  function byId(id) {
    if (ids[id]) return ids[id];
    const e = makeEl("div", id);
    e.ownerDocument = doc;
    ids[id] = e;
    body.append(e);
    return e;
  }
  doc.getElementById = (id) => ids[id] || byId(id);
  doc.querySelector = (sel) => query(doc, sel, true);
  doc.querySelectorAll = (sel) => query(doc, sel, false);
  doc.createElement = (tag) => { const e = makeEl(tag); e.ownerDocument = doc; return e; };
  doc.createElementNS = (_ns, tag) => { const e = makeEl(tag); e.ownerDocument = doc; e.setAttribute = (k, v) => { e._attrs[k] = String(v); }; e.getAttribute = (k) => e._attrs[k] || null; e.append = function(...nodes){ for(const n of nodes){ if(!n) continue; n.parentNode=this; this.children.push(n);} this.firstChild=this.children[0]||null; }; return e; };
  doc.addEventListener = body.addEventListener.bind(body);
  doc.removeEventListener = body.removeEventListener.bind(body);
  doc.createTextNode = (text) => { const t = makeEl("#text"); t.nodeType = 3; t.textContent = String(text ?? ""); return t; };
  return { doc, ids, body, byId };
}

function makeWindow(doc, fetchImpl, href) {
  const loc = new URL(href || "http://localhost/cards.html");
  const win = {
    document: doc,
    location: { href: loc.href, pathname: loc.pathname, search: loc.search, origin: loc.origin },
    history: { replaceState(_s, _t, url) { const u = new URL(url, loc.origin); win.location.pathname = u.pathname; win.location.search = u.search; win.location.href = u.toString(); } },
    sessionStorage: { _m: {}, getItem(k) { return Object.prototype.hasOwnProperty.call(this._m, k) ? this._m[k] : null; }, setItem(k, v) { this._m[k] = String(v); }, removeItem(k) { delete this._m[k]; } },
    localStorage: { _m: {}, getItem(k) { return Object.prototype.hasOwnProperty.call(this._m, k) ? this._m[k] : null; }, setItem(k, v) { this._m[k] = String(v); }, removeItem(k) { delete this._m[k]; } },
    setTimeout(fn) { fn(); return 1; },
    clearTimeout() {},
    requestAnimationFrame(fn) { fn(); return 1; },
    cancelAnimationFrame() {},
    addEventListener() {},
    removeEventListener() {},
    getComputedStyle() { return { overflowY: "visible" }; },
    prompt() { return null; },
    confirm() { return true; },
    CSS: { escape: (s) => String(s).replace(/[^a-zA-Z0-9_\-]/g, (m) => "\\" + m) },
    innerWidth: 1200,
    innerHeight: 800,
  };
  win.fetch = fetchImpl;
  return win;
}

async function runCards({ href, fetchImpl }) {
  const { doc, ids, byId, body } = makeDocumentBase();
  // precreate required elements
  byId("board"); byId("board-summary"); byId("board-alert");
  byId("health-dot"); byId("health"); byId("conn");
  byId("f-case"); byId("f-type"); byId("f-domain"); byId("f-search"); byId("case-options");
  byId("btn-refresh"); byId("btn-reset"); byId("btn-create"); byId("btn-token");
  byId("drawer"); byId("drawer-close"); byId("drawer-title"); byId("drawer-id"); byId("drawer-body"); byId("drawer-alert");
  byId("create-modal"); byId("create-close"); byId("create-cancel"); byId("create-form"); byId("create-alert");
  byId("create-submit");
  byId("c-case"); byId("c-type"); byId("c-domain"); byId("c-priority"); byId("c-title"); byId("c-data"); byId("c-refs");
  byId("toast");
  // drawer-card for setDrawerBusy
  const drawerCard = makeEl("div"); drawerCard.className = "drawer-card"; drawerCard.ownerDocument = doc; body.append(drawerCard);
  const win = makeWindow(doc, fetchImpl, href || "http://localhost/cards.html?case_id=case-1");
  const sandbox = {
    window: win, document: doc, fetch: fetchImpl, console,
    setTimeout: win.setTimeout, clearTimeout: win.clearTimeout,
    requestAnimationFrame: win.requestAnimationFrame, cancelAnimationFrame: win.cancelAnimationFrame,
    URL, URLSearchParams, CSS: win.CSS, Event: function Event(type) { this.type = type; },
    localStorage: win.localStorage, sessionStorage: win.sessionStorage,
  };
  sandbox.self = win; sandbox.globalThis = sandbox;
  vm.runInNewContext(CARDS_JS, sandbox, { filename: "cards.js" });
  await new Promise((r) => setTimeout(r, 0));
  await new Promise((r) => setTimeout(r, 0));
  return { doc, ids, win };
}

async function runPipeline({ href, fetchImpl }) {
  const { doc, ids, byId, body } = makeDocumentBase();
  // required by pipeline
  const canvas = byId("canvas");
  const world = byId("world");
  const stages = byId("stages");
  const wires = byId("wires");
  const nodeWires = byId("node-wires");
  const svgAppend = function (...nodes) { for (const n of nodes) { if (!n) continue; n.parentNode = this; this.children.push(n); } this.firstChild = this.children[0] || null; };
  wires.append = svgAppend; nodeWires.append = svgAppend;
  wires.setAttribute = (...a) => { (wires._attrs = wires._attrs || {})[a[0]] = a[1]; };
  wires.getAttribute = (k) => (wires._attrs || {})[k] || null;
  nodeWires.setAttribute = (...a) => { (nodeWires._attrs = nodeWires._attrs || {})[a[0]] = a[1]; };
  nodeWires.getAttribute = (k) => (nodeWires._attrs || {})[k] || null;
  byId("map-summary"); byId("map-alert"); byId("toast"); byId("health-dot"); byId("health");
  byId("case-options"); const caseForm = byId("case-form"); byId("f-case");
  byId("panel"); byId("panel-eyebrow"); byId("panel-title"); byId("panel-sub"); byId("panel-body"); byId("panel-close");
  byId("btn-token"); byId("zoom-in"); byId("zoom-out"); byId("zoom-fit"); byId("zoom-pct");
  byId("ladder"); byId("ladder-list"); byId("ladder-live"); byId("stage-reset"); byId("position-note"); byId("position-note-text");
  // autobuild
  const btn = byId("btn-autobuild"); btn.hidden = true;
  byId("autobuild-status");
  const win = makeWindow(doc, fetchImpl, href || "http://localhost/pipeline.html");
  win.location.pathname = new URL(href || "http://localhost/pipeline.html").pathname;
  const sandbox = {
    window: win, document: doc, fetch: fetchImpl, console,
    setTimeout: win.setTimeout, clearTimeout: win.clearTimeout,
    requestAnimationFrame: win.requestAnimationFrame, cancelAnimationFrame: win.cancelAnimationFrame,
    URL, URLSearchParams, CSS: win.CSS, Event: function Event(type) { this.type = type; },
    localStorage: win.localStorage, sessionStorage: win.sessionStorage,
  };
  sandbox.self = win; sandbox.globalThis = sandbox;
  vm.runInNewContext(PIPELINE_JS, sandbox, { filename: "pipeline.js" });
  await new Promise((r) => setTimeout(r, 0));
  await new Promise((r) => setTimeout(r, 0));
  return { doc, ids, win };
}


(async () => {
  const results = [];

  // 1) cards.js: fact/position render, source shown, missing source shown, XSS safe, unknown type ok
  {
    const cards = [
      {
        id: "c-fact",
        case_id: "case-1",
        type: "fact",
        domain: "civil",
        title: "???? ?? ????",
        priority: "normal",
        status: "draft",
        version: 1,
        created: "2026-01-01T00:00:00Z",
        updated: "2026-01-01T00:00:00Z",
        data: { text: "????? ?????" },
        source_refs: [{ document: "isk.pdf", page: 2, quote: "?????? ?? ?????????" }],
        needs_check: [],
        links: [],
        history: [],
      },
      {
        id: "c-pos",
        case_id: "case-1",
        type: "position",
        domain: "civil",
        title: "??????? ???????",
        priority: "normal",
        status: "draft",
        version: 1,
        created: "2026-01-01T00:00:00Z",
        updated: "2026-01-01T00:00:00Z",
        data: { text: "???????" },
        source_refs: [],
        needs_check: [],
        links: [],
        history: [],
      },
      {
        id: "c-xss",
        case_id: "case-1",
        type: "fact",
        domain: "civil",
        title: "XSS",
        priority: "normal",
        status: "draft",
        version: 1,
        created: "2026-01-01T00:00:00Z",
        updated: "2026-01-01T00:00:00Z",
        data: {},
        source_refs: [{ document: "doc.pdf", page: 1, quote: "<img src=x onerror=alert(1)><script>alert(1)</script>" }],
        needs_check: [],
        links: [],
        history: [],
      },
      {
        id: "c-unk",
        case_id: "case-1",
        type: "mystery_type",
        domain: "civil",
        title: "??????????? ???",
        priority: "normal",
        status: "draft",
        version: 1,
        created: "2026-01-01T00:00:00Z",
        updated: "2026-01-01T00:00:00Z",
        data: {},
        source_refs: [],
        needs_check: [],
        links: [],
        history: [],
      },
    ];

    const fetchImpl = async (url) => {
      const u = String(url);
      if (u.includes("/api/health")) return { ok: true, status: 200, text: async () => JSON.stringify({ status: "OK" }), json: async () => ({ status: "OK" }) };
      if (u.includes("/api/cards?") || (u.endsWith("/api/cards") && !u.includes("/api/cards/"))) return { ok: true, status: 200, text: async () => JSON.stringify(cards) };
      const m = u.match(/\/api\/cards\/([^/?]+)$/);
      if (m) {
        const card = cards.find((c) => c.id === m[1]);
        if (card) return { ok: true, status: 200, text: async () => JSON.stringify(card) };
      }
      if (u.includes("/graph")) return { ok: true, status: 200, text: async () => JSON.stringify({ center: "c-fact", nodes: [], edges: [] }) };
      return { ok: false, status: 404, text: async () => JSON.stringify({ detail: "not found" }) };
    };

    const { ids, doc } = await runCards({ href: "http://localhost/cards.html?case_id=case-1", fetchImpl });
    const boardText = textOf(ids["board"]);
    assert(boardText.includes("????"), "??? fact ?????? ????????????");
    assert(boardText.includes("???????"), "??? position ?????? ????????????");
    assert(boardText.includes("mystery_type") || boardText.includes("??????????? ???"), "??????????? ??? ?? ?????? ?????? ??????");
    // missing source mark visible on card
    assert(boardText.includes("???????? ?? ??????"), "?? ???????? ??? ????????? ?????? ???? ???????");

    // open fact card and check source rendering
    const factNode = ids["board"].querySelector('[data-id="c-fact"]');
    assert(factNode, "???????? fact ?????? ???? ? DOM");
    factNode.click();
    await new Promise((r) => setTimeout(r, 0));
    const drawerText = textOf(ids["drawer-body"]);
    assert(drawerText.includes("isk.pdf"), "? drawer ?????? ???? ???????? ?????????");
    assert(drawerText.includes("???. 2") || drawerText.includes("2"), "? drawer ?????? ???? ????????");
    assert(drawerText.includes("?????? ?? ?????????"), "? drawer ?????? ???? ??????");

    // open position card (no source)
    const posNode = ids["board"].querySelector('[data-id="c-pos"]');
    assert(posNode, "???????? position ?????? ???? ? DOM");
    posNode.click();
    await new Promise((r) => setTimeout(r, 0));
    const drawerText2 = textOf(ids["drawer-body"]);
    assert(drawerText2.includes("???????? ?? ??????"), "??? ???????? ??? ????????? ?????? ???? ??????? ???????");

    // open xss card
    const xssNode = ids["board"].querySelector('[data-id="c-xss"]');
    assert(xssNode, "???????? xss ?????? ???? ? DOM");
    xssNode.click();
    await new Promise((r) => setTimeout(r, 0));
    const drawerText3 = textOf(ids["drawer-body"]);
    assert(drawerText3.includes("<img src=x onerror=alert(1)>"), "?????? ? XSS ?????? ???????????? ??? ?????");
    assert(!hasRawHtml(ids["drawer-body"], "<img"), "XSS ?? ?????? ???????? ? innerHTML ??? ???");
    assert(ids["drawer-body"].querySelectorAll("img").length === 0, "? drawer ?? ?????? ????????? img ?? ??????");
    assert(ids["drawer-body"].querySelectorAll("script").length === 0, "? drawer ?? ?????? ????????? script ?? ??????");

    results.push("PASS cards.js: fact/position, ????????/??? ?????????, XSS ?????????, ??????????? ???");
  }

  // 2) pipeline: ?????? ?????????? ?????? ??? ????
  {
    const fetchImpl = async (url) => {
      const u = String(url);
      if (u.includes("/api/health")) return { ok: true, status: 200, text: async () => JSON.stringify({ status: "OK" }), json: async () => ({ status: "OK" }) };
      if (u.includes("/api/cases")) return { ok: true, status: 200, text: async () => JSON.stringify({ items: [] }) };
      if (u.includes("/api/cards")) return { ok: true, status: 200, text: async () => JSON.stringify([]) };
      return { ok: false, status: 404, text: async () => JSON.stringify({ detail: "not found" }) };
    };
    const { ids } = await runPipeline({ href: "http://localhost/pipeline.html", fetchImpl });
    const btn = ids["btn-autobuild"];
    assert(btn.hidden === true, "?????? ?????????? ?????? ???? ?????? ??? ????");
    results.push("PASS pipeline: ?????? ?????????? ?????? ??? ????");
  }

  // 3) pipeline: ?????????? success (??????? N), ?????? ???????????
  {
    let cardsCalls = 0;
    let autobuildCalls = 0;
    const cards = [
      { id: "d1", case_id: "case-1", type: "document", title: "???", status: "draft", version: 1, created: "2026-01-01", updated: "2026-01-01", data: {}, source_refs: [], links: [], needs_check: [], priority: "normal" },
      { id: "n1", case_id: "case-1", type: "norm", title: "?????", status: "draft", version: 1, created: "2026-01-01", updated: "2026-01-01", data: {}, source_refs: [], links: [], needs_check: [], priority: "normal" },
    ];
    const fetchImpl = async (url, opts) => {
      const u = String(url);
      if (u.includes("/api/health")) return { ok: true, status: 200, text: async () => JSON.stringify({ status: "OK" }), json: async () => ({ status: "OK" }) };
      if (u.includes("/api/cases")) return { ok: true, status: 200, text: async () => JSON.stringify({ items: [{ id: "case-1", case_number: "A-1" }] }) };
      if (u.includes("/api/cards/autobuild")) {
        autobuildCalls += 1;
        const body = opts && opts.body ? JSON.parse(opts.body) : {};
        assert(body.case_id === "case-1", "autobuild ?????? ???????? case_id");
        return { ok: true, status: 200, text: async () => JSON.stringify([{ id: "new1" }, { id: "new2" }]) };
      }
      if (u.includes("/api/cards")) { cardsCalls += 1; return { ok: true, status: 200, text: async () => JSON.stringify(cards) }; }
      return { ok: false, status: 404, text: async () => JSON.stringify({ detail: "not found" }) };
    };
    const { ids } = await runPipeline({ href: "http://localhost/pipeline.html?case=case-1&stage=norms", fetchImpl });
    const btn = ids["btn-autobuild"];
    assert(btn.hidden === false, "?????? ?????????? ?????? ???? ????? ??? ????????? ????");
    // stage filter restored
    const normsBtn = ids["ladder-list"].querySelector('[data-ladder-id="norms"]');
    assert(normsBtn && normsBtn.getAttribute("aria-pressed") === "true", "?????? stage ?????? ???? ???????????? ?? ??????????");
    const beforeCalls = cardsCalls;
    btn.click();
    await new Promise((r) => setTimeout(r, 0));
    await new Promise((r) => setTimeout(r, 0));
    assert(autobuildCalls === 1, "?????? ???? ???? ????? autobuild");
    assert(cardsCalls > beforeCalls, "????? ?????????? ?????? ??????????????? ?????? ????????");
    const statusText = (ids["autobuild-status"].textContent || textOf(ids["autobuild-status"]));
    assert(statusText.includes("??????? ????????: 2"), "?????? ???????????? ?????????? ????????? ????????: " + statusText);
    const normsBtnAfter = ids["ladder-list"].querySelector('[data-ladder-id="norms"]');
    assert(normsBtnAfter && normsBtnAfter.getAttribute("aria-pressed") === "true", "?????? ????? ?????? ??????????? ????? ??????????");
    results.push("PASS pipeline: ?????????? success + ?????? ????????");
  }

  // 4) pipeline: ?????????? ??????? 0
  {
    const fetchImpl = async (url, opts) => {
      const u = String(url);
      if (u.includes("/api/health")) return { ok: true, status: 200, text: async () => JSON.stringify({ status: "OK" }), json: async () => ({ status: "OK" }) };
      if (u.includes("/api/cases")) return { ok: true, status: 200, text: async () => JSON.stringify({ items: [] }) };
      if (u.includes("/api/cards/autobuild")) return { ok: true, status: 200, text: async () => JSON.stringify([]) };
      if (u.includes("/api/cards")) return { ok: true, status: 200, text: async () => JSON.stringify([]) };
      return { ok: false, status: 404, text: async () => JSON.stringify({ detail: "not found" }) };
    };
    const { ids } = await runPipeline({ href: "http://localhost/pipeline.html?case=case-1", fetchImpl });
    ids["btn-autobuild"].click();
    await new Promise((r) => setTimeout(r, 0));
    await new Promise((r) => setTimeout(r, 0));
    const statusText = (ids["autobuild-status"].textContent || textOf(ids["autobuild-status"]));
    assert(statusText.includes("????? ???????? ???"), "??? 0 ?????? ???????????? '????? ???????? ???': " + statusText);
    results.push("PASS pipeline: ?????????? 0 ????????");
  }

  // 5) pipeline: ?????? ??????????
  {
    const fetchImpl = async (url) => {
      const u = String(url);
      if (u.includes("/api/health")) return { ok: true, status: 200, text: async () => JSON.stringify({ status: "OK" }), json: async () => ({ status: "OK" }) };
      if (u.includes("/api/cases")) return { ok: true, status: 200, text: async () => JSON.stringify({ items: [] }) };
      if (u.includes("/api/cards/autobuild")) return { ok: false, status: 500, text: async () => JSON.stringify({ detail: "db down" }) };
      if (u.includes("/api/cards")) return { ok: true, status: 200, text: async () => JSON.stringify([]) };
      return { ok: false, status: 404, text: async () => JSON.stringify({ detail: "not found" }) };
    };
    const { ids } = await runPipeline({ href: "http://localhost/pipeline.html?case=case-1", fetchImpl });
    ids["btn-autobuild"].click();
    await new Promise((r) => setTimeout(r, 0));
    await new Promise((r) => setTimeout(r, 0));
    const statusText = (ids["autobuild-status"].textContent || textOf(ids["autobuild-status"]));
    const alert = ids["map-alert"];
    const alertText = textOf(alert);
    assert(statusText.includes("??????") || alertText.length > 0, "??? ?????? ?????? ???????????? ???????? ?????????");
    assert(alert.hidden === false || statusText.includes("??????"), "?????? ?????? ???? ???????");
    results.push("PASS pipeline: ?????? ?????????? ?????????? ?????????");
  }

  console.log(results.join("\n"));
  console.log(`?????: ${results.length} ????????? OK`);
})().catch((err) => {
  console.error("FAIL:", err && err.stack || err);
  process.exit(1);
});
