"""Ядро chatbot.router: кодовые слова, сброс и меню без VK и БД."""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.chatbot import router, states, texts
from app.chatbot.types import Incoming, Reply
from app.models import User


@dataclass
class FakeUser:
    id: int = 1
    subscribed: bool = False


@dataclass
class FakeDialog:
    user_id: int = 1
    state: str = states.IDLE
    data: dict[str, Any] = field(default_factory=dict)
    paused_until: Any = None
    menu_shown_at: Any = None


@dataclass
class FakeSession:
    added: list[Any] = field(default_factory=list)

    def add(self, obj: Any) -> None:
        self.added.append(obj)


@pytest.fixture
def dialog() -> FakeDialog:
    return FakeDialog()


@pytest.fixture
def user() -> FakeUser:
    return FakeUser()


@pytest.fixture
def session() -> FakeSession:
    return FakeSession()


@pytest.fixture
def patched_storage(
    monkeypatch: pytest.MonkeyPatch, dialog: FakeDialog
) -> FakeDialog:
    """Диалог в памяти: load отдаёт его, save/reset меняют поля."""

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


def _incoming(
    text: str,
    *,
    payload: dict[str, Any] | None = None,
    ref: str | None = None,
) -> Incoming:
    return Incoming(platform="vk", external_id="100", text=text, payload=payload, ref=ref)


async def _handle(
    session: FakeSession, user: FakeUser, incoming: Incoming
) -> list[Reply]:
    # Фейки duck-typing'ом совпадают с тем, что читает handle; cast — для IDE.
    return await router.handle(
        cast(AsyncSession, session),
        cast(User, user),
        incoming,
    )


def test_router_does_not_import_app_vk() -> None:
    """В исходнике router.py нет импортов из app.vk (граница слоёв)."""
    assert router.__file__ is not None
    tree = ast.parse(Path(router.__file__).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            assert not node.module.startswith("app.vk"), node.module
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith("app.vk"), alias.name


@pytest.mark.parametrize(
    "text",
    ["КАРТА", "карта ", "Карта", "кАрта", "  карта  "],
)
async def test_karta_starts_natal(
    text: str,
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
) -> None:
    assert patched_storage is dialog
    replies = await _handle(session, user, _incoming(text))
    assert dialog.state == states.NATAL_DATE
    assert len(replies) == 1
    assert isinstance(replies[0], Reply)
    assert replies[0].text == texts.NATAL_ASK_ALL


@pytest.mark.parametrize("text", ["Пара", "пара", "ПАРА", " пара "])
async def test_para_starts_pair_flow(
    text: str,
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
) -> None:
    assert patched_storage is dialog
    replies = await _handle(session, user, _incoming(text))
    # Своих данных ещё нет — ПАРА начинает со сбора по потоку КАРТЫ.
    assert dialog.state == states.NATAL_DATE
    assert dialog.data["purpose"] == "pair"
    assert dialog.data["pair"]["ref"] == "pair_dm"
    assert [r.text for r in replies] == [texts.PAIR_ASK_SELF]
    assert _event_names(session) == ["pair_started"]


async def test_unknown_text_in_idle_shows_menu(
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
) -> None:
    assert patched_storage is dialog
    replies = await _handle(session, user, _incoming("привет"))
    assert dialog.state == states.IDLE
    assert len(replies) == 1
    assert replies[0].text == texts.MENU_TEXT
    # 4 ряда по одной кнопке: прогноз на 2027, гороскопы, натальная карта, совместимость.
    assert len(replies[0].buttons) == 4


async def test_menu_text_resets_state(
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
) -> None:
    assert patched_storage is dialog
    dialog.state = states.NATAL_DATE
    dialog.data = {"draft": True}
    replies = await _handle(session, user, _incoming("Меню"))
    assert dialog.state == states.IDLE
    assert dialog.data == {}
    assert replies[0].text == texts.MENU_TEXT


async def test_start_payload_resets_state(
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
) -> None:
    assert patched_storage is dialog
    dialog.state = states.NATAL_WAIT
    replies = await _handle(
        session, user, _incoming("", payload={"command": "start"})
    )
    assert dialog.state == states.IDLE
    assert replies[0].text == texts.MENU_TEXT


async def test_normalize_yo_and_spaces() -> None:
    assert router.normalize("  КАРТЁ  ") == "карте"
    assert router.normalize("пара\t\n") == "пара"


# --- вход только подписчикам (flows/gate.py) ---------------------------------


def _member(*answers: bool | None):
    """Проверка подписки, отдающая ответы по очереди; calls — сколько раз спросили."""
    queue = list(answers)

    async def check() -> bool | None:
        check.calls += 1
        return queue.pop(0)

    check.calls = 0
    return check


async def _gated(session, user, incoming, check) -> list[Reply]:
    return await router.handle(
        cast(AsyncSession, session), cast(User, user), incoming, is_member=check
    )


def _event_names(session: FakeSession) -> list[str]:
    return [e.name for e in session.added if hasattr(e, "name")]


@pytest.mark.parametrize(
    ("incoming", "text", "target"),
    [
        (_incoming("КАРТА"), texts.GATE_NATAL, "natal"),
        (_incoming("", payload={"cmd": "natal"}), texts.GATE_NATAL, "natal"),
        (_incoming("9.03.1987, 14:30, Егорьевск"), texts.GATE_NATAL, "natal"),
        (_incoming("пара"), texts.GATE_PAIR, "pair"),
        (_incoming("", payload={"cmd": "pair"}), texts.GATE_PAIR, "pair"),
    ],
)
async def test_gate_stops_non_member_before_questions(
    incoming: Incoming,
    text: str,
    target: str,
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
) -> None:
    [reply] = await _gated(session, user, incoming, _member(False))
    assert reply.text == text
    link, check = [row[0] for row in reply.buttons]
    assert link.url == texts.GROUP_URL
    assert check.payload == {"cmd": "gate_check", "target": target}
    assert dialog.state == states.IDLE
    assert _event_names(session) == ["gate_shown"]


@pytest.mark.parametrize("answer", [True, None])
async def test_gate_lets_member_and_unknown_through(
    answer: bool | None,
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
) -> None:
    [reply] = await _gated(session, user, _incoming("КАРТА"), _member(answer))
    assert reply.text == texts.NATAL_ASK_ALL
    assert "gate_shown" not in _event_names(session)
    assert "gate_passed" not in _event_names(session)


async def test_gate_check_not_yet_keeps_data_and_does_not_log_again(
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
) -> None:
    check = _member(False, False)
    await _gated(session, user, _incoming("9.03.1987, 14:30, Егорьевск"), check)
    [reply] = await _gated(
        session, user, _incoming("", payload={"cmd": "gate_check", "target": "natal"}), check
    )
    assert reply.text == texts.GATE_NOT_YET
    assert len(reply.buttons) == 2
    assert dialog.data["gate"]["text"] == "9.03.1987, 14:30, Егорьевск"
    assert _event_names(session) == ["gate_shown"]


async def test_gate_check_passed_continues_with_saved_text(
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
) -> None:
    # Время не указано: сбор должен продолжиться с вопроса о времени, а не с даты.
    check = _member(False, True)
    await _gated(session, user, _incoming("9.03.1987"), check)
    replies = await _gated(
        session, user, _incoming("", payload={"cmd": "gate_check", "target": "natal"}), check
    )
    assert check.calls == 2
    assert dialog.state == states.NATAL_TIME
    assert dialog.data["date"] == "1987-03-09"
    assert "gate" not in dialog.data
    assert replies[0].text.startswith("9 марта 1987")
    assert _event_names(session)[:2] == ["gate_shown", "gate_passed"]


async def test_gate_check_passed_opens_pair(
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
) -> None:
    check = _member(False, True)
    await _gated(session, user, _incoming("пара"), check)
    [reply] = await _gated(
        session, user, _incoming("", payload={"cmd": "gate_check", "target": "pair"}), check
    )
    assert reply.text == texts.PAIR_ASK_SELF
    assert _event_names(session) == ["gate_shown", "gate_passed", "pair_started"]
    # ref входа пережил гейт: после «Я подписался» он тот же, что до просьбы.
    assert dialog.data["pair"]["ref"] == "pair_dm"
    assert "gate" not in dialog.data


async def test_gate_does_not_touch_vip(
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
) -> None:
    check = _member()
    await _gated(session, user, _incoming("", payload={"cmd": "vip"}), check)
    assert check.calls == 0


async def test_widget_natal_ref_starts_natal_and_respects_gate(
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
) -> None:
    [gate_reply] = await _gated(
        session,
        user,
        _incoming("Начать", payload={"command": "start"}, ref="widget_natal"),
        _member(False),
    )
    assert gate_reply.text == texts.GATE_NATAL

    [natal_reply] = await _gated(
        session,
        user,
        _incoming("Начать", payload={"command": "start"}, ref="widget_natal"),
        _member(True),
    )
    assert natal_reply.text == texts.NATAL_ASK_ALL
    assert dialog.state == states.NATAL_DATE


async def test_widget_pair_ref_starts_pair_and_respects_gate(
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
) -> None:
    [gate_reply] = await _gated(
        session,
        user,
        _incoming("Начать", payload={"command": "start"}, ref="widget_pair"),
        _member(False),
    )
    assert gate_reply.text == texts.GATE_PAIR

    [pair_reply] = await _gated(
        session,
        user,
        _incoming("Начать", payload={"command": "start"}, ref="widget_pair"),
        _member(True),
    )
    assert pair_reply.text == texts.PAIR_ASK_SELF
    assert dialog.data["pair"]["ref"] == "widget_pair"


@pytest.mark.parametrize("ref", ["menu_natal", "MENU_NATAL", "comment_natal"])
async def test_menu_natal_ref_starts_natal_and_respects_gate(
    ref: str,
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
) -> None:
    [gate_reply] = await _gated(
        session,
        user,
        _incoming("Начать", payload={"command": "start"}, ref=ref),
        _member(False),
    )
    assert gate_reply.text == texts.GATE_NATAL

    [natal_reply] = await _gated(
        session,
        user,
        _incoming("Начать", payload={"command": "start"}, ref=ref),
        _member(True),
    )
    assert natal_reply.text == texts.NATAL_ASK_ALL
    assert dialog.state == states.NATAL_DATE


@pytest.mark.parametrize("ref", ["menu_pair", "comment_pair"])
async def test_menu_pair_ref_starts_pair_and_respects_gate(
    ref: str,
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
) -> None:
    [gate_reply] = await _gated(
        session,
        user,
        _incoming("Начать", payload={"command": "start"}, ref=ref),
        _member(False),
    )
    assert gate_reply.text == texts.GATE_PAIR

    [pair_reply] = await _gated(
        session,
        user,
        _incoming("Начать", payload={"command": "start"}, ref=ref),
        _member(True),
    )
    assert pair_reply.text == texts.PAIR_ASK_SELF
    assert dialog.data["pair"]["ref"] == ref


async def test_comment_2027_ref_starts_forecast_2027(
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
) -> None:
    assert patched_storage is dialog
    replies = await _handle(
        session,
        user,
        _incoming("Начать", payload={"command": "start"}, ref="comment_2027"),
    )
    assert dialog.data["f2027_ref"] == "comment_2027"
    assert "2027" in replies[0].text


async def test_menu_horoscope_ref_opens_today_or_sign(
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
) -> None:
    user.sun_sign = None
    user.primary_chart_id = None
    replies = await _handle(
        session,
        user,
        _incoming("Начать", payload={"command": "start"}, ref="menu_horoscope"),
    )
    assert dialog.state == states.ASK_SIGN
    assert dialog.data.get("pending") == "today"
    assert replies[0].text == texts.ASK_SIGN


# --- повторное приветствие и пауза владельца ---


async def test_unknown_text_again_within_day_is_silent(
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
) -> None:
    assert patched_storage is dialog
    first = await _handle(session, user, _incoming("здравствуйте"))
    assert first[0].text == texts.MENU_TEXT
    assert dialog.menu_shown_at is not None
    assert await _handle(session, user, _incoming("спасибо")) == []


async def test_unknown_text_after_day_greets_again(
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
) -> None:
    assert patched_storage is dialog
    dialog.menu_shown_at = datetime.now(UTC) - timedelta(days=1, minutes=1)
    replies = await _handle(session, user, _incoming("ок"))
    assert replies[0].text == texts.MENU_TEXT


async def test_menu_word_greets_even_right_after_greeting(
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
) -> None:
    assert patched_storage is dialog
    dialog.menu_shown_at = datetime.now(UTC)
    replies = await _handle(session, user, _incoming("меню"))
    assert replies[0].text == texts.MENU_TEXT


@pytest.mark.parametrize("text", ["привет", "карта", "пара", "09.03.1987 Егорьевск"])
async def test_pause_silences_free_text(
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
    text: str,
) -> None:
    assert patched_storage is dialog
    dialog.paused_until = datetime.now(UTC) + timedelta(minutes=10)
    assert await _handle(session, user, _incoming(text)) == []


async def test_pause_silences_dialog_step(
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
) -> None:
    assert patched_storage is dialog
    dialog.state = states.NATAL_DATE
    dialog.paused_until = datetime.now(UTC) + timedelta(minutes=10)
    assert await _handle(session, user, _incoming("09.03.1987")) == []
    assert dialog.state == states.NATAL_DATE


async def test_pause_keeps_menu_button_and_pause(
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
) -> None:
    assert patched_storage is dialog
    until = datetime.now(UTC) + timedelta(minutes=10)
    dialog.paused_until = until
    replies = await _handle(session, user, _incoming("Меню", payload={"cmd": "menu"}))
    assert replies[0].text == texts.MENU_TEXT
    assert dialog.paused_until == until


async def test_expired_pause_answers_again(
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
) -> None:
    assert patched_storage is dialog
    dialog.paused_until = datetime.now(UTC) - timedelta(seconds=1)
    replies = await _handle(session, user, _incoming("привет"))
    assert replies[0].text == texts.MENU_TEXT


async def _owner(session: FakeSession, user: FakeUser, text: str) -> bool:
    return await router.handle_owner(cast(AsyncSession, session), cast(User, user), text)


async def test_owner_stop_pauses_for_30_minutes(
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
) -> None:
    assert patched_storage is dialog
    before = datetime.now(UTC)
    assert await _owner(session, user, " Стоп ")
    assert dialog.paused_until is not None
    assert before + router.PAUSE <= dialog.paused_until <= datetime.now(UTC) + router.PAUSE


async def test_owner_start_lifts_pause(
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
) -> None:
    assert patched_storage is dialog
    dialog.paused_until = datetime.now(UTC) + timedelta(minutes=10)
    assert await _owner(session, user, "СТАРТ")
    assert dialog.paused_until is None


async def test_owner_ordinary_text_is_not_command(
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
) -> None:
    assert patched_storage is dialog
    assert not await _owner(session, user, "стоп, сейчас пришлю разбор")
    assert dialog.paused_until is None
