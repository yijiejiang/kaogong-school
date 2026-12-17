import asyncio
import json
import sys
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, update
from test_api import app

from app.config import get_settings
from app.db.models import Answer, Attempt, Exam, Job, Question, Skill, utcnow
from app.db.session import SessionLocal, init_db
from app.exams.bank import seed_question_bank
from app.knowledge.seed import seed_knowledge_tree
from app.services.study_jobs import LEASE, _checkpoint, _claim, job_result, run_study_job_once


def _events(response):
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]


def _answer_text(events):
    return "".join(event["text"] for event in events if event["type"] in {"message", "delta"})


@pytest.mark.asyncio
async def test_study_range_chat_report_resume_and_refresh(monkeypatch):
    await init_db()
    monkeypatch.setattr(get_settings(), "single_assistant", True)
    user = uuid.uuid4().hex
    at = datetime(2026, 6, 7, 16, 1, tzinfo=UTC)
    async with SessionLocal() as db:
        db.add_all([
            Exam(id=user, title="合成答卷"),
            Question(id=user, stem="合成题", subject="行测", module="资料分析"),
            Skill(id=user, name="合成占比技能", normalized_name=user, status="approved"),
        ])
        await db.commit()
        for suffix, stamp in (("a", at), ("b", at + timedelta(days=1)), ("p", at - timedelta(minutes=2))):
            db.add(Attempt(id=user + suffix, exam_id=user, user_id=user, status="graded",
                           started_at=stamp - timedelta(seconds=180), paused_seconds=60,
                           submitted_at=stamp, report_json=json.dumps({"marker": f"合成答卷-{suffix}"})))
        await db.commit()
        for suffix, response, score, correct, gradable in (
            ("a", '"B"', 3, True, True), ("b", "null", 0, False, True), ("p", '"A"', 0, False, False),
        ):
            db.add(Answer(id=user + suffix, attempt_id=user + suffix, question_id=user,
                          response_json=response, score=score, max_score=3, is_correct=correct,
                          feedback_json=json.dumps({"gradable": gradable, "type": "single"})))
        await db.commit()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        dates = {"user_id": user, "start": "2026-06-08", "end": "2026-06-09"}
        metrics = (await client.get("/api/analytics/study-period", params=dates)).json()
        assert metrics["current"]["attempts"] == 2
        assert metrics["current"]["objective_accuracy"] == 100
        assert metrics["current"]["score_rate"] == 50
        assert metrics["current"]["blank"] == 1 and metrics["current"]["active_seconds"] == 240
        assert metrics["previous"]["ungradable"] == 1

        async def chat(message, **kwargs):
            response = await client.post("/api/chat/stream", json={"user_id": user, "message": message, **kwargs})
            events = _events(response)
            assert events and not [event for event in events if event["type"] == "error"], response.text
            return events

        first = await chat("请解释这份答卷", attempt_id=user + "a")
        sid = first[0]["session_id"]
        assert "合成答卷-a" in _answer_text(first)
        assert "合成答卷-a" in _answer_text(await chat("继续分析这份答卷", session_id=sid))
        assert "找不到指定" in _answer_text(await chat("请看这份答卷", attempt_id="another-user-attempt"))
        skill_text = _answer_text(await chat(f"技能：{user}", session_id=sid))
        assert "合成占比技能" in skill_text
        assert "合成占比技能" in _answer_text(await chat("这个技能怎么用", session_id=sid))
        recent = await chat("分析近 30 天学情")
        assert any(event.get("name") == "get_study_period" for event in recent)
        assert json.loads(_answer_text(recent).split("\n", 1)[1]) == (
            await client.get("/api/analytics/study-period", params={"user_id": user})
        ).json()

        responses = await asyncio.gather(*(
            client.post("/api/analytics/study-reports", params=dates) for _ in range(6)
        ))
        assert all(response.status_code == 202 for response in responses)
        ids = {response.json()["id"] for response in responses}
        assert len(ids) == 1
        report_id = ids.pop()
        chat_report = await chat("生成 2026-06-08 至 2026-06-09 阶段报告")
        assert any(event.get("name") == "start_study_report" for event in chat_report)
        assert report_id in _answer_text(chat_report)
        assert await run_study_job_once()
        claim = await _claim()
        assert claim and claim[0] == report_id
        stale_token = claim[1]
        async with SessionLocal() as db:
            await db.execute(update(Job).where(Job.id == report_id).values(updated_at=utcnow() - LEASE - timedelta(seconds=1)))
            # A new grade changes live statistics while the original report is in progress.
            db.add(Attempt(id=user + "n", exam_id=user, user_id=user, status="graded", submitted_at=at))
            await db.commit()
        assert (await client.post("/api/analytics/study-reports", params=dates)).json()["id"] == report_id
        restarted = await asyncio.create_subprocess_exec(
            sys.executable, "-c",
            "import asyncio; from app.services.study_jobs import run_study_job_once; "
            "assert asyncio.run(run_study_job_once())",
            cwd=Path(__file__).resolve().parents[1],
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await asyncio.wait_for(restarted.communicate(), timeout=30)
        assert restarted.returncode == 0, stderr.decode()
        async with SessionLocal() as db:
            assert not await _checkpoint(db, report_id, stale_token, {"snapshot": "obsolete"})
        assert await run_study_job_once()
        path = f"/api/analytics/study-reports/{report_id}"
        report = (await client.get(path, params=dates)).json()
        assert report["status"] == "completed" and report["snapshot"] == metrics
        assert report["interpretation"]["mode"] == "statistics"
        assert (await client.get(path, params={"user_id": "other"})).status_code == 404
        for prefix in ("/api/jobs", "/api/questions/extract/jobs", "/api/knowledge/extract/jobs"):
            response = await client.get(f"{prefix}/{report_id}")
            assert response.status_code == 404 and "任务不存在" in response.text
        retried = (await client.post(path + "/retry", params=dates)).json()
        assert retried["snapshot"] == metrics and retried["interpretation"] is None
        assert await run_study_job_once()
        assert await run_study_job_once()

        refreshed = await asyncio.gather(*(
            client.post("/api/analytics/study-reports", params=dates) for _ in range(4)
        ))
        new_ids = {response.json()["id"] for response in refreshed}
        assert len(new_ids) == 1 and report_id not in new_ids
        new_id = new_ids.pop()
        assert await run_study_job_once()
        assert job_result(await _read_job(new_id))["snapshot"]["current"]["attempts"] == 3
        assert (await client.get(path, params=dates)).json()["snapshot"] == metrics
        assert await run_study_job_once()
        assert await run_study_job_once()

        legacy = await chat("请解释这份答卷", attempt_id=user + "a", continue_with="grader")
        assert any(event.get("name") == "get_latest_attempt_report" and event.get("author") == "grader"
                   for event in legacy)


async def _read_job(job_id):
    async with SessionLocal() as db:
        return await db.get(Job, job_id)


@pytest.mark.asyncio
async def test_chat_preference_is_on_by_default_and_changes_next_turn():
    await init_db()
    user, other = uuid.uuid4().hex, uuid.uuid4().hex
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        async def chat(**kwargs):
            response = await client.post("/api/chat/stream", json={
                "user_id": user, "message": "分析近 30 天学情", **kwargs,
            })
            events = _events(response)
            assert events[-1]["type"] == "done"
            assert not any(event["type"] == "error" for event in events)
            return events

        assert (await client.get("/api/settings", params={"user_id": user})).json()["chat"] == {
            "single_assistant": True,
        }
        first = await chat()
        assert any(event.get("name") == "get_study_period" for event in first)
        sid = first[-1]["session_id"]
        for enabled, tool in ((False, "get_study_snapshot"), (True, "get_study_period")):
            saved = await client.patch("/api/settings/chat", params={"user_id": user}, json={
                "single_assistant": enabled,
            })
            assert saved.json() == {"single_assistant": enabled}
            bundle = (await client.get("/api/settings", params={"user_id": user})).json()
            assert bundle["chat"] == saved.json()
            other_bundle = (await client.get("/api/settings", params={"user_id": other})).json()
            assert other_bundle["chat"]["single_assistant"] is True
            assert any(event.get("name") == tool for event in await chat(session_id=sid))


@pytest.mark.asyncio
async def test_assistant_exam_card_concurrent_idempotency(monkeypatch):
    await init_db()
    monkeypatch.setattr(get_settings(), "single_assistant", True)
    monkeypatch.setattr(get_settings(), "assistant_exam_writes", True)
    async with SessionLocal() as db:
        await seed_knowledge_tree(db)
        await seed_question_bank(db)
    user = uuid.uuid4().hex
    payload = {"user_id": user, "message": "请在题库组卷", "request_id": uuid.uuid4().hex}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        responses = await asyncio.gather(*(client.post("/api/chat/stream", json=payload) for _ in range(3)))
        cards = []
        for response in responses:
            events = _events(response)
            assert not [event for event in events if event["type"] == "error"], response.text
            card, = [event["component"] for event in events if event["type"] == "ui"]
            cards.append(card)
        assert cards[0] == cards[1] == cards[2]
        sid = _events(responses[0])[0]["session_id"]
        old_payload = {"user_id": user, "session_id": sid, "message": payload["message"]}
        old_cards = []
        for _ in range(2):
            same_text = await client.post("/api/chat/stream", json=old_payload)
            card, = [event["component"] for event in _events(same_text) if event["type"] == "ui"]
            old_cards.append(card["exam_id"])
        assert len({cards[0]["exam_id"], *old_cards}) == 3
        async with SessionLocal() as db:
            assert await db.scalar(select(Exam.id).where(Exam.id == cards[0]["exam_id"]))


@pytest.mark.asyncio
async def test_harness_report_uses_aggregates_and_preserves_statistics_on_failure(monkeypatch):
    from app.schemas.settings import LlmSettings
    from app.services import study_jobs

    await init_db()
    monkeypatch.setattr(get_settings(), "mock_llm", False)
    monkeypatch.setattr(get_settings(), "study_report_engine", "dsh")

    async def load_settings(_db):
        return LlmSettings(deepseek_api_key="test-credential")

    sample = {
        "current": {"attempts": 2, "attempt_evidence": [{"title": "private"}]},
        "previous": {"attempts": 1, "mistake_evidence": [{"answer_id": "private"}]},
    }

    async def run_harness(snapshot, **_config):
        assert snapshot == {"current": {"attempts": 2}, "previous": {"attempts": 1}}
        return "先复习资料分析。"

    monkeypatch.setattr(study_jobs, "load_llm_settings", load_settings)
    monkeypatch.setattr(study_jobs, "run_harness_report", run_harness)
    async with SessionLocal() as db:
        result = {"snapshot": sample}
        assert await study_jobs._report_step(db, {"engine": "dsh"}, result) == "pending"
        assert result["interpretation"] == {"mode": "dsh", "text": "先复习资料分析。"}
        assert result["snapshot"] == sample

        async def timeout(*_args, **_kwargs):
            raise TimeoutError

        monkeypatch.setattr(study_jobs, "run_harness_report", timeout)
        result = {"snapshot": sample}
        assert await study_jobs._report_step(db, {"engine": "dsh"}, result) == "pending"
        assert result["interpretation"]["mode"] == "statistics"
        assert result["snapshot"] == sample
