"""Заявки на демо с лендинга.

Заявка всегда дописывается строкой в `<data_dir>/demo_requests.jsonl` — это
журнал, который не теряется, даже если почта не настроена или упала. Письмо
уходит, только когда заданы адрес получателя и SMTP-сервер; его сбой пишется
в лог и посетителю не показывается: заявка уже принята.
"""

from __future__ import annotations

import json
import logging
import re
import smtplib
import sqlite3
import ssl
import threading
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from hashlib import sha256
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, Field, ValidationError, field_validator
from starlette.concurrency import run_in_threadpool

from ..api_dependencies import get_settings
from ..auth.middleware import client_ip
from ..settings import Settings

router = APIRouter(prefix="/api/demo-requests", tags=["demo"])
logger = logging.getLogger(__name__)

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PHONE = re.compile(r"^[0-9+()\-\s.]{5,32}$")
_mail_slots = threading.BoundedSemaphore(4)
MAX_DEMO_BODY = 16 * 1024
_LIMIT_WINDOW = 600
_PER_IP = 8
_TOTAL = 40
_DAILY_TOTAL = 300
_RETENTION = timedelta(days=30)


class DemoRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    email: str = Field(min_length=3, max_length=254)
    phone: str = Field(default="", max_length=32)
    company: str = Field(default="", max_length=160)
    role: str = Field(default="", max_length=120)
    message: str = Field(default="", max_length=2000)
    consent: bool
    # Скрытое поле-ловушка: человек его не видит, бот заполняет.
    website: str = Field(default="", max_length=200)

    @field_validator("name", "email", "phone", "company", "role", "message", "website")
    @classmethod
    def _strip(cls, value: str) -> str:
        return value.strip()

    @field_validator("name")
    @classmethod
    def _name_present(cls, value: str) -> str:
        if not value:
            raise ValueError("Укажите имя.")
        return value

    @field_validator("email")
    @classmethod
    def _email_shape(cls, value: str) -> str:
        if not _EMAIL.fullmatch(value):
            raise ValueError("Проверьте адрес почты.")
        return value

    @field_validator("phone")
    @classmethod
    def _phone_shape(cls, value: str) -> str:
        if value and not _PHONE.fullmatch(value):
            raise ValueError("Проверьте номер телефона.")
        return value

    @field_validator("consent")
    @classmethod
    def _consent_given(cls, value: bool) -> bool:
        if not value:
            raise ValueError("Нужно согласие на обработку данных.")
        return value


def _mail_text(request: DemoRequest, received_at: str) -> str:
    rows = [
        ("Имя", request.name),
        ("Почта", request.email),
        ("Телефон", request.phone),
        ("Компания", request.company),
        ("Роль", request.role),
        ("Получена", received_at),
    ]
    lines = [f"{label}: {value}" for label, value in rows if value]
    if request.message:
        lines += ["", "Что хотят увидеть:", request.message]
    return "\n".join(lines)


def _send_mail(settings: Settings, request: DemoRequest, received_at: str) -> None:
    mail = EmailMessage()
    mail["Subject"] = f"Заявка на демо: {request.name}" + (
        f", {request.company}" if request.company else ""
    )
    mail["From"] = settings.smtp_from or settings.smtp_user or settings.demo_mail_to or ""
    mail["To"] = settings.demo_mail_to or ""
    mail["Reply-To"] = request.email
    mail.set_content(_mail_text(request, received_at))

    host = settings.smtp_host or ""
    timeout = settings.smtp_timeout_seconds
    smtp: smtplib.SMTP
    if settings.smtp_ssl:
        smtp = smtplib.SMTP_SSL(
            host, settings.smtp_port, timeout=timeout, context=ssl.create_default_context(),
        )
    else:
        smtp = smtplib.SMTP(host, settings.smtp_port, timeout=timeout)
    with smtp:
        if settings.smtp_starttls and not settings.smtp_ssl:
            smtp.starttls(context=ssl.create_default_context())
        if settings.smtp_user and settings.smtp_password:
            smtp.login(settings.smtp_user, settings.smtp_password.get_secret_value())
        smtp.send_message(mail)


@contextmanager
def _gate(data_dir: Path) -> Iterator[sqlite3.Connection]:
    data_dir.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(data_dir / ".demo-rate.sqlite3", timeout=3)) as db, db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS recent (client TEXT NOT NULL, received INTEGER NOT NULL)"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS daily (day INTEGER PRIMARY KEY, total INTEGER NOT NULL)"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS maintenance (id INTEGER PRIMARY KEY, day INTEGER NOT NULL)"
        )
        db.execute("BEGIN IMMEDIATE")
        yield db


def _purge_journal(data_dir: Path, now: datetime) -> None:
    journal = data_dir / "demo_requests.jsonl"
    if not journal.exists():
        return
    deadline = now - _RETENTION
    temporary = journal.with_suffix(".tmp")
    try:
        with (
            journal.open(encoding="utf-8") as incoming,
            temporary.open("w", encoding="utf-8") as output,
        ):
            for line in incoming:
                try:
                    record_time = datetime.fromisoformat(json.loads(line)["received_at"])
                    if record_time >= deadline:
                        output.write(line)
                except (KeyError, ValueError, TypeError):
                    logger.warning("Skipped invalid demo journal row during retention cleanup")
        temporary.replace(journal)
    finally:
        temporary.unlink(missing_ok=True)


def purge_expired(settings: Settings) -> None:
    if not (settings.data_dir / "demo_requests.jsonl").exists():
        return
    now = datetime.now(UTC)
    with _gate(settings.data_dir) as db:
        deadline = int(now.timestamp()) - _LIMIT_WINDOW
        db.execute("DELETE FROM recent WHERE received <= ?", (deadline,))
        day = int(now.timestamp()) // 86_400
        db.execute("DELETE FROM daily WHERE day < ?", (day,))
        previous = db.execute("SELECT day FROM maintenance WHERE id = 1").fetchone()
        if previous is None or previous[0] != day:
            _purge_journal(settings.data_dir, now)
            db.execute("INSERT OR REPLACE INTO maintenance VALUES (1, ?)", (day,))


def _mail_background(settings: Settings, form: DemoRequest, received_at: str) -> None:
    try:
        _send_mail(settings, form, received_at)
    except (OSError, ValueError, smtplib.SMTPException):
        logger.exception("Demo request mail was not sent")
    finally:
        _mail_slots.release()


def _record(settings: Settings, form: DemoRequest, ip: str | None) -> str:
    now = datetime.now(UTC)
    timestamp = int(now.timestamp())
    received_at = now.isoformat(timespec="seconds")
    # Keep IPs out of the application journal; the rolling quota is shared by API workers.
    client = sha256((ip or "unknown").encode()).hexdigest()
    with _gate(settings.data_dir) as db:
        db.execute("DELETE FROM recent WHERE received <= ?", (timestamp - _LIMIT_WINDOW,))
        total, matching = db.execute(
            "SELECT count(*), coalesce(sum(client = ?), 0) FROM recent", (client,)
        ).fetchone()
        day = timestamp // 86_400
        daily = db.execute("SELECT total FROM daily WHERE day = ?", (day,)).fetchone()
        daily_block = daily is not None and daily[0] >= _DAILY_TOTAL
        if total >= _TOTAL or matching >= _PER_IP or daily_block:
            retry = 86_400 - timestamp % 86_400 if daily_block else _LIMIT_WINDOW
            raise HTTPException(
                status_code=429, detail="Слишком много заявок. Повторите позже.",
                headers={"Retry-After": str(retry)},
            )
        db.execute("INSERT INTO recent VALUES (?, ?)", (client, timestamp))
        db.execute(
            "INSERT INTO daily VALUES (?, 1) ON CONFLICT(day) DO UPDATE SET total = total + 1",
            (day,),
        )
        record = form.model_dump(exclude={"website"}) | {"received_at": received_at}
        with (settings.data_dir / "demo_requests.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    return received_at


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_demo_request(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, str]:
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_DEMO_BODY:
            raise HTTPException(status_code=413, detail="Заявка слишком большая.")
        body.extend(chunk)
    try:
        form = DemoRequest.model_validate_json(body)
    except ValidationError as exc:
        errors = [
            {**item, "loc": ("body", *item["loc"])}
            for item in exc.errors(include_input=False, include_context=False, include_url=False)
        ]
        raise RequestValidationError(errors) from exc
    if form.website:
        return {"status": "received"}

    received_at = await run_in_threadpool(_record, settings, form, client_ip(request))
    if settings.demo_mail_enabled and _mail_slots.acquire(blocking=False):
        try:
            threading.Thread(
                target=_mail_background, args=(settings, form, received_at), daemon=True,
            ).start()
        except RuntimeError:
            _mail_slots.release()
            logger.warning("Could not start demo mail delivery; journal retained the request.")
    return {"status": "received"}
