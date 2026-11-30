"""Private drafts and consent for questionnaire programming outside SAV projects."""

from __future__ import annotations

import json
from datetime import timedelta
from hashlib import sha256
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import sqlalchemy as sa
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field, StrictBool
from sqlalchemy.engine import Engine

from ..actor import current_actor_id
from ..api_dependencies import get_long_chat_model, get_settings
from ..assistant.models import ChatModel, ModelError
from ..assistant.survey_programming import REFUSAL, generate, scoped
from ..core.questionnaire import MAX_QUESTIONNAIRE_BYTES, MAX_TEXT_CHARS, QuestionnaireError
from ..core.survey_documents import read_source
from ..db.engine import aware, get_engine, utcnow
from ..db.schema import survey_drafts
from ..settings import Settings

router = APIRouter(prefix="/api/survey-programming", tags=["survey-programming"])
SettingsDep = Annotated[Settings, Depends(get_settings)]
ModelDep = Annotated[ChatModel | None, Depends(get_long_chat_model)]
RETENTION = timedelta(days=7)
_NOT_FOUND = "Анкета не найдена или срок хранения истёк."


class EditMessage(BaseModel):
    message: str = Field(min_length=1, max_length=12_000)
    turn: int = Field(ge=1)
    consent: StrictBool = False


def _engine(settings: Settings) -> Engine:
    return get_engine(settings.resolved_database_url, migrate=settings.auto_migrate)


def _owner() -> str:
    return current_actor_id() or "local"


def _provider(settings: Settings) -> str:
    return sha256((settings.assistant_base_url or "").rstrip("/").encode()).hexdigest()


def _where(draft_id: UUID):
    return sa.and_(
        survey_drafts.c.id == str(draft_id),
        survey_drafts.c.owner == _owner(),
        survey_drafts.c.expires_at > utcnow(),
    )


def purge_expired(settings: Settings) -> None:
    with _engine(settings).begin() as conn:
        conn.execute(survey_drafts.delete().where(survey_drafts.c.expires_at <= utcnow()))


def _get(engine: Engine, draft_id: UUID):
    with engine.connect() as conn:
        row = conn.execute(sa.select(survey_drafts).where(_where(draft_id))).mappings().first()
    if row is None:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    return row, json.loads(row["document"])


def _public(row, document: dict, settings: Settings) -> dict:
    return {
        "id": row["id"],
        "turn": row["turn"],
        "expires_at": aware(row["expires_at"]),
        "status": document["status"],
        "name": document["name"],
        "version": document["version"],
        "messages": document["messages"],
        "questions": document.get("questions", []),
        "errors": document.get("errors", []),
        "warnings": document.get("warnings", []),
        "questionnaire": document.get("questionnaire"),
        "needs_consent": document["consent_provider"] != _provider(settings),
    }


def _run(model: ChatModel | None, document: dict, message: str = "") -> dict:
    if model is None:
        raise HTTPException(status_code=503, detail="Провайдер ИИ пока не подключён.")
    questions = document.get("questions", [])
    request = message or "Запрограммируй анкету Survey Studio по приложенному исходнику."
    try:
        if not scoped(
            model,
            source=document["source"] if not message else "",
            previous_questions=questions,
            request=request,
        ):
            raise HTTPException(status_code=422, detail=REFUSAL)
        return generate(
            model,
            {
                "source": document["source"],
                "source_mode": document["mode"],
                "request": request,
                "previous_questionnaire": document.get("questionnaire"),
                "earlier_questionnaire_turns": document["messages"],
                "previous_clarifications": questions,
            },
        )
    except ModelError as exc:
        raise HTTPException(
            status_code=502,
            detail="Модель не завершила кодирование анкеты. Повторите попытку.",
        ) from exc


def _apply(document: dict, outcome: dict, message: str = "") -> None:
    document["status"] = outcome["status"]
    document["errors"] = outcome.get("errors", [])
    document["questions"] = outcome.get("questions", [])
    if message:
        document["messages"].append({"role": "user", "text": message})
    if outcome["status"] == "clarification":
        document["messages"].append({"role": "assistant", "text": "\n".join(outcome["questions"])})
    if outcome["status"] == "ready":
        candidate = outcome["questionnaire"]
        document.update(
            questionnaire=candidate, warnings=outcome["warnings"], name=candidate["Name"]
        )
        document["version"] += 1
        document["messages"].append(
            {"role": "assistant", "text": f"Версия {document['version']} прошла проверку."}
        )


@router.get("")
def list_drafts(settings: SettingsDep) -> dict:
    purge_expired(settings)
    with _engine(settings).connect() as conn:
        rows = conn.execute(
            sa.select(survey_drafts)
            .where(survey_drafts.c.owner == _owner(), survey_drafts.c.expires_at > utcnow())
            .order_by(survey_drafts.c.expires_at.desc())
        ).mappings()
        drafts = []
        for row in rows:
            document = json.loads(row["document"])
            drafts.append(
                {
                    "id": row["id"],
                    "name": document["name"],
                    "status": document["status"],
                    "version": document["version"],
                }
            )
    return {
        "drafts": drafts,
        "configured": settings.assistant_enabled,
        "provider": urlsplit(settings.assistant_base_url or "").hostname,
    }


@router.post("", status_code=201)
def create_draft(
    model: ModelDep,
    settings: SettingsDep,
    mode: Annotated[Literal["description", "brief", "file"], Form()],
    consent: Annotated[bool, Form()],
    text: Annotated[str, Form(max_length=MAX_TEXT_CHARS)] = "",
    file: Annotated[UploadFile | None, File()] = None,
) -> dict:
    if not consent:
        raise HTTPException(status_code=403, detail="Подтвердите передачу анкеты провайдеру ИИ.")
    if model is None:
        raise HTTPException(status_code=503, detail="Провайдер ИИ пока не подключён.")
    if (mode == "file") != (file is not None) or (mode != "file" and not text.strip()):
        raise HTTPException(status_code=422, detail="Загрузите файл анкеты или заполните описание.")
    filename = (file.filename or "Анкета") if file else "Новая анкета"
    try:
        source = (
            read_source(filename, file.file.read(MAX_QUESTIONNAIRE_BYTES + 1))
            if file
            else text.strip()
        )
    except QuestionnaireError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    document = {
        "source": source,
        "mode": mode,
        "name": filename[:255],
        "version": 0,
        "messages": [],
        "consent_provider": _provider(settings),
        "consent_at": utcnow().isoformat(),
    }
    _apply(document, _run(model, document))
    row = {
        "id": str(uuid4()),
        "owner": _owner(),
        "expires_at": utcnow() + RETENTION,
        "turn": 1,
    }
    with _engine(settings).begin() as conn:
        conn.execute(
            survey_drafts.insert().values(**row, document=json.dumps(document, ensure_ascii=False))
        )
    return _public(row, document, settings)


@router.get("/{draft_id}")
def get_draft(draft_id: UUID, settings: SettingsDep) -> dict:
    row, document = _get(_engine(settings), draft_id)
    return _public(row, document, settings)


@router.post("/{draft_id}/messages")
def send_message(draft_id: UUID, body: EditMessage, model: ModelDep, settings: SettingsDep) -> dict:
    engine = _engine(settings)
    row, document = _get(engine, draft_id)
    if row["turn"] != body.turn:
        raise HTTPException(status_code=409, detail="Анкета изменилась. Откройте её заново.")
    message = body.message.strip()
    if not message:
        raise HTTPException(status_code=422, detail="Введите правку или ответ на уточнение.")
    if document["consent_provider"] != _provider(settings):
        if not body.consent:
            raise HTTPException(
                status_code=403, detail="Подтвердите передачу анкеты новому провайдеру ИИ."
            )
        document.update(consent_provider=_provider(settings), consent_at=utcnow().isoformat())
    _apply(document, _run(model, document, message), message)
    turn = body.turn + 1
    with engine.begin() as conn:
        saved = conn.execute(
            survey_drafts.update()
            .where(
                _where(draft_id),
                survey_drafts.c.turn == body.turn,
            )
            .values(turn=turn, document=json.dumps(document, ensure_ascii=False))
        )
    if saved.rowcount != 1:
        raise HTTPException(status_code=409, detail="Анкета изменилась или срок хранения истёк.")
    return _public({**row, "turn": turn}, document, settings)


@router.get("/{draft_id}/export/questionnaire.json")
def download(draft_id: UUID, settings: SettingsDep) -> Response:
    _, document = _get(_engine(settings), draft_id)
    candidate = document.get("questionnaire")
    if candidate is None:
        raise HTTPException(status_code=409, detail="Дождитесь успешной проверки анкеты.")
    filename = f'survey-studio-v{document["version"]}.json'
    return Response(
        json.dumps(candidate, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        media_type="application/json",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"'
        },
    )
