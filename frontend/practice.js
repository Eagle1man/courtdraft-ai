/* Практика суда и судьи по составу: аналитика опубликованных актов.
 *
 * Зависимостей нет — обычный ES2020. Задача страницы — честно показать
 * ответ GET /api/practice/judge и не достроить недостающее: если сервер
 * вернул пустую выборку или ошибку, пользователь видит причину, а не
 * примеры «из головы».
 *
 * Два правила важнее оформления:
 *   1) любое утверждение на экране приходит из ответа сервера;
 *   2) это ориентир по опубликованным актам, а не прогноз исхода дела.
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

  const TOKEN_KEYS = ["courtdraft_token", "courtdraft_access_token", "access_token"];

  const DEFAULT_DISCLAIMER =
    "Аналитика опубликованных актов; ориентир для проверки, не прогноз исхода дела.";

  const OUTCOMES = [
    {
      id: "satisfied",
      label: "требования удовлетворены",
      short: "удовлетворено",
      dot: "dot-satisfied",
      seg: "seg-satisfied",
    },
    {
      id: "denied",
      label: "в удовлетворении отказано",
      short: "отказано",
      dot: "dot-denied",
      seg: "seg-denied",
    },
    {
      id: "partial",
      label: "удовлетворены частично",
      short: "частично",
      dot: "dot-partial",
      seg: "seg-partial",
    },
    {
      id: "other",
      label: "иной исход / не указано",
      short: "иное",
      dot: "dot-other",
      seg: "seg-other",
    },
  ];

  const APPEAL = [
    {
      id: "upheld",
      label: "оставлено без изменения",
      dot: "dot-upheld",
      seg: "seg-upheld",
    },
    {
      id: "overturned",
      label: "отменено или изменено",
      dot: "dot-overturned",
      seg: "seg-overturned",
    },
    {
      id: "other",
      label: "иной результат / не указано",
      dot: "dot-appeal-other",
      seg: "seg-appeal-other",
    },
  ];

  const OUTCOME_BY_ID = Object.fromEntries(OUTCOMES.map((item) => [item.id, item]));

  const ACT_FORMS = ["акт", "акта", "актов"];

  // Инстанции приходят кодами; неизвестный код показываем как есть, а не
  // переводим догадкой.
  const INSTANCE_LABELS = {
    first: "первая инстанция",
    first_instance: "первая инстанция",
    trial: "первая инстанция",
    appeal: "апелляция",
    appellate: "апелляция",
    appeal_instance: "апелляция",
    cassation: "кассация",
    cassation_instance: "кассация",
    supervisory: "надзор",
    supervision: "надзор",
    supreme: "верховный суд",
    supreme_court: "верховный суд",
  };

  const state = {
    controller: null,
    lastQuery: null,
    toastTimer: null,
  };

  // ── Мелкие помощники ────────────────────────────────────────────

  const $ = (id) => document.getElementById(id);

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function asText(value) {
    if (typeof value === "string") return value.trim();
    if (typeof value === "number" || typeof value === "boolean") {
      return String(value);
    }
    return "";
  }

  // Отрицательные и нечисловые значения считаем нулём: показывать
  // «-3 акта» нельзя, а придумывать число вместо мусора — тем более.
  function asCount(value) {
    const number = Number(value);
    if (!Number.isFinite(number) || number <= 0) return 0;
    return Math.trunc(number);
  }

  function asMaybeCount(value) {
    if (value === null || value === undefined || value === "") return null;
    const number = Number(value);
    if (!Number.isFinite(number) || number < 0) return null;
    return Math.trunc(number);
  }

  function plural(number, forms) {
    const n10 = number % 10;
    const n100 = number % 100;
    if (n10 === 1 && n100 !== 11) return forms[0];
    if (n10 >= 2 && n10 <= 4 && (n100 < 10 || n100 >= 20)) return forms[1];
    return forms[2];
  }

  function formatNumber(value) {
    return Number(value).toLocaleString("ru-RU");
  }

  function sumCounts(counts, definitions) {
    return definitions.reduce((sum, item) => sum + (counts[item.id] || 0), 0);
  }

  function percentLabel(count, total) {
    if (!total) return "0 %";
    const value = (count / total) * 100;
    const rounded = value >= 10 ? Math.round(value) : Math.round(value * 10) / 10;
    return `${String(rounded).replace(".", ",")} %`;
  }

  function formatDate(value) {
    const raw = asText(value);
    if (!raw) return "";
    // ISO-дату разбираем регулярным выражением: new Date("2024-03-12")
    // трактует её как UTC и на западных часовых поясах сдвигает на день.
    const iso = /^(\d{4})-(\d{2})-(\d{2})/.exec(raw);
    if (iso) return `${iso[3]}.${iso[2]}.${iso[1]}`;
    const local = /^(\d{2})[./](\d{2})[./](\d{4})$/.exec(raw);
    if (local) return `${local[1]}.${local[2]}.${local[3]}`;
    const parsed = new Date(raw);
    if (!Number.isNaN(parsed.getTime())) {
      return parsed.toLocaleDateString("ru-RU");
    }
    return raw;
  }

  function dateKey(value) {
    const raw = asText(value);
    const iso = /^(\d{4})-(\d{2})-(\d{2})/.exec(raw);
    if (iso) {
      return Date.UTC(Number(iso[1]), Number(iso[2]) - 1, Number(iso[3]));
    }
    const parsed = Date.parse(raw);
    return Number.isNaN(parsed) ? 0 : parsed;
  }

  // Ссылку ставим только на http(s), чтобы ответ сервера не мог подсунуть
  // javascript:-адрес в href.
  function httpUrl(value) {
    const raw = asText(value);
    if (!/^https?:\/\//i.test(raw)) return "";
    try {
      const parsed = new URL(raw);
      if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return "";
      return parsed.href;
    } catch {
      return "";
    }
  }

  function instanceLabel(value) {
    const raw = asText(value);
    if (!raw) return "";
    const key = raw.toLowerCase().replace(/[\s-]+/g, "_");
    return INSTANCE_LABELS[key] || raw;
  }

  function articleLabel(value) {
    const raw = asText(value);
    if (!raw) return "";
    // \b в JavaScript не работает после кириллицы, поэтому проверяем
    // префикс явно, а не через границу слова.
    return /^(ст\.?\s*|статья\s+)/i.test(raw) ? raw : `статья ${raw}`;
  }

  function yearsLabel(query) {
    if (query.year_from && query.year_to) {
      return `${query.year_from}–${query.year_to}`;
    }
    if (query.year_from) return `с ${query.year_from}`;
    if (query.year_to) return `по ${query.year_to}`;
    return "";
  }

  // ── Токен и запросы ─────────────────────────────────────────────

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

  async function request(path, options = {}) {
    const headers = {
      Accept: "application/json",
      ...authHeaders(),
      ...(options.headers || {}),
    };
    let response = null;

    for (let attempt = 1; attempt <= 2; attempt += 1) {
      try {
        response = await fetch(API + path, { ...options, headers });
        break;
      } catch (err) {
        if (err && err.name === "AbortError") throw err;
        if (attempt === 2) {
          throw new ApiError(
            0,
            "Нет связи с программой. Проверьте, что она запущена, и повторите запрос."
          );
        }
        await new Promise((resolve) => window.setTimeout(resolve, 350));
      }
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

  // ── Нормализация ответа ─────────────────────────────────────────

  function normalizeMotivations(raw) {
    if (!Array.isArray(raw)) return [];
    const list = [];
    for (const item of raw) {
      if (!item || typeof item !== "object") continue;
      const text = asText(item.text);
      if (!text) continue;
      list.push({ text, count: asMaybeCount(item.count) });
    }
    return list;
  }

  function normalizeItem(raw) {
    const caseRef =
      asText(raw.case_ref) ||
      asText(raw.case_number) ||
      asText(raw.id) ||
      "Акт без реквизитов";
    const source = asText(raw.source);
    const sourceUrl =
      httpUrl(raw.source_url) || httpUrl(raw.url) || httpUrl(source);
    return {
      case_ref: caseRef,
      court: asText(raw.court),
      judge: asText(raw.judge),
      decision_date: asText(raw.decision_date),
      instance: asText(raw.instance),
      outcome: asText(raw.outcome),
      summary: asText(raw.summary),
      quote: asText(raw.quote),
      official: raw.official === true,
      source,
      source_url: sourceUrl,
    };
  }

  function normalizePayload(raw) {
    const source =
      raw && typeof raw === "object" && !Array.isArray(raw) ? raw : {};
    const outcomes = {};
    for (const item of OUTCOMES) {
      const block = source.outcomes;
      outcomes[item.id] = asCount(block && block[item.id]);
    }
    const appeal = {};
    for (const item of APPEAL) {
      const block = source.appeal;
      appeal[item.id] = asCount(block && block[item.id]);
    }

    const items = Array.isArray(source.items)
      ? source.items
          .filter((item) => item && typeof item === "object")
          .map(normalizeItem)
      : [];

    const outcomeSum = sumCounts(outcomes, OUTCOMES);
    const total = asCount(source.total) || outcomeSum || items.length;

    return {
      court: asText(source.court),
      judge: asText(source.judge) || null,
      article: asText(source.article),
      judge_matched: source.judge_matched === true,
      total,
      outcomes,
      appeal,
      motivations: normalizeMotivations(source.motivations),
      items,
      disclaimer: asText(source.disclaimer),
      empty_reason: asText(source.empty_reason) || null,
    };
  }

  // ── Полосы и легенды ────────────────────────────────────────────

  function renderSegBar(container, definitions, counts, total, emptyText, ariaLabel) {
    container.textContent = "";
    const isEmpty = total <= 0;
    container.classList.toggle("is-empty", isEmpty);

    if (isEmpty) {
      container.textContent = emptyText;
      container.setAttribute("aria-label", `${ariaLabel}: ${emptyText}`);
      return;
    }

    for (const item of definitions) {
      const count = counts[item.id] || 0;
      if (!count) continue;
      const segment = el("span", `seg ${item.seg}`);
      segment.style.width = `${(count / total) * 100}%`;
      segment.title = `${item.label}: ${formatNumber(count)} (${percentLabel(count, total)})`;
      segment.setAttribute("aria-hidden", "true");
      container.append(segment);
    }

    const summary = definitions
      .map((item) => `${item.label}: ${formatNumber(counts[item.id] || 0)} (${percentLabel(counts[item.id] || 0, total)})`)
      .join("; ");
    container.setAttribute("aria-label", `${ariaLabel}. ${summary}`);
  }

  function renderLegend(container, definitions, counts, total) {
    container.textContent = "";
    for (const item of definitions) {
      const count = counts[item.id] || 0;
      const row = el("li");
      row.append(el("span", `lg-dot ${item.dot}`));
      row.append(el("span", "lg-label", item.label));
      row.append(el("span", "lg-num", formatNumber(count)));
      row.append(el("span", "lg-pct", percentLabel(count, total)));
      row.title = `${item.label}: ${formatNumber(count)} (${percentLabel(count, total)})`;
      container.append(row);
    }
  }

  // ── Состояния экрана ────────────────────────────────────────────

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

  function showAlert(title, text, kind = "warn") {
    const box = $("page-alert");
    box.hidden = false;
    box.className = `alert ${kind}`;
    box.textContent = "";
    box.append(el("strong", null, title), el("p", null, text));
  }

  function hideAlert() {
    const box = $("page-alert");
    box.hidden = true;
    box.textContent = "";
  }

  function showState(kind, title, text, retry) {
    const box = $("state");
    box.hidden = false;
    box.className = `state ${kind}`;

    const icon = $("state-icon");
    icon.className = kind === "loading" ? "spinner" : "state-icon";
    icon.textContent = kind === "loading"
      ? ""
      : kind === "error"
        ? "!"
        : kind === "empty"
          ? "∅"
          : "⌕";

    $("state-title").textContent = title;
    $("state-text").textContent = text;
    $("state-retry").hidden = !retry;
  }

  function hideState() {
    $("state").hidden = true;
  }

  function setBusy(busy) {
    $("btn-show").disabled = busy;
    $("filters").setAttribute("aria-busy", busy ? "true" : "false");
  }

  // ── Фильтры и адрес ─────────────────────────────────────────────

  function readYear(inputId, name) {
    const raw = $(inputId).value.trim();
    if (!raw) return { value: null, error: null };
    if (!/^\d{4}$/.test(raw)) {
      return {
        value: null,
        error: `${name}: укажите год четырьмя цифрами, например 2024.`,
      };
    }
    const value = Number(raw);
    if (value < 1900 || value > 2100) {
      return {
        value: null,
        error: `${name}: год должен быть между 1900 и 2100.`,
      };
    }
    return { value, error: null };
  }

  function readForm() {
    hideAlert();
    const court = $("f-court").value.trim();
    const judge = $("f-judge").value.trim();
    const article = $("f-article").value.trim();

    if (!court) {
      showAlert("Укажите суд", "Без суда выборка получится несопоставимой: нужен хотя бы один суд.");
      $("f-court").focus();
      return null;
    }
    if (!article) {
      showAlert("Укажите статью", "Практика показывается по конкретной статье — без неё выборка не имеет смысла.");
      $("f-article").focus();
      return null;
    }

    const yearFrom = readYear("f-year-from", "Год с");
    if (yearFrom.error) {
      showAlert("Проверьте годы", yearFrom.error);
      $("f-year-from").focus();
      return null;
    }
    const yearTo = readYear("f-year-to", "Год по");
    if (yearTo.error) {
      showAlert("Проверьте годы", yearTo.error);
      $("f-year-to").focus();
      return null;
    }
    if (yearFrom.value && yearTo.value && yearFrom.value > yearTo.value) {
      showAlert("Проверьте годы", "Год «с» не может быть больше года «по».");
      $("f-year-from").focus();
      return null;
    }

    return {
      court,
      judge,
      article,
      year_from: yearFrom.value,
      year_to: yearTo.value,
    };
  }

  function buildPracticePayload(query) {
    const payload = {
      court: query.court,
      article: query.article,
    };
    if (query.judge) payload.judge = query.judge;
    if (query.year_from != null) payload.year_from = query.year_from;
    if (query.year_to != null) payload.year_to = query.year_to;
    return payload;
  }

  function writeUrl(query) {
    try {
      // ФИО судьи намеренно не попадает в URL: ссылка может быть переслана,
      // а имя судьи — персональные данные. В API-запрос judge передаётся отдельно.
      const params = new URLSearchParams();
      params.set("court", query.court);
      params.set("article", query.article);
      if (query.year_from) params.set("year_from", String(query.year_from));
      if (query.year_to) params.set("year_to", String(query.year_to));
      const url = `${window.location.pathname}?${params.toString()}`;
      window.history.replaceState(null, "", url);
    } catch {
      // Адресная строка — удобство, а не условие работы.
    }
  }

  function clearUrl() {
    try {
      window.history.replaceState(null, "", window.location.pathname);
    } catch {
      // См. writeUrl.
    }
  }

  function readUrl() {
    try {
      const params = new URLSearchParams(window.location.search);
      if (params.get("court")) $("f-court").value = params.get("court");
      // judge намеренно не читаем из URL (ПДн не должны попадать в ссылку).
      if (params.get("article")) $("f-article").value = params.get("article");
      if (params.get("year_from")) $("f-year-from").value = params.get("year_from");
      if (params.get("year_to")) $("f-year-to").value = params.get("year_to");
    } catch {
      // Битый query string не должен мешать странице открыться.
    }
  }

  // ── Отрисовка ───────────────────────────────────────────────────

  function scopeText(query, payload) {
    if (!query) return "";
    const parts = [];
    const court = (payload && payload.court) || query.court;
    if (court) parts.push(court);
    const article = (payload && payload.article) || query.article;
    if (article) parts.push(articleLabel(article));
    if (query.judge) {
      if (payload && payload.judge_matched === false) {
        parts.push("без привязки к судье");
      } else {
        parts.push(`судья ${(payload && payload.judge) || query.judge}`);
      }
    }
    const years = yearsLabel(query);
    if (years) parts.push(years);
    return parts.join(" · ");
  }

  function renderJudgeFallback(payload, query) {
    const box = $("judge-fallback");
    box.hidden = true;
    box.textContent = "";

    const judge = asText(query.judge);
    if (!judge || payload.judge_matched !== false) return;

    const court = payload.court || asText(query.court);
    const hasData = payload.total > 0 || payload.items.length > 0;
    let text;
    if (!hasData) {
      text = court
        ? `По судье «${judge}» совпадений в опубликованных актах нет, и практика суда «${court}» по этим фильтрам пуста. Пустую выборку примерами не заполняем; это не характеристика судьи.`
        : `По судье «${judge}» совпадений в опубликованных актах нет, и практика суда по этим фильтрам пуста. Пустую выборку примерами не заполняем; это не характеристика судьи.`;
    } else {
      text = court
        ? `По судье «${judge}» совпадений в опубликованных актах нет. Ниже — практика суда «${court}» без привязки к судье. Это не характеристика судьи.`
        : `По судье «${judge}» совпадений в опубликованных актах нет. Ниже — практика суда без привязки к судье. Это не характеристика судьи.`;
    }

    box.hidden = false;
    box.append(
      el("strong", null, "Практика судьи не найдена, показана практика суда"),
      el("p", null, text)
    );
  }

  function renderStats(payload) {
    const outcomeTotal = sumCounts(payload.outcomes, OUTCOMES);
    const appealTotal = sumCounts(payload.appeal, APPEAL);
    const listed = payload.items.length;

    $("stat-total").textContent = formatNumber(payload.total);
    $("stat-caption").textContent = listed !== payload.total
      ? `в выборке; в списке ниже — ${formatNumber(listed)}`
      : "в выборке по заданным фильтрам";

    $("outcomes-note").textContent = outcomeTotal
      ? `${formatNumber(outcomeTotal)} ${plural(outcomeTotal, ACT_FORMS)} с указанным исходом`
      : "распределение не указано";

    renderSegBar(
      $("outcomes-bar"),
      OUTCOMES,
      payload.outcomes,
      outcomeTotal,
      "распределение не указано",
      "Распределение исходов"
    );
    renderLegend($("outcomes-legend"), OUTCOMES, payload.outcomes, outcomeTotal);

    $("appeal-note").textContent = appealTotal
      ? `${formatNumber(appealTotal)} ${plural(appealTotal, ACT_FORMS)} с результатом апелляции`
      : "сведений об апелляции нет";

    renderSegBar(
      $("appeal-bar"),
      APPEAL,
      payload.appeal,
      appealTotal,
      "сведений об апелляции нет",
      "Результаты апелляции"
    );
    renderLegend($("appeal-legend"), APPEAL, payload.appeal, appealTotal);
  }

  function renderMotivations(payload) {
    const list = $("motivations-list");
    list.textContent = "";
    $("motivations-count").textContent = formatNumber(payload.motivations.length);
    $("motivations-count").title =
      `Мотивировок в ответе: ${formatNumber(payload.motivations.length)}`;

    const hasItems = payload.motivations.length > 0;
    list.hidden = !hasItems;
    $("motivations-empty").hidden = hasItems;

    for (const item of payload.motivations) {
      const row = el("li", "motivation");
      row.append(el("span", "mot-text", item.text));
      if (item.count !== null) {
        const badge = el("span", "mot-count", formatNumber(item.count));
        badge.title =
          `Встречается в ${formatNumber(item.count)} ${plural(item.count, ACT_FORMS)}`;
        row.append(badge);
      }
      list.append(row);
    }
  }

  function actEl(act) {
    const node = el("article", "act");

    const head = el("div", "act-head");
    head.append(el("p", "act-ref", act.case_ref));

    const officialBadge = el(
      "span",
      act.official ? "badge official" : "badge unofficial",
      act.official ? "официальный текст" : "неофициальная копия"
    );
    officialBadge.title = act.official
      ? "Сервер подтвердил официальный статус акта"
      : "Сервер не подтвердил официальный статус акта";
    head.append(officialBadge);

    const outcome = OUTCOME_BY_ID[act.outcome];
    const outcomeChip = el(
      "span",
      `outcome-chip outcome-${outcome ? outcome.id : "other"}`,
      outcome ? outcome.short : (act.outcome || "исход не указан")
    );
    outcomeChip.title = outcome ? outcome.label : "Исход в ответе сервера";
    head.append(outcomeChip);
    node.append(head);

    const meta = el("div", "act-meta");
    if (act.court) meta.append(el("span", "meta-strong", act.court));
    if (act.judge) meta.append(el("span", null, `судья: ${act.judge}`));
    if (act.decision_date) {
      meta.append(el("span", null, `от ${formatDate(act.decision_date)}`));
    }
    if (act.instance) meta.append(el("span", null, instanceLabel(act.instance)));
    if (meta.childNodes.length) node.append(meta);

    if (act.summary) node.append(el("p", "act-summary", act.summary));

    if (act.quote && act.quote !== act.summary) {
      const quote = el("blockquote", "act-quote");
      quote.append(el("span", "quote-label", "Цитата"));
      quote.append(document.createTextNode(act.quote));
      node.append(quote);
    }

    const foot = el("div", "act-foot");
    const sourceIsUrl = Boolean(httpUrl(act.source));
    if (act.source && !sourceIsUrl) {
      foot.append(el("span", "act-source", `Источник: ${act.source}`));
    }
    if (act.source_url) {
      const link = el("a", "act-link", "Открыть акт ↗");
      link.href = act.source_url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.title = act.source || act.source_url;
      foot.append(link);
    }
    if (foot.childNodes.length) node.append(foot);

    return node;
  }

  function renderActs(payload) {
    const list = $("acts-list");
    list.textContent = "";

    // Сначала новые: у практики это естественный порядок чтения. Даты без
    // разбора не сдвигаются, при равенстве сохраняется порядок сервера.
    const acts = payload.items
      .slice()
      .sort((a, b) => dateKey(b.decision_date) - dateKey(a.decision_date));

    $("acts-count").textContent = formatNumber(acts.length);

    const parts = [];
    if (payload.total > acts.length) {
      parts.push(`в списке ${formatNumber(acts.length)} из ${formatNumber(payload.total)}`);
    }
    if (acts.length > 1) parts.push("сначала новые");
    $("acts-order").textContent = parts.join(" · ");

    const hasItems = acts.length > 0;
    list.hidden = !hasItems;
    $("acts-empty").hidden = hasItems;
    if (!hasItems) return;

    for (const act of acts) list.append(actEl(act));
  }

  function emptyReason(payload, query) {
    if (payload.empty_reason) return payload.empty_reason;
    const court = payload.court || query.court;
    if (query.judge && payload.judge_matched === false) {
      return `По судье «${query.judge}» и суду «${court}» опубликованных актов по статье ${asText(query.article)} не найдено. Пустую выборку примерами не заполняем.`;
    }
    return `По суду «${court}» и статье ${articleLabel(query.article)} опубликованных актов не найдено. Проверьте написание суда и статьи или расширьте диапазон лет.`;
  }

  function renderPayload(payload, query) {
    // Дисклеймер из ответа показывается всегда; если сервер его не прислал,
    // остаётся общий текст, а не пустое место.
    $("disclaimer-text").textContent = payload.disclaimer || DEFAULT_DISCLAIMER;
    hideAlert();
    renderJudgeFallback(payload, query);

    const hasData = payload.total > 0 || payload.items.length > 0;
    $("result-scope").textContent = scopeText(query, payload);

    if (!hasData) {
      $("results").hidden = true;
      $("result-status").textContent = "Актов не найдено";
      showState("empty", "Данных нет", emptyReason(payload, query), false);
      return;
    }

    hideState();
    $("results").hidden = false;
    $("result-status").textContent =
      `Найдено ${formatNumber(payload.total)} ${plural(payload.total, ACT_FORMS)}`;

    renderStats(payload);
    renderMotivations(payload);
    renderActs(payload);
  }

  function showLoading(query) {
    $("results").hidden = true;
    $("judge-fallback").hidden = true;
    hideAlert();
    $("result-status").textContent = "Ищем опубликованные акты…";
    $("result-scope").textContent = scopeText(query, null);
    showState(
      "loading",
      "Ищем акты…",
      "Запрашиваем опубликованные акты и сводку. Это может занять несколько секунд.",
      false
    );
  }

  function describeError(err) {
    if (err instanceof ApiError) {
      if (err.status === 0) {
        return {
          title: "Нет связи с программой",
          text: err.detail,
        };
      }
      if (err.status === 401) {
        return {
          title: "Нужен ключ доступа",
          text: "Сервер требует токен (AUTH_MODE=local). Нажмите «Ключ», вставьте токен и повторите запрос.",
        };
      }
      if (err.status === 403) {
        return {
          title: "Доступ запрещён",
          text: err.detail || "Сервер не разрешил запрос практики для этого ключа.",
        };
      }
      if (err.status === 404) {
        return {
          title: "Раздел практики недоступен",
          text: "Сервер не отдал данные анализа практики (ответ 404). Возможно, раздел ещё не подключён к этой версии программы. Страница не подставляет вымышленные акты: дождитесь готовности серверной части.",
        };
      }
      if (err.status === 422) {
        return {
          title: "Фильтры не приняты сервером",
          text: err.detail,
        };
      }
      if (err.status === 429) {
        return {
          title: "Слишком много запросов",
          text: "Сервер просит подождать и повторить запрос позже.",
        };
      }
      if (err.status === 503) {
        return {
          title: "Аналитика временно недоступна",
          text: err.detail || "Сервер работает с ограничениями и не смог построить сводку.",
        };
      }
      return {
        title: `Сервер ответил ошибкой ${err.status}`,
        text: err.detail || "Данные практики не получены.",
      };
    }
    return {
      title: "Не удалось получить данные",
      text: err && err.message
        ? err.message
        : "Неизвестная ошибка. Повторите запрос.",
    };
  }

  function showError(err, query) {
    $("results").hidden = true;
    $("judge-fallback").hidden = true;
    $("result-status").textContent = "Данные не получены";
    $("result-scope").textContent = scopeText(query, null);
    const info = describeError(err);
    showState("error", info.title, info.text, true);
  }

  // ── Загрузка ────────────────────────────────────────────────────

  async function load() {
    const query = readForm();
    if (!query) return;

    if (state.controller) state.controller.abort();
    const controller = new AbortController();
    state.controller = controller;
    state.lastQuery = query;

    writeUrl(query);
    setBusy(true);
    showLoading(query);

    const payload = buildPracticePayload(query);

    try {
      const body = await request(
        "/api/practice/judge",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
          signal: controller.signal,
        }
      );
      if (controller.signal.aborted) return;
      renderPayload(normalizePayload(body), query);
    } catch (err) {
      if (controller.signal.aborted || (err && err.name === "AbortError")) return;
      showError(err, query);
    } finally {
      if (state.controller === controller) {
        state.controller = null;
        setBusy(false);
      }
    }
  }

  function reset() {
    if (state.controller) {
      state.controller.abort();
      state.controller = null;
    }
    state.lastQuery = null;

    $("f-court").value = "";
    $("f-judge").value = "";
    $("f-article").value = "";
    $("f-year-from").value = "";
    $("f-year-to").value = "";
    $("results").hidden = true;
    $("judge-fallback").hidden = true;
    hideAlert();
    $("disclaimer-text").textContent = DEFAULT_DISCLAIMER;
    $("result-status").textContent =
      "Задайте суд и статью — покажем сводку по опубликованным актам.";
    $("result-scope").textContent = "";
    showState(
      "idle",
      "Данных ещё нет",
      "Заполните суд и статью, при необходимости — судью и годы, затем нажмите «Показать».",
      false
    );
    setBusy(false);
    clearUrl();
  }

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

  // ── События ─────────────────────────────────────────────────────

  function bindEvents() {
    $("filters").addEventListener("submit", (event) => {
      event.preventDefault();
      load();
    });

    $("btn-reset").addEventListener("click", reset);
    $("state-retry").addEventListener("click", load);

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
      if (state.lastQuery) load();
    });
  }

  function init() {
    readUrl();
    bindEvents();
    checkHealth();
    if ($("f-court").value.trim() && $("f-article").value.trim()) {
      load();
    }
  }

  init();

  // Экспорт для smoke-тестов (Node/vm). В браузере не меняет поведение.
  const __practiceTestApi = {
    buildPracticePayload,
    normalizePayload,
    renderPayload,
    readForm,
    describeError,
    showError,
    showLoading,
    emptyReason,
    scopeText,
    formatDate,
    articleLabel,
  };
  if (typeof window !== "undefined") window.__practice = __practiceTestApi;
  if (typeof globalThis !== "undefined") globalThis.__practice = __practiceTestApi;
})();
