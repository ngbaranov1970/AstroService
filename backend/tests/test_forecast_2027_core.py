"""Тесты расчётного ядра «Личный прогноз на 2027 год» (astro_core/forecast_2027.py).

Проверяем четыре вещи:
1. Золотая сверка на эталоне 1970-08-04 01:00, Касимов (Europe/Moscow) —
   полное совпадение натала, неба 2027, затмений, транзитов, Соляра, домов и кривой
   с утверждённым файлом golden/forecast_2027/kasimov_1970.json.
2. Исторические таймзоны через ZoneInfo (летнее декретное время СССР, южное полушарие)
   и согласованность с astro_core/natal.py.
3. Режим has_birth_time=False: отсутствие углов, домов, Соляра и ложных транзитов к Луне,
   нормализация ко времени 12:00 и наличие moon_span.
4. Краевые даты рождения (29 февраля в невисокосном 2027, 1 января, 31 декабря).
"""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path

import pytest

from astro_core import forecast_2027 as f27
from astro_core.natal import compute_natal
from astro_core.personal import moon_span

GOLDEN_PATH = Path(__file__).parent / "golden" / "forecast_2027" / "kasimov_1970.json"

KASIMOV_DT = datetime.fromisoformat("1970-08-04T01:00:00")
KASIMOV_LAT = 54.9411
KASIMOV_LON = 41.3964
KASIMOV_TZ = "Europe/Moscow"


def _load_golden() -> dict:
    return json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))


def test_golden_kasimov_1970_matches_reference() -> None:
    """Полная сверка расчёта 2027 на эталонном профиле Касимов 04.08.1970 01:00."""
    golden = _load_golden()
    got = f27.compute_forecast_2027(
        KASIMOV_DT,
        KASIMOV_LAT,
        KASIMOV_LON,
        KASIMOV_TZ,
        city="Касимов",
        has_birth_time=True,
        year=2027,
    )

    assert got["year"] == 2027
    assert got["has_birth_time"] is True

    # Натал: все поля эталона совпадают; добавлены служебные birth_local, tz, has_birth_time, moon_span.
    for key in ("birth_msk", "birth_utc", "city", "lat", "lon", "cusps", "points"):
        assert got["natal"][key] == golden["natal"][key], f"natal.{key}"
    assert got["natal"]["jd"] == pytest.approx(golden["natal"]["jd"])
    assert got["natal"]["cusps_list"] == pytest.approx(golden["natal"]["cusps_list"], abs=1e-6)
    assert got["natal"]["moon_span"] is None

    assert got["sky_2027"] == golden["sky_2027"]
    assert got["eclipses_2027"] == golden["eclipses_2027"]
    assert got["transits_2027"] == golden["transits_2027"]
    assert got["solar_return_2027"] == golden["solar_return_2027"]
    assert got["planet_houses_2027"] == golden["planet_houses_2027"]
    assert got["monthly_curve_2027"] == golden["monthly_curve_2027"]


def test_historical_timezones_match_natal_core() -> None:
    """Историческая таймзона через ZoneInfo (в т.ч. летнее время СССР UTC+4) совпадает с natal.py."""
    cases = [
        # В июне 1985 в Москве действовало летнее время UTC+4 (а не UTC+3).
        (
            datetime.fromisoformat("1985-06-22T14:30:00"),
            55.7558,
            37.6173,
            "Europe/Moscow",
            "22.06.1985 10:30",
        ),
        # Южное полушарие и западное смещение.
        (
            datetime.fromisoformat("1979-12-01T09:15:00"),
            -34.6037,
            -58.3816,
            "America/Argentina/Buenos_Aires",
            "01.12.1979 12:15",
        ),
    ]
    for birth_dt, lat, lon, tz, expected_utc in cases:
        res = f27.compute_forecast_2027(birth_dt, lat, lon, tz, has_birth_time=True)
        chart = compute_natal(birth_dt, lat, lon, tz)

        assert res["natal"]["birth_utc"] == expected_utc
        assert res["natal"]["jd"] == pytest.approx(chart["meta"]["julian_day"])

        sun_natal = next(p for p in chart["planets"] if p["name"] == "Sun")
        assert res["natal"]["points"]["Солнце"]["lon"] == pytest.approx(
            sun_natal["abs_deg"], abs=0.01
        )
        assert res["natal"]["points"]["ASC"]["lon"] == pytest.approx(
            chart["angles"]["asc"]["abs_deg"], abs=0.01
        )


def test_without_birth_time_omits_houses_angles_solar_and_lunar_transits() -> None:
    """При has_birth_time=False нет ASC/MC/домов/Соляра и ложных транзитов к Луне."""
    res = f27.compute_forecast_2027(
        KASIMOV_DT,
        KASIMOV_LAT,
        KASIMOV_LON,
        KASIMOV_TZ,
        city="Касимов",
        has_birth_time=False,
        year=2027,
    )

    assert res["has_birth_time"] is False
    assert res["solar_return_2027"] is None
    assert res["planet_houses_2027"] is None

    natal = res["natal"]
    assert natal["has_birth_time"] is False
    assert natal["birth_local"] == "1970-08-04T12:00:00"
    assert natal["cusps"] is None
    assert natal["cusps_list"] is None
    assert not ({"ASC", "MC", "DSC", "IC"} & set(natal["points"]))
    assert all(p["house"] is None for p in natal["points"].values())
    assert natal["moon_span"] == moon_span(date(1970, 8, 4), KASIMOV_TZ)

    for ec in res["eclipses_2027"]:
        assert ec["natal_house"] is None
        for hit in ec["natal_hits"]:
            for forbidden in ("ASC", "MC", "DSC", "IC", "нат. Луна"):
                assert forbidden not in hit, hit

    forbidden_targets = {"ASC", "MC", "DSC", "IC", "Луна"}
    assert all(tr["natal"] not in forbidden_targets for tr in res["transits_2027"])
    assert all(tr["natal_house"] is None for tr in res["transits_2027"])

    curve = res["monthly_curve_2027"]
    assert [c["month"] for c in curve] == list(range(1, 13))
    for item in curve:
        assert item["support"] >= 0
        assert item["tension"] >= 0
        assert item["energy"] == pytest.approx(round(item["support"] + item["tension"], 2))
        assert item["balance"] == pytest.approx(round(item["support"] - item["tension"], 2))


def test_without_birth_time_normalizes_any_clock_to_local_noon() -> None:
    """При has_birth_time=False переданные часы не влияют на расчёт (всегда 12:00)."""
    morning = f27.compute_forecast_2027(
        datetime.fromisoformat("1987-04-05T01:15:00"),
        55.7558,
        37.6173,
        "Europe/Moscow",
        has_birth_time=False,
    )
    evening = f27.compute_forecast_2027(
        datetime.fromisoformat("1987-04-05T23:45:00"),
        55.7558,
        37.6173,
        "Europe/Moscow",
        has_birth_time=False,
    )
    assert morning == evening
    # 05.04.1987 Луна сменила знак (Близнецы -> Рак) — проверяем, что moon_span это отражает.
    assert morning["natal"]["moon_span"]["same_sign"] is False
    assert morning["natal"]["moon_span"]["change_at"] is not None


@pytest.mark.parametrize(
    ("birth_dt", "lat", "lon", "tz", "city"),
    [
        (datetime.fromisoformat("2020-02-29T12:00:00"), 52.52, 13.405, "Europe/Berlin", "Берлин"),
        (datetime.fromisoformat("1995-01-01T00:30:00"), 55.7558, 37.6173, "Europe/Moscow", "Москва"),
        (datetime.fromisoformat("1995-12-31T23:30:00"), 55.7558, 37.6173, "Europe/Moscow", "Москва"),
    ],
    ids=["leap_feb29", "jan01", "dec31"],
)
def test_edge_birth_dates_solar_return_and_full_calc(
    birth_dt: datetime, lat: float, lon: float, tz: str, city: str
) -> None:
    """Краевые даты рождения (29.02, 01.01, 31.12) корректно считают Соляр и полный расчёт."""
    res = f27.compute_forecast_2027(birth_dt, lat, lon, tz, city=city, has_birth_time=True)
    sr = res["solar_return_2027"]
    assert sr is not None
    assert sr["city_assumed"] == city

    # В момент Соляра долгота Солнца обязана совпасть с натальной с точностью до тысячных градуса.
    natal_sun = res["natal"]["points"]["Солнце"]["lon"]
    sr_sun = sr["points"]["Солнце"]["lon"]
    assert f27._abs_ang_diff(sr_sun, natal_sun) < 0.001

    assert len(res["monthly_curve_2027"]) == 12
    assert res["planet_houses_2027"] is not None

    # Без времени рождения те же краевые даты тоже работают без ошибок.
    no_time = f27.compute_forecast_2027(birth_dt, lat, lon, tz, city=city, has_birth_time=False)
    assert no_time["solar_return_2027"] is None
    assert no_time["planet_houses_2027"] is None


def test_sky_cache_returns_isolated_copy() -> None:
    """Мутация результата calc_stations_and_ingresses не портит кеш @lru_cache."""
    first = f27.calc_stations_and_ingresses(2027)
    count = len(first["stations"])
    first["stations"].clear()

    second = f27.calc_stations_and_ingresses(2027)
    assert len(second["stations"]) == count
    assert count > 0
