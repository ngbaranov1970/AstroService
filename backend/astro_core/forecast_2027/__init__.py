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

from datetime import datetime

from .curve import calc_monthly_curve
from .eclipses import calc_eclipses
from .ephem import abs_ang_diff as _abs_ang_diff
from .natal import calc_natal, normalize_birth_local
from .sky import calc_stations_and_ingresses
from .solar import calc_solar_return
from .transits import calc_planet_houses, calc_transits

__all__ = [
    "_abs_ang_diff",
    "calc_eclipses",
    "calc_monthly_curve",
    "calc_natal",
    "calc_planet_houses",
    "calc_solar_return",
    "calc_stations_and_ingresses",
    "calc_transits",
    "compute_forecast_2027",
]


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
    local_dt = normalize_birth_local(birth_local, tz, has_birth_time=has_birth_time)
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
