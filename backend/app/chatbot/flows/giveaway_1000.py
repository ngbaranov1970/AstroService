"""Праздничный розыгрыш к 1000 подписчиков: выдача порядкового номера.

Место в слоях: router.py (по слову «1000» / «1 000» после gate.closed) →
ЭТОТ ФАЙЛ → services/events.py. Номера хранятся в таблице events
(name='giveaway_1000_joined', props={'number': N}) — без отдельной миграции.
Повторное «1000» от того же пользователя возвращает прежний номер.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.chatbot import states, storage, texts
from app.chatbot.flows import menu
from app.chatbot.types import Reply
from app.models import BotDialog, Event, User
from app.services import events

logger = logging.getLogger(__name__)


async def _find_existing_number(session: AsyncSession, user_id: int) -> int | None:
    """Найти уже выданный номер участника в розыгрыше, если он писал раньше."""
    stmt = (
        select(Event.props)
        .where(
            Event.name == events.GIVEAWAY_1000_JOINED,
            Event.user_id == user_id,
        )
        .order_by(Event.id.asc())
        .limit(1)
    )
    props = await session.scalar(stmt)
    if isinstance(props, dict) and isinstance(props.get("number"), int):
        return props["number"]
    return None


async def _next_number(session: AsyncSession) -> int:
    """Следующий порядковый номер участника (1, 2, 3, ...)."""
    stmt = select(func.count(Event.id)).where(
        Event.name == events.GIVEAWAY_1000_JOINED
    )
    current = await session.scalar(stmt)
    return int(current or 0) + 1


async def join(
    session: AsyncSession, user: User, dialog: BotDialog
) -> list[Reply]:
    """Записать участника в розыгрыш (или напомнить его номер) и показать меню.

    Подписку на сообщество проверяет gate.closed() в роутере до вызова сюда.
    Сессию не коммитит.
    """
    # Выводим диалог из незавершённой анкеты, но сохраняем last для КАРТЫ/VIP.
    kept = {"last": dialog.data["last"]} if isinstance(dialog.data, dict) and "last" in dialog.data else {}
    await storage.save(session, dialog, state=states.IDLE, data=kept)
    dialog.menu_shown_at = datetime.now(UTC)

    existing = await _find_existing_number(session, user.id)
    if existing is not None:
        text = texts.GIVEAWAY_1000_ALREADY.format(number=existing)
    else:
        number = await _next_number(session)
        await events.log(
            session, events.GIVEAWAY_1000_JOINED, user_id=user.id, number=number
        )
        logger.info("giveaway_1000.joined user_id=%s number=%s", user.id, number)
        text = texts.GIVEAWAY_1000_JOINED.format(number=number)

    return [
        Reply(
            text=text,
            buttons=menu.menu_reply(user).buttons,
            inline=False,
        )
    ]
