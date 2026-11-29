"""Оплата прогноза на 2027 год: прайс, /pay/order/<token>, вебхук, VK-уведомления и /pricing + /offer."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app.config import Settings, get_settings
from app.db import get_session
from app.main import app
from app.models import Chart, Order, OrderStatus, ReportType, User
from app.payments import yookassa
from app.services import events, forecast_2027, orders, vip
from app.web.routes import pay


class FakeSession:
    """Минимальная сессия-заглушка для маршрутов оплаты."""

    def __init__(self) -> None:
        self.commits = 0
        self.rollbacks = 0
        self.chart_by_id: dict[int, Chart] = {}

    async def commit(self) -> None:
        self.commits += 1

    async def rollback(self) -> None:
        self.rollbacks += 1

    async def get(self, model: type, ident: int):
        if model is Chart:
            return self.chart_by_id.get(ident)
        return None


def _forecast_data(*, is_gift: bool, gift_from: str | None = None, ref: str = "menu_2027") -> dict:
    return {
        "is_gift": is_gift,
        "ref": ref,
        "gift_from": gift_from,
        "recipient": {
            "name": "Мария",
            "gender": "female",
            "date": "1985-03-15",
            "time": "10:30" if not is_gift else None,
            "time_known": not is_gift,
            "place": {
                "label": "Касимов, RU",
                "lat": 54.9411,
                "lon": 41.3964,
                "tz": "Europe/Moscow",
            },
        },
        "calc": {"year": 2027},
    }


def _order(*, is_gift: bool = False, chart_id: int | None = 7, **kw) -> Order:
    base = {
        "id": 27,
        "user_id": 1,
        "chart_id": chart_id,
        "pair_id": None,
        "token": "f2027tok",
        "report_type": ReportType.FORECAST_2027,
        "amount": 49_000,
        "status": OrderStatus.PENDING,
        "created_at": datetime(2026, 11, 29, 12, 0, tzinfo=UTC),
        "forecast_data": _forecast_data(
            is_gift=is_gift,
            gift_from="От Ани с теплом" if is_gift else None,
        ),
    }
    return Order(**{**base, **kw})


def _chart() -> Chart:
    return Chart(
        id=7,
        user_id=1,
        person_name="Анна",
        birth_local=datetime(1990, 5, 11, 14, 20),  # noqa: DTZ001
        time_known=True,
        place_name="Москва, RU",
        tz="Europe/Moscow",
        token="charttok",
        calc={"natal": {}},
    )


def _user() -> User:
    return User(id=1, external_id="555", platform_username="Анна Звёздная")


@pytest.fixture
def session() -> FakeSession:
    return FakeSession()


@pytest.fixture
def client(session: FakeSession) -> TestClient:
    async def fake_session():
        yield session

    app.dependency_overrides[get_session] = fake_session
    try:
        with TestClient(app, follow_redirects=False) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()


# --- Прайс и настройки ------------------------------------------------------


def test_orders_price_and_title_for_forecast_2027(monkeypatch: pytest.MonkeyPatch) -> None:
    assert orders.is_for_sale(ReportType.FORECAST_2027) is True
    assert orders.title(ReportType.FORECAST_2027) == "Личный прогноз на 2027 год"

    # Эмулируем сбой чтения настроек без .env (ValidationError от pydantic-settings).
    def raise_validation():
        return Settings.model_validate({"forecast_2027_price_rub": "bad"})

    monkeypatch.setattr(orders, "get_settings", raise_validation)
    assert orders.price(ReportType.FORECAST_2027) == 49_000
    assert orders.price_rub(ReportType.FORECAST_2027) == 490
    assert forecast_2027.price_kop() == 49_000
    assert forecast_2027.price_rub() == 490


def test_orders_price_reads_env_dynamically(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "ds-test")
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@localhost/db")
    monkeypatch.setenv("FORECAST_2027_PRICE_RUB", "690")
    get_settings.cache_clear()
    try:
        assert orders.price(ReportType.FORECAST_2027) == 69_000
        assert orders.price_rub(ReportType.FORECAST_2027) == 690
        assert forecast_2027.price_kop() == 69_000
        assert forecast_2027.price_rub() == 690
    finally:
        get_settings.cache_clear()


# --- Закрытость открытого маршрута /pay/{chart_token} ------------------------


def test_open_chart_pay_page_rejects_forecast_2027(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    chart = _chart()
    owner = _user()
    monkeypatch.setattr(pay.charts, "get_chart_by_token", AsyncMock(return_value=chart))
    monkeypatch.setattr(pay.users, "get_by_id", AsyncMock(return_value=owner))

    resp = client.get(f"/pay/{chart.token}?type=forecast_2027")
    assert resp.status_code == 404

    target = pay._Target(chart=chart, pair=None, owner=owner, rtype=ReportType.FULL_NATAL)
    assert not pay._order_matches(_order(), target)


# --- Витрина /pay/order/{token} ----------------------------------------------


def test_order_pay_page_self_and_gift_privacy(
    client: TestClient, session: FakeSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    chart = _chart()
    owner = _user()
    session.chart_by_id[chart.id] = chart

    self_order = _order(is_gift=False, chart_id=chart.id, amount=49_000)
    gift_order = _order(token="gifttok", is_gift=True, chart_id=None, amount=69_000)

    async def fake_get_by_token(_s, token: str):
        if token == self_order.token:
            return self_order
        if token == gift_order.token:
            return gift_order
        return None

    monkeypatch.setattr(pay.orders, "get_by_token", fake_get_by_token)
    monkeypatch.setattr(pay.users, "get_by_id", AsyncMock(return_value=owner))
    monkeypatch.setattr(pay.forecast_2027, "find_paid", AsyncMock(return_value=None))

    # «Для себя»: показываем карту покупателя и актуальную сумму.
    resp_self = client.get(f"/pay/order/{self_order.token}")
    assert resp_self.status_code == 200
    assert "Личный прогноз на 2027 год" in resp_self.text
    assert "490 ₽" in resp_self.text
    assert "11.05.1990" in resp_self.text
    assert "Москва" in resp_self.text
    assert 'action="/pay/order/f2027tok"' in resp_self.text

    # «В подарок»: скрываем ПДн третьего лица (имя, дату, город и подпись дарителя).
    resp_gift = client.get(f"/pay/order/{gift_order.token}")
    assert resp_gift.status_code == 200
    assert "Личный прогноз на 2027 год" in resp_gift.text
    assert "Подарочный персональный прогноз на 2027 год" in resp_gift.text
    assert "690 ₽" in resp_gift.text
    assert "Мария" not in resp_gift.text
    assert "15.03.1985" not in resp_gift.text
    assert "Касимов" not in resp_gift.text
    assert "От Ани" not in resp_gift.text


def test_order_pay_page_shows_paid_when_duplicate_recipient_paid(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    gift_order = _order(is_gift=True, chart_id=None)
    paid_copy = _order(id=99, is_gift=True, chart_id=None, status=OrderStatus.PAID)
    monkeypatch.setattr(pay.orders, "get_by_token", AsyncMock(return_value=gift_order))
    monkeypatch.setattr(pay.users, "get_by_id", AsyncMock(return_value=_user()))
    monkeypatch.setattr(pay.forecast_2027, "find_paid", AsyncMock(return_value=paid_copy))

    resp = client.get(f"/pay/order/{gift_order.token}")
    assert resp.status_code == 200
    assert "Этот прогноз уже оплачен" in resp.text
    assert "Перейти к оплате" not in resp.text


def test_order_pay_page_requires_forecast_data(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    broken = _order(is_gift=True, chart_id=None, forecast_data=None)
    monkeypatch.setattr(pay.orders, "get_by_token", AsyncMock(return_value=broken))
    monkeypatch.setattr(pay.users, "get_by_id", AsyncMock(return_value=_user()))

    resp = client.get(f"/pay/order/{broken.token}")
    assert resp.status_code == 404


# --- Старт оплаты POST /pay/order/{token} ------------------------------------


def test_gift_pay_start_commits_and_redirects(
    client: TestClient, session: FakeSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    gift_order = _order(is_gift=True, chart_id=None)
    reopened = _order(id=31, token="newtok", is_gift=True, chart_id=None)
    monkeypatch.setattr(pay.orders, "get_by_token", AsyncMock(return_value=gift_order))
    monkeypatch.setattr(pay.users, "get_by_id", AsyncMock(return_value=_user()))
    monkeypatch.setattr(pay.forecast_2027, "reopen", AsyncMock(return_value=reopened))
    monkeypatch.setattr(pay, "_absolute", lambda path: f"https://astrozvezdochet.ru{path}")
    start_payment = AsyncMock(return_value="https://yoomoney.ru/checkout/pay/123")
    monkeypatch.setattr(pay.orders, "start_payment", start_payment)

    resp = client.post(f"/pay/order/{gift_order.token}")
    assert resp.status_code == 303
    assert resp.headers["location"] == "https://yoomoney.ru/checkout/pay/123"
    assert session.commits == 1
    assert start_payment.await_args.kwargs["return_url"] == "https://astrozvezdochet.ru/pay/order/newtok/done"


def test_gift_pay_start_reopens_after_canceled_payment(
    client: TestClient, session: FakeSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    dead_order = _order(is_gift=True, chart_id=None, confirmation_url="https://old-url")
    fresh_order = _order(id=42, token="freshtok", is_gift=True, chart_id=None)

    async def fake_sync(_s, o: Order) -> bool:
        o.status = OrderStatus.CANCELED
        return False

    reopen = AsyncMock(side_effect=[dead_order, fresh_order])
    start_payment = AsyncMock(return_value="https://yoomoney.ru/checkout/pay/456")

    monkeypatch.setattr(pay.orders, "get_by_token", AsyncMock(return_value=dead_order))
    monkeypatch.setattr(pay.users, "get_by_id", AsyncMock(return_value=_user()))
    monkeypatch.setattr(pay.orders, "sync_status", fake_sync)
    monkeypatch.setattr(pay.forecast_2027, "reopen", reopen)
    monkeypatch.setattr(pay, "_absolute", lambda path: f"https://astrozvezdochet.ru{path}")
    monkeypatch.setattr(pay.orders, "start_payment", start_payment)

    resp = client.post(f"/pay/order/{dead_order.token}")
    assert resp.status_code == 303
    assert reopen.await_count == 2
    assert start_payment.await_args.kwargs["return_url"] == "https://astrozvezdochet.ru/pay/order/freshtok/done"
    assert session.commits == 1


def test_gift_pay_start_handles_payment_error_without_chart(
    client: TestClient, session: FakeSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    gift_order = _order(is_gift=True, chart_id=None)
    monkeypatch.setattr(pay.orders, "get_by_token", AsyncMock(return_value=gift_order))
    monkeypatch.setattr(pay.users, "get_by_id", AsyncMock(return_value=_user()))
    monkeypatch.setattr(pay.forecast_2027, "reopen", AsyncMock(return_value=gift_order))
    monkeypatch.setattr(pay, "_absolute", lambda path: f"https://astrozvezdochet.ru{path}")
    monkeypatch.setattr(
        pay.orders,
        "start_payment",
        AsyncMock(side_effect=yookassa.PaymentError("api down")),
    )

    resp = client.post(f"/pay/order/{gift_order.token}")
    assert resp.status_code == 200
    assert (session.commits, session.rollbacks) == (0, 1)
    assert pay._HUMAN_ERROR in resp.text
    assert "Мария" not in resp.text


# --- Возврат /done и вебхук ЮKassa --------------------------------------------


def test_gift_pay_done_logs_event_and_notifies_on_just_paid(
    client: TestClient, session: FakeSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    gift_order = _order(is_gift=True, chart_id=None)
    logged: list[tuple[str, dict]] = []
    notified: list[int] = []

    async def fake_sync(_s, o: Order) -> bool:
        o.status = OrderStatus.PAID
        o.paid_at = datetime(2026, 11, 29, 13, 0, tzinfo=UTC)
        return True

    async def fake_log(_s, name: str, **props):
        logged.append((name, props))

    async def fake_notify(order_id: int) -> None:
        notified.append(order_id)

    monkeypatch.setattr(pay.orders, "get_by_token", AsyncMock(return_value=gift_order))
    monkeypatch.setattr(pay.users, "get_by_id", AsyncMock(return_value=_user()))
    monkeypatch.setattr(pay.orders, "sync_status", fake_sync)
    monkeypatch.setattr(pay.events, "log", fake_log)
    monkeypatch.setattr(pay.vip, "notify_paid", fake_notify)

    resp = client.get(f"/pay/order/{gift_order.token}/done")
    assert resp.status_code == 200
    assert "Спасибо, оплачено" in resp.text
    assert "PDF-документ" in resp.text
    assert session.commits == 1
    assert notified == [gift_order.id]
    assert logged == [
        (
            events.F2027_PAID,
            {"user_id": 1, "order_id": 27, "is_gift": True, "ref": "menu_2027"},
        )
    ]

    # Повторный заход (just_paid=False) повторно событие и письма не запускает.
    monkeypatch.setattr(pay.orders, "sync_status", AsyncMock(return_value=False))
    resp_repeat = client.get(f"/pay/order/{gift_order.token}/done")
    assert resp_repeat.status_code == 200
    assert len(logged) == 1
    assert len(notified) == 1


def test_yookassa_webhook_handles_forecast_2027_without_llm_generation(
    client: TestClient, session: FakeSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    gift_order = _order(
        is_gift=True,
        chart_id=None,
        status=OrderStatus.PAID,
        paid_at=datetime(2026, 11, 29, 13, 0, tzinfo=UTC),
    )
    logged: list[tuple[str, dict]] = []
    notified: list[int] = []

    async def fake_log(_s, name: str, **props):
        logged.append((name, props))

    async def fake_notify(order_id: int) -> None:
        notified.append(order_id)

    async def must_not_generate(*_a, **_kw):
        raise AssertionError("Для forecast_2027 автогенерация при оплате не запускается")

    monkeypatch.setattr(pay.yookassa, "notification_payment_id", lambda _body: "pay_2027")
    monkeypatch.setattr(
        pay.orders,
        "apply_notification",
        AsyncMock(side_effect=[(gift_order, True), (gift_order, False)]),
    )
    monkeypatch.setattr(pay.events, "log", fake_log)
    monkeypatch.setattr(pay.vip, "notify_paid", fake_notify)
    monkeypatch.setattr(pay, "_start_generation", must_not_generate)

    resp1 = client.post("/webhooks/yookassa", json={"object": {"id": "pay_2027"}})
    assert resp1.status_code == 200
    assert notified == [gift_order.id]
    assert logged == [
        (
            events.F2027_PAID,
            {"user_id": 1, "order_id": 27, "is_gift": True, "ref": "menu_2027"},
        )
    ]

    # Дублирующий вебхук не шлёт повторных уведомлений и событий.
    resp2 = client.post("/webhooks/yookassa", json={"object": {"id": "pay_2027"}})
    assert resp2.status_code == 200
    assert len(notified) == 1
    assert len(logged) == 1


# --- Сервис vip.py -----------------------------------------------------------


class _NoSession:
    async def __aenter__(self):
        return None

    async def __aexit__(self, *exc):
        return False


def test_vip_owner_text_tags_forecast_2027_and_gift(monkeypatch: pytest.MonkeyPatch) -> None:
    assert ReportType.FORECAST_2027 in vip.VIP_TYPES
    settings = SimpleNamespace(
        vk_messaging_enabled=True,
        vk_group_id=777,
        vip_owner_vk_id=42,
        public_base_url="https://astrozvezdochet.ru",
    )
    monkeypatch.setattr(vip, "get_settings", lambda: settings)

    paid_at = datetime(2026, 11, 29, 13, 0, tzinfo=UTC)
    self_item = vip.VipOrder(
        order=_order(is_gift=False, status=OrderStatus.PAID, paid_at=paid_at),
        user=_user(),
        chart=_chart(),
    )
    gift_item = vip.VipOrder(
        order=_order(is_gift=True, chart_id=None, status=OrderStatus.PAID, paid_at=paid_at),
        user=_user(),
        chart=None,
    )

    self_text = vip.owner_paid_text(self_item, client_note="ок")
    gift_text = vip.owner_paid_text(gift_item, client_note="ок")
    assert "№27 (2027): Анна Звёздная, 490 ₽." in self_text
    assert "№27 (2027, подарок): Анна Звёздная, 490 ₽." in gift_text
    assert "Мария" not in gift_text


async def test_vip_notify_paid_sends_2027_text(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = SimpleNamespace(
        vk_messaging_enabled=True,
        vk_group_id=777,
        vip_owner_vk_id=42,
        public_base_url="https://astrozvezdochet.ru",
    )
    paid_at = datetime(2026, 11, 29, 13, 0, tzinfo=UTC)
    gift_item = vip.VipOrder(
        order=_order(is_gift=True, chart_id=None, status=OrderStatus.PAID, paid_at=paid_at),
        user=_user(),
        chart=None,
    )
    sent: list[tuple[list[int], str]] = []

    async def fake_send(user_ids: list[int], text: str, *, random_id: int, keyboard=None):
        sent.append((user_ids, text))
        return [vip.vk_api.SendResult(user_id=user_ids[0], message_id=1, error_code=None)]

    monkeypatch.setattr(vip, "get_settings", lambda: settings)
    monkeypatch.setattr(vip, "get_sessionmaker", lambda: _NoSession)
    monkeypatch.setattr(vip, "get_order", AsyncMock(return_value=gift_item))
    monkeypatch.setattr(vip.vk_api, "send_messages", fake_send)

    await vip.notify_paid(gift_item.order.id)
    assert [ids for ids, _ in sent] == [[555], [42]]
    assert sent[0][1] == vip.CLIENT_PAID_2027_TEXT
    assert "(2027, подарок)" in sent[1][1]


# --- Юридические страницы /pricing и /offer ----------------------------------


def test_pricing_and_offer_reflect_forecast_2027_and_dynamic_price(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DEEPSEEK_API_KEY", "ds-test")
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@localhost/db")

    for price_str in ("490", "690"):
        monkeypatch.setenv("FORECAST_2027_PRICE_RUB", price_str)
        get_settings.cache_clear()
        try:
            pricing_resp = client.get("/pricing")
            offer_resp = client.get("/offer")
        finally:
            get_settings.cache_clear()

        assert pricing_resp.status_code == 200
        assert "Личный прогноз на 2027 год" in pricing_resp.text
        assert f"{price_str} ₽" in pricing_resp.text

        assert offer_resp.status_code == 200
        assert "личного прогноза на 2027 год" in offer_resp.text
        assert f"{price_str} ₽" in offer_resp.text
