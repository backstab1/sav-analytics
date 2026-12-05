"""Фоновые задачи автоотчёта (PQ.18): план по брифу и сборка отчёта."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any
from uuid import UUID

from .ai_consent import ProjectModel, consent_id, profile
from .ai_jobs import JobFailure, Progress
from .api_dependencies import get_long_chat_model, get_settings
from .assistant.autoreport import request_plan, request_texts
from .assistant.models import ChatModel, ModelError
from .configuration_revision import ConfigurationConflictError
from .core import autoreport
from .core.reporting.live import prepare_live_tables
from .core.reporting.models import ReportError
from .core.weight_validation import WeightNotUsableError, ensure_project_weight_usable
from .jobs.runtime import JobContext, register
from .repository import InvalidUploadError, ProjectNotFoundError, ProjectRepository
from .source_files import dataset_sha256


def build_inputs(project: dict, state: dict, overwrite: list[str]) -> dict[str, Any]:
    encoded = json.dumps(autoreport.report_inputs(state), sort_keys=True).encode("utf-8")
    return {
        "inputs_sha256": hashlib.sha256(encoded).hexdigest(),
        "source_sha256": dataset_sha256(project),
        "overwrite": overwrite,
    }


@register("ai.autoreport_build")
def _build_job(context: JobContext) -> dict[str, Any]:
    project_id = UUID(context.project_id or "")
    model = get_long_chat_model(get_settings())
    if model is None:
        raise JobFailure("Провайдер ИИ не настроен.", "AI_NOT_CONFIGURED")
    expected = profile(get_settings())
    job_consent = context.payload.get("consent_id")
    current_consent = consent_id(_project(context.repository, project_id), expected)
    if not job_consent or job_consent != current_consent:
        raise JobFailure("Подтверждение отправки данных изменилось.", "AI_CONSENT_REQUIRED")
    model = ProjectModel(model, context.repository, project_id, expected, job_consent)
    return run_build(
        context.repository, project_id, model, context.payload["overwrite"], context.progress,
        job=context,
    )


def _check_inputs(current: dict, original: dict) -> None:
    if autoreport.report_inputs(current) != autoreport.report_inputs(original):
        raise JobFailure(
            "Бриф или план изменились. Запустите задачу с актуальными настройками.",
            "AUTOREPORT_CONFLICT",
        )


def _check_revision(project: dict, revision: int) -> None:
    if project["configuration"]["revision"] != revision:
        raise JobFailure(
            "Настройки проекта изменились после запуска. Соберите отчёт заново.",
            "AUTOREPORT_CONFLICT",
        )


def _project(repository: ProjectRepository, project_id: UUID) -> dict:
    try:
        return repository.get(project_id)
    except ProjectNotFoundError as exc:
        raise JobFailure("Проект удалён.") from exc


def run_plan(
    repository: ProjectRepository, project_id: UUID, model: ChatModel, progress: Progress
) -> dict[str, Any]:
    """Модель предлагает план и уточняющие вопросы; план пишется черновиком."""
    progress(0, 1, "Модель составляет план отчёта")
    project = _project(repository, project_id)
    directory = repository.root / str(project_id)
    state = autoreport.load(directory)
    try:
        proposal = request_plan(
            model,
            state["brief"],
            state["clarifications"],
            state["answers"],
            autoreport.plan_catalog(project),
            autoreport.weight_candidates(project),
            autoreport.wave_variable(project),
            wave_label=autoreport.wave_label(project),
            questionnaire=autoreport.plan_questionnaire(directory),
        )
    except ModelError as exc:
        raise JobFailure(f"Модель не ответила: {exc}", "AI_PROVIDER_ERROR") from exc
    plan, clarifications, warnings = autoreport.validate_plan(project, proposal)
    if not plan["sections"]:
        raise JobFailure("Модель не предложила ни одного раздела с вопросами массива.")
    progress(0, 1, "Сохраняем план отчёта")
    with repository.edit_autoreport(project_id) as (current_project, current):
        _check_inputs(current, state)
        _check_revision(current_project, project["configuration"]["revision"])
        current["plan"] = plan
        answered = [
            item for item in current["clarifications"] if current["answers"].get(item["id"])
        ]
        current["clarifications"] = answered + [
            {**item, "id": f"q{len(answered) + index + 1}"}
            for index, item in enumerate(clarifications)
        ]
    return {"sections": len(plan["sections"]), "warnings": warnings,
            "clarifications": len(clarifications)}


def run_build(
    repository: ProjectRepository,
    project_id: UUID,
    model: ChatModel,
    overwrite: list[str],
    progress: Progress,
    *,
    job: JobContext | None = None,
) -> dict[str, Any]:
    """Применить план к проекту, посчитать разделы ядром и написать текст."""
    directory = repository.root / str(project_id)
    state = autoreport.load(directory)
    if job is not None and (state.get("report") or {}).get("job_id") == job.job["id"]:
        return _build_result(state["report"])
    plan = state.get("plan")
    if not plan or not plan.get("sections"):
        raise JobFailure("Сначала составьте план отчёта.")
    total_steps = len(plan["sections"]) + 3
    progress(0, total_steps, "Настраиваем разрез и вес")
    project = _project(repository, project_id)
    if not (project.get("ai") or {}).get("enabled", True):
        raise JobFailure("ИИ для этого проекта выключен.", "AI_DISABLED")
    if job is not None and any(
        job.payload.get(key) != value
        for key, value in build_inputs(project, state, overwrite).items()
    ):
        raise JobFailure(
            "Бриф, план или массив изменились. Запустите сборку заново.", "AUTOREPORT_CONFLICT",
        )
    source = repository.source_path(project_id, project)
    if plan.get("weight"):
        try:
            ensure_project_weight_usable(source, plan["weight"], project)
        except WeightNotUsableError as exc:
            raise JobFailure(f"Вес {plan['weight']} не годится: {exc}") from exc
    try:
        project, banner_id = repository.apply_autoreport_setup(
            project_id, plan["banner"], plan.get("weight"), project=project,
        )
    except ConfigurationConflictError as exc:
        raise JobFailure(str(exc), "AUTOREPORT_CONFLICT") from exc
    except (ProjectNotFoundError, InvalidUploadError) as exc:
        raise JobFailure(f"План не применился к проекту: {exc}") from exc

    revision = project["configuration"]["revision"]
    source = repository.source_path(project_id, project)
    configuration_key = {
        "version": autoreport.CALCULATION_VERSION,
        "revision": revision,
        "source_sha256": dataset_sha256(project),
        "plan": plan,
    }
    checkpoint = state.get("calculation") or {}
    guard = job.check_publication if job is not None else None
    if checkpoint.get("key") == configuration_key:
        tables = checkpoint["tables"]
        method = checkpoint["method"]
    else:
        tables, method = _calculate(source, project, plan, banner_id, progress, total_steps)
        with repository.edit_autoreport(project_id, before_save=guard) as (
            current_project, current,
        ):
            _check_inputs(current, state)
            _check_revision(current_project, revision)
            current["calculation"] = {"key": configuration_key, "tables": tables, "method": method}

    progress(total_steps - 2, total_steps, "Модель пишет выводы")
    sections_for_model = [
        {
            "id": section["id"],
            "title": section["title"],
            "goal": section["goal"],
            "tables": autoreport.numbers_for_model(tables[section["id"]]),
        }
        for section in plan["sections"]
    ]
    try:
        texts = request_texts(
            model, state["brief"], state["clarifications"], state["answers"], sections_for_model
        )
    except ModelError as exc:
        raise JobFailure(f"Модель не ответила: {exc}", "AI_PROVIDER_ERROR") from exc

    progress(total_steps - 1, total_steps, "Собираем отчёт")
    with repository.edit_autoreport(project_id, before_save=guard) as (current_project, current):
        _check_inputs(current, state)
        _check_revision(current_project, revision)
        if current.get("report") != state.get("report"):
            raise JobFailure(
                "Отчёт изменился во время сборки. Запустите сборку повторно с учётом правок.",
                "AUTOREPORT_CONFLICT",
            )
        report = autoreport.assemble_report(
            current.get("report"), plan, tables, texts, method, revision, set(overwrite),
        )
        report["inputs"] = autoreport.report_inputs(state)
        report["source_sha256"] = configuration_key["source_sha256"]
        if job is not None:
            report["job_id"] = job.job["id"]
        current["report"] = report

    return _build_result(report)


def _build_result(report: dict[str, Any]) -> dict[str, Any]:
    warnings = sum(len(section["warnings"]) for section in report["sections"])
    return {"sections": len(report["sections"]), "unverified_numbers": warnings}


def _calculate(
    source: Path,
    project: dict,
    plan: dict,
    banner_id: str | None,
    progress: Progress,
    total_steps: int,
) -> tuple[dict[str, list[dict[str, Any]]], str]:
    tables: dict[str, list[dict[str, Any]]] = {}
    first_live = None
    try:
        batch = prepare_live_tables(
            source, project,
            question_sets=[section["questions"] for section in plan["sections"]],
            banner_id=banner_id, filter_id=project["configuration"].get("report_filter_id"),
        )
    except ReportError as exc:
        raise JobFailure(f"Не удалось подготовить данные отчёта: {exc}") from exc
    for index, section in enumerate(plan["sections"], start=1):
        progress(index, total_steps, f"Считаем раздел «{section['title']}»")
        try:
            live = batch.render(section["questions"])
        except ReportError as exc:
            raise JobFailure(f"Раздел «{section['title']}» не посчитался: {exc}") from exc
        first_live = first_live or live
        tables[section["id"]] = autoreport.table_numbers(live)

    return tables, autoreport.method_text(project, first_live, plan)
