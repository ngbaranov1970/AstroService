"""Персональные транзиты года и проходы планет по натальным домам."""

from __future__ import annotations

from datetime import date

import swisseph as swe

from .ephem import (
    ASPECTS,
    PERSONAL_NO_TIME,
    PERSONAL_WITH_TIME,
    TARGETS_NO_TIME,
    TARGETS_WITH_TIME,
    TRANSIT_SLOW,
    abs_ang_diff,
    ang_diff,
    bisect_root,
    get_house,
    jd_to_msk,
    planet_lon_speed,
)

_TRACKED_TRANSITS = (*TRANSIT_SLOW, (swe.MARS, "Марс"))


def _build_ephem_grid(
    pid: int,
    jd_start: float,
    jd_end: float,
    step: float,
) -> tuple[list[float], list[float], list[str]]:
    """Считает сетку (jd, долгота, дата МСК) один раз на транзитную планету."""
    grid_t: list[float] = []
    grid_lon: list[float] = []
    grid_day: list[str] = []
    t = jd_start
    while t <= jd_end:
        tlon, _ = planet_lon_speed(t, pid)
        grid_t.append(t)
        grid_lon.append(tlon)
        grid_day.append(jd_to_msk(t).strftime("%Y-%m-%d"))
        t += step
    return grid_t, grid_lon, grid_day


def _find_exact_dates(
    pid: int,
    grid_t: list[float],
    grid_lon: list[float],
    nlon: float,
    ang: int,
) -> list[dict]:
    """Ищет точные даты аспекта (включая ретроградные повторы) и дедуплицирует по дню."""
    n_steps = len(grid_t)
    targets = [(nlon + ang) % 360.0]
    if ang not in (0, 180):
        targets.append((nlon - ang) % 360.0)

    exact_dates: list[dict] = []
    for targ in targets:
        p_diff = ang_diff(grid_lon[0], targ)
        for i in range(n_steps - 1):
            c_diff = ang_diff(grid_lon[i + 1], targ)
            if abs(p_diff) < 30.0 and abs(c_diff) < 30.0 and p_diff * c_diff <= 0:
                te = bisect_root(
                    lambda x, _p=pid, _tg=targ: ang_diff(planet_lon_speed(x, _p)[0], _tg),
                    grid_t[i],
                    grid_t[i + 1],
                )
                _, tspd = planet_lon_speed(te, pid)
                exact_dates.append(
                    {
                        "date": jd_to_msk(te).strftime("%Y-%m-%d"),
                        "retro": tspd < 0,
                    }
                )
            p_diff = c_diff

    seen: set[str] = set()
    uniq: list[dict] = []
    for ed in sorted(exact_dates, key=lambda x: x["date"]):
        if ed["date"] not in seen:
            seen.add(ed["date"])
            uniq.append(ed)
    return uniq


def _closest_approach(
    grid_lon: list[float],
    grid_day: list[str],
    nlon: float,
    ang: int,
) -> tuple[float, str | None]:
    """Находит минимальный орбис сближения без точного хита (шаг через одну точку сетки)."""
    min_orb = 999.0
    min_date: str | None = None
    for i in range(0, len(grid_lon), 2):
        orb = abs(abs_ang_diff(grid_lon[i], nlon) - ang)
        if orb < min_orb:
            min_orb = orb
            min_date = grid_day[i]
    return min_orb, min_date


def _merge_day_windows(days: list[str], *, max_gap_days: int = 3) -> list[str]:
    """Склеивает дни в орбисе в непрерывные интервалы вида «YYYY-MM-DD..YYYY-MM-DD»."""
    uniq_days = sorted(set(days))
    if not uniq_days:
        return []

    ranges: list[str] = []
    s_day = p_day = uniq_days[0]
    for d_str in uniq_days[1:]:
        if (date.fromisoformat(d_str) - date.fromisoformat(p_day)).days <= max_gap_days:
            p_day = d_str
        else:
            ranges.append(f"{s_day}..{p_day}")
            s_day = p_day = d_str
    ranges.append(f"{s_day}..{p_day}")
    return ranges


def calc_transits(natal: dict, year: int = 2027, *, has_birth_time: bool = True) -> list[dict]:
    """Точные даты и активные окна транзитов медленных планет и Марса за год."""
    jd_start = swe.julday(year, 1, 1, 0.0, swe.GREG_CAL)
    jd_end = swe.julday(year, 12, 31, 24.0, swe.GREG_CAL)
    target_names = TARGETS_WITH_TIME if has_birth_time else TARGETS_NO_TIME
    mars_personal = PERSONAL_WITH_TIME if has_birth_time else PERSONAL_NO_TIME

    results: list[dict] = []

    for pid, tname in _TRACKED_TRANSITS:
        orb_window = 2.0 if pid != swe.MARS else 1.5
        step = 1.0 if pid != swe.MARS else 0.5
        grid_t, grid_lon, grid_day = _build_ephem_grid(pid, jd_start, jd_end, step)
        n_steps = len(grid_t)

        for nname in target_names:
            nlon = natal["points"][nname]["lon"]
            for ang, aname, sym, polarity in ASPECTS:
                uniq_exact = _find_exact_dates(pid, grid_t, grid_lon, nlon, ang)

                # Для медленных планет ловим также тесные сближения без точного хита (орб ≤ 1°).
                min_orb = 999.0
                min_date: str | None = None
                if not uniq_exact and pid != swe.MARS:
                    min_orb, min_date = _closest_approach(grid_lon, grid_day, nlon, ang)

                if not (uniq_exact or min_orb <= 1.0):
                    continue

                if pid == swe.MARS:
                    is_personal = nname in mars_personal
                    is_loop = len(uniq_exact) >= 2 or any(ed["retro"] for ed in uniq_exact)
                    if not (is_personal or is_loop):
                        continue

                in_orb_days = [
                    grid_day[i]
                    for i in range(n_steps)
                    if abs(abs_ang_diff(grid_lon[i], nlon) - ang) <= orb_window
                ]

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
                        "windows": _merge_day_windows(in_orb_days),
                    }
                )

    fallback_end = f"{year}-12-31"
    results.sort(
        key=lambda item: (
            item["exact"][0]["date"] if item["exact"] else (item["min_date"] or fallback_end)
        )
    )
    return results


def calc_planet_houses(natal: dict, year: int = 2027) -> dict[str, list[dict]]:
    """Интервалы прохождения медленных планет и Марса по натальным домам за год."""
    cusps = natal["cusps_list"]
    tracked: dict[str, list[dict]] = {}
    jd_start = swe.julday(year, 1, 1, 0.0, swe.GREG_CAL)
    jd_end = swe.julday(year, 12, 31, 24.0, swe.GREG_CAL)
    year_end_str = f"{year}-12-31"

    for pid, name in _TRACKED_TRANSITS:
        segments: list[dict] = []
        t = jd_start
        cur_h: int | None = None
        seg_start: str | None = None
        while t <= jd_end:
            lon, _ = planet_lon_speed(t, pid)
            h = get_house(lon, cusps)
            d_str = jd_to_msk(t).strftime("%Y-%m-%d")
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
