"""OpenCode Go 接入。

Go 的 OpenAI 兼容端点是 https://opencode.ai/inference/go/openai/v1，
和普通 OpenAI 兼容服务有两处不同：

1. 对话请求必须带稳定的 x-opencode-session 头（Go 的硬性要求）；
2. 模型目录不在 {base}/models，而在 /inference/go/v1/models，且公开可读。

两件事都集中在这里，调用方只要把 api_base 传进来。
"""

from __future__ import annotations

import hashlib
import threading
import uuid
from urllib.parse import urlparse

import httpx

OPENCODE_HOST = "opencode.ai"
GO_CHAT_BASE = "https://opencode.ai/inference/go/openai/v1"
GO_CATALOG_URL = "https://opencode.ai/inference/go/v1/models"
API_CATALOG_URL = "https://opencode.ai/inference/v1/models"
CLIENT_UA = "KaogongSchool/0.1 (local personal study tool)"

_process_session = ""
_process_lock = threading.Lock()


def is_opencode_base(api_base: str) -> bool:
    host = (urlparse(api_base or "").hostname or "").lower()
    return host == OPENCODE_HOST or host.endswith("." + OPENCODE_HOST)


def is_go_base(api_base: str) -> bool:
    path = (urlparse(api_base or "").path or "").lower()
    return is_opencode_base(api_base) and "/inference/go" in path


def session_id(hint: str = "") -> str:
    """同一段对话 / 同一个后台任务复用同一个会话 ID。"""
    if hint:
        digest = hashlib.blake2b(hint.encode("utf-8"), digest_size=12).hexdigest()
        return f"ses_{digest}"
    global _process_session
    with _process_lock:
        if not _process_session:
            _process_session = f"ses_{uuid.uuid4().hex}"
        return _process_session


def extra_headers(
    api_base: str, hint: str = "", *, session: bool = True
) -> dict[str, str]:
    """OpenCode 端点需要的请求头；其它服务返回空字典。"""
    if not is_opencode_base(api_base):
        return {}
    headers = {"User-Agent": CLIENT_UA}
    if session:
        headers["x-opencode-session"] = session_id(hint)
    return headers


def catalog_url(api_base: str) -> str:
    return GO_CATALOG_URL if is_go_base(api_base) else API_CATALOG_URL


def openai_chat_base(api_base: str) -> str:
    """Resolve an OpenCode base URL to its OpenAI-compatible chat endpoint."""
    path = (urlparse(api_base or "").path or "").lower()
    if "/inference/go" in path:
        return GO_CHAT_BASE
    if "/inference" in path:
        return "https://opencode.ai/inference/openai/v1"
    return GO_CHAT_BASE


async def fetch_catalog(api_base: str) -> list[dict]:
    """读取 OpenCode 的公开模型目录，不需要 API Key。"""
    url = catalog_url(api_base)
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(20.0), follow_redirects=True
    ) as client:
        response = await client.get(url, headers={"User-Agent": CLIENT_UA})
        response.raise_for_status()
        payload = response.json()
    items = payload.get("data") if isinstance(payload, dict) else None
    models: list[dict] = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        model_id = str(item.get("id") or "").strip()
        if not model_id:
            continue
        models.append(
            {
                "id": model_id,
                "name": str(item.get("name") or model_id),
                "owned_by": str(item.get("owned_by") or "opencode"),
            }
        )
    models.sort(key=lambda item: item["id"].lower())
    return models
