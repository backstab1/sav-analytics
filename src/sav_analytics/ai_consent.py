"""Server-side consent to transmit project material to a configured model."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from .assistant.models import ChatModel, ModelReply, ToolSpec
from .jobs.runtime import JobFailure
from .repository import ProjectNotFoundError, ProjectRepository
from .settings import Settings

# Bump when the classes of data offered for external processing change.
_SCOPE = "project-ai-v1:metadata,questionnaires,task-relevant-values,open-text,report-tables"


def profile(settings: Settings) -> str:
    fields = (
        _SCOPE, (settings.assistant_base_url or "").rstrip("/"),
        settings.assistant_model, settings.ai_fast_model or settings.assistant_model,
    )
    return hashlib.sha256(json.dumps(fields).encode()).hexdigest()


def consent_id(project: dict, expected: str) -> str | None:
    ai = project.get("ai") or {}
    if (
        ai.get("enabled", True)
        and ai.get("acknowledged") is True
        and ai.get("consent_profile") == expected
        and ai.get("consent_project") == project.get("id")
        and isinstance(ai.get("consent_id"), str)
    ):
        return ai["consent_id"]
    return None


@dataclass(frozen=True)
class ProjectModel:
    model: ChatModel
    repository: ProjectRepository
    project_id: UUID
    profile_id: str
    acknowledgement: str

    def complete(
        self, system: str, messages: list[dict[str, Any]], tools: list[ToolSpec]
    ) -> ModelReply:
        try:
            project = self.repository.get(self.project_id)
        except ProjectNotFoundError as exc:
            raise JobFailure("Проект удалён.", "AI_CONSENT_REQUIRED") from exc
        if consent_id(project, self.profile_id) != self.acknowledgement:
            raise JobFailure(
                "Подтверждение отправки данных в ИИ отозвано или изменилось.",
                "AI_CONSENT_REQUIRED",
            )
        return self.model.complete(system, messages, tools)
