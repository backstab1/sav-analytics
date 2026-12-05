from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ..api_dependencies import get_chat_model, get_repository, get_settings
from ..api_errors import error_response
from ..api_presentation import present
from ..assistant.changes import RevertConflict
from ..assistant.models import ChatModel, ModelError
from ..assistant.service import AssistantError, AssistantService
from ..jobs.runtime import JobFailure
from ..repository import ProjectNotFoundError, ProjectRepository
from ..settings import Settings
from .ai import ai_refusal, guarded_model

router = APIRouter(prefix="/api/projects/{project_id}/assistant", tags=["assistant"])

_NOT_FOUND = "Проект или план не найден."


class AssistantMessage(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    table_id: UUID | None = None


class RevertRequest(BaseModel):
    # Отменить план вместе со всеми правками после него, если по отдельности нельзя.
    cascade: bool = False


def _service(repository: ProjectRepository, project_id: UUID) -> AssistantService:
    try:
        repository.get(project_id)
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail=_NOT_FOUND) from exc
    return AssistantService(repository, project_id)


@router.get("")
def assistant_state(
    project_id: UUID,
    repository: Annotated[ProjectRepository, Depends(get_repository)],
    model: Annotated[ChatModel | None, Depends(get_chat_model)],
) -> dict:
    """Разговор и планы проекта. `enabled: false` — провайдер не настроен
    или ИИ выключен в проекте."""
    service = _service(repository, project_id)
    allowed = (repository.get(project_id).get("ai") or {}).get("enabled", True)
    return {"enabled": model is not None and allowed, **service.state()}


@router.post("/messages")
def send_message(
    project_id: UUID,
    message: AssistantMessage,
    request: Request,
    repository: Annotated[ProjectRepository, Depends(get_repository)],
    model: Annotated[ChatModel | None, Depends(get_chat_model)],
    settings: Annotated[Settings, Depends(get_settings)],
):
    service = _service(repository, project_id)
    project = repository.get(project_id)
    if model is None and (project.get("ai") or {}).get("enabled", True):
        return error_response(
            request, status_code=503, error_code="ASSISTANT_DISABLED",
            detail="Ассистент не подключён: задайте провайдера модели в настройках сервера.",
        )
    refusal = ai_refusal(request, project, model, settings)
    if refusal is not None:
        return refusal
    assert model is not None
    model = guarded_model(model, repository, project_id, project, settings)
    try:
        return service.send(
            message.text.strip(),
            str(message.table_id) if message.table_id else None,
            model,
            settings.assistant_max_tool_calls,
        )
    except JobFailure as exc:
        return error_response(request, status_code=409, error_code=exc.code, detail=str(exc))
    except ModelError as exc:
        return error_response(
            request,
            status_code=status.HTTP_502_BAD_GATEWAY,
            error_code="ASSISTANT_PROVIDER_ERROR",
            detail=f"Модель не ответила: {exc}",
        )


@router.delete("/messages")
def reset_conversation(
    project_id: UUID,
    repository: Annotated[ProjectRepository, Depends(get_repository)],
) -> dict:
    return _service(repository, project_id).reset()


@router.post("/plans/{plan_id}/apply")
def apply_plan(
    project_id: UUID,
    plan_id: UUID,
    repository: Annotated[ProjectRepository, Depends(get_repository)],
) -> dict:
    """Применить план одной ревизией. Вызывает только интерфейс, не модель."""
    service = _service(repository, project_id)
    try:
        project, plan = service.apply(str(plan_id))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=_NOT_FOUND) from exc
    except AssistantError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"project": present(project), "plan": plan}


@router.post("/plans/{plan_id}/decline")
def decline_plan(
    project_id: UUID,
    plan_id: UUID,
    repository: Annotated[ProjectRepository, Depends(get_repository)],
) -> dict:
    service = _service(repository, project_id)
    try:
        return {"plan": service.decline(str(plan_id))}
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=_NOT_FOUND) from exc
    except AssistantError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/plans/{plan_id}/revert", response_model=None)
def revert_plan(
    project_id: UUID,
    plan_id: UUID,
    request: Request,
    repository: Annotated[ProjectRepository, Depends(get_repository)],
    body: RevertRequest | None = None,
) -> dict | JSONResponse:
    """Откатить применённый план без участия модели (`docs/assistant.md`, раздел 3)."""
    service = _service(repository, project_id)
    try:
        project, plan = service.revert(str(plan_id), cascade=bool(body and body.cascade))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=_NOT_FOUND) from exc
    except AssistantError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RevertConflict as exc:
        return error_response(
            request,
            status_code=status.HTTP_409_CONFLICT,
            error_code="ASSISTANT_REVERT_CONFLICT",
            detail="Откатить только этот план нельзя: " + "; ".join(exc.reasons) + ". "
            "Можно откатить его вместе со всеми правками после него.",
        )
    return {"project": present(project), "plan": plan}
