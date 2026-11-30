"""Independent references: hand covariance, stdlib variance, SVD and SciPy paired t."""

import base64
import json
import statistics
from io import BytesIO
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import numpy as np
import pandas as pd
import pyreadstat
import pytest
from fastapi.testclient import TestClient
from scipy import stats

from sav_analytics.api import app, get_repository
from sav_analytics.core.research_methods import MethodError
from sav_analytics.core.sav_reader import inspect_sav
from sav_analytics.core.scale_analysis import analysis_bundle, scale_analysis
from sav_analytics.repository import ProjectRepository


def _data(size=80):
    rng = np.random.default_rng(42)
    first = rng.normal(3, 1, size)
    return pd.DataFrame({
        "BEFORE": first, "AFTER": first + rng.normal(.4, .8, size),
        "THIRD": first + rng.normal(0, .5, size),
        "weight": np.tile([1., 2.], size // 2),
        "WAVE": np.tile([1., 2.], size // 2),
    })


def _project(path, frame):
    pyreadstat.write_sav(
        frame, path, variable_measure={col: "scale" for col in frame},
        variable_value_labels={"WAVE": {1: "Первая", 2: "Вторая"}} if "WAVE" in frame else {},
    )
    inspection = inspect_sav(path).to_dict()
    questions = [{
        "code": col, "label": col, "source_variables": [col], "question_type": "numeric",
        "role": "weight" if col == "weight" else "wave" if col == "WAVE" else "question",
    } for col in frame]
    return {"inspection": inspection, "configuration": {
        "questions": questions, "recodings": [], "filters": [], "report_settings": {},
        "wave_view": {"mode": "all"},
    }}


def _alpha_reference(matrix):
    # Direct definition using Python sample variances, independent of covariance code.
    items = list(zip(*matrix, strict=True))
    k = len(items)
    return k / (k - 1) * (
        1 - sum(statistics.variance(col) for col in items)
        / statistics.variance([sum(row) for row in matrix])
    )


def test_transparent_hand_fixture(tmp_path):
    x = np.tile([1., 1., -1., -1.], 10)
    z = np.tile([1., -1., 1., -1.], 10)
    path = tmp_path / "hand.sav"
    project = _project(path, pd.DataFrame({"BEFORE": x, "AFTER": x + z}))
    alpha = scale_analysis(path, project, "reliability", ["BEFORE", "AFTER"])
    assert alpha["metrics"][0][1] == pytest.approx(.8)
    assert alpha["tables"][0]["rows"][0][1] == pytest.approx(1 / np.sqrt(2))
    assert alpha["tables"][0]["rows"][0][2] is None
    pca = scale_analysis(path, project, "pca", ["BEFORE", "AFTER"], 1)
    assert pca["tables"][0]["rows"][0][1] == pytest.approx(1 + 1 / np.sqrt(2))
    assert pca["tables"][0]["rows"][1][1] == pytest.approx(1 - 1 / np.sqrt(2))


@pytest.mark.parametrize("weighted", [False, True])
def test_alpha_and_pca_independent_references(tmp_path, weighted):
    frame = _data()
    path = tmp_path / "scales.sav"
    project = _project(path, frame)
    codes = ["BEFORE", "AFTER", "THIRD"]
    if weighted:
        project["configuration"]["report_settings"]["weight_variable"] = "weight"
    matrix = frame[codes].to_numpy()
    if weighted:
        matrix = np.repeat(matrix, frame.weight.astype(int), axis=0)
    result = scale_analysis(path, project, "reliability", codes)
    assert result["metrics"][0][1] == pytest.approx(_alpha_reference(matrix))
    for i, row in enumerate(result["tables"][0]["rows"]):
        remaining = np.delete(matrix, i, axis=1)
        assert row[1] == pytest.approx(stats.pearsonr(matrix[:, i], remaining.sum(axis=1))[0])
        assert row[2] == pytest.approx(_alpha_reference(remaining))
    pca = scale_analysis(path, project, "pca", codes, 3)
    standardized = (matrix - matrix.mean(axis=0)) / matrix.std(axis=0, ddof=1)
    _, singular, vectors = np.linalg.svd(standardized, full_matrices=False)
    eigenvalues = singular**2 / (len(matrix) - 1)
    assert [row[1] for row in pca["tables"][0]["rows"]] == pytest.approx(eigenvalues)
    loads = np.array([row[1:] for row in pca["tables"][1]["rows"]])
    assert np.abs(loads) == pytest.approx(np.abs(vectors.T * np.sqrt(eigenvalues)))
    assert pca["metrics"][1][1] == pytest.approx(100)


@pytest.mark.parametrize("weighted", [False, True])
def test_paired_direction_interval_effect_and_weight_scale(tmp_path, weighted):
    frame = _data()
    path = tmp_path / "pairs.sav"
    project = _project(path, frame)
    if weighted:
        project["configuration"]["report_settings"]["weight_variable"] = "weight"
    result = scale_analysis(path, project, "paired", ["BEFORE", "AFTER"])
    values = dict(result["metrics"])
    differences = (frame.AFTER - frame.BEFORE).tolist()
    if weighted:
        weights = frame.weight.tolist()
        total = sum(weights)
        mean = sum(d * w for d, w in zip(differences, weights, strict=True)) / total
        n = total**2 / sum(w*w for w in weights)
        variance = sum(w*(d-mean)**2 for d, w in zip(differences, weights, strict=True)) / (
            total - sum(w*w for w in weights) / total)
        reference_t = mean / (variance / n)**.5
        assert values["t"] == pytest.approx(reference_t)
        assert values["p-value"] == pytest.approx(2 * stats.t.sf(abs(reference_t), n-1))
        assert "ПРИБЛИЖЁННЫЙ" in " ".join(result["notes"])
        frame.weight *= 5
        pyreadstat.write_sav(frame, path)
        again = scale_analysis(path, project, "paired", ["BEFORE", "AFTER"])
        assert dict(again["metrics"]) == pytest.approx(values)
    else:
        reference = stats.ttest_rel(frame.AFTER, frame.BEFORE)
        interval = reference.confidence_interval()
        assert values["t"] == pytest.approx(reference.statistic)
        assert values["p-value"] == pytest.approx(reference.pvalue)
        assert values["95% ДИ: нижняя граница"] == pytest.approx(interval.low)
        assert values["95% ДИ: верхняя граница"] == pytest.approx(interval.high)
        assert values["d_z Коэна"] == pytest.approx(
            statistics.mean(differences) / statistics.stdev(differences))
    reverse = scale_analysis(path, project, "paired", ["AFTER", "BEFORE"])
    assert dict(reverse["metrics"])["t"] == pytest.approx(-values["t"])


@pytest.mark.parametrize("method", ["reliability", "pca", "paired"])
def test_missing_special_filter_wave_and_export_agree(tmp_path, method):
    frame = _data(160)
    frame.loc[0, "BEFORE"] = np.nan
    frame.loc[2, "BEFORE"] = 99
    frame.loc[4, "AFTER"] = -9
    path = tmp_path / "missing.sav"
    project = _project(path, frame)
    config = project["configuration"]
    config["questions"][0]["special_values"] = [99]
    config["questions"][1]["not_applicable_values"] = [-9]
    config["wave_view"] = {"mode": "wave", "value": 1}
    config["report_filter_id"] = "positive"
    config["filters"] = [{"id": "positive", "name": "Positive", "rule": {
        "kind": "group", "operator": "and", "items": [{
            "kind": "condition", "source": {"kind": "question", "ref": "THIRD"},
            "operator": "gt", "lower": 2,
        }],
    }}]
    result = scale_analysis(path, project, method, ["BEFORE", "AFTER"])
    valid = (frame.WAVE == 1) & (frame.THIRD > 2)
    assert result["base_before"] == int(valid.sum())
    valid &= frame.BEFORE.notna() & (frame.BEFORE != 99) & (frame.AFTER != -9)
    assert result["base"] == int(valid.sum())
    assert result["wave_view"]["label"] == "Первая"
    with ZipFile(BytesIO(base64.b64decode(analysis_bundle(result)))) as archive:
        audit = archive.read("statistics.txt").decode()
        assert json.loads(audit.split("\n\n", 1)[1]) == result
        assert "respondents" not in audit
        with ZipFile(BytesIO(archive.read("analysis.xlsx"))) as xlsx:
            ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
            xml = ET.fromstring(xlsx.read("xl/worksheets/sheet1.xml"))
            cells = {c.attrib["r"]: c.findtext("s:v", namespaces=ns)
                     for c in xml.findall(".//s:c", ns)}
            assert int(cells["B3"]) == result["base"]
            for i, (_, number) in enumerate(result["metrics"], 7):
                assert float(cells[f"B{i}"]) == pytest.approx(number)


@pytest.mark.parametrize("method", ["reliability", "pca", "paired"])
def test_guards_empty_small_constant_and_invalid_weights(tmp_path, method):
    frame = _data()
    path = tmp_path / "guards.sav"
    project = _project(path, frame)
    with pytest.raises(MethodError, match="разных"):
        scale_analysis(path, project, method, ["BEFORE", "BEFORE"])
    with pytest.raises(MethodError, match="числовые"):
        scale_analysis(path, project, method, ["BEFORE", "UNKNOWN"])
    project["configuration"]["report_settings"]["weight_variable"] = "BEFORE"
    with pytest.raises(MethodError, match="Вес|вес"):
        scale_analysis(path, project, method, ["BEFORE", "AFTER"])
    project["configuration"]["report_settings"] = {}
    project["configuration"]["wave_view"] = {"mode": "wave", "value": 1}
    for size in (0, 29):
        pyreadstat.write_sav(frame.iloc[:size], path)
        with pytest.raises(MethodError, match="полных ответов"):
            scale_analysis(path, project, method, ["BEFORE", "AFTER"])
    project["configuration"]["wave_view"] = {"mode": "all"}
    if method == "paired":
        # Exact integers: differences are constant, including the all-zero case.
        frame.BEFORE = np.arange(80, dtype=float)
        frame.AFTER = frame.BEFORE + 2
    else:
        frame.BEFORE = 2.0
    pyreadstat.write_sav(frame, path)
    with pytest.raises(MethodError, match="разброса|постоянна"):
        scale_analysis(path, project, method, ["BEFORE", "AFTER"])


def test_matrix_items_inherit_missing_policy(tmp_path):
    frame = _data()
    frame.loc[0, "BEFORE"] = 99
    path = tmp_path / "matrix.sav"
    project = _project(path, frame)
    project["configuration"]["questions"] = [{
        "code": "M", "label": "Шкала", "question_type": "matrix", "role": "question",
        "source_variables": ["BEFORE", "AFTER", "THIRD"],
        "special_values": [99], "special_items": ["THIRD"],
    }]
    result = scale_analysis(path, project, "reliability", ["matrix:M:BEFORE", "matrix:M:AFTER"])
    assert result["base"] == 79
    with pytest.raises(MethodError):
        scale_analysis(path, project, "pca", ["matrix:M:BEFORE", "matrix:M:THIRD"])


def test_api_validation_read_only_and_export(tmp_path):
    path = tmp_path / "api.sav"
    _project(path, _data())
    repository = ProjectRepository(tmp_path / "projects", max_upload_bytes=10_000_000)
    app.dependency_overrides[get_repository] = lambda: repository
    try:
        with TestClient(app) as client, path.open("rb") as stream:
            project = client.post("/api/projects", files={"file": ("api.sav", stream)}).json()
            base = f"/api/projects/{project['id']}"
            for method in ("reliability", "pca", "paired"):
                response = client.post(f"{base}/analysis/scales/{method}", json={
                    "codes": ["BEFORE", "AFTER"], "components": 2,
                })
                assert response.status_code == 200, response.text
                assert response.json()["result"]["base"] == 80
                assert response.json()["download"]
            assert client.get(base).json()["configuration"] == project["configuration"]
            for body in ({"codes": []}, {"codes": ["BEFORE"]*31},
                         {"codes": ["BEFORE", "AFTER"], "components": 3}):
                assert client.post(f"{base}/analysis/scales/pca", json=body).status_code == 422
            assert client.post(f"{base}/analysis/scales/unknown", json={
                "codes": ["BEFORE", "AFTER"],
            }).status_code == 422
    finally:
        app.dependency_overrides.clear()
