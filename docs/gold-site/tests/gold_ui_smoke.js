// Smoke-тест эргономики gold-site (без браузера).
// Запуск: node docs/gold-site/tests/gold_ui_smoke.js
"use strict";

const assert = require("assert/strict");
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const APP = path.join(__dirname, "..", "app.js");
const api = require(APP);

function test(name, fn) {
  try {
    const r = fn();
    if (r && typeof r.then === "function") {
      return r.then(() => console.log("ok - " + name)).catch((e) => { console.error("FAIL - " + name); console.error(e && e.stack || e); process.exitCode = 1; });
    }
    console.log("ok - " + name);
  } catch (e) {
    console.error("FAIL - " + name);
    console.error(e && e.stack || e);
    process.exitCode = 1;
  }
}

const sampleItems = [
  { item_id: "d-01" },
  { item_id: "d-02" },
  { item_id: "d-03" },
  { item_id: "d-04" }
];

test("progress: counts marked/unmarked", () => {
  const answers = {
    "d-01": { verdict: "DEFECT", comment: "" },
    "d-02": { verdict: "NO_DEFECT", comment: "" },
    "d-03": { verdict: "", comment: "" },
    "d-04": { verdict: "CLARIFY", comment: "уточнить" }
  };
  const p = api.computeDefectsProgress(sampleItems, answers);
  assert.equal(p.total, 4);
  assert.equal(p.marked, 3);
  assert.equal(p.unmarked, 1);
  assert.deepEqual(p.unmarkedIds, ["d-03"]);
  assert.equal(p.percent, 75);
});

test("progress: empty answers", () => {
  const p = api.computeDefectsProgress(sampleItems, {});
  assert.equal(p.total, 4);
  assert.equal(p.marked, 0);
  assert.equal(p.unmarked, 4);
  assert.deepEqual(p.unmarkedIds, ["d-01", "d-02", "d-03", "d-04"]);
});

test("filter: all/unmarked/DEFECT/NO_DEFECT/CLARIFY", () => {
  const answers = {
    "d-01": { verdict: "DEFECT" },
    "d-02": { verdict: "NO_DEFECT" },
    "d-03": { verdict: "" },
    "d-04": { verdict: "CLARIFY" }
  };
  assert.deepEqual(api.filterDefectIndices(sampleItems, answers, "all"), [0, 1, 2, 3]);
  assert.deepEqual(api.filterDefectIndices(sampleItems, answers, "unmarked"), [2]);
  assert.deepEqual(api.filterDefectIndices(sampleItems, answers, "DEFECT"), [0]);
  assert.deepEqual(api.filterDefectIndices(sampleItems, answers, "NO_DEFECT"), [1]);
  assert.deepEqual(api.filterDefectIndices(sampleItems, answers, "CLARIFY"), [3]);
});

test("keys: 1/2/3 map to verdicts", () => {
  assert.equal(api.verdictForShortcut("1"), "DEFECT");
  assert.equal(api.verdictForShortcut("2"), "NO_DEFECT");
  assert.equal(api.verdictForShortcut("3"), "CLARIFY");
  assert.equal(api.verdictForShortcut("x"), "");
});

test("keys: j/k navigation", () => {
  assert.equal(api.navigationForKey("j"), 1);
  assert.equal(api.navigationForKey("k"), -1);
  assert.equal(api.navigationForKey("J"), 1);
  assert.equal(api.navigationForKey("K"), -1);
  assert.equal(api.navigationForKey("x"), 0);
});

test("buildDefectsUiState keeps only ids/verdicts and no document texts", () => {
  const items = [
    { item_id: "d-01", quote: "секретный текст", source_id: "doc1", note: "note" },
    { item_id: "d-02", quote: "ещё текст", source_id: "doc2" }
  ];
  const answers = {
    "d-01": { verdict: "DEFECT", comment: "мой коммент" },
    "d-02": { verdict: "", comment: "" }
  };
  const state = api.buildDefectsUiState({
    caseId: "case-1",
    annotator: "Иванов",
    index: 1,
    filter: "unmarked",
    warnOnLeave: false,
    items: items,
    answers: answers
  });
  assert.equal(state.task, "defects");
  assert.equal(state.index, 1);
  assert.equal(state.filter, "unmarked");
  assert.equal(state.warnOnLeave, false);
  assert.deepEqual(state.verdicts, { "d-01": "DEFECT" });
  // only ids/verdicts/position/filter in payload - no texts, no FIO
  assert.equal(Object.prototype.hasOwnProperty.call(state, "caseId"), false);
  assert.equal(Object.prototype.hasOwnProperty.call(state, "annotator"), false);
  const serialized = JSON.stringify(state);
  assert.equal(serialized.includes("секретный текст"), false);
  assert.equal(serialized.includes("ещё текст"), false);
  assert.equal(serialized.includes("мой коммент"), false);
  assert.equal(serialized.includes("source_id"), false);
  assert.equal(serialized.includes("quote"), false);
  assert.equal(serialized.includes("Иванов"), false);
});

test("beforeunload: shouldWarnBeforeUnload", () => {
  const items = [{ item_id: "d-01" }, { item_id: "d-02" }];
  assert.equal(api.shouldWarnBeforeUnload(items, { "d-01": { verdict: "DEFECT" } }, true), true);
  assert.equal(api.shouldWarnBeforeUnload(items, { "d-01": { verdict: "DEFECT" } }, false), false);
  assert.equal(api.shouldWarnBeforeUnload(items, {
    "d-01": { verdict: "DEFECT" },
    "d-02": { verdict: "NO_DEFECT" }
  }, true), false);
  assert.equal(api.shouldWarnBeforeUnload([], {}, true), false);
});

test("export: incomplete payload has complete:false", () => {
  const payload = api.buildDefectsAdjudicationExport({
    caseId: "case-1-247-2026",
    reviewer: "rev",
    exportedAt: "2026-12-11T10:00:00Z",
    items: [{ item_id: "f-001" }, { item_id: "f-002" }],
    answers: { "f-001": { verdict: "DEFECT", comment: "" } }
  });
  assert.equal(payload.complete, false);
  assert.equal(payload.answers.length, 2);
  assert.equal(payload.answers[0].verdict, "DEFECT");
  assert.equal(payload.answers[1].verdict, "");
});

test("export: full payload has complete:true and stable ids", () => {
  const payload = api.buildDefectsAdjudicationExport({
    caseId: "case-1-247-2026",
    reviewer: "rev",
    exportedAt: "2026-12-11T10:00:00Z",
    items: [{ item_id: "f-001" }, { item_id: "f-002" }],
    answers: {
      "f-001": { verdict: "DEFECT", comment: "ok" },
      "f-002": { verdict: "NO_DEFECT", comment: "" }
    }
  });
  assert.equal(payload.complete, true);
  assert.deepEqual(payload.answers.map((a) => a.defect_id), ["d-01", "d-02"]);
  assert.deepEqual(payload.answers.map((a) => a.verdict), ["DEFECT", "NO_DEFECT"]);
});

// DOM-stub integration: checks filter/progress/keys/localStorage/beforeunload wiring.
test("DOM stub: filter, progress, keyboard, localStorage, beforeunload", async () => {
  const html = fs.readFileSync(path.join(__dirname, "..", "index.html"), "utf-8");
  class Element {
    constructor(tag) {
      this.tagName = String(tag || "div").toUpperCase();
      this.children = [];
      this.parentElement = null;
      this.style = {};
      this.dataset = {};
      this.attributes = {};
      this.className = "";
      this.hidden = false;
      this.checked = false;
      this.value = "";
      this.textContent = "";
      this._innerHTML = "";
      this.scrollTop = 0;
      this.scrollHeight = 0;
      this.clientHeight = 0;
      this.eventListeners = {};
      this.href = "";
      this.id = "";
      this._classSet = new Set();
      this.classList = {
        toggle: (name, force) => {
          const on = force === undefined ? !this._classSet.has(name) : !!force;
          if (on) this._classSet.add(name); else this._classSet.delete(name);
          this.className = Array.from(this._classSet).join(" ");
        },
        add: (name) => { this._classSet.add(name); this.className = Array.from(this._classSet).join(" "); },
        remove: (name) => { this._classSet.delete(name); this.className = Array.from(this._classSet).join(" "); },
        contains: (name) => this._classSet.has(name)
      };
    }
    get innerHTML() { return this._innerHTML; }
    set innerHTML(html) {
      this._innerHTML = String(html || "");
      this.children = [];
      // Parse only interactive elements we need for the smoke test.
      const tagRe = /<(button|input|select|textarea|option)(\b[^>]*?)(?:\/>|>([\s\S]*?)<\/\1>)/gi;
      let m;
      while ((m = tagRe.exec(this._innerHTML)) !== null) {
        const tag = (m[1] || "div").toLowerCase();
        const attrs = (m[2] || "");
        const el = new Element(tag);
        const attrRe = /([a-zA-Z0-9_:\-]+)(?:="([^"]*)")?/g;
        let a;
        while ((a = attrRe.exec(attrs)) !== null) {
          const name = a[1];
          const val = a[2] === undefined ? "" : a[2];
          el.setAttribute(name, val);
          if (name === "id") { el.id = val; byId.set(val, el); }
          if (name === "class") { el.className = val; el._classSet = new Set(val.split(/\s+/).filter(Boolean)); }
          if (name === "value") el.value = val;
          if (name === "type") el.type = val;
          if (name === "checked") el.checked = true;
        }
        const inner = (m[3] || "").replace(/<[^>]+>/g, "");
        el.textContent = inner.trim();
        if (tag === "textarea") el.value = inner;
        if (tag === "option" && !el.value) el.value = inner.trim();
        this.appendChild(el);
      }
    }
    setAttribute(name, value) { this.attributes[name] = String(value); if (name === "id") this.id = String(value); if (name === "class") { this.className = String(value); this._classSet = new Set(String(value).split(/\s+/).filter(Boolean)); } if (name === "href") this.href = String(value); if (name === "hidden") this.hidden = true; if (name === "aria-pressed") this.attributes[name] = String(value); }
    getAttribute(name) { if (name === "id") return this.id || null; if (name === "class") return this.className || null; if (name === "href") return this.href || null; return Object.prototype.hasOwnProperty.call(this.attributes, name) ? this.attributes[name] : null; }
    appendChild(child) { child.parentElement = this; this.children.push(child); return child; }
    remove() { if (this.parentElement) this.parentElement.children = this.parentElement.children.filter((c) => c !== this); }
    addEventListener(type, fn) { (this.eventListeners[type] = this.eventListeners[type] || []).push(fn); }
    dispatch(type, payload) {
      const evt = Object.assign({ type, target: this, preventDefault() { this.defaultPrevented = true; }, defaultPrevented: false }, payload || {});
      const list = this.eventListeners[type] || [];
      for (const fn of list) fn(evt);
      return evt;
    }
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
    querySelectorAll(sel) {
      const out = [];
      const match = (el) => {
        if (!el || !el.tagName) return false;
        if (sel.startsWith(".") && sel.indexOf("[") === -1) return (el.className || "").split(/\s+/).includes(sel.slice(1));
        if (sel.startsWith("#")) return el.id === sel.slice(1);
        const m = sel.match(/^([a-zA-Z0-9_-]+)(\[([^=\]]+)(="([^"]*)")?\])?$/);
        if (m) {
          const tag = m[1].toUpperCase();
          if (el.tagName !== tag) return false;
          if (m[3]) {
            const attr = m[3];
            const val = m[5];
            const actual = el.getAttribute(attr);
            if (val === undefined) return actual !== null;
            return actual === val;
          }
          return true;
        }
        const mm = sel.match(/^\[data-jump-index\]$/);
        if (mm) return el.getAttribute("data-jump-index") !== null;
        const mm2 = sel.match(/^\.decision-btn\[data-verdict="([^"]+)"\]$/);
        if (mm2) return (el.className || "").includes("decision-btn") && el.getAttribute("data-verdict") === mm2[1];
        const mm3 = sel.match(/^\.decision-btn\[data-decision="([^"]+)"\]$/);
        if (mm3) return (el.className || "").includes("decision-btn") && el.getAttribute("data-decision") === mm3[1];
        const mm4 = sel.match(/^\.decision-btn\[data-label="([^"]+)"\]$/);
        if (mm4) return (el.className || "").includes("decision-btn") && el.getAttribute("data-label") === mm4[1];
        const mm5 = sel.match(/^\.decision-btn\[aria-pressed=['"]true['"]\]$/);
        if (mm5) return (el.className || "").includes("decision-btn") && el.getAttribute("aria-pressed") === "true";
        return false;
      };
      const walk = (node) => {
        for (const ch of node.children || []) {
          if (match(ch)) out.push(ch);
          walk(ch);
        }
      };
      walk(this);
      return out;
    }
    focus() { this._focused = true; }
    scrollIntoView() {}
    click() { this.dispatch("click"); }
  }

  const byId = new Map();
  function makeEl(tag, id) {
    const el = new Element(tag);
    if (id) { el.id = id; byId.set(id, el); }
    return el;
  }

  const ids = [
    "setupScreen","workScreen","annotatorInput","loadDemoBtn","fileInput","continueBtn","setupMessage","workMessage",
    "taskBadge","workTitle","annotatorLabel","progressText","progressPercent","progressFill","cardContainer","prevBtn",
    "nextBtn","saveNextBtn","exportBtn","exportAdjudicationBtn","saveProjectBtn","backToSetupBtn","topbarMeta","caseSelect",
    "caseLabel","taskTabs","tabFacts","tabLinking","tabDefects","progressDetail","defectsToolbar","defectFilter",
    "unmarkedSummary","beforeUnloadToggle","shortcutsBtn","shortcutsPanel"
  ];
  ids.forEach((id) => {
    const tag = id === "annotatorInput" ? "input" : (id === "defectFilter" || id === "caseSelect") ? "select" : (id === "beforeUnloadToggle") ? "input" : "div";
    makeEl(tag, id);
  });
  const beforeUnloadToggle = byId.get("beforeUnloadToggle");
  beforeUnloadToggle.type = "checkbox";
  beforeUnloadToggle.checked = true;
  const defectFilter = byId.get("defectFilter");
  ["all","unmarked","DEFECT","NO_DEFECT","CLARIFY"].forEach((v) => {
    const o = makeEl("option"); o.value = v; defectFilter.appendChild(o);
  });
  defectFilter.value = "all";

  const annotatorInput = byId.get("annotatorInput");
  annotatorInput.value = "Иванов";

  const radios = [];
  ["facts","defects","linking"].forEach((v) => {
    const r = makeEl("input"); r.type = "radio"; r.name = "taskChoice"; r.value = v; r.checked = v === "defects"; radios.push(r);
  });

  const document = {
    body: makeEl("body"),
    getElementById(id) { return byId.get(id) || null; },
    querySelector(sel) {
      if (sel === ".progress-bar") return makeEl("div");
      if (sel.startsWith('input[name="taskChoice"]')) {
        const m = sel.match(/value="([^"]+)"/);
        if (m) return radios.find((r) => r.value === m[1]) || null;
        return radios.find((r) => r.checked) || radios[0];
      }
      return null;
    },
    querySelectorAll(sel) {
      if (sel.startsWith('input[name="taskChoice"]')) return radios;
      return [];
    },
    addEventListener(type, fn) { (document.eventListeners[type] = document.eventListeners[type] || []).push(fn); },
    dispatch(type, payload) {
      const evt = Object.assign({ type, target: { tagName: "BODY" }, preventDefault() { this.defaultPrevented = true; }, defaultPrevented: false }, payload || {});
      for (const fn of (document.eventListeners[type] || [])) fn(evt);
      return evt;
    },
    createElement(tag) { return makeEl(tag); },
    eventListeners: {}
  };

  const store = new Map();
  const localStorage = {
    getItem(k) { return store.has(k) ? store.get(k) : null; },
    setItem(k, v) { store.set(k, String(v)); },
    removeItem(k) { store.delete(k); }
  };

  const windowListeners = {};
  const location = { search: "?case=case-1-247-2026&task=defects", hash: "", protocol: "file:", pathname: "/gold/index.html" };
  const window = {
    location,
    addEventListener(type, fn) { (windowListeners[type] = windowListeners[type] || []).push(fn); },
    dispatch(type, payload) {
      const evt = Object.assign({ type, target: {}, preventDefault() { this.defaultPrevented = true; }, defaultPrevented: false, returnValue: undefined }, payload || {});
      for (const fn of (windowListeners[type] || [])) fn(evt);
      return evt;
    },
    __GOLD_BUNDLE__: null
  };

  class BlobStub { constructor(parts, opts) { this.parts = parts; this.type = (opts && opts.type) || ""; } }
  const URLStub = { createObjectURL() { return "blob:x"; }, revokeObjectURL() {} };
  class TextDecoderStub { decode(buf) { return Buffer.from(buf).toString("utf-8"); } }

  const context = {
    window,
    document,
    localStorage,
    location,
    Blob: BlobStub,
    URL: URLStub,
    URLSearchParams: URLSearchParams,
    TextDecoder: TextDecoderStub,
    console,
    setTimeout,
    clearTimeout,
    module: { exports: {} },
    globalThis: {}
  };
  context.globalThis = context;
  window.document = document;
  window.localStorage = localStorage;

  const code = fs.readFileSync(APP, "utf-8");
  vm.runInNewContext(code, context, { filename: "app.js" });

  byId.get("loadDemoBtn").dispatch("click");

  const workScreen = byId.get("workScreen");
  const setupScreen = byId.get("setupScreen");
  assert.equal(workScreen.hidden, false);
  assert.equal(setupScreen.hidden, true);

  const progressDetail = byId.get("progressDetail");
  assert.match(progressDetail.textContent, /Размечено 0 из 3/);
  assert.equal(defectFilter.value, "all");

  // 1 selects DEFECT
  document.dispatch("keydown", { key: "1", target: { tagName: "BODY" } });
  assert.match(progressDetail.textContent, /Размечено 1 из 3/);

  // j moves to next
  document.dispatch("keydown", { key: "j", target: { tagName: "BODY" } });
  // 2 selects NO_DEFECT
  document.dispatch("keydown", { key: "2", target: { tagName: "BODY" } });
  assert.match(progressDetail.textContent, /Размечено 2 из 3/);

  // ? toggles help
  const shortcutsPanel = byId.get("shortcutsPanel");
  const beforeHidden = shortcutsPanel.hidden;
  document.dispatch("keydown", { key: "?", target: { tagName: "BODY" } });
  assert.equal(shortcutsPanel.hidden, !beforeHidden);

  // filter to unmarked
  defectFilter.value = "unmarked";
  defectFilter.dispatch("change");
  assert.equal(byId.get("cardContainer").children.length > 0, true);

  // localStorage should contain ui state without texts
  const keys = Array.from(store.keys());
  const uiKey = keys.find((k) => k.indexOf("gold:ui:defects:") === 0);
  assert.ok(uiKey, "ui state key should exist");
  const uiRaw = store.get(uiKey);
  assert.equal(uiRaw.includes("секрет"), false);
  const uiObj = JSON.parse(uiRaw);
  assert.equal(uiObj.filter, "unmarked");
  assert.equal(typeof uiObj.index, "number");
  assert.equal(typeof uiObj.verdicts, "object");
  assert.equal(Object.prototype.hasOwnProperty.call(uiObj, "items"), false);

  // beforeunload warning when incomplete
  beforeUnloadToggle.checked = true;
  beforeUnloadToggle.dispatch("change");
  const evt = window.dispatch("beforeunload", {});
  assert.equal(evt.defaultPrevented, true);

  // disable warning
  beforeUnloadToggle.checked = false;
  beforeUnloadToggle.dispatch("change");
  const evt2 = window.dispatch("beforeunload", {});
  assert.equal(evt2.defaultPrevented, false);

  // complete all and export
  defectFilter.value = "all";
  defectFilter.dispatch("change");
  document.dispatch("keydown", { key: "j", target: { tagName: "BODY" } });
  document.dispatch("keydown", { key: "3", target: { tagName: "BODY" } });
  assert.match(progressDetail.textContent, /Размечено 3 из 3/);

  let downloaded = null;
  const origCreate = document.createElement.bind(document);
  document.createElement = (tag) => {
    const el = origCreate(tag);
    if (String(tag).toLowerCase() === "a") {
      el.click = () => { downloaded = { href: el.href, download: el.download }; };
    }
    return el;
  };
  const origBlob = context.Blob;
  let lastBlobText = "";
  context.Blob = class extends origBlob { constructor(parts, opts) { super(parts, opts); lastBlobText = String(parts[0]); } };
  byId.get("exportAdjudicationBtn").dispatch("click");
  assert.ok(downloaded, "download should happen");
  const exported = JSON.parse(lastBlobText);
  assert.equal(exported.complete, true);
  assert.equal(exported.answers.length, 3);
  assert.equal(exported.answers.every((a) => a.verdict), true);
});

process.on("exit", () => {
  if (process.exitCode && process.exitCode !== 0) return;
  console.log("gold-ui smoke: PASS");
});
