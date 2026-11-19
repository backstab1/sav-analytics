from copy import deepcopy
from pathlib import Path
from uuid import uuid4

import pandas as pd
import pyreadstat
import pytest

from sav_analytics.core.block_analysis import assess_block
from sav_analytics.core.nested_questions import nest_questions
from sav_analytics.core.preflight import run_preflight
from sav_analytics.core.reporting.live import build_live_table, export_live_table
from sav_analytics.core.reporting.models import ReportError
from sav_analytics.core.sav_reader import inspect_sav
from tests.test_live_table import _column_letter, _numeric_cells
from tests.test_question_groups import _create
from tests.test_question_groups import client as client
from tests.test_report import declare_weight


def _project(path: Path, kind: str, weighted=False):
    nan = float("nan")
    if kind in {"single_choice", "scale", "numeric"}:
        values = {"Q1": [1, 2, nan, 1], "Q2": [2, 1, 2, nan]}
        labels = {name: {1: "Да", 2: "Нет"} for name in values}
        if kind == "numeric":
            labels = {}
    elif kind == "multiple_choice_dichotomy":
        values = {
            "Q1_1": [1, 0, nan, 1],
            "Q1_2": [0, 1, nan, 1],
            "Q2_1": [0, 1, 1, nan],
            "Q2_2": [1, 0, 0, nan],
        }
        labels = {name: {0: "Нет", 1: "Да"} for name in values}
    else:
        values = {
            "Q1_1": [1, 2, nan, 1],
            "Q1_2": [2, 1, nan, 2],
            "Q2_1": [2, 1, 2, nan],
            "Q2_2": [1, 2, 1, nan],
        }
        labels = {name: {1: "Да", 2: "Нет"} for name in values}
    values["W"] = [1, 2, 3, 4]
    values["GROUP"] = [1, 1, 2, 2]
    pyreadstat.write_sav(
        pd.DataFrame(values),
        path,
        variable_value_labels=labels,
        column_labels={name: f"Вариант {name[-1]}" for name in values},
        variable_measure={name: "nominal" for name in values},
    )
    inspection = inspect_sav(path).to_dict()
    questions = []
    for code in ("Q1", "Q2"):
        sources = [name for name in values if name == code or name.startswith(code + "_")]
        questions.append(
            {
                "code": code,
                "label": code,
                "role": "question",
                "question_type": kind,
                "source_variables": sources,
                "included_in_report": True,
                "valid_count": 3,
                "missing_count": 1,
                "multiple_response": {"counted_value": 1},
                "ranking_encoding": "rank_per_item",
            }
        )
    variables = {v["name"]: v for v in inspection["variables"]}
    questions = nest_questions(
        questions, "Сводный блок", {"Q1": "Первый", "Q2": "Второй"}, variables
    )
    technical = [
        q for q in declare_weight(inspection) if q["source_variables"] in [["W"], ["GROUP"]]
    ]
    for q in technical:
        q["included_in_report"] = False
    return {
        "name": "Блок",
        "inspection": inspection,
        "configuration": {
            "questions": questions + technical,
            "filters": [],
            "recodings": [],
            "banners": [],
            "report_settings": {
                "weight_variable": "W" if weighted else None,
                "minimum_base": 1,
                "compare_pairwise": True,
                "show_p_values": True,
            },
            "report_filter_id": None,
        },
    }


@pytest.mark.parametrize(
    "kind",
    [
        "single_choice",
        "scale",
        "numeric",
        "matrix",
        "ranking",
        "multiple_choice_dichotomy",
        "multiple_choice_categorical",
    ],
)
@pytest.mark.parametrize("weighted", [False, True])
def test_supported_blocks_share_one_table_and_excel_cells(tmp_path, kind, weighted):
    path = tmp_path / "block.sav"
    project = _project(path, kind, weighted)
    before = deepcopy(project)
    for sheet in ("main", "filter", "counts"):
        table = build_live_table(path, project, questions=["Q1", "Q2"], sheet=sheet)
        assert len(table["questions"]) == 1
        block = table["questions"][0]
        assert block["source_codes"] == ["Q1", "Q2"]
        assert len(block["columns"]) == 2
        workbook, _audit = export_live_table(
            path, project, questions=["Q1", "Q2"], counts_sheet=sheet == "counts"
        )
        sheet_index = {"main": 1, "filter": 2, "counts": 5}[sheet]
        numbers = _numeric_cells(workbook, sheet_index)
        for row in block["rows"]:
            for index, cell in enumerate(row["cells"], 2):
                if cell["value"] is not None:
                    assert cell["value"] == pytest.approx(
                        numbers[f"{_column_letter(index)}{row['sheet_row']}"]
                    )
    assert project == before


@pytest.mark.parametrize("weighted,expected", [(False, [50, 50]), (True, [50, 50])])
def test_mr_manual_reference_own_bases_and_weights(tmp_path, weighted, expected):
    path = tmp_path / "block.sav"
    project = _project(path, "multiple_choice_dichotomy", weighted)
    # Q1 first option: 2/4 unweighted, (1+4)/(1+2+3+4) weighted.
    # Q2 first option: 2/4 unweighted, (2+3)/10 weighted.
    table = build_live_table(path, project, questions=["Q1", "Q2"])
    row = next(r for r in table["questions"][0]["rows"] if r["label"].startswith("1 ·"))
    assert [c["value"] for c in row["cells"]] == pytest.approx(expected)
    filtered = build_live_table(path, project, questions=["Q1", "Q2"], sheet="filter")
    row = next(r for r in filtered["questions"][0]["rows"] if r["label"].startswith("1 ·"))
    assert [c["value"] for c in row["cells"]] == pytest.approx(
        [500 / 7, 500 / 6] if weighted else [200 / 3, 200 / 3]
    )
    assert [c["base"] for c in filtered["questions"][0]["columns"]] == [3, 3]


def test_different_question_bases_empty_base_and_banner_indices(tmp_path):
    path = tmp_path / "block.sav"
    project = _project(path, "multiple_choice_dichotomy")
    config = project["configuration"]
    filter_id = str(uuid4())
    config["filters"] = [
        {
            "id": filter_id,
            "name": "Группа 1",
            "rule": {
                "kind": "group",
                "operator": "and",
                "items": [
                    {
                        "kind": "condition",
                        "source": {"kind": "question", "ref": "GROUP"},
                        "operator": "eq",
                        "values": [1],
                    }
                ],
            },
        }
    ]
    config["questions"][1]["base_filter_id"] = filter_id
    blocks = [{"label": "Группа", "sources": [{"kind": "question", "ref": "GROUP"}]}]
    table = build_live_table(path, project, questions=["Q1", "Q2"], blocks=blocks)
    group = table["questions"][0]
    assert [c["base"] for c in group["columns"]] == [4, 2, 2, 2, 2, 0]
    row = next(r for r in group["rows"] if r["label"].startswith("1 ·"))
    assert [c["value"] for c in row["cells"][:5]] == pytest.approx([50, 50, 50, 50, 50])
    assert row["cells"][5]["value"] is None
    assert row["cells"][4]["index"] == 100
    assert not any(c.get("higher_than") for c in row["cells"])
    config["filters"][0]["rule"]["items"][0]["values"] = [99]
    empty = build_live_table(path, project, questions=["Q1", "Q2"])["questions"][0]
    assert empty["columns"][1]["base"] == 0


def test_mismatches_and_later_edits_are_explicit(tmp_path):
    path = tmp_path / "block.sav"
    project = _project(path, "multiple_choice_dichotomy")
    qs = project["configuration"]["questions"][:2]
    variables = {v["name"]: v for v in project["inspection"]["variables"]}
    qs[1]["source_variables"].remove("Q2_2")
    result = assess_block(qs, variables)
    assert not result["compatible"]
    assert "Q2: отсутствуют коды 2" in result["issues"][0]
    preflight = run_preflight(path, project)
    assert preflight.errors[0].code == "INCOMPATIBLE_ANALYTICAL_BLOCK"
    with pytest.raises(ReportError, match="отсутствуют коды 2"):
        build_live_table(path, project, questions=["Q1", "Q2"])
    qs[1]["source_variables"].append("Q2_2")
    variables["Q2_2"]["label"] = "Другое значение"
    assert "код 2" in assess_block(qs, variables)["issues"][0]


def test_reversed_option_order_and_duplicate_labels_keep_code_identity(tmp_path):
    path = tmp_path / "block.sav"
    project = _project(path, "single_choice")
    for v in project["inspection"]["variables"]:
        if v["name"] in {"Q1", "Q2"}:
            v["value_labels"] = [
                {"value": 1, "label": "Одинаково"},
                {"value": 2, "label": "Одинаково"},
            ]
    project["configuration"]["questions"][0]["not_applicable_values"] = [1]
    table = build_live_table(path, project, questions=["Q1", "Q2"])
    rows = table["questions"][0]["rows"]
    first = next(r for r in rows if r["label"] == "1 · Одинаково")
    second = next(r for r in rows if r["label"] == "2 · Одинаково")
    assert first["cells"][0]["value"] is None
    assert first["cells"][1]["value"] == 25
    assert [c["value"] for c in second["cells"]] == [25, 50]


def test_mixed_mr_storage_uses_response_codes(tmp_path):
    path = tmp_path / "block.sav"
    project = _project(path, "multiple_choice_dichotomy")
    qs = project["configuration"]["questions"][:2]
    variables = {v["name"]: v for v in project["inspection"]["variables"]}
    qs[1]["question_type"] = "multiple_choice_categorical"
    for name in qs[1]["source_variables"]:
        variables[name]["value_labels"] = [
            {"value": 1, "label": "Вариант 1"},
            {"value": 2, "label": "Вариант 2"},
        ]
    assert assess_block(qs, variables)["compatible"]
    # The alternate encoding must carry actual codes 1/2, not binary 0/1.
    frame = pd.DataFrame(
        {
            "Q1_1": [1, 0, 1, 0],
            "Q1_2": [0, 1, 0, 1],
            "Q2_1": [1, 2, 1, 2],
            "Q2_2": [2, 1, 2, 1],
            "W": [1, 2, 3, 4],
            "GROUP": [1, 1, 2, 2],
        }
    )
    pyreadstat.write_sav(frame, path)
    table = build_live_table(path, project, questions=["Q1", "Q2"])
    row = next(r for r in table["questions"][0]["rows"] if r["label"].startswith("1 ·"))
    assert [c["value"] for c in row["cells"]] == [50, 100]


@pytest.mark.parametrize("weighted,expected", [(False, [4 / 3, 5 / 3]), (True, [9 / 7, 10 / 6])])
def test_numeric_means_have_an_independent_manual_reference(tmp_path, weighted, expected):
    path = tmp_path / "numeric.sav"
    project = _project(path, "numeric", weighted)
    block = build_live_table(path, project, questions=["Q1", "Q2"])["questions"][0]
    mean = next(r for r in block["rows"] if r["label"] == "Среднее")
    assert [cell["value"] for cell in mean["cells"]] == pytest.approx(expected)


def test_renamed_groups_and_reversed_sources_use_codes_not_positions(tmp_path):
    path = tmp_path / "mr.sav"
    project = _project(path, "multiple_choice_dichotomy")
    qs = project["configuration"]["questions"][:2]
    qs[0]["code"] = "FIRST_GROUP"
    qs[1]["code"] = "SECOND_GROUP"
    qs[1]["source_variables"].reverse()
    block = build_live_table(path, project, questions=[q["code"] for q in qs])["questions"][0]
    second = next(r for r in block["rows"] if r["label"].startswith("2 ·"))
    assert [cell["value"] for cell in second["cells"]] == [50, 25]


def test_check_endpoint_reads_observed_codes_without_writing(client, tmp_path):
    project_id = _create(client, tmp_path)
    url = f"/api/projects/{project_id}"
    before = client.get(url).json()
    body = {"label": "Блок", "brands": {"SPEED": "Скорость", "PRICE": "Цена"}}
    assessment = client.post(f"{url}/questions/nest/check", json=body)
    assert assessment.status_code == 200
    assert assessment.json()["compatible"]
    assert client.get(url).json() == before
    body["brands"] = {"SPEED": "Скорость", "SEX": "Пол"}
    assessment = client.post(f"{url}/questions/nest/check", json=body).json()
    assert not assessment["compatible"]
    assert any("коды" in issue for issue in assessment["issues"])
    rejected = client.post(f"{url}/questions/nest", json=body)
    assert rejected.status_code == 422
    assert client.get(url).json() == before


def test_unknown_observed_codes_and_conflicting_net_are_explained(tmp_path):
    path = tmp_path / "block.sav"
    project = _project(path, "single_choice")
    qs = project["configuration"]["questions"][:2]
    variables = {v["name"]: v for v in project["inspection"]["variables"]}
    observed = pd.DataFrame({"Q1": [1, 2], "Q2": [1, 3]})
    assert "лишние коды 3" in " ".join(assess_block(qs, variables, observed)["issues"])
    qs[0]["nets"] = [{"label": "Общий", "values": [1]}]
    qs[1]["nets"] = [{"label": "Общий", "values": [2]}]
    assert "NET" in assess_block(qs, variables)["issues"][0]


def test_grouped_significance_and_protocol_stay_within_each_question(tmp_path):
    from tests.test_report import _significance_project

    path = tmp_path / "significance.sav"
    project = _significance_project(path, show_p_values=True)
    qs = project["configuration"]["questions"]
    q = next(q for q in qs if q["code"] == "OUTCOME")
    second = {**deepcopy(q), "code": "SECOND", "label": "Второй вопрос"}
    qs.append(second)
    variables = {v["name"]: v for v in project["inspection"]["variables"]}
    project["configuration"]["questions"] = nest_questions(
        qs, "Сводный", {"OUTCOME": "Первый", "SECOND": "Второй"}, variables
    )
    blocks = project["configuration"]["banners"][0]["blocks"]
    table = build_live_table(path, project, questions=["OUTCOME", "SECOND"], blocks=blocks)
    row = next(r for r in table["questions"][0]["rows"] if r["label"] == "1 · Да")
    first, second = row["cells"][1], row["cells"][4]
    assert first["value"] == second["value"] == 70
    assert first["higher_than"] == second["higher_than"] == ["C"]
    assert first["protocol"] == second["protocol"]
    _, audit = export_live_table(path, project, questions=["OUTCOME", "SECOND"], blocks=blocks)
    assert "[OUTCOME]" in audit and "[SECOND]" in audit
    assert "сравнения между вопросами не выполняются" in audit
    assert "p-value=" in first["protocol"]


def test_whole_existing_blocks_can_be_merged_but_partial_selection_is_explained(tmp_path):
    path = tmp_path / "block.sav"
    project = _project(path, "single_choice")
    qs = project["configuration"]["questions"][:2]
    extra = {**deepcopy(qs[0]), "code": "THIRD"}
    extra.pop("nested_group")
    qs.append(extra)
    with pytest.raises(ValueError, match="Выбрана часть блока"):
        nest_questions(qs, "Новый", {"Q1": "Первый", "THIRD": "Третий"})
    merged = nest_questions(qs, "Новый", {q["code"]: q["label"] for q in qs})
    assert len({q["nested_group"]["id"] for q in merged}) == 1
    assert [q["source_variables"] for q in merged] == [q["source_variables"] for q in qs]
