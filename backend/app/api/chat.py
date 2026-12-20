import asyncio
import json
import logging
import re
import uuid
from collections.abc import AsyncGenerator
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse
from google.adk.agents.run_config import RunConfig, StreamingMode
from google.adk.events import Event
from google.adk.sessions.base_session_service import GetSessionConfig
from google.genai import types
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.agents.assistant import create_study_assistant
from app.agents.factory import create_root_agent
from app.config import get_settings
from app.db.models import ChatMessageMeta, ChatSessionFlag
from app.db.session import SessionLocal
from app.schemas.settings import ROLE_KEYS, LlmSettings
from app.services.adk_runtime import RootFirstRunner, get_session_service
from app.services.deepseek_harness_runner import (
    HarnessReply,
    HarnessReportError,
    run_harness_chat,
)
from app.services.dsh_llm import resolve_dsh_llm
from app.services.harness_context import (
    build_harness_context,
    load_mentioned_materials,
    mention_summary,
)
from app.services.llm import resolve_role_model, role_model_config
from app.services.settings_service import llm_configured, load_chat_settings, load_llm_settings
from app.services.usage import record_harness_usage, record_usage

logger = logging.getLogger(__name__)

APP_NAME = "kaogong"
HARNESS_AUTHOR = "deepseek_harness"
HARNESS_HISTORY_EVENTS = 80
HARNESS_HISTORY_MESSAGES = 16
HARNESS_HISTORY_CHARS = 12000
router = APIRouter(prefix="/api/chat", tags=["chat"])

SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",
}


class ChatQuote(BaseModel):
    message_id: str = Field(default="", max_length=128)
    author: str = Field(default="", max_length=64)
    excerpt: str = Field(default="", max_length=2000)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=20000)
    session_id: str | None = None
    user_id: str = "local-user"
    # 从报告页跳转时带上，让改卷老师知道学生在问哪一份卷子
    attempt_id: str | None = None
    # 续接上一位老师：跳过辅导员分诊，直接由这位老师回答
    continue_with: str | None = None
    assistant_mode: Literal["legacy", "default", "dsh"] = "default"
    page: Literal["", "library", "exams", "dashboard", "settings"] = ""
    material_id: str = Field(default="", max_length=64)
    exam_id: str = Field(default="", max_length=64)
    # 用户在输入框里 @ 的资料，作为本轮回答的上下文并按需检索
    material_ids: list[str] = Field(default_factory=list, max_length=10)
    # 用户引用某条历史消息追问时带上来源信息和摘录
    quote: ChatQuote | None = None
    request_id: str | None = Field(default=None, min_length=1, max_length=100)


class SessionFlagUpdate(BaseModel):
    pinned: bool | None = None
    archived: bool | None = None
    title: str | None = None


def _sse(payload: dict) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


_QUOTE_AUTHOR_LABELS = {
    "user": "自己",
    "counselor": "辅导员",
    "supervisor": "学习督导",
    "examiner": "出卷老师",
    "collector": "资料搜集",
    "organizer": "资料整理",
    "tutor": "答疑老师",
    "grader": "改卷老师",
    "knowledge": "答疑老师",
    "deepseek_harness": "DeepSeek Harness",
}


def _quote_author_label(author: str) -> str:
    key = str(author or "").strip()
    if not key:
        return "之前的回答"
    return _QUOTE_AUTHOR_LABELS.get(key, key[:64])


def _format_quote_message(message: str, quote: ChatQuote | None) -> str:
    if quote is None:
        return message
    excerpt = str(quote.excerpt or "").strip()[:2000]
    if not excerpt:
        return message
    label = _quote_author_label(quote.author)
    if label == "自己":
        intro = "（学生引用了自己之前的一条消息）"
    else:
        intro = f"（学生引用了{label}之前的回答）"
    quoted = "\n".join(f"> {line}" for line in excerpt.splitlines()) or "> "
    return f"{intro}\n{quoted}\n\n{message}"


async def _save_message_meta(
    user_id: str,
    session_id: str,
    message_id: str,
    content: str,
    quote: ChatQuote,
) -> None:
    excerpt = str(quote.excerpt or "").strip()[:2000]
    if not message_id or not excerpt:
        return
    try:
        async with SessionLocal() as db:
            row = await db.get(ChatMessageMeta, message_id)
            if row is None:
                row = ChatMessageMeta(
                    message_id=message_id,
                    session_id=session_id,
                    user_id=user_id,
                )
                db.add(row)
            row.content = str(content or "")[:20000]
            row.quote_message_id = str(quote.message_id or "").strip()[:128]
            row.quote_author = str(quote.author or "").strip()[:64]
            row.quote_excerpt = excerpt
            await db.commit()
    except Exception:
        logger.warning("failed to persist message quote", exc_info=True)


async def _load_message_metas(
    session_id: str, user_id: str
) -> dict[str, ChatMessageMeta]:
    try:
        async with SessionLocal() as db:
            rows = list(
                (
                    await db.scalars(
                        select(ChatMessageMeta).where(
                            ChatMessageMeta.session_id == session_id,
                            ChatMessageMeta.user_id == user_id,
                        )
                    )
                ).all()
            )
            return {row.message_id: row for row in rows}
    except Exception:
        logger.warning("failed to load message quotes", exc_info=True)
        return {}


def _event_text(event) -> str:
    if not event.content or not event.content.parts:
        return ""
    return "".join(
        part.text
        for part in event.content.parts
        if getattr(part, "text", None) and not getattr(part, "thought", False)
    )


# 工具参数只挑可展示的字段，避免把整段资料正文推到前端
_TOOL_ARG_KEYS: dict[str, tuple[str, ...]] = {
    "web_search": ("query",),
    "read_web_page": ("url",),
    "import_url": ("url",),
    "search_materials": ("query", "material_id"),
    "search_knowledge": ("query",),
    "search_material_chunks": ("query", "material_id"),
    "find_skills": ("query",),
    "get_skill_detail": ("skill_id_or_name",),
    "load_module_skills": ("module",),
    "get_skill_overview": ("subject", "module"),
    "save_knowledge": ("title",),
    "save_favorite_knowledge": ("title",),
    "save_skill": ("name",),
    "generate_exam": ("subject", "module", "question_count"),
    "reindex_material": ("material_id", "pages", "pdf_mode"),
    "list_materials": ("query", "status"),
    "get_material_overview": ("material_id",),
    "read_material_pages": ("material_id", "pages"),
    "get_paper_set_detail": ("set_id",),
    "locate_answer_book_pages": ("set_title", "material_id"),
    "read_answer_book_pages": ("material_id", "pages"),
    "read_answer_book_for_set": ("set_title", "material_id"),
    "save_paper_set_answers": ("set_id",),
    "reverify_paper_set": ("set_id",),
    "wait_for_material_ingest": ("material_id",),
    "list_review_questions": ("material_id", "reason", "limit"),
    "get_question_detail": ("question_id",),
    "lookup_question_answers": ("question_ids",),
    "review_question": ("question_id", "answer"),
    "review_questions_batch": ("dry_run",),
    "repair_question_context": ("question_id",),
    "save_question_context": ("question_id",),
    "recrop_question": ("question_id",),
    "inspect_question_image": ("question_id",),
}


def _short_text(value: object, limit: int = 120) -> str:
    return str(value or "").strip().replace("\n", " ")[:limit]


def _tool_detail(name: str, args: object) -> str:
    if not isinstance(args, dict):
        return ""
    keys = _TOOL_ARG_KEYS.get(name)
    if keys is None:
        keys = tuple(
            key
            for key, value in args.items()
            if isinstance(value, (str, int, float, bool))
        )[:2]
    parts = [
        _short_text(args.get(key))
        for key in keys
        if args.get(key) not in (None, "", [])
    ]
    return " · ".join(part for part in parts if part)[:200]


def _tool_summary(response: object) -> tuple[str, str]:
    """把工具返回值压成一句给人看的结果。"""
    if not isinstance(response, dict):
        return "done", ""
    raw_status = str(response.get("status") or "").lower()
    status = "error" if raw_status in {"error", "unavailable"} else "done"
    message = _short_text(response.get("message"), 160)
    if message:
        return status, message
    if isinstance(response.get("total_matched"), int):
        pending = response.get("total_pending")
        return status, f"匹配 {response['total_matched']} 道待复核题" + (
            f"（共 {pending} 道）" if isinstance(pending, int) else ""
        )
    if isinstance(response.get("succeeded"), int) and isinstance(
        response.get("failed"), int
    ):
        return status, f"成功 {response['succeeded']}，失败 {response['failed']}"
    if isinstance(response.get("found_count"), int):
        return status, f"找到 {response['found_count']} 条答案"
    if isinstance(response.get("incomplete_page_count"), int):
        return status, f"共 {response.get('pdf_pages', 0)} 页，{response['incomplete_page_count']} 页待处理"
    for key, label in (
        ("results", "条结果"),
        ("chunks", "条片段"),
        ("materials", "份资料"),
        ("skills", "个技能"),
        ("questions", "道题"),
        ("items", "条"),
        ("hits", "条"),
    ):
        value = response.get(key)
        if isinstance(value, list):
            return status, f"返回 {len(value)} {label}"
    total = response.get("total")
    if isinstance(total, int):
        return status, f"共 {total} 项"
    if response.get("exam_id"):
        count = response.get("question_count")
        return status, f"已生成试卷{f'（{count} 题）' if count else ''}"
    title = _short_text(response.get("title"), 80)
    if title:
        return status, title
    return status, ""


_CJK_RE = re.compile(r"[一-鿿]")


def _clean_leading(text: str) -> str:
    """Drop an English scratchpad preamble before the first Chinese line."""
    if not text:
        return ""
    lines = text.splitlines(keepends=True)
    index = next(
        (i for i, line in enumerate(lines) if _CJK_RE.search(line)), None
    )
    if index is None or index == 0:
        return text
    leading = "".join(lines[:index])
    if len(leading) > 400:
        return text
    return "".join(lines[index:]).lstrip()


class _LeadingFilter:
    """Buffer the first chunks until the answer reaches Chinese content."""

    def __init__(self) -> None:
        self._buffers: dict[str, str] = {}
        self._released: set[str] = set()

    def feed(self, author: str, text: str, final: bool = False) -> str:
        if author in self._released:
            return text
        buffer = self._buffers.get(author, "") + text
        if _CJK_RE.search(buffer):
            self._released.add(author)
            self._buffers.pop(author, None)
            return _clean_leading(buffer)
        if final or len(buffer) > 400:
            self._released.add(author)
            self._buffers.pop(author, None)
            return buffer
        self._buffers[author] = buffer
        return ""

    def flush(self) -> list[tuple[str, str]]:
        pending = [
            (author, text)
            for author, text in self._buffers.items()
            if author not in self._released
        ]
        self._buffers.clear()
        return pending


def _event_ui(event) -> list[dict]:
    widgets: list[dict] = []
    for response in event.get_function_responses():
        data = response.response
        if isinstance(data, dict) and isinstance(data.get("ui"), dict):
            widgets.append(data["ui"])
    return widgets


def _friendly_error(exc: Exception) -> str:
    text = str(exc)
    lowered = text.lower()
    if "auth" in lowered or "api key" in lowered or "401" in lowered:
        return "LLM 鉴权失败，请到设置页检查 API Key。"
    if "model" in lowered and ("not found" in lowered or "404" in lowered):
        return "模型名称不可用，请到设置页检查模型名称。"
    if "connect" in lowered or "timeout" in lowered or "timed out" in lowered:
        return "无法连接 LLM 服务，请检查 Base URL 和网络。"
    return text[:300] or "对话失败，请稍后重试。"


async def _ensure_session(
    session_service,
    user_id: str,
    session_id: str,
    message: str,
    attempt_id: str = "",
) -> None:
    session = await session_service.get_session(
        app_name=APP_NAME, user_id=user_id, session_id=session_id
    )
    if session is None:
        state = {"title": message[:40], "user_id": user_id}
        if attempt_id:
            state["active_attempt_id"] = attempt_id
        await session_service.create_session(
            app_name=APP_NAME,
            user_id=user_id,
            session_id=session_id,
            state=state,
        )


async def _save_usage(
    llm: LlmSettings,
    user_id: str,
    session_id: str,
    usage_by_author: dict[str, dict],
) -> None:
    try:
        async with SessionLocal() as db:
            for author, item in usage_by_author.items():
                if author not in ROLE_KEYS:
                    continue
                model = resolve_role_model(llm, author) or llm.default_model
                if get_settings().mock_llm:
                    model = model or "mock-demo"
                endpoint = role_model_config(llm, author)
                await record_usage(
                    db,
                    user_id=user_id,
                    session_id=session_id,
                    role=author,
                    model=model,
                    prompt_tokens=item["prompt_tokens"],
                    completion_tokens=item["completion_tokens"],
                    llm=llm,
                    api_base=endpoint.api_base,
                )
            await db.commit()
    except Exception:
        logger.exception("failed to persist LLM usage")


async def _stream_events(
    runner: RootFirstRunner,
    llm: LlmSettings,
    user_id: str,
    session_id: str,
    message: str,
    quote: ChatQuote | None = None,
) -> AsyncGenerator[str, None]:
    yield _sse({"type": "session", "session_id": session_id})
    streamed_authors: set[str] = set()
    seen_calls: set[str] = set()
    usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    usage_by_author: dict[str, dict] = {}
    leading = _LeadingFilter()
    needs_meta = bool(quote and str(quote.excerpt or "").strip())
    model_message = _format_quote_message(message, quote)

    try:
        async for event in runner.run_async(
            user_id=user_id,
            session_id=session_id,
            new_message=types.Content(
                role="user", parts=[types.Part.from_text(text=model_message)]
            ),
            run_config=RunConfig(streaming_mode=StreamingMode.SSE),
            yield_user_message=needs_meta,
        ):
            if needs_meta and event.author == "user":
                if quote is not None:
                    await _save_message_meta(
                        user_id, session_id, event.id, message, quote
                    )
                continue
            transfer = getattr(event.actions, "transfer_to_agent", None)
            if transfer:
                yield _sse(
                    {"type": "transfer", "from": event.author, "to": transfer}
                )

            # 把工具调用和结果也推给前端，页面显示成一条「执行过程」
            parts = (event.content.parts if event.content else None) or []
            for part in parts:
                call = getattr(part, "function_call", None)
                if call is not None and getattr(call, "name", ""):
                    # 转接由专门的 transfer 事件展示，不再重复成工具调用
                    if call.name == "transfer_to_agent":
                        continue
                    # 流式调用会先发 will_continue 的参数分片，等最后一次完整调用
                    if getattr(call, "will_continue", False) or (
                        getattr(call, "args", None) is None
                        and getattr(call, "partial_args", None)
                    ):
                        continue
                    call_id = str(getattr(call, "id", "") or "")
                    detail = _tool_detail(
                        call.name, getattr(call, "args", None)
                    )
                    key = call_id or f"{event.author}:{call.name}:{detail}"
                    if key not in seen_calls:
                        seen_calls.add(key)
                        yield _sse(
                            {
                                "type": "tool_call",
                                "author": event.author,
                                "name": call.name,
                                "detail": detail,
                                "call_id": call_id,
                            }
                        )
                result = getattr(part, "function_response", None)
                if result is not None and getattr(result, "name", ""):
                    if result.name == "transfer_to_agent":
                        continue
                    status, summary = _tool_summary(
                        getattr(result, "response", None)
                    )
                    yield _sse(
                        {
                            "type": "tool_result",
                            "author": event.author,
                            "name": result.name,
                            "status": status,
                            "summary": summary,
                            "call_id": str(getattr(result, "id", "") or ""),
                        }
                    )

            text = _event_text(event)
            if text:
                if event.partial:
                    text = leading.feed(event.author, text)
                    if text:
                        streamed_authors.add(event.author)
                        yield _sse(
                            {
                                "type": "delta",
                                "author": event.author,
                                "text": text,
                            }
                        )
                elif event.author in streamed_authors:
                    # The final event repeats the aggregated partial text.
                    streamed_authors.discard(event.author)
                else:
                    yield _sse(
                        {
                            "type": "message",
                            "author": event.author,
                            "text": _clean_leading(text),
                        }
                    )

            for widget in _event_ui(event):
                yield _sse(
                    {"type": "ui", "author": event.author, "component": widget}
                )

            if event.error_message:
                yield _sse({"type": "error", "message": event.error_message})

            usage_metadata = event.usage_metadata
            if usage_metadata:
                prompt_tokens = (
                    getattr(usage_metadata, "prompt_token_count", 0) or 0
                )
                completion_tokens = (
                    getattr(usage_metadata, "candidates_token_count", 0) or 0
                )
                total_tokens = (
                    getattr(usage_metadata, "total_token_count", 0) or 0
                )
                usage["prompt_tokens"] += prompt_tokens
                usage["completion_tokens"] += completion_tokens
                usage["total_tokens"] += total_tokens
                entry = usage_by_author.setdefault(
                    event.author,
                    {"prompt_tokens": 0, "completion_tokens": 0},
                )
                entry["prompt_tokens"] += prompt_tokens
                entry["completion_tokens"] += completion_tokens
    except Exception as exc:
        logger.exception("chat stream failed")
        yield _sse({"type": "error", "message": _friendly_error(exc)})
    finally:
        for author, text in leading.flush():
            yield _sse(
                {
                    "type": "message",
                    "author": author,
                    "text": _clean_leading(text),
                }
            )
        await _save_usage(llm, user_id, session_id, usage_by_author)
        yield _sse({"type": "done", "usage": usage, "session_id": session_id})


async def _stream_harness(
    req: ChatRequest, llm: LlmSettings, user_id: str, session_id: str,
) -> AsyncGenerator[str, None]:
    yield _sse({"type": "session", "session_id": session_id})
    endpoint = resolve_dsh_llm(llm)
    service = get_session_service()
    session_args = {"app_name": APP_NAME, "user_id": user_id, "session_id": session_id}
    invocation_id = uuid.uuid4().hex
    task = None
    usage_payload: dict[str, int] = {}
    try:
        session = await service.get_session(
            **session_args,
            config=GetSessionConfig(num_recent_events=HARNESS_HISTORY_EVENTS),
        )
        if session is None:
            raise HarnessReportError("会话已不存在，请新建对话后重试。")
        history = []
        for event in session.events:
            if event.partial or not (content := _event_text(event).strip()):
                continue
            role = "user" if event.author == "user" else "assistant"
            history.append({
                "role": role,
                "content": content[:HARNESS_HISTORY_CHARS],
            })
        model_message = _format_quote_message(req.message, req.quote)
        user_event = Event(
            invocation_id=invocation_id, author="user",
            content=types.Content(
                role="user", parts=[types.Part.from_text(text=model_message)]
            ),
        )
        saved_event = await service.append_event(session, user_event)
        if req.quote and str(req.quote.excerpt or "").strip():
            event_id = str(
                getattr(saved_event, "id", "") or getattr(user_event, "id", "")
            )
            await _save_message_meta(
                user_id, session_id, event_id, req.message, req.quote
            )
        if not endpoint.ready:
            raise HarnessReportError(
                "请先在设置的模型接入中配置 DeepSeek Harness 的 API Key（或对应平台的 API Key）。"
            )
        settings = get_settings()
        queue: asyncio.Queue[tuple[str, object]] = asyncio.Queue()

        async def answer_with_context() -> HarnessReply:
            try:
                previous = next((item["content"] for item in reversed(history) if item["role"] == "user"), "")
                async with SessionLocal() as db:
                    context = await build_harness_context(
                        db, user_id=user_id, message=req.message, previous_user_message=previous,
                        page=req.page, material_id=req.material_id, exam_id=req.exam_id,
                        attempt_id=req.attempt_id or (
                            session.state.get("active_attempt_id", "") if not req.page else ""
                        ),
                        material_ids=req.material_ids,
                    )

                def on_event(event: dict) -> None:
                    queue.put_nowait(("event", event))

                reply = await run_harness_chat(
                    model_message, history[-HARNESS_HISTORY_MESSAGES:], context=context, python=settings.study_report_dsh_python,
                    model=endpoint.model,
                    api_key=endpoint.api_key, api_base=endpoint.api_base,
                    provider=endpoint.provider,
                    user_id=user_id,
                    selection={
                        "page": req.page, "material_id": req.material_id,
                        "exam_id": req.exam_id, "attempt_id": req.attempt_id or "",
                    },
                    on_event=on_event,
                )
                if isinstance(reply, str):
                    reply = HarnessReply(text=reply)
                queue.put_nowait(("done", reply))
                return reply
            except Exception:
                queue.put_nowait(("error", None))
                raise

        task = asyncio.create_task(answer_with_context())
        streamed_calls: set[str] = set()
        reply: HarnessReply | None = None
        getter = asyncio.create_task(queue.get())
        try:
            while True:
                done, _ = await asyncio.wait({getter}, timeout=10)
                if not done:
                    yield ": keep-alive\n\n"
                    continue
                kind, payload = getter.result()
                getter = asyncio.create_task(queue.get())
                if kind == "event":
                    event = payload if isinstance(payload, dict) else {}
                    event_type = str(event.get("type") or "")
                    if event_type == "reasoning":
                        text = str(event.get("text") or "")
                        if text.strip():
                            yield _sse({"type": "reasoning", "text": text})
                    elif event_type == "tool_call":
                        call_id = str(event.get("call_id") or "")
                        streamed_calls.add(call_id)
                        yield _sse({
                            "type": "tool_call",
                            "name": str(event.get("name") or "tool"),
                            "call_id": call_id,
                            "detail": str(event.get("detail") or ""),
                        })
                    elif event_type == "tool_result":
                        call_id = str(event.get("call_id") or "")
                        streamed_calls.add(call_id)
                        yield _sse({
                            "type": "tool_result",
                            "name": str(event.get("name") or "tool"),
                            "call_id": call_id,
                            "status": str(event.get("status") or "done"),
                            "summary": str(event.get("summary") or ""),
                        })
                    continue
                if kind == "done":
                    reply = payload if isinstance(payload, HarnessReply) else None
                    break
                break
        finally:
            getter.cancel()
            await asyncio.gather(getter, return_exceptions=True)
        if reply is None:
            reply = await task
        answer = reply.text
        for tool in reply.tools:
            name = str(tool.get("name") or "tool")
            call_id = str(tool.get("call_id") or "")
            if call_id and call_id in streamed_calls:
                continue
            yield _sse({
                "type": "tool_call", "name": name, "call_id": call_id,
                "detail": str(tool.get("detail") or ""),
            })
            yield _sse({
                "type": "tool_result", "name": name, "call_id": call_id,
                "status": str(tool.get("status") or "done"),
                "summary": str(tool.get("summary") or ""),
            })
        try:
            usage = reply.usage if isinstance(reply, HarnessReply) else {}
            prompt_tokens = (
                int(usage.get("input_tokens") or 0)
                + int(usage.get("cache_read_tokens") or 0)
                + int(usage.get("cache_write_tokens") or 0)
            )
            completion_tokens = int(usage.get("output_tokens") or 0)
            if prompt_tokens or completion_tokens:
                async with SessionLocal() as db:
                    await record_harness_usage(
                        db,
                        user_id=user_id,
                        session_id=session_id,
                        llm=llm,
                        api_base=endpoint.api_base,
                        model=endpoint.model,
                        usage=usage,
                    )
                    await db.commit()
                usage_payload = {
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                    "total_tokens": prompt_tokens + completion_tokens,
                }
        except Exception:
            logger.exception("failed to persist DeepSeek Harness usage")
        session = await service.get_session(
            **session_args, config=GetSessionConfig(num_recent_events=1),
        )
        if session is None:
            raise HarnessReportError("会话已不存在，请新建对话后重试。")
        await service.append_event(session, Event(
            invocation_id=invocation_id, author=HARNESS_AUTHOR,
            content=types.Content(role="model", parts=[types.Part.from_text(text=answer)]),
        ))
        yield _sse({"type": "message", "author": HARNESS_AUTHOR, "text": answer})
    except TimeoutError as exc:
        detail = str(exc).strip()
        yield _sse({
            "type": "error",
            "message": detail or "DeepSeek Harness 运行超过 30 分钟，已停止；请拆分任务后重新发起。",
        })
    except HarnessReportError as exc:
        yield _sse({"type": "error", "message": str(exc)})
    except Exception:
        logger.exception("DeepSeek Harness chat unavailable")
        yield _sse({"type": "error", "message": "DeepSeek Harness 暂不可用，请检查 SDK 和模型接入配置。"})
    finally:
        if task is not None and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
    yield _sse({"type": "done", "usage": usage_payload, "session_id": session_id})


@router.post("/stream")
async def chat_stream(req: ChatRequest) -> StreamingResponse:
    cfg = get_settings()
    user_id = req.user_id or cfg.default_user_id

    async with SessionLocal() as db:
        llm = await load_llm_settings(db)
        chat = await load_chat_settings(db, user_id)
        mentioned_materials = [
            mention_summary(row)
            for row in await load_mentioned_materials(db, req.material_ids)
        ]

    if req.assistant_mode != "dsh" and not llm_configured(llm):
        async def not_configured() -> AsyncGenerator[str, None]:
            yield _sse(
                {
                    "type": "error",
                    "message": "还没有配置 LLM。请到设置页填写 Base URL、API Key 和模型。",
                }
            )
            yield _sse(
                {"type": "done", "usage": {}, "session_id": req.session_id}
            )

        return StreamingResponse(
            not_configured(), media_type="text/event-stream", headers=SSE_HEADERS
        )

    session_id = req.session_id or f"s_{uuid.uuid4().hex}"
    session_service = get_session_service()
    await _unarchive_session(user_id, session_id)

    try:
        await _ensure_session(
            session_service, user_id, session_id, req.message, req.attempt_id or ""
        )
        if req.assistant_mode == "dsh":
            return StreamingResponse(
                _stream_harness(req, llm, user_id, session_id),
                media_type="text/event-stream",
                headers=SSE_HEADERS,
            )
        if chat.single_assistant and not req.continue_with and req.assistant_mode != "legacy":
            root_agent = create_study_assistant(
                llm, attempt_id=req.attempt_id or "", session_id=session_id,
                write_key=(req.request_id or uuid.uuid4().hex) if cfg.assistant_exam_writes else "",
                page=req.page, material_id=req.material_id, exam_id=req.exam_id,
                mentioned_materials=mentioned_materials,
            )
        else:
            root_agent = create_root_agent(
                llm,
                attempt_id=req.attempt_id or "",
                continue_with=req.continue_with or "",
                session_hint=session_id,
                page=req.page,
                material_id=req.material_id,
                exam_id=req.exam_id,
                mentioned_materials=mentioned_materials,
            )
        runner = RootFirstRunner(
            agent=root_agent, app_name=APP_NAME, session_service=session_service
        )
    except Exception as exc:
        logger.exception("failed to initialise chat")
        message = _friendly_error(exc)

        async def setup_failed() -> AsyncGenerator[str, None]:
            yield _sse({"type": "error", "message": message})
            yield _sse(
                {"type": "done", "usage": {}, "session_id": session_id}
            )

        return StreamingResponse(
            setup_failed(), media_type="text/event-stream", headers=SSE_HEADERS
        )

    return StreamingResponse(
        _stream_events(
            runner, llm, user_id, session_id, req.message, quote=req.quote
        ),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )


def _session_sort_key(item: dict) -> tuple[int, float]:
    updated = item.get("updated_at") or 0
    try:
        stamp = float(updated)
    except (TypeError, ValueError):
        stamp = 0.0
    return (0 if item.get("pinned") else 1, -stamp)


@router.get("/sessions")
async def list_sessions(
    user_id: str = Query("local-user"),
    include_archived: bool = Query(False),
) -> list[dict]:
    service = get_session_service()
    response = await service.list_sessions(app_name=APP_NAME, user_id=user_id)
    async with SessionLocal() as db:
        flags = {
            row.session_id: row
            for row in (
                await db.execute(
                    select(ChatSessionFlag).where(
                        ChatSessionFlag.user_id == user_id
                    )
                )
            ).scalars()
        }
    sessions = []
    for session in (response.sessions or []):
        flag = flags.get(session.id)
        archived = bool(flag and flag.archived)
        if archived and not include_archived:
            continue
        sessions.append(
            {
                "id": session.id,
                "title": (
                    (flag.title.strip() if flag and flag.title else "")
                    or (session.state or {}).get("title")
                    or "新会话"
                ),
                "updated_at": session.last_update_time,
                "pinned": bool(flag and flag.pinned and not archived),
                "archived": archived,
            }
        )
    sessions.sort(key=_session_sort_key)
    return sessions


@router.patch("/sessions/{session_id}")
async def update_session_flags(
    session_id: str,
    payload: SessionFlagUpdate,
    user_id: str = Query("local-user"),
) -> dict:
    service = get_session_service()
    session = await service.get_session(
        app_name=APP_NAME, user_id=user_id, session_id=session_id
    )
    if session is None:
        raise HTTPException(status_code=404, detail="会话不存在")

    async with SessionLocal() as db:
        row = await db.get(ChatSessionFlag, session_id)
        if row is None:
            row = ChatSessionFlag(session_id=session_id, user_id=user_id)
            db.add(row)
        elif row.user_id != user_id:
            raise HTTPException(status_code=403, detail="无权操作该会话")
        if payload.archived is not None:
            row.archived = payload.archived
            if payload.archived:
                row.pinned = False
        if payload.pinned is not None:
            row.pinned = payload.pinned
            if payload.pinned:
                row.archived = False
        if payload.title is not None:
            row.title = payload.title.strip()[:255]
        await db.commit()
        return {
            "session_id": session_id,
            "title": (
                row.title.strip()
                or (session.state or {}).get("title")
                or "新会话"
            ),
            "pinned": row.pinned,
            "archived": row.archived,
        }


async def _unarchive_session(user_id: str, session_id: str) -> None:
    """继续聊一个已归档的会话时，自动把它放回最近对话。"""
    try:
        async with SessionLocal() as db:
            row = await db.get(ChatSessionFlag, session_id)
            if row is not None and row.user_id == user_id and row.archived:
                row.archived = False
                await db.commit()
    except Exception:
        logger.warning("failed to clear archived flag", exc_info=True)


@router.get("/sessions/{session_id}/messages")
async def session_messages(
    session_id: str, user_id: str = Query("local-user")
) -> dict:
    service = get_session_service()
    session = await service.get_session(
        app_name=APP_NAME, user_id=user_id, session_id=session_id
    )
    if session is None:
        raise HTTPException(status_code=404, detail="会话不存在")

    messages = []
    pending_ui: dict[str, list[tuple[dict, float]]] = {}
    metas = await _load_message_metas(session_id, user_id)
    for event in session.events or []:
        if event.partial:
            continue
        for widget in _event_ui(event):
            pending_ui.setdefault(event.author, []).append((widget, event.timestamp))
        text = _event_text(event)
        if not text.strip():
            continue
        text = _clean_leading(text)
        if not text.strip():
            continue
        item = {
            "id": event.id,
            "role": "user" if event.author == "user" else "assistant",
            "author": event.author,
            "content": text,
            "created_at": event.timestamp,
        }
        meta = metas.get(event.id)
        if event.author == "user" and meta is not None:
            if meta.content or meta.quote_excerpt:
                item["content"] = meta.content or text
            if meta.quote_excerpt:
                item["quote"] = {
                    "message_id": meta.quote_message_id,
                    "author": meta.quote_author,
                    "excerpt": meta.quote_excerpt,
                }
        widgets = pending_ui.pop(event.author, [])
        if widgets:
            item["ui"] = widgets[0][0]
            for widget, timestamp in widgets[1:]:
                messages.append(
                    {
                        "id": f"ui-{uuid.uuid4().hex}",
                        "role": "assistant",
                        "author": event.author,
                        "content": "",
                        "ui": widget,
                        "created_at": timestamp,
                    }
                )
        messages.append(item)

    for author, widgets in pending_ui.items():
        for widget, timestamp in widgets:
            messages.append(
                {
                    "id": f"ui-{uuid.uuid4().hex}",
                    "role": "assistant",
                    "author": author,
                    "content": "",
                    "ui": widget,
                    "created_at": timestamp,
                }
            )

    return {"messages": messages}
