"""Presentation hierarchy above existing questions; no aggregation of answers."""

from __future__ import annotations

from copy import deepcopy
from uuid import uuid4


def nest_questions(questions: list[dict], label: str, brands: dict[str, str]) -> list[dict]:
    if not label.strip() or not 2 <= len(brands) <= 500:
        raise ValueError("Укажите название и хотя бы два вопроса.")
    known = {question["code"]: question for question in questions}
    if set(brands) - known.keys():
        raise ValueError("Один из вопросов не найден.")
    for code, brand in brands.items():
        question = known[code]
        if not brand.strip() or len(brand.strip()) > 120:
            raise ValueError(f"Укажите бренд для {code}.")
        if question.get("nested_group"):
            raise ValueError("Сначала снимите существующую вложенность.")
        if question["role"] != "question" or question["question_type"] not in {
            "matrix",
            "scale",
            "numeric",
            "single_choice",
        }:
            raise ValueError("Во вложенный блок входят оценки и матрицы шкал.")
    result = deepcopy(questions)
    identifier = str(uuid4())
    selected = [question for question in result if question["code"] in brands]
    brand_order = list(dict.fromkeys(brands[question["code"]].strip() for question in selected))
    selected.sort(key=lambda question: brand_order.index(brands[question["code"]].strip()))
    for question in selected:
        question["nested_group"] = {
            "id": identifier,
            "label": label.strip(),
            "brand": brands[question["code"]].strip(),
        }
    position = next(index for index, question in enumerate(result) if question["code"] in brands)
    remaining = [question for question in result if question["code"] not in brands]
    return remaining[:position] + selected + remaining[position:]
