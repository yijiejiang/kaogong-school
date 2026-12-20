import asyncio
import json
import uuid
from datetime import timedelta

from sqlalchemy import delete

from app.db.models import Job, Material, utcnow
from app.db.session import SessionLocal, init_db
from app.services import job_recovery, question_extraction


async def _drain_jobs() -> None:
    while True:
        tasks = [
            task
            for task in list(job_recovery._active_jobs.values())
            if not task.done()
        ]
        if not tasks:
            return
        await asyncio.gather(*tasks, return_exceptions=True)


async def _cleanup(job_ids: list[str], material_ids: list[str] = ()) -> None:
    async with SessionLocal() as db:
        if job_ids:
            await db.execute(delete(Job).where(Job.id.in_(job_ids)))
        if material_ids:
            await db.execute(
                delete(Material).where(Material.id.in_(list(material_ids)))
            )
        await db.commit()


def test_recover_background_jobs_resumes_non_pdf_ingest(monkeypatch) -> None:
    from app.services import ingestion

    material_id = f"pytest-job-mat-{uuid.uuid4().hex[:8]}"
    job_id = f"pytest-job-ing-{uuid.uuid4().hex[:8]}"
    called: list[tuple[str, str]] = []

    async def fake_ingest(target_job_id: str, target_material_id: str) -> None:
        called.append((target_job_id, target_material_id))
        async with SessionLocal() as db:
            job = await db.get(Job, target_job_id)
            material = await db.get(Material, target_material_id)
            if job is not None:
                job.status = "done"
                job.progress = 1.0
            if material is not None:
                material.status = "ready"
            await db.commit()

    monkeypatch.setattr(ingestion, "run_ingestion_job", fake_ingest)

    async def scenario():
        await init_db()
        async with SessionLocal() as db:
            db.add(
                Material(
                    id=material_id,
                    title="非 PDF 中断恢复",
                    kind="sample",
                    filename="notes.md",
                    mime_type="text/markdown",
                    status="processing",
                )
            )
            db.add(
                Job(
                    id=job_id,
                    type="ingest",
                    status="processing",
                    attempts=1,
                    payload_json=json.dumps({"material_id": material_id}),
                )
            )
            await db.commit()
        try:
            resumed = await job_recovery.recover_background_jobs()
            assert resumed == 1
            await _drain_jobs()
            assert called == [(job_id, material_id)]
            async with SessionLocal() as db:
                job = await db.get(Job, job_id)
                material = await db.get(Material, material_id)
                assert job is not None and job.status == "done"
                assert material is not None and material.status == "ready"
        finally:
            await _cleanup([job_id], [material_id])

    asyncio.run(scenario())


def test_recover_background_jobs_retries_transient_job_after_cooldown(
    monkeypatch,
) -> None:
    job_id = f"pytest-job-retry-{uuid.uuid4().hex[:8]}"
    material_id = f"pytest-job-m-{uuid.uuid4().hex[:8]}"
    called: list[str] = []

    async def fake_extract(target_job_id: str) -> None:
        called.append(target_job_id)
        async with SessionLocal() as db:
            job = await db.get(Job, target_job_id)
            if job is not None:
                job.status = "done"
                await db.commit()

    monkeypatch.setattr(
        question_extraction, "run_question_extraction_job", fake_extract
    )

    async def scenario():
        await init_db()
        async with SessionLocal() as db:
            db.add(
                Material(
                    id=material_id,
                    title="抽题恢复",
                    kind="file",
                    filename="a.md",
                    status="ready",
                )
            )
            db.add(
                Job(
                    id=job_id,
                    type="question_extract",
                    status="processing",
                    attempts=1,
                    error_kind="transient",
                    error="Connection error",
                    message="识别中断，稍后自动重试",
                    payload_json=json.dumps({"material_id": material_id}),
                )
            )
            await db.commit()
        try:
            assert await job_recovery.recover_background_jobs() == 0
            async with SessionLocal() as db:
                job = await db.get(Job, job_id)
                job.updated_at = utcnow() - timedelta(seconds=30)
                await db.commit()
            assert await job_recovery.recover_background_jobs() == 1
            await _drain_jobs()
            assert called == [job_id]
            async with SessionLocal() as db:
                job = await db.get(Job, job_id)
                assert job is not None and job.status == "done"
        finally:
            await _cleanup([job_id], [material_id])

    asyncio.run(scenario())


def test_recover_background_jobs_stops_after_max_attempts() -> None:
    job_id = f"pytest-job-exhaust-{uuid.uuid4().hex[:8]}"
    material_id = f"pytest-job-m-{uuid.uuid4().hex[:8]}"

    async def scenario():
        await init_db()
        async with SessionLocal() as db:
            db.add(
                Material(
                    id=material_id,
                    title="知识抽取恢复",
                    kind="file",
                    filename="b.md",
                    status="ready",
                )
            )
            db.add(
                Job(
                    id=job_id,
                    type="knowledge_extract",
                    status="processing",
                    attempts=job_recovery.MAX_JOB_ATTEMPTS,
                    error_kind="transient",
                    error="Connection error",
                    payload_json=json.dumps({"material_id": material_id}),
                )
            )
            await db.commit()
        try:
            assert await job_recovery.recover_background_jobs() == 0
            async with SessionLocal() as db:
                job = await db.get(Job, job_id)
                assert job is not None
                assert job.status == "failed"
                assert job.error_kind == "exhausted"
        finally:
            await _cleanup([job_id], [material_id])

    asyncio.run(scenario())


def test_question_extraction_job_marks_transient_failure(monkeypatch) -> None:
    job_id = f"pytest-job-extract-{uuid.uuid4().hex[:8]}"

    async def offline(*args, **kwargs):
        raise ConnectionError("network unreachable")

    monkeypatch.setattr(question_extraction, "extract_questions", offline)

    async def scenario():
        await init_db()
        async with SessionLocal() as db:
            db.add(
                Job(
                    id=job_id,
                    type="question_extract",
                    status="pending",
                    payload_json=json.dumps({"material_id": "m1"}),
                )
            )
            await db.commit()
        try:
            await question_extraction.run_question_extraction_job(job_id)
            async with SessionLocal() as db:
                job = await db.get(Job, job_id)
                assert job is not None
                assert job.status == "processing"
                assert job.error_kind == "transient"
                assert job.attempts == 1
                assert job.message == "识别中断，稍后自动重试"
        finally:
            await _cleanup([job_id])

    asyncio.run(scenario())
