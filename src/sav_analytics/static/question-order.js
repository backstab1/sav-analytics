/* UX-04. Pointer drag keeps the source rows in the DOM, shows their full
   contents under the pointer, and opens an animated gap in the list.
   Only release inside the list writes an order, through the existing API. */
let questionDrag = null;
let questionOrderSaving = false;

function questionRows() {
  return [...document.querySelectorAll("#table-body tr[data-code]")];
}

function questionRowPositions() {
  return new Map(questionRows().filter(row => !row.classList.contains("is-dragging"))
    .map(row => [row.dataset.code, row.getBoundingClientRect().top]));
}

function animateQuestionRows(before) {
  if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  questionRows().forEach(row => {
    if (row.classList.contains("is-dragging") || !before.has(row.dataset.code)) return;
    const offset = before.get(row.dataset.code) - row.getBoundingClientRect().top;
    if (Math.abs(offset) < 1) return;
    row.getAnimations().forEach(animation => animation.cancel());
    row.animate([{ transform: `translateY(${offset}px)` }, { transform: "none" }], {
      duration: 160, easing: "cubic-bezier(.2,.7,.2,1)",
    });
  });
}

function questionDragInside(state) {
  const rect = state.pane.getBoundingClientRect();
  return state.x >= rect.left && state.x <= rect.right
    && state.y >= rect.top && state.y <= rect.bottom;
}

function questionDragOrder(state) {
  return [...document.querySelector("#table-body").children].flatMap(row => {
    if (row === state.slot) return state.codes;
    return row.dataset.code && !state.picked.has(row.dataset.code) ? [row.dataset.code] : [];
  });
}

function positionQuestionDrag(state) {
  const width = state.preview.offsetWidth;
  state.preview.style.left = `${Math.max(0, Math.min(innerWidth - width, state.x - state.offsetX))}px`;
  state.preview.style.top = `${state.y - state.offsetY}px`;
  state.preview.classList.toggle("outside-list", !questionDragInside(state));
}

function updateQuestionDragSlot(state) {
  if (!questionDragInside(state)) return;
  const slot = state.slot.getBoundingClientRect();
  // Holding the pointer in the gap must not flip the next row back and forth.
  if (state.y >= slot.top && state.y <= slot.bottom) return;
  const rows = questionRows().filter(row => !state.picked.has(row.dataset.code));
  const next = rows.find(row => {
    const rect = row.getBoundingClientRect();
    return state.y < rect.top + rect.height / 2;
  }) || null;
  let neighbour = state.slot.nextElementSibling;
  while (neighbour && state.picked.has(neighbour.dataset.code)) neighbour = neighbour.nextElementSibling;
  if (neighbour === next) return;
  const before = questionRowPositions();
  document.querySelector("#table-body").insertBefore(state.slot, next);
  animateQuestionRows(before);
}

function scrollQuestionDrag(now) {
  const state = questionDrag;
  if (!state?.active) return;
  const elapsed = Math.min(32, now - (state.lastFrame || now));
  state.lastFrame = now;
  if (questionDragInside(state)) {
    const rect = state.pane.getBoundingClientRect();
    const top = Math.max(rect.top, document.querySelector("#table-head").getBoundingClientRect().bottom);
    const edge = 56;
    const speed = state.y < top + edge
      ? -Math.min(1, Math.max(0, (top + edge - state.y) / edge))
      : state.y > rect.bottom - edge
        ? Math.min(1, Math.max(0, (state.y - rect.bottom + edge) / edge)) : 0;
    if (speed) {
      state.pane.scrollTop += speed * elapsed * 0.8;
      updateQuestionDragSlot(state);
    }
  }
  state.frame = requestAnimationFrame(scrollQuestionDrag);
}

function startQuestionDrag(state) {
  const rows = questionRows();
  state.codes = rows.filter(row => row.dataset.code === state.code
    || (selectedQuestionCodes.has(state.code) && selectedQuestionCodes.has(row.dataset.code)))
    .map(row => row.dataset.code);
  state.picked = new Set(state.codes);
  state.active = true;
  const pickedRows = rows.filter(row => state.picked.has(row.dataset.code));
  const table = state.handle.closest("table");
  const rect = table.getBoundingClientRect();
  const before = questionRowPositions();
  state.preview = document.createElement("div");
  state.preview.className = "question-drag-preview";
  state.preview.setAttribute("aria-hidden", "true");
  state.preview.style.width = `${Math.min(rect.width, innerWidth - 16)}px`;
  const ghostTable = document.createElement("table");
  const ghostBody = document.createElement("tbody");
  const widths = [...pickedRows[0].cells].map(cell => cell.getBoundingClientRect().width);
  pickedRows.forEach(row => {
    const clone = row.cloneNode(true);
    clone.removeAttribute("data-code");
    clone.classList.remove("selected", "is-dragging");
    [...clone.cells].forEach((cell, index) => { cell.style.width = `${widths[index]}px`; });
    ghostBody.append(clone);
  });
  ghostTable.append(ghostBody);
  const caption = document.createElement("div");
  caption.className = "question-drag-caption";
  caption.textContent = `Перемещается: ${plural(state.codes.length, "вопрос", "вопроса", "вопросов")}`;
  state.preview.append(caption, ghostTable);
  document.body.append(state.preview);
  state.slot = document.createElement("tr");
  state.slot.className = "question-drop-slot";
  state.slot.setAttribute("aria-hidden", "true");
  const cell = document.createElement("td");
  cell.colSpan = pickedRows[0].cells.length;
  cell.style.height = `${pickedRows.reduce((sum, row) => sum + row.getBoundingClientRect().height, 0)}px`;
  cell.textContent = caption.textContent;
  state.slot.append(cell);
  pickedRows[0].before(state.slot);
  pickedRows.forEach(row => row.classList.add("is-dragging"));
  document.body.classList.add("is-question-dragging");
  positionQuestionDrag(state);
  animateQuestionRows(before);
  state.frame = requestAnimationFrame(scrollQuestionDrag);
}

function clearQuestionDragState() {
  const state = questionDrag;
  questionDrag = null;
  if (!state) return;
  cancelAnimationFrame(state.frame);
  state.preview?.remove();
  state.slot?.remove();
  questionRows().forEach(row => row.classList.remove("is-dragging"));
  document.body.classList.remove("is-question-dragging");
  if (state.handle.hasPointerCapture(state.pointerId)) state.handle.releasePointerCapture(state.pointerId);
}

async function persistQuestionOrder(codes) {
  const original = configuredQuestions().map(question => question.code);
  if (questionOrderSaving || structureFiltered() || codes.join("\n") === original.join("\n")) return;
  questionOrderSaving = true;
  const projectId = currentProject.id;
  const before = questionRowPositions();
  const rows = new Map(questionRows().map(row => [row.dataset.code, row]));
  const body = document.querySelector("#table-body");
  codes.forEach(code => { if (rows.has(code)) body.append(rows.get(code)); });
  animateQuestionRows(before);
  body.setAttribute("aria-busy", "true");
  try {
    const updated = await api(`/api/projects/${projectId}/questions/order`, {
      method: "PUT", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ codes }),
    });
    if (currentProject?.id !== projectId) return;
    ProjectState.accept(updated);
    renderProject();
    showToast("Порядок вопросов обновлён");
  } catch (error) {
    if (currentProject?.id === projectId) renderProject();
    alert(error.message);
  } finally {
    questionOrderSaving = false;
    body.removeAttribute("aria-busy");
  }
}

document.querySelector("#table-body").addEventListener("dragstart", event => {
  if (event.target.closest("[data-drag-code]")) event.preventDefault();
});

document.querySelector("#table-body").addEventListener("pointerdown", event => {
  const handle = event.target.closest("[data-drag-code]");
  if (!handle || event.button !== 0 || !event.isPrimary || questionOrderSaving
    || currentView !== "data" || structureMode !== "questions" || structureFiltered()) return;
  clearQuestionDragState();
  const rect = handle.closest("tr").getBoundingClientRect();
  questionDrag = {
    handle, pointerId: event.pointerId, code: handle.dataset.dragCode,
    projectId: currentProject.id, pane: handle.closest(".pane-content"), active: false,
    startX: event.clientX, startY: event.clientY, x: event.clientX, y: event.clientY,
    offsetX: event.clientX - rect.left, offsetY: event.clientY - rect.top,
  };
  handle.focus({ preventScroll: true });
  handle.setPointerCapture(event.pointerId);
  event.preventDefault();
});

document.addEventListener("pointermove", event => {
  const state = questionDrag;
  if (!state || state.pointerId !== event.pointerId) return;
  state.x = event.clientX;
  state.y = event.clientY;
  if (!state.active && Math.hypot(state.x - state.startX, state.y - state.startY) >= 5) {
    startQuestionDrag(state);
  }
  if (!state.active) return;
  event.preventDefault();
  positionQuestionDrag(state);
  updateQuestionDragSlot(state);
}, { passive: false });

document.addEventListener("pointerup", event => {
  const state = questionDrag;
  if (!state || state.pointerId !== event.pointerId) return;
  const codes = state.active && questionDragInside(state) && state.projectId === currentProject?.id
    ? questionDragOrder(state) : null;
  clearQuestionDragState();
  if (codes) void persistQuestionOrder(codes);
});

document.addEventListener("pointercancel", () => clearQuestionDragState());
document.querySelector("#table-body").addEventListener("lostpointercapture", event => {
  if (questionDrag?.pointerId === event.pointerId) clearQuestionDragState();
});
document.addEventListener("keydown", event => {
  if (event.key === "Escape" && questionDrag) {
    event.preventDefault();
    clearQuestionDragState();
  }
});
window.addEventListener("blur", () => clearQuestionDragState());
