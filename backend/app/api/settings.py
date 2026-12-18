import asyncio
import base64
import time
from io import BytesIO
from typing import Annotated
from urllib.parse import urlparse

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from litellm import acompletion
from PIL import Image, ImageDraw
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.session import get_db
from app.schemas.settings import (
    ChatSettings,
    LlmSettings,
    ServerStatus,
    SettingsBundle,
    SettingsUpdate,
)
from app.services.deepseek_harness_runner import run_harness_probe
from app.services.dsh_llm import resolve_dsh_llm
from app.services.llm import role_model_config
from app.services.opencode import catalog_url, extra_headers, fetch_catalog, is_opencode_base
from app.services.settings_service import (
    llm_configured,
    load_chat_settings,
    load_llm_settings,
    load_profile_settings,
    save_chat_settings,
    save_llm_settings,
    save_profile_settings,
    to_public,
)

router = APIRouter(prefix="/api/settings", tags=["settings"])


class TestRequest(BaseModel):
    llm: LlmSettings | None = None
    role: str | None = None
    kind: str | None = None


class ModelListRequest(BaseModel):
    api_base: str = ""
    api_key: str = ""
    role: str | None = None
    kind: str | None = None


def _vision_test_messages() -> list[dict]:
    image = Image.new("RGB", (96, 64), "white")
    ImageDraw.Draw(image).rectangle((20, 20, 76, 44), fill="black")
    buffer = BytesIO()
    image.save(buffer, format="JPEG")
    encoded = base64.b64encode(buffer.getvalue()).decode()
    return [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "只回复：OK"},
                {
                    "type": "image_url",
                    "image_url": {
                        "url": f"data:image/jpeg;base64,{encoded}"
                    },
                },
            ],
        }
    ]


def _database_kind() -> str:
    url = get_settings().database_url
    if url.startswith("sqlite"):
        return "sqlite"
    if url.startswith("postgresql"):
        return "postgresql"
    return "unknown"


def _normalize_model(model: str) -> str:
    model = model.strip()
    if not model:
        return ""
    return model if "/" in model else f"openai/{model}"


def _friendly_error(exc: Exception, api_key: str) -> str:
    text = str(exc)
    if api_key:
        text = text.replace(api_key, "***")
    lowered = text.lower()
    if "auth" in lowered or "api key" in lowered or "401" in lowered:
        return "鉴权失败，请检查 API Key 是否有效。"
    if "model" in lowered and ("not found" in lowered or "404" in lowered):
        return "模型不可用，请检查模型名称是否与供应商一致。"
    if "connect" in lowered or "timeout" in lowered or "timed out" in lowered:
        return "连接失败，请检查 Base URL 与网络。"
    return text[:300]


@router.get("", response_model=SettingsBundle)
async def get_settings_bundle(
    db: Annotated[AsyncSession, Depends(get_db)],
    user_id: str = Query("local-user"),
) -> SettingsBundle:
    llm = await load_llm_settings(db)
    profile = await load_profile_settings(db, user_id)
    return SettingsBundle(
        llm=to_public(llm),
        profile=profile,
        chat=await load_chat_settings(db, user_id),
        server=ServerStatus(
            llm_configured=llm_configured(llm),
            database=_database_kind(),
            mock_mode=get_settings().mock_llm,
        ),
    )


@router.put("", response_model=SettingsBundle)
async def update_settings(
    payload: SettingsUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    user_id: str = Query("local-user"),
) -> SettingsBundle:
    llm = await save_llm_settings(db, payload.llm)
    profile = await save_profile_settings(db, payload.profile, user_id)
    return SettingsBundle(
        llm=to_public(llm),
        profile=profile,
        chat=await load_chat_settings(db, user_id),
        server=ServerStatus(
            llm_configured=llm_configured(llm),
            database=_database_kind(),
            mock_mode=get_settings().mock_llm,
        ),
    )


@router.patch("/chat", response_model=ChatSettings)
async def update_chat_settings(
    payload: ChatSettings,
    db: Annotated[AsyncSession, Depends(get_db)],
    user_id: str = Query("local-user"),
) -> ChatSettings:
    await save_chat_settings(db, user_id, payload)
    return payload


def _model_urls(api_base: str) -> list[str]:
    base = api_base.strip().rstrip("/")
    candidates = [f"{base}/models"]
    if not base.endswith(("/v1", "/v4")):
        candidates.append(f"{base}/v1/models")
    urls: list[str] = []
    for item in candidates:
        if item not in urls:
            urls.append(item)
    return urls


def _extract_models(payload: object) -> list[dict]:
    if isinstance(payload, list):
        items = payload
    elif isinstance(payload, dict):
        items = (
            payload.get("data")
            or payload.get("models")
            or payload.get("result")
            or []
        )
    else:
        return []
    if isinstance(items, dict):
        items = items.get("data") or []
    if not isinstance(items, list):
        return []

    models: list[dict] = []
    seen: set[str] = set()
    for item in items:
        if isinstance(item, str):
            model_id = item.strip()
            owner = ""
        elif isinstance(item, dict):
            model_id = str(
                item.get("id") or item.get("name") or item.get("model") or ""
            ).strip()
            owner = str(item.get("owned_by") or item.get("provider") or "")
        else:
            continue
        if not model_id or model_id in seen:
            continue
        seen.add(model_id)
        models.append({"id": model_id, "owned_by": owner})
    models.sort(key=lambda item: item["id"].lower())
    return models


@router.post("/models")
async def list_models(
    payload: ModelListRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict:
    stored = await load_llm_settings(db)
    if payload.kind == "vision":
        api_base = payload.api_base.strip() or stored.vision_api_base.strip()
        if not api_base and stored.vision_model.lower().startswith("deepseek"):
            api_base = (
                stored.deepseek_api_base or "https://api.deepseek.com"
            ).strip()
        if not api_base:
            api_base = stored.api_base
        api_key = payload.api_key.strip() or stored.vision_api_key
        if not api_key and "deepseek.com" in api_base.lower():
            api_key = stored.deepseek_api_key
        if not api_key:
            api_key = stored.api_key
    elif payload.kind == "dsh":
        api_base = payload.api_base.strip() or stored.dsh_api_base.strip()
        if not api_base:
            api_base = (
                stored.deepseek_api_base or "https://api.deepseek.com"
            ).strip()
        api_key = payload.api_key.strip() or stored.dsh_api_key
        if (not api_key or "••••" in api_key) and "deepseek.com" in api_base.lower():
            api_key = stored.deepseek_api_key
        if not api_key or "••••" in api_key:
            api_key = stored.api_key
    elif payload.role:
        endpoint = role_model_config(stored, payload.role)
        api_base = payload.api_base.strip() or endpoint.api_base
        api_key = payload.api_key.strip() or endpoint.api_key
    else:
        api_base = payload.api_base.strip() or stored.api_base
        api_key = payload.api_key.strip() or stored.api_key

    if not api_base:
        raise HTTPException(status_code=400, detail="请先填写 Base URL。")
    if not api_base.startswith(("http://", "https://")):
        raise HTTPException(
            status_code=400, detail="Base URL 必须以 http:// 或 https:// 开头。"
        )
    host = (urlparse(api_base).hostname or "").lower()
    if host in {"169.254.169.254", "metadata.google.internal", "metadata"}:
        raise HTTPException(
            status_code=400, detail="不允许访问云元数据地址。"
        )

    # OpenCode 的模型目录不在 {base}/models，单独走它自己的公开目录
    if is_opencode_base(api_base):
        try:
            models = await fetch_catalog(api_base)
        except Exception as exc:  # surface provider errors
            raise HTTPException(
                status_code=400,
                detail=f"获取 OpenCode 模型目录失败：{str(exc)[:200]}",
            ) from exc
        return {
            "models": models,
            "count": len(models),
            "base_url": catalog_url(api_base),
        }

    headers = {}
    if api_key and "••••" not in api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    elif api_key and "••••" in api_key:
        fallback = (
            role_model_config(stored, payload.role).api_key
            if payload.role
            else stored.api_key
        )
        if fallback:
            headers["Authorization"] = f"Bearer {fallback}"

    last_error = ""
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(25.0), follow_redirects=True
    ) as client:
        for url in _model_urls(api_base):
            try:
                response = await client.get(url, headers=headers)
            except httpx.HTTPError as exc:
                last_error = f"无法连接 {url}：{exc}"
                continue
            if response.status_code in (401, 403):
                raise HTTPException(
                    status_code=400,
                    detail="鉴权失败，请检查 API Key 是否有效。",
                )
            if response.status_code == 404:
                last_error = f"{url} 不存在"
                continue
            if response.status_code >= 400:
                last_error = f"{url} 返回 {response.status_code}"
                continue
            try:
                data = response.json()
            except ValueError:
                last_error = f"{url} 返回的不是 JSON"
                continue
            models = _extract_models(data)
            if models:
                return {
                    "models": models,
                    "count": len(models),
                    "base_url": url,
                }
            last_error = f"{url} 没有返回模型列表"

    raise HTTPException(
        status_code=400, detail=f"没有获取到模型列表：{last_error or '未知原因'}"
    )


@router.post("/test")
async def test_llm(
    db: Annotated[AsyncSession, Depends(get_db)],
    payload: TestRequest | None = None,
) -> dict:
    stored = await load_llm_settings(db)
    candidate = payload.llm if payload and payload.llm else stored
    if payload and payload.kind == "dsh":
        effective = stored
        if payload.llm is not None:
            incoming_key = payload.llm.dsh_api_key.strip()
            key = stored.dsh_api_key
            if incoming_key and "••••" not in incoming_key:
                key = incoming_key
            effective = stored.model_copy(update={
                "dsh_api_base": payload.llm.dsh_api_base.strip(),
                "dsh_api_key": key,
                "dsh_model": payload.llm.dsh_model.strip(),
            })
        dsh = resolve_dsh_llm(effective)
        if not dsh.model:
            return {"ok": False, "error": "请先填写 DeepSeek Harness 模型。"}
        if not dsh.ready:
            return {
                "ok": False,
                "error": (
                    "当前 DSH 使用 OpenCode Go，请在 DSH 板块填写 API Key，"
                    "或先在全局默认模型中配置 OpenCode Go API Key。"
                    if dsh.opencode
                    else "请先填写 DeepSeek Harness 的 API Key，或配置 DeepSeek 官方 API Key。"
                ),
            }
        started = time.perf_counter()
        try:
            sample = await asyncio.wait_for(
                run_harness_probe(
                    python=get_settings().study_report_dsh_python,
                    model=dsh.model,
                    api_key=dsh.api_key,
                    api_base=dsh.api_base,
                    provider=dsh.provider,
                ),
                timeout=60,
            )
            return {
                "ok": True,
                "model": dsh.model,
                "latency_ms": int((time.perf_counter() - started) * 1000),
                "sample": (sample or "").strip()[:120],
            }
        except TimeoutError:
            return {
                "ok": False,
                "model": dsh.model,
                "error": "DeepSeek Harness 测试超时，请检查网络或模型服务。",
            }
        except Exception as exc:  # noqa: BLE001 - surface provider errors to the UI
            return {
                "ok": False,
                "model": dsh.model,
                "error": _friendly_error(exc, dsh.api_key),
            }
    vision = bool(payload and payload.kind == "vision")
    messages: list[dict] = [{"role": "user", "content": "只回复：OK"}]
    if vision:
        model = candidate.vision_model.strip()
        api_base = candidate.vision_api_base.strip()
        if not api_base and model.lower().startswith("deepseek"):
            api_base = (
                candidate.deepseek_api_base or "https://api.deepseek.com"
            ).strip()
        if not api_base:
            api_base = candidate.api_base.strip()
        api_key = candidate.vision_api_key.strip()
        if not api_key and "deepseek.com" in api_base.lower():
            api_key = candidate.deepseek_api_key.strip()
        if not api_key:
            api_key = candidate.api_key.strip()
        if not api_key or "••••" in api_key:
            api_key = stored.vision_api_key
            if not api_key and "deepseek.com" in api_base.lower():
                api_key = stored.deepseek_api_key
            if not api_key:
                api_key = stored.api_key
        messages = _vision_test_messages()
    elif payload and payload.role:
        endpoint = role_model_config(candidate, payload.role)
        stored_endpoint = role_model_config(stored, payload.role)
        model = endpoint.model
        api_base = endpoint.api_base
        api_key = endpoint.api_key
        if not api_key or "••••" in api_key:
            api_key = stored_endpoint.api_key
    else:
        model = candidate.default_model.strip()
        api_base = candidate.api_base
        api_key = candidate.api_key.strip()
        if not api_key or "••••" in api_key:
            api_key = stored.api_key

    if not model:
        message = (
            "请先填写多模态模型。"
            if vision
            else "请先填写默认模型或该角色模型。"
        )
        return {"ok": False, "error": message}

    litellm_model = _normalize_model(model)
    started = time.perf_counter()
    kwargs = {
        "model": litellm_model,
        "api_base": api_base or None,
        "api_key": api_key or None,
        "messages": messages,
        "max_tokens": 16 if vision else 8,
        "temperature": 0,
        "extra_headers": extra_headers(api_base, "settings-test") or None,
    }
    try:
        try:
            response = await asyncio.wait_for(acompletion(**kwargs), timeout=45)
        except Exception as exc:
            # GPT-6 Luna 这类 reasoning 模型不接受 temperature=0
            text = str(exc).lower()
            if "temperature=0" not in text or "reasoning" not in text:
                raise
            kwargs["reasoning_effort"] = "none"
            response = await asyncio.wait_for(acompletion(**kwargs), timeout=45)
        latency = int((time.perf_counter() - started) * 1000)
        sample = ""
        choices = getattr(response, "choices", None)
        if choices:
            message = getattr(choices[0], "message", None)
            if message is not None:
                sample = getattr(message, "content", "") or ""
        return {
            "ok": True,
            "model": litellm_model,
            "latency_ms": latency,
            "sample": sample.strip()[:120],
        }
    except Exception as exc:  # noqa: BLE001 - surface provider errors to the UI
        return {
            "ok": False,
            "model": litellm_model,
            "error": _friendly_error(exc, api_key),
        }
