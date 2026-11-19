from copy import deepcopy
from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient

from sav_analytics.core.nested_questions import nest_questions
from tests.test_question_groups import _create, _group
from tests.test_question_groups import client as client


def test_q20_q36_shaped_multiple_groups_keep_all_their_variables():
    questions = [
        {
            "code": f"Q{number}",
            "label": f"Q{number}",
            "role": "question",
            "question_type": "multiple_choice_dichotomy",
            "source_variables": [f"Q{number}_{item}" for item in range(1, 24)],
            "base_filter_id": f"base-{number}",
            "special_items": [f"Q{number}_23"],
        }
        for number in range(20, 37)
        if number not in {26, 34}
    ]
    before = deepcopy(questions)
    result = nest_questions(questions, "Блок", {q["code"]: q["label"] for q in questions})
    assert questions == before
    assert len(result) == 15
    assert sum(len(q["source_variables"]) for q in result) == 345
    assert [{k: v for k, v in q.items() if k != "nested_group"} for q in result] == before


@pytest.mark.parametrize("kind", ["multiple_choice_dichotomy", "multiple_choice_categorical"])
def test_nested_multiple_groups_preserve_previews(client: TestClient, tmp_path: Path, kind):
    project_id = _create(client, tmp_path)
    url = f"/api/projects/{project_id}"
    sources = ["TV", "WEB"] if kind == "multiple_choice_dichotomy" else ["FIRST", "SECOND"]
    grouped = _group(client, project_id, codes=sources, question_type=kind)
    assert grouped.status_code == 200, grouped.text
    question = next(
        q
        for q in grouped.json()["configuration"]["questions"]
        if q["question_type"] == kind and set(q["source_variables"]) == set(sources)
    )
    code = question["code"]
    preview = client.get(f"{url}/questions/{code}/preview").json()
    result = client.post(
        f"{url}/questions/nest",
        json={
            "label": "Общий блок",
            "brands": {code: "Подгруппа 1", "SEX": "Подгруппа 2"},
        },
    )
    assert result.status_code == 422, result.text
    assert "Объединение для анализа невозможно" in result.json()["detail"]
    assert client.get(f"{url}/questions/{code}/preview").json() == preview
    saved = next(
        q for q in client.get(url).json()["configuration"]["questions"] if q["code"] == code
    )
    assert {k: v for k, v in saved.items() if k != "nested_group"} == question


def test_nested_block_preserves_questions_preview_and_refresh(client: TestClient, tmp_path: Path):
    project_id = _create(client, tmp_path)
    url = f"/api/projects/{project_id}"
    before = client.get(url).json()
    codes = ["SPEED", "PRICE"]
    originals = {q["code"]: deepcopy(q) for q in before["configuration"]["questions"]}
    previews = {code: client.get(f"{url}/questions/{code}/preview").json() for code in codes}
    export_body = {"questions": codes, "sheet": "main", "scope": "table"}
    workbook_before = client.post(f"{url}/tables/export", json=export_body)
    assert workbook_before.status_code == 200
    response = client.post(
        f"{url}/questions/nest",
        json={
            "label": "Оценки брендов",
            "brands": {codes[0]: "Delko", codes[1]: "КИТ"},
        },
    )
    assert response.status_code == 200, response.text
    after = response.json()
    workbook_after = client.post(f"{url}/tables/export", json=export_body)
    assert workbook_after.status_code == 200
    namespace = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}

    def numbers(content):
        with ZipFile(BytesIO(content)) as archive:
            sheet = ElementTree.fromstring(archive.read("xl/worksheets/sheet1.xml"))
            return [
                cell.find("m:v", namespace).text
                for cell in sheet.findall(".//m:c", namespace)
                if cell.get("t") not in {"s", "inlineStr"}
                and cell.find("m:v", namespace) is not None
            ]

    assert sorted(numbers(workbook_before.content)) != []
    assert sorted(numbers(workbook_after.content)) != []
    with ZipFile(BytesIO(workbook_after.content)) as archive:
        labels = archive.read("xl/sharedStrings.xml").decode()
        assert "Оценки брендов" in labels and "Delko" in labels and "КИТ" in labels
    assert len(after["configuration"]["questions"]) == len(originals)
    for question in after["configuration"]["questions"]:
        original = originals[question["code"]]
        assert {k: v for k, v in question.items() if k != "nested_group"} == original
    for code in codes:
        assert client.get(f"{url}/questions/{code}/preview").json() == previews[code]
    identifier = next(
        q["nested_group"]["id"]
        for q in after["configuration"]["questions"]
        if q["code"] == codes[0]
    )
    refreshed = client.post(f"{url}/structure/refresh")
    assert refreshed.status_code == 200, refreshed.text
    assert (
        sum(bool(q.get("nested_group")) for q in refreshed.json()["configuration"]["questions"])
        == 2
    )
    removed = client.post(f"{url}/questions/unnest", json={"group_id": identifier})
    assert removed.status_code == 200, removed.text
    assert not any(q.get("nested_group") for q in removed.json()["configuration"]["questions"])


def test_nested_validation_is_atomic_and_undoable(client: TestClient, tmp_path: Path):
    project_id = _create(client, tmp_path)
    url = f"/api/projects/{project_id}"
    before = client.get(url).json()["configuration"]["questions"]
    for brands in ({"SPEED": "Delko", "missing": "КИТ"}, {"SPEED": "", "PRICE": "КИТ"}):
        response = client.post(f"{url}/questions/nest", json={"label": "Блок", "brands": brands})
        assert response.status_code == 422
        assert client.get(url).json()["configuration"]["questions"] == before
    response = client.post(
        f"{url}/questions/nest",
        json={
            "label": "Блок",
            "brands": {"SPEED": "Delko", "PRICE": "КИТ"},
        },
    )
    assert response.status_code == 200, response.text
    undone = client.post(f"{url}/undo")
    assert undone.status_code == 200
    assert undone.json()["configuration"]["questions"] == before
