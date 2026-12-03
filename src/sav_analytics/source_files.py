from __future__ import annotations

import hashlib
import re
from functools import lru_cache
from pathlib import Path
from typing import Any


def source_directory(project_dir: Path, project: dict[str, Any]) -> Path:
    generation = project["source"].get("generation")
    if generation is None:
        return project_dir
    if re.fullmatch(r"[0-9a-f]{32}", generation) is None:
        raise ValueError("Некорректная версия рабочего массива.")
    return project_dir / "sources" / generation


def project_directory(source: Path, project: dict[str, Any]) -> Path:
    generation = (project.get("source") or {}).get("generation")
    if source.parent.name == generation and source.parent.parent.name == "sources":
        return source.parent.parent.parent
    return source.parent


def file_sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def dataset_sha256(project: dict[str, Any]) -> str | None:
    source = project.get("source") or {}
    return source.get("dataset_sha256") or source.get("sha256")


@lru_cache(maxsize=128)
def legacy_dataset_sha256(path: Path, size: int, modified_ns: int) -> str:
    """Hash a historical root SAV once per file state in this process."""
    return file_sha256(path)
