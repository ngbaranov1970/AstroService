"""Маршрутизация сообщения: сброс → payload → кодовое слово → FSM → меню.

Flows: menu (меню, знак, гороскопы, подписка), natal (КАРТА), vip (платный
разбор), pair (ПАРА: тизер и заказ разбора пары), gate (КАРТА и ПАРА только
подписчикам сообщества). Долгую работу flows возвращают как Job — её выполняет run_job.
Про VK не знает — только Incoming/Reply.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.chatbot import states, storage
from app.chatbot.flows import forecast_2027, gate, giveaway_1000, menu, natal, pair, vip
from app.chatbot.types import Incoming, Job, MemberCheck, Outgoing
from app.models import BotDialog, User

logger = logging.getLogger(__name__)

_CODE_KARTA = "карта"
_CODE_PARA = "пара"
_CODE_2027 = "2027"
_CODES_1000 = frozenset({"1000", "1 000"})
_REF_NATAL = frozenset({"widget_natal", "menu_natal", "comment_natal"})
_REF_PAIR = frozenset({"widget_pair", "menu_pair", "comment_pair"})
_REF_HOROSCOPE = frozenset({"widget_horoscope", "menu_horoscope"})
_CODE_2027_RE = re.compile(r"(?<!\d)2027(?!\d)")
_RESET_TEXTS = frozenset({"меню", "начать", "старт", "start"})
_ASK_SIGN_CANCEL = frozenset({"отмена", "назад", "выйти"})
_LEADING_NON_WORD = re.compile(r"^[^\w]+")
# Текстовые названия кнопок меню (в том числе если человек набрал их вручную).
_MENU_TEXT_CMDS: dict[str, str] = {
    "гороскопы": "horoscopes",
    "подписаться": "subscribe",
    "гороскоп по утрам": "subscribe",
    "отписаться": "unsubscribe",
    "отписаться от рассылки": "unsubscribe",
    "гороскоп дня": "today",
    "гороскоп на сегодня": "today",
    "на сегодня": "today",
    "на месяц": "month",
    "гороскоп на месяц": "month",
    "натальная карта": "natal_menu",
    "совместимость": "pair_menu",
    "мой знак": "sign",
    "сменить знак": "sign",
    "выбрать знак": "sign",
    "карта с астрологом": "vip",
    "пара с астрологом": "pair_astrologer",
}
# Слова владельца в исходящем сообщении сообщества: «стоп» — бот молчит, «старт» — снова отвечает.
_OWNER_STOP = "стоп"
_OWNER_START = "старт"
PAUSE = timedelta(minutes=30)
# Повторное приветствие на непонятный текст — не чаще: иначе бот встревает в переписку.
_MENU_REPEAT = timedelta(days=1)
_WS = re.compile(r"\s+")
_VIP_STATES = frozenset({states.VIP_NAME, states.VIP_GENDER, states.VIP_CONFIRM})
_PAIR_STATES = frozenset(
    {states.PAIR_SELF, states.PAIR_PARTNER, states.PAIR_TEASER, states.PAIR_ORDER}
)


def normalize(text: str) -> str:
    """Нижний регистр, ё→е, края и повторные пробелы убрать."""
    return _WS.sub(" ", text.strip().lower().replace("ё", "е"))


def _is_2027_ref(ref: str) -> bool:
    """Любая ref-метка прогноза 2027: 2027, menu_2027, ads_2027, evening_2027."""
    return "2027" in ref


def mentions_2027(normalized: str) -> bool:
    """Текст содержит отдельное число 2027 («2027», «хочу 2027», «прогноз на 2027г»)."""
    return bool(_CODE_2027_RE.search(normalized))


def _menu_text_cmd(normalized: str) -> str | None:
    """Сопоставить текст с командой кнопки меню (с ведущими эмодзи или без них)."""
    cmd = _MENU_TEXT_CMDS.get(normalized)
    if cmd is not None:
        return cmd
    stripped = _LEADING_NON_WORD.sub("", normalized).strip()
    return _MENU_TEXT_CMDS.get(stripped)


async def handle(
    session: AsyncSession,
    user: User,
    incoming: Incoming,
    *,
    is_member: MemberCheck | None = None,
) -> Sequence[Outgoing]:
    """Разобрать входящее и вернуть ответы (и, возможно, Job последним).

    is_member — проверка подписки на сообщество от адаптера; без неё КАРТА
    и ПАРА открыты всем. Сессию не коммитит. Не пишет в лог текст сообщения — только user_id и state.
    """
    dialog = await storage.load(session, user.id)
    payload = incoming.payload or {}
    normalized = normalize(incoming.text)

    logger.info(
        "chatbot.handle user_id=%s state=%s has_payload=%s",
        user.id,
        dialog.state,
        bool(incoming.payload),
    )

    # Переходы по vk.me/...?ref= часто приходят вместе с кнопкой «Начать»
    # (payload={"command": "start"}): перехватываем ДО _is_reset, чтобы не потерять ref.
    if "cmd" not in payload and incoming.ref:
        ref = incoming.ref.strip()
        ref_key = ref.lower()
        if _is_2027_ref(ref_key):
            return await forecast_2027.show(session, user, dialog, ref=ref)
        if ref_key in _REF_NATAL:
            return await _start_natal(session, user, dialog, is_member)
        if ref_key in _REF_PAIR:
            return await _start_pair(session, user, dialog, is_member, ref=ref)
        if ref_key in _REF_HOROSCOPE:
            return await _dispatch_cmd(session, user, dialog, {"cmd": "today"}, is_member)

    if _is_reset(normalized, payload):
        await storage.reset(session, dialog)
        return [_greet(dialog, user)]

    if "cmd" in payload:
        return await _dispatch_cmd(session, user, dialog, payload, is_member)

    # Владелец ведёт разговор: кнопки и «Меню» работают, свободный текст — тишина.
    if _paused(dialog):
        return []

    if normalized in _CODES_1000:
        return await _start_giveaway_1000(session, user, dialog, is_member)
    if normalized == _CODE_2027 or (
        dialog.state != states.F2027_GIFT_FROM and mentions_2027(normalized)
    ):
        return await forecast_2027.show(
            session, user, dialog, ref=incoming.ref or forecast_2027.REF_DM
        )
    if normalized == _CODE_PARA:
        # ref из vk.me/…?ref= или из комментария (pair_post); иначе слово в личке.
        return await _start_pair(
            session, user, dialog, is_member, ref=incoming.ref or pair.REF_DM
        )
    if normalized == _CODE_KARTA or normalized.startswith(_CODE_KARTA + " "):
        # «КАРТА 9.03.1987 Егорьевск» — данные сразу за кодовым словом.
        rest = incoming.text.strip()[len(_CODE_KARTA) :].strip()
        return await _start_natal(
            session, user, dialog, is_member, first_text=rest or None
        )

    if dialog.state == states.ASK_SIGN and normalized in _ASK_SIGN_CANCEL:
        await storage.reset(session, dialog)
        return [_greet(dialog, user)]

    if dialog.state in (states.IDLE, states.ASK_SIGN):
        menu_cmd = _menu_text_cmd(normalized)
        if menu_cmd is not None:
            return await _dispatch_cmd(
                session, user, dialog, {"cmd": menu_cmd}, is_member
            )

    if dialog.state == states.ASK_SIGN:
        return await menu.handle_ask_sign(session, user, dialog, incoming)
    if natal.is_collecting(dialog.state) or dialog.state == states.NATAL_WAIT:
        return await natal.handle_text(session, user, dialog, incoming)
    if dialog.state in _VIP_STATES:
        return await vip.handle_text(session, user, dialog, incoming)
    if dialog.state in _PAIR_STATES:
        return await pair.handle_text(session, user, dialog, incoming)
    if dialog.state in forecast_2027.STATES:
        return await forecast_2027.handle_text(session, user, dialog, incoming)

    # Человек сразу прислал «9,03,1987, время не помню, Егорьевск» без КАРТА.
    if natal.looks_like_birth_data(incoming.text):
        return await _start_natal(
            session, user, dialog, is_member, first_text=incoming.text
        )
    # Непонятный текст («спасибо», «ок»): меню с приветствием — только после перерыва.
    shown = dialog.menu_shown_at
    if shown is not None and datetime.now(UTC) - shown < _MENU_REPEAT:
        return []
    return [_greet(dialog, user)]


def is_owner_command(text: str) -> bool:
    """«стоп» или «старт» — без обращения к базе, чтобы отсечь обычные исходящие сразу."""
    return normalize(text) in (_OWNER_STOP, _OWNER_START)


async def handle_owner(session: AsyncSession, user: User, text: str) -> bool:
    """Команда владельца из исходящего сообщения: «стоп» — пауза на PAUSE, «старт» — снять.

    True — текст был командой (адаптер уберёт его из переписки). Сессию не коммитит.
    """
    if not is_owner_command(text):
        return False
    normalized = normalize(text)
    dialog = await storage.load(session, user.id)
    pause = normalized == _OWNER_STOP
    dialog.paused_until = datetime.now(UTC) + PAUSE if pause else None
    logger.info("chatbot.owner user_id=%s pause=%s", user.id, pause)
    return True


async def run_job(session: AsyncSession, user: User, job: Job) -> Sequence[Outgoing]:
    """Выполнить отложенную работу из handle. Коммитит сама работа."""
    dialog = await storage.load(session, user.id)
    if job.name == natal.JOB_REPORT:
        return await natal.run_report(session, user, dialog)
    if job.name == pair.JOB_TEASER:
        return await pair.run_teaser(session, user, dialog)
    logger.error("chatbot.run_job unknown job=%s user_id=%s", job.name, user.id)
    return []


def _paused(dialog: BotDialog) -> bool:
    until = dialog.paused_until
    return until is not None and datetime.now(UTC) < until


def _greet(dialog: BotDialog, user: User) -> Outgoing:
    """Меню с приветствием; запоминает время, чтобы не повторять его на каждое слово."""
    dialog.menu_shown_at = datetime.now(UTC)
    return menu.menu_reply(user)


def _is_reset(normalized: str, payload: dict[str, Any]) -> bool:
    if normalized in _RESET_TEXTS:
        return True
    if payload.get("command") == "start":
        return True
    return payload.get("cmd") == "menu"


async def _dispatch_cmd(
    session: AsyncSession,
    user: User,
    dialog: BotDialog,
    payload: dict[str, Any],
    is_member: MemberCheck | None,
) -> Sequence[Outgoing]:
    cmd = str(payload.get("cmd", ""))
    if cmd in {"natal", "karta"}:
        return await _start_natal(session, user, dialog, is_member)
    if cmd in {"pair", "para"}:
        return await _start_pair(session, user, dialog, is_member, ref=pair.REF_MENU)
    if cmd == gate.CMD_CHECK:
        # «Я подписался»: проверяем заново и продолжаем с места остановки.
        if payload.get("target") == gate.TARGET_GIVEAWAY_1000:
            return await _start_giveaway_1000(
                session, user, dialog, is_member, retry=True
            )
        if payload.get("target") == gate.TARGET_PAIR:
            # ref входа гейт сохранил в своей метке — берём до того, как он её снимет.
            return await _start_pair(
                session, user, dialog, is_member,
                ref=gate.saved_text(dialog) or pair.REF_DM, retry=True,
            )
        return await _start_natal(
            session, user, dialog, is_member,
            first_text=gate.saved_text(dialog), retry=True,
        )

    # menu идёт первым: pair.dispatch перехватывает все прочие pair_* как PAIR_EXPIRED.
    for flow in (menu, natal, vip, pair, forecast_2027):
        handled = await flow.dispatch(session, user, dialog, payload)
        if handled is not None:
            return handled
    return [menu.menu_reply(user)]


async def _start_natal(
    session: AsyncSession,
    user: User,
    dialog: BotDialog,
    is_member: MemberCheck | None,
    *,
    first_text: str | None = None,
    retry: bool = False,
) -> Sequence[Outgoing]:
    """Бесплатная КАРТА: сначала подписка, потом сбор данных."""
    blocked = await gate.closed(
        session, user, dialog, is_member, gate.TARGET_NATAL,
        first_text=first_text, retry=retry,
    )
    if blocked is not None:
        return blocked
    return await natal.start(session, user, dialog, first_text=first_text)


async def _start_pair(
    session: AsyncSession,
    user: User,
    dialog: BotDialog,
    is_member: MemberCheck | None,
    *,
    ref: str,
    retry: bool = False,
) -> Sequence[Outgoing]:
    """Бесплатный тизер ПАРЫ: сначала подписка, потом сбор данных.

    ref едет через гейт в его метке (first_text): после «Я подписался»
    вход остаётся тем же, каким был до просьбы подписаться.
    """
    blocked = await gate.closed(
        session, user, dialog, is_member, gate.TARGET_PAIR, first_text=ref, retry=retry
    )
    if blocked is not None:
        return blocked
    return await pair.start(session, user, dialog, ref=ref)


async def _start_giveaway_1000(
    session: AsyncSession,
    user: User,
    dialog: BotDialog,
    is_member: MemberCheck | None,
    *,
    retry: bool = False,
) -> Sequence[Outgoing]:
    """Праздничный розыгрыш к 1000 подписчиков: сначала подписка, затем выдача номера."""
    blocked = await gate.closed(
        session, user, dialog, is_member, gate.TARGET_GIVEAWAY_1000, retry=retry
    )
    if blocked is not None:
        return blocked
    return await giveaway_1000.join(session, user, dialog)
