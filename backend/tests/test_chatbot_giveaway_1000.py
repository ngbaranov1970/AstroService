"""Тесты праздничного розыгрыша к 1000 подписчиков (слово «1000» в боте)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, cast

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.chatbot import router, states, texts
from app.chatbot.flows import gate
from app.chatbot.types import Button, Incoming, LinkButton, Reply
from app.models import Event, User
from app.services import events


@dataclass
class FakeUser:
    id: int = 1
    subscribed: bool = False
    sun_sign: str | None = None
    primary_chart_id: int | None = None


@dataclass
class FakeDialog:
    user_id: int = 1
    state: str = states.IDLE
    data: dict[str, Any] = field(default_factory=dict)
    paused_until: Any = None
    menu_shown_at: Any = None


@dataclass
class FakeGiveawaySession:
    """Минимальный фейк AsyncSession для запросов giveaway_1000 по Event."""

    added: list[Any] = field(default_factory=list)
    existing_by_user: dict[int, int] = field(default_factory=dict)

    def add(self, obj: Any) -> None:
        self.added.append(obj)
        if isinstance(obj, Event) and obj.name == events.GIVEAWAY_1000_JOINED:
            if obj.user_id is not None and isinstance(obj.props, dict):
                num = obj.props.get("number")
                if isinstance(num, int):
                    self.existing_by_user.setdefault(obj.user_id, num)

    async def scalar(self, stmt: Any) -> Any:
        compiled = str(stmt)
        if "count(" in compiled.lower():
            return len(self.existing_by_user)
        # Поиск существующего номера конкретного user_id
        params = stmt.compile().params
        for val in params.values():
            if isinstance(val, int) and val in self.existing_by_user:
                return {"number": self.existing_by_user[val]}
        return None


@pytest.fixture
def dialog() -> FakeDialog:
    return FakeDialog()


@pytest.fixture
def session() -> FakeGiveawaySession:
    return FakeGiveawaySession()


@pytest.fixture
def patched_storage(
    monkeypatch: pytest.MonkeyPatch, dialog: FakeDialog
) -> FakeDialog:
    async def fake_load(_session: Any, user_id: int) -> FakeDialog:
        dialog.user_id = user_id
        return dialog

    async def fake_save(
        _session: Any,
        d: FakeDialog,
        *,
        state: str | None = None,
        data: dict[str, Any] | None = None,
    ) -> None:
        if state is not None:
            d.state = state
        if data is not None:
            d.data = data

    async def fake_reset(_session: Any, d: FakeDialog) -> None:
        d.state = states.IDLE
        d.data = {}

    monkeypatch.setattr(router.storage, "load", fake_load)
    monkeypatch.setattr(router.storage, "save", fake_save)
    monkeypatch.setattr(router.storage, "reset", fake_reset)
    return dialog


def _incoming(text: str, *, payload: dict[str, Any] | None = None) -> Incoming:
    return Incoming(platform="vk", external_id="100", text=text, payload=payload)


async def _handle(
    session: FakeGiveawaySession,
    user: FakeUser,
    incoming: Incoming,
    *,
    member: bool | None = True,
) -> list[Reply]:
    async def check() -> bool | None:
        return member

    return list(
        await router.handle(
            cast(AsyncSession, session),
            cast(User, user),
            incoming,
            is_member=check,
        )
    )


@pytest.mark.parametrize("code", ["1000", " 1000 ", "1 000", "  1   000 "])
async def test_1000_assigns_first_number_and_logs_event(
    code: str,
    session: FakeGiveawaySession,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
) -> None:
    assert patched_storage is dialog
    user = FakeUser(id=10)
    replies = await _handle(session, user, _incoming(code), member=True)

    assert len(replies) == 1
    assert replies[0].text == texts.GIVEAWAY_1000_JOINED.format(number=1)
    assert replies[0].inline is False
    assert replies[0].buttons

    joined = [
        e for e in session.added
        if isinstance(e, Event) and e.name == events.GIVEAWAY_1000_JOINED
    ]
    assert len(joined) == 1
    assert joined[0].user_id == 10
    assert joined[0].props == {"number": 1}


async def test_1000_repeat_returns_same_number_without_duplicate(
    session: FakeGiveawaySession,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
) -> None:
    assert patched_storage is dialog
    user1 = FakeUser(id=10)
    user2 = FakeUser(id=20)

    r1 = await _handle(session, user1, _incoming("1000"), member=True)
    r2 = await _handle(session, user2, _incoming("1000"), member=True)
    r1_again = await _handle(session, user1, _incoming("1000"), member=True)

    assert "№1" in r1[0].text
    assert "№2" in r2[0].text
    assert r1_again[0].text == texts.GIVEAWAY_1000_ALREADY.format(number=1)

    joined = [
        e for e in session.added
        if isinstance(e, Event) and e.name == events.GIVEAWAY_1000_JOINED
    ]
    assert len(joined) == 2


async def test_1000_requires_subscription_then_issues_number(
    session: FakeGiveawaySession,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
) -> None:
    assert patched_storage is dialog
    user = FakeUser(id=30)

    # Не подписан — показываем гейт, номер не выдаём
    blocked = await _handle(session, user, _incoming("1000"), member=False)
    assert len(blocked) == 1
    assert blocked[0].text == texts.GATE_GIVEAWAY_1000
    assert blocked[0].inline is True
    assert isinstance(blocked[0].buttons[0][0], LinkButton)
    check_btn = blocked[0].buttons[1][0]
    assert isinstance(check_btn, Button)
    assert check_btn.payload == {
        "cmd": gate.CMD_CHECK,
        "target": gate.TARGET_GIVEAWAY_1000,
    }
    assert not any(
        isinstance(e, Event) and e.name == events.GIVEAWAY_1000_JOINED
        for e in session.added
    )

    # Подписался и нажал «✅ Я подписался» — сразу получает №1
    passed = await _handle(
        session, user, _incoming("", payload=check_btn.payload), member=True
    )
    assert len(passed) == 1
    assert passed[0].text == texts.GIVEAWAY_1000_JOINED.format(number=1)


async def test_1000_interrupts_stuck_state_and_keeps_last_data(
    session: FakeGiveawaySession,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
) -> None:
    assert patched_storage is dialog
    dialog.state = states.NATAL_DATE
    dialog.data = {"last": {"city": "Москва"}, "draft": "junk"}
    user = FakeUser(id=40)

    replies = await _handle(session, user, _incoming("1000"), member=True)

    assert replies[0].text == texts.GIVEAWAY_1000_JOINED.format(number=1)
    assert dialog.state == states.IDLE
    assert dialog.data == {"last": {"city": "Москва"}}
