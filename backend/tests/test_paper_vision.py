import asyncio
import json

import pytest

from app.db.models import PaperGrading, PaperPage
from app.schemas.settings import LlmSettings
from app.services.llm_json import extract_json
from app.services.paper_grading import (
    _merge_questions,
    _normalize_bbox,
    _normalize_question,
)
from app.services.vision import VisionNotConfigured, vision_json


def test_extract_json_handles_fences_and_prose():
    assert extract_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json('结果如下：{"b": 2} 完毕') == {"b": 2}
    assert extract_json("not json") == {}


def test_normalize_bbox_clamps_and_rejects_tiny():
    assert _normalize_bbox([-1, 0.2, 1.2, 0.8]) == [0.0, 0.2, 1.0, 0.8]
    assert _normalize_bbox([0.1, 0.1, 0.1001, 0.1001]) == []
    assert _normalize_bbox("bad") == []


def test_normalize_question_maps_essay_and_scores():
    paper = PaperGrading(id="p1", module="数量关系")
    page = PaperPage(id="pg1", paper_id="p1", order_index=1)
    item = _normalize_question(
        {
            "number": "3",
            "type": "essay",
            "stem": "请说明牛吃草问题的解法。",
            "student_answer": {"text": "先求草增长量"},
            "correct_answer": {"reference": "设每头牛每天吃 1 份"},
            "score": 99,
            "max_score": 8,
            "bbox": [0.1, 0.2, 0.9, 0.8],
        },
        paper,
        page,
    )
    assert item is not None
    assert item["type"] == "short"
    assert item["score"] == 8.0
    assert json.loads(item["rubric_json"])
    assert item["module"] == "数量关系"


def test_merge_questions_dedupes_by_number_and_stem():
    base = {
        "number": "1",
        "stem": "1+1 等于几？",
        "confidence": 0.5,
        "bbox_json": json.dumps([0.1, 0.1, 0.2, 0.2]),
    }
    better = {
        **base,
        "confidence": 0.9,
        "bbox_json": json.dumps([0.0, 0.0, 1.0, 1.0]),
    }
    other = {**base, "number": "2", "stem": "2+2 等于几？"}
    merged = _merge_questions([base, better, other])
    assert len(merged) == 2
    first = next(item for item in merged if item["number"] == "1")
    assert first["confidence"] == 0.9


def test_vision_json_requires_configuration():
    with pytest.raises(VisionNotConfigured):
        asyncio.run(
            vision_json(
                LlmSettings(),
                system="s",
                prompt="p",
                image_paths=[],
            )
        )
