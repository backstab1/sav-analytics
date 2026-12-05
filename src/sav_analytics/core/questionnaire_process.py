"""Run project questionnaire decoding with independent memory and time bounds."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from threading import BoundedSemaphore

from .questionnaire import (
    MAX_QUESTIONNAIRE_BYTES,
    QUESTIONNAIRE_EXTENSIONS,
    QuestionnaireError,
    extract_text,
)

_PARSER_SLOTS = BoundedSemaphore(2)


def extract_isolated(filename: str, data: bytes) -> str:
    if not _PARSER_SLOTS.acquire(blocking=False):
        raise QuestionnaireError("Сейчас обрабатываются другие анкеты. Повторите позже.")
    try:
        return _extract(filename, data)
    finally:
        _PARSER_SLOTS.release()


def _extract(filename: str, data: bytes) -> str:
    if len(data) > MAX_QUESTIONNAIRE_BYTES:
        raise QuestionnaireError("Файл анкеты больше 30 МБ.")
    suffix = Path(filename).suffix.lower()
    if suffix not in QUESTIONNAIRE_EXTENSIONS:
        raise QuestionnaireError("Анкета принимается в DOCX, PDF или TXT.")
    with tempfile.TemporaryDirectory(prefix="sav-questionnaire-") as directory:
        path = Path(directory)
        source = path / ("input" + suffix)
        target = path / "text.json"
        source.write_bytes(data)
        try:
            subprocess.run(
                [sys.executable, "-m", __name__, str(source), str(target)],
                timeout=45, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            result = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            raise QuestionnaireError("Не удалось прочитать анкету в пределах лимитов.") from exc
    if "error" in result:
        raise QuestionnaireError(result["error"])
    return str(result["text"])


def _entry(source: Path, target: Path) -> None:
    if sys.platform.startswith("linux"):
        import resource

        limit = 512 * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
    try:
        data = extract_text(source.name, source.read_bytes())
        if len(data) > 1_000_000:
            raise QuestionnaireError("В анкете слишком много текста.")
        result = {"text": data}
    except (QuestionnaireError, MemoryError) as exc:
        result = {"error": str(exc) or "Анкета превышает лимит памяти."}
    target.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(os.EX_USAGE)
    _entry(Path(sys.argv[1]), Path(sys.argv[2]))
