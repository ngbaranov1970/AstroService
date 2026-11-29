"""Имена состояний FSM диалога — строки в bot_dialogs.state.

Значения совпадают с тем, что лежит в БД: отдельный enum не нужен
(как у PostKind до CHECK), а опечатку поймает тест/ревью.
"""

from __future__ import annotations

IDLE = "idle"
ASK_SIGN = "ask_sign"
NATAL_DATE = "natal_date"
NATAL_TIME = "natal_time"
NATAL_CITY = "natal_city"
NATAL_CITY_PICK = "natal_city_pick"
NATAL_WAIT = "natal_wait"
VIP_NAME = "vip_name"
VIP_GENDER = "vip_gender"
VIP_CONFIRM = "vip_confirm"
PAIR_SELF = "pair_self"
PAIR_PARTNER = "pair_partner"
PAIR_TEASER = "pair_teaser"
PAIR_ORDER = "pair_order"
F2027_NAME = "f2027_name"
F2027_GENDER = "f2027_gender"
F2027_GIFT_FROM = "f2027_gift_from"
F2027_CONFIRM = "f2027_confirm"
