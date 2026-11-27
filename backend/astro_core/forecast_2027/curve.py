"""Помесячная кривая поддержки и напряжения по транзитам и затмениям."""

from __future__ import annotations

import swisseph as swe

from .ephem import (
    ASPECTS,
    PERSONAL_NO_TIME,
    PERSONAL_WITH_TIME,
    abs_ang_diff,
    planet_lon_speed,
)

_CURVE_WEIGHTS = {
    swe.JUPITER: 2.5,
    swe.SATURN: 2.8,
    swe.URANUS: 2.2,
    swe.NEPTUNE: 1.8,
    swe.PLUTO: 2.4,
    swe.MARS: 1.6,
}

_SAMPLE_DAYS = (1, 8, 15, 22, 28)
_MAJOR_POINTS = frozenset({"Солнце", "Луна", "ASC", "MC"})


def _aspect_contribution(pid: int, tspd: float, polarity: str, strength: float) -> tuple[float, float]:
    """Раскладывает силу одного транзитного аспекта на (поддержка, напряжение)."""
    if polarity == "harm":
        return strength, 0.0
    if polarity == "hard":
        return 0.0, strength
    if pid == swe.JUPITER:
        return strength * 1.3, 0.0
    if pid in (swe.SATURN, swe.PLUTO):
        return strength * 0.4, strength * 1.1
    if pid == swe.MARS:
        return (
            strength * (0.3 if tspd < 0 else 0.8),
            strength * (1.2 if tspd < 0 else 0.7),
        )
    return strength * 0.6, strength * 0.8


def calc_monthly_curve(
    natal: dict,
    eclipses: list[dict],
    year: int = 2027,
    *,
    has_birth_time: bool = True,
) -> list[dict]:
    """Помесячная кривая поддержки и напряжения по реальным транзитам и затмениям."""
    personal = PERSONAL_WITH_TIME if has_birth_time else PERSONAL_NO_TIME
    months: list[dict] = []

    for m in range(1, 13):
        support_acc = 0.0
        tension_acc = 0.0

        for day in _SAMPLE_DAYS:
            jd = swe.julday(year, m, day, 12.0, swe.GREG_CAL)
            for pid, weight in _CURVE_WEIGHTS.items():
                tlon, tspd = planet_lon_speed(jd, pid)
                retro_mult = 1.25 if (pid == swe.MARS and tspd < 0) else 1.0
                max_orb = 3.0 if pid != swe.MARS else 2.0
                for nname in personal:
                    nlon = natal["points"][nname]["lon"]
                    p_mult = 1.3 if nname in _MAJOR_POINTS else 1.0
                    for ang, _, _, pol in ASPECTS:
                        orb = abs(abs_ang_diff(tlon, nlon) - ang)
                        if orb <= max_orb:
                            strength = (1.0 - orb / max_orb) * weight * p_mult * retro_mult
                            sup_d, ten_d = _aspect_contribution(pid, tspd, pol, strength)
                            support_acc += sup_d
                            tension_acc += ten_d

        for ec in eclipses:
            ec_m = int(ec["date_msk"].split("-")[1])
            if ec_m == m and ec["natal_hits"]:
                tension_acc += 3.5 * len(ec["natal_hits"])
                support_acc += 1.5

        sup = round(support_acc / len(_SAMPLE_DAYS), 2)
        ten = round(tension_acc / len(_SAMPLE_DAYS), 2)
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
