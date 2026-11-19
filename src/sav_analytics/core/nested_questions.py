"""Analytical blocks preserving the original questions and denominators."""

from __future__ import annotations

from copy import deepcopy
from uuid import uuid4

from .block_analysis import assess_block, selection_issues


def nest_questions(
    questions: list[dict], label: str, brands: dict[str, str], variables: dict | None = None,
    frame=None,
) -> list[dict]:
    if not label.strip() or not 2 <= len(brands) <= 500:
        raise ValueError("Укажите название и хотя бы два вопроса.")
    known = {question["code"]: question for question in questions}
    if set(brands) - known.keys():
        raise ValueError("Один из вопросов не найден.")
    issues = selection_issues(questions, set(brands))
    if issues:
        raise ValueError("\n".join(issues))
    for code, brand in brands.items():
        question = known[code]
        if not brand.strip() or len(brand.strip()) > 120:
            raise ValueError(f"Укажите название подгруппы для {code} (до 120 символов).")
        if question["role"] != "question" or question["question_type"] == "technical":
            raise ValueError("Во вложенный блок входят обычные вопросы, включая готовые группы.")
    if variables is not None:
        assessment = assess_block([known[code] for code in brands], variables, frame)
        if not assessment["compatible"]:
            raise ValueError(
                "Объединение для анализа невозможно. " + "\n".join(assessment["issues"])
            )
    result = deepcopy(questions)
    identifier = str(uuid4())
    selected = [question for question in result if question["code"] in brands]
    for question in selected:
        question["nested_group"] = {
            "id": identifier,
            "label": label.strip(),
            "brand": brands[question["code"]].strip(),
        }
    position = next(index for index, question in enumerate(result) if question["code"] in brands)
    remaining = [question for question in result if question["code"] not in brands]
    return remaining[:position] + selected + remaining[position:]
