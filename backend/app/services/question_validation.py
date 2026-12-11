"""Use the same objective answer rules for admission, editing and grading."""

from __future__ import annotations

import json
import re
import unicodedata
from typing import Any

OPTION_KEYS = "ABCDEF"


def _decode(raw: str, default: Any) -> Any:
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return default


def answer_choices(value: Any) -> tuple[str, ...]:
    """Accept older compact or delimiter-separated answers and canonical arrays."""
    parts = value if isinstance(value, list) else [value]
    if not parts or not all(isinstance(part, str) for part in parts):
        return ()
    normalized = [unicodedata.normalize("NFKC", part).strip().upper() for part in parts]
    if isinstance(value, list) and any(len(part) != 1 for part in normalized):
        return ()
    text = re.sub(r"[\s,、;；/]+", "", "".join(normalized))
    if not text or len(set(text)) != len(text) or any(key not in OPTION_KEYS for key in text):
        return ()
    return tuple(sorted(text))


def answer_payload(qtype: str, value: Any) -> dict:
    choices = answer_choices(value)
    if qtype == "single" and len(choices) == 1:
        return {"value": choices[0]}
    if qtype == "multiple" and len(choices) >= 2:
        return {"value": list(choices)}
    if qtype == "short" and isinstance(value, str) and value.strip():
        return {"reference": value.strip()}
    return {}


def objective_answer(
    qtype: str, answer_json: str, options_json: str
) -> tuple[tuple[str, ...], str]:
    options = _decode(options_json, [])
    keys = (
        [str(item.get("key", "")).strip().upper() for item in options if isinstance(item, dict)]
        if isinstance(options, list)
        else []
    )
    if len(keys) < 2:
        return (), "选项不足"
    if len(keys) != len(options) or any(key not in tuple(OPTION_KEYS) for key in keys):
        return (), "选项编号不合法"
    if len(set(keys)) != len(keys):
        return (), "选项编号重复"
    answer = _decode(answer_json, {})
    value = answer.get("value") if isinstance(answer, dict) else None
    if not value:
        return (), "答案缺失"
    choices = answer_choices(value)
    if not choices:
        return (), "答案格式不合法"
    if any(key not in keys for key in choices):
        return (), f"答案 {''.join(choices)} 不在选项中"
    if (qtype == "single" and len(choices) == 1) or (qtype == "multiple" and len(choices) >= 2):
        return choices, ""
    return (), "答案数量与题型不符"


def check_question(
    *, qtype: str, stem: str, options_json: str, answer_json: str, rubric_json: str = ""
) -> tuple[bool, str]:
    if not re.sub(r"^[\s\d.．、]+", "", stem or "").strip():
        return False, "题干缺失"
    if qtype in {"single", "multiple"}:
        choices, reason = objective_answer(qtype, answer_json, options_json)
        return bool(choices), reason
    if qtype == "short":
        rubric = _decode(rubric_json, [])
        if not isinstance(rubric, list) or not rubric:
            return False, "缺少评分细则"
        return True, ""
    return False, f"未知题型 {qtype}"
