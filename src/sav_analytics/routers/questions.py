from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException

from ..api_dependencies import get_repository
from ..api_presentation import ProjectRoute
from ..api_schemas import (
    NestedQuestionsRequest,
    NotApplicableAssessmentRequest,
    NotApplicableUpdate,
    QuestionBaseUpdate,
    QuestionBulkUpdate,
    QuestionGroupRequest,
    QuestionOrder,
    QuestionSettingsCopy,
    QuestionUpdate,
    UnnestQuestionsRequest,
)
from ..core.block_analysis import assess_block, selection_issues
from ..core.configuration_integrity import ConfigurationIntegrityError
from ..core.formulas import read_project_frame
from ..core.not_applicable import suggest_not_applicable_codes
from ..core.topline import ToplineError, calculate_preview
from ..repository import InvalidUploadError, ProjectNotFoundError, ProjectRepository

router = APIRouter(
    prefix="/api/projects/{project_id}/questions", tags=["questions"], route_class=ProjectRoute
)


@router.get("/not-applicable-suggestions")
def not_applicable_suggestions(
    project_id: UUID,
    repository: Annotated[ProjectRepository, Depends(get_repository)],
) -> dict:
    try:
        project = repository.get(project_id)
        source = repository.source_path(project_id, project)
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Проект не найден.") from exc
    groups = suggest_not_applicable_codes(source, project)
    return {"groups": [group.to_dict() for group in groups]}


@router.post("/not-applicable")
def mark_not_applicable(
    project_id: UUID,
    update: NotApplicableUpdate,
    repository: Annotated[ProjectRepository, Depends(get_repository)],
) -> dict:
    marks = [mark.model_dump(mode="json") for mark in update.marks]
    try:
        return repository.mark_not_applicable(
            project_id, marks, confirm_substantive=update.confirm_substantive
        )
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Проект или вопрос не найден.") from exc
    except InvalidUploadError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.patch("")
def update_questions(
    project_id: UUID,
    update: QuestionBulkUpdate,
    repository: Annotated[ProjectRepository, Depends(get_repository)],
) -> dict:
    changes: dict = {}
    for field in ("included_in_report", "question_type", "role"):
        value = getattr(update, field)
        if value is not None:
            changes[field] = value
    if "base_filter_id" in update.model_fields_set:
        changes["base_filter_id"] = (
            str(update.base_filter_id) if update.base_filter_id else None
        )
    if not changes and not update.confirm_review:
        raise HTTPException(status_code=422, detail="Не выбрано, что менять у вопросов.")
    try:
        return repository.update_questions(
            project_id, update.codes, changes, confirm_recognition=update.confirm_review
        )
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Проект или вопрос не найден.") from exc
    except InvalidUploadError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/nest/check")
def check_nested_questions(
    project_id: UUID, request: NestedQuestionsRequest,
    repository: Annotated[ProjectRepository, Depends(get_repository)],
) -> dict:
    try:
        project = repository.get(project_id)
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Проект не найден.") from exc
    selected = [q for q in project["configuration"]["questions"] if q["code"] in request.brands]
    if len(selected) != len(request.brands):
        raise HTTPException(status_code=422, detail="Один из вопросов не найден.")
    sources = list(dict.fromkeys(name for q in selected for name in q["source_variables"]))
    frame = read_project_frame(
        repository.source_path(project_id, project), project, sources, all_waves=True,
    )
    assessment = assess_block(
        selected, {v["name"]: v for v in project["inspection"]["variables"]}, frame
    )
    assessment["issues"].extend(
        selection_issues(project["configuration"]["questions"], set(request.brands))
    )
    assessment["compatible"] = not assessment["issues"]
    return assessment


@router.post("/nest")
def nest_questions(
    project_id: UUID, request: NestedQuestionsRequest,
    repository: Annotated[ProjectRepository, Depends(get_repository)],
) -> dict:
    try:
        return repository.nest_questions(project_id, request.label, request.brands)
    except InvalidUploadError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Проект не найден.") from exc


@router.post("/unnest")
def unnest_questions(
    project_id: UUID, request: UnnestQuestionsRequest,
    repository: Annotated[ProjectRepository, Depends(get_repository)],
) -> dict:
    try:
        return repository.unnest_questions(project_id, str(request.group_id))
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Проект не найден.") from exc


@router.post("/group")
def group_questions(
    project_id: UUID,
    request: QuestionGroupRequest,
    repository: Annotated[ProjectRepository, Depends(get_repository)],
) -> dict:
    try:
        return repository.group_questions(
            project_id,
            request.codes,
            request.question_type,
            code=request.code,
            label=request.label,
            ranking_encoding=request.ranking_encoding,
        )
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Проект не найден.") from exc
    except (InvalidUploadError, ConfigurationIntegrityError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/{code}/ungroup")
def ungroup_question(
    project_id: UUID,
    code: str,
    repository: Annotated[ProjectRepository, Depends(get_repository)],
) -> dict:
    try:
        return repository.ungroup_question(project_id, code)
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Проект или вопрос не найден.") from exc
    except (InvalidUploadError, ConfigurationIntegrityError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/copy-settings")
def copy_question_settings(
    project_id: UUID,
    request: QuestionSettingsCopy,
    repository: Annotated[ProjectRepository, Depends(get_repository)],
) -> dict:
    try:
        return repository.copy_question_settings(
            project_id, request.source, request.codes, list(request.fields)
        )
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Проект или вопрос не найден.") from exc
    except InvalidUploadError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.patch("/{code}")
def update_question(
    project_id: UUID,
    code: str,
    update: QuestionUpdate,
    repository: Annotated[ProjectRepository, Depends(get_repository)],
) -> dict:
    changes = update.model_dump(exclude_none=True, mode="json")
    try:
        return repository.update_question(project_id, code, changes)
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Проект или вопрос не найден.") from exc
    except (ToplineError, InvalidUploadError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/{code}/not-applicable/assessment")
def assess_not_applicable(
    project_id: UUID,
    code: str,
    request: NotApplicableAssessmentRequest,
    repository: Annotated[ProjectRepository, Depends(get_repository)],
) -> dict:
    try:
        return repository.assess_not_applicable(project_id, code, request.values)
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Проект или вопрос не найден.") from exc


@router.put("/order")
def reorder_questions(
    project_id: UUID,
    order: QuestionOrder,
    repository: Annotated[ProjectRepository, Depends(get_repository)],
) -> dict:
    try:
        return repository.reorder_questions(project_id, order.codes)
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Проект не найден.") from exc
    except InvalidUploadError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/{code}/preview")
def preview_question(
    project_id: UUID,
    code: str,
    repository: Annotated[ProjectRepository, Depends(get_repository)],
) -> dict:
    try:
        project, question = repository.question(project_id, code)
        return calculate_preview(
            repository.source_path(project_id, project),
            question,
            project["inspection"]["variables"],
            project,
        )
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Проект или вопрос не найден.") from exc
    except ToplineError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.put("/{code}/base")
def assign_question_base(
    project_id: UUID,
    code: str,
    update: QuestionBaseUpdate,
    repository: Annotated[ProjectRepository, Depends(get_repository)],
) -> dict:
    try:
        return repository.assign_question_base(project_id, code, update.filter_id)
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Вопрос или фильтр не найдены.") from exc
