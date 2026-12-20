"""Меню и выбор знака: дата → знак, куспид → две кнопки, повтор меняет знак."""

from __future__ import annotations

from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any, cast

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.chatbot import router, states, texts
from app.chatbot.flows import menu
from app.chatbot.types import Incoming, Reply
from app.models import ReportType, User
from app.services import events, orders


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
class FakeSession:
    def __init__(self) -> None:
        self.added: list[Any] = []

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
    monkeypatch.setattr(menu.storage, "load", fake_load)
    monkeypatch.setattr(menu.storage, "save", fake_save)
    monkeypatch.setattr(menu.storage, "reset", fake_reset)
    return dialog


@pytest.fixture
def logged(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    calls: list[dict] = []

    async def fake_log(_session: Any, name: str, **props: Any) -> None:
        calls.append({"name": name, **props})

    def fake_set_sun_sign(u: FakeUser, sign: str) -> bool:
        changed = u.sun_sign != sign
        u.sun_sign = sign
        return changed

    monkeypatch.setattr(menu.sun_sign_service.events, "log", fake_log)
    monkeypatch.setattr(menu.sun_sign_service.users_service, "set_sun_sign", fake_set_sun_sign)
    return calls


def _incoming(text: str, *, payload: dict[str, Any] | None = None) -> Incoming:
    return Incoming(platform="vk", external_id="100", text=text, payload=payload)


async def _handle(
    session: FakeSession, user: FakeUser, incoming: Incoming
) -> list[Reply]:
    return await router.handle(
        cast(AsyncSession, session),
        cast(User, user),
        incoming,
    )


def test_parse_birth_date_formats() -> None:
    from datetime import date

    assert menu.parse_birth_date("11.05.1990") == date(1990, 5, 11)
    assert menu.parse_birth_date("11/5/1990") == date(1990, 5, 11)
    assert menu.parse_birth_date("не дата") is None


async def test_my_sign_opens_keyboard(
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
) -> None:
    assert patched_storage is dialog
    replies = await _handle(
        session, user, _incoming("", payload={"cmd": "sign"})
    )
    assert dialog.state == states.ASK_SIGN
    assert len(replies) == 2
    assert replies[0].text == texts.ASK_SIGN
    assert replies[0].inline is True
    # Inline VK ≤10 кнопок: 6 знаков, затем 6 + дата; по два в ряд — иначе
    # «♊ Близнецы» не влезает на телефоне.
    assert sum(len(row) for row in replies[0].buttons) == 6
    assert all(len(row) == 2 for row in replies[0].buttons)
    assert replies[0].buttons[0][0].label == "♈ Овен"
    assert replies[1].text == texts.ASK_SIGN_MORE
    assert replies[1].buttons[-1][0].label == texts.BTN_ENTER_DATE
    assert sum(len(row) for row in replies[1].buttons) == 7


async def test_date_1990_05_11_sets_taurus(
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
    logged: list[dict],
) -> None:
    assert patched_storage is dialog
    dialog.state = states.ASK_SIGN
    replies = await _handle(session, user, _incoming("11.05.1990"))
    assert user.sun_sign == "Телец"
    assert dialog.state == states.IDLE
    assert replies[0].text == texts.SIGN_SAVED.format(sign="Телец")
    assert replies[-1].text == texts.MENU_TEXT
    assert logged == [
        {"name": events.SUN_SIGN_ENTERED, "user_id": 1, "sign": "Телец"}
    ]


async def test_cusp_1985_06_22_offers_two_signs(
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
    logged: list[dict],
) -> None:
    assert patched_storage is dialog
    dialog.state = states.ASK_SIGN
    replies = await _handle(session, user, _incoming("22.06.1985"))
    assert user.sun_sign is None
    assert dialog.state == states.ASK_SIGN
    assert replies[0].text == texts.ASK_SIGN_CUSP
    labels = [b.label for b in replies[0].buttons[0]]
    assert labels == ["♊ Близнецы", "♋ Рак"]
    assert logged == []


async def test_cusp_choice_saves_sign(
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
    logged: list[dict],
) -> None:
    assert patched_storage is dialog
    dialog.state = states.ASK_SIGN
    dialog.data = {"mode": "cusp"}
    replies = await _handle(
        session, user, _incoming("", payload={"cmd": "set_sign", "sign": "Рак"})
    )
    assert user.sun_sign == "Рак"
    assert dialog.state == states.IDLE
    assert replies[0].text == texts.SIGN_SAVED.format(sign="Рак")
    assert logged == [
        {"name": events.SUN_SIGN_ENTERED, "user_id": 1, "sign": "Рак"}
    ]


async def test_my_sign_again_changes_value(
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
    logged: list[dict],
) -> None:
    assert patched_storage is dialog
    user.sun_sign = "Телец"
    replies = await _handle(
        session, user, _incoming("", payload={"cmd": "sign"})
    )
    assert texts.ASK_SIGN_AGAIN.format(sign="Телец") == replies[0].text

    await _handle(
        session, user, _incoming("", payload={"cmd": "set_sign", "sign": "Лев"})
    )
    assert user.sun_sign == "Лев"
    assert logged == [
        {"name": events.SUN_SIGN_ENTERED, "user_id": 1, "sign": "Лев"}
    ]


async def test_today_without_sign_asks_sign(
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
) -> None:
    assert patched_storage is dialog
    replies = await _handle(
        session, user, _incoming("", payload={"cmd": "today"})
    )
    assert dialog.state == states.ASK_SIGN
    assert dialog.data.get("pending") == "today"
    assert replies[0].text == texts.ASK_SIGN


async def test_today_with_sign_returns_letter(
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert patched_storage is dialog
    user.sun_sign = "Лев"
    letter = "Лев\nСегодня хороший день."

    async def fake_letters(_session: Any, _day: Any) -> dict[str, str]:
        return {"Лев": letter}

    monkeypatch.setattr(menu.broadcast, "letters_for", fake_letters)
    replies = await _handle(
        session, user, _incoming("", payload={"cmd": "today"})
    )
    assert dialog.state == states.IDLE
    assert replies[0].text == letter
    assert replies[0].buttons == [
        [menu.Button(texts.BTN_DAILY, {"cmd": "subscribe"})]
    ]
    [event] = session.added
    assert (event.name, event.props) == (menu.events.BOT_TODAY_SHOWN, {"sign": "Лев"})
    assert replies[0].inline is True


async def test_today_subscribed_omits_daily_button(
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert patched_storage is dialog
    user.sun_sign = "Лев"
    user.subscribed = True

    async def fake_letters(_session: Any, _day: Any) -> dict[str, str]:
        return {"Лев": "текст"}

    monkeypatch.setattr(menu.broadcast, "letters_for", fake_letters)
    replies = await _handle(
        session, user, _incoming("", payload={"cmd": "today"})
    )
    assert replies[0].text == "текст"
    assert replies[0].buttons == []
    assert replies[0].inline is False


async def test_today_without_post_says_not_ready(
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert patched_storage is dialog
    user.sun_sign = "Лев"

    async def fake_letters(_session: Any, _day: Any) -> dict[str, str]:
        raise LookupError("нет поста")

    monkeypatch.setattr(menu.broadcast, "letters_for", fake_letters)
    replies = await _handle(
        session, user, _incoming("", payload={"cmd": "today"})
    )
    assert replies[0].text == texts.TODAY_NOT_READY
    assert replies[1].text == texts.MENU_TEXT


async def test_month_with_sign_returns_letter(
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert patched_storage is dialog
    user.sun_sign = "Лев"
    letter = "Вступление\n\nЛев\nНоябрь яркий."

    async def fake_month(_session: Any, _day: Any) -> dict[str, str]:
        return {"Лев": letter}

    monkeypatch.setattr(menu.broadcast, "month_letters_for", fake_month)
    replies = await _handle(
        session, user, _incoming("", payload={"cmd": "month"})
    )
    assert dialog.state == states.IDLE
    assert replies[0].text == letter
    assert replies[0].buttons == [
        [menu.Button(texts.BTN_DAILY, {"cmd": "subscribe"})]
    ]
    [event] = session.added
    assert (event.name, event.props) == (menu.events.BOT_MONTH_SHOWN, {"sign": "Лев"})


async def test_month_without_post_says_not_ready(
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert patched_storage is dialog
    user.sun_sign = "Лев"

    async def fake_month(_session: Any, _day: Any) -> dict[str, str]:
        raise LookupError("нет поста")

    monkeypatch.setattr(menu.broadcast, "month_letters_for", fake_month)
    replies = await _handle(
        session, user, _incoming("", payload={"cmd": "month"})
    )
    assert replies[0].text == texts.MONTH_NOT_READY
    assert replies[1].text == texts.MENU_TEXT


async def test_month_without_sign_asks_sign(
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
) -> None:
    assert patched_storage is dialog
    replies = await _handle(
        session, user, _incoming("", payload={"cmd": "month"})
    )
    assert dialog.state == states.ASK_SIGN
    assert dialog.data.get("pending") == "month"
    assert replies[0].text == texts.ASK_SIGN


async def test_pending_month_after_sign_returns_letter(
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
    logged: list[dict],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert patched_storage is dialog
    dialog.state = states.ASK_SIGN
    dialog.data = {"pending": "month"}
    letter = "Рак\nМесяц спокойный."

    async def fake_month(_session: Any, _day: Any) -> dict[str, str]:
        return {"Рак": letter}

    monkeypatch.setattr(menu.broadcast, "month_letters_for", fake_month)
    replies = await _handle(
        session, user, _incoming("", payload={"cmd": "set_sign", "sign": "Рак"})
    )
    assert user.sun_sign == "Рак"
    assert replies[0].text == texts.SIGN_SAVED.format(sign="Рак")
    assert replies[1].text == letter
    assert logged[0]["sign"] == "Рак"


async def test_pending_today_after_sign_returns_letter(
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
    logged: list[dict],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert patched_storage is dialog
    dialog.state = states.ASK_SIGN
    dialog.data = {"pending": "today"}
    letter = "Рак\nДень спокойный."

    async def fake_letters(_session: Any, _day: Any) -> dict[str, str]:
        return {"Рак": letter}

    monkeypatch.setattr(menu.broadcast, "letters_for", fake_letters)
    replies = await _handle(
        session, user, _incoming("", payload={"cmd": "set_sign", "sign": "Рак"})
    )
    assert user.sun_sign == "Рак"
    assert replies[0].text == texts.SIGN_SAVED.format(sign="Рак")
    assert replies[1].text == letter
    assert logged[0]["sign"] == "Рак"


async def test_set_sign_does_not_subscribe(
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
    logged: list[dict],
) -> None:
    assert patched_storage is dialog
    assert user.subscribed is False
    await _handle(
        session, user, _incoming("", payload={"cmd": "set_sign", "sign": "Дева"})
    )
    assert user.subscribed is False
    assert user.sun_sign == "Дева"
    assert logged[0]["sign"] == "Дева"


async def test_set_sign_offers_daily_button(
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
    logged: list[dict],
) -> None:
    assert patched_storage is dialog
    replies = await _handle(
        session, user, _incoming("", payload={"cmd": "set_sign", "sign": "Дева"})
    )
    assert replies[0].text == texts.SIGN_SAVED.format(sign="Дева")
    assert replies[0].buttons == [
        [menu.Button(texts.BTN_DAILY, {"cmd": "subscribe"})]
    ]
    assert replies[0].inline is True
    assert replies[-1].text == texts.MENU_TEXT


async def test_set_sign_subscribed_omits_daily_button(
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
    logged: list[dict],
) -> None:
    assert patched_storage is dialog
    user.subscribed = True
    replies = await _handle(
        session, user, _incoming("", payload={"cmd": "set_sign", "sign": "Дева"})
    )
    assert replies[0].buttons == []
    assert replies[0].inline is False


def test_menu_is_bottom_keyboard(user: FakeUser) -> None:
    # 4 ряда по одной кнопке во всю ширину — подписи не режутся на телефоне.
    reply = menu.menu_reply(user)
    assert reply.inline is False
    assert [[(b.label, b.payload, b.color) for b in row] for row in reply.buttons] == [
        [(texts.BTN_FORECAST_2027, {"cmd": "f2027"}, "positive")],
        [(texts.BTN_HOROSCOPES, {"cmd": "horoscopes"}, "secondary")],
        [(texts.BTN_NATAL, {"cmd": "natal_menu"}, "secondary")],
        [(texts.BTN_PAIR, {"cmd": "pair_menu"}, "secondary")],
    ]


async def test_horoscopes_submenu_without_sign_and_unsubscribed(
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
) -> None:
    assert patched_storage is dialog
    [reply] = await _handle(session, user, _incoming("", payload={"cmd": "horoscopes"}))
    assert reply.inline is True
    assert texts.HOROSCOPES_SIGN_UNKNOWN in reply.text
    assert texts.HOROSCOPES_SUB_OFF in reply.text
    assert [[(b.label, b.payload, b.color) for b in row] for row in reply.buttons] == [
        [
            (texts.BTN_HOROSCOPE_TODAY, {"cmd": "today"}, "secondary"),
            (texts.BTN_HOROSCOPE_MONTH, {"cmd": "month"}, "secondary"),
        ],
        [(texts.BTN_CHOOSE_SIGN, {"cmd": "sign"}, "secondary")],
        [(texts.BTN_DAILY, {"cmd": "subscribe"}, "positive")],
    ]


async def test_horoscopes_submenu_with_sign_and_subscribed(
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
) -> None:
    assert patched_storage is dialog
    user.sun_sign = "Лев"
    user.subscribed = True
    [reply] = await _handle(session, user, _incoming("", payload={"cmd": "horoscopes"}))
    assert reply.inline is True
    assert texts.HOROSCOPES_SIGN_KNOWN.format(sign="Лев") in reply.text
    assert texts.HOROSCOPES_SUB_ON in reply.text
    assert [[(b.label, b.payload) for b in row] for row in reply.buttons] == [
        [
            (texts.BTN_HOROSCOPE_TODAY, {"cmd": "today"}),
            (texts.BTN_HOROSCOPE_MONTH, {"cmd": "month"}),
        ],
        [(texts.BTN_CHANGE_SIGN, {"cmd": "sign"})],
        [(texts.BTN_UNSUBSCRIBE_MENU, {"cmd": "unsubscribe"})],
    ]


async def test_natal_submenu_shows_free_and_vip_with_price(
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert patched_storage is dialog
    price = orders.price_rub(ReportType.VIP_NATAL)
    [reply] = await _handle(session, user, _incoming("", payload={"cmd": "natal_menu"}))
    assert reply.inline is True
    assert str(price) in reply.text
    assert [[(b.label, b.payload, b.color) for b in row] for row in reply.buttons] == [
        [(texts.BTN_NATAL_FREE, {"cmd": "natal"}, "secondary")],
        [(texts.BTN_NATAL_VIP.format(price=price), {"cmd": "vip"}, "primary")],
    ]

    monkeypatch.setattr(menu.orders, "is_for_sale", lambda _rt: False)
    [free_only] = await _handle(session, user, _incoming("", payload={"cmd": "natal_menu"}))
    assert free_only.text == texts.NATAL_MENU_FREE_ONLY
    assert [[(b.label, b.payload) for b in row] for row in free_only.buttons] == [
        [(texts.BTN_NATAL_FREE, {"cmd": "natal"})],
    ]


async def test_pair_submenu_shows_free_and_vip_with_price(
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert patched_storage is dialog
    price = orders.price_rub(ReportType.VIP_PAIR)
    [reply] = await _handle(session, user, _incoming("", payload={"cmd": "pair_menu"}))
    assert reply.inline is True
    assert str(price) in reply.text
    assert [[(b.label, b.payload, b.color) for b in row] for row in reply.buttons] == [
        [(texts.BTN_PAIR_FREE, {"cmd": "pair"}, "secondary")],
        [(texts.BTN_PAIR_VIP.format(price=price), {"cmd": "pair_astrologer"}, "primary")],
    ]

    monkeypatch.setattr(menu.orders, "is_for_sale", lambda _rt: False)
    [free_only] = await _handle(session, user, _incoming("", payload={"cmd": "pair_menu"}))
    assert free_only.text == texts.PAIR_MENU_FREE_ONLY
    assert [[(b.label, b.payload) for b in row] for row in free_only.buttons] == [
        [(texts.BTN_PAIR_FREE, {"cmd": "pair"})],
    ]


@pytest.mark.parametrize("cmd", ["horoscopes", "natal_menu", "pair_menu"])
async def test_submenu_resets_stuck_state_keeping_last(
    cmd: str,
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
) -> None:
    assert patched_storage is dialog
    last = {"date": "1990-05-11", "time_known": False, "place": {"label": "Москва, RU"}}
    dialog.state = states.NATAL_DATE
    dialog.data = {"last": last, "draft": 1}

    await _handle(session, user, _incoming("", payload={"cmd": cmd}))

    assert dialog.state == states.IDLE
    assert dialog.data == {"last": last}


async def test_manual_sign_beats_chart(
    session: FakeSession, user: FakeUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def chart_leo(*args: Any, **kwargs: Any) -> Any:
        return SimpleNamespace(calc={"natal": {"planets": [{"name": "Sun", "sign_ru": "Лев"}]}})

    monkeypatch.setattr(menu.charts_service, "get_chart", chart_leo)
    user.primary_chart_id = 85
    assert await menu._resolve_sign(session, user) == "Лев"
    user.sun_sign = "Рак"
    assert await menu._resolve_sign(session, user) == "Рак"


@pytest.mark.parametrize(
    ("text", "expected_state", "forbidden_text"),
    [
        ("Подписаться", states.IDLE, texts.SIGN_BAD_DATE),
        ("🔔 Подписаться", states.IDLE, texts.SIGN_BAD_DATE),
        ("Отписаться", states.IDLE, texts.SIGN_BAD_DATE),
        ("Гороскоп дня", states.IDLE, texts.SIGN_BAD_DATE),
        ("На месяц", states.IDLE, texts.SIGN_BAD_DATE),
        ("Гороскопы", states.IDLE, texts.SIGN_BAD_DATE),
        ("Натальная карта", states.IDLE, texts.SIGN_BAD_DATE),
        ("Совместимость", states.IDLE, texts.SIGN_BAD_DATE),
        ("Мой знак", states.ASK_SIGN, texts.SIGN_BAD_DATE),
    ],
)
async def test_ask_sign_handles_menu_button_texts(
    text: str,
    expected_state: str,
    forbidden_text: str,
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert patched_storage is dialog
    user.sun_sign = "Лев"
    dialog.state = states.ASK_SIGN
    dialog.data = {"mode": "date"}

    async def fake_letters(_session: Any, _day: Any) -> dict[str, str]:
        return {"Лев": "Текст дня"}

    async def fake_month(_session: Any, _day: Any) -> dict[str, str]:
        return {"Лев": "Текст месяца"}

    monkeypatch.setattr(menu.broadcast, "letters_for", fake_letters)
    monkeypatch.setattr(menu.broadcast, "month_letters_for", fake_month)

    replies = await _handle(session, user, _incoming(text))
    assert dialog.state == expected_state
    assert all(reply.text != forbidden_text for reply in replies)


async def test_ask_sign_cancel_and_bad_date_has_menu_button(
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
) -> None:
    assert patched_storage is dialog
    dialog.state = states.ASK_SIGN
    replies = await _handle(session, user, _incoming("просто какой-то текст"))
    assert dialog.state == states.ASK_SIGN
    assert replies[0].text == texts.SIGN_BAD_DATE
    assert replies[0].inline is True
    payloads = [btn.payload for row in replies[0].buttons for btn in row]
    assert {"cmd": "menu"} in payloads

    menu_replies = await _handle(session, user, _incoming("Отмена"))
    assert dialog.state == states.IDLE
    assert menu_replies[0].text == texts.MENU_TEXT
