"""Черновик, правки, сборка PDF и доставка прогноза на 2027 год из админки.

Место в цепочке: web/routes/admin.py → ЭТОТ МОДУЛЬ → vip (заказ), llm
(forecast_2027, forecast_2027_edit), forecast_2027_editor, forecast_2027_pdf, vk.
Колонка orders.forecast_pdf объявлена с deferred=True, поэтому чтение и
проверка наличия PDF делаются безопасно (через inspect или явный SELECT).
Персональные данные в логи и события не пишутся.
"""

from __future__ import annotations

import logging
import re
import zlib
from collections.abc import Mapping
from datetime import UTC, date, datetime
from types import ModuleType
from typing import Any

from pydantic import SecretStr, ValidationError
from sqlalchemy import func, inspect, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.llm import client as llm
from app.llm.prompts import forecast_2027 as forecast_2027_prompt
from app.llm.prompts import forecast_2027_edit
from app.llm.prompts.forecast_2027 import DraftWarning
from app.models import ClientGender, Order
from app.services import events, forecast_2027_editor, forecast_2027_pdf, vip
from app.services.vip import VipOrder
from app.services.vip_draft import VipDraftError
from app.vk import api as vk_api

logger = logging.getLogger(__name__)

BONUS_TEXT = "Остались 2–3 вопроса по прогнозу? Просто напиши сюда в личку."


def models() -> dict[str, str]:
    """Список моделей для карточки прогноза 2027 (с учётом настройки .env)."""
    return forecast_2027_prompt.resolve_models()


def default_model() -> str:
    """Модель по умолчанию для генерации и правок прогноза 2027."""
    return next(iter(models()))


def _resolve_model(model: str | None) -> str:
    available = models()
    if not model:
        return default_model()
    if model not in available:
        raise VipDraftError(f"Модели {model} нет в списке")
    return model


def _llm_overrides() -> tuple[str | None, SecretStr | None]:
    try:
        settings = get_settings()
    except ValidationError:
        return None, None
    return settings.forecast_2027_llm_base_url, settings.forecast_2027_llm_api_key


def recipient_info(item: VipOrder) -> dict[str, Any]:
    """Сведения о получателе прогноза 2027 из forecast_data для карточки и PDF."""
    data = item.order.forecast_data or {}
    rec = data.get("recipient") or {}
    calc = data.get("calc") or {}
    place = rec.get("place") or {}

    date_raw = rec.get("date")
    birth_date_ru = ""
    birth_date_short = ""
    if date_raw:
        bdate = date.fromisoformat(str(date_raw))
        birth_date_ru = forecast_2027_prompt.format_birth_date_ru(bdate)
        birth_date_short = f"{bdate:%d.%m.%Y}"

    place_label = str(place.get("label") or "")
    city = place_label.split(",")[0].strip()
    time_known = bool(rec.get("time_known"))
    birth_time = str(rec.get("time") or "") if time_known else ""
    sun_sign = str((((calc.get("natal") or {}).get("points") or {}).get("Солнце") or {}).get("sign") or "")

    return {
        "has_data": bool(date_raw),
        "name": str(rec.get("name") or "").strip(),
        "gender": str(rec.get("gender") or ""),
        "birth_date_ru": birth_date_ru,
        "birth_date_short": birth_date_short,
        "birth_time": birth_time,
        "time_known": time_known,
        "city": city,
        "place_label": place_label,
        "tz": str(place.get("tz") or ""),
        "sun_sign": sun_sign,
        "is_gift": bool(data.get("is_gift")),
        "gift_from": data.get("gift_from"),
        "ref": data.get("ref"),
    }


def recipient_summary(item: VipOrder) -> str:
    """Короткая строка получателя для списка /admin/vip."""
    info = recipient_info(item)
    if not info["has_data"]:
        return "данные удалены"
    name = info["name"] or "Без имени"
    return f"{name} · {info['birth_date_short']}"


def profile_meta(item: VipOrder) -> dict[str, Any]:
    """Обложечные метаданные заказа для сборки profile PDF."""
    info = recipient_info(item)
    return {
        "name": info["name"] or "Читатель",
        "birth_date_human": info["birth_date_ru"],
        "birth_time": info["birth_time"],
        "has_birth_time": info["time_known"],
        "city": info["city"],
        "sun_sign_label": info["sun_sign"],
        "gift_from": info["gift_from"] if info["is_gift"] else None,
    }


def pdf_filename(item: VipOrder) -> str:
    """Имя файла PDF-документа для отправки в VK и предпросмотра."""
    name = recipient_info(item)["name"]
    safe = re.sub(r"[^\w-]+", "_", name).strip("_")[:40]
    return f"Личный_прогноз_2027_{safe}.pdf" if safe else "Личный_прогноз_2027.pdf"


def _loaded_pdf(order: Order) -> tuple[bool, bytes | None]:
    # forecast_pdf объявлена с deferred=True: прямое обращение без проверки unloaded
    # на объекте из БД вызывает ленивый SQL и MissingGreenlet в asyncpg.
    state = inspect(order)
    if "forecast_pdf" not in state.unloaded:
        return True, order.forecast_pdf
    # На новом (transient/pending) объекте в памяти строки в БД нет.
    if state.transient or state.pending:
        return True, None
    return False, None


async def load_pdf(session: AsyncSession, item: VipOrder) -> bytes | None:
    """Безопасно читает байты собранного PDF из объекта заказа или из БД."""
    loaded, data = _loaded_pdf(item.order)
    if loaded:
        return data
    return await session.scalar(select(Order.forecast_pdf).where(Order.id == item.order.id))


async def pdf_size_bytes(session: AsyncSession, item: VipOrder) -> int | None:
    """Безопасно возвращает размер собранного PDF в байтах (без загрузки всего BLOB при deferred)."""
    loaded, data = _loaded_pdf(item.order)
    if loaded:
        return len(data) if data else None
    size = await session.scalar(
        select(func.octet_length(Order.forecast_pdf)).where(Order.id == item.order.id)
    )
    return int(size) if size else None


def _gender_of(item: VipOrder) -> ClientGender | None:
    if item.order.client_gender is not None:
        return item.order.client_gender
    raw = recipient_info(item)["gender"]
    if not raw:
        return None
    try:
        return ClientGender(raw)
    except ValueError:
        return None


async def _load(
    session: AsyncSession, order_id: int, *, allow_delivered: bool = False
) -> VipOrder:
    item = await vip.get_order(session, order_id)
    if item is None:
        raise VipDraftError(f"VIP-заказа №{order_id} нет")
    if not item.is_forecast_2027:
        raise VipDraftError("Этот заказ не является прогнозом на 2027 год")
    if not allow_delivered and item.order.delivered_at is not None:
        raise VipDraftError("Прогноз уже отправлен — менять его нельзя")
    data = item.order.forecast_data or {}
    if not data.get("calc") or not (data.get("recipient") or {}).get("date"):
        raise VipDraftError("Данные прогноза удалены — черновик строить не по чему")
    return item


async def _generate(prompt: ModuleType, user_prompt: str, order_id: int, model: str) -> str:
    base_url, api_key = _llm_overrides()
    try:
        result = await llm.chat(
            prompt.SYSTEM,
            user_prompt,
            model=model,
            temperature=prompt.TEMPERATURE,
            max_tokens=prompt.MAX_TOKENS,
            reasoning_effort=prompt.REASONING_EFFORT,
            base_url=base_url,
            api_key=api_key,
        )
    except llm.LLMError as exc:
        logger.error("Заказ 2027 %s: %s на %s не ответил: %s", order_id, prompt.VERSION, model, exc)
        label = models().get(model, model)
        raise VipDraftError(f"{label} не ответил — попробуй ещё раз") from exc

    logger.info(
        "Заказ 2027 %s: %s на %s, ответ %d симв., %d ток.",
        order_id,
        prompt.VERSION,
        model,
        len(result.text),
        result.usage.completion_tokens,
    )
    try:
        content = prompt.parse_or_raise(result.text)
    except (ValueError, TypeError) as exc:
        raise VipDraftError(f"Ответ модели не разобрался ({exc}) — попробуй ещё раз") from exc
    return prompt.to_draft(content)


async def _render_pdf_bytes(item: VipOrder, draft_json: str) -> bytes:
    try:
        content = forecast_2027_prompt.parse_or_raise(draft_json)
    except (ValueError, TypeError) as exc:
        raise VipDraftError(f"JSON черновика некорректен: {exc}") from exc
    profile = forecast_2027_prompt.build_profile(content, **profile_meta(item))
    calc = (item.order.forecast_data or {}).get("calc") or {}
    curve = calc.get("monthly_curve_2027") or []
    try:
        return await forecast_2027_pdf.render_pdf(profile, curve)
    except forecast_2027_pdf.PdfRenderError as exc:
        raise VipDraftError(f"Не удалось собрать PDF: {exc}") from exc


async def _try_rebuild_pdf(item: VipOrder) -> bool:
    """Пересобирает PDF после сохранения черновика; при ошибке сбрасывает кэш без отката текста."""
    if not item.order.draft_text:
        return False
    try:
        item.order.forecast_pdf = await _render_pdf_bytes(item, item.order.draft_text)
    except VipDraftError as exc:
        logger.warning("Заказ 2027 %s: автосборка PDF не удалась: %s", item.order.id, exc)
        item.order.forecast_pdf = None
        return False
    return True


async def make_draft(
    session: AsyncSession, order_id: int, model: str | None = None
) -> VipOrder:
    """Сгенерировать JSON-черновик прогноза 2027; первый сразу собирает PDF."""
    resolved = _resolve_model(model)
    item = await _load(session, order_id)
    order = item.order
    data = order.forecast_data or {}
    info = recipient_info(item)
    user_prompt = forecast_2027_prompt.build_user(
        data["calc"],
        _gender_of(item),
        has_birth_time=info["time_known"],
    )
    draft_json = await _generate(forecast_2027_prompt, user_prompt, order_id, resolved)
    if order.draft_text is None:
        order.draft_text = draft_json
        await _try_rebuild_pdf(item)
    else:
        order.draft_candidate = draft_json
    return item


async def request_edit(
    session: AsyncSession, order_id: int, request: str, model: str | None = None
) -> VipOrder:
    """Точечная правка JSON-черновика моделью; результат кладётся в draft_candidate."""
    resolved = _resolve_model(model)
    clean_req = request.strip()
    if not clean_req:
        raise VipDraftError("Просьба пустая")
    item = await _load(session, order_id)
    order = item.order
    if not order.draft_text:
        raise VipDraftError("Черновика ещё нет — сначала «Сделать черновик»")

    data = order.forecast_data or {}
    info = recipient_info(item)
    user_prompt = forecast_2027_edit.build_user(
        data["calc"],
        _gender_of(item),
        draft_json=order.draft_text,
        request=clean_req,
        has_birth_time=info["time_known"],
    )
    candidate = await _generate(forecast_2027_edit, user_prompt, order_id, resolved)
    current_parsed = forecast_2027_prompt.parse(order.draft_text)
    current_norm = (
        forecast_2027_prompt.to_draft(current_parsed)
        if current_parsed is not None
        else order.draft_text.strip()
    )
    if candidate.strip() == current_norm.strip():
        raise VipDraftError("Модель ничего не изменила — переформулируй просьбу")
    order.draft_candidate = candidate
    return item


async def accept_candidate(session: AsyncSession, order_id: int) -> VipOrder:
    """Принять новый вариант черновика и автоматически пересобрать PDF."""
    item = await _load(session, order_id)
    order = item.order
    if order.draft_candidate is None:
        raise VipDraftError("Нового варианта нет")
    try:
        content = forecast_2027_prompt.parse_or_raise(order.draft_candidate)
    except (ValueError, TypeError) as exc:
        raise VipDraftError(f"Новый вариант не прошёл проверку схемы: {exc}") from exc
    order.draft_text = forecast_2027_prompt.to_draft(content)
    order.draft_candidate = None
    await _try_rebuild_pdf(item)
    return item


async def reject_candidate(session: AsyncSession, order_id: int) -> VipOrder:
    """Отказаться от нового варианта, сохранив прежний черновик и PDF."""
    item = await _load(session, order_id)
    item.order.draft_candidate = None
    return item


async def save_draft(session: AsyncSession, order_id: int, raw_json: str) -> VipOrder:
    """Сохранить сырой JSON-черновик с валидацией схемы и пересборкой PDF."""
    cleaned = raw_json.replace("\r\n", "\n").strip()
    if not cleaned:
        raise VipDraftError("Пустой JSON не сохраняю")
    item = await _load(session, order_id)
    try:
        content = forecast_2027_prompt.parse_or_raise(cleaned)
    except (ValueError, TypeError) as exc:
        raise VipDraftError(f"Ошибка JSON/схемы: {exc}") from exc
    item.order.draft_text = forecast_2027_prompt.to_draft(content)
    await _try_rebuild_pdf(item)
    return item


async def save_draft_sections(
    session: AsyncSession, order_id: int, form_data: Mapping[str, Any]
) -> VipOrder:
    """Сохранить правки из читаемого редактора по разделам и пересобрать PDF."""
    item = await _load(session, order_id)
    if not item.order.draft_text:
        raise VipDraftError("Черновика ещё нет")
    try:
        content = forecast_2027_editor.apply_form_data(item.order.draft_text, form_data)
    except (ValueError, TypeError) as exc:
        raise VipDraftError(str(exc)) from exc
    item.order.draft_text = forecast_2027_prompt.to_draft(content)
    await _try_rebuild_pdf(item)
    return item


async def build_pdf(session: AsyncSession, order_id: int) -> bytes:
    """Явно пересобрать 10-страничный PDF и сохранить его в orders.forecast_pdf."""
    item = await _load(session, order_id)
    if not item.order.draft_text:
        raise VipDraftError("Черновика ещё нет")
    pdf_bytes = await _render_pdf_bytes(item, item.order.draft_text)
    item.order.forecast_pdf = pdf_bytes
    return pdf_bytes


async def get_or_build_pdf(
    session: AsyncSession, order_id: int
) -> tuple[bytes, str, bool] | None:
    """Вернуть (pdf_bytes, filename, rebuilt) для предпросмотра; None — заказа или текста нет."""
    item = await vip.get_order(session, order_id)
    if item is None or not item.is_forecast_2027:
        return None
    filename = pdf_filename(item)
    existing = await load_pdf(session, item)
    if existing:
        return existing, filename, False
    if not item.order.draft_text:
        return None
    pdf_bytes = await _render_pdf_bytes(item, item.order.draft_text)
    item.order.forecast_pdf = pdf_bytes
    return pdf_bytes, filename, True


def check_draft(item: VipOrder, text: str | None = None) -> list[DraftWarning]:
    """Проверить черновик на жаргон, утечки времени рождения и переполнения PDF."""
    raw = item.order.draft_text if text is None else text
    if not raw:
        return []
    try:
        content = forecast_2027_prompt.parse_or_raise(raw)
    except (ValueError, TypeError) as exc:
        return [DraftWarning(kind="schema", location="JSON", quote="", message=str(exc))]
    data = item.order.forecast_data or {}
    calc = data.get("calc")
    info = recipient_info(item)
    return forecast_2027_prompt.check_draft(
        content,
        calc,
        has_birth_time=info["time_known"],
        profile_meta=profile_meta(item),
    )


def _deliver_random_id(order_id: int, pdf_bytes: bytes) -> int:
    crc = zlib.crc32(pdf_bytes)
    return zlib.crc32(f"f2027-deliver:{order_id}:{crc}".encode()) & 0x7FFFFFFF


async def deliver(session: AsyncSession, order_id: int) -> VipOrder:
    """Загрузить готовый PDF в VK, отправить в личку с бонусом и отметить выдачу."""
    item = await _load(session, order_id)
    order = item.order
    if not order.is_paid:
        raise VipDraftError("Заказ не оплачен — отправлять нельзя")
    if not order.draft_text:
        raise VipDraftError("Черновика нет")
    if order.draft_candidate is not None:
        raise VipDraftError("Есть непринятый вариант — прими его или откажись")
    if not get_settings().vk_messaging_enabled:
        raise VipDraftError("Писать нечем: нет ключа сообщества или VK_GROUP_ID")

    pdf_bytes = await load_pdf(session, item)
    if pdf_bytes is None:
        pdf_bytes = await _render_pdf_bytes(item, order.draft_text)
        order.forecast_pdf = pdf_bytes

    peer = int(item.user.external_id)
    filename = pdf_filename(item)
    try:
        attachment = await vk_api.upload_message_doc(peer, pdf_bytes, filename=filename)
    except (vk_api.VkError, ValueError) as exc:
        logger.error("Заказ 2027 %s: загрузка PDF в VK не удалась: %s", order_id, exc)
        raise VipDraftError(f"Не удалось загрузить PDF в VK: {exc}") from exc

    info = recipient_info(item)
    if item.is_gift:
        message_text = (
            f"Личный прогноз на 2027 год в подарок ({info['name'] or 'получатель'}) готов — "
            f"PDF-файл на 10 страниц во вложении.\n\n{BONUS_TEXT}"
        )
    else:
        message_text = (
            f"Твой личный прогноз на 2027 год готов — PDF-файл на 10 страниц во вложении.\n\n{BONUS_TEXT}"
        )

    try:
        result = await vk_api.send_message(
            peer,
            message_text,
            random_id=_deliver_random_id(order.id, pdf_bytes),
            attachment=attachment,
        )
    except (vk_api.VkError, ValueError) as exc:
        logger.error("Заказ 2027 %s: отправка PDF в VK не удалась: %s", order_id, exc)
        raise VipDraftError(f"Не удалось отправить PDF в личку: VK не ответил ({exc})") from exc

    if not result.delivered:
        logger.error("Заказ 2027 %s: отправка PDF отклонена VK %s", order_id, result.error_code)
        raise VipDraftError(f"PDF не доставлен в личку: VK {result.error_code}")

    order.delivered_at = datetime.now(UTC)
    await events.log(
        session,
        events.F2027_DELIVERED,
        user_id=order.user_id,
        order_id=order.id,
        is_gift=item.is_gift,
        ref=(order.forecast_data or {}).get("ref"),
    )
    logger.info("Заказ 2027 %s: PDF отправлен, %d Б", order_id, len(pdf_bytes))
    return item
