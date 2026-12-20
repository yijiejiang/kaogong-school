import contextlib
import json

from fastapi.testclient import TestClient

from app.main import app


def _session_id_from(body: str) -> str:
    for line in body.splitlines():
        if not line.startswith("data: "):
            continue
        try:
            event = json.loads(line[6:])
        except json.JSONDecodeError:
            continue
        if event.get("type") == "session" and event.get("session_id"):
            return str(event["session_id"])
    raise AssertionError("missing session event")


def test_format_quote_message_labels_and_quotes_lines() -> None:
    from app.api.chat import ChatQuote, _format_quote_message

    assert _format_quote_message("问题", None) == "问题"
    assert (
        _format_quote_message(
            "问题", ChatQuote(message_id="m1", author="counselor", excerpt="  ")
        )
        == "问题"
    )
    formatted = _format_quote_message(
        "这里怎么理解？",
        ChatQuote(message_id="m1", author="counselor", excerpt="第一行\n第二行"),
    )
    assert formatted == (
        "（学生引用了辅导员之前的回答）\n> 第一行\n> 第二行\n\n这里怎么理解？"
    )
    assert _format_quote_message(
        "追问", ChatQuote(author="user", excerpt="我之前的提问")
    ).startswith("（学生引用了自己之前的一条消息）\n> 我之前的提问")
    assert _format_quote_message(
        "追问", ChatQuote(author="deepseek_harness", excerpt="分析")
    ).startswith("（学生引用了DeepSeek Harness之前的回答）")


def test_adk_chat_quote_reaches_model_and_keeps_original_for_history() -> None:
    from app.api.chat import APP_NAME, _event_text
    from app.services.adk_runtime import get_session_service

    user_id = "pytest-quote-adk"

    async def load_session(session_id: str):
        return await get_session_service().get_session(
            app_name=APP_NAME, user_id=user_id, session_id=session_id
        )

    with TestClient(app) as client:
        response = client.post(
            "/api/chat/stream",
            json={
                "message": "这里怎么理解？",
                "user_id": user_id,
                "quote": {
                    "message_id": "assistant-1",
                    "author": "counselor",
                    "excerpt": "第一行\n第二行",
                },
            },
        )
        assert response.status_code == 200
        session_id = _session_id_from(response.text)
        assert '"type": "done"' in response.text

        session = client.portal.call(load_session, session_id)
        user_events = [event for event in session.events if event.author == "user"]
        assert len(user_events) == 1
        model_text = _event_text(user_events[0])
        assert model_text.startswith(
            "（学生引用了辅导员之前的回答）\n> 第一行\n> 第二行\n\n"
        )
        assert model_text.endswith("这里怎么理解？")

        history = client.get(
            f"/api/chat/sessions/{session_id}/messages",
            params={"user_id": user_id},
        ).json()["messages"]
        user_message = next(item for item in history if item["role"] == "user")
        assert user_message["content"] == "这里怎么理解？"
        assert user_message["quote"] == {
            "message_id": "assistant-1",
            "author": "counselor",
            "excerpt": "第一行\n第二行",
        }
        assistant_messages = [
            item for item in history if item["role"] == "assistant"
        ]
        assert assistant_messages
        assert all("quote" not in item for item in assistant_messages)


def test_adk_chat_without_quote_omits_quote_field() -> None:
    user_id = "pytest-quote-empty"

    with TestClient(app) as client:
        response = client.post(
            "/api/chat/stream",
            json={"message": "普通提问", "user_id": user_id},
        )
        assert response.status_code == 200
        session_id = _session_id_from(response.text)
        history = client.get(
            f"/api/chat/sessions/{session_id}/messages",
            params={"user_id": user_id},
        ).json()["messages"]
        user_message = next(item for item in history if item["role"] == "user")
        assert user_message["content"] == "普通提问"
        assert "quote" not in user_message


def test_harness_chat_quote_reaches_runner_and_history(monkeypatch) -> None:
    from app.api import chat
    from app.services.deepseek_harness_runner import HarnessReply
    from app.services.dsh_llm import DshLlmConfig

    captured: dict[str, str] = {}

    async def fake_harness(message, history, **kwargs):
        captured["message"] = message
        return HarnessReply("收到引用。", [])

    monkeypatch.setattr(chat, "run_harness_chat", fake_harness)
    monkeypatch.setattr(
        chat,
        "resolve_dsh_llm",
        lambda llm: DshLlmConfig(
            provider="deepseek-official",
            model="deepseek-flash",
            api_base="https://deepseek.invalid",
            api_key="test-key",
        ),
    )

    user_id = "pytest-quote-dsh"
    with TestClient(app) as client, contextlib.ExitStack() as cleanup:
        first = client.post(
            "/api/chat/stream",
            json={"message": "先开个会话", "user_id": user_id},
        )
        assert first.status_code == 200
        session_id = _session_id_from(first.text)

        second = client.post(
            "/api/chat/stream",
            json={
                "message": "展开讲讲",
                "user_id": user_id,
                "session_id": session_id,
                "assistant_mode": "dsh",
                "quote": {
                    "message_id": "assistant-2",
                    "author": "tutor",
                    "excerpt": "判断推理要抓关键词",
                },
            },
        )
        assert second.status_code == 200
        assert captured["message"] == (
            "（学生引用了答疑老师之前的回答）\n> 判断推理要抓关键词\n\n展开讲讲"
        )

        history = client.get(
            f"/api/chat/sessions/{session_id}/messages",
            params={"user_id": user_id},
        ).json()["messages"]
        quoted_user = next(
            item
            for item in reversed(history)
            if item["role"] == "user" and item["content"] == "展开讲讲"
        )
        assert quoted_user["quote"] == {
            "message_id": "assistant-2",
            "author": "tutor",
            "excerpt": "判断推理要抓关键词",
        }
