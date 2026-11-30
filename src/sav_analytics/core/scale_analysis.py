"""Reliability, correlation PCA and paired means using the shared analysis population."""

from __future__ import annotations

import base64
import json
from io import BytesIO
from pathlib import Path
from typing import Any
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np
import pandas as pd
import xlsxwriter
from scipy import stats

from .association import AssociationError, load_analysis_data, numeric_analysis_series
from .filtering import FilterError
from .not_applicable import applicable_series
from .research_methods import MethodError
from .waves import wave_view

TITLES = {
    "reliability": "Надёжность шкалы",
    "pca": "Главные компоненты (PCA)",
    "paired": "Парное сравнение оценок",
}


def _selected_questions(project: dict, codes: list[str]) -> list[dict]:
    available = {}
    metadata = {item["name"]: item for item in project["inspection"]["variables"]}
    for question in project["configuration"]["questions"]:
        if question.get("role", "question") != "question":
            continue
        sources = question.get("source_variables") or []
        if question["question_type"] in {"numeric", "scale"} and len(sources) == 1:
            available[question["code"]] = question
        elif question["question_type"] == "matrix":
            for variable in sources:
                if variable in (question.get("special_items") or []):
                    continue
                key = f"matrix:{question['code']}:{variable}"
                label = metadata.get(variable, {}).get("label") or variable
                available[key] = {
                    **question, "source_variables": [variable],
                    "label": f"{question['label']} · {variable} {label}",
                }
    if any(code not in available for code in codes):
        raise MethodError("Выберите числовые вопросы, шкалы или пункты матрицы с ролью «Вопрос».")
    selected = [available[code] for code in codes]
    if len({q["source_variables"][0] for q in selected}) != len(codes):
        raise MethodError("Выбрана одна и та же переменная несколько раз.")
    return selected


def scale_analysis(
    path: str | Path, project: dict[str, Any], method: str,
    codes: list[str], components: int = 2,
) -> dict[str, Any]:
    if method not in TITLES:
        raise MethodError("Неизвестный метод анализа.")
    if not 2 <= len(codes) <= 30 or len(set(codes)) != len(codes):
        raise MethodError("Выберите от 2 до 30 разных вопросов.")
    if method == "paired" and len(codes) != 2:
        raise MethodError("Для парного сравнения нужны ровно два вопроса.")
    if method == "pca" and not 1 <= components <= len(codes):
        raise MethodError("Число компонентов должно быть от 1 до числа вопросов.")
    selected = _selected_questions(project, codes)
    sources = [{"kind": "question", "ref": q["code"]} for q in selected]
    try:
        data = load_analysis_data(path, project, [sources])
        problem = data.problems.get(0) or data.weight_problem
        if problem or data.frame is None:
            raise MethodError(problem or "Нет данных для выбранных вопросов.")
    except (AssociationError, FilterError) as exc:
        raise MethodError(str(exc)) from exc
    rows = pd.Series(True, index=data.frame.index) if data.mask is None else data.mask.fillna(False)
    minimum = max(30, len(codes) + 1)
    if not rows.any():
        raise MethodError(f"Нужно не меньше {minimum} полных ответов. В выбранной базе нет строк.")
    missing_columns = [q["source_variables"][0] for q in selected
                       if q["source_variables"][0] not in data.frame.columns]
    if missing_columns:
        raise MethodError("В массиве отсутствуют столбцы: " + ", ".join(missing_columns))
    values = [
        numeric_analysis_series(
            applicable_series(data.frame[q["source_variables"][0]], q), q
        ).to_numpy(dtype=float)
        for q in selected
    ]
    matrix = np.column_stack(values)
    complete = rows.to_numpy(dtype=bool) & np.isfinite(matrix).all(axis=1)
    x = matrix[complete]
    w = np.ones(len(x)) if data.weights is None else data.weights.to_numpy(dtype=float)[complete]
    if len(x) < minimum:
        raise MethodError(
            f"Нужно не меньше {minimum} полных ответов; доступно {len(x)}. "
            "Проверьте фильтр и пропуски."
        )
    if not np.isfinite(w).all() or (w <= 0).any():
        raise MethodError("Для анализа нужны конечные положительные веса.")
    w = w / w.max()  # Avoid overflow; estimates are invariant to weight scaling.
    effective = float(w.sum() ** 2 / (w @ w))
    if effective < 30 - 1e-10:
        raise MethodError(f"Эффективная база Киша {effective:.1f}; нужно не меньше 30.")
    w = w / w.sum()
    labels = [f"{q['code']} {q['label']}" for q in selected]
    result: dict[str, Any] = {
        "method": method, "title": TITLES[method], "codes": codes, "labels": labels,
        "base_before": int(rows.sum()), "base": len(x),
        "excluded": int(rows.sum()) - len(x), "effective_base": effective,
        "weighted": data.weights is not None,
        "revision": project["configuration"].get("revision"),
        "filter_id": project["configuration"].get("report_filter_id"),
        "settings": project["configuration"].get("report_settings") or {},
        "wave_view": wave_view(project),
        "question_rules": [{key: q.get(key) for key in (
            "code", "source_variables", "special_values", "not_applicable_values",
        )} for q in selected],
        "notes": [
            "Общий фильтр и выбор волн проекта; индивидуальные базы вопросов не применяются.",
            "Исключены целиком строки с пропуском, спецответом шкалы, "
            "неприменимым или бесконечным значением хотя бы одного выбранного вопроса.",
            "Минимум 30 полных ответов и эффективных наблюдений Киша.",
        ],
        "metrics": [], "tables": [],
    }
    if method == "paired":
        _paired(result, x, w)
    else:
        # Per-column scaling preserves correlations; raw alpha needs a common scale.
        magnitudes = np.max(np.abs(x), axis=0, keepdims=True)
        if method == "reliability":
            magnitudes = np.full_like(magnitudes, magnitudes.max())
        scaled = x / np.where(magnitudes > 0, magnitudes, 1.0)
        centered = scaled - w @ scaled
        covariance = (centered.T * w) @ centered
        constant_mask = (np.ptp(scaled, axis=0) == 0) | (np.diag(covariance) <= 0)
        if constant_mask.any():
            constant = [labels[i] for i in np.flatnonzero(constant_mask)]
            raise MethodError("Нет разброса ответов: " + ", ".join(constant))
        if method == "reliability":
            _reliability(result, covariance)
        else:
            _pca(result, covariance, components)
    try:
        json.dumps(result, allow_nan=False)
    except ValueError as exc:
        raise MethodError(
            "Числа слишком велики для устойчивого расчёта. Измените единицы шкалы."
        ) from exc
    return result


def _alpha(cov: np.ndarray) -> float | None:
    k = len(cov)
    total = float(cov.sum())
    if k < 2 or total <= np.finfo(float).eps * float(np.trace(cov)):
        return None
    return float(k / (k - 1) * (1 - np.trace(cov) / total))


def _reliability(result: dict, cov: np.ndarray) -> None:
    alpha = _alpha(cov)
    if alpha is None:
        raise MethodError("Сумма пунктов не имеет разброса: альфа Кронбаха не определена.")
    sd = np.sqrt(np.diag(cov))
    correlation = cov / np.outer(sd, sd)
    result["metrics"] = [
        ["Альфа Кронбаха", alpha], ["Стандартизованная альфа", _alpha(correlation)],
    ]
    rows = []
    for i, label in enumerate(result["labels"]):
        rest = np.delete(np.delete(cov, i, axis=0), i, axis=1)
        denominator = float(cov[i, i] * rest.sum())
        item_total = (
            float((cov[i].sum() - cov[i, i]) / np.sqrt(denominator))
            if denominator > 0 else None
        )
        rows.append([label, item_total, _alpha(rest)])
    result["tables"] = [{
        "title": "Диагностика пунктов",
        "columns": ["Пункт", "Корреляция с суммой остальных", "Альфа без пункта"], "rows": rows,
    }]
    result["conclusion"] = (
        "Альфа отрицательна: проверьте обратные пункты и состав шкалы."
        if alpha < 0 else
        "Оцените согласованность вместе с содержанием пунктов. "
        "Высокая альфа сама по себе не доказывает одномерность или валидность шкалы."
    )
    result["notes"] += [
        "α = k/(k−1) × (1 − сумма дисперсий пунктов / дисперсия их суммы). "
        "Стандартизованная альфа считается по корреляционной матрице.",
        "Обратные пункты предварительно перекодируйте. Автоматического разворота нет.",
        "При удалении пункта база остаётся той же. Для двух пунктов альфа без пункта "
        "не определена; пустая ячейка означает неприменимость.",
        "Описательная оценка; p-value и множественные сравнения не применяются. "
        "На весах используется взвешенная ковариационная матрица.",
    ]


def _pca(result: dict, cov: np.ndarray, components: int) -> None:
    sd = np.sqrt(np.diag(cov))
    correlation = cov / np.outer(sd, sd)
    try:
        eigenvalues, vectors = np.linalg.eigh(correlation)
    except np.linalg.LinAlgError as exc:
        raise MethodError(
            "Не удалось разложить матрицу. Проверьте разброс и масштабы данных."
        ) from exc
    eigenvalues = np.maximum(eigenvalues[::-1], 0)
    vectors = vectors[:, ::-1]
    # Orient largest absolute loading positively for reproducible presentation.
    for j in range(len(eigenvalues)):
        if vectors[np.argmax(np.abs(vectors[:, j])), j] < 0:
            vectors[:, j] *= -1
    shares = eigenvalues / eigenvalues.sum()
    loadings = vectors[:, :components] * np.sqrt(eigenvalues[:components])
    result["metrics"] = [
        ["Выбрано компонентов", components],
        ["Объяснённая дисперсия, %", float(shares[:components].sum() * 100)],
    ]
    result["tables"] = [
        {"title": "Объяснённая дисперсия", "columns": [
            "Компонент", "Собственное значение", "Доля, %", "Накопленная доля, %",
        ], "rows": [
            [i + 1, float(value), float(shares[i] * 100), float(shares[:i+1].sum() * 100)]
            for i, value in enumerate(eigenvalues)
        ]},
        {"title": "Нагрузки компонентов", "columns": [
            "Пункт", *[f"Компонент {i+1}" for i in range(components)],
        ], "rows": [[label, *map(float, loadings[i])]
                    for i, label in enumerate(result["labels"])]},
    ]
    result["conclusion"] = (
        "Сопоставьте большие по модулю нагрузки с содержанием вопросов. "
        "Число компонентов выбирает аналитик; PCA не подтверждает скрытые факторы."
    )
    result["notes"] += [
        "PCA корреляционной матрицы: все вопросы стандартизованы, вращение не применяется. "
        "Нагрузка = собственный вектор × корень собственного значения.",
        "На весах стандартизация и корреляции взвешенные. Это описательное разложение, "
        "без p-value и множественных сравнений; баллы респондентов не сохраняются.",
        "При одинаковых собственных значениях отдельные направления не уникальны.",
    ]


def _paired(result: dict, x: np.ndarray, w: np.ndarray) -> None:
    with np.errstate(over="ignore"):
        raw_difference = x[:, 1] - x[:, 0]
    if not np.isfinite(raw_difference).all():
        raise MethodError("Разность оценок слишком велика. Измените единицы шкалы.")
    magnitude = float(np.max(np.abs(raw_difference))) or 1.0
    difference = raw_difference / magnitude
    mean = float(w @ difference)
    variance = float(w @ ((difference - mean) ** 2) / (1 - w @ w))
    if np.ptp(difference) == 0 or variance <= 0:
        raise MethodError("Разность оценок постоянна: парный t-тест и его интервал не определены.")
    sd = float(np.sqrt(variance))
    se = sd / np.sqrt(result["effective_base"])
    t = mean / se
    df = result["effective_base"] - 1
    p = float(2 * stats.t.sf(abs(t), df))
    delta = float(stats.t.ppf(0.975, df) * se)
    result["metrics"] = [
        ["Средняя первая оценка", float(w @ x[:, 0])],
        ["Средняя вторая оценка", float(w @ x[:, 1])],
        ["Разность: вторая − первая", mean * magnitude],
        ["95% ДИ: нижняя граница", (mean - delta) * magnitude],
        ["95% ДИ: верхняя граница", (mean + delta) * magnitude],
        ["t", float(t)], ["Степени свободы", df], ["p-value", p], ["d_z Коэна", mean / sd],
    ]
    result["conclusion"] = (
        "Обнаружено различие средних парных оценок (p < 0,05)."
        if p < .05 else "Данных недостаточно, чтобы подтвердить различие средних (p ≥ 0,05)."
    )
    result["notes"] += [
        "Одна строка — один респондент с двумя оценками в сопоставимых единицах. "
        "Разные независимые волны нельзя объединять в пары по номеру строки.",
        "Двусторонний парный t-тест, H₀: средняя разность второй и первой равна нулю. "
        "Независимость респондентов; для точного теста разности имеют нормальное распределение.",
        "t = средняя разность / (SD разности / √n_eff); df = n_eff − 1; "
        "d_z = средняя разность / SD разности. Один выбранный тест, без поправки "
        "за множественность; повторные запуски не образуют контролируемое семейство.",
    ]
    if result["weighted"]:
        result["notes"].append(
            "ПРИБЛИЖЁННЫЙ взвешенный тест и 95% ДИ по базе Киша. "
            "SD² = Σw(d−mean)² / (Σw−Σw²/Σw); страты и кластеры не учитываются."
        )


def analysis_bundle(result: dict[str, Any]) -> str:
    """Export this exact result, never a second calculation or respondent-level data."""
    workbook_bytes = BytesIO()
    with xlsxwriter.Workbook(workbook_bytes, {
        "in_memory": True, "strings_to_formulas": False, "strings_to_urls": False,
    }) as workbook:
        sheet = workbook.add_worksheet("Analysis")
        header = workbook.add_format({"bold": True, "bg_color": "#DCEFE5"})
        number = workbook.add_format({"num_format": "0.000000"})
        sheet.set_column(0, 0, 54)
        sheet.set_column(1, 31, 20, number)
        sheet.freeze_panes(1, 1)
        rows = [
            [result["title"]], ["База до исключений", result["base_before"]],
            ["Полная база", result["base"]], ["Исключено", result["excluded"]],
            ["Эффективная база Киша", result["effective_base"]],
            ["Взвешено", "Да" if result["weighted"] else "Нет"],
            *result["metrics"], [result["conclusion"]],
        ]
        if result["method"] == "paired":
            rows += [["Первая оценка", result["labels"][0]],
                     ["Вторая оценка", result["labels"][1]]]
        for row, values in enumerate(rows):
            sheet.write_row(row, 0, values)
        row = len(rows) + 1
        for table in result["tables"]:
            sheet.write(row, 0, table["title"], header)
            sheet.write_row(row + 1, 0, table["columns"], header)
            for offset, values in enumerate(table["rows"], start=2):
                sheet.write_row(row + offset, 0, values)
            row += len(table["rows"]) + 4
        notes = workbook.add_worksheet("Methodology")
        notes.set_column(0, 0, 110)
        wrapped = workbook.add_format({"text_wrap": True, "valign": "top"})
        for i, note in enumerate(result["notes"]):
            notes.write(i, 0, note, wrapped)
            notes.set_row(i, 60)
    audit = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)
    bundle = BytesIO()
    with ZipFile(bundle, "w", ZIP_DEFLATED) as archive:
        archive.writestr("analysis.xlsx", workbook_bytes.getvalue())
        archive.writestr("statistics.txt", result["title"] + "\n\n" + audit)
    return base64.b64encode(bundle.getvalue()).decode("ascii")
