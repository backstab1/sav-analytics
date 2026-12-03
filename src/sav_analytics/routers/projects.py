from __future__ import annotations

import shutil
import tempfile
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

from ..api_dependencies import get_repository
from ..api_presentation import ProjectRoute
from ..api_schemas import ProjectRename
from ..core.sav_export import SavExportError, export_project_sav
from ..core.sav_reader import SavReadError
from ..core.survey_schema import MAX_SCHEMA_BYTES
from ..repository import InvalidUploadError, ProjectNotFoundError, ProjectRepository

router = APIRouter(
    prefix="/api/projects", tags=["projects"], route_class=ProjectRoute
)


@router.get("")
def list_projects(
    repository: Annotated[ProjectRepository, Depends(get_repository)],
) -> list[dict]:
    return repository.list()


@router.post("", status_code=status.HTTP_201_CREATED)
def create_project(
    repository: Annotated[ProjectRepository, Depends(get_repository)],
    file: Annotated[UploadFile, File()],
    name: Annotated[str, Form()] = "",
    questionnaire: Annotated[UploadFile | None, File()] = None,
) -> dict:
    schema = (
        (questionnaire.filename or "questionnaire.json", questionnaire.file)
        if questionnaire is not None and questionnaire.filename
        else None
    )
    try:
        return repository.create(name, file.filename or "upload.sav", file.file, schema)
    except (InvalidUploadError, SavReadError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


# Маршруты корзины стоят раньше «/{project_id}»: иначе слово «trash»
# проверялось бы как идентификатор проекта и получало отказ валидации.
@router.get("/trash")
def list_trash(
    repository: Annotated[ProjectRepository, Depends(get_repository)],
) -> list[dict]:
    return repository.list_trash()


@router.post("/trash/{project_id}/restore")
def restore_project(
    project_id: UUID,
    repository: Annotated[ProjectRepository, Depends(get_repository)],
) -> dict:
    try:
        return repository.restore(project_id)
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Проекта нет в корзине.") from exc
    except InvalidUploadError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.patch("/{project_id}")
def rename_project(
    project_id: UUID,
    update: ProjectRename,
    repository: Annotated[ProjectRepository, Depends(get_repository)],
) -> dict:
    try:
        return repository.rename(project_id, update.name)
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Проект не найден.") from exc
    except InvalidUploadError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/{project_id}/duplicate", status_code=status.HTTP_201_CREATED)
def duplicate_project(
    project_id: UUID,
    repository: Annotated[ProjectRepository, Depends(get_repository)],
) -> dict:
    try:
        return repository.duplicate(project_id)
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Проект не найден.") from exc


@router.delete("/{project_id}")
def trash_project(
    project_id: UUID,
    repository: Annotated[ProjectRepository, Depends(get_repository)],
) -> dict:
    try:
        repository.trash(project_id)
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Проект не найден.") from exc
    except InvalidUploadError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"trashed": str(project_id)}


@router.get("/{project_id}")
def get_project(
    project_id: UUID,
    repository: Annotated[ProjectRepository, Depends(get_repository)],
) -> dict:
    try:
        return repository.get(project_id)
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Проект не найден.") from exc


@router.post("/{project_id}/structure/refresh")
def refresh_structure(
    project_id: UUID,
    repository: Annotated[ProjectRepository, Depends(get_repository)],
) -> dict:
    try:
        return repository.refresh_structure(project_id)
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Проект не найден.") from exc
    except SavReadError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/{project_id}/history")
def project_history_summary(
    project_id: UUID,
    repository: Annotated[ProjectRepository, Depends(get_repository)],
) -> dict:
    """Сколько шагов можно отменить и вернуть и что именно они меняют."""
    try:
        return repository.history(project_id)
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Проект не найден.") from exc


@router.post("/{project_id}/undo")
def undo_project_change(
    project_id: UUID,
    repository: Annotated[ProjectRepository, Depends(get_repository)],
) -> dict:
    try:
        return repository.undo(project_id)
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Проект не найден.") from exc
    except InvalidUploadError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/{project_id}/redo")
def redo_project_change(
    project_id: UUID,
    repository: Annotated[ProjectRepository, Depends(get_repository)],
) -> dict:
    try:
        return repository.redo(project_id)
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Проект не найден.") from exc
    except InvalidUploadError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/{project_id}/source/diff")
def inspect_wave(
    project_id: UUID,
    repository: Annotated[ProjectRepository, Depends(get_repository)],
    file: Annotated[UploadFile, File()],
) -> dict:
    """Что изменится в структуре, если заменить данные проекта этим файлом."""
    try:
        diff, staging, _, _ = repository.inspect_new_wave(
            project_id, file.filename or "wave.sav", file.file
        )
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Проект не найден.") from exc
    except InvalidUploadError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except SavReadError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    # Файл нужен был только для разбора: замену аналитик подтверждает отдельно.
    shutil.rmtree(staging, ignore_errors=True)
    return diff.to_dict()


@router.post("/{project_id}/survey-schema")
async def apply_survey_schema(
    project_id: UUID,
    repository: Annotated[ProjectRepository, Depends(get_repository)],
    file: Annotated[UploadFile, File()],
) -> dict:
    """Наложить анкету JSON на проект: подписи и коды без ИИ, настройки на месте."""
    data = await file.read(MAX_SCHEMA_BYTES + 1)
    try:
        return repository.apply_survey_schema(
            project_id, file.filename or "questionnaire.json", data
        )
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Проект не найден.") from exc
    except (InvalidUploadError, SavReadError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.put("/{project_id}/source")
def replace_source(
    project_id: UUID,
    repository: Annotated[ProjectRepository, Depends(get_repository)],
    file: Annotated[UploadFile, File()],
) -> dict:
    """Заменить данные проекта новой волной, сохранив настройки."""
    try:
        project, diff = repository.replace_source(
            project_id, file.filename or "wave.sav", file.file
        )
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Проект не найден.") from exc
    except InvalidUploadError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except SavReadError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"project": project, "diff": diff.to_dict()}


@router.get("/{project_id}/source")
def download_source(
    project_id: UUID,
    repository: Annotated[ProjectRepository, Depends(get_repository)],
) -> FileResponse:
    try:
        project = repository.get(project_id)
        path = repository.source_path(project_id, project)
        original = repository.original_path(project_id, project)
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Проект не найден.") from exc
    if original is not None:
        # Исходник — то, что загрузили: CSV, а не SAV, собранный из него.
        media_type = {
            ".tsv": "text/tab-separated-values",
            ".sav": "application/x-spss-sav",
            ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        }.get(original.suffix, "text/csv")
        return FileResponse(original, media_type=media_type, filename=project["original_filename"])
    return FileResponse(
        path,
        media_type="application/x-spss-sav",
        filename=project["original_filename"],
    )


@router.get("/{project_id}/export.sav")
def export_sav(
    project_id: UUID,
    repository: Annotated[ProjectRepository, Depends(get_repository)],
    long_text: Literal["keep", "omit"] = "keep",
) -> FileResponse:
    """SAV с производными переменными: формулы, перекодировки, рассчитанные веса."""
    try:
        project = repository.get(project_id)
        source = repository.source_path(project_id, project)
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Проект не найден.") from exc
    handle = tempfile.NamedTemporaryFile(suffix=".sav", delete=False)
    handle.close()
    target = Path(handle.name)
    try:
        export_project_sav(source, project, target, omit_long_text=long_text == "omit")
    except SavExportError as exc:
        target.unlink(missing_ok=True)
        # Заголовок говорит экрану, что выгрузка без длинных текстов поможет.
        # Только флаг: имена переменных бывают кириллическими, а заголовок — нет.
        headers = {"X-Long-Text": "omit"} if exc.long_text else None
        raise HTTPException(status_code=422, detail=str(exc), headers=headers) from exc
    except Exception:
        target.unlink(missing_ok=True)
        raise
    stem = Path(project.get("original_filename") or "project").stem
    return FileResponse(
        target,
        media_type="application/x-spss-sav",
        filename=f"{stem}_производные.sav",
        background=BackgroundTask(target.unlink, missing_ok=True),
    )

