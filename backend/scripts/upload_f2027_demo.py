"""Предзагрузить демо-вложения витрины «Прогноз на 2027» в VK API.

Место в слоях: терминал → ЭТОТ ФАЙЛ → app/chatbot/flows/forecast_2027.py
(_load_demo_assets) и app/vk/api.py. Выводит строку FORECAST_2027_DEMO_ATTACHMENTS
для прод-.env; при передаче --check-peer-id проверяет, принимает ли второй диалог
переиспользование предзагруженного doc (иначе рекомендует только фото).

Примеры:
    uv run python scripts/upload_f2027_demo.py --dry-run
    uv run python scripts/upload_f2027_demo.py --peer-id 123456 --check-peer-id 654321
"""

from __future__ import annotations

import argparse
import asyncio
import secrets
import sys
from pathlib import Path

# Скрипт запускают из каталога backend; добавляем его в путь импорта.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.chatbot.flows import forecast_2027
from app.config import get_settings
from app.logging_setup import setup_logging
from app.vk import api as vk_api


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Предзагрузка превью и PDF-образца «Прогноз на 2027» в VK API."
    )
    parser.add_argument(
        "--peer-id",
        type=int,
        default=None,
        help="VK peer_id для первичной загрузки (по умолчанию VIP_OWNER_VK_ID из .env).",
    )
    parser.add_argument(
        "--check-peer-id",
        type=int,
        default=None,
        help="Второй VK peer_id для проверки переиспользования doc между диалогами.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Только проверить локальные файлы и вывести размеры без запросов в VK.",
    )
    return parser.parse_args()


def _random_id() -> int:
    return secrets.randbelow(0x7FFFFFFF) or 1


async def _try_send(peer_id: int, attachment: str, label: str) -> tuple[bool, str]:
    try:
        result = await vk_api.send_message(
            peer_id,
            f"Техническая проверка вложений витрины 2027 ({label}).",
            random_id=_random_id(),
            attachment=attachment,
        )
    except vk_api.VkError as e:
        return False, str(e)[:120]
    if not result.delivered:
        return False, f"code={result.error_code} {result.error_text}"[:120]
    return True, "delivered"


async def _run(args: argparse.Namespace) -> int:
    images, doc = forecast_2027._load_demo_assets()  # noqa: SLF001 — служебный скрипт
    images_bytes = sum(len(img) for img in images)
    doc_bytes = len(doc.content) if doc is not None else 0
    print(f"Локальные файлы: фото={len(images)} ({images_bytes} Б), pdf={1 if doc else 0} ({doc_bytes} Б)")

    if not images and doc is None:
        print("Ошибка: в DEMO_DIR не найдены ни превью, ни PDF-образец.")
        return 1

    if args.dry_run:
        print("Режим --dry-run: запросы в VK не выполнялись.")
        return 0

    peer_id = args.peer_id if args.peer_id is not None else get_settings().vip_owner_vk_id
    if peer_id is None:
        print("Ошибка: укажи --peer-id или задай VIP_OWNER_VK_ID в .env.")
        return 2

    try:
        photo_attachments: list[str] = []
        for idx, image in enumerate(images, start=1):
            attachment = await vk_api.upload_message_photo(peer_id, image)
            photo_attachments.append(attachment)
            print(f"Загружено фото {idx}/{len(images)}: {len(image)} Б -> {attachment}")

        doc_attachment: str | None = None
        if doc is not None:
            doc_attachment = await vk_api.upload_message_doc(
                peer_id, doc.content, filename=doc.filename, mime_type=doc.mime_type
            )
            print(f"Загружен PDF: {len(doc.content)} Б -> {doc_attachment}")

        photos_only = ",".join(photo_attachments)
        all_items = ",".join([*photo_attachments, *([doc_attachment] if doc_attachment else [])])

        if args.check_peer_id is not None and doc_attachment is not None:
            ok_full, detail_full = await _try_send(args.check_peer_id, all_items, "фото+PDF")
            if ok_full:
                print("Проверка на втором диалоге: фото+PDF доставлены (doc переиспользуется).")
                print(f"FORECAST_2027_DEMO_ATTACHMENTS={all_items}")
                return 0

            print(f"Проверка на втором диалоге: фото+PDF не доставлены ({detail_full}).")
            ok_photos, detail_photos = await _try_send(
                args.check_peer_id, photos_only, "только фото"
            )
            if ok_photos:
                print("Проверка на втором диалоге: только фото доставлены.")
            else:
                print(f"Проверка на втором диалоге: только фото не доставлены ({detail_photos}).")
            print("Рекомендация: в .env фиксируем только фото; PDF бот дозагрузит отдельно с повторами.")
            print(f"FORECAST_2027_DEMO_ATTACHMENTS={photos_only}")
            return 0 if ok_photos else 1

        if doc_attachment is not None:
            print("Второй диалог не проверялся (--check-peer-id не задан).")
            print(f"Вариант 1 (фото+PDF, если VK пустит doc между диалогами):")
            print(f"FORECAST_2027_DEMO_ATTACHMENTS={all_items}")
            print("Вариант 2 (только фото, PDF дозагружается отдельно per-peer):")
            print(f"FORECAST_2027_DEMO_ATTACHMENTS={photos_only}")
        else:
            print(f"FORECAST_2027_DEMO_ATTACHMENTS={photos_only}")
        return 0
    finally:
        await vk_api.close_client()


def main() -> None:
    setup_logging()
    args = _parse_args()
    sys.exit(asyncio.run(_run(args)))


if __name__ == "__main__":
    main()
