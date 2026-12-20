"""多模态模型调用：把页面图片发给视觉模型，拿结构化 JSON。"""

from __future__ import annotations

import asyncio
import base64
import logging
import mimetypes
import os
from dataclasses import dataclass
from pathlib import Path

import litellm

from app.schemas.settings import LlmSettings
from app.services.llm import normalize_model
from app.services.llm_json import extract_json
from app.services.opencode import extra_headers

logger = logging.getLogger(__name__)

VISION_TIMEOUT = 180
VISION_MAX_TOKENS = 8192
VISION_RETRIES = 2
VISION_CONCURRENCY = 2
# 没单独填多模态模型时，有 DeepSeek 官方 Key 就默认用它的视觉模型
DEFAULT_DEEPSEEK_VISION_MODEL = "deepseek-flash"

_semaphore = asyncio.Semaphore(VISION_CONCURRENCY)


class VisionNotConfigured(RuntimeError):
    """还没有配置多模态模型。"""


class VisionError(RuntimeError):
    """视觉模型调用失败。"""

    def __init__(self, message: str, *, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable


class VisionPayloadTooLarge(VisionError):
    """The provider rejected the request body size."""


def _is_retryable_call_error(exc: Exception) -> bool:
    status = getattr(exc, "status_code", None)
    if status is None:
        status = getattr(getattr(exc, "response", None), "status_code", None)
    if isinstance(status, int):
        if status == 413:
            return False
        if status in {408, 409, 425, 429} or status >= 500:
            return True
        if 400 <= status < 500:
            return False
    text = f"{type(exc).__name__} {exc}".lower()
    if any(
        token in text
        for token in (
            "connection",
            "timeout",
            "timed out",
            "time out",
            "network",
            "temporarily",
            "temporary",
            "unavailable",
            "reset by peer",
            "broken pipe",
            "eof",
            "rate limit",
            "too many requests",
            "server error",
            "bad gateway",
            "overloaded",
            "try again",
            "retry",
        )
    ):
        return True
    if any(
        token in text
        for token in (
            "authentication",
            "api key",
            "api_key",
            "unauthorized",
            "forbidden",
            "permission",
            "invalid model",
            "model_not_found",
            "does not exist",
            "invalid request",
            "bad request",
            "validation",
        )
    ):
        return False
    return True


@dataclass(frozen=True)
class VisionEndpoint:
    model: str
    api_base: str
    api_key: str


@dataclass
class VisionResult:
    payload: dict
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    truncated: bool = False
    raw: str = ""


def resolve_vision_endpoint(llm: LlmSettings) -> VisionEndpoint:
    model = (llm.vision_model or "").strip()
    deepseek_key = (llm.deepseek_api_key or "").strip() or os.getenv(
        "DEEPSEEK_API_KEY", ""
    ).strip()
    if not model and deepseek_key:
        model = DEFAULT_DEEPSEEK_VISION_MODEL
    base = (llm.vision_api_base or "").strip()
    key = (llm.vision_api_key or "").strip()
    # DeepSeek 的视觉模型直接复用官方套件的 Base URL 和 Key，少填两项
    if not base and model.lower().startswith("deepseek"):
        base = (llm.deepseek_api_base or "https://api.deepseek.com").strip()
    if not base:
        base = llm.api_base.strip()
    if not key and "deepseek.com" in base.lower():
        key = deepseek_key
    if not key:
        key = llm.api_key.strip()
    return VisionEndpoint(model=model, api_base=base, api_key=key)


def vision_configured(llm: LlmSettings) -> bool:
    return bool(resolve_vision_endpoint(llm).model)


def _image_part(path: Path) -> dict:
    data = path.read_bytes()
    mime = mimetypes.guess_type(path.name)[0] or "image/jpeg"
    encoded = base64.b64encode(data).decode()
    return {
        "type": "image_url",
        "image_url": {"url": f"data:{mime};base64,{encoded}"},
    }


async def _acompletion_with_reasoning_fallback(kwargs: dict):
    """Reasoning 模型（如 gpt-6-luna）不接受 temperature=0，先关掉 reasoning 再降级。"""
    try:
        return await litellm.acompletion(**kwargs)
    except Exception as exc:
        text = str(exc).lower()
        if "temperature=0" not in text or "reasoning" not in text:
            raise
        retry = dict(kwargs)
        retry["reasoning_effort"] = "none"
        try:
            return await litellm.acompletion(**retry)
        except Exception:  # noqa: BLE001 - 网关可能不支持 reasoning_effort
            retry.pop("reasoning_effort", None)
            retry["temperature"] = 1
            return await litellm.acompletion(**retry)


async def _call_once(
    endpoint: VisionEndpoint,
    system: str,
    prompt: str,
    image_paths: list[Path],
    session_hint: str,
    max_tokens: int,
    image_labels: list[str] | None = None,
) -> tuple[str, bool, int, int]:
    content: list[dict] = [{"type": "text", "text": prompt}]
    for index, path in enumerate(image_paths):
        if image_labels is not None:
            content.append({"type": "text", "text": image_labels[index]})
        content.append(_image_part(path))
    kwargs: dict = {
        "model": normalize_model(endpoint.model),
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": content},
        ],
        "temperature": 0,
        "max_tokens": max_tokens,
        "timeout": VISION_TIMEOUT,
    }
    if endpoint.api_base:
        kwargs["api_base"] = endpoint.api_base
    if endpoint.api_key:
        kwargs["api_key"] = endpoint.api_key
    headers = extra_headers(endpoint.api_base, session_hint)
    if headers:
        kwargs["extra_headers"] = headers

    response = await _acompletion_with_reasoning_fallback(kwargs)
    choices = getattr(response, "choices", None)
    if not choices:
        raise VisionError("视觉模型没有返回内容。", retryable=True)
    choice = choices[0]
    text = str(getattr(choice.message, "content", "") or "")
    truncated = getattr(choice, "finish_reason", "") == "length"
    usage = getattr(response, "usage", None)
    prompt_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
    completion_tokens = int(getattr(usage, "completion_tokens", 0) or 0)
    return text, truncated, prompt_tokens, completion_tokens


async def vision_json(
    llm: LlmSettings,
    *,
    system: str,
    prompt: str,
    image_paths: list[Path],
    session_hint: str = "",
    max_tokens: int = VISION_MAX_TOKENS,
    image_labels: list[str] | None = None,
) -> VisionResult:
    endpoint = resolve_vision_endpoint(llm)
    if not endpoint.model:
        raise VisionNotConfigured("还没有配置多模态模型，请到设置页填写。")
    if not image_paths:
        raise VisionError("没有可识别的图片。")
    if image_labels is not None and len(image_labels) != len(image_paths):
        raise VisionError("图片与标签的数量不一致。")

    prompt_tokens = 0
    completion_tokens = 0
    last_raw = ""
    async with _semaphore:
        for attempt in range(VISION_RETRIES + 1):
            current_prompt = prompt
            if attempt:
                current_prompt = (
                    prompt
                    + "\n\n上一次输出无法解析成 JSON。这次只输出一个合法 JSON 对象，"
                    "不要 Markdown、不要解释性文字。"
                )
            try:
                text, truncated, pt, ct = await _call_once(
                    endpoint,
                    system,
                    current_prompt,
                    image_paths,
                    session_hint,
                    max_tokens,
                    image_labels,
                )
            except Exception as exc:
                error_text = str(exc).lower()
                if getattr(exc, "status_code", None) == 413 or "request bodies must be at most" in error_text:
                    raise VisionPayloadTooLarge("多模态请求超过服务商的大小限制。") from exc
                logger.warning("vision call failed: %s", exc, exc_info=True)
                retryable = _is_retryable_call_error(exc)
                if not retryable or attempt >= VISION_RETRIES:
                    raise VisionError(
                        f"视觉模型调用失败：{str(exc)[:200]}",
                        retryable=retryable,
                    ) from exc
                await asyncio.sleep(1.0 * (attempt + 1))
                continue

            prompt_tokens += pt
            completion_tokens += ct
            last_raw = text
            payload = extract_json(text)
            if payload:
                return VisionResult(
                    payload=payload,
                    model=endpoint.model,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    truncated=truncated,
                    raw=text,
                )
            if truncated:
                return VisionResult(
                    payload={},
                    model=endpoint.model,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    truncated=True,
                    raw=text,
                )
            await asyncio.sleep(1.0 * (attempt + 1))

    raise VisionError(
        f"视觉模型没有返回可解析的 JSON：{last_raw[:200]}",
        retryable=False,
    )
