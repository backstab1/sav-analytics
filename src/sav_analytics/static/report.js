/* Раздел «Отчёт»: свойства книги и статистические настройки. Классический скрипт после app.js (см. решение 016): пользуется
   его состоянием, а app.js вызывает эти функции только после запуска. */

/* ================================================================
   РАЗДЕЛ «ОТЧЁТ»

   Колонки, база, вес, статистика и состав — не пять разделов, а пять
   свойств одной книги. Раньше у каждого был свой экран со списком на
   0–3 карточки и пустым состоянием во весь холст; теперь свойство —
   строка, а список свёрнут в поповер выбора, открывающийся из неё же.
   Редакторы остались прежними инспекторами слева.
   ================================================================ */

const pickerElement = document.querySelector("#picker");
let pickerKind = null;
// Preflight держится до следующей правки конфигурации: он читает данные
// целиком, а ревизия меняется только при записи.
let preflightCache = { projectId: null, revision: null, report: null };
// Разбор готового веса по переменной: тот же endpoint, что и в листе настроек.
const readyWeightCache = new Map();

// Числа в подписях раздела стоят рядом с существительным, поэтому его
// приходится склонять: «1 блок · 3 колонки», а не «1 блоков · 3 колонок».
function plural(count, one, few, many) {
  const tens = Math.abs(count) % 100;
  const units = count % 10;
  if (tens > 10 && tens < 20) return `${count} ${many}`;
  if (units === 1) return `${count} ${one}`;
  if (units >= 2 && units <= 4) return `${count} ${few}`;
  return `${count} ${many}`;
}

function reportBannerColumnCount(banner) {
  return 1 + banner.blocks.reduce(
    (total, block) => total + block.sources.reduce(
      (count, source) => count * bannerSourceCategoryCount(source), 1
    ),
    0,
  );
}

// Строка вместо плитки: свойства книги стоят узкой колонкой слева, а
// статистика — своей колонкой справа. Холст шириной 1180px, и ярусами
// во всю ширину в нём писали только потому, что раскладку задавал
// список: ни одной из половин эта ширина не нужна.
//
// Значение — оно же кнопка выбора: щёлкать по названию естественнее,
// чем искать отдельную пилюлю. Соседняя кнопка ведёт в редактор.
function reportPropRow({ key, title, value, off, meta, picker, hint = "", action = "" }) {
  // Строка метрик обрезается по ширине колонки, поэтому длинный хвост —
  // перечисление блоков баннера — дублируется подсказкой.
  const hintAttribute = hint ? ` title="${escapeAttribute(hint)}"` : "";
  const text = `<strong class="${off ? "off" : ""}">${value}</strong><small>${meta}</small>`;
  const valueMarkup = picker
    ? `<button type="button" class="prop-val" data-picker="${picker}"${hintAttribute}
        >${text}</button>`
    : `<span class="prop-val"${hintAttribute}>${text}</span>`;
  return `<div class="prop" data-block="${key}">
    <span class="prop-key">${escapeHtml(title)}</span>
    ${valueMarkup}
    ${action}
  </div>`;
}

// Состав — не настройка книги, а итог структуры: его не выбирают здесь,
// его правят в другом разделе. Поэтому у строки нет поповера, а есть
// переход.
function reportContentRow() {
  const questions = configuredQuestions();
  const included = questions.filter(question => question.included_in_report);
  const review = included.filter(question => questionStatus(question) === "review");
  const withBase = included.filter(question => question.base_filter_id);
  const excluded = questions.length - included.length;
  const meta = [
    review.length ? `требуют проверки <b>${review.length}</b>` : "",
    withBase.length ? `со своей базой <b>${withBase.length}</b>` : "",
    excluded ? `исключено <b>${excluded}</b>` : "",
  ].filter(Boolean).join(" · ") || "Все вопросы массива идут в книгу";
  return reportPropRow({
    key: "content", title: "Вопросы",
    value: `${plural(included.length, "вопрос", "вопроса", "вопросов")} из ${questions.length}`,
    meta,
    action: '<button type="button" class="prop-act" data-goto="data">Выбрать вопросы</button>',
  });
}

function reportColumnsRow() {
  const banner = configuredBanners().find(item => item.id === selectedReportBannerId()) || null;
  const blocks = (banner?.blocks || []).map(block =>
    block.label || block.sources.map(bannerSourceLabel).join(" → ")
  ).join(", ");
  return reportPropRow({
    key: "banner", title: "Шапка", picker: "banner",
    value: banner ? escapeHtml(banner.name) : "Только Total",
    off: !banner,
    meta: banner
      ? `Блоков <b>${banner.blocks.length}</b> · колонок <b>${reportBannerColumnCount(banner)}</b> · ${escapeHtml(blocks)}`
      : "Одна колонка по всей выборке — без групп для сравнения",
    hint: blocks,
    action: banner
      ? `<button type="button" class="prop-act" data-edit="banner" data-id="${escapeAttribute(banner.id)}">Изменить</button>`
      : '<button type="button" class="prop-act" data-new="banner">Создать шапку</button>',
  });
}

function reportBaseRow() {
  const filter = configuredFilters().find(item => item.id === selectedReportFilterId()) || null;
  const total = activeRowCount();
  const preview = filter ? filterPreviewCache.get(filterPreviewKey(filter)) : null;
  const sample = preview
    ? `выборка <b>${preview.selected.toLocaleString("ru-RU")}</b> из ${preview.total.toLocaleString("ru-RU")}`
    : "выборка <b>считается…</b>";
  return reportPropRow({
    key: "filter", title: "Кого считаем", picker: "filter",
    value: filter ? escapeHtml(filter.name) : "Все респонденты",
    off: !filter,
    // Правило — тем же текстом, что в редакторе и statistics.txt: его строит
    // один форматтер на сервере. Пока предпросмотр не пришёл, видно число условий.
    meta: filter
      ? (preview
        ? `${escapeHtml(preview.description)} · ${sample}`
        : `${plural(countFilterConditions(filter.rule), "условие", "условия", "условий")} · ${sample}`)
      : `Все <b>${total.toLocaleString("ru-RU")}</b> респондентов`,
    hint: preview?.description || "",
    action: filter
      ? `<button type="button" class="prop-act" data-edit="filter" data-id="${escapeAttribute(filter.id)}">Изменить</button>`
      : '<button type="button" class="prop-act" data-new="filter">Задать фильтр</button>',
  });
}

function reportWeightRow(settings) {
  const calculated = settings.calculated_weight_id
    ? configuredWeights().find(item => item.id === settings.calculated_weight_id)
    : null;
  const ready = settings.weight_variable || null;
  let value = "Без веса";
  let meta = "Показатели и базы невзвешенные";
  // Без веса — две дороги: рассчитать по целям или выбрать готовый.
  let action = '<span class="prop-acts"><button type="button" class="prop-act" data-new="weight">Рассчитать</button><button type="button" class="prop-act" data-open-sheet="report-settings">Выбрать</button></span>';
  if (calculated) {
    value = escapeHtml(calculated.name);
    const bounds = calculated.lower_bound == null
      ? ""
      : ` · границы <b>${formatWeightNumber(calculated.lower_bound)}–${formatWeightNumber(calculated.upper_bound)}</b>`;
    meta = `${calculatedWeightSummary(calculated)}${bounds}`;
    action = `<button type="button" class="prop-act" data-edit="weight" data-id="${escapeAttribute(calculated.id)}">Изменить</button>`;
  } else if (ready) {
    action = '<button type="button" class="prop-act" data-open-sheet="report-settings">Настроить</button>';
    const own = (settings.wave_weights || []).length;
    value = escapeHtml(ready) + (own ? ` · свой у ${plural(own, "волны", "волн", "волн")}` : "");
    const diagnostics = readyWeightCache.get(ready)?.diagnostics;
    meta = diagnostics
      ? `Готовый из массива · эфф. база <b>${formatWeightNumber(diagnostics.effective_base)}</b> · DEFF <b>${formatWeightNumber(diagnostics.design_effect)}</b>`
      : "Готовый из массива · диагностика доступна в настройках веса";
  }
  return reportPropRow({
    key: "weight", title: "Вес", picker: "weight",
    value, off: !calculated && !ready, meta, action,
  });
}

// Листы. Основные — следствие состава: второй топлайн существует ради
// вопросов, заданных не всем. Правило то же, что на сервере
// (core/reporting/data.py): объявленный пропуск SPSS или код, помеченный
// как «не применимо». Дополнительные листы выбираются здесь же
// галочками: это вопрос «что войдёт в книгу», а не «как считать».
function reportSheetsRow(settings) {
  const partial = configuredQuestions().filter(question =>
    question.included_in_report
    && (question.missing_count > 0 || (question.not_applicable_values || []).length > 0)
  ).length;
  const extras = statToggle("charts", "Графики", settings.show_charts,
    "Лист «Графики»: распределения вопросов родными графиками Excel, связанными с ячейками")
    + statToggle("counts-sheet", "Счётчики", settings.counts_sheet,
      "Отдельный лист книги: те же строки числами ответивших, без долей и тестов")
    + statToggle("correlations", "Корреляции", settings.correlations,
      "Отдельный лист книги: связи числовых вопросов между собой, с поправкой на множественность")
    + statToggle("presentation", "PPTX", settings.presentation,
      "Презентация рядом с книгой: слайд на вопрос — Total полосами и числа по всему баннеру со значимостью");
  return `<div class="prop prop-sheets" data-block="sheets">
    <span class="prop-key">Листы</span>
    <span class="prop-val">
      <strong>Содержание и топлайн${partial ? " · топлайн по ответившим" : ""}</strong>
      <small>${partial
        ? `По ответившим — для <b>${plural(partial, "вопроса", "вопросов", "вопросов")}</b>, заданных не всем`
        : "Все вопросы заданы всем — листа «по ответившим» не будет"}</small>
      <span class="prop-opts" aria-label="Дополнительные листы">${extras}</span>
    </span>
  </div>`;
}

// Показатели — не строка. У свойств книги значение одно («этот баннер»,
// «этот фильтр»), а здесь их два десятка. С 10 октября у них своя
// вкладка во всю ширину панели: группы стоят открытыми в две колонки, и
// каждый переключатель виден без раскрытия (уточнение решения 038).
function statSegment(name, options, value, label = "") {
  const aria = label ? ` aria-label="${escapeAttribute(label)}"` : "";
  return `<span class="seg" role="radiogroup"${aria}>${options.map(option => `
    <button type="button" role="radio" data-stat="${name}" data-value="${escapeAttribute(option.value)}"
      aria-checked="${option.value === value}" class="${option.value === value ? "on" : ""}">${escapeHtml(option.label)}</button>`).join("")}</span>`;
}

function statToggle(name, label, checked, title = "") {
  return `<button type="button" class="opt ${checked ? "on" : ""}" data-stat="${name}"
    data-value="${checked ? "off" : "on"}" aria-pressed="${checked}" title="${escapeAttribute(title)}">
    <span class="opt-mark" aria-hidden="true"></span>${escapeHtml(label)}</button>`;
}

function statGroup(key, title, body) {
  return `<section class="sf-group" data-stat-group="${key}">
    <h4 class="sf-cap">${title}</h4>
    ${body}
  </section>`;
}

function reportMetricsTab(settings) {
  // Схема сравнения — это два поля сразу: считать ли подгруппы и с кем.
  // Раздельно они давали выключенный селект рядом с выключенным флажком.
  const scheme = !settings.compare_to_total
    ? "off"
    : settings.compare_target === "total" ? "total" : "rest";
  const waveQuestion = configuredQuestions().find(question => question.role === "wave");
  const waveVariable = waveQuestion
    ? currentProject.inspection.variables
      .find(variable => variable.name === waveQuestion.source_variables?.[0])
    : null;
  const waveOptions = (waveVariable?.value_labels || []).map(item => {
    const value = JSON.stringify(item.value);
    const selected = String(item.value) === String(settings.wave_control_value) ? "selected" : "";
    return `<option value="${escapeAttribute(value)}" ${selected}>${escapeHtml(item.label)}</option>`;
  }).join("");
  const profile = currentOutputProfile(settings);
  // Строка формы: подпись слева, выбор справа.
  const row = (label, controls, title = "") =>
    `<div class="sf-row"${title ? ` title="${escapeAttribute(title)}"` : ""}><span class="sf-label">${label}</span><div class="sf-controls">${controls}</div></div>`;
  const totalWarning = scheme === "total"
    ? '<p class="stat-hint warning-hint">Total включает саму подгруппу: выборки пересекаются, различия занижаются.</p>'
    : "";
  // Пока значимость не считается, её подробности не нужны: остаётся
  // только выбор схемы. Проверки — три независимые галочки одной строкой,
  // оба уровня доверия — тоже одной: это одна мысль «насколько строго».
  const significance = row("Сравнение", statSegment("scheme", [
    { value: "off", label: "Не считать" },
    { value: "rest", label: "С остатком" },
    { value: "total", label: "С Total" },
  ], scheme))
    + (totalWarning ? row("", totalWarning) : "")
    + (scheme === "off" ? "" : row("Проверки",
      statToggle("pairwise", "Попарные внутри блока", settings.compare_pairwise,
        "Каждая колонка блока сравнивается с каждой; результат — буквами в ячейке")
      + statToggle("bonferroni", "Bonferroni", settings.bonferroni,
        "Корректирует alpha на число сравнений внутри блока")
      + statToggle("overall", "Общие тесты", settings.overall_tests,
        "Хи-квадрат для распределений и Welch ANOVA для средних по каждому блоку баннера"))
    + row("Уровень доверия", `<label class="stat-number"><input id="stat-confidence" aria-label="Уровень доверия, процентов" type="number" min="0.1" max="99.9" step="0.1" value="${Number((settings.confidence_level * 100).toFixed(4))}" /><span>%</span></label>`
      + '<span class="sf-sub">второй</span>'
      + statSegment("secondary", [
        { value: "", label: "Нет" },
        { value: "0.9", label: "90%" },
        { value: "0.8", label: "80%" },
      ], String(settings.secondary_confidence_level ?? ""), "Второй уровень доверия"),
    "Второй уровень отмечает более слабые различия строчной буквой")
    + row("Малая база", `<label class="stat-number">меньше<input id="stat-minimum-base" type="number" min="1" max="100000" value="${settings.minimum_base}" /></label>`,
      "Колонки с базой меньше порога не тестируются и приглушаются")
    + (waveQuestion ? row("Волны", statSegment("wave", [
      { value: "none", label: "Не сравнивать" },
      { value: "previous", label: "С предыдущей" },
      { value: "control", label: "С контрольной" },
    ], settings.wave_comparison)
      + (settings.wave_comparison === "control"
        ? `<label class="stat-number"><select id="stat-wave-control" aria-label="Контрольная волна">${waveOptions}</select></label>`
        : "")) : ""));
  const format = row("Знаков у долей", statSegment("percent-decimals", ["0", "1", "2"].map(value => ({ value, label: value })), String(settings.percent_decimals), "Знаков у долей")
    + '<span class="sf-sub">у средних</span>'
    + statSegment("mean-decimals", ["0", "1", "2", "3"].map(value => ({ value, label: value })), String(settings.mean_decimals), "Знаков у средних"),
  "Знаков после запятой у процентов и у средних и других показателей");
  const rows = row("Набор", statSegment("profile", Object.entries(outputProfiles).map(([value, item]) => ({ value, label: item.label })), profile)
      + (profile === "custom" ? '<span class="stat-custom">свой набор</span>' : ""))
    + row("Шкалы", scaleMetricOptions.map(option => statToggle(`scale:${option.value}`, scaleMetricLabel(option, settings.scale_box), settings.scale_metrics.includes(option.value))).join("")
      + '<span class="sf-sub">Top / Bottom</span>'
      + statSegment("scale-box", ["1", "2", "3"].map(value => ({ value, label: value })), String(settings.scale_box), "Сколько кодов в Top и Bottom"),
    "Сколько крайних кодов шкалы входит в Top и Bottom")
    + row("Числовые", numericMetricOptions.map(option => statToggle(`numeric:${option.value}`, option.label, settings.numeric_metrics.includes(option.value))).join(""))
    + row("Ранжирование", rankingMetricOptions.map(option => statToggle(`ranking:${option.value}`, option.label, settings.ranking_metrics.includes(option.value))).join(""));
  const extras = row("Под долями",
      statToggle("counts", "N", settings.show_counts,
        "Под каждой строкой долей — сколько человек дали этот ответ")
      + statToggle("row-percents", "% по строке", settings.row_percents,
        "Под долей — какая часть давших ответ приходится на колонку; в Total 100")
      + statToggle("table-percents", "% от общего", settings.table_percents,
        "Под долей — доля давших ответ и попавших в колонку от всей базы вопроса"))
    + row("Примечания",
      statToggle("pvalues", "p-value", settings.show_p_values,
        "Полный протокол теста в примечании к ячейке; книга заметно тяжелее")
      + statToggle("skip-reasons", "Причины пропуска", settings.note_skip_reasons,
        "Только у ячеек, где тест не выполнялся: почему. Легче полного протокола"));
  return `<div class="task-intro"><h2>Показатели и оформление</h2><p>Настройки действуют на выбранный отчёт. Изменения сохраняются кнопкой «Применить».</p></div><div class="rep-metrics" id="stat-panel">
    <div class="rep-metrics-col">
      ${statGroup("significance", "Значимость различий", significance)}
      ${statGroup("format", "Формат чисел", format)}
    </div>
    <div class="rep-metrics-col">
      ${statGroup("rows", "Строки в таблицах", `${rows}<p class="stat-hint muted">База выводится всегда, NPS и CSAT — полностью.</p>`)}
      <details class="task-details"><summary>Дополнительные показатели и примечания</summary>${statGroup("extras", "Рядом с долями", extras)}</details>
      <details class="task-details"><summary>Дополнительные файлы и листы</summary>${reportSheetsRow(settings)}</details>
    </div>
  </div>${reportApplyBar()}`;
}

// Вкладка «Веса, баннеры, фильтры»: слева свойства книги строками, справа
// прежние сборки — что из этих настроек уже выходило.
function reportSetupTab(settings) {
  return `<div class="task-intro"><h2>Подготовка отчёта</h2><p>Проверьте вопросы, выберите шапку и настройте показатели. Фильтр и вес — при необходимости.</p></div><div class="rep-steps" aria-label="Порядок подготовки"><button type="button" data-goto="data"><b>1</b> Проверить данные</button><button type="button" data-report-go="banners"><b>2</b> Выбрать шапку</button><button type="button" data-report-go="metrics"><b>3</b> Настроить показатели</button><button type="button" data-report-go="preview"><b>4</b> Проверить результат</button></div><div class="rep-setup">
    <section class="col rep-props" aria-label="Что войдёт в книгу">
      ${[
        reportContentRow(),
        reportColumnsRow(),
        reportBaseRow(),
        reportWeightRow(settings),
      ].join("")}
    </section>
  </div>`;
}

// Выбранная вкладка помнится в браузере: аналитик обычно настраивает
// одно, а потом долго правит другое.
const REPORT_TAB_KEY = "sav-analytics:report-tab";
const REPORT_TABS = ["setup", "banners", "filters", "weights", "metrics", "preview"];
let reportTab = "setup";
try {
  const saved = localStorage.getItem(REPORT_TAB_KEY);
  if (REPORT_TABS.includes(saved)) reportTab = saved;
} catch {
  // Без хранилища вкладка открывается первой.
}

function setReportTab(tab) {
  if (!REPORT_TABS.includes(tab)) return false;
  if (tab === reportTab) return true;
  if (tab !== reportTab && !confirmDiscard(openInspectorPanel())) return false;
  reportTab = tab;
  try {
    localStorage.setItem(REPORT_TAB_KEY, reportTab);
  } catch {
    // см. выше
  }
  // Редактор баннера, фильтра или веса относится к первой вкладке.
  closeAllInspectors();
  renderReportBlocks();
  if (reportTab === "setup") void loadReportPreflight();
  writeRoute();
  return true;
}

document.querySelector("#report-tabs").addEventListener("click", event => {
  const tab = event.target.closest("[data-report-tab]");
  if (!tab) return;
  if (currentView !== "reports") setView("reports");
  if (currentView === "reports" && tab.dataset.reportTab !== reportTab) setReportTab(tab.dataset.reportTab);
});

document.querySelector("#report-tabs").addEventListener("keydown", event => {
  if (!["ArrowUp", "ArrowDown", "Home", "End"].includes(event.key)) return;
  const buttons = [...event.currentTarget.querySelectorAll("[data-report-tab]")];
  const index = buttons.indexOf(event.target);
  if (index < 0) return;
  event.preventDefault();
  const next = event.key === "Home" ? 0 : event.key === "End" ? buttons.length - 1
    : (index + (event.key === "ArrowDown" ? 1 : -1) + buttons.length) % buttons.length;
  if (currentView !== "reports") setView("reports");
  if (currentView !== "reports") return;
  if (setReportTab(buttons[next].dataset.reportTab)) buttons[next].focus();
});

function renderReportTabs() {
  document.querySelectorAll("#report-tabs [data-report-tab]").forEach(button => {
    const active = currentView === "reports" && button.dataset.reportTab === reportTab;
    button.classList.toggle("on", active);
    button.setAttribute("aria-selected", String(active));
    if (active) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
    button.tabIndex = active || (currentView !== "reports" && button.dataset.reportTab === "setup") ? 0 : -1;
  });
  syncReportNavigation();
}

function renderReportBlocks() {
  const container = document.querySelector("#entity-list");
  const settings = reportEditingSettings();
  container.className = `entity-list report-blocks report-tab-${reportTab}`;
  container.setAttribute("role", "tabpanel");
  container.setAttribute("aria-labelledby", `report-tab-${reportTab}`);
  document.querySelector(".canvas").dataset.reportTask = reportTab;
  renderReportTabs();
  if (reportTab === "metrics") {
    container.innerHTML = reportMetricsTab(settings);
  } else if (reportTab === "setup") {
    container.innerHTML = reportSetupTab(settings);
  } else if (reportTab === "preview") {
    container.innerHTML = reportPreviewTab();
  } else {
    container.innerHTML = reportEntitiesTab(reportTab);
  }
  restoreReportDetails();
  const activeBanner = configuredBanners().find(item => item.id === selectedReportBannerId());
  const included = configuredQuestions().filter(question => question.included_in_report).length;
  const columns = activeBanner ? reportBannerColumnCount(activeBanner) : 1;
  document.querySelector("#report-revision").textContent =
    `${plural(included, "вопрос", "вопроса", "вопросов")} · ${plural(columns, "колонка", "колонки", "колонок")}`;
  renderBookSwitch();
  // Презентация собирается вместе с книгой, только если она включена.
  document.querySelector("#launch-presentation").hidden = !settings.presentation;
  const filters = configuredFilters();
  if (reportTab === "filters" && filters.length) void hydrateFilterCards(filters);
}

// Разбор готового веса нужен блоку так же, как листу настроек: аналитик
// должен видеть эффективную базу до сборки, а не после отказа.
async function hydrateReadyWeight(variable) {
  if (readyWeightCache.has(variable)) return;
  const projectId = currentProject.id;
  try {
    const assessment = await api(
      `/api/projects/${projectId}/weights/ready/${encodeURIComponent(variable)}/diagnostics`
    );
    readyWeightCache.set(variable, assessment);
  } catch {
    readyWeightCache.set(variable, null);
  }
  if (currentProject?.id === projectId && currentView === "reports") renderReportBlocks();
}

// Настройки отчёта пишутся целиком: endpoint принимает полный набор,
// поэтому любой переключатель отправляет текущие значения с одной
// заменённой парой. Так же поступает и лист выбора веса.
function reportSettingsPayload(settings) {
  return {
    compare_to_total: settings.compare_to_total,
    compare_target: settings.compare_target,
    compare_pairwise: settings.compare_pairwise,
    confidence_level: settings.confidence_level,
    bonferroni: settings.bonferroni,
    show_p_values: settings.show_p_values,
    note_skip_reasons: Boolean(settings.note_skip_reasons),
    minimum_base: settings.minimum_base,
    weight_variable: settings.weight_variable || null,
    calculated_weight_id: settings.calculated_weight_id || null,
    wave_comparison: settings.wave_comparison,
    wave_control_value: settings.wave_comparison === "control"
      ? settings.wave_control_value
      : null,
    scale_metrics: settings.scale_metrics,
    ranking_metrics: settings.ranking_metrics,
    numeric_metrics: settings.numeric_metrics,
    percent_decimals: settings.percent_decimals,
    mean_decimals: settings.mean_decimals,
    scale_box: settings.scale_box,
    show_counts: settings.show_counts,
    row_percents: settings.row_percents,
    table_percents: settings.table_percents,
    show_charts: settings.show_charts,
    secondary_confidence_level: settings.secondary_confidence_level ?? null,
    overall_tests: settings.overall_tests,
    correlations: settings.correlations,
    counts_sheet: settings.counts_sheet,
    presentation: settings.presentation,
    wave_weights: settings.weight_variable ? settings.wave_weights || [] : [],
  };
}

// Правки настроек идут строго по очереди. Запрос несёт настройки целиком,
// собранные из currentProject: два быстрых щелчка отправляли второй запрос
// с ещё не сохранённым первым значением, а ответ первого, пришедший позже,
// перерисовывал экран прежним состоянием (Top-2 после выбора Top-3).
let reportSettingsQueue = Promise.resolve();

function patchReportSettings(partial, options = {}) {
  const run = reportSettingsQueue.then(() => sendReportSettings(partial, options));
  reportSettingsQueue = run.catch(() => {});
  return run;
}

async function sendReportSettings(partial, { toast = null } = {}) {
  const payload = reportSettingsPayload({ ...configuredReportSettings(), ...partial });
  currentProject = await api(`/api/projects/${currentProject.id}/report-settings`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  renderProject();
  if (currentView === "reports") void loadReportPreflight();
  if (toast) showToast(toast);
  return currentProject;
}

// Первая волна в списке — значение по умолчанию: контрольное сравнение без
// выбранной волны сервер не примет.
function firstWaveValue() {
  const waveQuestion = configuredQuestions().find(question => question.role === "wave");
  const variable = waveQuestion
    ? currentProject.inspection.variables
      .find(item => item.name === waveQuestion.source_variables?.[0])
    : null;
  return variable?.value_labels?.[0]?.value ?? null;
}

function statPatch(name, value) {
  if (name === "scheme") {
    return value === "off"
      ? { compare_to_total: false }
      : { compare_to_total: true, compare_target: value };
  }
  if (name === "confidence") return { confidence_level: Number(value) };
  if (name === "secondary") return { secondary_confidence_level: value ? Number(value) : null };
  if (name === "overall") return { overall_tests: value === "on" };
  if (name === "correlations") return { correlations: value === "on" };
  if (name === "counts-sheet") return { counts_sheet: value === "on" };
  if (name === "presentation") return { presentation: value === "on" };
  if (name === "pairwise") return { compare_pairwise: value === "on" };
  if (name === "bonferroni") return { bonferroni: value === "on" };
  if (name === "pvalues") return { show_p_values: value === "on" };
  if (name === "skip-reasons") return { note_skip_reasons: value === "on" };
  if (name === "profile") return { ...outputProfiles[value].settings };
  if (name === "percent-decimals") return { percent_decimals: Number(value) };
  if (name === "mean-decimals") return { mean_decimals: Number(value) };
  if (name === "scale-box") return { scale_box: Number(value) };
  if (name === "counts") return { show_counts: value === "on" };
  if (name === "row-percents") return { row_percents: value === "on" };
  if (name === "table-percents") return { table_percents: value === "on" };
  if (name === "charts") return { show_charts: value === "on" };
  if (name.startsWith("scale:") || name.startsWith("numeric:") || name.startsWith("ranking:")) {
    const [group, metric] = name.split(":");
    const key = `${group}_metrics`;
    const options = group === "ranking" ? rankingMetricOptions : group === "scale" ? scaleMetricOptions : numericMetricOptions;
    const chosen = new Set(reportEditingSettings()[key]);
    if (value === "on") chosen.add(metric);
    else chosen.delete(metric);
    if (!chosen.size) {
      alert(group === "scale"
        ? "Оставьте для шкал хотя бы один показатель."
        : "Оставьте для числовых вопросов хотя бы один показатель.");
      return null;
    }
    return { [key]: options.map(option => option.value).filter(item => chosen.has(item)) };
  }
  if (name === "wave") {
    return value === "control"
      ? {
        wave_comparison: "control",
        wave_control_value: reportEditingSettings().wave_control_value ?? firstWaveValue(),
      }
      : { wave_comparison: value };
  }
  return {};
}

function flashSaved() {
  const badge = document.querySelector("#stat-saved");
  if (!badge) return;
  badge.hidden = false;
  window.clearTimeout(flashSaved.timer);
  flashSaved.timer = window.setTimeout(() => {
    const current = document.querySelector("#stat-saved");
    if (current) current.hidden = true;
  }, 1800);
}

async function applyStatSetting(partial) {
  stageReportSettings(partial);
}

document.querySelector("#entity-list").addEventListener("change", event => {
  const confidence = event.target.closest("#stat-confidence");
  if (confidence) {
    if (confidence.reportValidity()) void applyStatSetting({ confidence_level: Number(confidence.value) / 100 });
    return;
  }
  const base = event.target.closest("#stat-minimum-base");
  if (base) {
    const value = Math.min(100000, Math.max(1, Math.round(Number(base.value) || 30)));
    void applyStatSetting({ minimum_base: value });
    return;
  }
  const wave = event.target.closest("#stat-wave-control");
  if (wave) void applyStatSetting({ wave_control_value: JSON.parse(wave.value) });
});

/* ---------------- Вес отчёта: выбор, объявление и диагностика ---------------- */

// Роль берётся из конфигурации: её меняет аналитик, а `inspection` хранит
// первичное автоопределение и после ручной правки устаревает.
function questionByVariable(name) {
  return configuredQuestions().find(question => (question.source_variables || []).includes(name));
}

function declaredWeightVariables() {
  return currentProject.inspection.variables.filter(
    variable => questionByVariable(variable.name)?.role === "weight"
  );
}

// Кандидаты на объявление весом: числовые переменные, не объявленные весом.
// Составные вопросы не предлагаются — весом может быть одиночная переменная.
function weightCandidates() {
  return currentProject.inspection.variables.filter(variable => {
    if (variable.storage_type !== "numeric") return false;
    const question = questionByVariable(variable.name);
    return question && question.role !== "weight" && question.source_variables.length === 1;
  });
}

// Список весов и разбор выбранного перерисовываются отдельно от остальной
// формы: объявление веса не должно сбрасывать уже введённые настройки отчёта.
function renderReportWeightSelect(selectedWeight) {
  // В списке только объявленные весом переменные: роль — необходимое условие
  // выбора, а не подсказка. Любая другая числовая переменная становится весом
  // отдельным действием, меняющим роль в структуре.
  const declared = declaredWeightVariables();
  const readyOptions = declared
    .map(variable => `<option value="ready:${escapeAttribute(variable.name)}" ${selectedWeight === `ready:${variable.name}` ? "selected" : ""}>Готовый: ${escapeHtml(variable.name)} — ${escapeHtml(variable.label)}</option>`)
    .join("");
  // Проект, сохранённый до появления проверки, мог остаться с непригодным
  // весом. Прятать его нельзя: настройка молча разошлась бы с тем, что видно.
  const stale = selectedWeight.startsWith("ready:") ? selectedWeight.slice(6) : "";
  const staleOption = stale && !declared.some(variable => variable.name === stale)
    ? `<option value="ready:${escapeAttribute(stale)}" selected>Готовый: ${escapeHtml(stale)} — не объявлена весом</option>`
    : "";
  const calculatedOptions = configuredWeights()
    .map(weight => `<option value="calculated:${weight.id}" ${selectedWeight === `calculated:${weight.id}` ? "selected" : ""}>Рассчитанный: ${escapeHtml(weight.name)}</option>`)
    .join("");
  document.querySelector("#report-weight").innerHTML =
    '<option value="">Без веса</option>' + staleOption + readyOptions + calculatedOptions;
  document.querySelector("#report-weight-help").textContent = declared.length
    ? `Объявлено весом переменных: ${declared.length}`
    : "Ни одна переменная не объявлена весом.";
  renderWeightCandidates();
  renderWaveWeights();
  loadReportWeightDiagnostics();
}

// Свой готовый вес у волны — рядом с готовым весом отчёта и только при двух
// и более волнах. В списке те же объявленные весом переменные, что выше.
function renderWaveWeights() {
  const box = document.querySelector("#report-wave-weights");
  const rows = document.querySelector("#report-wave-weights-rows");
  const selection = document.querySelector("#report-weight").value;
  const waves = projectWaveValues();
  if (!selection.startsWith("ready:") || waves.length < 2) {
    box.hidden = true;
    rows.innerHTML = "";
    return;
  }
  const main = selection.slice(6);
  const settings = configuredReportSettings();
  // Сохранённые свои веса относятся к сохранённому весу отчёта: при смене
  // общего веса список начинается заново.
  const saved = settings.weight_variable === main ? settings.wave_weights || [] : [];
  const others = declaredWeightVariables().filter(variable => variable.name !== main);
  rows.innerHTML = waves.map(wave => {
    const own = saved.find(item => String(item.wave) === String(wave.value))?.variable || "";
    const options = `<option value="">Как у отчёта — ${escapeHtml(main)}</option>` + others
      .map(variable => `<option value="${escapeAttribute(variable.name)}" ${variable.name === own ? "selected" : ""}>${escapeHtml(variable.name)} — ${escapeHtml(variable.label)}</option>`)
      .join("");
    return `<label class="f wave-weight-row"><span>${escapeHtml(wave.label)}</span><select data-wave="${escapeAttribute(String(wave.value))}">${options}</select></label>`;
  }).join("") + (others.length ? "" : `<p class="muted">Другой переменной с ролью «Вес» нет. Объявите весом вес волны — он появится здесь.</p>`);
  box.hidden = false;
}

function waveWeightsPayload() {
  if (document.querySelector("#report-wave-weights").hidden) return [];
  return [...document.querySelectorAll("#report-wave-weights-rows select[data-wave]")]
    .filter(select => select.value)
    .map(select => {
      const number = Number(select.dataset.wave);
      return { wave: Number.isNaN(number) ? select.dataset.wave : number, variable: select.value };
    });
}

function renderWeightCandidates() {
  const select = document.querySelector("#report-weight-candidate");
  const candidates = weightCandidates();
  select.innerHTML = candidates
    .map(variable => `<option value="${escapeAttribute(variable.name)}">${escapeHtml(variable.name)} — ${escapeHtml(variable.label)}</option>`)
    .join("");
  const declareBlock = document.querySelector("#report-weight-declare");
  declareBlock.hidden = candidates.length === 0;
}

async function declareSelectedWeight() {
  const button = document.querySelector("#report-weight-declare-button");
  const errorBox = document.querySelector("#report-settings-error");
  const variable = document.querySelector("#report-weight-candidate").value;
  const question = variable ? questionByVariable(variable) : null;
  if (!question) return;
  errorBox.hidden = true;
  setBusy(button, true, "Объявляем…");
  try {
    currentProject = await api(
      `/api/projects/${currentProject.id}/questions/${encodeURIComponent(question.code)}`,
      {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ role: "weight" }),
      }
    );
    renderProject();
    // Объявление — половина действия: аналитик хотел этот вес, поэтому он сразу
    // выбирается, а рядом показывается разбор распределения.
    document.querySelector("#report-weight-declare").open = false;
    renderReportWeightSelect(`ready:${variable}`);
    showToast(`${variable} объявлена весом`);
  } catch (error) {
    showError(errorBox, error);
  } finally {
    setBusy(button, false, "Объявить весом");
  }
}

// Разбор распределения показывается до применения веса, а не после отказа
// сборки: `requirements.md` §8 требует именно этого порядка.
let weightDiagnosticsRequest = 0;

async function loadReportWeightDiagnostics() {
  const request = ++weightDiagnosticsRequest;
  const container = document.querySelector("#report-weight-diagnostics");
  const saveButton = document.querySelector("#save-report-settings");
  const selection = document.querySelector("#report-weight").value;
  if (!selection.startsWith("ready:")) {
    container.hidden = true;
    container.innerHTML = "";
    saveButton.disabled = false;
    return;
  }
  const variable = selection.slice(6);
  container.hidden = false;
  container.innerHTML = '<p class="muted">Считаем распределение веса…</p>';
  try {
    // Волны со своим весом этот вес не взвешивает: разбор идёт без них.
    const own = waveWeightsPayload().map(item => `own_wave=${encodeURIComponent(item.wave)}`).join("&");
    const assessment = await api(
      `/api/projects/${currentProject.id}/weights/ready/${encodeURIComponent(variable)}/diagnostics${own ? `?${own}` : ""}`
    );
    // Устаревший ответ — после него уже ушёл запрос с другим весом или
    // другим набором волн со своим весом.
    if (request !== weightDiagnosticsRequest) return;
    container.innerHTML = renderWeightAssessment(assessment);
    saveButton.disabled = !assessment.usable;
  } catch (error) {
    container.innerHTML = `<p class="error">${escapeHtml(error.message)}</p>`;
    saveButton.disabled = false;
  }
}

function renderWeightAssessment(assessment) {
  const verdict = assessment.usable
    ? '<p class="weight-ok">Вес пригоден.</p>'
    : assessment.problems
      .map(problem => `<p class="error">${escapeHtml(problem.message)}</p>`)
      .join("");
  const notes = (assessment.notes || [])
    .map(note => `<p class="muted">${escapeHtml(note)}</p>`)
    .join("");
  const diagnostics = assessment.diagnostics;
  if (!diagnostics) return verdict + notes;
  const metrics = [
    [diagnostics.minimum, "Минимум"], [diagnostics.maximum, "Максимум"],
    [diagnostics.mean, "Среднее"], [diagnostics.extreme_share_percent, "Экстремальных, %"],
    [diagnostics.effective_base, "Эффективная база"], [diagnostics.design_effect, "Design effect"],
  ];
  const grid = `<dl class="diag-grid">${metrics.map(([value, label]) => `<div><dt>${escapeHtml(label)}</dt><dd class="${assessment.usable && label === "Эффективная база" ? "ok" : ""}">${formatWeightNumber(value)}</dd></div>`).join("")}</dl>`;
  return verdict + `<details class="task-details"><summary>Диагностика веса</summary>${grid}${notes}</details>`;
}

/* ---------------- Вес отчёта: поля ---------------- */

document.querySelector("#report-weight").addEventListener("change", () => {
  renderWaveWeights();
  loadReportWeightDiagnostics();
});
// Свой вес у волны меняет строки, которые взвешивает вес отчёта.
document.querySelector("#report-wave-weights-rows").addEventListener("change", loadReportWeightDiagnostics);
document.querySelector("#report-weight-declare-button").addEventListener("click", declareSelectedWeight);
