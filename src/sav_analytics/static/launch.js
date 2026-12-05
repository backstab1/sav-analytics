/* Выгрузка отчёта: проверка перед сборкой и история запусков. Классический скрипт после app.js (см. решение 016): пользуется
   его состоянием, а app.js вызывает эти функции только после запуска. */

/* ---------------- Кнопки выгрузки ---------------- */

const DOWNLOAD_LABELS = { topline: "Excel", statistics: "statistics.txt", presentation: "PPTX" };
const REPORT_DOWNLOADS = "#download-report, #download-statistics, #launch-presentation";
const REPORT_BUTTONS = `${REPORT_DOWNLOADS}, #launch-all-books`;

// Ссылки на файлы сборки в одном порядке везде: книга, аудит, презентация.
function downloadLinks(downloads, separator, className = "") {
  const attribute = className ? ` class="${className}"` : "";
  return Object.keys(DOWNLOAD_LABELS)
    .filter(kind => downloads[kind])
    .map(kind => `<a href="${escapeAttribute(downloads[kind])}"${attribute}>${DOWNLOAD_LABELS[kind]}</a>`)
    .join(separator);
}

document.querySelectorAll(REPORT_DOWNLOADS)
  .forEach(link => {
    link.dataset.defaultLabel = link.textContent;
    link.addEventListener("click", downloadPreparedReport);
  });

/* ---------------- Задание сборки: запомнить, продолжить после перезагрузки, скачать ---------------- */

const REPORT_JOB_KEY = "sav-analytics:report-job";
let reportFeedbackTimer;

function rememberReportJob(result, { projectId, book }) {
  if (!result?.job_id || !["queued", "running"].includes(result.status)) return;
  try {
    sessionStorage.setItem(REPORT_JOB_KEY, JSON.stringify({
      project: projectId, job: result.job_id, book,
    }));
  } catch {
    // Без хранилища сборка просто не восстановится после перезагрузки.
  }
}

function forgetReportJob() {
  try {
    sessionStorage.removeItem(REPORT_JOB_KEY);
  } catch {
    // см. rememberReportJob
  }
}

async function resumeReportJob() {
  let saved = null;
  try {
    saved = JSON.parse(sessionStorage.getItem(REPORT_JOB_KEY) || "null");
  } catch {
    saved = null;
  }
  if (!saved || !currentProject || saved.project !== currentProject.id) return;
  const { status, progress } = reportFeedbackParts();
  progress.hidden = true;
  status.classList.remove("error");
  const projectId = currentProject.id;
  const bookLabel = saved.book ? `Книга «${saved.book}»: ` : "";
  let result;
  try {
    do {
      const response = await fetch(`/api/projects/${projectId}/reports/jobs/${saved.job}`);
      if (!response.ok) {
        // Задание знает только процесс сервера: после его перезапуска номера нет.
        forgetReportJob();
        status.textContent = "Сборка, начатая до перезагрузки, не найдена — запустите её заново.";
        return;
      }
      result = await response.json();
      if (currentProject?.id !== projectId) return;
      if (result.status === "queued" || result.status === "running") {
        status.textContent = `${bookLabel}сборка продолжается: ${result.stage} · ${result.progress || 0}%`;
        await new Promise(resolve => window.setTimeout(resolve, 700));
      }
    } while (result.status === "queued" || result.status === "running");
  } catch {
    return;
  }
  forgetReportJob();
  if (result.status === "failed") {
    status.textContent = result.error || "Сборка, начатая до перезагрузки, не удалась.";
    status.classList.add("error");
    return;
  }
  const links = downloadLinks(result.downloads || {}, " · ", "report-ready-link");
  status.innerHTML = `${escapeHtml(bookLabel)}отчёт, собиравшийся до перезагрузки, готов: ${links}`;
}

// Панель под шапкой: статус, полоса прогресса и список находок. Элементы
// создаются при первой сборке и дальше переиспользуются.
function reportFeedbackParts() {
  window.clearTimeout(reportFeedbackTimer);
  const feedback = document.querySelector("#report-feedback");
  feedback.hidden = false;
  let status = document.querySelector("#report-status");
  if (!status) {
    status = document.createElement("span");
    status.id = "report-status";
    status.className = "report-status";
    status.setAttribute("role", "status");
    feedback.append(status);
  }
  let progress = document.querySelector("#report-progress");
  if (!progress) {
    progress = document.createElement("progress");
    progress.id = "report-progress";
    progress.className = "report-progress";
    progress.max = 100;
    feedback.append(progress);
  }
  let findings = document.querySelector("#report-findings");
  if (!findings) {
    findings = document.createElement("ul");
    findings.id = "report-findings";
    findings.className = "report-findings";
    feedback.append(findings);
  }
  return { feedback, status, progress, findings };
}

async function downloadPreparedReport(event) {
  event.preventDefault();
  if (reportDraftIsDirty()) {
    showToast("Примените или отмените изменения перед сборкой отчёта");
    return;
  }
  const link = event.currentTarget;
  if (!currentProject || link.getAttribute("aria-disabled") === "true") return;
  const context = {
    projectId: currentProject.id,
    generation: ProjectState.generation,
    bookId: currentProject.configuration.active_report_id,
    revision: currentProject.configuration.revision,
    book: activeReportBook()?.name || "Отчёт",
  };
  const sameProject = () => context.generation === ProjectState.generation;
  const sameSettings = () => sameProject()
    && currentProject?.configuration.active_report_id === context.bookId
    && currentProject?.configuration.revision === context.revision
    && !reportDraftIsDirty();
  const base = `/api/projects/${context.projectId}/reports`;
  const bookQuery = context.bookId ? `?book_id=${encodeURIComponent(context.bookId)}` : "";
  const headers = { "If-Match": String(context.revision) };
  const bookLabel = `Книга «${context.book}»`;
  const downloadKind = link.dataset.reportKind
    || (link.id === "download-statistics" ? "statistics" : "topline");
  const downloads = [...document.querySelectorAll(REPORT_BUTTONS)];
  const { feedback, status, progress, findings } = reportFeedbackParts();
  findings.innerHTML = "";
  findings.hidden = true;
  progress.hidden = false;
  progress.value = 0;
  downloads.forEach(item => item.setAttribute("aria-disabled", "true"));
  link.textContent = "Формируется…";
  status.textContent = `${bookLabel}: проверяем настройки…`;
  status.classList.remove("error");
  let keepOpen = false;
  try {
    const preflight = await api(`${base}/preflight${bookQuery}`, { headers });
    if (!sameSettings()) {
      throw new Error("Книга или настройки изменились. Запустите выгрузку заново.");
    }
    keepOpen = renderPreflightFindings(findings, preflight);
    if (!preflight.can_prepare) {
      throw new Error("Отчёт не сформирован: сначала исправьте ошибки настройки.");
    }
    status.textContent = `${bookLabel}: готовим файлы…`;
    // Сервер повторно сверяет If-Match и книгу: другая вкладка может изменить
    // проект после предпроверки, даже если на этом экране ничего не менялось.
    let result = await api(`${base}/prepare${bookQuery}`, { method: "POST", headers });
    // Запущенное задание уже держит неизменяемый снимок. Смена книги больше
    // не меняет ни расчёт, ни ссылку на артефакт.
    rememberReportJob(result, context);
    while (result.status === "queued" || result.status === "running") {
      if (sameProject()) {
        progress.value = result.progress || 0;
        status.textContent = `${bookLabel}: ${result.stage} · ${result.progress || 0}%`;
      }
      await new Promise(resolve => window.setTimeout(resolve, 500));
      result = await api(`${base}/jobs/${result.job_id}`);
    }
    forgetReportJob();
    if (result.status === "failed") {
      throw new Error(result.error || "Не удалось сформировать отчёт.");
    }
    const preparedUrl = result.downloads?.[downloadKind];
    if (!preparedUrl) {
      throw new Error("Сервер не вернул ссылку на подготовленный отчёт.");
    }
    const preparedLink = document.createElement("a");
    preparedLink.href = preparedUrl;
    document.body.append(preparedLink);
    preparedLink.click();
    preparedLink.remove();
    if (sameProject()) {
      progress.value = 100;
      status.textContent = result.cached
        ? `${bookLabel}: скачиваем готовый файл.`
        : `${bookLabel}: отчёт сформирован, файл скачивается.`;
    } else {
      showToast(`${bookLabel}: файл скачивается`);
    }
  } catch (error) {
    if (sameProject()) {
      status.textContent = `${bookLabel}: ${error.message}`;
      status.classList.add("error");
      keepOpen = true;
    } else {
      showToast(`${bookLabel}: ${error.message}`);
    }
  } finally {
    downloads.forEach(item => item.setAttribute("aria-disabled", "false"));
    link.textContent = link.dataset.defaultLabel;
    progress.hidden = true;
    if (!keepOpen) {
      if (sameProject()) reportFeedbackTimer = window.setTimeout(() => { feedback.hidden = true; }, 3500);
      else feedback.hidden = true;
    }
  }
}

// Возвращает true, если есть что читать и панель не надо закрывать по таймеру.
function renderPreflightFindings(container, preflight) {
  const rows = [
    ...(preflight.errors || []).map(item => ({ item, kind: "error" })),
    ...(preflight.warnings || []).map(item => ({ item, kind: "warning" })),
  ];
  container.hidden = rows.length === 0;
  container.innerHTML = rows.map(({ item, kind }) => {
    const label = kind === "error" ? "Ошибка" : "Предупреждение";
    return `<li class="finding finding-${kind}"><b>${label}</b>${escapeHtml(item.message)}</li>`;
  }).join("");
  return rows.length > 0;
}

/* ---------------- Все книги разом ---------------- */

// Каждая книга — своё обычное задание сборки на сервере; страница следит за
// всеми, а готовые сборки отдаёт одним архивом. Выбранная книга не меняется.
async function prepareAllBooks(event) {
  event.preventDefault();
  if (reportDraftIsDirty()) {
    showToast("Примените или отмените изменения перед сборкой отчёта");
    return;
  }
  const button = event.currentTarget;
  if (!currentProject || button.getAttribute("aria-disabled") === "true") return;
  const projectId = currentProject.id;
  const buttons = [...document.querySelectorAll(REPORT_BUTTONS)];
  const { feedback, status, progress, findings } = reportFeedbackParts();
  buttons.forEach(item => item.setAttribute("aria-disabled", "true"));
  button.textContent = "Собираются…";
  status.classList.remove("error");
  status.textContent = "Проверяем настройки каждой книги…";
  findings.innerHTML = "";
  findings.hidden = true;
  progress.hidden = false;
  progress.value = 0;
  let keepOpen = false;
  try {
    let { books } = await api(`/api/projects/${projectId}/reports/prepare-all`, { method: "POST" });
    renderBookRuns(findings, books);
    while (books.some(book => book.status === "queued" || book.status === "running")) {
      const done = books.reduce((sum, book) => sum + bookProgress(book), 0);
      progress.value = Math.round(done / books.length);
      status.textContent = `Собираем ${plural(books.length, "книгу", "книги", "книг")} · ${progress.value}%`;
      await new Promise(resolve => window.setTimeout(resolve, 600));
      books = await Promise.all(books.map(async book => {
        if (book.status !== "queued" && book.status !== "running") return book;
        const job = await api(`/api/projects/${projectId}/reports/jobs/${book.job_id}`);
        return { ...book, ...job };
      }));
      if (currentProject?.id !== projectId) return;
      renderBookRuns(findings, books);
    }
    progress.value = 100;
    const ready = books.filter(book => book.status === "complete");
    const missed = books.length - ready.length;
    if (!ready.length) throw new Error("Ни одна книга не собрана: исправьте ошибки в настройках книг.");
    const bundle = `/api/projects/${projectId}/reports/bundle.zip?`
      + ready.map(book => `artifact=${encodeURIComponent(book.artifact_id)}`).join("&");
    if (missed) {
      // Неполный архив без спроса не скачивается: его легко принять за все книги.
      keepOpen = true;
      status.innerHTML = `Собрано ${ready.length} из ${books.length}. `
        + `<a href="${escapeAttribute(bundle)}" class="report-ready-link">Скачать собранные архивом</a>`;
    } else {
      const archive = document.createElement("a");
      archive.href = bundle;
      document.body.append(archive);
      archive.click();
      archive.remove();
      status.textContent = `Все ${plural(books.length, "книга собрана", "книги собраны", "книг собраны")}, архив скачивается.`;
    }
  } catch (error) {
    status.textContent = error.message;
    status.classList.add("error");
    keepOpen = true;
  } finally {
    buttons.forEach(item => item.setAttribute("aria-disabled", "false"));
    button.textContent = "Собрать все книги";
    progress.hidden = true;
    if (!keepOpen) reportFeedbackTimer = window.setTimeout(() => { feedback.hidden = true; }, 6000);
  }
}

function bookProgress(book) {
  if (book.status === "blocked" || book.status === "failed" || book.status === "complete") return 100;
  return book.progress || 0;
}

// Строка на книгу: что с ней, а у готовой — её файлы, у непропущенной — причины.
function renderBookRuns(container, books) {
  container.hidden = false;
  container.innerHTML = books.map(book => {
    const name = `«${escapeHtml(book.book)}»${book.active ? " · выбрана" : ""}`;
    if (book.status === "blocked") {
      const reasons = (book.preflight?.errors || []).map(item => escapeHtml(item.message)).join(" ");
      return `<li class="finding finding-error"><b>Не собрана</b><span>${name}: ${reasons}</span></li>`;
    }
    if (book.status === "failed") {
      return `<li class="finding finding-error"><b>Ошибка</b><span>${name}: ${escapeHtml(book.error || "сборка не удалась")}</span></li>`;
    }
    if (book.status === "complete") {
      const links = downloadLinks(book.downloads, " · ");
      return `<li class="finding finding-warning"><b>Готово</b><span>${name} — ${links}</span></li>`;
    }
    const stage = book.status === "queued" ? "в очереди" : `${escapeHtml(book.stage)} · ${book.progress || 0}%`;
    return `<li class="finding finding-warning"><b>Собирается</b><span>${name} — ${stage}</span></li>`;
  }).join("");
}

document.querySelector("#launch-all-books").addEventListener("click", prepareAllBooks);
