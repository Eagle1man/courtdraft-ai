/* Локальное обезличивание: предпросмотр → подтверждение → копия. */
(function () {
  "use strict";

  const CATEGORIES = [
    ["person", "ФИО"],
    ["phone", "Телефоны"],
    ["email", "Электронная почта"],
    ["address", "Адреса"],
    ["birth_date", "Даты рождения"],
    ["passport", "Паспортные данные"],
    ["snils", "СНИЛС"],
    ["inn", "ИНН"],
    ["bank_account", "Банковские счета"],
    ["card", "Номера карт"],
    ["case_number", "Номера дел"],
    ["rpo", "Почтовые идентификаторы"],
  ];

  let preview = null;
  let appliedUrl = null;

  function selectedTarget() {
    const value = $("masking-target").value;
    if (!value) return null;
    const [type, id] = value.split(":");
    return type && id ? { type: type === "doc" ? "document" : type, id } : null;
  }

  function policy() {
    return {
      categories: Array.from(
        document.querySelectorAll("#masking-categories input:checked"),
        (input) => input.value
      ),
      require_confirmation: true,
      mask_known_names: true,
    };
  }

  function resetResult() {
    preview = null;
    appliedUrl = null;
    $("masking-result").hidden = true;
    $("masking-confirm").checked = false;
    $("btn-masking-apply").disabled = true;
    $("btn-masking-download").hidden = true;
  }

  function refreshMaskingTargets() {
    const panel = $("masking-panel");
    const select = $("masking-target");
    if (!panel || !select) return;
    if (!state.currentCase) {
      panel.hidden = true;
      select.innerHTML = "";
      resetResult();
      return;
    }

    const options = [];
    (state.documents || []).forEach((doc) => {
      options.push(
        `<option value="doc:${escapeHtml(doc.id)}">Документ: ${escapeHtml(doc.filename)}</option>`
      );
    });
    if (state.draft && state.draft.id) {
      options.push(
        `<option value="draft:${escapeHtml(state.draft.id)}">Проект: ${escapeHtml(
          state.draft.document_kind === "claim" ? "Исковое заявление" : "Решение суда"
        )}</option>`
      );
    }
    select.innerHTML = options.join("");
    panel.hidden = options.length === 0;
    $("btn-masking-preview").disabled = options.length === 0;
    resetResult();
  }

  function renderFindings(findings) {
    if (!findings.length) {
      $("masking-findings").innerHTML =
        '<p class="muted small">Распознаваемые персональные данные не найдены. Всё равно проверьте документ перед передачей.</p>';
      return;
    }
    const rows = findings.map((finding) => {
      const location = finding.location || {};
      const where = location.page
        ? `стр. ${location.page}`
        : location.part
          ? `${location.part}, абзац ${location.paragraph ?? "—"}`
          : "текст";
      return `<tr><td>${escapeHtml(finding.category)}</td><td>${escapeHtml(
        finding.token
      )}</td><td>${escapeHtml(where)}</td><td>${Math.round(
        finding.confidence * 100
      )}%</td></tr>`;
    });
    $("masking-findings").innerHTML =
      '<table class="masking-findings"><thead><tr><th>Категория</th><th>Метка</th><th>Место</th><th>Уверенность</th></tr></thead><tbody>' +
      rows.join("") +
      "</tbody></table>";
  }

  async function runPreview() {
    const target = selectedTarget();
    if (!target || !state.currentCase) return;
    const button = $("btn-masking-preview");
    button.disabled = true;
    button.textContent = "Проверяем локально…";
    resetResult();
    try {
      const result = await api(
        withStudentCode(`/api/cases/${state.currentCase}/masking/preview`),
        {
          method: "POST",
          body: JSON.stringify({
            target_type: target.type,
            target_id: target.id,
            policy: policy(),
          }),
        }
      );
      preview = { target, result, token: result.preview_token || "" };
      $("masking-summary").textContent = result.safe
        ? `Найдено значений: ${result.findings.length}. Сырые данные в отчёт не попадают.`
        : "Проверка не пройдена: обезличивание запрещено.";
      renderFindings(result.findings || []);
      $("masked-preview").textContent = result.masked_text || "";
      $("masking-result").hidden = false;
      $("btn-masking-apply").disabled = !result.safe;
    } catch (error) {
      showAlert(error.message || "Не удалось выполнить предпросмотр маскирования.");
    } finally {
      button.disabled = false;
      button.textContent = "Проверить и показать маску";
    }
  }

  async function applyMasking() {
    if (!preview || !state.currentCase || !$("masking-confirm").checked) return;
    const button = $("btn-masking-apply");
    button.disabled = true;
    button.textContent = "Применяем…";
    try {
      const result = await api(
        withStudentCode(`/api/cases/${state.currentCase}/masking/apply`),
        {
          method: "POST",
          body: JSON.stringify({
            target_type: preview.target.type,
            target_id: preview.target.id,
            policy: policy(),
            approved_finding_ids: (preview.result.findings || []).map((item) => item.id),
            preview_token: preview.token,
            confirmed: true,
          }),
        }
      );
      appliedUrl = result.download_url;
      $("btn-masking-download").hidden = !appliedUrl;
      $("masking-summary").textContent =
        "Маскированная копия сохранена отдельно. Оригинал не удалён.";
      showAlert("Маскирование применено. Скачайте проверенную копию.", true);
      if (preview.target.type === "document" && typeof loadDocuments === "function") {
        const url = appliedUrl;
        await loadDocuments();
        // loadDocuments обновляет список и сбрасывает предпросмотр; ссылка на
        // сохранённую копию должна пережить это обновление.
        appliedUrl = url;
        $("masking-result").hidden = false;
        $("btn-masking-download").hidden = !appliedUrl;
      }
    } catch (error) {
      showAlert(error.message || "Не удалось применить маскирование.");
    } finally {
      button.disabled = false;
      button.textContent = "Применить маскирование";
    }
  }

  async function downloadMasked() {
    if (!appliedUrl) return;
    try {
      const response = await fetch(API + withStudentCode(appliedUrl));
      if (!response.ok) throw new Error("Сервер не отдал маскированную копию.");
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = "masked-document";
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
    } catch (error) {
      showAlert(error.message || "Не удалось скачать копию.");
    }
  }

  function init() {
    const categories = $("masking-categories");
    if (categories) {
      categories.innerHTML = CATEGORIES.map(
        ([value, label]) =>
          `<label class="small"><input type="checkbox" value="${value}" checked> ${label}</label>`
      ).join("");
    }
    $("masking-target").addEventListener("change", resetResult);
    $("btn-masking-preview").addEventListener("click", runPreview);
    $("btn-masking-apply").addEventListener("click", applyMasking);
    $("btn-masking-download").addEventListener("click", downloadMasked);
    $("masking-confirm").addEventListener("change", () => {
      $("btn-masking-apply").disabled = !$("masking-confirm").checked || !preview;
    });
    refreshMaskingTargets();
  }

  window.refreshMaskingTargets = refreshMaskingTargets;
  init();
})();
