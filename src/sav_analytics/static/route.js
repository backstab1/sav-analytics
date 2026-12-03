/* ================================================================
   АДРЕСА

   `#/projects/<id>/<раздел>` — открытый проект и раздел, `#/home` —
   лендинг, `#/` — старт. Адрес пишется при каждой смене проекта, раздела
   и экрана, а при загрузке и кнопках «Назад» / «Вперёд» читается обратно:
   перезагрузка страницы возвращает туда же (GAP-007).
   ================================================================ */
let applyingRoute = false;
let routeRequest = 0;

function cancelRouteRequest() {
  routeRequest += 1;
  applyingRoute = false;
}

async function openLibraryProject(projectId) {
  cancelRouteRequest();
  const request = routeRequest;
  const project = await api(`/api/projects/${projectId}`);
  if (request !== routeRequest) return;
  const pending = TablesSection.flushPending();
  if (pending && !await pending) return;
  if (request === routeRequest) showProject(project);
}

function currentRoute() {
  if (!document.querySelector("#screen-home").hidden) return "#/home";
  if (currentProject && !document.querySelector("#workspace").hidden) {
    return `#/projects/${currentProject.id}/${currentView}${currentView === "reports" ? `/${reportTab}` : ""}`;
  }
  return "#/";
}

// Последний открытый проект — для настройки кабинета «Открывать после входа».
const LAST_ROUTE_KEY = "sav-analytics:last-route";
const START_SCREEN_KEY = "sav-analytics:start-screen";

function writeRoute() {
  if (applyingRoute) return;
  const hash = currentRoute();
  if (location.hash !== hash) history.pushState(null, "", hash);
  if (hash.startsWith("#/projects/")) {
    try { localStorage.setItem(LAST_ROUTE_KEY, hash); } catch { /* без хранилища не запоминаем */ }
  }
}

/* Пустой адрес при загрузке ведёт туда, что выбрано в личном кабинете:
   к последнему проекту или к списку проектов (по умолчанию). */
function restoreStartRoute() {
  if (location.hash && location.hash !== "#/") return;
  try {
    const last = localStorage.getItem(LAST_ROUTE_KEY);
    if (localStorage.getItem(START_SCREEN_KEY) === "last-project" && last) {
      history.replaceState(null, "", last);
    }
  } catch { /* без хранилища — стартовый экран */ }
}

async function applyRoute() {
  const hash = location.hash;
  const request = ++routeRequest;
  const current = () => request === routeRequest && hash === location.hash;
  const match = hash.match(/^#\/projects\/([0-9a-f-]{36})(?:\/([a-z]+))?(?:\/([a-z]+))?$/);
  applyingRoute = true;
  try {
    if (location.hash === "#/home") {
      window.Shell.showScreen("home");
      return;
    }
    window.Shell.showScreen("manual");
    if (!match) {
      if (currentProject) await closeCurrentProject();
      return;
    }
    const view = SECTION_VIEWS.includes(match[2]) ? match[2] : "data";
    const tab = view === "reports" && REPORT_TABS.includes(match[3]) ? match[3] : null;
    if (currentProject?.id === match[1]) {
      if (currentView !== view) setView(view);
      if (currentView === view && tab && reportTab !== tab) {
        if (!setReportTab(tab)) history.replaceState(null, "", currentRoute());
      }
      return;
    }
    try {
      if (!confirmDiscard(openInspectorPanel())) {
        history.replaceState(null, "", currentRoute());
        return;
      }
      const project = await api(`/api/projects/${match[1]}`);
      if (!current()) return;
      const pending = TablesSection.flushPending();
      if (pending && !await pending) {
        if (current()) history.replaceState(null, "", currentRoute());
        return;
      }
      if (!current()) return;
      if (tab) reportTab = tab;
      showProject(project, view);
    } catch (error) {
      if (!current()) return;
      history.replaceState(null, "", "#/");
      try { localStorage.removeItem(LAST_ROUTE_KEY); } catch { /* нечего чистить */ }
      showError(errorBox, error);
    }
  } finally {
    if (request === routeRequest) applyingRoute = false;
  }
  writeRoute();
}

document.addEventListener("shell:screen", writeRoute);
window.addEventListener("popstate", () => { void applyRoute(); });
