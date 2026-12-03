/* Analytical blocks; source questions keep their own settings. */
const expandedNestedBlocks = new Set();

function renderNestedQuestionHeaders() {
  const shown = new Set();
  document.querySelectorAll('#table-body tr[data-code]').forEach(row => {
    const question = findQuestion(row.dataset.code);
    const group = question?.nested_group;
    if (!group) return;
    const members = configuredQuestions().filter(q => q.nested_group?.id === group.id);
    const state = currentProject.analytical_blocks?.[group.id];
    const expanded = expandedNestedBlocks.has(group.id);
    if (!shown.has(group.id)) {
      shown.add(group.id);
      const header = document.createElement('tr');
      header.className = 'nested-block-heading';
      const details = state?.compatible === false ? `Нельзя объединить: ${state.issues.join(' ')}`
        : `${members.length} вопросов · ${state?.analysis_type === 'numeric' ? 'числовые показатели' : `${state?.option_count || ''} общих вариантов`} · единая таблица`;
      header.innerHTML = `<td colspan="7"><div class="nested-block-bar"><input type="checkbox" data-select-block="${escapeAttribute(group.id)}" aria-label="Выбрать блок" ${members.every(q => selectedQuestionCodes.has(q.code)) ? 'checked' : ''} /><button type="button" data-block-toggle="${escapeAttribute(group.id)}" aria-expanded="${expanded}">${expanded ? '▾' : '▸'} ${escapeHtml(group.label)}</button><small title="${escapeAttribute(details)}">${escapeHtml(details)}</small><button type="button" class="text-button" data-analyze-block="${escapeAttribute(group.id)}">В таблицы</button><button type="button" class="text-button" data-unnest="${escapeAttribute(group.id)}">Разобрать блок</button></div></td>`;
      row.before(header);
    }
    row.hidden = !expanded;
    row.classList.add('nested-question');
  });
}

async function openNestedQuestions() {
  const questions = configuredQuestions().filter(question => selectedQuestionCodes.has(question.code));
  if (questions.length < 2) { alert('Выберите хотя бы два вопроса.'); return; }
  document.querySelector('#nested-brand-fields').innerHTML = questions.map(question =>
    `<label class="f"><span>${escapeHtml(question.code)} — ${escapeHtml(question.label)}</span><input data-nested-brand="${escapeAttribute(question.code)}" maxlength="120" required value="${escapeAttribute(question.label.slice(0,120))}" placeholder="Подпись столбца" /></label>`
  ).join('');
  document.querySelector('#nested-error').hidden = true;
  document.querySelector('#nested-title').value = 'Блок вопросов';
  const status = document.querySelector('#nested-status');
  const save = document.querySelector('#nested-save');
  save.disabled = true;
  status.textContent = 'Проверяем коды, подписи и шкалы…';
  document.querySelector('#nested-dialog').showModal();
  try {
    const check = await api(`/api/projects/${currentProject.id}/questions/nest/check`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ label: 'Блок', brands: Object.fromEntries(questions.map(q => [q.code, q.label.slice(0,120) || q.code])) }),
    });
    status.textContent = check.compatible
      ? `Совместимо: ${check.question_count} вопросов, ${check.analysis_type === 'numeric' ? 'числовые показатели' : `${check.option_count} общих вариантов`}. Каждый вопрос сохранит свою базу. ${check.warnings.join(' ')}`
      : `Объединение невозможно. ${check.issues.join(' ')}`;
    save.disabled = !check.compatible;
  } catch (error) { showError(document.querySelector('#nested-error'), error); }
}

document.querySelector('#nested-cancel').addEventListener('click', () => document.querySelector('#nested-dialog').close());
document.querySelector('#nested-form').addEventListener('submit', async event => {
  event.preventDefault();
  const button = document.querySelector('#nested-save');
  button.disabled = true;
  const brands = Object.fromEntries([...document.querySelectorAll('[data-nested-brand]')]
    .map(input => [input.dataset.nestedBrand, input.value.trim()]));
  try {
    ProjectState.accept(await api(`/api/projects/${currentProject.id}/questions/nest`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ label: document.querySelector('#nested-title').value.trim(), brands }),
    }));
    selectedQuestionCodes.clear();
    document.querySelector('#nested-dialog').close();
    renderProject();
    showToast('Аналитический блок создан');
  } catch (error) { showError(document.querySelector('#nested-error'), error); }
  finally { button.disabled = false; }
});

document.querySelector('#table-body').addEventListener('change', event => {
  const select = event.target.closest('[data-select-block]');
  if (!select) return;
  configuredQuestions().filter(q => q.nested_group?.id === select.dataset.selectBlock).forEach(q => {
    if (select.checked) selectedQuestionCodes.add(q.code); else selectedQuestionCodes.delete(q.code);
  });
  renderTable();
});
document.querySelector('#table-body').addEventListener('click', async event => {
  const toggle = event.target.closest('[data-block-toggle]');
  if (toggle) {
    const key = toggle.dataset.blockToggle;
    if (expandedNestedBlocks.has(key)) expandedNestedBlocks.delete(key); else expandedNestedBlocks.add(key);
    renderTable();
    return;
  }
  const analyze = event.target.closest('[data-analyze-block]');
  if (analyze) {
    const codes = configuredQuestions().filter(q => q.nested_group?.id === analyze.dataset.analyzeBlock && q.included_in_report).map(q => q.code);
    document.querySelector('.tabs button[data-view="tables"]').click();
    TablesSection.selectQuestions(codes);
    return;
  }
  const remove = event.target.closest('[data-unnest]');
  if (!remove) return;
  try {
    ProjectState.accept(await api(`/api/projects/${currentProject.id}/questions/unnest`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ group_id: remove.dataset.unnest }),
    }));
    renderProject();
    showToast('Блок разобран, вопросы и настройки сохранены');
  } catch (error) { alert(error.message); }
});
