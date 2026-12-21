/* Pure export helpers (no DOM). Exposed for Node smoke tests. */
function buildDefectsAdjudicationExport(input) {
  var caseId = String((input && input.caseId) || "").trim();
  var reviewer = String((input && input.reviewer) || "").trim();
  var exportedAt = String((input && input.exportedAt) || "").trim();
  var items = Array.isArray(input && input.items) ? input.items : [];
  var answers = (input && input.answers && typeof input.answers === "object") ? input.answers : {};

  var verdictAnswers = [];
  var marked = 0;
  for (var i = 0; i < items.length; i++) {
    var it = items[i] || {};
    var itemId = String(it.item_id || "").trim();
    var answer = (answers[itemId] && typeof answers[itemId] === "object") ? answers[itemId] : {};
    var verdict = String(answer.verdict || "").trim().toUpperCase();
    var comment = typeof answer.comment === "string" ? answer.comment : "";
    if (verdict) marked += 1;
    verdictAnswers.push({
      defect_id: "d-" + String(i + 1).padStart(2, "0"),
      item_id: itemId,
      verdict: verdict,
      comment: comment
    });
  }

  var payload = {
    schema: "gold-v1",
    task: "defects",
    case_id: caseId,
    exported_at: exportedAt,
    complete: marked === items.length && items.length > 0,
    answers: verdictAnswers
  };
  if (reviewer) payload.reviewer = reviewer;
  return payload;
}

function _goldAdjudicationFilename(caseId, exportedAt) {
  var slug = String(caseId || "case").replace(/[^A-Za-z0-9-]+/g, "-").replace(/^-+|-+$/g, "") || "case";
  var stamp = String(exportedAt || "").slice(0, 19).replace(/[T:]/g, "-").replace(/[^0-9-]/g, "") || "export";
  return "gold-adjudication-" + slug + "-" + stamp + ".json";
}

var DEFECT_FILTERS = ["all", "unmarked", "DEFECT", "NO_DEFECT", "CLARIFY"];

function normalizeVerdict(value) {
  var v = String(value || "").trim().toUpperCase();
  if (v === "DEFECT" || v === "NO_DEFECT" || v === "CLARIFY") return v;
  return "";
}

function isDefectAnswerMarked(answer) {
  return normalizeVerdict(answer && answer.verdict) !== "";
}

function computeDefectsProgress(items, answers) {
  var list = Array.isArray(items) ? items : [];
  var map = (answers && typeof answers === "object") ? answers : {};
  var total = list.length;
  var marked = 0;
  var unmarkedIds = [];
  for (var i = 0; i < list.length; i++) {
    var item = list[i] || {};
    var itemId = String(item.item_id || "").trim();
    var answer = map[itemId];
    if (isDefectAnswerMarked(answer)) marked += 1;
    else unmarkedIds.push(itemId);
  }
  return {
    total: total,
    marked: marked,
    unmarked: total - marked,
    percent: total ? Math.round((marked / total) * 100) : 0,
    unmarkedIds: unmarkedIds
  };
}

function filterDefectIndices(items, answers, filter) {
  var list = Array.isArray(items) ? items : [];
  var map = (answers && typeof answers === "object") ? answers : {};
  var f = String(filter || "all");
  var out = [];
  for (var i = 0; i < list.length; i++) {
    var item = list[i] || {};
    var itemId = String(item.item_id || "").trim();
    var verdict = normalizeVerdict(map[itemId] && map[itemId].verdict);
    var include = false;
    if (f === "all") include = true;
    else if (f === "unmarked") include = !verdict;
    else include = verdict === f;
    if (include) out.push(i);
  }
  return out;
}

function verdictForShortcut(key) {
  var k = String(key || "");
  if (k === "1") return "DEFECT";
  if (k === "2") return "NO_DEFECT";
  if (k === "3") return "CLARIFY";
  return "";
}

function navigationForKey(key) {
  var k = String(key || "").toLowerCase();
  if (k === "j") return 1;
  if (k === "k") return -1;
  return 0;
}

function buildDefectsUiState(input) {
  var items = Array.isArray(input && input.items) ? input.items : [];
  var answers = (input && input.answers && typeof input.answers === "object") ? input.answers : {};
  var verdicts = {};
  for (var i = 0; i < items.length; i++) {
    var id = String((items[i] || {}).item_id || "").trim();
    if (!id) continue;
    var v = normalizeVerdict(answers[id] && answers[id].verdict);
    if (v) verdicts[id] = v;
  }
  var filter = String((input && input.filter) || "all");
  if (DEFECT_FILTERS.indexOf(filter) === -1) filter = "all";
  return {
    v: 1,
    task: "defects",
    index: Math.max(0, Number((input && input.index) || 0) | 0),
    filter: filter,
    warnOnLeave: input && input.warnOnLeave === false ? false : true,
    verdicts: verdicts
  };
}

function shouldWarnBeforeUnload(items, answers, enabled) {
  if (!enabled) return false;
  var progress = computeDefectsProgress(items, answers);
  return progress.total > 0 && progress.unmarked > 0;
}

var __goldExportApi = {
  buildDefectsAdjudicationExport: buildDefectsAdjudicationExport,
  _goldAdjudicationFilename: _goldAdjudicationFilename,
  DEFECT_FILTERS: DEFECT_FILTERS,
  normalizeVerdict: normalizeVerdict,
  isDefectAnswerMarked: isDefectAnswerMarked,
  computeDefectsProgress: computeDefectsProgress,
  filterDefectIndices: filterDefectIndices,
  verdictForShortcut: verdictForShortcut,
  navigationForKey: navigationForKey,
  buildDefectsUiState: buildDefectsUiState,
  shouldWarnBeforeUnload: shouldWarnBeforeUnload
};
if (typeof module !== "undefined" && module.exports) module.exports = __goldExportApi;
if (typeof globalThis !== "undefined") globalThis.GoldExport = __goldExportApi;

if (typeof document !== "undefined") (function () {
  "use strict";

  const STORAGE_PREFIX = "gold:";  const SCHEMA_VERSION = "gold-v1";

  const FACT_TYPE_OPTIONS = [
    { value: "", label: "Не выбрано" },
    { value: "поставка", label: "поставка" },
    { value: "оплата", label: "оплата" },
    { value: "договор", label: "договор" },
    { value: "задолженность", label: "задолженность" },
    { value: "ущерб", label: "ущерб" },
    { value: "документ", label: "документ" },
    { value: "норма права", label: "норма права" },
    { value: "срок", label: "срок" },
    { value: "процессуальное действие", label: "процессуальное действие" },
    { value: "заседание", label: "заседание" },
    { value: "судебный акт", label: "судебный акт" },
    { value: "иное", label: "иное" }
  ];

  const DEMO_FACTS = {
    task: "facts",
    items: [
      { item_id: "f-0001", case_id: "case-demo-1", source_id: "doc-1", quote: "По договору поставки № 14-П от 12 января 2025 года ООО «Альфа» обязалось поставить ООО «Бета» партию офисной мебели.", start: 19, end: 48 },
      { item_id: "f-0002", case_id: "case-demo-1", source_id: "doc-1", quote: "Поставка товара была осуществлена 03 февраля 2025 года на склад покупателя по адресу, указанному в договоре.", start: 0, end: 55 },
      { item_id: "f-0003", case_id: "case-demo-1", source_id: "doc-2", quote: "ООО «Бета» перечислило ООО «Альфа» оплату в размере 150 000 рублей по платёжному поручению № 221 от 10 февраля 2025 года.", start: 0, end: 69 },
      { item_id: "f-0004", case_id: "case-demo-1", source_id: "doc-2", quote: "Оставшаяся сумма задолженности в размере 75 000 рублей покупателем не оплачена до настоящего времени.", start: 0, end: 57 },
      { item_id: "f-0005", case_id: "case-demo-1", source_id: "doc-3", quote: "В судебном заседании 18 марта 2025 года представитель истца поддержал исковые требования в полном объёме.", start: 0, end: 39 },
      { item_id: "f-0006", case_id: "case-demo-1", source_id: "doc-3", quote: "Представитель ответчика заявил, что товар был поставлен с нарушением сроков и ненадлежащего качества.", start: 0, end: 103 },
      { item_id: "f-0007", case_id: "case-demo-1", source_id: "doc-4", quote: "Согласно акту приёма-передачи № 7 от 03 февраля 2025 года покупатель принял товар без замечаний.", start: 0, end: 61 },
      { item_id: "f-0008", case_id: "case-demo-1", source_id: "doc-4", quote: "Истец просит взыскать неустойку в размере 12 500 рублей за период с 11 февраля по 18 марта 2025 года.", start: 0, end: 56 },
      { item_id: "f-0009", case_id: "case-demo-1", source_id: "doc-5", quote: "Решением Арбитражного суда образца от 25 апреля 2025 года исковые требования были удовлетворены частично.", start: 0, end: 69 },
      { item_id: "f-0010", case_id: "case-demo-1", source_id: "doc-5", quote: "Стороны подписали дополнительное соглашение № 2 от 20 января 2025 года об изменении срока поставки.", start: 0, end: 79 },
      { item_id: "f-0011", case_id: "case-demo-1", source_id: "doc-6", quote: "ООО «Гамма» направило претензию о возмещении ущерба в размере 48 000 рублей вследствие повреждения груза.", start: 0, end: 74 },
      { item_id: "f-0012", case_id: "case-demo-1", source_id: "doc-6", quote: "На заседании 02 апреля 2025 года суд объявил перерыв до 09 апреля 2025 года для представления дополнительных доказательств.", start: 0, end: 48 }
    ]
  };

  //: Демо уголовных дефектов: показывает, как выглядит карточка без
  //: сервера и без настоящих материалов дела. Данные вымышленные.
  const DEMO_DEFECTS = {
    task: "facts",
    items: [
      {
        item_id: "d-0001",
        case_id: "case-demo-2",
        source_id: "demo-protokol-dopros",
        quote: "125 400 руб. 50 коп.",
        start: 0,
        end: 21,
        expected_code: "AMOUNT_CONFLICT",
        kind: "amount_conflict",
        norm: "",
        note: "Сумма в протоколе допроса потерпевшего расходится с протоколом осмотра: 132 900 руб. 00 коп."
      },
      {
        item_id: "d-0002",
        case_id: "case-demo-2",
        source_id: "demo-protokol-obysk",
        quote: "Понятые не привлекались.",
        start: 0,
        end: 26,
        expected_code: "NO_ATTESTING_WITNESSES",
        kind: "no_attesting_witnesses",
        norm: "ст. 170 УПК РФ",
        note: "Обыск проведён без понятых и без технических средств фиксации."
      },
      {
        item_id: "d-0003",
        case_id: "case-demo-2",
        source_id: "demo-protokol-zaderzhanie",
        quote: "Освобождён: 18.03.2024",
        start: 0,
        end: 23,
        expected_code: "DETENTION_OVER_48H",
        kind: "detention_over_48h",
        norm: "ст. 94 УПК РФ",
        note: "Задержание продолжалось 73 часа при пределе 48."
      }
    ]
  };

  const DEMO_LINKING = {
    task: "linking",
    pairs: [
      { pair_id: "p-0001", case_id: "case-demo-1", mention_a: { id: "m-001", quote: "Поставка партии офисной мебели осуществлена 03 февраля 2025 года.", fact_type: "DELIVERY", amount: 225000 }, mention_b: { id: "m-002", quote: "Товар по договору № 14-П был доставлен покупателю 3 февраля 2025 г.", fact_type: "DELIVERY", amount: 225000 } },
      { pair_id: "p-0002", case_id: "case-demo-1", mention_a: { id: "m-003", quote: "Оплата в размере 150 000 рублей поступила 10 февраля 2025 года.", fact_type: "PAYMENT", amount: 150000 }, mention_b: { id: "m-004", quote: "Покупатель перечислил 150 000 руб. по платёжному поручению № 221.", fact_type: "PAYMENT", amount: 150000 } },
      { pair_id: "p-0003", case_id: "case-demo-1", mention_a: { id: "m-005", quote: "Договор поставки № 14-П заключён 12 января 2025 года между ООО «Альфа» и ООО «Бета».", fact_type: "CONTRACT", amount: 225000 }, mention_b: { id: "m-006", quote: "Дополнительное соглашение № 2 от 20 января 2025 года изменило срок поставки.", fact_type: "CONTRACT", amount: 0 } },
      { pair_id: "p-0004", case_id: "case-demo-1", mention_a: { id: "m-007", quote: "В заседании 18 марта 2025 года истец поддержал исковые требования.", fact_type: "HEARING", amount: 0 }, mention_b: { id: "m-008", quote: "Судебное заседание состоялось 18.03.2025, представитель истца выступил с позицией.", fact_type: "HEARING", amount: 0 } },
      { pair_id: "p-0005", case_id: "case-demo-1", mention_a: { id: "m-009", quote: "Истец просит взыскать неустойку в размере 12 500 рублей.", fact_type: "DAMAGE", amount: 12500 }, mention_b: { id: "m-010", quote: "Заявлена ко взысканию неустойка 12 500 руб. за просрочку оплаты.", fact_type: "DAMAGE", amount: 12500 } },
      { pair_id: "p-0006", case_id: "case-demo-1", mention_a: { id: "m-011", quote: "Оплата 75 000 рублей не произведена до настоящего времени.", fact_type: "PAYMENT", amount: 75000 }, mention_b: { id: "m-012", quote: "ООО «Бета» перечислило 150 000 рублей 10 февраля 2025 года.", fact_type: "PAYMENT", amount: 150000 } },
      { pair_id: "p-0007", case_id: "case-demo-1", mention_a: { id: "m-013", quote: "Решением суда от 25 апреля 2025 года иск удовлетворён частично.", fact_type: "COURT_ACT", amount: 0 }, mention_b: { id: "m-014", quote: "Суд вынес решение 25.04.2025 о частичном удовлетворении требований.", fact_type: "COURT_ACT", amount: 0 } },
      { pair_id: "p-0008", case_id: "case-demo-1", mention_a: { id: "m-015", quote: "Претензия о возмещении ущерба на сумму 48 000 рублей направлена 15 марта 2025 года.", fact_type: "DAMAGE", amount: 48000 }, mention_b: { id: "m-016", quote: "Истец заявил убытки в размере 84 000 рублей из-за простоя оборудования.", fact_type: "DAMAGE", amount: 84000 } },
      { pair_id: "p-0009", case_id: "case-demo-1", mention_a: { id: "m-017", quote: "Суд объявил перерыв в заседании 02 апреля 2025 года до 09 апреля 2025 года.", fact_type: "HEARING", amount: 0 }, mention_b: { id: "m-018", quote: "Заседание 09 апреля 2025 года продолжилось после перерыва.", fact_type: "HEARING", amount: 0 } },
      { pair_id: "p-0010", case_id: "case-demo-1", mention_a: { id: "m-019", quote: "Акт приёма-передачи № 7 от 03 февраля 2025 года подписан без замечаний.", fact_type: "DELIVERY", amount: 225000 }, mention_b: { id: "m-020", quote: "Покупатель отказался подписывать акт приёма-передачи 03 февраля 2025 года.", fact_type: "DELIVERY", amount: 225000 } }
    ]
  };

  //: Задача «дефекты» проверяет не факты, а предполагаемые нарушения в
  //: материалах уголовного дела. Входной файл тот же, что у фактов
  //: (`{"task":"facts","items":[...]}`), но у элементов есть
  //: `expected_code`/`kind`/`norm`/`note`. Карточка спрашивает «Это
  //: действительно дефект?», поэтому ответ другой: verdict вместо decision.
  //: Режим включается сам, когда такие поля есть в данных, либо явно —
  //: выбором типа разметки или параметром адреса `?task=defects`.
  const TASK_LABELS = { facts: "Факты", linking: "Связи", defects: "Дефекты" };
  const TASK_TITLES = {
    facts: "Разметка фактов",
    linking: "Разметка связей",
    defects: "Проверка дефектов"
  };
  const TASK_BADGES = {
    facts: "Факты",
    linking: "Связи событий",
    defects: "Дефекты"
  };
  //: Пустая норма — обычное дело (у части дефектов её нет), пустой note —
  //: нет. Поэтому достаточно любого непустого поля из набора.
  const DEFECT_FIELDS = ["expected_code", "kind", "norm", "note"];

  const state = { task: null, annotator: "", items: [], index: 0, answers: {}, caseHasDefects: null, filter: "all", warnOnLeave: true };

  function hasDefects(items) {
    if (!Array.isArray(items)) return false;
    return items.some((item) => {
      if (!item || typeof item !== "object") return false;
      return DEFECT_FIELDS.some((field) => typeof item[field] === "string" && item[field].trim() !== "");
    });
  }

  //: Локальный запуск: если страница открыта с сервера проекта, дело
  //: подхватывается само. На GitHub Pages этих путей нет — тогда остаётся
  //: обычная загрузка файла, и это не ошибка.
  //:
  //: Каталог дела выбирается параметром адреса: ?case=case-2-101-2025.
  //: Значение попадает в путь запроса, поэтому пропускаем только буквы,
  //: цифры и дефис — иначе «?case=../..» читал бы чужие каталоги.
  const DEFAULT_CASE = "case-03-204-2025";

  function selectedCase() {
    const value = (new URLSearchParams(location.search).get("case") || "").trim();
    return /^[A-Za-z0-9-]+$/.test(value) ? value : DEFAULT_CASE;
  }

  function caseLabel(id) {
    return id
      .replace(/^case-/, "")
      .replace(/^0+(\d)/, "$1")
      .replace(/-(\d{4})$/, "/$1");
  }

  const CASE_ID = selectedCase();
  //: Автономный файл (см. `backend/scripts/gold_bundle.py`): страница, данные
  //: и документы лежат в одном HTML. Тогда ни сервер, ни сеть не нужны —
  //: юрист открывает файл двойным щелчком.
  const BUNDLE = (typeof window !== "undefined" && window.__GOLD_BUNDLE__) || null;
  const BUNDLE_CASE = BUNDLE && BUNDLE.case ? BUNDLE.case : null;
  const LOCAL_DATASETS = {
    //: Дефекты приходят тем же файлом, что факты: отдельного файла нет.
    facts: "data/gold/" + CASE_ID + "/input-facts.json",
    defects: "data/gold/" + CASE_ID + "/input-facts.json",
    linking: "data/gold/" + CASE_ID + "/input-linking.json"
  };
  const CASE_LABEL = BUNDLE_CASE && BUNDLE_CASE.number
    ? BUNDLE_CASE.number
    : caseLabel(CASE_ID);
  //: Ключ хранения обязательно содержит дело: идентификаторы карточек у
  //: всех дел одинаковые (f-00001, f-00002…), и без дела браузер показывал
  //: ответы предыдущего дела как ответы текущего.
  const CASE_KEY = (BUNDLE_CASE && BUNDLE_CASE.id) || CASE_ID;
  //: `#redo` / `?view=redo` — страница только с перечисленными карточками, и
  //: их прежние ответы стираются: это переразметка, а не продолжение.
  //: Параметр в адресе надёжнее хеша: смена хеша не перезагружает страницу,
  //: и на телефоне ссылка #redo открывала обычный список дела.
  function selectedView() {
    const fromQuery = (new URLSearchParams(location.search).get("view") || "").trim();
    if (fromQuery === "redo" || fromQuery === "need-type") return fromQuery;
    const hash = location.hash.replace(/^#/, "");
    return hash === "redo" || hash === "need-type" ? hash : "";
  }
  const VIEW = selectedView();
  const REDO_MODE = VIEW === "redo";
  const DEFAULT_ANNOTATOR = "орлов";
  const ANNOTATOR_KEY = "gold:annotator";

  const setupScreen = document.getElementById("setupScreen");
  const workScreen = document.getElementById("workScreen");
  const annotatorInput = document.getElementById("annotatorInput");
  const loadDemoBtn = document.getElementById("loadDemoBtn");
  const fileInput = document.getElementById("fileInput");
  const continueBtn = document.getElementById("continueBtn");
  const setupMessage = document.getElementById("setupMessage");
  const workMessage = document.getElementById("workMessage");
  const taskBadge = document.getElementById("taskBadge");
  const workTitle = document.getElementById("workTitle");
  const annotatorLabel = document.getElementById("annotatorLabel");
  const progressText = document.getElementById("progressText");
  const progressPercent = document.getElementById("progressPercent");
  const progressFill = document.getElementById("progressFill");
  const progressBar = document.querySelector(".progress-bar");
  const progressDetail = document.getElementById("progressDetail");
  const cardContainer = document.getElementById("cardContainer");
  const defectsToolbar = document.getElementById("defectsToolbar");
  const defectFilter = document.getElementById("defectFilter");
  const unmarkedSummary = document.getElementById("unmarkedSummary");
  const beforeUnloadToggle = document.getElementById("beforeUnloadToggle");
  const shortcutsBtn = document.getElementById("shortcutsBtn");
  const shortcutsPanel = document.getElementById("shortcutsPanel");
  const docsBtn = document.getElementById("docsBtn");
  const docsModal = document.getElementById("docsModal");
  const docsSelect = document.getElementById("docsSelect");
  const docsText = document.getElementById("docsText");
  const docsClose = document.getElementById("docsClose");
  const prevBtn = document.getElementById("prevBtn");
  const nextBtn = document.getElementById("nextBtn");
  const saveNextBtn = document.getElementById("saveNextBtn");
  const exportBtn = document.getElementById("exportBtn");
  const exportAdjudicationBtn = document.getElementById("exportAdjudicationBtn");
  const saveProjectBtn = document.getElementById("saveProjectBtn");
  const backToSetupBtn = document.getElementById("backToSetupBtn");
  const topbarMeta = document.getElementById("topbarMeta");
  const caseSelect = document.getElementById("caseSelect");
  const caseLabelEl = document.getElementById("caseLabel");
  const taskTabs = document.getElementById("taskTabs");
  const tabFacts = document.getElementById("tabFacts");
  const tabLinking = document.getElementById("tabLinking");
  const tabDefects = document.getElementById("tabDefects");

  function getSelectedTask() {
    const radios = document.querySelectorAll('input[name="taskChoice"]');
    for (const radio of radios) { if (radio.checked) return radio.value; }
    return "facts";
  }

  //: Задача в адресе: ?task=linking открывает связи событий сразу,
  //: ?task=defects — проверку дефектов. Без этого на телефоне приходилось
  //: искать переключатель на экране «Начало работы», который при
  //: автозагрузке не показывается.
  function applyTaskParam() {
    const param = (new URLSearchParams(location.search).get("task") || "").trim().toLowerCase();
    if (param !== "linking" && param !== "defects") return;
    const radio = document.querySelector('input[name="taskChoice"][value="' + param + '"]');
    if (radio) radio.checked = true;
  }

  function updateTaskTabs() {
    if (!taskTabs || BUNDLE) return;
    const base = "?case=" + encodeURIComponent(CASE_KEY);
    tabFacts.href = base;
    tabLinking.href = base + "&task=linking";
    tabFacts.classList.toggle("active", state.task === "facts");
    tabLinking.classList.toggle("active", state.task === "linking");
    if (tabDefects) {
      tabDefects.href = base + "&task=defects";
      //: Вкладки «Факты» и «Дефекты» читают один файл. Если в нём дефекты,
      //: показывать «Факты» бессмысленно: переход всё равно включит дефекты.
      const known = state.caseHasDefects !== null;
      const defects = state.caseHasDefects === true || state.task === "defects";
      tabDefects.hidden = !defects;
      tabFacts.hidden = known && state.caseHasDefects === true;
      tabDefects.classList.toggle("active", state.task === "defects");
    }
    taskTabs.hidden = false;
  }
  function storageKey(task, annotator) { return STORAGE_PREFIX + task + ":" + CASE_KEY + ":" + annotator.trim(); }
  function legacyStorageKey(task, annotator) { return STORAGE_PREFIX + task + ":" + annotator.trim(); }
  function uiStateKey(task, annotator) { return STORAGE_PREFIX + "ui:" + task + ":" + CASE_KEY + ":" + annotator.trim(); }
  function loadUiState(task, annotator) {
    try {
      const raw = localStorage.getItem(uiStateKey(task, annotator));
      if (!raw) return null;
      const parsed = JSON.parse(raw);
      if (!parsed || typeof parsed !== "object") return null;
      return parsed;
    } catch (_) { return null; }
  }
  function persistUiState() {
    if (!state.task || state.task !== "defects" || !state.annotator.trim()) return;
    try {
      const payload = buildDefectsUiState({
        caseId: CASE_KEY,
        annotator: state.annotator,
        index: state.index,
        filter: state.filter,
        items: state.items,
        answers: state.answers
      });
      localStorage.setItem(uiStateKey(state.task, state.annotator), JSON.stringify(payload));
    } catch (_) { /* ignore */ }
  }
  function readStorage(key) {
    try {
      const raw = localStorage.getItem(key);
      return raw ? JSON.parse(raw) : null;
    } catch (_) { return null; }
  }
  function itemsSignature(items, task) {
    if (!Array.isArray(items)) return "";
    return items.map((item) => {
      if (task !== "linking") return item.item_id + "|" + item.quote;
      const a = item.mention_a || {};
      const b = item.mention_b || {};
      return item.pair_id + "|" + (a.quote || "") + "|" + (b.quote || "");
    }).join("\n");
  }
  //: Перенос старых ответов: ключ без дела. Перекладываем их в ключ с делом
  //: только когда набор карточек совпадает — иначе это ответы другого дела.
  //: Ответ привязан к тексту карточки, а не только к её номеру. Если
  //: материал пересобрали (например, после улучшения маскировки), номер
  //: остался, а цитата другая — такой ответ нельзя показывать как ответ.
  function itemQuote(item, task) {
    if (task !== "linking") return item.quote || "";
    const a = item.mention_a || {};
    const b = item.mention_b || {};
    return (a.quote || "") + "|" + (b.quote || "");
  }
  function dropMismatchedAnswers(saved, task) {
    const previous = {};
    for (const item of saved.items || []) {
      const id = task === "linking" ? item.pair_id : item.item_id;
      previous[id] = itemQuote(item, task);
    }
    for (const item of state.items) {
      const id = currentId(item);
      if (!state.answers[id]) continue;
      if (previous[id] !== undefined && previous[id] !== itemQuote(item, task)) {
        delete state.answers[id];
      }
    }
  }

  function migrateLegacyAnswers(task, annotator) {
    if (readStorage(storageKey(task, annotator))) return;
    const legacy = readStorage(legacyStorageKey(task, annotator));
    if (!legacy || !legacy.answers) return;
    if (itemsSignature(legacy.items, task) !== itemsSignature(state.items, task)) return;
    try { localStorage.setItem(storageKey(task, annotator), JSON.stringify(legacy)); } catch (_) { /* ignore */ }
  }
  function escapeHtml(text) {
    const div = document.createElement("div");
    div.textContent = text == null ? "" : String(text);
    return div.innerHTML;
  }
  function setMessage(el, text, kind) { el.textContent = text || ""; el.className = "message" + (kind ? " " + kind : ""); }
  function pad2(n) { return String(n).padStart(2, "0"); }
  function formatExportDate(dt) {
    return dt.getFullYear() + pad2(dt.getMonth() + 1) + pad2(dt.getDate()) + "-" + pad2(dt.getHours()) + pad2(dt.getMinutes());
  }
  function formatIso(dt) {
    return dt.getFullYear() + "-" + pad2(dt.getMonth() + 1) + "-" + pad2(dt.getDate()) +
      "T" + pad2(dt.getHours()) + ":" + pad2(dt.getMinutes()) + ":" + pad2(dt.getSeconds());
  }
  function currentItem() { return state.items[state.index] || null; }
  function currentId(item) { return state.task === "linking" ? item.pair_id : item.item_id; }
  function defaultFactAnswer() { return { decision: "", fact_type: "", amount: "", date: "", parties: [], negation: false, comment: "" }; }
  function defaultLinkAnswer() { return { label: "", conflict: false, comment: "" }; }
  function defaultDefectAnswer() { return { verdict: "", comment: "" }; }
  function getAnswer(id) {
    const saved = state.answers[id];
    if (saved) return saved;
    if (state.task === "linking") return defaultLinkAnswer();
    if (state.task === "defects") return defaultDefectAnswer();
    return defaultFactAnswer();
  }
  function isAnswered(answer) {
    if (!answer) return false;
    if (state.task === "linking") return answer.label !== "";
    if (state.task === "defects") return answer.verdict !== "";
    return answer.decision !== "";
  }
  function answeredCount() {
    let n = 0;
    for (const item of state.items) { if (isAnswered(state.answers[currentId(item)])) n += 1; }
    return n;
  }
  function persist() {
    if (!state.task || !state.annotator.trim()) return;
    const payload = {
      schema: SCHEMA_VERSION,
      task: state.task,
      annotator: state.annotator.trim(),
      index: state.index,
      answers: state.answers,
      items: state.items
    };
    try { localStorage.setItem(storageKey(state.task, state.annotator), JSON.stringify(payload)); } catch (_) { /* ignore */ }
  }
  function loadSaved(task, annotator) {
    try {
      const raw = localStorage.getItem(storageKey(task, annotator));
      if (!raw) return null;
      const parsed = JSON.parse(raw);
      if (!parsed || parsed.task !== task) return null;
      return parsed;
    } catch (_) { return null; }
  }
  function updateContinueVisibility() {
    const task = getSelectedTask();
    const annotator = annotatorInput.value.trim();
    if (!annotator) { continueBtn.hidden = true; return; }
    continueBtn.hidden = !loadSaved(task, annotator);
  }

  function parseInput(text) {
    const trimmed = text.trim();
    if (!trimmed) throw new Error("Файл пустой.");
    try {
      return JSON.parse(trimmed);
    } catch (_) {
      const lines = trimmed.split(/\r?\n/).map(l => l.trim()).filter(l => l.length > 0);
      if (lines.length === 0) throw new Error("Файл пустой.");
      const objects = [];
      for (let i = 0; i < lines.length; i++) {
        try { objects.push(JSON.parse(lines[i])); }
        catch (e) { throw new Error("Не удалось разобрать JSON/JSONL: ошибка в строке " + (i + 1) + "."); }
      }
      if (objects.length === 1) return objects[0];
      if (objects.every(o => o && typeof o === "object" && ("item_id" in o || "quote" in o))) return { task: "facts", items: objects };
      if (objects.every(o => o && typeof o === "object" && ("pair_id" in o || ("mention_a" in o && "mention_b" in o)))) return { task: "linking", pairs: objects };
      throw new Error("Формат JSONL не распознан: ожидаются объекты facts или linking.");
    }
  }

  function validateFactItems(items) {
    if (!Array.isArray(items)) throw new Error("Неверный формат: ожидается {\"task\":\"facts\",\"items\":[...]}. ");
    items.forEach((it, i) => {
      if (!it || typeof it !== "object") throw new Error("items[" + i + "] имеет неверный формат.");
      if (typeof it.item_id !== "string" || !it.item_id) throw new Error("items[" + i + "]: требуется строковый item_id.");
      if (typeof it.quote !== "string") throw new Error("items[" + i + "]: требуется строковый quote.");
    });
    return items;
  }

  function validateFacts(data) {
    if (!data || typeof data !== "object" || data.task !== "facts" || !Array.isArray(data.items)) {
      throw new Error("Неверный формат: ожидается {\"task\":\"facts\",\"items\":[...]}. ");
    }
    validateFactItems(data.items);
    return data;
  }

  //: Файл дефектов — тот же формат фактов (task:"facts"), но без полей
  //: дефекта карточка не знает, что именно проверять. Поэтому такой файл
  //: принимаем только когда в нём действительно есть дефекты.
  function validateDefects(data) {
    if (!data || typeof data !== "object" || !Array.isArray(data.items)) {
      throw new Error("Неверный формат: ожидается {\"task\":\"facts\",\"items\":[...]} с полями дефектов.");
    }
    validateFactItems(data.items);
    if (!hasDefects(data.items)) {
      throw new Error("В файле нет карточек дефектов: нужен хотя бы один элемент с непустым expected_code, kind, norm или note.");
    }
    return data;
  }
  function validateLinking(data) {
    if (!data || typeof data !== "object" || data.task !== "linking" || !Array.isArray(data.pairs)) {
      throw new Error("Неверный формат: ожидается {\"task\":\"linking\",\"pairs\":[...]}. ");
    }
    data.pairs.forEach((p, i) => {
      if (!p || typeof p !== "object") throw new Error("pairs[" + i + "] имеет неверный формат.");
      if (typeof p.pair_id !== "string" || !p.pair_id) throw new Error("pairs[" + i + "]: требуется строковый pair_id.");
      if (!p.mention_a || typeof p.mention_a.quote !== "string") throw new Error("pairs[" + i + "]: требуется mention_a.quote.");
      if (!p.mention_b || typeof p.mention_b.quote !== "string") throw new Error("pairs[" + i + "]: требуется mention_b.quote.");
    });
    return data;
  }
  function normalizeData(data, task) {
    if (task === "defects") return validateDefects(data);
    return task === "facts" ? validateFacts(data) : validateLinking(data);
  }

  function renderQuote(quote, start, end) {
    const text = quote == null ? "" : String(quote);
    // start/end — смещения в документе, а не в цитате. Подсвечивать внутри
    // цитаты нечего: она и есть кандидат. Контекст показывает showContext().
    return escapeHtml(text);
  }

  function renderFacts(item) {
    const ans = getAnswer(item.item_id);
    const partiesStr = Array.isArray(ans.parties) ? ans.parties.join(", ") : "";
    const showDetails = ans.decision === "FACT";
    const optionsHtml = FACT_TYPE_OPTIONS.map(o => `<option value="${escapeHtml(o.value)}"${ans.fact_type === o.value ? " selected" : ""}>${escapeHtml(o.label)}</option>`).join("");
    return `
      <article class="card">
        <div class="card-meta">
          <span><strong>ID:</strong> ${escapeHtml(item.item_id)}</span>
          <span><strong>Код дела:</strong> ${escapeHtml(item.case_id || "—")}</span>
          <span><strong>Источник:</strong> ${escapeHtml(item.source_id || "—")}</span>
        </div>
        <div class="quote-box">${renderQuote(item.quote, item.start, item.end)}</div>
        <div id="quoteContext" class="context-box" hidden></div>

        <p class="question-title">Есть ли здесь факт?</p>
        <div class="decision-row" role="group" aria-label="Есть ли здесь факт?">
          <button type="button" class="decision-btn" data-decision="FACT" aria-pressed="${ans.decision === "FACT"}">Да <span class="key-hint">1</span></button>
          <button type="button" class="decision-btn" data-decision="NO_FACT" aria-pressed="${ans.decision === "NO_FACT"}">Нет <span class="key-hint">2</span></button>
          <button type="button" class="decision-btn" data-decision="UNSURE" aria-pressed="${ans.decision === "UNSURE"}">Не уверен <span class="key-hint">3</span></button>
        </div>

        <div id="factDetails" ${showDetails ? "" : "hidden"}>
          <div class="details-grid">
            <div class="field">
              <label for="factType">Тип факта</label>
              <select id="factType" class="select-input">${optionsHtml}</select>
            </div>
            <div class="field">
              <label for="factAmount">Сумма</label>
              <input id="factAmount" class="text-input" type="text" placeholder="150000 или 7919,17; 0,72" value="${escapeHtml(ans.amount)}">
            </div>
            <div class="field">
              <label for="factDate">Дата</label>
              <input id="factDate" class="text-input" type="text" placeholder="2025-02-03 или «с июня по декабрь 2010»" value="${escapeHtml(ans.date)}">
            </div>
            <div class="field">
              <label for="factParties">Участники (через запятую)</label>
              <input id="factParties" class="text-input" type="text" placeholder="ООО «Альфа», ООО «Бета»" value="${escapeHtml(partiesStr)}">
            </div>
            <div class="field full">
              <label class="inline-check"><input id="factNegation" type="checkbox"${ans.negation ? " checked" : ""}> <span>Отрицание (факт описан как не произошедший / отсутствующий)</span></label>
            </div>
            <div class="field full">
              <label for="factComment">Комментарий</label>
              <textarea id="factComment" class="textarea-input" rows="3" placeholder="Необязательно">${escapeHtml(ans.comment)}</textarea>
            </div>
          </div>
        </div>
        <div id="factCommentWrap" ${showDetails ? "hidden" : ""}>
          <div class="field">
            <label for="factCommentSimple">Комментарий</label>
            <textarea id="factCommentSimple" class="textarea-input" rows="3" placeholder="Необязательно">${escapeHtml(ans.comment)}</textarea>
          </div>
        </div>
      </article>`;
  }

  function renderMention(label, m) {
    const source = (m && m.source_id) ? String(m.source_id) : "";
    return `
      <div class="mention-card">
        <div class="mention-label">${escapeHtml(label)}</div>
        ${source ? `<p class="pair-source">Документ: ${escapeHtml(source)}</p>` : ""}
        <div class="quote-box">${renderQuote(m ? m.quote : "", null, null)}</div>
      </div>`;
  }

  function renderLinking(pair) {
    const ans = getAnswer(pair.pair_id);
    return `
      <article class="card">
        <div class="card-meta">
          <span><strong>Пара:</strong> ${escapeHtml(pair.pair_id)}</span>
          <span><strong>Код дела:</strong> ${escapeHtml(pair.case_id || "—")}</span>
        </div>
        <p class="question-title">Это одно и то же событие?</p>
        <p class="question-hint">Одно событие — если оба фрагмента описывают одно и то же: ту же передачу денег, тот же договор, то же заседание. Если отличается сумма или дата — это разные события.</p>
        <div class="linking-grid">
          ${renderMention("Фрагмент A", pair.mention_a || {})}
          ${renderMention("Фрагмент B", pair.mention_b || {})}
        </div>
        <div class="decision-row" role="group" aria-label="Это одно и то же событие?">
          <button type="button" class="decision-btn" data-label="SAME" aria-pressed="${ans.label === "SAME"}">Одно событие <span class="key-hint">1</span></button>
          <button type="button" class="decision-btn" data-label="DIFFERENT" aria-pressed="${ans.label === "DIFFERENT"}">Разные <span class="key-hint">2</span></button>
          <button type="button" class="decision-btn" data-label="UNSURE" aria-pressed="${ans.label === "UNSURE"}">Не уверен <span class="key-hint">3</span></button>
        </div>
        <label class="inline-check"><input id="linkConflict" type="checkbox"${ans.conflict ? " checked" : ""}> <span>Фрагменты противоречат друг другу</span></label>
        <div class="field" style="margin-top:12px;">
          <label for="linkComment" style="font-weight:600;font-size:0.92rem;display:block;margin-bottom:6px;">Комментарий</label>
          <textarea id="linkComment" class="textarea-input" rows="3" placeholder="Необязательно">${escapeHtml(ans.comment)}</textarea>
        </div>
      </article>`;
  }

  //: Карточка дефекта отвечает на другой вопрос, чем карточка факта:
  //: не «есть ли факт», а «дефект ли это». Поэтому тип, норма и пояснение
  //: вынесены наверх — юрист видит претензию до ответа, а не после.
  function renderDefects(item) {
    const ans = getAnswer(item.item_id);
    const code = item.expected_code || item.kind || "—";
    const kind = item.kind && item.kind !== code ? item.kind : "";
    const norm = item.norm
      ? escapeHtml(item.norm)
      : "<span class=\"defect-missing\">не указана</span>";
    const note = item.note
      ? escapeHtml(item.note)
      : "<span class=\"defect-missing\">пояснение не приложено — сверьтесь с материалами дела</span>";
    const needComment = ans.verdict === "CLARIFY";
    return `
      <article class="card">
        <div class="card-meta">
          <span><strong>ID:</strong> ${escapeHtml(item.item_id)}</span>
          <span><strong>Код дела:</strong> ${escapeHtml(item.case_id || "—")}</span>
          <span><strong>Документ:</strong> ${escapeHtml(item.source_id || "—")}</span>
        </div>
        <div class="quote-box">${renderQuote(item.quote, item.start, item.end)}</div>
        <div id="quoteContext" class="context-box" hidden></div>

        <dl class="defect-facts">
          <div class="defect-fact">
            <dt>Тип дефекта</dt>
            <dd><span class="defect-code">${escapeHtml(code)}</span>${kind ? ' <span class="defect-kind">' + escapeHtml(kind) + "</span>" : ""}</dd>
          </div>
          <div class="defect-fact">
            <dt>Норма</dt>
            <dd>${norm}</dd>
          </div>
          <div class="defect-fact full">
            <dt>Пояснение</dt>
            <dd>${note}</dd>
          </div>
        </dl>

        <p class="question-title">Это действительно дефект?</p>
        <p class="question-hint">«Да» — нарушение подтверждается материалами дела. «Нет» — это не дефект или пояснение ошибочно. «Уточнить» — нужна сверка с документами, комментарий обязателен.</p>
        <div class="decision-row" role="group" aria-label="Это действительно дефект?">
          <button type="button" class="decision-btn" data-verdict="DEFECT" aria-pressed="${ans.verdict === "DEFECT"}">Да <span class="key-hint">1</span></button>
          <button type="button" class="decision-btn" data-verdict="NO_DEFECT" aria-pressed="${ans.verdict === "NO_DEFECT"}">Нет <span class="key-hint">2</span></button>
          <button type="button" class="decision-btn" data-verdict="CLARIFY" aria-pressed="${ans.verdict === "CLARIFY"}">Уточнить <span class="key-hint">3</span></button>
        </div>

        <div id="defectCommentWrap" class="field defect-comment${needComment ? " required" : ""}">
          <label for="defectComment">Комментарий <span id="defectCommentHint" class="field-hint-inline">${needComment ? "Обязательно: что именно уточнить." : "Необязательно."}</span></label>
          <textarea id="defectComment" class="textarea-input" rows="3" placeholder="${needComment ? "Что нужно уточнить и по какому документу" : "Необязательно"}">${escapeHtml(ans.comment)}</textarea>
        </div>
      </article>`;
  }

  function getVisibleIndices() {
    if (state.task !== "defects") {
      return state.items.map((_, i) => i);
    }
    return filterDefectIndices(state.items, state.answers, state.filter);
  }

  function firstVisibleIndex() {
    const visible = getVisibleIndices();
    return visible.length > 0 ? visible[0] : -1;
  }

  function ensureIndexVisible() {
    if (state.task !== "defects") return;
    const visible = getVisibleIndices();
    if (visible.length === 0) return;
    if (visible.indexOf(state.index) === -1) {
      let next = visible[0];
      for (let i = 0; i < visible.length; i++) {
        if (visible[i] >= state.index) { next = visible[i]; break; }
        next = visible[i];
      }
      state.index = next;
    }
  }

  function goToVisible(step) {
    saveCurrent();
    const visible = getVisibleIndices();
    if (visible.length === 0) {
      setMessage(workMessage, "По текущему фильтру карточек нет.", "error");
      render();
      return;
    }
    const pos = visible.indexOf(state.index);
    let nextPos;
    if (pos === -1) {
      nextPos = step >= 0 ? 0 : visible.length - 1;
    } else {
      nextPos = Math.max(0, Math.min(visible.length - 1, pos + step));
    }
    state.index = visible[nextPos];
    persist();
    persistUiState();
    render();
  }

  function renderDefectsToolbar() {
    const isDefects = state.task === "defects";
    if (defectsToolbar) defectsToolbar.hidden = !isDefects;
    if (!isDefects) return;
    const progress = computeDefectsProgress(state.items, state.answers);
    if (progressDetail) {
      progressDetail.textContent = "Размечено " + progress.marked + " из " + progress.total;
    }
    if (defectFilter && defectFilter.value !== state.filter) {
      defectFilter.value = state.filter;
    }
    if (beforeUnloadToggle) beforeUnloadToggle.checked = !!state.warnOnLeave;
    if (unmarkedSummary) {
      if (progress.unmarked === 0) {
        unmarkedSummary.innerHTML = "<span style=\"color:var(--ok);font-weight:700;\">Все дефекты размечены.</span>";
      } else {
        const pills = progress.unmarkedIds.map((id) => {
          const itemIndex = state.items.findIndex((it) => String(it.item_id || "") === id);
          return '<button type="button" class="unmarked-pill" data-jump-index="' + itemIndex + '">' + escapeHtml(id) + "</button>";
        }).join("");
        unmarkedSummary.innerHTML = "<strong>Не размечены (" + progress.unmarked + "):</strong> <span class=\"unmarked-list\">" + pills + "</span>";
      }
      unmarkedSummary.querySelectorAll("[data-jump-index]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const idx = Number(btn.getAttribute("data-jump-index"));
          if (!Number.isInteger(idx) || idx < 0) return;
          if (state.filter !== "all") {
            state.filter = "all";
            if (defectFilter) defectFilter.value = "all";
          }
          saveCurrent();
          state.index = idx;
          persist();
          persistUiState();
          render();
          const card = cardContainer.querySelector(".card");
          if (card) card.scrollIntoView({ block: "start" });
        });
      });
    }
  }

  function updateProgress() {
    const total = state.items.length;
    const done = answeredCount();
    const pct = total ? Math.round((done / total) * 100) : 0;
    progressText.textContent = done + " ?? " + total;
    progressPercent.textContent = pct + "%";
    progressFill.style.width = pct + "%";
    progressBar.setAttribute("aria-valuenow", String(pct));
    const label = TASK_LABELS[state.task] || "";
    topbarMeta.textContent = state.task ? label + " ? " + done + "/" + total : "";
    renderDefectsToolbar();
  }

  //: Цитата без документа — половина работы: юрист не может проверить, о
  //: чём была фраза. Контекст берём только с локального сервера; на GitHub
  //: Pages его нет, и блок просто остаётся скрытым.
  const contextCache = new Map();

  function collapseSpace(value) {
    return String(value == null ? "" : value).replace(/\s+/g, " ").trim();
  }

  async function sourceText(caseId, sourceId) {
    if (BUNDLE && BUNDLE.sources) return BUNDLE.sources[sourceId] || "";
    const key = caseId + "/" + sourceId;
    if (contextCache.has(key)) return contextCache.get(key);
    let text = "";
    try {
      const url = "data/gold/source/" + encodeURIComponent(caseId) + "/" +
        encodeURIComponent(sourceId) + ".txt";
      const response = await fetch(url, { cache: "no-store" });
      // Явное декодирование: смещения считались по байтам в UTF-8, и
      // подставлять догадку браузера о кодировке нельзя.
      if (response.ok) text = new TextDecoder("utf-8").decode(await response.arrayBuffer());
    } catch (err) {
      text = "";
    }
    contextCache.set(key, text);
    return text;
  }

  //: Просмотр документов дела. Пояснение дефекта часто ссылается на другой
  //: документ («акт 0044»), а карточка показывает только цитату из источника.
  //: Без просмотра юрист ставит «уточнить», хотя материалы в деле есть.
  let caseDocsCache = null;

  async function loadCaseDocs() {
    if (caseDocsCache) return caseDocsCache;
    try {
      const response = await fetch("api/case-docs?case=" + encodeURIComponent(CASE_ID), { cache: "no-store" });
      if (!response.ok) return [];
      const payload = await response.json();
      const documents = Array.isArray(payload.documents) ? payload.documents : [];
      caseDocsCache = documents.filter((doc) => doc && typeof doc.id === "string");
    } catch (err) {
      caseDocsCache = [];
    }
    return caseDocsCache;
  }

  async function showDocument(sourceId) {
    if (!docsText) return;
    docsText.textContent = "Загрузка…";
    const text = await sourceText(CASE_ID, String(sourceId));
    docsText.textContent = text || "Документ не найден на сервере.";
  }

  async function openDocsModal(preferredId) {
    if (!docsModal || !docsSelect) return;
    const documents = await loadCaseDocs();
    docsSelect.innerHTML = "";
    if (!documents.length) {
      docsSelect.innerHTML = '<option value="">Документы недоступны</option>';
      docsModal.hidden = false;
      if (docsText) docsText.textContent = "Сервер не отдал список документов дела.";
      return;
    }
    documents.forEach((doc) => {
      const option = document.createElement("option");
      option.value = doc.id;
      option.textContent = doc.id;
      docsSelect.appendChild(option);
    });
    const target = preferredId && documents.some((doc) => doc.id === preferredId) ? preferredId : documents[0].id;
    docsSelect.value = target;
    docsModal.hidden = false;
    await showDocument(target);
  }

  function closeDocsModal() {
    if (docsModal) docsModal.hidden = true;
  }

  async function showContext(item) {
    const box = document.getElementById("quoteContext");
    if (!box || !item || !item.source_id) return;
    const start = typeof item.start === "number" ? item.start : -1;
    const end = typeof item.end === "number" ? item.end : -1;
    if (start < 0 || end <= start) return;
    // Путь к документу строится от каталога дела, а не от item.case_id:
    // в разметке там номер дела («3-204/2025»), а каталог называется иначе.
    const text = await sourceText(CASE_ID, String(item.source_id));
    const current = currentItem();
    if (!text || !current || current.item_id !== item.item_id) return;
    if (end > text.length) return;
    const fragment = text.slice(start, end);
    // Смещения принадлежат конкретной версии документа. Если текст
    // перегенерировали, подсветка уедет на чужую фразу — лучше не показывать.
    if (collapseSpace(fragment) !== collapseSpace(item.quote)) return;
    const left = Math.max(0, start - 500);
    const right = Math.min(text.length, end + 500);
    box.innerHTML =
      '<p class="context-title">Фрагмент в документе «' + escapeHtml(String(item.source_id)) + '»</p>' +
      (left > 0 ? "… " : "") +
      escapeHtml(text.slice(left, start)) +
      "<mark>" + escapeHtml(fragment) + "</mark>" +
      escapeHtml(text.slice(end, right)) +
      (right < text.length ? " …" : "");
    box.hidden = false;
    // Подсветка должна быть видна сразу: без прокрутки юрист читает
    // заголовок документа и не понимает, где цитата.
    const mark = box.querySelector("mark");
    if (mark) box.scrollTop = Math.max(0, mark.offsetTop - box.clientHeight / 3);
  }

  function render() {
    if (exportAdjudicationBtn) exportAdjudicationBtn.hidden = state.task !== "defects";
    if (defectsToolbar) defectsToolbar.hidden = state.task !== "defects";
    if (state.task === "defects") ensureIndexVisible();
    const visible = getVisibleIndices();
    const item = currentItem();
    taskBadge.textContent = TASK_BADGES[state.task] || "";
    workTitle.textContent = TASK_TITLES[state.task] || "Разметка";
    annotatorLabel.textContent = state.annotator ? "Разметчик: " + state.annotator : "";

    if (state.task === "defects" && visible.length === 0) {
      cardContainer.innerHTML = '<div class="empty-filter">По выбранному фильтру карточек нет. Выберите другой фильтр.</div>';
      prevBtn.disabled = true;
      nextBtn.disabled = true;
      updateProgress();
      persistUiState();
      return;
    }

    if (!item) {
      cardContainer.innerHTML = "";
      updateProgress();
      persistUiState();
      return;
    }

    if (state.task === "linking") cardContainer.innerHTML = renderLinking(item);
    else if (state.task === "defects") cardContainer.innerHTML = renderDefects(item);
    else cardContainer.innerHTML = renderFacts(item);

    bindCardEvents();
    if (state.task === "facts" || state.task === "defects") showContext(item);

    if (state.task === "defects") {
      const pos = visible.indexOf(state.index);
      prevBtn.disabled = pos <= 0;
      nextBtn.disabled = pos === -1 || pos >= visible.length - 1;
    } else {
      prevBtn.disabled = state.index === 0;
      nextBtn.disabled = state.index >= state.items.length - 1;
    }
    updateProgress();
    persistUiState();
    setMessage(workMessage, "", "");
  }

  function collectCurrentAnswer() {
    const item = currentItem();
    if (!item) return null;
    if (state.task === "defects") {
      const prev = getAnswer(item.item_id);
      const verdictBtn = cardContainer.querySelector(".decision-btn[aria-pressed='true']");
      const commentEl = document.getElementById("defectComment");
      return {
        verdict: verdictBtn ? verdictBtn.getAttribute("data-verdict") : (prev.verdict || ""),
        comment: commentEl ? commentEl.value : (prev.comment || "")
      };
    }
    if (state.task === "facts") {
      const prev = getAnswer(item.item_id);
      const decisionBtn = cardContainer.querySelector(".decision-btn[aria-pressed='true']");
      const decision = decisionBtn ? decisionBtn.getAttribute("data-decision") : (prev.decision || "");
      const commentEl = document.getElementById(decision === "FACT" ? "factComment" : "factCommentSimple");
      const comment = commentEl ? commentEl.value : (prev.comment || "");
      if (decision === "FACT") {
        const partiesRaw = (document.getElementById("factParties") || {}).value || "";
        const parties = partiesRaw.split(",").map(s => s.trim()).filter(s => s.length > 0);
        return {
          decision,
          fact_type: (document.getElementById("factType") || {}).value || "",
          amount: (document.getElementById("factAmount") || {}).value || "",
          date: (document.getElementById("factDate") || {}).value || "",
          parties,
          negation: !!(document.getElementById("factNegation") || {}).checked,
          comment
        };
      }
      return { decision, fact_type: "", amount: "", date: "", parties: [], negation: false, comment };
    }
    const prev = getAnswer(item.pair_id);
    const labelBtn = cardContainer.querySelector(".decision-btn[aria-pressed='true']");
    return {
      label: labelBtn ? labelBtn.getAttribute("data-label") : (prev.label || ""),
      conflict: !!(document.getElementById("linkConflict") || {}).checked,
      comment: (document.getElementById("linkComment") || {}).value || ""
    };
  }

  function saveCurrent() {
    const item = currentItem();
    if (!item) return;
    state.answers[currentId(item)] = collectCurrentAnswer();
    persist();
    updateProgress();
  }

  function bindCardEvents() {
    cardContainer.querySelectorAll(".decision-btn").forEach(btn => {
      btn.addEventListener("click", () => {
        cardContainer.querySelectorAll(".decision-btn").forEach(b => b.setAttribute("aria-pressed", "false"));
        btn.setAttribute("aria-pressed", "true");
        if (state.task === "defects") {
          //: Комментарий обязателен только для «Уточнить». Подсказка
          //: меняется сразу, чтобы юрист не узнал об этом при переходе.
          const needComment = btn.getAttribute("data-verdict") === "CLARIFY";
          const wrap = document.getElementById("defectCommentWrap");
          const hint = document.getElementById("defectCommentHint");
          const field = document.getElementById("defectComment");
          if (wrap) wrap.classList.toggle("required", needComment);
          if (hint) hint.textContent = needComment ? "Обязательно: что именно уточнить." : "Необязательно.";
          if (field) {
            field.placeholder = needComment ? "Что нужно уточнить и по какому документу" : "Необязательно";
            //: При «Уточнить» курсор сразу в поле: иначе юрист жмёт Enter,
            //: получает отказ и ищет, куда писать.
            if (needComment) field.focus();
          }
        }
        if (state.task === "facts") {
          const decision = btn.getAttribute("data-decision");
          const details = document.getElementById("factDetails");
          const simpleWrap = document.getElementById("factCommentWrap");
          const show = decision === "FACT";
          if (details) details.hidden = !show;
          if (simpleWrap) simpleWrap.hidden = show;
          // keep comment in sync between the two comment fields
          const fromId = show ? "factCommentSimple" : "factComment";
          const toId = show ? "factComment" : "factCommentSimple";
          const from = document.getElementById(fromId);
          const to = document.getElementById(toId);
          if (from && to && from.value !== to.value) to.value = from.value;
        }
        saveCurrent();
      });
    });

    cardContainer.querySelectorAll("input, select, textarea").forEach(el => {
      const evt = (el.tagName === "SELECT" || el.type === "checkbox") ? "change" : "input";
      el.addEventListener(evt, () => { saveCurrent(); });
    });
  }

  function goTo(index) {
    saveCurrent();
    const nextIndex = Math.max(0, Math.min(state.items.length - 1, index));
    state.index = nextIndex;
    persist();
    persistUiState();
    render();
  }

  function saveAndNext() {
    saveCurrent();
    const item = currentItem();
    const ans = item ? state.answers[currentId(item)] : null;
    if (!isAnswered(ans)) {
      setMessage(workMessage, "Сначала выберите ответ для карточки.", "error");
      return;
    }
    if (state.task === "defects" && ans.verdict === "CLARIFY" && !String(ans.comment || "").trim()) {
      setMessage(workMessage, "Для ответа «Уточнить» нужен комментарий: что именно проверить.", "error");
      const field = document.getElementById("defectComment");
      if (field) field.focus();
      return;
    }
    const visible = getVisibleIndices();
    if (visible.length === 0) {
      setMessage(workMessage, "Ответ сохранён. По текущему фильтру карточек нет.", "ok");
      render();
      return;
    }
    const pos = visible.indexOf(state.index);
    const nextPos = pos === -1 ? 0 : pos + 1;
    if (nextPos >= 0 && nextPos < visible.length) {
      state.index = visible[nextPos];
      persist();
      persistUiState();
      render();
      setMessage(workMessage, "Ответ сохранён.", "ok");
    } else {
      if (state.task === "defects") {
        const progress = computeDefectsProgress(state.items, state.answers);
        if (progress.unmarked > 0) {
          setMessage(workMessage, "Ответ сохранён. Остались неразмеченные: " + progress.unmarked + ".", "ok");
          render();
          return;
        }
      }
      setMessage(workMessage, "Ответ сохранён. Это последняя карточка в текущем фильтре.", "ok");
      render();
    }
  }

  //: Дело в имени файла: два экспорта за одну минуту иначе не различить.
  function exportCaseSlug() {
    return String(CASE_KEY).replace(/[^A-Za-z0-9-]+/g, "-").replace(/^-+|-+$/g, "") || "case";
  }

  function buildExport() {    const now = new Date();
    let payload;
    let filename;
    if (state.task === "facts") {
      payload = {
        schema: SCHEMA_VERSION,
        task: "facts",
        annotator: state.annotator,
        exported_at: formatIso(now),
        answers: state.items.map(it => {
          const a = getAnswer(it.item_id);
          const isFact = a.decision === "FACT";
          return {
            item_id: it.item_id,
            source_id: it.source_id || "",
            case_id: it.case_id || "",
            span: {
              start: typeof it.start === "number" ? it.start : 0,
              end: typeof it.end === "number" ? it.end : 0,
              quote: it.quote || ""
            },
            decision: a.decision || "UNSURE",
            fact_type: isFact ? (a.fact_type || "") : "",
            amount: isFact ? (a.amount || "") : "",
            date: isFact ? (a.date || "") : "",
            parties: isFact ? (Array.isArray(a.parties) ? a.parties : []) : [],
            negation: isFact ? !!a.negation : false,
            comment: a.comment || ""
          };
        })
      };
      filename = "gold-facts-" + exportCaseSlug() + "-" + formatExportDate(now) + ".json";
    } else if (state.task === "defects") {
      //: Экспорт дефектов самодостаточен: к вердикту приложены исходные
      //: поля карточки. Без expected_code/kind сверять ответ не с чем, а без
      //: note непонятно, какую претензию проверял юрист.
      payload = {
        schema: SCHEMA_VERSION,
        task: "defects",
        annotator: state.annotator,
        exported_at: formatIso(now),
        answers: state.items.map(it => {
          const a = getAnswer(it.item_id);
          return {
            item_id: it.item_id,
            case_id: it.case_id || "",
            source_id: it.source_id || "",
            quote: it.quote || "",
            start: typeof it.start === "number" ? it.start : 0,
            end: typeof it.end === "number" ? it.end : 0,
            expected_code: it.expected_code || "",
            kind: it.kind || "",
            norm: it.norm || "",
            note: it.note || "",
            verdict: a.verdict || "",
            comment: a.comment || ""
          };
        })
      };
      filename = "gold-defects-" + exportCaseSlug() + "-" + formatExportDate(now) + ".json";
    } else {
      payload = {
        schema: SCHEMA_VERSION,
        task: "linking",
        annotator: state.annotator,
        exported_at: formatIso(now),
        answers: state.items.map(p => {
          const a = getAnswer(p.pair_id);
          const left = p.mention_a || {};
          const right = p.mention_b || {};
          // Дело и упоминания нужны, чтобы экспорт был самодостаточным:
          // без них непонятно, какие фрагменты сравнивались.
          return {
            pair_id: p.pair_id,
            case_id: p.case_id || "",
            mention_a: { id: left.id || "", quote: left.quote || "", source_id: left.source_id || "" },
            mention_b: { id: right.id || "", quote: right.quote || "", source_id: right.source_id || "" },
            label: a.label || "UNSURE",
            conflict: !!a.conflict,
            comment: a.comment || ""
          };
        })
      };
      filename = "gold-linking-" + exportCaseSlug() + "-" + formatExportDate(now) + ".json";
    }
    return { payload, filename };
  }

  //: «Уточнить» без комментария в экспорт не уходит: иначе в файле остаётся
  //: вердикт, по которому нельзя понять, что проверять. Возвращаемся к такой
  //: карточке, чтобы её не искали вручную.
  function ensureDefectsComplete() {
    if (state.task !== "defects") return true;
    for (let i = 0; i < state.items.length; i += 1) {
      const answer = state.answers[state.items[i].item_id];
      if (answer && answer.verdict === "CLARIFY" && !String(answer.comment || "").trim()) {
        if (i !== state.index) goTo(i);
        setMessage(workMessage, "Карточка " + (i + 1) + ": ответ «Уточнить» без комментария. Заполните его перед экспортом.", "error");
        const field = document.getElementById("defectComment");
        if (field) field.focus();
        return false;
      }
    }
    return true;
  }

  function buildAdjudicationPayload() {
    var now = new Date();
    var answers = {};
    for (var i = 0; i < state.items.length; i++) {
      var it = state.items[i];
      answers[it.item_id] = getAnswer(it.item_id);
    }
    var reviewer = String(state.annotator || "").trim();
    var payload = buildDefectsAdjudicationExport({
      caseId: CASE_KEY,
      reviewer: reviewer,
      exportedAt: formatIso(now),
      items: state.items,
      answers: answers
    });
    var filename = _goldAdjudicationFilename(CASE_KEY, payload.exported_at);
    return { payload: payload, filename: filename };
  }

  function exportAdjudicationJson() {
    saveCurrent();
    if (state.task !== "defects") {
      setMessage(workMessage, "Экспорт для судебной проверки доступен только в задаче дефектов.", "error");
      return;
    }
    var built = buildAdjudicationPayload();
    var payload = built.payload;
    var filename = built.filename;
    var blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" });
    var url = URL.createObjectURL(blob);
    var a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
    if (!payload.complete) {
      var marked = 0;
      for (var k = 0; k < payload.answers.length; k++) {
        if (payload.answers[k].verdict) marked += 1;
      }
      setMessage(
        workMessage,
        "Экспорт для судебной проверки сохранён: " + filename + ". Отмечено ответов (" + marked + "/" + payload.answers.length + ") — файл не готов.",
        "error"
      );
      return;
    }
    setMessage(workMessage, "Экспорт для судебной проверки сохранён: " + filename + ". Файл помечен готовым.", "ok");
  }

  function exportJson() {
    saveCurrent();
    if (!ensureDefectsComplete()) return;
    const { payload, filename } = buildExport();
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
    setMessage(workMessage, "Файл скачан: " + filename, "ok");
  }

  async function saveToProject() {
    saveCurrent();
    if (!ensureDefectsComplete()) return;
    const { payload, filename } = buildExport();
    try {
      const response = await fetch("api/save-export", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ filename, payload })
      });
      if (!response.ok) throw new Error("сервер ответил " + response.status);
      const result = await response.json();
      setMessage(workMessage, "Сохранено в проект: " + result.path, "ok");
    } catch (err) {
      setMessage(
        workMessage,
        "Не удалось сохранить в проект (" + (err.message || err) + "). Используйте «Экспорт JSON».",
        "error"
      );
    }
  }

  function startSession(task, data, annotator, resume) {
    state.task = task;
    state.annotator = annotator;
    state.items = task === "linking" ? data.pairs.slice() : data.items.slice();
    state.answers = {};
    state.index = 0;
    state.filter = "all";
    state.warnOnLeave = true;
    if (task !== "linking") state.caseHasDefects = hasDefects(state.items);

    migrateLegacyAnswers(task, annotator);
    const saved = loadSaved(task, annotator);
    if (saved && saved.answers && typeof saved.answers === "object") {
      state.answers = saved.answers;
      if (Number.isInteger(saved.index)) {
        state.index = Math.max(0, Math.min(state.items.length - 1, saved.index));
      }
      dropMismatchedAnswers(saved, task);
    }
    // UI-состояние (позиция/фильтр) храним отдельно: только id и вердикты, без текстов документов.
    const ui = task === "defects" ? loadUiState(task, annotator) : null;
    if (ui && typeof ui === "object") {
      if (typeof ui.filter === "string" && DEFECT_FILTERS.indexOf(ui.filter) !== -1) {
        state.filter = ui.filter;
      }
      if (Number.isInteger(ui.index)) {
        state.index = Math.max(0, Math.min(state.items.length - 1, ui.index));
      }
      if (ui.warnOnLeave === false) state.warnOnLeave = false;
    }
    if (!resume) {
      // При новой загрузке файла/демо: если сохранения нет — начать с чистого состояния.
      if (!saved) { state.answers = {}; state.index = 0; }
      if (!ui) { state.filter = "all"; }
    }
    if (REDO_MODE) {
      // Режим перепроверки: ответы сбрасываем, позицию и фильтр оставляем нейтральными.
      for (const item of state.items) delete state.answers[currentId(item)];
      state.index = 0;
      state.filter = "all";
    }

    persist();
    persistUiState();
    setupScreen.hidden = true;
    workScreen.hidden = false;
    updateTaskTabs();
    render();
  }

  function loadDemo() {
    const task = getSelectedTask();
    const annotator = annotatorInput.value.trim();
    if (!annotator) { setMessage(setupMessage, "Укажите, кто размечает.", "error"); annotatorInput.focus(); return; }
    const data = task === "facts" ? DEMO_FACTS : task === "defects" ? DEMO_DEFECTS : DEMO_LINKING;
    setMessage(setupMessage, "", "");
    startSession(task, data, annotator, false);
    setMessage(workMessage, "Загружены демо-данные (" + state.items.length + " шт.).", "ok");
  }

  //: Файл фактов с полями дефекта открываем в режиме дефектов: спрашивать
  //: «есть ли здесь факт?» про пустой файл или расхождение сумм бессмысленно.
  function resolveTask(requested, data) {
    if (requested === "facts" && data && hasDefects(data.items)) return "defects";
    return requested;
  }

  function loadFile(file) {
    const task = getSelectedTask();
    const annotator = annotatorInput.value.trim();
    if (!annotator) { setMessage(setupMessage, "Укажите, кто размечает.", "error"); annotatorInput.focus(); fileInput.value = ""; return; }
    const reader = new FileReader();
    reader.onload = () => {
      try {
        const parsed = parseInput(String(reader.result || ""));
        const data = normalizeData(parsed, task);
        const actual = resolveTask(task, data);
        setMessage(setupMessage, "", "");
        startSession(actual, data, annotator, false);
        const prefix = actual !== requested
          ? "В файле есть поля дефектов — включён режим «Дефекты». "
          : "";
        setMessage(workMessage, prefix + "Файл загружен: " + state.items.length + " элемент(ов).", "ok");
      } catch (err) {
        setMessage(setupMessage, err.message || "Ошибка при чтении файла.", "error");
      } finally {
        fileInput.value = "";
      }
    };
    reader.onerror = () => { setMessage(setupMessage, "Не удалось прочитать файл.", "error"); fileInput.value = ""; };
    reader.readAsText(file, "utf-8");
  }

  let redirecting = false;

  function caseOptionLabel(info) {
    const head = info.number ? "№ " + info.number : "без номера";
    const parts = [head];
    if (info.subject) {
      const subject = String(info.subject);
      parts.push(subject.length > 30 ? subject.slice(0, 29).trimEnd() + "…" : subject);
    }
    parts.push(info.facts + " ф.");
    if (info.gold) parts.push("размечено " + info.gold);
    if (info.has_source === false) parts.push("нет материалов");
    return parts.join(" · ");
  }

  function caseFullLabel(info) {
    const head = info.number ? "Дело № " + info.number : "Дело без номера";
    return info.subject ? head + " — " + info.subject : head;
  }

  //: Список дел отдаёт локальный сервер. На GitHub Pages этого адреса нет —
  //: тогда выбор скрыт, и остаётся загрузка файла.
  async function loadCaseList() {
    if (BUNDLE_CASE) {
      // В автономном файле одно дело: список не нужен, ярлык уже известен.
      if (caseLabelEl) caseLabelEl.textContent = caseFullLabel(BUNDLE_CASE);
      if (caseSelect && caseSelect.parentElement) caseSelect.parentElement.hidden = true;
      return;
    }
    if (!caseSelect || (location.protocol !== "http:" && location.protocol !== "https:")) return;    let cases = [];
    try {
      const response = await fetch("api/cases", { cache: "no-store" });
      if (!response.ok) return;
      const payload = await response.json();
      cases = Array.isArray(payload.cases) ? payload.cases : [];
    } catch (err) {
      return;
    }
    if (cases.length === 0) return;

    caseSelect.innerHTML = "";
    for (const info of cases) {
      const option = document.createElement("option");
      option.value = info.id;
      option.textContent = caseOptionLabel(info);
      option.selected = info.id === CASE_ID;
      option.disabled = info.has_source === false;
      caseSelect.appendChild(option);
    }
    if (caseSelect.parentElement) caseSelect.parentElement.hidden = false;
    const current = cases.find((info) => info.id === CASE_ID);
    if (current && caseLabelEl) caseLabelEl.textContent = caseFullLabel(current);
    caseSelect.addEventListener("change", () => {
      const params = new URLSearchParams(location.search);
      params.set("case", caseSelect.value);
      location.assign(location.pathname + "?" + params.toString() + location.hash);
    });

    // Без ?case= открываем первое неразмеченное дело: юристу незачем
    // начинать с дела, которое уже сдано.
    if (!new URLSearchParams(location.search).get("case")) {
      const next = cases.find((info) => info.has_source !== false && !info.gold);
      if (next && next.id !== CASE_ID) {
        const params = new URLSearchParams();
        params.set("case", next.id);
        redirecting = true;
        location.replace(location.pathname + "?" + params.toString() + location.hash);
      }
    }
  }

  async function tryLocalAutoLoad() {
    if (!BUNDLE && location.protocol !== "http:" && location.protocol !== "https:") return;
    if (workScreen.hidden === false) return;
    const task = getSelectedTask();
    const annotator = annotatorInput.value.trim() || DEFAULT_ANNOTATOR;
    annotatorInput.value = annotator;
    // #need-type — добор карточек без типа; #redo / ?view=redo — переразметка.
    const suffix = VIEW ? "-" + VIEW : "";
    try {
      let parsed;
      if (BUNDLE) {
        //: В автономном файле дефекты лежат в разделе фактов: отдельного
        //: раздела сборщик не делает.
        parsed = BUNDLE[task] || (task === "defects" ? BUNDLE.facts : null);
        const count = parsed ? (task === "linking" ? parsed.pairs : parsed.items) : null;
        if (!count || !count.length) {
          setMessage(setupMessage, "В этом файле нет данных для выбранного режима.", "");
          return;
        }
      } else {
        const url = LOCAL_DATASETS[task].replace(/\.json$/, suffix + ".json");
        const response = await fetch(url, { cache: "no-store" });
        if (!response.ok) {
          setMessage(setupMessage, "Локальные данные не найдены. Загрузите файл или демо.", "");
          return;
        }
        parsed = await response.json();
      }
      // Пока шёл запрос, пользователь мог переключить режим — не стартуем не тот.
      if (getSelectedTask() !== task || workScreen.hidden === false) return;
      //: Дефекты запрошены явно, а в деле их нет: карточке нечего проверять.
      if (task === "defects" && !hasDefects(parsed.items)) {
        setMessage(setupMessage, "В этом деле нет карточек дефектов. Выберите тип разметки «Факты».", "");
        return;
      }
      const data = normalizeData(parsed, task);
      const actual = resolveTask(task, data);
      startSession(actual, data, annotator, true);
      setMessage(
        workMessage,
        (actual !== task ? "Включён режим «Дефекты»: в данных есть поля дефектов. " : "") +
          "Дело " + CASE_LABEL + ": " + state.items.length + " шт. Ответы сохраняются сами.",
        "ok"
      );
    } catch (err) {
      setMessage(setupMessage, "Автозагрузка недоступна: " + (err.message || err), "");
    }
  }

  function resumeSession() {
    const task = getSelectedTask();
    const annotator = annotatorInput.value.trim();
    if (!annotator) { setMessage(setupMessage, "Укажите, кто размечает.", "error"); return; }
    const saved = loadSaved(task, annotator);
    if (!saved) { setMessage(setupMessage, "Сохранённых ответов для этого имени и режима нет.", "error"); return; }
    const items = Array.isArray(saved.items) ? saved.items : null;
    if (items && items.length > 0) {
      const data = task === "linking" ? { task: "linking", pairs: items } : { task: "facts", items };
      startSession(task, data, annotator, true);
      setMessage(workMessage, "Сессия восстановлена из браузера.", "ok");
      return;
    }
    setMessage(setupMessage, "Для продолжения загрузите тот же файл или демо-данные — ответы восстановятся автоматически.", "ok");
  }

  // --- events ---
  loadDemoBtn.addEventListener("click", loadDemo);
  fileInput.addEventListener("change", (e) => { const f = e.target.files && e.target.files[0]; if (f) loadFile(f); });
  continueBtn.addEventListener("click", resumeSession);
  prevBtn.addEventListener("click", () => { if (state.task === "defects") goToVisible(-1); else goTo(state.index - 1); });
  nextBtn.addEventListener("click", () => { if (state.task === "defects") goToVisible(1); else goTo(state.index + 1); });
  saveNextBtn.addEventListener("click", saveAndNext);
  exportBtn.addEventListener("click", exportJson);
  if (exportAdjudicationBtn) exportAdjudicationBtn.addEventListener("click", exportAdjudicationJson);
  if (saveProjectBtn) saveProjectBtn.addEventListener("click", saveToProject);
    backToSetupBtn.addEventListener("click", () => { saveCurrent(); workScreen.hidden = true; setupScreen.hidden = false; updateContinueVisibility(); setMessage(setupMessage, "Возврат к выбору. Ответы сохранены в браузере?.", "ok"); });

  if (defectFilter) defectFilter.addEventListener("change", () => {
    state.filter = defectFilter.value || "all";
    ensureIndexVisible();
    persistUiState();
    render();
  });

  if (beforeUnloadToggle) beforeUnloadToggle.addEventListener("change", () => {
    state.warnOnLeave = !!beforeUnloadToggle.checked;
    persistUiState();
  });

  if (shortcutsBtn) shortcutsBtn.addEventListener("click", () => {
    if (!shortcutsPanel) return;
    const nextHidden = !shortcutsPanel.hidden;
    shortcutsPanel.hidden = nextHidden;
    shortcutsBtn.setAttribute("aria-expanded", String(!nextHidden));
  });

  if (docsBtn) docsBtn.addEventListener("click", () => {
    const item = currentItem();
    const note = item && item.note ? String(item.note) : "";
    const match = note.match(/документ\s*№?\s*(\d{3,4})/i);
    const preferred = match ? match[1] : null;
    openDocsModal(preferred);
  });
  if (docsClose) docsClose.addEventListener("click", closeDocsModal);
  if (docsSelect) docsSelect.addEventListener("change", () => showDocument(docsSelect.value));
  if (docsModal) docsModal.addEventListener("click", (event) => {
    if (event.target === docsModal) closeDocsModal();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && docsModal && !docsModal.hidden) {
      closeDocsModal();
    }
  });

  annotatorInput.addEventListener("input", () => {
    try { localStorage.setItem(ANNOTATOR_KEY, annotatorInput.value.trim()); } catch (e) { /* приватный режим */ }
    updateContinueVisibility();
  });
  document.querySelectorAll('input[name="taskChoice"]').forEach(r => r.addEventListener("change", () => {
    updateContinueVisibility();
    if (!setupScreen.hidden) tryLocalAutoLoad();
  }));

  document.addEventListener("keydown", (e) => {
    if (workScreen.hidden) return;
    const tag = (e.target.tagName || "").toLowerCase();
    if (tag === "input" || tag === "textarea" || tag === "select" || e.isComposing) return;
    if (e.ctrlKey || e.metaKey || e.altKey) return;

    const key = e.key;

    if (key === "?" || (key === "/" && e.shiftKey)) {
      e.preventDefault();
      if (shortcutsPanel) {
        const nextHidden = !shortcutsPanel.hidden;
        shortcutsPanel.hidden = nextHidden;
        if (shortcutsBtn) shortcutsBtn.setAttribute("aria-expanded", String(!nextHidden));
      }
      return;
    }

    if (key === "1" || key === "2" || key === "3") {
      e.preventDefault();
      const mapFacts = { "1": "FACT", "2": "NO_FACT", "3": "UNSURE" };
      const mapLink = { "1": "SAME", "2": "DIFFERENT", "3": "UNSURE" };
      const mapDefect = { "1": "DEFECT", "2": "NO_DEFECT", "3": "CLARIFY" };
      const attr = state.task === "linking" ? "data-label" : state.task === "defects" ? "data-verdict" : "data-decision";
      const map = state.task === "linking" ? mapLink : state.task === "defects" ? mapDefect : mapFacts;
      const val = map[key];
      const btn = cardContainer.querySelector(`.decision-btn[${attr}="${val}"]`);
      if (btn) btn.click();
      return;
    }

    if (key === "Enter") {
      e.preventDefault();
      saveAndNext();
      return;
    }

    const lower = String(key || "").toLowerCase();
    if (lower === "j" || key === "ArrowRight") {
      e.preventDefault();
      if (state.task === "defects") goToVisible(1);
      else goTo(state.index + 1);
      return;
    }
    if (lower === "k" || key === "ArrowLeft") {
      e.preventDefault();
      if (state.task === "defects") goToVisible(-1);
      else goTo(state.index - 1);
      return;
    }
  });

  updateContinueVisibility();
  if (!annotatorInput.value.trim()) {
    let savedName = "";
    try { savedName = localStorage.getItem(ANNOTATOR_KEY) || ""; } catch (e) { savedName = ""; }
    annotatorInput.value = savedName || DEFAULT_ANNOTATOR;
  }
  // Смена только хеша не перезагружает страницу: без этого ссылка #redo на
  // уже открытой вкладке оставляла бы прежний экран.
  // При закрытии/обновлении вкладки предупреждаем о неразмеченных дефектах (можно отключить).
  window.addEventListener("beforeunload", (e) => {
    if (state.task !== "defects") return;
    saveCurrent();
    if (!shouldWarnBeforeUnload(state.items, state.answers, state.warnOnLeave)) return;
    e.preventDefault();
    e.returnValue = "";
  });

  // Переключение режима просмотра по hash (например #redo) требует перезагрузки.
  window.addEventListener("hashchange", () => location.reload());

  applyTaskParam();
  updateContinueVisibility();

  if (caseLabelEl) caseLabelEl.textContent = "Дело " + CASE_LABEL;
  // В автономном файле нет сервера: кнопка «Сохранить в проект» только
  // пугала бы ошибкой, экспорт идёт файлом.
  if (BUNDLE && saveProjectBtn) saveProjectBtn.hidden = true;
  // Список дел идёт первым: без ?case= страница переедет на первое
  // неразмеченное дело, и грузить материалы старого уже незачем.
  (async () => {
    await loadCaseList();
    if (!redirecting) tryLocalAutoLoad();
  })();
})();
