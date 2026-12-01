"""从模型输出里提取 JSON 对象，容忍代码块、前后说明和被截断的文本。"""

from __future__ import annotations

import json
import re


def extract_json(text: str) -> dict:
    raw = (text or "").strip()
    if not raw:
        return {}
    if raw.startswith("```"):
        raw = re.sub(r"^```[a-zA-Z]*\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
        raw = raw.strip()

    try:
        payload = json.loads(raw, strict=False)
        return payload if isinstance(payload, dict) else {}
    except json.JSONDecodeError:
        pass

    # 扫描平衡的 {...}，跳过字符串里的花括号
    for start, char in enumerate(raw):
        if char != "{":
            continue
        depth = 0
        in_string = False
        escaped = False
        for position in range(start, len(raw)):
            current = raw[position]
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
            elif current == "{":
                depth += 1
            elif current == "}":
                depth -= 1
                if depth == 0:
                    candidate = raw[start : position + 1]
                    try:
                        payload = json.loads(
                            candidate.replace("\n", "\\n"), strict=False
                        )
                        if isinstance(payload, dict):
                            return payload
                    except json.JSONDecodeError:
                        break
    return {}
