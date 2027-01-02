"""Воронка «Личный прогноз на 2027 год»: витрина с образцом → «Для себя» / «В подарок» → заказ.

Сбор даты, времени и города переиспользует flows/natal.py (purpose="f2027").
В ветке «Для себя» подхватывает существующую карту пользователя; в ветке
«В подарок» не трогает last/charts покупателя и спрашивает опциональную
подпись gift_from. Про VK не знает — отдаёт Reply с images и Document.
"""

from __future__ import annotations

import logging
from datetime import date, time
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.chatbot import states, storage, texts
from app.chatbot.flows import natal, vip
from app.chatbot.types import Button, Document, Incoming, LinkButton, Outgoing, Reply
from app.models import BotDialog, ClientGender, OrderStatus, User
from app.services import charts as charts_service
from app.services import events
from app.services import forecast_2027 as f2027_service
from app.services import vip as vip_service

logger = logging.getLogger(__name__)

REF_MENU = "f2027_menu"
REF_DM = "f2027_dm"
REF_MENU_2027 = "menu_2027"
REF_POST = "f2027_post"
REF_NATAL = "f2027_natal"
REF_BROADCAST = "f2027_broadcast"

DEMO_DIR = Path(__file__).resolve().parents[2] / "assets" / "forecast_2027" / "demo"
DEMO_PDF_NAME = "Образец_Прогноз_2027_Звездочет.pdf"
DEMO_ATTACHMENTS_KEY = "forecast_2027_demo"
_DEMO_IMAGE_EXTS = frozenset({".jpg", ".jpeg", ".png"})

# Кеш прочитанных с диска демо-файлов по сигнатуре (путь, имена, mtime_ns, размеры),
# чтобы не перечитывать превью и PDF при каждом показе витрины.
_demo_cache: tuple[Any, tuple[list[bytes], Document | None]] | None = None

_GIFT_FROM_MAX = 80
_GENDERS = {
    ClientGender.FEMALE.value: texts.GENDER_FEMALE,
    ClientGender.MALE.value: texts.GENDER_MALE,
}
STATES = frozenset(
    {
        states.F2027_NAME,
        states.F2027_GENDER,
        states.F2027_GIFT_FROM,
        states.F2027_CONFIRM,
    }
)


def _demo_paths() -> tuple[list[Path], Path | None]:
    """Отобрать до 3 JPG/JPEG/PNG-превью и PDF-образец в DEMO_DIR."""
    image_paths = [
        p
        for p in sorted(DEMO_DIR.iterdir())
        if p.is_file() and p.suffix.lower() in _DEMO_IMAGE_EXTS
    ][:3]
    pdf_path = DEMO_DIR / DEMO_PDF_NAME
    if not pdf_path.is_file():
        pdfs = sorted(DEMO_DIR.glob("*.pdf"))
        pdf_path = pdfs[0] if pdfs else None
    return image_paths, pdf_path if (pdf_path is not None and pdf_path.is_file()) else None


def _file_sig(path: Path) -> tuple[str, int, int] | None:
    try:
        st = path.stat()
    except OSError:
        return None
    return (path.name, st.st_mtime_ns, st.st_size)


def _load_demo_assets() -> tuple[list[bytes], Document | None]:
    """Прочитать до 3 JPG/PNG-превью и 10-стр. PDF-образец с кешем по сигнатуре файлов."""
    global _demo_cache
    if not DEMO_DIR.is_dir():
        return [], None

    image_paths, pdf_path = _demo_paths()
    image_sigs = tuple(_file_sig(p) for p in image_paths)
    pdf_sig = _file_sig(pdf_path) if pdf_path is not None else None
    sig = (str(DEMO_DIR.resolve()), image_sigs, pdf_sig)
    if _demo_cache is not None and _demo_cache[0] == sig:
        cached_images, cached_doc = _demo_cache[1]
        return list(cached_images), cached_doc

    images: list[bytes] = []
    for path in image_paths:
        try:
            raw = path.read_bytes()
        except OSError:
            continue
        if raw:
            images.append(raw)

    doc: Document | None = None
    if pdf_path is not None:
        try:
            raw = pdf_path.read_bytes()
        except OSError:
            raw = b""
        if raw:
            doc = Document(
                filename=DEMO_PDF_NAME, content=raw, mime_type="application/pdf"
            )
    _demo_cache = (sig, (images, doc))
    return list(images), doc


async def show(
    session: AsyncSession,
    user: User,
    dialog: BotDialog,
    *,
    ref: str = REF_MENU,
) -> list[Outgoing]:
    """Витрина прогноза 2027: 3 превью + PDF-образец + цена и две ветки заказа."""
    prev = dict(dialog.data or {})
    next_data: dict[str, Any] = {"f2027_ref": ref}
    if isinstance(prev.get("last"), dict):
        next_data["last"] = prev["last"]
    await storage.save(session, dialog, state=states.IDLE, data=next_data)
    await events.log(session, events.F2027_SHOWN, user_id=user.id, ref=ref)

    images, doc = _load_demo_assets()
    price = f2027_service.price_rub()
    no_demo_text = texts.F2027_INTRO_NO_DEMO.format(price=price)
    intro = (
        texts.F2027_INTRO.format(price=price) if doc is not None else no_demo_text
    )
    rows = [
        [Button(texts.BTN_F2027_SELF, {"cmd": "f2027_self"}, color="positive")],
        [Button(texts.BTN_F2027_GIFT, {"cmd": "f2027_gift"}, color="primary")],
        [Button(texts.BTN_MENU, {"cmd": "menu"})],
    ]
    return [
        Reply(
            text=intro,
            buttons=rows,
            inline=True,
            images=images,
            document=doc,
            static_attachments_key=DEMO_ATTACHMENTS_KEY,
            fallback_text_without_doc=no_demo_text,
        )
    ]


async def dispatch(
    session: AsyncSession,
    user: User,
    dialog: BotDialog,
    payload: dict[str, Any],
) -> list[Outgoing] | None:
    """Кнопки воронки 2027; None — команда не отсюда."""
    cmd = payload.get("cmd")
    data = dict(dialog.data or {})
    if cmd == "f2027":
        raw_ref = payload.get("ref")
        ref = raw_ref.strip() if isinstance(raw_ref, str) and raw_ref.strip() else REF_MENU
        return await show(session, user, dialog, ref=ref)
    if cmd == "f2027_self":
        return await _start_self(session, user, dialog, data)
    if cmd == "f2027_gift":
        return await _start_gift(session, dialog, data)
    if cmd == "f2027_gender" and payload.get("g") in _GENDERS:
        return await _on_gender(session, user, dialog, data, str(payload["g"]))
    if cmd == "f2027_no_gift_from" and dialog.state == states.F2027_GIFT_FROM:
        data["gift_from"] = None
        return await _confirm(session, dialog, data)
    if cmd == "f2027_fix":
        return await _restart_branch(session, user, dialog, data)
    if cmd == "f2027_confirm" and dialog.state == states.F2027_CONFIRM:
        return await _create(session, user, dialog, data)
    return None


async def handle_text(
    session: AsyncSession,
    user: User,
    dialog: BotDialog,
    incoming: Incoming,
) -> list[Outgoing]:
    """Текст в состояниях f2027_*: имя, подпись подарка; на кнопочных — повтор."""
    data = dict(dialog.data or {})
    if dialog.state == states.F2027_NAME:
        name = vip.clean_name(incoming.text)
        if not name:
            return await _ask_name(session, dialog, data)
        data["name"] = name
        return await _ask_gender(session, dialog, data)
    if dialog.state == states.F2027_GENDER:
        return await _ask_gender(session, dialog, data)
    if dialog.state == states.F2027_GIFT_FROM:
        data["gift_from"] = incoming.text.strip()[:_GIFT_FROM_MAX] or None
        return await _confirm(session, dialog, data)
    return await _confirm(session, dialog, data)


async def after_birth_data(
    session: AsyncSession,
    user: User,
    dialog: BotDialog,
    data: dict[str, Any],
) -> list[Outgoing]:
    """Данные рождения собраны через flows/natal.py (purpose="f2027")."""
    if data.get("is_gift"):
        return await _ask_gift_from(session, dialog, data)
    return await _ask_name(session, dialog, data)


async def _start_self(
    session: AsyncSession,
    user: User,
    dialog: BotDialog,
    data: dict[str, Any],
) -> list[Outgoing]:
    ref = data.get("f2027_ref") or REF_MENU
    birth = await _existing_birth(session, user, data)
    if birth is not None:
        draft: dict[str, Any] = {
            "purpose": natal.PURPOSE_F2027,
            "is_gift": False,
            "f2027_ref": ref,
            **birth,
        }
        same = Reply(text=texts.F2027_SAME_DATA.format(summary=natal.summary(draft)))
        return [same, *(await _ask_name(session, dialog, draft))]

    return await natal.start(
        session,
        user,
        dialog,
        purpose=natal.PURPOSE_F2027,
        keep={"is_gift": False, "f2027_ref": ref},
        ask_text=texts.F2027_ASK_SELF_BIRTH,
    )


async def _start_gift(
    session: AsyncSession, dialog: BotDialog, data: dict[str, Any]
) -> list[Outgoing]:
    ref = data.get("f2027_ref") or REF_MENU
    draft: dict[str, Any] = {"is_gift": True, "f2027_ref": ref}
    # Сохраняем карту покупателя отдельно, чтобы данные получателя её не затёрли.
    saved_last = data.get("saved_last") or data.get("last")
    if isinstance(saved_last, dict):
        draft["saved_last"] = saved_last
    return await _ask_name(session, dialog, draft)


async def _restart_branch(
    session: AsyncSession,
    user: User,
    dialog: BotDialog,
    data: dict[str, Any],
) -> list[Outgoing]:
    if data.get("is_gift"):
        return await _start_gift(session, dialog, data)
    return await natal.start(
        session,
        user,
        dialog,
        purpose=natal.PURPOSE_F2027,
        keep={"is_gift": False, "f2027_ref": data.get("f2027_ref") or REF_MENU},
        ask_text=texts.F2027_ASK_SELF_BIRTH,
    )


async def _ask_name(
    session: AsyncSession, dialog: BotDialog, data: dict[str, Any]
) -> list[Outgoing]:
    await storage.save(session, dialog, state=states.F2027_NAME, data=data)
    prompt = texts.F2027_GIFT_ASK_NAME if data.get("is_gift") else texts.F2027_ASK_NAME
    return [Reply(text=prompt)]


async def _ask_gender(
    session: AsyncSession, dialog: BotDialog, data: dict[str, Any]
) -> list[Outgoing]:
    await storage.save(session, dialog, state=states.F2027_GENDER, data=data)
    prompt = (
        texts.F2027_GIFT_ASK_GENDER if data.get("is_gift") else texts.F2027_ASK_GENDER
    )
    return [
        Reply(
            text=prompt,
            buttons=[
                [
                    Button(
                        texts.BTN_FEMALE,
                        {"cmd": "f2027_gender", "g": ClientGender.FEMALE.value},
                    ),
                    Button(
                        texts.BTN_MALE,
                        {"cmd": "f2027_gender", "g": ClientGender.MALE.value},
                    ),
                ]
            ],
            inline=True,
        )
    ]


async def _on_gender(
    session: AsyncSession,
    user: User,
    dialog: BotDialog,
    data: dict[str, Any],
    gender: str,
) -> list[Outgoing]:
    data["gender"] = gender
    # В ветке «В подарок» сначала имя и пол, потом дата/время/город получателя.
    if data.get("is_gift") and "date" not in data:
        keep = {
            k: data[k]
            for k in ("is_gift", "f2027_ref", "name", "gender", "saved_last")
            if k in data
        }
        return await natal.start(
            session,
            user,
            dialog,
            purpose=natal.PURPOSE_F2027,
            keep=keep,
            ask_text=texts.F2027_GIFT_ASK_BIRTH,
        )
    return await _confirm(session, dialog, data)


async def _ask_gift_from(
    session: AsyncSession, dialog: BotDialog, data: dict[str, Any]
) -> list[Outgoing]:
    await storage.save(session, dialog, state=states.F2027_GIFT_FROM, data=data)
    return [
        Reply(
            text=texts.F2027_GIFT_ASK_FROM,
            buttons=[[Button(texts.BTN_F2027_NO_SIGN, {"cmd": "f2027_no_gift_from"})]],
            inline=True,
        )
    ]


async def _confirm(
    session: AsyncSession, dialog: BotDialog, data: dict[str, Any]
) -> list[Outgoing]:
    await storage.save(session, dialog, state=states.F2027_CONFIRM, data=data)
    gender_label = _GENDERS.get(data.get("gender") or "", "—")
    if data.get("is_gift"):
        text = texts.F2027_GIFT_CONFIRM.format(
            summary=natal.summary(data),
            name=data.get("name") or "—",
            gender=gender_label,
            gift_from=data.get("gift_from") or texts.F2027_NO_GIFT_FROM,
        )
    else:
        text = texts.F2027_CONFIRM.format(
            summary=natal.summary(data),
            name=data.get("name") or "—",
            gender=gender_label,
        )
    return [
        Reply(
            text=text,
            buttons=[
                [
                    Button(texts.BTN_CONFIRM, {"cmd": "f2027_confirm"}, color="positive"),
                    Button(texts.BTN_FIX, {"cmd": "f2027_fix"}),
                ]
            ],
            inline=True,
        )
    ]


async def _create(
    session: AsyncSession,
    user: User,
    dialog: BotDialog,
    data: dict[str, Any],
) -> list[Outgoing]:
    is_gift = bool(data.get("is_gift"))
    ref = data.get("f2027_ref") or REF_MENU
    time_known = bool(data.get("time_known"))
    birth_time = time.fromisoformat(data["time"]) if time_known else None
    p = data["place"]
    place = charts_service.Place(
        label=p["label"], lat=p["lat"], lon=p["lon"], tz=p["tz"]
    )
    recipient = f2027_service.Recipient(
        name=str(data.get("name") or "").strip(),
        gender=ClientGender(data["gender"]),
        birth_date=date.fromisoformat(data["date"]),
        birth_time=birth_time,
        place=place,
    )
    order = await f2027_service.create_order(
        session,
        user=user,
        recipient=recipient,
        is_gift=is_gift,
        ref=ref,
        gift_from=data.get("gift_from"),
    )
    await events.log(
        session,
        events.F2027_ORDER_CREATED,
        user_id=user.id,
        order_id=order.id,
        is_gift=is_gift,
        ref=ref,
    )

    # У подарка не перетираем last покупателя данными именинника.
    if is_gift:
        next_data = (
            {"last": data["saved_last"]}
            if isinstance(data.get("saved_last"), dict)
            else {}
        )
    else:
        next_data = {"last": natal.birth_only(data)}
    await storage.save(session, dialog, state=states.IDLE, data=next_data)

    if order.status is OrderStatus.PAID:
        logger.info(
            "chatbot.f2027 already paid user_id=%s order_id=%s", user.id, order.id
        )
        return [Reply(text=texts.F2027_ALREADY_PAID)]

    url = vip_service.payment_url(order)
    if url is None:
        logger.warning(
            "chatbot.f2027 payment unavailable user_id=%s order_id=%s", user.id, order.id
        )
        return [Reply(text=texts.F2027_PAY_UNAVAILABLE)]

    pay_text = texts.F2027_GIFT_PAY if is_gift else texts.F2027_PAY
    return [
        Reply(
            text=pay_text,
            buttons=[[LinkButton(texts.BTN_PAY.format(price=order.amount // 100), url)]],
            inline=True,
        )
    ]


async def _existing_birth(
    session: AsyncSession, user: User, data: dict[str, Any]
) -> dict[str, Any] | None:
    """Подхватить данные рождения из dialog.data['last'] или таблицы charts."""
    last = data.get("last")
    if isinstance(last, dict) and {"date", "time_known", "place"} <= last.keys():
        return natal.birth_only(last)

    chart = None
    if user.primary_chart_id is not None:
        chart = await charts_service.get_chart(
            session, user.primary_chart_id, user_id=user.id
        )
    if chart is None:
        user_charts = await charts_service.list_charts(session, user.id)
        chart = user_charts[0] if user_charts else None
    if chart is None:
        return None

    birth: dict[str, Any] = {
        "date": chart.birth_local.date().isoformat(),
        "time_known": chart.time_known,
        "place": {
            "label": chart.place_name,
            "lat": chart.lat,
            "lon": chart.lon,
            "tz": chart.tz,
        },
    }
    if chart.time_known:
        birth["time"] = chart.birth_local.strftime("%H:%M")
    return birth
