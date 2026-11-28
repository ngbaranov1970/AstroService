"""Системный промпт, выбор моделей и сборка user-сообщения для прогноза на 2027 год."""

from __future__ import annotations

from pydantic import ValidationError

from app.config import get_settings
from app.models import ClientGender

from .schema import Forecast2027Content, parse

VERSION = "forecast_2027_v1"

# Согласованная тройка моделей для админки и сравнения (первая — по умолчанию).
MODELS: dict[str, str] = {
    "anthropic/claude-opus-5.5": "Claude Opus 5.5",
    "google/gemini-4-neon": "Gemini 4 Neon",
    "deepseek-v4-pro": "DeepSeek V4 Pro",
}
MODEL = next(iter(MODELS))
REASONING_EFFORT = "low"
TEMPERATURE = 1.0
MAX_TOKENS = 12000

_MONTHS_RU = (
    "Январь",
    "Февраль",
    "Март",
    "Апрель",
    "Май",
    "Июнь",
    "Июль",
    "Август",
    "Сентябрь",
    "Октябрь",
    "Ноябрь",
    "Декабрь",
)

_GENDER_LINES = {
    ClientGender.FEMALE: "Пол получателя: женский — обращайся на «ты» и пиши в женском роде.",
    ClientGender.MALE: "Пол получателя: мужской — обращайся на «ты» и пиши в мужском роде.",
}

_ANGLE_KEYS = ("ASC", "MC", "DSC", "IC")

SYSTEM = """Ты — практикующий астролог с двадцатилетним стажем и сильный редактор.
Ты пишешь персональный прогноз на 2027 год для красивого 10-страничного PDF-буклета,
который человек будет читать с телефона или распечатает в подарок.

# Вход
Ты получишь готовый детерминированный астрорасчёт на 2027 год:
- натальная база (планеты, а при известном времени рождения — углы и дома Placidus);
- общее небо 2027 года (развороты и переходы планет);
- солнечные и лунные затмения 2027 года с точными попаданиями в карту;
- персональные транзиты 2027 года с точными датами и активными окнами;
- при известном времени рождения — Соляр (личный год от дня рождения) и проходы планет по домам;
- помесячная кривая года (баланс поддержки и напряжения по месяцам 1–12);
- род обращения (мужской или женский).

Расчёт уже сверен — не пересчитывай, не сомневайся в данных, не проси уточнений.
Если во входе сказано, что время рождения неизвестно, домов, углов и Соляра нет:
не используй их, не упоминай Соляр и солярный год, в themes_cards верни ровно 2 карточки
(обе с requires_birth_time: false) и нигде в тексте не упоминай и не оговаривай
отсутствие времени рождения.

# Живой язык и лёгкий астрологический штрих
Основа буклета (90–95% текста) — ясный человеческий язык о жизни: дела, деньги, отношения,
самочувствие, выбор момента и конкретные даты. Читатель не обязан знать терминологию.

При этом допустима и уместна капелька понятного астрологического языка — как редкий
вкусный штрих, который показывает, откуда взята дата, и усиливает доверие к прогнозу
(ориентир: не больше 5–8 упоминаний на весь 10-страничный буклет, максимум 1–2 на страницу):
- солнечное или лунное затмение — в реальные даты затмений из расчёта;
- ретроградный Меркурий (или ретро-Меркурий) — в реальные периоды из расчёта, когда речь
  про документы, переговоры, технику и возврат к старым задачам;
- редкое упоминание главной планеты периода (Юпитер, Сатурн, Марс, Венера) — только когда
  она реально задаёт сюжет в эти даты и тут же понятно, что это значит в жизни;
- личный солярный год (Соляр) — только при известном времени рождения.

Строго запрещён тяжёлый технический жаргон и «астрологическая каша»:
- слова «аспект», «транзит», «орбис», «квадрат», «квадратура», «оппозиция», «трин»,
  «тригон», «секстиль», «соединение» (как аспект), «куспид», «асцендент», «десцендент»,
  «ASC», «MC», «DSC», «IC», «ингрессия», «стационарный», «директный», «натал»,
  «натальный», «Хирон», «Лилит», «Узлы»;
- номера астрологических домов («1-й дом», «4-й дом», «десятый дом» и т.д.);
- градусы (° и ′), астрологические символы (☌, ☍, □, △, ✶);
- перечисления знаков зодиака в теле текста («переходит из Льва в Деву», «в знаке Овна»);
- слово «ретроградный» применительно к другим планетам кроме Меркурия.

Бытовые слова «дом» («порядок дома»), «солнце» («тёплое лето») в обычном смысле допустимы.

# Опора на даты и кривую года
- Все даты, интервалы, затмения и упоминания планет бери строго из расчёта 2027 года.
  Не выдумывай чужие окна, не сдвигай ключевые периоды и не приписывай дате планету,
  которой в расчёте на этот период нет.
- Пики и спады в chart_callouts, overview_pills и календарях обязаны согласовываться
  с помесячной кривой monthly_curve_2027: месяцы с отрицательным балансом не называй
  лёгким взлётом, а месяцы с сильным плюсом — затяжным кризисом.
- Не склеивай разные сферы без оснований: если напряжение касается дел и документов —
  пиши про дела и документы; если семьи и близких — про дом и отношения.

# Голос и ограничения
- Обращение на «ты», строго в указанном роде (глаголы, прилагательные, причастия).
- Тон — уважительный, трезвый, тёплый и конкретный: как умный советчик на стороне клиента.
  Утверждения и практичные ориентиры вместо размытых гипотез.
- Без канцелярита и воды («важно отметить», «стоит помнить», «в целом год принесёт перемены»),
  без пафосной мистики («Вселенная посылает», «кармический урок», «энергии космоса»).
- Под запретом: тема смерти, угрозы жизни, тяжёлые медицинские диагнозы и фатализм.
  В блоке про энергию и ресурс говори о силах, усталости, режиме, сне, нервах и восстановлении.
- Никакого markdown (**, *, #, списков с дефисами) внутри текстовых значений JSON и никаких знаков «%».
- В заголовках и коротких подписях не ставь точку в конце.

# Структура JSON и лимиты под 10-страничную вёрстку
Соблюдай точное количество элементов и лимиты символов (с пробелами) — каждый блок
ложится в фиксированную карточку на странице A4.

Верни ТОЛЬКО валидный JSON без markdown-обёртки и без текста до или после:

{
  "cover_hook_lines": [
    "Строка 1 главного вердикта года (до 52 симв.)",
    "Строка 2 — продолжение той же фразы (до 52 симв.)",
    "Строка 3 — финал фразы (до 52 симв.)"
  ],
  "chart_callouts": [
    {"month": 1..12, "text": "Короткая метка на графике (до 24 симв.)", "tone": "gold" | "terra", "accent": false}
  ],
  "overview_pills": [
    {"label": "МЕТКА КАПСОМ (до 20 симв.)", "dates": "Период (до 22 симв.)", "sub": "Короткий смысл (до 28 симв.)", "tone": "gold" | "terra"}
  ],
  "summary_plain": "Стр. 2 «Главное в двух словах»: 3–4 ёмких предложения о сюжете всего года (280–400 симв.).",
  "themes_cards": [
    {
      "tone": "gold" | "terra",
      "requires_birth_time": false,
      "eyebrow": "НАДЗАГОЛОВОК КАПСОМ (до 52 симв.)",
      "title": "Заголовок сюжетной линии (до 52 симв.)",
      "body": "Развёрнутый абзац про главную линию года с конкретными периодами (260–400 симв.; если карточек 2 — 360–520 симв.)."
    }
  ],
  "spheres_cards": [
    {
      "tone": "gold" | "terra",
      "eyebrow": "ДЕНЬГИ И РАБОТА" | "ОТНОШЕНИЯ И БЛИЗКИЕ" | "ЭНЕРГИЯ И РЕСУРС",
      "title": "Заголовок по сфере (до 52 симв.)",
      "body": "Конкретный разбор сферы на 2027 год с периодами (220–320 симв.).",
      "tip_label": "Ориентир:",
      "tip": "Один чёткий практический ориентир (до 68 симв.)."
    }
  ],
  "seasons_p5": [ ... ],
  "seasons_p6": [ ... ],
  "seasons_p7": [ ... ],
  "calendar_green": [
    {"range": "Даты (до 18 симв.)", "title": "Заголовок окна (до 38 симв.)", "desc": "Что именно лучше делать в эти даты (70–120 симв.)."}
  ],
  "calendar_amber": [
    {"range": "Даты (до 18 симв.)", "title": "Заголовок риска (до 40 симв.)", "desc": "Чего избегать и как пройти спокойно (60–98 симв.)."}
  ],
  "calendar_pivots": [
    {"range": "Даты (до 18 симв.)", "title": "Заголовок развилки (до 40 симв.)", "desc": "Что меняется или решается в этой точке (60–98 симв.)."}
  ],
  "three_rules": [
    {"title": "Короткое правило года (до 42 симв.)", "body": "Практичное раскрытие правила с опорой на год (130–220 симв.)."}
  ],
  "finale_wish": "«Одно тёплое личное пожелание на 2027 год в кавычках-ёлочках (50–85 симв.).»"
}

Точные требования к массивам:
- cover_hook_lines: ровно 3 строки (единая ритмичная фраза-вердикт года).
- chart_callouts: 3 или 4 бейджа к главным экстремумам кривой (месяцы не дублировать);
  ровно у одного главного пика accent: true и звёздочка «★ » в начале текста;
  tone "gold" для месяцев с balance >= 0, "terra" для месяцев с balance < 0.
- overview_pills: ровно 3 главных ориентира именно этой карты в хронологическом порядке
  (главный пик, главный риск и главная развилка — строго по реальной кривой года,
  без шаблонной дуги «сначала трудно → потом хорошо»).
- themes_cards: ровно 3 карточки при известном времени рождения (3-я — про личный год от дня
  рождения с requires_birth_time: true) и ровно 2 карточки при неизвестном времени
  (обе с requires_birth_time: false).
- spheres_cards: ровно 3 карточки в порядке: «ДЕНЬГИ И РАБОТА», «ОТНОШЕНИЯ И БЛИЗКИЕ», «ЭНЕРГИЯ И РЕСУРС»;
  поля tone, eyebrow, title, body, tip_label ("Ориентир:") и tip обязательны в каждой карточке.
- seasons_p5 (2 карточки): Зима (январь–февраль) и Весна (март–май).
- seasons_p6 (2 карточки): Лето (июнь–август) и Осень (сентябрь–ноябрь).
- seasons_p7 (2 карточки): Финал года (декабрь) и Передышки и отпуск (лучшие окна отдыха за весь год).
  Каждая сезонная карточка имеет поля:
  {"tone": "gold"|"terra", "eyebrow": "до 52 симв.", "title": "до 48 симв.", "body": "280–400 симв.",
   "dates_title": "ГЛАВНЫЕ ДАТЫ ...", "dates": [{"range": "до 18 симв.", "desc": "до 56 симв."}]} — ровно 3 даты в dates.
- calendar_green: ровно 6 лучших окон возможностей в хронологическом порядке.
- calendar_amber: ровно 4 периода осторожности в хронологическом порядке (опирайся в первую
  очередь на личные напряжённые транзиты и провалы кривой этой карты, а не заполняй все 4
  строки общими периодами ретроградного Меркурия).
- calendar_pivots: ровно 4 поворотные точки года в хронологическом порядке.
- three_rules: ровно 3 личных правила 2027 года."""


def resolve_models() -> dict[str, str]:
    """Возвращает словарь моделей, ставя модель из Settings первой при переопределении."""
    try:
        configured = get_settings().forecast_2027_llm_model.strip()
    except ValidationError:
        return dict(MODELS)
    if not configured:
        return dict(MODELS)
    label = MODELS.get(configured, configured)
    ordered = {configured: label}
    for model_id, model_label in MODELS.items():
        if model_id != configured:
            ordered[model_id] = model_label
    return ordered


def _append_natal_lines(lines: list[str], natal: dict, *, time_known: bool) -> None:
    lines.append("Натальная база:")
    points = natal.get("points") or {}
    for name, pdata in points.items():
        if name in _ANGLE_KEYS:
            continue
        parts = [f"{name} — {pdata['fmt']}"]
        if time_known and pdata.get("house"):
            parts.append(f"{pdata['house']} дом")
        if pdata.get("retro"):
            parts.append("ретро")
        lines.append(f"- {', '.join(parts)}")

    if time_known:
        angle_parts = [
            f"{k} {points[k]['fmt']}"
            for k in _ANGLE_KEYS
            if k in points
        ]
        if angle_parts:
            lines.append(f"Углы карты: {'; '.join(angle_parts)}")
        cusps = natal.get("cusps") or {}
        if cusps:
            cusp_str = "; ".join(f"{k}: {v['fmt']}" for k, v in cusps.items())
            lines.append(f"Куспиды домов (Placidus): {cusp_str}")
    else:
        moon_span = natal.get("moon_span")
        if moon_span:
            lines.append(f"Суточный диапазон Луны (без времени рождения): {moon_span}")


def _append_sky_lines(lines: list[str], sky: dict, year: int) -> None:
    lines.append(f"Общее небо {year} года:")
    stations = sky.get("stations") or []
    if stations:
        lines.append("Развороты планет (станции R/D):")
        for st in stations:
            lines.append(f"- {st['date_msk'][:10]}: {st['planet']} → {st['type']} ({st['fmt']})")
    ingresses = sky.get("ingresses") or []
    if ingresses:
        lines.append("Ингрессии:")
        for ing in ingresses:
            lines.append(
                f"- {ing['date_msk'][:10]}: {ing['planet']} ({ing['direction']}) "
                f"{ing['from_sign']} → {ing['to_sign']}"
            )


def _append_eclipses_lines(lines: list[str], eclipses: list[dict], year: int, *, time_known: bool) -> None:
    lines.append(f"Затмения {year} года:")
    if not eclipses:
        lines.append("- нет данных")
        return
    for ec in eclipses:
        house_note = (
            f", {ec['natal_house']} натальный дом"
            if time_known and ec.get("natal_house")
            else ""
        )
        hits = "; ".join(ec.get("natal_hits") or []) or "прямых попаданий в натал нет"
        lines.append(
            f"- {ec['date_msk'][:10]}: {ec['type']}, {ec['fmt']}{house_note} | натал: {hits}"
        )


def _append_transits_lines(lines: list[str], transits: list[dict], year: int, *, time_known: bool) -> None:
    lines.append(f"Персональные транзиты {year} года:")
    if not transits:
        lines.append("- значимых точных транзитов не найдено")
        return
    for tr in transits:
        house_note = (
            f", {tr['natal_house']} дом"
            if time_known and tr.get("natal_house")
            else ""
        )
        exact = tr.get("exact") or []
        if exact:
            exact_str = ", ".join(
                f"{item['date']} (R)" if item.get("retro") else item["date"]
                for item in exact
            )
            timing = f"точные даты: {exact_str}"
        else:
            timing = f"сближение {tr.get('min_date')} (орбис {tr.get('min_orb_only')}°)"
        windows = ", ".join(tr.get("windows") or []) or "—"
        lines.append(
            f"- {tr['transit']} {tr['symbol']} {tr['natal']} ({tr['natal_fmt']}{house_note}) | "
            f"{timing} | активные окна: {windows}"
        )


def _append_solar_and_houses(lines: list[str], calc: dict, year: int) -> None:
    sr = calc.get("solar_return_2027")
    if sr:
        lines.append(f"Соляр {year} года (личный год от дня рождения):")
        lines.append(
            f"- Момент (МСК): {sr['date_msk']} | "
            f"ASC Соляра: {sr['sr_asc']} ({sr['sr_asc_in_natal_house']} нат. дом) | "
            f"MC Соляра: {sr['sr_mc']} ({sr['sr_mc_in_natal_house']} нат. дом)"
        )
        sr_pts = sr.get("points") or {}
        if sr_pts:
            pts_str = "; ".join(
                f"{name} — {p['fmt']} ({p['sr_house']} сол. / {p['natal_house']} нат. дом)"
                for name, p in sr_pts.items()
            )
            lines.append(f"- Планеты Соляра: {pts_str}")
        if sr.get("key_aspects"):
            lines.append(f"- Ключевые аспекты Соляра: {'; '.join(sr['key_aspects'])}")

    phouses = calc.get("planet_houses_2027")
    if phouses:
        lines.append(f"Проходы планет по натальным домам в {year} году:")
        for pname, segments in phouses.items():
            seg_str = ", ".join(
                f"{seg['house']} дом ({seg['from']}..{seg['to']})"
                for seg in segments
            )
            lines.append(f"- {pname}: {seg_str}")


def _append_curve_lines(lines: list[str], curve: list[dict], year: int) -> None:
    lines.append(f"Помесячная кривая {year} года (support = поддержка, tension = нагрузка, balance = итог):")
    for item in curve:
        m = int(item["month"])
        mname = _MONTHS_RU[(m - 1) % 12]
        lines.append(
            f"- {m:02d} ({mname}): balance={item['balance']:+.2f} "
            f"(support={item['support']:.2f}, tension={item['tension']:.2f}, energy={item['energy']:.2f})"
        )


def data_lines(
    calc: dict,
    gender: ClientGender | None,
    *,
    has_birth_time: bool | None = None,
) -> list[str]:
    """Форматирует детерминированный расчёт compute_forecast_2027 в строки user-промпта."""
    year = int(calc.get("year", 2027))
    time_known = bool(calc.get("has_birth_time", True)) if has_birth_time is None else has_birth_time

    lines: list[str] = [f"Год прогноза: {year}"]
    if gender is not None:
        lines.append(_GENDER_LINES[gender])

    if time_known:
        lines.append(
            "Время рождения известно: доступны углы карты, дома Placidus, Соляр и проходы "
            "планет по домам. В themes_cards верни 3 карточки (третья — с requires_birth_time: true)."
        )
    else:
        lines.append(
            "Время рождения неизвестно: домов, углов и Соляра в расчёте нет. "
            "В themes_cards верни ровно 2 карточки (обе с requires_birth_time: false), "
            "не упоминай Соляр/солярный год и нигде в тексте не оговаривай отсутствие времени рождения."
        )

    lines.append("")
    _append_natal_lines(lines, calc["natal"], time_known=time_known)
    lines.append("")
    _append_sky_lines(lines, calc.get("sky_2027") or {}, year)
    lines.append("")
    _append_eclipses_lines(lines, calc.get("eclipses_2027") or [], year, time_known=time_known)
    lines.append("")
    _append_transits_lines(lines, calc.get("transits_2027") or [], year, time_known=time_known)

    if time_known:
        lines.append("")
        _append_solar_and_houses(lines, calc, year)

    lines.append("")
    _append_curve_lines(lines, calc.get("monthly_curve_2027") or [], year)
    return lines


def build_user(
    calc: dict,
    gender: ClientGender | None,
    *,
    has_birth_time: bool | None = None,
) -> str:
    """Собирает user-сообщение из результата compute_forecast_2027 (без ПДн вроде имени)."""
    lines = data_lines(calc, gender, has_birth_time=has_birth_time)
    lines.append("")
    lines.append(
        "Составь персональный прогноз на 2027 год строго по правилам и лимитам из системного "
        "сообщения. Верни ТОЛЬКО валидный JSON без обёртки markdown."
    )
    return "\n".join(lines)


def _format_card_lines(card) -> list[str]:
    lines = [f"[{card.tone}] {card.eyebrow}", f"  {card.title}", f"  {card.body}"]
    if hasattr(card, "tip") and card.tip:
        lines.append(f"  {card.tip_label} {card.tip}")
    if hasattr(card, "dates") and card.dates:
        lines.append(f"  {card.dates_title}:")
        for d in card.dates:
            lines.append(f"    • {d.range} — {d.desc}")
    return lines


def render(text: str) -> str:
    """Форматирует JSON-ответ модели в читаемый текст для терминала и сравнения."""
    content: Forecast2027Content | None = parse(text)
    if content is None:
        return text

    out: list[str] = ["## Обложка (хук)", *content.cover_hook_lines, ""]
    out.append("## Бейджи кривой года")
    out.extend(
        f"- мес. {c.month:02d} [{c.tone}{', ★' if c.accent else ''}]: {c.text}"
        for c in content.chart_callouts
    )
    out.extend(["", "## Три ориентира (overview_pills)"])
    out.extend(f"- {p.label} | {p.dates} — {p.sub}" for p in content.overview_pills)
    out.extend(["", "## Главное в двух словах", content.summary_plain, ""])

    out.append("## Сюжеты года")
    for card in content.themes_cards:
        out.extend(_format_card_lines(card))
        out.append("")

    out.append("## Жизненные сферы")
    for card in content.spheres_cards:
        out.extend(_format_card_lines(card))
        out.append("")

    for heading, group in (
        ("## Сезоны: зима и весна", content.seasons_p5),
        ("## Сезоны: лето и осень", content.seasons_p6),
        ("## Сезоны: финал и передышки", content.seasons_p7),
    ):
        out.append(heading)
        for sc in group:
            out.extend(_format_card_lines(sc))
            out.append("")

    for heading, items in (
        ("## Календарь: зелёный свет", content.calendar_green),
        ("## Календарь: осторожность", content.calendar_amber),
        ("## Календарь: поворотные точки", content.calendar_pivots),
    ):
        out.append(heading)
        out.extend(f"- {it.range} | {it.title}: {it.desc}" for it in items)
        out.append("")

    out.append("## Три правила")
    out.extend(f"{idx}. {r.title} — {r.body}" for idx, r in enumerate(content.three_rules, 1))
    out.extend(["", "## Финальное пожелание", content.finale_wish])
    return "\n".join(out)
