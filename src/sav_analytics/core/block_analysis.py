"""Compatibility of analytical blocks, independent of their presentation."""

from __future__ import annotations

import re
from copy import deepcopy
from typing import Any

from .multiple_response import is_multiple, response_options


def code_key(value: Any) -> str:
    try:
        number = float(value)
        return str(int(number)) if number.is_integer() else str(number)
    except (ValueError, TypeError):
        return str(value).strip()


def item_key(question: dict, name: str) -> str:
    prefix = re.match(r"^(.*[_.-])[^_.-]+$", name)
    if prefix and all(source.startswith(prefix[1]) for source in question["source_variables"]):
        return code_key(name[len(prefix[1]) :])
    return code_key(re.sub(r"^" + re.escape(question["code"]) + r"[_.-]", "", name))


def clean_label(question: dict, label: Any) -> str:
    return re.sub(r"^" + re.escape(question["code"]) + r"\s*[:.\-—]\s*", "", str(label)).strip()


def _categories(variable: dict, frame: Any = None, name: str = "") -> dict[str, str]:
    result = {
        code_key(v["value"]): str(v["label"]).strip() for v in variable.get("value_labels", [])
    }
    if frame is not None and name in frame:
        for value in frame[name].dropna().unique():
            result.setdefault(code_key(value), code_key(value))
    return result


def _signature(q: dict, variables: dict, frame: Any = None) -> tuple[str, dict]:
    kind = q["question_type"]
    sources = q.get("source_variables", [])
    if not sources:
        raise ValueError(f"{q['code']}: нет исходных переменных.")
    if is_multiple(q):
        if kind.endswith("categorical"):
            labels = {}
            for name in sources:
                for item in variables.get(name, {}).get("value_labels", []):
                    key = code_key(item["value"])
                    label = str(item["label"]).strip()
                    if key in labels and labels[key] != label:
                        raise ValueError(f"{q['code']}: код {key} подписан в слотах по-разному.")
                    labels[key] = label
        options = response_options({**q, "not_applicable_values": []}, variables, frame)
        entries = [
            (
                item_key(q, o["key"]) if kind.endswith("dichotomy") else code_key(o["key"]),
                clean_label(q, o["label"]),
            )
            for o in options
        ]
        if len(dict(entries)) != len(entries):
            raise ValueError(f"{q['code']}: повторяются коды вариантов ответа.")
        return "categorical", dict(entries)
    if kind in {"single_choice", "scale"} and len(sources) == 1:
        return "categorical", _categories(variables.get(sources[0], {}), frame, sources[0])
    if kind == "numeric" and len(sources) == 1:
        return "numeric", {}
    if kind == "ranking":
        if q.get("ranking_encoding") == "item_per_rank":
            options = {}
            for name in sources:
                for item in variables.get(name, {}).get("value_labels", []):
                    key = code_key(item["value"])
                    label = str(item["label"]).strip()
                    if key in options and options[key] != label:
                        raise ValueError(f"{q['code']}: код объекта {key} подписан по-разному.")
                    options[key] = label
            return kind, options
        return kind, {
            item_key(q, name): clean_label(q, variables.get(name, {}).get("label", name))
            for name in sources
        }
    if kind == "matrix":
        return kind, {
            item_key(q, name): {
                "label": clean_label(q, variables.get(name, {}).get("label", name)),
                "codes": _categories(variables.get(name, {}), frame, name),
            }
            for name in sources
        }
    raise ValueError(f"{q['code']}: тип «{kind}» не поддерживает общую числовую таблицу.")


def assess_block(questions: list[dict], variables: dict, frame: Any = None) -> dict:
    """Return actionable differences; never infer equivalence from labels alone."""
    issues: list[str] = []
    warnings: list[str] = []
    reference: tuple[str, dict] | None = None
    first = questions[0]["code"] if questions else ""
    nets: dict[str, tuple[str, list[str]]] = {}
    for q in questions:
        if q.get("role", "question") != "question":
            issues.append(f"{q['code']}: служебная переменная не является вопросом анализа.")
        for net in q.get("nets", []):
            values = sorted(
                item_key(q, str(v)) if is_multiple(q) else code_key(v) for v in net["values"]
            )
            previous = nets.get(net["label"])
            if previous and previous[1] != values:
                issues.append(
                    f"{q['code']}: NET «{net['label']}» имеет другие коды, чем {previous[0]}."
                )
            nets[net["label"]] = q["code"], values
        try:
            family, signature = _signature(q, variables, frame)
        except ValueError as exc:
            issues.append(str(exc))
            continue
        if reference is None:
            reference = family, signature
            first = q["code"]
            continue
        if family != reference[0]:
            names = {
                "categorical": "варианты ответа",
                "numeric": "числовые показатели",
                "matrix": "матрица",
                "ranking": "ранжирование",
            }
            issues.append(
                f"{q['code']} и {first}: разные виды ответа "
                f"({names.get(family, family)} / {names.get(reference[0], reference[0])})."
            )
            continue
        issues.extend(_differences(reference[1], signature, q["code"], first))
    if not questions:
        issues.append("Не выбраны вопросы.")
    if len({q.get("base_filter_id") for q in questions}) > 1:
        warnings.append("У вопросов разные фильтры базы; каждый столбец сохранит свою базу.")
    if (
        len(
            {
                str(
                    (
                        q.get("special_values"),
                        q.get("not_applicable_values"),
                        q.get("special_items"),
                    )
                )
                for q in questions
            }
        )
        > 1
    ):
        warnings.append("Специальные ответы различаются; правила каждого вопроса сохранятся.")
    if reference and reference[0] == "numeric":
        warnings.append("Единицы измерения числовых вопросов должны совпадать; проверьте их смысл.")
    if len({is_multiple(q) for q in questions}) > 1:
        warnings.append(
            "Есть одиночные и множественные ответы; суммы долей MR могут превышать 100%."
        )
    return {
        "compatible": not issues,
        "issues": issues,
        "warnings": warnings,
        "question_count": len(questions),
        "option_count": len(reference[1]) if reference else 0,
        "analysis_type": reference[0] if reference else None,
    }


def _differences(expected: dict, actual: dict, scope: str, reference: str) -> list[str]:
    issues = []
    missing = sorted(expected.keys() - actual.keys())
    extra = sorted(actual.keys() - expected.keys())
    if missing:
        issues.append(f"{scope}: отсутствуют коды {', '.join(missing)} (есть в {reference}).")
    if extra:
        issues.append(f"{scope}: лишние коды {', '.join(extra)} (нет в {reference}).")
    for key in sorted(expected.keys() & actual.keys()):
        wanted, found = expected[key], actual[key]
        if isinstance(wanted, dict) and isinstance(found, dict):
            if wanted["label"] != found["label"]:
                issues.append(
                    f"{scope}, пункт {key}: подпись «{found['label']}» "
                    f"отличается от {reference}: «{wanted['label']}»."
                )
            issues.extend(
                _differences(
                    wanted["codes"], found["codes"], f"{scope}, пункт {key}, шкала", reference
                )
            )
        elif wanted != found:
            issues.append(
                f"{scope}, код {key}: подпись «{found}» отличается от {reference}: «{wanted}»."
            )
    return issues


def ordered_question(q: dict, variables: dict, frame: Any = None) -> dict:
    """Canonical option order without changing the saved source question."""
    result = deepcopy(q)
    if q["question_type"] in {"multiple_choice_dichotomy", "matrix"}:
        result["source_variables"].sort(key=lambda name: _sort_key(item_key(q, name)))
    return result


def coded_variables(q: dict, variables: dict) -> dict:
    """Make row identities explicit, including duplicate labels and excluded codes."""
    result = dict(variables)
    for name in q["source_variables"]:
        variable = deepcopy(variables[name])
        variable["label"] = f"{item_key(q, name)} · {clean_label(q, variable['label'])}"
        variable["value_labels"] = [
            {**item, "label": f"{code_key(item['value'])} · {str(item['label']).strip()}"}
            for item in variable.get("value_labels", [])
        ]
        result[name] = variable
    return result


def _sort_key(key: str) -> tuple:
    try:
        return 0, float(key)
    except ValueError:
        return 1, key


def block_states(project: dict) -> dict:
    groups: dict[str, list] = {}
    for q in project["configuration"]["questions"]:
        if q.get("nested_group"):
            groups.setdefault(q["nested_group"]["id"], []).append(q)
    variables = {v["name"]: v for v in project["inspection"]["variables"]}
    return {key: assess_block(qs, variables) for key, qs in groups.items()}


def selection_issues(questions: list[dict], codes: set[str]) -> list[str]:
    selected_groups = {
        q["nested_group"]["id"] for q in questions if q["code"] in codes and q.get("nested_group")
    }
    incomplete = {}
    for q in questions:
        group = q.get("nested_group")
        if group and group["id"] in selected_groups and q["code"] not in codes:
            incomplete[group["id"]] = group["label"]
    return [
        f"Выбрана часть блока «{label}». Выберите блок целиком или сначала разберите его."
        for label in incomplete.values()
    ]
