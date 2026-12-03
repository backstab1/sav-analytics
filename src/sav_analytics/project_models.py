from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .core.models import QuestionType, VariableRole

# 1 — настройки расчёта хранились на каждом баннере.
# 2 — они живут только в configuration.report_settings, баннер несёт название и блоки.
# 3 — колонки сохранённой таблицы — явные блоки вместо списка переменных с флагом
#     вложенности, который делил список на пары по порядку.
# 4 — несколько книг отчёта: `reports` и `active_report_id`. Активная книга
#     по-прежнему в report_banner_id / report_filter_id / report_settings,
#     у остальных значения в их записи (core/report_books.py).
CONFIGURATION_SCHEMA_VERSION = 4


class InvalidStoredProjectError(ValueError):
    pass


class _StoredModel(BaseModel):
    # Forward-compatible readers preserve fields introduced by newer application code.
    model_config = ConfigDict(extra="allow")


class StoredSource(_StoredModel):
    size: int = Field(ge=1)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    generation: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    dataset_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class StoredQuestion(_StoredModel):
    ranking_encoding: Literal["rank_per_item", "item_per_rank"] | None = None
    code: str = Field(min_length=1, max_length=64)
    label: str = Field(min_length=1)
    question_type: QuestionType
    role: VariableRole
    source_variables: list[str] = Field(min_length=1)
    valid_count: int = Field(ge=0)
    missing_count: int = Field(ge=0)
    included_in_report: bool


class StoredConfigurationEntity(_StoredModel):
    id: UUID


class StoredReportSettings(_StoredModel):
    ranking_metrics: list[Literal["distribution", "mean"]] = Field(
        default_factory=lambda: ["distribution", "mean"], min_length=1
    )
    compare_to_total: bool
    compare_target: Literal["rest", "total"]
    compare_pairwise: bool
    confidence_level: float = Field(gt=0, lt=1)
    bonferroni: bool
    # Со значением по умолчанию, а не обязательным полем: проекты, сохранённые
    # до появления настройки, обязаны открываться без миграции и без бампа
    # `schema_version` — форма файла не менялась, к ней добавился ключ.
    show_p_values: bool = False
    note_skip_reasons: bool = False
    minimum_base: int = Field(ge=1, le=100_000)
    weight_variable: str | None
    calculated_weight_id: UUID | None
    wave_comparison: Literal["none", "previous", "control"]
    wave_control_value: str | int | float | None
    # Появились позже схемы 2 и тоже со значениями по умолчанию: форма файла
    # не изменилась, к ней добавились ключи.
    scale_metrics: list[Literal["distribution", "mean", "top2", "bottom2"]] = Field(
        default_factory=lambda: ["distribution", "mean", "top2", "bottom2"], min_length=1
    )
    numeric_metrics: list[Literal["mean", "median", "min", "max", "std", "stderr"]] = Field(
        default_factory=lambda: ["mean", "median", "min", "max", "std", "stderr"],
        min_length=1,
    )
    percent_decimals: int = Field(default=0, ge=0, le=2)
    mean_decimals: int = Field(default=1, ge=0, le=3)
    # Сколько крайних кодов шкалы входит в Top и Bottom. Ключи набора вывода
    # остаются `top2` и `bottom2`: так сохранённые проекты читаются без миграции.
    scale_box: int = Field(default=2, ge=1, le=3)
    # Строка «…, N» под каждой строкой долей: сколько человек дали этот ответ.
    show_counts: bool = False
    row_percents: bool = False
    table_percents: bool = False
    # Лист «Графики»: распределения вопросов родными графиками Excel.
    show_charts: bool = False
    secondary_confidence_level: float | None = Field(default=None, gt=0, lt=1)
    overall_tests: bool = False
    correlations: bool = False
    counts_sheet: bool = False
    presentation: bool = False
    wave_weights: list[dict[str, Any]] = Field(default_factory=list)


class StoredConfiguration(_StoredModel):
    # Диапазон, а не точный Literal: код версии N обязан открывать файлы всех
    # прежних версий, иначе откат приложения делает уже мигрированные проекты
    # нечитаемыми. Файл новее самого кода читать нечем — его отвергаем.
    schema_version: int = Field(ge=1, le=CONFIGURATION_SCHEMA_VERSION)
    structure_version: int = Field(ge=1)
    revision: int = Field(ge=1)
    questions: list[StoredQuestion]
    recodings: list[StoredConfigurationEntity]
    banners: list[StoredConfigurationEntity]
    filters: list[StoredConfigurationEntity]
    calculated_weights: list[StoredConfigurationEntity]
    report_banner_id: UUID | None
    report_filter_id: UUID | None
    report_settings: StoredReportSettings
    updated_at: datetime


class StoredProject(_StoredModel):
    id: UUID
    name: str = Field(min_length=1)
    created_at: datetime
    original_filename: str = Field(min_length=1)
    source: StoredSource
    inspection: dict[str, Any]
    configuration: StoredConfiguration


def validate_stored_project(project: dict[str, Any]) -> None:
    try:
        StoredProject.model_validate(project)
    except ValidationError as exc:
        raise InvalidStoredProjectError("Сохранённая конфигурация проекта повреждена.") from exc
