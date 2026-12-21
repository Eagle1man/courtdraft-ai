/* Карта конвейера дела: этапы, узлы-карточки, папки источников и связи.
 *
 * Зависимостей нет — ES2020, DOM и SVG. API уже умеет всё нужное:
 * /api/cards отдаёт карточки с type/status/source_refs/links, /api/cards/
 * {id}/action — действия подтверждения и проверки. Страница только
 * раскладывает данные по этапам и честно показывает пустые узлы там,
 * где карточек нет.
 *
 * Раскладка автоматическая: этапы — колонки слева направо, узлы — в ряд
 * внутри колонки. Перетаскивания узлов нет намеренно: положение узла
 * означает этап, и ручная правка сломала бы эту связь.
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

  const STAGES = [
    {
      id: "case",
      title: "Дело",
      icon: "⚖",
      tone: "#7aa2ff",
      hint: "Номер, суд, участники",
      types: ["case"],
      empty: "Карточка дела ещё не создана. Она появляется при регистрации дела.",
    },
    {
      id: "documents",
      title: "Документы",
      icon: "📄",
      tone: "#7aa2ff",
      hint: "Материалы, поступившие в дело",
      types: ["document"],
      empty: "Документов нет: загрузите материалы дела на главной странице.",
    },
    {
      id: "facts",
      title: "Фабула",
      icon: "🧩",
      tone: "#bc8cff",
      hint: "Эпизоды и лица: что произошло",
      types: ["episode", "person", "fact"],
      empty: "Эпизоды и лица не выделены. Запустите проверку фактов на главной.",
    },
    {
      id: "evidence",
      title: "Доказательства",
      icon: "🔎",
      tone: "#3fb950",
      hint: "Чем подтверждается каждый факт",
      types: ["evidence"],
      empty: "Доказательства не собраны: свяжите документы с фактами.",
    },
    {
      id: "norms",
      title: "Нормы",
      icon: "§",
      tone: "#d9a521",
      hint: "Применимые нормы на дату события",
      types: ["norm"],
      empty: "Нормы права ещё не подобраны.",
    },
    {
      id: "practice",
      title: "Практика",
      icon: "📚",
      tone: "#bc8cff",
      hint: "Судебная практика по спору",
      types: ["practice"],
      empty: "Судебная практика не приложена.",
    },
    {
      id: "arguments",
      title: "Аргументы",
      icon: "🗣",
      tone: "#ff7a59",
      hint: "Правовая позиция из фактов и норм",
      types: ["argument", "claim", "position"],
      empty: "Аргументы не сформированы: им нужны факты, нормы и практика.",
    },
    {
      id: "draft",
      title: "Документ",
      icon: "📝",
      tone: "#ff7a59",
      hint: "Проект акта — следующий этап",
      types: ["claim_calc"],
      empty:
        "Проект акта здесь не формируется. Генерация документа — следующий этап, "
        + "а карта показывает готовность материалов к нему.",
    },
    {
      id: "audit",
      title: "Аудит",
      icon: "✅",
      tone: "#8b949e",
      hint: "Проверка источников и блокеров",
      types: ["task"],
      empty: "Отдельных задач аудита нет. Проверка ведётся по needs_check карточек.",
    },
    {
      id: "deadlines",
      title: "Сроки и события",
      icon: "⏳",
      tone: "#f85149",
      hint: "Процессуальные даты и события",
      types: ["deadline", "event"],
      empty: "Сроки и события не отмечены.",
    },
  ];

  // Лестница этапов (левая рельса): порядок прохождения материалов к проекту.
  // Каждая ступень отображает агрегированное состояние и фильтрует этапы графа.
  // stageIds — какие колонки графа относятся к ступени (покрывают все STAGES).
  const LADDER = [
    {
      id: "prep",
      num: 1,
      title: "Подготовка",
      desc: "Дело, материалы и сроки",
      stageIds: ["case", "documents", "deadlines"],
    },
    {
      id: "facts",
      num: 2,
      title: "Сбор фактов",
      desc: "Эпизоды, лица и события",
      stageIds: ["facts"],
    },
    {
      id: "norms",
      num: 3,
      title: "Нормы",
      desc: "Нормы права и практика",
      stageIds: ["norms", "practice"],
    },
    {
      id: "evidence",
      num: 4,
      title: "Доказательства",
      desc: "Связка фактов и источников",
      stageIds: ["evidence"],
    },
    {
      id: "draft",
      num: 5,
      title: "Проект",
      desc: "Позиция и проект акта",
      stageIds: ["arguments", "draft"],
    },
    {
      id: "review",
      num: 6,
      title: "Проверка",
      desc: "Аудит, блокеры и контроль",
      stageIds: ["audit"],
    },
    {
      id: "human",
      num: 7,
      title: "Утверждение человеком",
      desc: "Решение принимает человек",
      stageIds: [],
    },
  ];

  const TYPE_META = {
    case: { label: "дело", plural: "дела", icon: "⚖", tone: "#7aa2ff" },
    document: { label: "документ", plural: "документы", icon: "📄", tone: "#7aa2ff" },
    episode: { label: "эпизод", plural: "эпизоды", icon: "🧩", tone: "#bc8cff" },
    person: { label: "лицо", plural: "лица", icon: "👤", tone: "#39c5cf" },
    fact: { label: "????", plural: "?????", icon: "?", tone: "#bc8cff" },
    evidence: { label: "доказательство", plural: "доказательства", icon: "🔎", tone: "#3fb950" },
    norm: { label: "норма права", plural: "нормы", icon: "§", tone: "#d9a521" },
    practice: { label: "практика", plural: "практика", icon: "📚", tone: "#bc8cff" },
    argument: { label: "аргумент", plural: "аргументы", icon: "🗣", tone: "#ff7a59" },
    claim: { label: "требование", plural: "требования", icon: "✦", tone: "#ff7a59" },
    position: { label: "позиция", plural: "позиции", icon: "⚑", tone: "#ffb454" },
    claim_calc: { label: "расчёт", plural: "расчёты", icon: "🧮", tone: "#39c5cf" },
    task: { label: "задача", plural: "задачи", icon: "✅", tone: "#8b949e" },
    deadline: { label: "срок", plural: "сроки", icon: "⏳", tone: "#f85149" },
    event: { label: "событие", plural: "события", icon: "📌", tone: "#7aa2ff" },
  };

  const STATUSES = {
    draft: { label: "Черновик", cls: "", chip: "" },
    review: { label: "На проверке", cls: "s-review", chip: "warn" },
    confirmed: { label: "Подтверждено", cls: "s-confirmed", chip: "ok" },
    rejected: { label: "Отклонено", cls: "s-rejected", chip: "block" },
    linked: { label: "Связано", cls: "s-linked", chip: "cyan" },
    archived: { label: "Архив", cls: "s-archived", chip: "" },
  };

  const REL_LABELS = {
    supports: "поддерживает",
    contradicts: "противоречит",
    based_on: "основано на",
    produced_by: "получено из",
    blocks: "блокирует",
    closes: "закрывает",
  };

  const SUPPORT_RELS = new Set(["supports", "based_on", "contradicts"]);

  // Роль источника зависит от этапа: документы и факты — вход, нормы и
  // практика — справочный материал, аргументы и расчёты — результат.
  const ROLE_BY_TYPE = {
    case: "input",
    document: "input",
    episode: "input",
    person: "input",
    fact: "input",
    evidence: "input",
    event: "input",
    deadline: "input",
    norm: "reference",
    practice: "reference",
    argument: "output",
    claim: "output",
    position: "output",
    claim_calc: "output",
    task: "output",
  };

  const ROLE_LABELS = {
    input: "вход",
    reference: "справочный",
    output: "выход",
  };

  const TOKEN_KEYS = ["courtdraft_token", "courtdraft_access_token", "access_token"];

  const COL_W = 300;
  const COL_GAP = 112;
  const PAD = 34;
  const COLLAPSED_W = 92;

  const state = {
    cards: [],
    cases: [],
    knownCases: new Set(),
    caseId: "",
    selectedId: null,
    selectedRef: null,
    action: null,
    panelAlert: null,
    openFolder: null,
    collapsed: new Set(),
    loading: false,
    loadFailed: false,
    needsFit: true,
    zoom: 1,
    panX: 0,
    panY: 0,
    worldW: 0,
    worldH: 0,
    pendingCard: "",
    toastTimer: null,
    busy: false,
    loadSeq: 0,
    activeStage: null,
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

  function clip(text, limit) {
    const value = String(text === undefined || text === null ? "" : text);
    return value.length > limit ? `${value.slice(0, limit - 1)}…` : value;
  }

  function firstString(...values) {
    for (const value of values) {
      if (typeof value === "string" && value.trim()) return value.trim();
      if (typeof value === "number" && Number.isFinite(value)) return String(value);
    }
    return "";
  }

  function clamp(value, min, max) {
    return Math.min(max, Math.max(min, value));
  }

  function typeMeta(type) {
    return TYPE_META[type] || { label: type || "—", plural: type || "—", icon: "•", tone: "#8b949e" };
  }

  function statusMeta(status) {
    return STATUSES[status] || { label: status || "—", cls: "", chip: "" };
  }

  function relLabel(rel) {
    return REL_LABELS[rel] || rel || "связь";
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

  function summaryText(card) {
    const data = card.data && typeof card.data === "object" ? card.data : {};
    const value = firstString(
      data.summary,
      data.description,
      data.short,
      data.note,
      data.text
    );
    return value || card.title || "";
  }

  function fullDescription(card) {
    const data = card.data && typeof card.data === "object" ? card.data : {};
    return firstString(
      data.description,
      data.summary,
      data.text,
      data.note,
      data.essence
    );
  }

  function refInfo(ref) {
    if (typeof ref === "string") {
      return {
        doc: ref.trim() || "документ не указан",
        meta: "",
        quote: "",
        raw: { document_id: ref },
      };
    }
    const data = ref && typeof ref === "object" ? ref : {};
    const doc = firstString(
      data.document_id,
      data.doc_id,
      data.document,
      data.doc,
      data.file,
      data.filename,
      data.title,
      data.name
    );
    const parts = [];
    const page = firstString(data.page, data.page_number);
    if (page) parts.push(`стр. ${page}`);
    const paragraph = firstString(data.paragraph, data.paragraph_number, data.para);
    if (paragraph) parts.push(`абз. ${paragraph}`);
    const chunk = firstString(data.chunk_id, data.chunk, data.span_id, data.evidence_id);
    if (chunk) parts.push(`фрагмент ${chunk}`);
    const start = data.char_start;
    const end = data.char_end;
    if (start !== undefined && start !== null && end !== undefined && end !== null) {
      parts.push(`символы ${start}–${end}`);
    }
    const quote = firstString(data.quote, data.text, data.snippet, data.excerpt, data.fragment);
    return {
      doc: doc || "документ не указан",
      meta: parts.join(" · "),
      quote,
      raw: data,
    };
  }

  function roleFor(card) {
    return ROLE_BY_TYPE[card.type] || "input";
  }

  function caseLabel(caseId) {
    if (!caseId) return "все дела";
    const found = state.cases.find((item) => String(item.id) === String(caseId));
    if (found && found.case_number) return `№ ${found.case_number}`;
    return clip(caseId, 44);
  }

  function formatValue(value) {
    if (value === null || value === undefined) return "—";
    if (typeof value === "string") return value.trim() || "—";
    if (typeof value === "number" || typeof value === "boolean") return String(value);
    if (Array.isArray(value)) {
      const simple = value.every(
        (item) =>
          typeof item === "string" ||
          typeof item === "number" ||
          typeof item === "boolean"
      );
      if (simple) return value.join(", ") || "—";
      return clip(JSON.stringify(value), 180);
    }
    if (typeof value === "object") return clip(JSON.stringify(value), 180);
    return String(value);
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

    // Повторяем только чтение: повтор POST мог бы создать вторую связь.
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

  // ── Сообщения ───────────────────────────────────────────────────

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

  function showMapAlert(title, text, kind = "error") {
    const box = $("map-alert");
    box.hidden = false;
    box.className = `alert ${kind} map-alert`;
    box.textContent = "";
    box.append(el("strong", null, title), el("p", null, text));
  }

  function clearMapAlert() {
    const box = $("map-alert");
    box.hidden = true;
    box.textContent = "";
  }

  // ── Связь и токен ───────────────────────────────────────────────

  async function checkHealth() {
    try {
      const response = await fetch(API + "/api/health", { headers: authHeaders() });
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

  // ── Дела и карточки ─────────────────────────────────────────────

  function renderCaseOptions() {
    const list = $("case-options");
    list.textContent = "";
    const seen = new Set();
    const cases = state.cases
      .slice()
      .sort((a, b) => String(a.case_number || "").localeCompare(String(b.case_number || ""), "ru"));
    for (const item of cases) {
      const value = String(item.id || "").trim();
      if (!value || seen.has(value)) continue;
      seen.add(value);
      const option = document.createElement("option");
      option.value = value;
      option.label = [item.case_number, item.court_name].filter(Boolean).join(" · ");
      option.textContent = option.label || value;
      list.append(option);
    }
    for (const value of Array.from(state.knownCases).sort()) {
      if (seen.has(value)) continue;
      seen.add(value);
      const option = document.createElement("option");
      option.value = value;
      option.label = value;
      list.append(option);
    }
  }

  async function loadCases() {
    try {
      const body = await request("/api/cases?limit=200");
      state.cases = Array.isArray(body && body.items) ? body.items : [];
    } catch {
      // Список дел — подсказка для фильтра, а не условие работы карты.
      state.cases = [];
    }
    renderCaseOptions();
    renderPanel();
    updateMapMeta();
  }

  function updateMapMeta() {
    const cards = state.cards;
    const needs = cards.filter((card) => countNeeds(card)).length;
    const blockers = cards.filter((card) => card.priority === "blocker").length;
    const filled = STAGES.filter((stage) =>
      cards.some((card) => stage.types.includes(card.type))
    ).length;

    const parts = [];
    const where = el(
      "strong",
      null,
      state.caseId ? `дело ${caseLabel(state.caseId)}` : "все дела"
    );
    parts.push(where);
    if (state.loading) {
      parts.push(el("span", null, "загрузка…"));
    } else if (state.loadFailed) {
      parts.push(el("span", null, "данные не получены"));
    } else if (!cards.length) {
      parts.push(el("span", null, "карточек нет"));
    } else {
      parts.push(el("span", null, `карточек ${cards.length}`));
      parts.push(el("span", null, `требуют проверки ${needs}`));
      parts.push(el("span", null, `блокеров ${blockers}`));
      parts.push(el("span", null, `этапов с данными ${filled}/${STAGES.length}`));
    }

    const box = $("map-summary");
    box.textContent = "";
    parts.forEach((part, index) => {
      if (index > 0) box.append(el("span", "sep"));
      box.append(part);
    });
  }

  // ── Лестница этапов ─────────────────────────────────────────────

  function ladderStepById(id) {
    return LADDER.find((step) => step.id === id) || null;
  }

  function ladderStepForStageId(stageId) {
    return LADDER.find((step) => step.stageIds.includes(stageId)) || null;
  }

  function ladderStepForCard(card) {
    const stage = STAGES.find((item) => item.types.includes(card.type));
    if (!stage) return null;
    return ladderStepForStageId(stage.id);
  }

  function ladderVisibleStageIds() {
    if (!state.activeStage) return null;
    const index = LADDER.findIndex((step) => step.id === state.activeStage);
    if (index < 0) return null;
    const ids = new Set();
    for (const offset of [-1, 0, 1]) {
      const step = LADDER[index + offset];
      if (!step) continue;
      for (const stageId of step.stageIds) ids.add(stageId);
    }
    return ids;
  }

  function cardsForLadderStep(step) {
    const typeSet = new Set();
    for (const stageId of step.stageIds) {
      const stage = STAGES.find((item) => item.id === stageId);
      if (stage) for (const type of stage.types) typeSet.add(type);
    }
    return state.cards.filter((card) => typeSet.has(card.type));
  }

  function ladderStepState(step) {
    const cards = cardsForLadderStep(step);
    const blockers = cards.filter((card) => countNeeds(card) || card.priority === "blocker").length;
    if (!step.stageIds.length) {
      // Человеческое утверждение: не автоматическое действие.
      const draftCards = cardsForLadderStep(ladderStepById("draft") || { stageIds: [] });
      const reviewCards = cardsForLadderStep(ladderStepById("review") || { stageIds: [] });
      const readyForHuman =
        draftCards.some((card) => card.status === "confirmed" || card.status === "review" || card.status === "draft")
        && !reviewCards.some((card) => countNeeds(card) || card.priority === "blocker");
      return {
        cardsCount: 0,
        blockers: 0,
        state: readyForHuman ? "ready" : "empty",
        label: readyForHuman ? "Ждёт решения человека" : "Нет готового проекта",
      };
    }
    if (cards.length === 0) {
      return { cardsCount: 0, blockers: 0, state: "empty", label: "Пусто" };
    }
    if (blockers > 0) {
      return {
        cardsCount: cards.length,
        blockers,
        state: "blockers",
        label: `Есть блокеры: ${blockers}`,
      };
    }
    return { cardsCount: cards.length, blockers: 0, state: "ready", label: "Есть данные" };
  }

  function setActiveStage(stageId, options = {}) {
    const next = state.activeStage === stageId ? null : stageId;
    state.activeStage = next && ladderStepById(next) ? next : null;
    state.openFolder = null;
    syncUrl();
    render();
    if (!options.silent) {
      const live = $("ladder-live");
      if (live) {
        if (state.activeStage) {
          const step = ladderStepById(state.activeStage);
          const meta = step ? ladderStepState(step) : null;
          live.textContent = `Фильтр: ${step ? step.title : state.activeStage}. ${meta ? meta.label : ""}`;
        } else {
          live.textContent = "Фильтр снят. Показаны все этапы.";
        }
      }
    }
    if (options.focusLadderId) {
      const btn = document.querySelector(`[data-ladder-id="${CSS.escape(options.focusLadderId)}"]`);
      if (btn) btn.focus();
    }
  }

  function clearActiveStage(options = {}) {
    if (!state.activeStage) {
      if (options.focusReset) $("stage-reset")?.focus();
      return;
    }
    state.activeStage = null;
    state.openFolder = null;
    syncUrl();
    render();
    const live = $("ladder-live");
    if (live) live.textContent = "Фильтр снят. Показаны все этапы.";
    if (options.focusReset) $("stage-reset")?.focus();
  }

  function renderLadder() {
    const list = $("ladder-list");
    if (!list) return;
    list.textContent = "";

    const active = state.activeStage;
    const activeIndex = LADDER.findIndex((step) => step.id === active);
    const neighborIds = new Set();
    if (activeIndex >= 0) {
      for (const offset of [-1, 1]) {
        const step = LADDER[activeIndex + offset];
        if (step) neighborIds.add(step.id);
      }
    }

    for (const step of LADDER) {
      const meta = ladderStepState(step);
      const li = el("li", "ladder-item");
      const btn = el("button", "ladder-step");
      btn.type = "button";
      btn.dataset.ladderId = step.id;
      btn.setAttribute("aria-pressed", active === step.id ? "true" : "false");
      btn.setAttribute("aria-current", active === step.id ? "true" : "false");
      btn.title = `${step.num}. ${step.title}: ${step.desc}`;
      if (active === step.id) btn.classList.add("is-active");
      else if (neighborIds.has(step.id)) btn.classList.add("is-related");
      else if (active) btn.classList.add("is-dimmed");

      const num = el("span", "ladder-num", String(step.num));
      num.setAttribute("aria-hidden", "true");

      const main = el("div", "ladder-main");
      const top = el("div", "ladder-top");
      const nameWrap = el("div");
      nameWrap.append(el("span", "ladder-name", step.title), el("span", "ladder-desc", step.desc));
      top.append(nameWrap);

      const counts = el("div", "ladder-counts");
      const countBadge = el(
        "span",
        `ladder-badge${meta.cardsCount ? " has-data" : ""}`,
        String(meta.cardsCount)
      );
      countBadge.title = `Карточек: ${meta.cardsCount}`;
      countBadge.setAttribute("aria-label", `Карточек: ${meta.cardsCount}`);
      counts.append(countBadge);
      if (meta.blockers > 0) {
        const b = el("span", "ladder-badge blocker", `!${meta.blockers}`);
        b.title = `Блокеров/проверок: ${meta.blockers}`;
        b.setAttribute("aria-label", `Блокеров или проверок: ${meta.blockers}`);
        counts.append(b);
      }
      top.append(counts);
      main.append(top);

      const stateRow = el("span", "ladder-state");
      stateRow.dataset.state = meta.state;
      stateRow.append(el("span", "ladder-state-dot", ""));
      stateRow.append(el("span", null, meta.label));
      main.append(stateRow);

      btn.append(num, main);
      btn.addEventListener("click", () => setActiveStage(step.id));
      btn.addEventListener("keydown", (event) => handleLadderKeydown(event, step.id));
      li.append(btn);
      list.append(li);
    }

    const reset = $("stage-reset");
    if (reset) {
      reset.setAttribute("aria-pressed", active ? "false" : "true");
      reset.textContent = active ? "Показать все этапы" : "Все этапы";
      reset.disabled = !active;
    }

    renderPositionNote();
  }

  function renderPositionNote() {
    const note = $("position-note");
    const text = $("position-note-text");
    if (!note || !text) return;
    const positions = state.cards.filter((card) => card.type === "position");
    note.className = "ladder-note";
    if (state.loading) {
      text.textContent = "Позиция: проверка данных…";
      return;
    }
    if (positions.length > 0) {
      note.classList.add("ready");
      const confirmed = positions.filter((card) => card.status === "confirmed").length;
      const label = confirmed ? `, подтверждено ${confirmed}` : "";
      text.textContent = `Позиция: сформирована (${positions.length}${label})`;
      return;
    }
    note.classList.add("muted");
    text.textContent = "Позиция не сформирована";
  }

  function handleLadderKeydown(event, stepId) {
    const ids = LADDER.map((step) => step.id);
    const index = ids.indexOf(stepId);
    if (index < 0) return;
    let nextIndex = -1;
    if (event.key === "ArrowDown" || event.key === "ArrowRight") nextIndex = Math.min(ids.length - 1, index + 1);
    else if (event.key === "ArrowUp" || event.key === "ArrowLeft") nextIndex = Math.max(0, index - 1);
    else if (event.key === "Home") nextIndex = 0;
    else if (event.key === "End") nextIndex = ids.length - 1;
    else if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      setActiveStage(stepId);
      return;
    }
    if (nextIndex >= 0 && nextIndex !== index) {
      event.preventDefault();
      const nextId = ids[nextIndex];
      const btn = document.querySelector(`[data-ladder-id="${CSS.escape(nextId)}"]`);
      if (btn) btn.focus();
    }
  }

  function syncLadderSelection() {
    // Подсветка ступени по выбранному узлу (не меняет фильтр, только визуальный hint).
    const selected = state.selectedId
      ? state.cards.find((card) => card.id === state.selectedId)
      : null;
    const selectedStep = selected ? ladderStepForCard(selected) : null;
    document.querySelectorAll(".ladder-step[data-ladder-id]").forEach((btn) => {
      const isSelectedStep = selectedStep && btn.dataset.ladderId === selectedStep.id;
      btn.classList.toggle("is-related", isSelectedStep && state.activeStage !== selectedStep.id);
    });
  }

  // ── Узлы и этапы ────────────────────────────────────────────────

  function statusBadge(status) {
    const meta = statusMeta(status);
    return el("span", `pnode-status ${meta.cls}`.trim(), meta.label);
  }

  function nodeEl(card) {
    const meta = typeMeta(card.type);
    const needs = countNeeds(card);
    const refs = Array.isArray(card.source_refs) ? card.source_refs : [];
    const node = el("article", `pnode${needs ? " has-needs" : ""}`);
    node.dataset.id = card.id;
    node.dataset.type = card.type;
    node.tabIndex = 0;
    node.setAttribute("role", "button");
    node.setAttribute("aria-label", `Открыть узел: ${card.title || card.id}`);
    node.style.setProperty("--tone", meta.tone);

    const head = el("div", "pnode-head");
    head.append(
      el("span", "pnode-icon", meta.icon),
      el("span", "pnode-type", meta.label),
      statusBadge(card.status)
    );

    const title = el("h3", "pnode-title", card.title || "(без заголовка)");
    const summary = el("p", "pnode-sum", summaryText(card) || card.id || "описание не заполнено");

    const foot = el("div", "pnode-foot");
    const folder = el("button", `folder-btn${refs.length ? "" : " empty"}`);
    folder.type = "button";
    folder.title = refs.length
      ? `Папка документов: ${refs.length}. Показать источники узла.`
      : "Источники не привязаны";
    folder.append(
      el("span", null, refs.length ? "📁" : "🗂"),
      el("span", "n", String(refs.length)),
      el("span", "lbl", "источн.")
    );
    folder.addEventListener("click", (event) => {
      event.stopPropagation();
      toggleFolder(node, card);
    });
    foot.append(folder);

    if (card.priority === "blocker") {
      foot.append(el("span", "pnode-chip blocker", "блокер"));
    }
    if (needs) {
      foot.append(el("span", "pnode-chip needs", `⚠ ${needs}`));
    }
    foot.append(el("span", "pnode-chip version", `v${card.version}`));

    const pop = el("div", "folder-pop");
    pop.hidden = true;
    node.dataset.pop = "1";

    node.append(head, title, summary, foot, pop);
    node.addEventListener("click", (event) => {
      if (event.target.closest(".folder-pop") || event.target.closest(".folder-btn")) return;
      openCardPanel(card.id);
    });
    node.addEventListener("keydown", (event) => {
      if (event.target !== node) return;
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        openCardPanel(card.id);
      }
    });
    return node;
  }

  function ghostNode(stage) {
    const node = el("article", "pnode ghost");
    const head = el("div", "pnode-head");
    head.append(
      el("span", "pnode-icon", stage.icon),
      el("span", "pnode-type", "нет карточек")
    );
    let hint = stage.empty;
    if (stage.id === "audit") {
      const needs = state.cards.filter((card) => countNeeds(card)).length;
      const blockers = state.cards.filter((card) => card.priority === "blocker").length;
      hint = `${stage.empty} Сейчас: требуют проверки ${needs}, блокеров ${blockers}.`;
    }
    node.append(
      head,
      el("h3", "pnode-title", "Этап пока пуст"),
      el("p", "pnode-sum", hint)
    );
    return node;
  }

  function auditNote() {
    const needs = state.cards.filter((card) => countNeeds(card)).length;
    const blockers = state.cards.filter((card) => card.priority === "blocker").length;
    return el(
      "p",
      "stage-note",
      `Аудит: требуют проверки ${needs}, блокеров ${blockers}. `
        + "Подтверждение и пометки — в панели узла."
    );
  }

  function draftNote() {
    const evidence = state.cards.filter((card) => card.type === "evidence").length;
    const args = state.cards.filter(
      (card) => card.type === "argument" || card.type === "claim"
    ).length;
    return el(
      "p",
      "stage-note",
      `Генерация проекта — следующий этап. Сейчас в деле доказательств ${evidence}, `
        + `аргументов ${args}; документ формируется только после проверки источников.`
    );
  }

  function positionGhostNode() {
    const node = el("article", "pnode ghost position-ghost");
    node.dataset.kind = "position-empty";
    const head = el("div", "pnode-head");
    head.append(
      el("span", "pnode-icon", "⚑"),
      el("span", "pnode-type", "Позиция")
    );
    node.append(
      head,
      el("h3", "pnode-title", "Позиция не сформирована"),
      el(
        "p",
        "pnode-sum",
        "Позиция по делу появится как узел, когда будет создана карточка позиции. Пока данных нет — это пустое состояние, а не вывод системы."
      )
    );
    return node;
  }

  function stageEl(stage) {
    const cards = state.cards
      .filter((card) => stage.types.includes(card.type))
      .slice()
      .sort(compareCards);
    const collapsed = state.collapsed.has(stage.id);

    const column = el("section", `stage${collapsed ? " collapsed" : ""}`);
    column.dataset.stage = stage.id;
    column.style.setProperty("--tone", stage.tone);

    const head = el("header", "stage-head");
    head.append(el("span", "stage-icon", stage.icon));
    const title = el("div", "stage-title");
    title.append(el("h2", null, stage.title), el("p", null, stage.hint));
    head.append(title, el("span", "stage-count", String(cards.length)));

    const toggle = el("button", "stage-toggle", collapsed ? "▶" : "▾");
    toggle.type = "button";
    toggle.title = collapsed ? "Развернуть этап" : "Свернуть этап";
    toggle.setAttribute("aria-label", toggle.title);
    toggle.addEventListener("click", (event) => {
      event.stopPropagation();
      toggleStage(stage.id);
    });
    head.append(toggle);

    const body = el("div", "stage-body");
    if (!cards.length) {
      if (stage.types.includes("position")) {
        body.append(positionGhostNode());
        body.append(ghostNode(stage));
      } else {
        body.append(ghostNode(stage));
      }
    } else {
      for (const type of stage.types) {
        const group = cards.filter((card) => card.type === type);
        if (!group.length) {
          if (type === "position") {
            const wrap = el("div", "stage-group");
            if (stage.types.length > 1) wrap.append(el("div", "group-title", typeMeta(type).plural));
            wrap.append(positionGhostNode());
            body.append(wrap);
          }
          continue;
        }
        const wrap = el("div", "stage-group");
        if (stage.types.length > 1) {
          wrap.append(el("div", "group-title", typeMeta(type).plural));
        }
        for (const card of group) wrap.append(nodeEl(card));
        body.append(wrap);
      }
      if (stage.id === "audit") body.append(auditNote());
      if (stage.id === "draft") body.append(draftNote());
    }

    column.append(head, body);
    return column;
  }

  function render() {
    const stages = $("stages");
    stages.textContent = "";
    const visibleStageIds = ladderVisibleStageIds();
    for (const stage of STAGES) {
      if (visibleStageIds && !visibleStageIds.has(stage.id)) continue;
      const node = stageEl(stage);
      if (visibleStageIds) {
        const activeStep = ladderStepById(state.activeStage);
        const isFocus = Boolean(activeStep && activeStep.stageIds.includes(stage.id));
        node.classList.toggle("is-filter-focus", isFocus);
        node.classList.toggle("is-filter-neighbor", !isFocus);
      }
      stages.append(node);
    }

    if (state.selectedId && !state.cards.some((card) => card.id === state.selectedId)) {
      state.selectedId = null;
      state.selectedRef = null;
      state.action = null;
    }
    renderPanel();
    highlightSelection();
    renderLadder();
    syncLadderSelection();
    updateMapMeta();

    requestAnimationFrame(() => {
      layoutStages();
      drawWires();
      if (state.needsFit) {
        initialView();
        state.needsFit = false;
      }
    });
  }

  function layoutStages() {
    const world = $("world");
    const columns = Array.from(document.querySelectorAll("#stages .stage"));
    let x = PAD;
    let maxHeight = 0;

    for (const column of columns) {
      const collapsed = state.collapsed.has(column.dataset.stage);
      const width = collapsed ? COLLAPSED_W : COL_W;
      column.style.left = `${x}px`;
      column.style.width = `${width}px`;
      maxHeight = Math.max(maxHeight, column.offsetHeight);
      x += width + COL_GAP;
    }

    state.worldW = Math.max(x - COL_GAP + PAD, 520);
    state.worldH = Math.max(maxHeight + 168, 360);
    world.style.width = `${state.worldW}px`;
    world.style.height = `${state.worldH}px`;
    for (const id of ["wires", "node-wires"]) {
      const svg = $(id);
      if (!svg) continue;
      svg.setAttribute("width", String(state.worldW));
      svg.setAttribute("height", String(state.worldH));
      svg.setAttribute("viewBox", `0 0 ${state.worldW} ${state.worldH}`);
    }
  }

  // ── Связи: этапы и карточки ─────────────────────────────────────

  function appendArrow(svg, id) {
    const defs = svgEl("defs");
    const marker = svgEl("marker", {
      id,
      markerWidth: 9,
      markerHeight: 7,
      refX: 8,
      refY: 3.5,
      orient: "auto",
      markerUnits: "strokeWidth",
    });
    marker.append(svgEl("path", { d: "M 0 0 L 9 3.5 L 0 7 z", fill: "#71849a" }));
    defs.append(marker);
    svg.append(defs);
  }

  function drawWires() {
    const stageSvg = $("wires");
    const nodeSvg = $("node-wires");
    stageSvg.textContent = "";
    nodeSvg.textContent = "";
    appendArrow(stageSvg, "wire-arrow");
    appendArrow(nodeSvg, "node-arrow");

    const columns = Array.from(document.querySelectorAll("#stages .stage"));
    for (let index = 0; index < columns.length - 1; index += 1) {
      const from = columns[index];
      const to = columns[index + 1];
      const fromHead = from.querySelector(".stage-head");
      const toHead = to.querySelector(".stage-head");
      if (!fromHead || !toHead) continue;
      const startX = from.offsetLeft + from.offsetWidth + 3;
      const startY = from.offsetTop + fromHead.offsetTop + fromHead.offsetHeight / 2;
      const endX = to.offsetLeft - 5;
      const endY = to.offsetTop + toHead.offsetTop + toHead.offsetHeight / 2;
      const bend = Math.max(26, (endX - startX) * 0.55);
      stageSvg.append(
        svgEl("path", {
          d:
            `M ${startX} ${startY} C ${startX + bend} ${startY}, `
            + `${endX - bend} ${endY}, ${endX} ${endY}`,
          class: "stage-wire",
          "marker-end": "url(#wire-arrow)",
        })
      );
    }

    const nodes = new Map();
    document.querySelectorAll("#stages .pnode[data-id]").forEach((node) => {
      nodes.set(node.dataset.id, node);
    });

    for (const card of state.cards) {
      const links = Array.isArray(card.links) ? card.links : [];
      for (const link of links) {
        const targetId = String((link && link.to) || "");
        if (!targetId || targetId === card.id) continue;
        const from = nodes.get(card.id);
        const to = nodes.get(targetId);
        if (!from || !to) continue;

        const fromColumn = from.closest(".stage");
        const toColumn = to.closest(".stage");
        // Свёрнутый этап прячет узлы: тянуть связь в пустоту нельзя.
        if (fromColumn.classList.contains("collapsed")) continue;
        if (toColumn.classList.contains("collapsed")) continue;
        const fromX = fromColumn.offsetLeft + from.offsetLeft;
        const fromY = fromColumn.offsetTop + from.offsetTop;
        const toX = toColumn.offsetLeft + to.offsetLeft;
        const toY = toColumn.offsetTop + to.offsetTop;
        const fromW = from.offsetWidth;
        const fromH = from.offsetHeight;
        const toW = to.offsetWidth;
        const toH = to.offsetHeight;

        let pathData;
        if (fromColumn === toColumn) {
          // Внутри одного этапа связь идёт по правому краю колонки: так она
          // не перечеркивает текст карточек, стоящих между узлами.
          const startX = fromX + fromW;
          const startY = fromY + fromH / 2;
          const endX = toX + toW;
          const endY = toY + toH / 2;
          const bulge = 36;
          pathData =
            `M ${startX} ${startY} C ${startX + bulge} ${startY}, `
            + `${endX + bulge} ${endY}, ${endX} ${endY}`;
        } else {
          const rightward = toX + toW / 2 >= fromX + fromW / 2;
          const startX = rightward ? fromX + fromW : fromX;
          const endX = rightward ? toX : toX + toW;
          const startY = fromY + fromH / 2;
          const endY = toY + toH / 2;
          const bend = Math.max(42, Math.abs(endX - startX) * 0.45);
          const sign = endX >= startX ? 1 : -1;
          pathData =
            `M ${startX} ${startY} C ${startX + sign * bend} ${startY}, `
            + `${endX - sign * bend} ${endY}, ${endX} ${endY}`;
        }

        const rel = String((link && link.rel) || "");
        const safeRel = rel.replace(/[^a-z_]/gi, "") || "link";
        const path = svgEl("path", {
          d: pathData,
          class: `node-wire rel-${safeRel}`,
          "marker-end": "url(#node-arrow)",
        });
        const targetCard = state.cards.find((item) => item.id === targetId);
        const title = svgEl("title");
        title.textContent =
          `${relLabel(rel)} → ${(targetCard && targetCard.title) || targetId}`;
        path.append(title);
        nodeSvg.append(path);
      }
    }
  }

  // ── Папка документов на узле ────────────────────────────────────

  function closeFolder() {
    if (!state.openFolder) return;
    const node = document.querySelector(
      `#stages .pnode[data-id="${CSS.escape(state.openFolder)}"]`
    );
    if (node) {
      const pop = node.querySelector(".folder-pop");
      if (pop) pop.hidden = true;
      node.classList.remove("open-folder");
    }
    state.openFolder = null;
  }

  function toggleFolder(node, card) {
    if (state.openFolder === card.id) {
      closeFolder();
      return;
    }
    closeFolder();

    const refs = Array.isArray(card.source_refs) ? card.source_refs : [];
    const pop = node.querySelector(".folder-pop");
    if (!pop) return;

    pop.textContent = "";
    const head = el("div", "pop-head");
    head.append(el("span", null, `Источники · ${refs.length}`));
    head.append(
      el(
        "span",
        `role-chip role-${roleFor(card)}`,
        ROLE_LABELS[roleFor(card)] || "источник"
      )
    );
    pop.append(head);

    if (!refs.length) {
      pop.append(
        el(
          "p",
          "pop-empty",
          "Источники не привязаны. Карточка без source_refs не подтверждается — "
            + "это правило сервера, а не ограничение карты."
        )
      );
    } else {
      const list = el("ul", "folder-list");
      refs.forEach((ref, index) => {
        const info = refInfo(ref);
        const item = el("li");
        const button = el("button", "folder-item");
        button.type = "button";
        button.title = "Показать цитату и поля источника в панели узла";
        button.append(el("span", "doc", info.doc));
        if (info.meta) button.append(el("span", "ref-meta", info.meta));
        if (info.quote) button.append(el("span", "quote", clip(info.quote, 150)));
        button.addEventListener("click", (event) => {
          event.stopPropagation();
          state.selectedRef = index;
          openCardPanel(card.id);
        });
        item.append(button);
        list.append(item);
      });
      pop.append(list);
    }

    pop.hidden = false;
    node.classList.add("open-folder");
    state.openFolder = card.id;
  }

  // ── Панель узла ─────────────────────────────────────────────────

  function openCardPanel(id) {
    const card = state.cards.find((item) => item.id === id);
    if (!card) {
      notify("Карточка не найдена в текущем фильтре.", "warn");
      return;
    }
    const same = state.selectedId === id;
    state.selectedId = id;
    if (!same) {
      state.selectedRef = null;
      state.action = null;
      state.panelAlert = null;
    }
    closeFolder();
    renderPanel();
    highlightSelection();
    syncUrl();

    if (state.selectedRef !== null) {
      requestAnimationFrame(() => {
        const detail = document.querySelector("#panel-body .ref-detail");
        if (detail) detail.scrollIntoView({ block: "nearest" });
      });
    }
  }

  function clearSelection() {
    state.selectedId = null;
    state.selectedRef = null;
    state.action = null;
    state.panelAlert = null;
    closeFolder();
    renderPanel();
    highlightSelection();
    syncUrl();
  }

  function highlightSelection() {
    document.querySelectorAll("#stages .pnode[data-id]").forEach((node) => {
      node.classList.toggle("selected", node.dataset.id === state.selectedId);
    });
    syncLadderSelection();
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

  function chip(text, kind = "") {
    return el("span", `chip${kind ? ` ${kind}` : ""}`, text);
  }

  function panelEmpty() {
    const box = el("div", "panel-empty");
    box.append(el("h3", null, "Как читать карту"));

    const intro = el(
      "p",
      null,
      "Слева направо — путь материалов дела к проекту акта. Узел — это карточка "
        + "дела: документ, эпизод, доказательство, норма, аргумент. Пустой узел "
        + "означает, что этап ещё не заполнен, а не ошибку."
    );
    const list = el("ul");
    list.append(
      el("li", null, "Клик по узлу открывает описание, источники, связи и историю."),
      el("li", null, "Папка на узле показывает документы, фрагменты и цитаты."),
      el("li", null, "Пунктирные стрелки — связи links между карточками."),
      el("li", null, "Колесо мыши меняет масштаб, перетаскивание фона — панораму.")
    );

    const link = el("a", "board-link", "Открыть доску карточек →");
    link.href = state.caseId
      ? `cards.html?case_id=${encodeURIComponent(state.caseId)}`
      : "cards.html";

    box.append(intro, list, link);
    return box;
  }

  function renderPanel() {
    const panel = $("panel");
    const body = $("panel-body");
    const card = state.selectedId
      ? state.cards.find((item) => item.id === state.selectedId)
      : null;

    panel.classList.toggle("open", Boolean(card));
    body.textContent = "";

    if (!card) {
      $("panel-eyebrow").textContent = "Узел конвейера";
      $("panel-title").textContent = "Карта дела";
      $("panel-sub").textContent = "Выберите узел, чтобы увидеть источники и связи";
      body.append(panelEmpty());
      return;
    }

    const meta = typeMeta(card.type);
    $("panel-eyebrow").textContent = `${meta.label} · ${caseLabel(card.case_id)}`;
    $("panel-title").textContent = card.title || "(без заголовка)";
    $("panel-sub").textContent =
      `${card.id} · дело ${card.case_id} · версия ${card.version}`;

    const chips = el("div", "meta-chips");
    chips.append(chip(statusMeta(card.status).label, statusMeta(card.status).chip));
    chips.append(chip(meta.label));
    chips.append(chip(card.domain === "criminal" ? "уголовное" : "гражданское"));
    if (card.priority === "blocker") chips.append(chip("блокер", "block"));
    if (card.confidence !== null && card.confidence !== undefined) {
      chips.append(chip(`уверенность ${Math.round(Number(card.confidence) * 100)} %`));
    }
    chips.append(chip(`версия ${card.version}`));
    chips.append(chip(`создана ${formatDate(card.created)}`));
    chips.append(chip(`изменена ${formatDate(card.updated)}`));
    body.append(chips);

    if (state.panelAlert) {
      const alert = el("div", `alert ${state.panelAlert.kind || "error"}`);
      alert.append(
        el("strong", null, state.panelAlert.title || "Сообщение"),
        el("p", null, state.panelAlert.text || "")
      );
      body.append(alert);
    }

    body.append(actionsSection(card));
    if (state.action === "reject" || state.action === "flag") {
      body.append(actionForm(card));
    }
    body.append(descriptionSection(card));
    body.append(sourcesSection(card));
    body.append(linksSection(card));
    body.append(needsSection(card));
    body.append(historySection(card));

    const link = el("a", "board-link", "Открыть эту карточку на доске →");
    link.href =
      `cards.html?case_id=${encodeURIComponent(card.case_id)}`
      + `&card=${encodeURIComponent(card.id)}`;
    body.append(link);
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
      const support = (card.links || []).filter((link) =>
        SUPPORT_RELS.has(String((link && link.rel) || ""))
      );
      if (!support.length) {
        reasons.push("у аргумента нет источников supports/based_on/contradicts");
      }
    }
    return reasons;
  }

  function actionsSection(card) {
    const node = el("section", "section");
    node.append(el("h4", null, "Действия"));

    const actions = el("div", "actions");

    const confirm = el("button", "btn primary", "Принять");
    confirm.type = "button";
    confirm.title = "Подтвердить карточку. Сервер проверит источники и пункты проверки.";
    if (card.status === "confirmed") {
      confirm.disabled = true;
      confirm.textContent = "Уже подтверждена";
    } else {
      confirm.addEventListener("click", () => act("confirm", {}, "Карточка подтверждена"));
    }

    const reject = el(
      "button",
      `btn${state.action === "reject" ? " danger" : ""}`,
      "Отклонить"
    );
    reject.type = "button";
    reject.title = "Отклонить карточку с обязательной причиной";
    reject.addEventListener("click", () => setAction("reject"));

    const flag = el(
      "button",
      `btn${state.action === "flag" ? " warn" : ""}`,
      "Проверить"
    );
    flag.type = "button";
    flag.title = "Добавить пункт в needs_check";
    flag.addEventListener("click", () => setAction("flag"));

    actions.append(confirm, reject, flag);
    node.append(actions);

    const blockers = likelyBlockers(card);
    if (card.status === "confirmed") {
      node.append(
        el(
          "p",
          "hint ok",
          "Карточка подтверждена человеком. Правка на доске создаст новую версию "
            + "и не отменит проверку."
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
    state.panelAlert = null;
    renderPanel();
  }

  function actionForm(card) {
    const wrap = el("div", "action-form");
    const error = el("p", "form-error");
    error.hidden = true;

    const cancel = el("button", "btn ghost small", "Отмена");
    cancel.type = "button";
    cancel.addEventListener("click", () => {
      state.action = null;
      renderPanel();
    });

    const row = (...buttons) => {
      const line = el("div", "row");
      line.append(...buttons);
      return line;
    };

    if (state.action === "reject") {
      wrap.append(el("h5", null, "Отклонение карточки"));
      const reason = document.createElement("textarea");
      reason.rows = 3;
      reason.placeholder = "Причина отклонения — попадёт в историю карточки";
      const label = el("label");
      label.append("Причина", reason);

      const go = el("button", "btn danger small", "Отклонить карточку");
      go.type = "button";
      go.addEventListener("click", () => {
        const text = reason.value.trim();
        if (!text) {
          error.textContent = "Причина обязательна: без неё сервер отклонит запрос.";
          error.hidden = false;
          return;
        }
        act("reject", { reason: text }, "Карточка отклонена");
      });

      wrap.append(label, error, row(cancel, go));
      return wrap;
    }

    if (state.action === "flag") {
      wrap.append(el("h5", null, "Пометить для проверки"));
      const text = document.createElement("textarea");
      text.rows = 2;
      text.placeholder = "Что именно нужно проверить";
      const label = el("label");
      label.append("Текст проверки", text);

      const go = el("button", "btn warn small", "Пометить на проверку");
      go.type = "button";
      go.addEventListener("click", () => {
        const value = text.value.trim();
        if (!value) {
          error.textContent = "Опишите, что нужно проверить.";
          error.hidden = false;
          return;
        }
        act("flag", { needs_check: [value] }, "Карточка помечена на проверку");
      });

      wrap.append(label, error, row(cancel, go));
      return wrap;
    }

    return wrap;
  }

  function descriptionSection(card) {
    const node = el("section", "section");
    node.append(el("h4", null, "Описание"));

    const text = fullDescription(card);
    if (text) {
      node.append(el("p", "readable", text));
    } else {
      node.append(
        el(
          "p",
          "muted",
          "Описание не заполнено. Заголовок используется как краткая подпись узла."
        )
      );
    }

    const data = card.data && typeof card.data === "object" ? card.data : {};
    const skip = new Set(["description", "summary", "text", "note", "essence", "short"]);
    const entries = Object.entries(data).filter(([key, value]) => {
      if (skip.has(key)) return false;
      if (value === null || value === undefined) return false;
      if (typeof value === "string" && !value.trim()) return false;
      return true;
    });
    if (entries.length) {
      const list = el("dl", "kv");
      for (const [key, value] of entries) {
        list.append(el("dt", null, key), el("dd", null, formatValue(value)));
      }
      node.append(list);
    }

    if (Object.keys(data).length) {
      const details = document.createElement("details");
      details.className = "raw";
      const summary = document.createElement("summary");
      summary.textContent = "Данные карточки (JSON)";
      const pre = el("pre", null, JSON.stringify(data, null, 2));
      details.append(summary, pre);
      node.append(details);
    }
    return node;
  }

  function sourcesSection(card) {
    const node = el("section", "section");
    const refs = Array.isArray(card.source_refs) ? card.source_refs : [];
    const role = roleFor(card);

    const head = el("div", "meta-chips");
    head.style.marginBottom = "8px";
    head.append(el("h4", null, "Источники"));
    head.append(
      el("span", `role-chip role-${role}`, ROLE_LABELS[role] || "источник")
    );
    node.append(head);

    if (!refs.length) {
      node.append(
        el(
          "p",
          "muted",
          "Источники не привязаны (source_refs пуст). Без источника карточку "
            + "нельзя подтвердить — сервер вернёт блокер."
        )
      );
      return node;
    }

    const list = el("ul", "refs");
    refs.forEach((ref, index) => {
      const info = refInfo(ref);
      const item = el("li");
      const button = el("button", `ref-row${state.selectedRef === index ? " active" : ""}`);
      button.type = "button";
      button.title = "Показать цитату и поля источника";
      button.addEventListener("click", () => {
        state.selectedRef = state.selectedRef === index ? null : index;
        renderPanel();
        if (state.selectedRef !== null) {
          requestAnimationFrame(() => {
            const detail = document.querySelector("#panel-body .ref-detail");
            if (detail) detail.scrollIntoView({ block: "nearest" });
          });
        }
      });

      const top = el("div", "ref-top");
      top.append(el("span", "ref-doc", info.doc));
      button.append(top);
      if (info.meta) button.append(el("div", "ref-meta", info.meta));
      if (info.quote) button.append(el("div", "ref-quote", info.quote));
      item.append(button);
      list.append(item);
    });
    node.append(list);

    if (state.selectedRef !== null && refs[state.selectedRef] !== undefined) {
      const info = refInfo(refs[state.selectedRef]);
      const detail = el("div", "ref-detail");
      detail.append(
        el(
          "blockquote",
          null,
          info.quote || "Цитата не указана — в источнике есть только ссылка на документ."
        )
      );
      const fields = el("div", "ref-fields");
      for (const [key, value] of Object.entries(info.raw || {})) {
        if (key === "quote" || value === null || value === undefined || value === "") continue;
        fields.append(el("span", "chip", `${key}: ${clip(formatValue(value), 90)}`));
      }
      detail.append(fields);
      node.append(detail);
    }
    return node;
  }

  function linksSection(card) {
    const node = el("section", "section");
    node.append(el("h4", null, "Связи (links)"));
    const links = Array.isArray(card.links) ? card.links : [];
    if (!links.length) {
      node.append(
        el(
          "p",
          "muted",
          "Связей нет. Добавьте их кнопкой «Привязать» на доске карточек."
        )
      );
      return node;
    }

    const list = el("ul", "links-list");
    for (const link of links) {
      const targetId = String((link && link.to) || "");
      const rel = String((link && link.rel) || "");
      const target = state.cards.find((item) => item.id === targetId);
      const item = el("li");
      const button = el("button", "link-row");
      button.type = "button";
      button.title = target
        ? "Открыть карточку-соседа на карте"
        : "Карточка-сосед вне текущего фильтра — откройте её на доске";
      button.append(el("span", "rel", relLabel(rel)));
      button.append(el("span", "to", target ? target.title || targetId : targetId || "(без id)"));
      if (!target) button.append(el("span", "outside", "вне фильтра"));
      button.addEventListener("click", () => {
        if (target) {
          openCardPanel(target.id);
        } else if (targetId) {
          notify("Связанная карточка не попала в текущий фильтр по делу.", "warn");
        }
      });
      item.append(button);
      list.append(item);
    }
    node.append(list);
    return node;
  }

  function needsSection(card) {
    const node = el("section", "section");
    node.append(el("h4", null, "Что требует проверки (needs_check)"));
    if (!countNeeds(card)) {
      node.append(el("p", "muted", "Непроверенных пунктов нет."));
      return node;
    }
    const list = el("ul", "flags");
    for (const text of card.needs_check) {
      list.append(el("li", null, `⚠ ${text}`));
    }
    node.append(list);
    return node;
  }

  function historySection(card) {
    const node = el("section", "section");
    node.append(el("h4", null, "История (history)"));
    const history = Array.isArray(card.history) ? card.history.slice().reverse() : [];
    if (!history.length) {
      node.append(el("p", "muted", "Записей пока нет."));
      return node;
    }
    const list = el("ul", "history");
    for (const entry of history) {
      const item = el("li");
      item.append(el("div", "when", formatDate(entry.ts)));
      item.append(el("div", "what", entry.what || "—"));
      if (entry.who) item.append(el("div", "who", `кто: ${entry.who}`));
      list.append(item);
    }
    node.append(list);
    return node;
  }

  // ── Действия над карточкой ──────────────────────────────────────

  async function act(action, payload, successText) {
    const card = state.cards.find((item) => item.id === state.selectedId);
    if (!card || state.busy) return;

    state.busy = true;
    state.panelAlert = null;
    renderPanel();
    const body = $("panel-body");
    body.querySelectorAll("button, textarea, input").forEach((control) => {
      control.disabled = true;
    });

    try {
      const updated = await request(
        `/api/cards/${encodeURIComponent(card.id)}/action`,
        {
          method: "POST",
          body: JSON.stringify({ action, payload }),
        }
      );
      const index = state.cards.findIndex((item) => item.id === card.id);
      if (index >= 0) state.cards[index] = updated;
      state.action = null;
      state.selectedRef = null;
      state.panelAlert = { kind: "ok", title: "Готово", text: successText };
      notify(successText);
      render();
    } catch (err) {
      let title = "Не получилось выполнить действие";
      let kind = "error";
      if (err instanceof ApiError && err.status === 409) {
        title = "Действие заблокировано";
        kind = "warn";
      } else if (err instanceof ApiError && err.status === 422) {
        title = "Проверьте данные";
        kind = "warn";
      } else if (err instanceof ApiError && err.status === 404) {
        title = "Карточка не найдена";
        kind = "error";
      }
      state.panelAlert = {
        kind,
        title,
        text: err instanceof ApiError && err.status === 404
          ? "Возможно, её удалили. Обновите карту."
          : describeError(err),
      };
      renderPanel();
    } finally {
      state.busy = false;
    }
  }

  // ── Загрузка ────────────────────────────────────────────────────

  async function load() {
    const seq = state.loadSeq + 1;
    state.loadSeq = seq;
    state.loading = true;
    clearMapAlert();
    const submit = document.querySelector("#case-form button");
    if (submit) {
      submit.disabled = true;
      submit.textContent = "Загрузка…";
    }

    const params = new URLSearchParams();
    if (state.caseId) params.set("case_id", state.caseId);
    const query = params.toString();

    try {
      const cards = await request(`/api/cards${query ? `?${query}` : ""}`);
      if (seq !== state.loadSeq) return;
      state.cards = Array.isArray(cards) ? cards : [];
      state.loadFailed = false;
      for (const card of state.cards) {
        if (card.case_id) state.knownCases.add(card.case_id);
      }
      renderCaseOptions();

      if (state.pendingCard) {
        const wanted = state.pendingCard;
        state.pendingCard = "";
        if (state.cards.some((card) => card.id === wanted)) {
          state.selectedId = wanted;
        } else {
          notify("Карточка из ссылки не попала в выбранный фильтр.", "warn");
        }
      }

      state.loading = false;
      state.needsFit = true;
      render();
      syncUrl();
      checkHealth();
    } catch (err) {
      if (seq !== state.loadSeq) return;
      state.loading = false;
      state.loadFailed = true;
      state.cards = [];
      state.needsFit = true;
      render();
      const hint =
        err instanceof ApiError && err.status === 401
          ? "Нажмите «Ключ» и вставьте токен доступа."
          : "Проверьте, что служба запущена, и повторите.";
      showMapAlert("Не удалось загрузить карточки", `${describeError(err)} ${hint}`);
    } finally {
      if (seq === state.loadSeq) {
        state.loading = false;
        const button = document.querySelector("#case-form button");
        if (button) {
          button.disabled = false;
          button.textContent = "Показать";
        }
      }
    }
  }

  function applyCase() {
    const value = $("f-case").value.trim();
    state.selectedId = null;
    state.selectedRef = null;
    state.action = null;
    state.panelAlert = null;
    state.pendingCard = "";
    state.caseId = value;
    closeFolder();
    syncUrl();
    syncAutobuildUi();
    load();
  }

  function syncUrl() {
    const params = new URLSearchParams();
    if (state.caseId) params.set("case", state.caseId);
    if (state.selectedId) params.set("card", state.selectedId);
    if (state.activeStage) params.set("stage", state.activeStage);
    const query = params.toString();
    window.history.replaceState(
      null,
      "",
      `${window.location.pathname}${query ? `?${query}` : ""}`
    );
  }

  function readUrl() {
    const params = new URLSearchParams(window.location.search);
    const caseId = (params.get("case") || params.get("case_id") || "").trim();
    state.caseId = caseId;
    $("f-case").value = caseId;
    state.pendingCard = (params.get("card") || "").trim();
    const stage = (params.get("stage") || "").trim();
    state.activeStage = LADDER.some((step) => step.id === stage) ? stage : null;
  }

  // ── Зум и панорама ──────────────────────────────────────────────

  function applyView() {
    $("world").style.transform =
      `translate(${state.panX}px, ${state.panY}px) scale(${state.zoom})`;
    $("zoom-pct").textContent = `${Math.round(state.zoom * 100)} %`;
  }

  function setZoomAt(nextZoom, clientX, clientY) {
    const zoom = clamp(nextZoom, 0.25, 1.8);
    const rect = $("canvas").getBoundingClientRect();
    const px = clientX === undefined ? rect.width / 2 : clientX - rect.left;
    const py = clientY === undefined ? rect.height / 2 : clientY - rect.top;
    const ratio = zoom / state.zoom;
    state.panX = px - (px - state.panX) * ratio;
    state.panY = py - (py - state.panY) * ratio;
    state.zoom = zoom;
    applyView();
  }

  function fitView() {
    if (!state.worldW || !state.worldH) return;
    const rect = $("canvas").getBoundingClientRect();
    const zoom = clamp(
      Math.min(
        (rect.width - 44) / state.worldW,
        (rect.height - 44) / state.worldH,
        1
      ),
      0.25,
      1.8
    );
    state.zoom = zoom;
    state.panX = (rect.width - state.worldW * zoom) / 2;
    state.panY = (rect.height - state.worldH * zoom) / 2;
    applyView();
  }

  // Первый экран: если целиком карта влезает читаемо — вписываем; если
  // нет, показываем начало конвейера в рабочем масштабе. Уменьшенная до
  // нечитаемости схема выглядит красиво на скриншоте и бесполезна в работе.
  function initialView() {
    if (!state.worldW || !state.worldH) return;
    const rect = $("canvas").getBoundingClientRect();
    const fit = Math.min(
      (rect.width - 44) / state.worldW,
      (rect.height - 44) / state.worldH,
      1
    );
    if (fit >= 0.7) {
      fitView();
      return;
    }
    state.zoom = 0.7;
    state.panX = 38;
    state.panY = Math.max(52, (rect.height - state.worldH * 0.7) / 2);
    applyView();
  }

  function toggleStage(stageId) {
    if (state.collapsed.has(stageId)) {
      state.collapsed.delete(stageId);
    } else {
      state.collapsed.add(stageId);
    }
    const column = document.querySelector(
      `#stages .stage[data-stage="${CSS.escape(stageId)}"]`
    );
    if (!column) return;
    const collapsed = state.collapsed.has(stageId);
    column.classList.toggle("collapsed", collapsed);
    const toggle = column.querySelector(".stage-toggle");
    if (toggle) {
      toggle.textContent = collapsed ? "＋" : "−";
      toggle.title = collapsed ? "Развернуть этап" : "Свернуть этап";
      toggle.setAttribute("aria-label", toggle.title);
    }
    layoutStages();
    drawWires();
    window.setTimeout(() => {
      layoutStages();
      drawWires();
    }, 220);
  }

  // ── События ─────────────────────────────────────────────────────

  function syncAutobuildUi() {
    const btn = $("btn-autobuild");
    const status = $("autobuild-status");
    const hasCase = Boolean(state.caseId && state.caseId.trim());
    if (btn) btn.hidden = !hasCase;
    if (status && !hasCase) status.textContent = "";
  }

  async function autobuildCards() {
    const btn = $("btn-autobuild");
    const status = $("autobuild-status");
    const caseId = (state.caseId || "").trim();
    if (!caseId) {
      if (status) status.textContent = "??????? ???????? ????.";
      notify("??????? ???????? ????.", "warn");
      syncAutobuildUi();
      return;
    }
    if (btn) btn.disabled = true;
    if (status) status.textContent = "??????? ?????????";
    try {
      const created = await request("/api/cards/autobuild", {
        method: "POST",
        body: JSON.stringify({ case_id: caseId }),
      });
      const count = Array.isArray(created) ? created.length : 0;
      const message = count > 0 ? `??????? ????????: ${count}` : "????? ???????? ???";
      if (status) status.textContent = message;
      notify(message, count > 0 ? "ok" : "warn");
      await load();
    } catch (err) {
      const message = `?? ??????? ??????? ????????. ${describeError(err)}`;
      if (status) status.textContent = "?????? ??????????";
      showMapAlert("?????? ??????????", message, "error");
      notify("?? ??????? ??????? ???????? ?? ????.", "error");
    } finally {
      if (btn) btn.disabled = false;
      syncAutobuildUi();
    }
  }

  function bindEvents() {
    $("case-form").addEventListener("submit", (event) => {
      event.preventDefault();
      applyCase();
    });

    const stageReset = $("stage-reset");
    if (stageReset) {
      stageReset.addEventListener("click", () => clearActiveStage({ focusReset: true }));
    }

    const autobuildBtn = $("btn-autobuild");
    if (autobuildBtn) {
      autobuildBtn.addEventListener("click", () => { autobuildCards(); });
    }

    $("f-case").addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        applyCase();
      }
    });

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
      loadCases();
      load();
    });

    $("panel-close").addEventListener("click", clearSelection);

    const canvas = $("canvas");
    canvas.addEventListener("wheel", (event) => {
      event.preventDefault();
      const factor = event.deltaY < 0 ? 1.12 : 1 / 1.12;
      setZoomAt(state.zoom * factor, event.clientX, event.clientY);
    }, { passive: false });

    let drag = null;
    canvas.addEventListener("pointerdown", (event) => {
      if (event.button !== 0) return;
      if (
        event.target.closest(
          "button, a, input, select, textarea, .pnode, .stage-head, .folder-pop"
        )
      ) {
        return;
      }
      drag = {
        x: event.clientX,
        y: event.clientY,
        panX: state.panX,
        panY: state.panY,
        moved: false,
      };
      canvas.classList.add("panning");
      try {
        canvas.setPointerCapture(event.pointerId);
      } catch {
        // Захват указателя не критичен: панорама работает и без него.
      }
    });

    canvas.addEventListener("pointermove", (event) => {
      if (!drag) return;
      const dx = event.clientX - drag.x;
      const dy = event.clientY - drag.y;
      if (Math.abs(dx) + Math.abs(dy) > 3) drag.moved = true;
      state.panX = drag.panX + dx;
      state.panY = drag.panY + dy;
      applyView();
    });

    const endDrag = (event) => {
      if (!drag) return;
      const moved = drag.moved;
      drag = null;
      canvas.classList.remove("panning");
      try {
        canvas.releasePointerCapture(event.pointerId);
      } catch {
        // Указатель мог быть уже отпущен.
      }
      if (!moved) clearSelection();
    };

    canvas.addEventListener("pointerup", endDrag);
    canvas.addEventListener("pointercancel", (event) => {
      if (!drag) return;
      drag = null;
      canvas.classList.remove("panning");
      try {
        canvas.releasePointerCapture(event.pointerId);
      } catch {
        // Указатель мог быть уже отпущен.
      }
    });

    $("zoom-in").addEventListener("click", () => setZoomAt(state.zoom * 1.15));
    $("zoom-out").addEventListener("click", () => setZoomAt(state.zoom / 1.15));
    $("zoom-fit").addEventListener("click", fitView);

    document.addEventListener("pointerdown", (event) => {
      if (state.openFolder && !event.target.closest(".pnode")) closeFolder();
    });

    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape") {
        if (state.openFolder) {
          closeFolder();
          return;
        }
        if (state.selectedId) {
          clearSelection();
          return;
        }
      }
      if (event.target.closest("input, textarea, select")) return;
      if (event.key === "+" || event.key === "=") {
        event.preventDefault();
        setZoomAt(state.zoom * 1.15);
      } else if (event.key === "-" || event.key === "_") {
        event.preventDefault();
        setZoomAt(state.zoom / 1.15);
      } else if (event.key === "0") {
        event.preventDefault();
        fitView();
      }
    });

    window.addEventListener("resize", () => {
      layoutStages();
      drawWires();
    });
  }

  // ── Запуск ──────────────────────────────────────────────────────

  function init() {
    readUrl();
    bindEvents();
    syncAutobuildUi();
    applyView();
    checkHealth();
    // Пустые этапы видны сразу: пока API отвечает, пользователь уже читает
    // структуру конвейера, а не смотрит на пустое поле.
    state.loading = true;
    render();
    loadCases();
    load();
  }

  init();
})();
