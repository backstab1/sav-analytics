"use strict";

function storedTableLayout(report) {
  return {
    rows: [...(report?.rows || [])],
    banner_id: report?.banner_id || null,
    cols: (report?.cols || []).map(block => ({
      sources: (block.sources || []).map(source => ({ kind: source.kind, ref: source.ref })),
    })),
    filter_id: report?.filter_id || null,
    sheet: report?.sheet || "main",
    measure: report?.measure || "value",
    scale_box: report?.scale_box ?? null,
    boxes: report?.boxes || {},
    inverted: [...(report?.inverted || [])],
    nets: report?.nets || {},
  };
}

function createTableReports({ readLayout, applyLayout, request, onStatus, onUpdate }) {
  const saveDelay = 500;
  const storageKey = id => `sav-analytics:table-report:${id}`;
  let session = null;

  function isCurrent(target) {
    return target && session === target && target.generation === ProjectState.generation;
  }

  function activeReport(target) {
    return target.reports.find(report => report.id === target.selectedId) || null;
  }

  function rememberedReport(target) {
    try { return localStorage.getItem(storageKey(target.id)); } catch { return null; }
  }

  function rememberReport(target) {
    if (!target.selectedId) return;
    try { localStorage.setItem(storageKey(target.id), target.selectedId); } catch { /* optional */ }
  }

  function dirty(target) {
    return target?.id && JSON.stringify(readLayout()) !== target.savedLayout;
  }

  function restore(target, report) {
    target.selectedId = report?.id ?? null;
    applyLayout(storedTableLayout(report));
    target.loadedLayout = report ? JSON.stringify(storedTableLayout(report)) : null;
    target.savedLayout = JSON.stringify(readLayout());
  }

  function sync(id, generation, reports, retainDraft) {
    const changedProject = id !== session?.id || generation !== session?.generation;
    if (changedProject) {
      clearTimeout(session?.timer);
      session = {
        id, generation, reports, selectedId: null, timer: null, saving: null,
        loadedLayout: null, savedLayout: null,
      };
      const report = reports.find(item => item.id === rememberedReport(session)) || reports[0];
      restore(session, report);
      onStatus("");
      return true;
    }

    session.reports = reports;
    if (session.saving || retainDraft) return false;
    const report = activeReport(session);
    if (!report || JSON.stringify(storedTableLayout(report)) !== session.loadedLayout) {
      restore(session, report || reports[0]);
      return true;
    }
    return false;
  }

  function schedule() {
    if (!isCurrent(session) || session.saving || !dirty(session)) return;
    clearTimeout(session.timer);
    session.timer = setTimeout(() => { void flush(); }, saveDelay);
  }

  function acceptReports(project) {
    session.reports = project.configuration.table_reports || [];
  }

  function select(id) {
    restore(session, session.reports.find(report => report.id === id));
    rememberReport(session);
  }

  async function saveChanges(target, keepalive) {
    onStatus("Сохраняем…");
    // Both autosave and navigation await this same loop. Edits arriving
    // while a request is in flight are picked up before navigation resumes.
    while (isCurrent(target)) {
      const layout = readLayout();
      const key = JSON.stringify(layout);
      if (key === target.savedLayout) return true;
      const reportId = target.selectedId;
      if (!reportId && !layout.rows.length && !layout.cols.length
          && !layout.banner_id && !layout.filter_id) {
        target.savedLayout = key;
        return true;
      }

      const base = `/api/projects/${target.id}/tables/reports`;
      const project = await request(
        reportId ? `${base}/${reportId}` : base,
        reportId ? "PUT" : "POST", layout, { keepalive },
      );
      if (!isCurrent(target)) return false;
      acceptReports(project);
      target.selectedId = reportId ?? target.reports.at(-1)?.id ?? null;
      rememberReport(target);
      target.loadedLayout = JSON.stringify(storedTableLayout(activeReport(target)));
      target.savedLayout = key;
    }
    return false;
  }

  function flush({ keepalive = false } = {}) {
    const target = session;
    if (!isCurrent(target)) return null;
    if (target.saving) return target.saving;
    clearTimeout(target.timer);
    target.timer = null;
    if (!dirty(target)) return null;

    target.saving = saveChanges(target, keepalive)
      .then(saved => {
        if (saved && isCurrent(target)) onStatus("");
        return saved;
      })
      .catch(error => {
        if (isCurrent(target)) onStatus("Не сохранено", error.message);
        return false;
      })
      .finally(() => {
        target.saving = null;
        if (isCurrent(target)) onUpdate();
      });
    return target.saving;
  }

  return {
    sync, schedule, flush, select, acceptReports,
    hasDraft() { return Boolean(dirty(session)); },
    get currentId() { return session?.selectedId ?? null; },
    get items() { return session?.reports ?? []; },
  };
}
