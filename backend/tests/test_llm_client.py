"""Тесты CJK-фильтра и повторного запроса в app.llm.client."""

from __future__ import annotations

import logging
from unittest.mock import AsyncMock

import httpx
import pytest

from app.llm import client


def _response(text: str, *, status_code: int = 200) -> httpx.Response:
    body = {
        "model": "deepseek-v4-flash",
        "choices": [
            {
                "message": {"content": text},
                "finish_reason": "stop",
            }
        ],
        "usage": {
            "prompt_tokens": 100,
            "completion_tokens": 50,
            "prompt_cache_hit_tokens": 10,
        },
    }
    return httpx.Response(status_code=status_code, json=body)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("вытащит на поверхность 家庭ные и эмоциональные счёты", True),
        ("символ \u3400 из CJK Extension A", True),
        ("хирагана あ и катакана ア", True),
        ("Обычный русский текст с датой 11.05.1990 и знаком ♈", False),
        ("Plain English with punctuation — ok!", False),
    ],
)
def test_has_cjk(text: str, expected: bool) -> None:
    assert client.has_cjk(text) is expected


async def test_send_with_retries_retries_on_cjk_and_logs_no_text(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    bad_text = "вытащит на поверхность 家庭ные и эмоциональные счёты"
    clean_text = "вытащит на поверхность семейные и эмоциональные счёты"
    http = httpx.AsyncClient(base_url="https://example.test")
    post = AsyncMock(side_effect=[_response(bad_text), _response(clean_text)])
    sleep = AsyncMock()
    monkeypatch.setattr(http, "post", post)
    monkeypatch.setattr(client.asyncio, "sleep", sleep)

    try:
        with caplog.at_level(logging.WARNING):
            result = await client._send_with_retries(
                http,
                {"model": "deepseek-v4-flash", "messages": []},
                model="deepseek-v4-flash",
                provider_label="DeepSeek",
            )
    finally:
        await http.aclose()

    assert result.text == clean_text
    assert post.await_count == 2
    sleep.assert_awaited_once_with(client.RETRY_DELAY_S)
    assert "CJK" in caplog.text
    assert "家庭" not in caplog.text
    assert "вытащит на поверхность" not in caplog.text


async def test_send_with_retries_raises_when_cjk_persists(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    bad_text = "секретное имя и 家庭ные счёты"
    http = httpx.AsyncClient(base_url="https://example.test")
    post = AsyncMock(side_effect=[_response(bad_text), _response(bad_text)])
    sleep = AsyncMock()
    monkeypatch.setattr(http, "post", post)
    monkeypatch.setattr(client.asyncio, "sleep", sleep)

    try:
        with caplog.at_level(logging.WARNING), pytest.raises(client.LLMError, match="CJK"):
            await client._send_with_retries(
                http,
                {"model": "deepseek-v4-flash", "messages": []},
                model="deepseek-v4-flash",
                provider_label="DeepSeek",
            )
    finally:
        await http.aclose()

    assert post.await_count == 2
    assert "家庭" not in caplog.text
    assert "секретное имя" not in caplog.text
