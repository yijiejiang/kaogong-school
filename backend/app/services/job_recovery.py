"""统一恢复和重试入库、抽题、知识抽取、套卷解析等后台任务。"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import UTC

from sqlalchemy import select

from app.db.models import Job, Material, PaperSet, utcnow
from app.db.session import SessionLocal
from app.services.retry import error_text, is_retryable_error

logger = logging.getLogger(__name__)

JOB_TYPES = (
    "ingest",
    "question_extract",
    "knowledge_extract",
    "paper_set_extract",
)
# 临时错误的后台重试间隔：5s、20s、60s、180s，共最多 5 次尝试。
JOB_AUTO_RETRY_DELAYS: tuple[float, ...] = (5.0, 20.0, 60.0, 180.0)
MAX_JOB_ATTEMPTS = len(JOB_AUTO_RETRY_DELAYS) + 1
JOB_RECOVERY_INTERVAL = 10.0

_active_jobs: dict[str, asyncio.Task] = {}


def job_active(job_id: str) -> bool:
    task = _active_jobs.get(job_id)
    return task is not None and not task.done()


def schedule_job(job_id: str, coro) -> bool:
    existing = _active_jobs.get(job_id)
    if existing is not None and not existing.done():
        coro.close()
        return False
    task = asyncio.create_task(coro)

    def _cleanup(done: asyncio.Task) -> None:
        if _active_jobs.get(job_id) is done:
            _active_jobs.pop(job_id, None)
        if not done.cancelled():
            exc = done.exception()
            if exc is not None:
                logger.error(
                    "background job task crashed: %s", job_id, exc_info=exc
                )

    _active_jobs[job_id] = task
    task.add_done_callback(_cleanup)
    return True


def _payload(job: Job) -> dict:
    try:
        data = json.loads(job.payload_json or "{}")
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def job_auto_retry_delay(attempts: int) -> float | None:
    if not JOB_AUTO_RETRY_DELAYS:
        return None
    index = max(0, attempts - 1)
    if index >= len(JOB_AUTO_RETRY_DELAYS):
        return None
    return JOB_AUTO_RETRY_DELAYS[index]


def begin_job_attempt(job: Job) -> None:
    job.status = "processing"
    job.attempts = (job.attempts or 0) + 1
    job.error_kind = ""
    job.error = ""


def job_should_retry(job: Job, exc: BaseException) -> bool:
    return (
        is_retryable_error(exc)
        and (job.attempts or 0) < MAX_JOB_ATTEMPTS
    )


def mark_job_retrying(
    job: Job, exc: BaseException, message: str = "任务中断，稍后自动重试"
) -> None:
    job.status = "processing"
    job.error_kind = "transient"
    job.error = error_text(exc, 1000)
    job.message = message


def mark_job_failed(job: Job, exc: BaseException, message: str) -> None:
    job.status = "failed"
    job.error_kind = "exhausted" if is_retryable_error(exc) else "permanent"
    job.error = error_text(exc, 1000)
    job.message = message


async def mark_job_terminal_side_effects(db, job: Job) -> None:
    payload = _payload(job)
    if job.type == "ingest":
        material_id = str(payload.get("material_id") or "")
        material = await db.get(Material, material_id) if material_id else None
        if material is not None and material.status in {"pending", "processing"}:
            material.status = (
                "ready"
                if material.chunk_count or material.detection_status == "ready"
                else "failed"
            )
            material.error = job.error[:1000]
    elif job.type == "paper_set_extract":
        set_id = str(payload.get("set_id") or "")
        paper_set = await db.get(PaperSet, set_id) if set_id else None
        if paper_set is not None and paper_set.status == "extracting":
            paper_set.status = "failed"
            paper_set.error = job.error[:1000]


def schedule_job_by_type(job_id: str, job_type: str, payload: dict) -> bool:
    if job_type == "ingest":
        material_id = str(payload.get("material_id") or "")
        if not material_id:
            return False
        from app.services.ingestion import _schedule_ingestion

        return _schedule_ingestion(job_id, material_id)
    if job_type == "question_extract":
        from app.services.question_extraction import run_question_extraction_job

        return schedule_job(job_id, run_question_extraction_job(job_id))
    if job_type == "knowledge_extract":
        from app.services.question_extraction import run_knowledge_extraction_job

        return schedule_job(job_id, run_knowledge_extraction_job(job_id))
    if job_type == "paper_set_extract":
        from app.services.paper_set_extraction import run_paper_set_extraction_job

        return schedule_job(job_id, run_paper_set_extraction_job(job_id))
    return False


async def recover_background_jobs() -> int:
    scheduled: list[tuple[str, str, dict]] = []
    now = utcnow()
    async with SessionLocal() as db:
        jobs = list(
            (
                await db.execute(
                    select(Job).where(
                        Job.type.in_(JOB_TYPES),
                        Job.status.in_(["pending", "processing"]),
                    )
                )
            ).scalars()
        )
        for job in jobs:
            if job_active(job.id):
                continue
            payload = _payload(job)
            if job.type in ("ingest", "question_extract", "knowledge_extract"):
                material_id = str(payload.get("material_id") or "")
                if not material_id or await db.get(Material, material_id) is None:
                    job.status = "failed"
                    job.error_kind = "permanent"
                    job.message = "资料不存在"
                    job.error = "资料不存在"
                    continue
            elif job.type == "paper_set_extract":
                set_id = str(payload.get("set_id") or "")
                if not set_id or await db.get(PaperSet, set_id) is None:
                    job.status = "failed"
                    job.error_kind = "permanent"
                    job.message = "套卷不存在"
                    job.error = "套卷不存在"
                    continue
            attempts = job.attempts or 0
            if job.status == "processing":
                if job.error_kind == "transient":
                    delay = job_auto_retry_delay(attempts)
                    if delay is None:
                        job.status = "failed"
                        job.error_kind = "exhausted"
                        job.message = "多次自动重试失败"
                        await mark_job_terminal_side_effects(db, job)
                        continue
                    updated = job.updated_at
                    if updated.tzinfo is None:
                        updated = updated.replace(tzinfo=UTC)
                    if (now - updated).total_seconds() < delay:
                        continue
                elif attempts >= MAX_JOB_ATTEMPTS:
                    job.status = "failed"
                    job.error_kind = "exhausted"
                    job.message = "多次中断，任务失败"
                    await mark_job_terminal_side_effects(db, job)
                    continue
            scheduled.append((job.id, job.type, payload))
        await db.commit()
    count = 0
    for job_id, job_type, payload in scheduled:
        if schedule_job_by_type(job_id, job_type, payload):
            count += 1
    return count


async def background_job_recovery_loop() -> None:
    while True:
        await asyncio.sleep(JOB_RECOVERY_INTERVAL)
        try:
            await recover_background_jobs()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("background job recovery scan failed")
