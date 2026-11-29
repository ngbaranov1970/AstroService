"""Заказ продукта «Личный прогноз на 2027 год»: получатель, расчёт и Order.

Место в цепочке: chatbot/flows/forecast_2027.py, web/routes/pay.py, admin →
ЭТОТ МОДУЛЬ → charts, orders, astro_core.forecast_2027.
В ветке «В подарок» (is_gift=True) карта в charts не создаётся, чтобы не
переключать primary_chart_id покупателя; данные получателя, gift_from и calc
живут в orders.forecast_data (JSONB). Транзакцию функции не коммитят.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import ClientGender, Order, OrderStatus, Platform, ReportType, User
from app.services import charts, events, orders, users
from astro_core.forecast_2027 import compute_forecast_2027

logger = logging.getLogger(__name__)

_NAME_MAX = 60
_GIFT_FROM_MAX = 80


@dataclass(frozen=True, slots=True)
class Recipient:
    """Получатель прогноза на 2027 год (сам покупатель или адресат подарка)."""

    name: str
    gender: ClientGender
    birth_date: date
    birth_time: time | None
    place: charts.Place


def price_rub() -> int:
    """Актуальная цена прогноза на 2027 год в рублях из .env (дефолт 490 ₽)."""
    return orders.price_rub(ReportType.FORECAST_2027)


def price_kop() -> int:
    """Цена прогноза на 2027 год в копейках."""
    return orders.price(ReportType.FORECAST_2027)


def recipient_key(forecast_data: dict[str, Any]) -> tuple[Any, ...]:
    """Ключ получателя для сверки «уже оплачено»: дата, время, координаты.

    Имя в ключ не входит: «Лена» и «Елена» с одними данными — один человек.
    """
    rec = forecast_data.get("recipient") or {}
    place = rec.get("place") or {}
    return (
        rec.get("date"),
        bool(rec.get("time_known")),
        rec.get("time"),
        round(float(place.get("lat", 0.0)), 4),
        round(float(place.get("lon", 0.0)), 4),
    )


async def build_forecast_data(
    recipient: Recipient,
    *,
    is_gift: bool,
    ref: str | None = None,
    gift_from: str | None = None,
    year: int = 2027,
) -> dict[str, Any]:
    """Посчитать астропакет 2027 и собрать словарь для orders.forecast_data."""
    time_known = recipient.birth_time is not None
    clock = recipient.birth_time or charts.UNKNOWN_TIME
    birth_local = datetime.combine(recipient.birth_date, clock)
    city = recipient.place.label.split(",")[0].strip()

    calc = await asyncio.to_thread(
        compute_forecast_2027,
        birth_local,
        recipient.place.lat,
        recipient.place.lon,
        recipient.place.tz,
        city=city,
        has_birth_time=time_known,
        year=year,
    )
    clean_gift_from = (gift_from or "").strip()[:_GIFT_FROM_MAX] or None
    return {
        "is_gift": is_gift,
        "ref": ref,
        "gift_from": clean_gift_from if is_gift else None,
        "recipient": {
            "name": recipient.name.strip()[:_NAME_MAX],
            "gender": recipient.gender.value,
            "date": recipient.birth_date.isoformat(),
            "time": recipient.birth_time.strftime("%H:%M") if time_known else None,
            "time_known": time_known,
            "place": {
                "label": recipient.place.label,
                "lat": recipient.place.lat,
                "lon": recipient.place.lon,
                "tz": recipient.place.tz,
            },
        },
        "calc": calc,
    }


async def _orders_of(
    session: AsyncSession, user_id: int, status: OrderStatus
) -> list[Order]:
    stmt = (
        select(Order)
        .where(
            Order.user_id == user_id,
            Order.report_type == ReportType.FORECAST_2027,
            Order.status == status,
        )
        .order_by(Order.id.desc())
    )
    return list(await session.scalars(stmt))


async def find_paid(
    session: AsyncSession, *, user_id: int, forecast_data: dict[str, Any]
) -> Order | None:
    """Оплаченный заказ forecast_2027 этого покупателя на того же получателя."""
    key = recipient_key(forecast_data)
    for order in await _orders_of(session, user_id, OrderStatus.PAID):
        if order.forecast_data and recipient_key(order.forecast_data) == key:
            return order
    return None


async def create_order(
    session: AsyncSession,
    *,
    user: User,
    recipient: Recipient,
    is_gift: bool,
    ref: str | None = None,
    gift_from: str | None = None,
) -> Order:
    """Создать или обновить ждущий заказ forecast_2027; вернуть оплаченный, если уже есть.

    Для «себя» создаём/находим Chart покупателя и пишем chart_id; для «подарка»
    charts.create_chart не вызываем (чтобы не менять primary_chart_id), chart_id=None.
    """
    chart_id: int | None = None
    if not is_gift:
        time_known = recipient.birth_time is not None
        clock = recipient.birth_time or charts.UNKNOWN_TIME
        birth_local = datetime.combine(recipient.birth_date, clock)
        chart = await charts.create_chart(
            session,
            user_id=user.id,
            birth_local=birth_local,
            place=recipient.place,
            time_known=time_known,
        )
        clean_name = recipient.name.strip()[:_NAME_MAX]
        if clean_name and not chart.person_name:
            chart.person_name = clean_name
        chart_id = chart.id

    data = await build_forecast_data(
        recipient, is_gift=is_gift, ref=ref, gift_from=gift_from
    )
    paid = await find_paid(session, user_id=user.id, forecast_data=data)
    if paid is not None:
        return paid

    return await _upsert_pending(
        session,
        user_id=user.id,
        chart_id=chart_id,
        data=data,
        gender=recipient.gender,
    )


async def reopen(session: AsyncSession, order: Order) -> Order:
    """Заказ, по которому можно платить за этот же прогноз 2027.

    Если order ещё ждёт или оплачен — возвращает его. Если отменён — ищет
    оплаченный на того же получателя или заводит ждущий с тем же forecast_data.
    """
    if order.status in (OrderStatus.PENDING, OrderStatus.PAID):
        return order
    if order.forecast_data is None:
        raise orders.OrderError(f"У заказа {order.id} нет данных прогноза 2027")
    paid = await find_paid(
        session, user_id=order.user_id, forecast_data=order.forecast_data
    )
    if paid is not None:
        return paid
    live = await _upsert_pending(
        session,
        user_id=order.user_id,
        chart_id=order.chart_id,
        data=order.forecast_data,
        gender=order.client_gender,
    )
    if live.draft_text is None:
        live.draft_text, live.draft_candidate = order.draft_text, order.draft_candidate
    return live


async def _upsert_pending(
    session: AsyncSession,
    *,
    user_id: int,
    chart_id: int | None,
    data: dict[str, Any],
    gender: ClientGender | None,
) -> Order:
    """Единственный ждущий заказ forecast_2027 покупателя: обновить или создать."""
    amount = price_kop()
    for attempt in (1, 2):
        pending = await _orders_of(session, user_id, OrderStatus.PENDING)
        if pending:
            order = pending[0]
            same = (
                order.forecast_data is not None
                and recipient_key(order.forecast_data) == recipient_key(data)
                and bool(order.forecast_data.get("is_gift")) == bool(data.get("is_gift"))
            )
            if not same:
                # Другой получатель — прежний черновик и собранный PDF не подходят.
                order.draft_text = None
                order.draft_candidate = None
                order.forecast_pdf = None
            order.chart_id = chart_id
            order.forecast_data = data
            order.amount = amount
            if gender is not None:
                order.client_gender = gender
            logger.info(
                "Заказ 2027 %s: ждущий, user_id=%s, is_gift=%s, получатель=%s",
                order.id,
                user_id,
                data.get("is_gift"),
                "тот же" if same else "обновлён",
            )
            return order

        try:
            return await _insert(
                session,
                user_id=user_id,
                chart_id=chart_id,
                data=data,
                amount=amount,
                gender=gender,
            )
        except IntegrityError:
            if attempt == 2:
                raise
    raise AssertionError("unreachable")


async def _insert(
    session: AsyncSession,
    *,
    user_id: int,
    chart_id: int | None,
    data: dict[str, Any],
    amount: int,
    gender: ClientGender | None = None,
) -> Order:
    order = Order(
        user_id=user_id,
        chart_id=chart_id,
        report_type=ReportType.FORECAST_2027,
        amount=amount,
        status=OrderStatus.PENDING,
        forecast_data=data,
        client_gender=gender,
    )
    async with session.begin_nested():
        session.add(order)

    await events.log(
        session,
        events.ORDER_CREATED,
        user_id=user_id,
        order_id=order.id,
        report_type=ReportType.FORECAST_2027.value,
        amount=amount,
    )
    logger.info(
        "Заказ 2027 %s создан: %d коп., user_id=%s, is_gift=%s",
        order.id,
        amount,
        user_id,
        data.get("is_gift"),
    )
    return order


async def create_admin_order(
    session: AsyncSession,
    *,
    vk_user_id: int,
    recipient: Recipient,
    is_gift: bool,
    gift_from: str | None = None,
) -> Order:
    """Создать или обновить заказ 2027 из админки по VK ID клиента.

    Транзакцию не коммитит. Пометка канала пользователя — vip_dm, как у VIP.
    """
    user = await users.get_or_create(
        session,
        platform=Platform.VK,
        external_id=str(vk_user_id),
        source="vip_dm",
    )
    # Имя из профиля VK нужно для списка заказов в админке.
    await users.fill_vk_name(user)
    return await create_order(
        session,
        user=user,
        recipient=recipient,
        is_gift=is_gift,
        ref="admin",
        gift_from=gift_from,
    )
