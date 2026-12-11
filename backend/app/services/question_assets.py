"""题目附带材料图片的 URL 生成。"""

from __future__ import annotations

import json

from app.db.models import Question

PAPER_ORIGINAL_SOURCE = "paper_set_original"


def material_images(question: Question) -> list[str]:
    try:
        paths = json.loads(question.material_images_json or "[]")
    except json.JSONDecodeError:
        return []
    if not isinstance(paths, list):
        return []
    return [
        f"/api/questions/{question.id}/material/{index}"
        for index, path in enumerate(paths)
        if isinstance(path, str) and path
    ]
