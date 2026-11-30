"""Static checks for the Survey Studio SS2EQN 2.4 interchange format."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from collections import Counter
from typing import Any

MAGIC = "SS2EQN"
VERSION = "2.4"
QUESTION_TYPES = frozenset(
    """
    Information WelcomeScreen Text Numeric Phone Email DateTime Captcha SingleChoice
    MultipleChoice Dropdown_SingleChoice Dropdown_MultipleChoice Ranking
    GrouppingAndRanking Rating Slider MaxDiff SemanticDifferential Clicker ClickTest_Text
    ClickTest_Image Table_Text Table_Numeric Table_SingleChoice Table_MultipleChoice
    Table_Dropdown_SingleChoice Table_Rating Table_Slider
""".split()
)
CHOICE_TYPES = frozenset(
    """
    SingleChoice MultipleChoice Dropdown_SingleChoice Dropdown_MultipleChoice Ranking
    GrouppingAndRanking MaxDiff
""".split()
)
SCRIPTS = (
    "ScriptPreProcessing",
    "ScriptPostProcessing",
    "ScriptBeforeShow",
    "ScriptAfterAnswer",
    "ScriptClientSide",
    "ScriptGlobalFunctions",
    "ScriptForButton",
)
QUESTION_SCRIPTS = ("ScriptBeforeShow", "ScriptAfterAnswer", "ScriptClientSide")
ACTION_LISTS = ("BeforeShowActions", "AfterAnswerActions")
QUESTION_KEYS = (
    frozenset(
        """
    OrderIdx Number Text Comment CommentPlacement ClickTestText Image ImagePlacement ImageSize
    QuestionType ExportedQuestionFlags ExportedSurveyFlags MultipleChoiceExportMode Condition
    AnswerList RowList ColumnList MinAnswerCount MaxAnswerCount ColumnCount TextLineCount
    AnswerNumberFrom AnswerNumberTo AnswersSumControlTarget AnswersSumControlMode
    AnswersSumControlUnit AllowedAttachmentsType MinPhotoCount MaxPhotoCount AutoAnswerSec
    AutoAnswerCode MinTimeForAnswerSec IdleReminderSec Icon DefaultValue Step SegmentsCount
    LeftTitle RightTitle ImageClickTestRegionVisibility IsOnlyRegionsClickableAtImageClickTest
    ClickTestImageMaxRegionClick ClickTestRegions ButtonStartTitle ButtonStartPlacement
    OutputColumnTemplate OutputColumnTemplateOVT OutputColumnTemplateOVN CategoricalIndexes
    QuestionLocalizations
""".split()
    )
    | set(QUESTION_SCRIPTS)
    | set(ACTION_LISTS)
)
ROOT_KEYS = frozenset(
    """
    Magic Version Name Code ExportedQuestionnaireFlags ExportedSurveyFlags MultipleChoiceExportMode
    CommentPlacement QuestionImageSize AnswerImageSize ColumnCodeTemplateSeparator
    RowCodeTemplateSeparator CycleTemplateSeparator ScriptButtonText MainLanguage DefaultLanguage
    SupportedLanguages ScriptCSS Questions AnswerLists Images MediaFiles QuestionnaireLocalizations
""".split()
) | set(SCRIPTS)
ANSWER_LIST_KEYS = {"Name", "Type", "ColumnCount", "AnswerItems"}
ANSWER_KEYS = frozenset(
    """
    OrderIdx Code Text LeftTitle RightTitle Image ImagePlacement ImageSize ExportedFlags
    GroupCode ExportCodeOverride OutputColumnTemplate
    OutputColumnTemplateOVT OutputColumnTemplateOVN
    AnswerListItemLocalizations
""".split()
)
ACTION_KEYS = {
    "OrderIdx",
    "Condition",
    "ManualInput",
    "ActionType",
    "ActionVarLong1",
    "ActionVarLong2",
    "ActionVarTxt1",
    "ActionVarTxt2",
}
ACTION_TYPES = frozenset(
    """
    JumpToQuestion JumpToEnd Skip SkipIfNoVisible SkipIfVisibleNoMoreThan
    SkipIfColumnsVisibleNoMoreThan Answered AnsweredOrSkip ChooseFirstVisibleAnswer ResetAnswers
    CopyAnswersFromQuestion LoadAnswersFromContactData FillAnswerFromParameter DisableInterviewSave
    ReturnError HideAll HideCodes HideOnlyCodes HideCheckedInQuestion HideOnlyCheckedInQuestion
    HideFromTo HideAnswersCheckedInQuestion ShowAll ShowCodes ShowOnlyCodes ShowCheckedInQuestion
    ShowOnlyCheckedInQuestion ShowFromTo ShowAnswersCheckedInQuestion
    ShowOnlyAnswersCheckedInQuestion RowsHideAll RowsHideCodes RowsHideOnlyCodes
    RowsHideCheckedInQuestion RowsHideOnlyCheckedInQuestion
    RowsHideFromTo RowsHideWithAnswersInTable RowsShowAll RowsShowCodes RowsShowOnlyCodes
    RowsShowCheckedInQuestion RowsShowOnlyCheckedInQuestion RowsShowFromTo
    RowsShowWithAnswersInTable
    RowsShowOnlyWithAnswersInTable ColumnsHideAll ColumnsHideCodes ColumnsHideOnlyCodes
    ColumnsHideFromTo ColumnsShowAll ColumnsShowCodes ColumnsShowOnlyCodes ColumnsShowFromTo
    SetVariableValue SetVariableValueFromOpenValue SetVariableValueFromContactData
""".split()
)
FLAGS = {
    "ExportedQuestionnaireFlags": frozenset(
        """
        MultipleChoiceInCategoricalMode MultipleChoiceInAlternativeFlagsMode Archive
        AllowContractorsSeeLogic RequireAuthorization DisableHidingOpenValue
        AddSubstitutionsToTemplates GenerateQuestionVariableByTemplate HideScriptButtonForAnonymous
        RunInNewService
    """.split()
    ),
    "ExportedSurveyFlags": frozenset(
        """
        HideGoBackButton HideGoFirstButton HideInterruptButton HideAnswerCodes HideQuestionNumbers
        HideProgressBar HideServiceBranding AutoSubmitSingleChoice DisableSubmitOnEnter
        DisableClipboardPaste EnableAccessibilityMode
    """.split()
    ),
    "ExportedQuestionFlags": frozenset(
        """
        RandomizeAnswers RotateAnswers CanSkip CustomValidation AllowFractionalNumbers
        SwapRowsAndColumns VerticalTextInColumnHeaders ShowRowsOneByOne ShowRowsAsCarousel
        EnableSearchField DisableHidingOpenValue ShowGroupsWithCollapsedView GrouppingAllNotRequired
        HighlightTrackBeforeSliderHandle HideSelectionMarker DisplayMode ShowAutoAnswerProgress
        UseDatePicker UseTimePicker UseImageFromLoopAnswer EnableGPS EnableGeoCoder
        EnableAudioRecording DisableAudioRecording ForceSilentAudioRecording EnableFileAttachments
        EnableSignatureAttachment AllowEmptySignature UseBarcodeScanner1D UseBarcodeScanner2D
        SkipExport KeepExportOV ExportInCategoricalMode ExportInAlternativeFlagsMode
    """.split()
    ),
    "ExportedFlags": frozenset(
        """
        OpenValueNum OpenValueTxt MultilineTxt AllowFractionalNumbers AllowEmptyOpenValue
        UseDatePicker UseTimePicker Blocking BlockingInTheGroup AlwaysVisible DisableReordering
        DisableRepeat GroupHeader HideGroupHeader TableGlobalAnswer CustomRowValidation
        HideCode HideText HideInRespondentMode FirstColumnBottom SkipExport SkipExportOV
    """.split()
    ),
}
_STRING_LITERAL = re.compile(r""""(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*' """, re.X)
_QUESTION_REFERENCE = re.compile(r"\bQ([0-9]{1,10})\b", re.I)


def _objects(value: Any, path: str, errors: list[str]) -> list[dict]:
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        errors.append(f"{path}: нужен массив объектов.")
        return []
    return value


def _shape(
    obj: dict, path: str, allowed: set[str] | frozenset[str], required: dict, errors: list[str]
) -> None:
    for key in sorted(obj.keys() - allowed):
        errors.append(f"{path}.{key}: поле отсутствует в спецификации 2.4.")
    for key, expected in required.items():
        if type(obj.get(key)) is not expected:
            errors.append(f"{path}.{key}: отсутствует или имеет неверный тип.")
    for key in FLAGS.keys() & obj.keys():
        value = obj[key]
        if not isinstance(value, dict):
            errors.append(f"{path}.{key}: нужен объект флагов.")
            continue
        for flag, state in value.items():
            if flag == "DisplayMode" and key == "ExportedQuestionFlags":
                valid = state in ("Adaptive", "AlwaysCompact", "AlwaysFull")
            else:
                valid = flag in FLAGS[key] and type(state) is bool
            if not valid:
                errors.append(f"{path}.{key}.{flag}: недопустимый флаг или значение.")


def _unique(objects: list[dict], key: str, kind: type, path: str, errors: list[str]) -> None:
    counts = Counter(obj[key] for obj in objects if type(obj.get(key)) is kind)
    for value, count in counts.items():
        if count > 1:
            errors.append(f"{path}: повторяется {key} {value}.")


def _lists(document: dict, errors: list[str]) -> dict[str, set[int]]:
    lists = _objects(document.get("AnswerLists", []), "AnswerLists", errors)
    _unique(lists, "Name", str, "AnswerLists", errors)
    result = {}
    for idx, answer_list in enumerate(lists):
        path = f"AnswerLists[{idx}]"
        _shape(answer_list, path, ANSWER_LIST_KEYS, {"Name": str, "AnswerItems": list}, errors)
        name = answer_list.get("Name")
        if type(name) is str and not name.strip():
            errors.append(f"{path}.Name: нужно имя списка.")
        if answer_list.get("Type", "Common") not in (
            "Common",
            "SemanticDifferential",
            "ClickTestImage",
        ):
            errors.append(f"{path}.Type: неизвестный тип списка.")
        items = _objects(answer_list.get("AnswerItems"), f"{path}.AnswerItems", errors)
        codes = {item["Code"] for item in items if type(item.get("Code")) is int}
        if type(name) is str:
            result[name] = codes
        for key in ("Code", "OrderIdx"):
            _unique(items, key, int, path, errors)
        headers = {
            item["Code"]
            for item in items
            if type(item.get("Code")) is int
            and isinstance(item.get("ExportedFlags"), dict)
            and item["ExportedFlags"].get("GroupHeader") is True
        }
        for item_idx, item in enumerate(items):
            item_path = f"{path}.AnswerItems[{item_idx}]"
            _shape(
                item,
                item_path,
                ANSWER_KEYS,
                {"Code": int, "OrderIdx": int, "ExportedFlags": dict},
                errors,
            )
            if "Text" in item and not isinstance(item["Text"], str):
                errors.append(f"{item_path}.Text: нужна строка.")
            if "GroupCode" in item:
                value = item["GroupCode"]
                if type(value) is not int or value not in headers or value == item.get("Code"):
                    errors.append(f"{item_path}.GroupCode: нет указанного заголовка группы.")
            if item.get("Image"):
                errors.append(
                    f"{item_path}.Image: для ссылки на изображение нужен ZIP Survey Studio."
                )
    return result


def _actions(question: dict, path: str, numbers: set[int] | None, errors: list[str]) -> None:
    for phase in ACTION_LISTS:
        action_path = f"{path}.{phase}"
        actions = _objects(question.get(phase, []), action_path, errors)
        _unique(actions, "OrderIdx", int, action_path, errors)
        for idx, action in enumerate(actions):
            item_path = f"{action_path}[{idx}]"
            _shape(action, item_path, ACTION_KEYS, {"OrderIdx": int, "ActionType": str}, errors)
            kind = action.get("ActionType")
            if type(kind) is not str or kind not in ACTION_TYPES:
                errors.append(f"{item_path}.ActionType: неизвестное действие.")
            if "ManualInput" in action and type(action["ManualInput"]) is not bool:
                errors.append(f"{item_path}.ManualInput: нужен булев флаг.")
            if kind == "JumpToQuestion":
                target = action.get("ActionVarLong1")
                if type(target) is not int or (numbers is not None and target not in numbers):
                    errors.append(f"{item_path}: цель перехода отсутствует в анкете.")
                elif target == question.get("Number") and not action.get("Condition"):
                    errors.append(f"{item_path}: безусловный переход на тот же вопрос.")
            _condition(action, item_path, numbers, errors)


def _condition(obj: dict, path: str, numbers: set[int] | None, errors: list[str]) -> None:
    if "Condition" not in obj:
        return
    condition = obj["Condition"]
    if not isinstance(condition, str):
        errors.append(f"{path}.Condition: нужна строка.")
        return
    expression = _STRING_LITERAL.sub("", condition)
    if numbers is not None:
        for target in sorted({int(n) for n in _QUESTION_REFERENCE.findall(expression)} - numbers):
            errors.append(f"{path}.Condition: в анкете нет Q{target}.")
    if expression.count("(") != expression.count(")"):
        errors.append(f"{path}.Condition: не совпадает число открывающих и закрывающих скобок.")


def _script_errors(objects: list[tuple[str, dict, tuple[str, ...]]]) -> list[str]:
    errors = []
    scripts = []
    for path, obj, keys in objects:
        for key in keys:
            if key not in obj:
                continue
            if not isinstance(obj[key], str):
                errors.append(f"{path}.{key}: нужна строка JavaScript.")
            elif obj[key].strip():
                scripts.append((f"{path}.{key}", obj[key]))
    if not scripts:
        return errors
    node = shutil.which("node")
    if not node:
        return [*errors, "Серверу нужен Node.js для синтаксической проверки скриптов."]
    # Check independent bodies. An unclosed block in one script cannot borrow a closer
    # from another phase. Node never evaluates the script.
    for path, js in scripts:
        failure = _syntax_error(node, js)
        if failure:
            errors.append(f"{path}: {failure}.")
    return errors


def _syntax_error(node: str, js: str) -> str | None:
    try:
        run = subprocess.run(
            [node, "--check", "-"],
            input=f"function surveyScript() {{\n{js}\n}}".encode(),
            capture_output=True,
            timeout=5,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, UnicodeError, subprocess.TimeoutExpired):
        return "синтаксическая проверка JavaScript не завершилась"
    if run.returncode:
        log = run.stderr.decode(errors="replace")
        reason = re.search(r"^SyntaxError: (.+)$", log, re.M)
        return reason[1] if reason else "ошибка синтаксиса JavaScript"
    return None


def validate(document: dict) -> list[str]:
    errors: list[str] = []
    _shape(
        document,
        "Questionnaire",
        ROOT_KEYS,
        {
            "Name": str,
            "ExportedQuestionnaireFlags": dict,
            "ExportedSurveyFlags": dict,
            "Questions": list,
        },
        errors,
    )
    if document.get("Magic") != MAGIC or document.get("Version") != VERSION:
        errors.append(f"Формат анкеты должен быть {MAGIC} {VERSION}.")
    if type(document.get("Name")) is str and not document["Name"].strip():
        errors.append("Questionnaire.Name: нужно название анкеты.")
    questions = _objects(document.get("Questions"), "Questions", errors)
    if not questions:
        errors.append("Questions: добавьте хотя бы один исходный вопрос.")
    if any(document.get(key) for key in ("Images", "MediaFiles")):
        errors.append(
            "Медиафайлы требуют отдельного ZIP Survey Studio. В JSON передаются текстовые анкеты."
        )
    answer_lists = _lists(document, errors)
    for key in ("Number", "OrderIdx"):
        _unique(questions, key, int, "Questions", errors)
    numbers = {question["Number"] for question in questions if type(question.get("Number")) is int}
    # A preparation script can generate additional question numbers at runtime.
    static_numbers = None if document.get("ScriptPreProcessing") else numbers
    script_objects: list[tuple[str, dict, tuple[str, ...]]] = [
        ("Questionnaire", document, SCRIPTS)
    ]
    for idx, question in enumerate(questions):
        number = question.get("Number")
        path = f"Q{number}" if type(number) is int else f"Questions[{idx}]"
        _shape(
            question,
            path,
            QUESTION_KEYS,
            {
                "Number": int,
                "OrderIdx": int,
                "Text": str,
                "QuestionType": str,
                "ExportedQuestionFlags": dict,
                "ExportedSurveyFlags": dict,
            },
            errors,
        )
        if type(number) is int and number < 0:
            errors.append(f"{path}: номер не может быть отрицательным.")
        if question.get("Image"):
            errors.append(f"{path}.Image: для ссылки на изображение нужен ZIP Survey Studio.")
        kind = question.get("QuestionType")
        if not isinstance(kind, str) or kind not in QUESTION_TYPES:
            errors.append(f"{path}.QuestionType: неизвестный тип вопроса.")
            kind = ""
        required_lists = {"AnswerList"} if kind in CHOICE_TYPES else set()
        if kind.startswith("Table_") or kind == "MaxDiff":
            required_lists.add("RowList")
        if kind in {"Table_SingleChoice", "Table_MultipleChoice", "Table_Dropdown_SingleChoice"}:
            required_lists.add("ColumnList")
        for key in ("AnswerList", "RowList", "ColumnList"):
            if key in question or key in required_lists:
                value = question.get(key)
                if not isinstance(value, str) or not answer_lists.get(value):
                    errors.append(f"{path}.{key}: нет нужного непустого списка в AnswerLists.")
        if kind == "MaxDiff":
            row_list = question.get("RowList")
            if isinstance(row_list, str) and len(answer_lists.get(row_list, ())) != 2:
                errors.append(f"{path}: MaxDiff требует две строки для лучшего и худшего выбора.")
        minimum, maximum = question.get("MinAnswerCount"), question.get("MaxAnswerCount")
        if type(minimum) is int and type(maximum) is int and 0 < maximum < minimum:
            errors.append(f"{path}: минимум ответов больше максимума.")
        _condition(question, path, static_numbers, errors)
        _actions(question, path, static_numbers, errors)
        script_objects.append((path, question, QUESTION_SCRIPTS))
    try:
        json.dumps(document, allow_nan=False).encode("utf-8")
    except (ValueError, UnicodeError, RecursionError):
        errors.append("Анкета содержит значения, несовместимые с JSON UTF-8.")
    return [*errors, *_script_errors(script_objects)]
