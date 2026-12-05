/* Навигация задач отчёта. Черновик существует только до «Применить»;
   расчёты, конфигурация, история и проверка веса остаются в прежних API. */
let reportDraft = null;
let reportSaving = false;
let reportPreviewRequest = 0;
const reportDetails = new Set();
let reportNavigationExpanded = true;
try {
  reportNavigationExpanded = localStorage.getItem("sav-analytics:project-settings-open") !== "false";
} catch { /* Меню работает и без localStorage. */ }

function syncReportNavigation() {
  const tabs = document.querySelector("#report-tabs");
  const toggle = document.querySelector("#report-nav-toggle");
  tabs.hidden = !reportNavigationExpanded;
  toggle.setAttribute("aria-expanded", String(reportNavigationExpanded));
  toggle.setAttribute("aria-label", `${reportNavigationExpanded ? "Свернуть" : "Развернуть"} подразделы настроек проекта`);
  const current = document.querySelector("#report-nav-current");
  current.hidden = reportNavigationExpanded || currentView !== "reports";
  current.textContent = tabs.querySelector(`[data-report-tab="${reportTab}"]`)?.textContent || "";
}

document.querySelector("#report-nav-toggle").addEventListener("click", () => {
  reportNavigationExpanded = !reportNavigationExpanded;
  try { localStorage.setItem("sav-analytics:project-settings-open", String(reportNavigationExpanded)); }
  catch { /* Без хранилища состояние живёт в этой вкладке. */ }
  syncReportNavigation();
});

function reportIdentity() {
  return `${currentProject?.id}:${currentProject?.configuration?.active_report_id}`;
}

function reportDraftIsDirty() {
  return Boolean(reportDraft && reportDraft.identity === reportIdentity());
}

function reportEditingSettings() {
  return { ...configuredReportSettings(), ...(reportDraftIsDirty() ? reportDraft.settings : {}) };
}

function confirmReportDraftDiscard() {
  if (reportSaving) {
    showToast("Дождитесь сохранения настроек");
    return false;
  }
  if (!reportDraftIsDirty()) return true;
  if (!confirm("Изменения отчёта ещё не применены. Перейти без сохранения?")) return false;
  reportDraft = null;
  return true;
}

function ensureReportDraft() {
  if (!reportDraftIsDirty()) reportDraft = {
    identity: reportIdentity(), revision: currentProject.configuration.revision, settings: {},
  };
  return reportDraft;
}

function stageReportSettings(partial) {
  Object.assign(ensureReportDraft().settings, partial);
  if (!reportDraft.selection && Object.entries(reportDraft.settings).every(
    ([key, value]) => JSON.stringify(value) === JSON.stringify(configuredReportSettings()[key])
  )) reportDraft = null;
  renderReportBlocks();
}

function reportApplyBar() {
  return `<div class="report-apply" role="group" aria-label="Сохранение настроек">
    <span role="status">${reportDraftIsDirty() ? "Есть неприменённые изменения" : "Настройки сохранены"}</span>
    <span class="foot-grow"></span><button class="secondary" type="button" data-report-reset ${reportDraftIsDirty() ? "" : "disabled"}>Отменить изменения</button>
    <button type="button" data-report-apply ${reportDraftIsDirty() && !reportSaving ? "" : "disabled"}>Применить</button>
    <p id="report-apply-error" class="error" role="alert" hidden></p></div>`;
}

function reportEntitySelection(kind) {
  if (reportDraftIsDirty() && reportDraft.selection?.kind === kind) return reportDraft.selection.value;
  if (kind === "banner") return selectedReportBannerId() || "";
  if (kind === "filter") return selectedReportFilterId() || "";
  const settings = configuredReportSettings();
  return settings.calculated_weight_id ? `calculated:${settings.calculated_weight_id}`
    : settings.weight_variable ? `ready:${settings.weight_variable}` : "";
}

function reportEntitiesTab(tab) {
  const kind = { banners: "banner", filters: "filter", weights: "weight" }[tab];
  const copy = {
    banner: ["Шапки таблиц", "Шапка задаёт колонки отчёта. Создайте варианты и выберите нужный для этой книги.", "Создать шапку"],
    filter: ["Фильтры выборки", "Фильтр ограничивает весь отчёт. Собственные базы вопросов настраиваются в «Данных».", "Создать фильтр"],
    weight: ["Взвешивание", "Рассчитайте вес один раз для проекта или новой волны. Выбор веса для этой книги примените отдельно.", "Рассчитать новый вес"],
  }[kind];
  const selected = reportEntitySelection(kind);
  const rows = pickerRows(kind);
  return `<div class="task-intro"><h2>${copy[0]}</h2><p>${copy[1]}</p></div>
    <div class="task-actions" data-block="${kind}"><button type="button" data-new="${kind}">+ ${copy[2]}</button>
      ${kind === "weight" ? '<button type="button" class="secondary" data-open-sheet="report-settings">Готовый вес и веса волн</button>' : ""}</div>
    <fieldset class="task-entities"><legend>Использовать в отчёте «${escapeHtml(activeReportBook()?.name || "Отчёт") }»</legend>
      ${rows.map(row => `<div class="task-entity ${selected === row.value ? "selected" : ""}">
        <label><input type="radio" name="report-entity" data-report-selection="${kind}" value="${escapeAttribute(row.value)}" ${selected === row.value ? "checked" : ""}/>
        <span><strong>${escapeHtml(row.title)}</strong><small>${escapeHtml(row.note)}</small></span></label>
        ${row.edit ? `<button type="button" class="text-button" data-edit="${row.edit.kind}" data-id="${escapeAttribute(row.edit.id)}">Изменить</button>` : ""}
      </div>`).join("")}</fieldset>${reportApplyBar()}`;
}

async function applyReportDraft() {
  if (!reportDraftIsDirty() || reportSaving) return;
  const invalid = [...document.querySelectorAll("#entity-list input")].find(input => !input.reportValidity());
  if (invalid) return;
  const draft = reportDraft;
  const errorBox = document.querySelector("#report-apply-error");
  errorBox.hidden = true;
  if (draft.revision !== currentProject.configuration.revision) {
    errorBox.textContent = "Проект изменился. Отмените черновик и повторите выбор по актуальным настройкам.";
    errorBox.hidden = false;
    return;
  }
  reportSaving = true;
  const apply = document.querySelector("[data-report-apply]");
  setBusy(apply, true, "Применяем…");
  try {
    if (draft.selection && draft.selection.kind !== "weight") {
      const { kind, value } = draft.selection;
      ProjectState.accept(await api(`/api/projects/${currentProject.id}/report-${kind}`, {
        method: "PUT", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ [`${kind}_id`]: value || null }),
      }));
    } else {
      const patch = { ...draft.settings };
      if (draft.selection) {
        const value = draft.selection.value;
        Object.assign(patch, {
          weight_variable: value.startsWith("ready:") ? value.slice(6) : null,
          calculated_weight_id: value.startsWith("calculated:") ? value.slice(11) : null,
          wave_weights: value === `ready:${configuredReportSettings().weight_variable}`
            ? configuredReportSettings().wave_weights || [] : [],
        });
      }
      await patchReportSettings(patch);
    }
    reportDraft = null;
    renderProject();
    showToast("Настройки применены");
  } catch (error) {
    const box = document.querySelector("#report-apply-error");
    if (box) { box.textContent = error.message; box.hidden = false; }
  } finally {
    reportSaving = false;
    setBusy(apply, false, "Применить");
  }
}

function restoreReportDetails() {
  document.querySelectorAll("#entity-list details").forEach((details, index) => {
    const key = `${reportTab}:${index}`;
    details.open = reportDetails.has(key);
    details.addEventListener("toggle", () => {
      if (details.open) reportDetails.add(key);
      else reportDetails.delete(key);
    });
  });
}

document.querySelector("#entity-list").addEventListener("change", event => {
  if (event.target.matches("#report-preview-question, #report-preview-sheet")) {
    invalidateReportPreview();
    return;
  }
  const selection = event.target.closest("[data-report-selection]");
  if (!selection) return;
  const kind = selection.dataset.reportSelection;
  const previous = reportEntitySelection(kind);
  if (previous !== selection.value) {
    ensureReportDraft().selection = { kind, value: selection.value };
    renderReportBlocks();
  }
});

document.querySelector("#entity-list").addEventListener("click", event => {
  const go = event.target.closest("[data-report-go]");
  if (go) setReportTab(go.dataset.reportGo);
  if (event.target.closest("[data-report-apply]")) void applyReportDraft();
  if (event.target.closest("[data-report-reset]")) { reportDraft = null; renderReportBlocks(); }
  if (event.target.closest("[data-report-preview]")) void loadReportPreview();
});

function reportPreviewTab() {
  const questions = configuredQuestions().filter(question => question.included_in_report && TABLE_ROW_TYPES.includes(question.question_type));
  return `<div class="task-intro"><h2>Предпросмотр отчёта</h2><p>Одна таблица по сохранённым настройкам книги, с её шапкой, фильтром и весом. Расчёт запускается кнопкой.</p></div>
    <div class="report-preview-tools"><label>Вопрос<select id="report-preview-question" data-no-search="1">${questions.map(question => `<option value="${escapeAttribute(question.code)}">${escapeHtml(question.code)} · ${escapeHtml(question.label)}</option>`).join("")}</select></label>
    <label>База<select id="report-preview-sheet" data-no-search="1"><option value="main">Все респонденты</option><option value="filter">Ответившие на вопрос</option></select></label>
    <button type="button" data-report-preview ${questions.length ? "" : "disabled"}>Показать таблицу</button></div>
    <div id="report-preview-result" aria-live="polite"><p class="task-empty">${questions.length ? "Выберите вопрос и нажмите «Показать таблицу»." : "В отчёте пока нет вопросов для предпросмотра. Выберите их в «Данных»."}</p></div>`;
}

function invalidateReportPreview() {
  reportPreviewRequest += 1;
  const box = document.querySelector("#report-preview-result");
  const button = document.querySelector("[data-report-preview]");
  box.removeAttribute("aria-busy");
  box.innerHTML = '<p class="task-empty">Параметры изменились. Обновите предпросмотр.</p>';
  setBusy(button, false, "Обновить предпросмотр");
}

async function loadReportPreview() {
  const token = ++reportPreviewRequest;
  const identity = `${reportIdentity()}:${currentProject.configuration.revision}`;
  const box = document.querySelector("#report-preview-result");
  const button = document.querySelector("[data-report-preview]");
  const question = document.querySelector("#report-preview-question").value;
  const sheet = document.querySelector("#report-preview-sheet").value;
  if (!question) return;
  const isCurrent = () => token === reportPreviewRequest && box.isConnected
    && identity === `${reportIdentity()}:${currentProject?.configuration.revision}`;
  box.setAttribute("aria-busy", "true");
  box.innerHTML = '<p class="task-empty">Считаем таблицу…</p>';
  setBusy(button, true, "Считаем…");
  try {
    const table = await api(`/api/projects/${currentProject.id}/tables/preview`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ questions: [question], banner_id: selectedReportBannerId() || null,
        filter_id: selectedReportFilterId() || null, sheet }),
    });
    if (isCurrent()) box.innerHTML = reportPreviewTable(table);
  } catch (error) {
    if (isCurrent()) box.innerHTML = `<p class="error">${escapeHtml(error.message)}</p>`;
  } finally {
    // Старый ответ не должен разблокировать кнопку или менять новый результат.
    if (token === reportPreviewRequest && box.isConnected) {
      box.removeAttribute("aria-busy");
      if (!isCurrent()) invalidateReportPreview();
      else setBusy(button, false, "Показать таблицу");
    }
  }
}

function reportPreviewTable(table) {
  const number = (value, decimals = 0) => value == null ? "—" : Number(value).toLocaleString("ru-RU", {
    minimumFractionDigits: decimals, maximumFractionDigits: decimals,
  });
  const cell = value => `<td class="${value.small ? "bld-lowbase" : ""} ${value.direction === "higher" ? "bld-up" : value.direction === "lower" ? "bld-down" : ""}">${number(value.value, value.decimals || 0)}${value.wave === "higher" ? " ▴" : value.wave === "lower" ? " ▾" : ""}<sup>${escapeHtml((value.higher_than || []).join(""))}${escapeHtml((value.higher_than_secondary || []).join(""))}</sup></td>`;
  const groups = table.columns.map(() => "");
  table.blocks.forEach(block => { for (let index = block.first; index <= block.last; index++) groups[index] = block.label; });
  let groupHead = "";
  for (let index = 0; index < groups.length;) {
    let span = 1;
    while (groups[index] && groups[index + span] === groups[index]) span++;
    groupHead += `<th colspan="${span}">${escapeHtml(groups[index])}</th>`;
    index += span;
  }
  return `<div class="report-preview-scroll"><table class="report-preview-table"><thead><tr><th></th>${groupHead}</tr><tr><th>Показатель</th>${table.columns.map(column => `<th>${escapeHtml(column.label)} <small>${escapeHtml(column.letter)}</small></th>`).join("")}</tr><tr><th>База, N</th>${table.columns.map(column => `<th>${number(column.base)}</th>`).join("")}</tr>
    ${table.columns.some(column => column.weighted_base != null) ? `<tr><th>База, взвешенная</th>${table.columns.map(column => `<th>${number(column.weighted_base)}</th>`).join("")}</tr>` : ""}</thead>
    <tbody>${table.questions.map(question => `<tr class="preview-question"><th colspan="${table.columns.length + 1}">${escapeHtml(question.code)} · ${escapeHtml(question.label)}</th></tr>${question.rows.map(row => row.kind === "subquestion" ? `<tr><th colspan="${table.columns.length + 1}">${escapeHtml(row.label)}</th></tr>` : `<tr><th>${escapeHtml(row.label)}</th>${row.cells.map(cell).join("")}</tr>`).join("")}`).join("")}</tbody></table></div><p class="task-note">Малые базы приглушены. Буквы — различия между колонками, стрелки — изменения между волнами.</p>`;
}
