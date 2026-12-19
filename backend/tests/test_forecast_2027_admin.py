"""Админка прогноза на 2027 год: редактор секций, черновик, PDF и доставка в VK."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from types import SimpleNamespace
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from app.db import get_session
from app.llm import client as llm
from app.main import app
from app.models import ClientGender, Event, Order, OrderStatus, ReportType, User
from app.services import charts as charts_service
from app.services import (
    events,
    forecast_2027_draft,
    forecast_2027_editor,
    forecast_2027_pdf,
    vip,
    vip_draft,
)
from app.web.deps import require_admin
from app.web.routes import admin as admin_routes

GOLDEN_CALC_PATH = "backend/tests/golden/forecast_2027/kasimov_1970.json"
URL = "/admin/vip/27"


def _sample_calc() -> dict:
    from pathlib import Path

    return json.loads(Path(GOLDEN_CALC_PATH).read_text(encoding="utf-8"))


def _sample_content_dict() -> dict:
    return {
        "cover_hook_lines": [
            "Весной — навести порядок в тылу и не ломать стены лбом,",
            "чтобы в августе перезапустить масштаб,",
            "а в декабре забрать своё.",
        ],
        "chart_callouts": [
            {"month": 2, "text": "Шторм в делах и дома", "tone": "terra", "accent": False},
            {"month": 6, "text": "Передышка", "tone": "terra", "accent": False},
            {"month": 8, "text": "★ Перезапуск и взлёт", "tone": "gold", "accent": True},
            {"month": 12, "text": "Сбор урожая", "tone": "gold", "accent": False},
        ],
        "overview_pills": [
            {
                "label": "ПОБЕРЕЧЬ НЕРВЫ",
                "dates": "Февраль – 15 апреля",
                "sub": "Не давить силой в спорах",
                "tone": "terra",
            },
            {
                "label": "ГЛАВНЫЙ ПОВОРОТ",
                "dates": "22 июля – 21 августа",
                "sub": "Перезапуск и ясность",
                "tone": "gold",
            },
            {
                "label": "СБОР УРОЖАЯ",
                "dates": "Ноябрь – декабрь",
                "sub": "Отдача в деньгах и делах",
                "tone": "gold",
            },
        ],
        "summary_plain": (
            "У твоего 2027 года два разных лица: до лета он проверяет выдержку, "
            "а со второй половины июля щедро платит за терпение. Зимой и весной главные "
            "вопросы всплывут дома и в старых обязательствах. Зато в начале августа "
            "включится мощная перезагрузка, а ноябрь и декабрь дадут сильную отдачу."
        ),
        "themes_cards": [
            {
                "tone": "gold",
                "requires_birth_time": False,
                "eyebrow": "РОСТ И УДАЧА  ·  СМЕНА ВЕТРА",
                "title": "До лета — укреплять дом, с августа — брать масштаб",
                "body": (
                    "До конца июля удача работает тихо: через порядок в доме и близком кругу. "
                    "С конца июля ветер резко меняется: в августе легко идут переговоры, "
                    "а в ноябре–декабре проекты дают живую отдачу."
                ),
            },
            {
                "tone": "terra",
                "requires_birth_time": False,
                "eyebrow": "ПРОВЕРКА НА ПРОЧНОСТЬ  ·  СИСТЕМА",
                "title": "Не ломать стены лбом там, где нужна пауза",
                "body": (
                    "Год ждёт от тебя трезвого расчёта: обещай меньше, чем можешь сделать. "
                    "В марте и апреле выиграет выдержка, а всё выстроенное по уму в мае "
                    "закрепится к концу декабря."
                ),
            },
            {
                "tone": "gold",
                "requires_birth_time": True,
                "eyebrow": "ЛИЧНЫЙ ГОД ОТ ДР  ·  С 3 АВГУСТА",
                "title": "Выход к сильным союзам и договорённостям",
                "body": (
                    "Накануне 3 августа сходится точка обновления: твой новый личный год "
                    "разворачивает тебя к сильным союзам, клиентам и честным договорённостям."
                ),
            },
        ],
        "spheres_cards": [
            {
                "tone": "gold",
                "eyebrow": "ДЕНЬГИ И РАБОТА",
                "title": "Кошелёк растёт там, где спокоен тыл",
                "body": (
                    "Доход привязан к спокойствию дома: когда в тылу порядок, деньги идут ровно. "
                    "Сильное время для дела — май, август и особенно ноябрь–декабрь."
                ),
                "tip_label": "Ориентир:",
                "tip": "Крупные сделки планируй после 20 июля и в ноябре–декабре.",
            },
            {
                "tone": "terra",
                "eyebrow": "ОТНОШЕНИЯ И БЛИЗКИЕ",
                "title": "Убрать острое слово в сейф до середины апреля",
                "body": (
                    "С января по середину апреля дома лучше не идти на принцип. "
                    "С августа в общении появится совсем другое тепло и опора."
                ),
                "tip_label": "Ориентир:",
                "tip": "Весной береги дом от резких разборок.",
            },
            {
                "tone": "gold",
                "eyebrow": "ЭНЕРГИЯ И РЕСУРС",
                "title": "Куда не стоит сливать силы в 2027 году",
                "body": (
                    "Не пытайся продавить на упрямстве то, что встало на паузу. "
                    "Разреши себе ровный шаг весной — в августе придёт второе дыхание."
                ),
                "tip_label": "Ориентир:",
                "tip": "Главный вор сил — спешка весной.",
            },
        ],
        "seasons_p5": [
            {
                "tone": "terra",
                "eyebrow": "ЗИМА  ·  ЯНВАРЬ – ФЕВРАЛЬ 2027",
                "title": "Крепкий старт в делах — и февральский шторм",
                "body": (
                    "Январь начнётся собранно, а в феврале потребуется пересмотр договорённостей. "
                    "Держись за чёткий режим и пережди пик суеты в конце месяца."
                ),
                "dates_title": "ГЛАВНЫЕ ДАТЫ ЗИМЫ",
                "dates": [
                    {"range": "17 янв – 12 фев", "desc": "Отличная собранность и порядок в делах"},
                    {"range": "6 – 26 февраля", "desc": "Пик турбулентности: беречь нервы дома"},
                    {"range": "9 фев – 3 марта", "desc": "Всё перепроверять в бумагах дважды"},
                ],
            },
            {
                "tone": "gold",
                "eyebrow": "ВЕСНА  ·  МАРТ – МАЙ 2027",
                "title": "Переждать апрель и набрать скорость в мае",
                "body": (
                    "До середины апреля дела объективно буксуют, зато сразу после 15 апреля "
                    "ручник снимется, и май вернёт нормальную скорость."
                ),
                "dates_title": "ГЛАВНЫЕ ДАТЫ ВЕСНЫ",
                "dates": [
                    {"range": "17 мар – 18 апр", "desc": "Вязкий участок: не давить силой"},
                    {"range": "19 апр – 15 мая", "desc": "Укрепление рабочих позиций"},
                    {"range": "18 – 30 мая", "desc": "Свежие идеи и закрытие хвостов"},
                ],
            },
        ],
        "seasons_p6": [
            {
                "tone": "gold",
                "eyebrow": "ЛЕТО  ·  ИЮНЬ – АВГУСТ 2027",
                "title": "Июньская передышка и главный взлёт в августе",
                "body": (
                    "Июнь просит сбавить шаг, а со второй половины июля начинается твоё время: "
                    "в начале августа включается мощный перезапуск масштаба."
                ),
                "dates_title": "ГЛАВНЫЕ ДАТЫ ЛЕТА",
                "dates": [
                    {"range": "10 июн – 4 июля", "desc": "Неспешный режим и пауза для стартов"},
                    {"range": "22 июл – 5 авг", "desc": "Главный поворот года и прилив сил"},
                    {"range": "12 – 30 августа", "desc": "Сильное окно для переговоров и союзов"},
                ],
            },
            {
                "tone": "gold",
                "eyebrow": "ОСЕНЬ  ·  СЕНТЯБРЬ – НОЯБРЬ 2027",
                "title": "Бодрый сентябрь, ревизия в октябре и ноябрь",
                "body": (
                    "Первая половина сентября продолжит августовскую волну, октябрь подойдёт "
                    "для шлифовки смет, а ноябрь даст прямую отдачу."
                ),
                "dates_title": "ГЛАВНЫЕ ДАТЫ ОСЕНИ",
                "dates": [
                    {"range": "1 – 15 сентября", "desc": "Хороший рабочий разгон"},
                    {"range": "7 – 28 октября", "desc": "Спокойная ревизия цифр и бумаг"},
                    {"range": "30 окт – 24 ноя", "desc": "Выход на урожай и рост дохода"},
                ],
            },
        ],
        "seasons_p7": [
            {
                "tone": "gold",
                "eyebrow": "ФИНАЛ ГОДА  ·  ДЕКАБРЬ 2027",
                "title": "Золотой декабрь: собрать урожай и статус",
                "body": (
                    "Декабрь станет самым тёплым аккордом года: в первой половине месяца "
                    "отличная отдача от проектов, в третьей — фиксация статуса."
                ),
                "dates_title": "ГЛАВНЫЕ ДАТЫ ДЕКАБРЯ",
                "dates": [
                    {"range": "22 ноя – 12 дек", "desc": "Пик удачи в проектах и покупках"},
                    {"range": "15 – 25 декабря", "desc": "Фиксация твёрдых договорённостей"},
                    {"range": "26 – 31 декабря", "desc": "Праздник в кругу своих"},
                ],
            },
            {
                "tone": "gold",
                "eyebrow": "ПЕРЕДЫШКИ И ОТПУСК",
                "title": "Тихие гавани 2027 года",
                "body": (
                    "Лучшие окна для перезагрузки — вторая половина июня, начало сентября "
                    "и тихая середина октября."
                ),
                "dates_title": "ЛУЧШИЕ ОКНА ДЛЯ ОТДЫХА",
                "dates": [
                    {"range": "14 июн – 4 июля", "desc": "Тихая гавань перед взлётом"},
                    {"range": "1 – 14 сентября", "desc": "Бархатный сезон на подъёме"},
                    {"range": "10 – 22 октября", "desc": "Короткая осенняя передышка"},
                ],
            },
        ],
        "calendar_green": [
            {"range": "17 янв – 12 фев", "title": "Собранный рабочий старт", "desc": "Время навести порядок в делах, цифрах и планах на год."},
            {"range": "19 апр – 30 мая", "title": "Весенний разгон и свежие идеи", "desc": "Укрепление рабочих позиций и закрытие февральских хвостов."},
            {"range": "22 июл – 5 авг", "title": "Личный перезапуск и подъём", "desc": "Уходит внутренняя тяжесть, возвращается кураж."},
            {"range": "12 – 30 августа", "title": "Главное окно переговоров и сделок", "desc": "Лучший момент лета для договоров, бумаг и союзов."},
            {"range": "30 окт – 22 ноя", "title": "Твёрдая финансовая отдача", "desc": "Спокойная прибыль от выстроенной системы и деловых шагов."},
            {"range": "23 ноя – 28 дек", "title": "Золотой финиш: деньги и статус", "desc": "Отдача от любимых дел, крупные покупки и итоги года."},
        ],
        "calendar_amber": [
            {"range": "6 фев – 3 марта", "title": "Февральский шторм дома и в бумагах", "desc": "Не рубить сплеча и перепроверять каждый документ дважды."},
            {"range": "17 мар – 18 апр", "title": "Клин между домом и работой", "desc": "Не идти на таран и не давить авторитетом — выиграет пауза."},
            {"range": "10 июн – 4 июля", "title": "Летнее притормаживание", "desc": "Не рваться в новые запуски: доделать мелочи и выдохнуть."},
            {"range": "7 – 28 октября", "title": "Осенняя ревизия и короткие искры", "desc": "Вычистить сметы и не ввязываться в пустые споры."},
        ],
        "calendar_pivots": [
            {"range": "20–21 февраля", "title": "Развилка «дом и карьера»", "desc": "Точка, которая подсветит, какие привычки пора перестроить."},
            {"range": "1–13 апреля", "title": "Снятие затяжного тормоза", "desc": "Конец весенней пробуксовки: застрявшие вопросы сдвигаются."},
            {
                "range": "2–3 августа",
                "alt_no_time_range": "2 августа",
                "title": "Главная точка перезагрузки года",
                "desc": "Обновление личной силы и поворот к сильным союзам.",
                "alt_no_time_desc": "Мощное обновление личной силы накануне дня рождения.",
            },
            {"range": "24 декабря", "title": "Закрепление новой высоты", "desc": "Твёрдая фиксация статуса и результатов всего 2027 года."},
        ],
        "three_rules": [
            {"title": "Весной выдержка сильнее напора", "body": "До середины апреля попытки продавить близких силой бьют рикошетом."},
            {"title": "Со второй половины года не играй один", "body": "С августа опирайся на сильных партнёров и честные договорённости."},
            {"title": "Спокойный дом кормит кошелёк", "body": "Береги тыл и забирай передышки в июне и сентябре — декабрь окупит год."},
        ],
        "finale_wish": "«Пусть 2027 год принесёт тебе ясные решения, надёжную опору и тёплый декабрь.»",
    }


def _sample_json() -> str:
    return json.dumps(_sample_content_dict(), ensure_ascii=False, indent=2)


def _forecast_data(*, is_gift: bool = False, gift_from: str | None = None) -> dict:
    return {
        "is_gift": is_gift,
        "ref": "menu_2027",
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
        "calc": _sample_calc(),
    }


def _item(*, is_gift: bool = False, gift_from: str | None = None, **order_kw) -> vip.VipOrder:
    base = {
        "id": 27,
        "user_id": 1,
        "chart_id": None if is_gift else 7,
        "pair_id": None,
        "token": "f2027tok",
        "report_type": ReportType.FORECAST_2027,
        "amount": 49_000,
        "status": OrderStatus.PAID,
        "paid_at": datetime(2026, 11, 29, 10, 0, tzinfo=UTC),
        "created_at": datetime(2026, 11, 29, 9, 0, tzinfo=UTC),
        "client_gender": ClientGender.FEMALE,
        "forecast_data": _forecast_data(is_gift=is_gift, gift_from=gift_from),
    }
    user = User(id=1, external_id="555", platform_username="Анна Звёздная")
    return vip.VipOrder(order=Order(**{**base, **order_kw}), user=user, chart=None)


class FakeSession:
    def __init__(self) -> None:
        self.commits = 0
        self.rollbacks = 0
        self.added: list[object] = []

    def add(self, obj: object) -> None:
        self.added.append(obj)

    async def commit(self) -> None:
        self.commits += 1

    async def rollback(self) -> None:
        self.rollbacks += 1


@pytest.fixture
def session() -> FakeSession:
    return FakeSession()


@pytest.fixture
def holder(monkeypatch: pytest.MonkeyPatch, session: FakeSession) -> dict:
    state = {"item": _item()}

    async def fake_get_order(s, order_id):
        return state["item"] if order_id == 27 else None

    async def fake_list_orders(s):
        return [state["item"]]

    async def fake_session():
        yield session

    monkeypatch.setattr(vip, "get_order", fake_get_order)
    monkeypatch.setattr(vip, "list_orders", fake_list_orders)
    app.dependency_overrides[get_session] = fake_session
    app.dependency_overrides[require_admin] = lambda: "admin"
    yield state
    app.dependency_overrides.clear()


@pytest.fixture
def client() -> TestClient:
    with TestClient(app, follow_redirects=False) as test_client:
        yield test_client


# --- forecast_2027_editor ----------------------------------------------------


def test_editor_sections_roundtrip_preserves_hidden_fields() -> None:
    raw = _sample_json()
    sections, err = forecast_2027_editor.build_editor_sections(raw)
    assert err is None
    assert len(sections) == 10

    form: dict[str, str] = {}
    for sec in sections:
        for grp in sec.groups:
            for fld in grp.fields:
                if fld.kind == "checkbox":
                    if fld.name == "f__chart_callouts.2.accent":
                        form[fld.name] = "on"
                else:
                    form[fld.name] = fld.value

    form["f__cover_hook_lines.0"] = "Обновлённая первая строка вердикта года,"
    form["f__summary_plain"] = (
        "Новый текст вступления для второй страницы буклета с опорой на реальные окна. "
        "Он уверенно проходит минимальный порог длины и остаётся читаемым."
    )
    # Снимаем акцент со второго бейджа (он не передаётся в form, а первый и не был отмечен).
    updated = forecast_2027_editor.apply_form_data(raw, form)
    assert updated.cover_hook_lines[0] == "Обновлённая первая строка вердикта года,"
    assert updated.themes_cards[2].requires_birth_time is True
    assert updated.calendar_pivots[2].alt_no_time_range == "2 августа"
    assert updated.chart_callouts[0].accent is False
    assert updated.chart_callouts[2].accent is True


def test_editor_validation_errors_on_bad_month_and_short_summary() -> None:
    raw = _sample_json()
    with pytest.raises(ValueError, match="Месяц"):
        forecast_2027_editor.apply_form_data(raw, {"f__chart_callouts.0.month": "январь"})
    with pytest.raises(ValueError, match="Ошибка проверки полей"):
        forecast_2027_editor.apply_form_data(raw, {"f__summary_plain": "Слишком коротко"})


def test_candidate_diff_counts_changed_and_unchanged_sections() -> None:
    cur = _sample_json()
    cand_data = _sample_content_dict()
    cand_data["finale_wish"] = "«Пусть 2027 год откроет верную дверь и подарит спокойствие.»"
    cand = json.dumps(cand_data, ensure_ascii=False, indent=2)

    diff = forecast_2027_editor.build_candidate_diff(cur, cand)
    assert diff.parsed is True
    assert len(diff.changed_sections) == 1
    assert diff.changed_sections[0].title.startswith("Стр. 10")
    assert diff.unchanged_sections == 9
    assert diff.changed_sections[0].groups[0].fields[0].new == cand_data["finale_wish"]

    bad_diff = forecast_2027_editor.build_candidate_diff(cur, "{not json")
    assert bad_diff.parsed is False


# --- forecast_2027_draft -----------------------------------------------------


async def test_make_draft_uses_settings_overrides_and_rebuilds_pdf(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    item = _item()
    seen: dict = {}

    monkeypatch.setattr(vip, "get_order", lambda s, oid: _async_val(item))
    monkeypatch.setattr(
        forecast_2027_draft,
        "get_settings",
        lambda: SimpleNamespace(
            forecast_2027_llm_model="anthropic/claude-opus-5.5",
            forecast_2027_llm_base_url="https://custom.llm/v1",
            forecast_2027_llm_api_key="secret-key",
        ),
    )

    async def fake_chat(system, user, **kw):
        seen.update(kw)
        return llm.LLMResult(text=_sample_json(), model="m", usage=llm.Usage(10, 20, 0))

    async def fake_render(profile, curve):
        return b"%PDF-1.4 fake"

    monkeypatch.setattr(forecast_2027_draft.llm, "chat", fake_chat)
    monkeypatch.setattr(forecast_2027_draft.forecast_2027_pdf, "render_pdf", fake_render)

    await forecast_2027_draft.make_draft(None, 27)  # type: ignore[arg-type]
    assert seen["base_url"] == "https://custom.llm/v1"
    assert seen["api_key"] == "secret-key"
    assert item.order.draft_text is not None
    assert item.order.draft_candidate is None
    assert item.order.forecast_pdf == b"%PDF-1.4 fake"

    # Повторный черновик идёт в candidate и не перетирает существующий текст/PDF.
    await forecast_2027_draft.make_draft(None, 27)  # type: ignore[arg-type]
    assert item.order.draft_candidate is not None
    assert item.order.forecast_pdf == b"%PDF-1.4 fake"


async def test_make_draft_unknown_model_and_pdf_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    item = _item()
    monkeypatch.setattr(vip, "get_order", lambda s, oid: _async_val(item))

    with pytest.raises(vip_draft.VipDraftError, match="нет в списке"):
        await forecast_2027_draft.make_draft(None, 27, model="unknown/model")  # type: ignore[arg-type]

    async def fake_chat(system, user, **kw):
        return llm.LLMResult(text=_sample_json(), model="m", usage=llm.Usage(10, 20, 0))

    async def broken_pdf(profile, curve):
        raise forecast_2027_pdf.PdfRenderError("rsvg failed")

    monkeypatch.setattr(forecast_2027_draft.llm, "chat", fake_chat)
    monkeypatch.setattr(forecast_2027_draft.forecast_2027_pdf, "render_pdf", broken_pdf)

    await forecast_2027_draft.make_draft(None, 27)  # type: ignore[arg-type]
    assert item.order.draft_text is not None
    assert item.order.forecast_pdf is None


async def test_request_edit_accept_reject_and_save(monkeypatch: pytest.MonkeyPatch) -> None:
    item = _item(draft_text=_sample_json())
    monkeypatch.setattr(vip, "get_order", lambda s, oid: _async_val(item))

    async def same_chat(system, user, **kw):
        return llm.LLMResult(text=_sample_json(), model="m", usage=llm.Usage(5, 5, 0))

    monkeypatch.setattr(forecast_2027_draft.llm, "chat", same_chat)
    with pytest.raises(vip_draft.VipDraftError, match="ничего не изменила"):
        await forecast_2027_draft.request_edit(None, 27, "подправь тон")  # type: ignore[arg-type]

    edited = _sample_content_dict()
    edited["finale_wish"] = "«Пусть каждый месяц 2027 года приносит ясность и спокойную радость!»"
    edited_json = json.dumps(edited, ensure_ascii=False, indent=2)

    async def edited_chat(system, user, **kw):
        return llm.LLMResult(text=edited_json, model="m", usage=llm.Usage(5, 5, 0))

    async def fake_render(profile, curve):
        return b"%PDF-rebuilt"

    monkeypatch.setattr(forecast_2027_draft.llm, "chat", edited_chat)
    monkeypatch.setattr(forecast_2027_draft.forecast_2027_pdf, "render_pdf", fake_render)

    await forecast_2027_draft.request_edit(None, 27, "смягчи финал")  # type: ignore[arg-type]
    assert item.order.draft_candidate is not None

    await forecast_2027_draft.reject_candidate(None, 27)  # type: ignore[arg-type]
    assert item.order.draft_candidate is None

    await forecast_2027_draft.request_edit(None, 27, "смягчи финал")  # type: ignore[arg-type]
    await forecast_2027_draft.accept_candidate(None, 27)  # type: ignore[arg-type]
    assert item.order.draft_candidate is None
    assert "ясность и спокойную радость" in (item.order.draft_text or "")
    assert item.order.forecast_pdf == b"%PDF-rebuilt"

    with pytest.raises(vip_draft.VipDraftError, match="Ошибка JSON"):
        await forecast_2027_draft.save_draft(None, 27, "{broken")  # type: ignore[arg-type]
    assert "ясность и спокойную радость" in (item.order.draft_text or "")


async def test_deliver_gift_success_and_vk_failures(
    monkeypatch: pytest.MonkeyPatch, session: FakeSession
) -> None:
    item = _item(
        is_gift=True,
        gift_from="От Ани с теплом",
        draft_text=_sample_json(),
        forecast_pdf=b"%PDF-gift",
    )
    monkeypatch.setattr(vip, "get_order", lambda s, oid: _async_val(item))
    monkeypatch.setattr(
        forecast_2027_draft,
        "get_settings",
        lambda: SimpleNamespace(vk_messaging_enabled=True),
    )

    uploaded: list[tuple[int, bytes, str]] = []
    sent: list[tuple[int, str, str | None]] = []

    async def fake_upload(peer_id, content, *, filename, mime_type="application/pdf"):
        uploaded.append((peer_id, content, filename))
        return "doc555_99_key"

    async def fake_send(peer_id, text, *, random_id, keyboard=None, attachment=None):
        sent.append((peer_id, text, attachment))
        return forecast_2027_draft.vk_api.SendResult(user_id=peer_id, message_id=777)

    monkeypatch.setattr(forecast_2027_draft.vk_api, "upload_message_doc", fake_upload)
    monkeypatch.setattr(forecast_2027_draft.vk_api, "send_message", fake_send)

    await forecast_2027_draft.deliver(session, 27)  # type: ignore[arg-type]
    assert uploaded == [(555, b"%PDF-gift", "Личный_прогноз_2027_Мария.pdf")]
    assert len(sent) == 1
    assert sent[0][2] == "doc555_99_key"
    assert "Остались 2–3 вопроса по прогнозу? Просто напиши сюда в личку." in sent[0][1]
    assert item.order.delivered_at is not None

    logged_events = [obj for obj in session.added if isinstance(obj, Event)]
    assert len(logged_events) == 1
    assert logged_events[0].name == events.F2027_DELIVERED
    assert logged_events[0].props == {"order_id": 27, "is_gift": True, "ref": "menu_2027"}

    # Сбой загрузки в VK — delivered_at не ставится.
    item_err = _item(draft_text=_sample_json(), forecast_pdf=b"%PDF-err")
    monkeypatch.setattr(vip, "get_order", lambda s, oid: _async_val(item_err))

    async def fail_upload(*a, **kw):
        raise forecast_2027_draft.vk_api.VkError("upload failed")

    monkeypatch.setattr(forecast_2027_draft.vk_api, "upload_message_doc", fail_upload)
    with pytest.raises(vip_draft.VipDraftError, match="загрузить PDF"):
        await forecast_2027_draft.deliver(session, 27)  # type: ignore[arg-type]
    assert item_err.order.delivered_at is None

    # Ошибка 901 при send_message — delivered_at не ставится.
    monkeypatch.setattr(forecast_2027_draft.vk_api, "upload_message_doc", fake_upload)

    async def fail_send(peer_id, text, *, random_id, keyboard=None, attachment=None):
        return forecast_2027_draft.vk_api.SendResult(user_id=peer_id, error_code=901)

    monkeypatch.setattr(forecast_2027_draft.vk_api, "send_message", fail_send)
    with pytest.raises(vip_draft.VipDraftError, match="VK 901"):
        await forecast_2027_draft.deliver(session, 27)  # type: ignore[arg-type]
    assert item_err.order.delivered_at is None


# --- Маршруты админки --------------------------------------------------------


def test_vip_list_shows_2027_and_gift_badges(client: TestClient, holder: dict) -> None:
    holder["item"] = _item(is_gift=True, gift_from="От Ани")
    resp = client.get("/admin/vip")
    assert resp.status_code == 200
    assert '<span class="badge">2027</span>' in resp.text
    assert '<span class="badge">подарок</span>' in resp.text
    assert "Мария · 15.03.1985" in resp.text
    assert "карта удалена" not in resp.text


def test_vip_create_forecast_2027_gift_and_missing_name(
    client: TestClient, holder: dict, session: FakeSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    place = charts_service.Place(label="Касимов, RU", lat=54.9411, lon=41.3964, tz="Europe/Moscow")
    monkeypatch.setattr(admin_routes.charts_service, "search_places", lambda q: [place])
    monkeypatch.setattr(admin_routes.charts_service, "place_from_coords", lambda *a: place)

    captured: dict = {}

    async def fake_create_admin_order(s, *, vk_user_id, recipient, is_gift, gift_from=None):
        captured.update(
            {
                "vk_user_id": vk_user_id,
                "recipient": recipient,
                "is_gift": is_gift,
                "gift_from": gift_from,
            }
        )
        return Order(id=99, user_id=1, report_type=ReportType.FORECAST_2027, amount=49_000)

    monkeypatch.setattr(admin_routes.forecast_2027_service, "create_admin_order", fake_create_admin_order)

    # Без имени для обложки 2027 — ошибка формы.
    resp_err = client.post(
        "/admin/vip",
        data={
            "order_type": "forecast_2027",
            "vk": "555",
            "person_name": "",
            "gender": "female",
            "birth_date": "1985-03-15",
            "birth_time": "",
            "city": "Касимов",
        },
    )
    assert resp_err.status_code == 200
    assert "Укажите имя для обложки прогноза на 2027 год" in resp_err.text

    # Второй заход формы с выбранным городом создаёт подарочный заказ.
    resp_ok = client.post(
        "/admin/vip",
        data={
            "order_type": "forecast_2027",
            "is_gift": "on",
            "gift_from": "От Ани с теплом",
            "vk": "555",
            "person_name": "Мария",
            "gender": "female",
            "birth_date": "1985-03-15",
            "birth_time": "",
            "city": "Касимов",
            "place_query": "Касимов",
            "place": "0",
        },
    )
    assert resp_ok.status_code == 303
    assert resp_ok.headers["location"] == "/admin/vip/99"
    assert captured["is_gift"] is True
    assert captured["gift_from"] == "От Ани с теплом"
    assert captured["recipient"].name == "Мария"
    assert session.commits == 1


def test_order_card_all_states_and_save_sections(
    client: TestClient, holder: dict, session: FakeSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(vip, "payment_url", lambda o: f"https://astrozvezdochet.ru/pay/order/{o.token}")

    # 1. Нет черновика.
    holder["item"] = _item(is_gift=True, gift_from="От Ани с теплом", status=OrderStatus.PENDING, paid_at=None)
    resp1 = client.get(URL)
    assert resp1.status_code == 200
    assert "Сделать черновик" in resp1.text
    assert "От Ани с теплом" in resp1.text
    assert "PDF (10 страниц)" in resp1.text

    # 2. Редактор по страницам + свёрнутый сырой JSON + кнопка PDF.
    holder["item"] = _item(draft_text=_sample_json(), forecast_pdf=b"%PDF-ok")
    resp2 = client.get(URL)
    assert resp2.status_code == 200
    assert "Редактор по страницам" in resp2.text
    assert "Сырой JSON (для копипасты и ручной правки)" in resp2.text
    assert f'href="{URL}/pdf"' in resp2.text
    assert "Открыть PDF (10 стр.)" in resp2.text
    assert "Проверка жаргона и вёрстки" in resp2.text

    # 3. Сохранение секции пересобирает PDF.
    async def fake_render(profile, curve):
        return b"%PDF-updated"

    monkeypatch.setattr(forecast_2027_draft.forecast_2027_pdf, "render_pdf", fake_render)
    sections, _ = forecast_2027_editor.build_editor_sections(_sample_json())
    post_data: dict[str, str] = {"mode": "sections"}
    for sec in sections:
        for grp in sec.groups:
            for fld in grp.fields:
                if fld.kind == "checkbox":
                    if fld.value:
                        post_data[fld.name] = "on"
                else:
                    post_data[fld.name] = fld.value
    post_data["f__finale_wish"] = "«Пусть 2027 год принесёт спокойную силу и радость каждый день!»"
    resp_save = client.post(f"{URL}/save", data=post_data)
    assert resp_save.status_code == 303
    assert "спокойную силу и радость" in (holder["item"].order.draft_text or "")
    assert holder["item"].order.forecast_pdf == b"%PDF-updated"

    # 4. Ошибка в сыром JSON оставляет блок сырого JSON открытым с введённым текстом.
    resp_bad_raw = client.post(f"{URL}/save", data={"mode": "raw_json", "text": "{плохой"})
    assert resp_bad_raw.status_code == 200
    assert "Ошибка JSON" in resp_bad_raw.text
    assert "{плохой</textarea>" in resp_bad_raw.text

    # 5. Кандидат с читаемым diff.
    cand_dict = _sample_content_dict()
    cand_dict["finale_wish"] = "«Обновлённое тёплое пожелание на 2027 год!»"
    holder["item"] = _item(
        draft_text=_sample_json(),
        draft_candidate=json.dumps(cand_dict, ensure_ascii=False, indent=2),
    )
    resp3 = client.get(URL)
    assert resp3.status_code == 200
    assert "Изменено разделов: 1" in resp3.text
    assert "без изменений: 9" in resp3.text
    assert "Принять вариант" in resp3.text

    # 6. Отправленный заказ.
    holder["item"] = _item(
        draft_text=_sample_json(),
        forecast_pdf=b"%PDF-sent",
        delivered_at=datetime(2026, 11, 29, 14, 0, tzinfo=UTC),
    )
    resp4 = client.get(URL)
    assert resp4.status_code == 200
    assert "Отправлено в личку" in resp4.text
    assert "Открыть PDF (10 стр.)" in resp4.text


def test_build_pdf_and_deliver_routes(
    client: TestClient, holder: dict, session: FakeSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    holder["item"] = _item(draft_text=_sample_json())

    async def fake_render(profile, curve):
        return b"%PDF-built"

    monkeypatch.setattr(forecast_2027_draft.forecast_2027_pdf, "render_pdf", fake_render)
    resp_build = client.post(f"{URL}/build_pdf")
    assert resp_build.status_code == 303
    assert resp_build.headers["location"] == URL
    assert holder["item"].order.forecast_pdf == b"%PDF-built"

    monkeypatch.setattr(
        forecast_2027_draft,
        "get_settings",
        lambda: SimpleNamespace(vk_messaging_enabled=True),
    )

    async def fake_upload(peer_id, content, *, filename, mime_type="application/pdf"):
        return "doc555_1_key"

    async def fake_send(peer_id, text, *, random_id, keyboard=None, attachment=None):
        return forecast_2027_draft.vk_api.SendResult(user_id=peer_id, message_id=123)

    monkeypatch.setattr(forecast_2027_draft.vk_api, "upload_message_doc", fake_upload)
    monkeypatch.setattr(forecast_2027_draft.vk_api, "send_message", fake_send)

    resp_deliver = client.post(f"{URL}/deliver")
    assert resp_deliver.status_code == 303
    assert holder["item"].order.delivered_at is not None
    assert session.commits == 2


def test_pdf_preview_route_real_render_and_404(
    client: TestClient, holder: dict, session: FakeSession
) -> None:
    # Нет черновика → 404.
    holder["item"] = _item(draft_text=None)
    assert client.get(f"{URL}/pdf").status_code == 404

    # Не-2027 заказ → 404.
    holder["item"] = vip.VipOrder(
        order=Order(
            id=27,
            user_id=1,
            report_type=ReportType.VIP_NATAL,
            amount=45_000,
            status=OrderStatus.PAID,
        ),
        user=User(id=1, external_id="555"),
        chart=None,
    )
    assert client.get(f"{URL}/pdf").status_code == 404

    # Настоящая сборка 10-страничного PDF через rsvg-convert + gs.
    holder["item"] = _item(is_gift=True, gift_from="От Ани", draft_text=_sample_json())
    resp = client.get(f"{URL}/pdf")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/pdf"
    expected_utf8 = quote("Личный_прогноз_2027_Мария.pdf")
    assert f'filename="forecast_2027_27.pdf"; filename*=UTF-8\'\'{expected_utf8}' in resp.headers[
        "content-disposition"
    ]
    assert resp.content.startswith(b"%PDF")
    assert session.commits == 1


def test_admin_funnel_renders_forecast_2027_block(
    client: TestClient, holder: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    from unittest.mock import AsyncMock

    from app.services import admin as admin_service

    monkeypatch.setattr(admin_service, "build_funnels", AsyncMock(return_value=[]))
    monkeypatch.setattr(admin_service, "count_events", AsyncMock(return_value={}))
    monkeypatch.setattr(
        admin_service,
        "bot_stats",
        AsyncMock(return_value=admin_service.BotStats(titles=[], weeks=[], refs=[])),
    )
    monkeypatch.setattr(
        admin_service,
        "pair_stats",
        AsyncMock(return_value=admin_service.PairStats(titles=[], rows=[], total=[])),
    )
    monkeypatch.setattr(
        admin_service,
        "forecast_2027_stats",
        AsyncMock(
            return_value=admin_service.Forecast2027Stats(
                titles=["Показан", "Заказ", "Оплата", "Отправлен"],
                rows=[("menu_2027", [5, 2, 1, 1])],
                total=[5, 2, 1, 1],
                gifts=[0, 1, 1, 1],
            )
        ),
    )

    resp = client.get("/admin/funnel?since=2026-12-01&until=2026-12-19")
    assert resp.status_code == 200
    assert "Прогноз на 2027 в боте" in resp.text
    assert "menu_2027" in resp.text
    assert "Всего людей" in resp.text
    assert "В том числе в подарок" in resp.text


async def _async_val(val):
    return val
