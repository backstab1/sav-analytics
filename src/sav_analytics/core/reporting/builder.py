from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from io import BytesIO, StringIO
from pathlib import Path
from typing import Any, TextIO

import xlsxwriter

from ..waves import trend_project
from .audit import StatisticsAuditWriter
from .correlations import correlation_matrix, write_correlations
from .data import prepare_report_data
from .excel_layout import write_topline
from .excel_sheets import write_charts, write_contents, write_parameters
from .models import StatisticalAuditEntry, ToplineArtifacts
from .parameters import report_parameters
from .presentation import build_pptx, presentation_from_data
from .styles import report_formats


def counts_report_data(data: Any) -> Any:
    """Те же данные для топлайна числами: лист «Счётчики» и «Числа» на экране.

    Колонки без сравнений, строки долей — числом ответивших. Одна функция
    на книгу и экран, чтобы таблица счётчиков не разошлась с листом.
    """
    return replace(
        data,
        columns=[
            {**column, "compare_to_total": False, "compare_pairwise": False}
            for column in data.columns
        ],
        statistical_settings={
            **data.statistical_settings,
            "counts_only": True,
            "show_counts": False,
            "row_percents": False,
            "table_percents": False,
            "overall_tests": False,
        },
    )


def build_topline_xlsx(path: str | Path, project: dict[str, Any]) -> bytes:
    return build_topline_artifacts(path, project).xlsx

def build_statistics_txt(path: str | Path, project: dict[str, Any]) -> str:
    return build_topline_artifacts(path, project).statistics_txt

def build_topline_artifacts(
    path: str | Path,
    project: dict[str, Any],
    *,
    statistics_stream: TextIO | None = None,
    progress_callback: Callable[[int, int, str], None] | None = None,
    include_all_valid_questions: bool = False,
) -> ToplineArtifacts:
    data = prepare_report_data(path, project)
    if include_all_valid_questions:
        data = replace(data, filter_questions=data.questions)
    total_steps = data.total_steps
    completed_steps = 0

    def advance(stage: str) -> None:
        nonlocal completed_steps
        completed_steps += 1
        if progress_callback is not None:
            progress_callback(completed_steps, total_steps, stage)

    if progress_callback is not None:
        progress_callback(0, total_steps, "Чтение SAV и подготовка баннера")

    output = BytesIO()
    workbook = xlsxwriter.Workbook(output, {"in_memory": True})
    workbook.set_properties(
        {
            "title": f"Топлайн — {project['name']}",
            "subject": "Автоматически сформированный аналитический отчёт",
            "author": "sav-analytics",
        }
    )
    formats = report_formats(workbook, data.statistical_settings)
    audit_entries: list[StatisticalAuditEntry] = []
    statistics_buffer = StringIO() if statistics_stream is None else statistics_stream
    audit_writer = StatisticsAuditWriter(
        statistics_buffer,
        project,
        data.active_banner,
        data.configuration,
        data.statistical_settings,
    )
    main = workbook.add_worksheet("topline_main")
    filtered = workbook.add_worksheet("topline_filter")
    contents = workbook.add_worksheet("Содержание")
    parameters = workbook.add_worksheet("Параметры")
    show_charts = bool(data.statistical_settings.get("show_charts"))
    chart_sheet = workbook.add_worksheet("Графики") if show_charts else None
    show_counts_sheet = bool(data.statistical_settings.get("counts_sheet"))
    counts_sheet = workbook.add_worksheet("Счётчики") if show_counts_sheet else None
    show_correlations = bool(data.statistical_settings.get("correlations"))
    correlation_sheet = workbook.add_worksheet("Correlations") if show_correlations else None
    chart_rows: list[tuple[dict[str, Any], list[int]]] = []
    main_rows = write_topline(
        main,
        data,
        project,
        data.questions,
        formats,
        audit_entries,
        "topline_main",
        valid_denominator=False,
        audit_writer=audit_writer,
        advance=advance,
        charts=chart_rows if show_charts else None,
    )
    filter_rows = write_topline(
        filtered,
        data,
        project,
        data.filter_questions,
        formats,
        audit_entries,
        "topline_filter",
        valid_denominator=True,
        audit_writer=audit_writer,
        advance=advance,
    )
    if counts_sheet is not None:
        counts_data = counts_report_data(data)
        write_topline(
            counts_sheet,
            counts_data,
            project,
            data.questions,
            report_formats(workbook, counts_data.statistical_settings),
            [],
            "Счётчики",
            valid_denominator=False,
        )
    trend = trend_project(project)
    if trend is not None:
        # Лист трендов (PQ.19): те же вопросы, колонки — волны, стрелки —
        # отличие от предыдущей волны. Считает тот же write_topline.
        trend_data = prepare_report_data(path, trend)
        write_topline(
            workbook.add_worksheet("Тренды"),
            trend_data,
            trend,
            trend_data.questions,
            report_formats(workbook, trend_data.statistical_settings),
            [],
            "Тренды",
            valid_denominator=False,
        )
    write_contents(contents, project, data.questions, main_rows, filter_rows, formats)
    write_parameters(parameters, report_parameters(project, data), formats)
    if chart_sheet is not None:
        write_charts(workbook, chart_sheet, chart_rows, data.columns, formats)
    if correlation_sheet is not None:
        write_correlations(correlation_sheet, correlation_matrix(data, project), formats)
    workbook.close()
    advance("Запись Excel")
    audit_writer.finish()
    advance("Запись статистики")
    statistics_txt = statistics_buffer.getvalue() if isinstance(statistics_buffer, StringIO) else ""
    pptx = None
    if data.statistical_settings.get("presentation"):
        # Те же данные, тот же write_topline — только в память: слайд читает
        # числа и значимость с записи листа, а не считает их заново.
        if progress_callback is not None:
            progress_callback(completed_steps, total_steps, "Запись презентации")
        pptx = build_pptx(presentation_from_data(data, project))
    return ToplineArtifacts(xlsx=output.getvalue(), statistics_txt=statistics_txt, pptx=pptx)

