const TableGrid = (() => {
  "use strict";

  function formatNumber(value, decimals) {
    return Number(value).toLocaleString("ru-RU", {
      minimumFractionDigits: decimals,
      maximumFractionDigits: decimals,
    });
  }

  function cellHtml(cell, index, sheetRow, total, measure) {
    const classes = ["bld-val"];
    if (total) classes.push("bld-total");
    if (cell.value == null) {
      const content = cell.protocol ? `<button type="button" class="bld-cell-button" data-protocol="${sheetRow}:${index}" aria-label="Причина отсутствия значения">–</button>` : "–";
      return `<td class="${classes.join(" ")} bld-absent">${content}</td>`;
    }
    if (cell.small) classes.push("bld-lowbase");
    if (cell.direction === "higher") classes.push("bld-up");
    if (cell.direction === "lower") classes.push("bld-down");
    const wave = cell.wave === "higher" ? '<span class="bld-wave" title="Выше волны сравнения">▴</span>'
      : cell.wave === "lower" ? '<span class="bld-wave" title="Ниже волны сравнения">▾</span>' : "";
    const letters = cell.higher_than?.length
      ? `<span class="bld-sig" title="Значимо выше колонок ${cell.higher_than.join(", ")}">${cell.higher_than.join("")}</span>`
      : "";
    // Индекс — та же ячейка, поделённая на Total: показатель переключается
    // без нового запроса, потому что оба числа уже пришли.
    const asIndex = measure === "index" && cell.index != null;
    const weak = cell.higher_than_secondary?.length
      ? `<span class="bld-sig bld-sig-weak" title="Выше на втором уровне доверия: ${cell.higher_than_secondary.join(", ")}">${cell.higher_than_secondary.join("")}</span>`
      : "";
    const text = `${wave}${formatNumber(asIndex ? cell.index : cell.value, asIndex ? 0 : cell.decimals)}${letters}${weak}`;
    if (!cell.protocol) return `<td class="${classes.join(" ")}">${text}</td>`;
    return `<td class="${classes.join(" ")}"><button type="button" class="bld-cell-button" data-protocol="${sheetRow}:${index}" aria-label="Протокол теста для ячейки">${text}</button></td>`;
  }

  function tableHtml(table, measure) {
    const columns = table.columns;
    const width = columns.length + 1;
    const groups = columns.map(() => "");
    table.blocks.forEach(block => {
      for (let index = block.first; index <= block.last; index += 1) groups[index] = block.label;
    });
    let head = '<thead><tr><th class="bld-rowhead bld-grouphead"></th>';
    let cursor = 0;
    while (cursor < columns.length) {
      let span = 1;
      while (groups[cursor] && cursor + span < columns.length && groups[cursor + span] === groups[cursor]) span += 1;
      // Подпись блока — часто весь текст вопроса: в шапке две строки и
      // многоточие, полностью — в подсказке, иначе шапка съедает экран.
      const group = escapeHtml(groups[cursor]);
      head += `<th class="bld-grouphead" colspan="${span}"${group ? ` title="${group}"` : ""}>${group ? `<span class="bld-clamp">${group}</span>` : "&nbsp;"}</th>`;
      cursor += span;
    }
    head += '</tr><tr><th class="bld-rowhead bld-cathead" style="text-align:left">Показатель</th>';
    columns.forEach(column => {
      const label = escapeHtml(column.label);
      head += `<th class="bld-cathead" title="${label}"><span class="bld-letter">${column.letter}</span><span class="bld-clamp">${label}</span></th>`;
    });
    head += '</tr><tr class="bld-base"><th class="bld-rowhead">База, N</th>';
    columns.forEach(column => {
      head += `<th class="bld-basecell${column.small ? " bld-lowbase" : ""}">${formatNumber(column.base, 0)}</th>`;
    });
    head += "</tr>";
    if (columns.some(column => column.weighted_base != null)) {
      head += '<tr class="bld-base"><th class="bld-rowhead">База, взвеш.</th>';
      columns.forEach(column => { head += `<th class="bld-basecell">${formatNumber(column.weighted_base, 0)}</th>`; });
      head += "</tr>";
    }
    head += "</thead>";

    let body = "<tbody>";
    table.questions.forEach(question => {
      body += `<tr class="bld-qrow"><td class="bld-rowhead" colspan="${width}"><span class="bld-rowwrap">${question.consolidated ? "Блок" : escapeHtml(question.code)} · ${escapeHtml(question.label)}</span></td></tr>`;
      question.rows.forEach(row => {
        if (row.kind === "subquestion") {
          body += `<tr class="bld-subrow"><td class="bld-rowhead" colspan="${width}"><span class="bld-rowwrap">${escapeHtml(row.label)}</span></td></tr>`;
          return;
        }
        const rowClass = row.kind === "base" ? "bld-base" : row.derived ? "bld-derived" : "";
        // Длинная подпись обрезается многоточием, полная — в подсказке:
        // ячейка таблицы не держит max-width, и текст наезжал на числа.
        const label = escapeHtml(row.label);
        const head = `<span class="bld-rowlabel" title="${label}">${label}</span>`;
        body += `<tr class="${rowClass}"><td class="bld-rowhead">${head}</td>`;
        row.cells.forEach((cell, index) => { body += cellHtml(cell, index, row.sheet_row, columns[index]?.total ?? index === 0, measure); });
        body += "</tr>";
      });
    });
    body += "</tbody>";

    return `<table class="bld-grid bld-live">${head}${body}</table>`;
  }

  function render(table, measure) {
    const sections = [];
    let ordinary = [];
    const flush = () => {
      if (ordinary.length) sections.push(tableHtml({ ...table, questions: ordinary }, measure));
      ordinary = [];
    };
    table.questions.forEach(question => {
      if (question.columns) {
        flush();
        sections.push(tableHtml({ ...table, columns: question.columns, blocks: question.blocks, questions: [question] }, measure));
      } else ordinary.push(question);
    });
    flush();
    return sections.join("");
  }

  function protocol(table, sheetRow, index) {
    for (const question of table.questions) {
      const row = question.rows.find(item => item.sheet_row === sheetRow);
      if (!row) continue;
      const column = (question.columns || table.columns)[index];
      const text = row.cells[index]?.protocol;
      return column && text ? { rowLabel: row.label, column, text } : null;
    }
    return null;
  }

  return { render, protocol };
})();
