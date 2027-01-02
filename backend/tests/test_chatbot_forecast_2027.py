"""Воронка «Личный прогноз на 2027 год»: витрина, «Для себя», «В подарок», точки входа."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.chatbot import router, states, texts
from app.chatbot.flows import forecast_2027
from app.chatbot.types import Button, Incoming, LinkButton, Reply
from app.models import ClientGender, Event, Order, OrderStatus, ReportType, User
from app.services import charts as charts_service
from app.services import events
from app.services import forecast_2027 as f2027_service
from app.vk import comments

KASIMOV = {
    "label": "Касимов, RU",
    "lat": 54.9411,
    "lon": 41.3964,
    "tz": "Europe/Moscow",
}


@dataclass
class FakeUser:
    id: int = 10
    external_id: str = "500100"
    subscribed: bool = False
    sun_sign: str | None = None
    primary_chart_id: int | None = None


@dataclass
class FakeDialog:
    user_id: int = 10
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

    monkeypatch.setattr("app.chatbot.storage.load", fake_load)
    monkeypatch.setattr("app.chatbot.storage.save", fake_save)
    monkeypatch.setattr("app.chatbot.storage.reset", fake_reset)
    return dialog


def _incoming(
    text: str = "",
    *,
    payload: dict[str, Any] | None = None,
    ref: str | None = None,
) -> Incoming:
    return Incoming(platform="vk", external_id="500100", text=text, payload=payload, ref=ref)


async def _handle(session: FakeSession, user: FakeUser, incoming: Incoming) -> list[Reply]:
    out = await router.handle(
        cast(AsyncSession, session), cast(User, user), incoming
    )
    return [item for item in out if isinstance(item, Reply)]


def _events_of(session: FakeSession, name: str) -> list[Event]:
    return [item for item in session.added if isinstance(item, Event) and item.name == name]


@pytest.mark.parametrize(
    "ref",
    ["2027", "menu_2027", "ads_2027", "evening_2027", "f2027_post"],
)
async def test_ref_2027_intercepts_before_start_reset(
    ref: str,
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    # Даже когда VK шлёт «Начать» (command=start), любой ref с 2027 открывает витрину 2027.
    monkeypatch.setattr(forecast_2027, "DEMO_DIR", tmp_path / "missing")
    replies = await _handle(
        session,
        user,
        _incoming("Начать", payload={"command": "start"}, ref=ref),
    )
    assert len(replies) == 1
    assert "490 ₽" in replies[0].text
    assert replies[0].images == []
    assert replies[0].document is None
    shown = _events_of(session, events.F2027_SHOWN)
    assert len(shown) == 1 and shown[0].props == {"ref": ref}


async def test_code_word_2027_and_demo_assets(
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    (tmp_path / "01_cover.png").write_bytes(b"png1")
    (tmp_path / "02_curve.png").write_bytes(b"png2")
    (tmp_path / "03_cal.png").write_bytes(b"png3")
    (tmp_path / forecast_2027.DEMO_PDF_NAME).write_bytes(b"%PDF-sample")
    monkeypatch.setattr(forecast_2027, "DEMO_DIR", tmp_path)

    replies = await _handle(session, user, _incoming("2027"))
    assert len(replies) == 1
    assert replies[0].images == [b"png1", b"png2", b"png3"]
    assert replies[0].document is not None
    assert replies[0].document.filename == forecast_2027.DEMO_PDF_NAME
    assert replies[0].document.content == b"%PDF-sample"
    assert replies[0].static_attachments_key == forecast_2027.DEMO_ATTACHMENTS_KEY
    assert replies[0].fallback_text_without_doc == texts.F2027_INTRO_NO_DEMO.format(price=490)
    assert "полный 10-страничный образец" in replies[0].text
    labels = [btn.label for row in replies[0].buttons for btn in row]
    assert texts.BTN_F2027_SELF in labels
    assert texts.BTN_F2027_GIFT in labels
    shown = _events_of(session, events.F2027_SHOWN)
    assert shown[0].props == {"ref": forecast_2027.REF_DM}


async def test_showcase_without_pdf_omits_sample_promise(
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    (tmp_path / "01_cover.png").write_bytes(b"png1")
    monkeypatch.setattr(forecast_2027, "DEMO_DIR", tmp_path)

    replies = await _handle(session, user, _incoming("2027"))
    assert len(replies) == 1
    assert replies[0].images == [b"png1"]
    assert replies[0].document is None
    assert replies[0].text == texts.F2027_INTRO_NO_DEMO.format(price=490)
    assert "полный 10-страничный образец" not in replies[0].text


@pytest.mark.parametrize(
    "text",
    ["Хочу 2027", "Пришлите образец 2027", "Прогноз на 2027 в подарок", "2027г!"],
)
async def test_phrases_with_2027_open_showcase_even_after_menu(
    text: str,
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    # Даже если меню недавно показывали (антиспам < 24 ч), фраза про 2027 не молчит.
    monkeypatch.setattr(forecast_2027, "DEMO_DIR", tmp_path / "missing")
    dialog.menu_shown_at = datetime.now(UTC)
    replies = await _handle(session, user, _incoming(text))
    assert len(replies) == 1
    assert "490 ₽" in replies[0].text
    shown = _events_of(session, events.F2027_SHOWN)
    assert len(shown) == 1 and shown[0].props == {"ref": forecast_2027.REF_DM}


async def test_gift_from_with_2027_does_not_reset_order(
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
) -> None:
    dialog.state = states.F2027_GIFT_FROM
    dialog.data = {
        "is_gift": True,
        "name": "Мария",
        "gender": "female",
        "date": "1985-03-15",
        "time": None,
        "time_known": False,
        "place": KASIMOV,
    }
    replies = await _handle(session, user, _incoming("С Новым 2027 годом! От Ани"))
    assert dialog.state == states.F2027_CONFIRM
    assert dialog.data["gift_from"] == "С Новым 2027 годом! От Ани"
    assert "С Новым 2027 годом! От Ани" in replies[0].text
    assert _events_of(session, events.F2027_SHOWN) == []


async def test_paused_dialog_silences_2027_phrase_in_dm(
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
) -> None:
    dialog.paused_until = datetime.now(UTC) + router.PAUSE
    assert await _handle(session, user, _incoming("хочу 2027")) == []


async def test_cmd_f2027_preserves_payload_ref(
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(forecast_2027, "DEMO_DIR", tmp_path / "missing")
    replies = await _handle(
        session,
        user,
        _incoming(payload={"cmd": "f2027", "ref": forecast_2027.REF_BROADCAST}),
    )
    assert len(replies) == 1
    shown = _events_of(session, events.F2027_SHOWN)
    assert shown[0].props == {"ref": forecast_2027.REF_BROADCAST}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2027", "2027"),
        ("  2027  ", "2027"),
        ("хочу 2027", "2027"),
        ("образец 2027", "2027"),
        ("прогноз на 2027 в подарок", "2027"),
        ("2027!", "2027"),
        ("120275", None),
        ("спасибо", None),
    ],
)
def test_comments_recognizes_2027_code_word(text: str, expected: str | None) -> None:
    assert comments.code_word(text) == expected


async def test_self_branch_reuses_chart_and_creates_order(
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user.primary_chart_id = 42
    fake_chart = SimpleNamespace(
        id=42,
        birth_local=datetime.combine(date(1970, 8, 4), time(1, 0)),
        time_known=True,
        place_name=KASIMOV["label"],
        lat=KASIMOV["lat"],
        lon=KASIMOV["lon"],
        tz=KASIMOV["tz"],
    )
    monkeypatch.setattr(charts_service, "get_chart", AsyncMock(return_value=fake_chart))

    fake_order = Order(
        id=77,
        user_id=user.id,
        chart_id=42,
        report_type=ReportType.FORECAST_2027,
        amount=49_000,
        status=OrderStatus.PENDING,
        token="tok77",
    )
    create_order = AsyncMock(return_value=fake_order)
    monkeypatch.setattr(f2027_service, "create_order", create_order)
    monkeypatch.setattr(
        "app.services.vip.payment_url",
        lambda order: f"https://astrozvezdochet.ru/pay/order/{order.token}",
    )

    replies = await _handle(session, user, _incoming(payload={"cmd": "f2027_self"}))
    assert dialog.state == states.F2027_NAME
    assert "4 августа 1970" in replies[0].text

    replies = await _handle(session, user, _incoming("Меня зовут Елена"))
    assert dialog.state == states.F2027_GENDER

    replies = await _handle(
        session, user, _incoming(payload={"cmd": "f2027_gender", "g": "female"})
    )
    assert dialog.state == states.F2027_CONFIRM
    assert "Елена" in replies[0].text

    replies = await _handle(session, user, _incoming(payload={"cmd": "f2027_confirm"}))
    assert dialog.state == states.IDLE
    assert create_order.await_count == 1
    kwargs = create_order.await_args.kwargs
    assert kwargs["is_gift"] is False
    assert kwargs["recipient"].name == "Елена"
    assert kwargs["recipient"].gender is ClientGender.FEMALE
    assert kwargs["recipient"].birth_date == date(1970, 8, 4)

    assert len(replies) == 1
    btn = replies[0].buttons[0][0]
    assert isinstance(btn, LinkButton)
    assert btn.url == "https://astrozvezdochet.ru/pay/order/tok77"
    created_ev = _events_of(session, events.F2027_ORDER_CREATED)
    assert created_ev[0].props == {
        "order_id": 77,
        "is_gift": False,
        "ref": forecast_2027.REF_MENU,
    }


async def test_gift_branch_preserves_buyer_last_and_passes_gift_from(
    session: FakeSession,
    user: FakeUser,
    dialog: FakeDialog,
    patched_storage: FakeDialog,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    buyer_last = {
        "date": "1990-05-11",
        "time": "10:00",
        "time_known": True,
        "place": KASIMOV,
    }
    dialog.data = {"last": buyer_last, "f2027_ref": "menu_2027"}

    place = charts_service.Place(
        label=KASIMOV["label"], lat=KASIMOV["lat"], lon=KASIMOV["lon"], tz=KASIMOV["tz"]
    )
    monkeypatch.setattr(
        "app.chatbot.parse.find_places",
        lambda _city: SimpleNamespace(places=[place], sure=True),
    )

    fake_order = Order(
        id=88,
        user_id=user.id,
        chart_id=None,
        report_type=ReportType.FORECAST_2027,
        amount=49_000,
        status=OrderStatus.PENDING,
        token="tok88",
    )
    create_order = AsyncMock(return_value=fake_order)
    monkeypatch.setattr(f2027_service, "create_order", create_order)
    monkeypatch.setattr(
        "app.services.vip.payment_url",
        lambda order: f"https://astrozvezdochet.ru/pay/order/{order.token}",
    )

    await _handle(session, user, _incoming(payload={"cmd": "f2027_gift"}))
    assert dialog.state == states.F2027_NAME

    await _handle(session, user, _incoming("Мария"))
    assert dialog.state == states.F2027_GENDER

    await _handle(session, user, _incoming(payload={"cmd": "f2027_gender", "g": "female"}))
    assert dialog.state == states.NATAL_DATE

    # Ввод без времени рождения через кнопку «Не знаю»
    replies = await _handle(session, user, _incoming("15.03.1985, Касимов"))
    assert dialog.state == states.NATAL_TIME
    assert any(
        isinstance(b, Button) and b.payload.get("cmd") == "natal_time_unknown"
        for row in replies[0].buttons
        for b in row
    )

    await _handle(session, user, _incoming(payload={"cmd": "natal_time_unknown"}))
    assert dialog.state == states.F2027_GIFT_FROM

    replies = await _handle(session, user, _incoming("От Ани с любовью"))
    assert dialog.state == states.F2027_CONFIRM
    assert "От Ани с любовью" in replies[0].text

    replies = await _handle(session, user, _incoming(payload={"cmd": "f2027_confirm"}))
    assert dialog.state == states.IDLE
    # Карта покупателя в last не затёрта данными именинника!
    assert dialog.data == {"last": buyer_last}

    kwargs = create_order.await_args.kwargs
    assert kwargs["is_gift"] is True
    assert kwargs["gift_from"] == "От Ани с любовью"
    assert kwargs["recipient"].birth_time is None
    assert kwargs["ref"] == "menu_2027"
    assert "Подарочный заказ" in replies[0].text


async def test_service_gift_order_does_not_create_chart(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    create_chart = AsyncMock()
    monkeypatch.setattr(charts_service, "create_chart", create_chart)
    monkeypatch.setattr(
        f2027_service,
        "build_forecast_data",
        AsyncMock(
            return_value={
                "is_gift": True,
                "ref": "f2027_menu",
                "gift_from": "От друга",
                "recipient": {
                    "name": "Ольга",
                    "gender": "female",
                    "date": "1985-03-15",
                    "time": None,
                    "time_known": False,
                    "place": KASIMOV,
                },
                "calc": {"year": 2027},
            }
        ),
    )
    monkeypatch.setattr(f2027_service, "find_paid", AsyncMock(return_value=None))
    upsert = AsyncMock(
        return_value=Order(
            id=99,
            user_id=10,
            chart_id=None,
            report_type=ReportType.FORECAST_2027,
            amount=49_000,
            status=OrderStatus.PENDING,
            token="tok99",
        )
    )
    monkeypatch.setattr(f2027_service, "_upsert_pending", upsert)

    recipient = f2027_service.Recipient(
        name="Ольга",
        gender=ClientGender.FEMALE,
        birth_date=date(1985, 3, 15),
        birth_time=None,
        place=charts_service.Place(**KASIMOV),
    )
    order = await f2027_service.create_order(
        cast(AsyncSession, FakeSession()),
        user=cast(User, FakeUser()),
        recipient=recipient,
        is_gift=True,
        ref="f2027_menu",
        gift_from="От друга",
    )
    create_chart.assert_not_awaited()
    assert upsert.await_args.kwargs["chart_id"] is None
    assert order.chart_id is None


def test_recipient_key_distinguishes_different_recipients() -> None:
    a = {"recipient": {"date": "1970-08-04", "time_known": True, "time": "01:00", "place": KASIMOV}}
    b = {"recipient": {"date": "1985-03-15", "time_known": False, "time": None, "place": KASIMOV}}
    assert f2027_service.recipient_key(a) != f2027_service.recipient_key(b)


def test_demo_assets_supports_jpg_and_png(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """_demo_paths() и _load_demo_assets() берут до 3 файлов .jpg/.jpeg/.png по алфавиту."""
    (tmp_path / "01_a.jpg").write_bytes(b"\xff\xd8jpg1")
    (tmp_path / "02_b.JPEG").write_bytes(b"\xff\xd8jpg2")
    (tmp_path / "03_c.png").write_bytes(b"\x89PNGpng3")
    (tmp_path / "04_extra.jpg").write_bytes(b"\xff\xd8extra")
    (tmp_path / "ignore.txt").write_bytes(b"nope")
    monkeypatch.setattr(forecast_2027, "DEMO_DIR", tmp_path)

    images, doc = forecast_2027._load_demo_assets()
    assert images == [b"\xff\xd8jpg1", b"\xff\xd8jpg2", b"\x89PNGpng3"]
    assert doc is None


def test_real_demo_assets_present() -> None:
    """Боевые демо-ассеты витрины 2027: 3 сжатых JPEG (<450 КБ) и валидный PDF."""
    images, doc = forecast_2027._load_demo_assets()
    assert len(images) == 3
    assert all(img.startswith(b"\xff\xd8") for img in images)
    assert sum(len(img) for img in images) < 450_000
    assert doc is not None
    assert doc.filename == forecast_2027.DEMO_PDF_NAME
    assert doc.content.startswith(b"%PDF-")
