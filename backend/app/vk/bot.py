"""Адаптер VK: входящее сообщение → ядро диалога → ответы через VK API.

Фоновая задача владеет сессией БД. Клавиатуры и формат VK остаются здесь,
app.chatbot получает только платформенно-независимые Incoming и Reply.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
from collections.abc import Awaitable, Sequence
from dataclasses import dataclass
from typing import Any

from app.chatbot import router
from app.chatbot.types import (
    AppButton,
    Button,
    Incoming,
    Job,
    LinkButton,
    MemberCheck,
    Outgoing,
    Reply,
)
from app.config import get_settings
from app.db import get_sessionmaker
from app.models import Platform
from app.services import events, users
from app.vk import api

logger = logging.getLogger(__name__)

_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$", re.MULTILINE)
_BOLD = re.compile(r"\*\*(.+?)\*\*", re.DOTALL)

_DEMO_ATTACHMENTS_KEY = "forecast_2027_demo"
_DOC_CACHE_MAX = 500
# Не больше двух одновременных загрузок в VK, чтобы не бить залпом по upload-серверам.
_UPLOAD_CONCURRENCY = 2
# Фото от сообщества с access_key переиспользуются между peer_id; документы —
# по (peer_id, sha256, filename), чтобы не упереться в привязку docs.getMessagesUploadServer.
_PHOTO_CACHE: dict[str, str] = {}
_DOC_CACHE: dict[tuple[int, str, str], str] = {}


@dataclass(frozen=True, slots=True)
class _UploadResult:
    attachment: str | None
    doc_attached: bool
    used_cache: bool
    used_env: bool = False
    attachments_count: int = 0
    photo_keys: tuple[str, ...] = ()
    doc_key: tuple[int, str, str] | None = None


def clear_attachment_cache() -> None:
    """Сбросить in-memory кеш загруженных VK-вложений (для тестов и ручной очистки)."""
    _PHOTO_CACHE.clear()
    _DOC_CACHE.clear()


def _configured_demo_attachments() -> str | None:
    """Прочитать FORECAST_2027_DEMO_ATTACHMENTS; без настроек в тестах — None."""
    try:
        raw = getattr(get_settings(), "forecast_2027_demo_attachments", None)
    except Exception:  # noqa: BLE001 — изолированные юнит-тесты без .env
        return None
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    return cleaned or None


def _env_demo_items(reply: Reply) -> list[str] | None:
    """Список готовых вложений витрины 2027 из .env, если заданы."""
    if reply.static_attachments_key != _DEMO_ATTACHMENTS_KEY:
        return None
    raw = _configured_demo_attachments()
    if not raw:
        return None
    items = [item.strip() for item in raw.split(",") if item.strip()]
    return items or None


def _store_doc_cache(key: tuple[int, str, str], value: str) -> None:
    if key in _DOC_CACHE:
        _DOC_CACHE.pop(key)
    elif len(_DOC_CACHE) >= _DOC_CACHE_MAX:
        _DOC_CACHE.pop(next(iter(_DOC_CACHE)))
    _DOC_CACHE[key] = value


def _invalidate_cache(upload: _UploadResult) -> None:
    for key in upload.photo_keys:
        _PHOTO_CACHE.pop(key, None)
    if upload.doc_key is not None:
        _DOC_CACHE.pop(upload.doc_key, None)


def _reply_text(reply: Reply, *, doc_attached: bool) -> str:
    """Подставить fallback-текст, если PDF-образец был нужен, но не прикрепился."""
    if (
        reply.document is not None
        and not doc_attached
        and reply.fallback_text_without_doc is not None
    ):
        return reply.fallback_text_without_doc
    return reply.text


def strip_markdown(text: str) -> str:
    """Убрать заголовки и жирное начертание: VK не отображает Markdown."""
    text = _HEADING.sub(lambda match: f"\n\n{match.group(1)}\n\n", text)
    text = _BOLD.sub(r"\1", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def split_text(text: str, limit: int = 4000) -> list[str]:
    """Разделить текст по абзацам, строкам или словам, не превышая limit."""
    if limit < 1:
        raise ValueError("limit должен быть положительным")
    parts: list[str] = []
    text = text.strip()
    while len(text) > limit:
        cut = 0
        for separator in ("\n\n", "\n", " "):
            cut = text.rfind(separator, 0, limit + 1)
            if cut > 0:
                break
        if cut <= 0:
            cut = limit
        parts.append(text[:cut].rstrip())
        text = text[cut:].lstrip()
    if text:
        parts.append(text)
    return parts


def keyboard_json(reply: Reply) -> str | None:
    """Собрать клавиатуру VK; неверные размеры или настройки дают ValueError."""
    if not reply.buttons:
        return None
    if len(reply.buttons) > (6 if reply.inline else 10):
        raise ValueError("Слишком много рядов клавиатуры")
    # Inline: VK режет не только ряды, но и сумму кнопок (ошибка 911 при >10).
    total = sum(len(row) for row in reply.buttons)
    if reply.inline and total > 10:
        raise ValueError("Inline-клавиатура VK: не больше 10 кнопок")
    rows = []
    for row in reply.buttons:
        if not 1 <= len(row) <= 5:
            raise ValueError("В ряду клавиатуры должно быть от 1 до 5 кнопок")
        buttons = []
        for button in row:
            item: dict[str, Any]
            if isinstance(button, Button):
                item = {
                    "action": {
                        "type": "text",
                        "label": button.label,
                        "payload": json.dumps(button.payload, ensure_ascii=False),
                    },
                    "color": button.color,
                }
            elif isinstance(button, LinkButton):
                item = {
                    "action": {
                        "type": "open_link",
                        "label": button.label,
                        "link": button.url,
                    }
                }
            elif isinstance(button, AppButton):
                settings = get_settings()
                if settings.vk_app_id is None or settings.vk_group_id is None:
                    raise ValueError("Для open_app нужны VK_APP_ID и VK_GROUP_ID")
                item = {
                    "action": {
                        "type": "open_app",
                        "label": button.label,
                        "app_id": settings.vk_app_id,
                        "owner_id": -settings.vk_group_id,
                        "hash": button.hash,
                    }
                }
            else:
                raise TypeError("Неизвестный тип кнопки")
            buttons.append(item)
        rows.append(buttons)
    keyboard: dict[str, Any] = {"inline": reply.inline, "buttons": rows}
    if not reply.inline:
        keyboard["one_time"] = False
    return json.dumps(keyboard, ensure_ascii=False)


def _payload(value: Any) -> dict | None:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return None
    return value if isinstance(value, dict) else None


def _random_id(peer_id: int, key: str, part: int) -> int:
    raw = f"vk_bot:{peer_id}:{key}:{part}".encode()
    return int.from_bytes(hashlib.sha256(raw).digest()[:4], "big") & 0x7FFFFFFF or 1


def member_check(vk_id: int) -> MemberCheck | None:
    """Проверка подписки на сообщество для ядра; None — гейт выключен в .env."""
    if not get_settings().vk_bot_gate_enabled:
        return None
    return lambda: api.is_group_member(vk_id)


def _split_job(outgoing: Sequence[Outgoing]) -> tuple[list[Reply], Job | None]:
    """Ответы до первой Job и сама Job; всё после Job ядро не возвращает."""
    replies: list[Reply] = []
    for item in outgoing:
        if isinstance(item, Job):
            return replies, item
        replies.append(item)
    return replies, None


async def _upload_attachments(
    peer_id: int,
    reply: Reply,
    user_id: int | None,
    *,
    bypass_cache: bool = False,
) -> _UploadResult:
    """Загрузить вложения для Reply (до _UPLOAD_CONCURRENCY параллельно, с кешем и .env).

    Отказ по любому вложению не роняет ответ: без прав «фотографии»/«документы»
    у ключа сообщества (ошибка 15) сообщение уходит текстом, ошибка остаётся в логе.
    """
    env_items = None if bypass_cache else _env_demo_items(reply)
    used_env = env_items is not None
    env_has_doc = bool(env_items) and any(item.startswith("doc") for item in env_items)
    if env_items is not None and (env_has_doc or reply.document is None):
        return _UploadResult(
            attachment=",".join(env_items),
            doc_attached=env_has_doc,
            used_cache=False,
            used_env=True,
            attachments_count=len(env_items),
        )

    cacheable = bool(reply.static_attachments_key)
    use_cache = cacheable and not bypass_cache
    used_cache = False

    # Слоты в исходном порядке: (kind, cache_key, cached_value_or_None).
    slots: list[tuple[str, Any, str | None]] = []
    tasks: list[Awaitable[str]] = []
    task_positions: list[int] = []
    semaphore = asyncio.Semaphore(_UPLOAD_CONCURRENCY)

    async def _bounded(coro: Awaitable[str]) -> str:
        async with semaphore:
            return await coro

    if env_items is not None:
        # Гибридный режим: в .env лежат только фото, документ дозагружаем ниже.
        for item in env_items:
            slots.append(("env_photo", None, item))
    else:
        images: list[bytes] = []
        if reply.image is not None:
            images.append(reply.image)
        images.extend(reply.images)
        for image in images:
            photo_key = hashlib.sha256(image).hexdigest() if cacheable else None
            cached = _PHOTO_CACHE.get(photo_key) if (use_cache and photo_key) else None
            idx = len(slots)
            slots.append(("photo", photo_key, cached))
            if cached is not None:
                used_cache = True
            else:
                tasks.append(_bounded(api.upload_message_photo(peer_id, image)))
                task_positions.append(idx)

    if reply.document is not None:
        doc = reply.document
        doc_key = (
            (peer_id, hashlib.sha256(doc.content).hexdigest(), doc.filename)
            if cacheable
            else None
        )
        cached = _DOC_CACHE.get(doc_key) if (use_cache and doc_key) else None
        idx = len(slots)
        slots.append(("doc", doc_key, cached))
        if cached is not None:
            used_cache = True
        else:
            tasks.append(
                _bounded(
                    api.upload_message_doc(
                        peer_id,
                        doc.content,
                        filename=doc.filename,
                        mime_type=doc.mime_type,
                    )
                )
            )
            task_positions.append(idx)

    results = await asyncio.gather(*tasks, return_exceptions=True) if tasks else []
    resolved: dict[int, str | BaseException] = dict(zip(task_positions, results, strict=True))

    attachments: list[str] = []
    used_photo_keys: list[str] = []
    used_doc_key: tuple[int, str, str] | None = None
    doc_attached = False

    for idx, (kind, key, cached) in enumerate(slots):
        if cached is not None:
            value: str | BaseException = cached
        else:
            value = resolved[idx]

        if isinstance(value, api.VkError):
            label = "картинка" if kind == "photo" else "документ"
            logger.warning(
                "VK-бот: %s не загрузилась user_id=%s: %s" if kind == "photo"
                else "VK-бот: %s не загрузился user_id=%s: %s",
                label,
                user_id,
                str(value)[:120],
            )
            continue
        if isinstance(value, BaseException):
            raise value

        attachments.append(value)
        if kind == "photo":
            if cacheable and isinstance(key, str):
                _PHOTO_CACHE[key] = value
                used_photo_keys.append(key)
        elif kind == "doc":
            doc_attached = True
            if cacheable and isinstance(key, tuple):
                _store_doc_cache(key, value)
                used_doc_key = key

    return _UploadResult(
        attachment=",".join(attachments) if attachments else None,
        doc_attached=doc_attached,
        used_cache=used_cache,
        used_env=used_env,
        attachments_count=len(attachments),
        photo_keys=tuple(used_photo_keys),
        doc_key=used_doc_key,
    )


async def _log_demo_sent(user_id: int, upload: _UploadResult) -> None:
    """Записать факт доставки витрины 2027 (без ПДн и без падения диалога)."""
    try:
        async with get_sessionmaker()() as session:
            await events.log(
                session,
                events.F2027_DEMO_SENT,
                user_id=user_id,
                doc_attached=upload.doc_attached,
                used_env=upload.used_env,
                attachments_count=upload.attachments_count,
            )
            await session.commit()
    except Exception as error:  # noqa: BLE001 — сбой аналитики не должен ронять доставку
        logger.warning(
            "VK-бот: не записали событие %s user_id=%s error_type=%s",
            events.F2027_DEMO_SENT,
            user_id,
            type(error).__name__,
        )


async def _send_replies(
    peer_id: int,
    key: str,
    replies: list[Reply],
    part_index: int,
    user_id: int | None,
) -> int:
    """Отправить ответы частями; вернуть следующий номер части или -1 при отказе VK."""
    for reply in replies:
        keyboard = keyboard_json(reply)
        upload = await _upload_attachments(peer_id, reply, user_id)
        parts = split_text(strip_markdown(_reply_text(reply, doc_attached=upload.doc_attached)))
        if not parts and (upload.attachment or keyboard):
            parts = [""]
        index = 0
        retried_fresh = False
        while index < len(parts):
            part = parts[index]
            # Вложения едут с первой частью, клавиатура — с последней.
            extra = (
                {"attachment": upload.attachment}
                if upload.attachment and index == 0
                else {}
            )
            try:
                result = await api.send_message(
                    peer_id,
                    part,
                    random_id=_random_id(peer_id, key, part_index),
                    keyboard=keyboard if index == len(parts) - 1 else None,
                    **extra,
                )
            except api.VkError:
                if (upload.used_cache or upload.used_env) and index == 0 and not retried_fresh:
                    logger.warning(
                        "VK-бот: кеш/env вложений отклонён, перезагружаем user_id=%s",
                        user_id,
                    )
                    _invalidate_cache(upload)
                    upload = await _upload_attachments(
                        peer_id, reply, user_id, bypass_cache=True
                    )
                    parts = split_text(
                        strip_markdown(
                            _reply_text(reply, doc_attached=upload.doc_attached)
                        )
                    )
                    if not parts and (upload.attachment or keyboard):
                        parts = [""]
                    retried_fresh = True
                    continue
                raise
            if result.error_code is not None:
                logger.warning(
                    "VK-бот: отказ отправки user_id=%s code=%s", user_id, result.error_code
                )
                return -1
            part_index += 1
            index += 1
        if reply.static_attachments_key == _DEMO_ATTACHMENTS_KEY and user_id is not None:
            await _log_demo_sent(user_id, upload)
    return part_index


async def deliver(
    peer_id: int, key: str, outgoing: Sequence[Outgoing], user_id: int
) -> None:
    """Отправить ответы ядра, выполняя Job по очереди; исключения не глотает.

    key — основа random_id: повтор с тем же key VK не задвоит.
    """
    part_index = 0
    while True:
        replies, job = _split_job(outgoing)
        part_index = await _send_replies(peer_id, key, replies, part_index, user_id)
        if part_index < 0 or job is None:
            return
        # Долгая работа (разбор 30–60 с) — в своей сессии, уже после «считаю».
        async with get_sessionmaker()() as session:
            job_user = await users.get_by_id(session, user_id)
            if job_user is None:
                return
            outgoing = await router.run_job(session, job_user, job)
            await session.commit()


async def process_message(obj: dict[str, Any]) -> None:
    """Обработать личное message_new после ответа Callback; ошибки логируются без ПД."""
    message = obj.get("message") or {}
    sender = message.get("from_id")
    peer_id = message.get("peer_id")
    message_id = message.get("conversation_message_id")
    if (
        message.get("out")
        or not isinstance(sender, int)
        or sender <= 0
        or not isinstance(peer_id, int)
        or peer_id != sender
        or not isinstance(message_id, int)
    ):
        return
    user_id = None
    try:
        async with get_sessionmaker()() as session:
            user = await users.get_or_create(
                session,
                platform=Platform.VK,
                external_id=str(sender),
                source="vk_group",
                subscribed=False,
            )
            user_id = user.id
            # ref приходит только с первым сообщением после перехода по vk.me/…?ref=.
            ref = message.get("ref")
            if isinstance(ref, str) and ref:
                ref_source = message.get("ref_source")
                await events.log(
                    session,
                    events.BOT_REF,
                    user_id=user.id,
                    ref=ref[:64],
                    ref_source=ref_source[:64] if isinstance(ref_source, str) else None,
                )
            incoming = Incoming(
                platform="vk",
                external_id=str(sender),
                text=message.get("text") or "",
                payload=_payload(message.get("payload")),
                ref=message.get("ref"),
            )
            outgoing = await router.handle(
                session, user, incoming, is_member=member_check(sender)
            )
            # Сохраняем состояние до отправки: следующий ответ уже относится к нему.
            await session.commit()

        await deliver(peer_id, str(message_id), outgoing, user_id)
    except Exception as error:  # noqa: BLE001 — ошибка фона не должна менять ответ Callback
        # VkError — ответ API (код/описание), без текста человека. Остальное —
        # только тип: str(error) может содержать дату рождения из исключения.
        detail = str(error)[:120] if isinstance(error, api.VkError) else "-"
        logger.error(
            "VK-бот: сбой user_id=%s error_type=%s detail=%s",
            user_id,
            type(error).__name__,
            detail,
        )


def owner_command(obj: dict[str, Any]) -> tuple[int, int, str] | None:
    """Исходящее сообщение сообщества со «стоп»/«старт»: (peer_id, cmid, текст), иначе None.

    message_reply приходит и на ответы самого бота — их отсекает текст: таких слов бот не пишет.
    """
    # В 5.199 message_reply — сам объект сообщения; вложенный message — на случай смены формы.
    message = obj.get("message") if isinstance(obj.get("message"), dict) else obj
    peer_id = message.get("peer_id")
    message_id = message.get("conversation_message_id")
    text = message.get("text")
    if (
        not isinstance(peer_id, int)
        or not 0 < peer_id < 2_000_000_000
        or not isinstance(message_id, int)
        or not isinstance(text, str)
        or not router.is_owner_command(text)
    ):
        return None
    return peer_id, message_id, text


async def process_owner_message(obj: dict[str, Any]) -> None:
    """«стоп»/«старт» владельца: пауза бота для этого человека и удаление команды из переписки."""
    command = owner_command(obj)
    if command is None:
        return
    peer_id, message_id, text = command
    user_id = None
    try:
        async with get_sessionmaker()() as session:
            user = await users.get_or_create(
                session,
                platform=Platform.VK,
                external_id=str(peer_id),
                source="vk_group",
                subscribed=False,
            )
            user_id = user.id
            await router.handle_owner(session, user, text)
            await session.commit()
        await api.delete_message(peer_id, message_id)
    except Exception as error:  # noqa: BLE001 — ошибка фона не должна менять ответ Callback
        logger.error(
            "VK-бот: сбой команды владельца user_id=%s error_type=%s",
            user_id,
            type(error).__name__,
        )
