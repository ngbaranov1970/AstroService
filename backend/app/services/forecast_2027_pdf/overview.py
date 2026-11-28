"""Стр. 2 — «Твой 2027 на одном экране»: линия года, бейджи, 3 плашки и резюме."""

from __future__ import annotations

from .layout import (
    FONT_DISPLAY,
    FONT_SANS,
    PAGE_W,
    PALETTE,
    TOTAL_PAGES,
    esc,
    fit_lines_in_height,
    fit_single_line,
    render_page_footer,
    render_page_header,
    svg_document,
    truncate_line,
)

_MONTHS_RU = ("ЯНВ", "ФЕВ", "МАР", "АПР", "МАЙ", "ИЮН", "ИЮЛ", "АВГ", "СЕН", "ОКТ", "НОЯ", "ДЕК")


def catmull_rom_svg_path(pts: list[tuple[float, float]]) -> str:
    """Строит плавную кубическую кривую Catmull-Rom через заданные точки."""
    if len(pts) < 2:
        return ""
    d = [f"M {pts[0][0]:.1f},{pts[0][1]:.1f}"]
    n = len(pts)
    tension = 0.20
    for i in range(n - 1):
        p0 = pts[max(i - 1, 0)]
        p1 = pts[i]
        p2 = pts[i + 1]
        p3 = pts[min(i + 2, n - 1)]
        c1x = p1[0] + (p2[0] - p0[0]) * tension
        c1y = p1[1] + (p2[1] - p0[1]) * tension
        c2x = p2[0] - (p3[0] - p1[0]) * tension
        c2y = p2[1] - (p3[1] - p1[1]) * tension
        d.append(f"C {c1x:.1f},{c1y:.1f} {c2x:.1f},{c2y:.1f} {p2[0]:.1f},{p2[1]:.1f}")
    return " ".join(d)


def _default_chart_callouts(curve: list[dict]) -> list[dict]:
    """Автоматически подбирает 2–3 подписи к экстремумам кривой, если их нет в профиле."""
    if not curve:
        return []
    balances = [float(item.get("balance", 0.0)) for item in curve]
    max_idx = max(range(len(balances)), key=balances.__getitem__)
    min_idx = min(range(len(balances)), key=balances.__getitem__)

    result = [
        {"idx": min_idx, "text": "Напряжённый период", "tone": "terra", "accent": False},
        {"idx": max_idx, "text": "★ Пик подъёма", "tone": "gold", "accent": True},
    ]
    if max_idx == min_idx:
        return [result[1]]

    # Третий бейдж — заметный локальный экстремум вдали от уже выбранных месяцев.
    candidates = [
        (abs(b), i, b)
        for i, b in enumerate(balances)
        if abs(i - max_idx) > 1 and abs(i - min_idx) > 1 and abs(b) >= 1.5
    ]
    if candidates:
        _, mid_idx, mid_bal = max(candidates)
        result.append({
            "idx": mid_idx,
            "text": "Окно роста" if mid_bal >= 0 else "Пауза и выдержка",
            "tone": "gold" if mid_bal >= 0 else "terra",
            "accent": False,
        })
    return result


def _normalize_callouts(
    profile: dict,
    curve: list[dict],
    warnings: list[str] | None,
) -> list[dict]:
    """Приводит chart_callouts к единому формату и ограничивает число и длину подписей."""
    raw = profile.get("chart_callouts")
    if not raw:
        return _default_chart_callouts(curve)

    items = list(raw)
    if len(items) > 4:
        if warnings is not None:
            warnings.append(f"Стр. 2, бейджи графика: больше 4 ({len(items)}), лишние отброшены")
        items = items[:4]

    n = len(curve)
    normalized: list[dict] = []
    for pos, item in enumerate(items, start=1):
        if "month_index" in item and item["month_index"] is not None:
            idx = int(item["month_index"])
        else:
            idx = int(item.get("month", 1)) - 1
        idx = max(0, min(n - 1, idx))

        text = " ".join(str(item.get("text") or item.get("label") or "").split())
        if not text:
            continue
        if len(text) > 26:
            if warnings is not None:
                warnings.append(
                    f"Стр. 2, бейдж {pos}: текст длиннее 26 симв. ({len(text)}), обрезан с «…»"
                )
            text = truncate_line(text, 26)

        bal = float(curve[idx].get("balance", 0.0))
        tone = item.get("tone") or ("gold" if bal >= 0 else "terra")
        accent = bool(item.get("accent")) or item.get("style") == "solid"
        normalized.append({"idx": idx, "text": text, "tone": tone, "accent": accent})

    return normalized


def _boxes_overlap(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
    pad: float = 6.0,
) -> bool:
    """Проверяет пересечение двух прямоугольников с защитным зазором."""
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    return not (
        ax + aw + pad <= bx
        or bx + bw + pad <= ax
        or ay + ah + pad <= by
        or by + bh + pad <= ay
    )


def _callout_colors(tone: str, accent: bool) -> tuple[str, str, str]:
    """Возвращает (fill, stroke, text_fill) для бейджа на графике."""
    base = PALETTE["gold"] if tone == "gold" else PALETTE["terra"]
    if accent:
        return base, "none", "#FFFDF9"
    bg = PALETTE["gold_bg"] if tone == "gold" else PALETTE["terra_bg"]
    return bg, base, base


def _place_callouts_svg(
    callouts: list[dict],
    pts: list[tuple[float, float]],
    curve: list[dict],
    card_x: int,
    card_y: int,
    card_w: int,
    card_h: int,
) -> str:
    """Размещает бейджи внутри карточки графика, удерживая их от выхода за границы и наездов."""
    min_x = float(card_x + 20)
    max_x = float(card_x + card_w - 20)
    min_y = float(card_y + 82)
    max_y = float(card_y + card_h - 60)

    placed: list[tuple[float, float, float, float]] = []
    parts: list[str] = []

    for item in callouts:
        idx = item["idx"]
        text = item["text"]
        accent = item["accent"]
        bw = float(max(120, min(280, round(len(text) * 10.6 + 38))))
        bh = 38.0 if accent else 36.0
        px, py = pts[idx]
        bx = max(min_x, min(max_x - bw, px - bw / 2.0))

        bal = float(curve[idx].get("balance", 0.0))
        above_y = py - bh - 14.0
        below_y = py + 15.0
        preferred = [above_y, below_y] if bal >= 0 else [below_y, above_y]
        step = bh + 8.0
        candidates_y = [
            *preferred,
            preferred[0] - step,
            preferred[0] + step,
            preferred[1] - step,
            preferred[1] + step,
        ]
        clamped = [max(min_y, min(max_y - bh, y)) for y in candidates_y]
        chosen_y = clamped[0]
        for cy in clamped:
            box = (bx, cy, bw, bh)
            if not any(_boxes_overlap(box, prev) for prev in placed):
                chosen_y = cy
                break
        placed.append((bx, chosen_y, bw, bh))

        fill, stroke, text_fill = _callout_colors(item["tone"], accent)
        stroke_attr = 'stroke="none"' if stroke == "none" else f'stroke="{stroke}" stroke-width="1.3"'
        text_y = chosen_y + (25.0 if accent else 24.0)
        parts.append(
            f'  <rect x="{bx:.1f}" y="{chosen_y:.1f}" width="{bw:.1f}" height="{bh:.1f}" '
            f'rx="{bh / 2:.1f}" fill="{fill}" {stroke_attr}/>\n'
            f'  <text x="{bx + bw / 2:.1f}" y="{text_y:.1f}" font-family="{FONT_SANS}" '
            f'font-weight="700" font-size="18" fill="{text_fill}" text-anchor="middle">'
            f"{esc(text)}</text>"
        )

    return "\n".join(parts)


def build_year_line_svg(
    curve: list[dict],
    profile: dict,
    *,
    warnings: list[str] | None = None,
) -> str:
    """Строит векторную инфографику «Линия года 2027» с адаптивным масштабом."""
    safe_curve = list(curve)
    if len(safe_curve) < 2:
        if warnings is not None:
            warnings.append("Стр. 2, кривая года: недостаточно точек, использована нейтральная линия")
        safe_curve = [{"month": m, "balance": 0.0} for m in range(1, 13)]

    card_x, card_y = 64, 230
    card_w, card_h = PAGE_W - 128, 520
    gx0, gx1 = card_x + 56, card_x + card_w - 56
    gy_top, gy_bot = card_y + 122, card_y + 398
    gy_zero = (gy_top + gy_bot) / 2.0 + 6.0

    peak = max((abs(float(item.get("balance", 0.0))) for item in safe_curve), default=0.0)
    max_val = max(5.4, peak * 1.12)
    step_x = (gx1 - gx0) / max(1, len(safe_curve) - 1)
    half_span = (gy_bot - gy_top) / 2.0

    pts: list[tuple[float, float]] = []
    for idx, item in enumerate(safe_curve):
        x = gx0 + idx * step_x
        bal = max(-max_val, min(max_val, float(item.get("balance", 0.0))))
        y = gy_zero - (bal / max_val) * half_span
        pts.append((x, y))

    callouts = _normalize_callouts(profile, safe_curve, warnings)
    key_indices = {c["idx"] for c in callouts}

    line_path = catmull_rom_svg_path(pts)
    area_closed = f"{line_path} L {pts[-1][0]:.1f},{gy_zero:.1f} L {pts[0][0]:.1f},{gy_zero:.1f} Z"

    grid_parts: list[str] = []
    for idx, item in enumerate(safe_curve):
        x = gx0 + idx * step_x
        m_num = int(item.get("month", idx + 1))
        mlabel = _MONTHS_RU[(m_num - 1) % 12]
        is_key = idx in key_indices
        stroke_op = "0.65" if is_key else "0.32"
        grid_parts.append(
            f'  <line x1="{x:.1f}" y1="{gy_top - 18}" x2="{x:.1f}" y2="{card_y + card_h - 68}" '
            f'stroke="{PALETTE["border"]}" stroke-width="1.2" stroke-dasharray="4,5" '
            f'stroke-opacity="{stroke_op}"/>'
        )
        fw = "700" if is_key else "600"
        fc = PALETTE["ink"] if is_key else PALETTE["muted"]
        grid_parts.append(
            f'  <text x="{x:.1f}" y="{card_y + card_h - 28}" '
            f'font-family="{FONT_SANS}" font-weight="{fw}" font-size="20.5" '
            f'fill="{fc}" text-anchor="middle">{mlabel}</text>'
        )

    dots_parts: list[str] = []
    for idx, (x, y) in enumerate(pts):
        bal = float(safe_curve[idx].get("balance", 0.0))
        color = PALETTE["gold"] if bal >= 0 else PALETTE["terra"]
        is_key = idx in key_indices
        r = 8.5 if is_key else 6.0
        dots_parts.append(
            f'  <circle cx="{x:.1f}" cy="{y:.1f}" r="{r}" fill="{PALETTE["card_bg"]}" '
            f'stroke="{color}" stroke-width="3.5"/>'
        )
        if is_key:
            dots_parts.append(f'  <circle cx="{x:.1f}" cy="{y:.1f}" r="4.2" fill="{color}"/>')

    callouts_svg = _place_callouts_svg(callouts, pts, safe_curve, card_x, card_y, card_w, card_h)

    return f"""
  <defs>
    <clipPath id="clip-above-zero">
      <rect x="{gx0 - 20}" y="{card_y}" width="{gx1 - gx0 + 40}" height="{gy_zero - card_y:.1f}"/>
    </clipPath>
    <clipPath id="clip-below-zero">
      <rect x="{gx0 - 20}" y="{gy_zero:.1f}" width="{gx1 - gx0 + 40}" height="{card_y + card_h - gy_zero:.1f}"/>
    </clipPath>
    <linearGradient id="area-gold" x1="0%" y1="0%" x2="0%" y2="100%">
      <stop offset="0%" stop-color="{PALETTE['gold_fill']}" stop-opacity="0.45"/>
      <stop offset="100%" stop-color="{PALETTE['gold_fill']}" stop-opacity="0.05"/>
    </linearGradient>
    <linearGradient id="area-terra" x1="0%" y1="0%" x2="0%" y2="100%">
      <stop offset="0%" stop-color="{PALETTE['terra_fill']}" stop-opacity="0.06"/>
      <stop offset="100%" stop-color="{PALETTE['terra_fill']}" stop-opacity="0.42"/>
    </linearGradient>
  </defs>

  <rect x="{card_x}" y="{card_y}" width="{card_w}" height="{card_h}" rx="26" ry="26"
        fill="{PALETTE['card_bg']}" stroke="{PALETTE['border']}" stroke-width="1.8"/>

  <!-- Шапка карточки + легенда -->
  <text x="{card_x + 36}" y="{card_y + 48}"
        font-family="{FONT_SANS}"
        font-weight="800" font-size="21" letter-spacing="1.8"
        fill="{PALETTE['ink']}">ЛИНИЯ ТВОЕГО 2027 ГОДА</text>

  <circle cx="{card_x + 482}" cy="{card_y + 41}" r="6.5" fill="{PALETTE['gold']}"/>
  <text x="{card_x + 497}" y="{card_y + 48}"
        font-family="{FONT_SANS}"
        font-weight="600" font-size="19" fill="{PALETTE['ink_soft']}">Попутный ветер</text>

  <circle cx="{card_x + 694}" cy="{card_y + 41}" r="6.5" fill="{PALETTE['terra']}"/>
  <text x="{card_x + 709}" y="{card_y + 48}"
        font-family="{FONT_SANS}"
        font-weight="600" font-size="19" fill="{PALETTE['ink_soft']}">Нагрузка и трение</text>

  <rect x="{card_x + 36}" y="{card_y + 70}" width="{card_w - 72}" height="1.2" fill="{PALETTE['border']}"/>

{chr(10).join(grid_parts)}

  <line x1="{gx0 - 14}" y1="{gy_zero:.1f}" x2="{gx1 + 14}" y2="{gy_zero:.1f}"
        stroke="{PALETTE['border_strong']}" stroke-width="2"/>

  <path d="{area_closed}" fill="url(#area-gold)" clip-path="url(#clip-above-zero)"/>
  <path d="{area_closed}" fill="url(#area-terra)" clip-path="url(#clip-below-zero)"/>

  <path d="{line_path}" fill="none" stroke="{PALETTE['gold']}" stroke-width="5"
        stroke-linecap="round" clip-path="url(#clip-above-zero)"/>
  <path d="{line_path}" fill="none" stroke="{PALETTE['terra']}" stroke-width="5"
        stroke-linecap="round" clip-path="url(#clip-below-zero)"/>

{chr(10).join(dots_parts)}
{callouts_svg}"""


def _render_overview_pills(profile: dict, *, warnings: list[str] | None) -> str:
    """Рендерит до 3 ориентиров под графиком года из profile['overview_pills']."""
    pills = list(profile.get("overview_pills") or [])
    if not pills:
        if warnings is not None:
            warnings.append("Стр. 2, плашки под графиком: список overview_pills пуст")
        return ""
    if len(pills) > 3:
        if warnings is not None:
            warnings.append(f"Стр. 2, плашки под графиком: больше 3 ({len(pills)}), лишние отброшены")
        pills = pills[:3]

    count = len(pills)
    pill_gap = 26
    pill_w = 300 if count == 3 else (PAGE_W - 128 - pill_gap * (count - 1)) // count
    py = 774
    parts: list[str] = []

    for idx, pill in enumerate(pills):
        px = 64 + idx * (pill_w + pill_gap)
        accent = PALETTE["gold"] if pill.get("tone", "gold") == "gold" else PALETTE["terra"]
        label_txt, label_fsize = fit_single_line(
            str(pill.get("label", "")).upper(),
            [(20, 17.0), (26, 15.0)],
            max_chars=26,
            context=f"Стр. 2, плашка {idx + 1} (метка)",
            warnings=warnings,
        )
        dates_txt, dates_fsize = fit_single_line(
            pill.get("dates", ""),
            [(20, 24.0), (25, 21.0), (30, 18.5)],
            max_chars=30,
            context=f"Стр. 2, плашка {idx + 1} (даты)",
            warnings=warnings,
        )
        sub_txt, sub_fsize = fit_single_line(
            pill.get("sub", ""),
            [(25, 19.5), (30, 17.5), (36, 15.5)],
            max_chars=36,
            context=f"Стр. 2, плашка {idx + 1} (подпись)",
            warnings=warnings,
        )
        parts.append(f"""
  <defs>
    <clipPath id="pill-clip-{idx}">
      <rect x="{px}" y="{py}" width="{pill_w}" height="140" rx="22" ry="22"/>
    </clipPath>
  </defs>
  <rect x="{px}" y="{py}" width="{pill_w}" height="140" rx="22" ry="22"
        fill="{PALETTE['card_bg']}" stroke="{PALETTE['border']}" stroke-width="1.6"/>
  <rect x="{px}" y="{py}" width="{pill_w}" height="8" fill="{accent}" clip-path="url(#pill-clip-{idx})"/>
  <text x="{px + 22}" y="{py + 40}"
        font-family="{FONT_SANS}"
        font-weight="800" font-size="{label_fsize:g}" letter-spacing="1.6"
        fill="{accent}">{esc(label_txt)}</text>
  <text x="{px + 22}" y="{py + 80}"
        font-family="{FONT_DISPLAY}"
        font-weight="700" font-size="{dates_fsize:g}"
        fill="{PALETTE['ink']}">{esc(dates_txt)}</text>
  <text x="{px + 22}" y="{py + 115}"
        font-family="{FONT_SANS}"
        font-weight="500" font-size="{sub_fsize:g}"
        fill="{PALETTE['ink_soft']}">{esc(sub_txt)}</text>""")

    return "\n".join(parts)


def build_page_2_overview(
    profile: dict,
    curve: list[dict],
    *,
    warnings: list[str] | None = None,
) -> str:
    """Стр. 2 — Линия года, 3 главных ориентира и блок «Главное в двух словах»."""
    header = render_page_header(2, TOTAL_PAGES, profile.get("name", ""))
    footer = render_page_footer()
    chart_svg = build_year_line_svg(curve, profile, warnings=warnings)
    pills_svg = _render_overview_pills(profile, warnings=warnings)

    card_y = 938
    y_first = card_y + 98
    avail_h = 1438 - y_first - 42
    summary_lines, sum_fsize, sum_lh = fit_lines_in_height(
        profile.get("summary_plain", ""),
        [
            (25.5, 37.0, 58),
            (24.0, 35.0, 62),
            (22.5, 32.5, 66),
            (21.0, 30.0, 71),
            (19.5, 28.0, 76),
        ],
        avail_height=avail_h,
        context="Стр. 2, «Главное в двух словах»",
        warnings=warnings,
        soft_count=2,
    )
    sum_text_parts = [
        f'  <text x="114" y="{y_first + idx * sum_lh:.1f}" '
        f'font-family="{FONT_SANS}" font-weight="500" font-size="{sum_fsize:g}" '
        f'fill="{PALETTE["ink"]}">{esc(line)}</text>'
        for idx, line in enumerate(summary_lines)
    ]
    last_y = y_first + max(0, len(summary_lines) - 1) * sum_lh
    card_h = min(500, max(380, round((last_y - card_y) + 42)))

    body = f"""{header}

  <!-- Заголовок страницы -->
  <text x="64" y="154"
        font-family="{FONT_DISPLAY}"
        font-weight="700" font-size="54"
        fill="{PALETTE['ink']}">Твой 2027 на одном экране</text>
  <text x="64" y="200"
        font-family="{FONT_SANS}"
        font-weight="500" font-size="25"
        fill="{PALETTE['muted']}">Когда жать на газ, а когда поберечь силы и не рубить сплеча</text>

  <!-- Инфографика «Линия года» -->
{chart_svg}

  <!-- 3 главных ориентира -->
{pills_svg}

  <!-- Карточка «Главное в двух словах» -->
  <rect x="64" y="{card_y}" width="{PAGE_W - 128}" height="{card_h}" rx="26" ry="26"
        fill="{PALETTE['card_bg']}" stroke="{PALETTE['border']}" stroke-width="1.8"/>
  <rect x="88" y="{card_y + 30}" width="6" height="{card_h - 60}" rx="3" fill="{PALETTE['gold']}"/>

  <text x="114" y="{card_y + 56}"
        font-family="{FONT_DISPLAY}"
        font-weight="700" font-size="33"
        fill="{PALETTE['ink']}">Главное в двух словах</text>

{chr(10).join(sum_text_parts)}

{footer}"""
    return svg_document(body)
