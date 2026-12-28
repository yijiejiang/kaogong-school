import asyncio
import logging
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import OperationalError

from app.api import (
    analytics,
    asr,
    chat,
    connect,
    exams,
    health,
    knowledge,
    materials,
    notifications,
    paper_grading,
    paper_sets,
    plan,
    questions,
    settings,
    users,
)
from app.config import DATA_DIR, UPLOAD_DIR, get_settings
from app.db.session import SessionLocal, init_db
from app.exams.bank import seed_question_bank
from app.exams.service import grading_recovery_loop, recover_grading_jobs
from app.knowledge.seed import seed_knowledge_tree
from app.rag.extraction import backfill_extracted_skill_sources
from app.services.job_recovery import (
    background_job_recovery_loop,
    recover_background_jobs,
)
from app.services.paper_grading import paper_recovery_loop, recover_paper_jobs
from app.services.question_context import audit_existing_contexts
from app.services.question_identity import backfill_question_pages
from app.services.scheduler import notification_loop
from app.services.study_jobs import study_job_loop

logging.basicConfig(level=logging.INFO)

logger = logging.getLogger(__name__)

# 部分扫描题本 PDF 的 xref 表不完整，MuPDF 复制页面时会逐条向控制台打印
# “cannot find object in xref” 并自动走修复路径；实际页面可正常读取。
# 这类底层噪声关闭即可，真正的异常仍会以 Python 异常/HTTP 错误返回。
try:
    import pymupdf

    pymupdf.TOOLS.mupdf_display_errors(False)
    pymupdf.TOOLS.mupdf_display_warnings(False)
except Exception as exc:  # noqa: BLE001 - 可选的提示降噪，不影响主流程
    logger.debug("MuPDF console noise suppression unavailable: %s", exc)

cfg = get_settings()


@asynccontextmanager
async def lifespan(app: FastAPI):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    await init_db()
    async with SessionLocal() as db:
        await seed_knowledge_tree(db)
        await seed_question_bank(db)
        if restored := await backfill_question_pages(db):
            logger.info("Recovered PDF page references for %d bank questions", restored)
        if pending := await audit_existing_contexts(db):
            logger.info("Flagged %d bank questions with missing context", pending)
        if migrated := await backfill_extracted_skill_sources(db):
            logger.info("Reclassified %d extracted skills with source", migrated)
    await recover_background_jobs()
    await recover_paper_jobs()
    await recover_grading_jobs()
    scheduler = (
        asyncio.create_task(notification_loop()) if cfg.enable_scheduler else None
    )
    study_worker = asyncio.create_task(study_job_loop())
    paper_worker = asyncio.create_task(paper_recovery_loop())
    grading_worker = asyncio.create_task(grading_recovery_loop())
    background_worker = asyncio.create_task(background_job_recovery_loop())
    try:
        yield
    finally:
        tasks = [
            task
            for task in (
                scheduler,
                study_worker,
                paper_worker,
                grading_worker,
                background_worker,
            )
            if task is not None
        ]
        for task in tasks:
            task.cancel()
        for task in tasks:
            with suppress(asyncio.CancelledError):
                await task


app = FastAPI(title="考公私塾 API", version="0.1.0", lifespan=lifespan)


@app.exception_handler(OperationalError)
async def handle_db_busy(_request: Request, exc: OperationalError) -> JSONResponse:
    """数据库被长时间占用时给出可读的提示。

    默认情况下这里会拖到前端超时，界面上只显示「Failed to fetch」，
    分不清是网络断了还是后端忙。
    """
    message = str(exc.orig or exc)
    if "locked" in message or "busy" in message:
        return JSONResponse(
            status_code=503,
            content={
                "detail": "数据库正忙（有大批量写入正在进行），请稍后重试。"
            },
        )
    logger.exception("database error", exc_info=exc)
    return JSONResponse(status_code=500, content={"detail": "数据库操作失败。"})


app.add_middleware(
    CORSMiddleware,
    allow_origins=cfg.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# KaTeX 等静态资源，供 iOS/浏览器的自包含演示页离线使用
app.mount(
    "/static",
    StaticFiles(directory=Path(__file__).parent / "static"),
    name="static",
)

app.include_router(health.router)
app.include_router(connect.router)
app.include_router(settings.router)
app.include_router(chat.router)
app.include_router(materials.router)
app.include_router(knowledge.router)
app.include_router(questions.router)
app.include_router(paper_grading.router)
app.include_router(paper_sets.router)
app.include_router(asr.router)
app.include_router(exams.router)
app.include_router(analytics.router)
app.include_router(plan.router)
app.include_router(notifications.router)
app.include_router(users.router)


@app.get("/")
async def index() -> dict:
    return {
        "name": "考公私塾 API",
        "docs": "/docs",
        "health": "/api/health",
        "mock_mode": cfg.mock_llm,
    }
