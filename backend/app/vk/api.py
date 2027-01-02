"""Вызовы VK API от имени сообщества: messages.send/delete, фото в сообщение, groups.isMember, users.get.

Место в слоях: services/рассылка и страница разбора → ЭТОТ ФАЙЛ →
api.vk.ru. Ни базы, ни наших пользователей здесь нет: на вход идут
числовые идентификаторы VK, на выход — что ответил VK по каждому из них.

ОТКАЗ КОНКРЕТНОМУ ЧЕЛОВЕКУ — ЭТО ДАННЫЕ, А НЕ ИСКЛЮЧЕНИЕ

Один вызов уходит сразу на сотню адресатов, и VK отвечает по каждому
отдельно: кому-то message_id, кому-то ошибка 901 «не разрешал писать».
Такой ответ — успех вызова, и превращать его в исключение нельзя: упало бы
письмо остальным девяноста девяти. Поэтому SendResult отдаётся списком, а
решение (погасить разрешение в базе) принимает слой выше — у него есть
база, у нас её нет.

Исключение VkError бросается только там, где сорвался ВЕСЬ вызов: сеть,
5xx, протухший ключ сообщества.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

import httpx

from app.config import get_settings

logger = logging.getLogger(__name__)

BASE_URL = "https://api.vk.ru/method/"

# Версия API фиксирована намеренно: VK меняет форму ответов между версиями
# (в 5.103 поля message_new переехали в object.message), и «последняя» —
# это ответ, который однажды приедет другим без единой правки у нас.
API_VERSION = "5.199"

# Больше сотни идентификаторов messages.send не принимает — это предел
# метода, а не наша осторожность.
MAX_RECIPIENTS = 100

# Пауза между пачками. Ключу сообщества VK разрешает около 20 запросов в
# секунду, так что 0.34 с — запас втрое; смысл не в лимите, а в том, чтобы
# рассылка на тысячу человек не выглядела всплеском.
PAUSE_BETWEEN_CHUNKS = 0.34

TIMEOUT = httpx.Timeout(connect=10.0, read=30.0, write=10.0, pool=10.0)
# Для загрузки файлов (PNG до 1.5 МБ и PDF ~700 КБ) даём увеличенный write/read-таймаут.
UPLOAD_TIMEOUT = httpx.Timeout(connect=10.0, read=60.0, write=30.0, pool=10.0)

# Сколько раз повторяем вызов, сорвавшийся целиком.
MAX_ATTEMPTS = 3
# Сколько раз повторяем полный цикл загрузки (новый upload_url на каждой попытке).
UPLOAD_MAX_ATTEMPTS = 3

# Больше тысячи идентификаторов users.get за вызов не принимает.
MAX_USERS_GET = 1000

# --- Коды ошибок VK, которые разбирает вызывающий -------------------------
# Полный список — dev.vk.ru/ru/method/messages.send. Здесь только те, что
# меняют наши данные или поведение.

# Не разрешал сообществу писать (или отозвал разрешение, а событие до нас
# не доехало). Главный код рассылки: по нему гасится vk_messages_allowed_at.
ERROR_NO_PERMISSION = 901

# Запрещают настройки приватности человека. Отличается от 901 тем, что от
# нашего разрешения не зависит и сам собой не пройдёт.
ERROR_PRIVACY = 902

# Мы у него в чёрном списке.
ERROR_BLACKLISTED = 900

# Спам-ограничение НА НАС. Не про адресата: продолжать рассылку в этот
# момент — верный путь к блокировке сообщества.
ERROR_SPAM_LIMIT = 984

# Временные коды VK API, на которых есть смысл повторить запрос:
# 1 — неизвестная ошибка, 6 — слишком много запросов, 10 — внутренняя ошибка сервера.
ERROR_UNKNOWN = 1
ERROR_TOO_MANY = 6
ERROR_INTERNAL = 10
ERROR_ACCESS_DENIED = 15
RETRYABLE_ERRORS = frozenset({ERROR_UNKNOWN, ERROR_TOO_MANY, ERROR_INTERNAL})

# Коды, означающие «этому человеку не доставить, пока он сам чего-то не
# изменит». Отдельно от 901: тот про НАШЕ разрешение, которое возвращается
# нажатием кнопки, а эти два — про решения человека у себя, о смене которых
# VK нам не сообщает вовсе.
UNDELIVERABLE = frozenset({ERROR_BLACKLISTED, ERROR_PRIVACY})


class VkError(RuntimeError):
    """Вызов не состоялся целиком: сеть, 5xx, негодный ключ сообщества."""

    def __init__(self, message: str, *, code: int | None = None) -> None:
        super().__init__(message)
        self.code = code


class _RetryableUploadError(VkError):
    """Временный сбой загрузки файла: повтор запрашивает свежий upload_url."""


@dataclass(slots=True)
class SendResult:
    """Что VK ответил про ОДНОГО адресата.

    error_code=None — доставлено, в message_id лежит идентификатор письма.
    Иначе message_id пуст, а в error_code код из таблицы выше.
    """

    user_id: int
    message_id: int | None = None
    error_code: int | None = None
    error_text: str = ""

    @property
    def delivered(self) -> bool:
        return self.error_code is None


@lru_cache(maxsize=1)
def _client() -> httpx.AsyncClient:
    """Один AsyncClient на процесс; ключ читается лениво (см. config.py)."""
    token = get_settings().vk_group_secure_key
    # Ключа доступа сообщества в .env нет, слать нечем — падаем здесь, иначе
    # разбираться придётся по их ошибке 5 «authorization failed».
    if token is None:
        raise VkError("Рассылка выключена: в .env нет VK_GROUP_SECURE_KEY")
    return httpx.AsyncClient(
        base_url=BASE_URL,
        timeout=TIMEOUT,
        # Ключ заголовком, хотя VK принимает и параметр access_token в теле:
        # параметры запросов оседают в логах прокси целиком, заголовок — нет.
        # Оба способа проверены на groups.getById 24.08.2026.
        params={"v": API_VERSION},
        headers={"Authorization": f"Bearer {token.get_secret_value()}"},
    )


@lru_cache(maxsize=1)
def _wall_client() -> httpx.AsyncClient:
    """Клиент VK API с ключом для стены (VK_WALL_TOKEN или VK_GROUP_SECURE_KEY)."""
    settings = get_settings()
    token = settings.vk_wall_token or settings.vk_group_secure_key
    if token is None:
        raise VkError("Стена выключена: в .env нет VK_WALL_TOKEN / VK_GROUP_SECURE_KEY")
    return httpx.AsyncClient(
        base_url=BASE_URL,
        timeout=TIMEOUT,
        params={"v": API_VERSION},
        headers={"Authorization": f"Bearer {token.get_secret_value()}"},
    )


async def close_client() -> None:
    """Закрыть соединения на shutdown приложения (lifespan FastAPI)."""
    if _client.cache_info().currsize:
        await _client().aclose()
        _client.cache_clear()
    if _wall_client.cache_info().currsize:
        await _wall_client().aclose()
        _wall_client.cache_clear()


async def send_message(
    peer_id: int,
    text: str,
    *,
    random_id: int,
    keyboard: str | None = None,
    attachment: str | None = None,
) -> SendResult:
    """Отправить ответ в один диалог; отказ адресату возвращается в результате.

    attachment — строка вложений через запятую («photo-1_2,doc-1_3»).
    """
    results = await _send_chunk([peer_id], text, random_id, keyboard, attachment)
    if len(results) != 1:
        raise VkError("VK messages.send: нет результата для одного адресата")
    return results[0]


async def send_messages(
    user_ids: list[int], text: str, *, random_id: int, keyboard: str | None = None
) -> list[SendResult]:
    """Отправить один и тот же текст пачке людей. Результат — на каждого.

    random_id задаёт вызывающий и обязан делать это ОСМЫСЛЕННО: VK хранит
    его час и отбрасывает повторную отправку с тем же значением. Число,
    производное от «кому и за какой день», делает перезапуск рассылки
    безвредным; случайное превращает его во вторую копию письма.

    keyboard — готовый JSON клавиатуры (app.vk.bot.keyboard_json); None
    отправляет письмо без кнопок.

    Список режется на пачки по 100 — предел метода. Бросает VkError, если
    сорвался весь вызов; отказ отдельному человеку возвращается в списке.
    """
    results: list[SendResult] = []
    for start in range(0, len(user_ids), MAX_RECIPIENTS):
        chunk = user_ids[start : start + MAX_RECIPIENTS]
        results.extend(await _send_chunk(chunk, text, random_id, keyboard))
        # Пауза только между пачками, не после последней.
        if start + MAX_RECIPIENTS < len(user_ids):
            await asyncio.sleep(PAUSE_BETWEEN_CHUNKS)
    return results


async def _send_chunk(
    user_ids: list[int],
    text: str,
    random_id: int,
    keyboard: str | None = None,
    attachment: str | None = None,
) -> list[SendResult]:
    """Один вызов messages.send на пачку до ста человек."""
    data: dict[str, Any] = {
        # peer_ids, а не user_ids: последний VK не принимает с версии 5.138
        # («user_ids is deprecated», ошибка 100), а мы ходим на 5.199. Для
        # личных сообщений peer_id совпадает с идентификатором человека, и
        # параметр доступен только ключу сообщества — у нас он и есть.
        "peer_ids": ",".join(str(uid) for uid in user_ids),
        "message": text,
        "random_id": random_id,
        # Упоминания вида @id123 в тексте не подсвечиваем: текст пишет LLM,
        # и случайная «собака» не должна дёргать посторонних людей.
        "disable_mentions": 1,
    }
    # Пустой keyboard не отправляем вовсе: VK на "" отвечает ошибкой разбора.
    if keyboard:
        data["keyboard"] = keyboard
    if attachment:
        data["attachment"] = attachment
    payload = await _request("messages.send", data)

    # На пачку VK отвечает массивом объектов, по одному на адресата. Иногда
    # (замечено на одном адресате) — просто числом message_id.
    if isinstance(payload, int):
        return [SendResult(user_id=user_ids[0], message_id=payload)]

    results: list[SendResult] = []
    for item in payload if isinstance(payload, list) else []:
        # peer_id для личных сообщений совпадает с идентификатором человека.
        user_id = item.get("peer_id") or item.get("user_id")
        error = item.get("error") or {}
        results.append(
            SendResult(
                user_id=int(user_id) if user_id else 0,
                message_id=item.get("message_id"),
                error_code=error.get("code"),
                error_text=str(error.get("description", "")),
            )
        )
    return results


def _detect_image_meta(image: bytes) -> tuple[str, str]:
    """Определить имя файла и MIME-тип по сигнатуре байтов (JPEG или PNG)."""
    if image.startswith(b"\xff\xd8"):
        return "card.jpg", "image/jpeg"
    return "card.png", "image/png"


def _upload_error_detail(uploaded: dict[str, Any]) -> str:
    """Короткая причина отказа upload-сервера из JSON-ответа (без ПДн)."""
    parts = [
        str(uploaded[key]).strip()
        for key in ("error", "error_descr")
        if uploaded.get(key) not in (None, "")
    ]
    return ": ".join(parts)[:120]


async def _post_upload(
    upload_url: str, *, files: dict[str, Any], label: str
) -> dict[str, Any]:
    """Один POST файла на upload-сервер VK; при временном сбое бросает _RetryableUploadError."""
    try:
        # Отдельный клиент: адрес загрузки — чужой хост, ключ сообщества ему не шлём.
        async with httpx.AsyncClient(timeout=UPLOAD_TIMEOUT) as client:
            resp = await client.post(upload_url, files=files)
    except httpx.HTTPError as e:
        raise _RetryableUploadError(f"VK: загрузка {label} не удалась: сеть: {type(e).__name__}") from e

    status_code = getattr(resp, "status_code", 200)
    if status_code >= 500:
        raise _RetryableUploadError(f"VK: загрузка {label} не удалась: HTTP {status_code}")

    try:
        uploaded = resp.json()
    except ValueError as e:
        raise _RetryableUploadError(f"VK: загрузка {label} не удалась: не JSON: {e}") from e

    if not isinstance(uploaded, dict):
        raise _RetryableUploadError(f"VK: сервер загрузки вернул неожиданный ответ ({label})")
    return uploaded


async def _retry_upload(label: str, operation: Callable[[], Awaitable[str]]) -> str:
    """Повторить полный цикл загрузки (со свежим upload_url) до UPLOAD_MAX_ATTEMPTS раз."""
    for attempt in range(1, UPLOAD_MAX_ATTEMPTS + 1):
        try:
            return await operation()
        except _RetryableUploadError as e:
            last_error: VkError = e
        except VkError as e:
            # code=15 (нет прав) и любые постоянные коды повторять бессмысленно.
            if e.code is None or e.code not in RETRYABLE_ERRORS:
                raise
            last_error = e

        if attempt >= UPLOAD_MAX_ATTEMPTS:
            raise last_error
        logger.warning("VK upload (%s): попытка %s не удалась (%s)", label, attempt, last_error)
        await asyncio.sleep(0.5 * 2 ** (attempt - 1))

    raise VkError(f"VK: загрузка {label} не удалась")


async def upload_message_photo(peer_id: int, image: bytes) -> str:
    """Загрузить JPEG/PNG для сообщения в этот диалог; вернуть строку вложения.

    Три вызова: адрес загрузки → файл → сохранение. Ключу сообщества нужно
    право «фотографии»; без него VK отвечает ошибкой 15 — это VkError без
    повтора, и вызывающий отправляет сообщение без картинки.
    """
    filename, mime_type = _detect_image_meta(image)

    async def _attempt() -> str:
        server = await _request("photos.getMessagesUploadServer", {"peer_id": peer_id})
        upload_url = server.get("upload_url") if isinstance(server, dict) else None
        if not upload_url:
            raise _RetryableUploadError("VK photos.getMessagesUploadServer: нет upload_url")

        uploaded = await _post_upload(
            upload_url,
            files={"photo": (filename, image, mime_type)},
            label="фото",
        )
        # Пустой photo ("[]") — VK файл не принял или узел сбоит.
        if uploaded.get("photo") in (None, "", "[]"):
            detail = _upload_error_detail(uploaded)
            suffix = f" ({detail})" if detail else ""
            raise _RetryableUploadError(f"VK: сервер загрузки не принял фото{suffix}")

        saved = await _request(
            "photos.saveMessagesPhoto",
            {
                "photo": uploaded["photo"],
                "server": uploaded.get("server"),
                "hash": uploaded.get("hash"),
            },
        )
        if not isinstance(saved, list) or not saved:
            raise _RetryableUploadError("VK photos.saveMessagesPhoto: пустой ответ")
        photo = saved[0]
        attachment = f"photo{photo['owner_id']}_{photo['id']}"
        # access_key нужен, когда фото не публичное: без него адресат видит пустое вложение.
        if photo.get("access_key"):
            attachment += f"_{photo['access_key']}"
        return attachment

    return await _retry_upload("фото", _attempt)


async def upload_message_doc(
    peer_id: int,
    content: bytes,
    *,
    filename: str,
    mime_type: str = "application/pdf",
) -> str:
    """Загрузить документ для сообщения в этот диалог; вернуть строку вложения.

    Три вызова: docs.getMessagesUploadServer → POST файла → docs.save.
    Ключу сообщества нужно право «документы»; без него VK отвечает ошибкой 15 (VkError без повтора).
    """

    async def _attempt() -> str:
        server = await _request(
            "docs.getMessagesUploadServer", {"peer_id": peer_id, "type": "doc"}
        )
        upload_url = server.get("upload_url") if isinstance(server, dict) else None
        if not upload_url:
            raise _RetryableUploadError("VK docs.getMessagesUploadServer: нет upload_url")

        uploaded = await _post_upload(
            upload_url,
            files={"file": (filename, content, mime_type)},
            label="документа",
        )
        file_field = uploaded.get("file")
        if not file_field:
            detail = _upload_error_detail(uploaded)
            suffix = f" ({detail})" if detail else ""
            raise _RetryableUploadError(f"VK: сервер загрузки не принял документ{suffix}")

        saved = await _request("docs.save", {"file": file_field, "title": filename})
        doc = _extract_saved_doc(saved)
        if doc is None:
            raise _RetryableUploadError("VK docs.save: пустой ответ")
        attachment = f"doc{doc['owner_id']}_{doc['id']}"
        if doc.get("access_key"):
            attachment += f"_{doc['access_key']}"
        return attachment

    return await _retry_upload("документа", _attempt)


def _extract_saved_doc(saved: Any) -> dict[str, Any] | None:
    """Достать объект документа из ответа docs.save (dict в 5.199 или list)."""
    if isinstance(saved, dict):
        inner = saved.get("doc")
        if isinstance(inner, dict) and "owner_id" in inner and "id" in inner:
            return inner
        if "owner_id" in saved and "id" in saved:
            return saved
    if (
        isinstance(saved, list)
        and saved
        and isinstance(saved[0], dict)
        and "owner_id" in saved[0]
        and "id" in saved[0]
    ):
        return saved[0]
    return None


async def delete_message(peer_id: int, conversation_message_id: int) -> bool:
    """Удалить сообщение диалога у обеих сторон. False — VK отказал (лог без id человека).

    VK позволяет удалить для всех только в течение 24 часов после отправки.
    """
    try:
        await _request(
            "messages.delete",
            {"peer_id": peer_id, "cmids": conversation_message_id, "delete_for_all": 1},
        )
    except VkError as e:
        logger.warning("VK messages.delete не удалось: %s", e)
        return False
    return True


async def is_group_member(user_id: int) -> bool | None:
    """Состоит ли человек в нашем сообществе. None — ответа нет.

    None означает «неизвестно»: в .env нет ключа или VK_GROUP_ID, VK не
    ответил или запретил метод ключу сообщества. Это не ошибка для
    вызывающего — страница на «неизвестно» просто показывает кнопку
    «Подписаться», как показывала всем до этой проверки.

    Ошибку наружу не выпускаем намеренно: разбор карты не должен падать
    из-за того, что не удалось выяснить состояние кнопки.
    """
    group_id = get_settings().vk_group_id
    if group_id is None:
        return None
    try:
        payload = await _request(
            "groups.isMember", {"group_id": group_id, "user_id": user_id}
        )
    except VkError as e:
        # Идентификатор человека в лог не пишем: он и есть персональные
        # данные (CLAUDE.md), а для разбора причины хватает текста ошибки.
        logger.warning("VK groups.isMember не ответил: %s", e)
        return None
    # Ответ метода — 1 или 0; с extended=1 был бы объект, но он нам не нужен.
    return bool(payload)


async def get_full_names(user_ids: list[int]) -> dict[int, str]:
    """«Имя Фамилия» из профиля VK по каждому id. Без ответа VK — пустой словарь.

    Удалённые и заблокированные страницы в словарь не попадают: VK отдаёт их
    с именем «DELETED». Ошибку наружу не выпускаем — имя нужно только
    админке, и вход в приложение из-за него падать не должен.
    """
    names: dict[int, str] = {}
    for start in range(0, len(user_ids), MAX_USERS_GET):
        chunk = user_ids[start : start + MAX_USERS_GET]
        try:
            payload = await _request(
                "users.get", {"user_ids": ",".join(str(uid) for uid in chunk)}
            )
        except VkError as e:
            logger.warning("VK users.get не ответил: %s", e)
            return names
        for item in payload if isinstance(payload, list) else []:
            if item.get("deactivated"):
                continue
            full = f"{item.get('first_name', '')} {item.get('last_name', '')}".strip()
            if full:
                names[int(item["id"])] = full
    return names


async def resolve_screen_name(screen_name: str) -> int | None:
    """VK id человека по короткому имени из ссылки (vk.ru/durov).

    None — имя принадлежит сообществу или приложению, не существует, или VK
    не ответил: для поиска в админке всё это значит «не нашли».
    """
    try:
        payload = await _request("utils.resolveScreenName", {"screen_name": screen_name})
    except VkError as e:
        logger.warning("VK utils.resolveScreenName не ответил: %s", e)
        return None
    # На несуществующее имя VK отвечает пустым списком, а не ошибкой.
    if not isinstance(payload, dict) or payload.get("type") != "user":
        return None
    object_id = payload.get("object_id")
    return int(object_id) if isinstance(object_id, int) else None


async def create_wall_comment(
    post_id: int,
    text: str,
    *,
    reply_to_comment: int | None = None,
    guid: str | None = None,
) -> int:
    """Ответить от имени сообщества под постом стены; вернуть comment_id."""
    group_id = get_settings().vk_group_id
    if group_id is None:
        raise VkError("VK wall.createComment: не задан VK_GROUP_ID")
    data: dict[str, Any] = {
        "owner_id": -group_id,
        "post_id": post_id,
        "from_group": 1,
        "message": text,
    }
    if reply_to_comment is not None:
        data["reply_to_comment"] = reply_to_comment
    if guid:
        data["guid"] = guid
    payload = await _request("wall.createComment", data, client=_wall_client())
    if isinstance(payload, dict) and isinstance(payload.get("comment_id"), int):
        return int(payload["comment_id"])
    return 0


async def _request(
    method: str,
    data: dict[str, Any],
    *,
    client: httpx.AsyncClient | None = None,
) -> Any:
    """Вызвать метод API и вернуть содержимое поля response.

    Повторяет попытку на сетевом сбое, 5xx и временных кодах {1, 6, 10} —
    на всём, что зависит от момента, а не от того, что мы просим. Бросает
    VkError, когда попытки кончились.
    """
    http = client or _client()
    last_error: str = ""
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            resp = await http.post(method, data=data)
        except httpx.HTTPError as e:
            # Текст httpx содержит адрес, но не тело запроса — ключа в нём нет.
            last_error = f"сеть: {e}"
        else:
            if resp.status_code >= 500:
                last_error = f"HTTP {resp.status_code}"
            else:
                try:
                    body = resp.json()
                except ValueError as e:
                    raise VkError(f"VK вернул не JSON: {e}") from e

                error = body.get("error")
                if error is None:
                    return body.get("response")

                code = error.get("error_code")
                message = error.get("error_msg", "")
                if code not in RETRYABLE_ERRORS:
                    # Ошибка про сам запрос: негодный ключ, нет прав,
                    # спам-ограничение. Повтор ничего не изменит.
                    raise VkError(
                        f"VK {method}: ошибка {code} — {message}",
                        code=code if isinstance(code, int) else None,
                    )
                last_error = f"ошибка {code} — {message}"

        # Растущая пауза: 0.5, 1, 2 секунды. Повторять сразу бессмысленно
        # там, где нас просят сбавить темп.
        if attempt < MAX_ATTEMPTS:
            await asyncio.sleep(0.5 * 2 ** (attempt - 1))
            logger.warning("VK %s: попытка %s не удалась (%s)", method, attempt, last_error)

    raise VkError(f"VK {method} недоступен после {MAX_ATTEMPTS} попыток: {last_error}")
