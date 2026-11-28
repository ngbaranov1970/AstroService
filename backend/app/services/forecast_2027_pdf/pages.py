"""Стр. 3–7 — Сюжеты года, жизненные сферы и сезонные развороты."""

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
    render_light_title,
    render_page_footer,
    render_page_header,
    svg_document,
    tone_colors,
)

_THREE_CARD_CANDIDATES = (
    (24.0, 34.0, 61),
    (23.0, 32.5, 64),
    (22.0, 31.0, 67),
    (20.5, 29.0, 72),
    (19.0, 27.0, 77),
    (18.0, 25.5, 82),
)

_TWO_CARD_CANDIDATES = (
    (25.5, 37.5, 56),
    (24.5, 36.0, 58),
    (23.5, 34.5, 61),
    (22.0, 32.0, 65),
    (20.5, 29.5, 70),
    (19.0, 27.5, 75),
)

_SEASON_BODY_CANDIDATES = (
    (24.0, 34.5, 61),
    (23.0, 33.0, 64),
    (22.0, 31.0, 67),
    (20.5, 29.0, 72),
    (19.0, 27.0, 77),
    (18.0, 25.5, 82),
)


def build_cards_page(
    page_num: int,
    person_name: str,
    page_title: str,
    page_subtitle: str,
    cards: list[dict],
    *,
    warnings: list[str] | None = None,
) -> str:
    """Рендерит светлую страницу с 1–3 смысловыми карточками (Стр. 3 и Стр. 4)."""
    header = render_page_header(page_num, TOTAL_PAGES, person_name)
    intro = render_light_title(page_title, page_subtitle)
    footer = render_page_footer()

    cards_list = list(cards)
    if not cards_list:
        if warnings is not None:
            warnings.append(f"Стр. {page_num}: отсутствуют карточки")
        return svg_document(f"{header}\n{intro}\n{footer}")

    if len(cards_list) > 3:
        if warnings is not None:
            warnings.append(f"Стр. {page_num}: больше 3 карточек ({len(cards_list)}), лишние отброшены")
        cards_list = cards_list[:3]

    top_y = 228
    bottom_limit = 1434
    gap = 22 if len(cards_list) == 3 else 30
    avail_h = bottom_limit - top_y - gap * (len(cards_list) - 1)
    card_h = avail_h // len(cards_list)
    card_x = 64
    card_w = PAGE_W - 128

    candidates = _THREE_CARD_CANDIDATES if len(cards_list) == 3 else _TWO_CARD_CANDIDATES
    cards_svg_parts: list[str] = []
    cur_y = top_y

    for idx, card in enumerate(cards_list):
        accent, tip_bg = tone_colors(card.get("tone"))
        has_tip = bool(card.get("tip"))
        eyebrow_y = cur_y + 36
        title_y = cur_y + 76
        body_start_y = cur_y + 118
        bar_h = card_h - (110 if has_tip else 58)

        tip_h = 48
        tip_y = cur_y + card_h - tip_h - 16
        avail_body_h = (tip_y - 20 if has_tip else cur_y + card_h - 26) - body_start_y

        lines, fsize, line_h = fit_lines_in_height(
            card.get("body", ""),
            candidates,
            avail_height=avail_body_h,
            context=f"Стр. {page_num}, карточка {idx + 1}",
            warnings=warnings,
            soft_count=3,
        )
        body_svg = [
            f'  <text x="{card_x + 50}" y="{body_start_y + l_idx * line_h:.1f}" '
            f'font-family="{FONT_SANS}" font-weight="500" font-size="{fsize:g}" '
            f'fill="{PALETTE["ink"]}">{esc(line)}</text>'
            for l_idx, line in enumerate(lines)
        ]

        title_text, title_fsize = fit_single_line(
            card.get("title", ""),
            [(45, 30.5), (53, 28.0), (60, 25.5), (68, 23.0)],
            max_chars=68,
            context=f"Стр. {page_num}, заголовок карточки {idx + 1}",
            warnings=warnings,
        )
        eyebrow_text, eyebrow_fsize = fit_single_line(
            card.get("eyebrow", ""),
            [(56, 17.5), (68, 15.5)],
            max_chars=68,
            context=f"Стр. {page_num}, метка карточки {idx + 1}",
            warnings=warnings,
        )

        tip_svg = ""
        if has_tip:
            tip_label = str(card.get("tip_label") or "Ориентир:").strip()
            tip_text_raw = str(card.get("tip") or "")
            max_tip_body = max(20, 96 - len(tip_label) - 1)
            tip_body, _ = fit_single_line(
                tip_text_raw,
                [(max_tip_body, 19.5)],
                max_chars=max_tip_body,
                context=f"Стр. {page_num}, ориентир карточки {idx + 1}",
                warnings=warnings,
            )
            full_tip_len = len(tip_label) + 1 + len(tip_body)
            tip_fsize = (
                19.5 if full_tip_len <= 66
                else (18.2 if full_tip_len <= 76 else (16.8 if full_tip_len <= 86 else 15.5))
            )
            tip_svg = f"""
  <rect x="{card_x + 28}" y="{tip_y}" width="{card_w - 56}" height="{tip_h}" rx="14" ry="14"
        fill="{tip_bg}" stroke="{PALETTE['border']}" stroke-width="1"/>
  <text x="{card_x + 46}" y="{tip_y + 31}"
        font-family="{FONT_SANS}"
        font-size="{tip_fsize:g}" fill="{PALETTE['ink']}">
    <tspan font-weight="800" fill="{accent}">{esc(tip_label)} </tspan>
    <tspan font-weight="600">{esc(tip_body)}</tspan>
  </text>"""

        cards_svg_parts.append(f"""
  <!-- Карточка {idx + 1} -->
  <rect x="{card_x}" y="{cur_y}" width="{card_w}" height="{card_h}" rx="26" ry="26"
        fill="{PALETTE['card_bg']}" stroke="{PALETTE['border']}" stroke-width="1.8"/>
  <rect x="{card_x + 24}" y="{cur_y + 30}" width="6" height="{bar_h}" rx="3" fill="{accent}"/>

  <text x="{card_x + 50}" y="{eyebrow_y}"
        font-family="{FONT_SANS}"
        font-weight="800" font-size="{eyebrow_fsize:g}" letter-spacing="1.8"
        fill="{accent}">{esc(eyebrow_text)}</text>

  <text x="{card_x + 50}" y="{title_y}"
        font-family="{FONT_DISPLAY}"
        font-weight="700" font-size="{title_fsize:g}"
        fill="{PALETTE['ink']}">{esc(title_text)}</text>

{chr(10).join(body_svg)}
{tip_svg}""")
        cur_y += card_h + gap

    return svg_document(f"{header}\n{intro}\n{chr(10).join(cards_svg_parts)}\n{footer}")


def build_page_3_themes(profile: dict, *, warnings: list[str] | None = None) -> str:
    """Стр. 3 — Главные сюжеты года (скрывает карточку Соляра без времени рождения)."""
    cards = list(profile.get("themes_cards") or [])
    if not profile.get("has_birth_time", True):
        cards = [c for c in cards if not c.get("requires_birth_time")]
    subtitle = (
        "Три большие линии, вокруг которых крутится весь 2027-й"
        if len(cards) == 3
        else "Главные линии, вокруг которых крутится весь 2027-й"
    )
    return build_cards_page(
        page_num=3,
        person_name=profile.get("name", ""),
        page_title="Главные сюжеты твоего года",
        page_subtitle=subtitle,
        cards=cards,
        warnings=warnings,
    )


def build_page_4_spheres(profile: dict, *, warnings: list[str] | None = None) -> str:
    """Стр. 4 — Деньги, близкие и силы."""
    return build_cards_page(
        page_num=4,
        person_name=profile.get("name", ""),
        page_title="Деньги, близкие и твои силы",
        page_subtitle="Как прожить 2027-й с прибылью и не сжечь нервы по дороге",
        cards=list(profile.get("spheres_cards") or []),
        warnings=warnings,
    )


def build_seasons_page(
    page_num: int,
    person_name: str,
    page_title: str,
    page_subtitle: str,
    season_cards: list[dict],
    *,
    warnings: list[str] | None = None,
) -> str:
    """Рендерит страницу с двумя сезонными карточками и блоком главных дат."""
    header = render_page_header(page_num, TOTAL_PAGES, person_name)
    intro = render_light_title(page_title, page_subtitle)
    footer = render_page_footer()

    cards_list = list(season_cards)
    if len(cards_list) != 2:
        if warnings is not None:
            warnings.append(f"Стр. {page_num}: ожидалось 2 карточки сезона, получено {len(cards_list)}")
        cards_list = cards_list[:2]
    if not cards_list:
        return svg_document(f"{header}\n{intro}\n{footer}")

    top_y = 226
    bottom_limit = 1434
    gap = 28
    card_h = (bottom_limit - top_y - gap) // 2
    card_x = 64
    card_w = PAGE_W - 128

    cards_svg: list[str] = []
    cur_y = top_y

    for idx, sc in enumerate(cards_list):
        accent, box_bg = tone_colors(sc.get("tone"))
        eyebrow_y = cur_y + 38
        title_y = cur_y + 80
        body_start_y = cur_y + 124
        box_h = 172
        box_y = cur_y + card_h - box_h - 20
        avail_body_h = (box_y - 24) - body_start_y

        lines, fsize, line_h = fit_lines_in_height(
            sc.get("body", ""),
            _SEASON_BODY_CANDIDATES,
            avail_height=avail_body_h,
            context=f"Стр. {page_num}, сезон {idx + 1}",
            warnings=warnings,
            soft_count=3,
        )
        body_parts = [
            f'  <text x="{card_x + 50}" y="{body_start_y + l_i * line_h:.1f}" '
            f'font-family="{FONT_SANS}" font-weight="500" font-size="{fsize:g}" '
            f'fill="{PALETTE["ink"]}">{esc(line)}</text>'
            for l_i, line in enumerate(lines)
        ]

        title_text, title_fsize = fit_single_line(
            sc.get("title", ""),
            [(44, 31.5), (52, 29.0), (60, 26.5), (68, 24.0)],
            max_chars=68,
            context=f"Стр. {page_num}, заголовок сезона {idx + 1}",
            warnings=warnings,
        )
        eyebrow_text, eyebrow_fsize = fit_single_line(
            sc.get("eyebrow", ""),
            [(56, 17.5), (68, 15.5)],
            max_chars=68,
            context=f"Стр. {page_num}, метка сезона {idx + 1}",
            warnings=warnings,
        )

        dates_title = sc.get("dates_title", "ГЛАВНЫЕ ДАТЫ СЕЗОНА")
        date_rows_svg: list[str] = []
        for r_i, d_item in enumerate(list(sc.get("dates") or [])[:3]):
            ry = box_y + 80 + r_i * 37
            d_range, range_fsize = fit_single_line(
                d_item.get("range", ""),
                [(17, 19.5), (21, 17.5), (25, 15.8)],
                max_chars=25,
                context=f"Стр. {page_num}, сезон {idx + 1}, дата {r_i + 1}",
                warnings=warnings,
            )
            d_desc, desc_fsize = fit_single_line(
                d_item.get("desc", ""),
                [(50, 19.5), (58, 18.3), (65, 17.2), (74, 15.8)],
                max_chars=74,
                context=f"Стр. {page_num}, сезон {idx + 1}, описание даты {r_i + 1}",
                warnings=warnings,
            )
            date_rows_svg.append(f"""
  <circle cx="{card_x + 52}" cy="{ry - 6.5}" r="4.5" fill="{accent}"/>
  <text x="{card_x + 68}" y="{ry}"
        font-family="{FONT_SANS}"
        font-weight="700" font-size="{range_fsize:g}"
        fill="{PALETTE['ink']}">{esc(d_range)}</text>
  <text x="{card_x + 266}" y="{ry}"
        font-family="{FONT_SANS}"
        font-weight="500" font-size="{desc_fsize:g}"
        fill="{PALETTE['ink_soft']}">{esc(d_desc)}</text>""")

        bar_h = box_y - (cur_y + 30) - 16
        cards_svg.append(f"""
  <!-- Сезон {idx + 1} -->
  <rect x="{card_x}" y="{cur_y}" width="{card_w}" height="{card_h}" rx="26" ry="26"
        fill="{PALETTE['card_bg']}" stroke="{PALETTE['border']}" stroke-width="1.8"/>
  <rect x="{card_x + 24}" y="{cur_y + 30}" width="6" height="{bar_h}" rx="3" fill="{accent}"/>

  <text x="{card_x + 50}" y="{eyebrow_y}"
        font-family="{FONT_SANS}"
        font-weight="800" font-size="{eyebrow_fsize:g}" letter-spacing="1.8"
        fill="{accent}">{esc(eyebrow_text)}</text>

  <text x="{card_x + 50}" y="{title_y}"
        font-family="{FONT_DISPLAY}"
        font-weight="700" font-size="{title_fsize:g}"
        fill="{PALETTE['ink']}">{esc(title_text)}</text>

{chr(10).join(body_parts)}

  <!-- Плашка главных дат сезона -->
  <rect x="{card_x + 28}" y="{box_y}" width="{card_w - 56}" height="{box_h}" rx="18" ry="18"
        fill="{box_bg}" stroke="{PALETTE['border']}" stroke-width="1.2"/>
  <text x="{card_x + 48}" y="{box_y + 33}"
        font-family="{FONT_SANS}"
        font-weight="800" font-size="16.5" letter-spacing="1.8"
        fill="{accent}">{esc(dates_title)}</text>
  <rect x="{card_x + 48}" y="{box_y + 47}" width="{card_w - 96}" height="1" fill="{PALETTE['border']}" opacity="0.8"/>
{chr(10).join(date_rows_svg)}""")
        cur_y += card_h + gap

    return svg_document(f"{header}\n{intro}\n{chr(10).join(cards_svg)}\n{footer}")


def build_page_5_seasons(profile: dict, *, warnings: list[str] | None = None) -> str:
    """Стр. 5 — Зима и весна 2027."""
    return build_seasons_page(
        5,
        profile.get("name", ""),
        "Год по сезонам: зима и весна",
        "Первое полугодие — пройти шторм с холодной головой и выйти на разгон",
        list(profile.get("seasons_p5") or []),
        warnings=warnings,
    )


def build_page_6_seasons(profile: dict, *, warnings: list[str] | None = None) -> str:
    """Стр. 6 — Лето и осень 2027."""
    return build_seasons_page(
        6,
        profile.get("name", ""),
        "Год по сезонам: лето и осень",
        "Второе полугодие — поймать августовский ветер и спокойно набрать высоту",
        list(profile.get("seasons_p6") or []),
        warnings=warnings,
    )


def build_page_7_seasons(profile: dict, *, warnings: list[str] | None = None) -> str:
    """Стр. 7 — Финиш года и окна передышки."""
    return build_seasons_page(
        7,
        profile.get("name", ""),
        "Финиш года и окна передышки",
        "Как забрать максимум в декабре и когда лучше брать отпуск в 2027-м",
        list(profile.get("seasons_p7") or []),
        warnings=warnings,
    )
