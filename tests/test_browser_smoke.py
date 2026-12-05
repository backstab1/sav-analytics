"""Сквозной сценарий в настоящем браузере.

Юнит- и API-тесты не видят связку интерфейса с сервером: они дергают эндпоинты
напрямую и остаются зелёными, даже когда кнопка не находит свой обработчик,
редактор не открывается или ссылка на готовый артефакт никуда не ведёт. Этот
файл проходит путь целиком — загрузка SAV, правка структуры, перекодировка,
фильтр, баннер, подготовка отчёта и скачивание обоих файлов — и проверяет то,
что реально скачалось.

Тесты помечены `browser` и по умолчанию не собираются: нужны бинарники
Chromium (`playwright install chromium`).
"""

from __future__ import annotations

import re
import socket
import threading
import time
from collections.abc import Iterator
from io import BytesIO
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile

import pandas as pd
import pyreadstat
import pytest
import uvicorn
from playwright.sync_api import APIResponse, Browser, Locator, Page, Route, expect
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from sav_analytics.api import app, get_repository
from sav_analytics.repository import ProjectRepository

pytestmark = pytest.mark.browser

# Интерфейс отвечает на действия асинхронно, поэтому ожидания выражены через
# expect(...) с явным таймаутом, а не через sleep.
UI_TIMEOUT = 15_000
REPORT_TIMEOUT = 90_000


# Порты, которые Chromium отказывается открывать (ERR_UNSAFE_PORT). Система
# изредка выдаёт свободным один из них, и тест падал на переходе к странице.
_UNSAFE_PORTS = {1719, 1720, 1723, 2049, 3659, 4045, 4190, 5060, 5061, 6000, 6566,
                 6665, 6666, 6667, 6668, 6669, 6679, 6697, 10080}


def _free_port() -> int:
    while True:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = int(probe.getsockname()[1])
        if port not in _UNSAFE_PORTS:
            return port


def _write_survey(path: Path) -> None:
    """Массив, на котором осмысленны и баннер, и перекодировка, и фильтр."""
    size = 240
    frame = pd.DataFrame(
        {
            "ID": range(1, size + 1),
            "SEX": [1 if index % 2 else 2 for index in range(size)],
            "AGE": [18 + (index * 7) % 45 for index in range(size)],
            "BRAND": [1 if index % 3 else 2 for index in range(size)],
            "SCORE": [(index % 11) for index in range(size)],
        }
    )
    pyreadstat.write_sav(
        frame,
        path,
        column_labels={
            "ID": "Номер интервью",
            "SEX": "Ваш пол",
            "AGE": "Возраст, полных лет",
            "BRAND": "Какой маркой пользуетесь",
            "SCORE": "Готовность рекомендовать",
        },
        variable_value_labels={
            "SEX": {1: "Мужчина", 2: "Женщина"},
            "BRAND": {1: "Первая", 2: "Вторая"},
        },
        variable_measure={
            "ID": "nominal",
            "SEX": "nominal",
            "AGE": "scale",
            "BRAND": "nominal",
            "SCORE": "scale",
        },
    )


@pytest.fixture
def live_server(tmp_path: Path) -> Iterator[str]:
    """Настоящий HTTP-сервер поверх того же приложения и временного хранилища."""
    repository = ProjectRepository(tmp_path / "projects", max_upload_bytes=10_000_000)
    app.dependency_overrides[get_repository] = lambda: repository
    port = _free_port()
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    deadline = time.monotonic() + 20
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)
    if not server.started:
        raise RuntimeError("Сервер не поднялся за 20 секунд.")

    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=20)
        app.dependency_overrides.pop(get_repository, None)


def _open_project(page: Page, base_url: str, source: Path) -> None:
    page.goto(base_url)
    expect(page.locator("#start")).to_be_visible(timeout=UI_TIMEOUT)
    page.fill("input[name='name']", "Браузерный сценарий")
    page.set_input_files("#file", str(source))
    page.click("#submit")
    expect(page.locator("#workspace")).to_be_visible(timeout=UI_TIMEOUT)


def _open_view(page: Page, view: str) -> None:
    page.click(f".tabs button[data-view='{view}']")
    if view == "reports":
        _open_report_tab(page, "setup")


def test_survey_library_keeps_drafts_and_editor_in_one_viewport(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    source = tmp_path / "survey.sav"
    _write_survey(source)
    project = page.request.post(f"{live_server}/api/projects", multipart={
        "name": "Проект с анкетой",
        "file": {"name": source.name, "mimeType": "application/octet-stream",
                 "buffer": source.read_bytes()},
    })
    assert project.ok, project.text()
    page.goto(f"{live_server}/#/projects/{project.json()['id']}/data")
    expect(page.locator("#workspace")).to_be_visible(timeout=UI_TIMEOUT)
    saved = {"id": "test-draft", "name": "Тестовая анкета", "status": "clarification"}
    page.route("**/api/survey-programming", lambda route: route.fulfill(json={
        "configured": True, "provider": "test.invalid", "drafts": [saved],
    }))
    page.route("**/api/survey-programming/test-draft", lambda route: route.fulfill(json={
        **saved, "messages": [{"role": "assistant", "text": "Уточните аудиторию"}],
        "questionnaire": None, "errors": [], "warnings": [], "version": 0,
        "expires_at": "2026-12-07T00:00:00Z",
    }))
    _open_view(page, "survey")
    entry = page.get_by_role("button", name="Тестовая анкета Нужны уточнения")
    expect(entry).to_have_attribute("aria-pressed", "true")
    expect(page.get_by_text("Уточните аудиторию")).to_be_visible()
    page.locator("#survey-new").click()
    expect(entry).to_be_visible()
    expect(page.locator("#survey-description")).to_be_visible()
    expect(page.locator("#survey-submit")).to_be_in_viewport()
    assert page.locator("#section-survey").evaluate("el => el.scrollHeight === el.clientHeight")
    entry.click()
    expect(page.get_by_text("Уточните аудиторию")).to_be_visible()


def _choose_variable(field: Locator, query: str) -> None:
    field.locator(".variable-select-trigger").click()
    field.locator("input[type=search]").fill(query)
    field.locator(".variable-select-options button:visible").first.click()


def _choose_banner_source(page: Page, level: int, code: str) -> None:
    _choose_variable(page.locator("#banner-block-list .banner-source-field").nth(level), code)


def _open_report_tab(page: Page, tab: str) -> None:
    """Открыть вкладку «Ручного отчёта»: setup — веса, баннеры, фильтры;
    metrics — настройка показателей."""
    button = page.locator(f'#report-tabs [data-report-tab="{tab}"]')
    if not button.is_visible():
        page.click("#report-nav-toggle")
    expect(button).to_be_visible(timeout=UI_TIMEOUT)
    if button.get_attribute("aria-selected") != "true":
        apply = page.locator("[data-report-apply]")
        if apply.count() and apply.is_enabled():
            apply.click()
            expect(page.locator('.report-apply [role="status"]')).to_have_text(
                "Настройки сохранены", timeout=UI_TIMEOUT
            )
        button.click()
    expect(button).to_have_attribute("aria-selected", "true", timeout=UI_TIMEOUT)


def _open_analysis_tool(page: Page, tool: str) -> None:
    """Инструмент «Анализа» работает в своём окне: плашка раздела открывает его.

    Открытое окно другого инструмента сначала закрывается Escape — плашки
    под модальным окном недоступны.
    """
    window = page.locator("#analysis-window")
    if window.is_visible():
        page.keyboard.press("Escape")
        expect(window).to_be_hidden()
    if not page.locator("#section-analysis").is_visible():
        _open_view(page, "analysis")
    page.click(f"[data-analysis-tool='{tool}']")
    expect(window).to_be_visible(timeout=UI_TIMEOUT)


def _open_weight_sheet(page: Page) -> None:
    """Лист веса открывается из плитки «Вес» раздела «Отчёт».

    Баннеры, базы и веса перестали быть разделами: это свойства книги,
    и живут плитками раздела «Отчёт». Статистика листа не требует —
    её варианты видны прямо в панели под плитками.
    """
    _open_view(page, "reports")
    page.click('[data-block="weight"] [data-open-sheet="report-settings"]')


def _panel_text(page: Page, selector: str) -> str:
    """Текст диагностического блока, если он вообще появился на странице."""
    locator = page.locator(selector)
    if not locator.count():
        return "—"
    return " ".join(locator.first.inner_text().split()) or "—"


def _download_artifact(page: Page, link: str, target: Path) -> Path:
    """Скачать подготовленный артефакт, объяснив причину, если он не поехал.

    Скачивание асинхронное: preflight, запуск сборки, опрос задачи и только
    потом сам файл. На любом отказе приложение кладёт причину в #report-status
    и оставляет её на экране, но download при этом просто не наступает, и
    expect_download отдаёт голый TimeoutError без единого намёка на то, что
    случилось. Этот тест изредка падает именно так, поэтому причину дочитываем
    со страницы — иначе следующее падение снова будет нечитаемым.
    """
    page.click("#export-toggle")
    try:
        with page.expect_download(timeout=REPORT_TIMEOUT) as download:
            page.click(link)
    except PlaywrightTimeoutError as error:
        raise AssertionError(
            f"{link} не отдал файл за {REPORT_TIMEOUT // 1000} с.\n"
            f"Статус отчёта: {_panel_text(page, '#report-status')}\n"
            f"Проверка конфигурации: {_panel_text(page, '#report-findings')}\n"
            f"Прогресс: {_panel_text(page, '#report-progress')}"
        ) from error
    download.value.save_as(target)
    return target


def test_full_analyst_workflow_from_upload_to_downloaded_files(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)

    # Структура прочитана и показана.
    expect(page.locator("#table-body tr")).not_to_have_count(0, timeout=UI_TIMEOUT)
    expect(page.locator("#project-name")).to_have_text("Браузерный сценарий")

    # Правка вопроса доходит до сервера: после сохранения имя видно в таблице.
    page.click("#table-body tr:has-text('BRAND') .question-cell")
    expect(page.locator("#question-editor")).to_be_visible(timeout=UI_TIMEOUT)
    page.fill("#question-label", "Основная марка")
    page.click("#save-question")
    expect(page.locator("#table-body")).to_contain_text("Основная марка", timeout=UI_TIMEOUT)

    # Перекодировка: числовой возраст в группы. Заводится из карточки самого
    # вопроса — своего раздела у перекодировок больше нет, а источник
    # подставляется тем вопросом, из которого пришли.
    page.click("#table-body tr:has-text('AGE') .question-cell")
    expect(page.locator("#question-recodings")).to_be_visible(timeout=UI_TIMEOUT)
    page.click("#question-recodings [data-new-recoding='AGE']")
    expect(page.locator("#recode-editor")).to_be_visible(timeout=UI_TIMEOUT)
    expect(page.locator("#recode-source")).to_have_value("AGE")
    page.fill("#recode-code", "AGEGRP")
    page.fill("#recode-name", "Возрастные группы")
    page.click("#save-recoding")
    # Сохранение асинхронное и само переоткрывает редактор, поэтому закрываем
    # его только после подтверждения — иначе гонка с перерисовкой.
    expect(page.locator("#toast-container")).to_contain_text(
        "Перекодировка сохранена", timeout=UI_TIMEOUT
    )
    # Закрытие редактора возвращает в тот же вопрос, и группировка уже там.
    page.click("#close-recode-editor")
    expect(page.locator("#question-recodings")).to_contain_text(
        "Возрастные группы", timeout=UI_TIMEOUT
    )
    expect(page.locator("#table-body")).to_contain_text("1 группировка", timeout=UI_TIMEOUT)
    page.click("#close-editor")

    _open_view(page, "reports")

    # Фильтр: именованное правило по одному ответу. Создаётся из строки
    # «База отчёта» — отдельного раздела под правила больше нет.
    page.click('[data-block="filter"] [data-new="filter"]')
    expect(page.locator("#filter-editor")).to_be_visible(timeout=UI_TIMEOUT)
    page.fill("#filter-name", "Только женщины")
    condition = page.locator("#filter-condition-list .filter-condition").first
    condition.locator("select.filter-source").select_option("question:SEX")
    # Ответ выбирается галочкой по подписи, код SPSS вводить не нужно,
    # а правило тут же читается обычным текстом.
    expect(condition.locator("select.filter-operation")).to_have_value("in", timeout=UI_TIMEOUT)
    condition.locator(".filter-option", has_text="Женщина").locator("input").check()
    expect(page.locator("#filter-preview")).to_contain_text("Ваш пол: Женщина", timeout=UI_TIMEOUT)
    expect(page.locator("#filter-preview .filter-result strong")).to_have_text(
        "120", timeout=UI_TIMEOUT
    )
    page.click("#save-filter")
    # Поповер строится из конфигурации при открытии: открытый до ответа
    # сервера, он показал бы прежний список. Под нагрузкой так и падало.
    expect(page.locator("#toast-container")).to_contain_text(
        "Правило сохранено", timeout=UI_TIMEOUT
    )
    # Сохранённое правило попадает в поповер выбора базы — бывший экран целиком.
    page.click("#close-filter-editor")
    expect(page.locator(".task-entities")).to_contain_text("Только женщины", timeout=UI_TIMEOUT)
    _open_report_tab(page, "setup")

    # Баннер теперь описывает только колонки отчёта и создаётся из строки
    # «Колонки» того же раздела.
    page.click('[data-block="banner"] [data-new="banner"]')
    expect(page.locator("#banner-editor")).to_be_visible(timeout=UI_TIMEOUT)
    page.fill("#banner-name", "Пол")
    _choose_banner_source(page, 0, "SEX")
    page.click("#save-banner")
    expect(page.locator("#banner-preview")).to_contain_text("Мужчина", timeout=UI_TIMEOUT)
    # Первый баннер становится баннером отчёта, и строка «Колонки» это показывает.
    page.click("#close-banner-editor")
    _open_report_tab(page, "setup")
    expect(page.locator('[data-block="banner"]')).to_contain_text("Пол", timeout=UI_TIMEOUT)

    # Статистические параметры — на вкладке «Настройка показателей» и
    # применяются сразу: схема сравнения — один переключатель на два поля.
    _open_report_tab(page, "metrics")
    expect(page.locator("#stat-panel")).to_be_visible(timeout=UI_TIMEOUT)
    page.click('#stat-panel [data-stat="scheme"][data-value="rest"]')
    expect(page.locator('#stat-panel [data-stat="scheme"][data-value="rest"]')).to_have_attribute(
        "aria-checked", "true", timeout=UI_TIMEOUT
    )
    page.click('#stat-panel [data-stat="pairwise"]')
    expect(page.locator('#stat-panel [data-stat="pairwise"]')).to_have_attribute(
        "aria-pressed", "true", timeout=UI_TIMEOUT
    )

    expect(page.locator('#stat-panel [data-stat="profile"][aria-checked="true"]')).to_have_text(
        "Стандарт"
    )

    # Вопросы — первая строка первой вкладки. Это итог структуры, а не
    # настройка книги, поэтому действие у неё одно: переход в «Данные».
    _open_report_tab(page, "setup")
    expect(page.locator('[data-block="content"]')).to_contain_text(
        "Вопросы", timeout=UI_TIMEOUT
    )
    expect(page.locator('[data-block="content"] [data-goto="data"]')).to_be_visible()

    # Подготовка и скачивание обоих артефактов.
    workbook = _download_artifact(page, "#download-report", tmp_path / "topline.xlsx")
    audit = _download_artifact(page, "#download-statistics", tmp_path / "statistics.txt")

    # История сборок пока убрана из интерфейса.
    expect(page.locator("#report-runs")).to_have_count(0)

    # Скачалось именно то, что должно: настоящая книга и настоящий аудит.
    with ZipFile(workbook) as archive:
        names = set(archive.namelist())
        assert "xl/worksheets/sheet1.xml" in names
        assert "xl/sharedStrings.xml" in names
        strings = archive.read("xl/sharedStrings.xml").decode("utf-8")
        assert "Основная марка" in strings

    text = audit.read_text(encoding="utf-8")
    assert "СТАТИСТИЧЕСКИЙ АУДИТ ТОПЛАЙНА" in text
    assert "Браузерный сценарий" in text
    assert "Subgroup/Rest" in text
    assert "подгруппа против остальных респондентов блока" in text


def test_data_rows_show_value_labels_pagination_and_saved_filter(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)

    # Сохранённые базы из отчёта доступны и для просмотра строк.
    _open_view(page, "reports")
    page.click('[data-block="filter"] [data-new="filter"]')
    page.fill("#filter-name", "Только женщины")
    condition = page.locator("#filter-condition-list .filter-condition").first
    condition.locator("select.filter-source").select_option("question:SEX")
    condition.locator(".filter-option", has_text="Женщина").locator("input").check()
    page.click("#save-filter")
    expect(page.locator("#toast-container")).to_contain_text(
        "Правило сохранено", timeout=UI_TIMEOUT
    )
    page.click("#close-filter-editor")

    _open_view(page, "data")
    rows_mode = page.locator('[data-structure-mode="rows"]')
    expect(rows_mode).to_be_hidden()
    rows_mode.evaluate("button => button.click()")
    expect(page.locator("#row-view-controls")).to_be_visible(timeout=UI_TIMEOUT)
    expect(page.locator("#row-page")).to_have_text("1–50 из 240", timeout=UI_TIMEOUT)
    expect(page.locator("#table-body .data-row").first).to_contain_text("Женщина")
    raw_sex = page.locator("#table-body .data-row").first.locator(".data-cell").nth(1)
    expect(raw_sex.locator("small")).to_have_text("2")

    page.click("#row-next")
    expect(page.locator("#row-page")).to_have_text("51–100 из 240", timeout=UI_TIMEOUT)
    page.select_option("#row-filter", label="Только женщины")
    expect(page.locator("#row-page")).to_have_text("1–50 из 120", timeout=UI_TIMEOUT)
    expect(page.locator("#table-body .data-row").first.locator(".row-number")).to_have_text("1")
    expect(page.locator("#table-body .data-row").nth(1).locator(".row-number")).to_have_text("3")


def test_screens_switch_and_the_project_bar_actions_stay_reachable(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    """Оболочка экранов: то, что ломалось при каждой перестановке шапки."""
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)

    # Конструктор стал разделом «Таблицы» рабочей области, и у раздела есть
    # адрес: перезагрузка возвращает тот же проект в тот же раздел.
    _open_view(page, "tables")
    expect(page.locator("#section-tables")).to_be_visible(timeout=UI_TIMEOUT)
    expect(page).to_have_url(re.compile(r"#/projects/[0-9a-f-]{36}/tables$"))
    page.reload()
    expect(page.locator("#section-tables")).to_be_visible(timeout=UI_TIMEOUT)
    expect(page.locator("#project-name")).to_have_text("Браузерный сценарий")
    # Конструктор получает переменные проекта, а не грузит их сам: вопросы
    # строк и разрезы колонок стоят деревьями слева от таблицы.
    expect(page.locator("#bld-rows-tree .bld-node")).not_to_have_count(0, timeout=UI_TIMEOUT)
    expect(page.locator("#bld-cols-tree .bld-node")).not_to_have_count(0, timeout=UI_TIMEOUT)
    # Стрелка раскрывает содержимое пункта, не отмечая его.
    first = page.locator("#bld-rows-tree .bld-node").filter(
        has=page.locator(".bld-twist:not([disabled])")
    ).first
    first.locator(".bld-twist").click()
    expect(first.locator(".bld-kids li")).not_to_have_count(0)
    expect(first.locator(".bld-check")).not_to_be_checked()
    # Поповер остался у пилюли «Фильтр».
    page.click('.bld-param[data-zone="filter"]')
    expect(page.locator("#bld-picker")).to_be_visible(timeout=UI_TIMEOUT)
    page.keyboard.press("Escape")
    expect(page.locator("#bld-picker")).to_be_hidden(timeout=UI_TIMEOUT)
    # Поповер раскрывается вниз от пилюли и целиком помещается в окно:
    # прежняя версия цеплялась за верх пилюли и уезжала за нижний край,
    # когда раздел не помещался в высоту.
    page.click('.bld-param[data-zone="filter"]')
    picker = page.locator("#bld-picker").bounding_box()
    viewport = page.viewport_size
    assert picker["y"] >= 0 and picker["y"] + picker["height"] <= viewport["height"] + 1, picker
    page.keyboard.press("Escape")

    # «Анализ» — свой раздел с карточками связи.
    _open_view(page, "analysis")
    expect(page.locator("#section-analysis")).to_be_visible(timeout=UI_TIMEOUT)
    expect(page.locator("#section-tables")).to_be_hidden()
    # «Открытые ответы» — кодификатор; заглушек у разделов больше нет.
    _open_view(page, "text")
    expect(page.locator("#section-text")).to_be_visible(timeout=UI_TIMEOUT)
    expect(page.locator("#section-analysis")).to_be_hidden()

    page.click("#screen-nav button[data-screen='home']")
    expect(page.locator("#screen-home")).to_be_visible(timeout=UI_TIMEOUT)
    expect(page).to_have_url(re.compile(r"#/home$"))
    # Лендинг живёт без шапки приложения; в приложение ведёт его CTA.
    expect(page.locator("header.bar")).to_be_hidden()
    # «Получить демо» открывает окно заявки, крестик его закрывает.
    page.click(".lp-hero .lp-demo")
    expect(page.locator("#demo-dialog")).to_be_visible(timeout=UI_TIMEOUT)
    page.click("#demo-dialog .lp-dialog-close")
    expect(page.locator("#demo-dialog")).to_be_hidden()
    page.click(".lp-hero .lp-start")
    expect(page.locator("header.bar")).to_be_visible(timeout=UI_TIMEOUT)

    # «Новый проект» возвращает на ручной режим, а не молчит.
    page.click("#new-project")
    expect(page.locator("#screen-manual")).to_be_visible(timeout=UI_TIMEOUT)
    expect(page.locator("#start")).to_be_visible(timeout=UI_TIMEOUT)
    expect(page).to_have_url(re.compile(r"#/$"))


def test_upload_rejects_a_file_that_is_not_sav(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    """Отказ должен доходить до пользователя, а не оставаться в консоли."""
    broken = tmp_path / f"{uuid4().hex}.sav"
    broken.write_bytes(BytesIO(b"not a real sav").getvalue())

    page.goto(live_server)
    expect(page.locator("#start")).to_be_visible(timeout=UI_TIMEOUT)
    page.fill("input[name='name']", "Битый файл")
    page.set_input_files("#file", str(broken))
    page.click("#submit")

    expect(page.locator("#form-error")).to_be_visible(timeout=UI_TIMEOUT)
    expect(page.locator("#workspace")).to_be_hidden()


def test_identifier_cannot_be_chosen_as_a_report_weight(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    """Обязательный сценарий P1.0: `ID` не становится весом через интерфейс.

    Проверяется вся цепочка защиты, а не одно звено: в списке весов `ID` нет,
    после явного объявления весом он появляется, но разбор распределения
    отвергает его и не даёт сохранить настройки.
    """
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)

    _open_weight_sheet(page)
    expect(page.locator("#report-weight")).to_be_visible(timeout=UI_TIMEOUT)

    # Ни одна переменная массива весом не объявлена, поэтому выбирать нечего.
    expect(page.locator("#report-weight option")).to_have_count(1, timeout=UI_TIMEOUT)
    expect(page.locator("#report-weight-help")).to_contain_text("Ни одна переменная")

    # Явное действие: аналитик настаивает, что `ID` — вес.
    page.locator("#report-weight-declare summary").click()
    page.select_option("#report-weight-candidate", "ID")
    page.click("#report-weight-declare-button")

    # Роль получена, но отчёт на таком весе не собрать: решает распределение.
    expect(page.locator("#report-weight-diagnostics")).to_contain_text(
        "не похож на поправочный вес", timeout=UI_TIMEOUT
    )
    expect(page.locator("#save-report-settings")).to_be_disabled()

    # Проверка не запрещает взвешивание вообще: переменная с правдоподобным
    # распределением, объявленная весом, проходит. Осмысленность веса остаётся
    # на аналитике — машина отвечает за то, что число не сломано.
    # После объявления веса интерфейс закрывает блок (declareSelectedWeight),
    # поэтому для второй попытки его надо раскрыть заново.
    page.locator("#report-weight-declare summary").click()
    page.select_option("#report-weight-candidate", "AGE")
    page.click("#report-weight-declare-button")
    expect(page.locator("#report-weight-diagnostics")).to_contain_text(
        "Вес пригоден", timeout=UI_TIMEOUT
    )
    expect(page.locator("#save-report-settings")).to_be_enabled()


def test_wave_gets_its_own_ready_weight(page: Page, live_server: str, tmp_path: Path) -> None:
    """Свой готовый вес у волны (PQ.19): выбор в листе веса и защита пропусков.

    У осени общий вес W пуст, поэтому без своего веса отчёт на W не собрать;
    с весом W2 у осени настройка сохраняется, а плитка веса называет это.
    """
    source = tmp_path / "waves.sav"
    pyreadstat.write_sav(
        pd.DataFrame(
            {
                "WAVE": [1.0] * 20 + [2.0] * 30,
                "YES": [1.0, 0.0] * 25,
                "W": [0.8, 1.2] * 10 + [None] * 30,
                "W2": [None] * 20 + [5.0, 15.0] * 15,
            }
        ),
        source,
        column_labels={"WAVE": "Волна", "YES": "Согласие", "W": "Вес", "W2": "Вес осени"},
        variable_value_labels={
            "WAVE": {1.0: "Весна", 2.0: "Осень"},
            "YES": {0.0: "Нет", 1.0: "Да"},
        },
        variable_measure={"WAVE": "nominal", "YES": "nominal", "W": "scale", "W2": "scale"},
    )
    _open_project(page, live_server, source)
    project_id = page.url.split("#/projects/")[1].split("/")[0]
    base = f"{live_server}/api/projects/{project_id}"
    for code, role in (("WAVE", "wave"), ("W", "weight"), ("W2", "weight")):
        assert page.request.patch(f"{base}/questions/{code}", data={"role": role}).ok
    page.reload()
    expect(page.locator("#workspace")).to_be_visible(timeout=UI_TIMEOUT)

    _open_weight_sheet(page)
    page.select_option("#report-weight", "ready:W")
    rows = page.locator("#report-wave-weights-rows select[data-wave]")
    expect(rows).to_have_count(2, timeout=UI_TIMEOUT)
    expect(page.locator("#report-wave-weights")).to_contain_text("Осень")

    # Без своего веса у осени W не годится: у её анкет он пуст.
    expect(page.locator("#report-weight-diagnostics")).to_contain_text(
        "пропусков 30", timeout=UI_TIMEOUT
    )
    expect(page.locator("#save-report-settings")).to_be_disabled()

    # Осень взвешивается своим W2 — разбор W идёт уже без её анкет.
    page.select_option('#report-wave-weights-rows select[data-wave="2"]', "W2")
    expect(page.locator("#report-weight-diagnostics")).to_contain_text(
        "Вес пригоден", timeout=UI_TIMEOUT
    )
    page.click("#save-report-settings")
    expect(page.locator('[data-block="weight"]')).to_contain_text(
        "свой у 1 волны", timeout=UI_TIMEOUT
    )
    settings = page.request.get(base).json()["configuration"]["report_settings"]
    assert settings["weight_variable"] == "W"
    assert settings["wave_weights"] == [{"wave": 2, "variable": "W2"}]

def test_cell_weight_is_built_from_combinations(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    """Вес по ячейкам: цель задаётся каждому сочетанию пол × марка (PQ.9)."""
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)
    _open_view(page, "reports")

    page.click('[data-picker="weight"]')
    page.click('[data-new="weight"]')
    expect(page.locator("#weight-editor")).to_be_visible(timeout=UI_TIMEOUT)
    page.select_option("#weight-method", "cells")
    expect(page.locator("#weight-cells")).to_be_visible()
    page.click("#add-weight-dimension")
    _choose_variable(page.locator(".weight-dimension-source-field").nth(1), "BRAND")
    cells = page.locator("#weight-cell-list .weight-cell")
    expect(cells).to_have_count(4)
    expect(page.locator("#weight-cells-sum")).to_have_text("100%")
    page.fill("#weight-name", "Пол × марка")
    page.click("#save-weight")

    preview = page.locator("#weight-preview")
    expect(preview).to_contain_text("Ячейки", timeout=UI_TIMEOUT)
    expect(preview).to_contain_text("Мужчина × Первая")
    expect(page.locator("#weight-editor-kicker")).to_have_text("Взвешивание по ячейкам")


def test_greg_weight_projects_onto_the_population(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    """GREG по целям пола и проекция суммы весов на численность."""
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)
    _open_view(page, "reports")

    page.click('[data-picker="weight"]')
    page.click('[data-new="weight"]')
    expect(page.locator("#weight-editor")).to_be_visible(timeout=UI_TIMEOUT)
    page.select_option("#weight-method", "greg")
    expect(page.locator("#weight-editor-kicker")).to_have_text("GREG · линейная калибровка")
    expect(page.locator("#weight-cells")).to_be_hidden()
    page.click("#weight-options summary")
    page.fill("#weight-population", "1200000")
    expect(page.locator("#weight-options-summary")).to_contain_text("Проекция на")
    page.fill("#weight-name", "GREG по полу")
    page.click("#save-weight")

    preview = page.locator("#weight-preview")
    expect(preview).to_contain_text("Проекция на генсовокупность", timeout=UI_TIMEOUT)
    expect(preview).to_contain_text("1 200 000")
    project_id = page.url.split("#/projects/")[1].split("/")[0]
    project = page.request.get(f"{live_server}/api/projects/{project_id}").json()
    saved = project["configuration"]["calculated_weights"][0]
    assert saved["method"] == "greg"
    assert saved["population_size"] == 1_200_000


def test_report_books_are_created_switched_and_renamed(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    """Меню «Книга» в «Ручном отчёте»: у каждой книги свои настройки (PQ.7)."""
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)
    project_id = page.url.split("#/projects/")[1].split("/")[0]
    project = page.request.get(f"{live_server}/api/projects/{project_id}").json()
    settings = {**project["configuration"]["report_settings"], "confidence_level": 0.9}
    assert page.request.put(
        f"{live_server}/api/projects/{project_id}/report-settings", data=settings
    ).ok
    page.reload()
    expect(page.locator("#workspace")).to_be_visible(timeout=UI_TIMEOUT)
    _open_view(page, "reports")
    expect(page.locator("#book-name")).to_have_text("Отчёт")

    page.click("#book-switch")
    page.click('[data-book-action="new"]')
    expect(page.locator("#book-name")).to_have_text("Отчёт 2", timeout=UI_TIMEOUT)
    page.click('[data-book-action="rename"]')
    page.fill("#book-rename-input", "Для клиента")
    page.click("#book-rename button[type=submit]")
    expect(page.locator("#book-name")).to_have_text("Для клиента", timeout=UI_TIMEOUT)
    books = page.locator("#book-list .bld-report-item")
    expect(books).to_have_count(2)

    books.first.click()
    expect(page.locator("#book-name")).to_have_text("Отчёт", timeout=UI_TIMEOUT)
    configuration = page.request.get(f"{live_server}/api/projects/{project_id}").json()[
        "configuration"
    ]
    assert configuration["report_settings"]["confidence_level"] == 0.9
    other = next(book for book in configuration["reports"] if book["name"] == "Для клиента")
    assert other["settings"]["confidence_level"] == 0.95

    # Обе книги собираются одним действием и скачиваются одним архивом;
    # выбранная книга при этом не меняется.
    page.keyboard.press("Escape")
    page.click("#export-toggle")
    with page.expect_download(timeout=REPORT_TIMEOUT) as download:
        page.click("#launch-all-books")
    archive_path = tmp_path / "books.zip"
    download.value.save_as(archive_path)
    with ZipFile(archive_path) as archive:
        assert sorted(archive.namelist()) == [
            "Для клиента_statistics.txt",
            "Для клиента_topline.xlsx",
            "Отчёт_statistics.txt",
            "Отчёт_topline.xlsx",
        ]
    expect(page.locator("#report-findings .finding")).to_have_count(2)
    expect(page.locator("#book-name")).to_have_text("Отчёт")


def test_raking_dimension_can_be_a_saved_recoding(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    """Цель веса задаётся группам перекодировки возраста, а не годам (P1.3)."""
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)
    project_id = page.url.split("#/projects/")[1].split("/")[0]
    created = page.request.post(
        f"{live_server}/api/projects/{project_id}/recodings",
        data={
            "code": "AGE_GROUP",
            "name": "Возрастная группа",
            "source_variable": "AGE",
            "categories": [
                {"label": "До 40", "lower": 0, "upper": 39},
                {"label": "40+", "lower": 40, "upper": 120},
            ],
        },
    )
    assert created.ok
    recoding_id = created.json()["configuration"]["recodings"][0]["id"]
    page.reload()
    expect(page.locator("#workspace")).to_be_visible(timeout=UI_TIMEOUT)
    _open_view(page, "reports")

    page.click('[data-picker="weight"]')
    page.click('[data-new="weight"]')
    expect(page.locator("#weight-editor")).to_be_visible(timeout=UI_TIMEOUT)
    field = page.locator(".weight-dimension-source-field").first
    _choose_variable(field, f"recoding:{recoding_id}")
    targets = page.locator(".weight-dimension").first.locator(".weight-target .lbl")
    expect(targets).to_have_text(["До 40", "40+"])
    page.fill("#weight-name", "По возрастной группе")
    page.click("#save-weight")
    expect(page.locator("#weight-preview")).to_contain_text("Возрастная группа", timeout=UI_TIMEOUT)


def test_weight_targets_round_trip_through_the_excel_template(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    """Шаблон целей скачивается по редактору и загружается заполненным (§10)."""
    import xlsxwriter

    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)
    _open_view(page, "reports")
    page.click('[data-picker="weight"]')
    page.click('[data-new="weight"]')
    expect(page.locator("#weight-editor")).to_be_visible(timeout=UI_TIMEOUT)

    with page.expect_download() as download:
        page.click("#weight-template")
    template = tmp_path / "weight_targets.xlsx"
    download.value.save_as(template)
    assert template.stat().st_size > 1000

    filled = tmp_path / "filled.xlsx"
    workbook = xlsxwriter.Workbook(str(filled))
    sheet = workbook.add_worksheet()
    sheet.write_row(0, 0, ["Ключ", "Переменная", "Категория", "Код", "Цель, %"])
    sheet.write_row(1, 0, ["SEX", "Ваш пол", "Мужчина", "1", 48])
    sheet.write_row(2, 0, ["SEX", "Ваш пол", "Женщина", "2", 52])
    workbook.close()
    page.set_input_files("#weight-targets-file", str(filled))

    expect(page.locator("#weight-targets-status")).to_have_text(
        "Цели загружены: 2 из 2", timeout=UI_TIMEOUT
    )
    inputs = page.locator(".weight-dimension").first.locator(".weight-target input")
    expect(inputs.nth(0)).to_have_value("48")
    expect(inputs.nth(1)).to_have_value("52")


def test_heuristic_scale_is_counted_for_review_until_confirmed(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    """Предупреждение распознавания и «0 проверить» не стоят на экране вместе.

    SCORE — шкала без подписей значений, тип узнан по диапазону. До P1.0 у неё
    было предупреждение «требует проверки», статус «Готов» и счётчик ноль.
    """
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)

    review_count = page.locator("#summary [data-status-filter='review'] b")
    score_row = page.locator("#table-body tr[data-code='SCORE']")
    expect(review_count).to_have_text("1", timeout=UI_TIMEOUT)
    expect(score_row.locator(".status")).to_have_text("Проверить")
    expect(score_row.locator(".q-sub.warning")).to_contain_text("требует проверки")

    score_row.locator(".question-cell").click()
    expect(page.locator("#question-review")).to_be_visible(timeout=UI_TIMEOUT)
    expect(page.locator("#save-question")).to_have_text("Подтвердить и сохранить")
    page.click("#save-question")

    expect(review_count).to_have_text("0", timeout=UI_TIMEOUT)
    expect(score_row.locator(".status")).to_have_text("Готов")
    expect(score_row.locator(".q-sub.warning")).to_have_count(0)
    expect(page.locator("#question-review")).to_be_hidden()
    expect(page.locator("#save-question")).to_have_text("Сохранить")


def test_excluded_answers_are_offered_only_where_they_change_numbers(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    """У одиночного выбора «Исключить ответы» ничего не меняла — панели нет (GAP-003).

    У шкалы панель остаётся, и подпись называет фактический эффект: среднее и
    Top/Bottom, а не распределение.
    """
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)

    page.click("#table-body tr[data-code='BRAND'] .question-cell")
    expect(page.locator("#question-editor")).to_be_visible(timeout=UI_TIMEOUT)
    expect(page.locator("#special-answers")).to_be_hidden()

    page.select_option("#question-type", "scale")
    expect(page.locator("#special-answers")).to_be_visible()
    expect(page.locator("#special-answers .grp-cap small")).to_contain_text(
        "Не входят в среднее и Top/Bottom"
    )


def test_marking_a_labelled_category_not_applicable_needs_confirmation(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    """Подписанный ответ не уходит в «не применимо» одним щелчком (GAP-004)."""
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)

    page.click("#table-body tr[data-code='BRAND'] .question-cell")
    expect(page.locator("#not-applicable")).to_be_visible(timeout=UI_TIMEOUT)
    assessment = page.locator("#not-applicable-assessment")
    expect(assessment).to_contain_text("Валидная база", timeout=UI_TIMEOUT)

    page.check("#not-applicable-list [data-not-applicable='1']")
    expect(assessment).to_contain_text("→", timeout=UI_TIMEOUT)
    expect(assessment).to_contain_text("подписанная категория")

    page.click("#save-question")
    expect(page.locator("#editor-error")).to_contain_text("Подтвердите", timeout=UI_TIMEOUT)

    page.check("#not-applicable-confirm")
    page.click("#save-question")
    expect(page.locator("#toast-container")).to_contain_text(
        "Настройки вопроса сохранены", timeout=UI_TIMEOUT
    )
    expect(page.locator("#editor-error")).to_be_hidden()


def test_category_groups_are_built_by_moving_answers(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    """Группы перекодировки собираются из ответов с частотами — мышью и без неё."""
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)

    page.click("#table-body tr[data-code='BRAND'] .question-cell")
    page.click("#question-recodings [data-new-recoding='BRAND']")
    expect(page.locator("#recode-editor")).to_be_visible(timeout=UI_TIMEOUT)
    expect(page.locator("#recode-mode")).to_have_value("categories")
    page.fill("#recode-code", "BRANDGRP")
    page.fill("#recode-name", "Марки группами")

    pool = page.locator("#category-pool")
    expect(pool.locator(".value-chip")).to_have_count(2, timeout=UI_TIMEOUT)
    groups = page.locator("#category-group-list .category-group")

    # Без мыши: ответ выбирается щелчком и переносится кнопкой.
    pool.locator(".value-chip", has_text="Первая").click()
    groups.nth(0).locator(".zone-move").click()
    expect(groups.nth(0).locator(".category-zone-count")).to_contain_text("160")

    # Мышью: ответ перетаскивается в другую группу. Цель заранее выводится в
    # видимую часть панели: иначе Playwright прокручивает панель посреди жеста,
    # и Chromium теряет drop (так тест падал в CI, где вторая группа стояла
    # на три пикселя ниже края панели).
    groups.nth(1).evaluate("element => element.scrollIntoView({ block: 'end' })")
    pool.locator(".value-chip", has_text="Вторая").drag_to(groups.nth(1).locator(".value-chips"))
    expect(groups.nth(1).locator(".value-chip")).to_contain_text("Вторая", timeout=UI_TIMEOUT)
    expect(groups.nth(1).locator(".category-zone-count")).to_contain_text("80")
    expect(pool).to_contain_text("все ответы разложены")

    page.click("#save-recoding")
    expect(page.locator("#toast-container")).to_contain_text(
        "Перекодировка сохранена", timeout=UI_TIMEOUT
    )


def test_output_profile_is_read_from_the_chosen_metrics(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    """Набор вывода выбирается одним щелчком и узнаётся по отметкам."""
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)
    _open_view(page, "reports")
    _open_report_tab(page, "metrics")

    profile = page.locator('[data-stat="profile"]')
    expect(profile.filter(has_text="Стандарт")).to_have_attribute(
        "aria-checked", "true", timeout=UI_TIMEOUT
    )

    profile.filter(has_text="Аудит").click()
    expect(page.locator('[data-stat="pvalues"]')).to_have_attribute(
        "aria-pressed", "true", timeout=UI_TIMEOUT
    )
    expect(page.locator('[data-stat="percent-decimals"][data-value="1"]')).to_have_attribute(
        "aria-checked", "true"
    )

    # Сняли одну отметку — набор перестал совпадать с образцом.
    page.click('[data-stat="scale:bottom2"]')
    expect(page.locator("#stat-panel")).to_contain_text("свой набор", timeout=UI_TIMEOUT)
    expect(page.locator('[data-stat="scale:bottom2"]')).to_have_attribute("aria-pressed", "false")


def test_tables_section_shows_the_numbers_of_the_workbook(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    """Раздел «Таблицы» считает ядром, а не рисует демонстрацию (PQ.3)."""
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)

    _open_view(page, "tables")
    expect(page.locator(".tabs button[data-view='tables']")).not_to_contain_text("демо")
    grid = page.locator("#bld-grid-wrap")
    expect(grid).to_contain_text("Отметьте вопросы", timeout=UI_TIMEOUT)

    page.check('#bld-rows-tree .bld-check[data-code="BRAND"]')
    page.keyboard.press("Escape")
    page.check('#bld-cols-tree .bld-check[data-code="SEX"]')
    page.keyboard.press("Escape")

    table = grid.locator("table.bld-grid")
    expect(table).to_contain_text("Мужчина", timeout=UI_TIMEOUT)
    expect(table.locator("thead tr.bld-base").first.locator("th.bld-basecell")).to_have_text(
        ["240", "120", "120"]
    )
    # 160 из 240 — 66,7%; книга выводит доли целыми, и экран показывает так же.
    first = table.locator("tbody tr", has_text="Первая").first.locator("td.bld-val")
    expect(first.first).to_have_text("67")
    expect(page.locator("#bld-tests")).to_have_text("не считаются")

    # Индекс к Total — та же ячейка, поделённая на Total: 100 у самого Total.
    # Показатель живёт в меню «Вид», и пилюля называет отступление от отчёта.
    page.click("#bld-view")
    page.click('.bld-seg[data-for="bld-measure"] button[data-value="index"]')
    expect(first.first).to_have_text("100")
    expect(page.locator("#bld-view-value")).to_have_text("индекс")
    # Числа — лист «Счётчики» на экране: 160 человек вместо 67%, и выбор
    # «Доли от» к ним не относится.
    page.click('.bld-seg[data-for="bld-measure"] button[data-value="counts"]')
    expect(first.first).to_have_text("160", timeout=UI_TIMEOUT)
    expect(page.locator("#bld-view-value")).to_have_text("числа")
    expect(page.locator('.bld-seg[data-for="bld-sheet"]')).to_be_hidden()
    page.click('.bld-seg[data-for="bld-measure"] button[data-value="value"]')
    expect(first.first).to_have_text("67", timeout=UI_TIMEOUT)
    expect(page.locator("#bld-view-value")).to_be_hidden()
    page.keyboard.press("Escape")

    page.click("#bld-view")
    page.click('.bld-seg[data-for="bld-sheet"] button[data-value="filter"]')
    expect(table).to_contain_text("BRAND", timeout=UI_TIMEOUT)
    valid_base = table.locator("tbody tr", has_text="Валидная база, N")
    expect(valid_base.locator("td.bld-val")).to_have_text(["240", "120", "120"])
    expect(first.first).to_have_text("67")
    page.click('.bld-seg[data-for="bld-sheet"] button[data-value="main"]')
    page.keyboard.press("Escape")

    # Вторая галочка — второй блок рядом, а не пара: вложение задаётся явно
    # кнопкой на отмеченной переменной.
    page.check('#bld-cols-tree .bld-check[data-code="BRAND"]')
    page.keyboard.press("Escape")
    sex_nest = page.locator('#bld-cols-tree .bld-node-nest[data-nest-for="SEX"]')
    brand_nest = page.locator('#bld-cols-tree .bld-node-nest[data-nest-for="BRAND"]')
    expect(sex_nest).to_have_text("↳")
    expect(page.locator('#bld-cols-tree .bld-node-nest[data-nest-for="AGE"]')).to_be_hidden()
    # Вложенный разрез: марка внутри пола даёт полное пересечение категорий.
    sex_nest.click()
    page.locator('#bld-list [data-nest="BRAND"]').click()
    expect(sex_nest).to_have_text("↳ BRAND")
    expect(brand_nest).to_have_text("в SEX")
    expect(sex_nest).to_have_attribute("title", re.compile("2 × 2 = 4"))
    expect(table.locator("thead tr.bld-base").first.locator("th.bld-basecell")).to_have_count(
        5, timeout=UI_TIMEOUT
    )
    expect(table).to_contain_text("Ваш пол × Какой маркой пользуетесь")
    # «Поменять уровни» и «Без вложения» — в том же поповере.
    brand_nest.click()
    page.locator('#bld-list [data-nest-action="swap"]').click()
    expect(brand_nest).to_have_text("↳ SEX")
    brand_nest.click()
    page.locator('#bld-list [data-nest-action="split"]').click()
    expect(sex_nest).to_have_text("↳")
    expect(brand_nest).to_have_text("↳")
    sex_nest.click()
    page.locator('#bld-list [data-nest="BRAND"]').click()
    expect(table).to_contain_text("Ваш пол × Какой маркой пользуетесь", timeout=UI_TIMEOUT)
    # Вложение забрало отдельные колонки в пару; галочка возвращает марку
    # отдельной колонкой рядом с парой: Total, 4 пары и 2 марки.
    expect(page.locator('#bld-cols-tree .bld-check[data-code="BRAND"]')).not_to_be_checked()
    page.check('#bld-cols-tree .bld-check[data-code="BRAND"]')
    expect(table.locator("thead tr.bld-base").first.locator("th.bld-basecell")).to_have_count(
        7, timeout=UI_TIMEOUT
    )
    expect(sex_nest).to_have_text("↳ BRAND")
    expect(brand_nest).to_have_text("↳")
    page.uncheck('#bld-cols-tree .bld-check[data-code="BRAND"]')
    expect(table.locator("thead tr.bld-base").first.locator("th.bld-basecell")).to_have_count(
        5, timeout=UI_TIMEOUT
    )

    # Мост в отчёт: разрез сохраняется баннером и появляется в выборе колонок.
    page.click("#bld-save-cut")
    expect(page.locator("#bld-stage-note")).to_contain_text("баннером", timeout=UI_TIMEOUT)
    expect(page.locator("#bld-cols-tree")).to_contain_text("Баннеры отчёта", timeout=UI_TIMEOUT)
    page.keyboard.press("Escape")
    # Повторное нажатие не копит одинаковые баннеры, а называет сохранённый.
    page.click("#bld-save-cut")
    expect(page.locator("#bld-stage-note")).to_contain_text("уже сохранён", timeout=UI_TIMEOUT)
    banners = page.evaluate("window.SavApp.banners().length")
    assert banners == 1

    # Та же раскладка выгружается книгой Excel.
    page.click("#bld-export")
    with page.expect_download() as download:
        page.click('[data-export-scope="table"]')
    exported = tmp_path / "table.xlsx"
    download.value.save_as(exported)
    assert exported.stat().st_size > 5000

    # Все вопросы отчёта с тем же разрезом — книга шире таблицы.
    page.click("#bld-export")
    with page.expect_download() as download:
        page.click('[data-export-scope="report"]')
    whole = tmp_path / "report_by_cut.xlsx"
    download.value.save_as(whole)
    assert whole.stat().st_size > exported.stat().st_size


def test_net_group_set_on_a_question_reaches_the_table(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    """NET-группа задаётся в карточке вопроса и становится строкой таблицы."""
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)

    page.click("#table-body tr[data-code='BRAND'] .question-cell")
    expect(page.locator("#question-nets")).to_be_visible(timeout=UI_TIMEOUT)
    page.click("#add-net")
    net = page.locator("#net-list .net-row").first
    net.locator(".net-label").fill("Только первая")
    net.locator("[data-net-value='1']").check()
    page.click("#save-question")
    expect(page.locator("#toast-container")).to_contain_text(
        "Настройки вопроса сохранены", timeout=UI_TIMEOUT
    )

    _open_view(page, "tables")
    page.check('#bld-rows-tree .bld-check[data-code="BRAND"]')
    page.keyboard.press("Escape")
    row = page.locator("#bld-grid-wrap table.bld-grid tbody tr", has_text="NET: Только первая")
    expect(row).to_have_count(1, timeout=UI_TIMEOUT)
    expect(row.locator("td.bld-val").first).to_have_text("67")


def test_quick_setting_clicks_keep_both_values_when_responses_lag(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    """Два быстрых щелчка по настройкам отчёта: оба значения сохраняются.

    Первый ответ сервера задерживается, чтобы гонка воспроизводилась всегда:
    раньше второй запрос уходил с прежним значением первой настройки, а
    поздний первый ответ перерисовывал экран старым состоянием.
    """
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)
    _open_view(page, "reports")
    _open_report_tab(page, "metrics")

    delayed = {"done": False}

    def slow_first(route) -> None:  # type: ignore[no-untyped-def]
        if route.request.method == "PUT" and not delayed["done"]:
            delayed["done"] = True
            time.sleep(0.8)
        route.continue_()

    page.route("**/report-settings", slow_first)
    page.click('[data-stat="scheme"][data-value="rest"]')
    page.click('[data-stat="scale-box"][data-value="3"]')
    expect(page.locator('[data-stat="scale:top2"]')).to_have_text("Top-3", timeout=UI_TIMEOUT)
    expect(page.locator('[data-stat="scheme"][data-value="rest"]')).to_have_attribute(
        "aria-checked", "true", timeout=UI_TIMEOUT
    )
    page.click("[data-report-apply]")
    expect(page.locator('.report-apply [role="status"]')).to_have_text(
        "Настройки сохранены", timeout=UI_TIMEOUT
    )
    page.unroute("**/report-settings")
    page.reload()
    _open_view(page, "reports")
    _open_report_tab(page, "metrics")
    expect(page.locator('[data-stat="scale:top2"]')).to_have_text("Top-3", timeout=UI_TIMEOUT)
    expect(page.locator('[data-stat="scheme"][data-value="rest"]')).to_have_attribute(
        "aria-checked", "true", timeout=UI_TIMEOUT
    )


def test_top_bottom_size_renames_the_scale_toggles(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)
    _open_view(page, "reports")
    _open_report_tab(page, "metrics")
    # Подробности значимости видны, когда она считается.
    page.click('[data-stat="scheme"][data-value="rest"]')

    page.click('[data-stat="scale-box"][data-value="3"]')
    expect(page.locator('[data-stat="scale:top2"]')).to_have_text("Top-3", timeout=UI_TIMEOUT)
    expect(page.locator('[data-stat="scale:bottom2"]')).to_have_text("Bottom-3")

    page.click('[data-stat="counts"]')
    expect(page.locator('[data-stat="counts"]')).to_have_attribute(
        "aria-pressed", "true", timeout=UI_TIMEOUT
    )
    page.click('[data-stat="row-percents"]')
    expect(page.locator('[data-stat="row-percents"]')).to_have_attribute(
        "aria-pressed", "true", timeout=UI_TIMEOUT
    )
    page.click('[data-stat="overall"]')
    expect(page.locator('[data-stat="overall"]')).to_have_attribute(
        "aria-pressed", "true", timeout=UI_TIMEOUT
    )
    page.click('[data-stat="secondary"][data-value="0.9"]')
    expect(page.locator('[data-stat="secondary"][data-value="0.9"]')).to_have_attribute(
        "aria-checked", "true", timeout=UI_TIMEOUT
    )
    # Дополнительные листы — редкая настройка той же вкладки.
    page.get_by_text("Дополнительные файлы и листы", exact=True).click()
    page.click('[data-block="sheets"] [data-stat="charts"]')
    expect(page.locator('[data-stat="charts"]')).to_have_attribute(
        "aria-pressed", "true", timeout=UI_TIMEOUT
    )


def test_question_can_keep_its_own_output_set(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)

    page.click("#table-body tr[data-code='SCORE'] .question-cell")
    expect(page.locator("#question-output")).to_be_visible(timeout=UI_TIMEOUT)
    expect(page.locator("#question-output-list")).to_be_hidden()
    page.check("#question-output-own")
    page.uncheck("[data-output-metric='distribution']")
    page.click("#save-question")
    expect(page.locator("#toast-container")).to_contain_text(
        "Настройки вопроса сохранены", timeout=UI_TIMEOUT
    )
    expect(page.locator("#question-output-own")).to_be_checked()
    expect(page.locator("[data-output-metric='distribution']")).not_to_be_checked()


def test_logic_variable_is_built_from_rules(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    """Логическая переменная собирается из правил тем же редактором, что фильтр."""
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)

    # Без сохранённых логических переменных их список не показывается.
    expect(page.locator("#logic-variables")).to_be_hidden()
    page.click("#new-variable")
    expect(page.locator("#recode-editor")).to_be_visible(timeout=UI_TIMEOUT)
    expect(page.locator("#recode-mode")).to_have_value("conditions")
    expect(page.locator("#recode-source-field")).to_be_hidden()
    expect(page.locator("#recode-mode-field")).to_be_hidden()
    kinds = page.locator("#recode-editor [data-variable-kind]")
    expect(kinds).to_have_count(4)
    expect(page.locator("#recode-editor [data-variable-kind='conditions']")).to_have_class("on")
    page.fill("#recode-code", "SEXSEG")
    page.fill("#recode-name", "Пол по правилу")

    categories = page.locator("#condition-category-list .condition-category")
    expect(categories).to_have_count(2)
    # Вопрос условия не подставляется сам: пустая категория не выглядит заданной.
    expect(categories.first.locator("select.filter-source")).to_have_value("")
    for index, (label, answer) in enumerate([("Мужчины", "Мужчина"), ("Женщины", "Женщина")]):
        category = categories.nth(index)
        category.locator(".condition-category-label").fill(label)
        category.locator("select.filter-source").select_option("question:SEX")
        category.locator(".filter-option", has_text=answer).locator("input").check()

    # Карточка начинается с названия категории, под ним — кто в неё попадает.
    lead = categories.nth(1).locator(".filter-group-head label > span")
    expect(lead).to_have_text("Попадают, если")

    # Кто не подошёл ни к одной — по умолчанию пропуск; своя категория
    # включается строкой под списком и уходит на сервер последней.
    expect(page.locator("#otherwise-label")).to_be_hidden()
    page.click("#otherwise-mode [data-otherwise='category']")
    expect(page.locator("#otherwise-label")).to_have_value("Остальные")

    # Копия условий встаёт сразу под исходной категорией с тем же правилом.
    categories.first.locator("[data-copy-condition-category]").click()
    expect(categories).to_have_count(3)
    copied = categories.nth(1)
    expect(copied.locator("select.filter-source")).to_have_value("question:SEX")
    expect(
        copied.locator(".filter-option", has_text="Мужчина").locator("input")
    ).to_be_checked(timeout=UI_TIMEOUT)
    copied.locator("[data-remove-condition-category]").click()
    expect(categories).to_have_count(2)

    page.click("#save-recoding")
    expect(page.locator("#toast-container")).to_contain_text(
        "Перекодировка сохранена", timeout=UI_TIMEOUT
    )
    expect(page.locator("#recode-preview")).to_contain_text("120", timeout=UI_TIMEOUT)
    expect(page.locator("#recode-preview")).to_contain_text("Остальные")
    expect(page.locator("#logic-variables option", has_text="SEXSEG")).to_have_count(1)
    # У сохранённой переменной способ виден, но сменить его нельзя.
    expect(page.locator("#recode-editor [data-variable-kind='formula']")).to_be_disabled()


def test_new_variable_switches_kind_and_keeps_the_name(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    """Один вход «+ Переменная»: способ меняется, пока переменная не сохранена."""
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)

    page.click("#new-variable")
    expect(page.locator("#recode-editor")).to_be_visible(timeout=UI_TIMEOUT)
    page.fill("#recode-name", "Индекс")

    page.click("#recode-editor [data-variable-kind='formula']")
    expect(page.locator("#formula-editor")).to_be_visible(timeout=UI_TIMEOUT)
    expect(page.locator("#formula-label")).to_have_value("Индекс")
    expect(page.locator("#formula-editor [data-variable-kind='formula']")).to_have_class("on")

    page.click("#formula-editor [data-variable-kind='grouping']")
    expect(page.locator("#recode-editor")).to_be_visible(timeout=UI_TIMEOUT)
    expect(page.locator("#recode-name")).to_have_value("Индекс")
    expect(page.locator("#recode-mode")).to_have_value("ranges")
    expect(page.locator("#recode-mode-field")).to_be_visible()
    expect(page.locator("#recode-source-field")).to_be_visible()
    # Диапазоны или объединение — сегменты, а не выпадающий список.
    page.click("[data-recode-mode='categories']")
    expect(page.locator("#recode-mode")).to_have_value("categories")
    expect(page.locator("#category-editor")).to_be_visible()


def test_project_library_renames_copies_trashes_and_restores(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)
    page.click("#new-project")
    expect(page.locator("#start")).to_be_visible(timeout=UI_TIMEOUT)

    cards = page.locator("#project-list .project-card")
    expect(cards).to_have_count(1, timeout=UI_TIMEOUT)
    page.click("[data-project-rename]")
    page.fill(".project-rename-form input", "Трекер")
    page.click(".project-rename-form button[type='submit']")
    expect(cards.first).to_contain_text("Трекер", timeout=UI_TIMEOUT)

    page.click("[data-project-copy]")
    expect(cards).to_have_count(2, timeout=UI_TIMEOUT)
    page.fill("#project-search", "копия")
    expect(cards).to_have_count(1)

    page.click("[data-project-trash]")
    expect(page.locator("#project-trash-toggle")).to_have_text("Корзина · 1", timeout=UI_TIMEOUT)
    page.fill("#project-search", "")
    expect(cards).to_have_count(1)

    page.click("#project-trash-toggle")
    expect(cards).to_have_count(1)
    page.click("[data-project-restore]")
    expect(page.locator("#project-trash-toggle")).to_have_text("Корзина", timeout=UI_TIMEOUT)
    page.click("#project-trash-toggle")
    expect(cards).to_have_count(2, timeout=UI_TIMEOUT)


def test_unsaved_question_edits_are_not_lost_silently(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    """Правка в редакторе не теряется молча: закрытие и переход спрашивают (P2)."""
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)

    page.click("#table-body tr[data-code='BRAND'] .question-cell")
    expect(page.locator("#question-editor")).to_be_visible(timeout=UI_TIMEOUT)
    page.fill("#question-label", "Подпись, которую не сохранили")

    # Отказ оставляет редактор открытым и ввод на месте.
    page.once("dialog", lambda dialog: dialog.dismiss())
    page.click("#close-editor")
    expect(page.locator("#question-editor")).to_be_visible()
    expect(page.locator("#question-label")).to_have_value("Подпись, которую не сохранили")

    # Переход к другому вопросу спрашивает так же.
    page.once("dialog", lambda dialog: dialog.dismiss())
    page.click("#table-body tr[data-code='SEX'] .question-cell")
    expect(page.locator("#question-label")).to_have_value("Подпись, которую не сохранили")

    # Согласие закрывает без сохранения.
    page.once("dialog", lambda dialog: dialog.accept())
    page.click("#close-editor")
    expect(page.locator("#question-editor")).to_be_hidden(timeout=UI_TIMEOUT)
    expect(page.locator("#table-body tr[data-code='BRAND']")).not_to_contain_text(
        "Подпись, которую не сохранили"
    )

    # Открытый без правок редактор закрывается без вопроса.
    page.click("#table-body tr[data-code='SEX'] .question-cell")
    page.click("#close-editor")
    expect(page.locator("#question-editor")).to_be_hidden(timeout=UI_TIMEOUT)


def test_revision_conflict_is_resolved_without_losing_input(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    """409 из-за правки в другом окне: диалог, повтор поверх или перезагрузка (GAP-024)."""
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)
    project_id = page.url.split("#/projects/")[1].split("/")[0]

    def change_elsewhere(minimum_base: int) -> None:
        revision = page.evaluate("currentProject.configuration.revision")
        response = page.request.put(
            f"{live_server}/api/projects/{project_id}/report-settings",
            data={"minimum_base": minimum_base},
            headers={"If-Match": str(revision)},
        )
        assert response.ok

    page.click("#table-body tr[data-code='BRAND'] .question-cell")
    expect(page.locator("#question-editor")).to_be_visible(timeout=UI_TIMEOUT)
    page.fill("#question-label", "Марка после конфликта")
    change_elsewhere(40)
    page.click("#save-question")
    dialog = page.locator("#conflict-dialog")
    expect(dialog).to_be_visible(timeout=UI_TIMEOUT)
    expect(page.locator("#conflict-sections")).to_contain_text("настройки отчёта")
    page.click("#conflict-retry")
    expect(page.locator("#toast-container")).to_contain_text(
        "Настройки вопроса сохранены", timeout=UI_TIMEOUT
    )
    expect(page.locator("#table-body tr[data-code='BRAND']")).to_contain_text(
        "Марка после конфликта"
    )

    page.click("#table-body tr[data-code='SEX'] .question-cell")
    expect(page.locator("#question-editor")).to_be_visible(timeout=UI_TIMEOUT)
    page.fill("#question-label", "Пол, ввод не теряется")
    change_elsewhere(50)
    page.click("#save-question")
    expect(dialog).to_be_visible(timeout=UI_TIMEOUT)
    page.click("#conflict-reload")
    expect(page.locator("#editor-error")).to_contain_text("перезагружен", timeout=UI_TIMEOUT)
    expect(page.locator("#question-label")).to_have_value("Пол, ввод не теряется")
    assert page.evaluate("currentProject.configuration.report_settings.minimum_base") == 50


def test_own_simultaneous_writes_do_not_raise_a_conflict(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    """Две записи одной вкладки разом несут одну ревизию, и вторая получает 409.
    В разные разделы — повтор без диалога «другого окна»: так отложенное
    сохранение «Таблиц» сталкивалось с «Сохранить» вопроса. В один раздел —
    диалог, как раньше: настройки отчёта шлются целиком, и молчаливый повтор
    вернул бы прежнее значение."""
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)
    before = page.evaluate("currentProject.configuration.revision")
    # Диалог конфликта ждал бы щелчка вечно, поэтому ожидание ограничено.
    simultaneous = """async writes => {
        const send = ([path, method, body]) => api(
            `/api/projects/${currentProject.id}/${path}`,
            { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) },
        );
        const timeout = new Promise(resolve => setTimeout(() => resolve(null), 10000));
        const saved = await Promise.race([Promise.all(writes.map(send)), timeout]);
        return saved && saved.map(project => project.configuration.revision);
    }"""

    after = page.evaluate(
        simultaneous,
        [["tables/reports", "POST", {}], ["questions/BRAND", "PATCH", {"label": "Марка разом"}]],
    )
    expect(page.locator("#conflict-dialog")).to_be_hidden()
    assert after is not None and sorted(after) == [before + 1, before + 2]

    page.evaluate(
        f"""() => {{ void ({simultaneous})([
            ["report-settings", "PUT", {{ minimum_base: 40 }}],
            ["report-settings", "PUT", {{ minimum_base: 50 }}],
        ]); }}"""
    )
    expect(page.locator("#conflict-dialog")).to_be_visible(timeout=UI_TIMEOUT)
    expect(page.locator("#conflict-sections")).to_contain_text("настройки отчёта")
    page.click("#conflict-cancel")


def test_change_is_undone_with_the_button_and_ctrl_z(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    """Видимые кнопки и горячие клавиши используют одну историю (UX-03)."""
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)
    undo = page.locator("#undo-change")
    redo = page.locator("#redo-change")
    expect(undo).to_be_visible(timeout=UI_TIMEOUT)
    expect(redo).to_be_visible(timeout=UI_TIMEOUT)
    expect(undo).to_be_disabled(timeout=UI_TIMEOUT)

    row = page.locator("#table-body tr[data-code='BRAND']")
    row.locator(".question-cell").click()
    expect(page.locator("#question-editor")).to_be_visible(timeout=UI_TIMEOUT)
    page.fill("#question-label", "Марка, которую отменят")
    page.click("#save-question")
    expect(row).to_contain_text("Марка, которую отменят", timeout=UI_TIMEOUT)
    expect(undo).to_be_enabled(timeout=UI_TIMEOUT)
    expect(undo).to_have_attribute("title", re.compile("структура вопросов"))

    undo.click()
    expect(row).to_contain_text("Какой маркой пользуетесь", timeout=UI_TIMEOUT)
    expect(redo).to_be_enabled(timeout=UI_TIMEOUT)
    redo.click()
    expect(row).to_contain_text("Марка, которую отменят", timeout=UI_TIMEOUT)
    expect(undo).to_be_enabled(timeout=UI_TIMEOUT)

    page.locator("body").click(position={"x": 5, "y": 5})
    page.keyboard.press("Control+Z")
    expect(row).to_contain_text("Какой маркой пользуетесь", timeout=UI_TIMEOUT)
    expect(redo).to_be_enabled(timeout=UI_TIMEOUT)

    page.keyboard.press("Control+Shift+Z")
    expect(row).to_contain_text("Марка, которую отменят", timeout=UI_TIMEOUT)
    page.keyboard.press("Control+Z")
    expect(row).to_contain_text("Какой маркой пользуетесь", timeout=UI_TIMEOUT)


def test_structure_is_usable_from_the_keyboard(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    """Вопрос открывается и переставляется без мыши, фокус не теряется (GAP-027, 028)."""
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)

    title = page.locator("#table-body tr[data-code='BRAND'] .q-title")
    title.focus()
    page.keyboard.press("Enter")
    editor = page.locator("#question-editor")
    expect(editor).to_be_visible(timeout=UI_TIMEOUT)
    expect(editor.locator(":focus")).to_have_count(1, timeout=UI_TIMEOUT)

    page.keyboard.press("Escape")
    expect(editor).to_be_hidden(timeout=UI_TIMEOUT)
    expect(page.locator("#table-body tr[data-code='BRAND'] .q-title")).to_be_focused()

    codes = page.locator("#table-body tr[data-code]")
    before = codes.evaluate_all("rows => rows.map(row => row.dataset.code)")
    page.locator("#table-body [data-drag-code='SEX']").focus()
    page.keyboard.press("ArrowDown")
    expect(page.locator("#toast-container")).to_contain_text("Порядок", timeout=UI_TIMEOUT)
    after = codes.evaluate_all("rows => rows.map(row => row.dataset.code)")
    position = before.index("SEX")
    assert after[position + 1] == "SEX" and after[position] == before[position + 1]
    expect(page.locator("#table-body [data-drag-code='SEX']")).to_be_focused()


@pytest.mark.parametrize("download_id", ["download-report", "download-statistics"])
@pytest.mark.parametrize("change", ["book", "project", "revision_elsewhere"])
def test_export_does_not_build_a_different_report_after_preflight(
    page: Page, live_server: str, tmp_path: Path, download_id: str, change: str,
) -> None:
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)
    _open_view(page, "reports")
    project_id = page.url.split("#/projects/")[1].split("/")[0]
    project_url = f"{live_server}/api/projects/{project_id}"
    if change == "book":
        page.click("#book-switch")
        page.click('[data-book-action="new"]')
        expect(page.locator("#book-name")).to_have_text("Отчёт 2")
        page.locator("#book-list .bld-report-item").first.click()
        expect(page.locator("#book-name")).to_have_text("Отчёт")
        page.keyboard.press("Escape")
    elif change == "project":
        other = page.request.post(f"{live_server}/api/projects", multipart={
            "name": "Другой проект",
            "file": {"name": source.name, "mimeType": "application/octet-stream",
                     "buffer": source.read_bytes()},
        })
        assert other.ok, other.text()
        other_id = other.json()["id"]

    preflight_done: list[tuple[Route, APIResponse]] = []

    def hold_preflight(route: Route) -> None:
        preflight_done.append((route, route.fetch()))

    page.route(re.compile(r"/reports/preflight(?:\?|$)"), hold_preflight)
    prepare_requests: list[str] = []
    page.on("request", lambda request: prepare_requests.append(request.url)
            if "/reports/prepare" in request.url else None)
    downloads: list[str] = []
    page.on("download", lambda download: downloads.append(download.suggested_filename))
    page.click("#export-toggle")
    with page.expect_response(
        lambda response: "/reports/preflight" in response.url,
        timeout=UI_TIMEOUT,
    ) as checked:
        page.click(f"#{download_id}")
        expect(page.locator("#report-status")).to_have_text("Книга «Отчёт»: проверяем настройки…")
        deadline = time.monotonic() + UI_TIMEOUT / 1000
        while not preflight_done and time.monotonic() < deadline:
            page.wait_for_timeout(25)
        assert preflight_done, "Сервер не ответил на предпроверку"
        if change == "book":
            page.click("#book-switch")
            page.locator("#book-list .bld-report-item").last.click()
            expect(page.locator("#book-name")).to_have_text("Отчёт 2")
        elif change == "project":
            page.evaluate("id => { location.hash = `#/projects/${id}/reports/setup`; }", other_id)
            expect(page.locator("#project-name")).to_have_text("Другой проект")
        else:
            changed = page.request.put(f"{project_url}/report-settings", data={"minimum_base": 42})
            assert changed.ok, changed.text()
        route, original = preflight_done.pop()
        assert original.ok, original.text()
        route.fulfill(response=original)
    assert checked.value.ok

    if change == "project":
        expect(page.locator("#toast-container")).to_contain_text("перехода в другой проект")
    else:
        expect(page.locator("#report-status")).to_contain_text("Книга «Отчёт»: Книга или настройки")
    assert not downloads
    assert len(prepare_requests) == (1 if change == "revision_elsewhere" else 0)
    assert page.request.get(f"{project_url}/reports/history").json()["runs"] == []


def test_preview_invalidates_its_table_and_discards_late_responses(
    page: Page, live_server: str, tmp_path: Path,
) -> None:
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)
    _open_view(page, "reports")
    _open_report_tab(page, "preview")
    question = page.locator("#report-preview-question")
    sheet = page.locator("#report-preview-sheet")
    button = page.locator("[data-report-preview]")
    result = page.locator("#report-preview-result")

    question.select_option("BRAND")
    button.click()
    expect(result.locator("table")).to_contain_text("BRAND")
    question.select_option("SCORE")
    expect(result.locator("table")).to_have_count(0)
    expect(button).to_have_text("Обновить предпросмотр")
    button.click()
    expect(result.locator("table")).to_contain_text("SCORE")
    sheet.select_option("filter")
    expect(result.locator("table")).to_have_count(0)

    held: list[tuple[Route, APIResponse]] = []

    def hold_old_question(route: Route) -> None:
        if route.request.post_data_json["questions"] == ["SCORE"]:
            held.append((route, route.fetch()))
        else:
            route.continue_()

    page.route("**/tables/preview", hold_old_question)
    with page.expect_request("**/tables/preview"):
        button.click()
    expect(button).to_be_disabled()
    question.select_option("BRAND")
    expect(button).to_be_enabled()
    button.click()
    expect(result.locator("table")).to_contain_text("BRAND")
    old_route, old_response = held.pop()
    with page.expect_response(
        lambda response: (
            response.url.endswith("/tables/preview")
            and response.request.post_data_json["questions"] == ["SCORE"]
        ),
    ) as late:
        old_route.fulfill(response=old_response)
    assert late.value.finished() is None
    # Две отрисовки пропускают обработку завершившегося fetch браузером.
    page.evaluate(
        "() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))"
    )
    expect(result.locator("table")).to_contain_text("BRAND")
    expect(result.locator("table")).not_to_contain_text("SCORE")
    expect(button).to_be_enabled()


def test_report_build_is_picked_up_after_reload(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    """Сборка, начатая до перезагрузки, досматривается и предлагает файлы (P2)."""
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)
    project_id = page.url.split("#/projects/")[1].split("/")[0]
    revision = page.evaluate("currentProject.configuration.revision")
    started = page.request.post(
        f"{live_server}/api/projects/{project_id}/reports/prepare",
        headers={"If-Match": str(revision)},
    )
    assert started.ok, started.text()
    job = started.json()["job_id"]
    page.evaluate(
        "([project, job]) => sessionStorage.setItem("
        "'sav-analytics:report-job', JSON.stringify({ project, job }))",
        [project_id, job],
    )
    page.reload()
    status = page.locator("#report-status")
    expect(status).to_contain_text("готов", timeout=REPORT_TIMEOUT)
    expect(status.locator("a.report-ready-link")).to_have_count(2)
    assert page.evaluate("sessionStorage.getItem('sav-analytics:report-job')") is None

    page.evaluate(
        "([project]) => sessionStorage.setItem('sav-analytics:report-job',"
        " JSON.stringify({ project, job: '00000000-0000-0000-0000-000000000000' }))",
        [project_id],
    )
    page.reload()
    expect(status).to_contain_text("не найдена", timeout=UI_TIMEOUT)


def test_sections_have_no_serious_accessibility_violations(
    browser: Browser, live_server: str, tmp_path: Path
) -> None:
    """axe-core по всем разделам и открытому редактору: без serious и critical (P2)."""
    from axe_playwright_python.sync_playwright import Axe

    # axe-core внедряется в страницу через evaluate, а строгая CSP (P4)
    # запрещает выполнять строки как код. Обходим её только здесь.
    context = browser.new_context(bypass_csp=True)
    page = context.new_page()
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)
    axe = Axe()
    problems = []

    def check(where: str) -> None:
        # Панели въезжают с анимацией прозрачности: до её конца axe видит
        # полупрозрачный текст и ложно жалуется на контраст. Раздел может
        # дорисоваться после ответа сервера и только тогда начать анимацию,
        # поэтому сначала ждём, пока затихнет сеть.
        page.wait_for_load_state("networkidle")
        page.wait_for_function(
            "document.getAnimations().every(item => item.playState !== 'running')"
        )
        for violation in axe.run(page).response["violations"]:
            if violation["impact"] in {"serious", "critical"}:
                targets = [node["target"][0] for node in violation["nodes"][:3]]
                problems.append(f"{where}: {violation['id']} {targets}")

    for view in ("data", "tables", "analysis", "text", "reports"):
        _open_view(page, view)
        expect(page.locator(f".tabs button[data-view='{view}']")).to_have_attribute(
            "aria-current", "page", timeout=UI_TIMEOUT
        )
        page.wait_for_timeout(300)
        check(view)
    _open_view(page, "data")
    page.click("#table-body tr[data-code='BRAND'] .question-cell")
    expect(page.locator("#question-editor")).to_be_visible(timeout=UI_TIMEOUT)
    check("question editor")

    assert not problems, "; ".join(problems)


def test_several_questions_are_excluded_at_once(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)

    # Отмеченный вопрос переводит список в режим выбора: редактор справа закрывается.
    page.click("#new-variable")
    expect(page.locator("#recode-editor")).to_be_visible(timeout=UI_TIMEOUT)
    page.check("#table-body tr[data-code='BRAND'] .select-question")
    expect(page.locator("#recode-editor")).to_be_hidden()
    page.check("#table-body tr[data-code='SEX'] .select-question")
    expect(page.locator("#bulk-bar")).to_be_visible()
    expect(page.locator("#bulk-count")).to_have_text("Выбрано: 2")
    # Флажок не открывает карточку вопроса.
    expect(page.locator("#question-editor")).to_be_hidden()

    page.click('#bulk-bar [data-bulk="exclude"]')
    for code in ("BRAND", "SEX"):
        expect(page.locator(f"#table-body tr[data-code='{code}'] .status")).to_have_text(
            "Исключён", timeout=UI_TIMEOUT
        )

    page.select_option("#bulk-type", "open_text")
    for code in ("BRAND", "SEX"):
        expect(
            page.locator(f"#table-body tr[data-code='{code}'] .type-icon")
        ).to_have_attribute("aria-label", "Открытый текст", timeout=UI_TIMEOUT)
    page.click('#bulk-bar [data-bulk="undo"]')
    expect(
        page.locator("#table-body tr[data-code='SEX'] .type-icon")
    ).not_to_have_attribute("aria-label", "Открытый текст", timeout=UI_TIMEOUT)
    expect(page.locator("#bulk-undo")).to_be_hidden()

    page.check("#select-all-questions")
    expect(page.locator("#bulk-count")).to_have_text("Выбрано: 5")
    page.click('#bulk-bar [data-bulk="clear"]')
    expect(page.locator("#bulk-bar")).to_be_hidden()


def test_question_selection_cell_and_shift_range(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    """UX-05/06: ячейка, Shift в обе стороны, снятие диапазона и Space."""
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)
    rows = page.locator("#table-body tr[data-code]")
    codes = rows.evaluate_all("rows => rows.map(row => row.dataset.code)")
    cells = page.locator("#table-body .select-cell")
    boxes = page.locator("#table-body .select-question")
    header = page.locator("#select-all-questions")

    # У края ячейки нет checkbox: щелчок всё равно выбирает вопрос.
    cells.nth(1).click(position={"x": 3, "y": 3})
    expect(boxes.nth(1)).to_be_checked()
    expect(page.locator("#question-editor")).to_be_hidden()
    expect(header).to_have_js_property("indeterminate", True)
    cells.nth(4).click(position={"x": 3, "y": 3}, modifiers=["Shift"])
    assert page.evaluate("window.getSelection().isCollapsed")
    for index in range(1, 5):
        expect(boxes.nth(index)).to_be_checked()
    expect(boxes.nth(0)).not_to_be_checked()
    expect(page.locator("#bulk-count")).to_have_text("Выбрано: 4")

    # Shift по уже выбранной строке снимает весь диапазон от якоря.
    boxes.nth(3).click(modifiers=["Shift"])
    for index in range(1, 4):
        expect(boxes.nth(index)).not_to_be_checked()
    expect(boxes.nth(4)).to_be_checked()
    page.click('#bulk-bar [data-bulk="clear"]')
    boxes.nth(4).click()
    boxes.nth(1).click(modifiers=["Shift"])
    expect(page.locator("#bulk-count")).to_have_text("Выбрано: 4")
    page.click('#bulk-bar [data-bulk="clear"]')

    # Нативная клавиатура не вызывает второе переключение.
    boxes.nth(0).focus()
    boxes.nth(0).press("Space")
    expect(boxes.nth(0)).to_be_checked()
    expect(page.locator("#bulk-count")).to_have_text("Выбрано: 1")
    boxes.nth(0).press("Space")
    expect(boxes.nth(0)).not_to_be_checked()
    expect(page.locator("#bulk-bar")).to_be_hidden()
    page.locator(f"tr[data-code='{codes[0]}'] .question-cell").click()
    expect(page.locator("#question-editor")).to_be_visible()


def test_shift_selection_uses_only_filtered_rows(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    """Поиск не должен добавлять в массовое действие скрытые строки."""
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)
    page.fill("#structure-search", "S")
    rows = page.locator("#table-body tr[data-code]")
    expect(rows).to_have_count(2)
    boxes = rows.locator(".select-question")
    boxes.nth(0).click()
    expect(page.locator("#select-all-questions")).to_have_js_property("indeterminate", True)
    boxes.nth(1).click(modifiers=["Shift"])
    expect(page.locator("#bulk-count")).to_have_text("Выбрано: 2")
    expect(page.locator("#select-all-questions")).to_be_checked()
    page.locator("#table-head .select-cell").click(position={"x": 3, "y": 3})
    expect(page.locator("#bulk-bar")).to_be_hidden()
    page.click("#structure-search-clear")
    expect(rows).to_have_count(5)
    expect(page.locator("#table-body .select-question:checked")).to_have_count(0)


def test_hidden_selection_is_counted_and_select_all_changes_visible_rows(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    """Строка, исчезнувшая после правки статуса, не теряется молча."""
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)
    page.click("#summary .menu-toggle")
    page.click('#summary [data-status-filter="ready"]')
    boxes = page.locator("#table-body .select-question")
    expect(boxes).to_have_count(3)
    boxes.first.click()
    page.click('#bulk-bar [data-bulk="exclude"]')
    expect(boxes).to_have_count(2, timeout=UI_TIMEOUT)
    expect(page.locator("#bulk-count")).to_have_text("Выбрано: 1 (скрыто: 1)")
    page.check("#select-all-questions")
    expect(page.locator("#bulk-count")).to_have_text("Выбрано: 3 (скрыто: 1)")
    page.uncheck("#select-all-questions")
    expect(page.locator("#bulk-count")).to_have_text("Выбрано: 1 (скрыто: 1)")
    page.click('#bulk-bar [data-bulk="clear"]')
    expect(page.locator("#bulk-bar")).to_be_hidden()


def test_separate_questions_are_grouped_and_split_back(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    """Ручная сборка группы (PQ.9): слоты без общего префикса — в один вопрос."""
    source = tmp_path / "slots.sav"
    brands = {1: "Альфа", 2: "Бета", 3: "Гамма"}
    pyreadstat.write_sav(
        pd.DataFrame({"FIRST": [1, 2, 1, 3, 2, 1], "SECOND": [2, 3, 3, 1, 1, 2]}),
        source,
        column_labels={"FIRST": "Марки: первая", "SECOND": "Марки: вторая"},
        variable_value_labels={"FIRST": brands, "SECOND": brands},
        variable_measure={"FIRST": "nominal", "SECOND": "nominal"},
    )
    _open_project(page, live_server, source)

    page.check("#table-body tr[data-code='FIRST'] .select-question")
    page.check("#table-body tr[data-code='SECOND'] .select-question")
    page.select_option("#bulk-group", "multiple_choice_categorical")
    expect(page.locator("#toast-container")).to_contain_text("собраны в", timeout=UI_TIMEOUT)
    expect(page.locator("#table-body tr[data-code='FIRST']")).to_have_count(0)

    group = page.locator("#table-body tr", has_text="Марки").first
    group.locator(".question-cell").click()
    expect(page.locator("#question-members")).to_contain_text(
        "Состав блока · 2", timeout=UI_TIMEOUT
    )

    page.once("dialog", lambda dialog: dialog.accept())
    page.click("#question-members [data-ungroup]")
    expect(page.locator("#table-body tr[data-code='FIRST']")).to_have_count(1, timeout=UI_TIMEOUT)
    expect(page.locator("#table-body tr[data-code='SECOND']")).to_have_count(1)


@pytest.mark.parametrize("encoding", ["rank_per_item", "item_per_rank"])
def test_ranking_group_preview_and_saved_settings(
    page: Page, live_server: str, tmp_path: Path, encoding: str
) -> None:
    from tests.test_ranking import SOURCES, write_ranking

    source = tmp_path / "ranks.sav"
    write_ranking(source, encoding)
    _open_project(page, live_server, source)
    for code in SOURCES:
        page.check(f"#table-body tr[data-code='{code}'] .select-question")
    page.select_option("#bulk-group", f"ranking:{encoding}")
    expect(page.locator("#toast-container")).to_contain_text("собраны в", timeout=UI_TIMEOUT)
    page.locator("#table-body tr[data-code='ALPHA_grp'] .question-cell").click()
    expect(page.locator("#ranking-encoding")).to_have_value(encoding)
    expect(page.locator("#preview-content")).to_contain_text("Альфа", timeout=UI_TIMEOUT)

    page.click("#close-editor")
    _open_view(page, "tables")
    page.check('#bld-rows-tree .bld-check[data-code="ALPHA_grp"]')
    page.keyboard.press("Escape")
    table = page.locator("#bld-grid-wrap table.bld-grid")
    expect(table).to_contain_text("Средний ранг", timeout=UI_TIMEOUT)
    first_rank = table.locator("tbody tr", has_text="Место 1").first
    expect(first_rank.locator("td.bld-val").first).to_have_text("40")
    page.screenshot(path=str(tmp_path / "ranking-table.png"), full_page=True)

    _open_view(page, "data")
    page.locator("#table-body tr[data-code='ALPHA_grp'] .question-cell").click()
    expect(page.locator("#preview-content .base-line")).to_contain_text("Валидная база 4")
    page.locator("#preview-content details").first.click()
    expect(page.locator("#preview-content details").first).to_contain_text("Место 1")
    page.fill("#question-label", "Строгое ранжирование")
    page.click("#save-question")
    expect(page.locator("#table-body tr[data-code='ALPHA_grp']")).to_contain_text(
        "Строгое ранжирование", timeout=UI_TIMEOUT
    )
    page.reload()
    expect(page.locator("#table-body tr[data-code='ALPHA_grp']")).to_be_visible(timeout=UI_TIMEOUT)
    page.locator("#table-body tr[data-code='ALPHA_grp'] .question-cell").click()
    expect(page.locator("#ranking-encoding")).to_have_value(encoding)
    expect(page.locator("#preview-content")).to_contain_text("Альфа", timeout=UI_TIMEOUT)


def test_csv_upload_opens_a_project(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    source = tmp_path / "survey.csv"
    source.write_bytes("Пол;Оценка\nМужчина;4\nЖенщина;5\nЖенщина;3\n".encode("utf-8-sig"))
    page.goto(live_server)
    expect(page.locator("#start")).to_be_visible(timeout=UI_TIMEOUT)
    page.set_input_files("#file", str(source))
    page.click("#submit")
    expect(page.locator("#workspace")).to_be_visible(timeout=UI_TIMEOUT)
    expect(page.locator("#table-body")).to_contain_text("Пол", timeout=UI_TIMEOUT)


def test_formula_is_checked_saved_and_opened_as_a_question(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)

    page.click("#new-variable")
    page.click("#recode-editor [data-variable-kind='formula']")
    expect(page.locator("#formula-editor")).to_be_visible(timeout=UI_TIMEOUT)
    page.fill("#formula-name", "DOUBLE")
    page.fill("#formula-label", "Двойная оценка")
    page.fill("#formula-expression", "NOPE * 2")
    page.click("#check-formula")
    expect(page.locator("#formula-preview")).to_contain_text("NOPE", timeout=UI_TIMEOUT)

    page.fill("#formula-expression", "")
    page.locator("#formula-variables button").first.click()
    page.locator("#formula-expression").press("End")
    page.locator("#formula-expression").type(" * 2")
    page.click("#check-formula")
    expect(page.locator("#formula-preview")).to_contain_text("Посчитано", timeout=UI_TIMEOUT)

    page.click("#save-formula")
    expect(page.locator("#question-editor")).to_be_visible(timeout=UI_TIMEOUT)
    expect(page.locator("#question-formula")).to_contain_text("* 2")
    expect(page.locator("#table-body tr[data-code='DOUBLE']")).to_be_visible()

    page.click("#question-formula [data-open-formula]")
    expect(page.locator("#formula-editor")).to_be_visible(timeout=UI_TIMEOUT)
    expect(page.locator("#formula-name")).to_have_js_property("readOnly", True)


def test_banner_category_can_be_hidden_and_renamed(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)
    _open_view(page, "reports")

    page.click('[data-block="banner"] [data-new="banner"]')
    expect(page.locator("#banner-editor")).to_be_visible(timeout=UI_TIMEOUT)
    page.fill("#banner-name", "Пол")
    _choose_banner_source(page, 0, "SEX")
    page.locator("#banner-block-list .banner-categories summary").first.click()
    rows = page.locator("#banner-block-list .banner-category")
    expect(rows).to_have_count(2, timeout=UI_TIMEOUT)
    rows.nth(0).locator(".banner-category-shown").uncheck()
    rows.nth(1).locator(".banner-category-label").fill("Женщины")
    page.click("#save-banner")
    expect(page.locator("#banner-preview")).to_contain_text("Женщины", timeout=UI_TIMEOUT)
    expect(page.locator("#banner-preview")).not_to_contain_text("Мужчина")
    expect(page.locator("#banner-preview-count")).to_have_text("2 колонки")



def test_banner_categories_are_merged_into_one_column(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    """Категории с одной группой выводятся одной колонкой — без перекодировки (PQ.5)."""
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)
    _open_view(page, "reports")

    page.click('[data-block="banner"] [data-new="banner"]')
    expect(page.locator("#banner-editor")).to_be_visible(timeout=UI_TIMEOUT)
    page.fill("#banner-name", "Марка")
    _choose_banner_source(page, 0, "BRAND")
    page.locator("#banner-block-list .banner-categories summary").first.click()
    rows = page.locator("#banner-block-list .banner-category")
    expect(rows).to_have_count(2, timeout=UI_TIMEOUT)
    rows.nth(0).locator(".banner-category-group").fill("Любая марка")
    rows.nth(1).locator(".banner-category-group").fill("Любая марка")
    page.click("#save-banner")
    expect(page.locator("#banner-preview")).to_contain_text("Любая марка", timeout=UI_TIMEOUT)
    expect(page.locator("#banner-preview")).not_to_contain_text("Первая")
    expect(page.locator("#banner-preview-count")).to_have_text("2 колонки")


def test_long_variable_list_is_searched_by_code_and_label(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    """Поиск по коду и подписи находится внутри списка переменных (GAP-018)."""
    source = tmp_path / "wide.sav"
    size = 60
    frame = pd.DataFrame(
        {f"Q{index:02d}": [1 + (row + index) % 2 for row in range(size)] for index in range(1, 16)}
    )
    pyreadstat.write_sav(
        frame,
        source,
        column_labels={f"Q{index:02d}": f"Вопрос номер {index}" for index in range(1, 16)}
        | {"Q07": "Любимый напиток"},
        variable_value_labels={
            f"Q{index:02d}": {1: "Да", 2: "Нет"} for index in range(1, 16)
        },
        variable_measure={f"Q{index:02d}": "nominal" for index in range(1, 16)},
    )
    _open_project(page, live_server, source)
    _open_view(page, "reports")
    page.click('[data-block="banner"] [data-new="banner"]')
    expect(page.locator("#banner-editor")).to_be_visible(timeout=UI_TIMEOUT)

    trigger = page.locator("#banner-editor .variable-select-trigger").first
    search = page.locator("#banner-editor .variable-select-search").first
    expect(search).to_be_hidden()
    trigger.press("ArrowDown")
    expect(search).to_be_visible(timeout=UI_TIMEOUT)
    expect(search).to_be_focused()
    search.fill("напиток")
    visible = page.locator("#banner-editor .variable-select-options button:visible")
    expect(visible).to_have_count(1)
    search.press("Enter")
    expect(trigger).to_contain_text("Q07")
    expect(trigger).to_be_focused()
    trigger.click()
    expect(search).to_have_value("")
    expect(visible).to_have_count(15)
    assert visible.first.locator("..").evaluate("el => el.scrollHeight > el.clientHeight")
    search.fill("Q03")
    expect(visible).to_have_count(1)
    expect(visible).to_contain_text("Q03")
    search.press("Escape")
    expect(search).to_be_hidden()
    expect(trigger).to_contain_text("Q07")


def test_banner_preview_uses_nested_draft_without_saving(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)
    _open_view(page, "reports")
    page.click('[data-block="banner"] [data-new="banner"]')
    _choose_banner_source(page, 0, "SEX")
    page.click("#save-banner")
    expect(page.locator("#banner-preview-count")).to_have_text("3 колонки", timeout=UI_TIMEOUT)

    project_id = page.url.split("#/projects/")[1].split("/")[0]
    base = f"{live_server}/api/projects/{project_id}"
    saved = page.request.get(base).json()["configuration"]
    field = page.locator("#banner-block-list .banner-source-field").nth(1)
    # Enter the query before the asynchronous popover toggle event is delivered.
    field.evaluate("""el => {
      const menu = el.querySelector(".variable-select-popover");
      menu.showPopover({source: el.querySelector(".variable-select-trigger")});
      const search = menu.querySelector("input");
      search.value = "BRAND";
      search.dispatchEvent(new Event("input", {bubbles: true}));
    }""")
    expect(field.locator(".variable-select-trigger")).to_have_attribute("aria-expanded", "true")
    expect(field.locator('input[type="search"]')).to_have_value("BRAND")
    option = field.locator(".variable-select-options button:visible")
    expect(option).to_have_count(1)
    option.click()
    expect(page.locator("#banner-preview-count")).to_be_empty()
    page.click("#refresh-banner-preview")
    expect(page.locator("#banner-preview-count")).to_have_text("5 колонок", timeout=UI_TIMEOUT)
    columns = page.locator("#banner-preview .col-line")
    expect(columns.last).to_be_in_viewport()
    expect(columns).to_have_text([
        "TotalБаза 240", "Мужчина → ПерваяБаза 80", "Мужчина → ВтораяБаза 40",
        "Женщина → ПерваяБаза 80", "Женщина → ВтораяБаза 40",
    ])
    after_preview = page.request.get(base).json()["configuration"]
    assert after_preview["revision"] == saved["revision"]
    assert after_preview["banners"] == saved["banners"]

    page.locator("#banner-editor .variable-select-trigger").nth(1).click()
    search = page.locator("#banner-editor .variable-select-search").nth(1)
    expect(search).to_be_focused()
    search.press("Escape")

    page.click("#save-banner")
    expect(page.locator("#banner-unsaved-warning")).to_be_hidden(timeout=UI_TIMEOUT)
    expect(page.locator("#banner-preview-count")).to_have_text("5 колонок", timeout=UI_TIMEOUT)
    banner_id = saved["banners"][0]["id"]
    stored = page.request.get(f"{base}/banners/{banner_id}/preview").json()["columns"]
    assert [(column["path"], column["base"]) for column in stored] == [
        (["Total"], 240), (["Мужчина", "Первая"], 80), (["Мужчина", "Вторая"], 40),
        (["Женщина", "Первая"], 80), (["Женщина", "Вторая"], 40),
    ]


def test_derived_sav_downloads_from_the_export_menu(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)

    target = _download_artifact(page, "#download-derived-sav", tmp_path / "derived.sav")

    _, meta = pyreadstat.read_sav(target, metadataonly=True)
    assert meta.column_names == ["ID", "SEX", "AGE", "BRAND", "SCORE"]


def test_ranges_are_suggested_from_the_data(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)

    page.click("#table-body tr[data-code='AGE'] .question-cell")
    page.locator("#question-recodings [data-new-recoding]").click()
    expect(page.locator("#recode-editor")).to_be_visible(timeout=UI_TIMEOUT)
    page.select_option("#range-method", "quantiles")
    page.fill("#range-groups", "3")
    page.click("#suggest-ranges")
    expect(page.locator("#range-list .range-row")).to_have_count(3, timeout=UI_TIMEOUT)
    expect(page.locator("#range-suggest-note")).to_contain_text("Респондентов в группах")



def test_question_settings_are_copied_from_the_bulk_bar(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)

    page.check("#table-body tr[data-code='SEX'] .select-question")
    page.check("#table-body tr[data-code='BRAND'] .select-question")
    expect(page.locator("#bulk-copy option[value='SEX']")).to_have_count(1, timeout=UI_TIMEOUT)
    page.once("dialog", lambda dialog: dialog.accept())
    page.select_option("#bulk-copy", "SEX")
    expect(page.locator("#toast-container")).to_contain_text(
        "Настройки SEX перенесены", timeout=UI_TIMEOUT
    )


def test_selected_questions_move_as_a_block_and_the_move_can_be_undone(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)
    rows = page.locator("#table-body tr[data-code]")
    expect(rows).to_have_count(5, timeout=UI_TIMEOUT)
    original = [rows.nth(index).get_attribute("data-code") for index in range(5)]

    page.check("#table-body tr[data-code='BRAND'] .select-question")
    page.check("#table-body tr[data-code='SCORE'] .select-question")
    page.click('#bulk-bar [data-bulk="move-up"]')
    moved = [code for code in original if code not in {"BRAND", "SCORE"}]
    expected = original.copy()
    for code in ("BRAND", "SCORE"):
        index = expected.index(code)
        if index and expected[index - 1] not in {"BRAND", "SCORE"}:
            expected[index - 1], expected[index] = expected[index], expected[index - 1]
    expect(rows.nth(0)).to_have_attribute("data-code", expected[0], timeout=UI_TIMEOUT)
    expect(page.locator("#table-body tr[data-code]")).to_have_count(5)
    for index, code in enumerate(expected):
        expect(rows.nth(index)).to_have_attribute("data-code", code, timeout=UI_TIMEOUT)
    assert moved

    page.click('#bulk-bar [data-bulk="undo"]')
    for index, code in enumerate(original):
        expect(rows.nth(index)).to_have_attribute("data-code", code, timeout=UI_TIMEOUT)

    # «Собрать вместе» ставит выбранные подряд с места первого из них.
    assert page.evaluate(
        "shiftedQuestionOrder(['A', 'B', 'C', 'D', 'E'], new Set(['B', 'D']), 'gather')"
    ) == ["A", "B", "D", "C", "E"]
    assert page.evaluate(
        "shiftedQuestionOrder(['A', 'B', 'C'], new Set(['A']), 'move-up')"
    ) == ["A", "B", "C"]


def test_nested_block_accepts_q20_q36_multiple_groups(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    codes = [f"Q{n}" for n in range(20, 37) if n not in {26, 34}]
    names = [f"{code}_{item}" for code in codes for item in range(1, 24)]
    source = tmp_path / "multiple.sav"
    pyreadstat.write_sav(
        pd.DataFrame({name: [1, 0, 1, 0] for name in names}), source,
        column_labels={name: f"{name.split('_')[0]}: Пункт {name.split('_')[1]}" for name in names},
        variable_value_labels={name: {0: "Нет", 1: "Да"} for name in names},
    )
    _open_project(page, live_server, source)
    expect(page.locator("#table-body tr[data-code]")).to_have_count(15)
    page.check("#select-all-questions")
    page.select_option("#bulk-group", label="Аналитический блок вопросов")
    expect(page.locator("#nested-heading")).to_have_text("Аналитический блок вопросов")
    expect(page.locator("[data-nested-brand]")).to_have_count(15)
    assert all(page.locator("[data-nested-brand]").nth(i).input_value() for i in range(15))
    page.fill("#nested-title", "Блок Q20–Q36")
    page.click("#nested-save")
    expect(page.locator(".nested-block-heading")).to_contain_text("Блок Q20–Q36")
    expect(page.locator("#table-body tr[data-code]:visible")).to_have_count(0)
    expect(page.locator("[data-block-toggle]")).to_have_attribute("aria-expanded", "false")
    page.click("[data-block-toggle]")
    expect(page.locator("#table-body tr[data-code]:visible")).to_have_count(15)
    page.reload()
    expect(page.locator("#table-body tr[data-code]:visible")).to_have_count(0)
    assert page.locator(".nested-block-bar small").bounding_box()["width"] > 100
    assert page.locator(".nested-block-heading").bounding_box()["height"] < 80
    page.screenshot(path=str(tmp_path / "collapsed-data.png"))
    page.click("[data-analyze-block]")
    expect(page.locator(".bld-live .bld-qrow")).to_have_count(1, timeout=UI_TIMEOUT)
    expect(page.locator(".bld-live thead tr").nth(1).locator("th")).to_have_count(16)
    expect(page.locator(".bld-live tbody tr")).to_have_count(24)
    expect(page.locator("[data-block-codes]")).to_be_checked()
    page.screenshot(path=str(tmp_path / "consolidated-table.png"))
    page.click('.tabs button[data-view="data"]')
    page.click("[data-unnest]")
    expect(page.locator(".nested-block-heading")).to_have_count(0)
    page.click("#undo-change")
    expect(page.locator(".nested-block-heading")).to_have_count(1)
    project_id = page.url.split("#/projects/")[1].split("/")[0]
    saved = page.request.get(f"{live_server}/api/projects/{project_id}").json()
    questions = saved["configuration"]["questions"]
    assert len(questions) == 15
    assert all(q["question_type"] == "multiple_choice_dichotomy" for q in questions)
    assert sum(len(q["source_variables"]) for q in questions) == 345


def test_table_protocol_uses_consolidated_columns(page: Page, live_server: str) -> None:
    page.goto(live_server)
    result = page.evaluate("""() => {
      const table = {
        columns: [{ label: "Total" }],
        questions: [{
          columns: [{ label: "Total" }, { label: "Марка", letter: "A" }],
          rows: [{
            sheet_row: 42, label: "Знают марку",
            cells: [{ protocol: null }, { protocol: "База меньше минимума" }],
          }],
        }],
      };
      return [TableGrid.protocol(table, 42, 1), TableGrid.protocol(table, 42, 2)];
    }""")
    assert result == [
        {"rowLabel": "Знают марку", "column": {"label": "Марка", "letter": "A"},
         "text": "База меньше минимума"},
        None,
    ]


def test_incompatible_block_shows_reason_and_cannot_be_saved(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)
    for code in ("AGE", "SCORE"):
        page.check(f"tr[data-code='{code}'] .select-question")
    page.select_option("#bulk-group", "nested")
    expect(page.locator("#nested-dialog")).to_be_visible()
    expect(page.locator("#nested-status")).to_contain_text(
        "Объединение невозможно", timeout=UI_TIMEOUT
    )
    expect(page.locator("#nested-status")).to_contain_text("разные виды ответа")
    expect(page.locator("#nested-save")).to_be_disabled()
    page.click("#nested-cancel")
    expect(page.locator(".nested-block-heading")).to_have_count(0)


def test_drag_moves_selected_questions_in_one_undo_step(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    """UX-04: непоследовательный выбор переносится одним блоком и одним запросом."""
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)
    rows = page.locator("#table-body tr[data-code]")
    original = rows.evaluate_all("rows => rows.map(row => row.dataset.code)")
    for code in ("SEX", "BRAND"):
        page.check(f"#table-body tr[data-code='{code}'] .select-question")
    requests = []
    page.on("request", lambda request: requests.append(request)
            if request.method == "PUT" and request.url.endswith("/questions/order") else None)
    target = page.locator("#table-body tr[data-code='SCORE']")
    box = target.bounding_box()
    assert box is not None
    page.locator("[data-drag-code='SEX']").drag_to(
        target, target_position={"x": 100, "y": box["height"] - 3},
    )
    expected = [code for code in original if code not in {"SEX", "BRAND"}] + ["SEX", "BRAND"]
    expect(rows.last).to_have_attribute("data-code", "BRAND", timeout=UI_TIMEOUT)
    assert rows.evaluate_all("rows => rows.map(row => row.dataset.code)") == expected
    assert len(requests) == 1
    assert requests[0].post_data_json == {"codes": expected}
    expect(page.locator("#bulk-count")).to_have_text("Выбрано: 2")
    expect(page.locator(".question-drag-preview")).to_have_count(0)
    page.click("#undo-change")
    expect(rows.last).to_have_attribute("data-code", original[-1], timeout=UI_TIMEOUT)
    assert rows.evaluate_all("rows => rows.map(row => row.dataset.code)") == original
    page.reload()
    expect(rows.first).to_have_attribute("data-code", original[0], timeout=UI_TIMEOUT)


def test_drag_can_be_cancelled_and_is_disabled_during_search(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)
    rows = page.locator("#table-body tr[data-code]")
    original = rows.evaluate_all("rows => rows.map(row => row.dataset.code)")
    handle = page.locator("[data-drag-code='SEX']")
    start = handle.bounding_box()
    assert start is not None
    page.mouse.move(start["x"] + 10, start["y"] + 10)
    page.mouse.down()
    page.mouse.move(start["x"] + 50, start["y"] + 100, steps=8)
    expect(page.locator(".question-drag-preview")).to_be_visible()
    page.keyboard.press("Escape")
    page.mouse.up()
    expect(page.locator(".question-drop-slot")).to_have_count(0)
    expect(page.locator(".question-drag-preview")).to_have_count(0)
    assert rows.evaluate_all("rows => rows.map(row => row.dataset.code)") == original
    expect(page.locator("#undo-change")).to_be_disabled()

    # Отпускание за пределами списка также отменяет перенос.
    start = handle.bounding_box()
    assert start is not None
    page.mouse.move(start["x"] + 10, start["y"] + 10)
    page.mouse.down()
    page.mouse.move(start["x"] + 50, start["y"] + 60, steps=5)
    expect(page.locator(".question-drag-preview")).to_be_visible()
    page.mouse.move(10, 10, steps=5)
    page.mouse.up()
    expect(page.locator(".question-drop-slot")).to_have_count(0)
    assert rows.evaluate_all("rows => rows.map(row => row.dataset.code)") == original
    expect(page.locator("#undo-change")).to_be_disabled()

    page.fill("#structure-search", "S")
    expect(handle).to_have_attribute("draggable", "false")
    handle.drag_to(page.locator("#table-body tr[data-code='SCORE']"))
    expect(page.locator(".question-drag-preview")).to_have_count(0)
    page.click("#structure-search-clear")
    assert rows.evaluate_all("rows => rows.map(row => row.dataset.code)") == original


def test_drag_scrolls_the_list_and_saves_the_new_position(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    page.set_viewport_size({"width": 1280, "height": 700})
    source = tmp_path / "long.sav"
    names = [f"V{index:02d}X" for index in range(70)]
    pyreadstat.write_sav(
        pd.DataFrame({name: [1, 2, 1, 2] for name in names}), source,
        column_labels={name: f"Вопрос {index + 1}" for index, name in enumerate(names)},
        variable_value_labels={name: {1: "Да", 2: "Нет"} for name in names},
        variable_measure={name: "nominal" for name in names},
    )
    _open_project(page, live_server, source)
    pane = page.locator("#table-wrap").locator("..")
    edge = pane.bounding_box()
    handle = page.locator(f"[data-drag-code='{names[0]}']")
    start = handle.bounding_box()
    assert edge is not None and start is not None
    page.mouse.move(start["x"] + 10, start["y"] + 10)
    page.mouse.down()
    page.mouse.move(start["x"] + 40, edge["y"] + edge["height"] - 10, steps=12)
    page.wait_for_function("() => document.querySelector('.pane-content').scrollTop > 100")
    page.mouse.up()
    expect(page.locator("#toast-container")).to_contain_text("Порядок", timeout=UI_TIMEOUT)
    project_id = page.url.split("#/projects/")[1].split("/")[0]
    saved = page.request.get(f"{live_server}/api/projects/{project_id}").json()
    order = [question["code"] for question in saved["configuration"]["questions"]]
    assert order.index(names[0]) > 1
    assert set(order) == set(names)
    expect(page.locator(".question-drag-preview")).to_have_count(0)


def test_late_navigation_and_stale_revisions_leave_the_latest_project_open(
    page: Page, live_server: str, tmp_path: Path,
) -> None:
    from tests.test_sav_reader import write_fixture

    source = tmp_path / "navigation.sav"
    write_fixture(source)
    _open_project(page, live_server, source)
    result = page.evaluate("""async () => {
      const current = currentProject;
      const first = { ...current, id: "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa", name: "First" };
      const second = { ...current, id: "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb", name: "Second" };
      const pending = new Map();
      const fetchOriginal = window.fetch;
      window.fetch = (url, options) => {
        const id = String(url).split("/").at(-1);
        if (id !== first.id && id !== second.id) return fetchOriginal(url, options);
        return new Promise(resolve => pending.set(id, resolve));
      };
      try {
        history.pushState(null, "", `#/projects/${first.id}/data`);
        const requestA = applyRoute();
        history.pushState(null, "", `#/projects/${second.id}/data`);
        const requestB = applyRoute();
        pending.get(second.id)(new Response(JSON.stringify(second)));
        await requestB;
        pending.get(first.id)(new Response(JSON.stringify(first)));
        await requestA;
        const newer = { ...second, configuration: { ...second.configuration, revision: 10 } };
        ProjectState.accept(newer);
        ProjectState.accept(second);
        const latest = {
          id: currentProject.id, route: location.hash,
          revision: currentProject.configuration.revision,
        };
        const refresh = SavApp.refreshProject();
        await closeCurrentProject();
        pending.get(second.id)(new Response(JSON.stringify(newer)));
        await refresh;
        return { ...latest, stayedClosed: currentProject === null };
      } finally {
        window.fetch = fetchOriginal;
      }
    }""")
    assert result == {
        "id": "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
        "route": "#/projects/bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb/data",
        "revision": 10,
        "stayedClosed": True,
    }


def test_drag_server_rejection_restores_the_list(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)
    rows = page.locator("#table-body tr[data-code]")
    original = rows.evaluate_all("rows => rows.map(row => row.dataset.code)")
    page.route("**/questions/order", lambda route: route.fulfill(
        status=500, json={"detail": "Synthetic save failure"},
    ))
    errors = []

    def dismiss(dialog):
        errors.append(dialog.message)
        dialog.accept()

    page.on("dialog", dismiss)
    target = page.locator("#table-body tr[data-code='SCORE']")
    rect = target.bounding_box()
    assert rect is not None
    page.locator("[data-drag-code='SEX']").drag_to(
        target, target_position={"x": 100, "y": rect["height"] - 3},
    )
    expect(page.locator("#table-body")).not_to_have_attribute("aria-busy", "true")
    assert errors and "Synthetic save failure" in errors[0]
    assert rows.evaluate_all("rows => rows.map(row => row.dataset.code)") == original
    expect(page.locator(".question-drop-slot")).to_have_count(0)
    expect(page.locator("#undo-change")).to_be_disabled()


def test_drag_moves_a_matrix_without_changing_its_members(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    source = tmp_path / "matrix.sav"
    pyreadstat.write_sav(
        pd.DataFrame({"Q1_1": [1, 2, 3, 1], "Q1_2": [3, 2, 1, 3], "TAIL": [1, 2, 1, 2]}),
        source,
        column_labels={"Q1_1": "Оцените: скорость", "Q1_2": "Оцените: качество", "TAIL": "Итог"},
        variable_value_labels={name: {1: "Плохо", 2: "Средне", 3: "Хорошо"}
                               for name in ("Q1_1", "Q1_2", "TAIL")},
        variable_measure={"Q1_1": "ordinal", "Q1_2": "ordinal", "TAIL": "nominal"},
    )
    _open_project(page, live_server, source)
    project_id = page.url.split("#/projects/")[1].split("/")[0]
    before = page.request.get(f"{live_server}/api/projects/{project_id}").json()
    matrix = next(question for question in before["configuration"]["questions"]
                  if question["question_type"] == "matrix")
    target = page.locator("#table-body tr[data-code='TAIL']")
    rect = target.bounding_box()
    assert rect is not None
    page.locator(f"[data-drag-code='{matrix['code']}']").drag_to(
        target, target_position={"x": 100, "y": rect["height"] - 3},
    )
    expect(page.locator("#toast-container")).to_contain_text("Порядок", timeout=UI_TIMEOUT)
    after = page.request.get(f"{live_server}/api/projects/{project_id}").json()
    questions = after["configuration"]["questions"]
    assert questions[-1]["code"] == matrix["code"]
    assert questions[-1]["source_variables"] == matrix["source_variables"]
    assert questions[-1]["question_type"] == "matrix"


def test_analysis_card_shows_the_test_chosen_by_types(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)

    page.click(".tabs button[data-view='analysis']")
    expect(page.locator("#section-analysis")).to_be_visible(timeout=UI_TIMEOUT)
    _open_analysis_tool(page, "association")
    expect(page.locator("#analysis-cards")).to_contain_text("Карточек пока нет")
    page.select_option("#analysis-a", "question:SEX")
    page.select_option("#analysis-b", "question:BRAND")
    page.click("#add-analysis-card")
    card = page.locator("#analysis-cards .analysis-card").first
    expect(card).to_contain_text("Хи-квадрат Пирсона", timeout=UI_TIMEOUT)
    expect(card).to_contain_text("p с поправкой BH")

    card.locator("[data-delete-card]").click()
    expect(page.locator("#analysis-cards")).to_contain_text("Карточек пока нет", timeout=UI_TIMEOUT)

    # Профиль переменной: что в переменной есть до поиска связей. Строится
    # сразу при выборе, без отдельной кнопки.
    _open_analysis_tool(page, "variable")
    page.select_option("#variable-source", "question:AGE")
    expect(page.locator("#variable-body")).to_contain_text("Медиана", timeout=UI_TIMEOUT)
    page.select_option("#variable-source", "question:SEX")
    expect(page.locator("#variable-body")).to_contain_text("Мужчина", timeout=UI_TIMEOUT)
    page.keyboard.press("Escape")
    expect(page.locator("#analysis-window")).to_be_hidden()
    expect(page.locator("#section-analysis")).to_be_visible()


def test_anova_card_lists_the_pairs_that_differ(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    """После Welch ANOVA карточка разбирает пары групп по Games–Howell (PQ.10)."""
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)
    project_id = page.url.split("#/projects/")[1].split("/")[0]
    created = page.request.post(
        f"{live_server}/api/projects/{project_id}/recodings",
        data={
            "code": "AGE3",
            "name": "Возраст, три группы",
            "source_variable": "AGE",
            "categories": [
                {"label": "18–32", "lower": 0, "upper": 32},
                {"label": "33–47", "lower": 33, "upper": 47},
                {"label": "48+", "lower": 48, "upper": 120},
            ],
        },
    )
    assert created.ok
    recoding_id = created.json()["configuration"]["recodings"][0]["id"]
    page.reload()
    expect(page.locator("#workspace")).to_be_visible(timeout=UI_TIMEOUT)

    _open_analysis_tool(page, "association")
    page.select_option("#analysis-a", f"recoding:{recoding_id}")
    page.select_option("#analysis-b", "question:SCORE")
    page.click("#add-analysis-card")
    card = page.locator("#analysis-cards .analysis-card").first
    expect(card).to_contain_text("Welch ANOVA", timeout=UI_TIMEOUT)
    expect(card.locator(".analysis-posthoc")).to_contain_text("18–32 — 33–47")


def test_models_are_built_with_coefficients_and_drivers(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    """Линейная модель с важностью драйверов и логистическая с шансами (PQ.11)."""
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)
    _open_analysis_tool(page, "models")
    expect(page.locator("#model-list")).to_contain_text("Моделей пока нет", timeout=UI_TIMEOUT)

    page.select_option("#model-dependent", "question:SCORE")
    page.check("#model-predictors input[value='question:AGE']")
    page.check("#model-predictors input[value='question:SEX']")
    page.click("#add-model")
    model = page.locator("#model-list .model-card").first
    expect(model).to_contain_text("R²", timeout=UI_TIMEOUT)
    expect(model).to_contain_text("Базовые категории")
    expect(model.locator(".model-importance .driver-row")).to_have_count(2)
    # На карте драйверов — только числовой предиктор: у пола среднего нет.
    expect(model.locator(".driver-map")).to_have_count(0)

    page.select_option("#model-kind", "logistic")
    page.select_option("#model-dependent", "question:BRAND")
    expect(page.locator("#model-event-field")).to_be_visible()
    page.select_option("#model-event", "Вторая")
    page.uncheck("#model-predictors input[value='question:SEX']")
    page.click("#add-model")
    # Свежая модель встаёт сверху.
    logistic = page.locator("#model-list .model-card").first
    expect(logistic).to_contain_text("Отношение шансов", timeout=UI_TIMEOUT)
    expect(logistic).to_contain_text("= «Вторая»")


def test_segmentation_is_suggested_saved_and_profiled(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    """Сегментация k-means: подбор числа по силуэту, сохранение и профиль (PQ.11)."""
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)

    page.click("#new-variable")
    page.click("#recode-editor [data-variable-kind='segments']")
    expect(page.locator("#recode-editor")).to_be_visible(timeout=UI_TIMEOUT)
    expect(page.locator("#segment-editor")).to_be_visible()
    page.fill("#recode-code", "SEG")
    page.check("#segment-variable-list input[value='AGE']")
    page.check("#segment-variable-list input[value='SCORE']")
    page.click("#suggest-segments")
    options = page.locator("#segment-options")
    expect(options).to_contain_text("Силуэт", timeout=UI_TIMEOUT)
    options.locator("[data-segment-k='2']").click()
    expect(page.locator("#segment-k")).to_have_value("2")
    page.click("#save-recoding")

    preview = page.locator("#recode-preview")
    expect(preview).to_contain_text("Сегмент 1", timeout=UI_TIMEOUT)
    expect(preview.locator(".segment-table")).to_contain_text("AGE")
    expect(page.locator("#segment-labels .segment-label")).to_have_count(2)
    expect(page.locator("#logic-variables")).to_contain_text("SEG")


def test_price_methods_are_run_from_the_analysis_section(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    """Van Westendorp и Gabor–Granger по запросу из «Анализа» (PQ.15)."""
    size = 60
    low = [20 + index % 30 for index in range(size)]
    frame = pd.DataFrame(
        {
            "TOOCHEAP": low,
            "CHEAP": [value + 10 for value in low],
            "PRICEY": [value + 30 for value in low],
            "TOOPRICEY": [value + 50 for value in low],
            "BUYLOW": [1 if index % 5 else 2 for index in range(size)],
            "BUYHIGH": [1 if index % 2 else 2 for index in range(size)],
        }
    )
    source = tmp_path / "prices.sav"
    pyreadstat.write_sav(
        frame,
        source,
        column_labels={
            "TOOCHEAP": "Слишком дёшево", "CHEAP": "Дёшево", "PRICEY": "Дорого",
            "TOOPRICEY": "Слишком дорого", "BUYLOW": "Купите за 100", "BUYHIGH": "Купите за 200",
        },
        variable_value_labels={
            "BUYLOW": {1: "Да", 2: "Нет"}, "BUYHIGH": {1: "Куплю", 2: "Не куплю"},
        },
        variable_measure={
            "TOOCHEAP": "scale", "CHEAP": "scale", "PRICEY": "scale", "TOOPRICEY": "scale",
            "BUYLOW": "nominal", "BUYHIGH": "nominal",
        },
    )
    _open_project(page, live_server, source)
    _open_analysis_tool(page, "van-westendorp")
    for role, code in (
        ("too_cheap", "TOOCHEAP"), ("cheap", "CHEAP"),
        ("expensive", "PRICEY"), ("too_expensive", "TOOPRICEY"),
    ):
        page.select_option(f"[data-price-role='{role}']", code)
    page.click("#run-method")
    result = page.locator("#method-result")
    expect(result).to_contain_text("Оптимальная цена", timeout=UI_TIMEOUT)
    expect(result.locator(".price-curves polyline")).to_have_count(4)

    _open_analysis_tool(page, "gabor-granger")
    steps = page.locator("#gg-steps .gg-step")
    steps.nth(0).locator(".gg-question").select_option("BUYLOW")
    steps.nth(0).locator(".gg-price").fill("100")
    steps.nth(1).locator(".gg-question").select_option("BUYHIGH")
    steps.nth(1).locator(".gg-price").fill("200")
    page.click("#run-method")
    expect(result).to_contain_text("Цена наибольшей выручки", timeout=UI_TIMEOUT)


def test_scale_analysis_windows_validate_calculate_and_download(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    source = tmp_path / "scales.sav"
    pyreadstat.write_sav(
        pd.DataFrame({"BEFORE": range(40), "AFTER": [i + i % 3 for i in range(40)]}),
        source,
        column_labels={"BEFORE": "Первая оценка", "AFTER": "Вторая оценка"},
        variable_measure={"BEFORE": "scale", "AFTER": "scale"},
    )
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    _open_project(page, live_server, source)
    result = page.locator("#scale-result")
    download = page.locator("#scale-download")
    error = page.locator("#scale-error")
    for tool, marker in (("reliability", "Диагностика пунктов"),
                         ("pca", "Нагрузки компонентов")):
        _open_analysis_tool(page, tool)
        page.click("#run-scale")
        expect(error).to_be_visible()
        page.fill("#scale-search", "первая")
        expect(page.locator("#scale-questions label:visible")).to_have_count(1)
        page.check("#scale-questions input[value='BEFORE']")
        page.fill("#scale-search", "вторая")
        page.check("#scale-questions input[value='AFTER']")
        expect(page.locator("#scale-count")).to_contain_text("Выбрано 2")
        page.click("#run-scale")
        expect(result).to_contain_text(marker, timeout=UI_TIMEOUT)
        expect(result).to_contain_text("Полных ответов: 40")
        expect(download).to_be_enabled()
        page.uncheck("#scale-questions input[value='AFTER']")
        expect(download).to_be_disabled()
        expect(result).to_contain_text("Параметры изменены")

    _open_analysis_tool(page, "paired")
    page.select_option("#scale-first", "BEFORE")
    page.select_option("#scale-second", "BEFORE")
    page.click("#run-scale")
    expect(error).to_have_text("Выберите две разные оценки.")
    page.select_option("#scale-second", "AFTER")
    page.click("#run-scale")
    expect(result).to_contain_text("95% ДИ: верхняя граница", timeout=UI_TIMEOUT)
    with page.expect_download() as pending:
        download.click()
    with ZipFile(pending.value.path()) as archive:
        assert set(archive.namelist()) == {"analysis.xlsx", "statistics.txt"}
        assert "Разность: вторая − первая" in archive.read("statistics.txt").decode()
    assert not errors


def test_open_answers_are_coded_by_ai_and_by_hand(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    from sav_analytics.api_dependencies import (
        get_fast_chat_model,
        get_long_chat_model,
        get_settings,
    )
    from sav_analytics.settings import Settings
    from tests.test_open_text import RuleModel

    model = RuleModel()
    app.dependency_overrides[get_settings] = lambda: Settings(
        data_dir=tmp_path, assistant_base_url="http://stub.local", assistant_model="stub"
    )
    app.dependency_overrides[get_long_chat_model] = lambda: model
    app.dependency_overrides[get_fast_chat_model] = lambda: model
    source = tmp_path / "open.sav"
    answers = [
        f"{text} (анкета {index})" if index % 2 else text
        for index, text in enumerate(
            [
                "Очень доволен доставкой",
                "Доставку привезли быстро",
                "Дорого, но качественно",
                "Цены высокие",
                "Ничего не понравилось",
                "Всё отлично",
            ]
            * 6
        )
    ]
    answers *= 2
    pyreadstat.write_sav(
        pd.DataFrame({
            "ID": list(range(1, len(answers) + 1)),
            "WHY": answers,
            "DELIVERY": [f"Быстрая доставка заказа, номер {i}" for i in range(len(answers))],
        }),
        source,
        column_labels={
            "ID": "Номер",
            "WHY": "Почему вы так оценили?",
            "DELIVERY": "Что понравилось в доставке?",
        },
    )
    try:
        _open_project(page, live_server, source)
        page.click("#tools-menu .menu-toggle")
        page.click("#recognize-open-data")
        expect(page.locator("#recognize-body input[value='WHY']")).to_be_checked(
            timeout=UI_TIMEOUT
        )
        page.click("#recognize-apply")
        # Первое обращение к ИИ в проекте — согласие с тем, что уйдёт провайдеру.
        expect(page.locator("#ai-consent-sheet")).to_be_visible(timeout=UI_TIMEOUT)
        page.click("#ai-consent-accept")
        expect(page.locator("#section-text")).to_be_visible(timeout=UI_TIMEOUT)
        question = page.locator("[data-cq-toggle]", has_text="Почему вы так оценили?")
        delivery = page.locator("[data-cq-toggle]", has_text="Что понравилось в доставке?")
        expect(question.locator("[data-cq-status]")).to_contain_text("кодов", timeout=UI_TIMEOUT)
        expect(delivery.locator("[data-cq-status]")).to_have_text(
            re.compile(r"\d+ (код|кода|кодов)$"), timeout=UI_TIMEOUT
        )
        row = page.locator("#coding-question-detail .cq")

        question.click()
        expect(row.locator("[data-tile='uncoded'] b")).to_have_text("6", timeout=UI_TIMEOUT)
        expect(row.locator(".code-row")).to_have_count(6)
        expect(row.locator("[data-cq-pane='codes']")).to_be_hidden()
        row.get_by_role("button", name="Справочник кодов").click()
        expect(row.locator("[data-cq-pane='answers']")).to_be_hidden()
        expect(row.locator(".code-row").first).to_be_visible()
        row.get_by_role("button", name="Справочник кодов").click()

        row.locator("[data-tile='uncoded']").click()
        expect(row.locator("tr.ans")).to_have_count(6, timeout=UI_TIMEOUT)
        # Коды правятся карандашом: под строкой открывается список кодов.
        row.locator("tr.ans").first.locator("[data-edit-answer]").click()
        row.locator(".ans-editor .ans-option", has_text="Качество").locator("input").check()
        row.locator(".ans-editor [data-save-answer]").click()
        expect(row.locator("[data-tile='dictionary'] b")).to_have_text("1", timeout=UI_TIMEOUT)
        expect(row.locator("[data-tile='uncoded'] b")).to_have_text("5")

        search = page.get_by_role("searchbox", name="Поиск открытых вопросов")
        search.fill("доставке")
        expect(question).to_be_hidden()
        expect(delivery).to_be_visible()
        delivery.click()
        expect(row.locator("[data-answer-count]")).to_have_text("1–50 из 72", timeout=UI_TIMEOUT)
        table = row.locator(".answers-wrap")
        expect(table).to_be_in_viewport()
        assert table.evaluate("(element) => element.scrollHeight > element.clientHeight")
        row.get_by_role("button", name="Следующие ответы").click()
        expect(row.locator("[data-answer-count]")).to_have_text("51–72 из 72")
        search.clear()
        question.click()
        expect(row.locator("[data-answer-count]")).to_have_text("1–5 из 5")
        delivery.click()
        expect(row.locator("[data-answer-count]")).to_have_text("51–72 из 72")
    finally:
        for dependency in (get_settings, get_long_chat_model, get_fast_chat_model):
            app.dependency_overrides.pop(dependency, None)


def test_report_tasks_have_separate_tabs_and_remember_the_choice(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    """Задачи отчёта разделены, редкие параметры раскрываются по запросу."""
    source = tmp_path / "survey.sav"
    _write_survey(source)
    page.set_viewport_size({"width": 1280, "height": 720})
    _open_project(page, live_server, source)
    _open_view(page, "reports")
    _open_report_tab(page, "setup")
    expect(page.locator("#report-tabs [role=tab]")).to_have_count(6)
    expect(page.locator("#report-runs")).to_be_hidden()

    # Редактор разбивки относится к первой вкладке и закрывается со сменой.
    page.click('[data-block="banner"] [data-new="banner"]')
    expect(page.locator("#banner-name")).to_be_visible(timeout=UI_TIMEOUT)
    _open_report_tab(page, "metrics")
    expect(page.locator("#banner-name")).to_be_hidden()
    expect(page.locator('#stat-panel [data-stat="scheme"]').first).to_be_visible()
    expect(page.locator('#stat-panel [data-stat="pvalues"]')).to_be_visible()
    expect(page.locator('#stat-panel [data-stat="charts"]')).to_be_hidden()
    page.click('[data-stat="scheme"][data-value="total"]')
    expect(page.locator("#stat-confidence")).to_be_in_viewport()
    expect(page.locator('[data-stat-group="format"]')).to_be_in_viewport(ratio=1)
    expect(page.locator('[data-stat-group="extras"]')).to_be_in_viewport(ratio=1)
    expect(page.locator('[data-stat-group="sheets"] summary')).to_be_in_viewport(ratio=1)
    expect(page.locator("[data-report-apply]")).to_be_in_viewport()
    significance = page.locator('[data-stat-group="significance"]').bounding_box()
    rows = page.locator('[data-stat-group="rows"]').bounding_box()
    assert significance and rows
    assert significance["y"] == rows["y"]
    assert significance["x"] + significance["width"] < rows["x"]

    for tab in ("metrics", "setup"):
        _open_report_tab(page, tab)
        assert page.evaluate("document.scrollingElement.scrollHeight") <= 720
        expect(page.locator("#export-toggle")).to_be_in_viewport()

    _open_report_tab(page, "metrics")
    page.reload()
    expect(page.locator("#workspace")).to_be_visible(timeout=UI_TIMEOUT)
    expect(page.locator('[data-report-tab="metrics"]')).to_have_attribute(
        "aria-selected", "true", timeout=UI_TIMEOUT
    )

def test_net_group_is_built_on_the_table_screen_without_saving(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)
    _open_view(page, "tables")

    page.check('#bld-rows-tree .bld-check[data-code="BRAND"]')
    page.keyboard.press("Escape")
    expect(page.locator("#bld-grid-wrap table.bld-grid")).to_be_visible(timeout=UI_TIMEOUT)

    # NET и Top/Bottom — свои у каждого вопроса: кнопка на отмеченном
    # вопросе в дереве «Строки» открывает его настройки.
    tune = page.locator('#bld-rows-tree .bld-node-tune[data-tune="BRAND"]')
    expect(tune).to_be_visible(timeout=UI_TIMEOUT)
    tune.click()
    expect(page.locator("#bld-q-box-row")).to_be_hidden()
    page.click("#bld-net-list [data-net-open]")
    expect(page.locator("#bld-net-add")).to_be_visible(timeout=UI_TIMEOUT)
    page.fill("#bld-net-label", "Любая марка")
    page.locator(".bld-net-values input").first.check()
    page.locator(".bld-net-values input").nth(1).check()
    page.click("#bld-net-add")
    expect(page.locator("#bld-grid-wrap")).to_contain_text("NET: Любая марка", timeout=UI_TIMEOUT)
    expect(tune).to_have_text("NET 1")
    expect(page.locator("#bld-net-list")).to_contain_text("Любая марка")
    page.keyboard.press("Escape")

    # Вопрос в структуре не изменился: группа живёт в таблице, а не в вопросе.
    _open_view(page, "data")
    page.click("#table-body tr[data-code='BRAND'] .question-cell")
    expect(page.locator("#question-editor")).to_be_visible(timeout=UI_TIMEOUT)
    expect(page.locator("#net-list")).not_to_contain_text("Любая марка")


def test_late_import_keeps_the_project_opened_after_submission(
    page: Page, live_server: str, tmp_path: Path,
) -> None:
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)
    project_id = page.evaluate("currentProject.id")
    response = page.request.post(f"{live_server}/api/projects", multipart={
        "name": "Проект из фонового импорта",
        "file": {"name": source.name, "mimeType": "application/octet-stream",
                 "buffer": source.read_bytes()},
    })
    assert response.ok, response.text()
    imported_id = response.json()["id"]
    page.click("#new-project")
    expect(page.locator("#start")).to_be_visible(timeout=UI_TIMEOUT)
    page.set_input_files("#file", str(source))
    result = page.evaluate("""async ([projectId, importedId]) => {
      const originalFetch = window.fetch;
      let finishImport;
      const stillImporting = new Promise(resolve => { finishImport = resolve; });
      window.fetch = (url, options) => url === "/api/imports"
        ? stillImporting
        : originalFetch(url, options);
      try {
        document.querySelector("#upload-form").requestSubmit();
        await openLibraryProject(projectId);
        finishImport(new Response(JSON.stringify({
          status: "complete", project_id: importedId,
        }), { headers: { "Content-Type": "application/json" } }));
        return ProjectState.generation;
      } finally {
        window.fetch = originalFetch;
      }
    }""", [project_id, imported_id])
    expect(page.locator("#submit")).to_be_enabled(timeout=UI_TIMEOUT)
    expect(page.locator(".toast").last).to_have_text("Проект создан", timeout=UI_TIMEOUT)
    assert page.evaluate("currentProject.id") == project_id
    assert page.evaluate("ProjectState.generation") == result


def test_table_flushes_keep_newest_layout_and_a_rejected_save_keeps_the_project_open(
    page: Page, live_server: str, tmp_path: Path,
) -> None:
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)
    _open_view(page, "tables")
    result = page.evaluate("""async () => {
      const originalSave = SavApp.saveTables;
      const calls = [];
      let releaseFirst;
      const firstInFlight = new Promise(resolve => { releaseFirst = resolve; });
      SavApp.saveTables = async (url, options) => {
        calls.push(JSON.parse(options.body).rows);
        if (calls.length === 1) await firstInFlight;
        return originalSave(url, options);
      };
      try {
        TablesSection.selectQuestions(["BRAND"]);
        const first = TablesSection.flushPending();
        TablesSection.selectQuestions(["SCORE"]);
        const second = TablesSection.flushPending();
        const third = TablesSection.flushPending();
        releaseFirst();
        const results = await Promise.all([first, second, third]);
        const saved = currentProject.configuration.table_reports[0].rows;
        const projectId = currentProject.id;
        await closeCurrentProject();
        await openLibraryProject(projectId);
        SavApp.saveTables = () => Promise.reject(new Error("Конфликт сохранения"));
        TablesSection.selectQuestions(["BRAND"]);
        await closeCurrentProject();
        return {
          calls, results, saved, stillOpen: currentProject?.id === projectId,
          status: document.querySelector("#bld-report-state").textContent,
        };
      } finally {
        SavApp.saveTables = originalSave;
      }
    }""")
    assert result == {
        "calls": [["BRAND"], ["SCORE"]],
        "results": [True, True, True],
        "saved": ["SCORE"],
        "stillOpen": True,
        "status": "Не сохранено",
    }


def test_switching_projects_saves_table_edits_made_while_loading(
    page: Page, live_server: str, tmp_path: Path,
) -> None:
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)
    original_id = page.evaluate("currentProject.id")
    response = page.request.post(f"{live_server}/api/projects", multipart={
        "name": "Следующий проект",
        "file": {"name": source.name, "mimeType": "application/octet-stream",
                 "buffer": source.read_bytes()},
    })
    assert response.ok, response.text()
    next_project = response.json()
    _open_view(page, "tables")
    page.evaluate("""async project => {
      const originalFetch = window.fetch;
      const url = `/api/projects/${project.id}`;
      let finishLoading;
      const loading = new Promise(resolve => { finishLoading = resolve; });
      window.fetch = (input, options) => input === url
        ? loading
        : originalFetch(input, options);
      try {
        const switching = openLibraryProject(project.id);
        TablesSection.selectQuestions(["SCORE"]);
        finishLoading(new Response(JSON.stringify(project)));
        await switching;
      } finally {
        window.fetch = originalFetch;
      }
    }""", next_project)
    assert page.evaluate("currentProject.id") == next_project["id"]
    saved = page.request.get(f"{live_server}/api/projects/{original_id}").json()
    assert saved["configuration"]["table_reports"][0]["rows"] == ["SCORE"]


def test_tables_are_saved_switched_and_survive_reload(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    """Несколько сохранённых таблиц в «Таблицах» (PQ.7 для экрана кросстаба)."""
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)
    _open_view(page, "tables")
    report_name = page.locator("#bld-report-name")
    expect(report_name).to_have_text("не сохранена", timeout=UI_TIMEOUT)

    def checked(tree: str) -> list[str]:
        return page.locator(f"#{tree} .bld-check:checked").evaluate_all(
            "items => items.map(item => item.dataset.code)"
        )

    # Первая содержательная правка заводит «Таблицу 1» — сохранять руками нечего.
    page.check('#bld-rows-tree .bld-check[data-code="BRAND"]')
    page.check('#bld-cols-tree .bld-check[data-code="SEX"]')
    expect(report_name).to_have_text("Таблица 1", timeout=UI_TIMEOUT)

    # Вторая таблица — со своей раскладкой и своим видом.
    page.click("#bld-report")
    page.click('[data-report-action="new"]')
    expect(report_name).to_have_text("Таблица 2", timeout=UI_TIMEOUT)
    assert checked("bld-rows-tree") == []
    page.check('#bld-rows-tree .bld-check[data-code="SCORE"]')
    page.click("#bld-view")
    page.click('.bld-seg[data-for="bld-measure"] button[data-value="index"]')
    page.keyboard.press("Escape")
    expect(page.locator("#bld-view-value")).to_have_text("индекс")

    page.click("#bld-report")
    page.click('[data-report-action="rename"]')
    page.fill("#bld-report-rename-input", "Рекомендация")
    page.press("#bld-report-rename-input", "Enter")
    expect(report_name).to_have_text("Рекомендация", timeout=UI_TIMEOUT)
    expect(page.locator("#bld-report-state")).to_have_text("", timeout=UI_TIMEOUT)

    # Переключение возвращает раскладку и вид первой таблицы.
    page.click("#bld-report")
    page.click('.bld-report-item:has-text("Таблица 1")')
    expect(report_name).to_have_text("Таблица 1", timeout=UI_TIMEOUT)
    expect(page.locator("#bld-grid-wrap table.bld-grid")).to_contain_text(
        "Мужчина", timeout=UI_TIMEOUT
    )
    assert checked("bld-rows-tree") == ["BRAND"]
    assert checked("bld-cols-tree") == ["SEX"]
    expect(page.locator("#bld-view-value")).to_be_hidden()

    # После перезагрузки открывается та же таблица, список — оба названия.
    page.reload()
    expect(report_name).to_have_text("Таблица 1", timeout=UI_TIMEOUT)
    page.click("#bld-report")
    expect(page.locator(".bld-report-item")).to_have_text(
        [re.compile("Таблица 1"), re.compile("Рекомендация")]
    )
    page.click('.bld-report-item:has-text("Рекомендация")')
    expect(page.locator("#bld-view-value")).to_have_text("индекс", timeout=UI_TIMEOUT)
    assert checked("bld-rows-tree") == ["SCORE"]


def test_new_wave_shows_the_diff_and_replaces_data(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)

    second = tmp_path / "wave2.sav"
    size = 120
    pyreadstat.write_sav(
        pd.DataFrame(
            {
                "ID": range(1, size + 1),
                "SEX": [1 if index % 2 else 2 for index in range(size)],
                "AGE": [18 + (index * 5) % 50 for index in range(size)],
                "BRAND": [1 if index % 3 else 2 for index in range(size)],
                "SCORE": [index % 11 for index in range(size)],
                "CITY": [1 for _ in range(size)],
            }
        ),
        second,
        column_labels={
            "ID": "Номер интервью",
            "SEX": "Ваш пол",
            "AGE": "Возраст, полных лет",
            "BRAND": "Какой маркой пользуетесь",
            "SCORE": "Готовность рекомендовать",
            "CITY": "Город",
        },
        variable_value_labels={
            "SEX": {1: "Мужчина", 2: "Женщина"},
            "BRAND": {1: "Первая", 2: "Вторая"},
        },
    )

    page.click("#export-toggle")
    page.set_input_files("#wave-file", str(second))
    expect(page.locator("#wave-sheet")).to_be_visible(timeout=UI_TIMEOUT)
    expect(page.locator("#wave-body")).to_contain_text("CITY", timeout=UI_TIMEOUT)
    expect(page.locator("#wave-body")).to_contain_text("станет 120")

    page.click("#wave-apply")
    expect(page.locator("#toast-container")).to_contain_text(
        "Данные проекта заменены", timeout=UI_TIMEOUT
    )
    expect(page.locator("#table-body tr[data-code='CITY']")).to_be_visible(timeout=UI_TIMEOUT)


def test_ai_report_goes_from_brief_to_docx(
    page: Page, live_server: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sav_analytics.api_dependencies import get_long_chat_model, get_settings
    from sav_analytics.settings import Settings
    from tests.test_autoreport import TextModel
    from tests.test_sav_reader import write_fixture

    model = TextModel()
    app.dependency_overrides[get_settings] = lambda: Settings(
        data_dir=tmp_path, assistant_base_url="http://stub.local", assistant_model="stub"
    )
    app.dependency_overrides[get_long_chat_model] = lambda: model
    monkeypatch.setattr(
        "sav_analytics.autoreport_jobs.get_long_chat_model", lambda _settings: model,
    )
    monkeypatch.setattr(
        "sav_analytics.autoreport_jobs.get_settings", app.dependency_overrides[get_settings],
    )
    source = tmp_path / "survey.sav"
    write_fixture(source)
    try:
        _open_project(page, live_server, source)
        _open_view(page, "aireport")
        expect(page.locator("#section-aireport")).to_be_visible(timeout=UI_TIMEOUT)
        page.fill("[data-brief='tasks']", "Понять оценку сервиса")
        page.fill("[data-brief='object']", "Наш сервис")
        page.click("[data-ar-run='plan']")
        expect(page.locator("#ai-consent-sheet")).to_be_visible(timeout=UI_TIMEOUT)
        page.click("#ai-consent-accept")
        expect(page.locator("#ar-body .ar-section")).to_have_count(1, timeout=UI_TIMEOUT)
        expect(page.locator("#ar-body [data-clarification]")).to_have_count(1)

        page.click("[data-answer-option='А']")
        model.texts = {
            "summary": ["Вывод: 25%."],
            "sections": [],
            "conclusion": "Итог.",
        }
        page.click("[data-ar-run='build']")
        expect(page.locator("#ar-body .ar-question-card")).to_have_count(2, timeout=UI_TIMEOUT)
        expect(page.locator("#ar-body a[href$='/autoreport/report.docx']")).to_be_visible()
        breakdown = page.locator("#ar-body .ar-table-detail").first
        expect(breakdown.locator("table")).to_be_hidden()
        breakdown.locator("summary").click()
        expect(breakdown.locator("table")).to_be_visible()
        mean = breakdown.locator("tr").filter(has_text="Среднее").first
        expect(mean.locator("td").first).to_have_text("8.7")
        expect(page.locator(".ar-chart .ar-bar-label").get_by_text("Среднее")).to_have_count(0)
        # Разрез из плана — обычный баннер «Ручного отчёта».
        _open_view(page, "reports")
        expect(page.locator("#entity-list")).to_contain_text("Автоотчёт", timeout=UI_TIMEOUT)
    finally:
        for dependency in (get_settings, get_long_chat_model):
            app.dependency_overrides.pop(dependency, None)


def test_second_wave_is_mapped_and_stacked(page: Page, live_server: str, tmp_path: Path) -> None:
    from tests.test_sav_reader import write_fixture
    from tests.test_waves import write_second_wave

    first = tmp_path / "wave1.sav"
    second = tmp_path / "wave2.sav"
    write_fixture(first)
    write_second_wave(second)
    _open_project(page, live_server, first)
    # Без волн в шапке — тихая кнопка «+ Волна», селектора нет.
    expect(page.locator("#wave-add-quick")).to_be_visible(timeout=UI_TIMEOUT)
    expect(page.locator("#wave-switch")).to_be_hidden()
    page.set_input_files("#add-wave-file", str(second))
    expect(page.locator("#wave-map-sheet")).to_be_visible(timeout=UI_TIMEOUT)
    # Q2 найден по подписи под другим именем, новые переменные предложены флажками.
    expect(page.locator("[data-wave-map='Q2']")).to_have_value("SCORE", timeout=UI_TIMEOUT)
    expect(page.locator("[data-wave-add='Q9']")).to_be_checked()
    page.fill("#wave-label", "Октябрь")
    page.click("#wave-map-apply")
    # Селектор волны в шапке: по умолчанию последняя волна.
    expect(page.locator("#wave-name")).to_have_text("Октябрь", timeout=UI_TIMEOUT)
    page.click("#wave-switch")
    expect(page.locator("#wave-menu [data-wave-mode='wave']")).to_have_count(2)
    page.click("#wave-menu [data-wave-mode='all']")
    expect(page.locator("#wave-name")).to_have_text("Все волны", timeout=UI_TIMEOUT)
    page.click("#wave-switch")
    page.click("#wave-menu [data-wave-action='manage']")
    expect(page.locator("#waves-body [data-wave-label]")).to_have_count(2)
    expect(page.locator("#waves-body [data-wave-label]").nth(1)).to_have_value("Октябрь")


def test_report_changes_wait_for_apply_and_survive_reload(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)
    _open_view(page, "reports")
    _open_report_tab(page, "metrics")
    project_id = page.url.split("#/projects/")[1].split("/")[0]
    base = f"{live_server}/api/projects/{project_id}"
    previous = page.request.get(base).json()["configuration"]
    writes: list[str] = []
    page.on("request", lambda request: writes.append(request.url)
            if request.method == "PUT" and request.url.endswith("/report-settings") else None)
    page.click('[data-stat="scheme"][data-value="rest"]')
    page.fill("#stat-confidence", "97.5")
    page.locator("#stat-confidence").press("Tab")
    page.click('[data-stat="scale-box"][data-value="3"]')
    expect(page.locator("[data-report-apply]")).to_be_enabled()
    assert not writes
    assert page.request.get(base).json()["configuration"]["revision"] == previous["revision"]
    page.once("dialog", lambda dialog: dialog.dismiss())
    _open_view(page, "data")
    expect(page.locator('[data-report-tab="metrics"]')).to_have_attribute("aria-selected", "true")
    expect(page.locator("#stat-confidence")).to_have_value("97.5")
    # Повторный выбор той же вкладки не сбрасывает черновик.
    page.locator('#report-tabs [data-report-tab="metrics"]').click()
    expect(page.locator("#stat-confidence")).to_have_value("97.5")
    page.click("[data-report-apply]")
    expect(page.locator('.report-apply [role="status"]')).to_have_text(
        "Настройки сохранены", timeout=UI_TIMEOUT
    )
    saved = page.request.get(base).json()["configuration"]["report_settings"]
    assert saved["confidence_level"] == 0.975
    assert saved["compare_to_total"] is True
    assert saved["scale_box"] == 3
    assert len(writes) == 1
    page.reload()
    expect(page.locator("#stat-confidence")).to_have_value("97.5", timeout=UI_TIMEOUT)


def test_report_preview_is_requested_only_by_button(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)
    calls: list[str] = []
    page.on("request", lambda request: calls.append(request.url)
            if request.url.endswith("/tables/preview") else None)
    _open_view(page, "reports")
    _open_report_tab(page, "preview")
    expect(page.locator("[data-report-preview]")).to_be_enabled()
    assert not calls
    page.select_option("#report-preview-question", "SEX")
    assert not calls
    page.click("[data-report-preview]")
    expect(page.locator(".report-preview-table")).to_contain_text("Мужчина", timeout=UI_TIMEOUT)
    expect(page.locator(".report-preview-table")).to_contain_text("Женщина")
    assert len(calls) == 1
    _open_report_tab(page, "weights")
    _open_view(page, "data")
    expect(page.locator("#table-body")).to_be_visible()
    assert len(calls) == 1


def test_saved_weight_does_not_apply_itself_to_report(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)
    _open_view(page, "reports")
    _open_report_tab(page, "weights")
    page.click('[data-new="weight"]')
    page.fill("#weight-name", "Вес по полу")
    page.click("#save-weight")
    expect(page.locator("#weight-preview")).to_contain_text("пригоден", timeout=UI_TIMEOUT)
    project_id = page.url.split("#/projects/")[1].split("/")[0]
    base = f"{live_server}/api/projects/{project_id}"
    project = page.request.get(base).json()["configuration"]
    assert len(project["calculated_weights"]) == 1
    assert project["report_settings"]["calculated_weight_id"] is None
    expect(page.locator("#weight-preview details")).not_to_have_attribute("open", "")
    page.click("[data-apply-calculated-weight]")
    expect(page.locator("#weight-preview")).to_contain_text("Используется", timeout=UI_TIMEOUT)
    saved = page.request.get(base).json()["configuration"]
    assert (
        saved["report_settings"]["calculated_weight_id"]
        == project["calculated_weights"][0]["id"]
    )


def test_workspace_layout_and_task_controls_at_responsive_sizes(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)
    artifacts = Path(__file__).resolve().parents[1] / "tmp" / "workspace-preview"
    artifacts.mkdir(parents=True, exist_ok=True)
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    for width, height in ((1440, 900), (1280, 720), (800, 900), (390, 844)):
        page.set_viewport_size({"width": width, "height": height})
        _open_view(page, "data")
        expect(page.locator("#table-body")).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        if width == 1440:
            page.screenshot(path=str(artifacts / "data.png"), animations="disabled")
        _open_view(page, "reports")
        for tab in ("setup", "banners", "filters", "weights", "metrics", "preview"):
            _open_report_tab(page, tab)
            expect(page.locator("#entity-list")).to_be_visible()
            expect(page.locator("#export-toggle")).to_be_in_viewport()
            expect(page.locator("#report-launch")).to_have_count(0)
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            if width == 1440:
                page.screenshot(path=str(artifacts / f"report-{tab}.png"), animations="disabled")
        _open_report_tab(page, "banners")
        page.click('[data-new="banner"]')
        expect(page.locator("#save-banner")).to_be_in_viewport()
        page.click("#close-banner-editor")
    for view in ("analysis", "text", "aireport"):
        page.set_viewport_size({"width": 1440, "height": 900})
        _open_view(page, view)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.screenshot(path=str(artifacts / f"{view}.png"), animations="disabled")
    assert not errors


def test_report_banner_selection_requires_apply(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)
    _open_view(page, "reports")
    _open_report_tab(page, "banners")
    page.click('[data-new="banner"]')
    page.fill("#banner-name", "Пол")
    _choose_banner_source(page, 0, "SEX")
    page.click("#save-banner")
    expect(page.locator("#banner-preview")).to_contain_text("Мужчина", timeout=UI_TIMEOUT)
    page.click("#close-banner-editor")
    project_id = page.url.split("#/projects/")[1].split("/")[0]
    base = f"{live_server}/api/projects/{project_id}"
    banner = page.request.get(base).json()["configuration"]["report_banner_id"]
    assert banner
    page.check('[data-report-selection="banner"][value=""]')
    expect(page.locator("[data-report-apply]")).to_be_enabled()
    assert page.request.get(base).json()["configuration"]["report_banner_id"] == banner
    page.click("[data-report-apply]")
    expect(page.locator('.report-apply [role="status"]')).to_have_text(
        "Настройки сохранены", timeout=UI_TIMEOUT
    )
    assert page.request.get(base).json()["configuration"]["report_banner_id"] is None


def test_project_settings_navigation_is_hierarchical_and_collapsible(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)
    requests: list[str] = []
    page.on("request", lambda request: requests.append(request.url))
    assert page.locator("#section-nav button[data-view]").evaluate_all(
        "buttons => buttons.map(button => button.dataset.view)"
    ) == ["data", "tables", "analysis", "reports", "aireport", "text", "survey"]
    expect(page.locator(".rail-cap-ai")).to_have_text("ИИ инструменты")
    expect(page.locator('[data-view="text"]')).to_have_text("Открытые вопросы")
    expect(page.locator(".rail-branch #report-tabs")).to_have_count(1)
    expect(page.locator(".pane-bar #report-tabs")).to_have_count(0)
    _open_view(page, "reports")
    _open_report_tab(page, "metrics")
    expect(page.locator("#section-title")).to_have_text("Настройка проекта")
    page.click('[data-stat="scheme"][data-value="rest"]')
    page.click("#report-nav-toggle")
    expect(page.locator("#report-tabs")).to_be_hidden()
    expect(page.locator("#report-nav-current")).to_have_text("Показатели")
    expect(page.locator("[data-report-apply]")).to_be_enabled()
    page.click("#report-nav-toggle")
    expect(page.locator('[data-report-tab="metrics"]')).to_have_attribute(
        "aria-current", "page"
    )
    page.click("[data-report-reset]")
    page.click("#report-nav-toggle")
    page.reload()
    expect(page.locator("#section-title")).to_have_text("Настройка проекта")
    expect(page.locator("#report-nav-toggle")).to_have_attribute("aria-expanded", "false")
    expect(page.locator("#report-runs")).to_have_count(0)
    assert not any("/reports/history" in url for url in requests)


def test_project_windows_visual_review_except_tables(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    source = tmp_path / "survey.sav"
    _write_survey(source)
    _open_project(page, live_server, source)
    page.set_viewport_size({"width": 1440, "height": 900})
    artifacts = Path(__file__).resolve().parents[1] / "tmp" / "window-review"
    artifacts.mkdir(parents=True, exist_ok=True)
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))

    def capture(name: str) -> None:
        page.screenshot(path=str(artifacts / f"{name}.png"), animations="disabled")

    page.click('#table-body tr[data-code="SEX"] .question-cell')
    expect(page.locator("#question-editor")).to_be_visible()
    capture("question")
    page.click("#close-editor")
    for kind in ("conditions", "grouping", "formula", "segments"):
        page.click("#new-variable")
        option = page.locator(f'.insp:not([hidden]) [data-variable-kind="{kind}"]')
        expect(option).to_be_visible()
        option.click()
        expect(page.locator(".insp:not([hidden])")).to_be_visible()
        capture(f"variable-{kind}")
        page.keyboard.press("Escape")
    _open_view(page, "reports")
    for tab, kind in (("banners", "banner"), ("filters", "filter"), ("weights", "weight")):
        _open_report_tab(page, tab)
        page.click(f'[data-new="{kind}"]')
        expect(page.locator(f"#{kind}-editor")).to_be_visible()
        capture(kind)
        page.click(f"#close-{kind}-editor")
    page.click('[data-open-sheet="report-settings"]')
    expect(page.locator("#report-settings-form")).to_be_visible()
    capture("ready-weight")
    page.keyboard.press("Escape")
    _open_view(page, "analysis")
    for tool in (
        "variable", "association", "models", "turf", "van-westendorp", "gabor-granger",
        "reliability", "pca", "paired",
    ):
        _open_analysis_tool(page, tool)
        capture(f"analysis-{tool}")
    page.keyboard.press("Escape")
    for view in ("text", "aireport"):
        _open_view(page, view)
        capture(view)
    _open_view(page, "data")
    capture("data")
    assert not errors
