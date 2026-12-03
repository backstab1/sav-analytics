from __future__ import annotations

import hashlib
import json
import re
import threading
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from uuid import UUID

from . import report_versions
from .actor import current_actor_id
from .atomic_file import read_text, replace_file
from .core.report import build_topline_artifacts
from .core.report_books import active_book_name
from .repository import ProjectRepository
from .source_files import dataset_sha256

REPORT_CACHE_VERSION = 11

#: Части конфигурации, от которых книга не зависит. Ревизия и время правки
#: меняются при любой правке проекта, а остальное — настройки других книг,
#: раскладки «Таблиц», карточки и модели «Анализа» — в книгу не попадает.
#: С ними в ключе правка одной книги пересобирала бы все остальные.
_OUTSIDE_THE_BOOK = (
    "revision",
    "updated_at",
    "reports",
    "active_report_id",
    "table_reports",
    "analysis_cards",
    "analysis_models",
)

# Идентификатор артефакта становится именем каталога внутри
# projects/<uuid>/reports/artifacts/, поэтому его длина попадает в путь. Полные
# 64 знака sha256 доводили путь до предела Windows в 260 символов при вложенном
# SAV_ANALYTICS_DATA_DIR, и создание каталога падало с WinError 3. Ключи
# различаются в пределах одного проекта, где их десятки, а не миллиарды: 64 бит
# хватает с колоссальным запасом.
_ARTIFACT_ID_LENGTH = 16
PRESENTATION = "presentation.pptx"
_ARTIFACT_ID = re.compile(rf"^[0-9a-f]{{{_ARTIFACT_ID_LENGTH}}}$")
_locks_guard = threading.Lock()
_locks: dict[str, threading.Lock] = {}


class ReportArtifactNotFoundError(LookupError):
    pass


@dataclass(frozen=True)
class PreparedReport:
    topline_path: Path
    statistics_path: Path
    cached: bool
    cache_key: str
    artifact_id: str
    configuration_revision: int
    # Название книги, которая собрана; у сборок до книг его нет.
    book: str | None = None
    # Презентация есть, только если она была включена в книге.
    presentation_path: Path | None = None


def prepare_report(
    repository: ProjectRepository,
    project_id: UUID,
    project: dict[str, Any],
    progress_callback: Callable[[int, int, str], None] | None = None,
    *,
    publication: Callable[[], AbstractContextManager[None]] = nullcontext,
) -> PreparedReport:
    cache_key = report_cache_key(project)
    lock_key = f"{repository.root.resolve()}::{project_id}::{cache_key}"
    with _locks_guard:
        lock = _locks.setdefault(lock_key, threading.Lock())

    with lock:
        cached = _cached_report(repository, project_id, cache_key)
        if cached is not None:
            return cached

        artifact_dir = _artifact_dir(repository, project_id, cache_key)
        artifact_dir.mkdir(parents=True, exist_ok=True)
        topline_path = artifact_dir / "topline.xlsx"
        statistics_path = artifact_dir / "statistics.txt"
        manifest_path = artifact_dir / "manifest.json"
        presentation_path = artifact_dir / PRESENTATION
        revision = _configuration_revision(project)

        with TemporaryDirectory(prefix=".build-", dir=artifact_dir) as directory:
            staging = Path(directory)
            topline_temporary = staging / "topline.xlsx"
            statistics_temporary = staging / "statistics.txt"
            presentation_temporary = staging / PRESENTATION
            manifest_temporary = staging / "manifest.json"
            with statistics_temporary.open("w", encoding="utf-8", newline="\n") as stream:
                artifacts = build_topline_artifacts(
                    repository.source_path(project_id, project),
                    project,
                    statistics_stream=stream,
                    progress_callback=progress_callback,
                )
            topline_temporary.write_bytes(artifacts.xlsx)
            files = {
                "topline.xlsx": _file_metadata(topline_temporary),
                "statistics.txt": _file_metadata(statistics_temporary),
            }
            if artifacts.pptx is not None:
                presentation_temporary.write_bytes(artifacts.pptx)
                files[PRESENTATION] = _file_metadata(presentation_temporary)
            manifest = {
                "artifact_id": cache_key,
                "cache_key": cache_key,
                "cache_version": REPORT_CACHE_VERSION,
                "configuration_revision": revision,
                "source_sha256": dataset_sha256(project),
                "original_sha256": (project.get("source") or {}).get("sha256"),
                "dataset_generation": (project.get("source") or {}).get("generation"),
                # Время и сводка нужны истории запусков: без них список сборок
                # — это только хэши, по которым не понять, что в какой книге.
                "created_at": _now(),
                "summary": _run_summary(project),
                "files": files,
                "version_record": {
                    "configuration": project["configuration"],
                    "created_by": current_actor_id(),
                    "environment": report_versions.environment(),
                },
            }
            manifest_temporary.write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            with publication():
                replace_file(topline_temporary, topline_path)
                replace_file(statistics_temporary, statistics_path)
                if artifacts.pptx is not None:
                    replace_file(presentation_temporary, presentation_path)
                # The manifest commits the files and carries metadata for recovery.
                replace_file(manifest_temporary, manifest_path)

        _ensure_report_version(repository, project_id, manifest)
        return PreparedReport(
            topline_path=topline_path,
            statistics_path=statistics_path,
            cached=False,
            cache_key=cache_key,
            artifact_id=cache_key,
            configuration_revision=revision,
            book=manifest["summary"]["book"],
            presentation_path=presentation_path if artifacts.pptx is not None else None,
        )


def get_cached_report(
    repository: ProjectRepository,
    project_id: UUID,
    project: dict[str, Any],
) -> PreparedReport | None:
    return _cached_report(repository, project_id, report_cache_key(project))


def get_report_artifact(
    repository: ProjectRepository,
    project_id: UUID,
    artifact_id: str,
) -> PreparedReport:
    if not _ARTIFACT_ID.fullmatch(artifact_id):
        raise ReportArtifactNotFoundError(artifact_id)
    prepared = _cached_report(repository, project_id, artifact_id)
    if prepared is None:
        raise ReportArtifactNotFoundError(artifact_id)
    return prepared


def list_report_runs(
    repository: ProjectRepository,
    project_id: UUID,
    project: dict[str, Any],
) -> list[dict[str, Any]]:
    """История запусков: все целые сборки проекта, новые сверху (роадмап, P1.6).

    Хранилища у истории нет — это индекс по уже неизменным артефактам.
    Каждый проходит ту же сверку файлов с манифестом, что и скачивание:
    повреждённая сборка в историю не попадает и скачать её оттуда нельзя.
    """
    root = repository.report_cache_dir(project_id) / "artifacts"
    current = report_cache_key(project)
    authors = report_versions.authors(repository.engine, str(project_id))
    runs = []
    # Выгрузки «Таблиц» бывают и до первой сборки отчёта.
    for directory in root.iterdir() if root.is_dir() else []:
        if not directory.is_dir() or not _ARTIFACT_ID.fullmatch(directory.name):
            continue
        prepared = _cached_report(repository, project_id, directory.name)
        if prepared is None:
            continue
        manifest_path = directory / "manifest.json"
        manifest = json.loads(read_text(manifest_path))
        # Сборки до появления истории времени не записывали; время файла
        # манифеста — момент, когда сборка была закончена.
        created_at = manifest.get("created_at") or datetime.fromtimestamp(
            manifest_path.stat().st_mtime, UTC
        ).isoformat(timespec="seconds")
        base = f"/api/projects/{project_id}/reports/artifacts/{directory.name}"
        runs.append(
            {
                "artifact_id": directory.name,
                "created_at": created_at,
                "configuration_revision": prepared.configuration_revision,
                "source_sha256": manifest.get("source_sha256"),
                "summary": manifest.get("summary"),
                "sizes": {
                    name: meta.get("size")
                    for name, meta in (manifest.get("files") or {}).items()
                    if isinstance(meta, dict)
                },
                "kind": "report",
                "current": directory.name == current,
                "author": authors.get(directory.name),
                "downloads": report_downloads(base, prepared),
            }
        )
    runs.extend(list_table_exports(repository, project_id))
    return sorted(runs, key=lambda run: run["created_at"] or "", reverse=True)


def report_downloads(base: str, prepared: PreparedReport | None) -> dict[str, str]:
    """Ссылки на файлы сборки: книга, аудит и, если собрана, презентация."""
    downloads = {
        "topline": f"{base}/topline.xlsx",
        "statistics": f"{base}/statistics.txt",
    }
    if prepared is not None and prepared.presentation_path is not None:
        downloads["presentation"] = f"{base}/{PRESENTATION}"
    return downloads


def report_cache_key(project: dict[str, Any]) -> str:
    """Ключ сборки выбранной книги: всё, от чего зависит её содержимое.

    Ревизии в ключе нет, поэтому книга, собранная на ревизии 100, берётся из
    кэша и на ревизии 105, если между ними менялось только то, что в неё не
    входит. Её `statistics.txt` и лист «Параметры» называют ревизию сборки —
    ту, на которой содержимое было получено. Название книги в ключе: оно
    в имени файла и на титуле презентации.
    """
    configuration = project["configuration"]
    payload = {
        "version": REPORT_CACHE_VERSION,
        "source_sha256": dataset_sha256(project),
        "book": active_book_name(configuration),
        "configuration": {
            key: value for key, value in configuration.items() if key not in _OUTSIDE_THE_BOOK
        },
    }
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:_ARTIFACT_ID_LENGTH]


def _cached_report(
    repository: ProjectRepository,
    project_id: UUID,
    cache_key: str,
) -> PreparedReport | None:
    artifact_dir = _artifact_dir(repository, project_id, cache_key)
    topline_path = artifact_dir / "topline.xlsx"
    statistics_path = artifact_dir / "statistics.txt"
    manifest_path = artifact_dir / "manifest.json"
    if not topline_path.is_file() or not statistics_path.is_file() or not manifest_path.is_file():
        return None
    try:
        manifest = json.loads(read_text(manifest_path))
        revision = int(manifest["configuration_revision"])
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
        return None
    if manifest.get("cache_key") != cache_key or manifest.get("artifact_id") != cache_key:
        return None
    if not _files_match_manifest(artifact_dir, manifest):
        return None
    _ensure_report_version(repository, project_id, manifest)
    return PreparedReport(
        topline_path=topline_path,
        statistics_path=statistics_path,
        cached=True,
        cache_key=cache_key,
        artifact_id=cache_key,
        configuration_revision=revision,
        book=(manifest.get("summary") or {}).get("book"),
        # Файл сверен с манифестом выше вместе с остальными.
        presentation_path=artifact_dir / PRESENTATION
        if PRESENTATION in (manifest.get("files") or {})
        else None,
    )


def _ensure_report_version(
    repository: ProjectRepository, project_id: UUID, manifest: dict[str, Any],
) -> None:
    record = manifest.get("version_record")
    if record is None:
        return
    identifier = str(project_id)
    artifact_id = manifest["artifact_id"]
    if report_versions.get(repository.engine, identifier, artifact_id) is not None:
        return
    report_versions.record(
        repository.engine,
        project_id=identifier,
        artifact_id=artifact_id,
        kind="report",
        project={
            "configuration": record["configuration"],
            "source": {"dataset_sha256": manifest["source_sha256"]},
        },
        files=manifest["files"],
        provenance={**record, "created_at": manifest["created_at"]},
    )


def _files_match_manifest(artifact_dir: Path, manifest: dict[str, Any]) -> bool:
    """Сверить файлы артефакта с тем, что записал собравший его job.

    Манифест всегда хранил размер и sha256 обоих файлов, но никто их не читал:
    достаточно было существования файлов, и обрезанный или подменённый XLSX
    выдавался как готовый отчёт — в том числе на скачивание. Размера мало,
    подмена той же длины ловится только суммой.
    """
    recorded = manifest.get("files")
    if not isinstance(recorded, dict) or not recorded:
        return False
    for name, expected in recorded.items():
        if not isinstance(expected, dict):
            return False
        path = artifact_dir / name
        try:
            content = path.read_bytes()
        except OSError:
            return False
        if len(content) != expected.get("size"):
            return False
        if hashlib.sha256(content).hexdigest() != expected.get("sha256"):
            return False
    return True


def _artifact_dir(
    repository: ProjectRepository,
    project_id: UUID,
    artifact_id: str,
) -> Path:
    return repository.report_cache_dir(project_id) / "artifacts" / artifact_id


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _run_summary(project: dict[str, Any]) -> dict[str, Any]:
    """Что за книга, в словах: сколько вопросов, какой разрез, фильтр и вес."""
    configuration = project.get("configuration", {})
    settings = configuration.get("report_settings") or {}
    banner = next(
        (
            item
            for item in configuration.get("banners", [])
            if str(item.get("id")) == str(configuration.get("report_banner_id"))
        ),
        None,
    )
    report_filter = next(
        (
            item
            for item in configuration.get("filters", [])
            if str(item.get("id")) == str(configuration.get("report_filter_id"))
        ),
        None,
    )
    calculated = next(
        (
            item
            for item in configuration.get("calculated_weights", [])
            if str(item.get("id")) == str(settings.get("calculated_weight_id"))
        ),
        None,
    )
    return {
        "book": active_book_name(configuration),
        "questions": sum(
            1 for item in configuration.get("questions", []) if item.get("included_in_report")
        ),
        "banner": banner.get("name") if banner else None,
        "filter": report_filter.get("name") if report_filter else None,
        "weight": settings.get("weight_variable")
        or (calculated.get("name") if calculated else None),
    }


def _configuration_revision(project: dict[str, Any]) -> int:
    return int(project.get("configuration", {}).get("revision", 1))


def _file_metadata(path: Path) -> dict[str, Any]:
    content = path.read_bytes()
    return {"size": len(content), "sha256": hashlib.sha256(content).hexdigest()}


TABLE_EXPORTS = "tables"


def store_table_export(
    repository: ProjectRepository,
    project_id: UUID,
    project: dict[str, Any],
    content: bytes,
    summary: dict[str, Any],
) -> str:
    """Сохранить разовую выгрузку «Таблиц» рядом со сборками отчёта.

    Такая книга — не сборка отчёта: у неё свой разрез и подмножество вопросов,
    и `statistics.txt` у неё нет. Но она уходит клиенту, поэтому остаётся в
    проекте неизменной и попадает в историю: видно, что именно выгружали.
    """
    root = repository.report_cache_dir(project_id) / TABLE_EXPORTS
    root.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(content).hexdigest()
    artifact_dir = root / digest[:_ARTIFACT_ID_LENGTH]
    artifact_dir.mkdir(exist_ok=True)
    (artifact_dir / "table.xlsx").write_bytes(content)
    manifest = {
        "kind": "table",
        "created_at": _now(),
        "configuration_revision": int(project["configuration"]["revision"]),
        "source_sha256": dataset_sha256(project),
        "summary": summary,
        "files": {"table.xlsx": {"size": len(content), "sha256": digest}},
    }
    (artifact_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    report_versions.record(
        repository.engine,
        project_id=str(project_id),
        artifact_id=artifact_dir.name,
        kind="table",
        project=project,
        files=manifest["files"],
    )
    return artifact_dir.name


def table_export_path(
    repository: ProjectRepository, project_id: UUID, artifact_id: str
) -> Path | None:
    """Файл выгрузки, если он на месте и не изменился после записи."""
    if not _ARTIFACT_ID.fullmatch(artifact_id):
        return None
    artifact_dir = repository.report_cache_dir(project_id) / TABLE_EXPORTS / artifact_id
    path = artifact_dir / "table.xlsx"
    manifest_path = artifact_dir / "manifest.json"
    if not path.is_file() or not manifest_path.is_file():
        return None
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        expected = manifest["files"]["table.xlsx"]
    except (OSError, ValueError, KeyError):
        return None
    content = path.read_bytes()
    if len(content) != expected.get("size"):
        return None
    if hashlib.sha256(content).hexdigest() != expected.get("sha256"):
        return None
    return path


def list_table_exports(repository: ProjectRepository, project_id: UUID) -> list[dict[str, Any]]:
    root = repository.report_cache_dir(project_id) / TABLE_EXPORTS
    if not root.is_dir():
        return []
    runs = []
    for directory in sorted(root.iterdir()):
        if not directory.is_dir():
            continue
        if table_export_path(repository, project_id, directory.name) is None:
            continue
        manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
        runs.append(
            {
                "artifact_id": directory.name,
                "kind": "table",
                "created_at": manifest.get("created_at"),
                "configuration_revision": manifest.get("configuration_revision"),
                "source_sha256": manifest.get("source_sha256"),
                "summary": manifest.get("summary"),
                "sizes": {"table.xlsx": manifest["files"]["table.xlsx"]["size"]},
                "current": False,
                "downloads": {
                    "table": f"/api/projects/{project_id}/tables/exports/{directory.name}"
                },
            }
        )
    return runs
