"""Optional DeepSeek official APIs for search, fetch, OCR and ASR.

These endpoints live on api.deepseek.com and are independent from the chat
model endpoint, so they can be used alongside an OpenAI-compatible proxy.
"""

import asyncio
import mimetypes
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

import httpx

from app.schemas.settings import LlmSettings

DEFAULT_BASE = "https://api.deepseek.com"


class DeepSeekError(RuntimeError):
    pass


@dataclass(frozen=True)
class DeepSeekConfig:
    api_base: str
    api_key: str

    @property
    def ready(self) -> bool:
        return bool(self.api_key.strip())

    def url(self, path: str) -> str:
        base = (self.api_base or DEFAULT_BASE).strip().rstrip("/")
        if base.endswith("/v1"):
            return f"{base}{path}"
        return f"{base}/v1{path}"

    @property
    def headers(self) -> dict:
        return {"Authorization": f"Bearer {self.api_key.strip()}"}


def resolve_config(llm: LlmSettings | None = None) -> DeepSeekConfig:
    base = (
        (llm.deepseek_api_base if llm else "")
        or os.getenv("DEEPSEEK_API_BASE", "")
        or DEFAULT_BASE
    )
    key = (llm.deepseek_api_key if llm else "") or os.getenv(
        "DEEPSEEK_API_KEY", ""
    )
    return DeepSeekConfig(api_base=base.strip(), api_key=key.strip())


def _error(response: httpx.Response) -> DeepSeekError:
    detail = response.text.strip().replace("\n", " ")[:300]
    return DeepSeekError(
        f"DeepSeek 接口返回 HTTP {response.status_code}：{detail}"
    )


def _parse_search(data: dict) -> list[dict]:
    results: list[dict] = []
    for item in data.get("results") or []:
        if not isinstance(item, dict):
            continue
        results.append(
            {
                "title": str(item.get("title") or ""),
                "url": str(item.get("url") or ""),
                "summary": str(item.get("summary") or ""),
                "snippet": str(item.get("snippet") or ""),
                "content": str(item.get("content") or ""),
                "site_name": str(item.get("site_name") or ""),
                "date": str(item.get("date") or ""),
            }
        )
    return results


async def search(
    config: DeepSeekConfig,
    query: str,
    *,
    count: int = 5,
    need_content: bool = True,
    ori_question: str = "",
) -> list[dict]:
    if not config.ready:
        raise DeepSeekError("未配置 DeepSeek API Key。")
    payload: dict = {
        "query": query[:128],
        "count": max(1, min(count, 10)),
        "need_content": need_content,
    }
    if ori_question:
        payload["ori_question"] = ori_question[:128]
    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            response = await client.post(
                config.url("/tools/search"),
                headers=config.headers,
                json=payload,
            )
    except httpx.HTTPError as exc:
        raise DeepSeekError(f"DeepSeek 搜索连接失败：{exc}") from exc
    if response.status_code >= 400:
        raise _error(response)
    try:
        return _parse_search(response.json())
    except ValueError as exc:
        raise DeepSeekError("DeepSeek 搜索返回了无法解析的内容。") from exc


async def fetch_page(config: DeepSeekConfig, url: str) -> dict:
    if not config.ready:
        raise DeepSeekError("未配置 DeepSeek API Key。")
    try:
        async with httpx.AsyncClient(timeout=90.0) as client:
            response = await client.post(
                config.url("/tools/fetch"),
                headers=config.headers,
                json={"url": url[:8192]},
            )
    except httpx.HTTPError as exc:
        raise DeepSeekError(f"DeepSeek 抓取连接失败：{exc}") from exc
    if response.status_code >= 400:
        raise _error(response)
    try:
        data = response.json()
    except ValueError as exc:
        raise DeepSeekError("DeepSeek 抓取返回了无法解析的内容。") from exc
    return {
        "title": str(data.get("title") or ""),
        "content": str(data.get("content") or ""),
    }


@dataclass
class OcrPage:
    """一页 OCR 结果。truncated 表示输出被长度上限截断。"""

    index: int          # 1-based 页码
    text: str
    truncated: bool = False


def _parse_ocr(data: dict, start_page: int = 0) -> list[OcrPage]:
    raw_pages = data.get("pages") or []
    parsed: list[OcrPage] = []
    for position, item in enumerate(raw_pages):
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        try:
            local_index = int(item.get("index", position))
        except (TypeError, ValueError):
            local_index = position
        parsed.append(
            OcrPage(
                index=start_page + local_index + 1,
                text=text,
                truncated=str(item.get("finish_reason") or "") == "length",
            )
        )
    return parsed


def _ocr_form(path: Path, filename: str, purpose: str) -> dict:
    return {"purpose": purpose}


async def ocr_file(
    config: DeepSeekConfig,
    path: Path,
    filename: str | None = None,
    *,
    purpose: str = "text_recognition",
    start_page: int = 0,
) -> list[OcrPage]:
    if not config.ready:
        raise DeepSeekError("未配置 DeepSeek API Key。")
    name = filename or path.name
    form = _ocr_form(path, name, purpose)
    try:
        async with httpx.AsyncClient(timeout=300.0) as client:
            with path.open("rb") as handle:
                mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
                response = await client.post(
                    config.url("/tools/ocr"),
                    headers=config.headers,
                    data=form,
                    files={"file": (name, handle, mime)},
                )
    except httpx.HTTPError as exc:
        raise DeepSeekError(f"DeepSeek OCR 连接失败：{exc}") from exc
    if response.status_code >= 400:
        raise _error(response)
    try:
        pages = _parse_ocr(response.json(), start_page)
    except ValueError as exc:
        raise DeepSeekError("DeepSeek OCR 返回了无法解析的内容。") from exc
    if not pages:
        raise DeepSeekError("DeepSeek OCR 没有识别出文字。")
    return pages


def ocr_file_sync(
    config: DeepSeekConfig,
    path: Path,
    filename: str | None = None,
    *,
    purpose: str = "text_recognition",
    start_page: int = 0,
    timeout: float = 300.0,
) -> list[OcrPage]:
    """Blocking variant used from ingestion's parser thread."""
    if not config.ready:
        raise DeepSeekError("未配置 DeepSeek API Key。")
    name = filename or path.name
    form = _ocr_form(path, name, purpose)
    try:
        with httpx.Client(timeout=timeout) as client, path.open("rb") as handle:
            mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
            response = client.post(
                config.url("/tools/ocr"),
                headers=config.headers,
                data=form,
                files={"file": (name, handle, mime)},
            )
    except httpx.HTTPError as exc:
        raise DeepSeekError(f"DeepSeek OCR 连接失败：{exc}") from exc
    if response.status_code >= 400:
        raise _error(response)
    try:
        pages = _parse_ocr(response.json(), start_page)
    except ValueError as exc:
        raise DeepSeekError("DeepSeek OCR 返回了无法解析的内容。") from exc
    if not pages:
        raise DeepSeekError("DeepSeek OCR 没有识别出文字。")
    return pages


DEEPSEEK_AUDIO_SUFFIXES = {".wav", ".ogg", ".opus"}
MAX_DEEPSEEK_AUDIO_BYTES = 25 * 1024 * 1024


def _convert_for_deepseek(path: Path) -> Path | None:
    """DeepSeek ASR 只收 16-bit PCM WAV 或 Ogg Opus，其它格式先转 WAV。"""
    if path.suffix.lower() in DEEPSEEK_AUDIO_SUFFIXES:
        return None
    target = path.with_name(f"{path.stem}.deepseek.wav")
    try:
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-v",
                "error",
                "-i",
                str(path),
                "-ac",
                "1",
                "-ar",
                "16000",
                "-sample_fmt",
                "s16",
                str(target),
            ],
            capture_output=True,
            check=True,
            timeout=180,
        )
    except Exception:  # noqa: BLE001 - ffmpeg is optional
        target.unlink(missing_ok=True)
        return None
    if not target.exists() or target.stat().st_size == 0:
        target.unlink(missing_ok=True)
        return None
    if target.stat().st_size > MAX_DEEPSEEK_AUDIO_BYTES:
        target.unlink(missing_ok=True)
        raise DeepSeekError("音频转换后超过 25 MB，DeepSeek ASR 无法处理。")
    return target


async def transcribe_audio(
    config: DeepSeekConfig,
    path: Path,
    filename: str | None = None,
) -> tuple[str, float]:
    """Return the transcript and the billed audio duration in seconds."""
    if not config.ready:
        raise DeepSeekError("未配置 DeepSeek API Key。")
    name = filename or path.name
    converted = _convert_for_deepseek(path)
    send_path = converted or path
    send_name = f"{Path(name).stem}.wav" if converted else name
    mime = (
        "audio/wav"
        if converted
        else (mimetypes.guess_type(name)[0] or "application/octet-stream")
    )
    try:
        async with httpx.AsyncClient(timeout=300.0) as client:
            with send_path.open("rb") as handle:
                response = await client.post(
                    config.url("/tools/asr"),
                    headers=config.headers,
                    files={"file": (send_name, handle, mime)},
                )
    except httpx.HTTPError as exc:
        raise DeepSeekError(f"DeepSeek 语音识别连接失败：{exc}") from exc
    finally:
        if converted is not None:
            converted.unlink(missing_ok=True)
    if response.status_code >= 400:
        raise _error(response)
    try:
        data = response.json()
    except ValueError as exc:
        raise DeepSeekError("DeepSeek 语音识别返回了无法解析的内容。") from exc
    text = str(data.get("text") or "").strip()
    if not text:
        raise DeepSeekError("DeepSeek 语音识别没有返回文字。")
    try:
        duration = float(data.get("duration_ms") or 0) / 1000
    except (TypeError, ValueError):
        duration = 0.0
    if duration <= 0:
        duration = await asyncio.to_thread(_probe_duration, path)
    return text, max(duration, 0.0)


def _probe_duration(path: Path) -> float:
    try:
        result = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(path),
            ],
            capture_output=True,
            check=False,
            text=True,
            timeout=30,
        )
        return float(result.stdout.strip())
    except Exception:  # noqa: BLE001 - duration is best effort
        return 0.0
