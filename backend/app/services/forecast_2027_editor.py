"""Читаемый редактор секций и сравнение вариантов JSON-черновика прогноза на 2027 год.

Чистый модуль без БД, FastAPI, LLM и VK: переводит Forecast2027Content в
структуру форм по 10 страницам PDF, применяет правки формы обратно в модель
и строит посекционный diff между текущим черновиком и новым вариантом.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from itertools import zip_longest
from typing import Any, Literal

from pydantic import ValidationError

from app.llm.prompts import forecast_2027 as forecast_2027_prompt
from app.llm.prompts.forecast_2027 import Forecast2027Content

FIELD_PREFIX = "f__"

FieldKind = Literal["text", "textarea", "tone", "month", "checkbox"]


@dataclass(frozen=True, slots=True)
class EditorField:
    """Одно поле читаемого редактора с подсказкой лимита и типом контрола."""

    name: str
    label: str
    value: str
    kind: FieldKind
    max_len: int | None = None
    hint: str = ""
    rows: int = 3


@dataclass(frozen=True, slots=True)
class EditorGroup:
    """Логическая карточка или группа полей внутри страницы."""

    title: str
    fields: tuple[EditorField, ...]


@dataclass(frozen=True, slots=True)
class EditorSection:
    """Раздел редактора, соответствующий странице PDF-буклета."""

    key: str
    title: str
    groups: tuple[EditorGroup, ...]


@dataclass(frozen=True, slots=True)
class DiffField:
    """Отличие одного поля между текущим черновиком и кандидатом."""

    label: str
    old: str
    new: str
    changed: bool


@dataclass(frozen=True, slots=True)
class DiffGroup:
    """Группа с изменёнными полями и числом совпавших полей."""

    title: str
    fields: tuple[DiffField, ...]
    unchanged_count: int


@dataclass(frozen=True, slots=True)
class DiffSection:
    """Страница/раздел, в котором модель изменила хотя бы одно поле."""

    title: str
    groups: tuple[DiffGroup, ...]


@dataclass(frozen=True, slots=True)
class CandidateDiff:
    """Итог сравнения черновика и кандидата для карточки /admin/vip/{id}."""

    changed_sections: tuple[DiffSection, ...]
    unchanged_sections: int
    parsed: bool


def _f(
    path: str,
    label: str,
    value: Any,
    kind: FieldKind = "text",
    *,
    max_len: int | None = None,
    hint: str = "",
    rows: int = 3,
) -> EditorField:
    if kind == "checkbox":
        str_value = "1" if value else ""
    else:
        str_value = "" if value is None else str(value)
    return EditorField(
        name=f"{FIELD_PREFIX}{path}",
        label=label,
        value=str_value,
        kind=kind,
        max_len=max_len,
        hint=hint,
        rows=rows,
    )


def _season_groups(attr: str, cards: list[Any]) -> tuple[EditorGroup, ...]:
    groups: list[EditorGroup] = []
    for idx, sc in enumerate(cards):
        fields: list[EditorField] = [
            _f(f"{attr}.{idx}.tone", "Тон", sc.tone, "tone"),
            _f(f"{attr}.{idx}.eyebrow", "Надзаголовок", sc.eyebrow, max_len=72, hint="до 52 симв."),
            _f(f"{attr}.{idx}.title", "Заголовок", sc.title, max_len=72, hint="до 48 симв."),
            _f(
                f"{attr}.{idx}.body",
                "Текст",
                sc.body,
                "textarea",
                max_len=800,
                hint="280–400 симв.",
                rows=5,
            ),
            _f(f"{attr}.{idx}.dates_title", "Заголовок дат", sc.dates_title, max_len=52),
        ]
        for d_idx, item in enumerate(sc.dates):
            fields.append(
                _f(
                    f"{attr}.{idx}.dates.{d_idx}.range",
                    f"Дата {d_idx + 1}",
                    item.range,
                    max_len=28,
                    hint="до 18 симв.",
                )
            )
            fields.append(
                _f(
                    f"{attr}.{idx}.dates.{d_idx}.desc",
                    f"Событие {d_idx + 1}",
                    item.desc,
                    max_len=84,
                    hint="до 56 симв.",
                )
            )
        groups.append(EditorGroup(title=sc.eyebrow or f"Карточка {idx + 1}", fields=tuple(fields)))
    return tuple(groups)


def _calendar_groups(
    attr: str,
    items: list[Any],
    *,
    prefix: str,
    title_hint: str,
    desc_hint: str,
) -> list[EditorGroup]:
    groups: list[EditorGroup] = []
    for idx, item in enumerate(items):
        groups.append(
            EditorGroup(
                title=f"{prefix} {idx + 1}",
                fields=(
                    _f(f"{attr}.{idx}.range", "Даты", item.range, max_len=28, hint="до 18 симв."),
                    _f(f"{attr}.{idx}.title", "Заголовок", item.title, max_len=60, hint=title_hint),
                    _f(
                        f"{attr}.{idx}.desc",
                        "Описание",
                        item.desc,
                        "textarea",
                        max_len=220,
                        hint=desc_hint,
                        rows=2,
                    ),
                ),
            )
        )
    return groups


def _sections_from_model(model: Forecast2027Content) -> list[EditorSection]:
    hook_fields = tuple(
        _f(f"cover_hook_lines.{idx}", f"Строка {idx + 1}", line, max_len=75, hint="до 52 симв.")
        for idx, line in enumerate(model.cover_hook_lines)
    )

    overview_groups: list[EditorGroup] = [
        EditorGroup(
            title="Главное в двух словах",
            fields=(
                _f(
                    "summary_plain",
                    "Текст",
                    model.summary_plain,
                    "textarea",
                    max_len=650,
                    hint="280–400 симв.",
                    rows=5,
                ),
            ),
        )
    ]
    for idx, c in enumerate(model.chart_callouts):
        overview_groups.append(
            EditorGroup(
                title=f"Бейдж кривой {idx + 1}",
                fields=(
                    _f(f"chart_callouts.{idx}.month", "Месяц (1–12)", c.month, "month"),
                    _f(f"chart_callouts.{idx}.tone", "Тон", c.tone, "tone"),
                    _f(f"chart_callouts.{idx}.accent", "Главный пик ★", c.accent, "checkbox"),
                    _f(f"chart_callouts.{idx}.text", "Текст бейджа", c.text, max_len=32, hint="до 24 симв."),
                ),
            )
        )
    for idx, p in enumerate(model.overview_pills):
        overview_groups.append(
            EditorGroup(
                title=f"Ориентир {idx + 1}",
                fields=(
                    _f(f"overview_pills.{idx}.tone", "Тон", p.tone, "tone"),
                    _f(f"overview_pills.{idx}.label", "Метка", p.label, max_len=28, hint="до 20 симв."),
                    _f(f"overview_pills.{idx}.dates", "Даты", p.dates, max_len=32, hint="до 22 симв."),
                    _f(f"overview_pills.{idx}.sub", "Смысл", p.sub, max_len=40, hint="до 28 симв."),
                ),
            )
        )

    themes_groups = tuple(
        EditorGroup(
            title=f"Сюжет {idx + 1}" + (" (личный год)" if card.requires_birth_time else ""),
            fields=(
                _f(f"themes_cards.{idx}.tone", "Тон", card.tone, "tone"),
                _f(f"themes_cards.{idx}.eyebrow", "Надзаголовок", card.eyebrow, max_len=72, hint="до 52 симв."),
                _f(f"themes_cards.{idx}.title", "Заголовок", card.title, max_len=72, hint="до 52 симв."),
                _f(
                    f"themes_cards.{idx}.body",
                    "Текст",
                    card.body,
                    "textarea",
                    max_len=900,
                    hint="260–400 симв.",
                    rows=5,
                ),
            ),
        )
        for idx, card in enumerate(model.themes_cards)
    )

    spheres_groups = tuple(
        EditorGroup(
            title=card.eyebrow or f"Сфера {idx + 1}",
            fields=(
                _f(f"spheres_cards.{idx}.tone", "Тон", card.tone, "tone"),
                _f(f"spheres_cards.{idx}.eyebrow", "Надзаголовок", card.eyebrow, max_len=72),
                _f(f"spheres_cards.{idx}.title", "Заголовок", card.title, max_len=72, hint="до 52 симв."),
                _f(
                    f"spheres_cards.{idx}.body",
                    "Текст",
                    card.body,
                    "textarea",
                    max_len=700,
                    hint="220–320 симв.",
                    rows=4,
                ),
                _f(f"spheres_cards.{idx}.tip_label", "Подпись ориентира", card.tip_label, max_len=24),
                _f(f"spheres_cards.{idx}.tip", "Ориентир", card.tip, max_len=110, hint="до 68 симв."),
            ),
        )
        for idx, card in enumerate(model.spheres_cards)
    )

    calendar_risk_groups = _calendar_groups(
        "calendar_amber",
        model.calendar_amber,
        prefix="Осторожность",
        title_hint="до 40 симв.",
        desc_hint="60–98 симв.",
    ) + _calendar_groups(
        "calendar_pivots",
        model.calendar_pivots,
        prefix="Поворотная точка",
        title_hint="до 40 симв.",
        desc_hint="60–98 симв.",
    )

    finale_groups = [
        EditorGroup(
            title=f"Правило {idx + 1}",
            fields=(
                _f(f"three_rules.{idx}.title", "Заголовок", r.title, max_len=60, hint="до 42 симв."),
                _f(
                    f"three_rules.{idx}.body",
                    "Текст",
                    r.body,
                    "textarea",
                    max_len=420,
                    hint="130–220 симв.",
                    rows=3,
                ),
            ),
        )
        for idx, r in enumerate(model.three_rules)
    ]
    finale_groups.append(
        EditorGroup(
            title="Финальное пожелание",
            fields=(
                _f(
                    "finale_wish",
                    "Пожелание",
                    model.finale_wish,
                    "textarea",
                    max_len=160,
                    hint="50–85 симв.",
                    rows=2,
                ),
            ),
        )
    )

    return [
        EditorSection("cover", "Стр. 1 — Обложка (хук)", (EditorGroup("Строки хука", hook_fields),)),
        EditorSection("overview", "Стр. 2 — Линия года и главное", tuple(overview_groups)),
        EditorSection("themes", "Стр. 3 — Главные сюжеты года", themes_groups),
        EditorSection("spheres", "Стр. 4 — Жизненные сферы", spheres_groups),
        EditorSection("seasons_p5", "Стр. 5 — Зима и весна", _season_groups("seasons_p5", model.seasons_p5)),
        EditorSection("seasons_p6", "Стр. 6 — Лето и осень", _season_groups("seasons_p6", model.seasons_p6)),
        EditorSection(
            "seasons_p7",
            "Стр. 7 — Финал года и передышки",
            _season_groups("seasons_p7", model.seasons_p7),
        ),
        EditorSection(
            "calendar_green",
            "Стр. 8 — Календарь: зелёный свет",
            tuple(
                _calendar_groups(
                    "calendar_green",
                    model.calendar_green,
                    prefix="Окно",
                    title_hint="до 38 симв.",
                    desc_hint="70–120 симв.",
                )
            ),
        ),
        EditorSection("calendar_risk", "Стр. 9 — Осторожность и поворотные точки", tuple(calendar_risk_groups)),
        EditorSection("finale", "Стр. 10 — Три правила и финал", tuple(finale_groups)),
    ]


def build_editor_sections(draft_json: str) -> tuple[list[EditorSection], str | None]:
    """Раскладывает JSON черновика в 10 секций формы; при ошибке возвращает текст ошибки."""
    try:
        model = forecast_2027_prompt.parse_or_raise(draft_json)
    except (ValueError, TypeError) as exc:
        return [], str(exc)
    return _sections_from_model(model), None


def _set_by_path(payload: dict[str, Any], path: str, value: Any) -> None:
    target: Any = payload
    parts = path.split(".")
    for part in parts[:-1]:
        target = target[int(part)] if part.isdigit() else target[part]
    leaf = parts[-1]
    if leaf.isdigit():
        target[int(leaf)] = value
    else:
        target[leaf] = value


def apply_form_data(current_json: str, form_data: Mapping[str, Any]) -> Forecast2027Content:
    """Применяет поля читаемого редактора к текущему JSON и валидирует схему."""
    model = forecast_2027_prompt.parse_or_raise(current_json)
    # exclude_none=False сохраняет служебные поля вроде requires_birth_time и alt_no_time_*.
    payload = model.model_dump(exclude_none=False)

    for section in _sections_from_model(model):
        for group in section.groups:
            for field in group.fields:
                path = field.name.removeprefix(FIELD_PREFIX)
                if field.kind == "checkbox":
                    raw = form_data.get(field.name)
                    checked = raw is not None and str(raw).strip().lower() in ("on", "true", "1", "yes")
                    _set_by_path(payload, path, checked)
                    continue

                if field.name not in form_data:
                    continue
                raw_text = str(form_data[field.name]).replace("\r\n", "\n").strip()
                if field.kind == "month":
                    try:
                        month_val = int(raw_text)
                    except ValueError as exc:
                        raise ValueError("Месяц на графике должен быть числом от 1 до 12") from exc
                    _set_by_path(payload, path, month_val)
                else:
                    _set_by_path(payload, path, raw_text)

    try:
        return Forecast2027Content.model_validate(payload)
    except ValidationError as exc:
        details = "; ".join(
            f"{'.'.join(str(item) for item in err.get('loc', ())) or 'root'}: "
            f"{str(err.get('msg', '')).removeprefix('Value error, ')}"
            for err in exc.errors()[:5]
        )
        raise ValueError(f"Ошибка проверки полей: {details}") from exc


def _display_value(field: EditorField | None) -> str:
    if field is None:
        return "—"
    if field.kind == "checkbox":
        return "да" if field.value else "нет"
    return field.value


def _diff_group(cur_group: EditorGroup | None, cand_group: EditorGroup | None) -> DiffGroup | None:
    cur_fields = cur_group.fields if cur_group else ()
    cand_fields = cand_group.fields if cand_group else ()
    changed_fields: list[DiffField] = []
    unchanged = 0
    for cur_f, cand_f in zip_longest(cur_fields, cand_fields):
        old_val = _display_value(cur_f)
        new_val = _display_value(cand_f)
        label = (cand_f or cur_f).label if (cand_f or cur_f) else ""
        if old_val != new_val:
            changed_fields.append(DiffField(label=label, old=old_val, new=new_val, changed=True))
        else:
            unchanged += 1
    if not changed_fields:
        return None
    title = (cand_group or cur_group).title if (cand_group or cur_group) else ""
    return DiffGroup(title=title, fields=tuple(changed_fields), unchanged_count=unchanged)


def build_candidate_diff(current_json: str, candidate_json: str) -> CandidateDiff:
    """Сравнивает текущий черновик и кандидата по разделам и полям."""
    cur_sections, cur_err = build_editor_sections(current_json)
    cand_sections, cand_err = build_editor_sections(candidate_json)
    if cur_err is not None or cand_err is not None:
        return CandidateDiff(changed_sections=(), unchanged_sections=0, parsed=False)

    changed_sections: list[DiffSection] = []
    unchanged_sections = 0
    for cur_sec, cand_sec in zip(cur_sections, cand_sections, strict=True):
        diff_groups: list[DiffGroup] = []
        for cur_g, cand_g in zip_longest(cur_sec.groups, cand_sec.groups):
            diff_g = _diff_group(cur_g, cand_g)
            if diff_g is not None:
                diff_groups.append(diff_g)
        if diff_groups:
            changed_sections.append(DiffSection(title=cand_sec.title, groups=tuple(diff_groups)))
        else:
            unchanged_sections += 1

    return CandidateDiff(
        changed_sections=tuple(changed_sections),
        unchanged_sections=unchanged_sections,
        parsed=True,
    )
