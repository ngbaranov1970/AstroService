"""Солнечные и лунные затмения года с попаданиями в натальную карту."""

from __future__ import annotations

import swisseph as swe

from .ephem import ASPECTS, FLAGS, abs_ang_diff, fmt_lon, get_house, jd_to_msk, planet_lon_speed

_ECLIPSE_ORB = 3.5


def _natal_hits(lon: float, natal_points: dict[str, dict], *, prefix: str = "") -> list[str]:
    """Собирает список аспектов точки затмения к натальным планетам/углам."""
    hits: list[str] = []
    for nname, ndata in natal_points.items():
        for ang, _, sym, _ in ASPECTS:
            orb = abs(abs_ang_diff(lon, ndata["lon"]) - ang)
            if orb <= _ECLIPSE_ORB:
                hits.append(f"{prefix}{sym} нат. {nname} ({ndata['fmt']}, орбис {orb:.1f}°)")
    return hits


def _solar_eclipse_label(retflag: int) -> str:
    if retflag & swe.ECL_TOTAL:
        return "Солнечное (полное)"
    if retflag & swe.ECL_ANNULAR:
        return "Солнечное (кольцеобразное)"
    if retflag & swe.ECL_PARTIAL:
        return "Солнечное (частное)"
    if retflag & swe.ECL_ANNULAR_TOTAL:
        return "Солнечное (гибридное)"
    return "Солнечное"


def _lunar_eclipse_label(retflag: int) -> str:
    if retflag & swe.ECL_TOTAL:
        return "Лунное (полное)"
    if retflag & swe.ECL_PARTIAL:
        return "Лунное (частное)"
    if retflag & swe.ECL_PENUMBRAL:
        return "Лунное (полутеневое)"
    return "Лунное"


def _calc_solar_eclipses(
    jd_start: float,
    jd_end: float,
    natal_points: dict[str, dict],
    cusps: list[float] | None,
) -> list[dict]:
    eclipses: list[dict] = []
    t = jd_start
    while t < jd_end:
        retflag, tret = swe.sol_eclipse_when_glob(t, FLAGS)
        t_max = tret[0]
        if t_max > jd_end:
            break
        slon, _ = planet_lon_speed(t_max, swe.SUN)
        eclipses.append(
            {
                "date_msk": jd_to_msk(t_max).strftime("%Y-%m-%d %H:%M"),
                "type": _solar_eclipse_label(retflag),
                "lon": round(slon, 3),
                "fmt": fmt_lon(slon),
                "natal_house": get_house(slon, cusps) if cusps is not None else None,
                "natal_hits": _natal_hits(slon, natal_points),
            }
        )
        t = t_max + 20.0
    return eclipses


def _calc_lunar_eclipses(
    jd_start: float,
    jd_end: float,
    natal_points: dict[str, dict],
    cusps: list[float] | None,
) -> list[dict]:
    eclipses: list[dict] = []
    t = jd_start
    while t < jd_end:
        retflag, tret = swe.lun_eclipse_when(t, FLAGS)
        t_max = tret[0]
        if t_max > jd_end:
            break
        mlon, _ = planet_lon_speed(t_max, swe.MOON)
        slon, _ = planet_lon_speed(t_max, swe.SUN)
        eclipses.append(
            {
                "date_msk": jd_to_msk(t_max).strftime("%Y-%m-%d %H:%M"),
                "type": _lunar_eclipse_label(retflag),
                "lon": round(mlon, 3),
                "fmt": f"Луна {fmt_lon(mlon)} / Солнце {fmt_lon(slon)}",
                "natal_house": get_house(mlon, cusps) if cusps is not None else None,
                "natal_hits": _natal_hits(mlon, natal_points, prefix="Луна "),
            }
        )
        t = t_max + 20.0
    return eclipses


def calc_eclipses(natal: dict, year: int = 2027, *, has_birth_time: bool = True) -> list[dict]:
    """Солнечные и лунные затмения года с попаданиями в натал (и дома при известном времени)."""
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

    eclipses = _calc_solar_eclipses(jd_start, jd_end, natal_points, cusps)
    eclipses.extend(_calc_lunar_eclipses(jd_start, jd_end, natal_points, cusps))
    eclipses.sort(key=lambda x: x["date_msk"])
    return eclipses
