"""Маршруты оплаты: витрина заказа, уход в ЮKassa, возврат и вебхук.

Место в слоях: браузер (и сервер ЮKassa) → ЭТОТ ФАЙЛ → services/orders.py →
payments/yookassa.py. Своей логики денег здесь нет — только маршруты,
шаблоны и коммит транзакции.

СТРАНИЦЫ ОПЛАТЫ РАБОТАЮТ БЕЗ АВТОРИЗАЦИИ, И ЭТО НЕ УПУЩЕНИЕ

Платить человек уходит во внешний браузер: внутри Mini App продавать
цифровые товары нельзя (только за «голоса», а на iOS запрещено вовсе).
В том браузере нет ни нашей cookie, ни токена `?s=` из VK, поэтому
`current_user` здесь неприменим. Ключом служит токен карты — те же 24
случайных байта, что открывают `/r/<token>`, и заказ оформляется на
ВЛАДЕЛЬЦА карты, кем бы ни был открывший ссылку. Практический смысл ровно
такой: заплатить за чужой разбор можно, получить чужой разбор — нет.

Отсюда же форма маршрутов: адрес построен на токене КАРТЫ, а не заказа —
только его страница разбора знает заранее, когда рисует кнопку. Исключение —
VIP-разбор: его заказ заводит владелец в админке, и ссылка в личку ведёт на
токен заказа (`/pay/order/<token>`).

ГЕНЕРАЦИЮ ЗАПУСКАЕТ ОПЛАТА, А НЕ ЕЩЁ ОДНА КНОПКА

Как только деньги пришли, текст ставится в очередь — и в вебхуке, и на
странице возврата, что бы из них ни случилось первым. Двойной траты это не
даёт: замок и кеш в services/reports.py считают один и тот же адрес отчёта
одной работой. VIP в очередь не ставится: его готовит владелец руками, а
зачисление шлёт письма клиенту и владельцу (services/vip.notify_paid).
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Form, HTTPException, Query, Request, status
from fastapi.responses import RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.responses import Response

from app import generation
from app.config import get_settings
from app.db import get_session
from app.models import Chart, Order, OrderStatus, Pair, ReportType, User
from app.payments import yookassa
from app.services import (
    charts,
    events,
    forecast_2027,
    orders,
    pairs,
    reports,
    users,
    vip,
    vip_pair,
)
from app.web import deps
from app.web.templating import templates

logger = logging.getLogger(__name__)

router = APIRouter(include_in_schema=False)

SessionDep = Annotated[AsyncSession, Depends(get_session)]

# Что продаётся по токену пары, если тип не указан в адресе. У карты
# умолчания нет: открыто ей продавать нечего (см. _ORDER_ONLY_TYPES).
# Список цен живёт в services/orders.py.
DEFAULT_PAIR_TYPE = ReportType.PAIR_FULL

# Тип по токену карты на странице возврата, где тип из адреса не приходит.
# Это прежний товар карты: за него ещё возвращаются из ЮKassa те, кто
# платил до 08.10.2026.
RETURN_CHART_TYPE = ReportType.FULL_NATAL

# Платные типы, которые открытая страница не продаёт: VIP и прогноз 2027
# оплачиваются только по ссылке заказа (/pay/order/<token>). Иначе их купили бы
# без диалога и анкеты получателя.
_ORDER_ONLY_TYPES = frozenset(
    {ReportType.VIP_NATAL, ReportType.VIP_PAIR, ReportType.FORECAST_2027}
)

# Платные типы, адресуемые парой. Реестр в services/reports.py закрытый
# (_PAIR_TYPES), а здесь нужна только платная его часть.
_PAIR_TYPES = frozenset({ReportType.PAIR_FULL})

# Откуда раздаётся собранный Vue-фронт. Та же строка стоит в `base` в
# frontend/vite.config.js — разойдясь, они дадут возврат с оплаты в никуда.
APP_BASE_PATH = "/app/"


# --- Страницы оплаты -------------------------------------------------------


@router.get("/pay/{token}", dependencies=[Depends(deps.forbid_in_vk)])
async def pay_page(
    request: Request,
    token: str,
    session: SessionDep,
    report_type: Annotated[str, Query(alias="type")] = "",
    back: Annotated[str, Query()] = "",
) -> Response:
    """Витрина заказа: что покупается, за сколько, кнопка и ссылка на оферту.

    Только читает. Платёж заводится по нажатию кнопки (POST) — GET не должен
    ходить в чужой API: этот адрес открывают и предпросмотр ссылки в
    мессенджере, и обновление страницы.

    `back` говорит, откуда пришёл человек; форма несёт его дальше, чтобы
    страница возврата знала, куда его вернуть.
    """
    target = await _context(session, token, report_type)

    paid = await orders.has_paid(
        session,
        user_id=target.owner.id,
        report_type=target.rtype,
        **target.address,
    )
    return templates.TemplateResponse(
        request, "pay.html", _page_context(target, paid=paid, back=_back(back))
    )


@router.post("/pay/{token}", dependencies=[Depends(deps.forbid_in_vk)])
async def pay_start(
    request: Request,
    token: str,
    session: SessionDep,
    report_type: Annotated[str, Form()] = "",
    back: Annotated[str, Form()] = "",
) -> Response:
    """Нажата кнопка оплаты: заводим заказ, платёж и уводим на форму ЮKassa."""
    target = await _context(session, token, report_type)
    back = _back(back)

    if await orders.has_paid(
        session,
        user_id=target.owner.id,
        report_type=target.rtype,
        **target.address,
    ):
        # Платить второй раз за тот же разбор не даём: отправляем читать.
        return RedirectResponse(_app_url(target.app_path), status.HTTP_303_SEE_OTHER)

    try:
        confirmation_url = await _begin_payment(
            session,
            target,
            lambda order: f"/pay/{token}/done?order={order.token}&back={back}",
        )
        if confirmation_url is None:
            await session.commit()
            return RedirectResponse(_app_url(target.app_path), status.HTTP_303_SEE_OTHER)
    except (orders.OrderError, yookassa.PaymentError) as e:
        # Заказ мог успеть записаться, а платёж — нет; откатываем, чтобы не
        # копить строки, за которые никто не платил.
        subject = (
            f"пары {target.pair.id}"
            if target.pair
            else f"карты {target.chart.id if target.chart else '?'}"
        )
        await session.rollback()
        logger.warning("Оплата %s не началась: %s", subject, e)
        # Перечитываем всё: откат помечает объекты устаревшими, а их поля
        # дальше читает шаблон — там async-контекста уже нет, и догрузка
        # падает с MissingGreenlet, то есть 500 вместо страницы с ошибкой.
        target = await _context(session, token, report_type)
        return templates.TemplateResponse(
            request,
            "pay.html",
            _page_context(target, paid=False, back=back, error=_HUMAN_ERROR),
        )

    # Коммит ДО редиректа: за ним человек уходит на чужой сайт, и если
    # provider_payment_id не сохранён, вебхук не найдёт заказ.
    await session.commit()
    return RedirectResponse(confirmation_url, status.HTTP_303_SEE_OTHER)


@router.get("/pay/{token}/done", dependencies=[Depends(deps.forbid_in_vk)])
async def pay_done(
    request: Request,
    token: str,
    session: SessionDep,
    background: BackgroundTasks,
    order_token: Annotated[str, Query(alias="order")] = "",
    back: Annotated[str, Query()] = "",
) -> Response:
    """Сюда ЮKassa возвращает человека с формы оплаты.

    Возврат сам по себе ничего не доказывает — его легко не дождаться и так
    же легко открыть руками, — поэтому статус спрашивается у их API
    (sync_status). Вебхук делает то же самое своим темпом; кто успел первым,
    неважно.

    `back=app` означает, что платить пришли из веб-фронта: тогда страница
    ничего не рисует, а уводит редиректом обратно в приложение.
    """
    back = _back(back)
    # Тип не передаём: здесь он неизвестен, а нужен только для витрины.
    # Продаётся ли он сейчас, не проверяем — деньги за него уже могли прийти.
    target = await _context(session, token, "", for_sale=False)

    order = await orders.get_by_token(session, order_token) if order_token else None
    if order is not None and not _order_matches(order, target):
        # Токен заказа из чужой ссылки: показываем так, будто его нет.
        order = None

    if order is not None:
        order_id = order.id
        try:
            await orders.sync_status(session, order)
            await session.commit()
        except yookassa.PaymentError:
            # Их API недоступен — платёж не потерян, его подтвердит вебхук.
            # Человеку в этом случае честно пишем «проверяем».
            await session.rollback()
            logger.warning("Заказ %s: статус спросить не удалось", order_id)
            # Перечитываем оба объекта по той же причине, что и карту выше:
            # после отката шаблон читает и номер заказа, и имя владельца
            # карты — уже вне async-контекста, где догрузка падает.
            target = await _context(session, token, "", for_sale=False)
            order = await orders.get_by_token(session, order_token)

    paid = order is not None and order.is_paid
    if paid and order is not None:
        # Текст начинает писаться сразу: пока человек читает «спасибо»,
        # DeepSeek уже работает, и на странице разбора ждать меньше.
        #
        # Ставим только когда текста ещё нет. Здесь нельзя опереться на
        # «оплатили сейчас», как в вебхуке: страница обязана остаться вторым
        # шансом, если деньги зачислил вебхук, а генерация после него упала.
        # Иначе же обновление страницы плодило бы фоновые задачи.
        if target.pair is not None:
            if await reports.get_pair_report(
                session, target.pair.id, order.report_type
            ) is None:
                generation.schedule_pair(background, target.pair, order.report_type)
        elif target.chart is not None and (
            await reports.get_report(session, target.chart.id, order.report_type) is None
        ):
            generation.schedule(background, target.chart, order.report_type)

    if back == orders.BACK_APP:
        # Человек платил из веб-фронта: свой экран «оплачено» он ждёт там, и
        # показать ему страницу стенда — значит выкинуть из приложения.
        # Токен заказа передаём: по нему тот экран берёт номер и сумму.
        return RedirectResponse(
            _app_url(f"/paid/{token}", order=order_token),
            status.HTTP_303_SEE_OTHER,
        )

    return templates.TemplateResponse(
        request,
        "pay_done.html",
        {
            "chart": target.chart,
            "is_pair": target.pair is not None,
            "chart_token": token,
            "chart_url": _app_url(target.app_path),
            "pay_path": f"/pay/{token}",
            "order": order,
            "paid": paid,
            "title": orders.title(order.report_type if order else target.rtype),
            # Имя владельца — только у разбора карты: страницу открывает кто
            # угодно по ссылке, а за парой стоят данные двоих.
            "owner_name": (
                target.chart.person_name
                if target.pair is None and target.chart is not None
                else None
            ),
            # Ссылка обратно в Mini App — только для пришедших из VK: у
            # остальных приложения, куда возвращаться, нет.
            "vk_return_url": _vk_return_url(target) if back == orders.BACK_VK else None,
        },
    )


# --- VIP: оплата по заказу из админки --------------------------------------


@router.get("/pay/order/{order_token}", dependencies=[Depends(deps.forbid_in_vk)])
async def vip_pay_page(request: Request, order_token: str, session: SessionDep) -> Response:
    """Витрина VIP-заказа по ссылке из лички. Только читает, как и pay_page."""
    target, order = await _vip_context(session, order_token)
    paid = await _vip_paid(session, target, order)
    return templates.TemplateResponse(
        request,
        "pay.html",
        _page_context(target, paid=paid, form_action=f"/pay/order/{order_token}", order=order),
    )


@router.post("/pay/order/{order_token}", dependencies=[Depends(deps.forbid_in_vk)])
async def vip_pay_start(request: Request, order_token: str, session: SessionDep) -> Response:
    """Кнопка оплаты VIP: платёж по заказу, а если тот мёртв — по новому.

    Новый заказ заводится на те же карту/профиль и покупателя, и возврат из ЮKassa
    придёт уже по его токену. Ссылка в личке поэтому не протухает.
    """
    target, order = await _vip_context(session, order_token)
    form_action = f"/pay/order/{order_token}"
    # Сохраняем до возможного rollback: после отката ORM-объект устаревает.
    order_id = order.id
    rtype_value = target.rtype.value

    def return_path(o: Order) -> str:
        return f"/pay/order/{o.token}/done"

    try:
        if order.report_type is ReportType.VIP_PAIR:
            confirmation_url = await _begin_pair_payment(session, order, return_path)
        elif order.report_type is ReportType.FORECAST_2027:
            confirmation_url = await _begin_forecast_2027_payment(session, order, return_path)
        else:
            confirmation_url = await _begin_payment(session, target, return_path)
    except (orders.OrderError, yookassa.PaymentError) as e:
        await session.rollback()
        logger.warning("Оплата %s (заказ %s) не началась: %s", rtype_value, order_id, e)
        # Перечитываем по той же причине, что в pay_start: после отката
        # шаблон не может догрузить поля устаревших объектов.
        target, order = await _vip_context(session, order_token)
        return templates.TemplateResponse(
            request,
            "pay.html",
            _page_context(
                target, paid=False, error=_HUMAN_ERROR, form_action=form_action, order=order
            ),
        )

    await session.commit()
    if confirmation_url is None:
        return templates.TemplateResponse(
            request,
            "pay.html",
            _page_context(target, paid=True, form_action=form_action, order=order),
        )
    return RedirectResponse(confirmation_url, status.HTTP_303_SEE_OTHER)


@router.get("/pay/order/{order_token}/done", dependencies=[Depends(deps.forbid_in_vk)])
async def vip_pay_done(
    request: Request, order_token: str, session: SessionDep, background: BackgroundTasks
) -> Response:
    """Возврат с формы ЮKassa по VIP-заказу. Генерацию не ставит — разбор пишут руками."""
    target, order = await _vip_context(session, order_token)
    order_id = order.id
    try:
        just_paid = await orders.sync_status(session, order)
        if just_paid:
            await _log_bot_paid(session, order)
        await session.commit()
        # Деньги зачислил возврат, а не вебхук — уведомление шлём отсюда.
        if just_paid:
            background.add_task(vip.notify_paid, order_id)
    except yookassa.PaymentError:
        await session.rollback()
        logger.warning("Заказ %s: статус спросить не удалось", order_id)
        target, order = await _vip_context(session, order_token)

    paid_at = order.paid_at if order.is_paid else None
    is_forecast_2027 = order.report_type is ReportType.FORECAST_2027
    is_gift = is_forecast_2027 and bool((order.forecast_data or {}).get("is_gift"))
    return templates.TemplateResponse(
        request,
        "pay_done.html",
        {
            "chart": target.chart,
            "is_pair": False,
            "is_vip": True,
            "is_forecast_2027": is_forecast_2027,
            "is_gift": is_gift,
            "chart_token": target.token,
            "chart_url": _app_url(target.app_path),
            "pay_path": f"/pay/order/{order_token}",
            "order": order,
            "paid": order.is_paid,
            "title": orders.title(order.report_type),
            "due_at": paid_at + vip.DELIVERY_TIME if paid_at is not None else None,
            "owner_name": (
                target.chart.person_name
                if target.chart is not None and not is_gift
                else None
            ),
            "vk_return_url": None,
        },
    )


async def _vip_context(session: AsyncSession, order_token: str) -> tuple[_Target, Order]:
    """VIP-заказ по токену из ссылки и то, что по нему покупают. Иначе 404.

    Покупатель и карта берутся из заказа. У подарочного forecast_2027 карты нет
    (chart_id=None), но обязан быть forecast_data с профилем получателя.
    """
    order = await orders.get_by_token(session, order_token)
    if order is None or order.report_type not in _ORDER_ONLY_TYPES:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Такого заказа нет")
    owner = await users.get_by_id(session, order.user_id)
    if owner is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Такого заказа нет")
    chart = await session.get(Chart, order.chart_id) if order.chart_id is not None else None
    if order.report_type is ReportType.FORECAST_2027:
        if not order.forecast_data:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Такого заказа нет")
    elif chart is None:
        # Для натального VIP и пары без карты покупателя платить не за что.
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Такого заказа нет")
    return _Target(chart=chart, pair=None, owner=owner, rtype=order.report_type), order


async def _vip_paid(session: AsyncSession, target: _Target, order: Order) -> bool:
    """Оплачено ли то, что продаёт эта ссылка.

    У пары и прогноза 2027 — по партнёру/получателю из заказа, а не по карте
    клиента: покупка себе не должна блокировать покупку подарка и наоборот.
    """
    if order.report_type is ReportType.VIP_PAIR:
        if order.is_paid or order.pair_data is None:
            return order.is_paid
        paid = await vip_pair.find_paid(
            session, user_id=order.user_id, chart_id=order.chart_id, pair_data=order.pair_data
        )
        return paid is not None
    if order.report_type is ReportType.FORECAST_2027:
        if order.is_paid or order.forecast_data is None:
            return order.is_paid
        paid = await forecast_2027.find_paid(
            session, user_id=order.user_id, forecast_data=order.forecast_data
        )
        return paid is not None
    return await orders.has_paid(
        session, user_id=target.owner.id, report_type=target.rtype, **target.address
    )


async def _begin_reopenable_payment(
    session: AsyncSession,
    order: Order,
    return_path: Callable[[Order], str],
    reopen_fn: Callable[[AsyncSession, Order], Awaitable[Order]],
) -> str | None:
    """Общий старт платежа для заказов с reopen() (VIP_PAIR и FORECAST_2027)."""
    order = await reopen_fn(session, order)
    if order.is_paid:
        return None
    if order.confirmation_url:
        await orders.sync_status(session, order)
        if order.is_paid:
            return None
        if order.status is not OrderStatus.PENDING:
            order = await reopen_fn(session, order)
    return await orders.start_payment(
        session, order, return_url=_absolute(return_path(order))
    )


async def _begin_pair_payment(
    session: AsyncSession, order: Order, return_path: Callable[[Order], str]
) -> str | None:
    """То же, что _begin_payment, для заказа пары: переносит pair_data и черновик."""
    return await _begin_reopenable_payment(session, order, return_path, vip_pair.reopen)


async def _begin_forecast_2027_payment(
    session: AsyncSession, order: Order, return_path: Callable[[Order], str]
) -> str | None:
    """Старт платежа по заказу прогноза 2027: переносит forecast_data и черновик."""
    return await _begin_reopenable_payment(session, order, return_path, forecast_2027.reopen)


async def _log_bot_paid(session: AsyncSession, order: Order) -> None:
    """Событие воронки бота при зачислении (VIP_PAIR и FORECAST_2027)."""
    if order.report_type is ReportType.VIP_PAIR:
        await events.log(
            session,
            events.BOT_PAIR_PAID,
            user_id=order.user_id,
            order_id=order.id,
            ref=(order.pair_data or {}).get("ref"),
        )
        return
    if order.report_type is ReportType.FORECAST_2027:
        data = order.forecast_data or {}
        await events.log(
            session,
            events.F2027_PAID,
            user_id=order.user_id,
            order_id=order.id,
            is_gift=bool(data.get("is_gift")),
            ref=data.get("ref"),
        )


# --- Вебхук ----------------------------------------------------------------


@router.post("/webhooks/yookassa")
async def yookassa_webhook(
    request: Request, session: SessionDep, background: BackgroundTasks
) -> Response:
    """Уведомление от ЮKassa — единственное, что открывает отчёт.

    Отвечаем 200 почти всегда: на любой другой код они повторяют уведомление
    сутки. Исключение — их же API недоступен: тогда 503, и повтор становится
    нашим вторым шансом.

    Проверки подписи здесь нет, потому что подписи не существует: тело
    уведомления служит сигналом, а состояние платежа берётся запросом к API
    (см. services/orders.py).
    """
    try:
        body = await request.json()
    except ValueError:
        logger.warning("Вебхук ЮKassa: тело не разбирается как JSON")
        return Response(status_code=status.HTTP_200_OK)

    payment_id = yookassa.notification_payment_id(body)
    if payment_id is None:
        # Уведомление не про платёж (возврат, выплата) — нам такие не нужны,
        # но подтвердить получение надо, иначе они будут слать его сутки.
        return Response(status_code=status.HTTP_200_OK)

    try:
        order, just_paid = await orders.apply_notification(session, payment_id)
    except yookassa.PaymentError:
        await session.rollback()
        logger.error("Вебхук ЮKassa: платёж %s проверить не удалось", payment_id)
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Повторите позже")

    if order is not None and just_paid:
        await _log_bot_paid(session, order)
    await session.commit()

    # Генерацию запускает ЗАЧИСЛЕНИЕ, а не оплаченность заказа: то же
    # уведомление ЮKassa присылает по нескольку раз, и на «is_paid» повтор
    # заводил бы лишнюю фоновую задачу и лишние report_requested/report_ready.
    if order is not None and just_paid:
        if order.report_type in _ORDER_ONLY_TYPES:
            background.add_task(vip.notify_paid, order.id)
        else:
            await _start_generation(session, background, order)
    return Response(status_code=status.HTTP_200_OK)


# --- Внутренние помощники --------------------------------------------------

# Одна фраза на все сбои оплаты: человеку незачем знать, отказал ли их API
# или мы не смогли записать заказ, а лишние подробности на платёжной
# странице читаются как «тут что-то сломано, не платите».
_HUMAN_ERROR = "Не получилось перейти к оплате. Попробуйте ещё раз через минуту."


@dataclass(frozen=True, slots=True)
class _Target:
    """Что оплачивают: разбор карты, пары или заказ прогноза 2027.

    `chart` бывает None у подарочного forecast_2027 (карта покупателя не создаётся).
    """

    chart: Chart | None
    pair: Pair | None
    owner: User
    rtype: ReportType

    @property
    def token(self) -> str:
        """Токен из адреса страницы — пары или карты, смотря что покупают."""
        if self.pair is not None:
            return self.pair.token
        return self.chart.token if self.chart is not None else ""

    @property
    def app_path(self) -> str:
        """Куда во фронте вернуть человека — на экран пары или карты."""
        if self.pair is not None:
            return f"/pair/{self.token}"
        if self.chart is not None:
            return f"/chart/{self.token}"
        return "/"

    @property
    def report_path(self) -> str:
        """Адрес экрана купленного разбора во фронте.

        У пары он вложен в её экран (`/pair/<token>/report/<type>`), у карты
        лежит в корне. Путь карты с токеном пары фронт принимает молча и идёт
        за разборами в ручку карт — та отвечает 404, и экран пишет «не удалось
        открыть разбор» (frontend/src/app/router.js).
        """
        if self.pair is not None:
            return f"/pair/{self.token}/report/{self.rtype.value}"
        if self.chart is not None:
            return f"/report/{self.token}/{self.rtype.value}"
        return "/"

    @property
    def address(self) -> dict[str, int]:
        """Адрес покупки для orders: ровно одно из chart_id и pair_id.

        Словарём, а не двумя аргументами: в services/orders.py оба адреса
        взаимоисключающие, и передача обоих сразу там ValueError.
        """
        if self.pair is not None:
            return {"pair_id": self.pair.id}
        if self.chart is not None:
            return {"chart_id": self.chart.id}
        raise ValueError("Target has neither chart nor pair")


async def _context(
    session: AsyncSession, token: str, report_type: str, *, for_sale: bool = True
) -> _Target:
    """Что покупают, кому это принадлежит и какой это тип разбора. Иначе 404.

    Токен в адресе бывает и картой, и парой — форма маршрута от этого не
    меняется. Резолвим картой, а парой только если карты нет: у пар токенов
    на порядки меньше, и лишний запрос достаётся редкому случаю.

    Владелец нужен потому, что заказ и доступ принадлежат ему, а не тому,
    кто открыл ссылку на оплату (см. шапку модуля). `for_sale=False` — для
    страницы возврата: тип там не продаётся, а только показывается.
    """
    pair = None
    chart = await charts.get_chart_by_token(session, token)
    if chart is None:
        pair = await pairs.get_pair_for_payment(session, token)
        if pair is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Такой карты нет")
        if not pair.is_complete:
            # Партнёр ещё не пришёл, разбора не существует — платить не за
            # что. 404, а не объяснение: страницу открывает кто угодно.
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Такой карты нет")
        # Якорь парного заказа — сторона A. Через session.get, а не
        # pair.chart_a: связи объявлены lazy="raise_on_sql".
        anchor = await session.get(Chart, pair.chart_a_id)
        if anchor is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Такой карты нет")
        chart = anchor

    is_pair = pair is not None
    if for_sale:
        rtype = _report_type(report_type, is_pair=is_pair)
    else:
        rtype = DEFAULT_PAIR_TYPE if is_pair else RETURN_CHART_TYPE

    owner = await users.get_by_id(session, chart.user_id)
    if owner is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Такой карты нет")

    return _Target(chart=chart, pair=pair, owner=owner, rtype=rtype)


def _report_type(value: str, *, is_pair: bool) -> ReportType:
    """Тип разбора из адреса; пустая строка у пары — разбор совместимости.

    У карты пустая строка — 404 «не продаётся»: открыто ей продавать нечего,
    полный натальный снят с продажи, а VIP идёт через заказ из админки.

    404 на неизвестный, неплатный, только-по-заказу и не подходящий входу
    тип: парный разбор не купить по токену карты, а натальный — по токену
    пары, иначе заказ ушёл бы по адресу, где отчёта никогда не появится.
    """
    if not value:
        if is_pair:
            return DEFAULT_PAIR_TYPE
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Этот разбор не продаётся")

    try:
        rtype = ReportType(value)
    except ValueError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Неизвестный вид разбора")

    if not orders.is_for_sale(rtype) or rtype in _ORDER_ONLY_TYPES:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Этот разбор не продаётся")

    if (rtype in _PAIR_TYPES) != is_pair:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Неизвестный вид разбора")

    return rtype


def _back(value: str) -> str:
    """Оставить от параметра `back` только известное значение, иначе пусто.

    Строка уезжает в return_url и в скрытое поле формы; произвольную оттуда
    вернут нам же обратно, и на странице возврата она станет чужим адресом.
    """
    return value if value in (orders.BACK_APP, orders.BACK_VK) else ""


def _app_url(path: str, *, order: str | None = None) -> str:
    """Адрес экрана веб-фронта: /app/#/<path>, с номером заказа, если он есть.

    Берётся из APP_BASE_URL, а без неё строится относительным путём на том же
    домене. Настройка нужна потому, что вернуться человек может не туда, где
    лежит фронт: адрес возврата ЮKassa запомнила при создании платежа, и
    сменившийся с тех пор PUBLIC_BASE_URL приводил бы его на 404.

    Решётка обязательна — роутер фронта работает в hash-режиме, чтобы
    переходы не стирали параметры запуска VK.
    """
    base = get_settings().app_base_url
    root = base.rstrip("/") if base else APP_BASE_PATH.rstrip("/")
    tail = f"?order={order}" if order else ""
    return f"{root}/#{path}{tail}"


async def _new_order(session: AsyncSession, target: _Target) -> Order:
    """Завести заказ по адресу покупки — на карту или на пару.

    Развилка здесь, а не в двух местах вызова: в services/orders.py chart и
    pair взаимоисключающие, и передача обоих сразу там ValueError.
    """
    if target.pair is not None:
        return await orders.get_or_create_order(
            session, user=target.owner, pair=target.pair, report_type=target.rtype
        )
    return await orders.get_or_create_order(
        session, user=target.owner, chart=target.chart, report_type=target.rtype
    )


async def _begin_payment(
    session: AsyncSession, target: _Target, return_path: Callable[[Order], str]
) -> str | None:
    """Взять или завести заказ и платёж: адрес формы ЮKassa, None — уже оплачено.

    `return_path` строит адрес возврата по заказу: какой заказ окажется в
    работе, известно только здесь. Не коммитит; бросает OrderError и
    PaymentError — откат на вызывающем.
    """
    order = await _new_order(session, target)
    # Заказ мог достаться от прошлого захода вместе со ссылкой на форму
    # оплаты. ЮKassa закрывает неоплаченные платежи сама, а уведомление
    # об этом могло не дойти — тогда без проверки человек при каждом
    # нажатии возвращался бы на мёртвую форму и купить не смог бы вовсе.
    if order.confirmation_url:
        await orders.sync_status(session, order)
        if order.is_paid:
            return None
        if order.status is not OrderStatus.PENDING:
            # Платёж закрыт, платить по нему нечем: заводим новый заказ.
            # Тем же он быть не может — ключом идемпотентности служит его
            # токен, и ЮKassa вернула бы по нему тот же мёртвый платёж.
            order = await _new_order(session, target)
    # Абсолютный адрес обязателен: ЮKassa возвращает человека из своего
    # домена, относительный путь ей не годится.
    return await orders.start_payment(
        session, order, return_url=_absolute(return_path(order))
    )


def _order_matches(order: Order, target: _Target) -> bool:
    """Тот ли это заказ, за который платили на этой странице.

    Обе колонки сравниваются обязательно: у парного заказа chart_id тоже
    заполнен — это якорная карта инициатора, общая у всех его пар. Проверка
    по одной карте приняла бы заказ на «я и Маша» за оплату «я и Лены».

    VIP-заказ по токену карты не принимается: у него своя страница возврата,
    а здешняя поставила бы его в генерацию.
    """
    if order.report_type in _ORDER_ONLY_TYPES or target.chart is None:
        return False
    pair_id = target.pair.id if target.pair is not None else None
    return order.chart_id == target.chart.id and order.pair_id == pair_id


def _vk_return_url(target: _Target) -> str | None:
    """Ссылка обратно в Mini App на экран купленного разбора. None — id не задан.

    Открывается она в браузере телефона, а VK уже перекидывает в приложение.
    """
    app_id = get_settings().vk_app_id
    if app_id is None:
        return None
    return f"https://vk.ru/app{app_id}#{target.report_path}"


def _page_context(
    target: _Target,
    *,
    paid: bool,
    back: str = "",
    error: str | None = None,
    form_action: str | None = None,
    order: Order | None = None,
) -> dict:
    """Данные витрины оплаты — одним словарём для шаблона.

    `form_action` задаёт VIP-витрина: её кнопка шлёт форму на адрес заказа.
    """
    is_pair = target.pair is not None
    is_forecast_2027 = target.rtype is ReportType.FORECAST_2027
    forecast_data = (order.forecast_data if order is not None else None) or {}
    is_gift = is_forecast_2027 and bool(forecast_data.get("is_gift"))

    # Для прогноза 2027 берём зафиксированную сумму ждущего заказа, чтобы цена на витрине совпадала со счётом ЮKassa.
    if is_forecast_2027 and order is not None and order.status is OrderStatus.PENDING:
        display_price = order.amount // 100
    else:
        display_price = orders.price_rub(target.rtype)

    if is_pair or is_gift:
        person_name = None
    elif is_forecast_2027:
        rec_name = (forecast_data.get("recipient") or {}).get("name")
        person_name = rec_name or (target.chart.person_name if target.chart is not None else None)
    else:
        person_name = target.chart.person_name if target.chart is not None else None

    return {
        "form_action": form_action or f"/pay/{target.token}",
        # VIP и прогноз 2027 не открываются сразу после оплаты, а приходят в личку —
        # шаблону это меняет и обещание, и состояние «уже оплачено».
        "is_vip": target.rtype in _ORDER_ONLY_TYPES,
        # Пара из бота: данных рождения на витрине нет — за ней двое людей.
        "is_vip_pair": target.rtype is ReportType.VIP_PAIR,
        "is_forecast_2027": is_forecast_2027,
        "is_gift": is_gift,
        "chart": target.chart,
        # Шаблон по нему решает, показывать ли данные рождения: у пары и подарка
        # их на странице нет (152-ФЗ).
        "is_pair": is_pair,
        "chart_token": target.token,
        # Готовый адрес экрана во фронте: шаблон собрать его не может —
        # корень фронта живёт в настройках, а не в шаблоне.
        "chart_url": _app_url(target.app_path),
        "report_type": target.rtype.value,
        "back": back,
        "title": orders.title(target.rtype),
        "price": display_price,
        "titles": reports.section_titles(target.rtype),
        "person_name": person_name,
        "paid": paid,
        "error": error,
    }


def _absolute(path: str) -> str:
    """Адрес нашей страницы с доменом. Бросает OrderError, если домен не задан.

    Домен берём из настроек, а не из заголовков запроса: Host подделывается
    клиентом, и подделанный уехал бы в ЮKassa как адрес возврата.
    """
    base = get_settings().public_base_url
    if base is None:
        raise orders.OrderError("В .env не задан PUBLIC_BASE_URL — платить некуда")
    return f"{base.rstrip('/')}{path}"


async def _start_generation(
    session: AsyncSession, background: BackgroundTasks, order: Order
) -> None:
    """Поставить оплаченный разбор в очередь на генерацию.

    Карту и пару достаём отдельно: у оплаченного заказа они могут быть уже
    удалены (колонки обнуляются, чтобы заказ пережил удаление персональных
    данных), и тогда генерировать нечего.
    """
    if order.report_type in _ORDER_ONLY_TYPES:
        # VIP готовит владелец руками; промпта под этот тип нет.
        return
    if order.pair_id is not None:
        pair = await session.get(Pair, order.pair_id)
        # Пару сносит каскадом удаление любой из двух карт, поэтому проверка
        # на собранность тут не лишняя: calc у половинки пустой.
        if pair is None or not pair.is_complete:
            return
        await events.log(
            session,
            events.REPORT_REQUESTED,
            user_id=order.user_id,
            pair_id=pair.id,
            type=order.report_type.value,
        )
        await session.commit()
        generation.schedule_pair(background, pair, order.report_type)
        return

    if order.chart_id is None:
        return
    chart = await session.get(Chart, order.chart_id)
    if chart is None:
        return

    await events.log(
        session,
        events.REPORT_REQUESTED,
        user_id=order.user_id,
        chart_id=chart.id,
        type=order.report_type.value,
    )
    await session.commit()
    generation.schedule(background, chart, order.report_type)
