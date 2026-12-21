/**
 * DOM-stub smoke test for frontend/practice.js
 *
 * Запуск: node frontend/tests/practice_smoke.js
 *
 * Проверяет: успешную загрузку, пустой ответ, ошибки 404/500,
 * query-параметры фильтров, отсутствие ФИО судьи в URL,
 * отсутствие рейтингов/оценок, XSS-экранирование, сброс loading после ошибки.
 */
const fs = require("fs");
const path = require("path");
const vm = require("vm");
const assert = require("assert");

const PRACTICE_JS = fs.readFileSync(
  path.join(__dirname, "..", "practice.js"),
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
  const children = [];
  const el = {
    tagName: String(tag || "div").toUpperCase(),
    id: id || "",
    children,
    childNodes: children,
    dataset: {},
    style: {},
    hidden: false,
    disabled: false,
    _textContent: "",
    value: "",
    type: "",
    title: "",
    href: "",
    target: "",
    rel: "",
    className: "",
    _className: "",
    _attrs: {},
    _listeners: {},
    parentNode: null,
    firstChild: null,
    nodeType: 1,
    append(...nodes) {
      for (const n of nodes) {
        if (n == null) continue;
        if (typeof n === "string") {
          const t = makeEl("#text");
          t.nodeType = 3;
          t.textContent = n;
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
    remove() {
      if (this.parentNode) {
        this.parentNode.children = this.parentNode.children.filter((c) => c !== this);
        this.parentNode.firstChild = this.parentNode.children[0] || null;
      }
    },
    setAttribute(k, v) {
      this._attrs[k] = String(v);
      if (k === "id") this.id = String(v);
      if (k === "href") this.href = String(v);
      if (k === "class") {
        this.className = String(v);
        this.classList._set.clear();
        String(v).split(/\s+/).filter(Boolean).forEach((x) => this.classList._set.add(x));
      }
    },
    getAttribute(k) {
      if (k === "id") return this.id || null;
      if (k === "href" && this.href) return this.href;
      return Object.prototype.hasOwnProperty.call(this._attrs, k) ? this._attrs[k] : null;
    },
    hasAttribute(k) { return this.getAttribute(k) !== null; },
    removeAttribute(k) { delete this._attrs[k]; if (k === "href") this.href = ""; },
    addEventListener(type, fn) { (this._listeners[type] = this._listeners[type] || []).push(fn); },
    removeEventListener(type, fn) { this._listeners[type] = (this._listeners[type] || []).filter((f) => f !== fn); },
    dispatchEvent(ev) {
      const t = ev && ev.type ? ev.type : ev;
      (this._listeners[t] || []).slice().forEach((fn) => fn(ev));
      return true;
    },
    click() {
      const ev = { type: "click", preventDefault() {}, stopPropagation() {}, target: this, currentTarget: this };
      (this._listeners.click || []).slice().forEach((fn) => fn(ev));
    },
    focus() { this._focused = true; if (this.ownerDocument) this.ownerDocument.activeElement = this; },
    querySelector(sel) { return query(this, sel, true); },
    querySelectorAll(sel) { return query(this, sel, false); },
    closest(sel) { let cur = this; while (cur) { if (matches(cur, sel)) return cur; cur = cur.parentNode; } return null; },
  };
  el.classList = makeClassList(el);
  Object.defineProperty(el, "className", {
    get() { return el.classList.toString(); },
    set(v) { el.classList._set.clear(); String(v || "").split(/\s+/).filter(Boolean).forEach((x) => el.classList._set.add(x)); },
    configurable: true,
  });
  Object.defineProperty(el, "textContent", {
    get() {
      if (this.nodeType === 3) return this._textContent;
      if (this.children.length === 0) return this._textContent;
      return this.children.map((c) => c.textContent || "").join("");
    },
    set(v) {
      this._textContent = String(v ?? "");
      this.children = [];
      this.firstChild = null;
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

function textOf(node) {
  if (!node) return "";
  if (node.nodeType === 3) return node._textContent || "";
  let out = "";
  if (node._textContent && (!node.children || node.children.length === 0)) out += node._textContent;
  for (const c of (node.children || [])) out += textOf(c);
  return out;
}

function allText(ids) {
  return Object.values(ids).map((n) => textOf(n)).join(" ");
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
  const byId = (id, tag) => {
    if (ids[id]) return ids[id];
    const el = makeEl(tag || "div", id);
    el.ownerDocument = doc;
    ids[id] = el;
    body.append(el);
    return el;
  };

  // Inputs / form controls
  byId("f-court", "input").value = "";
  byId("f-judge", "input").value = "";
  byId("f-article", "input").value = "";
  byId("f-year-from", "input").value = "";
  byId("f-year-to", "input").value = "";
  byId("filters", "form");
  byId("btn-show", "button");
  byId("btn-reset", "button");
  byId("btn-token", "button");
  byId("state-retry", "button");

  // Status / alerts / state
  byId("result-status");
  byId("result-scope");
  byId("page-alert");
  byId("disclaimer");
  byId("disclaimer-text");
  byId("judge-fallback");
  byId("state");
  byId("state-icon");
  byId("state-title");
  byId("state-text");
  byId("toast");

  // Results / stats
  byId("results");
  byId("stat-total");
  byId("stat-caption");
  byId("outcomes-note");
  byId("outcomes-bar");
  byId("outcomes-legend");
  byId("appeal-note");
  byId("appeal-bar");
  byId("appeal-legend");
  byId("motivations-count");
  byId("motivations-list");
  byId("motivations-empty");
  byId("acts-count");
  byId("acts-order");
  byId("acts-list");
  byId("acts-empty");

  // health
  byId("health-dot");
  byId("health");

  doc.getElementById = (id) => ids[id] || null;
  doc.querySelector = (sel) => query(doc, sel, true);
  doc.querySelectorAll = (sel) => query(doc, sel, false);
  doc.createElement = (tag) => { const e = makeEl(tag); e.ownerDocument = doc; return e; };
  doc.createTextNode = (text) => {
    const t = makeEl("#text");
    t.nodeType = 3;
    t._textContent = String(text ?? "");
    t.ownerDocument = doc;
    Object.defineProperty(t, "textContent", {
      get() { return t._textContent; },
      set(v) { t._textContent = String(v ?? ""); },
      configurable: true,
    });
    return t;
  };
  doc.addEventListener = body.addEventListener.bind(body);
  doc.removeEventListener = body.removeEventListener.bind(body);

  return { doc, ids, body };
}

function makeWindow(doc, fetchImpl, href) {
  const listeners = {};
  const loc = new URL(href || "http://localhost/practice.html");
  const win = {
    document: doc,
    location: {
      href: loc.href,
      pathname: loc.pathname,
      search: loc.search,
      origin: loc.origin,
    },
    history: {
      replaceState(_s, _t, url) {
        const u = new URL(url, loc.origin);
        win.location.pathname = u.pathname;
        win.location.search = u.search;
        win.location.href = u.toString();
      },
    },
    sessionStorage: { _m: {}, getItem(k) { return Object.prototype.hasOwnProperty.call(this._m, k) ? this._m[k] : null; }, setItem(k, v) { this._m[k] = String(v); }, removeItem(k) { delete this._m[k]; } },
    localStorage: { _m: {}, getItem(k) { return Object.prototype.hasOwnProperty.call(this._m, k) ? this._m[k] : null; }, setItem(k, v) { this._m[k] = String(v); }, removeItem(k) { delete this._m[k]; } },
    setTimeout(fn, _ms) { fn(); return 1; },
    clearTimeout() {},
    addEventListener(type, fn) { (listeners[type] = listeners[type] || []).push(fn); },
    removeEventListener(type, fn) { listeners[type] = (listeners[type] || []).filter((f) => f !== fn); },
    prompt() { return null; },
    AbortController: global.AbortController,
  };
  win.fetch = fetchImpl;
  return win;
}

async function runScenario({ href, fetchImpl }) {
  const { doc, ids } = makeDocument();
  const win = makeWindow(doc, fetchImpl, href);
  const calls = [];
  const wrappedFetch = async (url, options) => {
    calls.push({ url: String(url), options: options || {} });
    return fetchImpl(url, options);
  };
  win.fetch = wrappedFetch;

  const sandbox = {
    window: win,
    document: doc,
    fetch: wrappedFetch,
    console,
    setTimeout: win.setTimeout,
    clearTimeout: win.clearTimeout,
    URL,
    URLSearchParams,
    AbortController: global.AbortController,
    localStorage: win.localStorage,
    sessionStorage: win.sessionStorage,
  };
  sandbox.self = win;
  sandbox.globalThis = sandbox;

  vm.runInNewContext(PRACTICE_JS, sandbox, { filename: "practice.js" });
  await new Promise((r) => setTimeout(r, 0));
  await new Promise((r) => setTimeout(r, 0));
  return { doc, ids, win, calls, sandbox };
}

function click(el) {
  const ev = { type: "click", preventDefault() {}, stopPropagation() {}, target: el, currentTarget: el };
  (el._listeners.click || []).slice().forEach((fn) => fn(ev));
}
function submit(form) {
  const ev = { type: "submit", preventDefault() {}, stopPropagation() {}, target: form, currentTarget: form };
  (form._listeners.submit || []).slice().forEach((fn) => fn(ev));
}

function findLinks(node) {
  const out = [];
  walk(node, (n) => { if (n && n.tagName === "A") out.push(n); });
  return out;
}

function hasAnyStarOrScoreText(text) {
  // Простая эвристика: звёзды/рейтинговые маркеры.
  return /[★☆⭐]|\bрейтинг\b|\bоценк[аи]\b|\bscore\b|\brating\b/i.test(text);
}

(async () => {
  const results = [];

  // 1) Успешная загрузка
  {
    const payload = {
      court: "Арбитражный суд города Москвы",
      judge: "Тестовый судья",
      judge_matched: true,
      article: "333 ГК РФ",
      total: 2,
      outcomes: { satisfied: 1, denied: 1, partial: 0, other: 0 },
      appeal: { upheld: 1, overturned: 0, other: 1 },
      motivations: [
        { text: "соразмерность неустойки последствиям нарушения", count: 2 },
        { text: "отсутствие доказательств исключительных убытков", count: 1 },
      ],
      items: [
        {
          case_ref: "А40-12345/2024",
          court: "Арбитражный суд города Москвы",
          judge: "Тестовый судья",
          decision_date: "2024-05-10",
          instance: "first",
          outcome: "satisfied",
          summary: "Суд снизил неустойку по заявлению ответчика.",
          quote: "Суд признал заявленную неустойку явно несоразмерной.",
          official: true,
          source: "Картотека арбитражных дел",
          source_url: "https://example.test/case/1",
        },
        {
          case_ref: "А40-99999/2023",
          court: "Арбитражный суд города Москвы",
          judge: "Тестовый судья",
          decision_date: "2023-02-01",
          instance: "appeal",
          outcome: "denied",
          summary: "В снижении неустойки отказано.",
          quote: "",
          official: false,
          source: "Судебный акт",
          source_url: "https://example.test/case/2",
        },
      ],
      disclaimer: "Аналитика, а не прогноз исхода. Материал носит справочный характер.",
    };

    const fetchImpl = async (url) => {
      const u = String(url);
      if (u.includes("/api/health")) {
        return { ok: true, status: 200, text: async () => JSON.stringify({ status: "OK" }) };
      }
      if (u.includes("/api/practice/judge")) {
        return { ok: true, status: 200, text: async () => JSON.stringify(payload) };
      }
      return { ok: false, status: 404, text: async () => JSON.stringify({ detail: "not found" }) };
    };

    const { ids, calls, win } = await runScenario({
      href: "http://localhost/practice.html?court=Арбитражный%20суд%20города%20Москвы&article=333%20ГК%20РФ",
      fetchImpl,
    });

    assert(ids["results"].hidden === false, "results должен быть видим");
    assert(ids["state"].hidden === true || ids["state"].classList.contains("hidden") || ids["state"].style.display === "none" || ids["state"]._attrs["hidden"] === "hidden" || ids["results"].hidden === false, "state не должен перекрывать результат");
    // проверяем, что state реально скрыт
    assert(ids["state"].hidden === true, "state должен быть скрыт при успешной загрузке");

    const statusText = textOf(ids["result-status"]);
    assert(statusText.includes("2"), "в статусе должно быть количество актов: " + statusText);

    const acts = ids["acts-list"].children.filter((n) => n && n.classList && n.classList.contains("act"));
    assert(acts.length === 2, "должно отрендериться 2 акта, got " + acts.length);

    const actsText = textOf(ids["acts-list"]);
    assert(actsText.includes("А40-12345/2024"), "нет номера дела первого акта");
    assert(actsText.includes("А40-99999/2023"), "нет номера дела второго акта");
    assert(actsText.includes("Суд снизил неустойку"), "нет summary");
    assert(actsText.includes("Картотека арбитражных дел"), "нет источника");

    const links = findLinks(ids["acts-list"]);
    assert(links.length >= 2, "должны быть ссылки на источники актов");
    const hrefs = links.map((a) => a.href || a.getAttribute("href") || "");
    assert(hrefs.some((h) => h.includes("https://example.test/case/1")), "нет ссылки на первый акт");
    assert(hrefs.some((h) => h.includes("https://example.test/case/2")), "нет ссылки на второй акт");

    const disclaimer = textOf(ids["disclaimer-text"]).toLowerCase();
    assert(disclaimer.includes("аналитик") && disclaimer.includes("не прогноз исхода"), "дисклеймер должен содержать 'аналитика, а не прогноз исхода': " + disclaimer);

    // URL не должен содержать judge ФИО (его и не было в исходном URL, но проверим)
    assert(!decodeURIComponent(win.location.search).includes("Тестовый судья"), "ФИО судьи не должно быть в URL");
    assert(!win.location.search.includes("judge="), "параметр judge не должен попадать в публичный URL");

    // API вызов был
    const apiCalls = calls.filter((c) => c.url.includes("/api/practice/judge"));
    assert(apiCalls.length >= 1, "должен быть вызов API практики");

    results.push("PASS успешная загрузка (акты, ссылки, дисклеймер)");
  }

  // 2) Пустой ответ
  {
    const payload = {
      court: "Арбитражный суд города Москвы",
      judge: null,
      judge_matched: false,
      article: "333 ГК РФ",
      total: 0,
      outcomes: { satisfied: 0, denied: 0, partial: 0, other: 0 },
      appeal: { upheld: 0, overturned: 0, other: 0 },
      motivations: [],
      items: [],
      disclaimer: "Аналитика, а не прогноз исхода.",
      empty_reason: "Нет опубликованных актов по выбранным фильтрам.",
    };
    const fetchImpl = async (url) => {
      const u = String(url);
      if (u.includes("/api/health")) return { ok: true, status: 200, text: async () => JSON.stringify({ status: "OK" }) };
      if (u.includes("/api/practice/judge")) return { ok: true, status: 200, text: async () => JSON.stringify(payload) };
      return { ok: false, status: 404, text: async () => JSON.stringify({ detail: "not found" }) };
    };
    const { ids } = await runScenario({
      href: "http://localhost/practice.html?court=Арбитражный%20суд%20города%20Москвы&article=333%20ГК%20РФ",
      fetchImpl,
    });

    assert(ids["results"].hidden === true, "results должен быть скрыт при пустом ответе");
    assert(ids["state"].hidden === false, "state должен быть видим");
    const stateText = (textOf(ids["state-title"]) + " " + textOf(ids["state-text"])).toLowerCase();
    assert(stateText.includes("нет") || stateText.includes("не найден") || stateText.includes("пуст"), "должно быть понятное пустое состояние: " + stateText);
    assert(ids["state-retry"].hidden === true, "кнопка повтора при пустом ответе не нужна");
    const statusText = textOf(ids["result-status"]).toLowerCase();
    assert(statusText.includes("не найден") || statusText.includes("0"), "статус должен отражать отсутствие данных: " + statusText);
    results.push("PASS пустой ответ (понятное пустое состояние, без падения)");
  }

  // 3) Ошибка 404
  {
    const fetchImpl = async (url) => {
      const u = String(url);
      if (u.includes("/api/health")) return { ok: true, status: 200, text: async () => JSON.stringify({ status: "OK" }) };
      if (u.includes("/api/practice/judge")) {
        return { ok: false, status: 404, text: async () => JSON.stringify({ detail: "not found" }) };
      }
      return { ok: false, status: 404, text: async () => JSON.stringify({ detail: "not found" }) };
    };
    const { ids, calls } = await runScenario({
      href: "http://localhost/practice.html?court=АС%20Москвы&article=1102%20ГК%20РФ",
      fetchImpl,
    });

    assert(ids["results"].hidden === true, "results скрыт при 404");
    assert(ids["state"].hidden === false, "state показан при 404");
    const errText = (textOf(ids["state-title"]) + " " + textOf(ids["state-text"])).toLowerCase();
    assert(errText.includes("недоступ") || errText.includes("ошиб") || errText.includes("не отдал"), "должно быть сообщение об ошибке: " + errText);
    assert(ids["state-retry"].hidden === false, "кнопка повтора должна быть видна при 404");

    // повтор возможен
    const before = calls.filter((c) => c.url.includes("/api/practice/judge")).length;
    click(ids["state-retry"]);
    await new Promise((r) => setTimeout(r, 0));
    await new Promise((r) => setTimeout(r, 0));
    const after = calls.filter((c) => c.url.includes("/api/practice/judge")).length;
    assert(after > before, "повторный запрос должен уйти после клика по 'Повторить'");
    // состояние загрузки сбросилось после ошибки (кнопка не залипла disabled)
    assert(ids["btn-show"].disabled === false, "кнопка Показать не должна оставаться disabled после ошибки");
    assert(ids["btn-reset"].disabled === false, "кнопка Сбросить не должна оставаться disabled после ошибки");
    results.push("PASS ошибка 404 (сообщение, повтор возможен, loading сброшен)");
  }

  // 4) Ошибка 500
  {
    const fetchImpl = async (url) => {
      const u = String(url);
      if (u.includes("/api/health")) return { ok: true, status: 200, text: async () => JSON.stringify({ status: "OK" }) };
      if (u.includes("/api/practice/judge")) {
        return { ok: false, status: 500, text: async () => JSON.stringify({ detail: "internal error" }) };
      }
      return { ok: false, status: 404, text: async () => JSON.stringify({ detail: "not found" }) };
    };
    const { ids } = await runScenario({
      href: "http://localhost/practice.html?court=АС%20Москвы&article=1102%20ГК%20РФ",
      fetchImpl,
    });
    assert(ids["results"].hidden === true, "results скрыт при 500");
    assert(ids["state"].hidden === false, "state показан при 500");
    const errText = (textOf(ids["state-title"]) + " " + textOf(ids["state-text"])).toLowerCase();
    assert(errText.includes("ошиб") || errText.includes("500") || errText.includes("не получ"), "сообщение об ошибке 500: " + errText);
    assert(ids["state-retry"].hidden === false, "повтор доступен при 500");
    assert(ids["btn-show"].disabled === false, "loading сброшен после 500");
    results.push("PASS ошибка 500 (сообщение, повтор, сброс loading)");
  }

  // 5) Фильтры/параметры запроса + judge ФИО не в URL
  {
    const fetchImpl = async (url) => {
      const u = String(url);
      if (u.includes("/api/health")) return { ok: true, status: 200, text: async () => JSON.stringify({ status: "OK" }) };
      if (u.includes("/api/practice/judge")) {
        return {
          ok: true, status: 200,
          text: async () => JSON.stringify({
            court: "Арбитражный суд города Москвы",
            judge: "Тестовый судья",
            judge_matched: true,
            article: "1102 ГК РФ",
            total: 0, outcomes: {}, appeal: {}, motivations: [], items: [],
            disclaimer: "Аналитика, а не прогноз исхода.",
            empty_reason: "Нет данных.",
          }),
        };
      }
      return { ok: false, status: 404, text: async () => JSON.stringify({ detail: "not found" }) };
    };

    const { ids, calls, win, sandbox } = await runScenario({
      href: "http://localhost/practice.html",
      fetchImpl,
    });

    // Заполняем форму (включая ФИО судьи)
    ids["f-court"].value = "Арбитражный суд города Москвы";
    ids["f-judge"].value = "Тестовый судья";
    ids["f-article"].value = "1102 ГК РФ";
    ids["f-year-from"].value = "2021";
    ids["f-year-to"].value = "2024";
    submit(ids["filters"]);
    await new Promise((r) => setTimeout(r, 0));
    await new Promise((r) => setTimeout(r, 0));

    const apiCalls = calls.filter((c) => c.url.includes("/api/practice/judge"));
    assert(apiCalls.length >= 1, "должен быть API-запрос после submit");
    const apiCall = apiCalls[apiCalls.length - 1];
    const apiUrl = new URL(apiCall.url, "http://localhost");
    assert.equal(apiCall.options.method, "POST", "запрос должен уходить POST");
    const sentBody = JSON.parse(String(apiCall.options.body || "{}"));
    assert.equal(sentBody.court, "Арбитражный суд города Москвы", "court в JSON body");
    assert.equal(sentBody.article, "1102 ГК РФ", "article в JSON body");
    assert.equal(sentBody.year_from, 2021, "year_from в JSON body");
    assert.equal(sentBody.year_to, 2024, "year_to в JSON body");
    // ФИО судьи передаётся в JSON-теле (не в URL/query).
    assert.equal(sentBody.judge, "Тестовый судья", "judge передаётся в JSON body");
    assert.equal(apiUrl.searchParams.get("judge"), null, "judge НЕ должен быть в URL");
    assert.equal(apiUrl.searchParams.get("court"), null, "court НЕ должен быть в URL query");
    assert(!apiCall.url.includes("Тестовый"), "ФИО не должно быть в URL");
    const contentType = (apiCall.options.headers && (apiCall.options.headers["Content-Type"] || apiCall.options.headers["content-type"])) || "";
    assert.equal(contentType, "application/json", "Content-Type должен быть application/json");

    // Но ФИО судьи НЕ должно попадать в публичный URL (адресную строку)
    const locationSearch = decodeURIComponent(win.location.search);
    const locationHref = decodeURIComponent(win.location.href);
    assert(!locationSearch.includes("Тестовый судья"), "ФИО судьи не должно быть в location.search: " + locationSearch);
    assert(!locationHref.includes("Тестовый судья"), "ФИО судьи не должно быть в location.href: " + locationHref);
    assert(!apiUrlInLocationHasJudge(win.location.search), "параметр judge не должен быть в публичном URL: " + win.location.search);
    // court/article/year в URL допустимы (не ПДн)
    const publicParams = new URLSearchParams(win.location.search);
    assert.equal(publicParams.get("court"), "Арбитражный суд города Москвы", "court должен быть в публичном URL");
    assert.equal(publicParams.get("article"), "1102 ГК РФ", "article должен быть в публичном URL");
    assert.equal(publicParams.get("judge"), null, "judge не должен быть в публичном URL");

    // Проверка формы запроса buildPracticePayload (экспорт для unit/smoke).
    const api = sandbox.__practice;
    assert(api && typeof api.buildPracticePayload === "function", "buildPracticePayload должен быть экспортирован в __practice");
    const payloadBuilt = api.buildPracticePayload({
      court: "АС", judge: "Иванов Иван Иванович", article: "333 ГК РФ", year_from: 2020, year_to: 2025,
    });
    assert.equal(payloadBuilt.court, "АС");
    assert.equal(payloadBuilt.judge, "Иванов Иван Иванович");
    assert.equal(payloadBuilt.article, "333 ГК РФ");
    assert.equal(payloadBuilt.year_from, 2020);
    assert.equal(payloadBuilt.year_to, 2025);
    assert.equal(typeof payloadBuilt.get, "undefined", "payload должен быть plain object, не URLSearchParams");

    // Фильтров инстанция/регион в UI нет — проверяем отсутствие (чтобы не было ложной передачи)
    assert(!ids["f-instance"], "в UI нет поля instance (ожидаемо)");
    assert(!ids["f-region"], "в UI нет поля region (ожидаемо)");

    results.push("PASS фильтры/query-параметры и отсутствие ФИО судьи в публичном URL");
  }

  function apiUrlInLocationHasJudge(search) {
    const p = new URLSearchParams(search || "");
    return p.has("judge");
  }

  // 6) Отсутствие рейтингов/оценок судьи в DOM
  {
    const payload = {
      court: "АС города Москвы",
      judge: "Тестовый судья",
      judge_matched: true,
      article: "333 ГК РФ",
      total: 3,
      outcomes: { satisfied: 2, denied: 1, partial: 0, other: 0 },
      appeal: { upheld: 1, overturned: 1, other: 1 },
      motivations: [{ text: "снижение неустойки", count: 3 }],
      items: [
        {
          case_ref: "А40-1/2024", court: "АС города Москвы", judge: "Тестовый судья",
          decision_date: "2024-01-01", instance: "first", outcome: "satisfied",
          summary: "Текст.", quote: "", official: true, source: "Источник", source_url: "https://example.test/1",
        },
      ],
      disclaimer: "Аналитика, а не прогноз исхода.",
    };
    const fetchImpl = async (url) => {
      const u = String(url);
      if (u.includes("/api/health")) return { ok: true, status: 200, text: async () => JSON.stringify({ status: "OK" }) };
      if (u.includes("/api/practice/judge")) return { ok: true, status: 200, text: async () => JSON.stringify(payload) };
      return { ok: false, status: 404, text: async () => JSON.stringify({ detail: "not found" }) };
    };
    const { ids } = await runScenario({
      href: "http://localhost/practice.html?court=АС%20города%20Москвы&article=333%20ГК%20РФ",
      fetchImpl,
    });

    const domText = allText(ids);
    assert(!hasAnyStarOrScoreText(domText), "в DOM не должно быть рейтингов/оценок/звёзд: " + domText.slice(0, 500));
    // Явная проверка на звёзды
    assert(!/[★☆⭐]/.test(domText), "в DOM не должно быть символов звёзд рейтинга");
    // Нет числовых "оценок судьи" в виде рейтинга/баллов
    assert(!/\b\d+\s*\/\s*5\b/.test(domText), "не должно быть оценок вида N/5");
    assert(!/\b\d+[.,]\d+\s*балл/.test(domText.toLowerCase()), "не должно быть балльных оценок");
    results.push("PASS отсутствие рейтингов/оценок судьи в DOM");
  }

  // 7) XSS: данные из API не должны интерпретироваться как HTML
  {
    const xss = '<script>alert("xss")</script><img src=x onerror=alert(1)>';
    const payload = {
      court: "АС <b>Тест</b>",
      judge: "Тестовый судья",
      judge_matched: true,
      article: "333 ГК РФ",
      total: 1,
      outcomes: { satisfied: 1, denied: 0, partial: 0, other: 0 },
      appeal: { upheld: 0, overturned: 0, other: 1 },
      motivations: [{ text: xss, count: 1 }],
      items: [
        {
          case_ref: xss,
          court: "АС <b>Тест</b>",
          judge: "Тестовый судья",
          decision_date: "2024-01-01",
          instance: "first",
          outcome: "satisfied",
          summary: xss,
          quote: xss + " цитата",
          official: true,
          source: "Источник <script>bad</script>",
          source_url: "https://example.test/safe",
        },
      ],
      disclaimer: "Аналитика, а не прогноз исхода. " + xss,
      empty_reason: null,
    };
    const fetchImpl = async (url) => {
      const u = String(url);
      if (u.includes("/api/health")) return { ok: true, status: 200, text: async () => JSON.stringify({ status: "OK" }) };
      if (u.includes("/api/practice/judge")) return { ok: true, status: 200, text: async () => JSON.stringify(payload) };
      return { ok: false, status: 404, text: async () => JSON.stringify({ detail: "not found" }) };
    };
    const { ids } = await runScenario({
      href: "http://localhost/practice.html?court=АС%20Тест&article=333%20ГК%20РФ",
      fetchImpl,
    });

    // В DOM-дереве не должно появиться реальных элементов script/img из данных
    let dangerous = [];
    walk(ids["acts-list"], (n) => {
      if (!n || !n.tagName) return;
      const tag = n.tagName.toUpperCase();
      if (tag === "SCRIPT") dangerous.push("script");
      if (tag === "IMG") dangerous.push("img");
    });
    walk(ids["motivations-list"], (n) => {
      if (!n || !n.tagName) return;
      const tag = n.tagName.toUpperCase();
      if (tag === "SCRIPT") dangerous.push("script-mot");
      if (tag === "IMG") dangerous.push("img-mot");
    });
    assert.deepStrictEqual(dangerous, [], "в DOM не должно быть внедрённых элементов: " + dangerous.join(","));

    // Текст при этом должен отображаться (экранирован как текст)
    const actsText = textOf(ids["acts-list"]);
    assert(actsText.includes("<script>alert(\"xss\")</script>") || actsText.includes('alert("xss")'),
      "XSS-строка должна быть видна как текст, а не исполнена/потеряна");
    const motText = textOf(ids["motivations-list"]);
    assert(motText.includes("alert(\"xss\")"), "мотивировка с XSS должна отображаться как текст");

    // В innerHTML деревьев не должно быть сырых тегов из payload (рендер идёт через textContent/createElement)
    const rawHtmlActs = collectInnerHTML(ids["acts-list"]);
    assert(!rawHtmlActs.includes("<script>alert(\"xss\")</script>"), "innerHTML актов не должен содержать сырой script из payload");
    const rawHtmlMot = collectInnerHTML(ids["motivations-list"]);
    assert(!rawHtmlMot.includes("<script>alert(\"xss\")</script>"), "innerHTML мотиваций не должен содержать сырой script из payload");

    results.push("PASS XSS экранируется (текст, не HTML)");
  }

  function collectInnerHTML(node) {
    // В нашем stub innerHTML хранится только если кто-то ставил напрямую.
    // Также проверяем отсутствие опасных присваиваний через структуру детей.
    let out = String(node.innerHTML || "");
    for (const c of (node.children || [])) out += collectInnerHTML(c);
    return out;
  }

  // 8) Состояние загрузки сбрасывается после ошибки (явный сценарий)
  {
    let rejectNext = true;
    const fetchImpl = async (url) => {
      const u = String(url);
      if (u.includes("/api/health")) return { ok: true, status: 200, text: async () => JSON.stringify({ status: "OK" }) };
      if (u.includes("/api/practice/judge")) {
        if (rejectNext) {
          rejectNext = false;
          return { ok: false, status: 500, text: async () => JSON.stringify({ detail: "boom" }) };
        }
        return {
          ok: true, status: 200,
          text: async () => JSON.stringify({
            court: "АС Москвы", judge: null, judge_matched: false, article: "ст. 333 ГК РФ",
            total: 1,
            outcomes: { satisfied: 1, denied: 0, partial: 0, other: 0 },
            appeal: { upheld: 0, overturned: 0, other: 1 },
            motivations: [],
            items: [{ case_ref: "А40-1/2024", court: "АС Москвы", judge: "", decision_date: "2024-01-01", instance: "first", outcome: "satisfied", summary: "Ок", quote: "", official: true, source: "Источник", source_url: "https://example.test/1" }],
            disclaimer: "Аналитика, а не прогноз исхода.",
          }),
        };
      }
      return { ok: false, status: 404, text: async () => JSON.stringify({ detail: "not found" }) };
    };

    const { ids, calls } = await runScenario({
      href: "http://localhost/practice.html?court=АС%20Москвы&article=333%20ГК%20РФ",
      fetchImpl,
    });

    // После первой (авто) загрузки с ошибкой
    assert(ids["btn-show"].disabled === false, "btn-show должен быть разблокирован после ошибки");
    assert(ids["btn-reset"].disabled === false, "btn-reset должен быть разблокирован после ошибки");
    assert(ids["state"].hidden === false, "показано состояние ошибки");
    assert(ids["state-retry"].hidden === false, "кнопка повтора видна");

    // Повторная загрузка успешна — состояние ошибки уходит
    click(ids["state-retry"]);
    await new Promise((r) => setTimeout(r, 0));
    await new Promise((r) => setTimeout(r, 0));
    assert(ids["results"].hidden === false, "после успешного повтора результаты видны");
    assert(ids["state"].hidden === true, "состояние ошибки скрыто после успеха");
    assert(ids["btn-show"].disabled === false, "btn-show разблокирован после успеха");
    results.push("PASS loading/ошибка сбрасываются и повтор приводит к успеху");
  }

  // 9) Параметры запроса через извлечённую функцию: только выбранные поля
  {
    // Проверка buildPracticePayload: judge не уходит в URL (приватность),
    // а передаётся только в JSON-теле POST.
    const fetchImpl = async (url) => {
      const u = String(url);
      if (u.includes("/api/health")) return { ok: true, status: 200, text: async () => JSON.stringify({ status: "OK" }) };
      if (u.includes("/api/practice/judge")) {
        return { ok: true, status: 200, text: async () => JSON.stringify({ total: 0, outcomes: {}, appeal: {}, motivations: [], items: [], disclaimer: "Аналитика, а не готовое решение." }) };
      }
      return { ok: false, status: 404, text: async () => JSON.stringify({ detail: "not found" }) };
    };
    const { sandbox } = await runScenario({ href: "http://localhost/practice.html", fetchImpl });
    const api = sandbox.__practice;
    const p = api.buildPracticePayload({ court: "АС Г", judge: "", article: "ст. 1102 ГК РФ", year_from: null, year_to: null });
    assert.equal(p.court, "АС Г");
    assert.equal(p.article, "ст. 1102 ГК РФ");
    assert.equal(Object.prototype.hasOwnProperty.call(p, "judge"), false, "пустой judge не должен попадать в payload");
    assert.equal(Object.prototype.hasOwnProperty.call(p, "year_from"), false, "null year_from не должен попадать в payload");
    assert.equal(Object.prototype.hasOwnProperty.call(p, "year_to"), false, "null year_to не должен попадать в payload");
    // Только явные непустые поля.
    const keys = Object.keys(p).sort();
    assert.deepStrictEqual(keys, ["article", "court"], "только ожидаемые непустые поля");
    results.push("PASS buildPracticePayload не включает пустые/лишние поля");
  }

  console.log(results.join("\n"));
  console.log(`Итого: ${results.length} сценариев OK`);
})().catch((err) => {
  console.error("FAIL:", err && err.stack || err);
  process.exit(1);
});
