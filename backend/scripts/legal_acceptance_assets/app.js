(() => {
  'use strict';

  const tokenMeta = document.querySelector('meta[name="acceptance-token"]');
  const TOKEN = tokenMeta ? tokenMeta.getAttribute('content') || '' : '';
  const PAGE_SIZE = 25;
  const CODE_NAMES = {
    'ГК': 'Гражданский кодекс РФ',
    'ГПК': 'Гражданский процессуальный кодекс РФ',
    'НК': 'Налоговый кодекс РФ',
    'СК': 'Семейный кодекс РФ'
  };
  const DECISION_DESCRIPTIONS = {
    accepted: 'Все пункты чек-листа отмечены. Реестр принимается для пилотных дел в объёме ниже.',
    accepted_with_remarks: 'Реестр принимается с условиями или замечаниями. Опишите их обязательно.',
    rejected: 'Реестр не принимается. Укажите причину отклонения обязательно.'
  };
  const REQUIRES_REMARKS = new Set(['accepted_with_remarks', 'rejected']);
  const REQUIRES_ALL_CHECKS = new Set(['accepted', 'accepted_with_remarks']);

  const state = {
    summary: null,
    latest: null,
    activeAct: null,
    checklist: new Set(),
    decision: 'accepted',
    registry: { page: 1, pageSize: PAGE_SIZE, code: '', article: '', totalPages: 1, loading: false }
  };

  const $ = (id) => document.getElementById(id);

  function el(tag, attrs, children) {
    const node = document.createElement(tag);
    if (attrs) {
      for (const [key, value] of Object.entries(attrs)) {
        if (value === null || value === undefined || value === false) continue;
        if (key === 'text') {
          node.textContent = String(value);
        } else if (key === 'class') {
          node.className = String(value);
        } else if (key === 'checked' || key === 'disabled' || key === 'selected' || key === 'required') {
          node[key] = Boolean(value);
        } else if (key === 'value') {
          node.value = String(value);
        } else {
          node.setAttribute(key, String(value));
        }
      }
    }
    if (children) {
      for (const child of children) {
        if (child === null || child === undefined || child === false) continue;
        node.append(child instanceof Node ? child : document.createTextNode(String(child)));
      }
    }
    return node;
  }

  function formatNumber(value) {
    return Number(value).toLocaleString('ru-RU');
  }

  function formatDay(iso) {
    if (!iso) return 'открыт';
    const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(iso));
    if (!m) return String(iso);
    return `${m[3]}.${m[2]}.${m[1]}`;
  }

  function formatStamp(iso) {
    if (!iso) return '—';
    return String(iso).replace('T', ' ').replace('Z', ' UTC');
  }

  function formatPeriod(row) {
    const from = formatDay(row.effective_from);
    const to = row.effective_to ? formatDay(row.effective_to) : 'открыт';
    return `${from} — ${to}`;
  }

  function safeSourceUrl(raw) {
    if (typeof raw !== 'string') return '';
    try {
      const url = new URL(raw);
      if ((url.protocol === 'https:' || url.protocol === 'http:') && url.hostname === 'actual.pravo.gov.ru') {
        return url.href;
      }
    } catch (_error) {
      return '';
    }
    return '';
  }

  function sourceCell(row) {
    const raw = String(row.source_url || '');
    const safe = safeSourceUrl(raw);
    const link = el('a', {
      class: 'source-link',
      href: safe || '#',
      target: '_blank',
      rel: 'noopener noreferrer',
      title: raw,
      text: 'Официальный источник ↗'
    });
    if (!safe) {
      link.removeAttribute('href');
      link.setAttribute('aria-disabled', 'true');
    }
    return el('div', null, [link, el('span', { class: 'source-url', text: raw })]);
  }

  function decisionBadgeClass(decision) {
    if (decision === 'accepted') return 'badge badge-ok';
    if (decision === 'accepted_with_remarks') return 'badge badge-warn';
    return 'badge badge-danger';
  }

  function decisionPanelClass(decision) {
    if (decision === 'accepted') return '';
    if (decision === 'accepted_with_remarks') return 'remarks';
    return 'rejected';
  }

  function showAlert(containerId, message) {
    const box = $(containerId);
    if (!box) return;
    box.textContent = message;
    box.classList.remove('hidden');
  }

  function hideAlert(containerId) {
    const box = $(containerId);
    if (!box) return;
    box.textContent = '';
    box.classList.add('hidden');
  }

  function prefersReducedMotion() {
    return Boolean(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
  }

  function scrollIntoViewSafe(node, options) {
    if (!node || typeof node.scrollIntoView !== 'function') return;
    const next = Object.assign({}, options || {});
    if (prefersReducedMotion()) next.behavior = 'auto';
    node.scrollIntoView(next);
  }

  function clearSensitiveForm() {
    const fullName = $('full-name');
    if (fullName) fullName.value = '';
    const role = $('role');
    if (role) role.value = state.summary && state.summary.defaults ? state.summary.defaults.role || '' : '';
    const remarks = $('remarks');
    if (remarks) remarks.value = '';
    const confirm = $('confirm');
    if (confirm) confirm.checked = false;
    setAllChecklist(false);
  }

  function renderSummaryCards(summary) {
    const cards = [
      {
        label: 'Записей в реестре',
        value: formatNumber(summary.entries),
        note: `уникальных норм: ${formatNumber(summary.unique_norms)}`
      },
      {
        label: 'Подтверждено оператором',
        value: formatNumber(summary.confirmed),
        note: summary.unconfirmed ? `не подтверждено: ${formatNumber(summary.unconfirmed)}` : 'confirmed=true у всех записей'
      },
      {
        label: 'Распределение по кодекам',
        value: Object.keys(summary.by_code).length,
        note: Object.entries(summary.by_code).map(([code, count]) => `${code}: ${formatNumber(count)}`).join(' · ')
      },
      {
        label: 'Контрольная сумма SHA-256',
        value: `${summary.sha256.slice(0, 10)}…`,
        note: `${formatNumber(summary.size_bytes)} байт · ${summary.effective_dates.length} дат периодов`
      }
    ];
    const grid = $('summary-cards');
    grid.replaceChildren();
    for (const card of cards) {
      grid.append(el('article', { class: 'stat-card' }, [
        el('span', { class: 'stat-label', text: card.label }),
        el('span', { class: 'stat-value', text: card.value }),
        el('span', { class: 'stat-note', text: card.note })
      ]));
    }
  }

  function renderChecklist(summary) {
    const list = $('checklist-list');
    list.replaceChildren();
    state.checklist = new Set();
    for (const item of summary.checklist) {
      const checkbox = el('input', { type: 'checkbox', id: `check-${item.id}`, 'data-check-id': item.id });
      const row = el('li', null, [
        el('label', null, [
          checkbox,
          el('span', null, [
            el('span', { class: 'checklist-title', text: item.title }),
            el('span', { class: 'checklist-how', text: item.how })
          ])
        ])
      ]);
      checkbox.addEventListener('change', () => {
        if (checkbox.checked) state.checklist.add(item.id);
        else state.checklist.delete(item.id);
        row.classList.toggle('checked', checkbox.checked);
        updateChecklistUi();
      });
      list.append(row);
    }
    updateChecklistUi();
  }

  function setAllChecklist(checked) {
    const boxes = $('checklist-list').querySelectorAll('input[type="checkbox"]');
    for (const box of boxes) {
      box.checked = checked;
      const id = box.getAttribute('data-check-id');
      if (checked) state.checklist.add(id);
      else state.checklist.delete(id);
      if (box.closest('li')) box.closest('li').classList.toggle('checked', checked);
    }
    updateChecklistUi();
  }

  function updateChecklistUi() {
    if (!state.summary) return;
    const total = state.summary.checklist.length;
    const checked = state.checklist.size;
    const counter = $('checklist-count');
    counter.textContent = `${checked} из ${total}`;
    counter.classList.toggle('complete', checked === total);
    counter.classList.toggle('partial', checked > 0 && checked < total);
  }

  function renderDecisions(summary) {
    const container = $('decisions');
    container.replaceChildren();
    const chosen = summary.decisions.some((item) => item.id === state.decision) ? state.decision : summary.decisions[0].id;
    state.decision = chosen;
    for (const item of summary.decisions) {
      const input = el('input', {
        type: 'radio',
        name: 'decision',
        value: item.id,
        id: `decision-${item.id}`,
        checked: item.id === chosen
      });
      const label = el('label', { class: 'decision-option', for: `decision-${item.id}` }, [
        input,
        el('strong', { text: item.label }),
        el('span', { text: DECISION_DESCRIPTIONS[item.id] || '' })
      ]);
      input.addEventListener('change', () => {
        if (input.checked) {
          state.decision = item.id;
          updateDecisionUi();
        }
      });
      container.append(label);
    }
    updateDecisionUi();
  }

  function updateDecisionUi() {
    if (!state.summary) return;
    const options = $('decisions').querySelectorAll('.decision-option');
    for (const option of options) {
      const input = option.querySelector('input[type="radio"]');
      option.classList.toggle('selected', Boolean(input && input.checked));
    }
    const requires = REQUIRES_REMARKS.has(state.decision);
    $('remarks-required').classList.toggle('hidden', !requires);
    $('remarks').required = requires;
    const hint = $('remarks-hint');
    hint.textContent = requires
      ? 'Обязательно: опишите замечания или причину решения.'
      : 'Для принятия можно оставить пустым; для замечаний/условий используйте это поле.';
    hint.classList.toggle('required', requires);
  }

  function renderPilot(pilotNorms) {
    const container = $('pilot-groups');
    container.replaceChildren();
    const groups = new Map();
    for (const norm of pilotNorms) {
      if (!groups.has(norm.code)) groups.set(norm.code, []);
      groups.get(norm.code).push(norm);
    }
    for (const [code, norms] of groups.entries()) {
      const body = el('tbody');
      for (const norm of norms) {
        if (!norm.entries.length) {
          body.append(el('tr', null, [
            el('td', null, [el('span', { class: 'code-pill', text: code }), ` ст. ${norm.article}`]),
            el('td', { colspan: '3', text: 'В реестре нет записей для этой нормы' })
          ]));
          continue;
        }
        for (const row of norm.entries) {
          body.append(el('tr', null, [
            el('td', null, [el('span', { class: 'code-pill', text: code }), ' ', el('strong', { text: `ст. ${norm.article}` })]),
            el('td', { text: row.edition_label || '—' }),
            el('td', { class: 'cell-period', text: formatPeriod(row) }),
            el('td', null, [sourceCell(row)])
          ]));
        }
      }
      const table = el('table', { class: 'data-table', 'aria-label': `Ключевые нормы ${CODE_NAMES[code] || code}` }, [
        el('thead', null, [el('tr', null, [
          el('th', { scope: 'col', text: 'Норма' }),
          el('th', { scope: 'col', text: 'Редакция (edition_label)' }),
          el('th', { scope: 'col', text: 'Период действия' }),
          el('th', { scope: 'col', text: 'Официальный источник' })
        ])]),
        body
      ]);
      container.append(el('section', { class: 'pilot-group' }, [
        el('h3', null, [
          el('span', { class: 'code-pill', text: code }),
          CODE_NAMES[code] || code,
          el('span', { class: 'group-note', text: `· ${norms.length} норм(ы)` })
        ]),
        el('div', { class: 'table-scroll' }, [table])
      ]));
    }
  }

  async function fetchSummary() {
    hideAlert('load-error');
    const response = await fetch('/api/summary', { cache: 'no-store' });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const summary = await response.json();
    state.summary = summary;
    state.latest = summary.latest || null;
    renderSummaryCards(summary);
    renderChecklist(summary);
    renderDecisions(summary);
    renderPilot(summary.pilot_norms || []);

    $('registry-count-badge').textContent = `Всего: ${formatNumber(summary.entries)}`;
    const codeSelect = $('filter-code');
    codeSelect.replaceChildren(el('option', { value: '', text: 'Все кодексы' }));
    for (const code of Object.keys(summary.by_code)) {
      codeSelect.append(el('option', { value: code, text: `${code} (${formatNumber(summary.by_code[code])})` }));
    }
    $('scope').value = summary.defaults.scope || '';
    $('conditions').value = summary.defaults.conditions || '';
    $('role').value = summary.defaults.role || '';
    $('decision-date').value = summary.today || '';
    $('decision-date').max = summary.today || '';
    $('footer-meta').textContent = `Реестр: ${formatNumber(summary.entries)} записей · SHA-256 ${summary.sha256.slice(0, 12)}… · портал v${summary.portal_version}`;

    if (state.latest) {
      renderLatest(state.latest);
      lockFormForExistingAct(state.latest);
    } else {
      $('latest-section').classList.add('hidden');
      $('acceptance-locked').classList.add('hidden');
      $('acceptance-form').classList.remove('hidden');
    }
    await fetchRegistry(true);
  }

  function lockFormForExistingAct(record) {
    const locked = $('acceptance-locked');
    locked.replaceChildren();
    const info = el('div', null, [
      el('h3', { text: 'Решение по реестру уже подписано' }),
      el('p', null, [
        `Акт `, el('span', { class: 'mono', text: record.id }),
        ` · ${record.decision_label} · дата решения ${formatDay(record.decision_date)} · ${record.full_name}.`
      ]),
      el('p', { class: 'form-note', text: 'Чтобы изменить решение, оформите новый акт — прежний акт сохранится в истории.' })
    ]);
    const button = el('button', { type: 'button', class: 'btn btn-primary', text: 'Оформить новый акт' });
    button.addEventListener('click', () => {
      clearSensitiveForm();
      locked.classList.add('hidden');
      $('acceptance-form').classList.remove('hidden');
      scrollIntoViewSafe($('acceptance-form'), { behavior: 'smooth', block: 'start' });
      $('full-name').focus({ preventScroll: true });
    });
    locked.append(info, el('div', { class: 'form-actions' }, [button]));
    locked.classList.remove('hidden');
    $('acceptance-form').classList.add('hidden');
  }

  function renderLatest(record) {
    const section = $('latest-section');
    section.classList.remove('hidden', 'remarks', 'rejected');
    const modifier = decisionPanelClass(record.decision);
    if (modifier) section.classList.add(modifier);
    section.replaceChildren(buildReceipt(record, { onNew: null, compact: true }));
  }

  function buildReceipt(record, options) {
    const opts = options || {};
    const wrapper = el('div', { class: 'receipt-body' });
    const badgeClass = decisionBadgeClass(record.decision);
    const periodText = (record.registry && record.registry.effective_dates) ? record.registry.effective_dates.map(formatDay).join(', ') : '—';

    const head = el('div', { class: 'receipt-head' }, [
      el('div', null, [
        el('h3', { text: opts.compact ? 'Последний подписанный акт' : 'Акт юридической приёмки подписан' }),
        el('div', { class: 'receipt-id', text: `ID: ${record.id} · подписано ${formatStamp(record.signed_at)}` })
      ]),
      el('span', { class: badgeClass, text: record.decision_label })
    ]);

    const grid = el('dl', { class: 'receipt-grid' }, [
      el('div', { class: 'receipt-field' }, [
        el('dt', { text: 'ФИО' }),
        el('dd', { text: record.full_name })
      ]),
      el('div', { class: 'receipt-field' }, [
        el('dt', { text: 'Должность / роль' }),
        el('dd', { text: record.role })
      ]),
      el('div', { class: 'receipt-field' }, [
        el('dt', { text: 'Дата решения' }),
        el('dd', { text: formatDay(record.decision_date) })
      ]),
      el('div', { class: 'receipt-field' }, [
        el('dt', { text: 'Контрольная сумма реестра' }),
        el('dd', { class: 'mono', text: record.registry.sha256 })
      ])
    ]);

    const blocks = [];
    blocks.push(el('div', { class: 'receipt-block' }, [
      el('h3', { text: 'Объём приёмки' }),
      el('p', { text: record.scope })
    ]));
    blocks.push(el('div', { class: 'receipt-block' }, [
      el('h3', { text: 'Ограничения и условия применения' }),
      el('p', { text: record.conditions })
    ]));
    if (record.remarks) {
      blocks.push(el('div', { class: 'receipt-block' }, [
        el('h3', { text: 'Замечания' }),
        el('p', { text: record.remarks })
      ]));
    }

    const checklist = el('ul', { class: 'receipt-checks' });
    for (const item of record.checklist || []) {
      checklist.append(el('li', null, [
        el('span', { class: item.checked ? 'mark-ok' : 'mark-no', text: item.checked ? '✓' : '—' }),
        el('span', { text: item.title })
      ]));
    }
    blocks.push(el('div', { class: 'receipt-block' }, [
      el('h3', { text: 'Чек-лист приёмки' }),
      checklist
    ]));

    const registry = record.registry || {};
    const metaText = [
      `Реестр: ${formatNumber(registry.entries || 0)} записей (подтверждено ${formatNumber(registry.confirmed || 0)}, уникальных норм ${formatNumber(registry.unique_norms || 0)})`,
      `SHA-256: ${registry.sha256 || '—'} · размер ${formatNumber(registry.size_bytes || 0)} байт`,
      `Периоды: ${periodText}`,
      `Файл: ${registry.file || 'backend/data/law_editions/registry.json'}`,
      `Хранение: artifacts/acceptance/${record.id}.json и ${record.id}.md`
    ].join(' · ');

    const signature = el('div', { class: 'signature-line' }, [
      el('strong', { text: record.full_name }),
      ` — ${record.role}`,
      el('p', { class: 'form-note', text: 'Простая электронная подпись в локальном портале (ввод ФИО и явное подтверждение). Не является КЭП и не заменяет юридическое заключение по делу.' })
    ]);

    const actions = el('div', { class: 'receipt-actions' });
    const printButton = el('button', { type: 'button', class: 'btn btn-primary', text: 'Печать акта' });
    printButton.addEventListener('click', () => printRecord(record));
    const mdLink = el('a', {
      class: 'btn',
      href: `/api/acceptance/${encodeURIComponent(record.id)}/md`,
      download: `acceptance-${record.id}.md`,
      text: 'Скачать Markdown'
    });
    const jsonLink = el('a', {
      class: 'btn btn-ghost',
      href: `/api/acceptance/${encodeURIComponent(record.id)}`,
      target: '_blank',
      rel: 'noopener',
      text: 'Открыть JSON'
    });
    actions.append(printButton, mdLink, jsonLink);
    if (typeof opts.onNew === 'function') {
      const newButton = el('button', { type: 'button', class: 'btn', text: 'Оформить новый акт' });
      newButton.addEventListener('click', opts.onNew);
      actions.append(newButton);
    }

    wrapper.append(head, grid, ...blocks, signature, el('div', { class: 'receipt-meta', text: metaText }), actions);
    return wrapper;
  }

  function printRecord(record) {
    const root = $('print-root');
    root.replaceChildren();
    root.append(el('h1', { text: 'Акт юридической приёмки официального реестра редакций норм' }));

    const fields = [
      ['ID акта', record.id],
      ['Дата подписания (UTC)', record.signed_at],
      ['Дата решения', formatDay(record.decision_date)],
      ['Решение', record.decision_label],
      ['ФИО', record.full_name],
      ['Должность / роль', record.role]
    ];
    const fieldTable = el('table', null, [el('tbody')]);
    const tbody = fieldTable.querySelector('tbody');
    for (const [label, value] of fields) {
      tbody.append(el('tr', null, [
        el('th', { scope: 'row', text: label }),
        el('td', { text: value })
      ]));
    }
    root.append(fieldTable);
    root.append(el('h2', { text: 'Объём приёмки' }), el('p', { text: record.scope }));
    root.append(el('h2', { text: 'Ограничения и условия применения' }), el('p', { text: record.conditions }));
    if (record.remarks) root.append(el('h2', { text: 'Замечания' }), el('p', { text: record.remarks }));

    const checkTable = el('table', null, [
      el('thead', null, [el('tr', null, [
        el('th', { text: '№' }),
        el('th', { text: 'Проверка' }),
        el('th', { text: 'Отметка' })
      ])]),
      el('tbody')
    ]);
    const checkBody = checkTable.querySelector('tbody');
    (record.checklist || []).forEach((item, index) => {
      checkBody.append(el('tr', null, [
        el('td', { text: String(index + 1) }),
        el('td', { text: item.title }),
        el('td', { text: item.checked ? 'да' : 'нет' })
      ]));
    });
    root.append(el('h2', { text: 'Чек-лист приёмки' }), checkTable);

    const registry = record.registry || {};
    const registryTable = el('table', null, [el('tbody')]);
    const regBody = registryTable.querySelector('tbody');
    const regFields = [
      ['Файл', registry.file],
      ['SHA-256', registry.sha256],
      ['Размер', `${registry.size_bytes} байт`],
      ['Записей', `${registry.entries} (подтверждено ${registry.confirmed}, уникальных норм ${registry.unique_norms})`],
      ['Коды', JSON.stringify(registry.by_code || {})],
      ['Даты начала периодов', (registry.effective_dates || []).join(', ')]
    ];
    for (const [label, value] of regFields) {
      regBody.append(el('tr', null, [
        el('th', { scope: 'row', text: label }),
        el('td', { text: String(value) })
      ]));
    }
    root.append(el('h2', { text: 'Контрольные данные реестра' }), registryTable);
    root.append(el('h2', { text: 'Подпись' }));
    root.append(el('p', null, [el('strong', { text: record.full_name }), ` — ${record.role}`]));
    root.append(el('p', { text: `Дата решения: ${formatDay(record.decision_date)}` }));
    root.append(el('p', {
      text: 'Подпись: простая электронная подпись в локальном портале (ввод ФИО и явное подтверждение). Не является квалифицированной электронной подписью (КЭП).'
    }));
    root.append(el('p', {
      class: 'print-muted',
      text: 'Акт подтверждает решение уполномоченного лица по приёмке реестра и не является юридическим заключением по конкретному делу.'
    }));
    window.print();
  }

  async function fetchRegistry(resetPage) {
    if (!state.summary) return;
    if (state.registry.loading) return;
    if (resetPage) state.registry.page = 1;
    state.registry.code = $('filter-code').value;
    state.registry.article = $('filter-article').value.trim();
    state.registry.loading = true;
    const meta = $('registry-meta');
    meta.textContent = 'Загрузка записей реестра…';
    try {
      const params = new URLSearchParams({
        code: state.registry.code,
        article: state.registry.article,
        page: String(state.registry.page),
        page_size: String(state.registry.pageSize)
      });
      const response = await fetch(`/api/registry?${params.toString()}`, { cache: 'no-store' });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
      state.registry.page = data.page;
      state.registry.totalPages = data.total_pages;
      renderRegistry(data);
    } catch (error) {
      meta.textContent = `Не удалось загрузить реестр: ${error.message || error}`;
    } finally {
      state.registry.loading = false;
    }
  }

  function renderRegistry(data) {
    const body = $('registry-body');
    body.replaceChildren();
    const total = data.total || 0;
    const start = total ? (data.page - 1) * data.page_size + 1 : 0;
    const end = Math.min(total, data.page * data.page_size);
    $('registry-meta').textContent = total
      ? `Показано ${formatNumber(start)}–${formatNumber(end)} из ${formatNumber(total)} записей · страница ${data.page} из ${data.total_pages}`
      : 'Записи по заданному фильтру не найдены.';
    $('registry-count-badge').textContent = `Найдено: ${formatNumber(total)}`;
    $('page-info').textContent = `Страница ${data.page} из ${data.total_pages}`;
    $('page-prev').disabled = data.page <= 1;
    $('page-next').disabled = data.page >= data.total_pages;
    if (!data.items || !data.items.length) {
      body.append(el('tr', null, [el('td', { colspan: '6', text: 'Записи не найдены. Измените кодекс или номер статьи.' })]));
      return;
    }
    for (const row of data.items) {
      body.append(el('tr', null, [
        el('td', null, [el('span', { class: 'code-pill', text: row.code })]),
        el('td', { class: 'mono', text: row.article }),
        el('td', { text: row.edition_label || '—' }),
        el('td', { class: 'cell-period', text: formatPeriod(row) }),
        el('td', { text: row.confirmed ? 'да' : 'нет' }),
        el('td', null, [sourceCell(row)])
      ]));
    }
  }

  async function submitAcceptance(event) {
    event.preventDefault();
    hideAlert('form-error');
    if (!state.summary) return;
    const checklist = {};
    for (const item of state.summary.checklist) {
      checklist[item.id] = state.checklist.has(item.id);
    }
    const payload = {
      decision: state.decision,
      registry_sha256: state.summary.sha256,
      full_name: $('full-name').value.trim(),
      role: $('role').value.trim(),
      decision_date: $('decision-date').value,
      scope: $('scope').value.trim(),
      conditions: $('conditions').value.trim(),
      remarks: $('remarks').value.trim(),
      checklist,
      confirm: $('confirm').checked,
      signature_kind: 'simple_local_typed'
    };
    const button = $('submit-button');
    const previousLabel = button.textContent;
    button.disabled = true;
    button.textContent = 'Подписываю…';
    try {
      const response = await fetch('/api/acceptance', {
        method: 'POST',
        cache: 'no-store',
        headers: {
          'Content-Type': 'application/json',
          'Accept': 'application/json',
          'X-Acceptance-Token': TOKEN
        },
        body: JSON.stringify(payload)
      });
      let data = {};
      try {
        data = await response.json();
      } catch (_error) {
        data = {};
      }
      if (!response.ok) {
        throw new Error(data.error || `Не удалось подписать акт (HTTP ${response.status}).`);
      }
      const record = data.record;
      state.latest = record;
      state.activeAct = record;
      clearSensitiveForm();
      const receipt = $('receipt');
      receipt.replaceChildren(buildReceipt(record, { onNew: resetForNewAct }));
      receipt.classList.remove('hidden', 'remarks', 'rejected');
      const modifier = decisionPanelClass(record.decision);
      if (modifier) receipt.classList.add(modifier);
      $('acceptance-form').classList.add('hidden');
      $('acceptance-locked').classList.add('hidden');
      $('latest-section').classList.add('hidden');
      scrollIntoViewSafe(receipt, { behavior: 'smooth', block: 'start' });
      receipt.focus({ preventScroll: true });
    } catch (error) {
      showAlert('form-error', error.message || String(error));
      scrollIntoViewSafe($('form-error'), { behavior: 'smooth', block: 'nearest' });
    } finally {
      button.disabled = false;
      button.textContent = previousLabel;
    }
  }

  function resetForNewAct() {
    $('receipt').classList.add('hidden');
    $('receipt').replaceChildren();
    clearSensitiveForm();
    $('acceptance-locked').classList.add('hidden');
    $('acceptance-form').classList.remove('hidden');
    hideAlert('form-error');
    scrollIntoViewSafe($('acceptance-form'), { behavior: 'smooth', block: 'start' });
    $('full-name').focus({ preventScroll: true });
  }

  function bindEvents() {
    $('check-all').addEventListener('click', () => setAllChecklist(true));
    $('uncheck-all').addEventListener('click', () => setAllChecklist(false));
    $('acceptance-form').addEventListener('submit', submitAcceptance);
    $('registry-filters').addEventListener('submit', (event) => {
      event.preventDefault();
      fetchRegistry(true);
    });
    $('filter-code').addEventListener('change', () => {
      state.registry.page = 1;
      fetchRegistry(true);
    });
    $('filter-reset').addEventListener('click', () => {
      $('filter-code').value = '';
      $('filter-article').value = '';
      fetchRegistry(true);
    });
    $('page-prev').addEventListener('click', () => {
      if (state.registry.page > 1) {
        state.registry.page -= 1;
        fetchRegistry(false);
      }
    });
    $('page-next').addEventListener('click', () => {
      if (state.registry.page < state.registry.totalPages) {
        state.registry.page += 1;
        fetchRegistry(false);
      }
    });
    window.addEventListener('afterprint', () => {
      if ($('print-root')) $('print-root').replaceChildren();
    });
  }

  document.addEventListener('DOMContentLoaded', async () => {
    bindEvents();
    try {
      await fetchSummary();
    } catch (error) {
      showAlert('load-error', `Не удалось загрузить данные портала: ${error.message || error}. Обновите страницу.`);
    }
  });
})();
