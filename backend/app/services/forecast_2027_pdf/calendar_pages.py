"""Стр. 8–10 — Календари возможностей/рисков, поворотные точки и финальные правила."""

from __future__ import annotations

from .layout import (
    FONT_DISPLAY,
    FONT_SANS,
    PAGE_W,
    PALETTE,
    TOTAL_PAGES,
    esc,
    fit_lines,
    fit_single_line,
    render_light_title,
    render_page_footer,
    render_page_header,
    render_star_divider,
    svg_document,
)


def build_page_8_calendar_green(profile: dict, *, warnings: list[str] | None = None) -> str:
    """Стр. 8 — 6 лучших окон возможностей 2027 года."""
    header = render_page_header(8, TOTAL_PAGES, profile.get("name", ""))
    intro = render_light_title(
        "Календарь: зелёный свет",
        "Шпаргалка в телефон: 6 лучших окон 2027 года для сделок, стартов и покупок",
        sub_size=24.5,
    )
    footer = render_page_footer()

    emerald = PALETTE["emerald"]
    emerald_bg = PALETTE["emerald_bg"]
    emerald_border = PALETTE["emerald_border"]
    card_x, card_y = 64, 226
    card_w, card_h = PAGE_W - 128, 1206

    items = list(profile.get("calendar_green") or [])
    if len(items) != 6:
        if warnings is not None:
            warnings.append(f"Стр. 8, зелёный календарь: ожидалось 6 окон, получено {len(items)}")
        items = items[:6]

    rows_start_y = card_y + 92
    row_h = 166
    row_gap = 16
    rows_svg: list[str] = []

    for idx, item in enumerate(items):
        ry = rows_start_y + idx * (row_h + row_gap)
        rx = card_x + 28
        rw = card_w - 56

        desc_lines, desc_fsize, desc_lh = fit_lines(
            item.get("desc", ""),
            [(21.5, 33.0, 66), (20.0, 30.0, 72), (18.5, 28.0, 78), (17.0, 26.0, 85)],
            max_lines=2,
            context=f"Стр. 8, окно {idx + 1}",
            warnings=warnings,
            soft_count=1,
        )
        desc_svg_parts = [
            f'  <text x="{rx + 26}" y="{ry + 104 + l_i * desc_lh:.1f}" '
            f'font-family="{FONT_SANS}" font-weight="500" font-size="{desc_fsize:g}" '
            f'fill="{PALETTE["ink_soft"]}">{esc(dline)}</text>'
            for l_i, dline in enumerate(desc_lines)
        ]

        range_text, range_fsize = fit_single_line(
            item.get("range", ""),
            [(17, 19.5), (21, 17.5), (25, 15.8)],
            max_chars=25,
            context=f"Стр. 8, окно {idx + 1} (даты)",
            warnings=warnings,
        )
        title_text, title_fsize = fit_single_line(
            item.get("title", ""),
            [(34, 26.0), (42, 23.5), (50, 21.0)],
            max_chars=50,
            context=f"Стр. 8, окно {idx + 1} (заголовок)",
            warnings=warnings,
        )
        rows_svg.append(f"""
  <rect x="{rx}" y="{ry}" width="{rw}" height="{row_h}" rx="18" ry="18"
        fill="{emerald_bg}" stroke="{emerald_border}" stroke-width="1.4"/>
  <rect x="{rx + 22}" y="{ry + 22}" width="218" height="44" rx="12" ry="12" fill="{emerald}"/>
  <text x="{rx + 131}" y="{ry + 51}"
        font-family="{FONT_SANS}"
        font-weight="700" font-size="{range_fsize:g}"
        fill="#FFFDF9" text-anchor="middle">{esc(range_text)}</text>
  <text x="{rx + 260}" y="{ry + 53}"
        font-family="{FONT_DISPLAY}"
        font-weight="700" font-size="{title_fsize:g}"
        fill="{PALETTE['ink']}">{esc(title_text)}</text>
{chr(10).join(desc_svg_parts)}""")

    body = f"""{header}
{intro}

  <rect x="{card_x}" y="{card_y}" width="{card_w}" height="{card_h}" rx="26" ry="26"
        fill="{PALETTE['card_bg']}" stroke="{PALETTE['border']}" stroke-width="1.8"/>

  <!-- Векторный маркер зелёного окна -->
  <circle cx="{card_x + 42}" cy="{card_y + 43}" r="10" fill="{emerald}" fill-opacity="0.22"/>
  <circle cx="{card_x + 42}" cy="{card_y + 43}" r="6" fill="{emerald}"/>
  <text x="{card_x + 64}" y="{card_y + 50}"
        font-family="{FONT_SANS}"
        font-weight="800" font-size="18.5" letter-spacing="1.8"
        fill="{emerald}">ОКНА ВОЗМОЖНОСТЕЙ  ·  КОГДА ДЕЙСТВОВАТЬ СМЕЛО</text>
  <rect x="{card_x + 28}" y="{card_y + 70}" width="{card_w - 56}" height="1.2" fill="{PALETTE['border']}"/>

{chr(10).join(rows_svg)}

{footer}"""
    return svg_document(body)


def _render_four_rows_card(
    *,
    card_x: int,
    card_w: int,
    card_h: int,
    cy: int,
    heading: str,
    accent: str,
    row_bg: str,
    row_border: str,
    icon_kind: str,
    rows: list[dict],
    warnings: list[str] | None,
) -> str:
    """Рендерит одну из двух четырёхстрочных карточек Стр. 9."""
    rows_list = list(rows)
    if len(rows_list) != 4:
        if warnings is not None:
            warnings.append(f"Стр. 9 ({heading}): ожидалось 4 строки, получено {len(rows_list)}")
        rows_list = rows_list[:4]

    cx_i, cy_i = card_x + 42, cy + 42
    if icon_kind == "diamond":
        pts = f"{cx_i},{cy_i - 9} {cx_i + 9},{cy_i} {cx_i},{cy_i + 9} {cx_i - 9},{cy_i}"
    else:
        pts = (
            f"{cx_i},{cy_i - 10} {cx_i + 3},{cy_i - 3} {cx_i + 10},{cy_i} "
            f"{cx_i + 3},{cy_i + 3} {cx_i},{cy_i + 10} {cx_i - 3},{cy_i + 3} "
            f"{cx_i - 10},{cy_i} {cx_i - 3},{cy_i - 3}"
        )
    icon_svg = f'<polygon points="{pts}" fill="{accent}"/>'

    r_parts: list[str] = []
    r_start = cy + 84
    r_h = 112
    r_gap = 12
    for idx, r in enumerate(rows_list):
        ry = r_start + idx * (r_h + r_gap)
        rx = card_x + 28
        rw = card_w - 56

        dlines, desc_fsize, desc_lh = fit_lines(
            r.get("desc", ""),
            [(19.5, 28.0, 52), (18.0, 26.0, 57), (16.5, 24.0, 63)],
            max_lines=2,
            context=f"Стр. 9 ({heading}), строка {idx + 1}",
            warnings=warnings,
            soft_count=1,
        )
        t_y, d_y0 = (ry + 45, ry + 81) if len(dlines) == 1 else (ry + 34, ry + 66)

        d_svg = [
            f'  <text x="{rx + 236}" y="{d_y0 + li * desc_lh:.1f}" '
            f'font-family="{FONT_SANS}" font-weight="500" font-size="{desc_fsize:g}" '
            f'fill="{PALETTE["ink_soft"]}">{esc(dl)}</text>'
            for li, dl in enumerate(dlines)
        ]
        range_text, range_fsize = fit_single_line(
            r.get("range", ""),
            [(16, 18.5), (20, 16.5), (24, 15.0)],
            max_chars=24,
            context=f"Стр. 9 ({heading}), строка {idx + 1} (даты)",
            warnings=warnings,
        )
        title_text, title_fsize = fit_single_line(
            r.get("title", ""),
            [(38, 23.5), (46, 21.0), (54, 19.0)],
            max_chars=54,
            context=f"Стр. 9 ({heading}), строка {idx + 1} (заголовок)",
            warnings=warnings,
        )
        r_parts.append(f"""
  <rect x="{rx}" y="{ry}" width="{rw}" height="{r_h}" rx="16" ry="16"
        fill="{row_bg}" stroke="{row_border}" stroke-width="1.2"/>
  <rect x="{rx + 18}" y="{ry + 33}" width="198" height="44" rx="11" ry="11" fill="{accent}"/>
  <text x="{rx + 117}" y="{ry + 61}"
        font-family="{FONT_SANS}"
        font-weight="700" font-size="{range_fsize:g}"
        fill="#FFFDF9" text-anchor="middle">{esc(range_text)}</text>
  <text x="{rx + 236}" y="{t_y}"
        font-family="{FONT_DISPLAY}"
        font-weight="700" font-size="{title_fsize:g}"
        fill="{PALETTE['ink']}">{esc(title_text)}</text>
{chr(10).join(d_svg)}""")

    return f"""
  <rect x="{card_x}" y="{cy}" width="{card_w}" height="{card_h}" rx="26" ry="26"
        fill="{PALETTE['card_bg']}" stroke="{PALETTE['border']}" stroke-width="1.8"/>
  {icon_svg}
  <text x="{card_x + 64}" y="{cy + 49}"
        font-family="{FONT_SANS}"
        font-weight="800" font-size="18" letter-spacing="1.8"
        fill="{accent}">{esc(heading)}</text>
  <rect x="{card_x + 28}" y="{cy + 68}" width="{card_w - 56}" height="1.2" fill="{PALETTE['border']}"/>
{chr(10).join(r_parts)}"""


def build_page_9_calendar_amber_pivots(
    profile: dict,
    *,
    warnings: list[str] | None = None,
) -> str:
    """Стр. 9 — Периоды осторожности и поворотные точки года."""
    header = render_page_header(9, TOTAL_PAGES, profile.get("name", ""))
    intro = render_light_title(
        "Осторожность и повороты",
        "Когда не идти на таран и в какие даты решается сюжет твоего года",
        sub_size=24.5,
    )
    footer = render_page_footer()

    card_x = 64
    card_w = PAGE_W - 128
    top_y = 226
    gap = 26
    card_h = (1434 - top_y - gap) // 2

    has_time = bool(profile.get("has_birth_time", True))
    pivots: list[dict] = []
    for pv in list(profile.get("calendar_pivots") or []):
        if has_time:
            pivots.append(pv)
        else:
            pivots.append({
                **pv,
                "range": pv.get("alt_no_time_range") or pv.get("range", ""),
                "desc": pv.get("alt_no_time_desc") or pv.get("desc", ""),
            })

    c1_svg = _render_four_rows_card(
        card_x=card_x,
        card_w=card_w,
        card_h=card_h,
        cy=top_y,
        heading="ПЕРИОДЫ ОСТОРОЖНОСТИ  ·  КОГДА ПОБЕРЕЧЬ НЕРВЫ",
        accent=PALETTE["terra"],
        row_bg=PALETTE["terra_bg"],
        row_border=PALETTE["terra_border"],
        icon_kind="diamond",
        rows=list(profile.get("calendar_amber") or []),
        warnings=warnings,
    )
    c2_svg = _render_four_rows_card(
        card_x=card_x,
        card_w=card_w,
        card_h=card_h,
        cy=top_y + card_h + gap,
        heading="ПОВОРОТНЫЕ ТОЧКИ ГОДА  ·  ГЛАВНЫЕ РАЗВИЛКИ",
        accent=PALETTE["gold"],
        row_bg=PALETTE["gold_bg"],
        row_border=PALETTE["gold_border"],
        icon_kind="star",
        rows=pivots,
        warnings=warnings,
    )

    return svg_document(f"{header}\n{intro}\n{c1_svg}\n{c2_svg}\n{footer}")


def build_page_10_finale(profile: dict, *, warnings: list[str] | None = None) -> str:
    """Стр. 10 — Три правила 2027 года и финальная авторская плашка сообщества."""
    header = render_page_header(10, TOTAL_PAGES, profile.get("name", ""))
    intro = render_light_title(
        "Три правила твоего 2027 года",
        "Короткая личная памятка, к которой стоит возвращаться в спорный момент",
        sub_size=24.5,
    )
    footer = render_page_footer()

    rules = list(profile.get("three_rules") or [])
    if len(rules) != 3:
        if warnings is not None:
            warnings.append(f"Стр. 10, три правила: ожидалось 3, получено {len(rules)}")
        rules = rules[:3]

    card_x = 64
    card_w = PAGE_W - 128
    top_y = 226
    rule_h = 296
    rule_gap = 22
    rules_svg: list[str] = []

    for idx, rule in enumerate(rules):
        ry = top_y + idx * (rule_h + rule_gap)
        num_str = f"0{idx + 1}"
        rlines, body_fsize, body_lh = fit_lines(
            rule.get("body", ""),
            [(23.0, 34.0, 53), (21.5, 32.0, 57), (20.0, 30.0, 62), (18.5, 28.0, 67)],
            max_lines=5,
            context=f"Стр. 10, правило {idx + 1}",
            warnings=warnings,
            soft_count=1,
        )
        r_body_parts = [
            f'  <text x="{card_x + 158}" y="{ry + 112 + li * body_lh:.1f}" '
            f'font-family="{FONT_SANS}" font-weight="500" font-size="{body_fsize:g}" '
            f'fill="{PALETTE["ink"]}">{esc(rl)}</text>'
            for li, rl in enumerate(rlines)
        ]
        title_text, title_fsize = fit_single_line(
            rule.get("title", ""),
            [(38, 29.5), (46, 27.0), (54, 24.0)],
            max_chars=54,
            context=f"Стр. 10, правило {idx + 1} (заголовок)",
            warnings=warnings,
        )
        rules_svg.append(f"""
  <rect x="{card_x}" y="{ry}" width="{card_w}" height="{rule_h}" rx="26" ry="26"
        fill="{PALETTE['card_bg']}" stroke="{PALETTE['border']}" stroke-width="1.8"/>
  <text x="{card_x + 76}" y="{ry + 98}"
        font-family="{FONT_DISPLAY}"
        font-weight="700" font-size="60"
        fill="{PALETTE['gold']}" text-anchor="middle">{num_str}</text>
  <rect x="{card_x + 130}" y="{ry + 36}" width="2" height="{rule_h - 72}" fill="{PALETTE['border']}"/>

  <text x="{card_x + 158}" y="{ry + 66}"
        font-family="{FONT_DISPLAY}"
        font-weight="700" font-size="{title_fsize:g}"
        fill="{PALETTE['ink']}">{esc(title_text)}</text>
{chr(10).join(r_body_parts)}""")

    outro_y = top_y + 3 * rule_h + 2 * rule_gap + 28
    outro_h = 242
    cx = PAGE_W // 2
    star_y = outro_y + 38

    wish_lines, wish_fsize, _ = fit_lines(
        profile.get("finale_wish", ""),
        [(25.0, 34.0, 48), (23.0, 32.0, 54), (21.0, 30.0, 60)],
        max_lines=2,
        context="Стр. 10, финальное пожелание",
        warnings=warnings,
        soft_count=1,
    )
    wish_svg_parts: list[str] = []
    if len(wish_lines) <= 1:
        wish_text = wish_lines[0] if wish_lines else ""
        wish_svg_parts.append(
            f'  <text x="{cx}" y="{outro_y + 94}" '
            f'font-family="{FONT_DISPLAY}" '
            f'font-style="italic" font-weight="500" font-size="{wish_fsize:g}" '
            f'fill="{PALETTE["cover_cream"]}" text-anchor="middle">{esc(wish_text)}</text>'
        )
        brand_y, qa_y = outro_y + 150, outro_y + 194
    else:
        for wi, wl in enumerate(wish_lines[:2]):
            wish_svg_parts.append(
                f'  <text x="{cx}" y="{outro_y + 80 + wi * 34}" '
                f'font-family="{FONT_DISPLAY}" '
                f'font-style="italic" font-weight="500" font-size="{min(wish_fsize, 24.5):g}" '
                f'fill="{PALETTE["cover_cream"]}" text-anchor="middle">{esc(wl)}</text>'
            )
        brand_y, qa_y = outro_y + 162, outro_y + 202

    divider_svg = render_star_divider(
        cx,
        star_y,
        half_span=140,
        star_r=8.0,
        line_fill=PALETTE["cover_gold"],
        star_fill=PALETTE["cover_gold_light"],
        opacity=0.65,
    )

    body = f"""{header}
{intro}

{chr(10).join(rules_svg)}

  <!-- Финальная авторская карточка «Звездочёт» -->
  <rect x="{card_x}" y="{outro_y}" width="{card_w}" height="{outro_h}" rx="26" ry="26"
        fill="#17110C" stroke="{PALETTE['cover_gold']}" stroke-width="1.5"/>
{divider_svg}

{chr(10).join(wish_svg_parts)}

  <text x="{cx}" y="{brand_y}"
        font-family="{FONT_SANS}"
        font-weight="700" font-size="20" letter-spacing="1.5"
        fill="{PALETTE['cover_gold']}" text-anchor="middle">СООБЩЕСТВО «ЗВЕЗДОЧЁТ»  ·  vk.ru/astrozvezdochet</text>

  <text x="{cx}" y="{qa_y}"
        font-family="{FONT_SANS}"
        font-weight="500" font-size="19"
        fill="{PALETTE['cover_muted']}" text-anchor="middle">Остались 2–3 вопроса по твоему прогнозу? Просто напиши нам в личные сообщения группы.</text>

{footer}"""
    return svg_document(body)
