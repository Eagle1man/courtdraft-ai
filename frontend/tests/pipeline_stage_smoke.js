/**
 * DOM-stub smoke test for frontend/pipeline.js
 *
 * Запуск: node frontend/tests/pipeline_stage_smoke.js
 *
 * Проверяет: загрузка с карточками, пустой ответ, ошибка 404,
 * фильтр по этапу, сброс, пустое состояние позиции.
 */
const fs = require("fs");
const path = require("path");
const vm = require("vm");
const assert = require("assert");

const PIPELINE_JS = fs.readFileSync(
  path.join(__dirname, "..", "pipeline.js"),
  "utf-8"
);

function makeClassList(el) {
  const set = new Set();
  return {
    add(...names) { names.forEach((n) => set.add(n)); sync(); },
    remove(...names) { names.forEach((n) => set.delete(n)); sync(); },
    toggle(name, force) {
      const on = force === undefined ? !set.has(name) : Boolean(force);
      if (on) set.add(name); else set.delete(name);
      sync();
      return on;
    },
    contains(name) { return set.has(name); },
    toString() { return Array.from(set).join(" "); },
    _set: set,
  };
  function sync() { el._className = Array.from(set).join(" "); }
}

function makeEl(tag, id) {
  const el = {
    tagName: String(tag).toUpperCase(),
    id: id || "",
    children: [],
    dataset: {},
    style: { setProperty() {}, removeProperty() {} },
    hidden: false,
    disabled: false,
    _textContent: "",
    innerHTML: "",
    value: "",
    type: "",
    title: "",
    className: "",
    _className: "",
    _attrs: {},
    _listeners: {},
    scrollTop: 0,
    offsetHeight: 100,
    offsetWidth: 300,
    offsetLeft: 0,
    offsetTop: 0,
    parentNode: null,
    firstChild: null,
    append(...nodes) {
      for (const n of nodes) {
        if (n == null) continue;
        if (typeof n === "string") {
          const t = makeEl("#text");
          t.textContent = n;
          t.nodeType = 3;
          this.children.push(t);
          t.parentNode = this;
          continue;
        }
        n.parentNode = this;
        this.children.push(n);
      }
      this.firstChild = this.children[0] || null;
    },
    appendChild(n) { this.append(n); return n; },
    remove() { if (this.parentNode) this.parentNode.children = this.parentNode.children.filter((c) => c !== this); },
    setAttribute(k, v) { this._attrs[k] = String(v); if (k === "class") { this.className = String(v); this.classList._set.clear(); String(v).split(/\s+/).filter(Boolean).forEach((x) => this.classList._set.add(x)); } if (k === "id") this.id = String(v); },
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
  };
  el.classList = makeClassList(el);
  Object.defineProperty(el, "className", {
    get() { return el.classList.toString(); },
    set(v) { el.classList._set.clear(); String(v || "").split(/\s+/).filter(Boolean).forEach((x) => el.classList._set.add(x)); },
    configurable: true,
  });
  Object.defineProperty(el, "textContent", {
    get() { return el._textContent; },
    set(v) {
      el._textContent = String(v ?? "");
      el.children = [];
      el.firstChild = null;
    },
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
  // very small selector matcher for test needs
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
      const val = el.getAttribute(m[1]);
      if (m[2] === undefined) { if (val === null) return false; }
      else if (val !== m[2]) return false;
      rest = rest.slice(m[0].length);
    } else {
      // unsupported complex selector part
      return false;
    }
  }
  return tag !== null || s.startsWith(".") || s.startsWith("[");
}

function walk(node, fn) {
  fn(node);
  for (const c of (node.children || [])) walk(c, fn);
}

function query(root, sel, first) {
  const out = [];
  walk(root, (node) => {
    if (node !== root && matches(node, sel)) out.push(node);
  });
  return first ? (out[0] || null) : out;
}

function makeDocument() {
  const doc = makeEl("document");
  doc.nodeType = 9;
  const body = makeEl("body");
  body.id = "body";
  const html = makeEl("html");
  html.append(body);
  doc.append(html);
  doc.body = body;
  doc.documentElement = html;
  doc.activeElement = body;

  const ids = {};
  const byId = (id) => {
    if (ids[id]) return ids[id];
    const el = makeEl("div", id);
    ids[id] = el;
    body.append(el);
    return el;
  };

  // Required elements by pipeline.js
  const canvas = byId("canvas");
  const world = byId("world");
  const stages = byId("stages");
  const wires = byId("wires");
  wires.setAttribute = (...a) => { (wires._attrs = wires._attrs || {})[a[0]] = a[1]; };
  wires.getAttribute = (k) => (wires._attrs || {})[k] || null;
  const nodeWires = byId("node-wires");
  nodeWires.setAttribute = (...a) => { (nodeWires._attrs = nodeWires._attrs || {})[a[0]] = a[1]; };
  nodeWires.getAttribute = (k) => (nodeWires._attrs || {})[k] || null;
  // svg-specific append
  const svgAppend = function (...nodes) { for (const n of nodes) { if (!n) continue; n.parentNode = this; this.children.push(n); } this.firstChild = this.children[0] || null; };
  wires.append = svgAppend;
  nodeWires.append = svgAppend;
  wires.textContent = "";
  nodeWires.textContent = "";

  byId("map-summary");
  byId("map-alert");
  byId("toast");
  byId("health-dot");
  byId("health");
  byId("case-options");
  const caseForm = byId("case-form");
  const fCase = byId("f-case");
  fCase.value = "";
  byId("panel");
  byId("panel-eyebrow");
  byId("panel-title");
  byId("panel-sub");
  byId("panel-body");
  byId("panel-close");
  byId("btn-token");
  byId("zoom-in");
  byId("zoom-out");
  byId("zoom-fit");
  byId("zoom-pct");
  // ladder elements (added by our change)
  byId("ladder");
  byId("ladder-list");
  byId("ladder-live");
  byId("stage-reset");
  byId("position-note");
  byId("position-note-text");

  doc.getElementById = (id) => ids[id] || null;
  doc.querySelector = (sel) => query(doc, sel, true);
  doc.querySelectorAll = (sel) => query(doc, sel, false);
  doc.createElement = (tag) => { const e = makeEl(tag); e.ownerDocument = doc; return e; };
  doc.createElementNS = (_ns, tag) => { const e = makeEl(tag); e.ownerDocument = doc; e.setAttribute = (k, v) => { e._attrs[k] = String(v); }; e.getAttribute = (k) => e._attrs[k] || null; e.append = svgAppend; return e; };
  doc.addEventListener = body.addEventListener.bind(body);
  doc.removeEventListener = body.removeEventListener.bind(body);

  return { doc, ids, body, canvas, world, stages, wires, nodeWires };
}

function makeWindow(doc, fetchImpl, href) {
  const listeners = {};
  const loc = new URL(href || "http://localhost/pipeline.html");
  const win = {
    document: doc,
    location: {
      href: loc.href,
      pathname: loc.pathname,
      search: loc.search,
      origin: loc.origin,
    },
    history: { replaceState(_s, _t, url) { const u = new URL(url, loc.origin); win.location.pathname = u.pathname; win.location.search = u.search; win.location.href = u.toString(); } },
    sessionStorage: { _m: {}, getItem(k) { return Object.prototype.hasOwnProperty.call(this._m, k) ? this._m[k] : null; }, setItem(k, v) { this._m[k] = String(v); }, removeItem(k) { delete this._m[k]; } },
    localStorage: { _m: {}, getItem(k) { return Object.prototype.hasOwnProperty.call(this._m, k) ? this._m[k] : null; }, setItem(k, v) { this._m[k] = String(v); }, removeItem(k) { delete this._m[k]; } },
    setTimeout(fn, _ms) { fn(); return 1; },
    clearTimeout() {},
    requestAnimationFrame(fn) { fn(); return 1; },
    cancelAnimationFrame() {},
    addEventListener(type, fn) { (listeners[type] = listeners[type] || []).push(fn); },
    removeEventListener(type, fn) { listeners[type] = (listeners[type] || []).filter((f) => f !== fn); },
    getComputedStyle() { return { overflowY: "visible" }; },
    prompt() { return null; },
    CSS: { escape: (s) => String(s).replace(/[^a-zA-Z0-9_\-]/g, (m) => "\\" + m) },
    innerWidth: 1200,
    innerHeight: 800,
  };
  win.fetch = fetchImpl;
  return win;
}

async function runScenario(name, { href, fetchImpl }) {
  const { doc, ids } = makeDocument();
  const win = makeWindow(doc, fetchImpl, href);
  const sandbox = {
    window: win,
    document: doc,
    fetch: fetchImpl,
    console,
    setTimeout: win.setTimeout,
    clearTimeout: win.clearTimeout,
    requestAnimationFrame: win.requestAnimationFrame,
    cancelAnimationFrame: win.cancelAnimationFrame,
    URL,
    URLSearchParams,
    CSS: win.CSS,
    HTMLElement: Object,
    Node: Object,
    Event: function Event(type) { this.type = type; },
    localStorage: win.localStorage,
    sessionStorage: win.sessionStorage,
  };
  sandbox.self = win;
  sandbox.globalThis = sandbox;

  vm.runInNewContext(PIPELINE_JS, sandbox, { filename: "pipeline.js" });
  // allow microtasks
  await new Promise((r) => setTimeout(r, 0));
  await new Promise((r) => setTimeout(r, 0));
  return { name, doc, ids, win };
}

function ladderButtons(ids) {
  const list = ids["ladder-list"];
  return (list.children || []).filter((n) => n && n.tagName === "LI").map((li) => li.children[0]).filter(Boolean);
}

function textOf(node) {
  if (!node) return "";
  if (node.nodeType === 3) return node.textContent || "";
  let out = "";
  for (const c of (node.children || [])) out += textOf(c) + " ";
  if (node.textContent && (!node.children || node.children.length === 0)) out += node.textContent + " ";
  return out.replace(/\s+/g, " ").trim();
}

(async () => {
  const results = [];

  // 1) Загрузка с карточками
  {
    const cards = [
      { id: "c1", case_id: "case-1", type: "case", title: "Дело", status: "confirmed", version: 1, created: "2026-01-01", updated: "2026-01-01", data: {}, source_refs: [{ document_id: "d1", page: 1 }], links: [{ to: "c2", rel: "based_on" }], needs_check: [], priority: "normal" },
      { id: "c2", case_id: "case-1", type: "document", title: "Иск", status: "review", version: 1, created: "2026-01-01", updated: "2026-01-01", data: {}, source_refs: [], links: [], needs_check: ["Проверить реквизиты"], priority: "blocker" },
      { id: "c3", case_id: "case-1", type: "episode", title: "Эпизод 1", status: "draft", version: 1, created: "2026-01-01", updated: "2026-01-01", data: {}, source_refs: [], links: [], needs_check: [], priority: "normal" },
      { id: "c4", case_id: "case-1", type: "norm", title: "Ст. 333 ГК РФ", status: "draft", version: 1, created: "2026-01-01", updated: "2026-01-01", data: {}, source_refs: [], links: [], needs_check: [], priority: "normal" },
    ];
    const fetchImpl = async (url) => {
      const u = String(url);
      if (u.includes("/api/health")) return { ok: true, status: 200, text: async () => JSON.stringify({ status: "OK" }), json: async () => ({ status: "OK" }) };
      if (u.includes("/api/cases")) return { ok: true, status: 200, text: async () => JSON.stringify({ items: [{ id: "case-1", case_number: "A-1" }] }) };
      if (u.includes("/api/cards")) return { ok: true, status: 200, text: async () => JSON.stringify(cards) };
      return { ok: false, status: 404, text: async () => JSON.stringify({ detail: "not found" }) };
    };
    const { ids } = await runScenario("cards-loaded", { href: "http://localhost/pipeline.html?case=case-1", fetchImpl });
    const btns = ladderButtons(ids);
    assert(btns.length === 7, "ожидалось 7 ступеней лестницы");
    const names = btns.map((b) => textOf(b));
    assert(names.some((t) => t.includes("Подготовка")), "нет ступени Подготовка");
    assert(names.some((t) => t.includes("Утверждение человеком")), "нет ступени Утверждение человеком");
    // position empty state shown
    const posText = ids["position-note-text"].textContent || textOf(ids["position-note"]);
    assert(posText.includes("Позиция не сформирована"), "должно быть пустое состояние позиции: " + posText);
    // stage nodes rendered
    const stageEls = ids["stages"].children.filter((n) => n.classList && n.classList.contains("stage"));
    assert(stageEls.length >= 5, "ожидались этапы графа, получено " + stageEls.length);
    // graph shows position ghost
    const allText = textOf(ids["stages"]);
    assert(allText.includes("Позиция не сформирована"), "в графе нет пустого состояния позиции");
    // filter by stage
    const prepBtn = btns.find((b) => b.dataset.ladderId === "prep");
    assert(prepBtn, "нет кнопки prep");
    prepBtn.click();
    await new Promise((r) => setTimeout(r, 0));
    const visibleStages = ids["stages"].children.filter((n) => n.classList && n.classList.contains("stage"));
    const visibleIds = visibleStages.map((n) => n.dataset.stage);
    assert(visibleIds.includes("case") || visibleIds.includes("documents"), "после фильтра prep должны остаться case/documents");
    assert(visibleIds.includes("facts"), "соседний этап facts должен остаться");
    assert(!visibleIds.includes("norms"), "несоседний этап norms должен быть скрыт фильтром");
    const prepBtnAfter = ladderButtons(ids).find((b) => b.dataset.ladderId === "prep");
    assert(prepBtnAfter && prepBtnAfter.getAttribute("aria-pressed") === "true", "prep должен быть активен");
    // reset
    const reset = ids["stage-reset"];
    reset.click();
    await new Promise((r) => setTimeout(r, 0));
    const afterReset = ids["stages"].children.filter((n) => n.classList && n.classList.contains("stage"));
    assert(afterReset.length >= 5, "после сброса должны вернуться все этапы");
    const prepBtnReset = ladderButtons(ids).find((b) => b.dataset.ladderId === "prep");
    assert(prepBtnReset && prepBtnReset.getAttribute("aria-pressed") === "false", "prep должен быть неактивен после сброса");
    results.push("PASS загрузка с карточками + фильтр по этапу + сброс");
  }

  // 2) Пустой ответ
  {
    const fetchImpl = async (url) => {
      const u = String(url);
      if (u.includes("/api/health")) return { ok: true, status: 200, text: async () => JSON.stringify({ status: "OK" }), json: async () => ({ status: "OK" }) };
      if (u.includes("/api/cases")) return { ok: true, status: 200, text: async () => JSON.stringify({ items: [] }) };
      if (u.includes("/api/cards")) return { ok: true, status: 200, text: async () => JSON.stringify([]) };
      return { ok: false, status: 404, text: async () => JSON.stringify({ detail: "not found" }) };
    };
    const { ids } = await runScenario("empty", { href: "http://localhost/pipeline.html", fetchImpl });
    const btns = ladderButtons(ids);
    assert(btns.length === 7, "лестница должна рендериться при пустых данных");
    const posText = ids["position-note-text"].textContent || textOf(ids["position-note"]);
    assert(posText.includes("Позиция не сформирована"), "при пустых данных позиция должна быть не сформирована");
    // stages render with ghosts
    const stageEls = ids["stages"].children.filter((n) => n.classList && n.classList.contains("stage"));
    assert(stageEls.length === 10, "все 10 этапов графа должны отображаться при пустом ответе");
    const allText = textOf(ids["stages"]);
    assert(allText.includes("Позиция не сформирована"), "пустое состояние позиции должно быть в графе");
    results.push("PASS пустой ответ");
  }

  // 3) Ошибка 404
  {
    const fetchImpl = async (url) => {
      const u = String(url);
      if (u.includes("/api/health")) return { ok: true, status: 200, text: async () => JSON.stringify({ status: "OK" }), json: async () => ({ status: "OK" }) };
      if (u.includes("/api/cases")) return { ok: true, status: 200, text: async () => JSON.stringify({ items: [] }) };
      if (u.includes("/api/cards")) return { ok: false, status: 404, text: async () => JSON.stringify({ detail: "Case not found" }) };
      return { ok: false, status: 404, text: async () => JSON.stringify({ detail: "not found" }) };
    };
    const { ids } = await runScenario("404", { href: "http://localhost/pipeline.html?case=missing", fetchImpl });
    const alert = ids["map-alert"];
    assert(alert.hidden === false, "при 404 должен показываться alert");
    const alertText = textOf(alert);
    assert(alertText.length > 0, "alert должен содержать текст");
    // ladder still renders
    const btns = ladderButtons(ids);
    assert(btns.length === 7, "лестница должна отображаться и при ошибке");
    results.push("PASS ошибка 404");
  }

  // 4) Восстановление фильтра из URL
  {
    const cards = [
      { id: "c1", case_id: "case-1", type: "norm", title: "Норма", status: "draft", version: 1, created: "2026-01-01", updated: "2026-01-01", data: {}, source_refs: [], links: [], needs_check: [], priority: "normal" },
    ];
    const fetchImpl = async (url) => {
      const u = String(url);
      if (u.includes("/api/health")) return { ok: true, status: 200, text: async () => JSON.stringify({ status: "OK" }), json: async () => ({ status: "OK" }) };
      if (u.includes("/api/cases")) return { ok: true, status: 200, text: async () => JSON.stringify({ items: [] }) };
      if (u.includes("/api/cards")) return { ok: true, status: 200, text: async () => JSON.stringify(cards) };
      return { ok: false, status: 404, text: async () => JSON.stringify({ detail: "not found" }) };
    };
    const { ids } = await runScenario("url-stage", { href: "http://localhost/pipeline.html?case=case-1&stage=norms", fetchImpl });
    const btns = ladderButtons(ids);
    const normsBtn = btns.find((b) => b.dataset.ladderId === "norms");
    assert(normsBtn && normsBtn.getAttribute("aria-pressed") === "true", "фильтр stage=norms должен восстановиться из URL");
    const visibleIds = ids["stages"].children.filter((n) => n.classList && n.classList.contains("stage")).map((n) => n.dataset.stage);
    assert(visibleIds.includes("norms"), "этап norms должен быть видим");
    assert(visibleIds.includes("facts") || visibleIds.includes("evidence"), "соседние этапы должны быть видимы");
    assert(!visibleIds.includes("case"), "далёкий этап case не должен быть видим при фильтре norms");
    results.push("PASS восстановление фильтра из URL");
  }

  // 5) Позиция как узел (когда API отдаёт position)
  {
    const cards = [
      { id: "p1", case_id: "case-1", type: "position", title: "Позиция истца", status: "confirmed", version: 2, created: "2026-01-01", updated: "2026-01-01", data: { summary: "Сторона настаивает на взыскании" }, source_refs: [{ document_id: "d1" }], links: [], needs_check: [], priority: "normal" },
    ];
    const fetchImpl = async (url) => {
      const u = String(url);
      if (u.includes("/api/health")) return { ok: true, status: 200, text: async () => JSON.stringify({ status: "OK" }), json: async () => ({ status: "OK" }) };
      if (u.includes("/api/cases")) return { ok: true, status: 200, text: async () => JSON.stringify({ items: [] }) };
      if (u.includes("/api/cards")) return { ok: true, status: 200, text: async () => JSON.stringify(cards) };
      return { ok: false, status: 404, text: async () => JSON.stringify({ detail: "not found" }) };
    };
    const { ids } = await runScenario("position", { href: "http://localhost/pipeline.html?case=case-1", fetchImpl });
    const allText = textOf(ids["stages"]);
    assert(allText.includes("Позиция истца"), "узел позиции должен отображаться");
    assert(!allText.includes("Позиция не сформирована"), "при наличии позиции пустое состояние не должно показываться");
    const posNote = ids["position-note-text"].textContent || textOf(ids["position-note"]);
    assert(posNote.includes("Позиция: сформирована"), "в лестнице должна быть отметка о сформированной позиции");
    results.push("PASS позиция как узел");
  }

  console.log(results.join("\n"));
  console.log(`Итого: ${results.length} сценариев OK`);
})().catch((err) => {
  console.error("FAIL:", err && err.stack || err);
  process.exit(1);
});
