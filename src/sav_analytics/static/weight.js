/* Редактор рассчитанного веса: измерения, цели и предпросмотр. Классический скрипт после app.js (см. решение 016): пользуется
   его состоянием, а app.js вызывает эти функции только после запуска. */

function openWeight(weightId = null) {
  if (!confirmDiscard(openInspectorPanel())) return;
  currentWeightId = weightId;
  currentQuestionCode = null;
  currentRecodingId = null;
  currentBannerId = null;
  currentFilterId = null;
  showInspector(weightEditor);
  const weight = weightId ? configuredWeights().find(item => item.id === weightId) : null;
  setHeadingText(document.querySelector("#weight-editor-title"), weight ? weight.name : "Новый вес");
  document.querySelector("#weight-name").value = weight?.name || "Вес по целевым распределениям";
  const trimming = weight ? weight.lower_bound != null || weight.upper_bound != null : true;
  document.querySelector("#weight-trimming").checked = trimming;
  document.querySelector("#weight-lower").value = weight?.lower_bound ?? 0.3;
  document.querySelector("#weight-upper").value = weight?.upper_bound ?? 3;
  renderWeightTrimming();
  document.querySelector("#weight-method").value = weight?.method || "raking";
  document.querySelector("#weight-population").value = weight?.population_size ?? "";
  renderWeightBaseOptions(weight?.base_weight || "");
  document.querySelector("#weight-options").open = false;
  renderWeightOptionsSummary();
  savedWeightCells = weight?.cells || [];
  document.querySelector("#weight-cell-list").innerHTML = "";
  const list = document.querySelector("#weight-dimension-list");
  list.innerHTML = "";
  if (weight) weight.dimensions.forEach(dimension => addWeightDimension(dimension));
  else addWeightDimension();
  renderWeightMethod();
  openWeightWaveScope(weight);
  document.querySelector("#delete-weight").hidden = !weight;
  document.querySelector("#save-weight-variant").hidden = !weight;
  const downloadWeight = document.querySelector("#download-weight");
  downloadWeight.hidden = !weight;
  downloadWeight.href = weight
    ? `/api/projects/${currentProject.id}/weights/${weight.id}/export.xlsx`
    : "#";
  document.querySelector("#weight-error").hidden = true;
  document.querySelector("#weight-preview-section").hidden = !weight;
  document.querySelector("#weight-preview").innerHTML = weight
    ? '<p class="muted">Считаем…</p>'
    : "";
  renderTable();
  if (weight) loadWeightPreview();
}

function closeWeight() {
  weightEditor.hidden = true;
  currentWeightId = null;
  renderTable();
}

/* Взвешивание по ячейкам: цель задаётся сочетанию категорий, а не каждой
   категории. Переменные те же, что у raking, но их цели не нужны — вместо них
   сетка сочетаний. Введённые значения переживают перестройку сетки: ключ
   ячейки — подписи её категорий. */
let savedWeightCells = [];

// Строка метода для сводки отчёта и выбора веса.
function calculatedWeightSummary(weight) {
  const count = weight.dimensions.length;
  const distributions = plural(count, "распределение", "распределения", "распределений");
  let summary = weight.method === "cells"
    ? `по ячейкам · ${plural(weight.cells.length, "ячейка", "ячейки", "ячеек")} из ${plural(count, "переменной", "переменных", "переменных")}`
    : `${weight.method === "greg" ? "GREG" : "raking / IPF"} · ${distributions}`;
  if (weight.population_size) summary += ` · проекция на ${Number(weight.population_size).toLocaleString("ru-RU")}`;
  const own = weight.wave_targets?.length
    ? ` · свои цели у ${plural(weight.wave_targets.length, "волны", "волн", "волн")}`
    : "";
  return `${weight.base_weight ? `${summary} · от ${weight.base_weight}` : summary}${own}`;
}

/* Стартовый вес — только переменная с ролью «Вес»: её же выбирают готовым
   весом отчёта. Сохранённый, но разобъявленный вес остаётся в списке с
   пометкой, чтобы сервер объяснил ошибку, а не редактор молча сбросил выбор. */
function renderWeightBaseOptions(selected) {
  const select = document.querySelector("#weight-base");
  const names = declaredWeightVariables().map(variable => variable.name);
  const options = names.map(name => {
    const label = currentProject.inspection.variables.find(variable => variable.name === name)?.label || "";
    return `<option value="${escapeAttribute(name)}">${escapeHtml(name)}${label ? ` — ${escapeHtml(label)}` : ""}</option>`;
  });
  if (selected && !names.includes(selected)) {
    options.push(`<option value="${escapeAttribute(selected)}">${escapeHtml(selected)} — роль «Вес» снята</option>`);
  }
  select.innerHTML = '<option value="">Нет — от равных весов</option>' + options.join("");
  select.value = selected;
  select.disabled = !options.length;
  document.querySelector("#weight-base-note").textContent = options.length
    ? "Поправка подгоняется к целям поверх готового веса отбора. Итог = стартовый вес × поправка."
    : "В массиве нет переменной с ролью «Вес». Объявите её в «Данных», если вес отбора есть.";
}

function weightMethod() {
  return document.querySelector("#weight-method").value;
}

const WEIGHT_METHODS = {
  raking: {
    kicker: "Raking / IPF",
    note: "Последовательно подгоняет распределение каждой переменной к заданным долям.",
    trimming: "Обрезать экстремумы поправки и подогнать цели заново",
  },
  greg: {
    kicker: "GREG · линейная калибровка",
    note: "Поправка линейна по категориям и попадает в цели точно, как survey::calibrate. Без границ может стать отрицательной.",
    trimming: "Ограничить поправку; если цели при границах недостижимы, расчёт остановится",
  },
  cells: {
    kicker: "Взвешивание по ячейкам",
    note: "Точный вес ячейки — цель, делённая на её долю в выборке. До трёх переменных.",
    trimming: "Поправка ячейки вне границ — ошибка, а не обрезка: ячейку придётся объединить",
  },
};

function renderWeightMethod() {
  const cells = weightMethod() === "cells";
  const method = WEIGHT_METHODS[weightMethod()] || WEIGHT_METHODS.raking;
  document.querySelector("#weight-editor-kicker").textContent = method.kicker;
  document.querySelector("#weight-method-note").textContent = method.note;
  document.querySelector("#weight-trimming-note").textContent = method.trimming;
  document.querySelector("#weight-dimensions-title").textContent = cells ? "Переменные ячеек" : "Целевые распределения";
  document.querySelector("#weight-dimensions-note").textContent = cells ? "категории образуют сочетания" : "сумма = 100%";
  document.querySelector("#add-weight-dimension").textContent = cells ? "+ Добавить переменную" : "+ Добавить распределение";
  document.querySelector("#weight-dimension-list").classList.toggle("cells-mode", cells);
  document.querySelector("#weight-cells").hidden = !cells;
  if (cells) renderWeightCells();
}

function weightDimensionCategories() {
  return [...document.querySelectorAll("#weight-dimension-list .weight-dimension")].map(element =>
    [...element.querySelectorAll(".weight-target .lbl")].map(label => label.textContent));
}

function renderWeightCells() {
  const container = document.querySelector("#weight-cell-list");
  const current = new Map([...container.querySelectorAll(".weight-cell")].map(row => [row.dataset.cell, row.querySelector("input").value]));
  savedWeightCells.forEach(cell => {
    const key = JSON.stringify(cell.categories);
    if (!current.has(key)) current.set(key, String(cell.percent));
  });
  const dimensions = weightDimensionCategories();
  if (dimensions.length > 3) {
    container.innerHTML = '<p class="error">Ячейки строятся не более чем по трём переменным.</p>';
    return;
  }
  let combinations = [[]];
  dimensions.forEach(categories => {
    combinations = combinations.flatMap(prefix => categories.map(category => [...prefix, category]));
  });
  const equal = 100 / Math.max(1, combinations.length);
  container.innerHTML = combinations.map(categories => {
    const key = JSON.stringify(categories);
    const value = current.get(key) ?? String(Number(equal.toFixed(4)));
    const label = categories.join(" × ");
    return `<label class="weight-cell t-row" data-cell="${escapeAttribute(key)}"><span class="lbl" title="${escapeAttribute(label)}">${escapeHtml(label)}</span><input type="number" min="0" max="100" step="0.0001" value="${escapeAttribute(value)}" aria-label="Цель ячейки ${escapeAttribute(label)}, процентов" required /></label>`;
  }).join("");
  updateWeightCellsStatus();
}

function updateWeightCellsStatus() {
  const total = [...document.querySelectorAll("#weight-cell-list .weight-cell input")]
    .reduce((sum, input) => sum + (Number(input.value) || 0), 0);
  const valid = Math.abs(total - 100) <= 0.1;
  const badge = document.querySelector("#weight-cells-sum");
  badge.className = `sum ${valid ? "ok" : "bad"}`;
  badge.textContent = `${formatWeightNumber(total)}%`;
}

function collectWeightCells() {
  const cells = [...document.querySelectorAll("#weight-cell-list .weight-cell")].map(row => ({
    categories: JSON.parse(row.dataset.cell),
    percent: Number(row.querySelector("input").value) || 0,
  }));
  if (!cells.length) throw new Error("Добавьте переменные ячеек.");
  const total = cells.reduce((sum, cell) => sum + cell.percent, 0);
  if (Math.abs(total - 100) > 0.1) {
    throw new Error(`Сумма целей ячеек должна составлять 100%. Сейчас ${formatWeightNumber(total)}%.`);
  }
  return cells;
}

/* Шаблон целей (§10): Excel по переменным редактора — заполнить и загрузить
   обратно. Загрузка только расставляет проценты по строкам редактора: ключ
   строки — источник измерения и код категории (или подпись, если кода нет),
   у ячеек — подписи их категорий. */
function weightTargetDraft() {
  const dimensions = [...document.querySelectorAll("#weight-dimension-list .weight-dimension")].map(element => {
    const source = weightSourceCategories(element.querySelector(".weight-dimension-source").value);
    return {
      variable: source.code,
      label: source.label,
      recoding_id: source.recodingId,
      targets: [...element.querySelectorAll(".weight-target")].map(row => ({
        label: row.querySelector(".lbl").textContent,
        values: [JSON.parse(row.dataset.value)],
        percent: Number(row.querySelector("input").value) || null,
      })),
    };
  });
  const cells = [...document.querySelectorAll("#weight-cell-list .weight-cell")].map(row => ({
    categories: JSON.parse(row.dataset.cell),
    percent: Number(row.querySelector("input").value) || 0,
  }));
  return { method: weightMethod(), dimensions, cells };
}

async function downloadWeightTemplate() {
  const status = document.querySelector("#weight-targets-status");
  status.textContent = "";
  try {
    const response = await fetch(`/api/projects/${currentProject.id}/weights/targets-template`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(weightTargetDraft()),
    });
    if (!response.ok) {
      const payload = await response.json().catch(() => ({}));
      throw new Error(typeof payload.detail === "string" ? payload.detail : "Шаблон собрать не удалось.");
    }
    const link = document.createElement("a");
    link.href = URL.createObjectURL(await response.blob());
    link.download = "weight_targets.xlsx";
    document.body.append(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(link.href), 60_000);
  } catch (error) {
    status.textContent = error.message;
  }
}

function sameTargetCode(code, value) {
  if (code === "") return false;
  const number = Number(code);
  return Number.isFinite(number) && typeof value === "number" ? number === value : code === String(value);
}

async function importWeightTargets(file) {
  const status = document.querySelector("#weight-targets-status");
  status.textContent = "Читаем…";
  const body = new FormData();
  body.append("file", file);
  try {
    const { rows } = await api(`/api/projects/${currentProject.id}/weights/targets-import`, { method: "POST", body });
    let applied = 0;
    rows.forEach(row => {
      if (row.key === "ячейка") {
        const cell = [...document.querySelectorAll("#weight-cell-list .weight-cell")]
          .find(element => JSON.parse(element.dataset.cell).join(" × ") === row.category);
        if (cell) {
          cell.querySelector("input").value = row.percent;
          applied += 1;
        }
        return;
      }
      const dimension = [...document.querySelectorAll("#weight-dimension-list .weight-dimension")]
        .find(element => element.querySelector(".weight-dimension-source").value === row.key);
      const target = dimension && [...dimension.querySelectorAll(".weight-target")].find(element =>
        sameTargetCode(row.code, JSON.parse(element.dataset.value))
        || element.querySelector(".lbl").textContent === row.category);
      if (target) {
        target.querySelector("input").value = row.percent;
        applied += 1;
      }
    });
    document.querySelectorAll("#weight-dimension-list .weight-dimension").forEach(updateWeightDimensionStatus);
    if (weightMethod() === "cells") updateWeightCellsStatus();
    markInspectorDirty(weightEditor);
    const missed = rows.length - applied;
    status.textContent = `Цели загружены: ${applied} из ${rows.length}`
      + (missed ? ` · не нашлось в редакторе: ${missed}` : "");
  } catch (error) {
    status.textContent = error.message;
  }
}

function renderWeightTrimming() {
  const enabled = document.querySelector("#weight-trimming").checked;
  document.querySelector("#weight-lower").disabled = !enabled;
  document.querySelector("#weight-upper").disabled = !enabled;
  document.querySelector("#weight-bound-fields").hidden = !enabled;
}

function renderWeightOptionsSummary() {
  const start = document.querySelector("#weight-base").value;
  const population = document.querySelector("#weight-population").valueAsNumber;
  const lower = document.querySelector("#weight-lower").valueAsNumber;
  const upper = document.querySelector("#weight-upper").valueAsNumber;
  const bounds = document.querySelector("#weight-trimming").checked
    ? `Границы ×${formatWeightNumber(lower)}–${formatWeightNumber(upper)}` : "Без ограничений";
  const summary = [bounds];
  if (start) summary.push(`От ${start}`);
  if (population) summary.push(`Проекция на ${population.toLocaleString("ru-RU")}`);
  document.querySelector("#weight-options-summary").textContent = summary.join(" · ");
}

// Источник измерения — переменная SAV или сохранённая перекодировка. У
// перекодировки значение опции `recoding:<id>`, цели — её категории по номеру.
function weightSourceOptions(dimension = {}) {
  const selected = dimension.recoding_id ? `recoding:${dimension.recoding_id}` : dimension.variable || "";
  const questions = eligibleWeightQuestions().map(question => {
    const variable = question.source_variables[0];
    return `<option value="${escapeAttribute(variable)}" ${variable === selected ? "selected" : ""}>${escapeHtml(question.code)} — ${escapeHtml(question.label)}</option>`;
  });
  const recodings = configuredRecodings().map(recoding => {
    const value = `recoding:${recoding.id}`;
    return `<option value="${escapeAttribute(value)}" ${value === selected ? "selected" : ""}>↳ ${escapeHtml(recoding.code)} — ${escapeHtml(recoding.name)}</option>`;
  });
  return questions.join("") + recodings.join("");
}

// Категории выбранного источника: подпись и значение цели.
function weightSourceCategories(value) {
  if (value.startsWith("recoding:")) {
    const recoding = configuredRecodings().find(item => item.id === value.slice(9));
    return {
      label: recoding.name,
      code: recoding.code,
      recodingId: recoding.id,
      categories: recoding.categories.map((category, index) => ({ value: index + 1, label: category.label })),
    };
  }
  const variable = currentProject.inspection.variables.find(item => item.name === value);
  return { label: variable.label, code: value, recodingId: null, categories: variable.value_labels };
}

function eligibleWeightQuestions() {
  return configuredQuestions().filter(question => {
    if (question.question_type !== "single_choice" || question.source_variables.length !== 1) return false;
    const variable = currentProject.inspection.variables.find(item => item.name === question.source_variables[0]);
    return variable?.value_labels?.length >= 2;
  });
}

function addWeightDimension(dimension = {}) {
  if (!eligibleWeightQuestions().length && !configuredRecodings().length) {
    throw new Error("Для веса нужна категориальная переменная с метками значений или перекодировка.");
  }
  const element = document.createElement("div");
  element.className = "weight-dimension dim";
  element.innerHTML = `<div class="dim-head"><div class="weight-dimension-source-field"><span>Переменная</span><select class="weight-dimension-source" aria-label="Переменная целевого распределения">${weightSourceOptions(dimension)}</select></div><span class="sum" aria-live="polite"></span><button class="del" type="button" data-remove-weight-dimension title="Удалить распределение" aria-label="Удалить распределение">×</button></div>
    <div class="weight-target-head" aria-hidden="true"><span>Категория</span><span>Цель, %</span></div><div class="weight-targets"></div>`;
  enhanceVariableSelect(element.querySelector(".weight-dimension-source"), () => markInspectorDirty(weightEditor));
  document.querySelector("#weight-dimension-list").append(element);
  renderWeightTargets(element, dimension.targets || []);
}

function renderWeightTargets(element, savedTargets = []) {
  const source = weightSourceCategories(element.querySelector(".weight-dimension-source").value);
  const equalTarget = 100 / source.categories.length;
  element.querySelector(".weight-targets").innerHTML = source.categories.map(item => {
    const saved = savedTargets.find(target => target.values.some(value => String(value) === String(item.value)));
    const encoded = escapeAttribute(JSON.stringify(item.value));
    const percent = saved?.percent ?? equalTarget;
    return `<label class="weight-target t-row" data-value="${encoded}"><span class="lbl">${escapeHtml(item.label)}</span><span class="t-track" aria-hidden="true"><span class="t-fill" style="width:${Math.min(100, Math.max(0, Number(percent)))}%"></span></span><input type="number" min="0.0001" max="100" step="0.0001" value="${percent}" aria-label="Цель для ${escapeAttribute(item.label)}, процентов" required /></label>`;
  }).join("");
  updateWeightDimensionStatus(element);
}

function updateWeightDimensionStatus(element) {
  const inputs = [...element.querySelectorAll(".weight-target input")];
  const total = inputs.reduce((sum, input) => sum + (Number(input.value) || 0), 0);
  const valid = Math.abs(total - 100) <= 0.1;
  const badge = element.querySelector(".sum");
  badge.className = `sum ${valid ? "ok" : "bad"}`;
  badge.textContent = `${formatWeightNumber(total)}%`;
  badge.title = valid ? "Сумма целей корректна" : "Сумма целей должна составлять 100%";
  inputs.forEach(input => {
    const percent = Math.min(100, Math.max(0, Number(input.value) || 0));
    input.closest(".weight-target").querySelector(".t-fill").style.width = `${percent}%`;
  });
}

function collectWeightDimensions() {
  const elements = [...document.querySelectorAll("#weight-dimension-list .weight-dimension")];
  if (!elements.length) throw new Error("Добавьте хотя бы одно целевое распределение.");
  if (weightMethod() === "cells") {
    return elements.map(element => {
      const source = weightSourceCategories(element.querySelector(".weight-dimension-source").value);
      const targets = [...element.querySelectorAll(".weight-target")].map(row => ({
        label: row.querySelector(".lbl").textContent,
        values: [JSON.parse(row.dataset.value)],
      }));
      return { variable: source.code, label: source.label, recoding_id: source.recodingId, targets };
    });
  }
  return elements.map(element => {
    const source = weightSourceCategories(element.querySelector(".weight-dimension-source").value);
    const targets = [...element.querySelectorAll(".weight-target")].map(row => ({
      label: row.querySelector(".lbl").textContent,
      values: [JSON.parse(row.dataset.value)],
      percent: Number(row.querySelector("input").value),
    }));
    const total = targets.reduce((sum, target) => sum + target.percent, 0);
    if (Math.abs(total - 100) > 0.1) {
      throw new Error(`Сумма целей для «${source.label}» должна составлять 100%. Сейчас ${formatWeightNumber(total)}%.`);
    }
    return { variable: source.code, label: source.label, recoding_id: source.recodingId, targets };
  });
}

async function loadWeightPreview() {
  if (!currentProject || !currentWeightId) return;
  const container = document.querySelector("#weight-preview");
  container.innerHTML = '<p class="muted">Считаем…</p>';
  try {
    const preview = await api(`/api/projects/${currentProject.id}/weights/${currentWeightId}/preview`);
    container.innerHTML = renderWeightPreview(preview);
  } catch (error) {
    container.innerHTML = `<p class="error">${escapeHtml(error.message)}</p>`;
  }
}

function renderWeightPreview(preview) {
  const metrics = [
    [preview.minimum, "Минимум"], [preview.maximum, "Максимум"],
    [preview.mean, "Среднее"], [preview.stddev, "Стандартное отклонение"],
    [preview.effective_base, "Эффективная база"], [preview.design_effect, "Design effect"],
    [preview.efficiency_percent, "Эффективность, %"], [preview.iterations, "Итераций"],
  ];
  if (preview.method === "cells") metrics.pop();
  const metricGrid = `<dl class="diag-grid">${metrics.map(([value, label]) => `<div><dt>${escapeHtml(label)}</dt><dd>${formatWeightNumber(value)}</dd></div>`).join("")}</dl>`;
  const distributions = preview.distributions.map(dimension => `<section class="weight-distribution"><div class="weight-distribution-head"><strong>${escapeHtml(dimension.label)}</strong><span>До → после · цель</span></div>${dimension.categories.map(category => `<div class="weight-result-row"><span title="${escapeAttribute(category.label)}">${escapeHtml(category.label)}</span><em>${formatWeightPercent(category.before_percent)} → <b>${formatWeightPercent(category.after_percent)}</b> · ${formatWeightPercent(category.target_percent)}%</em></div>`).join("")}</section>`).join("");
  const cells = preview.cells
    ? `<section class="weight-distribution"><div class="weight-distribution-head"><strong>Ячейки</strong><span>Доля в выборке → цель · вес</span></div>${preview.cells.map(cell => `<div class="weight-result-row"><span title="${escapeAttribute(cell.label)}">${escapeHtml(cell.label)}</span><em>${formatWeightPercent(cell.before_percent)} → <b>${formatWeightPercent(cell.target_percent)}%</b> · ${formatWeightNumber(cell.weight)}</em></div>`).join("")}</section>`
    : "";
  // Вес считается внутри каждой волны: у каждой свои база и design effect.
  const waves = preview.waves
    ? `<section class="weight-distribution"><div class="weight-distribution-head"><strong>Внутри волн</strong><span>База · эфф. база · DEFF</span></div>${preview.waves.map(wave => `<div class="weight-result-row"><span title="${escapeAttribute(wave.label)}">${escapeHtml(wave.label)}</span><em>${wave.base.toLocaleString("ru-RU")} · ${formatWeightNumber(wave.effective_base)} · <b>${formatWeightNumber(wave.design_effect)}</b></em></div>`).join("")}</section>`
    : "";
  // Со стартовым весом «до» — доли по нему, и видно, сколько эффективной
  // базы отнял уже вес отбора, а сколько — поправка.
  const start = preview.start
    ? `<p class="weight-start-note">Стартовый вес: эфф. база <b>${formatWeightNumber(preview.start.effective_base)}</b> · DEFF <b>${formatWeightNumber(preview.start.design_effect)}</b> · ${formatWeightNumber(preview.start.minimum)}–${formatWeightNumber(preview.start.maximum)}. «До» ниже — доли по стартовому весу.</p>`
    : "";
  const own = preview.own_targets
    ? `<p class="weight-start-note">Свои цели волны «${escapeHtml(currentWaveView().label || "")}»: «цель» ниже — её.</p>`
    : "";
  // Проекция — только масштаб: диагностика выше в единицах поправки.
  const projection = preview.projection
    ? `<p class="weight-start-note">Проекция на генсовокупность <b>${formatWeightNumber(preview.projection.population_size)}</b>${preview.projection.per_wave ? " у каждой волны" : ""}: сумма весов равна численности. Минимум, максимум и среднее выше — до проекции.</p>`
    : "";
  const table = `<div class="report-preview-scroll"><table class="report-preview-table"><thead><tr><th>Категория</th><th>До, %</th><th>Цель, %</th><th>После, %</th></tr></thead><tbody>${preview.distributions.map(dimension => `<tr class="preview-question"><th colspan="4">${escapeHtml(dimension.label)}</th></tr>${dimension.categories.map(category => `<tr><th>${escapeHtml(category.label)}</th><td>${formatWeightPercent(category.before_percent)}</td><td>${formatWeightPercent(category.target_percent)}</td><td>${formatWeightPercent(category.after_percent)}</td></tr>`).join("")}`).join("")}</tbody></table></div>`;
  const active = configuredReportSettings().calculated_weight_id === currentWeightId;
  return `<p class="weight-ok">Вес рассчитан и пригоден к использованию.</p>${active ? '<p class="muted">Используется в выбранном отчёте.</p>' : '<button type="button" data-apply-calculated-weight>Применить к этому отчёту</button>'}
    <details class="task-details"><summary>Распределения и диагностика</summary>${table}${metricGrid}${projection}${own}${start}${waves}${cells}${distributions}</details>`;
}

// Доли в разборе — с одним знаком и запятой, как числа диагностики выше:
// toFixed давал «44.7» рядом с «0,896».
function formatWeightPercent(value) {
  return Number(value).toLocaleString("ru-RU", { minimumFractionDigits: 1, maximumFractionDigits: 1 });
}

function formatWeightNumber(value) {
  return Number(value).toLocaleString("ru-RU", { maximumFractionDigits: 3 });
}

async function deleteWeight() {
  if (!currentProject || !currentWeightId) return;
  const errorBox = document.querySelector("#weight-error");
  try {
    ProjectState.accept(await api(`/api/projects/${currentProject.id}/weights/${currentWeightId}`, { method: "DELETE" }));
    closeWeight();
    renderProject();
    showToast("Вес удалён");
  } catch (error) {
    showError(errorBox, error);
  }
}

/* ---------------- Кнопки и поля редактора ---------------- */

document.querySelector("#close-weight-editor").addEventListener("click", () => {
  if (confirmDiscard(weightEditor)) closeWeight();
});
document.querySelector("#add-weight-dimension").addEventListener("click", () => {
  addWeightDimension();
  if (weightMethod() === "cells") renderWeightCells();
});
document.querySelector("#delete-weight").addEventListener("click", (...args) => deleteWeight(...args));
document.querySelector("#refresh-weight-preview").addEventListener("click", (...args) => loadWeightPreview(...args));
document.querySelector("#weight-trimming").addEventListener("change", (...args) => renderWeightTrimming(...args));
const weightOptions = document.querySelector("#weight-options");
weightOptions.addEventListener("input", renderWeightOptionsSummary);
weightOptions.addEventListener("change", renderWeightOptionsSummary);
weightOptions.addEventListener("invalid", () => { weightOptions.open = true; }, true);
weightOptions.addEventListener("toggle", () => {
  if (weightOptions.open) weightOptions.scrollIntoView({ block: "nearest" });
});

/* ---------------- Измерения и цели ---------------- */

document.querySelector("#weight-dimension-list").addEventListener("click", event => {
  const button = event.target.closest("button[data-remove-weight-dimension]");
  if (!button) return;
  button.closest(".weight-dimension").remove();
  if (weightMethod() === "cells") renderWeightCells();
});
document.querySelector("#weight-dimension-list").addEventListener("change", event => {
  if (event.target.matches(".weight-dimension-source")) {
    renderWeightTargets(event.target.closest(".weight-dimension"));
    if (weightMethod() === "cells") renderWeightCells();
  }
});
document.querySelector("#weight-method").addEventListener("change", () => renderWeightMethod());
document.querySelector("#weight-template").addEventListener("click", () => { void downloadWeightTemplate(); });
document.querySelector("#weight-upload-targets").addEventListener("click", () => {
  document.querySelector("#weight-targets-file").click();
});
document.querySelector("#weight-targets-file").addEventListener("change", event => {
  const [file] = event.target.files;
  event.target.value = "";
  if (file) void importWeightTargets(file);
});
document.querySelector("#weight-cell-list").addEventListener("input", () => updateWeightCellsStatus());
document.querySelector("#weight-dimension-list").addEventListener("input", event => {
  if (event.target.matches(".weight-target input")) {
    updateWeightDimensionStatus(event.target.closest(".weight-dimension"));
  }
});

/* ---------------- Сохранение ---------------- */

document.querySelector("#weight-form").addEventListener("submit", async event => {
  event.preventDefault();
  const saveButton = document.querySelector("#save-weight");
  const weightError = document.querySelector("#weight-error");
  weightError.hidden = true;
  let dimensions;
  try {
    dimensions = collectWeightDimensions();
  } catch (error) {
    showError(weightError, error);
    return;
  }
  const method = weightMethod();
  let cells = [];
  try {
    if (method === "cells") cells = collectWeightCells();
  } catch (error) {
    showError(weightError, error);
    return;
  }
  // Свои цели волны правятся в тех же полях: в общие уходит снимок.
  if (weightScope === "own") {
    rememberOwnTargets();
    dimensions = generalDimensions(dimensions);
    if (method === "cells") cells = weightGeneral.cells;
  }
  const trimming = document.querySelector("#weight-trimming").checked;
  const payload = {
    name: document.querySelector("#weight-name").value.trim(),
    method,
    dimensions,
    cells,
    base_weight: document.querySelector("#weight-base").value || null,
    wave_targets: weightWaveTargetsPayload(),
    lower_bound: trimming ? Number(document.querySelector("#weight-lower").value) : null,
    upper_bound: trimming ? Number(document.querySelector("#weight-upper").value) : null,
    tolerance: 0.001,
    maximum_iterations: 500,
    population_size: Number(document.querySelector("#weight-population").value) || null,
  };
  setBusy(saveButton, true, "Рассчитываем…");
  try {
    const url = currentWeightId
      ? `/api/projects/${currentProject.id}/weights/${currentWeightId}`
      : `/api/projects/${currentProject.id}/weights`;
    ProjectState.accept(await api(url, {
      method: currentWeightId ? "PUT" : "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }));
    const created = !currentWeightId;
    if (created) {
      currentWeightId = configuredWeights().find(item => item.name === payload.name)?.id;
    }
    markInspectorClean(weightEditor);
    // Расчёт сохраняет проектный вес. Назначение конкретной книге — отдельно.
    renderProject();
    openWeight(currentWeightId);
    await loadWeightPreview();
    showToast("Вес рассчитан и сохранён. Применение к отчёту — отдельно.");
  } catch (error) {
    showError(weightError, error);
  } finally {
    setBusy(saveButton, false, "Рассчитать и сохранить");
  }
});

document.querySelector("#weight-preview").addEventListener("click", async event => {
  if (!event.target.closest("[data-apply-calculated-weight]")) return;
  await assignReportWeight(`calculated:${currentWeightId}`);
  await loadWeightPreview();
});

// Лист «Вес отчёта»: кнопка расчёта закрывает лист и открывает редактор.
document.querySelector("#report-weight-create").addEventListener("click", () => {
  closeSheet();
  openWeight();
});

/* Варианты веса. «Как вариант» сохраняет то, что сейчас в редакторе,
   отдельным весом — исходный не меняется; так рядом получаются, например,
   вес с границами 0,3–3 и без них. Сравнение в листе «Вес отчёта» ставит
   все варианты рядом теми же числами, что диагностика каждого. */
function variantName(name) {
  const taken = new Set(configuredWeights().map(item => item.name));
  const base = name.replace(/ · вариант \d+$/, "");
  let number = 2;
  while (taken.has(`${base} · вариант ${number}`)) number += 1;
  return `${base} · вариант ${number}`;
}

document.querySelector("#save-weight-variant").addEventListener("click", () => {
  const name = document.querySelector("#weight-name");
  name.value = variantName(name.value.trim() || "Вес");
  currentWeightId = null;
  setHeadingText(document.querySelector("#weight-editor-title"), name.value);
  document.querySelector("#save-weight-variant").hidden = true;
  document.querySelector("#delete-weight").hidden = true;
  document.querySelector("#weight-form").requestSubmit();
});

// Варианты одного веса часто отличаются только границами — они в подписи.
function variantSummary(weight) {
  if (!weight) return "";
  const bounds = weight.lower_bound == null && weight.upper_bound == null
    ? "без ограничения"
    : `границы ${formatWeightNumber(weight.lower_bound)}–${formatWeightNumber(weight.upper_bound)}`;
  return `${calculatedWeightSummary(weight)} · ${bounds}`;
}

async function loadWeightComparison() {
  const section = document.querySelector("#weight-comparison");
  const body = document.querySelector("#weight-comparison-body");
  if (!currentProject) return;
  const projectId = currentProject.id;
  body.innerHTML = '<p class="muted">Считаем варианты…</p>';
  section.hidden = false;
  let result;
  try {
    result = await api(`/api/projects/${projectId}/weights/comparison`);
  } catch (error) {
    body.innerHTML = `<p class="error">${escapeHtml(error.message)}</p>`;
    return;
  }
  if (currentProject?.id !== projectId) return;
  // Сравнивать нечего, пока вариант один — «без веса».
  section.hidden = result.rows.length < 2;
  const number = value => value == null ? "—" : formatWeightNumber(value);
  const best = Math.min(...result.rows.filter(row => row.usable && row.kind !== "none")
    .map(row => row.design_effect ?? Infinity));
  body.innerHTML = `<table class="weight-compare-table">
    <thead><tr><th>Вариант</th><th class="num" title="Эффективная база Киша">Эфф. база</th><th class="num">DEFF</th><th class="num" title="Минимальный и максимальный вес">Размах</th><th class="num" title="Наибольшее отклонение от целей, п.п.">Откл.</th><th></th></tr></thead>
    <tbody>${result.rows.map(row => `<tr class="${row.applied ? "is-applied" : ""}${row.usable ? "" : " is-broken"}">
      <td><span class="wc-name">${escapeHtml(row.name)}</span><small>${row.kind === "none" ? "все веса = 1" : row.kind === "ready" ? "готовый из массива" : escapeHtml(variantSummary(configuredWeights().find(item => item.id === row.id)))}</small>${row.error ? `<small class="error">${escapeHtml(row.error)}</small>` : ""}</td>
      <td class="num">${number(row.effective_base)}</td>
      <td class="num${row.usable && row.kind !== "none" && row.design_effect === best ? " wc-best" : ""}">${number(row.design_effect)}</td>
      <td class="num">${row.minimum == null ? "—" : `${number(row.minimum)}–${number(row.maximum)}`}</td>
      <td class="num">${row.maximum_deviation_pp == null ? "—" : number(row.maximum_deviation_pp)}</td>
      <td class="wc-act">${row.applied ? '<span class="wc-applied">в отчёте</span>' : row.usable ? `<button type="button" class="text-button" data-weight-apply="${escapeAttribute(row.value)}">Применить</button>` : ""}</td>
    </tr>`).join("")}</tbody>
  </table>`;
}

document.querySelector("#weight-comparison-body").addEventListener("click", async event => {
  const button = event.target.closest("[data-weight-apply]");
  if (!button) return;
  await assignReportWeight(button.dataset.weightApply);
  renderReportSettings();
  void loadWeightComparison();
});

/* Свои цели волны (PQ.19, решение 039). При выбранной в шапке волне
   редактор правит либо общие цели, либо свои цели этой волны — в тех же
   полях. Состав распределений и метод общие для всех волн, поэтому, пока
   правятся свои цели, они заблокированы. Общие проценты на это время
   хранятся снимком и уходят в сохранение как есть. */
let weightScope = "general";
let weightWaveTargets = [];
let weightGeneral = { dimensions: [], cells: [] };

function readWeightPercents() {
  return {
    dimensions: [...document.querySelectorAll("#weight-dimension-list .weight-dimension")].map(element =>
      Object.fromEntries([...element.querySelectorAll(".weight-target")].map(row =>
        [row.querySelector(".lbl").textContent, Number(row.querySelector("input").value)]))),
    cells: [...document.querySelectorAll("#weight-cell-list .weight-cell")].map(row => ({
      categories: JSON.parse(row.dataset.cell),
      percent: Number(row.querySelector("input").value) || 0,
    })),
  };
}

function writeWeightPercents(snapshot) {
  [...document.querySelectorAll("#weight-dimension-list .weight-dimension")].forEach((element, index) => {
    const shares = snapshot.dimensions?.[index] || {};
    element.querySelectorAll(".weight-target").forEach(row => {
      const label = row.querySelector(".lbl").textContent;
      if (label in shares) row.querySelector("input").value = shares[label];
    });
    updateWeightDimensionStatus(element);
  });
  const cells = new Map((snapshot.cells || []).map(cell => [JSON.stringify(cell.categories), cell.percent]));
  document.querySelectorAll("#weight-cell-list .weight-cell").forEach(row => {
    if (cells.has(row.dataset.cell)) row.querySelector("input").value = cells.get(row.dataset.cell);
  });
  if (weightMethod() === "cells") updateWeightCellsStatus();
}

function currentOwnTargets() {
  const view = currentWaveView();
  return weightWaveTargets.find(item => String(Number(item.wave)) === String(Number(view.value))) || null;
}

function lockWeightStructure(locked) {
  document.querySelector("#weight-form").classList.toggle("weight-own-mode", locked);
  document.querySelectorAll("#weight-dimension-list .weight-dimension-source, #weight-method, #add-weight-dimension, [data-remove-weight-dimension]")
    .forEach(control => { control.disabled = locked; });
}

function renderWeightWaveScope() {
  const view = currentWaveView();
  const section = document.querySelector("#weight-wave-scope");
  section.hidden = view.mode !== "wave";
  if (section.hidden) return;
  document.querySelector("#weight-scope-own").textContent = `Свои у «${view.label}»`;
  section.querySelectorAll("[data-weight-scope]").forEach(button => {
    const on = button.dataset.weightScope === weightScope;
    button.classList.toggle("on", on);
    button.setAttribute("aria-checked", String(on));
  });
  const others = weightWaveTargets.filter(item => item !== currentOwnTargets()).length;
  document.querySelector("#weight-wave-scope-note").textContent = weightScope === "own"
    ? `Цели только для волны «${view.label}». Распределения и метод общие — меняются в общих целях.`
    : `Общие цели — для всех волн без своих${others ? `; своих целей у других волн: ${others}` : ""}. У «${view.label}» ${currentOwnTargets() ? "есть свои цели" : "своих целей нет"}.`;
}

function openWeightWaveScope(weight) {
  weightWaveTargets = JSON.parse(JSON.stringify(weight?.wave_targets || []));
  weightScope = "general";
  lockWeightStructure(false);
  const own = currentWaveView().mode === "wave" ? currentOwnTargets() : null;
  if (own) {
    weightGeneral = readWeightPercents();
    weightScope = "own";
    writeWeightPercents(own);
    lockWeightStructure(true);
  }
  renderWeightWaveScope();
}

function rememberOwnTargets() {
  const view = currentWaveView();
  const current = readWeightPercents();
  const entry = { wave: Number(view.value), label: view.label };
  if (weightMethod() === "cells") entry.cells = current.cells;
  else entry.dimensions = current.dimensions;
  weightWaveTargets = weightWaveTargets.filter(item => item !== currentOwnTargets()).concat(entry);
}

function generalDimensions(dimensions) {
  return dimensions.map((dimension, index) => ({
    ...dimension,
    targets: dimension.targets.map(target => ({
      ...target,
      percent: weightGeneral.dimensions[index]?.[target.label] ?? target.percent,
    })),
  }));
}

function weightWaveTargetsPayload() {
  return weightWaveTargets.map(item => ({
    wave: item.wave, label: item.label || "",
    ...(item.dimensions ? { dimensions: item.dimensions } : {}),
    ...(item.cells ? { cells: item.cells } : {}),
  }));
}

document.querySelector("#weight-wave-scope").addEventListener("click", event => {
  const button = event.target.closest("[data-weight-scope]");
  if (!button || button.dataset.weightScope === weightScope) return;
  if (button.dataset.weightScope === "own") {
    weightGeneral = readWeightPercents();
    const own = currentOwnTargets();
    if (own) writeWeightPercents(own);
    weightScope = "own";
    lockWeightStructure(true);
  } else {
    if (currentOwnTargets() && !confirm(`Убрать свои цели волны «${currentWaveView().label}»? Она будет считаться по общим целям.`)) return;
    weightWaveTargets = weightWaveTargets.filter(item => item !== currentOwnTargets());
    writeWeightPercents(weightGeneral);
    weightScope = "general";
    lockWeightStructure(false);
  }
  markInspectorDirty?.(weightEditor);
  renderWeightWaveScope();
});
