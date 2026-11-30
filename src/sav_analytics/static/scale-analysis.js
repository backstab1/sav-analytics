/* Three analysis windows share a form and a server result; no statistics in JS. */
const SCALE_HINTS = {
  reliability: "Проверить, согласуются ли пункты одной шкалы. Выберите 2–30 вопросов. Обратные пункты сначала перекодируйте; высокая альфа не доказывает качество или одномерность шкалы.",
  pca: "Сократить набор связанных оценок до нескольких компонентов. Выберите 2–30 вопросов: все будут стандартизованы. Это PCA без вращения, баллы новых переменных не сохраняются.",
  paired: "Сравнить «до» и «после» или две оценки одного человека. Оба ответа должны находиться в одной строке и иметь сопоставимые единицы. Независимые выборки и волны для этого теста не подходят.",
};
let scaleGeneration = 0;
let scaleDownload = null;
let scaleBasis = null;
const scaleForm = document.querySelector("#scale-form");
const scaleStatus = document.querySelector("#scale-status");
const scaleResult = document.querySelector("#scale-result");
const scaleError = document.querySelector("#scale-error");
const scaleRunButton = document.querySelector("#run-scale");
const scaleDownloadButton = document.querySelector("#scale-download");

function scaleContext() {
  return JSON.stringify([currentProject?.id, currentProject?.configuration?.revision]);
}

function openScaleAnalysis(method) {
  scaleGeneration++;
  scaleDownload = null;
  scaleBasis = scaleContext();
  document.querySelector("#scale-hint").textContent = SCALE_HINTS[method];
  scaleStatus.textContent = "";
  scaleDownloadButton.hidden = true;
  scaleDownloadButton.disabled = true;
  scaleResult.innerHTML = analysisEmpty("Выберите вопросы и нажмите «Посчитать».");
  const questions = configuredQuestions().filter(q => (q.role || "question") === "question").flatMap(q => {
    if (["numeric", "scale"].includes(q.question_type) && q.source_variables.length === 1) return [q];
    if (q.question_type !== "matrix") return [];
    return q.source_variables.filter(variable => !(q.special_items || []).includes(variable)).map(variable => ({
      code: `matrix:${q.code}:${variable}`,
      label: `${q.label} · ${currentProject.inspection.variables.find(item => item.name === variable)?.label || variable}`,
      displayCode: variable,
    }));
  });
  const options = questions.map(q => `<option value="${escapeAttribute(q.code)}">${escapeHtml(q.displayCode || q.code)} — ${escapeHtml(q.label)}</option>`).join("");
  const fields = document.querySelector("#scale-fields");
  if (method === "paired") {
    fields.innerHTML = `<label>Первая оценка<select id="scale-first" required>${options}</select></label><label>Вторая оценка<select id="scale-second" required>${options}</select></label><p class="aw-hint">Разность считается как вторая − первая. Тест двусторонний, доверительный интервал 95%.</p>`;
    if (questions.length > 1) document.querySelector("#scale-second").selectedIndex = 1;
  } else {
    const checklist = questions.map(q => `<label class="checkbox"><input type="checkbox" value="${escapeAttribute(q.code)}" /> <span>${escapeHtml(q.displayCode || q.code)} — ${escapeHtml(q.label)}</span></label>`).join("");
    fields.innerHTML = `<fieldset class="model-predictors"><legend>Вопросы и пункты матриц</legend><input id="scale-search" type="search" placeholder="Поиск по коду и подписи" aria-label="Поиск вопросов и пунктов матриц" /><div id="scale-questions" class="model-predictor-list">${checklist}</div><small id="scale-count">Выбрано 0 из 30</small></fieldset>${method === "pca" ? '<label>Число компонентов<input id="scale-components" type="number" min="1" max="30" value="2" required /></label>' : ''}`;
  }
  const config = currentProject.configuration;
  const filter = (config.filters || []).find(item => item.id === config.report_filter_id);
  const settings = config.report_settings || {};
  const weighted = settings.weight_variable || settings.calculated_weight_id;
  document.querySelector("#scale-population").textContent = `База: ${filter?.name || (config.report_filter_id ? "фильтр книги" : "все выбранные респонденты")}. Учитывается выбор волн проекта. ${weighted ? (method === "paired" ? "Вес книги включён: тест и интервал приближённые, по базе Киша." : "Используется вес выбранной книги.") : "Без веса."}`;
  scaleError.hidden = questions.length >= 2;
  scaleError.textContent = "Нужно хотя бы два числовых вопроса, шкалы или пункта матрицы. Проверьте типы вопросов в разделе «Данные».";
  scaleRunButton.disabled = questions.length < 2;
}

function invalidateScaleResult(message = "Параметры изменены. Нажмите «Посчитать» для нового результата.") {
  scaleGeneration++;
  scaleDownload = null;
  scaleDownloadButton.disabled = true;
  scaleStatus.textContent = "";
  scaleResult.innerHTML = analysisEmpty(message);
  scaleRunButton.disabled = false;
}

scaleForm.addEventListener("input", event => {
  if (event.target.id === "scale-search") {
    const query = event.target.value.toLocaleLowerCase("ru");
    document.querySelectorAll("#scale-questions label").forEach(label => {
      label.hidden = !label.textContent.toLocaleLowerCase("ru").includes(query);
    });
    return;
  }
  const count = document.querySelector("#scale-count");
  if (count) count.textContent = `Выбрано ${document.querySelectorAll("#scale-questions input:checked").length} из 30`;
  scaleError.hidden = true;
  invalidateScaleResult();
});

function scaleNumber(value) {
  if (value == null) return "—";
  if (typeof value !== "number") return escapeHtml(String(value));
  if (value !== 0 && Math.abs(value) < 0.0001) return value.toExponential(3);
  return value.toLocaleString("ru-RU", { maximumFractionDigits: 4 });
}

function renderScaleResult(result) {
  const table = (columns, rows) => `<div class="scale-table-wrap"><table class="scale-table"><thead><tr>${columns.map(c => `<th scope="col">${escapeHtml(c)}</th>`).join("")}</tr></thead><tbody>${rows.map(row => `<tr>${row.map(value => `<td>${scaleNumber(value)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
  const pair = result.method === "paired" ? `<p>Первая оценка — ${escapeHtml(result.labels[0])}<br>Вторая оценка — ${escapeHtml(result.labels[1])}</p>` : "";
  const weight = result.weighted ? (pair ? "Взвешенный тест, приближённый p-value и интервал." : "С весом.") : "Без веса.";
  scaleResult.innerHTML = `<article class="analysis-card scale-card"><h3>${escapeHtml(result.title)}</h3>${pair}<p>Полных ответов: <strong>${result.base}</strong> из ${result.base_before}. Исключено: ${result.excluded}. Эффективная база: ${scaleNumber(result.effective_base)}. ${weight}</p><p>${escapeHtml(result.conclusion)}</p>${table(["Показатель", "Значение"], result.metrics)}${result.tables.map(t => `<h4>${escapeHtml(t.title)}</h4>${table(t.columns, t.rows)}`).join("")}<details><summary>Как рассчитано и когда применять</summary>${result.notes.map(note => `<p>${escapeHtml(note)}</p>`).join("")}</details></article>`;
}

scaleForm.addEventListener("submit", async event => {
  event.preventDefault();
  const method = analysisTool;
  if (!SCALE_HINTS[method]) return;
  scaleError.hidden = true;
  const codes = method === "paired"
    ? [document.querySelector("#scale-first").value, document.querySelector("#scale-second").value]
    : [...document.querySelectorAll("#scale-questions input:checked")].map(input => input.value);
  const components = Number(document.querySelector("#scale-components")?.value || 2);
  if (codes.length < 2 || codes.length > 30 || codes.some(code => !code) || new Set(codes).size !== codes.length || (method === "pca" && (!Number.isInteger(components) || components < 1 || components > codes.length))) {
    scaleError.textContent = {
      pca: "Выберите 2–30 разных вопросов. Число компонентов не должно превышать число выбранных вопросов.",
      paired: "Выберите две разные оценки.",
      reliability: "Выберите от 2 до 30 разных вопросов.",
    }[method];
    scaleError.hidden = false;
    return;
  }
  invalidateScaleResult("Считаем…");
  const generation = scaleGeneration;
  const basis = scaleContext();
  scaleRunButton.disabled = true;
  try {
    const payload = await api(`/api/projects/${currentProject.id}/analysis/scales/${method}`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ codes, components }),
    });
    if (generation !== scaleGeneration || analysisTool !== method) return;
    if (basis !== scaleContext()) { invalidateScaleResult("Настройки проекта изменились. Повторите расчёт."); return; }
    renderScaleResult(payload.result);
    scaleBasis = basis;
    scaleDownload = payload.download;
    scaleStatus.textContent = "Расчёт готов.";
    scaleDownloadButton.hidden = false;
    scaleDownloadButton.disabled = false;
  } catch (problem) {
    if (generation !== scaleGeneration || analysisTool !== method) return;
    scaleError.textContent = problem.message;
    scaleError.hidden = false;
    scaleResult.innerHTML = analysisEmpty("Расчёт не выполнен. Проверьте настройки и повторите расчёт.");
  } finally {
    if (generation === scaleGeneration) scaleRunButton.disabled = false;
  }
});

scaleDownloadButton.addEventListener("click", () => {
  if (scaleBasis !== scaleContext()) { invalidateScaleResult("Настройки проекта изменились. Повторите расчёт."); return; }
  if (!scaleDownload) return;
  const bytes = Uint8Array.from(atob(scaleDownload), character => character.charCodeAt(0));
  const url = URL.createObjectURL(new Blob([bytes], { type: "application/zip" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = `analysis-${analysisTool}.zip`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});

analysisWindow.addEventListener("close", () => { scaleGeneration++; scaleDownload = null; });
