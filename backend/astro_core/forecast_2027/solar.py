"""Расчёт Соляра (солнечного возвращения) на год прогноза."""

from __future__ import annotations

from datetime import date, datetime

import swisseph as swe

from .ephem import (
    ASPECTS,
    NATAL_PLANETS,
    abs_ang_diff,
    ang_diff,
    bisect_root,
    fmt_lon,
    get_house,
    jd_to_msk,
    planet_lon_speed,
)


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
        return ang_diff(planet_lon_speed(x, swe.SUN)[0], natal_sun)

    for _ in range(3):
        if sun_gap(t1) <= 0.0 <= sun_gap(t2):
            break
        half_window += 2.0
        t1, t2 = jd_center - half_window, jd_center + half_window

    jd_sr = bisect_root(sun_gap, t1, t2, iters=50)
    dt_sr_msk = jd_to_msk(jd_sr)
    cusps_t, ascmc = swe.houses(jd_sr, lat, lon, b"P")
    cusps = [c % 360.0 for c in cusps_t]
    sr_asc = ascmc[0] % 360.0
    sr_mc = ascmc[1] % 360.0

    natal_cusps = natal["cusps_list"]
    sr_points: dict[str, dict] = {}
    for pid, name in NATAL_PLANETS:
        plon, spd = planet_lon_speed(jd_sr, pid)
        sr_points[name] = {
            "lon": round(plon, 4),
            "fmt": fmt_lon(plon),
            "retro": spd < 0,
            "sr_house": get_house(plon, cusps),
            "natal_house": get_house(plon, natal_cusps),
        }

    sr_aspects: list[str] = []
    pnames = list(sr_points.keys())
    for i in range(len(pnames)):
        for j in range(i + 1, len(pnames)):
            p1, p2 = pnames[i], pnames[j]
            max_orb = 4.5 if ("Солнце" in (p1, p2) or "Луна" in (p1, p2)) else 3.0
            for ang, _, sym, _ in ASPECTS:
                orb = abs(abs_ang_diff(sr_points[p1]["lon"], sr_points[p2]["lon"]) - ang)
                if orb <= max_orb:
                    sr_aspects.append(f"{p1} {sym} {p2} ({orb:.1f}°)")

    return {
        "date_msk": dt_sr_msk.strftime("%Y-%m-%d %H:%M"),
        "city_assumed": city,
        "sr_asc": fmt_lon(sr_asc),
        "sr_asc_in_natal_house": get_house(sr_asc, natal_cusps),
        "sr_mc": fmt_lon(sr_mc),
        "sr_mc_in_natal_house": get_house(sr_mc, natal_cusps),
        "points": sr_points,
        "key_aspects": sr_aspects,
    }
