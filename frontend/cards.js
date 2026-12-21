/* Доска карточек дела: очередь проверки, действия и граф связей.
 *
 * Зависимостей нет — обычный ES2020 и SVG. API уже умеет всё нужное
 * (список, карточка, действия, граф), поэтому страница только показывает
 * данные и переводит коды ответов в понятные фразы. Юридические блокеры
 * (409) формулирует сервер: клиент не пытается их переиграть, а держит
 * карточку открытой и показывает текст блокера рядом с кнопками.
 */

(() => {
  "use strict";

  // База API: при публикации туннелем /courtdraft/app/ запросы обязаны
  // идти в /courtdraft/api/..., иначе уйдут в корень чужого сайта.
  const API = (() => {
    const marker = "/app/";
    const at = window.location.pathname.indexOf(marker);
    return at > 0 ? window.location.pathname.slice(0, at) : "";
  })();

  const STATUSES = [
    { id: "draft", label: "Черновик" },
    { id: "review", label: "На проверке" },
    { id: "confirmed", label: "Подтверждено" },
    { id: "rejected", label: "Отклонено" },
    { id: "linked", label: "Связано" },
    { id: "archived", label: "Архив" },
  ];

  const STATUS_LABELS = Object.fromEntries(STATUSES.map((s) => [s.id, s.label]));

  const STATUS_CHIP = {
    draft: "",
    review: "warn",
    confirmed: "ok",
    rejected: "block",
    linked: "cyan",
    archived: "",
  };

  const STATUS_COLORS = {
    draft: "#8b949e",
    review: "#d9a521",
    confirmed: "#3fb950",
    rejected: "#f85149",
    linked: "#39c5cf",
    archived: "#6e7b8a",
  };

  const TYPE_LABELS = {
    evidence: "??????????????",
    episode: "??????",
    person: "????",
    fact: "????",
    norm: "????? ?????",
    practice: "???????? ????????",
    argument: "????????",
    document: "????????",
    deadline: "????",
    event: "???????",
    claim: "??????????",
    position: "???????",
    task: "??????",
    claim_calc: "?????? ??????????",
    case: "????",
  };

  const PRIORITY_LABELS = {
    blocker: "блокер",
    normal: "обычный",
    low: "низкий",
  };

  // Отношения из спецификации графа: подписи по-русски, коды — как в API.
  const REL_LABELS = {
    supports: "поддерживает",
    contradicts: "противоречит",
    based_on: "основано на",
    produced_by: "получено из",
    blocks: "блокирует",
    closes: "закрывает",
  };

  const SUPPORT_RELS = new Set(["supports", "based_on", "contradicts"]);
  const TOKEN_KEYS = ["courtdraft_token", "courtdraft_access_token", "access_token"];

  const state = {
    cards: [],
    knownCases: new Set(),
    selected: null,
    action: null,
    graphVisible: false,
    graph: null,
    loading: false,
    loadFailed: false,
    search: "",
    updatedAt: null,
    toastTimer: null,
    // Ссылка вида ?card=<id> открывает карточку сразу после загрузки —
    // удобно переслать коллеге конкретный узел, не объясняя, где кликать.
    deepLinkCard: "",
    deepLinkGraph: false,
  };

  // ── Мелкие помощники ────────────────────────────────────────────

  const $ = (id) => document.getElementById(id);

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function svgEl(tag, attrs) {
    const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [key, value] of Object.entries(attrs || {})) {
      node.setAttribute(key, String(value));
    }
    return node;
  }

  function statusLabel(status) {
    return STATUS_LABELS[status] || status || "—";
  }

  function typeLabel(type) {
    return TYPE_LABELS[type] || type || "—";
  }

  function relLabel(rel) {
    return REL_LABELS[rel] || rel || "";
  }

  function clip(text, limit) {
    const value = String(text || "");
    return value.length > limit ? `${value.slice(0, limit - 1)}…` : value;
  }

  function firstString(...values) {
    for (const value of values) {
      if (typeof value === "string" && value.trim()) return value.trim();
      if (typeof value === "number" && Number.isFinite(value)) return String(value);
    }
    return "";
  }

  function refInfo(ref) {
    if (typeof ref === "string") {
      const text = ref.trim();
      return { doc: text || "???????? ?? ??????", meta: "", quote: "" };
    }
    const data = ref && typeof ref === "object" ? ref : {};
    const doc = firstString(
      data.document,
      data.doc,
      data.file,
      data.filename,
      data.title,
      data.name,
      data.document_id,
      data.doc_id
    );
    const parts = [];
    const page = firstString(data.page, data.page_number);
    if (page) parts.push(`???. ${page}`);
    const paragraph = firstString(data.paragraph, data.paragraph_number, data.para);
    if (paragraph) parts.push(`???. ${paragraph}`);
    const anchor = firstString(data.anchor, data.chunk_id, data.chunk, data.span_id, data.evidence_id);
    if (anchor) parts.push(`???????? ${anchor}`);
    const quote = firstString(data.quote, data.text, data.snippet, data.excerpt, data.fragment);
    return {
      doc: doc || "???????? ?? ??????",
      meta: parts.join(" ? "),
      quote,
    };
  }

  function sourceRefsNode(refs) {
    const list = Array.isArray(refs) ? refs : [];
    if (!list.length) {
      return el("p", "muted", "???????? ?? ??????. ??? ????????? ???????? ?????? ???????????.");
    }
    const container = el("div");
    list.forEach((ref) => {
      const info = refInfo(ref);
      const item = el("div", "ref-item");
      item.style.marginBottom = "8px";
      const head = el("div");
      head.append(el("strong", null, info.doc));
      if (info.meta) {
        head.append(document.createTextNode(` (${info.meta})`));
      }
      item.append(head);
      if (info.quote) {
        item.append(el("div", "muted", `??????: ${info.quote}`));
      } else {
        item.append(el("div", "muted", "??????: ?? ???????"));
      }
      container.append(item);
    });
    return container;
  }

  function formatDate(value) {
    if (!value) return "—";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return String(value);
    return date.toLocaleString("ru-RU", {
      day: "2-digit",
      month: "2-digit",
      year: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  }

  function formatTime(value) {
    if (!value) return "";
    return new Date(value).toLocaleTimeString("ru-RU", {
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    });
  }

  function countNeeds(card) {
    return Array.isArray(card.needs_check) ? card.needs_check.length : 0;
  }

  function compareCards(a, b) {
    const aNeeds = countNeeds(a) ? 0 : 1;
    const bNeeds = countNeeds(b) ? 0 : 1;
    if (aNeeds !== bNeeds) return aNeeds - bNeeds;
    const aBlock = a.priority === "blocker" ? 0 : 1;
    const bBlock = b.priority === "blocker" ? 0 : 1;
    if (aBlock !== bBlock) return aBlock - bBlock;
    const aTime = new Date(a.created || 0).getTime() || 0;
    const bTime = new Date(b.created || 0).getTime() || 0;
    return aTime - bTime;
  }

  // ── Запросы ─────────────────────────────────────────────────────

  function readToken() {
    for (const store of [window.sessionStorage, window.localStorage]) {
      for (const key of TOKEN_KEYS) {
        try {
          const value = store.getItem(key);
          if (value && value.trim()) return value.trim();
        } catch {
          // Приватный режим может запрещать хранилище — это не повод падать.
        }
      }
    }
    return "";
  }

  function authHeaders() {
    const token = readToken();
    return token ? { Authorization: `Bearer ${token}` } : {};
  }

  class ApiError extends Error {
    constructor(status, detail) {
      super(detail);
      this.status = status;
      this.detail = detail;
    }
  }

  function formatDetail(detail, status) {
    if (typeof detail === "string" && detail.trim()) return detail;
    if (Array.isArray(detail)) {
      const parts = detail.map((item) => {
        const loc = Array.isArray(item && item.loc)
          ? item.loc.filter((part) => part !== "body").join(".")
          : "";
        const msg = (item && item.msg) || "некорректное значение";
        return loc ? `${loc}: ${msg}` : msg;
      });
      if (parts.length) return parts.join("; ");
    }
    if (detail && typeof detail === "object") return JSON.stringify(detail);
    return status ? `Сервер ответил ошибкой ${status}.` : "Ошибка запроса.";
  }

  function describeError(err) {
    if (err instanceof ApiError) {
      if (err.status === 401) {
        return "Сервер требует токен доступа (AUTH_MODE=local). Нажмите «Ключ» и вставьте токен.";
      }
      if (err.status === 503) return err.detail;
      return err.detail;
    }
    return err && err.message ? err.message : "Неизвестная ошибка.";
  }

  async function request(path, options = {}) {
    const method = (options.method || "GET").toUpperCase();
    const headers = {
      "Content-Type": "application/json",
      ...authHeaders(),
      ...(options.headers || {}),
    };
    let response = null;
    let lastError = null;

    // Повторяем только чтение: повтор POST мог бы создать второй документ.
    const attempts = method === "GET" ? 2 : 1;
    for (let attempt = 1; attempt <= attempts; attempt += 1) {
      try {
        response = await fetch(API + path, { ...options, headers });
        lastError = null;
        break;
      } catch (err) {
        lastError = err;
        if (attempt < attempts) {
          await new Promise((resolve) => window.setTimeout(resolve, 350));
        }
      }
    }

    if (!response) {
      throw new ApiError(
        0,
        lastError
          ? "Нет связи с программой. Проверьте, что она запущена, и обновите страницу."
          : "Нет связи с программой."
      );
    }

    const text = await response.text();
    let body = null;
    if (text) {
      try {
        body = JSON.parse(text);
      } catch {
        body = null;
      }
    }

    if (!response.ok) {
      const detail = body && Object.prototype.hasOwnProperty.call(body, "detail")
        ? body.detail
        : "";
      throw new ApiError(response.status, formatDetail(detail, response.status));
    }
    return body;
  }

  // ── Связь ───────────────────────────────────────────────────────

  async function checkHealth() {
    try {
      const response = await fetch(API + "/api/health", {
        headers: authHeaders(),
      });
      const body = await response.json().catch(() => null);
      const status = body && body.status ? String(body.status) : "";
      if (response.ok && status !== "ERROR") {
        $("health-dot").classList.remove("off");
        $("health").textContent =
          status === "DEGRADED" ? "работает с ограничениями" : "программа готова";
        return;
      }
      throw new Error(status || String(response.status));
    } catch {
      $("health-dot").classList.add("off");
      $("health").textContent = "нет связи";
    }
  }

  // ── Доска ───────────────────────────────────────────────────────

  function matchesSearch(card, query) {
    if (!query) return true;
    const title = String(card.title || "").toLowerCase();
    const id = String(card.id || "").toLowerCase();
    return title.includes(query) || id.includes(query);
  }

  function columnEl(status, items) {
    const column = el("section", `col col-${status.id}`);
    const head = el("div", "col-head");
    head.append(el("span", "col-dot"));
    head.append(el("h2", null, status.label));
    head.append(el("span", "count", items.length));
    head.title = `${status.label}: ${items.length}`;

    const body = el("div", "col-body");
    if (!items.length) {
      body.append(el("p", "empty", "Пусто"));
    } else {
      for (const card of items) body.append(cardEl(card));
    }

    column.append(head, body);
    return column;
  }

  function cardEl(card) {
    const node = el("article", "card" + (countNeeds(card) ? " needs" : ""));
    node.tabIndex = 0;
    node.setAttribute("role", "button");
    node.setAttribute("aria-label", `Открыть карточку: ${card.title || card.id}`);
    node.dataset.id = card.id;

    const top = el("div", "card-top");
    top.append(el("span", "type", typeLabel(card.type)));
    top.append(
      el(
        "span",
        `priority p-${card.priority || "normal"}`,
        PRIORITY_LABELS[card.priority] || card.priority || "обычный"
      )
    );

    node.append(top);
    node.append(el("h3", "card-title", card.title || "(без заголовка)"));

    const refs = Array.isArray(card.source_refs) ? card.source_refs : [];
    const meta = el("div", "card-meta");
    meta.append(
      el("span", "chip", card.domain === "criminal" ? "уголовное" : "гражданское")
    );
    meta.append(el("span", "chip", `v${card.version}`));
    if (!refs.length) {
      meta.append(el("span", "chip warn", "???????? ?? ??????"));
    }
    if (countNeeds(card)) {
      meta.append(
        el("span", "chip warn", `⚠ проверить: ${countNeeds(card)}`)
      );
    }
    if (card.confidence !== null && card.confidence !== undefined) {
      meta.append(
        el("span", "chip", `${Math.round(Number(card.confidence) * 100)} %`)
      );
    }
    node.append(meta);

    const foot = el("div", "card-foot");
    foot.append(el("span", null, clip(card.case_id, 22)));
    foot.append(el("span", null, clip(card.id, 22)));
    node.append(foot);

    const open = () => openCard(card.id);
    node.addEventListener("click", open);
    node.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        open();
      }
    });
    return node;
  }

  function renderBoard() {
    const board = $("board");
    board.textContent = "";
    const query = state.search.trim().toLowerCase();
    const visible = state.cards
      .filter((card) => matchesSearch(card, query))
      .slice()
      .sort(compareCards);

    if (!state.cards.length) {
      const empty = el("div", "board-empty");
      empty.append(
        el(
          "strong",
          null,
          state.loadFailed ? "Не удалось загрузить карточки" : "Карточек пока нет"
        )
      );
      empty.append(
        el(
          "span",
          null,
          state.loadFailed
            ? "Проверьте связь с программой и нажмите «Обновить»."
            : "Создайте первую кнопкой «＋ Карточка» или загрузите материалы дела на главной странице."
        )
      );
      board.append(empty);
    } else {
      for (const status of STATUSES) {
        const items = visible.filter((card) => card.status === status.id);
        board.append(columnEl(status, items));
      }
    }
    updateSummary(visible);
  }

  function updateSummary(visible) {
    const total = state.cards.length;
    const needs = visible.filter((card) => countNeeds(card)).length;
    const blockers = visible.filter((card) => card.priority === "blocker").length;
    const parts = [];

    if (!total) {
      parts.push(state.loadFailed ? "Данные не получены" : "Карточек нет");
    } else {
      parts.push(`Показано ${visible.length} из ${total}`);
      parts.push(`требуют проверки: ${needs}`);
      parts.push(`блокеров: ${blockers}`);
      if (visible.length !== total) parts.push("поиск сузил выборку");
    }
    if (state.updatedAt) parts.push(`обновлено в ${formatTime(state.updatedAt)}`);
    $("board-summary").textContent = parts.join(" · ");
  }

  function renderCaseOptions() {
    const list = $("case-options");
    list.textContent = "";
    for (const caseId of Array.from(state.knownCases).sort()) {
      const option = document.createElement("option");
      option.value = caseId;
      list.append(option);
    }
  }

  // ── Сообщения ───────────────────────────────────────────────────

  function showBoardAlert(title, text, kind = "error") {
    const box = $("board-alert");
    box.hidden = false;
    box.className = `alert ${kind}`;
    box.textContent = "";
    box.append(el("strong", null, title), el("p", null, text));
  }

  function clearBoardAlert() {
    const box = $("board-alert");
    box.hidden = true;
    box.textContent = "";
  }

  function showDrawerAlert(title, text, kind = "error") {
    const box = $("drawer-alert");
    box.hidden = false;
    box.className = `alert ${kind}`;
    box.textContent = "";
    box.append(el("strong", null, title), el("p", null, text));
  }

  function clearDrawerAlert() {
    const box = $("drawer-alert");
    box.hidden = true;
    box.textContent = "";
  }

  function notify(text, kind = "") {
    const box = $("toast");
    box.textContent = text;
    box.className = `toast${kind ? ` ${kind}` : ""}`;
    box.hidden = false;
    if (state.toastTimer) window.clearTimeout(state.toastTimer);
    state.toastTimer = window.setTimeout(() => {
      box.hidden = true;
    }, 4200);
  }

  // ── Загрузка очереди ────────────────────────────────────────────

  function setLoading(flag) {
    const button = $("btn-refresh");
    button.disabled = flag;
    button.textContent = flag ? "Обновление…" : "Обновить";
  }

  function syncUrl() {
    const params = new URLSearchParams();
    const caseId = $("f-case").value.trim();
    const type = $("f-type").value;
    const domain = $("f-domain").value;
    if (caseId) params.set("case_id", caseId);
    if (type) params.set("type", type);
    if (domain) params.set("domain", domain);
    const query = params.toString();
    const url = `${window.location.pathname}${query ? `?${query}` : ""}`;
    window.history.replaceState(null, "", url);
  }

  async function load() {
    if (state.loading) return;
    state.loading = true;
    setLoading(true);
    clearBoardAlert();

    const params = new URLSearchParams();
    const caseId = $("f-case").value.trim();
    const type = $("f-type").value;
    const domain = $("f-domain").value;
    if (caseId) params.set("case_id", caseId);
    if (type) params.set("type", type);
    if (domain) params.set("domain", domain);
    const query = params.toString();

    try {
      const cards = await request(`/api/cards${query ? `?${query}` : ""}`);
      state.cards = Array.isArray(cards) ? cards : [];
      state.loadFailed = false;
      state.updatedAt = new Date();
      for (const card of state.cards) {
        if (card.case_id) state.knownCases.add(card.case_id);
      }
      renderCaseOptions();
      syncUrl();

      if (state.selected) {
        const fresh = state.cards.find((card) => card.id === state.selected.id);
        if (fresh) {
          state.selected = fresh;
          if (!$("drawer").hidden) renderDrawer();
        } else if (!$("drawer").hidden) {
          closeDrawer();
          notify("Карточка больше не попадает под выбранные фильтры.", "warn");
        }
      }

      renderBoard();
      if (state.deepLinkCard) {
        const cardId = state.deepLinkCard;
        const withGraph = state.deepLinkGraph;
        state.deepLinkCard = "";
        state.deepLinkGraph = false;
        openCard(cardId, { graph: withGraph });
      }
      checkHealth();
    } catch (err) {
      state.loadFailed = true;
      renderBoard();
      const hint =
        err instanceof ApiError && err.status === 401
          ? "Нажмите «Ключ» и вставьте токен доступа."
          : "Проверьте, что служба запущена, и повторите.";
      showBoardAlert("Не удалось загрузить карточки", `${describeError(err)} ${hint}`, "error");
    } finally {
      state.loading = false;
      setLoading(false);
    }
  }

  // ── Панель карточки ─────────────────────────────────────────────

  async function openCard(id, options = {}) {
    if (!id) return;
    clearDrawerAlert();
    try {
      const card = await request(`/api/cards/${encodeURIComponent(id)}`);
      state.selected = card;
      state.action = null;
      state.graphVisible = Boolean(options.graph);
      state.graph = null;
      renderDrawer();
      $("drawer").hidden = false;
      document.body.style.overflow = "hidden";
      window.setTimeout(() => $("drawer-close").focus(), 30);
    } catch (err) {
      notify(
        err instanceof ApiError && err.status === 404
          ? "Карточка не найдена — возможно, её уже удалили."
          : `Не удалось открыть карточку. ${describeError(err)}`,
        "error"
      );
    }
  }

  function closeDrawer() {
    $("drawer").hidden = true;
    $("drawer").classList.remove("graph-wide");
    document.body.style.overflow = "";
    state.selected = null;
    state.action = null;
    state.graphVisible = false;
    state.graph = null;
    clearDrawerAlert();
  }

  function likelyBlockers(card) {
    const reasons = [];
    if (!Array.isArray(card.source_refs) || !card.source_refs.length) {
      reasons.push("нет ссылок на источники (source_refs)");
    }
    if (countNeeds(card)) {
      reasons.push(`остались непроверенные пункты: ${countNeeds(card)}`);
    }
    if (card.type === "argument") {
      const supportLinks = (card.links || []).filter((link) =>
        SUPPORT_RELS.has(String(link.rel || ""))
      );
      if (!supportLinks.length) {
        reasons.push("у аргумента нет карточек-источников supports/based_on/contradicts");
      }
    }
    return reasons;
  }

  function chip(text, kind = "") {
    return el("span", `chip${kind ? ` ${kind}` : ""}`, text);
  }

  function section(title, content) {
    const node = el("section", "section");
    node.append(el("h4", null, title));
    if (typeof content === "string") {
      node.append(el("p", "muted", content));
    } else if (content) {
      node.append(content);
    }
    return node;
  }

  function preJson(value, emptyText) {
    if (value === null || value === undefined) return el("p", "muted", emptyText);
    if (Array.isArray(value) && !value.length) return el("p", "muted", emptyText);
    if (typeof value === "object" && !Array.isArray(value) && !Object.keys(value).length) {
      return el("p", "muted", emptyText);
    }
    return el("pre", null, JSON.stringify(value, null, 2));
  }

  function renderDrawer() {
    const card = state.selected;
    if (!card) return;

    $("drawer-title").textContent = card.title || "(без заголовка)";
    $("drawer-id").textContent =
      `${card.id} · дело ${card.case_id} · версия ${card.version}`;
    $("drawer").classList.toggle("graph-wide", state.graphVisible);

    const body = $("drawer-body");
    body.textContent = "";

    const chips = el("div", "meta-chips");
    chips.append(chip(statusLabel(card.status), STATUS_CHIP[card.status] || ""));
    chips.append(chip(typeLabel(card.type)));
    chips.append(chip(card.domain === "criminal" ? "уголовный" : "гражданский"));
    if (card.priority === "blocker") chips.append(chip("блокер", "block"));
    if (card.confidence !== null && card.confidence !== undefined) {
      chips.append(chip(`уверенность ${Math.round(Number(card.confidence) * 100)} %`));
    }
    chips.append(chip(`создана ${formatDate(card.created)}`));
    chips.append(chip(`изменена ${formatDate(card.updated)}`));
    body.append(chips);

    body.append(actionsSection(card));
    if (state.action) body.append(actionForm(card));

    body.append(
      section(
        "Данные карточки (data)",
        preJson(card.data, "Данные не заполнены.")
      )
    );

    body.append(
      section("????????? (source_refs)", sourceRefsNode(card.source_refs))
    );

    const flags = el("div");
    if (countNeeds(card)) {
      const list = el("ul", "flags");
      for (const text of card.needs_check) {
        list.append(el("li", null, `⚠ ${text}`));
      }
      flags.append(list);
    } else {
      flags.append(el("p", "muted", "Непроверенных пунктов нет."));
    }
    body.append(section("Что требует проверки (needs_check)", flags));

    body.append(linksSection(card));
    body.append(historySection(card));
    body.append(graphSection());

    if (state.graphVisible) loadGraph();
  }

  function actionsSection(card) {
    const node = el("section", "section");
    node.append(el("h4", null, "Действия"));

    const actions = el("div", "actions");
    const confirm = el("button", "btn primary", "Принять");
    confirm.type = "button";
    confirm.dataset.confirm = "1";
    confirm.title = "Подтвердить карточку. Сервер проверит источники и пункты проверки.";
    if (card.status === "confirmed") {
      confirm.disabled = true;
      confirm.textContent = "Уже подтверждена";
    } else {
      confirm.addEventListener("click", () =>
        act("confirm", {}, "Карточка подтверждена")
      );
    }

    const edit = el("button", "btn", "Править");
    edit.type = "button";
    edit.title = "Изменить заголовок, данные, источники и пункты проверки";
    edit.addEventListener("click", () => setAction("edit"));

    const reject = el("button", "btn danger", "Отклонить");
    reject.type = "button";
    reject.title = "Отклонить карточку с обязательной причиной";
    reject.addEventListener("click", () => setAction("reject"));

    const link = el("button", "btn", "Привязать");
    link.type = "button";
    link.title = "Добавить связь с другой карточкой";
    link.addEventListener("click", () => setAction("link"));

    const flag = el("button", "btn warn", "Проверить");
    flag.type = "button";
    flag.title = "Добавить пункт в needs_check";
    flag.addEventListener("click", () => setAction("flag"));

    actions.append(confirm, edit, reject, link, flag);
    node.append(actions);

    const blockers = likelyBlockers(card);
    if (card.status === "confirmed") {
      node.append(
        el(
          "p",
          "hint ok",
          "Карточка подтверждена человеком. Правка создаст новую версию и не отменяет проверку."
        )
      );
    } else if (blockers.length) {
      node.append(
        el(
          "p",
          "hint warn",
          `Подтверждение может быть заблокировано: ${blockers.join("; ")}. `
            + "Точную причину сервер сообщит при нажатии «Принять»."
        )
      );
    }
    return node;
  }

  function setAction(name) {
    state.action = state.action === name ? null : name;
    clearDrawerAlert();
    renderDrawer();
  }

  function labeled(text, control) {
    const label = el("label");
    label.append(text, control);
    return label;
  }

  function textarea(value, rows) {
    const node = document.createElement("textarea");
    node.rows = rows;
    node.value = value;
    return node;
  }

  function parseObject(text, field) {
    const value = String(text || "").trim();
    if (!value) return {};
    let parsed;
    try {
      parsed = JSON.parse(value);
    } catch (err) {
      throw new Error(`«${field}»: некорректный JSON — ${err.message}`);
    }
    if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) {
      throw new Error(`«${field}»: нужен JSON-объект вида {...}`);
    }
    return parsed;
  }

  function parseObjectArray(text, field) {
    const value = String(text || "").trim();
    if (!value) return [];
    let parsed;
    try {
      parsed = JSON.parse(value);
    } catch (err) {
      throw new Error(`«${field}»: некорректный JSON — ${err.message}`);
    }
    if (!Array.isArray(parsed)) {
      throw new Error(`«${field}»: нужен JSON-массив объектов [{...}]`);
    }
    for (const item of parsed) {
      if (item === null || typeof item !== "object" || Array.isArray(item)) {
        throw new Error(`«${field}»: каждый элемент должен быть объектом {...}`);
      }
    }
    return parsed;
  }

  function actionForm(card) {
    const wrap = el("div", "action-form");
    const error = el("p", "form-error");
    error.hidden = true;
    const showError = (message) => {
      error.textContent = message;
      error.hidden = false;
    };

    const cancel = el("button", "btn ghost", "Отмена");
    cancel.type = "button";
    cancel.addEventListener("click", () => {
      state.action = null;
      renderDrawer();
    });

    const row = (...buttons) => {
      const line = el("div", "row");
      line.append(...buttons);
      return line;
    };

    if (state.action === "edit") {
      wrap.append(el("h5", null, "Правка карточки"));
      const title = document.createElement("input");
      title.type = "text";
      title.maxLength = 500;
      title.value = card.title || "";

      const data = textarea(JSON.stringify(card.data || {}, null, 2), 7);
      const refs = textarea(JSON.stringify(card.source_refs || [], null, 2), 5);
      const needs = textarea((card.needs_check || []).join("\n"), 3);

      const save = el("button", "btn primary", "Сохранить новую версию");
      save.type = "button";
      save.addEventListener("click", () => {
        let parsedData;
        let parsedRefs;
        try {
          parsedData = parseObject(data.value, "data");
          parsedRefs = parseObjectArray(refs.value, "source_refs");
        } catch (err) {
          showError(err.message);
          return;
        }
        const payload = {
          title: title.value.trim(),
          data: parsedData,
          source_refs: parsedRefs,
          needs_check: needs.value
            .split(/\r?\n/)
            .map((line) => line.trim())
            .filter(Boolean),
        };
        act("edit", payload, "Изменения сохранены новой версией");
      });

      wrap.append(
        labeled("Заголовок", title),
        labeled("data — JSON-объект", data),
        labeled("source_refs — JSON-массив объектов", refs),
        labeled("needs_check — по одному пункту в строке", needs),
        error,
        row(cancel, save)
      );
      return wrap;
    }

    if (state.action === "reject") {
      wrap.append(el("h5", null, "Отклонение карточки"));
      const reason = textarea("", 3);
      reason.placeholder = "Причина отклонения — попадёт в историю карточки";

      const go = el("button", "btn danger", "Отклонить карточку");
      go.type = "button";
      go.addEventListener("click", () => {
        const text = reason.value.trim();
        if (!text) {
          showError("Причина обязательна: без неё сервер отклонит запрос.");
          return;
        }
        act("reject", { reason: text }, "Карточка отклонена");
      });

      wrap.append(labeled("Причина", reason), error, row(cancel, go));
      return wrap;
    }

    if (state.action === "link") {
      wrap.append(el("h5", null, "Связь с другой карточкой"));

      const to = document.createElement("input");
      to.type = "text";
      to.placeholder = "id карточки-соседа";
      to.setAttribute("list", "card-options");

      const options = document.createElement("datalist");
      options.id = "card-options";
      for (const other of state.cards) {
        if (other.id === card.id) continue;
        const option = document.createElement("option");
        option.value = other.id;
        option.label = clip(other.title || typeLabel(other.type), 80);
        options.append(option);
      }

      const rel = document.createElement("select");
      for (const [value, label] of Object.entries(REL_LABELS)) {
        const option = document.createElement("option");
        option.value = value;
        option.textContent = `${label} (${value})`;
        rel.append(option);
      }

      const go = el("button", "btn primary", "Добавить связь");
      go.type = "button";
      go.addEventListener("click", () => {
        const target = to.value.trim();
        if (!target) {
          showError("Укажите id карточки, с которой связываем.");
          return;
        }
        if (target === card.id) {
          showError("Нельзя связать карточку с самой собой.");
          return;
        }
        act("link", { to: target, rel: rel.value }, "Связь добавлена");
      });

      wrap.append(
        labeled("Куда (id карточки)", to),
        options,
        labeled("Отношение", rel),
        error,
        row(cancel, go)
      );
      return wrap;
    }

    if (state.action === "flag") {
      wrap.append(el("h5", null, "Пометить для проверки"));
      const text = textarea("", 2);
      text.placeholder = "Что именно нужно проверить";

      const go = el("button", "btn warn", "Пометить на проверку");
      go.type = "button";
      go.addEventListener("click", () => {
        const value = text.value.trim();
        if (!value) {
          showError("Опишите, что нужно проверить.");
          return;
        }
        act("flag", { needs_check: [value] }, "Карточка помечена на проверку");
      });

      wrap.append(labeled("Текст проверки", text), error, row(cancel, go));
      return wrap;
    }

    return wrap;
  }

  function linksSection(card) {
    const links = Array.isArray(card.links) ? card.links : [];
    if (!links.length) {
      return section(
        "Связи (links)",
        "Связей нет. Добавьте их кнопкой «Привязать» или посмотрите граф."
      );
    }
    const list = el("ul", "links");
    for (const link of links) {
      const to = String(link.to || "");
      const rel = String(link.rel || "");
      const item = el("li");
      const button = el("button", "link-row");
      button.type = "button";
      button.title = "Открыть карточку-соседа";
      button.append(
        el("span", "rel", relLabel(rel) || "связь"),
        el("span", "to", to || "(без id)")
      );
      if (to) button.addEventListener("click", () => openCard(to));
      item.append(button);
      list.append(item);
    }
    return section("Связи (links)", list);
  }

  function historySection(card) {
    const history = Array.isArray(card.history) ? card.history.slice().reverse() : [];
    if (!history.length) {
      return section("История (history)", "Записей пока нет.");
    }
    const list = el("ul", "history");
    for (const entry of history) {
      const item = el("li");
      item.append(el("div", "when", formatDate(entry.ts)));
      item.append(el("div", "what", entry.what || "—"));
      item.append(el("div", "who", entry.who ? `кто: ${entry.who}` : ""));
      list.append(item);
    }
    return section("История (history)", list);
  }

  function graphSection() {
    const node = el("section", "section");
    const head = el("div", "graph-head");
    head.append(el("h4", null, "Граф связей"));

    const toggle = el(
      "button",
      "btn ghost",
      state.graphVisible ? "Скрыть граф" : "Показать граф"
    );
    toggle.type = "button";
    toggle.addEventListener("click", () => {
      state.graphVisible = !state.graphVisible;
      renderDrawer();
    });
    head.append(toggle);
    node.append(head);

    const box = el("div", "graph-box");
    box.id = "graph-box";
    if (state.graphVisible) {
      box.append(el("p", "muted", "Строим граф…"));
    } else {
      box.hidden = true;
    }
    node.append(box);
    return node;
  }

  // ── Граф (SVG без библиотек) ────────────────────────────────────

  let markerSeq = 0;

  // Геометрия схемы: центр и две колонки соседей. Ширина с запасом под
  // подписи связей («поддерживает», «противоречит»), поэтому при открытом
  // графе панель карточки расширяется.
  const GRAPH = { width: 1060, nodeW: 250, nodeH: 62, gap: 18 };

  function buildGraphSvg(graph) {
    const center = graph.card;
    const incoming = [];
    const outgoing = [];
    const seen = new Set([center.id]);

    const push = (target, card) => {
      if (!card || !card.id || seen.has(card.id)) return;
      seen.add(card.id);
      target.push(card);
    };
    for (const card of graph.outgoing || []) push(outgoing, card);
    for (const card of graph.incoming || []) push(incoming, card);

    const edges = (graph.edges || []).filter((edge) => edge && edge.from && edge.to);
    const placeholder = (id) => ({
      id,
      title: "карточка не найдена",
      type: "",
      status: "",
      priority: "",
    });
    for (const edge of edges) {
      if (edge.from !== center.id && !seen.has(edge.from)) {
        seen.add(edge.from);
        incoming.push(placeholder(edge.from));
      }
      if (edge.to !== center.id && !seen.has(edge.to)) {
        seen.add(edge.to);
        outgoing.push(placeholder(edge.to));
      }
    }

    const W = GRAPH.width;
    const NODE_W = GRAPH.nodeW;
    const NODE_H = GRAPH.nodeH;
    const GAP = GRAPH.gap;
    const rows = Math.max(incoming.length, outgoing.length, 1);
    const H = Math.max(240, rows * (NODE_H + GAP) + 40);
    const yFor = (index, count) =>
      (H - count * (NODE_H + GAP)) / 2 + index * (NODE_H + GAP);

    // Если соседей только с одной стороны, центрируем всю схему, а не
    // оставляем пустую половину холста: у одиночной связи узел должен
    // стоять в середине, как в n8n.
    const hasIncoming = incoming.length > 0;
    const hasOutgoing = outgoing.length > 0;
    let centerX;
    let leftX = 16;
    let rightX = W - NODE_W - 16;
    if (hasIncoming && hasOutgoing) {
      centerX = (W - NODE_W) / 2;
    } else if (hasOutgoing) {
      const span = NODE_W * 2 + 240;
      const start = (W - span) / 2;
      centerX = start;
      rightX = start + NODE_W + 240;
    } else if (hasIncoming) {
      const span = NODE_W * 2 + 240;
      const start = (W - span) / 2;
      leftX = start;
      centerX = start + NODE_W + 240;
    } else {
      centerX = (W - NODE_W) / 2;
    }

    const positions = new Map();
    positions.set(center.id, { x: centerX, y: H / 2 - NODE_H / 2 });
    incoming.forEach((card, index) => {
      positions.set(card.id, { x: leftX, y: yFor(index, incoming.length) });
    });
    outgoing.forEach((card, index) => {
      positions.set(card.id, { x: rightX, y: yFor(index, outgoing.length) });
    });

    markerSeq += 1;
    const markerId = `g-arrow-${markerSeq}`;

    const svg = svgEl("svg", {
      viewBox: `0 0 ${W} ${H}`,
      preserveAspectRatio: "xMidYMid meet",
      role: "img",
      "aria-label": "Граф связей карточки",
    });

    const defs = svgEl("defs");
    const marker = svgEl("marker", {
      id: markerId,
      markerWidth: 10,
      markerHeight: 8,
      refX: 9,
      refY: 4,
      orient: "auto",
      markerUnits: "strokeWidth",
    });
    marker.append(svgEl("path", { d: "M 0 0 L 10 4 L 0 8 z", fill: "#4a5c70" }));
    defs.append(marker);
    svg.append(defs);

    for (const edge of edges) {
      const from = positions.get(edge.from);
      const to = positions.get(edge.to);
      if (!from || !to) continue;
      drawEdge(svg, from, to, edge.rel, markerId);
    }

    for (const card of incoming) {
      const position = positions.get(card.id);
      if (position) svg.append(graphNode(card, position, false));
    }
    for (const card of outgoing) {
      const position = positions.get(card.id);
      if (position) svg.append(graphNode(card, position, false));
    }
    const centerPosition = positions.get(center.id);
    if (centerPosition) svg.append(graphNode(center, centerPosition, true));

    return svg;
  }

  function drawEdge(svg, from, to, rel, markerId) {
    const fromCenter = from.x + GRAPH.nodeW / 2;
    const toCenter = to.x + GRAPH.nodeW / 2;
    const leftToRight = fromCenter <= toCenter;
    const startX = leftToRight ? from.x + GRAPH.nodeW : from.x;
    const endX = leftToRight ? to.x : to.x + GRAPH.nodeW;
    const startY = from.y + GRAPH.nodeH / 2;
    const endY = to.y + GRAPH.nodeH / 2;
    const dx = Math.max(30, Math.abs(endX - startX) * 0.4);
    const sign = endX >= startX ? 1 : -1;
    const path = svgEl("path", {
      d:
        `M ${startX} ${startY} C ${startX + sign * dx} ${startY}, `
        + `${endX - sign * dx} ${endY}, ${endX} ${endY}`,
      class: "edge",
      "marker-end": `url(#${markerId})`,
    });
    svg.append(path);

    const label = relLabel(rel);
    if (!label) return;
    const midX =
      (startX + 3 * (startX + sign * dx) + 3 * (endX - sign * dx) + endX) / 8;
    const midY = (startY + endY) / 2;
    const width = Math.max(36, label.length * 6.2 + 12);
    svg.append(
      svgEl("rect", {
        x: midX - width / 2,
        y: midY - 9,
        width,
        height: 18,
        rx: 4,
        class: "edge-bg",
      })
    );
    const text = svgEl("text", {
      x: midX,
      y: midY + 3.5,
      class: "edge-label",
      "text-anchor": "middle",
    });
    text.textContent = label;
    svg.append(text);
  }

  function graphNode(card, position, isCenter) {
    const group = svgEl("g", {
      class: `gnode${isCenter ? " center" : ""}`,
      transform: `translate(${position.x}, ${position.y})`,
      tabindex: "0",
      role: "button",
    });
    group.setAttribute("aria-label", `Карточка ${card.title || card.id}`);

    group.append(svgEl("rect", { width: GRAPH.nodeW, height: GRAPH.nodeH, rx: 10, ry: 10 }));
    group.append(
      svgEl("circle", {
        cx: 15,
        cy: 21,
        r: 4.5,
        fill: STATUS_COLORS[card.status] || "#8b949e",
      })
    );

    const title = svgEl("text", { x: 27, y: 24, class: "gtitle" });
    title.textContent = clip(card.title || card.id, 32);
    group.append(title);

    const metaText = [
      typeLabel(card.type),
      statusLabel(card.status),
      card.priority === "blocker" ? "блокер" : "",
      card.version ? `v${card.version}` : "",
    ]
      .filter(Boolean)
      .join(" · ");
    const meta = svgEl("text", { x: 15, y: 45, class: "gmeta" });
    meta.textContent = clip(metaText, 58);
    group.append(meta);

    if (card.id) {
      group.addEventListener("click", () => openCard(card.id));
      group.addEventListener("keydown", (event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          openCard(card.id);
        }
      });
    }
    return group;
  }

  async function loadGraph() {
    const box = $("graph-box");
    if (!box || !state.selected) return;
    box.hidden = false;
    box.textContent = "";
    box.append(el("p", "muted", "Строим граф…"));

    const cardId = state.selected.id;
    try {
      const graph = await request(`/api/cards/${encodeURIComponent(cardId)}/graph`);
      state.graph = graph;
      box.textContent = "";
      box.append(buildGraphSvg(graph));
      const edgeCount = (graph.edges || []).length;
      if (!edgeCount) {
        box.append(
          el(
            "p",
            "muted small",
            "Связей пока нет — добавьте их кнопкой «Привязать»."
          )
        );
      }
    } catch (err) {
      box.textContent = "";
      box.append(
        el("p", "muted small", `Не удалось загрузить граф. ${describeError(err)}`)
      );
    }
  }

  // ── Действия ────────────────────────────────────────────────────

  function setDrawerBusy(flag) {
    const root = document.querySelector(".drawer-card");
    if (!root) return;
    root.setAttribute("aria-busy", flag ? "true" : "false");
    root.querySelectorAll("button, input, textarea, select").forEach((control) => {
      control.disabled = flag;
    });
    if (!flag && state.selected && state.selected.status === "confirmed") {
      const confirmed = root.querySelector('[data-confirm="1"]');
      if (confirmed) {
        confirmed.disabled = true;
        confirmed.textContent = "Уже подтверждена";
      }
    }
  }

  async function act(action, payload, successText) {
    const card = state.selected;
    if (!card) return;
    clearDrawerAlert();
    setDrawerBusy(true);

    try {
      const updated = await request(
        `/api/cards/${encodeURIComponent(card.id)}/action`,
        {
          method: "POST",
          body: JSON.stringify({ action, payload }),
        }
      );
      state.action = null;
      state.selected = updated;
      await load();
      renderDrawer();
      notify(successText);
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        // Блокер — не ошибка клиента: карточка остаётся открытой, чтобы
        // человек поправил источники или снял пункт проверки.
        showDrawerAlert("Действие заблокировано", err.detail, "block");
      } else if (err instanceof ApiError && err.status === 422) {
        showDrawerAlert(
          "Проверьте данные",
          `${err.detail} Карточка не изменена.`,
          "warn"
        );
      } else if (err instanceof ApiError && err.status === 404) {
        showDrawerAlert(
          "Карточка не найдена",
          "Возможно, её удалили. Обновите доску.",
          "error"
        );
      } else {
        showDrawerAlert(
          "Не получилось выполнить действие",
          describeError(err),
          "error"
        );
      }
    } finally {
      setDrawerBusy(false);
    }
  }

  // ── Создание карточки ───────────────────────────────────────────

  function buildTypeSelect() {
    for (const [value, label] of Object.entries(TYPE_LABELS)) {
      const option = document.createElement("option");
      option.value = value;
      option.textContent = `${label} (${value})`;
      $("f-type").append(option);

      const createOption = option.cloneNode(true);
      $("c-type").append(createOption);
    }
    $("c-type").value = "evidence";
  }

  function showCreateAlert(title, text, kind = "error") {
    const box = $("create-alert");
    box.hidden = false;
    box.className = `alert ${kind}`;
    box.textContent = "";
    box.append(el("strong", null, title), el("p", null, text));
  }

  function clearCreateAlert() {
    const box = $("create-alert");
    box.hidden = true;
    box.textContent = "";
  }

  function openCreate() {
    clearCreateAlert();
    $("c-case").value =
      $("f-case").value.trim() || (state.cards[0] ? state.cards[0].case_id : "");
    $("c-title").value = "";
    $("c-data").value = "";
    $("c-refs").value = "";
    $("create-modal").hidden = false;
    $("c-case").focus();
  }

  function closeCreate() {
    $("create-modal").hidden = true;
  }

  async function submitCreate(event) {
    event.preventDefault();
    clearCreateAlert();

    const caseId = $("c-case").value.trim();
    if (!caseId) {
      showCreateAlert("Нужен номер дела", "Без case_id сервер не создаст карточку.");
      $("c-case").focus();
      return;
    }

    let data;
    let refs;
    try {
      data = parseObject($("c-data").value, "data");
      refs = parseObjectArray($("c-refs").value, "source_refs");
    } catch (err) {
      showCreateAlert("Проверьте JSON", err.message, "warn");
      return;
    }

    const payload = {
      case_id: caseId,
      type: $("c-type").value,
      domain: $("c-domain").value,
      title: $("c-title").value.trim(),
      priority: $("c-priority").value,
      data,
      source_refs: refs,
    };

    const button = $("create-submit");
    button.disabled = true;
    button.textContent = "Создаём…";
    try {
      const created = await request("/api/cards", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      closeCreate();
      $("f-search").value = "";
      state.search = "";
      state.knownCases.add(created.case_id);
      renderCaseOptions();
      await load();
      await openCard(created.id);
      notify("Карточка создана");
    } catch (err) {
      showCreateAlert("Не удалось создать карточку", describeError(err), "error");
    } finally {
      button.disabled = false;
      button.textContent = "Создать";
    }
  }

  // ── Запуск ──────────────────────────────────────────────────────

  function readUrl() {
    const params = new URLSearchParams(window.location.search);
    if (params.get("case_id")) $("f-case").value = params.get("case_id");
    if (params.get("type")) $("f-type").value = params.get("type");
    if (params.get("domain")) $("f-domain").value = params.get("domain");
    if (params.get("q")) {
      state.search = params.get("q");
      $("f-search").value = state.search;
    }
    state.deepLinkCard = params.get("card") || "";
    state.deepLinkGraph = params.get("graph") === "1";
  }

  function bindEvents() {
    $("btn-refresh").addEventListener("click", () => load());
    $("btn-reset").addEventListener("click", () => {
      $("f-case").value = "";
      $("f-type").value = "";
      $("f-domain").value = "";
      $("f-search").value = "";
      state.search = "";
      load();
    });
    $("btn-create").addEventListener("click", openCreate);
    $("btn-token").addEventListener("click", () => {
      const current = readToken();
      const value = window.prompt(
        "Ключ доступа (Bearer-токен). Нужен только при AUTH_MODE=local.\n"
          + "Пустое поле — удалить сохранённый ключ.",
        current
      );
      if (value === null) return;
      try {
        if (value.trim()) {
          window.sessionStorage.setItem("courtdraft_token", value.trim());
        } else {
          window.sessionStorage.removeItem("courtdraft_token");
        }
      } catch {
        // Хранилище недоступно — ключ всё равно можно ввести заново.
      }
      notify(value.trim() ? "Ключ сохранён в этой вкладке." : "Ключ удалён.");
      load();
    });

    $("f-type").addEventListener("change", () => load());
    $("f-domain").addEventListener("change", () => load());
    $("f-case").addEventListener("change", () => load());
    $("f-case").addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        load();
      }
    });
    $("f-search").addEventListener("input", () => {
      state.search = $("f-search").value;
      renderBoard();
    });

    $("drawer-close").addEventListener("click", closeDrawer);
    $("drawer").addEventListener("click", (event) => {
      if (event.target === $("drawer")) closeDrawer();
    });

    $("create-close").addEventListener("click", closeCreate);
    $("create-cancel").addEventListener("click", closeCreate);
    $("create-form").addEventListener("submit", submitCreate);
    $("create-modal").addEventListener("click", (event) => {
      if (event.target === $("create-modal")) closeCreate();
    });

    document.addEventListener("keydown", (event) => {
      if (event.key !== "Escape") return;
      if (!$("create-modal").hidden) {
        closeCreate();
        return;
      }
      if (!$("drawer").hidden) closeDrawer();
    });
  }

  function init() {
    buildTypeSelect();
    readUrl();
    bindEvents();
    checkHealth();
    load();
  }

  init();
})();
