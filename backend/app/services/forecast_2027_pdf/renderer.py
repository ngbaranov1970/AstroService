"""Потокобезопасная сборка 10-страничного PDF через rsvg-convert и Ghostscript."""

from __future__ import annotations

import asyncio
import logging
import subprocess
import tempfile
from pathlib import Path

from .calendar_pages import (
    build_page_8_calendar_green,
    build_page_9_calendar_amber_pivots,
    build_page_10_finale,
)
from .cover import build_page_1_cover
from .overview import build_page_2_overview
from .pages import (
    build_page_3_themes,
    build_page_4_spheres,
    build_page_5_seasons,
    build_page_6_seasons,
    build_page_7_seasons,
)

logger = logging.getLogger(__name__)

RSVG_TIMEOUT_SEC = 30.0
GS_TIMEOUT_SEC = 60.0


class PdfRenderError(RuntimeError):
    """Ошибка системного рендера или склейки PDF."""


def build_all_svgs(
    profile: dict,
    curve: list[dict],
    *,
    cover_path: Path | None = None,
) -> tuple[list[str], list[str]]:
    """Собирает 10 SVG-страниц и возвращает (svgs, warnings) без запуска внешних утилит."""
    warnings: list[str] = []
    svgs = [
        build_page_1_cover(profile, cover_path=cover_path, warnings=warnings),
        build_page_2_overview(profile, curve, warnings=warnings),
        build_page_3_themes(profile, warnings=warnings),
        build_page_4_spheres(profile, warnings=warnings),
        build_page_5_seasons(profile, warnings=warnings),
        build_page_6_seasons(profile, warnings=warnings),
        build_page_7_seasons(profile, warnings=warnings),
        build_page_8_calendar_green(profile, warnings=warnings),
        build_page_9_calendar_amber_pivots(profile, warnings=warnings),
        build_page_10_finale(profile, warnings=warnings),
    ]
    return svgs, warnings


def check_layout_warnings(
    profile: dict,
    curve: list[dict] | None = None,
    *,
    cover_path: Path | None = None,
) -> list[str]:
    """Проверяет вёрстку 10 страниц для админки и возвращает список предупреждений."""
    resolved_curve = (
        curve
        if curve is not None
        else (profile.get("monthly_curve_2027") or [{"month": m, "balance": 0.0} for m in range(1, 13)])
    )
    _, warnings = build_all_svgs(profile, resolved_curve, cover_path=cover_path)
    return warnings


def _run_tool(cmd: list[str], *, timeout: float, step_label: str) -> None:
    """Запускает внешнюю утилиту с таймаутом и переводит сбой в PdfRenderError без ПДн в логах."""
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    except FileNotFoundError as exc:
        logger.error("Утилита рендера PDF не найдена (%s)", step_label)
        raise PdfRenderError(f"Утилита рендера не найдена ({step_label})") from exc
    except subprocess.TimeoutExpired as exc:
        logger.error("Таймаут рендера PDF (%s, %.0f с)", step_label, timeout)
        raise PdfRenderError(f"Превышен таймаут рендера ({step_label})") from exc

    if proc.returncode != 0:
        logger.error("Сбой рендера PDF (%s): returncode=%d", step_label, proc.returncode)
        raise PdfRenderError(f"Сбой рендера ({step_label}, код {proc.returncode})")


def render_pdf_sync(
    profile: dict,
    curve: list[dict],
    *,
    cover_path: Path | None = None,
    rsvg_timeout: float = RSVG_TIMEOUT_SEC,
    gs_timeout: float = GS_TIMEOUT_SEC,
) -> bytes:
    """Синхронно собирает 10-страничный PDF A4 в TemporaryDirectory и возвращает его байты."""
    svgs, warnings = build_all_svgs(profile, curve, cover_path=cover_path)

    with tempfile.TemporaryDirectory(prefix="forecast_2027_") as tmp_dir:
        tmp = Path(tmp_dir)
        page_pdfs: list[Path] = []
        for idx, svg_content in enumerate(svgs, start=1):
            svg_path = tmp / f"page_{idx:02d}.svg"
            pdf_path = tmp / f"page_{idx:02d}.pdf"
            svg_path.write_text(svg_content, encoding="utf-8")
            _run_tool(
                [
                    "rsvg-convert",
                    "-f", "pdf",
                    "-w", "210mm",
                    "-h", "297mm",
                    "-o", str(pdf_path),
                    str(svg_path),
                ],
                timeout=rsvg_timeout,
                step_label=f"rsvg page {idx:02d}",
            )
            page_pdfs.append(pdf_path)

        final_pdf = tmp / "forecast_2027.pdf"
        _run_tool(
            [
                "gs",
                "-dBATCH",
                "-dNOPAUSE",
                "-q",
                "-sDEVICE=pdfwrite",
                f"-sOutputFile={final_pdf}",
                *[str(p) for p in page_pdfs],
            ],
            timeout=gs_timeout,
            step_label="gs merge",
        )
        pdf_bytes = final_pdf.read_bytes()

    logger.info(
        "Собран PDF прогноза 2027: страниц=%d, размер=%d Б, предупреждений=%d",
        len(svgs),
        len(pdf_bytes),
        len(warnings),
    )
    return pdf_bytes


async def render_pdf(
    profile: dict,
    curve: list[dict],
    *,
    cover_path: Path | None = None,
) -> bytes:
    """Асинхронная обёртка рендера PDF в отдельном потоке."""
    return await asyncio.to_thread(render_pdf_sync, profile, curve, cover_path=cover_path)
