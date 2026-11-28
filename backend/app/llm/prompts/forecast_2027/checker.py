"""Автопроверка черновика прогноза 2027 на жаргон, запреты, утечки времени и вёрстку."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass

from app.services import forecast_2027_pdf

from .schema import Forecast2027Content, build_profile

MAX_LIGHT_SLANG_MENTIONS = 8

# Тяжёлый технический жаргон (строгий запрет в финальном тексте буклета).
_JARGON_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bаспект\w*", re.IGNORECASE), "термин «аспект»"),
    (re.compile(r"\bтранзит\w*", re.IGNORECASE), "термин «транзит»"),
    (re.compile(r"\bорбис\w*", re.IGNORECASE), "термин «орбис»"),
    (re.compile(r"\bквадратур\w*", re.IGNORECASE), "термин «квадратура»"),
    (re.compile(r"\bквадрат(?:а|у|ом|е|ы|ов|ам|ами|ах)?\b", re.IGNORECASE), "термин «квадрат»"),
    (re.compile(r"\bоппозици\w*", re.IGNORECASE), "термин «оппозиция»"),
    (re.compile(r"\bтригон\w*", re.IGNORECASE), "термин «тригон»"),
    (re.compile(r"\bтрин(?:а|у|ом|е|ы|ов|ам|ами|ах)?\b", re.IGNORECASE), "термин «трин»"),
    (re.compile(r"\bсекстил\w*", re.IGNORECASE), "термин «секстиль»"),
    (
        re.compile(
            r"\b(?:в\s+)?соединени\w*(?:\s+(?:с|со)\s+(?:Солнц|Лун|Меркури|Венер|Марс|Юпитер|Сатурн|Уран|Нептун|Плутон)\w*)?",
            re.IGNORECASE,
        ),
        "термин «соединение»",
    ),
    (re.compile(r"\bкуспид\w*", re.IGNORECASE), "термин «куспид»"),
    (re.compile(r"\bасцендент\w*", re.IGNORECASE), "термин «асцендент»"),
    (re.compile(r"\bдесцендент\w*", re.IGNORECASE), "термин «десцендент»"),
    (re.compile(r"\bингресси\w*", re.IGNORECASE), "термин «ингрессия»"),
    (re.compile(r"\bстационарн\w*", re.IGNORECASE), "термин «стационарный»"),
    (re.compile(r"\bдиректн\w*", re.IGNORECASE), "термин «директный»"),
    (re.compile(r"\bнатал\w*", re.IGNORECASE), "термин «натал»"),
    (re.compile(r"\bхирон\w*", re.IGNORECASE), "фиктивная точка «Хирон»"),
    (re.compile(r"\bлилит\w*", re.IGNORECASE), "фиктивная точка «Лилит»"),
    (
        re.compile(r"\b(?:северн\w*|южн\w*|лунн\w*)\s+уз(?:ел|ла|лу|лом|ле|лы|лов)\b", re.IGNORECASE),
        "лунные узлы",
    ),
    (re.compile(r"\bУзл(?:а|у|ом|е|ы|ов|ам|ами|ах)\b"), "лунные узлы"),
    (re.compile(r"\b(?:ASC|MC|DSC|IC|МС)\b"), "код угла карты"),
    (
        re.compile(
            r"\b(?:1[0-2]|[1-9])(?:-?[ймг]|-?го|-?му)?\s+дом(?:а|у|ом|е)?\b",
            re.IGNORECASE,
        ),
        "номер астрологического дома",
    ),
    (
        re.compile(
            r"\b(?:перв\w*|втор\w*|трет\w*|четв[её]рт\w*|пят\w*|шест\w*|седьм\w*|"
            r"восьм\w*|девят\w*|десят\w*|одиннадцат\w*|двенадцат\w*)\s+дом(?:а|у|ом|е)?\b",
            re.IGNORECASE,
        ),
        "номер астрологического дома",
    ),
    (re.compile(r"\d+\s*[°′]"), "градусы дуги"),
    (re.compile(r"[☌☍□△✶♈♉♊♋♌♍♎♏♐♑♒♓☉☽☿♀♂♃♄♅♆♇☊☋]"), "астрологический символ"),
    (
        re.compile(
            r"\bв\s+знаке\s+(?:Овн|Тельц|Близнец|Рак|Льв|Дев|Вес|Скорпион|Стрельц|Козерог|Водоле|Рыб)\w*",
            re.IGNORECASE,
        ),
        "упоминание знака зодиака в тексте",
    ),
    (
        re.compile(
            r"\b(?:из|в|во)\s+(?:Овн(?:а|е)|Тельц(?:а|е)|Близнец(?:ов|ах)|Рак(?:а|е)|"
            r"Льв(?:а|е)|Дев(?:ы|е)|Вес(?:ов|ах)|Скорпион(?:а|е)|Стрельц(?:а|е)|"
            r"Козерог(?:а|е)|Водоле(?:я|е)|Рыб(?:ах)?)\b"
        ),
        "знак зодиака в теле текста",
    ),
)

# Слово «ретроградный» разрешено только для Меркурия.
_RETRO_RE = re.compile(r"\bретро(?:градн\w*|-\w+)", re.IGNORECASE)
_MERCURY_NEAR_RE = re.compile(r"\bмеркури\w*", re.IGNORECASE)

# Лёгкий сленг для подсчёта перебора (> MAX_LIGHT_SLANG_MENTIONS на буклет).
_LIGHT_SLANG_RE = re.compile(
    r"(?:\b(?:Солнц\w*|Лун(?:а|ы|е|у|ой|ою)|Меркури\w*|Венер\w*|Марс\w*|"
    r"Юпитер\w*|Сатурн\w*|Уран\w*|Нептун\w*|Плутон\w*)\b|\bсоляр\w*\b)",
    re.IGNORECASE,
)
_CAPITAL_PLANET_OR_SOLAR_RE = re.compile(
    r"(?:\b(?:Солнц\w*|Лун(?:а|ы|е|у|ой|ою)|Меркури\w*|Венер\w*|Марс\w*|"
    r"Юпитер\w*|Сатурн\w*|Уран\w*|Нептун\w*|Плутон\w*)\b|\b[Сс]оляр\w*\b)"
)

_SOLAR_WORD_RE = re.compile(r"\bсоляр\w*", re.IGNORECASE)
_NO_TIME_RE = re.compile(
    r"(?:врем\w+\s+рождени\w*\s+неизвес\w*|неизвестн\w+\s+врем\w+\s+рождени|"
    r"без\s+времени\s+рождени|не\s+зна\w*\s+(?:своего\s+|точного\s+)?времени\s+рождени|"
    r"время\s+рождения\s+не\s+указано)",
    re.IGNORECASE,
)

_FORBIDDEN_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"%"), "знак процента «%»"),
    (re.compile(r"\*\*|__|^\s*#{1,6}\s+", re.MULTILINE), "markdown-разметка"),
    (
        re.compile(
            r"\b(?:смерт\w*|погиб\w*|летальн\w*|онкологи\w*|инфаркт\w*|инсульт\w*|"
            r"самоубий\w*|суицид\w*)\b",
            re.IGNORECASE,
        ),
        "запрещённая тема смерти или тяжёлого диагноза",
    ),
)


@dataclass(frozen=True, slots=True)
class DraftWarning:
    """Замечание автопроверки черновика для админки и compare_models."""

    kind: str  # jargon | slang_excess | no_time_leak | forbidden | layout
    location: str
    quote: str
    message: str


def _iter_text_fields(model: Forecast2027Content) -> Iterator[tuple[str, str]]:
    for idx, line in enumerate(model.cover_hook_lines, 1):
        yield f"cover_hook_lines[{idx}]", line
    for idx, item in enumerate(model.chart_callouts, 1):
        yield f"chart_callouts[{idx}].text", item.text
    for idx, pill in enumerate(model.overview_pills, 1):
        yield f"overview_pills[{idx}].label", pill.label
        yield f"overview_pills[{idx}].dates", pill.dates
        yield f"overview_pills[{idx}].sub", pill.sub
    yield "summary_plain", model.summary_plain

    for idx, card in enumerate(model.themes_cards, 1):
        yield f"themes_cards[{idx}].eyebrow", card.eyebrow
        yield f"themes_cards[{idx}].title", card.title
        yield f"themes_cards[{idx}].body", card.body

    for idx, card in enumerate(model.spheres_cards, 1):
        yield f"spheres_cards[{idx}].eyebrow", card.eyebrow
        yield f"spheres_cards[{idx}].title", card.title
        yield f"spheres_cards[{idx}].body", card.body
        yield f"spheres_cards[{idx}].tip", card.tip

    for group_name, group in (
        ("seasons_p5", model.seasons_p5),
        ("seasons_p6", model.seasons_p6),
        ("seasons_p7", model.seasons_p7),
    ):
        for idx, sc in enumerate(group, 1):
            yield f"{group_name}[{idx}].eyebrow", sc.eyebrow
            yield f"{group_name}[{idx}].title", sc.title
            yield f"{group_name}[{idx}].body", sc.body
            yield f"{group_name}[{idx}].dates_title", sc.dates_title
            for d_idx, d in enumerate(sc.dates, 1):
                yield f"{group_name}[{idx}].dates[{d_idx}].range", d.range
                yield f"{group_name}[{idx}].dates[{d_idx}].desc", d.desc

    for cal_name, cal_items in (
        ("calendar_green", model.calendar_green),
        ("calendar_amber", model.calendar_amber),
        ("calendar_pivots", model.calendar_pivots),
    ):
        for idx, item in enumerate(cal_items, 1):
            yield f"{cal_name}[{idx}].range", item.range
            yield f"{cal_name}[{idx}].title", item.title
            yield f"{cal_name}[{idx}].desc", item.desc

    for idx, rule in enumerate(model.three_rules, 1):
        yield f"three_rules[{idx}].title", rule.title
        yield f"three_rules[{idx}].body", rule.body
    yield "finale_wish", model.finale_wish


def _check_retro_non_mercury(text: str, location: str) -> list[DraftWarning]:
    warnings: list[DraftWarning] = []
    for match in _RETRO_RE.finditer(text):
        snippet = text[max(0, match.start() - 16) : min(len(text), match.end() + 24)]
        if _MERCURY_NEAR_RE.search(snippet):
            continue
        warnings.append(
            DraftWarning(
                kind="jargon",
                location=location,
                quote=match.group(0),
                message="Слово «ретроградный» разрешено только для Меркурия",
            )
        )
    return warnings


def _is_slang_token(match_text: str, full_text: str, start: int) -> bool:
    """Отличает астрологическое упоминание планеты (с заглавной) от бытового «солнце»."""
    if _SOLAR_WORD_RE.match(match_text):
        return True
    # Бытовые «солнце» / «луна» со строчной в середине текста — не сленг.
    if match_text[0].islower():
        return False
    # Если слово стоит в самом начале предложения, «Солнце в июле жарит» оставляем мягко,
    # но обычные названия планет (Юпитер, Сатурн, Марс, Венера...) всегда с заглавной.
    if match_text.lower().startswith("солнц") and start == 0:
        return False
    return bool(_LIGHT_SLANG_RE.match(match_text))


def check_draft(
    content: Forecast2027Content | dict,
    calc: dict | None = None,
    *,
    has_birth_time: bool = True,
    profile_meta: dict | None = None,
) -> list[DraftWarning]:
    """Проверяет готовый черновик на жаргон, перебор сленга, утечки времени и переполнения PDF."""
    model = (
        content
        if isinstance(content, Forecast2027Content)
        else Forecast2027Content.model_validate(content)
    )
    warnings: list[DraftWarning] = []
    slang_count = 0

    if not has_birth_time:
        if len(model.themes_cards) != 2:
            warnings.append(
                DraftWarning(
                    kind="no_time_leak",
                    location="themes_cards",
                    quote=f"len={len(model.themes_cards)}",
                    message="Без времени рождения в themes_cards должно быть ровно 2 карточки",
                )
            )
        for idx, card in enumerate(model.themes_cards, 1):
            if card.requires_birth_time:
                warnings.append(
                    DraftWarning(
                        kind="no_time_leak",
                        location=f"themes_cards[{idx}].requires_birth_time",
                        quote="true",
                        message="Без времени рождения карточка с requires_birth_time=true недопустима",
                    )
                )

    for location, text in _iter_text_fields(model):
        for pattern, label in _JARGON_PATTERNS:
            for m in pattern.finditer(text):
                warnings.append(
                    DraftWarning(
                        kind="jargon",
                        location=location,
                        quote=m.group(0),
                        message=f"Тяжёлый астрологический жаргон: {label}",
                    )
                )
        warnings.extend(_check_retro_non_mercury(text, location))

        for pattern, label in _FORBIDDEN_PATTERNS:
            for m in pattern.finditer(text):
                warnings.append(
                    DraftWarning(
                        kind="forbidden",
                        location=location,
                        quote=m.group(0).strip(),
                        message=f"Запрещённый элемент: {label}",
                    )
                )

        if not has_birth_time:
            for m in _SOLAR_WORD_RE.finditer(text):
                warnings.append(
                    DraftWarning(
                        kind="no_time_leak",
                        location=location,
                        quote=m.group(0),
                        message="Упоминание Соляра при неизвестном времени рождения",
                    )
                )
            for m in _NO_TIME_RE.finditer(text):
                warnings.append(
                    DraftWarning(
                        kind="no_time_leak",
                        location=location,
                        quote=m.group(0),
                        message="Оговорка об отсутствии времени рождения в тексте буклета",
                    )
                )

        for m in _CAPITAL_PLANET_OR_SOLAR_RE.finditer(text):
            if _is_slang_token(m.group(0), text, m.start()):
                slang_count += 1

    if slang_count > MAX_LIGHT_SLANG_MENTIONS:
        warnings.append(
            DraftWarning(
                kind="slang_excess",
                location="весь буклет",
                quote=f"{slang_count} упоминаний",
                message=(
                    f"Слишком много упоминаний планет и Соляра ({slang_count} > "
                    f"{MAX_LIGHT_SLANG_MENTIONS}) — стоит упростить до 5–8 штрихов"
                ),
            )
        )

    meta = {
        "name": "Читатель",
        "birth_date_human": "4 августа 1970",
        "birth_time": "01:00" if has_birth_time else "",
        "has_birth_time": has_birth_time,
        "city": "Москва",
        "sun_sign_label": "Лев",
        "gift_from": None,
        **(profile_meta or {}),
    }
    meta["has_birth_time"] = has_birth_time
    profile = build_profile(model, **meta)
    curve = calc.get("monthly_curve_2027") if calc else None
    for layout_msg in forecast_2027_pdf.check_layout_warnings(profile, curve):
        warnings.append(
            DraftWarning(
                kind="layout",
                location="вёрстка PDF",
                quote="",
                message=layout_msg,
            )
        )

    return warnings
