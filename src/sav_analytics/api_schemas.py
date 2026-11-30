from __future__ import annotations

from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, Field, model_validator

from .core.models import QuestionType, VariableRole


class ScaleAnalysisRequest(BaseModel):
    codes: list[str] = Field(min_length=2, max_length=30)
    components: int = Field(default=2, ge=1, le=30)


class ProjectRename(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class NetDefinition(BaseModel):
    """NET-группа: объединение ответов вопроса отдельной строкой отчёта."""

    label: str = Field(min_length=1, max_length=250)
    values: list[str | int | float] = Field(min_length=1, max_length=500)


class QuestionUpdate(BaseModel):
    label: str | None = Field(default=None, min_length=1, max_length=5000)
    question_type: QuestionType | None = None
    ranking_encoding: Literal["rank_per_item", "item_per_rank"] | None = None
    role: VariableRole | None = None
    included_in_report: bool | None = None
    special_values: list[str | int | float] | None = None
    special_items: list[str] | None = None
    special_metric: Literal["none", "nps", "csat"] | None = None
    # Коды, которыми в массиве помечен пропуск по ветке анкеты. В отличие от
    # special_values они убираются и из распределения, и из валидной базы.
    not_applicable_values: list[str | int | float] | None = Field(
        default=None, max_length=100
    )
    nets: list[NetDefinition] | None = Field(default=None, max_length=20)
    # Свой набор вывода вопроса. Пустой список — «как в отчёте»: так поле
    # очищается, не требуя отправки None.
    output_metrics: list[
        Literal["distribution", "mean", "top2", "bottom2", "median", "min", "max", "std", "stderr"]
    ] | None = Field(default=None, max_length=12)
    # Явное «да, это пропуск» для подписанной или частой категории: без него
    # такая пометка отклоняется, см. `core/not_applicable.assess_not_applicable`.
    confirm_substantive: bool | None = None


class QuestionBulkUpdate(BaseModel):
    """Массовая правка вопросов из структуры."""

    codes: list[str] = Field(min_length=1, max_length=5000)
    included_in_report: bool | None = None
    question_type: QuestionType | None = None
    role: VariableRole | None = None
    # Пользовательская база. Явный null снимает её, отсутствие поля — не трогает.
    base_filter_id: UUID | None = None
    confirm_review: bool = False


COPYABLE_QUESTION_SETTINGS = (
    "output_metrics",
    "nets",
    "special_values",
    "special_metric",
    "base_filter_id",
)


class QuestionSettingsCopy(BaseModel):
    """Перенести настройки одного вопроса на выбранные вопросы того же типа."""

    source: str = Field(min_length=1, max_length=64)
    codes: list[str] = Field(min_length=1, max_length=5000)
    fields: list[
        Literal["output_metrics", "nets", "special_values", "special_metric", "base_filter_id"]
    ] = Field(default_factory=lambda: list(COPYABLE_QUESTION_SETTINGS), min_length=1)


class AnalysisSource(BaseModel):
    kind: Literal["question", "recoding"]
    ref: str = Field(min_length=1, max_length=64)


class TurfRequest(BaseModel):
    code: str = Field(min_length=1, max_length=64)
    max_size: int = Field(default=3, ge=1, le=8)


class VanWestendorpRequest(BaseModel):
    too_cheap: str = Field(min_length=1, max_length=64)
    cheap: str = Field(min_length=1, max_length=64)
    expensive: str = Field(min_length=1, max_length=64)
    too_expensive: str = Field(min_length=1, max_length=64)


class GaborGrangerStep(BaseModel):
    code: str = Field(min_length=1, max_length=64)
    price: float = Field(gt=0)
    buy_values: list[str | int | float] = Field(min_length=1, max_length=20)


class GaborGrangerRequest(BaseModel):
    steps: list[GaborGrangerStep] = Field(min_length=2, max_length=20)


class AnalysisModelCreate(BaseModel):
    """Модель «Анализа»: зависимая, предикторы и обращение с пропусками (PQ.11)."""

    kind: Literal["linear", "logistic"] = "linear"
    dependent: AnalysisSource
    predictors: list[AnalysisSource] = Field(min_length=1, max_length=20)
    missing: Literal["listwise", "missing_category"] = "listwise"
    # Логистическая: какая категория зависимой считается событием.
    event: str | None = Field(default=None, max_length=250)

    @model_validator(mode="after")
    def validate_distinct(self) -> Self:
        if self.dependent in self.predictors:
            raise ValueError("Зависимая переменная не может быть собственным предиктором.")
        if len(set(map(str, self.predictors))) != len(self.predictors):
            raise ValueError("Предиктор указан дважды.")
        return self


class AnalysisCardCreate(BaseModel):
    """Карточка связи двух переменных в рабочей области «Анализа»."""

    a: AnalysisSource
    b: AnalysisSource

    @model_validator(mode="after")
    def validate_distinct(self) -> Self:
        if self.a == self.b:
            raise ValueError("Выберите две разные переменные.")
        return self


class CodeframeCreate(BaseModel):
    question_code: str = Field(min_length=1, max_length=64)


class CodeframeTheme(BaseModel):
    # Новый код приходит с временным id экрана — сервер выдаст постоянный.
    id: str | None = Field(default=None, max_length=80)
    name: str = Field(min_length=1, max_length=250)
    parent_id: str | None = Field(default=None, max_length=80)
    description: str = Field(default="", max_length=500)


class CodeframeUpdate(BaseModel):
    label: str = Field(min_length=1, max_length=500)
    themes: list[CodeframeTheme] = Field(default_factory=list, max_length=300)
    instruction: str | None = Field(default=None, max_length=4000)
    multi: bool | None = None
    # Тональность ответов — тем же вызовом модели, что и коды.
    sentiment: bool | None = None
    # Доля ответивших, реже которой код уходит в «Другое» при построении справочника.
    other_threshold: float | None = Field(default=None, ge=0, le=0.2)


class CodeframeBatch(BaseModel):
    question_codes: list[str] = Field(min_length=1, max_length=200)


class CodeframeCodeRequest(BaseModel):
    mode: Literal["new", "keep_edits", "reset"] = "new"


class CodeframeRevise(BaseModel):
    request: str = Field(min_length=1, max_length=4000)


class CodeframeAnswerCodes(BaseModel):
    key: str = Field(min_length=1, max_length=20_000)
    # Список — правка человека, попадает в словарь; null снимает правку.
    codes: list[str] | None = Field(default=None, max_length=50)


class CodeframeAnswerTone(BaseModel):
    key: str = Field(min_length=1, max_length=20_000)
    # Тон — правка человека, попадает в словарь тонов; null снимает правку.
    tone: Literal["positive", "neutral", "mixed", "negative"] | None = None


class QuestionGroupRequest(BaseModel):
    """Собрать одиночные вопросы в multiple, матрицу или ранжирование.

    Код и подпись необязательны: без них код берётся из общего префикса
    имён переменных, подпись — из общего начала их подписей.
    """

    codes: list[str] = Field(min_length=1, max_length=500)
    question_type: Literal[
        "multiple_choice_dichotomy", "multiple_choice_categorical", "matrix", "ranking"
    ]
    ranking_encoding: Literal["rank_per_item", "item_per_rank"] | None = None
    code: str | None = Field(default=None, max_length=64)
    label: str | None = Field(default=None, max_length=500)


class NestedQuestionsRequest(BaseModel):
    label: str = Field(min_length=1, max_length=500)
    brands: dict[str, str] = Field(min_length=2, max_length=500)


class UnnestQuestionsRequest(BaseModel):
    group_id: UUID


class QuestionOrder(BaseModel):
    codes: list[str]


class NotApplicableMark(BaseModel):
    code: str = Field(min_length=1, max_length=64)
    values: list[str | int | float] = Field(default_factory=list, max_length=100)


class NotApplicableUpdate(BaseModel):
    # Подтверждение идёт группой: заглушка обычно лежит сразу в десятках
    # вопросов, и поштучные запросы конфликтовали бы по ревизии конфигурации.
    marks: list[NotApplicableMark] = Field(min_length=1, max_length=500)
    confirm_substantive: bool = False


class NotApplicableAssessmentRequest(BaseModel):
    values: list[str | int | float] = Field(default_factory=list, max_length=100)


class RangeCategory(BaseModel):
    label: str = Field(min_length=1, max_length=250)
    lower: float | None = None
    upper: float | None = None

    @model_validator(mode="after")
    def validate_bounds(self) -> RangeCategory:
        if self.lower is None and self.upper is None:
            raise ValueError("Укажите хотя бы одну границу диапазона.")
        if self.lower is not None and self.upper is not None and self.lower > self.upper:
            raise ValueError("Нижняя граница не может быть выше верхней.")
        return self


class NumericRecodeDefinition(BaseModel):
    mode: Literal["ranges"] = "ranges"
    code: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,63}$")
    name: str = Field(min_length=1, max_length=500)
    source_variable: str = Field(min_length=1, max_length=64)
    categories: list[RangeCategory] = Field(min_length=2, max_length=100)


class RangeSuggestionRequest(BaseModel):
    variable: str = Field(min_length=1, max_length=64)
    method: Literal["quantiles", "equal"] = "quantiles"
    groups: int = Field(default=4, ge=2, le=20)


class CategoryGroup(BaseModel):
    label: str = Field(min_length=1, max_length=250)
    values: list[str | int | float] = Field(min_length=1, max_length=500)


class CategoricalRecodeDefinition(BaseModel):
    mode: Literal["categories"]
    code: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,63}$")
    name: str = Field(min_length=1, max_length=500)
    source_variable: str = Field(min_length=1, max_length=64)
    categories: list[CategoryGroup] = Field(min_length=2, max_length=100)




class BannerCategorySetting(BaseModel):
    """Настройка категории в конкретном баннере: порядок, подпись, скрытие, объединение."""

    key: str = Field(min_length=1, max_length=300)
    label: str | None = Field(default=None, max_length=250)
    hidden: bool = False
    # Категории с одной группой выводятся одной колонкой с этой подписью.
    group: str | None = Field(default=None, max_length=250)


class BannerSource(BaseModel):
    kind: Literal["question", "recoding"]
    ref: str = Field(min_length=1, max_length=64)
    # Порядок списка — порядок колонок; не перечисленные категории идут следом
    # в исходном порядке. Пусто — всё как в данных.
    categories: list[BannerCategorySetting] | None = Field(default=None, max_length=500)


class BannerBlock(BaseModel):
    label: str | None = Field(default=None, max_length=250)
    sources: list[BannerSource] = Field(min_length=1, max_length=2)


class TableQuestionOverride(BaseModel):
    """Разовые настройки вопроса на экране «Таблицы»: в проект не сохраняются."""

    nets: list[NetDefinition] | None = Field(default=None, max_length=20)
    scale_box: int | None = Field(default=None, ge=1, le=3)
    # Top — младшие коды, Bottom — старшие: шкала, где 1 значит «лучше».
    scale_inverted: bool | None = None


class TablePreviewRequest(BaseModel):
    """Раскладка экрана «Таблицы»: строки, разрез и фильтр.

    Разрез задаётся либо сохранённым баннером, либо разовыми блоками — теми же,
    что у баннера, но нигде не сохраняемыми.
    """

    questions: list[str] = Field(min_length=1, max_length=50)
    banner_id: UUID | None = None
    blocks: list[BannerBlock] | None = Field(default=None, max_length=20)
    filter_id: UUID | None = None
    # «counts» — числа ответивших, как лист «Счётчики».
    sheet: Literal["main", "filter", "counts"] = "main"
    # NET-группы и размер Top/Bottom «на лету»: считаются, но не сохраняются.
    overrides: dict[str, TableQuestionOverride] | None = Field(default=None, max_length=50)

    @model_validator(mode="after")
    def validate_single_cut(self) -> Self:
        if self.banner_id and self.blocks:
            raise ValueError("Задайте разрез баннером или блоками, но не тем и другим сразу.")
        return self


class TableExportRequest(TablePreviewRequest):
    """Выгрузка раскладки: только строки таблицы или все вопросы отчёта."""

    scope: Literal["table", "report"] = "table"


class TableColumnBlock(BaseModel):
    """Блок колонок таблицы: одна переменная или вложение второй в первую.

    Первая переменная внешняя, вторая — внутренняя: колонки блока — все
    сочетания их категорий, как у двухуровневого блока баннера.
    """

    sources: list[AnalysisSource] = Field(min_length=1, max_length=2)


class TableReportLayout(BaseModel):
    """Сохранённая таблица раздела «Таблицы»: раскладка и вид экрана.

    Разрез хранится так, как его собирают на экране: сохранённым баннером
    или блоками колонок. Блок хранит переменные, а не готовые категории —
    иначе таблица не открылась бы с теми же галочками в дереве.
    """

    rows: list[str] = Field(default_factory=list, max_length=50)
    banner_id: UUID | None = None
    cols: list[TableColumnBlock] = Field(default_factory=list, max_length=20)
    filter_id: UUID | None = None
    sheet: Literal["main", "filter"] = "main"
    # «counts» — числа ответивших вместо долей; выбор «Доли от» (`sheet`)
    # при этом остаётся и возвращается вместе с долями.
    measure: Literal["value", "counts", "index"] = "value"
    # Размер Top/Bottom всей таблицы и свой у отдельных вопросов: свой
    # размер вопроса сильнее общего.
    scale_box: int | None = Field(default=None, ge=1, le=3)
    boxes: dict[str, Annotated[int, Field(ge=1, le=3)]] = Field(
        default_factory=dict, max_length=50
    )
    # Вопросы, у которых Top и Bottom поменяны местами.
    inverted: list[str] = Field(default_factory=list, max_length=50)
    nets: dict[str, list[NetDefinition]] = Field(default_factory=dict, max_length=50)

    @model_validator(mode="after")
    def validate_single_cut(self) -> Self:
        if self.banner_id and self.cols:
            raise ValueError("Задайте разрез баннером или переменными, но не тем и другим сразу.")
        if len(set(self.rows)) != len(self.rows):
            raise ValueError("Вопрос указан в строках дважды.")
        return self


class TableReportCreate(TableReportLayout):
    # Без названия сервер даёт следующее свободное «Таблица N».
    name: str | None = Field(default=None, min_length=1, max_length=120)


class TableReportRename(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class ReportBookCreate(BaseModel):
    """Пустая книга или копия книги `source_id`; без имени — «Отчёт N» или «… (копия)»."""

    name: str | None = Field(default=None, min_length=1, max_length=120)
    source_id: UUID | None = None


class ReportBookRename(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class WaveWeight(BaseModel):
    """Свой готовый вес волны: значение переменной волны и весовая переменная."""

    wave: str | int | float
    variable: str = Field(min_length=1, max_length=64)


class ReportSettingsDefinition(BaseModel):
    ranking_metrics: list[Literal["distribution", "mean"]] = Field(
        default_factory=lambda: ["distribution", "mean"], min_length=1, max_length=2
    )
    compare_to_total: bool = False
    # С кем сравнивается подгруппа: с непересекающимся остатком (по умолчанию)
    # или с самим Total, как это делают клиентские макросы.
    compare_target: Literal["rest", "total"] = "rest"
    compare_pairwise: bool = False
    confidence_level: float = Field(default=0.95, gt=0, lt=1)
    bonferroni: bool = False
    # Выключен по умолчанию: примечание с полными деталями теста ставится на
    # каждую посчитанную ячейку и заметно утяжеляет книгу.
    show_p_values: bool = False
    # Только причины пропуска теста — без полного протокола (requirements §9.1).
    note_skip_reasons: bool = False
    minimum_base: int = Field(default=30, ge=1, le=100_000)
    weight_variable: str | None = Field(default=None, max_length=64)
    calculated_weight_id: UUID | None = None
    wave_comparison: Literal["none", "previous", "control"] = "none"
    wave_control_value: str | int | float | None = None
    # Что выводится в книге. База не входит в набор: она пишется всегда,
    # иначе значимость в книге было бы не на чем проверить.
    scale_metrics: list[Literal["distribution", "mean", "top2", "bottom2"]] = Field(
        default_factory=lambda: ["distribution", "mean", "top2", "bottom2"],
        min_length=1,
        max_length=8,
    )
    numeric_metrics: list[Literal["mean", "median", "min", "max", "std", "stderr"]] = Field(
        default_factory=lambda: ["mean", "median", "min", "max", "std", "stderr"],
        min_length=1,
        max_length=12,
    )
    percent_decimals: int = Field(default=0, ge=0, le=2)
    mean_decimals: int = Field(default=1, ge=0, le=3)
    # Сколько крайних кодов шкалы входит в Top и Bottom. Ключи набора вывода
    # остаются `top2` и `bottom2`: так сохранённые проекты читаются без миграции.
    scale_box: int = Field(default=2, ge=1, le=3)
    # Строка «…, N» под каждой строкой долей: сколько человек дали этот ответ.
    show_counts: bool = False
    # «…, % по строке»: какая часть давших ответ приходится на колонку.
    row_percents: bool = False
    # «…, % от общего»: доля давших ответ и попавших в колонку от всей базы.
    table_percents: bool = False
    # Лист «Графики»: распределения вопросов родными графиками Excel.
    show_charts: bool = False
    # Второй, более мягкий уровень доверия: различия на нём отмечаются
    # строчными буквами. Отдельного теста нет — порог выводится из основного.
    secondary_confidence_level: float | None = Field(default=None, gt=0, lt=1)
    # Хи-квадрат и Welch ANOVA по блокам баннера.
    overall_tests: bool = False
    # Лист Correlations: связи числовых вопросов между собой.
    correlations: bool = False
    # Лист «Счётчики»: тот же топлайн числами ответивших.
    counts_sheet: bool = False
    # Презентация PPTX рядом с книгой: слайд на вопрос — Total полосами и
    # числа по баннеру, из записи листа topline_main.
    presentation: bool = False
    # Свой готовый вес у волны вместо `weight_variable`.
    wave_weights: list[WaveWeight] = Field(default_factory=list, max_length=50)

    @model_validator(mode="after")
    def normalize_output_metrics(self) -> Self:
        order = {
            "ranking_metrics": ("distribution", "mean"),
            "scale_metrics": ("distribution", "mean", "top2", "bottom2"),
            "numeric_metrics": ("mean", "median", "min", "max", "std", "stderr"),
        }
        for field, canonical in order.items():
            chosen = set(getattr(self, field))
            setattr(self, field, [metric for metric in canonical if metric in chosen])
        return self

    @model_validator(mode="after")
    def validate_weight_selection(self) -> Self:
        if self.weight_variable and self.calculated_weight_id:
            raise ValueError("Выберите готовый или рассчитанный вес, но не оба сразу.")
        if self.wave_weights and not self.weight_variable:
            raise ValueError(
                "Свой вес у волны задаётся рядом с готовым весом отчёта: сначала выберите его."
            )
        if self.wave_comparison == "control" and self.wave_control_value is None:
            raise ValueError("Для контрольного сравнения выберите контрольную волну.")
        if (
            self.secondary_confidence_level is not None
            and self.secondary_confidence_level >= self.confidence_level
        ):
            raise ValueError("Второй уровень доверия должен быть ниже основного.")
        return self


class BannerDefinition(ReportSettingsDefinition):
    """Структура баннера.

    Поля настроек отчёта унаследованы только для чтения старых клиентов API.
    Новый интерфейс сохраняет их через отдельный endpoint и отправляет сюда
    исключительно название и блоки колонок.
    """

    name: str = Field(min_length=1, max_length=500)
    blocks: list[BannerBlock] = Field(min_length=1, max_length=50)


class ReportBannerUpdate(BaseModel):
    banner_id: UUID | None = None


class WeightTarget(BaseModel):
    label: str = Field(min_length=1, max_length=250)
    values: list[str | int | float] = Field(min_length=1, max_length=500)
    # У raking обязательна; у взвешивания по ячейкам цель задаёт ячейка.
    percent: float | None = Field(default=None, gt=0, le=100)


class WeightCell(BaseModel):
    """Цель сочетания категорий: по подписи категории каждой переменной."""

    categories: list[str] = Field(min_length=1, max_length=3)
    percent: float = Field(ge=0, le=100)


class WeightDimension(BaseModel):
    variable: str = Field(min_length=1, max_length=64)
    label: str = Field(min_length=1, max_length=500)
    # Измерение по сохранённой перекодировке: значения целей — номера её
    # категорий, `variable` тогда хранит код перекодировки для подписи.
    recoding_id: str | None = Field(default=None, max_length=64)
    targets: list[WeightTarget] = Field(min_length=2, max_length=100)


class WeightTargetTemplateRequest(BaseModel):
    """Что стоит в редакторе веса: по этому строится шаблон целей."""

    method: Literal["raking", "cells", "greg"] = "raking"
    dimensions: list[WeightDimension] = Field(min_length=1, max_length=20)
    cells: list[WeightCell] = Field(default_factory=list, max_length=1000)


class WaveTargets(BaseModel):
    """Свои цели веса у одной волны; волна без записи берёт общие цели.

    `dimensions` — по распределению на измерение веса, в том же порядке:
    подпись категории → процент. `cells` — свой набор целей ячеек.
    """

    wave: str | int | float
    label: str = Field(default="", max_length=250)
    dimensions: list[dict[str, float]] | None = Field(default=None, max_length=20)
    cells: list[WeightCell] | None = Field(default=None, max_length=1000)


class CalculatedWeightDefinition(BaseModel):
    name: str = Field(min_length=1, max_length=500)
    method: Literal["raking", "cells", "greg"] = "raking"
    dimensions: list[WeightDimension] = Field(min_length=1, max_length=20)
    cells: list[WeightCell] = Field(default_factory=list, max_length=1000)
    # Стартовый вес — переменная с ролью «Вес» (вес отбора, дизайн-вес):
    # raking и ячейки подгоняют поправку к нему, а не к единицам.
    base_weight: str | None = Field(default=None, min_length=1, max_length=64)
    wave_targets: list[WaveTargets] = Field(default_factory=list, max_length=50)
    lower_bound: float | None = Field(default=0.3, gt=0)
    upper_bound: float | None = Field(default=3.0, gt=0)
    tolerance: float = Field(default=0.001, gt=0, lt=1)
    maximum_iterations: int = Field(default=500, ge=1, le=5000)
    # Проекция на генсовокупность: сумма весов (у каждой волны) равна
    # численности. Пусто — вес нормирован к среднему 1.
    population_size: float | None = Field(default=None, gt=0, le=1e10)

    @model_validator(mode="after")
    def validate_limits(self) -> CalculatedWeightDefinition:
        if (
            self.lower_bound is not None
            and self.upper_bound is not None
            and self.lower_bound >= self.upper_bound
        ):
            raise ValueError("Нижняя граница веса должна быть меньше верхней.")
        if self.method in ("raking", "greg") and any(
            target.percent is None for dimension in self.dimensions for target in dimension.targets
        ):
            raise ValueError("Для raking и GREG задайте цель каждой категории распределения.")
        if self.method == "cells":
            if len(self.dimensions) > 3:
                raise ValueError("Ячейки строятся не более чем по трём переменным.")
            if not self.cells:
                raise ValueError("Задайте цели ячеек.")
        return self


class FilterSource(BaseModel):
    kind: Literal["question", "recoding"]
    ref: str = Field(min_length=1, max_length=64)


class FilterCondition(BaseModel):
    kind: Literal["condition"] = "condition"
    source: FilterSource
    operator: Literal[
        "eq", "ne", "in", "not_in", "gt", "lt", "between", "filled", "missing",
        "selected", "selected_any", "selected_all", "selected_none",
    ]
    values: list[str | int | float] = Field(default_factory=list, max_length=500)
    lower: float | None = None
    upper: float | None = None


class FilterGroup(BaseModel):
    kind: Literal["group"] = "group"
    operator: Literal["and", "or"] = "and"
    items: list[FilterCondition | FilterGroup] = Field(min_length=1, max_length=50)


class FilterDefinition(BaseModel):
    name: str = Field(min_length=1, max_length=500)
    rule: FilterGroup


class ConditionCategory(BaseModel):
    label: str = Field(min_length=1, max_length=250)
    rule: FilterGroup | None = None
    # «Иначе»: забирает всех, кто не подошёл ни к одной категории выше. Правила
    # у неё нет — это и есть первая подходящая категория с условием «всегда».
    otherwise: bool = False

    @model_validator(mode="after")
    def validate_rule(self) -> ConditionCategory:
        if self.otherwise and self.rule is not None:
            raise ValueError("У категории «Иначе» не бывает своего условия.")
        if not self.otherwise and self.rule is None:
            raise ValueError("Задайте условие категории.")
        return self


class ConditionalRecodeDefinition(BaseModel):
    """Логическая переменная: категория — правило, респондент — в первой подходящей."""

    mode: Literal["conditions"]
    code: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,63}$")
    name: str = Field(min_length=1, max_length=500)
    categories: list[ConditionCategory] = Field(min_length=2, max_length=50)

    @model_validator(mode="after")
    def validate_otherwise(self) -> ConditionalRecodeDefinition:
        flags = [category.otherwise for category in self.categories]
        if any(flags[:-1]):
            raise ValueError("Категория «Иначе» может быть только последней.")
        return self


class FormulaDefinition(BaseModel):
    name: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z][A-Za-z0-9_]*$")
    label: str = Field(min_length=1, max_length=500)
    expression: str = Field(min_length=1, max_length=2000)


class SegmentCategory(BaseModel):
    label: str = Field(min_length=1, max_length=250)


class SegmentRecodeDefinition(BaseModel):
    """Сегментация k-means: центры считает сервер при сохранении (PQ.11)."""

    mode: Literal["segments"]
    code: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,63}$")
    name: str = Field(min_length=1, max_length=500)
    variables: list[str] = Field(min_length=1, max_length=20)
    k: int = Field(ge=2, le=10)
    # Подписи сегментов; пусто — «Сегмент 1…k» по убыванию размера.
    categories: list[SegmentCategory] = Field(default_factory=list, max_length=10)


class SegmentSuggestionRequest(BaseModel):
    variables: list[str] = Field(min_length=1, max_length=20)
    k_min: int = Field(default=2, ge=2, le=10)
    k_max: int = Field(default=6, ge=2, le=10)


RecodeDefinition = (
    NumericRecodeDefinition
    | CategoricalRecodeDefinition
    | ConditionalRecodeDefinition
    | SegmentRecodeDefinition
)


class QuestionBaseUpdate(BaseModel):
    filter_id: UUID | None = None
