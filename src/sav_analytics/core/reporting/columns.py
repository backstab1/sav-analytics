"""Column coordinates shared by report output and statistical comparisons."""

from typing import Any


def excel_column_name(index: int) -> str:
    result = ""
    value = index
    while value:
        value, remainder = divmod(value - 1, 26)
        result = chr(65 + remainder) + result
    return result


def column_position(columns: list[dict[str, Any]], target: dict[str, Any]) -> int:
    return next(index for index, column in enumerate(columns) if column is target)


def banner_blocks(
    columns: list[dict[str, Any]],
) -> list[tuple[int, int, str | None]]:
    """Границы блоков баннера как (первая колонка, последняя, подпись).

    Колонка тотала идёт без ``block_index`` и всегда образует свою группу.
    """
    groups: list[list[Any]] = []
    for index, column in enumerate(columns, start=1):
        key = column.get("block_index")
        if groups and key is not None and groups[-1][2] == key:
            groups[-1][1] = index
            continue
        groups.append([index, index, key, column.get("block")])
    return [(start, end, label) for start, end, _key, label in groups]
