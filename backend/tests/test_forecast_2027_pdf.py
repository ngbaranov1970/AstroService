"""Тесты генератора 10-страничного PDF-прогноза на 2027 год (app/services/forecast_2027_pdf)."""

from __future__ import annotations

import asyncio
import copy
import json
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from app.services.forecast_2027_pdf import (
    TOTAL_PAGES,
    PdfRenderError,
    build_all_svgs,
    check_layout_warnings,
    render_pdf,
    resolve_cover_path,
)
from app.services.forecast_2027_pdf.cover import SIGN_COVER_SLUGS

GOLDEN_PATH = Path(__file__).parent / "golden" / "forecast_2027" / "kasimov_1970.json"
SVG_NS = "{http://www.w3.org/2000/svg}"


def _sample_curve() -> list[dict]:
    return json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))["monthly_curve_2027"]


def _sample_profile(*, has_birth_time: bool = True, gift_from: str | None = None) -> dict:
    return {
        "name": "Николай",
        "birth_date_human": "4 августа 1970",
        "birth_time": "01:00" if has_birth_time else "",
        "has_birth_time": has_birth_time,
        "city": "Касимов",
        "sun_sign_label": "Лев",
        "gift_from": gift_from,
        "cover_hook_lines": [
            "Весной — навести порядок в тылу и не ломать стены лбом,",
            "чтобы в августе перезапустить масштаб,",
            "а в декабре забрать своё.",
        ],
        "summary_plain": (
            "У твоего 2027 года два разных лица: до лета он проверяет выдержку, "
            "а со второй половины июля щедро платит за терпение. Зимой и весной главные "
            "вопросы всплывут дома и в старых обязательствах. Зато в начале августа "
            "включится мощная перезагрузка, а ноябрь и декабрь дадут сильную отдачу."
        ),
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
        "themes_cards": [
            {
                "tone": "gold",
                "requires_birth_time": False,
                "eyebrow": "РОСТ И УДАЧА  ·  СМЕНА ВЕТРА В КОНЦЕ ИЮЛЯ",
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
                "eyebrow": "ПРОВЕРКА НА ПРОЧНОСТЬ  ·  СИСТЕМА ВМЕСТО НАПОРА",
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
                "eyebrow": "ПЕРЕДЫШКИ И ОТПУСК  ·  КОГДА ВЫДОХНУТЬ",
                "title": "Тихие гавани 2027 года",
                "body": (
                    "Лучшие окна для перезагрузки — вторая половина июня, начало сентября "
                    "и тихая середина октября."
                ),
                "dates_title": "ЛУЧШИЕ ОКНА ДЛЯ ОТДЫХА И ПАУЗЫ",
                "dates": [
                    {"range": "14 июн – 4 июля", "desc": "Тихая гавань перед взлётом"},
                    {"range": "1 – 14 сентября", "desc": "Бархатный сезон на подъёме"},
                    {"range": "10 – 22 октября", "desc": "Короткая осенняя передышка"},
                ],
            },
        ],
        "calendar_green": [
            {
                "range": "17 янв – 12 фев",
                "title": "Собранный рабочий старт",
                "desc": "Время навести порядок в делах, цифрах и планах на год.",
            },
            {
                "range": "19 апр – 30 мая",
                "title": "Весенний разгон и свежие идеи",
                "desc": "Укрепление рабочих позиций и закрытие февральских хвостов.",
            },
            {
                "range": "22 июл – 5 авг",
                "title": "Личный перезапуск и подъём",
                "desc": "Уходит внутренняя тяжесть, возвращается кураж.",
            },
            {
                "range": "12 – 30 августа",
                "title": "Главное окно переговоров и сделок",
                "desc": "Лучший момент лета для договоров, бумаг и союзов.",
            },
            {
                "range": "30 окт – 22 ноя",
                "title": "Твёрдая финансовая отдача",
                "desc": "Спокойная прибыль от выстроенной системы и деловых шагов.",
            },
            {
                "range": "23 ноя – 28 дек",
                "title": "Золотой финиш: деньги и статус",
                "desc": "Отдача от любимых дел, крупные покупки и итоги года.",
            },
        ],
        "calendar_amber": [
            {
                "range": "6 фев – 3 марта",
                "title": "Февральский шторм дома и в бумагах",
                "desc": "Не рубить сплеча и перепроверять каждый документ дважды.",
            },
            {
                "range": "17 мар – 18 апр",
                "title": "Клин между домом и работой",
                "desc": "Не идти на таран и не давить авторитетом — выиграет пауза.",
            },
            {
                "range": "10 июн – 4 июля",
                "title": "Летнее притормаживание",
                "desc": "Не рваться в новые запуски: доделать мелочи и выдохнуть.",
            },
            {
                "range": "7 – 28 октября",
                "title": "Осенняя ревизия и короткие искры",
                "desc": "Вычистить сметы и не ввязываться в пустые споры.",
            },
        ],
        "calendar_pivots": [
            {
                "range": "20–21 февраля",
                "title": "Развилка «дом и карьера»",
                "desc": "Точка, которая подсветит, какие привычки пора перестроить.",
            },
            {
                "range": "1–13 апреля",
                "title": "Снятие затяжного тормоза",
                "desc": "Конец весенней пробуксовки: застрявшие вопросы сдвигаются.",
            },
            {
                "range": "2–3 августа",
                "alt_no_time_range": "2 августа",
                "title": "Главная точка перезагрузки года",
                "desc": "Обновление личной силы и поворот к сильным союзам.",
                "alt_no_time_desc": "Мощное обновление личной силы накануне дня рождения.",
            },
            {
                "range": "24 декабря",
                "title": "Закрепление новой высоты",
                "desc": "Твёрдая фиксация статуса и результатов всего 2027 года.",
            },
        ],
        "three_rules": [
            {
                "title": "Весной выдержка сильнее напора",
                "body": "До середины апреля попытки продавить близких силой бьют рикошетом.",
            },
            {
                "title": "Со второй половины года не играй один",
                "body": "С августа опирайся на сильных партнёров и честные договорённости.",
            },
            {
                "title": "Спокойный дом кормит кошелёк",
                "body": "Береги тыл и забирай передышки в июне и сентябре — декабрь окупит год.",
            },
        ],
        "finale_wish": "«Пусть в 2027 году твоя сила работает точно в цель.»",
    }


@pytest.mark.parametrize("has_birth_time", [True, False])
@pytest.mark.parametrize("gift_from", [None, "В подарок от Анны"])
def test_build_all_svgs_four_combinations(has_birth_time: bool, gift_from: str | None) -> None:
    """Проверяет все 4 комбинации has_birth_time × gift_from и валидность XML 10 страниц."""
    profile = _sample_profile(has_birth_time=has_birth_time, gift_from=gift_from)
    svgs, warnings = build_all_svgs(profile, _sample_curve())

    assert len(svgs) == TOTAL_PAGES
    assert warnings == []
    for idx, svg in enumerate(svgs, start=1):
        root = ET.fromstring(svg)
        assert root.tag == f"{SVG_NS}svg", f"Страница {idx} должна быть SVG"

    cover_svg = svgs[0]
    page3_svg = svgs[2]
    page9_svg = svgs[8]

    if has_birth_time:
        assert "4 августа 1970  ·  01:00  ·  Касимов  ·  Лев" in cover_svg
        assert "ЛИЧНЫЙ ГОД ОТ ДР" in page3_svg
        assert "Три большие линии" in page3_svg
        assert "2–3 августа" in page9_svg
        assert "поворот к сильным союзам" in page9_svg
    else:
        assert "01:00" not in cover_svg
        assert "4 августа 1970  ·  Касимов  ·  Лев" in cover_svg
        assert "ЛИЧНЫЙ ГОД ОТ ДР" not in page3_svg
        assert "Три большие линии" not in page3_svg
        assert "2 августа" in page9_svg
        assert "Мощное обновление личной силы накануне дня рождения." in page9_svg

    if gift_from:
        assert gift_from in cover_svg
    else:
        assert "В подарок от" not in cover_svg


def test_cover_resolution_long_name_and_xml_escaping() -> None:
    """Проверяет выбор обложки, уменьшение кегля длинного имени и XML-экранирование."""
    for sign, slug in SIGN_COVER_SLUGS.items():
        assert resolve_cover_path(sign).name == f"{slug}.jpg"
    assert resolve_cover_path("Овен").name == "aries.jpg"
    assert resolve_cover_path("Змееносец").name == "default.jpg"
    assert resolve_cover_path(None).name == "default.jpg"

    profile = _sample_profile()
    profile["name"] = "Александрина-Констанция & <Тест>"
    profile["city"] = 'Ростов-на-Дону "Главный"'
    profile["cover_hook_lines"] = ['Жить смело & <без лишних "оков">']

    svgs, warnings = build_all_svgs(profile, _sample_curve())
    assert warnings == []
    for svg in svgs:
        ET.fromstring(svg)

    assert "Александрина-Констанция &amp; &lt;Тест&gt;" in svgs[0]
    assert 'font-size="76"' not in svgs[0]
    assert 'font-size="38"' in svgs[0]


def test_page2_dynamic_callouts_boundaries_and_extreme_curve() -> None:
    """Проверяет удержание крайних бейджей в карточке, масштаб экстремумов и fallback."""
    profile = _sample_profile()
    profile["chart_callouts"] = [
        {"month": 1, "text": "Январский старт года", "tone": "gold", "accent": True},
        {"month": 12, "text": "Декабрьский важный итог", "tone": "terra", "accent": False},
    ]
    extreme_curve = [{"month": m, "balance": 0.0} for m in range(1, 13)]
    extreme_curve[0]["balance"] = 12.0
    extreme_curve[11]["balance"] = -11.0

    svgs, warnings = build_all_svgs(profile, extreme_curve)
    assert warnings == []
    page2 = svgs[1]
    root = ET.fromstring(page2)

    assert "Январский старт года" in page2
    assert "Декабрьский важный итог" in page2
    assert "ПОБЕРЕЧЬ НЕРВЫ" in page2
    assert "СБОР УРОЖАЯ" in page2

    # Проверяем координаты прямоугольников бейджей (rx="18" или rx="19") внутри карточки x=84..996.
    callout_rects = [
        el for el in root.iter(f"{SVG_NS}rect") if el.attrib.get("rx") in ("18.0", "19.0")
    ]
    assert len(callout_rects) == 2
    for rect in callout_rects:
        x = float(rect.attrib["x"])
        y = float(rect.attrib["y"])
        w = float(rect.attrib["width"])
        h = float(rect.attrib["height"])
        assert x >= 84.0
        assert x + w <= 996.0
        assert y >= 312.0
        assert y + h <= 690.0

    # Все точки кривой при пиках +12/-11 должны оставаться внутри области графика (y=352..628).
    curve_dots = [
        el for el in root.iter(f"{SVG_NS}circle") if el.attrib.get("stroke-width") == "3.5"
    ]
    assert len(curve_dots) == 12
    for dot in curve_dots:
        cy = float(dot.attrib["cy"])
        assert 352.0 <= cy <= 628.0

    # Fallback без chart_callouts не падает и рисует автоматические подписи экстремумов.
    no_callouts_profile = _sample_profile()
    no_callouts_profile.pop("chart_callouts")
    svgs_auto, warnings_auto = build_all_svgs(no_callouts_profile, _sample_curve())
    assert warnings_auto == []
    assert "Пик подъёма" in svgs_auto[1]


def test_overflow_soft_fallback_and_layout_warnings() -> None:
    """Переполненные тексты не роняют генератор, обрезаются с «…» и дают предупреждения."""
    profile = copy.deepcopy(_sample_profile())
    long_sentence = "Очень длинный повторяющийся текст для проверки переполнения карточки. " * 22

    profile["name"] = "ОченьДлинноеИмяКотороеТочноНеПоместитсяНаОбложкуБезОбрезки"
    profile["summary_plain"] = long_sentence
    profile["themes_cards"][0]["body"] = long_sentence
    profile["seasons_p5"][0]["body"] = long_sentence
    profile["calendar_green"][0]["desc"] = long_sentence
    profile["calendar_amber"][0]["desc"] = long_sentence
    profile["three_rules"][0]["body"] = long_sentence
    profile["finale_wish"] = (
        "«Очень длинное пожелание на финал, которое не должно поместиться в две строки ни при каком кегле.»"
    )

    svgs, warnings = build_all_svgs(profile, _sample_curve())
    assert len(svgs) == TOTAL_PAGES
    for svg in svgs:
        ET.fromstring(svg)

    assert "…" in svgs[0]
    assert "…" in svgs[1]
    assert "…" in svgs[2]
    assert "…" in svgs[4]
    assert "…" in svgs[7]
    assert "…" in svgs[8]
    assert "…" in svgs[9]

    assert len(warnings) >= 7
    joined = "\n".join(warnings)
    for marker in ("Стр. 1", "Стр. 2", "Стр. 3", "Стр. 5", "Стр. 8", "Стр. 9", "Стр. 10"):
        assert marker in joined

    admin_warnings = check_layout_warnings(profile)
    assert len(admin_warnings) >= 7


@pytest.mark.skipif(
    not (shutil.which("rsvg-convert") and shutil.which("gs")),
    reason="В окружении отсутствуют rsvg-convert или gs",
)
async def test_render_pdf_integration_a4_10_pages(tmp_path: Path) -> None:
    """Интеграционный рендер: 10-страничный PDF формата A4 (210×297 мм)."""
    pdf_bytes = await render_pdf(_sample_profile(), _sample_curve())
    assert pdf_bytes.startswith(b"%PDF-")
    assert len(pdf_bytes) > 20_000

    out_pdf = tmp_path / "forecast_2027.pdf"
    out_pdf.write_bytes(pdf_bytes)

    pdfinfo_bin = shutil.which("pdfinfo")
    if pdfinfo_bin:
        proc = await asyncio.to_thread(
            subprocess.run,
            [pdfinfo_bin, str(out_pdf)],
            capture_output=True,
            text=True,
            check=True,
        )
        info = proc.stdout
        pages_match = re.search(r"Pages:\s+(\d+)", info)
        size_match = re.search(r"Page size:\s+([\d.]+)\s+x\s+([\d.]+)\s+pts", info)
        assert pages_match is not None and int(pages_match.group(1)) == 10
        assert size_match is not None
        assert float(size_match.group(1)) == pytest.approx(595.28, abs=1.0)
        assert float(size_match.group(2)) == pytest.approx(841.89, abs=1.0)


async def test_render_pdf_raises_pdf_render_error_on_subprocess_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Сбой внешней утилиты или её отсутствие поднимает PdfRenderError."""
    from app.services.forecast_2027_pdf import renderer as pdf_renderer

    def fake_fail(*args, **kwargs):
        return subprocess.CompletedProcess(args=args[0], returncode=1, stdout="", stderr="boom")

    monkeypatch.setattr(pdf_renderer.subprocess, "run", fake_fail)
    with pytest.raises(PdfRenderError):
        await render_pdf(_sample_profile(), _sample_curve())

    def fake_missing(*args, **kwargs):
        raise FileNotFoundError("rsvg-convert")

    monkeypatch.setattr(pdf_renderer.subprocess, "run", fake_missing)
    with pytest.raises(PdfRenderError):
        await render_pdf(_sample_profile(), _sample_curve())
