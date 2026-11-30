"""Read a questionnaire source without keeping the original upload."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import zipfile
from io import BytesIO
from pathlib import Path

from .questionnaire import (
    MAX_QUESTIONNAIRE_BYTES,
    MAX_TEXT_CHARS,
    QuestionnaireError,
    extract_text,
)

_OLE = bytes.fromhex("D0CF11E0A1B11AE1")


def _legacy_text(data: bytes) -> str:
    if not data.startswith(_OLE):
        raise QuestionnaireError("Файл с расширением DOC не является двоичным документом Word.")
    antiword = shutil.which("antiword")
    word_shell = shutil.which("powershell.exe") if os.name == "nt" else None
    with tempfile.TemporaryDirectory(prefix="sav-survey-") as directory:
        source = Path(directory) / "questionnaire.doc"
        source.write_bytes(data)
        target = source.with_suffix(".docx")
        if antiword:
            command = [antiword, "-m", "UTF-8.txt", str(source)]
        elif word_shell:
            converter = Path(__file__).with_name("word_to_docx.ps1")
            command = [
                word_shell,
                "-NoProfile",
                "-NonInteractive",
                "-File",
                str(converter),
                str(source),
                str(target),
            ]
        else:
            raise QuestionnaireError("На сервере не настроен конвертер DOC.")
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                timeout=45,
                check=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise QuestionnaireError(
                "Не удалось прочитать DOC. Проверьте файл и конвертер на сервере."
            ) from exc
        if antiword:
            return extract_text("questionnaire.txt", result.stdout)
        if not target.is_file():
            raise QuestionnaireError("Конвертер DOC не создал текстовый документ.")
        return read_source(target.name, target.read_bytes())


def read_source(name: str, data: bytes) -> str:
    extension = Path(name).suffix.lower()
    if extension not in {".doc", ".docx", ".pdf", ".txt"}:
        raise QuestionnaireError("Поддерживаются DOC, DOCX, PDF с текстовым слоем и TXT.")
    if not data or len(data) > MAX_QUESTIONNAIRE_BYTES:
        raise QuestionnaireError("Загрузите непустой файл анкеты размером до 30 МБ.")
    if extension == ".docx":
        try:
            with zipfile.ZipFile(BytesIO(data)) as archive:
                if archive.getinfo("word/document.xml").file_size > MAX_QUESTIONNAIRE_BYTES:
                    raise QuestionnaireError("Документ DOCX слишком большой после распаковки.")
        except (zipfile.BadZipFile, KeyError) as exc:
            raise QuestionnaireError(
                "Файл DOCX повреждён или не является документом Word."
            ) from exc
    if extension == ".txt" and data.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            data = data.decode("utf-16").encode("utf-8")
        except UnicodeError as exc:
            raise QuestionnaireError("Некорректная кодировка TXT.") from exc
    text = _legacy_text(data) if extension == ".doc" else extract_text(name, data)
    if len(text) > MAX_TEXT_CHARS:
        raise QuestionnaireError(f"Текст анкеты превышает {MAX_TEXT_CHARS:,} символов.")
    return text
