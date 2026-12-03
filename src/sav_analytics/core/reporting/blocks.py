"""Consolidated layout of cells produced by the ordinary question writer."""

from __future__ import annotations

from collections import Counter
from dataclasses import replace
from typing import Any

import pandas as pd

from ..block_analysis import assess_block, clean_label, coded_variables, ordered_question
from ..filtering import evaluate_filter_frame
from ..multiple_response import answered_mask, is_multiple
from ..not_applicable import applicable_series
from .models import ReportError


def write_block(
    sheet: Any,
    row: int,
    questions: list[dict],
    data: Any,
    project: dict,
    formats: Any,
    context: Any,
    write_rows: Any,
) -> tuple[int, dict]:
    # Imported lazily: the recording adapter also uses helpers from excel_layout.
    from .recording import RecordingSheet, RecordingWorkbook
    from .styles import report_formats

    assessment = assess_block(questions, data.variables, data.frame)
    group = questions[0]["nested_group"]
    if not assessment["compatible"]:
        raise ReportError(
            f"Блок «{group['label']}»: объединение невозможно. " + "\n".join(assessment["issues"]),
            code="INCOMPATIBLE_ANALYTICAL_BLOCK",
        )
    captured = []
    keys: list[tuple] = []
    labels: dict[tuple, str] = {}
    row_formats: dict[tuple, dict] = {}
    columns = []
    blocks = []
    width = len(data.columns)
    minimum = data.statistical_settings["minimum_base"]
    weights = data.statistical_settings["weights"]
    for q in questions:
        q = ordered_question(q, data.variables, data.frame)
        recording = RecordingSheet()
        base = pd.Series(True, index=data.frame.index)
        if q.get("base_filter_id"):
            definition = data.filters.get(q["base_filter_id"])
            if definition is None:
                raise ReportError(f"База вопроса {q['code']} не найдена.")
            base &= evaluate_filter_frame(definition, project, data.frame)
        ctx = replace(
            context,
            sheet=recording,
            formats=report_formats(RecordingWorkbook(), data.statistical_settings),
            base_mask=base,
            bars=[],
            audit_context=(context.audit_context[0], q["code"], q["label"]),
        )
        write_rows(ctx, 0, data.frame, q, coded_variables(q, data.variables))
        mapping = {}
        occurrences: Counter = Counter()
        section = ""
        for r in sorted({r for r, c in recording.cells if c == 0}):
            label, fmt = recording.cells[(r, 0)]
            label = clean_label(q, label)
            if all(recording.cells.get((r, c), (None, {}))[0] is None for c in range(1, width + 1)):
                section = label
            occurrences[(section, label)] += 1
            key = section, label, occurrences[(section, label)]
            mapping[key] = r
            if key not in labels:
                keys.append(key)
                labels[key] = label
                row_formats[key] = fmt
        captured.append((recording, mapping))
        start = len(columns)
        # Header N is the actual question denominator for MR / single questions.
        eligible = base
        if context.valid_denominator:
            if is_multiple(q):
                eligible = base & answered_mask(data.frame, q)
            elif len(q["source_variables"]) == 1:
                eligible = base & applicable_series(data.frame[q["source_variables"][0]], q).notna()
        for i, col in enumerate(data.columns):
            mask = col["mask"] & eligible
            n = int(mask.sum())
            columns.append(
                {
                    "letter": _letter(i + 1),
                    "total": i == 0,
                    "label": col["label"],
                    "base": n,
                    "weighted_base": (float(weights[mask].sum()) if weights is not None else None),
                    "small": 0 < n < minimum,
                }
            )
        title = f"{q['code']} · {group_label(q)}"
        blocks.append({"label": title, "first": start, "last": len(columns) - 1})

    last_col = len(columns)
    if last_col > 16383:
        raise ReportError("Блок превышает лимит Excel: уменьшите число вопросов или разрезов.")
    sheet.set_column(1, last_col, 12)
    start_row = row
    sheet.set_row(row, 30)
    sheet.write(row, 0, group["label"], formats.question())
    row += 1
    for block in blocks:
        first, last = block["first"] + 1, block["last"] + 1
        if first == last:
            sheet.write(row, first, block["label"], formats.column_label())
        else:
            sheet.merge_range(row, first, row, last, block["label"], formats.column_label())
    sheet.set_row(row, 40)
    row += 1
    sheet.write(row, 0, "Показатель / вариант ответа", formats.row_label())
    for i, col in enumerate(columns, 1):
        sheet.write(row, i, f"{col['letter']} · {col['label']}", formats.column_label())
    row += 1
    sheet.write(row, 0, "База, N", formats.base_label())
    for i, col in enumerate(columns, 1):
        sheet.write_number(row, i, col["base"], formats.base())
    row += 1
    if weights is not None:
        sheet.write(row, 0, "База, взвеш.", formats.base_label())
        for i, col in enumerate(columns, 1):
            sheet.write_number(row, i, col["weighted_base"], formats.base())
        row += 1
    sheet.write(row, 0, "Каждый вопрос — своя база; сравнения внутри его разреза.", formats.meta())
    row += 1
    body_start = row
    for key in keys:
        sheet.set_row(row, 16)
        sheet.write(row, 0, labels[key], formats.get(**row_formats[key]))
        for qi, (recording, mapping) in enumerate(captured):
            source_row = mapping.get(key)
            for c in range(1, width + 1):
                target_col = qi * width + c
                if source_row is None:
                    sheet.write(row, target_col, "—", formats.meta())
                    sheet.write_comment(
                        row, target_col, "Вариант исключён или показатель не выбран в этом вопросе."
                    )
                    continue
                value, fmt = recording.cells.get((source_row, c), (None, {}))
                sheet.write(row, target_col, value, formats.get(**fmt))
                if isinstance(sheet, RecordingSheet) and (source_row, c) in recording.metrics:
                    sheet.metrics[(row, target_col)] = recording.metrics[(source_row, c)]
                note = recording.notes.get((source_row, c))
                if note:
                    sheet.write_comment(row, target_col, note)
        row += 1
    return row + 1, {
        "label": group["label"],
        "columns": columns,
        "blocks": blocks,
        "source_codes": [q["code"] for q in questions],
        "start": start_row,
        "body_start": body_start,
        "end": row,
        "banner_width": width,
    }


def group_label(question: dict) -> str:
    return question["nested_group"].get("brand") or question["label"]


def _letter(index: int) -> str:
    from .excel_layout import excel_column_name

    return excel_column_name(index)
