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


def _paper_question_payload(stem: str = "自动恢复测试题") -> dict:
    return {
        "questions": [
            {
                "number": "1",
                "type": "single",
                "stem": stem,
                "options": [{"key": "A", "text": "1"}, {"key": "B", "text": "2"}],
                "student_answer": {"value": "B"},
                "correct_answer": {"value": "B"},
                "score": 3,
                "max_score": 3,
                "confidence": 0.9,
                "bbox": [0.1, 0.1, 0.9, 0.9],
                "has_figure": False,
                "comment": "",
                "tags": [],
            }
        ]
    }


async def _seed_paper(
    paper_id: str,
    *,
    status: str = "processing",
    page_specs: list[dict] | None = None,
    progress: float = 0.1,
    message: str = "",
    error: str = "",
    updated_at=None,
) -> list[str]:
    import shutil
    from datetime import UTC, datetime

    from PIL import Image

    from app.config import UPLOAD_DIR
    from app.db.models import PaperGrading, PaperPage
    from app.db.session import SessionLocal, init_db

    await init_db()
    shutil.rmtree(UPLOAD_DIR / "paper" / paper_id, ignore_errors=True)
    processed_dir = UPLOAD_DIR / "paper" / paper_id / "processed"
    processed_dir.mkdir(parents=True, exist_ok=True)
    specs = page_specs or [{"status": "pending"}]
    page_ids: list[str] = []
    pages: list[PaperPage] = []
    for index, spec in enumerate(specs, start=1):
        path = processed_dir / f"p{index}.jpg"
        Image.new("RGB", (240, 320), "white").save(path)
        relative = str(path.relative_to(UPLOAD_DIR))
        page_id = f"{paper_id}-p{index}"
        page_ids.append(page_id)
        pages.append(
            PaperPage(
                id=page_id,
                paper_id=paper_id,
                order_index=index,
                original_path=relative,
                processed_path=relative,
                width=240,
                height=320,
                status=spec.get("status", "pending"),
                attempts=spec.get("attempts", 0),
                error=spec.get("error", ""),
                error_kind=spec.get("error_kind", ""),
                raw_json=spec.get("raw_json", "{}"),
            )
        )
    stamp = updated_at or datetime.now(UTC)
    async with SessionLocal() as db:
        db.add(
            PaperGrading(
                id=paper_id,
                user_id="pytest-paper-heal",
                title=f"自愈测试-{paper_id}",
                subject="行测",
                module="资料分析",
                status=status,
                progress=progress,
                message=message,
                error=error,
                created_at=stamp,
                updated_at=stamp,
            )
        )
        db.add_all(pages)
        await db.commit()
    return page_ids


async def _cleanup_paper(paper_id: str) -> None:
    import shutil

    from sqlalchemy import delete

    from app.config import UPLOAD_DIR
    from app.db.models import PaperGrading, PaperPage, PaperQuestion
    from app.db.session import SessionLocal

    async with SessionLocal() as db:
        await db.execute(
            delete(PaperQuestion).where(PaperQuestion.paper_id == paper_id)
        )
        await db.execute(delete(PaperPage).where(PaperPage.paper_id == paper_id))
        await db.execute(delete(PaperGrading).where(PaperGrading.id == paper_id))
        await db.commit()
    shutil.rmtree(UPLOAD_DIR / "paper" / paper_id, ignore_errors=True)


async def _drain_paper_tasks() -> None:
    from app.services import paper_grading

    while True:
        tasks = [
            task
            for task in list(paper_grading._paper_tasks.values())
            if not task.done()
        ]
        if not tasks:
            return
        await asyncio.gather(*tasks, return_exceptions=True)


def test_paper_job_auto_retries_transient_page_failure(monkeypatch):
    import uuid

    from sqlalchemy import select

    from app.db.models import PaperGrading, PaperPage, PaperQuestion
    from app.db.session import SessionLocal
    from app.services import paper_grading
    from app.services.vision import VisionError, VisionResult

    paper_id = f"pytest-heal-retry-{uuid.uuid4().hex[:8]}"
    calls: list[str] = []

    async def fake_vision(*args, **kwargs):
        calls.append(str(kwargs.get("session_hint") or ""))
        if len(calls) == 1:
            raise VisionError("视觉模型调用失败：Connection error", retryable=True)
        return VisionResult(
            payload=_paper_question_payload(f"网络恢复后的题目{len(calls)}"),
            model="mock-vision",
        )

    monkeypatch.setattr(paper_grading, "vision_json", fake_vision)
    monkeypatch.setattr(paper_grading, "vision_configured", lambda llm: True)
    monkeypatch.setattr(paper_grading, "PAGE_RETRY_DELAYS", (0.0,))

    async def scenario():
        await _seed_paper(
            paper_id,
            page_specs=[{"status": "pending"}, {"status": "pending"}],
        )
        try:
            await paper_grading.run_paper_job(paper_id)
            async with SessionLocal() as db:
                paper = await db.get(PaperGrading, paper_id)
                first = await db.get(PaperPage, f"{paper_id}-p1")
                second = await db.get(PaperPage, f"{paper_id}-p2")
                questions = (
                    await db.execute(
                        select(PaperQuestion).where(
                            PaperQuestion.paper_id == paper_id
                        )
                    )
                ).scalars().all()
                assert paper is not None and first is not None and second is not None
                assert paper.status == "needs_review"
                assert paper.error == ""
                assert first.status == "done"
                assert first.attempts == 2
                assert second.status == "done"
                assert second.attempts == 1
                assert first.error_kind == ""
                assert len(questions) == 2
        finally:
            await _cleanup_paper(paper_id)

    asyncio.run(scenario())
    assert len(calls) == 3


def test_paper_transient_failure_is_queued_for_auto_retry(monkeypatch):
    import uuid

    from sqlalchemy import select

    from app.db.models import PaperGrading, PaperPage, PaperQuestion
    from app.db.session import SessionLocal
    from app.services import paper_grading
    from app.services.vision import VisionError

    paper_id = f"pytest-heal-queue-{uuid.uuid4().hex[:8]}"
    calls: list[str] = []

    async def always_offline(*args, **kwargs):
        calls.append("offline")
        raise VisionError("视觉模型调用失败：Connection error", retryable=True)

    monkeypatch.setattr(paper_grading, "vision_json", always_offline)
    monkeypatch.setattr(paper_grading, "vision_configured", lambda llm: True)
    monkeypatch.setattr(paper_grading, "PAGE_RETRY_DELAYS", (0.0,))

    async def scenario():
        await _seed_paper(paper_id, page_specs=[{"status": "pending"}])
        try:
            await paper_grading.run_paper_job(paper_id)
            async with SessionLocal() as db:
                paper = await db.get(PaperGrading, paper_id)
                page = await db.get(PaperPage, f"{paper_id}-p1")
                questions = (
                    await db.execute(
                        select(PaperQuestion).where(
                            PaperQuestion.paper_id == paper_id
                        )
                    )
                ).scalars().all()
                assert paper is not None and page is not None
                assert paper.status == "failed"
                assert paper.message == "识别中断，稍后自动重试"
                assert "自动重试" in paper.error
                assert page.status == "failed"
                assert page.error_kind == "transient"
                assert page.attempts == 2
                assert not questions
        finally:
            await _cleanup_paper(paper_id)

    asyncio.run(scenario())
    assert len(calls) == 2


def test_paper_permanent_failure_is_not_retried(monkeypatch):
    import uuid

    from app.db.models import PaperGrading, PaperPage
    from app.db.session import SessionLocal
    from app.services import paper_grading
    from app.services.vision import VisionError

    paper_id = f"pytest-heal-perm-{uuid.uuid4().hex[:8]}"
    calls: list[str] = []

    async def unauthorized(*args, **kwargs):
        calls.append("unauthorized")
        raise VisionError("视觉模型调用失败：AuthenticationError", retryable=False)

    monkeypatch.setattr(paper_grading, "vision_json", unauthorized)
    monkeypatch.setattr(paper_grading, "vision_configured", lambda llm: True)
    monkeypatch.setattr(paper_grading, "PAGE_RETRY_DELAYS", (0.0,))

    async def scenario():
        await _seed_paper(paper_id, page_specs=[{"status": "pending"}])
        try:
            await paper_grading.run_paper_job(paper_id)
            async with SessionLocal() as db:
                paper = await db.get(PaperGrading, paper_id)
                page = await db.get(PaperPage, f"{paper_id}-p1")
                assert paper is not None and page is not None
                assert paper.status == "failed"
                assert page.status == "failed"
                assert page.error_kind == "permanent"
                assert page.attempts == 1
                assert not paper_grading.page_auto_retry_pending(page)
        finally:
            await _cleanup_paper(paper_id)

    asyncio.run(scenario())
    assert len(calls) == 1


def test_recover_paper_jobs_resumes_interrupted_pages(monkeypatch):
    import uuid

    from app.db.models import PaperGrading, PaperPage
    from app.db.session import SessionLocal
    from app.services import paper_grading
    from app.services.vision import VisionResult

    paper_id = f"pytest-heal-crash-{uuid.uuid4().hex[:8]}"
    calls: list[str] = []

    async def fake_vision(*args, **kwargs):
        calls.append(str(kwargs.get("session_hint") or ""))
        return VisionResult(
            payload=_paper_question_payload("断点续跑题目"),
            model="mock-vision",
        )

    monkeypatch.setattr(paper_grading, "vision_json", fake_vision)
    monkeypatch.setattr(paper_grading, "vision_configured", lambda llm: True)
    monkeypatch.setattr(paper_grading, "PAGE_RETRY_DELAYS", (0.0,))

    async def scenario():
        await _seed_paper(
            paper_id,
            status="processing",
            progress=0.4,
            message="识别第 2/2 页",
            page_specs=[
                {"status": "done", "attempts": 1, "raw_json": "{}"},
                {"status": "processing", "attempts": 1},
            ],
        )
        try:
            resumed = await paper_grading.recover_paper_jobs()
            assert resumed == 1
            await _drain_paper_tasks()
            async with SessionLocal() as db:
                paper = await db.get(PaperGrading, paper_id)
                first = await db.get(PaperPage, f"{paper_id}-p1")
                second = await db.get(PaperPage, f"{paper_id}-p2")
                assert paper is not None and first is not None and second is not None
                assert first.status == "done"
                assert second.status == "done"
                assert second.attempts == 2
                assert paper.status == "needs_review"
        finally:
            await _cleanup_paper(paper_id)

    asyncio.run(scenario())
    assert calls == [f"paper:{paper_id}:{paper_id}-p2"]


def test_recover_paper_jobs_auto_retries_failed_page_after_cooldown(monkeypatch):
    import uuid
    from datetime import timedelta

    from app.db.models import PaperGrading, PaperPage, utcnow
    from app.db.session import SessionLocal
    from app.services import paper_grading
    from app.services.vision import VisionResult

    paper_id = f"pytest-heal-cooldown-{uuid.uuid4().hex[:8]}"

    async def fake_vision(*args, **kwargs):
        return VisionResult(
            payload=_paper_question_payload("冷却后恢复题目"),
            model="mock-vision",
        )

    monkeypatch.setattr(paper_grading, "vision_json", fake_vision)
    monkeypatch.setattr(paper_grading, "vision_configured", lambda llm: True)
    monkeypatch.setattr(paper_grading, "PAGE_RETRY_DELAYS", (0.0,))
    monkeypatch.setattr(paper_grading, "AUTO_RETRY_DELAYS", (10.0,))

    async def scenario():
        await _seed_paper(
            paper_id,
            status="failed",
            progress=1.0,
            message="识别中断，稍后自动重试",
            error="第 1 页识别中断，系统会自动重试。",
            page_specs=[
                {
                    "status": "failed",
                    "attempts": 3,
                    "error": "视觉模型调用失败：Connection error",
                    "error_kind": "transient",
                }
            ],
        )
        try:
            assert await paper_grading.recover_paper_jobs() == 0
            async with SessionLocal() as db:
                paper = await db.get(PaperGrading, paper_id)
                paper.updated_at = utcnow() - timedelta(seconds=30)
                await db.commit()
            assert await paper_grading.recover_paper_jobs() == 1
            await _drain_paper_tasks()
            async with SessionLocal() as db:
                paper = await db.get(PaperGrading, paper_id)
                page = await db.get(PaperPage, f"{paper_id}-p1")
                assert paper is not None and page is not None
                assert paper.status == "needs_review"
                assert page.status == "done"
                assert page.attempts == 4
        finally:
            await _cleanup_paper(paper_id)

    asyncio.run(scenario())


def test_recover_paper_jobs_resumes_interrupted_commit(monkeypatch):
    import uuid

    from app.db.models import PaperGrading
    from app.db.session import SessionLocal
    from app.services import paper_grading

    paper_id = f"pytest-heal-commit-{uuid.uuid4().hex[:8]}"
    committed: list[str] = []

    async def fake_commit(target_id: str) -> None:
        committed.append(target_id)
        async with SessionLocal() as db:
            paper = await db.get(PaperGrading, target_id)
            if paper is not None:
                paper.status = "committed"
                await db.commit()

    monkeypatch.setattr(paper_grading, "run_paper_commit", fake_commit)

    async def scenario():
        await _seed_paper(
            paper_id,
            status="committing",
            message="正在写入题库和学情",
            page_specs=[{"status": "done"}],
        )
        try:
            assert await paper_grading.recover_paper_jobs() == 1
            await _drain_paper_tasks()
            async with SessionLocal() as db:
                paper = await db.get(PaperGrading, paper_id)
                assert paper is not None
                assert paper.status == "committed"
        finally:
            await _cleanup_paper(paper_id)

    asyncio.run(scenario())
    assert committed == [paper_id]
