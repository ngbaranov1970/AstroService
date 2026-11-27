"""Общие константы и низкоуровневые эфемеридные утилиты для прогноза 2027.

Изолирует прямые вызовы pyswisseph, угловую арифметику, поиск корней бисекцией
и форматирование долгот от расчётных модулей прогноза.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import swisseph as swe

MSK = ZoneInfo("Europe/Moscow")

# Считаем по встроенным рядам Moshier: файлов .se1 в проекте нет, явный флаг
# исключает молчаливый фолбэк swisseph (см. astro_core/transits.py).
FLAGS = swe.FLG_MOSEPH | swe.FLG_SPEED

SIGNS = (
    "Овен",
    "Телец",
    "Близнецы",
    "Рак",
    "Лев",
    "Дева",
    "Весы",
    "Скорпион",
    "Стрелец",
    "Козерог",
    "Водолей",
    "Рыбы",
)

NATAL_PLANETS = (
    (swe.SUN, "Солнце"),
    (swe.MOON, "Луна"),
    (swe.MERCURY, "Меркурий"),
    (swe.VENUS, "Венера"),
    (swe.MARS, "Марс"),
    (swe.JUPITER, "Юпитер"),
    (swe.SATURN, "Сатурн"),
    (swe.URANUS, "Уран"),
    (swe.NEPTUNE, "Нептун"),
    (swe.PLUTO, "Плутон"),
    (swe.TRUE_NODE, "Сев. узел"),
)

TRANSIT_SLOW = (
    (swe.JUPITER, "Юпитер"),
    (swe.SATURN, "Сатурн"),
    (swe.URANUS, "Уран"),
    (swe.NEPTUNE, "Нептун"),
    (swe.PLUTO, "Плутон"),
)

ASPECTS = (
    (0, "соединение", "☌", "conj"),
    (60, "секстиль", "⚹", "harm"),
    (90, "квадрат", "□", "hard"),
    (120, "трин", "△", "harm"),
    (180, "оппозиция", "☍", "hard"),
)

TARGETS_WITH_TIME = (
    "Солнце",
    "Луна",
    "Меркурий",
    "Венера",
    "Марс",
    "Юпитер",
    "Сатурн",
    "Уран",
    "Нептун",
    "Плутон",
    "Сев. узел",
    "ASC",
    "MC",
)

# Без времени рождения убираем углы и Луну: за сутки она проходит до 13°, и
# точные даты медленных аспектов к полуденной Луне были бы ложными.
TARGETS_NO_TIME = (
    "Солнце",
    "Меркурий",
    "Венера",
    "Марс",
    "Юпитер",
    "Сатурн",
    "Уран",
    "Нептун",
    "Плутон",
    "Сев. узел",
)

PERSONAL_WITH_TIME = frozenset({"Солнце", "Луна", "Меркурий", "Венера", "Марс", "ASC", "MC"})
PERSONAL_NO_TIME = frozenset({"Солнце", "Меркурий", "Венера", "Марс"})


def dt_to_jd(dt: datetime) -> float:
    """Переводит aware datetime в Julian Day (UT)."""
    u = dt.astimezone(UTC)
    hours = u.hour + u.minute / 60.0 + (u.second + u.microsecond / 1_000_000.0) / 3600.0
    return swe.julday(u.year, u.month, u.day, hours, swe.GREG_CAL)


def jd_to_msk(jd: float) -> datetime:
    """Переводит Julian Day (UT) в московское время, округлённое до секунды."""
    y, m, d, h = swe.revjul(jd, swe.GREG_CAL)
    sec_total = round(h * 3600)
    base = datetime(y, m, d, tzinfo=UTC) + timedelta(seconds=sec_total)
    return base.astimezone(MSK)


def fmt_lon(lon: float) -> str:
    """Форматирует эклиптическую долготу в строку вида «12°34′ Лев»."""
    lon = lon % 360.0
    sign_idx = int(lon // 30)
    in_sign = lon % 30
    deg = int(in_sign)
    minutes = int((in_sign - deg) * 60)
    return f"{deg:02d}°{minutes:02d}′ {SIGNS[sign_idx]}"


def ang_diff(a: float, b: float) -> float:
    """Кратчайший знаковый угол (a - b) в диапазоне (-180, 180]."""
    return (a - b + 180.0) % 360.0 - 180.0


def abs_ang_diff(a: float, b: float) -> float:
    """Кратчайшее абсолютное угловое расстояние между двумя долготами."""
    return abs(ang_diff(a, b))


def get_house(plon: float, cusps: list[float]) -> int:
    """Возвращает номер дома (1..12) для долготы plon по списку куспидов."""
    plon = plon % 360.0
    for i in range(12):
        c1 = cusps[i] % 360.0
        c2 = cusps[(i + 1) % 12] % 360.0
        if c1 < c2:
            if c1 <= plon < c2:
                return i + 1
        elif plon >= c1 or plon < c2:
            return i + 1
    return 0


def planet_lon_speed(jd: float, pid: int) -> tuple[float, float]:
    """Возвращает (долгота 0..360, суточная скорость) тела pid на момент jd."""
    res, _ = swe.calc_ut(jd, pid, FLAGS)
    return res[0] % 360.0, res[3]


def bisect_root(fn: Callable[[float], float], t1: float, t2: float, iters: int = 30) -> float:
    """Уточняет корень непрерывной функции на отрезке [t1, t2] методом бисекции."""
    f1 = fn(t1)
    for _ in range(iters):
        tm = 0.5 * (t1 + t2)
        fm = fn(tm)
        if (f1 <= 0 and fm <= 0) or (f1 >= 0 and fm >= 0):
            t1, f1 = tm, fm
        else:
            t2 = tm
    return 0.5 * (t1 + t2)
