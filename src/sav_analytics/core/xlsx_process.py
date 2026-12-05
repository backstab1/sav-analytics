"""Isolate workbook conversion even for synchronous API callers."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from dataclasses import asdict
from pathlib import Path
from threading import BoundedSemaphore
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .survey_schema import SurveySchema

_SLOTS = BoundedSemaphore(1)


def convert_import(source: Path, target: Path, schema: SurveySchema | None = None) -> int:
    from .tabular_import import TabularImportError, convert_to_sav

    if source.suffix.lower() != ".xlsx":
        return convert_to_sav(source, target, schema)
    if not _SLOTS.acquire(blocking=False):
        raise TabularImportError("Другой XLSX уже обрабатывается. Повторите позже.")
    try:
        with tempfile.TemporaryDirectory(prefix="sav-xlsx-") as directory:
            task, reply = Path(directory) / "task.json", Path(directory) / "result.json"
            task.write_text(
                json.dumps({
                    "source": str(source.resolve()), "target": str(target.resolve()),
                    "schema": asdict(schema) if schema is not None else None,
                }),
                encoding="utf-8",
            )
            subprocess.run(
                [sys.executable, "-m", __name__, str(task), str(reply)],
                timeout=120, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                env={**os.environ, "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1"},
            )
            result = json.loads(reply.read_text(encoding="utf-8"))
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise TabularImportError("Не удалось разобрать XLSX в пределах лимитов.") from exc
    finally:
        _SLOTS.release()
    if "error" in result:
        raise TabularImportError(result["error"])
    return int(result["matched"])


def _entry(task: Path, reply: Path) -> None:
    if sys.platform.startswith("linux"):
        import resource

        limit = 1024 * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
    from .survey_schema import SurveySchema, VariableSpec
    from .tabular_import import TabularImportError, convert_to_sav

    request = json.loads(task.read_text(encoding="utf-8"))
    raw = request["schema"]
    schema = None
    if raw is not None:
        variables = {}
        for name, spec in raw["variables"].items():
            spec["value_labels"] = {float(k): v for k, v in spec["value_labels"].items()}
            variables[name] = VariableSpec(**spec)
        schema = SurveySchema(raw["title"], variables, raw["question_texts"])
    try:
        matched = convert_to_sav(Path(request["source"]), Path(request["target"]), schema)
        result = {"matched": matched}
    except (TabularImportError, MemoryError) as exc:
        result = {"error": str(exc) or "Таблица превышает лимит памяти."}
    reply.write_text(json.dumps(result), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(os.EX_USAGE)
    _entry(Path(sys.argv[1]), Path(sys.argv[2]))
