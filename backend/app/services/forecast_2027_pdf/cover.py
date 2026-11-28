"""Стр. 1 — Обложка PDF-прогноза 2027 и выбор иллюстрации по знаку Солнца."""

from __future__ import annotations

import base64
from pathlib import Path

from .layout import (
    FONT_DISPLAY,
    FONT_SANS,
    PAGE_H,
    PAGE_W,
    PALETTE,
    esc,
    fit_single_line,
    render_star_divider,
)

ASSETS_DIR = Path(__file__).resolve().parents[2] / "assets" / "forecast_2027"
COVERS_DIR = ASSETS_DIR / "covers"

SIGN_COVER_SLUGS: dict[str, str] = {
    "овен": "aries",
    "aries": "aries",
    "телец": "taurus",
    "taurus": "taurus",
    "близнецы": "gemini",
    "gemini": "gemini",
    "рак": "cancer",
    "cancer": "cancer",
    "лев": "leo",
    "leo": "leo",
    "дева": "virgo",
    "virgo": "virgo",
    "весы": "libra",
    "libra": "libra",
    "скорпион": "scorpio",
    "scorpio": "scorpio",
    "стрелец": "sagittarius",
    "sagittarius": "sagittarius",
    "козерог": "capricorn",
    "capricorn": "capricorn",
    "водолей": "aquarius",
    "aquarius": "aquarius",
    "рыбы": "pisces",
    "pisces": "pisces",
}


def resolve_cover_path(sun_sign: str | None, covers_dir: Path | None = None) -> Path:
    """Возвращает файл обложки по знаку Солнца или fallback на default.jpg."""
    directory = covers_dir or COVERS_DIR
    slug = SIGN_COVER_SLUGS.get((sun_sign or "").strip().lower())
    if slug:
        candidate = directory / f"{slug}.jpg"
        if candidate.is_file():
            return candidate
    fallback = directory / "default.jpg"
    if fallback.is_file():
        return fallback
    raise FileNotFoundError(f"Не найдена обложка прогноза 2027 в каталоге {directory}")


def build_cover_meta_line(profile: dict) -> str:
    """Собирает мета-строку обложки; скрывает время рождения при has_birth_time=False."""
    parts: list[str] = []
    birth_date = str(profile.get("birth_date_human") or "").strip()
    if birth_date:
        parts.append(birth_date)
    birth_time = str(profile.get("birth_time") or "").strip()
    if profile.get("has_birth_time", True) and birth_time:
        parts.append(birth_time)
    city = str(profile.get("city") or "").strip()
    if city:
        parts.append(city)
    sign = str(profile.get("sun_sign_label") or "").strip()
    if sign:
        parts.append(sign)
    return "  ·  ".join(parts)


def build_page_1_cover(
    profile: dict,
    *,
    cover_path: Path | None = None,
    warnings: list[str] | None = None,
) -> str:
    """Собирает SVG первой страницы (тёмная обложка с опциональным слотом подарка)."""
    resolved_cover = cover_path or resolve_cover_path(profile.get("sun_sign_label"))
    img_b64 = base64.b64encode(resolved_cover.read_bytes()).decode("ascii")
    art_h = round(PAGE_W * 1200 / 896)
    art_y = -14

    name_text, name_fsize = fit_single_line(
        profile.get("name", ""),
        [(12, 76.0), (16, 66.0), (20, 56.0), (26, 46.0), (34, 38.0)],
        max_chars=34,
        context="Стр. 1, имя",
        warnings=warnings,
    )
    meta_text, meta_fsize = fit_single_line(
        build_cover_meta_line(profile),
        [(48, 24.0), (58, 21.5), (68, 19.5)],
        max_chars=68,
        context="Стр. 1, мета-строка",
        warnings=warnings,
    )

    gift_raw = str(profile.get("gift_from") or "").strip()
    if gift_raw:
        y_eyebrow, y_name, y_meta, y_gift, y_div, y_hook_start = (
            1054, 1130, 1178, 1220, 1250, 1296
        )
        gift_text, gift_fsize = fit_single_line(
            gift_raw,
            [(42, 25.0), (54, 22.0)],
            max_chars=54,
            context="Стр. 1, gift_from",
            warnings=warnings,
        )
        gift_svg = f"""
  <text x="{PAGE_W // 2}" y="{y_gift}"
        font-family="{FONT_DISPLAY}"
        font-style="italic" font-weight="500" font-size="{gift_fsize:g}"
        fill="{PALETTE['cover_gold_light']}" text-anchor="middle">{esc(gift_text)}</text>"""
    else:
        y_eyebrow, y_name, y_meta, y_div, y_hook_start = 1064, 1148, 1202, 1244, 1298
        gift_svg = ""

    raw_hooks = list(profile.get("cover_hook_lines") or [])
    if len(raw_hooks) > 3:
        if warnings is not None:
            warnings.append(f"Стр. 1, хук обложки: больше 3 строк ({len(raw_hooks)}), лишние отброшены")
        raw_hooks = raw_hooks[:3]

    hook_parts: list[str] = []
    for idx, raw_line in enumerate(raw_hooks):
        line_text, line_fsize = fit_single_line(
            raw_line,
            [(55, 28.0), (65, 24.5), (75, 22.0)],
            max_chars=75,
            context=f"Стр. 1, строка хука {idx + 1}",
            warnings=warnings,
        )
        y = y_hook_start + idx * 40
        hook_parts.append(
            f'  <text x="{PAGE_W // 2}" y="{y}" '
            f'font-family="{FONT_DISPLAY}" '
            f'font-style="italic" font-weight="500" font-size="{line_fsize:g}" '
            f'fill="{PALETTE["cover_cream"]}" text-anchor="middle">{esc(line_text)}</text>'
        )

    cx = PAGE_W // 2
    divider_svg = render_star_divider(
        cx,
        y_div,
        half_span=170,
        star_r=8.5,
        line_fill="url(#gold-grad)",
        star_fill=PALETTE["cover_gold_light"],
        opacity=0.72,
    )

    return f"""<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="{PAGE_W}" height="{PAGE_H}" viewBox="0 0 {PAGE_W} {PAGE_H}">
  <defs>
    <linearGradient id="gold-grad" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="#B98748"/>
      <stop offset="50%" stop-color="#F6DCA9"/>
      <stop offset="100%" stop-color="#B98748"/>
    </linearGradient>
    <linearGradient id="bottom-fade" x1="0%" y1="0%" x2="0%" y2="100%">
      <stop offset="0%" stop-color="#130E0A" stop-opacity="0"/>
      <stop offset="65%" stop-color="#130E0A" stop-opacity="0.86"/>
      <stop offset="100%" stop-color="#130E0A" stop-opacity="1"/>
    </linearGradient>
  </defs>

  <rect width="{PAGE_W}" height="{PAGE_H}" fill="{PALETTE['cover_bg']}"/>

  <image x="0" y="{art_y}" width="{PAGE_W}" height="{art_h}"
         preserveAspectRatio="xMidYMin meet"
         href="data:image/jpeg;base64,{img_b64}"/>

  <rect x="0" y="960" width="{PAGE_W}" height="175" fill="url(#bottom-fade)"/>

  <!-- Тонкая подарочная рамка -->
  <rect x="34" y="34" width="{PAGE_W - 68}" height="{PAGE_H - 68}" rx="18" ry="18"
        fill="none" stroke="{PALETTE['cover_gold']}" stroke-width="1.4" stroke-opacity="0.36"/>

  <!-- Надзаголовок -->
  <text x="{cx}" y="{y_eyebrow}"
        font-family="{FONT_SANS}"
        font-weight="700" font-size="21" letter-spacing="5.5"
        fill="{PALETTE['cover_gold']}" text-anchor="middle">ЛИЧНЫЙ ПРОГНОЗ НА 2027 ГОД</text>

  <!-- Имя -->
  <text x="{cx}" y="{y_name}"
        font-family="{FONT_DISPLAY}"
        font-weight="600" font-size="{name_fsize:g}" letter-spacing="1"
        fill="{PALETTE['cover_ivory']}" text-anchor="middle">{esc(name_text)}</text>

  <!-- Дата, время (если известно), город, знак -->
  <text x="{cx}" y="{y_meta}"
        xml:space="preserve"
        font-family="{FONT_SANS}"
        font-weight="500" font-size="{meta_fsize:g}" letter-spacing="0.6"
        fill="{PALETTE['cover_muted']}" text-anchor="middle">{esc(meta_text)}</text>
{gift_svg}

  <!-- Разделитель со звездой (rect вместо line, чтобы градиент работал в librsvg) -->
{divider_svg}

  <!-- Главный вердикт года -->
{chr(10).join(hook_parts)}

  <!-- Подпись сообщества -->
  <text x="{cx}" y="1466"
        font-family="{FONT_SANS}"
        font-weight="600" font-size="18.5" letter-spacing="3.2"
        fill="{PALETTE['cover_footer']}" text-anchor="middle">ЗВЕЗДОЧЁТ  ·  vk.ru/astrozvezdochet</text>
</svg>
"""
