"""知识单元的全屏演示：把结构化笔记生成带公式、表格、图形的幻灯片。

演示在知识单元保存时生成并随单元入库，前端只负责播放。列表接口只返回
``has_presentation`` 标记，完整幻灯片按单元单独拉取，避免把几十 KB 的
JSON 塞进列表响应。生成失败时保留空值，前端可以单条重试。
"""

from __future__ import annotations

import asyncio
import json
import logging
import re

import litellm
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.schemas.settings import LlmSettings
from app.services.llm import normalize_model, role_model_config
from app.services.llm_json import extract_json
from app.services.opencode import extra_headers
from app.services.usage import record_usage

logger = logging.getLogger(__name__)

DECK_VERSION = 1
DECK_BATCH = 3
DECK_MAX_TOKENS = 10000
DECK_TIMEOUT = 240
DECK_CONCURRENCY = 2
MAX_SLIDES = 12
MAX_BLOCKS = 4
MAX_SVG_BYTES = 20000

_semaphore = asyncio.Semaphore(DECK_CONCURRENCY)

_SYSTEM_PROMPT = "你是考公教研老师兼信息可视化设计师，只输出 JSON。"

_BLOCK_SPEC = """可用块：
{"type":"text","text":"可含 $x^2$ 行内公式"}
{"type":"bullets","items":["..."]}
{"type":"steps","items":["..."]}
{"type":"formula","latex":"...","caption":"..."}
{"type":"table","caption":"...","headers":["..."],"rows":[["..."]]}
{"type":"callout","tone":"key|tip|warn","title":"...","text":"..."}
{"type":"compare","left":{"title":"...","items":["..."]},"right":{"title":"...","items":["..."]}}
{"type":"example","question":"...","solution":"..."}
{"type":"flow","direction":"horizontal|vertical","caption":"...","nodes":["..."]}
{"type":"chart","kind":"bar|line","caption":"...","labels":["..."],"series":[{"name":"...","values":[1,2]}]}
{"type":"svg","caption":"...","code":"<svg ...>"}
{"type":"quote","text":"...","source":"..."}"""


class DeckNotConfigured(RuntimeError):
    """还没有配置可用的知识模型。"""


class DeckError(RuntimeError):
    """演示生成失败。"""


def _clip(value: object, limit: int) -> str:
    return str(value or "").strip()[:limit]


def _text_list(value: object, limit: int, item_limit: int = 120) -> list[str]:
    if not isinstance(value, list):
        return []
    items: list[str] = []
    for item in value:
        text = _clip(item, item_limit)
        if text:
            items.append(text)
        if len(items) >= limit:
            break
    return items


def _clean_svg(value: object) -> str:
    code = _clip(value, MAX_SVG_BYTES + 1)
    code = re.sub(r"^```[a-zA-Z]*\s*", "", code)
    code = re.sub(r"\s*```$", "", code).strip()
    if len(code) > MAX_SVG_BYTES:
        return ""
    if not code.startswith("<svg") or "</svg>" not in code:
        return ""
    lowered = code.lower()
    for banned in (
        "<script",
        "javascript:",
        "<foreignobject",
        "<image",
        "xlink:href",
        'href="http',
        "href='http",
        "onload=",
        "onclick=",
        "onmouse",
    ):
        if banned in lowered:
            return ""
    return code


def _normalize_block(raw: object) -> dict | None:
    if not isinstance(raw, dict):
        return None
    kind = _clip(raw.get("type"), 20).lower()
    if kind == "text":
        text = _clip(raw.get("text"), 500)
        return {"type": "text", "text": text} if text else None
    if kind in {"bullets", "steps"}:
        items = _text_list(raw.get("items"), 6, 140)
        return {"type": kind, "items": items} if items else None
    if kind == "formula":
        latex = _clip(raw.get("latex"), 800).strip().strip("$").strip()
        if not latex:
            return None
        return {
            "type": "formula",
            "latex": latex,
            "caption": _clip(raw.get("caption"), 120),
        }
    if kind == "table":
        headers = _text_list(raw.get("headers"), 6, 40)
        raw_rows = raw.get("rows")
        rows: list[list[str]] = []
        if headers and isinstance(raw_rows, list):
            for row in raw_rows:
                if not isinstance(row, list):
                    continue
                cells = [_clip(cell, 60) for cell in row[: len(headers)]]
                cells += [""] * (len(headers) - len(cells))
                rows.append(cells)
                if len(rows) >= 8:
                    break
        if not headers or not rows:
            return None
        return {
            "type": "table",
            "caption": _clip(raw.get("caption"), 120),
            "headers": headers,
            "rows": rows,
        }
    if kind == "callout":
        text = _clip(raw.get("text"), 300)
        if not text:
            return None
        tone = _clip(raw.get("tone"), 10).lower()
        return {
            "type": "callout",
            "tone": tone if tone in {"key", "tip", "warn"} else "key",
            "title": _clip(raw.get("title"), 60),
            "text": text,
        }
    if kind == "compare":
        sides: dict[str, dict] = {}
        for name in ("left", "right"):
            side = raw.get(name)
            if not isinstance(side, dict):
                return None
            items = _text_list(side.get("items"), 4, 100)
            sides[name] = {
                "title": _clip(side.get("title"), 40),
                "items": items,
            }
        if not sides["left"]["items"] and not sides["right"]["items"]:
            return None
        return {"type": "compare", **sides}
    if kind == "example":
        question = _clip(raw.get("question"), 500)
        if not question:
            return None
        return {
            "type": "example",
            "question": question,
            "solution": _clip(raw.get("solution"), 900),
        }
    if kind == "flow":
        nodes = _text_list(raw.get("nodes"), 8, 60)
        if not nodes:
            return None
        direction = _clip(raw.get("direction"), 12).lower()
        return {
            "type": "flow",
            "direction": "vertical" if direction == "vertical" else "horizontal",
            "caption": _clip(raw.get("caption"), 120),
            "nodes": nodes,
        }
    if kind == "chart":
        labels = _text_list(raw.get("labels"), 8, 24)
        raw_series = raw.get("series")
        series: list[dict] = []
        if labels and isinstance(raw_series, list):
            for item in raw_series[:3]:
                if not isinstance(item, dict):
                    continue
                values: list[float] = []
                for value in item.get("values") or []:
                    try:
                        values.append(float(value))
                    except (TypeError, ValueError):
                        values.append(0.0)
                    if len(values) >= len(labels):
                        break
                if len(values) < len(labels):
                    values += [0.0] * (len(labels) - len(values))
                series.append(
                    {
                        "name": _clip(item.get("name"), 30),
                        "values": values,
                    }
                )
        if not labels or not series:
            return None
        chart_kind = _clip(raw.get("kind"), 10).lower()
        return {
            "type": "chart",
            "kind": "line" if chart_kind == "line" else "bar",
            "caption": _clip(raw.get("caption"), 120),
            "labels": labels,
            "series": series,
        }
    if kind == "svg":
        code = _clean_svg(raw.get("code"))
        if not code:
            return None
        return {
            "type": "svg",
            "caption": _clip(raw.get("caption"), 120),
            "code": code,
        }
    if kind == "quote":
        text = _clip(raw.get("text"), 400)
        if not text:
            return None
        return {
            "type": "quote",
            "text": text,
            "source": _clip(raw.get("source"), 80),
        }
    return None


def _normalize_slide(raw: object) -> dict | None:
    if not isinstance(raw, dict):
        return None
    title = _clip(raw.get("title"), 100)
    layout = _clip(raw.get("layout"), 16).lower()
    if layout not in {"cover", "section", "content"}:
        layout = "content"
    raw_blocks = raw.get("blocks")
    blocks: list[dict] = []
    if isinstance(raw_blocks, list):
        for item in raw_blocks:
            block = _normalize_block(item)
            if block is not None:
                blocks.append(block)
            if len(blocks) >= MAX_BLOCKS:
                break
    if not title and not blocks:
        return None
    return {
        "layout": layout,
        "eyebrow": _clip(raw.get("eyebrow"), 24),
        "title": title,
        "subtitle": _clip(raw.get("subtitle"), 300),
        "blocks": blocks,
    }


def normalize_deck(payload: object, model: str = "") -> dict | None:
    """把模型返回的演示 JSON 收敛成前端可渲染的结构。"""
    if not isinstance(payload, dict):
        return None
    raw_slides = payload.get("slides")
    if not isinstance(raw_slides, list):
        return None
    slides: list[dict] = []
    for item in raw_slides:
        slide = _normalize_slide(item)
        if slide is not None:
            slides.append(slide)
        if len(slides) >= MAX_SLIDES:
            break
    if not slides:
        return None
    return {"version": DECK_VERSION, "model": model, "slides": slides}


def _deck_input(unit: dict) -> dict:
    connections = unit.get("connections")
    if not isinstance(connections, list):
        connections = []
    return {
        "title": _clip(unit.get("title"), 120),
        "knowledge_point": _clip(unit.get("knowledge_point_name"), 80),
        "skill": _clip(unit.get("skill_name"), 80),
        "summary": _clip(unit.get("summary"), 600),
        "definition": _clip(unit.get("definition"), 800),
        "signals": _text_list(unit.get("signals"), 6, 100),
        "conditions": _text_list(unit.get("conditions"), 6, 100),
        "steps": _text_list(unit.get("steps"), 8, 120),
        "pitfalls": _text_list(unit.get("pitfalls"), 6, 120),
        "examples": _text_list(unit.get("examples"), 4, 200),
        "exam_pattern": _clip(unit.get("exam_pattern"), 300),
        "variants": _text_list(unit.get("variants"), 5, 120),
        "question_design": _text_list(unit.get("question_design"), 5, 120),
        "connections": [
            {
                "name": _clip(item.get("name"), 60),
                "relation": _clip(item.get("relation"), 20),
            }
            for item in connections[:4]
            if isinstance(item, dict)
        ],
        "evidence": [
            {
                "page": item.get("page") or 0,
                "quote": _clip(item.get("quote"), 120),
            }
            for item in (unit.get("evidence") or [])[:3]
            if isinstance(item, dict)
        ],
    }


def _build_prompt(indexed: list[tuple[int, dict]]) -> str:
    units_text = "\n\n".join(
        f"[{position}] {json.dumps(_deck_input(unit), ensure_ascii=False)}"
        for position, (_, unit) in enumerate(indexed)
    )
    return (
        "你是考公教研老师，也是信息可视化设计师。"
        "请把下面的每个知识单元设计成一套 7–9 页的全屏讲解演示。\n\n"
        "硬性要求：\n"
        "1. 不要只把文字放大排版。每个单元至少要有 3 个可视化块："
        "formula（公式）、table（表格）、flow（流程）、chart（图表）、"
        "compare（对比）、svg（示意图）、example（例题演示）中的任意三种。\n"
        "2. 数量关系、资料分析、公式类：核心公式必须用 formula 单独成块；"
        "变量关系或解法对比用 table；解题顺序用 flow。\n"
        "3. 判断推理、言语、申论类：用 table 或 compare 做辨析；"
        "用 flow 写判断/写作流程；用 callout 给一句话口诀。\n"
        "4. formula 的 latex 只写公式本身，不要 $ 包裹；中文放进 \\text{}。\n"
        "5. 文字要短：text 不超过 80 字；bullets/steps 最多 5 条、"
        "每条不超过 30 字；table 最多 4 列 6 行；compare 每边最多 4 条。\n"
        "6. svg 只用于几何图/示意图，输出完整 "
        '<svg viewBox="0 0 800 450" xmlns="http://www.w3.org/2000/svg">…</svg>；'
        "只用基础图形和 <text>（中文字号 22 左右）；"
        "禁止 script、foreignObject、image、外部字体和滤镜；"
        "拿不准就用 table 或 flow，不要硬画。\n"
        "7. chart 用于数据对比：kind 为 bar 或 line，labels 最多 8 个，"
        "series 最多 2 组，数值必须是数字。\n"
        "8. 内容必须忠于知识单元，不要编造单元里没有的结论；"
        "例子可以改写，但公式和结论要对。\n"
        "9. 页序建议：封面 → 一句话本质 → 核心公式/原理 → 识别信号 → "
        "解题流程 → 典型例题 → 易错与对比 → 记忆锚点。"
        "可按内容调整，但封面和记忆锚点必须有。\n"
        "10. 每页 1–2 个块，整页文字不要超过 6 行。\n\n"
        "只输出 JSON：\n"
        '{"decks":[{"index":0,"slides":[{"layout":"cover",'
        '"eyebrow":"...","title":"...","subtitle":"...",'
        '"blocks":[...]}]}]}\n\n'
        f"{_BLOCK_SPEC}\n\n"
        "知识单元：\n" + units_text
    )


async def _call_batch(
    llm: LlmSettings,
    indexed: list[tuple[int, dict]],
) -> tuple[dict[int, dict], tuple[int, int]]:
    """调用一次模型，返回（全局下标→演示, (prompt_tokens, completion_tokens)）。"""
    endpoint = role_model_config(llm, "knowledge")
    kwargs: dict = {
        "model": normalize_model(endpoint.model),
        "messages": [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": _build_prompt(indexed)},
        ],
        "temperature": min(endpoint.temperature, 0.4),
        "max_tokens": max(endpoint.max_tokens or 0, DECK_MAX_TOKENS),
        "timeout": DECK_TIMEOUT,
        "response_format": {"type": "json_object"},
    }
    if endpoint.api_base:
        kwargs["api_base"] = endpoint.api_base
    if endpoint.api_key:
        kwargs["api_key"] = endpoint.api_key
    hint = indexed[0][1].get("material_id") if indexed else ""
    headers = extra_headers(endpoint.api_base, f"knowledge-deck:{hint or ''}")
    if headers:
        kwargs["extra_headers"] = headers

    async with _semaphore:
        response = await litellm.acompletion(**kwargs)

    usage = getattr(response, "usage", None)
    prompt_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
    completion_tokens = int(getattr(usage, "completion_tokens", 0) or 0)
    choice = response.choices[0]
    if getattr(choice, "finish_reason", "") == "length":
        raise DeckError("演示输出被 token 上限截断")
    payload = extract_json(str(choice.message.content or ""))
    raw_decks = payload.get("decks")
    if not isinstance(raw_decks, list):
        raise DeckError("模型没有返回 decks")

    decks: dict[int, dict] = {}
    for item in raw_decks:
        if not isinstance(item, dict):
            continue
        try:
            position = int(item.get("index"))
        except (TypeError, ValueError):
            continue
        if position < 0 or position >= len(indexed):
            continue
        deck = normalize_deck(item, endpoint.model)
        if deck is not None:
            decks[indexed[position][0]] = deck
    if not decks:
        raise DeckError("模型返回的演示为空")
    return decks, (prompt_tokens, completion_tokens)


async def generate_decks(
    db: AsyncSession,
    llm: LlmSettings,
    units: list[dict],
) -> dict[int, dict]:
    """为一批知识单元生成演示，返回 下标→演示。失败的下标直接缺席。"""
    if get_settings().mock_llm:
        return {}
    endpoint = role_model_config(llm, "knowledge")
    if not endpoint.model:
        return {}

    indexed = list(enumerate(units))
    results: dict[int, dict] = {}
    usages: list[tuple[int, int]] = []

    async def run(batch: list[tuple[int, dict]]) -> None:
        try:
            decks, usage = await _call_batch(llm, batch)
            results.update(decks)
            usages.append(usage)
            return
        except Exception as exc:  # noqa: BLE001 - 拆小了再试
            if len(batch) > 1:
                middle = len(batch) // 2
                await run(batch[:middle])
                await run(batch[middle:])
                return
            logger.warning("knowledge deck generation failed: %s", exc)

    batches = [
        indexed[start : start + DECK_BATCH]
        for start in range(0, len(indexed), DECK_BATCH)
    ]
    await asyncio.gather(*(run(batch) for batch in batches))

    for prompt_tokens, completion_tokens in usages:
        try:
            await record_usage(
                db,
                user_id=get_settings().default_user_id,
                session_id="",
                role="knowledge",
                model=endpoint.model,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                llm=llm,
                api_base=endpoint.api_base,
            )
        except Exception:
            logger.warning("failed to record deck usage", exc_info=True)
    return results


async def generate_unit_deck(
    db: AsyncSession,
    llm: LlmSettings,
    unit: dict,
) -> dict:
    """生成单个知识单元的演示；失败时抛错，方便接口把原因带回前端。"""
    if get_settings().mock_llm:
        raise DeckNotConfigured("当前是模拟模式，不能生成演示。")
    endpoint = role_model_config(llm, "knowledge")
    if not endpoint.model:
        raise DeckNotConfigured("还没有配置知识模型，请到设置页填写。")
    decks = await generate_decks(db, llm, [unit])
    deck = decks.get(0)
    if deck is None:
        raise DeckError("演示生成失败，请稍后重试或检查知识模型配置。")
    return deck
