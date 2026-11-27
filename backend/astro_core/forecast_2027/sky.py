"""Общее небо года: станции R/D планет и ингрессии в знаки зодиака.

Расчёт не зависит от данных клиента, поэтому кешируется по году через lru_cache;
наружу отдаётся глубокая копия, чтобы мутации вызывающего не портили кеш.
"""

from __future__ import annotations

import copy
from functools import lru_cache

import swisseph as swe

from .ephem import SIGNS, ang_diff, bisect_root, fmt_lon, jd_to_msk, planet_lon_speed

_CHECK_PLANETS = (
    (swe.MERCURY, "Меркурий"),
    (swe.VENUS, "Венера"),
    (swe.MARS, "Марс"),
    (swe.JUPITER, "Юпитер"),
    (swe.SATURN, "Сатурн"),
    (swe.URANUS, "Уран"),
    (swe.NEPTUNE, "Нептун"),
    (swe.PLUTO, "Плутон"),
)
_FAST_PIDS = frozenset({swe.MERCURY, swe.VENUS, swe.MARS})
_INGRESS_PIDS = frozenset({swe.MARS, swe.JUPITER, swe.SATURN, swe.URANUS, swe.NEPTUNE, swe.PLUTO})


def _scan_planet_events(
    pid: int,
    name: str,
    year: int,
    jd_start: float,
    jd_end: float,
) -> tuple[list[dict], list[dict]]:
    """Находит станции разворота и ингрессии одной планеты за интервал."""
    stations: list[dict] = []
    ingresses: list[dict] = []
    step = 0.5 if pid in _FAST_PIDS else 1.0

    t = jd_start
    prev_lon, prev_spd = planet_lon_speed(t, pid)
    prev_sign = int(prev_lon // 30)

    while t < jd_end:
        tn = t + step
        lon, spd = planet_lon_speed(tn, pid)
        sign = int(lon // 30)

        if prev_spd * spd < 0:
            ts = bisect_root(lambda x, _p=pid: planet_lon_speed(x, _p)[1], t, tn)
            slon, _ = planet_lon_speed(ts, pid)
            dt_msk = jd_to_msk(ts)
            if dt_msk.year == year:
                stations.append(
                    {
                        "planet": name,
                        "type": "R" if prev_spd > 0 else "D",
                        "date_msk": dt_msk.strftime("%Y-%m-%d %H:%M"),
                        "lon": round(slon, 3),
                        "fmt": fmt_lon(slon),
                    }
                )

        if sign != prev_sign and pid in _INGRESS_PIDS:
            if (sign - prev_sign) % 12 == 1:
                boundary = (sign * 30.0) % 360.0
                direction = "прямой"
            else:
                boundary = (prev_sign * 30.0) % 360.0
                direction = "ретро"
            ti = bisect_root(
                lambda x, _p=pid, _b=boundary: ang_diff(planet_lon_speed(x, _p)[0], _b),
                t,
                tn,
            )
            dt_msk = jd_to_msk(ti)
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

    return stations, ingresses


def _scan_mean_node_ingresses(year: int, jd_start: float, jd_end: float) -> list[dict]:
    """Находит ингрессии среднего Северного узла (всегда ретроградное движение)."""
    ingresses: list[dict] = []
    t = jd_start
    prev_lon, _ = planet_lon_speed(t, swe.MEAN_NODE)
    prev_sign = int(prev_lon // 30)

    while t < jd_end:
        tn = t + 1.0
        lon, _ = planet_lon_speed(tn, swe.MEAN_NODE)
        sign = int(lon // 30)
        if sign != prev_sign:
            boundary = (prev_sign * 30.0) % 360.0
            ti = bisect_root(
                lambda x, _b=boundary: ang_diff(planet_lon_speed(x, swe.MEAN_NODE)[0], _b),
                t,
                tn,
            )
            dt_msk = jd_to_msk(ti)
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

    return ingresses


@lru_cache(maxsize=8)
def _stations_and_ingresses_cached(year: int) -> dict:
    """Станции R/D и ингрессии года (не зависят от клиента, кешируются по году)."""
    jd_start = swe.julday(year, 1, 1, 0.0, swe.GREG_CAL) - 5.0
    jd_end = swe.julday(year, 12, 31, 24.0, swe.GREG_CAL) + 5.0
    stations: list[dict] = []
    ingresses: list[dict] = []

    for pid, name in _CHECK_PLANETS:
        p_stations, p_ingresses = _scan_planet_events(pid, name, year, jd_start, jd_end)
        stations.extend(p_stations)
        ingresses.extend(p_ingresses)

    ingresses.extend(_scan_mean_node_ingresses(year, jd_start, jd_end))
    stations.sort(key=lambda x: x["date_msk"])
    ingresses.sort(key=lambda x: x["date_msk"])
    return {"stations": stations, "ingresses": ingresses}


def calc_stations_and_ingresses(year: int = 2027) -> dict:
    """Возвращает станции R/D и ингрессии года (безопасная копия из кеша)."""
    return copy.deepcopy(_stations_and_ingresses_cached(year))
