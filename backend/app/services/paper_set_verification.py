"""Verify cropped paper-set assets independently of the extraction response."""

import json
import re
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path

from app.schemas.settings import LlmSettings


async def vision_json(*args, **kwargs):
    from app.services.vision import vision_json as request

    return await request(*args, **kwargs)


VERIFICATION_VERSION = 2
BATCH_SIZE = 4
QUESTION_MARKER = re.compile(r"(?:^|(?<=[。！？；\n]))\s*(?:问题|提问)\s*[:：]")
FIGURE_CAPTION = re.compile(
    r"(?:^|(?<=[。；\n]))\s*(?:图表|附图|附表|图|表)(?:\s+|\s*[:：]\s*|(?=\d{4}年))"
)
FIGURE_REFERENCE = re.compile(r"^(?:根据|由|据|观察)?\s*(?:上|下|该|所给)?(?:图表|表中|图中|图[一二三\d]|表[一二三\d])")


def verified_question_ids(raw_json: str) -> set[str] | None:
    try:
        data = json.loads(raw_json or "{}")
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict) or data.get("verification_version") != VERIFICATION_VERSION:
        return None
    ids = data.get("verified_question_ids")
    return {value for value in ids if isinstance(value, str)} if isinstance(ids, list) else set()


def _matches(expected: str, observed: object) -> bool:
    if not isinstance(observed, str):
        return False

    expected = unicodedata.normalize("NFKC", expected).replace("−", "-")
    observed = unicodedata.normalize("NFKC", observed).replace("−", "-")

    def normalize(text: str) -> str:
        return re.sub(r"[^\w%+-]|_", "", text.casefold())

    # 保留小数点和正负号，不能把 1.5 与 15 或把 -3 与 3 当成同一个答案。
    numeric = r"[+-]?\d+(?:\.\d+)?%?"
    if re.findall(numeric, expected) != re.findall(numeric, observed):
        return False
    left, right = normalize(expected), normalize(observed)
    if not left or not right:
        return False
    if min(len(left), len(right)) < 12:
        return left == right
    return SequenceMatcher(None, left, right, autojunk=False).ratio() >= 0.85


def _question_parts(stem: str) -> tuple[str, str]:
    """区分题内材料和最后的作答要求，兼容只录入提问句的旧题干。"""
    markers = list(QUESTION_MARKER.finditer(stem))
    if not markers:
        return "", stem.strip()
    marker = markers[-1]
    return stem[:marker.start()].strip(), stem[marker.end():].strip()


def _material_parts(material: str) -> tuple[str, str]:
    caption = FIGURE_CAPTION.search(material)
    if caption is None:
        return material, ""
    return material[:caption.start()].strip(), material[caption.end():].strip()


def has_visual_material(question: dict) -> bool:
    material, prompt = _question_parts(question["stem"])
    return (
        question.get("visual_material") is True
        or bool(FIGURE_CAPTION.search(material))
        or bool(FIGURE_REFERENCE.match(prompt))
    )


def verification_error(candidate: dict, observed: dict) -> str:
    question = candidate["question"]
    if type(observed.get("printed_no")) is not int or observed["printed_no"] != question["no"]:
        return "裁图的印刷题号不符"
    if observed.get("complete") is not True or observed.get("other_question") is not False:
        return "裁图有缺失或包含其他题"
    material, prompt = _question_parts(question["stem"])
    raw_stem = observed.get("stem")
    if not isinstance(raw_stem, str):
        return "裁图未识别出提问句"
    observed_material, observed_prompt = _question_parts(raw_stem)
    if not _matches(prompt, observed_prompt):
        return "裁图提问句与录入内容不符"
    material, caption = _material_parts(material)
    inline = observed_material or observed.get("inline_material")
    inline_body, inline_caption = _material_parts(inline) if isinstance(inline, str) else ("", "")
    if material and not _matches(material, inline_body):
        return "裁图内的题前材料缺失或与录入内容不符"
    choices = observed.get("options")
    if not isinstance(choices, dict) or set(choices) != {"A", "B", "C", "D"}:
        return "裁图未确认四个选项"
    for option in question["options"]:
        expected, actual = option["text"], choices[option["key"]]
        if expected == "见图":
            if actual != "见图":
                return "未确认图形选项可见"
        elif not _matches(expected, actual):
            return f"裁图与录入的 {option['key']} 选项不符"
    if candidate["material"] and observed.get("material_matches") is not True:
        return "题目材料缺失或与本题不匹配"
    if not candidate["material"] and observed.get("self_contained") is not True:
        return "题目缺少作答所需的材料"
    if has_visual_material(question):
        if observed.get("visual_complete") is not True:
            return "图表缺失或边界不完整"
        if caption and not _matches(caption, observed.get("visual_caption") or inline_caption):
            return "图表标题与录入内容不符"
    return ""


async def verify_paper_crops(
    llm: LlmSettings, candidates: list[dict], session_hint: str
) -> tuple[dict[int, str], int, int]:
    errors: dict[int, str] = {}
    ready: list[dict] = []
    prompt_tokens = completion_tokens = 0
    for candidate in candidates:
        number = candidate["question"]["no"]
        if candidate["image"] is None:
            errors[number] = "原题未定位或裁切失败"
        elif candidate["question"]["needs_material"] and candidate["material"] is None:
            errors[number] = "关联材料未定位或裁切失败"
        else:
            ready.append(candidate)

    for start in range(0, len(ready), BATCH_SIZE):
        batch = ready[start : start + BATCH_SIZE]
        images: list[Path] = []
        labels: list[str] = []
        for slot, candidate in enumerate(batch):
            images.append(candidate["image"])
            labels.append(f"候选 {slot}：原题裁图")
            if candidate["material"]:
                images.append(candidate["material"])
                labels.append(f"候选 {slot}：拟关联材料裁图")
        try:
            result = await vision_json(
                llm,
                system="逐张核对考公题目的实际裁图，只按图中可见内容转录，不补全或猜测。",
                prompt=(
                    "候选编号仅用于分组，与印刷题号无关。对每个候选转录原题图实际印刷题号、"
                    "最后的提问句 stem 和 A–D 选项。"
                    "原题图内印刷题号之后、提问句之前的材料正文逐字转录到 inline_material，"
                    "保留数字、小数点、百分号和正负号。不要把图表标题、表格单元格、坐标轴或图例混进正文。"
                    "没有题内材料时返回空字符串。只有清晰可见的图形选项才填见图。"
                    "有图表时，单独转录图表标题 visual_caption（省略开头的“图”或“表”字，保留年份）；"
                    "仅当本题相关的整幅图表、表头、单位、坐标轴和图例等原本存在的元素均完整可见时，"
                    "返回 visual_complete=true。没有图表或无法确认时填 false。"
                    "如题号、题干、选项被截断，complete=false；若出现另一题题号或内容，"
                    "other_question=true。判断题图本身是否有完整作答信息（self_contained）；"
                    "有另附材料时，只有材料明确支撑该题、未被截断且不混入其他题时，"
                    "才给 material_matches=true。不确定时填 false。只输出 JSON："
                    '{"items":[{"slot":0,"printed_no":7,"stem":"问题：…","inline_material":"…",'
                    '"options":{"A":"…","B":"…","C":"…","D":"…"},'
                    '"complete":true,"other_question":false,"self_contained":true,'
                    '"material_matches":false,"visual_caption":"","visual_complete":false}]}'
                ),
                image_paths=images,
                image_labels=labels,
                max_tokens=6500,
                session_hint=f"{session_hint}:{start}",
            )
        except Exception as exc:
            from app.services.vision import VisionError

            if not isinstance(exc, VisionError):
                raise
            for candidate in batch:
                errors[candidate["question"]["no"]] = "裁图复核服务未返回结果"
            continue

        prompt_tokens += result.prompt_tokens
        completion_tokens += result.completion_tokens
        items = result.payload.get("items")
        observations = {}
        if isinstance(items, list) and not result.truncated:
            for item in items:
                if isinstance(item, dict) and type(item.get("slot")) is int:
                    slot = item["slot"]
                    observations[slot] = item if slot not in observations else {}
        for slot, candidate in enumerate(batch):
            errors[candidate["question"]["no"]] = verification_error(
                candidate, observations.get(slot, {})
            )
    return errors, prompt_tokens, completion_tokens
