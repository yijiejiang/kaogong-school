"""Web-sourced exam questions extracted with the configured chat model."""

import asyncio
import json
import logging
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from zoneinfo import ZoneInfo

import litellm

from app.config import get_settings
from app.schemas.settings import LlmSettings
from app.services.deepseek_tools import (
    DeepSeekError,
    fetch_page,
    resolve_config,
    search,
)
from app.services.llm import normalize_model, role_model_config
from app.services.opencode import extra_headers

logger = logging.getLogger(__name__)

BEIJING = ZoneInfo("Asia/Shanghai")
# 这些科目的题依赖最新事实，检索词里加时政关键词；其它模块按题型检索真题
WEB_MODULE_KEYWORDS = ("常识", "时政", "政治", "申论")
MAX_WEB_SOURCES = 4
MAX_SOURCE_CHARS = 12000
PROMPT_SOURCE_CHARS = 3500
MIN_FETCH_CHARS = 400


class AiGenerationError(RuntimeError):
    """AI question generation failed; callers fall back to the seed bank."""


@dataclass
class AiGenerationResult:
    questions: list[dict] = field(default_factory=list)
    prompt_tokens: int = 0
    completion_tokens: int = 0
    model: str = ""
    sources: list[dict] = field(default_factory=list)


DIFFICULTY_HINTS = {
    "easy": "简单（基础概念、直接套公式）",
    "medium": "中等（需要两步推理或辨析）",
    "hard": "困难（多知识点综合、干扰项较强）",
    "mixed": "混合（简单、中等、困难各占一部分）",
}


def _difficulty_value(label: str, index: int) -> int:
    if label == "easy":
        return 2
    if label == "hard":
        return 4
    if label == "mixed":
        return [2, 3, 3, 4][index % 4]
    return 3


def _strip_fences(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
    if text.endswith("```"):
        text = re.sub(r"\s*```$", "", text)
    return text.strip()


def _json_candidates(text: str) -> list[str]:
    """Extract balanced JSON objects/arrays, tolerating prose around them."""
    candidates: list[str] = []
    for index, char in enumerate(text):
        if char not in "[{":
            continue
        depth = 0
        in_string = False
        escaped = False
        for position in range(index, len(text)):
            current = text[position]
            if in_string:
                if escaped:
                    escaped = False
                elif current == "\\":
                    escaped = True
                elif current == '"':
                    in_string = False
                continue
            if current == '"':
                in_string = True
            elif current in "[{":
                depth += 1
            elif current in "]}":
                depth -= 1
                if depth == 0:
                    candidate = text[index : position + 1]
                    if candidate not in candidates:
                        candidates.append(candidate)
                    break
    return candidates


def _remove_trailing_commas(text: str) -> str:
    return re.sub(r",\s*([}\]])", r"\1", text)


def _looks_like_question(item: object) -> bool:
    return (
        isinstance(item, dict)
        and bool(item.get("stem") or item.get("question"))
        and ("options" in item or "answer" in item)
    )


def _questions_from_payload(payload: object) -> list[dict] | None:
    if isinstance(payload, dict):
        payload = payload.get("questions") or payload.get("items")
    if not isinstance(payload, list):
        return None
    items = [item for item in payload if isinstance(item, dict)]
    if not items:
        # 空数组是合法结果：代表资料里没有可摘录的题
        return []
    if not any(_looks_like_question(item) for item in items):
        return None
    return items


def _extract_questions(text: str) -> list[dict]:
    cleaned = _strip_fences(text)
    candidates = [cleaned, *_json_candidates(cleaned)]
    for candidate in candidates:
        for attempt in (candidate, _remove_trailing_commas(candidate)):
            try:
                payload = json.loads(attempt, strict=False)
            except json.JSONDecodeError:
                continue
            questions = _questions_from_payload(payload)
            if questions is not None:
                return questions

    # The outer object may be malformed while individual question objects are
    # still valid; salvage those instead of failing the whole response.
    salvaged: list[dict] = []
    seen: set[str] = set()
    for candidate in candidates:
        if not candidate.startswith("{"):
            continue
        for attempt in (candidate, _remove_trailing_commas(candidate)):
            try:
                payload = json.loads(attempt, strict=False)
            except json.JSONDecodeError:
                continue
            if not _looks_like_question(payload):
                continue
            stem = str(payload.get("stem") or payload.get("question") or "")
            if stem in seen:
                continue
            seen.add(stem)
            salvaged.append(payload)
            break
    if salvaged:
        return salvaged

    logger.warning(
        "failed to parse AI question JSON: %s", cleaned[:4000]
    )
    raise AiGenerationError("AI 返回的题目 JSON 无法解析。") from None


def _normalize_options(raw_options: object) -> list[dict]:
    if not isinstance(raw_options, list):
        return []
    options: list[dict] = []
    for index, item in enumerate(raw_options[:4]):
        key = "ABCD"[index]
        if isinstance(item, dict):
            text = str(item.get("text") or item.get("content") or "").strip()
            key = str(item.get("key") or key).strip().upper()[:1] or key
        else:
            text = str(item).strip()
        if text:
            options.append({"key": key, "text": text})
    return options


def _normalize_text(value: str) -> str:
    """去掉空白、标点和网页噪声，用于核对题干是否真的来自资料。"""
    return re.sub(
        r"[\s，。；、：:（）()【】\[\]\"'“”‘’·,.;!?！？/\\|<>《》—\-]+",
        "",
        value or "",
    ).lower()


def _normalize_question(
    raw: dict,
    *,
    subject: str,
    module: str,
    kp_options: list[dict],
    difficulty: str,
    index: int,
    sources: list[dict] | None = None,
) -> dict | None:
    stem = str(raw.get("stem") or raw.get("question") or "").strip()
    options = _normalize_options(raw.get("options"))
    if not stem or len(options) != 4:
        return None
    keys = {item["key"] for item in options}
    if keys != set("ABCD"):
        options = [
            {"key": "ABCD"[i], "text": item["text"]}
            for i, item in enumerate(options)
        ]
        keys = set("ABCD")

    answer = str(raw.get("answer") or raw.get("correct") or "").strip().upper()
    if answer not in keys:
        matched = next(
            (item["key"] for item in options if item["text"] == answer), ""
        )
        if not matched:
            return None
        answer = matched

    kp_id = str(raw.get("knowledge_point_id") or "").strip()
    kp_name = str(raw.get("knowledge_point_name") or "").strip()
    allowed = {item["id"]: item["name"] for item in kp_options}
    if kp_id not in allowed:
        matched = next(
            (item["id"] for item in kp_options if item["name"] == kp_name), ""
        )
        kp_id = matched or (kp_options[0]["id"] if kp_options else "")
    if not kp_id:
        return None
    kp_name = allowed.get(kp_id, kp_name or "综合")

    explanation = str(raw.get("explanation") or "").strip()[:2000]
    if not sources:
        return None
    try:
        source_index = int(raw.get("source_index") or 0)
    except (TypeError, ValueError):
        source_index = 0
    if not 1 <= source_index <= len(sources):
        # 没有标明来源的题一律不收，避免模型自己编题
        return None
    source = sources[source_index - 1]
    stem_norm = _normalize_text(stem)
    content_norm = _normalize_text(source.get("content") or "")
    probe_len = min(24, len(stem_norm))
    if not stem_norm or stem_norm[:probe_len] not in content_norm:
        logger.warning(
            "AI question not grounded in source: %s", stem[:160]
        )
        return None
    explanation = (
        f"{explanation}\n\n来源：{source['title']}（{source['url']}）"
    ).strip()[:2400]

    return {
        "id": f"ai-{uuid.uuid4().hex[:16]}",
        "type": "single",
        "subject": subject,
        "module": module,
        "knowledge_point_id": kp_id,
        "knowledge_point_name": kp_name,
        "stem": stem[:2000],
        "options_json": json.dumps(options, ensure_ascii=False),
        "answer_json": json.dumps({"value": answer}, ensure_ascii=False),
        "rubric_json": "[]",
        "explanation": explanation,
        "difficulty": _difficulty_value(difficulty, index),
        "source": "web",
        "quality_status": "approved",
    }


def needs_web(subject: str, module: str, kp_options: list[dict]) -> bool:
    """常识/时政/申论类题目依赖最新事实，命题前值得先查一轮。"""
    text = f"{subject}{module}" + "".join(
        str(item.get("name") or "") for item in kp_options
    )
    return any(keyword in text for keyword in WEB_MODULE_KEYWORDS)


async def _search_sources(
    llm: LlmSettings,
    subject: str,
    module: str,
    kp_options: list[dict],
    tags: list[str] | None = None,
) -> list[dict]:
    config = resolve_config(llm)
    if not config.ready:
        raise AiGenerationError(
            "没有配置 DeepSeek 搜索，无法从网上搜集题目。请先到设置页填写 DeepSeek 官方 Key。"
        )
    now = datetime.now(BEIJING)
    focus_parts = [module, *(tags or [])]
    focus_parts.extend(
        str(item.get("name") or "") for item in kp_options[:4]
    )
    focus = " ".join(
        dict.fromkeys(part.strip() for part in focus_parts if part.strip())
    )
    if needs_web(subject, module, kp_options):
        query = (
            f"{now.year}年{now.month}月 {focus} 最新政策 时政热点 真题 题库"
        )
    else:
        query = f"{subject} {focus} 真题 例题 题库 解析 答案"
    try:
        results = await search(config, query, count=6, need_content=True)
    except DeepSeekError as exc:
        raise AiGenerationError(f"联网搜索失败：{str(exc)[:180]}") from exc

    candidates: list[dict] = []
    for item in results:
        title = str(item.get("title") or "").strip()
        url = str(item.get("url") or "").strip()
        if not title or not url:
            continue
        content = str(
            item.get("content")
            or item.get("summary")
            or item.get("snippet")
            or ""
        ).strip()
        candidates.append(
            {
                "title": title,
                "url": url,
                "date": str(item.get("date") or "").strip()[:10],
                "content": content,
            }
        )
        if len(candidates) >= MAX_WEB_SOURCES + 2:
            break

    # 搜索结果自带的正文太短时，抓一下原页，保证有足够文字可以摘题
    fetch_targets = [
        item for item in candidates if len(item["content"]) < MIN_FETCH_CHARS
    ][:3]
    if fetch_targets:
        fetched = await asyncio.gather(
            *(fetch_page(config, item["url"]) for item in fetch_targets),
            return_exceptions=True,
        )
        for item, result in zip(fetch_targets, fetched):
            if isinstance(result, Exception):
                continue
            content = str(result.get("content") or "").strip()
            if len(content) > len(item["content"]):
                item["content"] = content
            if not item["title"]:
                item["title"] = str(result.get("title") or "")

    sources: list[dict] = []
    for item in candidates:
        content = re.sub(r"[#*`>]+", " ", item["content"])
        content = re.sub(r"\s+", " ", content).strip()
        if len(content) < 60:
            continue
        sources.append(
            {
                "title": item["title"][:200],
                "url": item["url"],
                "date": item["date"],
                "content": content[:MAX_SOURCE_CHARS],
            }
        )
        if len(sources) >= MAX_WEB_SOURCES:
            break
    if not sources:
        raise AiGenerationError(
            "联网搜索没有找到可用于出题的网页资料。请换一个题型，或检查搜索配置。"
        )
    return sources


def _build_prompt(
    subject: str,
    module: str,
    count: int,
    difficulty: str,
    kp_options: list[dict],
    sources: list[dict] | None = None,
    tags: list[str] | None = None,
) -> str:
    kp_lines = "\n".join(
        f"- {item['id']}：{item['name']}" for item in kp_options
    )
    focus_tags = [str(tag).strip() for tag in (tags or []) if str(tag).strip()]
    focus_block = ""
    if focus_tags:
        focus = "、".join(focus_tags)
        focus_block = (
            f"本次重点题型：{focus}。只从资料中挑这个题型的题，不要换成其他题型。\n"
        )
        if any("图形" in tag for tag in focus_tags):
            focus_block += (
                "只摘录文字描述完整的图形推理题；如果资料里只有图片、"
                "没有文字题干或答案，不要收录，也不要自己编图形。\n"
            )
    source_block = ""
    source_field = ""
    if sources:
        lines = []
        for index, item in enumerate(sources, start=1):
            date = f"（{item['date']}）" if item.get("date") else ""
            content = str(item.get("content") or "").strip()
            lines.append(
                f"[{index}] {item['title']}{date}\n"
                f"    URL：{item['url']}\n"
                f"    正文：{content[:PROMPT_SOURCE_CHARS]}"
            )
        source_block = (
            "\n\n【网上检索到的资料】\n"
            + "\n".join(lines)
            + "\n\n只能从以上资料中摘录题目，不得自己编写、改编、补全或自拟数字和情境。"
            "每道题必须标注 source_index（1 到 N），题干、四个选项和答案都必须来自"
            "对应资料；资料没有给出答案的题不要收录。资料里没有足够题目时，"
            "少返回或返回空数组。"
        )
        source_field = '"source_index": 1, '
    return (
        "你是公务员考试命题助手。请从下面提供的网页资料中整理 "
        f"{count} 道单项选择题。\n"
        f"难度：{DIFFICULTY_HINTS.get(difficulty, DIFFICULTY_HINTS['medium'])}。\n"
        f"{focus_block}"
        f"知识点只能从下面选择，并原样填写 id：\n{kp_lines}\n"
        f"{source_block}\n\n"
        "要求：\n"
        "1. 只摘录资料中明确出现、题干和四个选项齐全、答案明确的题目。\n"
        "2. 尽量原文摘录题干和选项，可以去掉题号、网页导航、广告和多余空白；"
        "不要改写题意。\n"
        "3. answer 必须是 A/B/C/D 之一；explanation 可以简要说明，"
        "但不得编造资料里没有的答案。\n"
        "4. 不允许自己出题；找不到足够题目就少返回或返回空数组，"
        "不要用其他题型凑数。\n"
        '5. 只输出 JSON 对象：{"questions": [{"stem": "...", '
        '"options": [{"key": "A", "text": "..."}, ...], "answer": "A", '
        f'"explanation": "...", {source_field}"knowledge_point_id": "...", '
        '"knowledge_point_name": "..."}]}\n'
        "不要输出 Markdown 代码块或任何解释性文字。"
    )


async def generate_ai_questions(
    llm: LlmSettings,
    *,
    subject: str,
    module: str,
    count: int,
    difficulty: str,
    kp_options: list[dict],
    tags: list[str] | None = None,
) -> AiGenerationResult:
    if count <= 0:
        return AiGenerationResult()
    if get_settings().mock_llm:
        raise AiGenerationError(
            "本地演示模式不会联网选题。配置真实模型和 DeepSeek 搜索后可使用 AI 网上选题。"
        )

    endpoint = role_model_config(llm, "web_exam")
    if not endpoint.model:
        raise AiGenerationError("还没有配置「AI 网上选题」的模型，无法从网上选题。")

    # 所有「AI 出题」都必须先联网找真实题目，模型只负责摘录和整理，不能自己编
    sources = await _search_sources(
        llm, subject, module, kp_options, tags
    )

    messages = [
        {
            "role": "system",
            "content": (
                "你是一名严谨的公务员考试命题专家，只输出符合要求的 JSON。"
            ),
        },
        {
            "role": "user",
            "content": _build_prompt(
                subject,
                module,
                count,
                difficulty,
                kp_options,
                sources,
                tags,
            ),
        },
    ]
    kwargs: dict = {
        "model": normalize_model(endpoint.model),
        "messages": messages,
        "temperature": endpoint.temperature,
        # 推理型模型会先消耗大量 reasoning token；按题量给足预算，避免正文为空。
        "max_tokens": min(
            16000,
            max(int(endpoint.max_tokens or 0), 8000, count * 2000),
        ),
        "timeout": 120,
    }
    if endpoint.api_base:
        kwargs["api_base"] = endpoint.api_base
    if endpoint.api_key:
        kwargs["api_key"] = endpoint.api_key
    headers = extra_headers(
        endpoint.api_base, f"exam-gen:{subject}:{module}:{difficulty}"
    )
    if headers:
        kwargs["extra_headers"] = headers
    if 0 < endpoint.top_p <= 1:
        kwargs["top_p"] = endpoint.top_p

    prompt_tokens = 0
    completion_tokens = 0
    questions: list[dict] = []
    last_error = ""
    for attempt in range(3):
        attempt_kwargs = dict(kwargs)
        if attempt == 0:
            attempt_kwargs["response_format"] = {"type": "json_object"}
        else:
            attempt_kwargs["temperature"] = min(endpoint.temperature, 0.2)
            attempt_kwargs["max_tokens"] = max(
                int(attempt_kwargs.get("max_tokens") or 0), 3000
            )
            retry_messages = [dict(item) for item in messages]
            retry_messages[1]["content"] = (
                messages[1]["content"]
                + "\n\n上一次输出没有通过 JSON 校验。请严格只输出一个合法 JSON "
                "对象；字符串中不要出现未转义的换行或引号。"
            )
            attempt_kwargs["messages"] = retry_messages

        try:
            response = await litellm.acompletion(**attempt_kwargs)
        except Exception as exc:  # noqa: BLE001 - provider errors vary
            last_error = f"AI 命题请求失败：{str(exc)[:200]}"
            continue

        usage = getattr(response, "usage", None)
        prompt_tokens += int(getattr(usage, "prompt_tokens", 0) or 0)
        completion_tokens += int(
            getattr(usage, "completion_tokens", 0) or 0
        )

        try:
            choice = response.choices[0]
            text = str(choice.message.content or "")
            finish_reason = str(getattr(choice, "finish_reason", "") or "")
        except (AttributeError, IndexError, KeyError):
            last_error = "AI 命题返回为空。"
            continue
        if not text.strip():
            last_error = (
                "AI 命题输出被截断，推理占满了 token 上限。"
                if finish_reason == "length"
                else "AI 命题返回为空。"
            )
            continue

        try:
            raw_questions = _extract_questions(text)
        except AiGenerationError as exc:
            last_error = (
                "AI 命题输出被截断，请减少题量后重试。"
                if finish_reason == "length"
                else str(exc)
            )
            continue

        for index, raw in enumerate(raw_questions):
            normalized = _normalize_question(
                raw,
                subject=subject,
                module=module,
                kp_options=kp_options,
                difficulty=difficulty,
                index=index,
                sources=sources,
            )
            if normalized is not None:
                questions.append(normalized)
            else:
                logger.warning(
                    "AI question rejected: %s",
                    json.dumps(raw, ensure_ascii=False)[:1500],
                )
            if len(questions) >= count:
                break
        if questions:
            break
        last_error = "AI 生成的内容没有通过题目校验。"

    if not questions:
        logger.warning("AI web question extraction failed: %s", last_error)
        raise AiGenerationError(
            "网上检索结果里没有找到题干、选项和答案齐全的题目，不再自行编题。"
            "可以换一个题型或关键词，或者先导入带答案的题库。"
        )

    return AiGenerationResult(
        questions=questions,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        model=endpoint.model,
        sources=sources,
    )
