import asyncio
import time
import uuid

from fastapi.testclient import TestClient

from app.db.models import Attempt, utcnow
from app.db.session import SessionLocal
from app.exams import grading as grading_module
from app.exams import service as exam_service
from app.main import app


def _create_attempt(client: TestClient, user_id: str) -> tuple[dict, dict]:
    exam = client.post(
        "/api/exams/generate",
        json={
            "subject": "行测",
            "module": "资料分析",
            "question_count": 4,
            "duration_minutes": 10,
            "difficulty": "medium",
        },
    ).json()
    start = client.post(
        f"/api/exams/{exam['id']}/start", params={"user_id": user_id}
    ).json()
    return exam, start


def _answers(start: dict) -> list[dict]:
    return [
        {"question_id": item["id"], "response": "A"}
        for item in start["exam"]["questions"]
    ]


def _wait_report(client: TestClient, attempt_id: str, timeout: float = 15.0) -> dict:
    deadline = time.time() + timeout
    last: dict = {}
    while time.time() < deadline:
        last = client.get(f"/api/attempts/{attempt_id}/report").json()
        if last.get("status") in {"graded", "failed"}:
            return last
        time.sleep(0.05)
    raise AssertionError(last)


async def _drain_grading_tasks() -> None:
    while True:
        tasks = [
            task
            for task in list(exam_service._grading_tasks.values())
            if not task.done()
        ]
        if not tasks:
            return
        await asyncio.gather(*tasks, return_exceptions=True)


def test_exam_grading_retries_transient_failure(monkeypatch) -> None:
    real_grade = grading_module.grade_attempt
    calls = {"n": 0}

    async def flaky_grade(db, attempt, exam, rows, answers, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise ConnectionError("network temporarily unavailable")
        return await real_grade(db, attempt, exam, rows, answers, **kwargs)

    monkeypatch.setattr(exam_service, "grade_attempt", flaky_grade)
    monkeypatch.setattr(exam_service, "GRADING_RETRY_DELAYS", (0.0,))
    user = f"pytest-grade-retry-{uuid.uuid4().hex[:8]}"
    with TestClient(app) as client:
        exam, start = _create_attempt(client, user)
        submit = client.post(
            f"/api/attempts/{start['attempt_id']}/submit",
            json={"answers": _answers(start)},
        )
        assert submit.status_code == 200
        report = _wait_report(client, start["attempt_id"])
        assert report["status"] == "graded", report
        assert calls["n"] == 2
        assert client.get(f"/api/exams/{exam['id']}").status_code == 200


def test_recover_grading_jobs_resumes_interrupted_attempt() -> None:
    user = f"pytest-grade-recover-{uuid.uuid4().hex[:8]}"
    with TestClient(app) as client:
        _, start = _create_attempt(client, user)
        saved = client.post(
            f"/api/attempts/{start['attempt_id']}/answers",
            json={"answers": _answers(start)},
        )
        assert saved.status_code == 200
    attempt_id = start["attempt_id"]

    async def scenario():
        async with SessionLocal() as db:
            attempt = await db.get(Attempt, attempt_id)
            attempt.status = "grading"
            attempt.submitted_at = utcnow()
            attempt.grading_attempts = 1
            attempt.grading_error_kind = ""
            await db.commit()
        resumed = await exam_service.recover_grading_jobs()
        assert resumed >= 1
        await _drain_grading_tasks()
        async with SessionLocal() as db:
            attempt = await db.get(Attempt, attempt_id)
            assert attempt is not None
            assert attempt.status == "graded"
            assert attempt.grading_attempts == 2
            assert attempt.report_json and attempt.report_json != "{}"

    asyncio.run(scenario())


def test_failed_grading_can_be_retried_via_api(monkeypatch) -> None:
    real_grade = grading_module.grade_attempt

    async def broken_grade(*args, **kwargs):
        raise ValueError("bad grading fixture")

    monkeypatch.setattr(exam_service, "grade_attempt", broken_grade)
    monkeypatch.setattr(exam_service, "GRADING_RETRY_DELAYS", (0.0,))
    monkeypatch.setattr(exam_service, "GRADING_AUTO_RETRY_DELAYS", (0.0,))
    user = f"pytest-grade-failed-{uuid.uuid4().hex[:8]}"
    with TestClient(app) as client:
        _, start = _create_attempt(client, user)
        submit = client.post(
            f"/api/attempts/{start['attempt_id']}/submit",
            json={"answers": _answers(start)},
        )
        assert submit.status_code == 200
        report = _wait_report(client, start["attempt_id"])
        assert report["status"] == "failed", report
        assert "bad grading fixture" in report["message"]

        monkeypatch.setattr(exam_service, "grade_attempt", real_grade)
        retried = client.post(
            f"/api/attempts/{start['attempt_id']}/grade"
        )
        assert retried.status_code == 200
        assert retried.json()["status"] == "grading"
        report = _wait_report(client, start["attempt_id"])
        assert report["status"] == "graded", report
