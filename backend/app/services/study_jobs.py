"""Database-backed jobs for study reports and original-paper reviews."""

import asyncio
import hashlib
import json
import logging
import uuid
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import litellm
from sqlalchemy import and_, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.models import Answer, Attempt, Job, utcnow
from app.db.session import SessionLocal
from app.services.analytics import build_study_period
from app.services.deepseek_harness_runner import HarnessReportError, run_harness_report
from app.services.dsh_llm import resolve_dsh_llm
from app.services.llm import normalize_model, role_model_config
from app.services.settings_service import load_llm_settings
from app.services.usage import record_harness_usage

REPORT = "study_report"
REPORT_SCOPE = "study_report_scope"
PAPER_REVIEW = "paper_review"
STUDY_TYPES = (REPORT, PAPER_REVIEW)
LEASE = timedelta(minutes=5)
logger = logging.getLogger(__name__)


def _json(payload: dict) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True)


def job_result(job: Job) -> dict:
    return json.loads(job.result_json)


async def enqueue_job(db: AsyncSession, kind: str, payload: dict) -> Job:
    key = _json(payload)
    job_id = uuid.uuid5(uuid.NAMESPACE_URL, f"kaogong:{kind}:{key}").hex
    existing = await db.get(Job, job_id)
    if existing:
        return existing
    job = Job(id=job_id, type=kind, status="pending", payload_json=key)
    db.add(job)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        existing = await db.get(Job, job_id)
        if existing is None:
            raise
        return existing
    return job


async def enqueue_report(db: AsyncSession, user_id: str, first: date, last: date, zone: ZoneInfo) -> Job:
    period = {"user_id": user_id, "start": first.isoformat(), "end": last.isoformat(), "timezone": zone.key}
    scope = await enqueue_job(db, REPORT_SCOPE, period)
    scope_id = scope.id
    # Serialize generations per user and window. Hold the lock until the new job is registered.
    await db.execute(update(Job).where(Job.id == scope_id).values(updated_at=utcnow()))
    await db.refresh(scope)
    latest_id = job_result(scope).get("latest")
    latest = await db.get(Job, latest_id) if latest_id else None
    if latest and latest.status in {"pending", "processing"}:
        await db.commit()
        return latest

    previous = first - (last - first + timedelta(days=1))
    rows = await db.execute(
        select(Attempt.id, Attempt.updated_at, Answer.id, Answer.updated_at)
        .outerjoin(Answer, Attempt.id == Answer.attempt_id)
        .where(
            Attempt.user_id == user_id, Attempt.status == "graded",
            Attempt.submitted_at >= datetime.combine(previous, time.min, zone).astimezone(UTC),
            Attempt.submitted_at < datetime.combine(last + timedelta(days=1), time.min, zone).astimezone(UTC),
        ).order_by(Attempt.id, Answer.id)
    )
    digest = hashlib.sha256()
    for row in rows:
        digest.update(repr(tuple(row)).encode())
    revision = digest.hexdigest()
    engine = get_settings().study_report_engine
    latest_payload = json.loads(latest.payload_json) if latest else {}
    if latest and latest_payload.get("revision") == revision and latest_payload.get("engine", "model") == engine:
        await db.commit()
        return latest
    job = Job(
        id=uuid.uuid4().hex, type=REPORT, status="pending",
        payload_json=_json({**period, "revision": revision, "engine": engine}),
    )
    db.add(job)
    scope.result_json = _json({"latest": job.id})
    await db.commit()
    return job


async def retry_job(
    db: AsyncSession, job: Job, *, reset: bool = False, fallback: bool = False,
) -> bool:
    status = "completed" if fallback else "failed"
    result = job_result(job)
    if fallback:
        result.pop("interpretation", None)
        result.pop("published", None)
    changed = await db.execute(
        update(Job)
        .where(Job.id == job.id, Job.type == job.type, Job.status == status,
               Job.result_json == job.result_json)
        .values(status="pending", result_json="{}" if reset else _json(result), error="")
    )
    await db.commit()
    await db.refresh(job)
    return changed.rowcount == 1


def report_view(job: Job) -> dict:
    result = job_result(job)
    payload = json.loads(job.payload_json)
    stage = next(
        (stage for stage in ("snapshot", "interpretation", "published") if stage not in result),
        "published",
    )
    return {
        "id": job.id, "status": job.status, "stage": stage,
        "start": payload["start"], "end": payload["end"], "timezone": payload["timezone"],
        "snapshot": result.get("snapshot"), "interpretation": result.get("interpretation"),
        "error": job.error,
    }


def _available():
    return or_(
        Job.status == "pending",
        and_(Job.status == "processing", Job.updated_at < utcnow() - LEASE),
    )


async def _claim() -> tuple[str, str] | None:
    async with SessionLocal() as db:
        candidate = await db.scalar(
            select(Job.id).where(Job.type.in_(STUDY_TYPES), _available())
            .order_by(Job.updated_at, Job.id).limit(1)
        )
        if candidate is None:
            return None
        token = uuid.uuid4().hex
        changed = await db.execute(
            update(Job).where(Job.id == candidate, Job.type.in_(STUDY_TYPES), _available())
            .values(status="processing", message=token)
        )
        await db.commit()
        return (candidate, token) if changed.rowcount == 1 else None


async def interpret_snapshot(
    snapshot: dict, *, engine: str | None = None, user_id: str = "local-user",
) -> dict:
    settings = get_settings()
    if settings.mock_llm:
        return {"mode": "statistics", "text": "当前可查看统计版报告，可单独重试解读。"}
    async with SessionLocal() as db:
        llm = await load_llm_settings(db)
    sample = {
        name: {k: v for k, v in snapshot[name].items() if not k.endswith("_evidence")}
        for name in ("current", "previous")
    }
    if (engine or settings.study_report_engine) == "dsh":
        endpoint = resolve_dsh_llm(llm)
        if not endpoint.ready:
            return {
                "mode": "statistics",
                "text": "请在设置 → 模型接入 → DeepSeek Harness 中配置 API Key，再重试解读。",
            }
        usage: dict[str, int] = {}
        try:
            text = await run_harness_report(
                sample, python=settings.study_report_dsh_python,
                model=endpoint.model, api_key=endpoint.api_key,
                api_base=endpoint.api_base, provider=endpoint.provider,
                usage_out=usage,
            )
            if usage:
                try:
                    async with SessionLocal() as db:
                        await record_harness_usage(
                            db,
                            user_id=user_id,
                            session_id="study-report",
                            llm=llm,
                            api_base=endpoint.api_base,
                            model=endpoint.model,
                            usage=usage,
                        )
                        await db.commit()
                except Exception:
                    logger.exception("failed to persist study report Harness usage")
            return {"mode": "dsh", "text": text}
        except (HarnessReportError, OSError, TimeoutError):
            logger.exception("DeepSeek Harness report unavailable")
            return {"mode": "statistics", "text": "DeepSeek Harness 解读暂不可用，可重试解读。"}

    endpoint = role_model_config(llm, "supervisor")
    if not endpoint.model:
        return {"mode": "statistics", "text": "当前可查看统计版报告，可单独重试解读。"}
    try:
        async with asyncio.timeout(60):
            response = await litellm.acompletion(
                model=normalize_model(endpoint.model), api_base=endpoint.api_base or None,
                api_key=endpoint.api_key or None, max_tokens=1200,
                messages=[
                    {"role": "system", "content": "根据给定统计解读学习表现，区分客观正确率和得分率，"
                     "说明样本与构成变化。不要编造数字、题目或掌握度。用中文给出练习优先级。"},
                    {"role": "user", "content": _json(sample)},
                ],
            )
        if text := (response.choices[0].message.content or "").strip():
            return {"mode": "model", "text": text}
    except Exception:
        logger.exception("Study report interpretation unavailable")
    return {"mode": "statistics", "text": "解读暂不可用，可单独重试解读。"}


async def _report_step(db: AsyncSession, payload: dict, result: dict) -> str:
    if "snapshot" not in result:
        result["snapshot"] = await build_study_period(
            db, payload["user_id"], date.fromisoformat(payload["start"]),
            date.fromisoformat(payload["end"]), ZoneInfo(payload["timezone"]),
        )
    elif "interpretation" not in result:
        await db.rollback()
        result["interpretation"] = await interpret_snapshot(
            result["snapshot"], engine=payload.get("engine"),
            user_id=payload.get("user_id", "local-user"),
        )
    else:
        result["published"] = True
        return "completed"
    return "pending"


async def _checkpoint(
    db: AsyncSession, job_id: str, token: str, result: dict, *, status: str = "processing",
    error: str = "",
) -> bool:
    changed = await db.execute(
        update(Job).where(Job.id == job_id, Job.status == "processing", Job.message == token)
        .values(status=status, result_json=_json(result), error=error)
    )
    if changed.rowcount != 1:
        await db.rollback()
        return False
    await db.commit()
    return True


async def run_study_job_once() -> bool:
    claim = await _claim()
    if claim is None:
        return False
    job_id, token = claim
    try:
        async with SessionLocal() as db:
            job = await db.get(Job, job_id)
            if job is None or job.message != token:
                return True
            result, payload = job_result(job), json.loads(job.payload_json)
            kind = job.type
            async with asyncio.timeout(240):
                if kind == REPORT:
                    status = await _report_step(db, payload, result)
                else:
                    from app.exams.reviews import run_paper_review_job

                    status = await run_paper_review_job(db, job_id, token, payload, result)
                await _checkpoint(db, job_id, token, result, status=status)
    except asyncio.CancelledError:
        async with SessionLocal() as db:
            await db.execute(
                update(Job).where(Job.id == job_id, Job.status == "processing", Job.message == token)
                .values(status="pending")
            )
            await db.commit()
        raise
    except Exception:
        logger.exception("Study job %s failed", job_id)
        async with SessionLocal() as db:
            await db.execute(
                update(Job).where(Job.id == job_id, Job.status == "processing", Job.message == token)
                .values(status="failed", error="任务中断，可以重试。")
            )
            await db.commit()
    return True


async def study_job_loop() -> None:
    while True:
        try:
            if await run_study_job_once():
                continue
        except Exception:
            logger.exception("Failed to claim or release study job")
        await asyncio.sleep(1)
