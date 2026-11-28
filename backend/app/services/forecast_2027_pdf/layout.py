"""Общие константы, палитра, перенос текста и автоподбор кегля для PDF-прогноза 2027."""

from __future__ import annotations

import html
from collections.abc import Sequence

PAGE_W = 1080
PAGE_H = 1528
TOTAL_PAGES = 10

FONT_DISPLAY = "Noto Serif Display, Noto Serif, serif"
FONT_SANS = "Open Sans, Noto Sans, sans-serif"

PALETTE = {
    # Тёмная обложка и финальная карточка
    "cover_bg": "#130E0A",
    "cover_gold_light": "#F5D9A6",
    "cover_gold": "#D8A668",
    "cover_gold_dim": "#8E6F4B",
    "cover_ivory": "#FAF3E8",
    "cover_cream": "#F0DFC5",
    "cover_muted": "#C5AE95",
    "cover_footer": "#8E7660",
    # Светлые внутренние страницы
    "paper_bg": "#F7F1E6",
    "card_bg": "#FFFDF9",
    "card_warm": "#F1E7D6",
    "border": "#E0D2BE",
    "border_strong": "#CEB99E",
    "ink": "#261E1B",
    "ink_soft": "#4A3D36",
    "muted": "#7D6B5D",
    "gold": "#C48428",
    "gold_fill": "#E2A94B",
    "gold_bg": "#FBF3E2",
    "gold_border": "#E6D5B6",
    "terra": "#B64932",
    "terra_fill": "#D46850",
    "terra_bg": "#FBECE8",
    "terra_border": "#E9CFC8",
    "emerald": "#366E51",
    "emerald_bg": "#F1F7F3",
    "emerald_border": "#CFE0D5",
}

HANGING_PREPS = frozenset({
    "в", "во", "и", "к", "ко", "с", "со", "у", "о", "об",
    "а", "но", "не", "ни", "на", "по", "за", "из", "от", "до",
})


def esc(value: object) -> str:
    """Экранирует строку для безопасной подстановки в XML/SVG."""
    return html.escape(str(value), quote=True)


def tone_colors(tone: str | None) -> tuple[str, str]:
    """Возвращает пару (акцент, светлый фон) для тона 'gold' или 'terra'."""
    if tone == "terra":
        return PALETTE["terra"], PALETTE["terra_bg"]
    return PALETTE["gold"], PALETTE["gold_bg"]


def wrap_ru(text: str, max_chars: int) -> list[str]:
    """Переносит русский текст по ширине без висячих предлогов."""
    words = text.split()
    if not words:
        return []
    glued: list[str] = []
    i = 0
    while i < len(words):
        w = words[i]
        if w.lower() in HANGING_PREPS and i + 1 < len(words):
            glued.append(f"{w} {words[i + 1]}")
            i += 2
        else:
            glued.append(w)
            i += 1

    lines: list[str] = []
    cur = glued[0]
    for token in glued[1:]:
        if len(cur) + 1 + len(token) <= max_chars:
            cur = f"{cur} {token}"
        else:
            lines.append(cur)
            cur = token
    lines.append(cur)
    return lines


def truncate_line(line: str, max_chars: int) -> str:
    """Обрезает строку до max_chars символов с многоточием по границе слова."""
    clean = " ".join(line.split())
    if len(clean) <= max_chars:
        return clean
    if max_chars <= 1:
        return "…"[:max_chars]
    cut = clean[: max_chars - 1].rstrip()
    space_pos = cut.rfind(" ")
    if space_pos >= max_chars // 2:
        cut = cut[:space_pos].rstrip()
    trimmed = cut.rstrip(" ,;:-—–")
    return f"{trimmed or cut}…"


def _clip_overflow(
    lines: list[str],
    max_lines: int,
    max_chars: int,
    context: str,
    warnings: list[str] | None,
) -> list[str]:
    """Обрезает список строк до max_lines и гарантирует многоточие в конце."""
    if warnings is not None:
        warnings.append(
            f"{context}: переполнение ({len(lines)} > {max_lines} стр.), текст обрезан с «…»"
        )
    clipped = list(lines[:max_lines])
    if not clipped:
        return []
    clipped[-1] = truncate_line(clipped[-1], max_chars)
    if not clipped[-1].endswith("…"):
        base = clipped[-1][: max(1, max_chars - 1)].rstrip(" ,;:-—–")
        clipped[-1] = f"{base}…"
    return clipped


def fit_lines(
    text: str,
    candidates: Sequence[tuple[float, float, int]],
    max_lines: int,
    *,
    context: str,
    warnings: list[str] | None = None,
    soft_count: int | None = None,
) -> tuple[list[str], float, float]:
    """Подбирает кегль под лимит строк; при переполнении сжимает или обрезает с «…»."""
    for idx, (fsize, line_h, mchars) in enumerate(candidates):
        lines = wrap_ru(text, max_chars=mchars)
        if len(lines) <= max_lines:
            if soft_count is not None and idx >= soft_count and warnings is not None:
                warnings.append(
                    f"{context}: текст ужат до кегля {fsize:g} ({len(lines)} стр.), лучше сократить"
                )
            return lines, fsize, line_h

    fsize, line_h, mchars = candidates[-1]
    lines = wrap_ru(text, max_chars=mchars)
    return _clip_overflow(lines, max_lines, mchars, context, warnings), fsize, line_h


def fit_lines_in_height(
    text: str,
    candidates: Sequence[tuple[float, float, int]],
    avail_height: float,
    *,
    context: str,
    warnings: list[str] | None = None,
    soft_count: int | None = None,
) -> tuple[list[str], float, float]:
    """Подбирает кегль под доступную высоту блока, не допуская наезда на нижний край."""
    for idx, (fsize, line_h, mchars) in enumerate(candidates):
        max_lines = max(1, int(avail_height // line_h) + 1)
        lines = wrap_ru(text, max_chars=mchars)
        if len(lines) <= max_lines:
            if soft_count is not None and idx >= soft_count and warnings is not None:
                warnings.append(
                    f"{context}: текст ужат до кегля {fsize:g} ({len(lines)} стр.), лучше сократить"
                )
            return lines, fsize, line_h

    fsize, line_h, mchars = candidates[-1]
    max_lines = max(1, int(avail_height // line_h) + 1)
    lines = wrap_ru(text, max_chars=mchars)
    return _clip_overflow(lines, max_lines, mchars, context, warnings), fsize, line_h


def fit_single_line(
    text: str,
    steps: Sequence[tuple[int, float]],
    *,
    max_chars: int,
    context: str,
    warnings: list[str] | None = None,
) -> tuple[str, float]:
    """Подбирает кегль однострочной надписи и при превышении max_chars обрезает её с «…»."""
    # Убираем переводы строк и края, но сохраняем намеренные двойные пробелы (например, вокруг «·»).
    clean = " ".join(str(text).splitlines()).strip()
    if len(clean) > max_chars:
        if warnings is not None:
            warnings.append(
                f"{context}: строка длиннее {max_chars} симв. ({len(clean)}), обрезана с «…»"
            )
        clean = truncate_line(clean, max_chars)
    for limit, fsize in steps:
        if len(clean) <= limit:
            return clean, fsize
    return clean, steps[-1][1]


def render_star_divider(
    cx: int,
    y: float,
    *,
    half_span: int = 170,
    star_r: float = 8.5,
    line_fill: str,
    star_fill: str,
    opacity: float = 0.72,
) -> str:
    """Рисует горизонтальный разделитель с четырёхлучевой звездой по центру."""
    gap = 24
    line_w = max(20, half_span - gap)
    inner_r = round(star_r * 0.31, 1)
    pts = (
        f"{cx},{y - star_r} {cx + inner_r},{y - inner_r} {cx + star_r},{y} "
        f"{cx + inner_r},{y + inner_r} {cx},{y + star_r} {cx - inner_r},{y + inner_r} "
        f"{cx - star_r},{y} {cx - inner_r},{y - inner_r}"
    )
    return (
        f'  <rect x="{cx - half_span}" y="{y - 0.7:.1f}" width="{line_w}" height="1.4" '
        f'fill="{line_fill}" opacity="{opacity}"/>\n'
        f'  <polygon points="{pts}" fill="{star_fill}"/>\n'
        f'  <rect x="{cx + gap}" y="{y - 0.7:.1f}" width="{line_w}" height="1.4" '
        f'fill="{line_fill}" opacity="{opacity}"/>'
    )


def render_page_header(page_num: int, total_pages: int, person_name: str) -> str:
    """Верхний колонтитул внутренней страницы."""
    clean_name = " ".join(str(person_name).split())
    header_name = truncate_line(clean_name, 28) if len(clean_name) > 28 else clean_name
    eyebrow_left = f"ЛИЧНЫЙ ПРОГНОЗ 2027  ·  {header_name.upper()}"
    eyebrow_right = f"{page_num:02d} / {total_pages:02d}"
    return f"""
  <!-- Верхний колонтитул -->
  <text x="64" y="64"
        font-family="{FONT_SANS}"
        font-weight="600" font-size="20" letter-spacing="2.5"
        fill="{PALETTE['muted']}">{esc(eyebrow_left)}</text>
  <text x="{PAGE_W - 64}" y="64"
        font-family="{FONT_SANS}"
        font-weight="600" font-size="20" letter-spacing="2"
        fill="{PALETTE['muted']}" text-anchor="end">{esc(eyebrow_right)}</text>
  <rect x="64" y="84" width="{PAGE_W - 128}" height="1.5" fill="{PALETTE['border']}"/>"""


def render_page_footer() -> str:
    """Нижний колонтитул внутренней страницы."""
    return f"""
  <!-- Нижний колонтитул -->
  <rect x="64" y="1456" width="{PAGE_W - 128}" height="1.5" fill="{PALETTE['border']}"/>
  <text x="{PAGE_W // 2}" y="1492"
        font-family="{FONT_SANS}"
        font-weight="600" font-size="19" letter-spacing="2.5"
        fill="{PALETTE['muted']}" text-anchor="middle">ЗВЕЗДОЧЁТ  ·  vk.ru/astrozvezdochet</text>"""


def render_light_title(title: str, subtitle: str, *, title_size: float = 52.0, sub_size: float = 25.0) -> str:
    """Шапка заголовка и подзаголовка светлой страницы."""
    return f"""
  <text x="64" y="152"
        font-family="{FONT_DISPLAY}"
        font-weight="700" font-size="{title_size:g}"
        fill="{PALETTE['ink']}">{esc(title)}</text>
  <text x="64" y="198"
        font-family="{FONT_SANS}"
        font-weight="500" font-size="{sub_size:g}"
        fill="{PALETTE['muted']}">{esc(subtitle)}</text>"""


def svg_document(body: str, *, bg: str = PALETTE["paper_bg"]) -> str:
    """Оборачивает SVG-элементы в корневой документ формата 1080×1528."""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="{PAGE_W}" height="{PAGE_H}" viewBox="0 0 {PAGE_W} {PAGE_H}">
  <rect width="{PAGE_W}" height="{PAGE_H}" fill="{bg}"/>
{body}
</svg>
"""
