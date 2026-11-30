"""Client-facing generation gates and preservation of validated revisions."""

import copy
import io
import zipfile
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from sav_analytics.actor import Actor, bind_actor, reset_actor
from sav_analytics.api import app
from sav_analytics.api_dependencies import get_long_chat_model, get_settings
from sav_analytics.assistant.models import ModelReply, ToolCall
from sav_analytics.core.survey_documents import read_source
from sav_analytics.core.survey_studio import validate
from sav_analytics.db.schema import survey_drafts
from sav_analytics.routers.survey_programming import _engine, purge_expired


def questionnaire():
    return {
        "Magic": "SS2EQN",
        "Version": "2.4",
        "Name": "Покупки",
        "ExportedQuestionnaireFlags": {},
        "ExportedSurveyFlags": {},
        "Questions": [
            {
                "Number": 1,
                "OrderIdx": 1,
                "Text": "Ваш возраст?",
                "QuestionType": "Numeric",
                "ExportedQuestionFlags": {},
                "ExportedSurveyFlags": {},
            }
        ],
    }


class Model:
    def __init__(self):
        self.answers = []
        self.calls = []

    def complete(self, system, messages, tools):
        self.calls.append((system, messages, tools))
        name, result = self.answers.pop(0)
        return ModelReply(tool_calls=[ToolCall("call", name, result)], content=None)

    def ready(self, document=None):
        self.answers += [
            ("classify_request", {"allowed": True}),
            ("submit_questionnaire", {"questionnaire": document or questionnaire()}),
            ("report_validation", {"errors": [], "warnings": []}),
        ]


@pytest.fixture
def client_model(tmp_path, monkeypatch):
    monkeypatch.setenv("SAV_ANALYTICS_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SAV_ANALYTICS_DATABASE_URL", f"sqlite:///{tmp_path / 'drafts.db'}")
    get_settings.cache_clear()
    model = Model()
    app.dependency_overrides[get_long_chat_model] = lambda: model
    with TestClient(app) as client:
        yield client, model
    app.dependency_overrides.pop(get_long_chat_model, None)


def create(client):
    return client.post(
        "/api/survey-programming",
        data={
            "mode": "description",
            "consent": "true",
            "text": "Анкета про покупки и возраст",
        },
    )


def test_consent_and_scope_block_model_output(client_model):
    client, model = client_model
    refused = client.post(
        "/api/survey-programming",
        data={
            "mode": "description",
            "consent": "false",
            "text": "Анкета",
        },
    )
    assert refused.status_code == 403
    assert not model.calls
    model.answers = [("classify_request", {"allowed": False})]
    assert create(client).status_code == 422
    assert client.get("/api/survey-programming").json()["drafts"] == []


def test_clarification_then_revision_and_failed_candidate(client_model):
    client, model = client_model
    model.answers = [
        ("classify_request", {"allowed": True}),
        ("ask_questionnaire_details", {"questions": ["Какой диапазон возраста?"]}),
        ("report_validation", {"errors": [], "warnings": []}),
    ]
    created = create(client)
    assert created.status_code == 201, created.text
    draft = created.json()
    path = f"/api/survey-programming/{draft['id']}"
    assert client.get(path + "/export/questionnaire.json").status_code == 409
    model.ready()
    ready = client.post(path + "/messages", json={"message": "От 18 лет", "turn": 1})
    assert ready.json()["version"] == 1
    assert client.get(path + "/export/questionnaire.json").json() == questionnaire()
    bad = questionnaire()
    bad["Questions"].append(copy.deepcopy(bad["Questions"][0]))
    model.answers = [("classify_request", {"allowed": True})] + [
        ("submit_questionnaire", {"questionnaire": bad})
    ] * 2
    failed = client.post(path + "/messages", json={"message": "Добавь вопрос", "turn": 2})
    assert failed.json()["status"] == "blocked"
    assert failed.json()["version"] == 1
    assert client.get(path + "/export/questionnaire.json").json() == questionnaire()
    before = len(model.calls)
    assert client.post(path + "/messages", json={"message": "Правка", "turn": 1}).status_code == 409
    assert len(model.calls) == before


def test_draft_owner_and_expiry(client_model):
    client, model = client_model
    model.ready()
    token = bind_actor(Actor("alice", "alice"))
    try:
        draft = create(client).json()
        path = f"/api/survey-programming/{draft['id']}"
        assert client.get(path).status_code == 200
    finally:
        reset_actor(token)
    assert client.get(path).status_code == 404
    assert client.get(path + "/export/questionnaire.json").status_code == 404
    from sav_analytics.db.engine import utcnow

    settings = get_settings()
    with _engine(settings).begin() as conn:
        conn.execute(survey_drafts.update().values(expires_at=utcnow() - timedelta(seconds=1)))
    purge_expired(settings)
    with _engine(settings).connect() as conn:
        assert conn.execute(survey_drafts.select()).first() is None


def test_javascript_is_checked_without_execution_and_maxdiff_rows():
    doc = questionnaire()
    doc["ScriptPreProcessing"] = "while (true) {}"
    assert validate(doc) == []
    doc["ScriptPreProcessing"] = "const broken = ;"
    assert any("ScriptPreProcessing" in error for error in validate(doc))
    doc.pop("ScriptPreProcessing")
    doc["Questions"][0]["QuestionType"] = "MaxDiff"
    assert any("RowList" in error for error in validate(doc))


def test_text_and_docx_preserve_source_order():
    text = "Анкета с вопросами и переходами по ответам"
    assert read_source("source.txt", text.encode("utf-16")) == text
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        archive.writestr(
            "word/document.xml",
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            f"<w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>",
        )
    assert read_source("source.docx", stream.getvalue()) == text
