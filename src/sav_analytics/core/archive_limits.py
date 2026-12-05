"""Bounds for data read from OOXML containers."""
from zipfile import ZipFile


class ArchiveLimitError(ValueError):
    pass


def check_archive(archive: ZipFile, maximum: int, *, max_entries: int = 4096) -> None:
    entries = archive.infolist()
    if len(entries) > max_entries or sum(info.file_size for info in entries) > maximum:
        raise ArchiveLimitError("Документ слишком большой после распаковки.")


def read_part(archive: ZipFile, part: str, maximum: int) -> bytes:
    info = archive.getinfo(part)
    if info.file_size > maximum or info.flag_bits & 1:
        raise ArchiveLimitError("Часть документа слишком большая или защищена паролем.")
    with archive.open(info) as reader:
        content = reader.read(maximum + 1)
    if len(content) > maximum:
        raise ArchiveLimitError("Часть документа слишком большая после распаковки.")
    return content
