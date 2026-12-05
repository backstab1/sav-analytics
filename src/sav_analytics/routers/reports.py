from __future__ import annotations

import re
import tempfile
import zipfile
from collections.abc import Callable
from pathlib import Path
from threading import BoundedSemaphore
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import FileResponse
from starlette.types import Receive, Scope, Send

from .. import report_versions
from ..api_dependencies import get_repository
from ..api_presentation import ProjectRoute
from ..configuration_revision import current_expected_revision
from ..core import report_books
from ..core.preflight import PreflightBlockedError, run_preflight
from ..jobs import dispatch
from ..report_cache import (
    PreparedReport,
    ReportArtifactNotFoundError,
    get_cached_report,
    get_report_artifact,
    list_report_runs,
)
from ..report_jobs import get_report_job, job_payload, start_report_job
from ..repository import ProjectNotFoundError, ProjectRepository

_BUNDLE_ITEMS = 30
_BUNDLE_BYTES = 128 * 1024 * 1024
_BUNDLE_SLOTS = BoundedSemaphore(2)

router = APIRouter(
    prefix="/api/projects/{project_id}/reports", tags=["reports"], route_class=ProjectRoute
)


def _report_request_snapshot(
    repository: ProjectRepository, project_id: UUID, book_id: str | None,
) -> dict:
    try:
        project = repository.get(project_id)
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Проект не найден.") from exc
    # Проверяем тот же снимок, который уйдёт в preflight или в задание.
    # Обычный 409 не даёт клиенту автоматически повторить сборку на новой ревизии.
    configuration = project["configuration"]
    expected = current_expected_revision()
    if (expected is not None and expected != configuration["revision"]) or (
        book_id is not None and book_id != configuration.get("active_report_id")
    ):
        raise HTTPException(
            status_code=409,
            detail="Книга или настройки изменились. Обновите проект и запустите выгрузку заново.",
        )
    return project


@router.get("/preflight")
def report_preflight(
    project_id: UUID,
    repository: Annotated[ProjectRepository, Depends(get_repository)],
    book_id: str | None = None,
) -> dict:
    project = _report_request_snapshot(repository, project_id, book_id)
    try:
        source = repository.source_path(project_id, project)
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Проект не найден.") from exc
    return run_preflight(source, project).to_dict()


@router.get("/history")
def report_history(
    project_id: UUID,
    repository: Annotated[ProjectRepository, Depends(get_repository)],
) -> dict:
    try:
        project = repository.get(project_id)
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Проект не найден.") from exc
    return {"runs": list_report_runs(repository, project_id, project)}


@router.post("/prepare")
def prepare_project_report(
    project_id: UUID,
    repository: Annotated[ProjectRepository, Depends(get_repository)],
    book_id: str | None = None,
) -> dict:
    project = _report_request_snapshot(repository, project_id, book_id)
    # Готовый артефакт этой ревизии уже прошёл проверку при сборке, а повторный
    # preflight стоил бы лишнего чтения SAV на каждом скачивании.
    if get_cached_report(repository, project_id, project) is None:
        report = run_preflight(repository.source_path(project_id, project), project)
        if not report.can_prepare:
            raise PreflightBlockedError(report)
    return start_report_job(repository, project_id, project)


@router.post("/prepare-all")
def prepare_all_report_books(
    project_id: UUID,
    repository: Annotated[ProjectRepository, Depends(get_repository)],
) -> dict:
    """Собрать все книги проекта одним действием, не меняя выбранную.

    Каждая книга — своё обычное задание на копии проекта, где она выбрана, и
    свой артефакт; задания идут друг за другом в той же очереди сборки. Книга,
    которую не пропускает проверка, не собирается и возвращается со своими
    ошибками — остальные от неё не зависят.
    """
    try:
        project = repository.get(project_id)
        source = repository.source_path(project_id, project)
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Проект не найден.") from exc
    result = []
    for book in report_books.books(project["configuration"]):
        book_project = report_books.project_for_book(project, book["id"])
        entry: dict = {"book_id": book["id"], "book": book["name"], "active": book["active"]}
        if get_cached_report(repository, project_id, book_project) is None:
            preflight = run_preflight(source, book_project)
            if not preflight.can_prepare:
                result.append({**entry, "status": "blocked", "preflight": preflight.to_dict()})
                continue
        result.append({**entry, **start_report_job(repository, project_id, book_project)})
    return {"books": result}


class _BundleResponse(FileResponse):
    def __init__(self, path: Path, filename: str, cleanup: Callable[[], None]) -> None:
        super().__init__(path, media_type="application/zip", filename=filename)
        self.cleanup = cleanup

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        # Keep the temporary file open to responses only, including aborted sends.
        scope = {**scope, "extensions": {**scope.get("extensions", {})}}
        scope["extensions"].pop("http.response.pathsend", None)
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.cleanup()


@router.get("/bundle.zip")
def download_report_bundle(
    project_id: UUID,
    repository: Annotated[ProjectRepository, Depends(get_repository)],
    artifact: Annotated[list[str], Query(min_length=1, max_length=_BUNDLE_ITEMS)],
) -> Response:
    """Готовые сборки одним архивом: Excel и statistics.txt каждой книги."""
    try:
        project = repository.get(project_id)
        prepared = [
            get_report_artifact(repository, project_id, item) for item in dict.fromkeys(artifact)
        ]
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Проект не найден.") from exc
    except ReportArtifactNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Артефакт отчёта не найден.") from exc
    entries: list[tuple[Path, str]] = []
    used: set[str] = set()
    for index, item in enumerate(prepared, start=1):
        base = _safe_name(item.book or f"Отчёт {index}")
        stem = base
        while stem in used:
            stem += f" ({index})"
        used.add(stem)
        entries.extend([
            (item.topline_path, f"{stem}_topline.xlsx"),
            (item.statistics_path, f"{stem}_statistics.txt"),
        ])
        if item.presentation_path is not None:
            entries.append((item.presentation_path, f"{stem}.pptx"))
    try:
        if sum(path.stat().st_size for path, _ in entries) > _BUNDLE_BYTES:
            raise HTTPException(
                status_code=413, detail="Архив слишком большой. Скачайте книги отдельно.",
            )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Артефакт отчёта не найден.") from exc

    if not _BUNDLE_SLOTS.acquire(blocking=False):
        raise HTTPException(status_code=429, detail="Формируются другие архивы. Повторите позже.")
    path_to_remove: Path | None = None

    def cleanup() -> None:
        try:
            if path_to_remove is not None:
                path_to_remove.unlink(missing_ok=True)
        finally:
            _BUNDLE_SLOTS.release()

    try:
        with tempfile.NamedTemporaryFile(prefix="sav-bundle-", suffix=".zip", delete=False) as tmp:
            path_to_remove = Path(tmp.name)
            with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED) as archive:
                for path, name in entries:
                    archive.write(path, name)
        filename = f"{_safe_name(str(project['name']))}_книги.zip"
        return _BundleResponse(path_to_remove, filename, cleanup)
    except BaseException:
        cleanup()
        raise


@router.get("/jobs/{job_id}")
def report_job_status(
    project_id: UUID,
    job_id: UUID,
    repository: Annotated[ProjectRepository, Depends(get_repository)],
) -> dict:
    job = get_report_job(repository, job_id, project_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Задача формирования отчёта не найдена.")
    return job


@router.post("/jobs/{job_id}/cancel")
def cancel_report_job(
    project_id: UUID,
    job_id: UUID,
    repository: Annotated[ProjectRepository, Depends(get_repository)],
) -> dict:
    """Отменить сборку: из очереди — сразу, идущую — на ближайшем шаге."""
    if get_report_job(repository, job_id, project_id) is None:
        raise HTTPException(status_code=404, detail="Задача формирования отчёта не найдена.")
    dispatch.queue_for(repository).cancel(str(job_id))
    return get_report_job(repository, job_id, project_id) or {}


@router.post("/jobs/{job_id}/retry")
def retry_report_job(
    project_id: UUID,
    job_id: UUID,
    repository: Annotated[ProjectRepository, Depends(get_repository)],
) -> dict:
    """Повторить провалившуюся или отменённую сборку с тем же снимком."""
    if get_report_job(repository, job_id, project_id) is None:
        raise HTTPException(status_code=404, detail="Задача формирования отчёта не найдена.")
    job = dispatch.queue_for(repository).retry(str(job_id))
    dispatch.submit(repository, job)
    return job_payload(repository, job)


@router.get("/topline.xlsx")
def download_current_topline(
    project_id: UUID,
    repository: Annotated[ProjectRepository, Depends(get_repository)],
) -> FileResponse:
    project, prepared = _current_prepared_report(repository, project_id)
    return _topline_response(project, prepared)


@router.get("/statistics.txt")
def download_current_statistics(
    project_id: UUID,
    repository: Annotated[ProjectRepository, Depends(get_repository)],
) -> FileResponse:
    project, prepared = _current_prepared_report(repository, project_id)
    return _statistics_response(project, prepared)


@router.get("/presentation.pptx")
def download_current_presentation(
    project_id: UUID,
    repository: Annotated[ProjectRepository, Depends(get_repository)],
) -> FileResponse:
    project, prepared = _current_prepared_report(repository, project_id)
    return _presentation_response(project, prepared)


@router.get("/artifacts/{artifact_id}/presentation.pptx")
def download_artifact_presentation(
    project_id: UUID,
    artifact_id: str,
    repository: Annotated[ProjectRepository, Depends(get_repository)],
) -> FileResponse:
    project, prepared = _prepared_artifact(repository, project_id, artifact_id)
    return _presentation_response(project, prepared)


@router.get("/artifacts/{artifact_id}/version")
def report_artifact_version(
    project_id: UUID,
    artifact_id: str,
    repository: Annotated[ProjectRepository, Depends(get_repository)],
) -> dict:
    """Из чего и чем собрана сборка: исходник, конфигурация, версии, суммы."""
    _prepared_artifact(repository, project_id, artifact_id)
    version = report_versions.get(repository.engine, str(project_id), artifact_id)
    if version is None:
        raise HTTPException(
            status_code=404, detail="Сборка сделана до учёта версий: записи о ней нет."
        )
    return version


@router.get("/artifacts/{artifact_id}/topline.xlsx")
def download_artifact_topline(
    project_id: UUID,
    artifact_id: str,
    repository: Annotated[ProjectRepository, Depends(get_repository)],
) -> FileResponse:
    project, prepared = _prepared_artifact(repository, project_id, artifact_id)
    return _topline_response(project, prepared)


@router.get("/artifacts/{artifact_id}/statistics.txt")
def download_artifact_statistics(
    project_id: UUID,
    artifact_id: str,
    repository: Annotated[ProjectRepository, Depends(get_repository)],
) -> FileResponse:
    project, prepared = _prepared_artifact(repository, project_id, artifact_id)
    return _statistics_response(project, prepared)


def _current_prepared_report(
    repository: ProjectRepository,
    project_id: UUID,
) -> tuple[dict, PreparedReport]:
    try:
        project = repository.get(project_id)
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Проект не найден.") from exc
    prepared = get_cached_report(repository, project_id, project)
    if prepared is None:
        raise HTTPException(
            status_code=409,
            detail="Для текущей версии настроек отчёт ещё не подготовлен.",
        )
    return project, prepared


def _prepared_artifact(
    repository: ProjectRepository,
    project_id: UUID,
    artifact_id: str,
) -> tuple[dict, PreparedReport]:
    try:
        project = repository.get(project_id)
        prepared = get_report_artifact(repository, project_id, artifact_id)
    except ProjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Проект не найден.") from exc
    except ReportArtifactNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Артефакт отчёта не найден.") from exc
    return project, prepared


_UNSAFE_FILENAME = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')


def _safe_name(name: str) -> str:
    return _UNSAFE_FILENAME.sub("_", name).strip(" .") or "Отчёт"


def _file_stem(project: dict, prepared: PreparedReport) -> str:
    """Имя файла книги: при нескольких книгах к проекту добавляется собранная.

    Название берётся из манифеста сборки, а не из выбранной сейчас книги:
    из истории и после «Собрать все книги» скачивают и не выбранные.
    """
    configuration = project["configuration"]
    if len(configuration.get("reports") or []) < 2:
        return str(project["name"])
    book = prepared.book or report_books.active_book_name(configuration)
    return f"{project['name']}_{book}" if book else str(project["name"])


def _topline_response(project: dict, prepared: PreparedReport) -> FileResponse:
    return FileResponse(
        prepared.topline_path,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename=f"{_file_stem(project, prepared)}_topline.xlsx",
    )


def _presentation_response(project: dict, prepared: PreparedReport) -> FileResponse:
    if prepared.presentation_path is None:
        raise HTTPException(
            status_code=404,
            detail="В этой сборке презентации нет: она включается в книге галочкой «PPTX».",
        )
    return FileResponse(
        prepared.presentation_path,
        media_type="application/vnd.openxmlformats-officedocument.presentationml.presentation",
        filename=f"{_file_stem(project, prepared)}.pptx",
    )


def _statistics_response(project: dict, prepared: PreparedReport) -> FileResponse:
    return FileResponse(
        prepared.statistics_path,
        media_type="text/plain; charset=utf-8",
        filename=f"{_file_stem(project, prepared)}_statistics.txt",
    )
