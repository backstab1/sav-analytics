"""Живая таблица: одно число на экране и в книге (роадмап, PQ.3)."""

import copy
from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient

from sav_analytics.api import app, get_repository
from sav_analytics.core.report import build_topline_xlsx
from sav_analytics.core.reporting.live import (
    _needed_columns,
    build_live_table,
    export_live_table,
    prepare_live_tables,
)
from sav_analytics.core.reporting.models import ReportError
from sav_analytics.repository import ProjectRepository
from tests.test_report import _output_frame, _output_project, _significance_project
from tests.test_sav_reader import write_fixture

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def _numeric_cells(content: bytes, sheet_index: int = 1) -> dict[str, float]:
    """Числовые ячейки листа книги по адресу, например `C7`."""
    with ZipFile(BytesIO(content)) as archive:
        sheet = ElementTree.fromstring(
            archive.read(f"xl/worksheets/sheet{sheet_index}.xml")
        )
    return {
        cell.attrib["r"]: float(cell.find("m:v", NS).text)
        for cell in sheet.findall(".//m:c", NS)
        if "t" not in cell.attrib and cell.find("m:v", NS) is not None
    }


def _column_letter(index: int) -> str:
    result = ""
    while index:
        index, remainder = divmod(index - 1, 26)
        result = chr(65 + remainder) + result
    return result


def _layout(project: dict) -> tuple[list[str], list[dict]]:
    configuration = project["configuration"]
    codes = [item["code"] for item in configuration["questions"] if item["included_in_report"]]
    return codes, configuration["banners"][0]["blocks"]


def test_every_number_of_the_table_is_the_number_in_the_workbook(tmp_path: Path) -> None:
    source = tmp_path / "significance.sav"
    project = _significance_project(source)
    codes, blocks = _layout(project)

    table = build_live_table(source, project, questions=codes, blocks=blocks)
    workbook = _numeric_cells(build_topline_xlsx(source, project))

    first_body_row = min(row["sheet_row"] for q in table["questions"] for row in q["rows"])
    shown = {}
    for question in table["questions"]:
        for row in question["rows"]:
            for index, cell in enumerate(row["cells"], start=2):
                if cell["value"] is not None:
                    shown[f"{_column_letter(index)}{row['sheet_row']}"] = cell["value"]
    in_body = {
        ref: value
        for ref, value in workbook.items()
        if int("".join(filter(str.isdigit, ref))) >= first_body_row
    }
    assert shown, "таблица пустая"
    assert shown.keys() == in_body.keys()
    for ref, value in shown.items():
        assert value == pytest.approx(in_body[ref]), ref
    # Базы шапки — тоже из книги.
    assert [column["base"] for column in table["columns"]] == [
        int(workbook[f"{_column_letter(index)}5"])
        for index in range(2, len(table["columns"]) + 2)
    ]


def test_cells_carry_significance_letters_and_the_test_protocol(tmp_path: Path) -> None:
    source = tmp_path / "significance.sav"
    project = _significance_project(source)
    codes, blocks = _layout(project)

    table = build_live_table(source, project, questions=["OUTCOME"], blocks=blocks)

    assert [column["letter"] for column in table["columns"]] == ["A", "B", "C"]
    assert [column["base"] for column in table["columns"]] == [100, 60, 40]
    assert table["blocks"] == [{"label": "Группа", "first": 1, "last": 2}]
    yes = next(row for row in table["questions"][0]["rows"] if row["label"] == "Да")
    first = yes["cells"][1]
    assert first["value"] == pytest.approx(70.0)
    assert first["direction"] == "higher"
    assert first["higher_than"] == ["C"]
    assert yes["cells"][2]["lower_than"] == ["B"]
    # Протокол — тот же текст, что в statistics.txt.
    assert "Метод: z-test" in first["protocol"]
    assert "p-value=" in first["protocol"]


def test_layout_is_applied_to_a_copy_and_the_project_stays_as_saved(tmp_path: Path) -> None:
    source = tmp_path / "significance.sav"
    project = _significance_project(source)
    saved = copy.deepcopy(project)

    table = build_live_table(source, project, questions=["OUTCOME"])

    assert [column["label"] for column in table["columns"]] == ["Total"]
    assert [question["code"] for question in table["questions"]] == ["OUTCOME"]
    assert project == saved


def test_table_refuses_unknown_and_unsupported_rows(tmp_path: Path) -> None:
    source = tmp_path / "fixture.sav"
    write_fixture(source)
    from sav_analytics.core.sav_reader import inspect_sav

    inspection = inspect_sav(source).to_dict()
    project = {
        "name": "Отказы",
        "inspection": inspection,
        "configuration": {
            "questions": inspection["questions"],
            "recodings": [],
            "banners": [],
            "filters": [],
            "report_filter_id": None,
        },
    }
    open_text = next(
        item["code"] for item in inspection["questions"] if item["question_type"] == "open_text"
    )

    with pytest.raises(ReportError, match="не найдены: NOPE"):
        build_live_table(source, project, questions=["NOPE"])
    with pytest.raises(ReportError, match=open_text):
        build_live_table(source, project, questions=[open_text])
    with pytest.raises(ReportError, match="Баннер не найден"):
        build_live_table(
            source, project, questions=["Q1"], banner_id="00000000-0000-0000-0000-000000000000"
        )


def test_table_preview_endpoint(tmp_path: Path) -> None:
    repository = ProjectRepository(tmp_path / "projects", max_upload_bytes=10_000_000)
    app.dependency_overrides[get_repository] = lambda: repository
    source = tmp_path / "fixture.sav"
    write_fixture(source)
    try:
        with TestClient(app) as client, source.open("rb") as stream:
            project_id = client.post(
                "/api/projects",
                files={"file": ("research.sav", stream, "application/octet-stream")},
            ).json()["id"]
            url = f"/api/projects/{project_id}/tables/preview"

            response = client.post(
                url,
                json={
                    "questions": ["Q1"],
                    "blocks": [{"label": "Пол", "sources": [{"kind": "question", "ref": "Q1"}]}],
                },
            )
            assert response.status_code == 200
            body = response.json()
            assert [column["base"] for column in body["columns"]] == [4, 2, 2]
            assert body["questions"][0]["code"] == "Q1"

            refused = client.post(url, json={"questions": ["NOPE"]})
            assert refused.status_code == 422
            both = client.post(
                url,
                json={
                    "questions": ["Q1"],
                    "banner_id": "00000000-0000-0000-0000-000000000000",
                    "blocks": [{"sources": [{"kind": "question", "ref": "Q1"}]}],
                },
            )
            assert both.status_code == 422
    finally:
        app.dependency_overrides.clear()


def test_cells_carry_the_index_to_total(tmp_path: Path) -> None:
    source = tmp_path / "significance.sav"
    project = _significance_project(source)
    _, blocks = _layout(project)

    table = build_live_table(source, project, questions=["OUTCOME"], blocks=blocks)

    yes = next(row for row in table["questions"][0]["rows"] if row["label"] == "Да")
    # 70% в первой группе против 62% по всей выборке.
    assert yes["cells"][0]["index"] == pytest.approx(100.0)
    assert yes["cells"][1]["index"] == pytest.approx(70 / 62 * 100)
    # База — не доля, индекса у неё нет.
    base_rows = [row for row in table["questions"][0]["rows"] if row["kind"] == "base"]
    assert all("index" not in cell for row in base_rows for cell in row["cells"])


def test_only_the_columns_of_the_layout_are_read(tmp_path: Path) -> None:
    """Пересчёт таблицы не читает весь массив (роадмап, PQ.3)."""
    source = tmp_path / "significance.sav"
    project = _significance_project(source)
    configuration = project["configuration"]
    configuration["banners"][0]["id"] = "banner"
    configuration["report_banner_id"] = "banner"
    configuration["filters"] = [
        {
            "id": "men",
            "name": "Первая группа",
            "rule": {
                "kind": "group",
                "operator": "and",
                "items": [
                    {
                        "kind": "condition",
                        "source": {"kind": "question", "ref": "GROUP"},
                        "operator": "in",
                        "values": [1],
                    }
                ],
            },
        }
    ]
    configuration["report_filter_id"] = "men"
    for question in configuration["questions"]:
        question["included_in_report"] = question["code"] == "OUTCOME"

    assert _needed_columns(project) == ["OUTCOME", "GROUP"]

    # Рассчитанный вес читает массив сам, поэтому столбцы не ограничиваются.
    configuration["report_settings"]["calculated_weight_id"] = "whatever"
    assert _needed_columns(project) is None


def test_export_gives_the_workbook_of_the_same_layout(tmp_path: Path) -> None:
    """Выгрузка таблицы — та же книга, что соответствующая часть отчёта."""
    source = tmp_path / "significance.sav"
    project = _significance_project(source)
    _, blocks = _layout(project)

    workbook, audit = export_live_table(
        source, project, questions=["OUTCOME"], blocks=blocks
    )

    assert workbook.startswith(b"PK")
    cells = _numeric_cells(workbook)
    table = build_live_table(source, project, questions=["OUTCOME"], blocks=blocks)
    shown = {
        f"{_column_letter(index)}{row['sheet_row']}": cell["value"]
        for row in table["questions"][0]["rows"]
        for index, cell in enumerate(row["cells"], start=2)
        if cell["value"] is not None
    }
    for ref, value in shown.items():
        assert cells[ref] == pytest.approx(value), ref
    assert "СТАТИСТИЧЕСКИЙ АУДИТ ТОПЛАЙНА" in audit


def test_export_answered_view_keeps_selected_questions(tmp_path: Path) -> None:
    source = tmp_path / "significance.sav"
    project = _significance_project(source)
    _, blocks = _layout(project)
    preview = build_live_table(
        source, project, questions=["OUTCOME"], blocks=blocks, sheet="filter",
    )
    workbook, audit = export_live_table(
        source, project, questions=["OUTCOME"], blocks=blocks, valid_view=True,
    )
    cells = _numeric_cells(workbook, sheet_index=2)
    assert preview["questions"][0]["code"] == "OUTCOME"
    for row in preview["questions"][0]["rows"]:
        for index, cell in enumerate(row["cells"], start=2):
            if cell["value"] is not None:
                ref = f"{_column_letter(index)}{row['sheet_row']}"
                assert cells[ref] == pytest.approx(cell["value"]), ref
    assert "topline_filter" in audit


def test_export_endpoint_returns_a_named_workbook(tmp_path: Path) -> None:
    repository = ProjectRepository(tmp_path / "projects", max_upload_bytes=10_000_000)
    app.dependency_overrides[get_repository] = lambda: repository
    source = tmp_path / "fixture.sav"
    write_fixture(source)
    try:
        with TestClient(app) as client, source.open("rb") as stream:
            project_id = client.post(
                "/api/projects",
                files={"file": ("research.sav", stream, "application/octet-stream")},
            ).json()["id"]

            response = client.post(
                f"/api/projects/{project_id}/tables/export",
                json={"questions": ["Q1"]},
            )

            assert response.status_code == 200
            assert response.content.startswith(b"PK")
            assert "filename*=UTF-8''" in response.headers["content-disposition"]
            assert response.headers["content-disposition"].endswith("%D1%86%D0%B0.xlsx")

            counted = client.post(
                f"/api/projects/{project_id}/tables/export",
                json={"questions": ["Q1"], "sheet": "counts"},
            )
            with ZipFile(BytesIO(counted.content)) as archive:
                assert "Счётчики" in archive.read("xl/workbook.xml").decode("utf-8")
    finally:
        app.dependency_overrides.clear()


def test_export_of_the_whole_report_takes_every_included_question(tmp_path: Path) -> None:
    repository = ProjectRepository(tmp_path / "projects", max_upload_bytes=10_000_000)
    app.dependency_overrides[get_repository] = lambda: repository
    source = tmp_path / "fixture.sav"
    write_fixture(source)
    try:
        with TestClient(app) as client, source.open("rb") as stream:
            project = client.post(
                "/api/projects",
                files={"file": ("research.sav", stream, "application/octet-stream")},
            ).json()
            url = f"/api/projects/{project['id']}/tables/export"
            included = [
                item for item in project["configuration"]["questions"] if item["included_in_report"]
            ]
            other = next(item for item in included if item["code"] != "Q1")

            table = client.post(url, json={"questions": ["Q1"], "scope": "table"})
            report = client.post(url, json={"questions": ["Q1"], "scope": "report"})

            assert table.status_code == report.status_code == 200
            assert report.headers["content-disposition"].endswith(".xlsx")

            def strings(content: bytes) -> str:
                with ZipFile(BytesIO(content)) as archive:
                    return archive.read("xl/sharedStrings.xml").decode("utf-8")

            assert other["label"] not in strings(table.content)
            assert other["label"] in strings(report.content)
    finally:
        app.dependency_overrides.clear()


def test_count_rows_reach_the_table_as_bases(tmp_path: Path) -> None:
    source = tmp_path / "significance.sav"
    project = _significance_project(source, show_counts=True)
    _, blocks = _layout(project)

    table = build_live_table(source, project, questions=["OUTCOME"], blocks=blocks)

    rows = {row["label"]: row for row in table["questions"][0]["rows"]}
    counts = rows["Да, N"]
    assert counts["kind"] == "base"
    assert [cell["value"] for cell in counts["cells"]] == [62, 42, 20]
    assert all("index" not in cell for cell in counts["cells"])


def test_counts_table_is_the_counts_sheet_of_the_workbook(tmp_path: Path) -> None:
    """«Числа» на экране — запись листа «Счётчики», без долей и тестов."""
    source = tmp_path / "significance.sav"
    project = _significance_project(source, counts_sheet=True)
    codes, blocks = _layout(project)

    table = build_live_table(source, project, questions=codes, blocks=blocks, sheet="counts")
    # Листы книги по порядку: topline_main, topline_filter, Содержание,
    # Параметры, Счётчики.
    workbook = _numeric_cells(build_topline_xlsx(source, project), sheet_index=5)

    outcome = next(item for item in table["questions"] if item["code"] == "OUTCOME")
    rows = {row["label"]: row for row in outcome["rows"]}
    assert rows["Да"]["kind"] == "value"
    assert [cell["value"] for cell in rows["Да"]["cells"]] == [62, 42, 20]
    assert all(cell["decimals"] == 0 for cell in rows["Да"]["cells"])
    assert table["tests"] == 0
    assert not table["settings"]["compare_to_total"]
    assert not table["settings"]["compare_pairwise"]
    shown = {
        f"{_column_letter(index)}{row['sheet_row']}": cell["value"]
        for question in table["questions"]
        for row in question["rows"]
        for index, cell in enumerate(row["cells"], start=2)
        if cell["value"] is not None
    }
    assert shown
    for ref, value in shown.items():
        assert workbook[ref] == pytest.approx(value), ref


def test_counts_export_adds_the_counts_sheet(tmp_path: Path) -> None:
    """Выгрузка из «Чисел» несёт лист «Счётчики», даже если в книге он выключен."""
    source = tmp_path / "significance.sav"
    project = _significance_project(source)
    _, blocks = _layout(project)

    def sheets(content: bytes) -> str:
        with ZipFile(BytesIO(content)) as archive:
            return archive.read("xl/workbook.xml").decode("utf-8")

    plain, _ = export_live_table(source, project, questions=["OUTCOME"], blocks=blocks)
    counted, _ = export_live_table(
        source, project, questions=["OUTCOME"], blocks=blocks, counts_sheet=True
    )

    assert "Счётчики" not in sheets(plain)
    assert "Счётчики" in sheets(counted)
    assert project["configuration"]["report_settings"].get("counts_sheet") is not True


def test_row_percents_reach_the_table_without_index(tmp_path: Path) -> None:
    source = tmp_path / "significance.sav"
    project = _significance_project(source, row_percents=True)
    _, blocks = _layout(project)

    table = build_live_table(source, project, questions=["OUTCOME"], blocks=blocks)

    rows = {row["label"]: row for row in table["questions"][0]["rows"]}
    shares = rows["Да, % по строке"]
    assert shares["kind"] == "value"
    assert shares["cells"][1]["value"] == pytest.approx(42 / 62 * 100)
    assert all("index" not in cell for cell in shares["cells"])


def test_table_separates_letters_of_the_second_confidence_level(tmp_path: Path) -> None:
    from tests.test_report import _secondary_project

    source = tmp_path / "secondary.sav"
    project = _secondary_project(source, secondary_confidence_level=0.9)
    blocks = project["configuration"]["banners"][0]["blocks"]

    table = build_live_table(source, project, questions=["OUTCOME"], blocks=blocks)

    yes = next(row for row in table["questions"][0]["rows"] if row["label"] == "Да")
    assert yes["cells"][1]["higher_than"] == []
    assert yes["cells"][1]["higher_than_secondary"] == ["c"]
    assert table["settings"]["secondary_confidence_level"] == 0.9



def test_live_nets_and_top_size_apply_without_saving(tmp_path: Path) -> None:
    """NET и Top/Bottom «на лету»: считаются, но в проект не сохраняются."""
    source = tmp_path / "significance.sav"
    project = _significance_project(source)
    _, blocks = _layout(project)
    overrides = {"OUTCOME": {"nets": [{"label": "Любой ответ", "values": ["Да", "Нет"]}]}}

    table = build_live_table(
        source, project, questions=["OUTCOME"], blocks=blocks, overrides=overrides
    )

    rows = {row["label"]: row for row in table["questions"][0]["rows"]}
    assert rows["NET: Любой ответ"]["cells"][0]["value"] == pytest.approx(100.0)
    # Проект не тронут: NET-групп у вопроса как не было, так и нет.
    outcome = next(
        item for item in project["configuration"]["questions"] if item["code"] == "OUTCOME"
    )
    assert not outcome.get("nets")

    plain = build_live_table(source, project, questions=["OUTCOME"], blocks=blocks)
    assert all(not row["label"].startswith("NET") for row in plain["questions"][0]["rows"])


def test_live_top_size_is_set_per_question(tmp_path: Path) -> None:
    """Размер Top/Bottom экрана — свой у вопроса, а не у всей таблицы."""
    source = tmp_path / "output.sav"
    project = _output_project(source, _output_frame())
    overrides = {"SCALE": {"scale_box": 3}}

    table = build_live_table(
        source, project, questions=["SCALE", "AMOUNT"], overrides=overrides
    )

    rows = {row["label"]: row for row in table["questions"][0]["rows"]}
    assert "Top-2" not in rows
    # Коды 3, 4, 5 у четырёх из шести.
    assert rows["Top-3"]["cells"][0]["value"] == pytest.approx(4 / 6 * 100)
    # Настройка отчёта не тронута: книга по-прежнему считает Top-2.
    assert project["configuration"]["report_settings"].get("scale_box", 2) == 2
    scale = next(
        item for item in project["configuration"]["questions"] if item["code"] == "SCALE"
    )
    assert "scale_box" not in scale


def test_live_top_and_bottom_can_be_inverted(tmp_path: Path) -> None:
    """Шкала, где 1 значит «лучше»: Top берёт младшие коды, Bottom — старшие."""
    source = tmp_path / "output.sav"
    project = _output_project(source, _output_frame())
    overrides = {"SCALE": {"scale_inverted": True}}

    table = build_live_table(source, project, questions=["SCALE"], overrides=overrides)

    rows = {row["label"]: row for row in table["questions"][0]["rows"]}
    # Коды 1 и 2 — у двух из шести; 4 и 5 — у трёх из шести.
    assert rows["Top-2"]["cells"][0]["value"] == pytest.approx(2 / 6 * 100)
    assert rows["Bottom-2"]["cells"][0]["value"] == pytest.approx(3 / 6 * 100)


def test_answered_view_keeps_complete_questions_and_shows_each_column_base(tmp_path: Path) -> None:
    from sav_analytics.core.sav_reader import inspect_sav

    source = tmp_path / "bases.sav"
    write_fixture(source)
    inspection = inspect_sav(source).to_dict()
    project = {"name": "Базы", "inspection": inspection,
               "configuration": {"questions": inspection["questions"], "recodings": [],
                                 "banners": [], "filters": []}}
    blocks = [{"label": "Пол", "sources": [{"kind": "question", "ref": "Q1"}]}]
    table = build_live_table(source, project, questions=["Q1", "Q2", "Q3"],
                             blocks=blocks, sheet="filter")
    assert [q["code"] for q in table["questions"]] == ["Q1", "Q2", "Q3"]
    # Независимый подсчёт четырёх строк фикстуры: Q2 отсутствует у второй женщины.
    expected = {"Q1": [4, 2, 2], "Q2": [3, 2, 1], "Q3": [4, 2, 2]}
    for question in table["questions"]:
        base = next(row for row in question["rows"] if row["label"] == "Валидная база, N")
        assert [cell["value"] for cell in base["cells"]] == expected[question["code"]]
    assert project["configuration"]["questions"] == inspection["questions"]


def test_batch_prepares_shared_data_once_and_preserves_section_results(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sav_analytics.core.reporting import data
    from sav_analytics.core.sav_reader import inspect_sav

    source = tmp_path / "shared.sav"
    write_fixture(source)
    inspection = inspect_sav(source).to_dict()
    project = {
        "name": "Shared",
        "inspection": inspection,
        "configuration": {"questions": inspection["questions"]},
    }
    sections = [["Q3", "Q2"], ["Q2", "Q1"]]
    expected = [build_live_table(source, project, questions=codes) for codes in sections]
    read_frame = data.read_project_frame
    loaded = []

    def read(*args, **kwargs):
        loaded.append(args[2])
        return read_frame(*args, **kwargs)

    monkeypatch.setattr(data, "read_project_frame", read)
    batch = prepare_live_tables(
        source, project, question_sets=sections, banner_id=None, filter_id=None,
    )
    assert [batch.render(codes) for codes in sections] == expected
    assert len(loaded) == 1
    assert set(loaded[0]) == {"Q1", "Q2", "Q3_1", "Q3_2"}


def test_weighted_numeric_mean_uses_only_valid_filtered_answers(tmp_path: Path) -> None:
    import pandas as pd
    import pyreadstat

    from sav_analytics.core.autoreport import numbers_for_model, table_numbers
    from sav_analytics.core.sav_reader import inspect_sav

    source = tmp_path / "weights.sav"
    pyreadstat.write_sav(pd.DataFrame({
        "Q": [10.0, 20.0, float("nan"), 80.0, 40.0],
        "CUT": [1, 1, 1, 2, 2],
        "WGT": [1.0, 3.0, 2.0, 4.0, 5.0],
    }), source)
    inspection = inspect_sav(source).to_dict()
    next(q for q in inspection["questions"] if q["code"] == "Q")["question_type"] = "numeric"
    filter_id = "filtered"
    project = {
        "name": "Weighted",
        "inspection": inspection,
        "configuration": {
            "questions": inspection["questions"],
            "report_settings": {"weight_variable": "WGT"},
            "filters": [{"id": filter_id, "name": "Включённые", "rule": {
                "operator": "and", "items": [
                    {
                        "kind": "condition",
                        "source": {"kind": "question", "ref": "CUT"},
                        "operator": "eq",
                        "values": [1],
                    },
                ],
            }}],
        },
    }
    live = build_live_table(source, project, questions=["Q"], filter_id=filter_id)
    mean = next(row for row in live["questions"][0]["rows"] if row["label"] == "Среднее")
    cell = mean["cells"][0]
    assert live["columns"][0]["base"] == 3
    assert cell["base"] == 2
    assert cell["denominator"] == pytest.approx((1 + 3) / 3)
    assert cell["value"] == pytest.approx((10 + 3 * 20) / 4)
    assert "Валидная база показателя, N = 2." in cell["protocol"]

    book, _ = export_live_table(source, project, questions=["Q"], filter_id=filter_id)
    assert _numeric_cells(book)[f"B{mean['sheet_row']}"] == pytest.approx(cell["value"])
    with ZipFile(BytesIO(book)) as archive:
        comment = archive.read("xl/comments1.xml").decode()
    assert "Валидная база показателя, N = 2." in comment

    payload = numbers_for_model(table_numbers(live))[0]
    model_mean = next(row for row in payload["rows"] if row["label"] == "Среднее")
    assert model_mean["bases"] == [2]
    assert model_mean["weight_sums"] == pytest.approx([4 / 3])
