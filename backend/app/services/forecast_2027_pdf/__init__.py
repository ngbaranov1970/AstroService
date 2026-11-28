"""Генератор 10-страничного PDF-документа «Личный прогноз на 2027 год».

Публичный фасад над подмодулями вёрстки 10 SVG-страниц (1080×1528, пропорция
A4 210×297 мм) и потокобезопасного рендера через rsvg-convert и Ghostscript.
Не зависит от БД, FastAPI и VK; не логирует персональные данные профиля.
"""

from __future__ import annotations

from .cover import resolve_cover_path
from .layout import PAGE_H, PAGE_W, TOTAL_PAGES
from .renderer import (
    PdfRenderError,
    build_all_svgs,
    check_layout_warnings,
    render_pdf,
    render_pdf_sync,
)

__all__ = [
    "PAGE_H",
    "PAGE_W",
    "TOTAL_PAGES",
    "PdfRenderError",
    "build_all_svgs",
    "check_layout_warnings",
    "render_pdf",
    "render_pdf_sync",
    "resolve_cover_path",
]
