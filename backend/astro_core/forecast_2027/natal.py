"""Натальная база для личного прогноза на год.

Вычисляет положения планет, куспиды домов Placidus и углы (ASC/MC/DSC/IC).
При has_birth_time=False время нормализуется к 12:00 местных суток, дома и углы
исключаются, а вместо точного положения Луны добавляется её суточный диапазон.
"""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import swisseph as swe

from astro_core.personal import moon_span

from .ephem import (
    MSK,
    NATAL_PLANETS,
    SIGNS,
    dt_to_jd,
    fmt_lon,
    get_house,
    planet_lon_speed,
)


def normalize_birth_local(birth_local: datetime, tz: str, *, has_birth_time: bool) -> datetime:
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
    local_dt = normalize_birth_local(birth_local, tz, has_birth_time=has_birth_time)
    birth_utc = local_dt.astimezone(UTC)
    birth_msk = birth_utc.astimezone(MSK)
    jd = dt_to_jd(birth_utc)

    cusps_dict: dict[str, dict] | None = None
    cusps_list: list[float] | None = None
    angles: list[tuple[str, float]] = []

    if has_birth_time:
        cusps_t, ascmc = swe.houses(jd, lat, lon, b"P")
        cusps_list = [c % 360.0 for c in cusps_t]
        cusps_dict = {
            f"H{i + 1}": {"lon": round(c, 4), "fmt": fmt_lon(c)}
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
        plon, spd = planet_lon_speed(jd, pid)
        points[name] = {
            "lon": round(plon, 4),
            "fmt": fmt_lon(plon),
            "sign": SIGNS[int(plon // 30)],
            "deg": round(plon % 30, 2),
            "speed": round(spd, 4),
            "retro": spd < 0,
            "house": get_house(plon, cusps_list) if cusps_list is not None else None,
        }
    for name, val in angles:
        points[name] = {
            "lon": round(val, 4),
            "fmt": fmt_lon(val),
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
