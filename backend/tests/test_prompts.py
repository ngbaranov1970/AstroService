"""Проверки разбора ответов модели: parse() промптов и фильтр md.

База и сеть не нужны — функции чистые, расчёт пары берётся из эталона.

Тесты здесь ловят молчаливую поломку. Ни один из этих сбоев ничего не
роняет: страница просто показывает читателю сырой markdown, как это было до
26.08.2026, когда `##` уезжали в текст бесплатного разбора целиком.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date, timedelta
from pathlib import Path

import pytest

from app.llm.prompts import (
    forecast_2027,
    forecast_2027_edit,
    free_natal,
    full_natal,
    monthly_horoscope,
    pair_free,
    pair_full,
    promo,
    sign_lines,
    vip_natal,
    vip_pair,
)
from app.models import ClientGender, PairKind
from app.services.vip_pair import extras_of
from app.web.templating import md
from astro_core.synastry import compute_synastry

# Богатая пара из эталонов синастрии (43 контакта) — на ней видно все блоки
# user-сообщения сразу. Читаем файл, а не собираем словарь руками: расчёт
# меняется вместе с astro_core, и рукописная копия разъедется молча.
_GOLDEN_PAIR = (
    Path(__file__).parent / "golden" / "synastry" / "1990-05-11_kasimov+1992-01-10_moscow_rich.json"
)


def _pair_calc() -> dict:
    return json.loads(_GOLDEN_PAIR.read_text(encoding="utf-8"))


_GOLDEN_NATAL = Path(__file__).parent / "golden" / "1990-05-11_kasimov.json"


def _natal() -> dict:
    return json.loads(_GOLDEN_NATAL.read_text(encoding="utf-8"))


# Ответ в том виде, в каком его отдаёт DeepSeek по формату из SYSTEM.
ANSWER = """## Человек-сцена, где репетируют душу

Николай, твоя карта — это тёплый, почти домашний огонь.

## Солнце: Лев
Первый абзац про Солнце.

Второй абзац про Солнце.

## Что ещё видно в карте
Деталь.
"""


# --- free_natal.parse -----------------------------------------------------


def test_parse_rezhet_po_zagolovkam() -> None:
    sections = free_natal.parse(ANSWER)

    assert sections is not None
    assert [s["title"] for s in sections] == [
        "Человек-сцена, где репетируют душу",
        "Солнце: Лев",
        "Что ещё видно в карте",
    ]


def test_parse_sohranyaet_abzacy_vnutri_sekcii() -> None:
    # Пустая строка между абзацами — по ней страница режет текст на <p>.
    sections = free_natal.parse(ANSWER)

    assert sections is not None
    assert sections[1]["body"] == "Первый абзац про Солнце.\n\nВторой абзац про Солнце."


def test_parse_uznayot_reshyotki_lyuboy_dliny() -> None:
    # Модель просят про `##`, но она сбивается на `#` и `###`; читателю
    # видны любые.
    sections = free_natal.parse("# Раз\nа\n### Два ###\nб")

    assert sections is not None
    assert [s["title"] for s in sections] == ["Раз", "Два"]


def test_parse_bez_zagolovkov_otdayot_none() -> None:
    # None — «формат не соблюдён»: вызывающий покажет текст как есть и
    # напишет WARNING. Одна секция вместо None соврала бы, что всё в порядке.
    assert free_natal.parse("Сплошной текст без единого заголовка.") is None


# --- Натальные build_user: неизвестное время -------------------------------

_ANGLE = re.compile(r"Асцендент|Середина неба")
_HOUSE = re.compile(r"\d+ дом")


def _data_lines(message: str) -> list[str]:
    # Строки данных начинаются с «- »; служебная строка про время упоминает
    # «Асцендент» словом и в проверку не входит.
    return [line for line in message.splitlines() if line.startswith("- ")]


@pytest.mark.parametrize("module", [free_natal, full_natal])
def test_natal_bez_vremeni_net_uglov_i_domov(module) -> None:
    # Дома и углы в calc лежат всегда, посчитанные от подставленного 12:00:
    # уйди они в модель — разбор уверенно опишет выдуманный асцендент.
    lines = _data_lines(module.build_user(_natal(), "Коля", time_known=False))

    assert not [line for line in lines if _ANGLE.search(line)]
    assert not [line for line in lines if _HOUSE.search(line)]


@pytest.mark.parametrize("module", [free_natal, full_natal])
def test_natal_so_vremenem_ugly_i_doma_est(module) -> None:
    # Страховка от холостого прохода теста выше: в эталоне углы, дома и
    # аспекты к углам есть, и со временем они до модели доходят.
    natal = _natal()
    assert any(_ANGLE.search(a["p1_ru"] + a["p2_ru"]) for a in natal["aspects"])

    lines = _data_lines(module.build_user(natal, "Коля"))

    assert any(line.startswith("- Асцендент —") for line in lines)
    assert any(_HOUSE.search(line) for line in lines)


# --- pair_free: тизер совместимости ---------------------------------------

PAIR_ANSWER = """## Ты громкий, она собранная

Коля, вы оба про «сделать, а не поговорить».

## Что между вами работает
Твоя Луна ложится на Венеру Маши.

## Где вы задеваете друг друга
Твой Марс на её Луне.
"""


def test_pair_free_parse_rezhet_po_zagolovkam() -> None:
    # Своя копия parse, не общая с free_natal (модули промптов намеренно
    # самостоятельные) — потому и проверяется отдельно: копия может разъехаться.
    sections = pair_free.parse(PAIR_ANSWER)

    assert sections is not None
    assert [s["title"] for s in sections] == [
        "Ты громкий, она собранная",
        "Что между вами работает",
        "Где вы задеваете друг друга",
    ]


def test_pair_free_parse_bez_zagolovkov_otdayot_none() -> None:
    assert pair_free.parse("Сплошной текст без единого заголовка.") is None


def test_pair_free_build_user_ne_otdayot_sluzhebnyh_chisel() -> None:
    # Числа вовлечённости и счёт планет по стихиям модель переносила в текст
    # дословно («восемь точек из двенадцати»), поэтому в промпт они не идут
    # вовсе — только словами (docs/astro-prompts-v2.md, раздел 7).
    message = pair_free.build_user(_pair_calc(), kind="romance", name_a="Коля", name_b="Маша")

    assert "точек из" not in message
    assert "суммарный вес" not in message
    assert "сильнее всего" in message


def test_pair_free_build_user_podstavlyaet_ramku_svyazi() -> None:
    # Рамка типа связи едет с данными: на паре «мать и дочь» промпт обязан
    # прямо запретить влечение, иначе текст выйдет дикостью.
    family = pair_free.build_user(_pair_calc(), kind="family", name_a="Аня", name_b="Ирина")

    assert "родственники" in family
    assert "влечение" in family


def test_pair_free_build_user_derzhit_golos_na_ty() -> None:
    # Указание про «ты» стоит рядом с именем стороны, а не только в SYSTEM:
    # правилом в SYSTEM модель уходила на вежливое «Вы».
    message = pair_free.build_user(_pair_calc(), kind="romance", name_a="Коля", name_b="Маша")

    assert "только на «ты»" in message
    assert "Сторона B: Маша" in message


# --- pair_full: платный разбор совместимости -------------------------------

PAIR_JSON = """{"sections": [
  {"key": "overview", "title": "Что между вами происходит", "body": "Первый абзац."},
  {"key": "bond", "title": "Что вас держит", "body": "Второй абзац."}
]}"""


def test_pair_full_parse_razbiraet_sekcii() -> None:
    sections = pair_full.parse(PAIR_JSON)

    assert sections is not None
    assert [s["title"] for s in sections] == ["Что между вами происходит", "Что вас держит"]
    assert sections[0]["body"] == "Первый абзац."


def test_pair_full_parse_snimaet_zabor() -> None:
    # ```json вокруг ответа запрещён в SYSTEM, но соблюдается не всегда, а
    # ронять оплаченный ответ из-за трёх кавычек — расточительство.
    sections = pair_full.parse(f"```json\n{PAIR_JSON}\n```")

    assert sections is not None
    assert len(sections) == 2


def test_pair_full_parse_chuzhie_klyuchi_otdayot_none() -> None:
    # Валидный JSON с другими ключами — самый коварный случай: без проверки
    # формы он вылез бы исключением у того, кто рисует страницу.
    assert pair_full.parse('{"sections": [{"name": "Раз", "text": "два"}]}') is None
    assert pair_full.parse("не json вовсе") is None


def test_pair_full_section_titles_sovpadayut_s_system() -> None:
    # SECTION_TITLES продублированы в блоке «Формат ответа» внутри SYSTEM:
    # витрина называет состав разбора до покупки, а SYSTEM задаёт его модели.
    # Разъехались — покупатель увидит не то, что ему обещали на пейволле.
    for title in pair_full.SECTION_TITLES:
        assert title in pair_full.SYSTEM, f"секция «{title}» потеряна в SYSTEM"


def test_pair_full_build_user_stihii_slovami() -> None:
    message = pair_full.build_user(_pair_calc(), kind="romance", name_a="Коля", name_b="Маша")

    assert "Стихии карт:" in message
    assert "точек из" not in message
    # Кресты тоже словами: «пять планет в земле» модель цитировала дословно.
    assert "крест" in message


def test_pair_full_tekst_ne_izmenilsya_pri_vynose_pair_block() -> None:
    # pair_block вынесен из build_user отдельной функцией. Отпечаток снят на коде
    # ДО выноса: сообщение обязано совпасть побайтно, пока VERSION прежняя —
    # иначе кеш pair_full_v1 хранит тексты по другому промпту.
    message = pair_full.build_user(_pair_calc(), kind="romance", name_a="Коля", name_b="Маша")

    assert pair_full.VERSION == "pair_full_v1"
    assert hashlib.sha256(message.encode()).hexdigest()[:16] == "ef38a3fb61f36feb"


# --- vip_pair: черновик разбора пары из бота -------------------------------


def _vip_pair_message(*, b_time_known: bool = False, **kw) -> str:
    """Вход vip_pair по двум золотым картам: синастрия и добавки настоящие."""
    natal_a = _natal()
    natal_b = json.loads((_GOLDEN_NATAL.parent / "1992-01-10_moscow.json").read_text(encoding="utf-8"))
    calc = compute_synastry(natal_a, natal_b, a_time_known=True, b_time_known=b_time_known)
    extras = extras_of(
        natal_a, natal_b, a_time_known=True, b_time_known=b_time_known, today=date(2026, 11, 16)
    )
    return vip_pair.build_user(calc, natal_a, natal_b, extras, **kw)


def test_vip_pair_build_user_neset_karty_doma_i_tranzity() -> None:
    message = _vip_pair_message(name_b="Маша")

    assert "Сегодня: 16.11.2026." in message
    assert "Сторона B: Маша" in message and "По имени не называй." in message
    assert "Тип связи: романтические отношения или брак." in message
    # Обе карты целиком: у стороны с временем — дома, у стороны без него — пометка.
    assert "# Карта стороны A (ты)" in message and "# Карта стороны B (Маша)" in message
    assert "Дома (куспиды, Placidus)" in message
    assert "асцендента, MC и домов у этой карты нет" in message
    assert "Луна стороны B:" in message
    # Наложение считается только на дома стороны с известным временем.
    assert re.search(r"- Солнце B — \d+ дом A", message)
    assert "- домов у стороны B нет: время рождения неизвестно" in message
    assert "Сегодня в домах A:" in message and "Сегодня в домах B:" not in message
    assert "К карте A:" in message and "К карте B:" in message
    # Штатная пометка натала велит молчать про время — в паре её быть не должно.
    assert "не оговаривай отсутствие времени" not in message


def test_vip_pair_vremya_u_oboih() -> None:
    message = _vip_pair_message(b_time_known=True)

    assert "Луна стороны" not in message and "Луна приблизительная" not in message
    assert re.search(r"- Солнце A — \d+ дом B", message)


def test_vip_pair_rod_zakazchika() -> None:
    # Род спрашивает бот; без него (старые заказы) — запрет форм со скобками.
    assert "Заказчик — женщина" in _vip_pair_message(gender_a=ClientGender.FEMALE)
    assert "Заказчик — мужчина" in _vip_pair_message(gender_a=ClientGender.MALE)
    unknown = _vip_pair_message()
    assert "Пол заказчика неизвестен" in unknown and "Заказчик —" not in unknown


def test_vip_pair_bez_imeni_partnera() -> None:
    assert "пиши «твой партнёр»" in _vip_pair_message()


def test_vip_pair_teaser_idyot_v_prompt() -> None:
    # Без тизера блока нет: клиент мог прийти с экрана VIP, минуя тизер.
    assert "бесплатный тизер" not in _vip_pair_message()
    message = _vip_pair_message(
        teaser="Оба молчат\n\n▪ ждёте догадки",
        teaser_contacts={"strong": [], "spark": ["Сатурн A — соединение — Солнце B"]},
    )
    assert "▪ ждёте догадки" in message and "Каждый пункт тизера разбор обязан объяснить" in message
    assert "1. Сатурн A — соединение — Солнце B" in message and "«Что держит» написаны" not in message


def test_vip_pair_system_derzhit_pravila_pary() -> None:
    # Правила про факты обязаны стоять в SYSTEM: дома — только при известном времени.
    assert "Дома есть только у стороны, чьё время рождения известно" in vip_pair.SYSTEM
    assert "Транзиты бери только из списка" in vip_pair.SYSTEM
    # Блок запретов снят 15.11.2026: текст вычитывает владелец.
    assert "Что не делаешь" not in vip_pair.SYSTEM
    assert vip_pair.FIRST_TITLE in vip_pair.SYSTEM and vip_pair.LAST_TITLE in vip_pair.SYSTEM
    # Формат черновика один с vip_natal: карточка и нарезка на сообщения общие.
    assert vip_pair.parse is vip_natal.parse and vip_pair.to_draft is vip_natal.to_draft


# --- Рамки типов связи -----------------------------------------------------


def test_ramki_pokryvayut_vse_vidy_svyazi() -> None:
    # Незнакомый kind генерацию не роняет — рамка просто не подставится, и
    # текст выйдет без запретов, которые её и оправдывают. Тест ловит
    # добавление вида в PairKind без правки обоих промптов.
    kinds = {k.value for k in PairKind}

    assert set(pair_free._KIND_FRAME) == kinds
    assert set(pair_full._KIND_FRAME) == kinds


# --- Фильтр md ------------------------------------------------------------


def test_md_delaet_zhirnyy() -> None:
    assert md("совсем **не так** просто") == "совсем <strong>не так</strong> просто"


def test_md_ekraniruet_chuzhie_tegi() -> None:
    # Главное свойство фильтра: он добавляет одну конструкцию, но не
    # отменяет автоэкранирование Jinja, которое без него делало бы это само.
    assert md("<b>чужой</b>") == "&lt;b&gt;чужой&lt;/b&gt;"


# --- sign_lines -----------------------------------------------------------


def _sign_lines_answer(signs) -> str:
    return json.dumps({s: f"фраза про {s}." for s in signs}, ensure_ascii=False)


def test_sign_lines_parse_raskladyvaet_po_zodiaku() -> None:
    # Порядок ключей в JSON модель не соблюдает, а забор ставит вопреки запрету.
    text = "```json\n" + _sign_lines_answer(reversed(sign_lines.SIGN_ORDER)) + "\n```"

    parsed = sign_lines.parse(text)

    assert parsed is not None
    assert list(parsed) == list(sign_lines.SIGN_ORDER)


@pytest.mark.parametrize(
    "text",
    [
        _sign_lines_answer(sign_lines.SIGN_ORDER[:11]),
        _sign_lines_answer([*sign_lines.SIGN_ORDER, "Змееносец"]),
        '["Овен"]',
        "не JSON",
    ],
)
def test_sign_lines_parse_brak_otdayot_none(text: str) -> None:
    assert sign_lines.parse(text) is None


def test_sign_lines_render_po_obrazcu() -> None:
    lines = sign_lines.render(_sign_lines_answer(sign_lines.SIGN_ORDER)).split("\n")

    assert lines[0] == sign_lines.TITLE
    assert lines[1] == "♈ Овен — фраза про Овен."
    assert lines[12] == "♓ Рыбы — фраза про Рыбы."
    assert lines[13] == "🔔 Подпишись, чтобы завтра не пропустить свой гороскоп"
    assert lines[14] == "👉 vk.ru/astrozvezdochet"
    assert len(lines) == 15


def test_sign_lines_render_aktsiya_menyaet_kontsovku() -> None:
    answer = _sign_lines_answer(sign_lines.SIGN_ORDER)
    last_day = promo.RETRO_MERCURY_UNTIL

    with_promo = sign_lines.render(answer, day=last_day)
    assert promo.RETRO_MERCURY in with_promo
    assert promo.SIGN_LINES_FOOTER not in with_promo

    after = sign_lines.render(answer, day=last_day + timedelta(days=1))
    assert promo.RETRO_MERCURY not in after
    assert after.endswith(promo.SIGN_LINES_FOOTER)


def test_sign_lines_render_data_v_zagolovke() -> None:
    from datetime import date

    text = sign_lines.render(_sign_lines_answer(sign_lines.SIGN_ORDER), day=date(2026, 10, 25))

    assert text.split("\n")[0] == "Гороскоп на воскресенье 25 октября"


def test_sign_lines_render_brak_otdayot_kak_est() -> None:
    assert sign_lines.render("не JSON") == "не JSON"


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("Рутина успокаивает", "рутина успокаивает."),
        ("Луна в твоём знаке.", "Луна в твоём знаке."),
        ("Марсу тесно?", "Марсу тесно?"),
    ],
)
def test_sign_lines_tidy_strochnaya_i_tochka(line: str, expected: str) -> None:
    assert sign_lines._tidy(line) == expected


def test_sign_lines_build_user_menyaet_gran_i_formu_po_dnyam() -> None:
    # 29 и 30.09.2026 Луна оба дня в Тельце: тема у знаков та же, и без
    # смены грани и формы модель пересказывала вчерашние фразы.
    from datetime import date

    from astro_core import transits

    def aries(day: date) -> str:
        text = sign_lines.build_user(transits.day_sky(day))
        return next(line for line in text.split("\n") if line.startswith("- Овен"))

    assert aries(date(2026, 9, 29)) != aries(date(2026, 9, 30))


def test_sign_lines_build_user_bez_planet_i_s_proshlymi_frazami() -> None:
    from datetime import date

    from astro_core import transits

    text = sign_lines.build_user(transits.day_sky(date(2026, 9, 28)), [{"Овен": "вчерашняя мысль."}])

    assert "- вчерашняя мысль." in text
    for name in ("Марс", "Юпитер", "Сатурн", "Меркурий", "Венера"):
        assert name not in text


# Образец утреннего поста v8 от владельца (18.10.2026) — render обязан
# собрать его символ в символ, кроме ссылки: она зависит от VK_APP_ID.
_SKY_V8_SAMPLE = """🌙 Воскресенье, 18 октября
Утром Луна дружит с Меркурием, вечером ссорится с Солнцем

✅ Договаривайся о важном до полудня — сегодня тебя услышат
✅ Читай договоры и инструкции, разбирай бумаги
✅ Доделывай начатое — пойдёт без надрыва

⛔ После 19:00 не спорь с близкими — сорвёшься на тех, кто ни при чём
⛔ Не обещай больше, чем можешь сделать
⛔ Не принимай решений на эмоциях вечером

А ты сегодня успел до полудня? 👇"""


def _sky_v8_answer(**changes: object) -> str:
    data = {
        "date": "Воскресенье, 18 октября",
        "headline": "Утром Луна дружит с Меркурием, вечером ссорится с Солнцем",
        "do": [
            "Договаривайся о важном до полудня — сегодня тебя услышат",
            "Читай договоры и инструкции, разбирай бумаги",
            "Доделывай начатое — пойдёт без надрыва",
        ],
        "dont": [
            "После 19:00 не спорь с близкими — сорвёшься на тех, кто ни при чём",
            "Не обещай больше, чем можешь сделать",
            "Не принимай решений на эмоциях вечером",
        ],
        "question": "А ты сегодня успел до полудня?",
    }
    data.update(changes)
    return json.dumps(data, ensure_ascii=False)


def test_daily_sky_v8_render_sobiraet_obrazec() -> None:
    from app.llm.prompts import daily_sky

    assert daily_sky.render(_sky_v8_answer()) == f"{_SKY_V8_SAMPLE}\n\n{promo.MORNING_FOOTER}"


def test_daily_sky_v8_rezhet_lishnie_punkty_i_tochki() -> None:
    from app.llm.prompts import daily_sky

    post = daily_sky.parse(_sky_v8_answer(do=["Раз.", "", "Два", "Три", "Четыре"]))

    assert post is not None
    assert post["do"] == ["Раз", "Два", "Три"]


def test_daily_sky_v8_bez_voprosa_post_est() -> None:
    from app.llm.prompts import daily_sky

    text = daily_sky.render(_sky_v8_answer(question=""))

    assert "👇" not in text
    assert text.endswith(promo.MORNING_FOOTER)


def test_daily_sky_v8_pustoy_headline_brak() -> None:
    from app.llm.prompts import daily_sky

    answer = _sky_v8_answer(headline=" ")

    assert daily_sky.parse(answer) is None
    assert daily_sky.render(answer) == answer


def test_daily_sky_v7_sobiraetsya_po_staromu() -> None:
    # Посты v7 ещё лежат в базе: /admin/content показывает их тем же render().
    from app.llm.prompts import daily_sky

    answer = json.dumps(
        {"date": "17 октября, суббота", "body": "Первый.\nВторой.", "do": "звонить", "wait": "спорить"},
        ensure_ascii=False,
    )
    text = daily_sky.render(answer, seed=1)

    assert text.startswith("17 октября, суббота\n\n")
    assert "Первый.\n\nВторой." in text
    assert text.endswith("Стоит: звонить\nПодождёт: спорить")


def test_has_card_tolko_u_v7() -> None:
    from app.models import Post, PostKind
    from app.services import content

    v7 = json.dumps({"date": "17 октября, суббота", "body": "Текст.", "do": "a", "wait": "b"}, ensure_ascii=False)

    assert content.has_card(Post(kind=PostKind.DAILY_SKY, text=v7))
    assert not content.has_card(Post(kind=PostKind.DAILY_SKY, text=_sky_v8_answer()))
    assert not content.has_card(Post(kind=PostKind.SIGN_LINES, text=v7))


# --- monthly_horoscope ----------------------------------------------------


def _monthly_answer(signs) -> str:
    return json.dumps(
        {
            "intro": "Вступление месяца.",
            "signs": [{"sign": s, "text": f"текст про {s}."} for s in signs],
        },
        ensure_ascii=False,
    )


def test_monthly_horoscope_parse_raskladyvaet_po_zodiaku() -> None:
    text = "```json\n" + _monthly_answer(reversed(monthly_horoscope.SIGN_ORDER)) + "\n```"

    parsed = monthly_horoscope.parse(text)

    assert parsed is not None
    intro, signs = parsed
    assert intro == "Вступление месяца."
    assert [s["sign"] for s in signs] == list(monthly_horoscope.SIGN_ORDER)


@pytest.mark.parametrize(
    "text",
    [
        _monthly_answer(monthly_horoscope.SIGN_ORDER[:11]),
        _monthly_answer([*monthly_horoscope.SIGN_ORDER, "Змееносец"]),
        '{"intro": "x"}',
        "не JSON",
    ],
)
def test_monthly_horoscope_parse_brak_otdayot_none(text: str) -> None:
    assert monthly_horoscope.parse(text) is None


def test_monthly_horoscope_render_po_poryadku() -> None:
    text = monthly_horoscope.render(_monthly_answer(monthly_horoscope.SIGN_ORDER))

    assert text.startswith("Вступление месяца.\n\nОвен\nтекст про Овен.")
    assert text.endswith("Рыбы\nтекст про Рыбы.")


def test_monthly_horoscope_build_user_dym() -> None:
    from datetime import date

    # 15-е нормализуется к 1-му внутри build_user — адрес месяца один.
    text = monthly_horoscope.build_user(date(2026, 11, 15))

    assert "Месяц: ноябрь 2026" in text
    assert "Медленные планеты на 1-е число:" in text
    assert "Что стоит в знаке самого читателя:" in text
    assert "События этого месяца:" in text or "Событий этого месяца" in text
    assert "Сатурн" in text or "Юпитер" in text
    assert text.endswith(
        "Напиши гороскоп на этот месяц по правилам из системного сообщения."
    )


def test_monthly_horoscope_month_start_of() -> None:
    from datetime import date

    assert monthly_horoscope.month_start_of(date(2026, 11, 15)) == date(2026, 11, 1)


# --- Настройки 2027 и переопределение LLM-провайдера ----------------------


def test_settings_forecast_2027_defaults_and_blank_validators(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.config import get_settings

    monkeypatch.setenv("DEEPSEEK_API_KEY", "ds-test")
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@localhost/db")
    monkeypatch.setenv("FORECAST_2027_LLM_MODEL", "   ")
    monkeypatch.setenv("FORECAST_2027_LLM_BASE_URL", "")
    monkeypatch.setenv("FORECAST_2027_LLM_API_KEY", "  ")
    get_settings.cache_clear()
    try:
        settings = get_settings()
        assert settings.forecast_2027_price_rub == 490
        assert settings.forecast_2027_llm_model == "anthropic/claude-opus-5.5"
        assert settings.forecast_2027_llm_base_url is None
        assert settings.forecast_2027_llm_api_key is None
    finally:
        get_settings.cache_clear()


async def test_llm_chat_custom_base_url_and_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    from app.llm import client as llm_client

    captured: dict = {}

    class _FakeAsyncClient:
        def __init__(self, *, base_url: str, timeout, headers: dict[str, str]) -> None:
            captured["base_url"] = base_url
            captured["headers"] = headers

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb) -> None:
            return None

        async def post(self, path: str, json: dict):
            captured["path"] = path
            captured["payload"] = json
            return httpx.Response(
                200,
                json={
                    "model": "custom/model",
                    "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 5},
                },
            )

    monkeypatch.setattr(llm_client.httpx, "AsyncClient", _FakeAsyncClient)
    clients_before = dict(llm_client._clients)

    res = await llm_client.chat(
        "sys",
        "usr",
        model="custom/model",
        temperature=0.8,
        base_url="https://proxy.example.com/v1/",
        api_key="secret-token",
    )

    assert res.text == "ok"
    assert captured["base_url"] == "https://proxy.example.com/v1"
    assert captured["headers"] == {"Authorization": "Bearer secret-token"}
    assert captured["path"] == "/chat/completions"
    assert captured["payload"]["temperature"] == 0.8
    assert "thinking" not in captured["payload"]
    assert "reasoning" not in captured["payload"]
    assert llm_client._clients == clients_before


# --- forecast_2027: сборка user-промпта, схема, проверка и правка ----------


def _forecast_2027_payload(*, has_birth_time: bool = True) -> dict:
    themes = [
        {
            "tone": "gold",
            "requires_birth_time": False,
            "eyebrow": "РОСТ И ДЕЛА  ·  ВТОРОЕ ПОЛУГОДИЕ",
            "title": "Спокойно укрепить базу и взять масштаб осенью",
            "body": (
                "Первое полугодие просит навести порядок в делах и дома, а с середины лета "
                "Юпитер добавляет уверенности в переговорах и даёт хороший задел до декабря."
            ),
        },
        {
            "tone": "terra",
            "requires_birth_time": False,
            "eyebrow": "ВЫДЕРЖКА И ДОКУМЕНТЫ",
            "title": "Не спешить с резкими решениями зимой и весной",
            "body": (
                "В периоды, когда включается ретроградный Меркурий, лучше перепроверять договоры, "
                "не рубить сплеча в семье и спокойно закрывать старые рабочие хвосты."
            ),
        },
    ]
    if has_birth_time:
        themes.append(
            {
                "tone": "gold",
                "requires_birth_time": True,
                "eyebrow": "ЛИЧНЫЙ ГОД  ·  С АВГУСТА",
                "title": "Обновление союзов и деловых договорённостей",
                "body": (
                    "С нового солярного года после дня рождения фокус смещается к сильным "
                    "партнёрствам, ясным правилам и долгой отдаче в работе."
                ),
            }
        )
    return {
        "cover_hook_lines": [
            "Весной навести порядок в делах и дома,",
            "чтобы летом спокойно набрать скорость,",
            "а к зиме собрать твёрдый результат.",
        ],
        "chart_callouts": [
            {"month": 2, "text": "Проверка на прочность", "tone": "terra", "accent": False},
            {"month": 8, "text": "★ Время перезапуска", "tone": "gold", "accent": True},
            {"month": 12, "text": "Уверенный финал", "tone": "gold", "accent": False},
        ],
        "overview_pills": [
            {
                "label": "ПОБЕРЕЧЬ СИЛЫ",
                "dates": "Февраль – март",
                "sub": "Не спорить на эмоциях",
                "tone": "terra",
            },
            {
                "label": "ТОЧКА ПОВОРОТА",
                "dates": "Август 2027",
                "sub": "Перезапуск планов",
                "tone": "gold",
            },
            {
                "label": "СБОР РЕЗУЛЬТАТА",
                "dates": "Ноябрь – декабрь",
                "sub": "Отдача в делах",
                "tone": "gold",
            },
        ],
        "summary_plain": (
            "Год делится на две понятные части: до середины лета важнее выдержка, "
            "порядок дома и внимательность к бумагам, а со второй половины июля "
            "появляется больше ясности, энергии и отдачи от прежних усилий."
        ),
        "themes_cards": themes,
        "spheres_cards": [
            {
                "tone": "gold",
                "eyebrow": "ДЕНЬГИ И РАБОТА",
                "title": "Спокойный рост там, где выстроен порядок",
                "body": (
                    "Лучшие окна для сделок и договорённостей открываются в мае, августе "
                    "и ноябре. Весной полезно держать запас и не ввязываться в лишние риски."
                ),
                "tip_label": "Ориентир:",
                "tip": "Крупные шаги планируй на вторую половину лета и ноябрь.",
            },
            {
                "tone": "terra",
                "eyebrow": "ОТНОШЕНИЯ И БЛИЗКИЕ",
                "title": "Беречь тепло в доме и не спорить сгоряча",
                "body": (
                    "В начале года близкие ждут внимания, а вблизи весеннего солнечного "
                    "затмения старые недомолвки легко обостряются, если давить на принцип."
                ),
                "tip_label": "Ориентир:",
                "tip": "Договаривайся спокойно и не откладывай важные разговоры.",
            },
            {
                "tone": "gold",
                "eyebrow": "ЭНЕРГИЯ И РЕСУРС",
                "title": "Сохранить силы через ровный режим",
                "body": (
                    "Главный источник усталости весной — попытка тянуть всё на упрямстве. "
                    "Сон, паузы и короткий отдых летом быстро вернут ясность головы."
                ),
                "tip_label": "Ориентир:",
                "tip": "Планируй короткую передышку в июне и октябре.",
            },
        ],
        "seasons_p5": [
            {
                "tone": "terra",
                "eyebrow": "ЗИМА  ·  ЯНВАРЬ – ФЕВРАЛЬ 2027",
                "title": "Собранный январь и проверка в феврале",
                "body": (
                    "Январь помогает разложить задачи по полкам, а в феврале важно не спешить "
                    "с выводами и проверять цифры и обещания."
                ),
                "dates_title": "ГЛАВНЫЕ ДАТЫ ЗИМЫ",
                "dates": [
                    {"range": "17 янв – 8 фев", "desc": "Спокойная настройка рабочего ритма"},
                    {"range": "9 – 28 февраля", "desc": "Перепроверка бумаг и договорённостей"},
                    {"range": "20 – 26 февраля", "desc": "Время беречь нервы и не спорить"},
                ],
            },
            {
                "tone": "gold",
                "eyebrow": "ВЕСНА  ·  МАРТ – МАЙ 2027",
                "title": "От паузы в апреле к разгону в мае",
                "body": (
                    "Первая половина весны учит терпению, зато с конца апреля дела сдвигаются "
                    "с места и май возвращает уверенный рабочий темп."
                ),
                "dates_title": "ГЛАВНЫЕ ДАТЫ ВЕСНЫ",
                "dates": [
                    {"range": "1 – 15 апреля", "desc": "Отказ от лишней спешки и давления"},
                    {"range": "19 апр – 14 мая", "desc": "Укрепление рабочих позиций"},
                    {"range": "18 – 30 мая", "desc": "Хорошее окно для новых задач"},
                ],
            },
        ],
        "seasons_p6": [
            {
                "tone": "gold",
                "eyebrow": "ЛЕТО  ·  ИЮНЬ – АВГУСТ 2027",
                "title": "Июньская передышка и обновление в августе",
                "body": (
                    "Июнь просит сбавить темп и выдохнуть, а со второй половины июля приходит "
                    "ощущение свежего ветра и ясных решений в работе."
                ),
                "dates_title": "ГЛАВНЫЕ ДАТЫ ЛЕТА",
                "dates": [
                    {"range": "10 июн – 4 июл", "desc": "Спокойный режим без гонки"},
                    {"range": "22 июл – 5 авг", "desc": "Яркий поворот и обновление планов"},
                    {"range": "12 – 29 августа", "desc": "Сильное время для переговоров"},
                ],
            },
            {
                "tone": "gold",
                "eyebrow": "ОСЕНЬ  ·  СЕНТЯБРЬ – НОЯБРЬ 2027",
                "title": "Ровная осень и плоды в ноябре",
                "body": (
                    "Сентябрь продолжает летний подъём, октябрь подходит для сверки бюджетов, "
                    "а ноябрь приносит заметную отдачу по проектам."
                ),
                "dates_title": "ГЛАВНЫЕ ДАТЫ ОСЕНИ",
                "dates": [
                    {"range": "1 – 15 сентября", "desc": "Уверенный рабочий разгон"},
                    {"range": "7 – 28 октября", "desc": "Аккуратная ревизия смет и бумаг"},
                    {"range": "1 – 24 ноября", "desc": "Отдача в деньгах и результатах"},
                ],
            },
        ],
        "seasons_p7": [
            {
                "tone": "gold",
                "eyebrow": "ФИНАЛ ГОДА  ·  ДЕКАБРЬ 2027",
                "title": "Тёплый декабрь и подведение итогов",
                "body": (
                    "Декабрь закрепляет всё, что было выстроено за второе полугодие: первая "
                    "половина удачна для покупок, конец месяца — для дома и близких."
                ),
                "dates_title": "ГЛАВНЫЕ ДАТЫ ДЕКАБРЯ",
                "dates": [
                    {"range": "1 – 14 декабря", "desc": "Закрытие сделок и крупных покупок"},
                    {"range": "15 – 24 декабря", "desc": "Фиксация договорённостей на год"},
                    {"range": "25 – 31 декабря", "desc": "Спокойный отдых с близкими"},
                ],
            },
            {
                "tone": "gold",
                "eyebrow": "ПЕРЕДЫШКИ И ОТПУСК",
                "title": "Лучшие окна для отдыха в 2027 году",
                "body": (
                    "Самое удачное время, чтобы сменить обстановку и восстановить силы — "
                    "конец июня, первая половина сентября и середина октября."
                ),
                "dates_title": "ОКНА ДЛЯ ОТПУСКА И ПАУЗ",
                "dates": [
                    {"range": "14 июн – 4 июл", "desc": "Тихая пауза перед летним рывком"},
                    {"range": "1 – 14 сентября", "desc": "Лёгкий отдых на подъёме"},
                    {"range": "10 – 22 октября", "desc": "Короткая осенняя перезагрузка"},
                ],
            },
        ],
        "calendar_green": [
            {"range": "17 янв – 8 фев", "title": "Собранный старт", "desc": "Время разложить дела по полочкам и задать понятный ритм."},
            {"range": "19 апр – 14 мая", "title": "Весенний разгон", "desc": "Укрепление позиций на работе и движение по важным проектам."},
            {"range": "22 июл – 5 авг", "title": "Свежий поворот", "desc": "Удачный момент для смелых планов и обновления целей."},
            {"range": "12 – 29 августа", "title": "Окно переговоров", "desc": "Благоприятное время для договорённостей, союзов и бумаг."},
            {"range": "1 – 24 ноября", "title": "Денежная отдача", "desc": "Спокойный сбор результата от выстроенной за год работы."},
            {"range": "1 – 14 декабря", "title": "Уверенный финиш", "desc": "Удачные покупки, закрытие задач и фиксация итогов года."},
        ],
        "calendar_amber": [
            {"range": "9 – 28 февраля", "title": "Внимание к бумагам", "desc": "Перепроверять цифры и не принимать поспешных решений."},
            {"range": "1 – 15 апреля", "title": "Весенняя пауза", "desc": "Не давить силой там, где обстоятельства просят выдержки."},
            {"range": "10 июн – 4 июл", "title": "Летнее замедление", "desc": "Сбавить обороты, доделать мелочи и не спешить со стартами."},
            {"range": "7 – 28 октября", "title": "Осенняя сверка", "desc": "Спокойно проверить сметы и не спорить по пустякам."},
        ],
        "calendar_pivots": [
            {"range": "20 февраля", "title": "Первая развилка года", "desc": "Проясняется, какие старые привычки в делах пора менять."},
            {"range": "13 апреля", "title": "Снятие тормоза", "desc": "Застрявшие весенние задачи начинают двигаться вперёд."},
            {"range": "4 августа", "title": "Главная точка лета", "desc": "Начало нового личного цикла и ясность в приоритетах."},
            {"range": "24 декабря", "title": "Закрепление итога", "desc": "Твёрдая фиксация достигнутого статуса и планов дальше."},
        ],
        "three_rules": [
            {"title": "Весной выдержка сильнее напора", "body": "До середины апреля не ломай стены лбом — спокойная пауза сохранит отношения и деньги."},
            {"title": "Не беги на ретро-Меркурии", "body": "Когда переговоры буксуют, используй паузу для проверки деталей и старых связей."},
            {"title": "Делай ставку на август и ноябрь", "body": "Основные шаги в работе и финансах планируй на второе полугодие — там отдача выше."},
        ],
        "finale_wish": "«Пусть твой 2027 год принесёт ясность в решениях и тепло в доме.»",
    }


def _kasimov_calc(*, has_birth_time: bool = True):
    from datetime import datetime

    from astro_core.forecast_2027 import compute_forecast_2027

    return compute_forecast_2027(
        datetime.fromisoformat("1970-08-04T01:00:00"),
        54.9411,
        41.3964,
        "Europe/Moscow",
        city="Касимов",
        has_birth_time=has_birth_time,
    )


def test_forecast_2027_build_user_with_and_without_birth_time() -> None:
    calc_time = _kasimov_calc(has_birth_time=True)
    user_time = forecast_2027.build_user(calc_time, ClientGender.MALE, has_birth_time=True)

    assert "Пол получателя: мужской" in user_time
    assert "Углы карты:" in user_time
    assert "Соляр 2027 года" in user_time
    assert "Помесячная кривая 2027 года" in user_time
    assert "верни 3 карточки" in user_time

    calc_notime = _kasimov_calc(has_birth_time=False)
    user_notime = forecast_2027.build_user(calc_notime, ClientGender.FEMALE, has_birth_time=False)

    assert "Пол получателя: женский" in user_notime
    assert "Углы карты:" not in user_notime
    assert "Куспиды домов" not in user_notime
    assert "Соляр 2027 года" not in user_notime
    assert "Суточный диапазон Луны" in user_notime
    assert "верни ровно 2 карточки" in user_notime


def test_forecast_2027_schema_parse_and_pdf_profile_bridge() -> None:
    from app.services import forecast_2027_pdf

    raw_json = "```json\n" + json.dumps(_forecast_2027_payload(), ensure_ascii=False) + "\n```"
    content = forecast_2027.parse(raw_json)
    assert content is not None
    assert len(content.calendar_green) == 6

    profile = forecast_2027.build_profile(
        content,
        name="Николай",
        birth_date_human=forecast_2027.format_birth_date_ru(date(1970, 8, 4)),
        birth_time="01:00",
        has_birth_time=True,
        city="Касимов",
        sun_sign_label="Лев",
    )
    assert profile["birth_date_human"] == "4 августа 1970"
    svgs, pdf_warnings = forecast_2027_pdf.build_all_svgs(
        profile, _kasimov_calc()["monthly_curve_2027"]
    )
    assert len(svgs) == forecast_2027_pdf.TOTAL_PAGES
    assert pdf_warnings == []

    # Дубль месяца в chart_callouts и неверная длина списка должны падать при parse_or_raise.
    broken = _forecast_2027_payload()
    broken["chart_callouts"][1]["month"] = 2
    assert forecast_2027.parse(json.dumps(broken, ensure_ascii=False)) is None

    short_cal = _forecast_2027_payload()
    short_cal["calendar_green"] = short_cal["calendar_green"][:5]
    with pytest.raises(ValueError, match="calendar_green"):
        forecast_2027.parse_or_raise(json.dumps(short_cal, ensure_ascii=False))


def test_forecast_2027_check_draft_clean_and_violations() -> None:
    calc_time = _kasimov_calc(has_birth_time=True)
    clean_payload = _forecast_2027_payload(has_birth_time=True)
    # Бытовые «в доме», «солнце» и дозированный сленг («ретроградный Меркурий», «Юпитер», «Соляр») не штрафуются.
    clean_payload["summary_plain"] += " Тёплое солнце лета принесёт уют и спокойствие в доме."
    assert forecast_2027.check_draft(clean_payload, calc_time, has_birth_time=True) == []

    # Тяжёлый жаргон: квадратура, орбис, 4-й дом, ASC, градус, не-Меркурий ретро.
    jargon_payload = _forecast_2027_payload(has_birth_time=True)
    jargon_payload["themes_cards"][0]["body"] = (
        "Сильная квадратура с орбисом 1° задевает 4-й дом и ASC, а ретроградный Марс даёт накал."
    )
    jargon_warnings = forecast_2027.check_draft(jargon_payload, calc_time, has_birth_time=True)
    assert any(w.kind == "jargon" for w in jargon_warnings)

    # Перебор лёгкого сленга (> 8 упоминаний планет и Соляра).
    excess_payload = _forecast_2027_payload(has_birth_time=True)
    excess_payload["themes_cards"][0]["body"] = (
        "Юпитер и Сатурн держат ритм, Марс ускоряет, Венера помогает, Уран удивляет, "
        "Нептун смягчает, Плутон углубляет, Меркурий уточняет, а Соляр задаёт общий фон года."
    )
    excess_warnings = forecast_2027.check_draft(excess_payload, calc_time, has_birth_time=True)
    assert any(w.kind == "slang_excess" for w in excess_warnings)

    # Утечка при неизвестном времени рождения.
    notime_payload = _forecast_2027_payload(has_birth_time=False)
    notime_payload["summary_plain"] = (
        "Без времени рождения детали скрыты, но новый солярный год всё равно подскажет верный шаг."
    )
    notime_warnings = forecast_2027.check_draft(notime_payload, calc_time, has_birth_time=False)
    assert any(w.kind == "no_time_leak" for w in notime_warnings)

    # Запрещёнка (%, markdown, тема смерти) и переполнение карточки.
    bad_payload = _forecast_2027_payload(has_birth_time=True)
    bad_payload["calendar_amber"][0]["desc"] = "Вероятность 90%, **риск смерти** и тяжёлого срыва."
    bad_payload["three_rules"][0]["body"] = "Очень длинный совет для проверки переполнения карточки. " * 7
    bad_warnings = forecast_2027.check_draft(bad_payload, calc_time, has_birth_time=True)
    kinds = {w.kind for w in bad_warnings}
    assert "forbidden" in kinds
    assert "layout" in kinds


def test_forecast_2027_edit_build_user_and_parse() -> None:
    calc_time = _kasimov_calc(has_birth_time=True)
    draft_obj = forecast_2027.Forecast2027Content.model_validate(_forecast_2027_payload())
    draft_json = forecast_2027.to_draft(draft_obj)

    user_msg = forecast_2027_edit.build_user(
        calc_time,
        ClientGender.FEMALE,
        draft_json=draft_json,
        request="Сделай заголовок февраля мягче",
        has_birth_time=True,
    )

    assert "<черновик>" in user_msg
    assert "<просьба>\nСделай заголовок февраля мягче\n</просьба>" in user_msg
    assert "Пол получателя: женский" in user_msg
    assert forecast_2027_edit.parse(draft_json) == draft_obj

