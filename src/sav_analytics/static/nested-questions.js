/* Variant 3: a presentation block above unchanged questions and matrices. */
const collapsedNestedBranches = new Set();

function renderNestedQuestionHeaders() {
  let previousGroup = null;
  let previousBrand = null;
  document.querySelectorAll('#table-body tr[data-code]').forEach(row => {
    const question = findQuestion(row.dataset.code);
    const group = question?.nested_group;
    if (!group) { previousGroup = previousBrand = null; return; }
    if (previousGroup !== group.id) {
      const header = document.createElement('tr');
      header.className = 'nested-block-heading';
      header.innerHTML = `<td colspan="7"><strong>${escapeHtml(group.label)}</strong> <button type="button" class="text-button" data-unnest="${escapeAttribute(group.id)}">Снять вложенность</button></td>`;
      row.before(header);
      previousBrand = null;
    }
    const key = JSON.stringify([group.id, group.brand]);
    if (previousBrand !== key) {
      const header = document.createElement('tr');
      header.className = 'nested-brand-heading';
      header.innerHTML = `<td colspan="7"><button type="button" data-nest-toggle="${escapeAttribute(key)}" aria-expanded="${!collapsedNestedBranches.has(key)}">${collapsedNestedBranches.has(key) ? '▸' : '▾'} ${escapeHtml(group.brand)}</button></td>`;
      row.before(header);
    }
    row.hidden = collapsedNestedBranches.has(key);
    row.classList.add('nested-question');
    if (question.question_type === 'matrix') {
      const items = question.items || [];
      const labels = stripCommonPrefix(items.map(item => item.label));
      let previous = row;
      items.forEach((item, index) => {
        const child = document.createElement('tr');
        child.className = 'nested-matrix-item';
        child.hidden = row.hidden;
        child.innerHTML = `<td colspan="7"><button type="button" class="text-button" data-open-question="${escapeAttribute(question.code)}"><code>${escapeHtml(item.variable)}</code> ${escapeHtml(labels[index])}</button></td>`;
        previous.after(child);
        previous = child;
      });
    }
    previousGroup = group.id;
    previousBrand = key;
  });
}

function openNestedQuestions() {
  const questions = configuredQuestions().filter(question => selectedQuestionCodes.has(question.code));
  if (questions.length < 2) { alert('Выберите хотя бы два вопроса.'); return; }
  document.querySelector('#nested-brand-fields').innerHTML = questions.map(question =>
    `<label class="f"><span>${escapeHtml(question.code)} — ${escapeHtml(question.label)}</span><input data-nested-brand="${escapeAttribute(question.code)}" maxlength="120" required placeholder="Бренд, например Delko" /><small>${question.source_variables.length} перем. · исходные настройки сохранятся</small></label>`
  ).join('');
  document.querySelector('#nested-error').hidden = true;
  document.querySelector('#nested-title').value = 'Оценки брендов';
  document.querySelector('#nested-dialog').showModal();
}

document.querySelector('#nested-cancel').addEventListener('click', () => document.querySelector('#nested-dialog').close());
document.querySelector('#nested-form').addEventListener('submit', async event => {
  event.preventDefault();
  const button = document.querySelector('#nested-save');
  button.disabled = true;
  const brands = Object.fromEntries([...document.querySelectorAll('[data-nested-brand]')]
    .map(input => [input.dataset.nestedBrand, input.value.trim()]));
  try {
    currentProject = await api(`/api/projects/${currentProject.id}/questions/nest`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ label: document.querySelector('#nested-title').value.trim(), brands }),
    });
    selectedQuestionCodes.clear();
    document.querySelector('#nested-dialog').close();
    renderProject();
    showToast('Вложенный блок брендов создан');
  } catch (error) { showError(document.querySelector('#nested-error'), error); }
  finally { button.disabled = false; }
});

document.querySelector('#table-body').addEventListener('click', async event => {
  const toggle = event.target.closest('[data-nest-toggle]');
  if (toggle) {
    const key = toggle.dataset.nestToggle;
    if (collapsedNestedBranches.has(key)) collapsedNestedBranches.delete(key);
    else collapsedNestedBranches.add(key);
    renderTable();
    return;
  }
  const remove = event.target.closest('[data-unnest]');
  if (!remove) return;
  try {
    currentProject = await api(`/api/projects/${currentProject.id}/questions/unnest`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ group_id: remove.dataset.unnest }),
    });
    renderProject();
    showToast('Вложенность снята, вопросы и настройки сохранены');
  } catch (error) { alert(error.message); }
});
