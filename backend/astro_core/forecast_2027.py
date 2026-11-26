"""Детерминированный астрорасчёт для продукта «Личный прогноз на 2027 год».

Чистое ядро на pyswisseph без зависимостей от БД, FastAPI и VK: на вход —
локальное время рождения, координаты, IANA-таймзона и флаг наличия времени
рождения; на выход — единый dict для LLM-промпта и генератора PDF.

Работает в двух режимах:
- has_birth_time=True: полный расчёт с домами Placidus, углами (ASC/MC/DSC/IC),
  Соляром на год прогноза и проходами планет по натальным домам.
- has_birth_time=False: время нормализуется к 12:00 местных суток; дома, углы,
  Соляр и ложные точные транзиты к Луне исключаются, добавляется moon_span.
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

import swisseph as swe

from astro_core.personal import moon_span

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

_TARGETS_WITH_TIME = (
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
_TARGETS_NO_TIME = (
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

_PERSONAL_WITH_TIME = frozenset({"Солнце", "Луна", "Меркурий", "Венера", "Марс", "ASC", "MC"})
_PERSONAL_NO_TIME = frozenset({"Солнце", "Меркурий", "Венера", "Марс"})

_CURVE_WEIGHTS = {
    swe.JUPITER: 2.5,
    swe.SATURN: 2.8,
    swe.URANUS: 2.2,
    swe.NEPTUNE: 1.8,
    swe.PLUTO: 2.4,
    swe.MARS: 1.6,
}


def _dt_to_jd(dt: datetime) -> float:
    """Переводит aware datetime в Julian Day (UT)."""
    u = dt.astimezone(UTC)
    hours = u.hour + u.minute / 60.0 + (u.second + u.microsecond / 1_000_000.0) / 3600.0
    return swe.julday(u.year, u.month, u.day, hours, swe.GREG_CAL)


def _jd_to_msk(jd: float) -> datetime:
    """Переводит Julian Day (UT) в московское время, округлённое до секунды."""
    y, m, d, h = swe.revjul(jd, swe.GREG_CAL)
    sec_total = round(h * 3600)
    base = datetime(y, m, d, tzinfo=UTC) + timedelta(seconds=sec_total)
    return base.astimezone(MSK)


def _fmt_lon(lon: float) -> str:
    lon = lon % 360.0
    sign_idx = int(lon // 30)
    in_sign = lon % 30
    deg = int(in_sign)
    minutes = int((in_sign - deg) * 60)
    return f"{deg:02d}°{minutes:02d}′ {SIGNS[sign_idx]}"


def _ang_diff(a: float, b: float) -> float:
    """Кратчайший знаковый угол (a - b) в диапазоне (-180, 180]."""
    return (a - b + 180.0) % 360.0 - 180.0


def _abs_ang_diff(a: float, b: float) -> float:
    return abs(_ang_diff(a, b))


def _get_house(plon: float, cusps: list[float]) -> int:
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


def _planet_lon_speed(jd: float, pid: int) -> tuple[float, float]:
    res, _ = swe.calc_ut(jd, pid, FLAGS)
    return res[0] % 360.0, res[3]


def _bisect_root(fn: Callable[[float], float], t1: float, t2: float, iters: int = 30) -> float:
    f1 = fn(t1)
    for _ in range(iters):
        tm = 0.5 * (t1 + t2)
        fm = fn(tm)
        if (f1 <= 0 and fm <= 0) or (f1 >= 0 and fm >= 0):
            t1, f1 = tm, fm
        else:
            t2 = tm
    return 0.5 * (t1 + t2)


def _normalize_birth_local(birth_local: datetime, tz: str, *, has_birth_time: bool) -> datetime:
    """Привязывает момент рождения к исторической IANA-зоне; без времени — 12:00."""
    zone = ZoneInfo(tz)
    local_dt = (
        birth_local.astimezone(zone)
        if birth_local.tzinfo is not None
        else birth_local.replace(tzinfo=zone)
    )
    if not has_birth_time:
        local_dt = local_dt.replace(hour=12, minute=0, second=0, microsecond=0)
    return local_dt


def calc_natal(
    birth_local: datetime,
    lat: float,
    lon: float,
    tz: str,
    *,
    city: str = "",
    has_birth_time: bool = True,
) -> dict:
    """Считает натальную базу для прогноза.

    При has_birth_time=False дома и углы не вычисляются (cusps=None),
    а вместо точного положения Луны добавляется её диапазон за сутки (moon_span).
    """
    local_dt = _normalize_birth_local(birth_local, tz, has_birth_time=has_birth_time)
    birth_utc = local_dt.astimezone(UTC)
    birth_msk = birth_utc.astimezone(MSK)
    jd = _dt_to_jd(birth_utc)

    cusps_dict: dict[str, dict] | None = None
    cusps_list: list[float] | None = None
    angles: list[tuple[str, float]] = []

    if has_birth_time:
        cusps_t, ascmc = swe.houses(jd, lat, lon, b"P")
        cusps_list = [c % 360.0 for c in cusps_t]
        cusps_dict = {
            f"H{i + 1}": {"lon": round(c, 4), "fmt": _fmt_lon(c)}
            for i, c in enumerate(cusps_list)
        }
        asc = ascmc[0] % 360.0
        mc = ascmc[1] % 360.0
        angles = [
            ("ASC", asc),
            ("MC", mc),
            ("DSC", (asc + 180.0) % 360.0),
            ("IC", (mc + 180.0) % 360.0),
        ]

    points: dict[str, dict] = {}
    for pid, name in NATAL_PLANETS:
        plon, spd = _planet_lon_speed(jd, pid)
        points[name] = {
            "lon": round(plon, 4),
            "fmt": _fmt_lon(plon),
            "sign": SIGNS[int(plon // 30)],
            "deg": round(plon % 30, 2),
            "speed": round(spd, 4),
            "retro": spd < 0,
            "house": _get_house(plon, cusps_list) if cusps_list is not None else None,
        }
    for name, val in angles:
        points[name] = {
            "lon": round(val, 4),
            "fmt": _fmt_lon(val),
            "sign": SIGNS[int(val // 30)],
            "deg": round(val % 30, 2),
            "house": None,
        }

    return {
        "birth_local": local_dt.replace(tzinfo=None).isoformat(),
        "birth_msk": birth_msk.strftime("%d.%m.%Y %H:%M"),
        "birth_utc": birth_utc.strftime("%d.%m.%Y %H:%M"),
        "tz": tz,
        "has_birth_time": has_birth_time,
        "city": city,
        "lat": lat,
        "lon": lon,
        "jd": jd,
        "cusps": cusps_dict,
        "cusps_list": cusps_list,
        "points": points,
        "moon_span": None if has_birth_time else moon_span(local_dt.date(), tz),
    }


@lru_cache(maxsize=8)
def _stations_and_ingresses_cached(year: int) -> dict:
    """Станции R/D и ингрессии года (не зависят от клиента, кешируются по году)."""
    jd_start = swe.julday(year, 1, 1, 0.0, swe.GREG_CAL) - 5.0
    jd_end = swe.julday(year, 12, 31, 24.0, swe.GREG_CAL) + 5.0
    stations: list[dict] = []
    ingresses: list[dict] = []

    check_planets = (
        (swe.MERCURY, "Меркурий"),
        (swe.VENUS, "Венера"),
        (swe.MARS, "Марс"),
        (swe.JUPITER, "Юпитер"),
        (swe.SATURN, "Сатурн"),
        (swe.URANUS, "Уран"),
        (swe.NEPTUNE, "Нептун"),
        (swe.PLUTO, "Плутон"),
    )
    ingress_pids = {swe.MARS, swe.JUPITER, swe.SATURN, swe.URANUS, swe.NEPTUNE, swe.PLUTO}

    for pid, name in check_planets:
        t = jd_start
        step = 0.5 if pid in (swe.MERCURY, swe.VENUS, swe.MARS) else 1.0
        prev_lon, prev_spd = _planet_lon_speed(t, pid)
        prev_sign = int(prev_lon // 30)
        while t < jd_end:
            tn = t + step
            lon, spd = _planet_lon_speed(tn, pid)
            sign = int(lon // 30)
            if prev_spd * spd < 0:
                ts = _bisect_root(lambda x, _p=pid: _planet_lon_speed(x, _p)[1], t, tn)
                slon, _ = _planet_lon_speed(ts, pid)
                dt_msk = _jd_to_msk(ts)
                if dt_msk.year == year:
                    stations.append(
                        {
                            "planet": name,
                            "type": "R" if prev_spd > 0 else "D",
                            "date_msk": dt_msk.strftime("%Y-%m-%d %H:%M"),
                            "lon": round(slon, 3),
                            "fmt": _fmt_lon(slon),
                        }
                    )
            if sign != prev_sign and pid in ingress_pids:
                if (sign - prev_sign) % 12 == 1:
                    boundary = (sign * 30.0) % 360.0
                    direction = "прямой"
                else:
                    boundary = (prev_sign * 30.0) % 360.0
                    direction = "ретро"
                ti = _bisect_root(
                    lambda x, _p=pid, _b=boundary: _ang_diff(_planet_lon_speed(x, _p)[0], _b),
                    t,
                    tn,
                )
                dt_msk = _jd_to_msk(ti)
                if dt_msk.year == year:
                    ingresses.append(
                        {
                            "planet": name,
                            "from_sign": SIGNS[prev_sign],
                            "to_sign": SIGNS[sign],
                            "direction": direction,
                            "date_msk": dt_msk.strftime("%Y-%m-%d %H:%M"),
                        }
                    )
            prev_lon, prev_spd, prev_sign = lon, spd, sign
            t = tn

    t = jd_start
    prev_lon, _ = _planet_lon_speed(t, swe.MEAN_NODE)
    prev_sign = int(prev_lon // 30)
    while t < jd_end:
        tn = t + 1.0
        lon, _ = _planet_lon_speed(tn, swe.MEAN_NODE)
        sign = int(lon // 30)
        if sign != prev_sign:
            boundary = (prev_sign * 30.0) % 360.0
            ti = _bisect_root(
                lambda x, _b=boundary: _ang_diff(_planet_lon_speed(x, swe.MEAN_NODE)[0], _b),
                t,
                tn,
            )
            dt_msk = _jd_to_msk(ti)
            if dt_msk.year == year:
                ingresses.append(
                    {
                        "planet": "Сев. узел (средн.)",
                        "from_sign": SIGNS[prev_sign],
                        "to_sign": SIGNS[sign],
                        "direction": "ретро",
                        "date_msk": dt_msk.strftime("%Y-%m-%d %H:%M"),
                    }
                )
        prev_lon, prev_sign = lon, sign
        t = tn

    stations.sort(key=lambda x: x["date_msk"])
    ingresses.sort(key=lambda x: x["date_msk"])
    return {"stations": stations, "ingresses": ingresses}


def calc_stations_and_ingresses(year: int = 2027) -> dict:
    """Возвращает станции R/D и ингрессии года (безопасная копия из кеша)."""
    return copy.deepcopy(_stations_and_ingresses_cached(year))


def calc_eclipses(natal: dict, year: int = 2027, *, has_birth_time: bool = True) -> list[dict]:
    """Солнечные и лунные затмения года с попаданиями в натал (и дома при известном времени)."""
    eclipses: list[dict] = []
    jd_start = swe.julday(year, 1, 1, 0.0, swe.GREG_CAL)
    jd_end = swe.julday(year, 12, 31, 24.0, swe.GREG_CAL)
    cusps = natal["cusps_list"] if has_birth_time else None

    # Без времени рождения исключаем Луну: её градус за сутки гуляет на ±6.5°,
    # что шире орба затмения 3.5°.
    natal_points = {
        name: data
        for name, data in natal["points"].items()
        if has_birth_time or name != "Луна"
    }

    t = jd_start
    while t < jd_end:
        retflag, tret = swe.sol_eclipse_when_glob(t, FLAGS)
        t_max = tret[0]
        if t_max > jd_end:
            break
        slon, _ = _planet_lon_speed(t_max, swe.SUN)
        etype = "Солнечное"
        if retflag & swe.ECL_TOTAL:
            etype += " (полное)"
        elif retflag & swe.ECL_ANNULAR:
            etype += " (кольцеобразное)"
        elif retflag & swe.ECL_PARTIAL:
            etype += " (частное)"
        elif retflag & swe.ECL_ANNULAR_TOTAL:
            etype += " (гибридное)"
        hits = []
        for nname, ndata in natal_points.items():
            for ang, _, sym, _ in ASPECTS:
                orb = abs(_abs_ang_diff(slon, ndata["lon"]) - ang)
                if orb <= 3.5:
                    hits.append(f"{sym} нат. {nname} ({ndata['fmt']}, орбис {orb:.1f}°)")
        eclipses.append(
            {
                "date_msk": _jd_to_msk(t_max).strftime("%Y-%m-%d %H:%M"),
                "type": etype,
                "lon": round(slon, 3),
                "fmt": _fmt_lon(slon),
                "natal_house": _get_house(slon, cusps) if cusps is not None else None,
                "natal_hits": hits,
            }
        )
        t = t_max + 20.0

    t = jd_start
    while t < jd_end:
        retflag, tret = swe.lun_eclipse_when(t, FLAGS)
        t_max = tret[0]
        if t_max > jd_end:
            break
        mlon, _ = _planet_lon_speed(t_max, swe.MOON)
        slon, _ = _planet_lon_speed(t_max, swe.SUN)
        etype = "Лунное"
        if retflag & swe.ECL_TOTAL:
            etype += " (полное)"
        elif retflag & swe.ECL_PARTIAL:
            etype += " (частное)"
        elif retflag & swe.ECL_PENUMBRAL:
            etype += " (полутеневое)"
        hits = []
        for nname, ndata in natal_points.items():
            for ang, _, sym, _ in ASPECTS:
                orb = abs(_abs_ang_diff(mlon, ndata["lon"]) - ang)
                if orb <= 3.5:
                    hits.append(f"Луна {sym} нат. {nname} ({ndata['fmt']}, орбис {orb:.1f}°)")
        eclipses.append(
            {
                "date_msk": _jd_to_msk(t_max).strftime("%Y-%m-%d %H:%M"),
                "type": etype,
                "lon": round(mlon, 3),
                "fmt": f"Луна {_fmt_lon(mlon)} / Солнце {_fmt_lon(slon)}",
                "natal_house": _get_house(mlon, cusps) if cusps is not None else None,
                "natal_hits": hits,
            }
        )
        t = t_max + 20.0

    eclipses.sort(key=lambda x: x["date_msk"])
    return eclipses


def calc_transits(natal: dict, year: int = 2027, *, has_birth_time: bool = True) -> list[dict]:
    """Точные даты и активные окна транзитов медленных планет и Марса за год."""
    jd_start = swe.julday(year, 1, 1, 0.0, swe.GREG_CAL)
    jd_end = swe.julday(year, 12, 31, 24.0, swe.GREG_CAL)
    target_names = _TARGETS_WITH_TIME if has_birth_time else _TARGETS_NO_TIME
    mars_personal = _PERSONAL_WITH_TIME if has_birth_time else _PERSONAL_NO_TIME

    results: list[dict] = []
    check = (*TRANSIT_SLOW, (swe.MARS, "Марс"))

    for pid, tname in check:
        orb_window = 2.0 if pid != swe.MARS else 1.5
        step = 1.0 if pid != swe.MARS else 0.5

        # Считаем сетку долгот один раз на транзитную планету, а не на каждую
        # пару (натальная точка × аспект) — ускоряет расчёт на два порядка.
        grid_t: list[float] = []
        grid_lon: list[float] = []
        grid_day: list[str] = []
        t = jd_start
        while t <= jd_end:
            tlon, _ = _planet_lon_speed(t, pid)
            grid_t.append(t)
            grid_lon.append(tlon)
            grid_day.append(_jd_to_msk(t).strftime("%Y-%m-%d"))
            t += step

        n_steps = len(grid_t)
        for nname in target_names:
            nlon = natal["points"][nname]["lon"]
            for ang, aname, sym, polarity in ASPECTS:
                in_orb_days = [
                    grid_day[i]
                    for i in range(n_steps)
                    if abs(_abs_ang_diff(grid_lon[i], nlon) - ang) <= orb_window
                ]

                exact_dates: list[dict] = []
                targets = [(nlon + ang) % 360.0]
                if ang not in (0, 180):
                    targets.append((nlon - ang) % 360.0)
                for targ in targets:
                    p_diff = _ang_diff(grid_lon[0], targ)
                    for i in range(n_steps - 1):
                        c_diff = _ang_diff(grid_lon[i + 1], targ)
                        if abs(p_diff) < 30.0 and abs(c_diff) < 30.0 and p_diff * c_diff <= 0:
                            te = _bisect_root(
                                lambda x, _p=pid, _tg=targ: _ang_diff(
                                    _planet_lon_speed(x, _p)[0], _tg
                                ),
                                grid_t[i],
                                grid_t[i + 1],
                            )
                            _, tspd = _planet_lon_speed(te, pid)
                            exact_dates.append(
                                {
                                    "date": _jd_to_msk(te).strftime("%Y-%m-%d"),
                                    "retro": tspd < 0,
                                }
                            )
                        p_diff = c_diff

                # Для медленных планет ловим также тесные сближения без точного хита (орб ≤ 1°).
                min_orb = 999.0
                min_date: str | None = None
                if not exact_dates and pid != swe.MARS:
                    for i in range(0, n_steps, 2):
                        o = abs(_abs_ang_diff(grid_lon[i], nlon) - ang)
                        if o < min_orb:
                            min_orb = o
                            min_date = grid_day[i]

                if not (exact_dates or min_orb <= 1.0):
                    continue

                seen: set[str] = set()
                uniq_exact: list[dict] = []
                for ed in sorted(exact_dates, key=lambda x: x["date"]):
                    if ed["date"] not in seen:
                        seen.add(ed["date"])
                        uniq_exact.append(ed)

                uniq_days = sorted(set(in_orb_days))
                ranges: list[str] = []
                if uniq_days:
                    s_day = p_day = uniq_days[0]
                    for d_str in uniq_days[1:]:
                        d_cur = date.fromisoformat(d_str)
                        d_prv = date.fromisoformat(p_day)
                        if (d_cur - d_prv).days <= 3:
                            p_day = d_str
                        else:
                            ranges.append(f"{s_day}..{p_day}")
                            s_day = p_day = d_str
                    ranges.append(f"{s_day}..{p_day}")

                if pid == swe.MARS:
                    is_personal = nname in mars_personal
                    is_loop = len(uniq_exact) >= 2 or any(ed["retro"] for ed in uniq_exact)
                    if not (is_personal or is_loop):
                        continue

                results.append(
                    {
                        "transit": tname,
                        "aspect": aname,
                        "symbol": sym,
                        "polarity": polarity,
                        "natal": nname,
                        "natal_fmt": natal["points"][nname]["fmt"],
                        "natal_house": natal["points"][nname]["house"],
                        "exact": uniq_exact,
                        "min_orb_only": round(min_orb, 2) if not uniq_exact else 0.0,
                        "min_date": min_date if not uniq_exact else None,
                        "windows": ranges,
                    }
                )

    fallback_end = f"{year}-12-31"

    def sort_key(item: dict) -> str:
        if item["exact"]:
            return item["exact"][0]["date"]
        return item["min_date"] or fallback_end

    results.sort(key=sort_key)
    return results


def calc_solar_return(
    natal: dict,
    birth_local: datetime,
    lat: float,
    lon: float,
    *,
    city: str = "",
    year: int = 2027,
) -> dict:
    """Считает Соляр на год прогноза с динамическим окном поиска вокруг даты рождения."""
    natal_sun = natal["points"]["Солнце"]["lon"]

    # 29 февраля в невисокосном году привязываем к 28 февраля; окно ±4 суток
    # гарантированно накрывает точное возвращение Солнца, включая 1 янв и 31 дек.
    try:
        approx_bday = date(year, birth_local.month, birth_local.day)
    except ValueError:
        approx_bday = date(year, 2, 28)

    jd_center = swe.julday(approx_bday.year, approx_bday.month, approx_bday.day, 12.0, swe.GREG_CAL)
    half_window = 4.0
    t1, t2 = jd_center - half_window, jd_center + half_window

    def sun_gap(x: float) -> float:
        return _ang_diff(_planet_lon_speed(x, swe.SUN)[0], natal_sun)

    for _ in range(3):
        if sun_gap(t1) <= 0.0 <= sun_gap(t2):
            break
        half_window += 2.0
        t1, t2 = jd_center - half_window, jd_center + half_window

    jd_sr = _bisect_root(sun_gap, t1, t2, iters=50)
    dt_sr_msk = _jd_to_msk(jd_sr)
    cusps_t, ascmc = swe.houses(jd_sr, lat, lon, b"P")
    cusps = [c % 360.0 for c in cusps_t]
    sr_asc = ascmc[0] % 360.0
    sr_mc = ascmc[1] % 360.0

    natal_cusps = natal["cusps_list"]
    sr_points: dict[str, dict] = {}
    for pid, name in NATAL_PLANETS:
        plon, spd = _planet_lon_speed(jd_sr, pid)
        sr_points[name] = {
            "lon": round(plon, 4),
            "fmt": _fmt_lon(plon),
            "retro": spd < 0,
            "sr_house": _get_house(plon, cusps),
            "natal_house": _get_house(plon, natal_cusps),
        }

    sr_aspects: list[str] = []
    pnames = list(sr_points.keys())
    for i in range(len(pnames)):
        for j in range(i + 1, len(pnames)):
            p1, p2 = pnames[i], pnames[j]
            max_orb = 4.5 if ("Солнце" in (p1, p2) or "Луна" in (p1, p2)) else 3.0
            for ang, _, sym, _ in ASPECTS:
                orb = abs(_abs_ang_diff(sr_points[p1]["lon"], sr_points[p2]["lon"]) - ang)
                if orb <= max_orb:
                    sr_aspects.append(f"{p1} {sym} {p2} ({orb:.1f}°)")

    return {
        "date_msk": dt_sr_msk.strftime("%Y-%m-%d %H:%M"),
        "city_assumed": city,
        "sr_asc": _fmt_lon(sr_asc),
        "sr_asc_in_natal_house": _get_house(sr_asc, natal_cusps),
        "sr_mc": _fmt_lon(sr_mc),
        "sr_mc_in_natal_house": _get_house(sr_mc, natal_cusps),
        "points": sr_points,
        "key_aspects": sr_aspects,
    }


def calc_planet_houses(natal: dict, year: int = 2027) -> dict[str, list[dict]]:
    """Интервалы прохождения медленных планет и Марса по натальным домам за год."""
    cusps = natal["cusps_list"]
    tracked: dict[str, list[dict]] = {}
    jd_start = swe.julday(year, 1, 1, 0.0, swe.GREG_CAL)
    jd_end = swe.julday(year, 12, 31, 0.0, swe.GREG_CAL)
    year_end_str = f"{year}-12-31"

    for pid, name in (*TRANSIT_SLOW, (swe.MARS, "Марс")):
        segments: list[dict] = []
        t = jd_start
        cur_h: int | None = None
        seg_start: str | None = None
        while t <= jd_end:
            lon, _ = _planet_lon_speed(t, pid)
            h = _get_house(lon, cusps)
            d_str = _jd_to_msk(t).strftime("%Y-%m-%d")
            if h != cur_h:
                if cur_h is not None:
                    segments.append({"house": cur_h, "from": seg_start, "to": d_str})
                cur_h = h
                seg_start = d_str
            t += 1.0
        if cur_h is not None:
            segments.append({"house": cur_h, "from": seg_start, "to": year_end_str})
        tracked[name] = segments
    return tracked


def calc_monthly_curve(
    natal: dict,
    eclipses: list[dict],
    year: int = 2027,
    *,
    has_birth_time: bool = True,
) -> list[dict]:
    """Помесячная кривая поддержки и напряжения по реальным транзитам и затмениям."""
    personal = _PERSONAL_WITH_TIME if has_birth_time else _PERSONAL_NO_TIME
    days = (1, 8, 15, 22, 28)
    months: list[dict] = []

    for m in range(1, 13):
        support_acc = 0.0
        tension_acc = 0.0
        for day in days:
            jd = swe.julday(year, m, day, 12.0, swe.GREG_CAL)
            for pid, w in _CURVE_WEIGHTS.items():
                tlon, tspd = _planet_lon_speed(jd, pid)
                retro_mult = 1.25 if (pid == swe.MARS and tspd < 0) else 1.0
                max_o = 3.0 if pid != swe.MARS else 2.0
                for nname in personal:
                    nlon = natal["points"][nname]["lon"]
                    p_mult = 1.3 if nname in ("Солнце", "Луна", "ASC", "MC") else 1.0
                    for ang, _, _, pol in ASPECTS:
                        orb = abs(_abs_ang_diff(tlon, nlon) - ang)
                        if orb <= max_o:
                            strength = (1.0 - orb / max_o) * w * p_mult * retro_mult
                            if pol == "harm":
                                support_acc += strength
                            elif pol == "hard":
                                tension_acc += strength
                            elif pid == swe.JUPITER:
                                support_acc += strength * 1.3
                            elif pid in (swe.SATURN, swe.PLUTO):
                                tension_acc += strength * 1.1
                                support_acc += strength * 0.4
                            elif pid == swe.MARS:
                                tension_acc += strength * (1.2 if tspd < 0 else 0.7)
                                support_acc += strength * (0.3 if tspd < 0 else 0.8)
                            else:
                                tension_acc += strength * 0.8
                                support_acc += strength * 0.6

        for ec in eclipses:
            ec_m = int(ec["date_msk"].split("-")[1])
            if ec_m == m and ec["natal_hits"]:
                tension_acc += 3.5 * len(ec["natal_hits"])
                support_acc += 1.5

        sup = round(support_acc / len(days), 2)
        ten = round(tension_acc / len(days), 2)
        months.append(
            {
                "month": m,
                "support": sup,
                "tension": ten,
                "energy": round(sup + ten, 2),
                "balance": round(sup - ten, 2),
            }
        )
    return months


def compute_forecast_2027(
    birth_local: datetime,
    lat: float,
    lon: float,
    tz: str,
    *,
    city: str = "",
    has_birth_time: bool = True,
    year: int = 2027,
) -> dict:
    """Считает полный астропакет прогноза на год (по умолчанию 2027).

    birth_local — локальное время рождения (naive или aware), tz — имя IANA-зоны.
    При has_birth_time=False время нормализуется к 12:00 местных суток,
    а solar_return_2027 и planet_houses_2027 возвращаются как None.
    """
    local_dt = _normalize_birth_local(birth_local, tz, has_birth_time=has_birth_time)
    natal = calc_natal(local_dt, lat, lon, tz, city=city, has_birth_time=has_birth_time)
    sky = calc_stations_and_ingresses(year)
    eclipses = calc_eclipses(natal, year, has_birth_time=has_birth_time)
    transits = calc_transits(natal, year, has_birth_time=has_birth_time)
    sr = (
        calc_solar_return(natal, local_dt, lat, lon, city=city, year=year)
        if has_birth_time
        else None
    )
    houses = calc_planet_houses(natal, year) if has_birth_time else None
    curve = calc_monthly_curve(natal, eclipses, year, has_birth_time=has_birth_time)

    return {
        "year": year,
        "has_birth_time": has_birth_time,
        "natal": natal,
        "sky_2027": sky,
        "eclipses_2027": eclipses,
        "transits_2027": transits,
        "solar_return_2027": sr,
        "planet_houses_2027": houses,
        "monthly_curve_2027": curve,
    }
