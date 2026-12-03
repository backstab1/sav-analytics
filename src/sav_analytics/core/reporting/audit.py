"""Render statistical test records as workbook comments and a text audit."""

from __future__ import annotations

import math
from datetime import datetime
from typing import Any, TextIO

from ... import __version__
from ..filtering import FilterError, describe_rule
from ..statistics import OverallTestResult, StatisticalTestResult
from .models import StatisticalAuditEntry

# Шапка аудита. Второе примечание отвечает на вопрос, который иначе задаёт
# каждый, кто читает файл внимательно: у границы принятия решения тест и
# интервал считают разброс по-разному и потому расходятся.
_AUDIT_NOTES = (
    "Примечание: статистическая значимость рассчитана в модели независимых "
    "наблюдений и сама по себе не подтверждает репрезентативность выборки.",
    "Примечание о доверительных интервалах для долей: проверка гипотезы использует "
    "объединённую (pooled) оценку дисперсии, а интервал строится по раздельным "
    "дисперсиям групп. Это стандартное сочетание, но у границы принятия решения оно "
    "выглядит противоречиво: тест может дать «незначимо», тогда как интервал не "
    "накрывает ноль. Решение о значимости всегда принимается по тесту.",
)


def comparison_scheme_line(banner: dict[str, Any]) -> str:
    """Строка шапки аудита: с кем сравнивались подгруппы."""
    if (banner.get("compare_target") or "rest") == "total":
        return (
            "Схема сравнения: подгруппа против Total. Total включает саму подгруппу, "
            "поэтому выборки пересекаются, различия систематически занижены, а вывод "
            "сдвинут в сторону «незначимо». Режим включён вручную ради совпадения с "
            "клиентскими макросами; статистически корректная схема — против остальных."
        )
    return (
        "Схема сравнения: подгруппа против остальных респондентов блока "
        "(Rest = Total − Subgroup). Total остаётся описательной колонкой и в тестах "
        "не участвует."
    )


def secondary_significant(result: StatisticalTestResult | None, settings: dict[str, Any]) -> bool:
    """Значимо ли различие на втором уровне доверия, но не на основном.

    Второй тест не выполняется. Порог выводится из скорректированного alpha
    основного: множитель (1 − второй уровень) / (1 − основной) сохраняет
    поправку Bonferroni внутри того же семейства сравнений.
    """
    secondary = settings.get("secondary_confidence_level")
    if (
        not secondary
        or result is None
        or not result.performed
        or result.significant
        or result.p_value is None
    ):
        return False
    alpha = result.alpha * (1 - secondary) / (1 - settings["confidence_level"])
    return result.p_value < alpha


def _result_side(result: StatisticalTestResult) -> str | None:
    if result.direction in {"higher", "lower"}:
        return result.direction
    if result.difference > 0:
        return "higher"
    if result.difference < 0:
        return "lower"
    return None


def _lower_letter(group: str) -> str:
    letter, separator, label = group.partition(" — ")
    return f"{letter.lower()}{separator}{label}"


def _format_pairwise_note(
    entries: list[StatisticalAuditEntry], settings: dict[str, Any] | None = None
) -> str | None:
    """Короткая сводка попарных сравнений: с кем ячейка расходится значимо.

    На втором уровне доверия буква колонки строчная — как у Qualtrics и в
    SPSS Custom Tables: заглавная значит основной уровень, строчная — мягкий.
    """
    lines = []
    for direction, caption in (("higher", "Значимо выше"), ("lower", "Значимо ниже")):
        labels = [
            entry.group_b
            for entry in entries
            if entry.result is not None
            and entry.result.significant
            and entry.result.direction == direction
        ]
        if labels:
            lines.append(f"{caption}: " + ", ".join(labels))
    secondary = (settings or {}).get("secondary_confidence_level")
    if secondary:
        level = f"{secondary * 100:g}"
        for direction, caption in (("higher", "Значимо выше"), ("lower", "Значимо ниже")):
            weak = [
                _lower_letter(entry.group_b)
                for entry in entries
                if entry.result is not None
                and secondary_significant(entry.result, settings or {})
                and _result_side(entry.result) == direction
            ]
            if weak:
                lines.append(f"{caption} при {level}%: " + ", ".join(weak))
    return "\n".join(lines) or None


def cell_note(
    settings: dict[str, Any],
    entries: list[StatisticalAuditEntry],
    pairwise: list[StatisticalAuditEntry],
) -> str | None:
    """Примечание к ячейке: сводка попарных сравнений и, по настройке, детали.

    Детали рендерятся тем же кодом, что и `statistics.txt`, поэтому примечание
    не может разойтись с аудитом. Без включённой настройки поведение прежнее —
    только сводка, иначе примечание встанет почти на каждую посчитанную ячейку
    и утяжелит книгу.
    """
    blocks = [note for note in (_format_pairwise_note(pairwise, settings),) if note]
    if settings["show_p_values"]:
        blocks.extend(
            "\n".join(line.strip() for line in render_audit_entry(entry))
            for entry in (*entries, *pairwise)
        )
    elif settings.get("note_skip_reasons"):
        # Режим «только причины пропуска»: протокол тех тестов этой ячейки,
        # которые не выполнялись, — тем же текстом, что в statistics.txt.
        # Посчитанные тесты сюда не попадают: иначе примечание стояло бы
        # почти на каждой ячейке, от чего и защищает выключенный p-value.
        blocks.extend(
            "\n".join(line.strip() for line in render_audit_entry(entry))
            for entry in (*entries, *pairwise)
            if entry.result is None or not entry.result.performed
        )
    return "\n\n".join(blocks) or None


class StatisticsAuditWriter:
    def __init__(
        self,
        stream: TextIO,
        project: dict[str, Any],
        banner: dict[str, Any],
        configuration: dict[str, Any],
        settings: dict[str, Any],
    ) -> None:
        self.stream = stream
        self.current_sheet: str | None = None
        self.current_question: tuple[str, str] | None = None
        self.current_row: str | None = None
        self.entry_count = 0
        report_filter = report_filter_line(project, configuration)
        lines = [
            "СТАТИСТИЧЕСКИЙ АУДИТ ТОПЛАЙНА",
            f"Проект: {project['name']}",
            f"Исходный SAV: {project.get('original_filename', 'source.sav')}",
            *source_lines(project, configuration),
            f"Дата расчёта: {datetime.now().astimezone().isoformat(timespec='seconds')}",
            f"Баннер: {banner.get('name', 'Total')}",
            f"Общий фильтр: {report_filter}",
            f"Вес: {settings['weight_label'] or 'не используется'}",
            f"Уровень доверия: {audit_number(settings['confidence_level'] * 100)}%",
            *_secondary_level_lines(settings),
            *_overall_test_lines(settings),
            f"Bonferroni: {'включена' if settings['bonferroni'] else 'выключена'}",
            f"Порог малой базы: N < {settings['minimum_base']}",
            output_line(settings),
            *_analytical_block_lines(configuration),
            "",
            comparison_scheme_line(banner),
            "",
            *_AUDIT_NOTES,
        ]
        self.stream.write("\n".join(lines) + "\n")

    def write_entries(self, entries: list[StatisticalAuditEntry]) -> None:
        for entry in entries:
            lines: list[str] = []
            if entry.sheet != self.current_sheet:
                lines.extend(["", f"=== {entry.sheet} ==="])
                self.current_sheet = entry.sheet
                self.current_question = None
                self.current_row = None
            question_key = (entry.question_code, entry.question_label)
            if question_key != self.current_question:
                lines.extend(["", f"[{entry.question_code}] {entry.question_label}"])
                self.current_question = question_key
                self.current_row = None
            if entry.row_label != self.current_row:
                lines.append(f"  Строка: {entry.row_label}")
                self.current_row = entry.row_label
            lines.extend(render_audit_entry(entry))
            self.stream.write("\n".join(lines) + "\n")
            self.entry_count += 1

    def finish(self) -> None:
        if self.entry_count == 0:
            self.stream.write("\nСтатистические сравнения не включены.\n")


def _analytical_block_lines(configuration: dict[str, Any]) -> list[str]:
    groups: dict[str, list] = {}
    for question in configuration["questions"]:
        if question.get("nested_group") and question["included_in_report"]:
            groups.setdefault(question["nested_group"]["id"], []).append(question)
    return [
        f"Аналитический блок: {members[0]['nested_group']['label']}; "
        f"вопросы: {', '.join(q['code'] for q in members)}; "
        "база и правила пропусков каждого вопроса сохранены; "
        "сравнения между вопросами не выполняются."
        for members in groups.values()
    ]


_OUTPUT_LABELS = {
    "distribution": "распределение",
    "mean": "среднее",
    "top2": "Top-2",
    "bottom2": "Bottom-2",
    "median": "медиана",
    "min": "минимум",
    "max": "максимум",
    "std": "стандартное отклонение",
    "stderr": "стандартная ошибка",
}


def _render_overall(result: OverallTestResult) -> list[str]:
    lines = [
        f"      Метод: {result.method}",
        "      Базы колонок: " + "; ".join(str(base) for base in result.bases),
    ]
    if result.min_expected is not None:
        lines.append(f"      Наименьшая ожидаемая частота: {audit_number(result.min_expected)}")
    if getattr(result, "effective_bases", None):
        lines.append(
            "      Эффективные базы: "
            + "; ".join(audit_number(base) for base in result.effective_bases)
        )
        lines.append("      Взвешенный тест: p-value приближённый, размер колонки — n_eff")
    if not result.performed:
        lines.append(f"      Статус: пропущен. Причина: {result.reason}")
        return lines
    if getattr(result, "pearson_statistic", None) is not None:
        pearson = audit_number(result.pearson_statistic)
        lines.append(f"      χ² Пирсона по взвешенной таблице: {pearson}")
        lines.append(f"      Средний дизайн-эффект: {audit_number(result.design_effect)}")
    statistic = "χ²" if result.method == "Хи-квадрат Пирсона" else "F"
    lines.append(f"      {statistic}={audit_number(result.statistic)}")
    degrees = "; ".join(audit_number(value) for value in result.degrees_of_freedom)
    lines.append(f"      df={degrees}")
    lines.append(f"      p-value={_p_value(result.p_value)}")
    lines.append(f"      alpha: {audit_number(result.alpha)}")
    lines.append(f"      Решение: {'значимо' if result.significant else 'незначимо'}")
    return lines


def _overall_test_lines(settings: dict[str, Any]) -> list[str]:
    if not settings.get("overall_tests"):
        return []
    return [
        "Общие тесты: хи-квадрат Пирсона для распределений, Welch ANOVA для средних; "
        "на взвешенных данных хи-квадрат с поправкой Rao–Scott (F, как survey::svychisq), "
        "Welch ANOVA приближённый по n_eff"
    ]


def _secondary_level_lines(settings: dict[str, Any]) -> list[str]:
    secondary = settings.get("secondary_confidence_level")
    if not secondary:
        return []
    return [
        f"Второй уровень доверия: {secondary * 100:g}% — различия только на нём "
        "отмечены в примечаниях строчной буквой"
    ]


def source_lines(project: dict[str, Any], configuration: dict[str, Any]) -> list[str]:
    """Чем собран файл: исходник, версия настроек и приложения.

    Без этих строк книгу и аудит нельзя воспроизвести без доступа к живому
    проекту: имя файла не отличает одну выгрузку массива от другой, а
    настройки меняются после сборки (роадмап, P1.6).
    """
    source = project.get("source") or {}
    return [
        f"SHA-256 исходного SAV: {source.get('sha256') or 'не записан'}",
        *(
            [f"SHA-256 рабочего SAV: {source['dataset_sha256']}"]
            if source.get("dataset_sha256") and source["dataset_sha256"] != source.get("sha256")
            else []
        ),
        f"Ревизия конфигурации: {configuration.get('revision', 'не записана')}",
        f"Версия приложения: {__version__}",
    ]


def output_line(settings: dict[str, Any]) -> str:
    """Что выведено в книгу: без этой строки аудит не объясняет отсутствующие строки."""
    scale = settings.get("scale_metrics", ("distribution", "mean", "top2", "bottom2"))
    numeric = settings.get("numeric_metrics", ("mean", "median", "min", "max", "std", "stderr"))
    size = settings.get("scale_box", 2)

    def scale_label(item: str) -> str:
        if item in {"top2", "bottom2"}:
            return f"{'Top' if item == 'top2' else 'Bottom'}-{size}"
        return _OUTPUT_LABELS[item]

    return (
        f"Вывод: шкалы — {', '.join(scale_label(item) for item in scale)}; "
        f"числовые — {', '.join(_OUTPUT_LABELS[item] for item in numeric)}; "
        f"знаков после запятой: доли {settings.get('percent_decimals', 0)}, "
        f"средние {settings.get('mean_decimals', 1)}"
        + ("; под долями — число ответивших, N" if settings.get("show_counts") else "")
        + ("; % по строке" if settings.get("row_percents") else "")
        + ("; % от общего" if settings.get("table_percents") else "")
        + (
            "; ранжирование — "
            + ", ".join(
                "средний ранг" if metric == "mean" else "распределение мест"
                for metric in settings.get("ranking_metrics", ("distribution", "mean"))
            )
            if settings.get("ranking_present")
            else ""
        )
    )


def report_filter_line(project: dict[str, Any], configuration: dict[str, Any]) -> str:
    """Название общего фильтра и его правило тем же текстом, что в редакторе."""
    report_filter_id = configuration.get("report_filter_id")
    if not report_filter_id:
        return "не используется"
    selected_filter = next(
        (item for item in configuration.get("filters", []) if item["id"] == report_filter_id),
        None,
    )
    if selected_filter is None:
        return str(report_filter_id)
    try:
        rule = describe_rule(selected_filter["rule"], {**project, "configuration": configuration})
    except FilterError:
        return str(selected_filter["name"])
    return f"{selected_filter['name']} — {rule}"


def render_audit_entry(entry: StatisticalAuditEntry) -> list[str]:
    if entry.overall is not None:
        return [f"    {entry.comparison}: {entry.group_a}", *_render_overall(entry.overall)]
    lines = [
        f"    {entry.comparison}: {entry.group_a} vs {entry.group_b}",
    ]
    result = entry.result
    if result is None:
        lines.append(f"      Статус: пропущен. Причина: {entry.reason or 'Тест неприменим.'}")
        return lines
    lines.append(f"      Метод: {result.method}")
    if result.group_bases is not None:
        lines.append(f"      Базы: N1={result.group_bases[0]}; N2={result.group_bases[1]}")
    if result.group_successes is not None:
        lines.append(
            "      Числители: "
            f"n1={audit_number(result.group_successes[0])}; "
            f"n2={audit_number(result.group_successes[1])}"
        )
    if result.group_weight_sums is not None:
        lines.append(
            f"      Суммы весов: sum_w1={audit_number(result.group_weight_sums[0])}; "
            f"sum_w2={audit_number(result.group_weight_sums[1])}"
        )
    if result.effective_bases is not None:
        lines.append(
            f"      Эффективные базы: n_eff1={audit_number(result.effective_bases[0])}; "
            f"n_eff2={audit_number(result.effective_bases[1])}"
        )
    if result.group_estimates is not None:
        if result.method == "z-test":
            estimate_label = "Доли"
        elif "z-test" in result.method:
            estimate_label = "Балансы"
        else:
            estimate_label = "Средние"
        estimates = result.group_estimates
        lines.append(
            f"      {estimate_label}: group1={audit_number(estimates[0])}; "
            f"group2={audit_number(estimates[1])}"
        )
    if result.group_variances is not None:
        variances = result.group_variances
        lines.append(
            f"      Дисперсии: var1={audit_number(variances[0])}; var2={audit_number(variances[1])}"
        )
        variance_bases = result.effective_bases or result.group_bases
        if variance_bases is not None:
            standard_errors = (
                math.sqrt(variances[0] / variance_bases[0]),
                math.sqrt(variances[1] / variance_bases[1]),
            )
            lines.append(
                f"      Стандартные ошибки: se1={audit_number(standard_errors[0])}; "
                f"se2={audit_number(standard_errors[1])}"
            )
    if result.expected_frequencies is not None:
        lines.append(
            "      Ожидаемые частоты 2×2: "
            + "; ".join(audit_number(value) for value in result.expected_frequencies)
        )
    difference = result.difference * 100 if "z-test" in result.method else result.difference
    difference_unit = " п.п." if "z-test" in result.method else ""
    lines.append(f"      Разница: {audit_number(difference)}{difference_unit}")
    if result.confidence_interval is not None:
        interval = result.confidence_interval
        if "z-test" in result.method:
            interval = (interval[0] * 100, interval[1] * 100)
        lines.append(
            f"      Доверительный интервал: [{audit_number(interval[0])}; "
            f"{audit_number(interval[1])}]"
        )
    if not result.performed:
        lines.append(f"      Статус: пропущен. Причина: {result.reason}")
        lines.append(f"      Скорректированный alpha: {audit_number(result.alpha)}")
        return lines
    statistic_name = "z" if "z-test" in result.method else "t"
    lines.append(f"      {statistic_name}={audit_number(result.statistic)}")
    if result.degrees_of_freedom is not None:
        lines.append(f"      df={audit_number(result.degrees_of_freedom)}")
    lines.append(f"      p-value={_p_value(result.p_value)}")
    lines.append(f"      Скорректированный alpha: {audit_number(result.alpha)}")
    decision = "значимо" if result.significant else "незначимо"
    lines.append(f"      Решение: {decision}; направление={result.direction}")
    if result.approximate:
        lines.append("      Характер теста: приближённый")
    return lines


def audit_number(value: float | int | None) -> str:
    if value is None:
        return "—"
    return f"{value:.6f}"


def _p_value(value: float | None) -> str:
    if value is None:
        return "—"
    return "<0.000001" if value < 0.000001 else audit_number(value)
