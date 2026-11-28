"""Pydantic-схема, разбор ответа LLM и сборка профиля PDF для прогноза на 2027 год.

Содержит строгую валидацию JSON-структуры ответа модели под 10-страничный шаблон
forecast_2027_pdf, снятие markdown-обёртки и объединение текста LLM с обложечными
метаданными заказа в единый словарь profile.
"""

from __future__ import annotations

import json
import logging
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

logger = logging.getLogger(__name__)

Tone = Literal["gold", "terra"]

_MONTHS_GENITIVE_RU = (
    "января",
    "февраля",
    "марта",
    "апреля",
    "мая",
    "июня",
    "июля",
    "августа",
    "сентября",
    "октября",
    "ноября",
    "декабря",
)


class _StrictModel(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="ignore")


class ChartCallout(_StrictModel):
    month: int = Field(ge=1, le=12)
    text: str = Field(min_length=1, max_length=32)
    tone: Tone
    accent: bool = False


class OverviewPill(_StrictModel):
    label: str = Field(min_length=1, max_length=28)
    dates: str = Field(min_length=1, max_length=32)
    sub: str = Field(min_length=1, max_length=40)
    tone: Tone


class ThemeCard(_StrictModel):
    tone: Tone
    requires_birth_time: bool = False
    eyebrow: str = Field(min_length=1, max_length=72)
    title: str = Field(min_length=1, max_length=72)
    body: str = Field(min_length=40, max_length=900)


class SphereCard(_StrictModel):
    tone: Tone
    eyebrow: str = Field(min_length=1, max_length=72)
    title: str = Field(min_length=1, max_length=72)
    body: str = Field(min_length=40, max_length=700)
    tip_label: str = Field(default="Ориентир:", min_length=1, max_length=24)
    tip: str = Field(min_length=1, max_length=110)


class SeasonDate(_StrictModel):
    range: str = Field(min_length=1, max_length=28)
    desc: str = Field(min_length=1, max_length=84)


class SeasonCard(_StrictModel):
    tone: Tone
    eyebrow: str = Field(min_length=1, max_length=72)
    title: str = Field(min_length=1, max_length=72)
    body: str = Field(min_length=40, max_length=800)
    dates_title: str = Field(min_length=1, max_length=52)
    dates: list[SeasonDate] = Field(min_length=3, max_length=3)


class CalendarItem(_StrictModel):
    range: str = Field(min_length=1, max_length=28)
    title: str = Field(min_length=1, max_length=60)
    desc: str = Field(min_length=1, max_length=220)


class CalendarPivotItem(CalendarItem):
    alt_no_time_range: str | None = Field(default=None, max_length=28)
    alt_no_time_desc: str | None = Field(default=None, max_length=220)


class RuleItem(_StrictModel):
    title: str = Field(min_length=1, max_length=60)
    body: str = Field(min_length=20, max_length=420)


class Forecast2027Content(_StrictModel):
    """Структурированный текст 10-страничного прогноза на 2027 год."""

    cover_hook_lines: list[str] = Field(min_length=2, max_length=3)
    chart_callouts: list[ChartCallout] = Field(min_length=2, max_length=4)
    overview_pills: list[OverviewPill] = Field(min_length=3, max_length=3)
    summary_plain: str = Field(min_length=50, max_length=650)
    themes_cards: list[ThemeCard] = Field(min_length=2, max_length=3)
    spheres_cards: list[SphereCard] = Field(min_length=3, max_length=3)
    seasons_p5: list[SeasonCard] = Field(min_length=2, max_length=2)
    seasons_p6: list[SeasonCard] = Field(min_length=2, max_length=2)
    seasons_p7: list[SeasonCard] = Field(min_length=2, max_length=2)
    calendar_green: list[CalendarItem] = Field(min_length=6, max_length=6)
    calendar_amber: list[CalendarItem] = Field(min_length=4, max_length=4)
    calendar_pivots: list[CalendarPivotItem] = Field(min_length=4, max_length=4)
    three_rules: list[RuleItem] = Field(min_length=3, max_length=3)
    finale_wish: str = Field(min_length=10, max_length=160)

    @field_validator("cover_hook_lines")
    @classmethod
    def _validate_hook_lines(cls, lines: list[str]) -> list[str]:
        cleaned = [line.strip() for line in lines]
        if any(not line for line in cleaned):
            raise ValueError("cover_hook_lines не должен содержать пустых строк")
        if any(len(line) > 75 for line in cleaned):
            raise ValueError("Каждая строка cover_hook_lines не длиннее 75 символов")
        return cleaned

    @field_validator("chart_callouts")
    @classmethod
    def _validate_unique_callout_months(cls, items: list[ChartCallout]) -> list[ChartCallout]:
        months = [item.month for item in items]
        if len(months) != len(set(months)):
            raise ValueError("Месяцы в chart_callouts не должны повторяться")
        return items


def strip_json_fence(text: str) -> str:
    """Снимает внешнюю ```json ... ``` обёртку, если модель её добавила."""
    cleaned = text.strip()
    if not cleaned.startswith("```"):
        return cleaned
    if "\n" in cleaned:
        cleaned = cleaned.split("\n", 1)[1]
    return cleaned.rstrip().removesuffix("```").strip()


def _format_validation_error(exc: ValidationError) -> str:
    parts: list[str] = []
    for err in exc.errors()[:5]:
        loc = ".".join(str(item) for item in err.get("loc", ())) or "root"
        parts.append(f"{loc}: {err.get('msg', 'некорректное значение')}")
    return "; ".join(parts)


def parse_or_raise(text: str) -> Forecast2027Content:
    """Разбирает ответ LLM в Forecast2027Content или бросает ValueError/TypeError с причиной."""
    raw = strip_json_fence(text)
    if not raw:
        raise ValueError("Пустой ответ модели")
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise ValueError(f"Ответ не является валидным JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise TypeError("Ожидался JSON-объект верхнего уровня")
    try:
        return Forecast2027Content.model_validate(data)
    except ValidationError as exc:
        raise ValueError(f"Схема JSON не сошлась: {_format_validation_error(exc)}") from exc


def parse(text: str) -> Forecast2027Content | None:
    """Безопасно разбирает ответ модели; при ошибке логирует WARNING и возвращает None."""
    try:
        return parse_or_raise(text)
    except (ValueError, TypeError) as exc:
        logger.warning("Не удалось разобрать ответ прогноза 2027: %s", exc)
        return None


def to_draft(content: Forecast2027Content) -> str:
    """Сериализует валидированный контент в форматированный JSON для orders.draft_text."""
    return json.dumps(content.model_dump(exclude_none=True), ensure_ascii=False, indent=2)


def format_birth_date_ru(birth_date: date) -> str:
    """Форматирует дату рождения для обложки: «4 августа 1970»."""
    month_name = _MONTHS_GENITIVE_RU[birth_date.month - 1]
    return f"{birth_date.day} {month_name} {birth_date.year}"


def build_profile(
    content: Forecast2027Content | dict,
    *,
    name: str,
    birth_date_human: str,
    birth_time: str = "",
    has_birth_time: bool = True,
    city: str = "",
    sun_sign_label: str = "",
    gift_from: str | None = None,
) -> dict:
    """Соединяет обложечные метаданные заказа и контент LLM в словарь profile для PDF."""
    model = (
        content
        if isinstance(content, Forecast2027Content)
        else Forecast2027Content.model_validate(content)
    )
    payload = model.model_dump(exclude_none=True)
    return {
        "name": name.strip(),
        "birth_date_human": birth_date_human.strip(),
        "birth_time": birth_time.strip() if has_birth_time else "",
        "has_birth_time": has_birth_time,
        "city": city.strip(),
        "sun_sign_label": sun_sign_label.strip(),
        "gift_from": gift_from.strip() if gift_from and gift_from.strip() else None,
        **payload,
    }
