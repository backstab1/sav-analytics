"""Statistics for a report row, independent of worksheet rendering."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import pandas as pd

from ..statistics import StatisticalTestResult, effective_sample_size
from .models import StatisticalAuditEntry
from .statistics import (
    balance_result,
    find_wave_target,
    mean_test,
    pairwise_balance_entries,
    pairwise_mean_entries,
    pairwise_proportion_entries,
    proportion_test,
    record_total_comparison,
    record_wave_comparison,
    unweighted_mean_context,
    unweighted_mean_test,
    unweighted_proportion_context,
    unweighted_proportion_test,
    wave_mean_test,
    wave_proportion_test,
)


@dataclass(frozen=True)
class MetricCell:
    value: float | None
    base: int
    result: StatisticalTestResult | None
    wave_target: dict[str, Any] | None
    wave_result: StatisticalTestResult | None
    comparisons: list[StatisticalAuditEntry | None]
    pairwise: list[StatisticalAuditEntry]
    denominator: float | None = None


@dataclass(frozen=True)
class MetricRow:
    cells: list[MetricCell]
    pairwise: dict[tuple[int, int], StatisticalTestResult | None]
    audit_entries: list[StatisticalAuditEntry]


def calculate_proportion_row(
    columns: list[dict[str, Any]],
    outcome: pd.Series,
    eligible_mask: pd.Series,
    statistical_settings: dict[str, Any],
    audit_context: tuple[str, str, str],
    label: str,
) -> MetricRow:
    total_mask = columns[0]["mask"]
    pairwise_cache: dict[tuple[int, int], StatisticalTestResult | None] = {}
    weights = statistical_settings["weights"]
    vectorized = (
        unweighted_proportion_context(outcome, eligible_mask, columns)
        if weights is None
        else None
    )
    # Строка сначала считается целиком и только потом пишется: число знаков
    # выбирается для всей строки, а решить это можно лишь после последней
    # колонки. Порядок записей аудита тот же, что при записи по ходу.
    cells: list[MetricCell] = []
    audit_entries: list[StatisticalAuditEntry] = []
    selected = outcome.fillna(False).astype(bool) if weights is not None else outcome
    for position, column in enumerate(columns):
        if vectorized is None:
            mask = column["mask"] & eligible_mask
            base = int(mask.sum())
            denominator = float(weights[mask].sum())
            # Use the same mask and summation order as the significance path.
            value = float(weights[mask & selected].sum() / denominator) if denominator else None
            result = proportion_test(
                outcome,
                total_mask,
                column,
                eligible_mask,
                columns,
                statistical_settings,
            )
        else:
            base = vectorized.bases[position]
            denominator = float(base)
            value = float(vectorized.successes[position]) / base if base else None
            result = unweighted_proportion_test(
                vectorized,
                position,
                column,
                columns,
                statistical_settings,
            )
        total_entry = record_total_comparison(
            audit_entries, audit_context, label, column, columns, result
        )
        wave_target, wave_result = wave_proportion_test(
            outcome, column, eligible_mask, columns, statistical_settings
        )
        wave_entry = record_wave_comparison(
            audit_entries, audit_context, label, column, columns, wave_target, wave_result
        )
        pairwise = pairwise_proportion_entries(
            outcome,
            column,
            eligible_mask,
            columns,
            statistical_settings,
            audit_entries,
            audit_context,
            label,
            pairwise_cache,
            vectorized,
        )
        cells.append(
            MetricCell(
                value, base, result, wave_target, wave_result,
                [total_entry, wave_entry], pairwise, denominator,
            )
        )
    return MetricRow(cells, pairwise_cache, audit_entries)


def calculate_numeric_row(
    columns: list[dict[str, Any]],
    series: pd.Series,
    base_mask: pd.Series,
    statistical_settings: dict[str, Any],
    audit_context: tuple[str, str, str],
    label: str,
    metric: str,
) -> MetricRow:
    is_mean = metric == "mean"
    pairwise_cache: dict[tuple[int, int], StatisticalTestResult | None] = {}
    weights = statistical_settings["weights"]
    mean_context = (
        unweighted_mean_context(series, base_mask, columns)
        if is_mean and weights is None
        else None
    )
    cells: list[MetricCell] = []
    audit_entries: list[StatisticalAuditEntry] = []
    for index, column in enumerate(columns):
        mask = column["mask"] & base_mask
        numeric = pd.to_numeric(series[mask], errors="coerce").dropna()
        numeric_weights = weights.loc[numeric.index] if weights is not None else None
        base = len(numeric)
        denominator = float(numeric_weights.sum()) if numeric_weights is not None else float(base)
        value: float | None
        if numeric.empty:
            value = None
        elif numeric_weights is not None:
            value = _weighted_numeric_metric(numeric, numeric_weights, metric, denominator)
        elif is_mean:
            value = float(numeric.mean())
        elif metric == "median":
            value = float(numeric.median())
        elif metric == "min":
            value = float(numeric.min())
        elif metric == "max":
            value = float(numeric.max())
        elif metric == "std":
            value = float(numeric.std(ddof=1)) if len(numeric) > 1 else None
        else:
            std = float(numeric.std(ddof=1)) if len(numeric) > 1 else None
            value = std / math.sqrt(len(numeric)) if std is not None else None
        result = None
        total_entry = None
        if is_mean:
            result = (
                unweighted_mean_test(
                    mean_context,
                    index,
                    column,
                    columns,
                    statistical_settings,
                )
                if mean_context is not None
                else mean_test(
                    series,
                    columns[0]["mask"],
                    column,
                    base_mask,
                    columns,
                    statistical_settings,
                )
            )
            total_entry = record_total_comparison(
                audit_entries, audit_context, label, column, columns, result
            )
        wave_target = None
        wave_result = None
        wave_entry = None
        if is_mean:
            wave_target, wave_result = wave_mean_test(
                series, column, base_mask, columns, statistical_settings
            )
            wave_entry = record_wave_comparison(
                audit_entries,
                audit_context,
                label,
                column,
                columns,
                wave_target,
                wave_result,
            )
        pairwise: list[StatisticalAuditEntry] = []
        if is_mean:
            pairwise = pairwise_mean_entries(
                series,
                column,
                base_mask,
                columns,
                statistical_settings,
                audit_entries,
                audit_context,
                label,
                pairwise_cache,
                mean_context,
            )
        cells.append(
            MetricCell(
                value if value is not None and math.isfinite(value) else None,
                base, result, wave_target, wave_result, [total_entry, wave_entry],
                pairwise, denominator,
            )
        )
    return MetricRow(cells, pairwise_cache, audit_entries)


def _weighted_numeric_metric(
    values: pd.Series, weights: pd.Series, metric: str, weight_sum: float,
) -> float | None:
    mean = float((values * weights).sum() / weight_sum)
    if metric == "mean":
        return mean
    if metric == "median":
        ordered = pd.DataFrame({"value": values, "weight": weights}).sort_values("value")
        cumulative = ordered["weight"].cumsum()
        return float(ordered.loc[cumulative >= weight_sum / 2, "value"].iloc[0])
    if metric == "min":
        return float(values.min())
    if metric == "max":
        return float(values.max())
    denominator = weight_sum - float((weights**2).sum()) / weight_sum
    if denominator <= 0:
        return None
    variance = float((weights * (values - mean) ** 2).sum() / denominator)
    if metric == "std":
        return math.sqrt(variance)
    return math.sqrt(variance / effective_sample_size(weights))


def calculate_balance_row(
    columns: list[dict[str, Any]],
    scores: pd.Series,
    eligible_mask: pd.Series,
    settings: dict[str, Any],
    audit_context: tuple[str, str, str],
    label: str,
    method: str,
) -> MetricRow:
    total_mask = columns[0]["mask"] & eligible_mask
    pairwise_cache: dict[tuple[int, int], StatisticalTestResult | None] = {}
    cells: list[MetricCell] = []
    audit_entries: list[StatisticalAuditEntry] = []
    weights = settings["weights"]
    for column in columns:
        current_mask = column["mask"] & eligible_mask
        base = int(current_mask.sum())
        column_weights = weights[current_mask] if weights is not None else None
        denominator = float(column_weights.sum()) if column_weights is not None else float(base)
        if not base:
            value = None
        elif column_weights is None:
            value = float(scores[current_mask].mean())
        else:
            value = float(
                (scores[current_mask] * column_weights).sum()
                / denominator
            )
        total_result = None
        total_entry = None
        if column.get("compare_to_total"):
            total_result = balance_result(
                scores,
                current_mask,
                total_mask & ~column["mask"],
                settings,
                columns,
                column,
                method,
            )
            total_entry = record_total_comparison(
                audit_entries, audit_context, label, column, columns, total_result
            )
        wave_target = find_wave_target(column, columns, settings)
        wave_result = None
        wave_entry = None
        if wave_target is not None:
            wave_result = balance_result(
                scores,
                current_mask,
                wave_target["mask"] & eligible_mask,
                settings,
                columns,
                column,
                method,
            )
            wave_entry = record_wave_comparison(
                audit_entries,
                audit_context,
                label,
                column,
                columns,
                wave_target,
                wave_result,
            )
        pairwise = pairwise_balance_entries(
            scores,
            column,
            eligible_mask,
            columns,
            settings,
            audit_entries,
            audit_context,
            label,
            method,
            pairwise_cache,
        )
        cells.append(
            MetricCell(
                value, base, total_result, wave_target, wave_result,
                [total_entry, wave_entry], pairwise, denominator,
            )
        )
    return MetricRow(cells, pairwise_cache, audit_entries)
