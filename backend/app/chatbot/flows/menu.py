"""Главное меню, выбор знака, гороскоп на сегодня и на месяц, подписка.

Подписка — явный opt-in: новые пользователи бота создаются с subscribed=False
(app/vk/bot.py), флаг включают только кнопки «Подписаться» и BTN_DAILY.
Выбор знака флаг не меняет, только предлагает кнопку BTN_DAILY.
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.chatbot import parse, states, storage, texts
from app.chatbot.types import Button, Incoming, Reply
from app.llm.prompts import monthly_horoscope
from app.llm.prompts.daily_horoscope import SIGN_ORDER
from app.llm.prompts.sign_lines import SIGN_EMOJI
from app.models import BotDialog, ReportType, User
from app.services import broadcast, content, events, orders
from app.services import charts as charts_service
from app.services import sun_sign as sun_sign_service
from app.services import users as users_service
from astro_core.transits import sun_sign_bounds, sun_sign_on

logger = logging.getLogger(__name__)

_SIGN_BY_NORM = {s.lower().replace("ё", "е"): s for s in SIGN_ORDER}


def knows_sign(user: User) -> bool:
    """Знак известен: поле sun_sign или своя карта (рассылка берёт знак из неё)."""
    return bool(user.sun_sign or user.primary_chart_id)


def menu_reply(user: User) -> Reply:
    """Главное меню: 4 кнопки во всю ширину в нижней клавиатуре.

    Детали вынесены в inline-подменю (гороскопы, натальная карта, совместимость),
    чтобы не резать длинные подписи на телефоне и не занимать пол-экрана.
    """
    del user  # Сигнатура сохранена для вызывающих (router, giveaway_1000, тесты).
    return Reply(
        text=texts.MENU_TEXT,
        buttons=[
            # cmd "f2027" обрабатывает flows/forecast_2027.py — витрина с образцом PDF.
            [Button(texts.BTN_FORECAST_2027, {"cmd": "f2027"}, color="positive")],
            [Button(texts.BTN_HOROSCOPES, {"cmd": "horoscopes"})],
            [Button(texts.BTN_NATAL, {"cmd": "natal_menu"})],
            [Button(texts.BTN_PAIR, {"cmd": "pair_menu"})],
        ],
        inline=False,
    )


async def _reset_keeping_last(session: AsyncSession, dialog: BotDialog) -> None:
    """Вывести диалог из незавершённого шага, не теряя сохранённые данные рождения."""
    if dialog.state == states.IDLE:
        return
    last = (dialog.data or {}).get("last")
    next_data: dict[str, Any] = {"last": last} if isinstance(last, dict) else {}
    await storage.save(session, dialog, state=states.IDLE, data=next_data)


async def reply_horoscopes(session: AsyncSession, user: User) -> list[Reply]:
    """Inline-подменю «Гороскопы»: день, месяц, знак и управление рассылкой."""
    sign = await _resolve_sign(session, user)
    sign_status = (
        texts.HOROSCOPES_SIGN_KNOWN.format(sign=sign)
        if sign
        else texts.HOROSCOPES_SIGN_UNKNOWN
    )
    sub_status = texts.HOROSCOPES_SUB_ON if user.subscribed else texts.HOROSCOPES_SUB_OFF
    sign_label = texts.BTN_CHANGE_SIGN if sign else texts.BTN_CHOOSE_SIGN
    sub_button = (
        Button(texts.BTN_UNSUBSCRIBE_MENU, {"cmd": "unsubscribe"})
        if user.subscribed
        else Button(texts.BTN_DAILY, {"cmd": "subscribe"}, color="positive")
    )
    return [
        Reply(
            text=texts.HOROSCOPES_MENU.format(
                sign_status=sign_status, sub_status=sub_status
            ),
            buttons=[
                [
                    Button(texts.BTN_HOROSCOPE_TODAY, {"cmd": "today"}),
                    Button(texts.BTN_HOROSCOPE_MONTH, {"cmd": "month"}),
                ],
                [Button(sign_label, {"cmd": "sign"})],
                [sub_button],
            ],
            inline=True,
        )
    ]


def reply_natal_menu() -> list[Reply]:
    """Inline-подменю «Натальная карта»: выбор бесплатного или VIP-разбора."""
    if orders.is_for_sale(ReportType.VIP_NATAL):
        price = orders.price_rub(ReportType.VIP_NATAL)
        return [
            Reply(
                text=texts.NATAL_MENU.format(price=price),
                buttons=[
                    [Button(texts.BTN_NATAL_FREE, {"cmd": "natal"})],
                    [
                        Button(
                            texts.BTN_NATAL_VIP.format(price=price),
                            {"cmd": "vip"},
                            color="primary",
                        )
                    ],
                ],
                inline=True,
            )
        ]
    return [
        Reply(
            text=texts.NATAL_MENU_FREE_ONLY,
            buttons=[[Button(texts.BTN_NATAL_FREE, {"cmd": "natal"})]],
            inline=True,
        )
    ]


def reply_pair_menu() -> list[Reply]:
    """Inline-подменю «Совместимость»: выбор бесплатного тизера или разбора с астрологом."""
    if orders.is_for_sale(ReportType.VIP_PAIR):
        price = orders.price_rub(ReportType.VIP_PAIR)
        return [
            Reply(
                text=texts.PAIR_MENU.format(price=price),
                buttons=[
                    [Button(texts.BTN_PAIR_FREE, {"cmd": "pair"})],
                    [
                        Button(
                            texts.BTN_PAIR_VIP.format(price=price),
                            {"cmd": "pair_astrologer"},
                            color="primary",
                        )
                    ],
                ],
                inline=True,
            )
        ]
    return [
        Reply(
            text=texts.PAIR_MENU_FREE_ONLY,
            buttons=[[Button(texts.BTN_PAIR_FREE, {"cmd": "pair"})]],
            inline=True,
        )
    ]


async def dispatch(
    session: AsyncSession,
    user: User,
    dialog: BotDialog,
    payload: dict[str, Any],
) -> list[Reply] | None:
    """Обработать cmd меню/знака. None — команда не из этого flow."""
    cmd = str(payload.get("cmd", ""))
    if cmd == "horoscopes":
        await _reset_keeping_last(session, dialog)
        return await reply_horoscopes(session, user)
    if cmd == "natal_menu":
        await _reset_keeping_last(session, dialog)
        return reply_natal_menu()
    if cmd == "pair_menu":
        await _reset_keeping_last(session, dialog)
        return reply_pair_menu()
    if cmd == "sign":
        return await start_ask_sign(session, user, dialog)
    if cmd == "set_sign":
        return await _set_sign(session, user, dialog, payload.get("sign"))
    if cmd == "sign_date":
        return await _ask_date(session, dialog, dialog.data)
    if cmd == "today":
        if not knows_sign(user):
            return await start_ask_sign(
                session, user, dialog, pending="today"
            )
        if dialog.state != states.IDLE:
            await storage.reset(session, dialog)
        return await reply_today(session, user)
    if cmd == "month":
        if not knows_sign(user):
            return await start_ask_sign(
                session, user, dialog, pending="month"
            )
        if dialog.state != states.IDLE:
            await storage.reset(session, dialog)
        return await reply_month(session, user)
    if cmd == "subscribe":
        # Рассылка без знака человеку ничего не пришлёт (broadcast.recipients
        # требует знак) — сначала спрашиваем знак, подписку доделает
        # _after_sign_saved.
        if not knows_sign(user):
            return await start_ask_sign(
                session, user, dialog, pending="subscribe"
            )
        if dialog.state != states.IDLE:
            await storage.reset(session, dialog)
        return reply_subscribe(user)
    if cmd == "unsubscribe":
        if dialog.state != states.IDLE:
            await storage.reset(session, dialog)
        return reply_unsubscribe(user)
    return None


def reply_subscribe(user: User) -> list[Reply]:
    """Явный opt-in на утреннюю рассылку; повторное нажатие безвредно."""
    users_service.set_subscribed(user, True)
    return [Reply(text=texts.SUBSCRIBED), menu_reply(user)]


def reply_unsubscribe(user: User) -> list[Reply]:
    """Выключить рассылку; разрешение VK на сообщения не трогаем."""
    users_service.set_subscribed(user, False)
    return [Reply(text=texts.UNSUBSCRIBED), menu_reply(user)]


async def start_ask_sign(
    session: AsyncSession,
    user: User,
    dialog: BotDialog,
    *,
    pending: str | None = None,
) -> list[Reply]:
    """Открыть выбор знака двумя сообщениями (лимит VK — 10 inline-кнопок)."""
    data: dict[str, Any] = {}
    if pending:
        data["pending"] = pending
    await storage.save(session, dialog, state=states.ASK_SIGN, data=data)
    if user.sun_sign:
        text = texts.ASK_SIGN_AGAIN.format(sign=user.sun_sign)
    else:
        text = texts.ASK_SIGN
    return _sign_replies(text)


async def handle_ask_sign(
    session: AsyncSession,
    user: User,
    dialog: BotDialog,
    incoming: Incoming,
) -> list[Reply]:
    """Состояние ask_sign: payload уже разобран роутером; сюда — текст."""
    data = dict(dialog.data or {})
    normalized = incoming.text.strip()

    sign = _SIGN_BY_NORM.get(normalized.lower().replace("ё", "е"))
    if sign is not None:
        return await _set_sign(session, user, dialog, sign)

    guess = parse.parse_birth(normalized)
    if guess.bad_date:
        return [
            Reply(
                text=texts.SIGN_DATE_RANGE,
                buttons=[[Button(texts.BTN_MENU, {"cmd": "menu"})]],
                inline=True,
            )
        ]
    if guess.birth_date is None:
        return [
            Reply(
                text=texts.SIGN_BAD_DATE,
                buttons=[
                    [
                        Button(texts.BTN_MY_SIGN, {"cmd": "sign"}),
                        Button(texts.BTN_MENU, {"cmd": "menu"}),
                    ]
                ],
                inline=True,
            )
        ]
    return await _apply_birth_date(session, user, dialog, guess.birth_date, data)


def parse_birth_date(text: str) -> date | None:
    """Дата в любой форме, что понимает parse.parse_birth; None — не дата."""
    return parse.parse_birth(text).birth_date


def _sign_replies(text: str) -> list[Reply]:
    """Две inline-клавиатуры по 6 знаков в два столбца, во второй ещё «Ввести дату».

    У messages.send для inline максимум 10 кнопок (ошибка 911) — 12 знаков
    и дата в одном сообщении VK отвергает. Три в ряд со значком обрезали
    «Близнецы» и «Скорпион» на телефоне (04.11.2026).
    """
    sign_buttons = [_sign_button(sign) for sign in SIGN_ORDER]
    first = _button_rows(sign_buttons[:6], width=2)
    second = _button_rows(sign_buttons[6:], width=2)
    second.append([Button(texts.BTN_ENTER_DATE, {"cmd": "sign_date"})])
    return [
        Reply(text=text, buttons=first, inline=True),
        Reply(text=texts.ASK_SIGN_MORE, buttons=second, inline=True),
    ]


def _sign_button(sign: str) -> Button:
    """Кнопка «♈ Овен»: значок только в подписи, в payload знак чистым словом."""
    return Button(f"{SIGN_EMOJI[sign]} {sign}", {"cmd": "set_sign", "sign": sign})


def _button_rows(buttons: list[Button], *, width: int) -> list[list[Button]]:
    return [buttons[i : i + width] for i in range(0, len(buttons), width)]


async def _ask_date(
    session: AsyncSession,
    dialog: BotDialog,
    data: dict[str, Any],
) -> list[Reply]:
    next_data = {**data, "mode": "date"}
    await storage.save(session, dialog, state=states.ASK_SIGN, data=next_data)
    return [
        Reply(
            text=texts.ASK_SIGN_DATE,
            buttons=[[Button(texts.BTN_MENU, {"cmd": "menu"})]],
            inline=True,
        )
    ]


async def _apply_birth_date(
    session: AsyncSession,
    user: User,
    dialog: BotDialog,
    birth_date: date,
    data: dict[str, Any],
) -> list[Reply]:
    sign = sun_sign_on(birth_date)
    if sign is None:
        left, right = sun_sign_bounds(birth_date)
        cusp_data = {**data, "mode": "cusp"}
        await storage.save(session, dialog, state=states.ASK_SIGN, data=cusp_data)
        return [
            Reply(
                text=texts.ASK_SIGN_CUSP,
                buttons=[[_sign_button(left), _sign_button(right)]],
                inline=True,
            )
        ]
    await sun_sign_service.apply(session, user, sign)
    return await _after_sign_saved(session, user, dialog, sign, data)


async def _set_sign(
    session: AsyncSession,
    user: User,
    dialog: BotDialog,
    sign: Any,
) -> list[Reply]:
    if not isinstance(sign, str) or sign not in SIGN_ORDER:
        return await start_ask_sign(session, user, dialog)
    data = dict(dialog.data or {})
    await sun_sign_service.apply(session, user, sign)
    return await _after_sign_saved(session, user, dialog, sign, data)


async def _after_sign_saved(
    session: AsyncSession,
    user: User,
    dialog: BotDialog,
    sign: str,
    data: dict[str, Any],
) -> list[Reply]:
    await storage.save(session, dialog, state=states.IDLE, data={})
    saved = Reply(text=texts.SIGN_SAVED.format(sign=sign))
    pending = data.get("pending")
    if pending == "today":
        return [saved, *(await reply_today(session, user))]
    if pending == "month":
        return [saved, *(await reply_month(session, user))]
    if pending == "subscribe":
        return [saved, *reply_subscribe(user)]
    # Знак выбран сам по себе — предлагаем рассылку: именно для неё знак и нужен.
    if not user.subscribed:
        saved = Reply(
            text=saved.text,
            buttons=[[Button(texts.BTN_DAILY, {"cmd": "subscribe"})]],
            inline=True,
        )
    return [saved, menu_reply(user)]


async def reply_today(session: AsyncSession, user: User) -> list[Reply]:
    """Гороскоп на сегодня из поста рассылки; нет поста — «готовится» + меню."""
    sign = await _resolve_sign(session, user)
    if sign is None:
        # knows_sign мог сработать по битой карте без Солнца и без sun_sign.
        return [Reply(text=texts.TODAY_NOT_READY), menu_reply(user)]

    try:
        letters = await broadcast.letters_for(session, content.today_msk())
        text = letters[sign]
    except KeyError:
        # Пост есть, но знака в нём нет — тот же ответ, что «ещё готовится».
        logger.warning(
            "chatbot.today missing sign user_id=%s sign=%s", user.id, sign
        )
        return [Reply(text=texts.TODAY_NOT_READY), menu_reply(user)]
    except LookupError:
        logger.info(
            "chatbot.today not ready user_id=%s sign=%s", user.id, sign
        )
        return [Reply(text=texts.TODAY_NOT_READY), menu_reply(user)]

    await events.log(session, events.BOT_TODAY_SHOWN, user_id=user.id, sign=sign)
    return [_horoscope_reply(user, text)]


async def reply_month(session: AsyncSession, user: User) -> list[Reply]:
    """Гороскоп на текущий месяц; нет поста — «готовится» + меню."""
    sign = await _resolve_sign(session, user)
    if sign is None:
        return [Reply(text=texts.MONTH_NOT_READY), menu_reply(user)]

    month_start = monthly_horoscope.month_start_of(content.today_msk())
    try:
        letters = await broadcast.month_letters_for(session, month_start)
        text = letters[sign]
    except KeyError:
        logger.warning(
            "chatbot.month missing sign user_id=%s sign=%s month=%s",
            user.id,
            sign,
            month_start,
        )
        return [Reply(text=texts.MONTH_NOT_READY), menu_reply(user)]
    except LookupError:
        # Нет поста — сигнал владельцу в лог: cron/CLI ещё не прогнали месяц.
        logger.info(
            "chatbot.month not ready user_id=%s sign=%s month=%s",
            user.id,
            sign,
            month_start,
        )
        return [Reply(text=texts.MONTH_NOT_READY), menu_reply(user)]

    await events.log(session, events.BOT_MONTH_SHOWN, user_id=user.id, sign=sign)
    return [_horoscope_reply(user, text)]


def _horoscope_reply(user: User, text: str) -> Reply:
    """Текст знака; неподписанному — inline-кнопка подписки BTN_DAILY."""
    buttons: list[list[Button]] = []
    if not user.subscribed:
        buttons = [[Button(texts.BTN_DAILY, {"cmd": "subscribe"})]]
    return Reply(text=text, buttons=buttons, inline=bool(buttons))


async def _resolve_sign(session: AsyncSession, user: User) -> str | None:
    """Знак как в рассылке: выбранный вручную, иначе из своей карты."""
    if user.sun_sign:
        return user.sun_sign
    if user.primary_chart_id is not None:
        chart = await charts_service.get_chart(
            session, user.primary_chart_id, user_id=user.id
        )
        if chart is not None and chart.calc:
            from_chart = broadcast.sun_sign(chart.calc)
            if from_chart:
                return from_chart
    return None

