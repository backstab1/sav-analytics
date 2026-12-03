"""Auxiliary workbook sheets and charts referencing the topline."""

from __future__ import annotations

from typing import Any

from .styles import BAR, DEFAULT_ROW_HEIGHT, ROW_HEIGHT, ReportFormats


def write_bars(sheet: Any, rows: list[int]) -> None:
    """Гистограмма в колонке тотала — только по строкам распределения.

    Строки идут группами: у матричного вопроса распределение повторяется для
    каждого подвопроса и разделяется производными строками, поэтому правило
    ставится на каждый непрерывный отрезок отдельно.
    """
    for start, end in _runs(rows):
        sheet.conditional_format(
            start,
            1,
            end,
            1,
            {
                "type": "data_bar",
                "bar_color": BAR,
                "bar_border_color": BAR,
                "bar_solid": True,
                "min_type": "num",
                "min_value": 0,
                "max_type": "num",
                "max_value": 100,
            },
        )

def _runs(rows: list[int]) -> list[tuple[int, int]]:
    runs: list[tuple[int, int]] = []
    for row in sorted(rows):
        if runs and row == runs[-1][1] + 1:
            runs[-1] = (runs[-1][0], row)
        else:
            runs.append((row, row))
    return runs


LEGEND = (
    "Цвет числа — отличие от тотала: зелёное выше, красное ниже.",
    "▴ ▾ слева от числа — отличие от предыдущей волны.",
    "Попарные сравнения внутри блока баннера — в примечании к ячейке.",
    "Серое число — база меньше минимальной, тест не проводился.",
    "Лишний знак после запятой в строке — без него значимое различие "
    "округлилось бы до одинаковых чисел.",
    "Бледное тире — значения нет.",
)


#: Больше рядов на графике не читается: баннер шире выводится первыми колонками.
CHART_SERIES_LIMIT = 12
CHART_HEIGHT_ROWS = 16


def write_charts(
    workbook: Any,
    sheet: Any,
    charts: list[tuple[dict[str, Any], list[int]]],
    columns: list[dict[str, Any]],
    formats: ReportFormats,
    source_sheet: str = "topline_main",
) -> None:
    """Лист «Графики»: распределение каждого вопроса родным графиком Excel.

    График не хранит своих чисел — ряды ссылаются на ячейки листа
    `topline_main`, поэтому число на графике и в таблице одно и то же число
    книги. Ряд — колонка баннера, категория — строка распределения. У матрицы
    распределений несколько, и график строится на каждое.
    """
    sheet.hide_gridlines(2)
    sheet.set_row(0, 30)
    sheet.write(0, 0, "Графики", formats.title())
    note = f"Доли по колонкам листа {source_sheet}; графики ссылаются на его ячейки."
    if len(columns) > CHART_SERIES_LIMIT:
        note += f" Показаны первые {CHART_SERIES_LIMIT} колонок из {len(columns)}."
    sheet.write(1, 0, note, formats.meta())
    position = 0
    for question, rows in charts:
        runs = _runs(rows)
        for part, (first, last) in enumerate(runs, start=1):
            chart = workbook.add_chart({"type": "bar"})
            for index in range(1, min(len(columns), CHART_SERIES_LIMIT) + 1):
                chart.add_series(
                    {
                        "name": [source_sheet, 2, index],
                        "categories": [source_sheet, first, 0, last, 0],
                        "values": [source_sheet, first, index, last, index],
                        "gap": 60,
                    }
                )
            title = f"{question['code']}  {question['label']}"
            if len(runs) > 1:
                title += f" · часть {part}"
            chart.set_title({"name": title[:250], "name_font": {"size": 10, "bold": True}})
            chart.set_x_axis({"min": 0, "max": 100, "num_format": "0"})
            chart.set_y_axis({"reverse": True})
            chart.set_legend({"position": "bottom"} if len(columns) > 1 else {"none": True})
            chart.set_size({"width": 720, "height": 300})
            sheet.insert_chart(3 + position * CHART_HEIGHT_ROWS, 0, chart)
            position += 1


def write_parameters(
    sheet: Any, pairs: list[tuple[str, str]], formats: ReportFormats
) -> None:
    """Лист «Параметры»: книга сама говорит, из чего и как собрана.

    Высота строк не задаётся: длинные значения — схема сравнения, правило
    фильтра — переносятся, и строка растёт под них при открытии файла.
    """
    sheet.hide_gridlines(2)
    sheet.set_column(0, 0, 26)
    sheet.set_column(1, 1, 100)
    sheet.set_row(0, 30)
    sheet.write(0, 0, "Параметры", formats.title())
    sheet.write(
        1,
        0,
        "Этого достаточно, чтобы воспроизвести расчёт без доступа к проекту.",
        formats.meta(),
    )
    for offset, (label, value) in enumerate(pairs):
        sheet.write(3 + offset, 0, label, formats.parameter_label())
        sheet.write_string(3 + offset, 1, value, formats.parameter_value())


def write_contents(
    sheet: Any,
    project: dict[str, Any],
    questions: list[dict[str, Any]],
    main_rows: dict[str, int],
    filter_rows: dict[str, int],
    formats: ReportFormats,
) -> None:
    sheet.hide_gridlines(2)
    sheet.set_default_row(DEFAULT_ROW_HEIGHT)
    sheet.set_column(0, 0, 10)
    sheet.set_column(1, 1, 62)
    sheet.set_column(2, 2, 20)
    sheet.set_row(0, 30)
    sheet.write(0, 0, "Содержание", formats.title())
    sheet.write(1, 0, project["name"], formats.meta())
    sheet.write_row(3, 0, ["Код", "Название", "Лист"], formats.contents_header())
    row = 4
    for question in questions:
        code = question["code"]
        sheet.set_row(row, ROW_HEIGHT)
        sheet.write_url(
            row,
            0,
            f"internal:'topline_main'!A{main_rows[code]}",
            formats.link(),
            code,
        )
        sheet.write(row, 1, question["label"], formats.contents_label())
        sheet.write(row, 2, "topline_main", formats.contents_sheet())
        row += 1
    if filter_rows:
        row += 1
        sheet.write_row(
            row, 0, ["Код", "Фильтровые вопросы", "Лист"], formats.contents_header()
        )
        row += 1
        by_code = {item["code"]: item for item in questions}
        for code, target_row in filter_rows.items():
            sheet.set_row(row, ROW_HEIGHT)
            sheet.write_url(
                row,
                0,
                f"internal:'topline_filter'!A{target_row}",
                formats.link(),
                code,
            )
            sheet.write(row, 1, by_code[code]["label"], formats.contents_label())
            sheet.write(row, 2, "topline_filter", formats.contents_sheet())
            row += 1
    row += 2
    for line in LEGEND:
        sheet.write(row, 1, line, formats.legend())
        row += 1
    sheet.freeze_panes(4, 0)
