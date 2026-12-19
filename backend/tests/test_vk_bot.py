"""VK-адаптер и Callback: фон, повторы, клавиатуры и отправка без сети и БД."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import BackgroundTasks
from pydantic import SecretStr
from starlette.requests import Request

from app.chatbot.types import AppButton, Button, Document, Job, LinkButton, Reply
from app.config import Settings
from app.models import Platform, User
from app.services import users
from app.vk import api, bot
from app.web.routes import vk_callback as callback


@pytest.mark.parametrize("text", ["а" * 9000, ("слово " * 2000), ("абзац\n\n" * 1500)])
def test_split_long_text(text):
    parts = bot.split_text(text)
    assert len(parts) >= 3
    assert all(0 < len(part) <= 4000 for part in parts)
    assert "".join("".join(parts).split()) == "".join(text.split())


def test_split_prefers_paragraph_then_line_then_word():
    assert bot.split_text("абзац\n\nстрока слово", 13) == ["абзац", "строка слово"]
    assert bot.split_text("строка\nслово слово", 13) == ["строка", "слово слово"]
    assert bot.split_text("слово слово слово", 12) == ["слово слово", "слово"]
    assert bot.split_text(" \n ") == []
    with pytest.raises(ValueError):
        bot.split_text("текст", 0)


def test_strip_markdown():
    assert bot.strip_markdown("## Заголовок\n**Жирный** текст\n### Ещё\nТело") == (
        "Заголовок\n\nЖирный текст\n\nЕщё\n\nТело"
    )


def test_keyboard_all_button_types(monkeypatch):
    monkeypatch.setattr(
        bot,
        "get_settings",
        lambda: SimpleNamespace(
            vk_app_id=123,
            vk_group_id=456,
        ),
    )
    reply = Reply(
        "Меню",
        buttons=[
            [Button("Карта", {"cmd": "natal"})],
            [LinkButton("Сайт", "https://example.com")],
            [AppButton("Пара", "pair")],
        ],
    )
    keyboard = json.loads(bot.keyboard_json(reply))
    assert keyboard["one_time"] is False
    assert keyboard["inline"] is False
    text, link, app = [row[0] for row in keyboard["buttons"]]
    assert text["color"] == "secondary"
    assert json.loads(text["action"]["payload"]) == {"cmd": "natal"}
    assert link == {
        "action": {
            "type": "open_link",
            "label": "Сайт",
            "link": "https://example.com",
        }
    }
    assert app["action"] == {
        "type": "open_app",
        "label": "Пара",
        "app_id": 123,
        "owner_id": -456,
        "hash": "pair",
    }
    inline = json.loads(bot.keyboard_json(Reply("Текст", buttons=reply.buttons, inline=True)))
    assert inline["inline"] is True
    assert "one_time" not in inline
    assert bot.keyboard_json(Reply("Без кнопок")) is None


@pytest.mark.parametrize("inline,rows,width", [(False, 11, 1), (True, 7, 1), (False, 1, 6)])
def test_keyboard_rejects_oversize(inline, rows, width):
    reply = Reply("Текст", [[Button("Кнопка", {})] * width] * rows, inline)
    with pytest.raises(ValueError):
        bot.keyboard_json(reply)


def test_keyboard_rejects_inline_over_10_buttons():
    # Рядов мало, но кнопок 12 — VK отвечает 911.
    reply = Reply("Текст", [[Button("К", {})] * 3] * 4, inline=True)
    with pytest.raises(ValueError, match="10"):
        bot.keyboard_json(reply)


async def test_send_message_uses_existing_transport(monkeypatch):
    result = api.SendResult(user_id=100, message_id=42)
    send = AsyncMock(return_value=[result])
    monkeypatch.setattr(api, "_send_chunk", send)
    assert await api.send_message(100, "ответ", random_id=12, keyboard="{}") is result
    send.assert_awaited_once_with([100], "ответ", 12, "{}", None)


async def test_reply_image_goes_as_attachment_with_first_part(monkeypatch):
    upload = AsyncMock(return_value="photo-1_2")
    send = AsyncMock(return_value=api.SendResult(user_id=100, message_id=42))
    monkeypatch.setattr(bot.api, "upload_message_photo", upload)
    monkeypatch.setattr(bot.api, "send_message", send)
    reply = Reply("а" * 5000, [[Button("Дальше", {"cmd": "pair_full"})]], inline=True, image=b"png")
    assert await bot._send_replies(100, "k", [reply], 0, 7) == 2
    upload.assert_awaited_once_with(100, b"png")
    first, last = send.await_args_list
    assert first.kwargs["attachment"] == "photo-1_2" and first.kwargs["keyboard"] is None
    assert "attachment" not in last.kwargs and last.kwargs["keyboard"]


async def test_reply_without_photo_right_still_sends_text(monkeypatch):
    # Ключу сообщества не выдано право «фотографии» — тизер уходит одним текстом.
    upload = AsyncMock(side_effect=api.VkError("VK photos.getMessagesUploadServer: ошибка 15"))
    send = AsyncMock(return_value=api.SendResult(user_id=100, message_id=42))
    monkeypatch.setattr(bot.api, "upload_message_photo", upload)
    monkeypatch.setattr(bot.api, "send_message", send)
    assert await bot._send_replies(100, "k", [Reply("тизер", image=b"png")], 0, 7) == 1
    assert "attachment" not in send.await_args.kwargs


@pytest.fixture
def session():
    value = SimpleNamespace(commit=AsyncMock(), rollback=AsyncMock(), added=[])
    value.add = value.added.append
    return value


@pytest.fixture
def adapter(monkeypatch, session):
    class SessionContext:
        async def __aenter__(self):
            return session

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr(bot, "get_sessionmaker", lambda: SessionContext)
    user = User(id=7, platform=Platform.VK, external_id="100", subscribed=False)
    create = AsyncMock(return_value=user)
    handle = AsyncMock(
        return_value=[Reply("## Ответ\n" + "а" * 9000, [[Button("Меню", {"cmd": "menu"})]])]
    )
    send = AsyncMock(return_value=api.SendResult(user_id=100, message_id=42))
    monkeypatch.setattr(bot.users, "get_or_create", create)
    monkeypatch.setattr(bot.router, "handle", handle)
    monkeypatch.setattr(bot.api, "send_message", send)
    return SimpleNamespace(create=create, handle=handle, send=send)


def message():
    return {
        "message": {
            "from_id": 100,
            "peer_id": 100,
            "conversation_message_id": 55,
            "text": "КАРТА",
            "payload": '{"cmd":"natal"}',
            "ref": "karta_1",
        }
    }


async def test_process_message_parses_and_sends_parts(adapter, session):
    await bot.process_message(message())
    incoming = adapter.handle.await_args.args[2]
    assert incoming.platform == "vk"
    assert incoming.external_id == "100"
    assert incoming.payload == {"cmd": "natal"}
    assert incoming.ref == "karta_1"
    [event] = session.added
    assert event.name == bot.events.BOT_REF
    assert event.props == {"ref": "karta_1", "ref_source": None}
    assert adapter.create.await_args.kwargs["subscribed"] is False
    session.commit.assert_awaited_once()
    calls = adapter.send.await_args_list
    assert len(calls) >= 3
    assert all(len(call.args[1]) <= 4000 for call in calls)
    assert all(call.kwargs["keyboard"] is None for call in calls[:-1])
    assert calls[-1].kwargs["keyboard"] is not None
    ids = [call.kwargs["random_id"] for call in calls]
    assert len(set(ids)) == len(ids)
    adapter.send.reset_mock()
    await bot.process_message(message())
    assert ids == [call.kwargs["random_id"] for call in adapter.send.await_args_list]


@pytest.mark.parametrize("payload", ["не JSON", "[]", "null", None])
async def test_invalid_payload_is_ignored(adapter, payload):
    obj = message()
    obj["message"]["payload"] = payload
    await bot.process_message(obj)
    assert adapter.handle.await_args.args[2].payload is None


@pytest.mark.parametrize("changes", [{"out": 1}, {"peer_id": 2000000001}, {"from_id": -1}])
async def test_adapter_ignores_outgoing_and_group_chats(adapter, changes):
    obj = message()
    obj["message"].update(changes)
    await bot.process_message(obj)
    adapter.handle.assert_not_awaited()
    adapter.send.assert_not_awaited()


async def test_send_refusal_stops_remaining_parts(adapter):
    adapter.send.return_value = api.SendResult(user_id=100, error_code=901)
    await bot.process_message(message())
    adapter.send.assert_awaited_once()


async def test_job_runs_after_first_replies_in_new_session(adapter, monkeypatch, session):
    """«Считаю» уходит до долгой работы, разбор — после неё, random_id не повторяются."""
    adapter.handle.return_value = [Reply("Считаю"), Job("natal_report")]
    order: list[str] = []

    async def send(peer_id, text, **kwargs):
        order.append(text)
        return api.SendResult(user_id=100, message_id=1)

    async def run_job(_session, user, job):
        order.append(f"job:{job.name}:{user.id}")
        return [Reply("Разбор")]

    adapter.send.side_effect = send
    monkeypatch.setattr(bot.users, "get_by_id", AsyncMock(return_value=User(id=7)))
    monkeypatch.setattr(bot.router, "run_job", run_job)
    await bot.process_message(message())
    assert order == ["Считаю", "job:natal_report:7", "Разбор"]
    ids = [call.kwargs["random_id"] for call in adapter.send.await_args_list]
    assert len(set(ids)) == 2
    assert session.commit.await_count == 2


async def test_background_error_does_not_log_message(adapter, caplog):
    adapter.handle.side_effect = RuntimeError("секретный текст рождения")
    await bot.process_message(message())
    assert "RuntimeError" in caplog.text
    assert "секретный текст" not in caplog.text
    adapter.send.assert_not_awaited()


@pytest.fixture
def callback_setup(monkeypatch):
    settings = SimpleNamespace(
        vk_callback_enabled=True,
        vk_bot_enabled=True,
        vk_group_id=456,
        vk_callback_secret=SecretStr("secret"),
        vk_callback_confirmation="confirmed",
    )
    monkeypatch.setattr(callback, "get_settings", lambda: settings)
    monkeypatch.setattr(callback.users, "get_or_create", AsyncMock(return_value=User(id=7)))
    monkeypatch.setattr(callback.users, "fill_vk_name", AsyncMock())
    monkeypatch.setattr(callback.users, "mark_vk_messages_allowed", lambda user: False)
    monkeypatch.setattr(callback.users, "clear_delivery_block", lambda user: False)
    monkeypatch.setattr(callback.events, "log", AsyncMock())
    monkeypatch.setattr(callback.storage, "seen", AsyncMock(return_value=False))
    return settings


async def invoke_callback(session, **changes):
    body = {
        "type": "message_new",
        "group_id": 456,
        "secret": "secret",
        "event_id": "event-1",
        "object": message(),
    }
    body.update(changes)

    async def receive():
        return {"type": "http.request", "body": json.dumps(body).encode()}

    request = Request({"type": "http", "method": "POST", "path": "/vk/callback"}, receive)
    background = BackgroundTasks()
    response = await callback.vk_callback(request, session, background)
    return response, background


async def test_callback_schedules_only_after_commit(callback_setup, session, monkeypatch):
    process = AsyncMock()
    monkeypatch.setattr(callback.vk_bot, "process_message", process)
    response, background = await invoke_callback(session)
    assert response.body == b"ok"
    session.commit.assert_awaited_once()
    process.assert_not_awaited()
    assert len(background.tasks) == 1
    await background()
    process.assert_awaited_once_with(message())
    assert callback.users.get_or_create.await_args.kwargs["subscribed"] is False


async def test_callback_disabled_keeps_old_behavior(callback_setup, session):
    callback_setup.vk_bot_enabled = False
    response, background = await invoke_callback(session)
    assert response.body == b"ok"
    assert background.tasks == []
    callback.storage.seen.assert_not_awaited()
    assert "subscribed" not in callback.users.get_or_create.await_args.kwargs


async def test_callback_duplicate_does_not_schedule(callback_setup, session):
    callback.storage.seen.return_value = True
    response, background = await invoke_callback(session)
    assert response.body == b"ok"
    assert background.tasks == []


@pytest.mark.parametrize("event_id", [None, "", "x" * 65])
async def test_callback_missing_event_id_is_not_dispatched(callback_setup, session, event_id):
    response, background = await invoke_callback(session, event_id=event_id)
    assert response.body == b"ok"
    assert background.tasks == []
    callback.storage.seen.assert_not_awaited()


async def test_callback_bad_secret_does_not_dispatch(callback_setup, session):
    response, background = await invoke_callback(session, secret="wrong")
    assert response.status_code == 403
    assert background.tasks == []
    session.commit.assert_not_awaited()


async def test_existing_user_subscription_is_unchanged(monkeypatch, session):
    user = User(id=7, subscribed=True)
    monkeypatch.setattr(users, "_find", AsyncMock(return_value=user))
    result = await users.get_or_create(
        session,
        platform=Platform.VK,
        external_id="100",
        subscribed=False,
    )
    assert result is user
    assert result.subscribed is True


async def test_new_bot_user_is_inserted_without_subscription(monkeypatch, session):
    monkeypatch.setattr(users, "_find", AsyncMock(return_value=None))
    user = User(id=7, subscribed=False)
    session.scalars = AsyncMock(return_value=Mock(first=Mock(return_value=user)))
    assert (
        await users.get_or_create(
            session,
            platform=Platform.VK,
            external_id="100",
            subscribed=False,
        )
        is user
    )
    statement = session.scalars.await_args.args[0]
    assert statement.compile().params["subscribed"] is False


async def test_message_allow_does_not_subscribe_or_start_bot(callback_setup, session):
    response, background = await invoke_callback(
        session,
        type="message_allow",
        object={"user_id": 100},
    )
    assert response.body == b"ok"
    assert background.tasks == []
    assert callback.users.get_or_create.await_args.kwargs["subscribed"] is False
    callback.storage.seen.assert_not_awaited()


def test_bot_disabled_by_default(monkeypatch):
    monkeypatch.delenv("VK_BOT_ENABLED", raising=False)
    settings = Settings(_env_file=None, deepseek_api_key="test", database_url="test", debug=False)
    assert settings.vk_bot_enabled is False


# --- «стоп»/«старт» владельца: message_reply ---------------------------------


def owner_reply(text="стоп", **changes):
    # message_reply в 5.199 — сам объект сообщения, без обёртки message.
    obj = {
        "from_id": -456, "peer_id": 100, "out": 1, "admin_author_id": 1,
        "conversation_message_id": 77, "text": text,
    }
    obj.update(changes)
    return obj


@pytest.mark.parametrize("text", ["стоп", " СТАРТ "])
def test_owner_command_parses_stop_and_start(text):
    assert bot.owner_command(owner_reply(text)) == (100, 77, text)
    assert bot.owner_command({"message": owner_reply(text)}) == (100, 77, text)


@pytest.mark.parametrize(
    "obj",
    [
        owner_reply("Привет! Я Звездочёт"),
        owner_reply("стоп, сейчас пришлю"),
        owner_reply(peer_id=2000000001),
        owner_reply(conversation_message_id=None),
        owner_reply(text=None),
    ],
)
def test_owner_command_ignores_other_outgoing(obj):
    assert bot.owner_command(obj) is None


async def test_process_owner_message_pauses_and_deletes(adapter, session, monkeypatch):
    handle_owner = AsyncMock(return_value=True)
    delete = AsyncMock(return_value=True)
    monkeypatch.setattr(bot.router, "handle_owner", handle_owner)
    monkeypatch.setattr(bot.api, "delete_message", delete)
    await bot.process_owner_message(owner_reply())
    assert adapter.create.await_args.kwargs["external_id"] == "100"
    assert handle_owner.await_args.args[2] == "стоп"
    session.commit.assert_awaited_once()
    delete.assert_awaited_once_with(100, 77)
    adapter.send.assert_not_awaited()


async def test_callback_schedules_owner_command(callback_setup, session, monkeypatch):
    process = AsyncMock()
    monkeypatch.setattr(callback.vk_bot, "process_owner_message", process)
    response, background = await invoke_callback(
        session, type="message_reply", object=owner_reply()
    )
    assert response.body == b"ok"
    session.commit.assert_awaited_once()
    callback.users.get_or_create.assert_not_awaited()
    assert len(background.tasks) == 1
    await background()
    process.assert_awaited_once_with(owner_reply())


async def test_callback_ignores_bot_own_reply(callback_setup, session):
    response, background = await invoke_callback(
        session, type="message_reply", object=owner_reply("Привет! Я Звездочёт")
    )
    assert response.body == b"ok"
    assert background.tasks == []
    callback.storage.seen.assert_not_awaited()
    callback.users.get_or_create.assert_not_awaited()


async def test_reply_multiple_images_and_document_attachments(monkeypatch):
    photo = AsyncMock(side_effect=["photo-1_10", "photo-1_11"])
    doc = AsyncMock(return_value="doc-1_20_key")
    send = AsyncMock(return_value=api.SendResult(user_id=100, message_id=42))
    monkeypatch.setattr(bot.api, "upload_message_photo", photo)
    monkeypatch.setattr(bot.api, "upload_message_doc", doc)
    monkeypatch.setattr(bot.api, "send_message", send)

    reply = Reply(
        "Витрина 2027",
        images=[b"png1", b"png2"],
        document=Document(filename="sample.pdf", content=b"%PDF-1.4"),
    )
    assert await bot._send_replies(100, "k", [reply], 0, 7) == 1
    assert photo.await_count == 2
    doc.assert_awaited_once_with(
        100, b"%PDF-1.4", filename="sample.pdf", mime_type="application/pdf"
    )
    assert send.await_args.kwargs["attachment"] == "photo-1_10,photo-1_11,doc-1_20_key"


async def test_reply_without_doc_right_falls_back_to_text(monkeypatch):
    photo = AsyncMock(side_effect=api.VkError("VK photos: ошибка 15"))
    doc = AsyncMock(side_effect=api.VkError("VK docs: ошибка 15"))
    send = AsyncMock(return_value=api.SendResult(user_id=100, message_id=42))
    monkeypatch.setattr(bot.api, "upload_message_photo", photo)
    monkeypatch.setattr(bot.api, "upload_message_doc", doc)
    monkeypatch.setattr(bot.api, "send_message", send)

    reply = Reply(
        "Витрина 2027",
        images=[b"png1"],
        document=Document(filename="sample.pdf", content=b"%PDF-1.4"),
    )
    assert await bot._send_replies(100, "k", [reply], 0, 7) == 1
    assert "attachment" not in send.await_args.kwargs


async def test_upload_message_doc_parses_v5_dict_response(monkeypatch):
    calls: list[tuple[str, dict]] = []

    async def fake_request(method: str, data: dict):
        calls.append((method, data))
        if method == "docs.getMessagesUploadServer":
            return {"upload_url": "https://upload.vk.ru/doc"}
        if method == "docs.save":
            return {"type": "doc", "doc": {"owner_id": -55, "id": 999, "access_key": "abc"}}
        raise AssertionError(method)

    class FakeResp:
        def json(self):
            return {"file": "uploaded_token"}

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, files):
            assert url == "https://upload.vk.ru/doc"
            assert files["file"][0] == "demo.pdf"
            return FakeResp()

    monkeypatch.setattr(api, "_request", fake_request)
    monkeypatch.setattr(api.httpx, "AsyncClient", lambda **kw: FakeClient())

    attachment = await api.upload_message_doc(100, b"%PDF", filename="demo.pdf")
    assert attachment == "doc-55_999_abc"
    assert calls[0] == ("docs.getMessagesUploadServer", {"peer_id": 100, "type": "doc"})
    assert calls[1] == ("docs.save", {"file": "uploaded_token", "title": "demo.pdf"})


async def test_static_demo_caches_photo_globally_and_doc_per_peer(monkeypatch):
    bot.clear_attachment_cache()
    monkeypatch.setattr(bot, "_configured_demo_attachments", lambda: None)
    photo = AsyncMock(side_effect=["photo-1_10_ak"])
    doc = AsyncMock(side_effect=["doc-1_20_a", "doc-1_21_b"])
    send = AsyncMock(return_value=api.SendResult(user_id=100, message_id=42))
    monkeypatch.setattr(bot.api, "upload_message_photo", photo)
    monkeypatch.setattr(bot.api, "upload_message_doc", doc)
    monkeypatch.setattr(bot.api, "send_message", send)

    reply = Reply(
        "Витрина",
        images=[b"demo_png"],
        document=Document(filename="sample.pdf", content=b"%PDF-demo"),
        static_attachments_key="forecast_2027_demo",
        fallback_text_without_doc="Без образца",
    )
    assert await bot._send_replies(100, "k1", [reply], 0, 1) == 1
    assert await bot._send_replies(100, "k2", [reply], 0, 1) == 1
    assert await bot._send_replies(200, "k3", [reply], 0, 2) == 1

    # Фото загружено один раз на оба peer_id, документ — по разу на каждый peer_id.
    assert photo.await_count == 1
    assert doc.await_count == 2
    assert send.await_args_list[0].kwargs["attachment"] == "photo-1_10_ak,doc-1_20_a"
    assert send.await_args_list[1].kwargs["attachment"] == "photo-1_10_ak,doc-1_20_a"
    assert send.await_args_list[2].kwargs["attachment"] == "photo-1_10_ak,doc-1_21_b"
    bot.clear_attachment_cache()


async def test_env_demo_attachments_skips_uploads(monkeypatch):
    bot.clear_attachment_cache()
    monkeypatch.setattr(
        bot, "_configured_demo_attachments", lambda: "photo-9_1_k, doc-9_2_k"
    )
    photo = AsyncMock()
    doc = AsyncMock()
    send = AsyncMock(return_value=api.SendResult(user_id=100, message_id=42))
    monkeypatch.setattr(bot.api, "upload_message_photo", photo)
    monkeypatch.setattr(bot.api, "upload_message_doc", doc)
    monkeypatch.setattr(bot.api, "send_message", send)

    reply = Reply(
        "С образцом",
        images=[b"demo_png"],
        document=Document(filename="sample.pdf", content=b"%PDF-demo"),
        static_attachments_key="forecast_2027_demo",
        fallback_text_without_doc="Без образца",
    )
    assert await bot._send_replies(100, "k", [reply], 0, 1) == 1
    photo.assert_not_awaited()
    doc.assert_not_awaited()
    assert send.await_args.args[1] == "С образцом"
    assert send.await_args.kwargs["attachment"] == "photo-9_1_k,doc-9_2_k"


async def test_doc_upload_failure_uses_fallback_text(monkeypatch):
    bot.clear_attachment_cache()
    monkeypatch.setattr(bot, "_configured_demo_attachments", lambda: None)
    photo = AsyncMock(return_value="photo-1_10_ak")
    doc = AsyncMock(side_effect=api.VkError("timeout"))
    send = AsyncMock(return_value=api.SendResult(user_id=100, message_id=42))
    monkeypatch.setattr(bot.api, "upload_message_photo", photo)
    monkeypatch.setattr(bot.api, "upload_message_doc", doc)
    monkeypatch.setattr(bot.api, "send_message", send)

    reply = Reply(
        "Выше полный 10-страничный образец",
        images=[b"demo_png"],
        document=Document(filename="sample.pdf", content=b"%PDF-demo"),
        static_attachments_key="forecast_2027_demo",
        fallback_text_without_doc="Описание без упоминания PDF",
    )
    assert await bot._send_replies(100, "k", [reply], 0, 1) == 1
    assert send.await_args.args[1] == "Описание без упоминания PDF"
    assert send.await_args.kwargs["attachment"] == "photo-1_10_ak"
    bot.clear_attachment_cache()


async def test_stale_cached_attachment_invalidates_and_reuploads(monkeypatch):
    bot.clear_attachment_cache()
    monkeypatch.setattr(bot, "_configured_demo_attachments", lambda: None)
    photo = AsyncMock(side_effect=["photo-1_old", "photo-1_new"])
    doc = AsyncMock(side_effect=["doc-1_old", "doc-1_new"])
    send = AsyncMock(
        side_effect=[
            api.SendResult(user_id=100, message_id=1),
            api.VkError("VK messages.send: ошибка 100 — invalid attachment"),
            api.SendResult(user_id=100, message_id=2),
        ]
    )
    monkeypatch.setattr(bot.api, "upload_message_photo", photo)
    monkeypatch.setattr(bot.api, "upload_message_doc", doc)
    monkeypatch.setattr(bot.api, "send_message", send)

    reply = Reply(
        "С образцом",
        images=[b"demo_png"],
        document=Document(filename="sample.pdf", content=b"%PDF-demo"),
        static_attachments_key="forecast_2027_demo",
        fallback_text_without_doc="Без образца",
    )
    assert await bot._send_replies(100, "k1", [reply], 0, 1) == 1
    assert await bot._send_replies(100, "k2", [reply], 0, 1) == 1
    assert photo.await_count == 2
    assert doc.await_count == 2
    assert send.await_args_list[2].kwargs["attachment"] == "photo-1_new,doc-1_new"
    bot.clear_attachment_cache()


async def test_upload_message_doc_retries_on_connect_error(monkeypatch):
    import httpx

    attempts = 0

    async def fake_request(method: str, data: dict):
        if method == "docs.getMessagesUploadServer":
            return {"upload_url": "https://upload.vk.ru/doc"}
        if method == "docs.save":
            return {"doc": {"owner_id": -55, "id": 777, "access_key": "xyz"}}
        raise AssertionError(method)

    class FakeResp:
        status_code = 200

        def json(self):
            return {"file": "uploaded_ok"}

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, files):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise httpx.ConnectError("transient")
            return FakeResp()

    monkeypatch.setattr(api, "_request", fake_request)
    monkeypatch.setattr(api.httpx, "AsyncClient", lambda **kw: FakeClient())
    monkeypatch.setattr(api.asyncio, "sleep", AsyncMock())

    assert await api.upload_message_doc(100, b"%PDF", filename="demo.pdf") == "doc-55_777_xyz"
    assert attempts == 2
