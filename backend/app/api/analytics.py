import json
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Job
from app.db.session import get_db
from app.schemas.analytics import OverviewOut, WeeklyReportOut
from app.services.analytics import (
    build_overview,
    build_study_period,
    build_weekly_report,
    study_period,
)
from app.services.study_jobs import REPORT, enqueue_report, job_result, report_view, retry_job
from app.services.usage import build_usage_summary

router = APIRouter(prefix="/api/analytics", tags=["analytics"])


@router.get("/overview", response_model=OverviewOut)
async def overview(
    db: Annotated[AsyncSession, Depends(get_db)],
    user_id: str = "local-user",
) -> OverviewOut:
    return OverviewOut(**await build_overview(db, user_id))


@router.get("/weekly-report", response_model=WeeklyReportOut)
async def weekly_report(
    db: Annotated[AsyncSession, Depends(get_db)],
    user_id: str = "local-user",
) -> WeeklyReportOut:
    return WeeklyReportOut(**await build_weekly_report(db, user_id))


@router.get("/usage")
async def usage(
    db: Annotated[AsyncSession, Depends(get_db)],
    user_id: str = "local-user",
    days: int = 14,
) -> dict:
    return await build_usage_summary(db, user_id, days)


@router.get("/billing")
async def billing(
    db: Annotated[AsyncSession, Depends(get_db)],
    user_id: str = "local-user",
) -> dict:
    from app.services.usage import build_billing_overview

    return await build_billing_overview(db, user_id)


@router.get("/study-period")
async def study_period_metrics(
    db: Annotated[AsyncSession, Depends(get_db)],
    user_id: str = "local-user",
    days: int = 30,
    start: date | None = None,
    end: date | None = None,
    timezone: str = "Asia/Shanghai",
) -> dict:
    try:
        period = study_period(days, start, end, timezone)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return await build_study_period(db, user_id, *period)


async def _owned_report(db: AsyncSession, job_id: str, user_id: str) -> Job:
    job = await db.get(Job, job_id)
    if job is None or job.type != REPORT or json.loads(job.payload_json)["user_id"] != user_id:
        raise HTTPException(404, "找不到阶段报告。")
    return job


@router.post("/study-reports", status_code=202)
async def start_study_report(
    db: Annotated[AsyncSession, Depends(get_db)],
    user_id: str = "local-user",
    days: int = 30,
    start: date | None = None,
    end: date | None = None,
    timezone: str = "Asia/Shanghai",
) -> dict:
    try:
        first, last, zone = study_period(days, start, end, timezone)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return report_view(await enqueue_report(db, user_id, first, last, zone))


@router.get("/study-reports")
async def list_study_reports(
    db: Annotated[AsyncSession, Depends(get_db)], user_id: str = "local-user",
) -> list[dict]:
    jobs = (await db.scalars(select(Job).where(Job.type == REPORT).order_by(Job.created_at.desc()))).all()
    return [report_view(job) for job in jobs if json.loads(job.payload_json)["user_id"] == user_id][:20]


@router.get("/study-reports/{job_id}")
async def get_study_report(
    job_id: str, db: Annotated[AsyncSession, Depends(get_db)], user_id: str = "local-user",
) -> dict:
    return report_view(await _owned_report(db, job_id, user_id))


@router.post("/study-reports/{job_id}/retry")
async def retry_study_report(
    job_id: str, db: Annotated[AsyncSession, Depends(get_db)], user_id: str = "local-user",
) -> dict:
    job = await _owned_report(db, job_id, user_id)
    fallback = (job_result(job).get("interpretation") or {}).get("mode") == "statistics"
    await retry_job(db, job, fallback=fallback and job.status == "completed")
    return report_view(job)
