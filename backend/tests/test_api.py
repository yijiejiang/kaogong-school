import json
import os
import tempfile
import time
from pathlib import Path

import pytest

# 每次运行前清掉上一次留下的库。否则本地反复跑会积累数据，而 CI 是全新库，
# 两边结果不一致——曾经因此出现「本地通过、CI 失败」。
TEST_DB = Path(tempfile.gettempdir()) / "kaogong_pytest.db"
for _suffix in ("", "-wal", "-shm"):
    Path(f"{TEST_DB}{_suffix}").unlink(missing_ok=True)
os.environ["MOCK_LLM"] = "1"
os.environ["ENABLE_SCHEDULER"] = "0"
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{TEST_DB}"

from fastapi.testclient import TestClient

from app.main import app


def _wait_until_ready(client: TestClient, material_id: str) -> dict:
    target: dict = {}
    for _ in range(150):
        materials = client.get("/api/materials").json()
        target = next(
            (item for item in materials if item["id"] == material_id), {}
        )
        if target.get("status") in {"ready", "failed"}:
            return target
        time.sleep(0.2)
    return target


import contextlib


@contextlib.contextmanager
def _auto_extraction():
    """临时开启入库自动抽取，供依赖它的用例使用。"""
    from app.config import get_settings

    settings = get_settings()
    previous = settings.enable_knowledge_extraction
    settings.enable_knowledge_extraction = True
    try:
        yield
    finally:
        settings.enable_knowledge_extraction = previous


def _seed_sample(client: TestClient) -> dict:
    response = client.post("/api/materials/seed-sample")
    assert response.status_code == 200
    material = response.json()
    ready = _wait_until_ready(client, material["id"])
    assert ready.get("status") == "ready", ready
    assert ready.get("chunk_count", 0) > 0
    return ready


def _answer_text(body: str) -> str:
    parts: list[str] = []
    for line in body.splitlines():
        if not line.startswith("data: "):
            continue
        try:
            event = json.loads(line[6:])
        except json.JSONDecodeError:
            continue
        if event.get("type") in {"delta", "message"}:
            parts.append(str(event.get("text", "")))
    return "".join(parts)


def test_health() -> None:
    with TestClient(app) as client:
        response = client.get("/api/health")
        assert response.status_code == 200
        assert response.json()["status"] == "ok"


def test_settings_exposes_mock_mode() -> None:
    with TestClient(app) as client:
        response = client.get("/api/settings")
        assert response.status_code == 200
        body = response.json()
        assert body["server"]["mock_mode"] is True
        assert body["server"]["llm_configured"] is True


def test_chat_transfers_to_supervisor() -> None:
    with TestClient(app) as client:
        with client.stream(
            "POST",
            "/api/chat/stream",
            json={
                "message": "我最近学情怎么样？",
                "user_id": "pytest-user",
                "assistant_mode": "legacy",
            },
        ) as response:
            body = "\n".join(response.iter_lines())

        assert response.status_code == 200
        assert '"type": "transfer"' in body
        assert '"to": "supervisor"' in body
        assert '"type": "done"' in body


def test_chat_harness_is_opt_in_and_persists_reply(monkeypatch) -> None:
    from app.api import chat
    from app.db.models import Attempt, Exam, Job, Material, MaterialPdfPage, PaperSet
    from app.db.session import SessionLocal
    from app.services.deepseek_harness_runner import HarnessReply
    from app.services.dsh_llm import DshLlmConfig

    inputs = []

    async def run_harness(message, history, **kwargs):
        inputs.append((message, history, kwargs["context"], kwargs["selection"]))
        return HarnessReply("先核对答案册页码。", [{
            "call_id": "call-1", "name": "list_materials", "detail": "{}",
            "status": "done", "summary": "ok",
        }])

    async def seed_context():
        async with SessionLocal() as db:
            db.add(Material(
                id="harness-fixture", title="测试用图表题本", status="ready", chunk_count=28,
                pdf_mode="vision", ocr_engine="deepseek", file_path="/private/fixture.pdf",
            ))
            db.add(Exam(id="harness-exam", title="应隔离的答卷"))
            await db.flush()
            db.add_all([
                Job(type="ingest", id="harness-job", status="failed", progress=0.5,
                    payload_json='{"material_id":"harness-fixture"}',
                    error="Request bodies must be at most 64 MiB. key=fixtures-secret"),
                PaperSet(id="harness-paper", material_id="harness-fixture",
                         title="练习题 24 套", expected_count=20, question_count=20,
                         answer_count=2, answer_json='{"3":"A"}',
                         answer_issues_json='{"1":{"reason":"missing"},"2":{"reason":"missing"}}'),
                Attempt(id="harness-foreign-attempt", exam_id="harness-exam", user_id="other-user"),
                MaterialPdfPage(material_id="harness-fixture", page=3, status="ready",
                                index_text="第三页的合成资料。"),
            ])
            await db.commit()

    async def remove_context():
        from sqlalchemy import delete

        async with SessionLocal() as db:
            for model, key in (
                (Job, "harness-job"), (PaperSet, "harness-paper"),
                (Attempt, "harness-foreign-attempt"), (Exam, "harness-exam"),
            ):
                await db.execute(delete(model).where(model.id == key))
            await db.execute(delete(MaterialPdfPage).where(
                MaterialPdfPage.material_id == "harness-fixture",
            ))
            await db.execute(delete(Material).where(Material.id == "harness-fixture"))
            await db.commit()

    monkeypatch.setattr(chat, "run_harness_chat", run_harness)
    monkeypatch.setattr(chat, "resolve_dsh_llm", lambda llm: DshLlmConfig(
        provider="deepseek-official", model="deepseek-flash",
        api_base="https://deepseek.invalid", api_key="test-key",
    ))

    with TestClient(app) as client, contextlib.ExitStack() as cleanup:
        client.portal.call(seed_context)
        cleanup.callback(client.portal.call, remove_context)
        url = "/api/chat/stream"
        user_id = "pytest-harness-chat"
        first = client.post(url, json={
            "message": "我最近学情怎么样？", "assistant_mode": "legacy", "user_id": user_id,
        })
        assert first.status_code == 200
        session_event = next(line for line in first.text.splitlines() if line.startswith("data: "))
        session_id = json.loads(session_event[6:])["session_id"]
        message = "请看第 3 页，上面的问题还有什么排查办法？"
        second = client.post(url, json={
            "assistant_mode": "dsh", "user_id": user_id,
            "session_id": session_id, "message": message,
            "page": "library", "material_id": "harness-fixture",
            "attempt_id": "harness-foreign-attempt",
        })
        assert _answer_text(second.text) == "先核对答案册页码。"
        assert '"type": "tool_call"' in second.text
        assert '"name": "list_materials"' in second.text
        assert inputs[0][0] == message
        assert {"role": "user", "content": "我最近学情怎么样？"} in inputs[0][1]
        assert inputs[0][3]["material_id"] == "harness-fixture"
        evidence = inputs[0][2]
        source = evidence["selected_material"]
        assert source["chunk_count"] == 28
        assert source["pdf_mode"] == "vision"
        assert source["ocr_engine"] == "deepseek"
        assert evidence["requested_pdf_page"]["text"] == "第三页的合成资料。"
        assert source["latest_ingestion"]["error_category"] == "请求过大"
        assert source["paper_sets"][0]["answers_to_review"] == [1, 2]
        assert evidence["selected_attempt"] == {"status": "unavailable"}
        assert "fixture.pdf" not in str(evidence)
        assert "fixtures-secret" not in str(evidence)
        assert "'3': 'A'" not in str(evidence)

        messages = client.get(f"/api/chat/sessions/{session_id}/messages", params={
            "user_id": user_id,
        }).json()["messages"]
        assert messages[-2]["content"] == message
        assert messages[-1]["author"] == "deepseek_harness"
        assert messages[-1]["content"] == "先核对答案册页码。"

        third = client.post(url, json={
            "user_id": user_id, "session_id": session_id,
            "message": "我最近学情怎么样？",
        })
        assert _answer_text(third.text)
        assert '"type": "error"' not in third.text
        assert len(inputs) == 1


def test_session_pin_and_archive() -> None:
    user = "pytest-flags"
    session_id = "sess-flags-1"
    with TestClient(app) as client:
        with client.stream(
            "POST",
            "/api/chat/stream",
            json={"message": "你好", "user_id": user, "session_id": session_id},
        ) as response:
            assert response.status_code == 200
            list(response.iter_lines())

        sessions = client.get(
            "/api/chat/sessions", params={"user_id": user}
        ).json()
        assert len(sessions) == 1
        assert sessions[0]["pinned"] is False
        assert sessions[0]["archived"] is False

        pinned = client.patch(
            f"/api/chat/sessions/{session_id}",
            params={"user_id": user},
            json={"pinned": True},
        )
        assert pinned.status_code == 200
        assert pinned.json()["pinned"] is True
        sessions = client.get(
            "/api/chat/sessions", params={"user_id": user}
        ).json()
        assert sessions[0]["pinned"] is True

        renamed = client.patch(
            f"/api/chat/sessions/{session_id}",
            params={"user_id": user},
            json={"title": "  我的专项复习  "},
        )
        assert renamed.status_code == 200
        assert renamed.json()["title"] == "我的专项复习"
        assert renamed.json()["pinned"] is True
        sessions = client.get(
            "/api/chat/sessions", params={"user_id": user}
        ).json()
        assert sessions[0]["title"] == "我的专项复习"

        cleared = client.patch(
            f"/api/chat/sessions/{session_id}",
            params={"user_id": user},
            json={"title": "   "},
        )
        assert cleared.status_code == 200
        assert cleared.json()["title"] == "你好"
        sessions = client.get(
            "/api/chat/sessions", params={"user_id": user}
        ).json()
        assert sessions[0]["title"] == "你好"

        archived = client.patch(
            f"/api/chat/sessions/{session_id}",
            params={"user_id": user},
            json={"archived": True},
        )
        assert archived.status_code == 200
        assert archived.json()["archived"] is True
        assert archived.json()["pinned"] is False

        # 默认列表不返回归档会话
        assert (
            client.get("/api/chat/sessions", params={"user_id": user}).json()
            == []
        )
        archived_list = client.get(
            "/api/chat/sessions",
            params={"user_id": user, "include_archived": True},
        ).json()
        assert archived_list[0]["archived"] is True

        # 继续聊会自动取消归档
        with client.stream(
            "POST",
            "/api/chat/stream",
            json={
                "message": "再说一句",
                "user_id": user,
                "session_id": session_id,
            },
        ) as response:
            list(response.iter_lines())
        sessions = client.get(
            "/api/chat/sessions", params={"user_id": user}
        ).json()
        assert sessions[0]["archived"] is False


def test_asr_prefers_deepseek(tmp_path, monkeypatch) -> None:
    import asyncio

    from app.rag import asr
    from app.schemas.settings import LlmSettings
    from app.services.deepseek_tools import DeepSeekConfig

    async def fake_transcribe(config, path, filename=None):
        return "测试转写", 3.0

    monkeypatch.setattr(asr, "transcribe_audio", fake_transcribe)
    asr.drain_asr_seconds()
    audio = tmp_path / "voice.m4a"
    audio.write_bytes(b"fake-audio")
    result = asyncio.run(
        asr.transcribe_file(
            audio,
            LlmSettings(),
            filename="voice.m4a",
            deepseek=DeepSeekConfig(
                api_base="https://api.deepseek.com", api_key="k"
            ),
        )
    )
    assert result.provider == "deepseek"
    assert result.text == "测试转写"
    assert asr.drain_asr_seconds() == 3.0


def test_asr_status_reports_deepseek() -> None:
    from app.rag.asr import asr_status
    from app.schemas.settings import LlmSettings

    status = asr_status(LlmSettings(deepseek_api_key="k"))
    assert status["deepseek_configured"] is True
    assert status["ready"] is True


def test_ingest_sample_and_search() -> None:
    with TestClient(app) as client:
        material = _seed_sample(client)

        detail = client.get(f"/api/materials/{material['id']}").json()
        assert detail["chunks"]
        assert any(
            "xingce-ziliao-susuan" == chunk["knowledge_point_id"]
            for chunk in detail["chunks"]
        )
        assert any(chunk["tags"] for chunk in detail["chunks"])
        assert all(chunk["chunk_type"] for chunk in detail["chunks"])
        assert any(chunk["heading_path"] for chunk in detail["chunks"])
        assert any(chunk["labels"] for chunk in detail["chunks"])

        search = client.post(
            "/api/search", json={"query": "资料分析速算技巧", "top_k": 5}
        )
        assert search.status_code == 200
        body = search.json()
        assert body["results"]
        assert any("截位" in item["content"] for item in body["results"])
        assert any(card["kp_id"] == "xingce-ziliao-susuan" for card in body["cards"])
        assert all(item["chunk_type"] for item in body["results"])


def test_chat_knowledge_uses_library() -> None:
    with TestClient(app) as client:
        _seed_sample(client)

        with client.stream(
            "POST",
            "/api/chat/stream",
            json={
                "message": "资料分析速算技巧有哪些？",
                "user_id": "pytest-knowledge",
            },
        ) as response:
            body = "\n".join(response.iter_lines())

        answer = _answer_text(body)
        assert response.status_code == 200
        assert '"to": "tutor"' in body
        assert "速算" in answer or "截位" in answer
        assert "《" in answer


def _build_exam_answers(questions: list[dict]) -> list[dict]:
    short_answer = (
        "先看选项差距，分母截前三位，分子同比例截位，截位方向一致，"
        "选项差距小保留有效数字。增长率=(现期-基期)÷基期，"
        "基期=现期÷(1+增长率)，增长量=现期-基期。"
    )
    return [
        {
            "question_id": question["id"],
            "response": short_answer if question["type"] == "short" else "A",
        }
        for question in questions
    ]


def _generate_and_submit(
    client: TestClient, user_id: str, question_count: int = 30
) -> tuple[dict, dict]:
    response = client.post(
        "/api/exams/generate",
        json={
            "subject": "行测",
            "module": "资料分析",
            "question_count": question_count,
            "duration_minutes": 35 if question_count >= 20 else 10,
            "difficulty": "medium",
        },
    )
    assert response.status_code == 200
    exam = response.json()
    start = client.post(
        f"/api/exams/{exam['id']}/start", params={"user_id": user_id}
    )
    assert start.status_code == 200
    start_data = start.json()
    answers = _build_exam_answers(start_data["exam"]["questions"])
    submit = client.post(
        f"/api/attempts/{start_data['attempt_id']}/submit",
        json={"answers": answers},
    )
    assert submit.status_code == 200
    assert submit.json()["status"] == "grading"

    # 批改在后台跑，轮询报告接口等它完成
    attempt_id = start_data["attempt_id"]
    report: dict = {}
    for _ in range(300):
        data = client.get(f"/api/attempts/{attempt_id}/report").json()
        if data.get("status") == "graded":
            report = data
            break
        assert data.get("status") == "grading", data
        time.sleep(0.1)
    assert report, "grading should finish within 30s"
    return exam, report


def test_generate_exam_and_submit() -> None:
    with TestClient(app) as client:
        # 技能库是手动导入的，全新库（如 CI）里没有。缺了它题目关联不到技能，
        # skills / skill_changes 都会是空的，所以先确保技能包已装。
        if not client.get("/api/knowledge/skills", params={"limit": 1}).json():
            client.post(
                "/api/knowledge/skill-sources/import",
                json={"use_builtin": True, "source_key": "huasheng13"},
            )

        exam, report = _generate_and_submit(client, "pytest-p2", 30)

        assert exam["question_count"] == 30
        assert report["total_score"] == 100.0
        assert len(report["questions"]) == 30
        assert (
            sum(1 for item in report["questions"] if item["type"] == "short")
            == 2
        )
        assert report["mastery_changes"]
        assert report["error_book_added"] > 0
        assert any(
            item["type"] == "short" and item["score"] > 0
            for item in report["questions"]
        )
        assert any(
            item["variants"]
            for item in report["questions"]
            if not item["is_correct"]
        )
        assert any(item.get("skills") for item in report["questions"])
        assert report["skill_changes"]
        skill_map = client.get(
            "/api/knowledge/skill-map", params={"user_id": "pytest-p2"}
        ).json()
        assert any(
            item["attempts"] > 0
            for group in skill_map["subjects"]
            for item in group["skills"]
        )
        assert (
            client.get(f"/api/attempts/{report['attempt_id']}/report").status_code
            == 200
        )
        attempts = client.get(
            "/api/attempts", params={"user_id": "pytest-p2"}
        ).json()
        assert attempts
        assert attempts[0]["status"] == "graded"


def test_chat_examiner_generates_exam() -> None:
    with TestClient(app) as client:
        with client.stream(
            "POST",
            "/api/chat/stream",
            json={
                "message": "帮我出一套资料分析小卷",
                "user_id": "pytest-exam-chat",
            },
        ) as response:
            body = "\n".join(response.iter_lines())

        assert response.status_code == 200
        assert '"to": "examiner"' in body
        assert "exam_card" in body


def test_chat_grader_explains_latest_report() -> None:
    with TestClient(app) as client:
        _generate_and_submit(client, "pytest-grader", 6)

        with client.stream(
            "POST",
            "/api/chat/stream",
            json={
                "message": "帮我看看错题，举一反三",
                "user_id": "pytest-grader",
            },
        ) as response:
            body = "\n".join(response.iter_lines())

        answer = _answer_text(body)
        assert response.status_code == 200
        assert '"to": "grader"' in body
        assert "最近一次得分" in answer or "错题" in answer


def test_p3_analytics_and_plan() -> None:
    with TestClient(app) as client:
        _generate_and_submit(client, "pytest-p3", 30)

        overview = client.get(
            "/api/analytics/overview", params={"user_id": "pytest-p3"}
        )
        assert overview.status_code == 200
        data = overview.json()
        assert data["stats"]["graded_attempts"] >= 1
        assert data["stats"]["questions"] > 0
        assert data["mastery"]
        assert data["modules"]
        assert data["weak_points"]
        assert data["trend"]
        assert isinstance(data["alerts"], list)

        generated = client.post(
            "/api/plan/generate", params={"user_id": "pytest-p3"}, json={}
        )
        assert generated.status_code == 200
        plan = generated.json()
        assert plan["tasks"]
        assert len(plan["days"]) == 7
        assert plan["adherence"]["total"] > 0
        assert plan["goal"]

        week = client.get(
            "/api/plan/week", params={"user_id": "pytest-p3"}
        ).json()
        task = week["tasks"][0]
        toggled = client.patch(
            f"/api/plan/tasks/{task['id']}",
            params={"user_id": "pytest-p3"},
            json={"done": True},
        )
        assert toggled.status_code == 200
        assert toggled.json()["status"] == "done"

        week_after = client.get(
            "/api/plan/week", params={"user_id": "pytest-p3"}
        ).json()
        assert week_after["adherence"]["done"] >= 1

        report = client.get(
            "/api/analytics/weekly-report", params={"user_id": "pytest-p3"}
        )
        assert report.status_code == 200
        report_data = report.json()
        assert "本周" in report_data["summary"]
        assert report_data["plan_total"] > 0


def test_chat_supervisor_generates_plan() -> None:
    with TestClient(app) as client:
        with client.stream(
            "POST",
            "/api/chat/stream",
            json={
                "message": "帮我安排本周计划",
                "user_id": "pytest-p3-chat",
            },
        ) as response:
            body = "\n".join(response.iter_lines())

        answer = _answer_text(body)
        assert response.status_code == 200
        assert '"to": "supervisor"' in body
        assert "本周计划已生成" in answer or "今天" in answer


def test_image_ocr_ingestion() -> None:
    pytest.importorskip("PIL")
    from PIL import Image, ImageDraw, ImageFont

    try:
        font = ImageFont.truetype(
            "/System/Library/Fonts/STHeiti Medium.ttc", 56
        )
    except OSError:
        pytest.skip("macOS Chinese font is not available")

    image = Image.new("RGB", (760, 180), "white")
    draw = ImageDraw.Draw(image)
    draw.text((30, 60), "OCR TEST", font=font, fill="black")
    image_path = Path(tempfile.gettempdir()) / "kaogong_ocr_test.png"
    image.save(image_path)

    with TestClient(app) as client:
        with image_path.open("rb") as handle:
            response = client.post(
                "/api/materials/upload",
                files={"file": ("ocr_test.png", handle, "image/png")},
            )
        assert response.status_code == 200
        material = response.json()
        assert material["kind"] == "image"

        ready = _wait_until_ready(client, material["id"])
        assert ready.get("status") == "ready", ready
        assert ready.get("chunk_count", 0) > 0

        detail = client.get(f"/api/materials/{material['id']}").json()
        text = " ".join(chunk["content"] for chunk in detail["chunks"]).upper()
        assert "OCR" in text


def test_material_page_image_endpoint(tmp_path) -> None:
    import pymupdf

    pdf = tmp_path / "figure_page.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text(
        (72, 72),
        "Figure reasoning question: choose the correct shape from the options.",
    )
    doc.save(pdf)
    doc.close()

    with TestClient(app) as client:
        with pdf.open("rb") as handle:
            response = client.post(
                "/api/materials/upload",
                files={"file": ("figure_page.pdf", handle, "application/pdf")},
            )
        assert response.status_code == 200
        material = response.json()
        ready = _wait_until_ready(client, material["id"])
        assert ready.get("status") == "ready", ready

        detail = client.get(f"/api/materials/{material['id']}").json()
        assert detail["chunks"]
        chunk = detail["chunks"][0]
        assert chunk["page"] == 1
        url = chunk["page_image_url"]
        assert url.endswith("/page-images/1")

        image = client.get(url)
        assert image.status_code == 200
        assert image.headers["content-type"] == "image/png"
        assert image.content[:8] == b"\x89PNG\r\n\x1a\n"


def test_material_figure_extraction(tmp_path) -> None:
    import pymupdf
    from PIL import Image, ImageDraw

    figure = tmp_path / "figure.png"
    image = Image.new("RGB", (400, 300), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((20, 20, 380, 280), outline="black", width=4)
    draw.ellipse((120, 80, 280, 220), outline="black", width=4)
    image.save(figure)

    pdf = tmp_path / "figure_page.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text(
        (72, 60), "Choose the correct shape from the options below."
    )
    page.insert_image(pymupdf.Rect(72, 90, 312, 270), filename=str(figure))
    doc.save(pdf)
    doc.close()

    with TestClient(app) as client:
        with pdf.open("rb") as handle:
            response = client.post(
                "/api/materials/upload",
                files={"file": ("figure_page.pdf", handle, "application/pdf")},
            )
        assert response.status_code == 200
        material = response.json()
        ready = _wait_until_ready(client, material["id"])
        assert ready.get("status") == "ready", ready

        detail = client.get(f"/api/materials/{material['id']}").json()
        chunk = detail["chunks"][0]
        assert chunk["figure_urls"], chunk
        figure_response = client.get(chunk["figure_urls"][0])
        assert figure_response.status_code == 200
        assert figure_response.content[:8] == b"\x89PNG\r\n\x1a\n"


def test_video_helpers() -> None:
    from app.rag.video import clean_subtitles, is_video_url

    assert is_video_url("https://www.bilibili.com/video/BV1xx411c7mD")
    assert is_video_url("https://youtu.be/abc")
    assert not is_video_url("https://example.com/article")
    assert "资料分析" in clean_subtitles(
        "WEBVTT\n\n00:00:01.000 --> 00:00:03.000\n<v>资料分析</v>\n"
    )


def test_notifications_flow() -> None:
    import uuid

    user_id = f"pytest-p4-{uuid.uuid4().hex[:8]}"
    with TestClient(app) as client:
        run = client.post(
            "/api/notifications/run", params={"user_id": user_id}
        )
        assert run.status_code == 200

        listing = client.get(
            "/api/notifications", params={"user_id": user_id}
        ).json()
        assert listing["items"]
        assert listing["unread"] >= 1

        first = listing["items"][0]
        marked = client.patch(
            f"/api/notifications/{first['id']}/read",
            params={"user_id": user_id},
        )
        assert marked.status_code == 200
        assert marked.json()["read"] is True

        after = client.get(
            "/api/notifications", params={"user_id": user_id}
        ).json()
        assert after["unread"] <= listing["unread"]

        all_read = client.post(
            "/api/notifications/read-all", params={"user_id": user_id}
        )
        assert all_read.status_code == 200

        final = client.get(
            "/api/notifications", params={"user_id": user_id}
        ).json()
        assert final["unread"] == 0


@pytest.mark.parametrize(
    ("subject", "module"),
    [
        ("行测", "言语理解与表达"),
        ("行测", "数量关系"),
        ("行测", "判断推理"),
        ("行测", "常识判断"),
        ("申论", "归纳概括"),
    ],
)
def test_multi_module_exam_generation(subject: str, module: str) -> None:
    with TestClient(app) as client:
        response = client.post(
            "/api/exams/generate",
            json={
                "subject": subject,
                "module": module,
                "question_count": 5,
                "duration_minutes": 10,
                "difficulty": "medium",
            },
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["question_count"] >= 1
        assert body["module"] == module

        take = client.get(f"/api/exams/{body['id']}").json()
        assert take["questions"]
        assert all(
            item["knowledge_point_id"] for item in take["questions"]
        )


def test_ai_question_falls_back_in_mock_mode() -> None:
    with TestClient(app) as client:
        response = client.post(
            "/api/exams/generate",
            json={
                "subject": "行测",
                "module": "资料分析",
                "question_count": 6,
                "duration_minutes": 10,
                "difficulty": "medium",
                "ai_count": 3,
                "user_id": "pytest-ai",
            },
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["ai_generated"] == 0
        assert "回退" in body["warning"] or "演示" in body["warning"]


def test_asr_status_and_validation() -> None:
    with TestClient(app) as client:
        status = client.get("/api/asr/status")
        assert status.status_code == 200
        body = status.json()
        assert "ready" in body
        assert "model" in body

        response = client.post(
            "/api/asr/transcribe",
            files={"file": ("note.txt", b"hello", "text/plain")},
        )
        assert response.status_code == 400


def test_usage_summary_shape() -> None:
    with TestClient(app) as client:
        response = client.get(
            "/api/analytics/usage",
            params={"user_id": "pytest-usage", "days": 7},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["days"] == 7
        assert len(body["daily"]) == 7
        assert "total_tokens" in body["totals"]
        assert isinstance(body["by_role"], list)


def test_usage_aggregation() -> None:
    import sqlite3
    import uuid
    from datetime import UTC, datetime

    user_id = f"pytest-usage-{uuid.uuid4().hex[:6]}"
    now = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S.%f")
    with TestClient(app) as client:
        connection = sqlite3.connect(TEST_DB, timeout=30)
        connection.execute(
            "INSERT INTO llm_usage (id, user_id, session_id, role, model, "
            "provider, service, units, billing_mode, note, "
            "prompt_tokens, completion_tokens, total_tokens, cost, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                uuid.uuid4().hex,
                user_id,
                "s_test",
                "counselor",
                "test-model",
                "",
                "llm",
                0.0,
                "payg",
                "",
                100,
                50,
                150,
                0.25,
                now,
            ),
        )
        connection.commit()
        connection.close()

        body = client.get(
            "/api/analytics/usage", params={"user_id": user_id, "days": 7}
        ).json()
        assert body["totals"]["requests"] == 1
        assert body["totals"]["total_tokens"] == 150
        assert body["by_role"][0]["role_label"] == "辅导员"
        assert body["daily"][-1]["total_tokens"] == 150


def test_ai_question_parsing_helpers() -> None:
    from app.exams.ai_generator import (
        _extract_questions,
        _normalize_question,
    )

    raw = _extract_questions(
        '```json\n{"questions": [{"stem": "1+1=?", '
        '"options": [{"key": "A", "text": "1"}, {"key": "B", "text": "2"}, '
        '{"key": "C", "text": "3"}, {"key": "D", "text": "4"}], '
        '"answer": "B", "source_index": 1, '
        '"knowledge_point_id": "xingce-shuliang-yunsuan"}]}\n```'
    )
    assert len(raw) == 1

    normalized = _normalize_question(
        raw[0],
        subject="行测",
        module="数量关系",
        kp_options=[
            {"id": "xingce-shuliang-yunsuan", "name": "数学运算"}
        ],
        difficulty="medium",
        index=0,
        sources=[
            {
                "title": "测试题库",
                "url": "https://example.com/q",
                "date": "",
                "content": "1+1=? A.1 B.2 C.3 D.4 答案：B",
            }
        ],
    )
    assert normalized is not None
    assert normalized["answer_json"] == '{"value": "B"}'
    assert normalized["source"] == "web"

    tolerant = _extract_questions(
        "下面是题目：\n```json\n"
        '{"questions": [{"stem": "1+1=?", '
        '"options": [{"key": "A", "text": "1"}, {"key": "B", "text": "2"}, '
        '{"key": "C", "text": "3"}, {"key": "D", "text": "4"},], '
        '"answer": "B", "source_index": 1, '
        '"knowledge_point_id": "xingce-shuliang-yunsuan"}]}\n'
        "```\n希望有帮助。"
    )
    assert len(tolerant) == 1
    assert tolerant[0]["stem"] == "1+1=?"

    from app.exams.ai_generator import AiGenerationError

    try:
        _extract_questions('[{"key": "A", "text": "1"}]')
    except AiGenerationError:
        pass
    else:
        raise AssertionError("option arrays must not be treated as questions")


def test_question_manual_crop() -> None:
    import asyncio

    from PIL import Image

    from app.config import UPLOAD_DIR
    from app.db.models import Question
    from app.db.session import SessionLocal

    page_rel = "q-crop-test/page.png"
    page_path = UPLOAD_DIR / page_rel
    page_path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (200, 300), "white").save(page_path)

    async def seed() -> None:
        async with SessionLocal() as db:
            db.add(
                Question(
                    id="q-crop-test",
                    type="single",
                    subject="行测",
                    module="判断推理",
                    stem="裁剪测试题",
                    options_json=json.dumps(
                        [
                            {"key": "A", "text": "甲"},
                            {"key": "B", "text": "乙"},
                            {"key": "C", "text": "丙"},
                            {"key": "D", "text": "丁"},
                        ],
                        ensure_ascii=False,
                    ),
                    answer_json=json.dumps({"value": "A"}),
                    image_page_path=page_rel,
                    source_page=1,
                    quality_status="approved",
                )
            )
            await db.commit()

    with TestClient(app) as client:
        asyncio.run(seed())
        listed = client.get("/api/questions", params={"limit": 300}).json()
        target = next(item for item in listed if item["id"] == "q-crop-test")
        assert target["page_image_url"].endswith("/page-image")
        assert client.get(target["page_image_url"]).status_code == 200

        cropped = client.post(
            "/api/questions/q-crop-test/crop",
            json={"bbox": [0.1, 0.2, 0.8, 0.7]},
        )
        assert cropped.status_code == 200
        body = cropped.json()
        assert body["crop_bbox"] == [0.1, 0.2, 0.8, 0.7]
        assert body["image_url"].split("?")[0].endswith("/image")
        assert "?v=" in body["image_url"]
        image_response = client.get(body["image_url"])
        assert image_response.status_code == 200
        assert "immutable" in image_response.headers.get("cache-control", "")

        bad = client.post(
            "/api/questions/q-crop-test/crop",
            json={"bbox": [0.1, 0.1, 0.1, 0.1]},
        )
        assert bad.status_code == 400

    async def cleanup() -> None:
        async with SessionLocal() as db:
            row = await db.get(Question, "q-crop-test")
            if row is not None:
                await db.delete(row)
                await db.commit()

    asyncio.run(cleanup())
    page_path.unlink(missing_ok=True)
    (UPLOAD_DIR / "questions" / "q-crop-test.jpg").unlink(missing_ok=True)


def test_vision_bbox_expands_to_include_options() -> None:
    from app.services.vision_questions import _expand_bboxes

    items = [
        {"bbox": [0.1, 0.32, 0.8, 0.57]},
        {"bbox": [0.1, 0.63, 0.8, 0.9]},
    ]
    _expand_bboxes(items)
    assert items[0]["bbox"][0] == 0.01
    assert items[0]["bbox"][2] == 0.99
    assert items[0]["bbox"][3] >= 0.62
    assert items[1]["bbox"][3] >= 0.95


def test_vision_question_cleans_stem_and_uses_answer_key() -> None:
    from app.db.models import Material
    from app.services.vision_questions import _normalize_question

    material = Material(
        id="m-test",
        title="【四海】图形推理讲义",
        subject="行测",
        module="判断推理",
    )
    item = _normalize_question(
        {
            "number": "案例 1.2.1",
            "stem": (
                "纯中心对称 ⇨ 对称方式\n"
                "（2023 国考）从所给的四个选项中，选择最合适的一个填入问号处。"
            ),
            "options": [
                {"key": "A", "text": "见图"},
                {"key": "B", "text": "见图"},
                {"key": "C", "text": "见图"},
                {"key": "D", "text": "见图"},
            ],
            "answer": "",
            "confidence": 0.9,
            "bbox": [0.1, 0.2, 0.9, 0.8],
        },
        material=material,
        page=9,
        kp_id="xingce-panduan-tuxing",
        kp_name="图形推理",
        tags=["图形推理"],
        answer_map={"1.2.1": "C"},
    )
    assert item is not None
    assert item["answer_json"] == '{"value": "C"}'
    assert item["quality_status"] == "approved"
    assert item["stem"].startswith("（2023 国考）")
    assert "纯中心对称" not in item["stem"]
    assert "案例" not in item["stem"]


def test_vision_defaults_to_deepseek_when_key_present() -> None:
    from app.schemas.settings import LlmSettings
    from app.services.vision import resolve_vision_endpoint

    endpoint = resolve_vision_endpoint(
        LlmSettings(deepseek_api_key="test-key")
    )
    assert endpoint.model == "deepseek-flash"
    assert endpoint.api_base.startswith("https://api.deepseek.com")
    assert endpoint.api_key == "test-key"


def test_per_user_profiles_are_isolated() -> None:
    user_id = "pytest-multi-user"
    with TestClient(app) as client:
        bundle = client.get("/api/settings").json()
        payload = {
            "llm": {
                "api_base": bundle["llm"]["api_base"],
                "api_key": "",
                "default_model": bundle["llm"]["default_model"],
                "embedding_model": bundle["llm"]["embedding_model"],
                "asr_model": "whisper-1",
                "input_price_per_m": 1.5,
                "output_price_per_m": 6.0,
                "roles": bundle["llm"]["roles"],
            },
            "profile": {
                "name": "小王",
                "target_exam": "省考",
                "exam_date": "2027-03-01",
                "daily_minutes": 90,
            },
        }
        saved = client.put(
            "/api/settings", params={"user_id": user_id}, json=payload
        )
        assert saved.status_code == 200, saved.text
        assert saved.json()["profile"]["name"] == "小王"
        assert saved.json()["llm"]["asr_model"] == "whisper-1"
        assert saved.json()["llm"]["input_price_per_m"] == 1.5

        mine = client.get(
            "/api/settings", params={"user_id": user_id}
        ).json()
        assert mine["profile"]["target_exam"] == "省考"

        default = client.get(
            "/api/settings", params={"user_id": "local-user"}
        ).json()
        assert default["profile"]["name"] != "小王"

        users = client.get("/api/users").json()
        assert any(item["id"] == user_id for item in users)


def test_role_specific_llm_settings() -> None:
    import sqlite3

    with TestClient(app) as client:
        bundle = client.get("/api/settings").json()
        payload = {
            "llm": {
                "api_base": bundle["llm"]["api_base"],
                "api_key": "",
                "default_model": bundle["llm"]["default_model"],
                "embedding_model": bundle["llm"]["embedding_model"],
                "embedding_api_base": "",
                "embedding_api_key": "",
                "asr_model": bundle["llm"]["asr_model"],
                "asr_api_base": "",
                "asr_api_key": "",
                "input_price_per_m": bundle["llm"]["input_price_per_m"],
                "output_price_per_m": bundle["llm"]["output_price_per_m"],
                "roles": {
                    "counselor": {
                        "model": "deepseek-chat",
                        "temperature": 0.2,
                        "max_tokens": 512,
                        "top_p": 0.9,
                        "api_base": "https://role.example/v1",
                        "api_key": "sk-role-secret",
                    },
                    "deck": {
                        "model": "deck-model",
                        "temperature": 0.2,
                        "api_base": "https://deck.example/v1",
                        "api_key": "sk-deck-secret",
                    },
                },
            },
            "profile": bundle["profile"],
        }
        saved = client.put("/api/settings", json=payload)
        assert saved.status_code == 200, saved.text
        role = saved.json()["llm"]["roles"]["counselor"]
        assert role["model"] == "deepseek-chat"
        assert role["api_base"] == "https://role.example/v1"
        assert role["max_tokens"] == 512
        assert role["top_p"] == 0.9
        assert role["api_key_set"] is True
        assert role["api_key"] != "sk-role-secret"

        deck = saved.json()["llm"]["roles"]["deck"]
        assert deck["model"] == "deck-model"
        assert deck["api_base"] == "https://deck.example/v1"
        assert deck["api_key_set"] is True

        loaded = client.get("/api/settings").json()
        assert loaded["llm"]["roles"]["counselor"]["model"] == "deepseek-chat"
        assert loaded["llm"]["roles"]["deck"]["model"] == "deck-model"

        connection = sqlite3.connect(TEST_DB)
        raw = connection.execute(
            "SELECT value FROM app_settings WHERE key = 'llm'"
        ).fetchone()[0]
        connection.close()
        assert "sk-role-secret" not in raw

        payload["llm"]["roles"]["counselor"] = {
            "model": "deepseek-chat",
            "temperature": 0.2,
            "max_tokens": 512,
            "top_p": 0.9,
            "api_base": "https://role.example/v1",
            "api_key": "",
            "clear_api_key": True,
        }
        cleared = client.put("/api/settings", json=payload)
        assert cleared.status_code == 200, cleared.text
        cleared_role = cleared.json()["llm"]["roles"]["counselor"]
        assert cleared_role["api_key_set"] is False
        assert cleared_role["api_base"] == "https://role.example/v1"


def test_role_model_endpoint_fallback() -> None:
    from app.schemas.settings import LlmSettings, RoleModelConfig
    from app.services.llm import role_model_config

    llm = LlmSettings(
        api_base="https://global.example/v1",
        api_key="global-key",
        default_model="default-model",
        roles={
            "counselor": RoleModelConfig(
                model="role-model",
                temperature=0.1,
                max_tokens=256,
                top_p=0.8,
                api_base="https://role.example/v1",
                api_key="role-key",
            ),
            "grader": RoleModelConfig(temperature=0.4),
        },
    )
    counselor = role_model_config(llm, "counselor")
    assert counselor.model == "role-model"
    assert counselor.api_base == "https://role.example/v1"
    assert counselor.api_key == "role-key"
    assert counselor.max_tokens == 256
    assert counselor.top_p == 0.8

    grader = role_model_config(llm, "grader")
    assert grader.model == "default-model"
    assert grader.api_base == "https://global.example/v1"
    assert grader.api_key == "global-key"
    assert grader.temperature == 0.4


def test_feature_roles_are_independently_configurable() -> None:
    from app.schemas.settings import ROLE_KEYS, LlmSettings, RoleModelConfig
    from app.services.llm import role_model_config

    for key in ("web_exam", "question", "video", "deck"):
        assert key in ROLE_KEYS

    llm = LlmSettings(
        api_base="https://global.example/v1",
        api_key="global-key",
        default_model="default-model",
        roles={
            "web_exam": RoleModelConfig(
                model="search-model",
                api_base="https://exam.example/v1",
                api_key="exam-key",
            ),
        },
    )
    web_exam = role_model_config(llm, "web_exam")
    assert web_exam.model == "search-model"
    assert web_exam.api_base == "https://exam.example/v1"
    assert web_exam.api_key == "exam-key"

    for key in ("question", "video", "deck"):
        feature = role_model_config(llm, key)
        assert feature.model == "default-model"
        assert feature.api_base == "https://global.example/v1"
        assert feature.api_key == "global-key"


async def test_asr_api_transcription(monkeypatch, tmp_path) -> None:
    from app.rag import asr
    from app.schemas.settings import LlmSettings

    class FakeResponse:
        status_code = 200
        text = ""

        def json(self) -> dict:
            return {"text": "资料分析速算技巧"}

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, headers=None, data=None, files=None):
            assert url.endswith("/audio/transcriptions")
            assert headers["Authorization"] == "Bearer test-key"
            assert data["model"] == "whisper-1"
            return FakeResponse()

    monkeypatch.setattr(asr.httpx, "AsyncClient", lambda **kwargs: FakeClient())

    path = tmp_path / "sample.m4a"
    path.write_bytes(b"fake-audio")
    llm = LlmSettings(api_base="https://example.com/v1", api_key="test-key")
    result = await asr.transcribe_file(path, llm)
    assert result.text == "资料分析速算技巧"
    assert result.provider == "api"


async def test_asr_unavailable_raises(tmp_path) -> None:
    from app.rag.asr import AsrUnavailable, local_available, transcribe_file
    from app.schemas.settings import LlmSettings

    if local_available():
        return

    path = tmp_path / "sample.m4a"
    path.write_bytes(b"fake-audio")
    try:
        await transcribe_file(path, LlmSettings())
    except AsrUnavailable:
        return
    raise AssertionError("expected AsrUnavailable")


def test_model_list_endpoint(monkeypatch) -> None:
    from app.api import settings as settings_api

    class FakeResponse:
        status_code = 200

        def json(self) -> dict:
            return {
                "data": [
                    {"id": "qwen-plus", "owned_by": "aliyun"},
                    {"id": "deepseek-chat", "owned_by": "deepseek"},
                ]
            }

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, headers=None):
            assert url == "https://models.example/v1/models"
            assert headers["Authorization"] == "Bearer test-key"
            return FakeResponse()

    monkeypatch.setattr(
        settings_api.httpx, "AsyncClient", lambda **kwargs: FakeClient()
    )
    with TestClient(app) as client:
        response = client.post(
            "/api/settings/models",
            json={
                "api_base": "https://models.example/v1",
                "api_key": "test-key",
            },
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert [item["id"] for item in body["models"]] == [
            "deepseek-chat",
            "qwen-plus",
        ]
        assert body["count"] == 2


def test_model_list_falls_back_to_v1(monkeypatch) -> None:
    from app.api import settings as settings_api

    calls: list[str] = []

    class FakeResponse:
        def __init__(self, status_code: int, payload: object = None) -> None:
            self.status_code = status_code
            self._payload = payload

        def json(self) -> object:
            return self._payload

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, headers=None):
            calls.append(url)
            if url.endswith("/v1/models"):
                return FakeResponse(200, ["model-a", "model-b"])
            return FakeResponse(404)

    monkeypatch.setattr(
        settings_api.httpx, "AsyncClient", lambda **kwargs: FakeClient()
    )
    with TestClient(app) as client:
        response = client.post(
            "/api/settings/models",
            json={"api_base": "https://models.example", "api_key": "test-key"},
        )
        assert response.status_code == 200, response.text
        assert calls == [
            "https://models.example/models",
            "https://models.example/v1/models",
        ]
        assert response.json()["base_url"].endswith("/v1/models")


def test_model_list_rejects_bad_key(monkeypatch) -> None:
    from app.api import settings as settings_api

    class FakeResponse:
        status_code = 401
        text = "unauthorized"

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, headers=None):
            return FakeResponse()

    monkeypatch.setattr(
        settings_api.httpx, "AsyncClient", lambda **kwargs: FakeClient()
    )
    with TestClient(app) as client:
        response = client.post(
            "/api/settings/models",
            json={"api_base": "https://models.example/v1", "api_key": "bad"},
        )
        assert response.status_code == 400
        assert "鉴权失败" in response.json()["detail"]


def test_model_list_blocks_metadata_address() -> None:
    with TestClient(app) as client:
        response = client.post(
            "/api/settings/models",
            json={
                "api_base": "http://169.254.169.254/latest",
                "api_key": "test-key",
            },
        )
        assert response.status_code == 400
        assert "云元数据" in response.json()["detail"]


def test_leading_scratchpad_is_stripped() -> None:
    from app.api.chat import _clean_leading, _LeadingFilter

    assert (
        _clean_leading("I'll pull up your data.\n\n**目标考试**\n国考")
        == "**目标考试**\n国考"
    )
    assert _clean_leading("中文开头") == "中文开头"

    leading = _LeadingFilter()
    assert leading.feed("supervisor", "I'll pull ") == ""
    assert leading.feed("supervisor", "up your data.\n\n**目标") == "**目标"
    assert leading.feed("supervisor", "考试**") == "考试**"


def test_connect_info_and_qr() -> None:
    from app.config import get_settings

    settings = get_settings()
    previous = settings.public_base_url
    settings.public_base_url = ""
    try:
        with TestClient(app) as client:
            info = client.get("/api/connect/info")
            assert info.status_code == 200
            body = info.json()
            assert body["api_base"].startswith("http://")
            assert body["source"] == "lan"
            assert body["payload"].startswith("kaogong://connect?base=")
            assert body["port"] > 0

            qr = client.get("/api/connect/qr.png")
            assert qr.status_code == 200
            assert qr.headers["content-type"] == "image/png"
            assert qr.content.startswith(b"\x89PNG")
    finally:
        settings.public_base_url = previous


def test_connect_uses_public_base_url() -> None:
    from app.config import get_settings

    settings = get_settings()
    previous = settings.public_base_url
    settings.public_base_url = "https://kaogong.example.ts.net/"
    try:
        with TestClient(app) as client:
            body = client.get("/api/connect/info").json()
            assert body["api_base"] == "https://kaogong.example.ts.net"
            assert body["source"] == "public"
            assert body["payload"] == (
                "kaogong://connect?base=https%3A%2F%2Fkaogong.example.ts.net"
            )
    finally:
        settings.public_base_url = previous


async def test_tagging_eval_cases() -> None:
    from app.db.session import SessionLocal
    from app.knowledge.seed import seed_knowledge_tree
    from app.rag.tagging import load_prepared_points, tag_text_multi

    path = Path(__file__).resolve().parent.parent / "evals" / "library_cases.json"
    payload = json.loads(path.read_text())
    cases = payload["tagging"]

    with TestClient(app):
        pass

    async with SessionLocal() as db:
        await seed_knowledge_tree(db)
        prepared = await load_prepared_points(db)
        top1 = 0
        type_hits = 0
        for case in cases:
            result = tag_text_multi(case["text"], prepared)
            if result.knowledge_point_id == case["expected_kp"]:
                top1 += 1
            if result.chunk_type == case["expected_type"]:
                type_hits += 1

    assert top1 / len(cases) >= 0.8
    assert type_hits / len(cases) >= 0.8


def test_chunk_type_classifier() -> None:
    from app.rag.tagging import classify_chunk

    assert classify_chunk("增长率=(现期-基期)÷基期。") == "formula"
    assert classify_chunk("第一步，先看选项差距，再决定截位。") == "method"
    assert classify_chunk("常见陷阱：截位方向不一致。") == "trap"
    assert classify_chunk("行政处罚是指行政机关依法给予制裁的行为。") == "definition"
    assert classify_chunk("例题：4832÷1276 最接近多少？") == "example"


def test_knowledge_extraction_review_flow() -> None:
    with _auto_extraction(), TestClient(app) as client:
        material = _seed_sample(client)

        units = client.get(
            "/api/knowledge/units",
            params={"material_id": material["id"]},
        ).json()
        assert units, "sample ingestion should extract rule units"
        assert all(unit["status"] == "draft" for unit in units)
        assert any(unit["title"] for unit in units)
        assert all(isinstance(unit["steps"], list) for unit in units)

        first = units[0]
        approved = client.patch(
            f"/api/knowledge/units/{first['id']}",
            json={"status": "approved", "title": first["title"] + "（已审）"},
        )
        assert approved.status_code == 200
        assert approved.json()["status"] == "approved"
        assert approved.json()["title"].endswith("（已审）")

        drafts = client.get(
            "/api/knowledge/units",
            params={"material_id": material["id"], "status": "draft"},
        ).json()
        assert all(unit["id"] != first["id"] for unit in drafts)

        rejected = client.patch(
            f"/api/knowledge/units/{units[-1]['id']}",
            json={"status": "rejected"},
        )
        assert rejected.json()["status"] == "rejected"

        bad = client.patch(
            f"/api/knowledge/units/{first['id']}",
            json={"status": "unknown"},
        )
        assert bad.status_code == 400

        skills = client.get("/api/knowledge/skills").json()
        assert any(skill["source_unit_ids"] for skill in skills)
        target = skills[0]
        patched = client.patch(
            f"/api/knowledge/skills/{target['id']}",
            json={"status": "approved", "summary": "技能摘要"},
        )
        assert patched.status_code == 200
        assert patched.json()["status"] == "approved"
        assert patched.json()["summary"] == "技能摘要"

        rerun = client.post(f"/api/knowledge/extract/{material['id']}")
        assert rerun.status_code == 200
        job_id = rerun.json()["job_id"]

        # 抽取改成后台任务，等它跑完再看结果
        body: dict = {}
        for _ in range(100):
            status = client.get(f"/api/knowledge/extract/jobs/{job_id}").json()
            if status["status"] in {"done", "failed"}:
                body = status.get("result") or {}
                assert status["status"] == "done", status.get("error")
                break
            time.sleep(0.1)
        assert body.get("units", 0) > 0
        fresh = client.get(
            "/api/knowledge/units",
            params={"material_id": material["id"]},
        ).json()
        assert all(unit["status"] == "draft" for unit in fresh)


def test_knowledge_deck_normalization() -> None:
    from app.services.knowledge_deck import normalize_deck

    deck = normalize_deck(
        {
            "slides": [
                {"layout": "cover", "title": "封面", "subtitle": "摘要"},
                {
                    "title": "公式与表格",
                    "blocks": [
                        {"type": "formula", "latex": "\\frac{a}{b}"},
                        {
                            "type": "table",
                            "headers": ["方案", "速度"],
                            "rows": [["甲", "快"], ["乙", "慢"]],
                        },
                        {
                            "type": "svg",
                            "code": (
                                '<svg viewBox="0 0 10 10">'
                                '<rect width="10" height="10"/></svg>'
                            ),
                        },
                        {
                            "type": "svg",
                            "code": '<svg onload="alert(1)"></svg>',
                        },
                    ],
                },
            ]
        },
        "test-model",
    )
    assert deck is not None
    assert deck["model"] == "test-model"
    assert len(deck["slides"]) == 2
    kinds = [block["type"] for block in deck["slides"][1]["blocks"]]
    assert kinds == ["formula", "table", "svg"]
    assert normalize_deck({"slides": []}) is None


def test_skill_pack_source_key() -> None:
    from app.services.skill_packs import (
        sanitize_source_key,
        source_key_from_repo,
    )

    assert (
        source_key_from_repo("https://github.com/owner/my-pack.git")
        == "my-pack"
    )
    assert (
        source_key_from_repo("https://github.com/owner/my-pack/")
        == "my-pack"
    )
    assert sanitize_source_key("我的 技能包") == "我的-技能包"
    assert sanitize_source_key("manual") == "manual-pack"
    assert sanitize_source_key("", "custom-pack") == "custom-pack"


def test_skill_map_origin_edit_move_delete() -> None:
    import asyncio

    from app.db.models import Skill, SkillMastery
    from app.db.session import SessionLocal

    with TestClient(app) as client:

        async def seed() -> None:
            async with SessionLocal() as db:
                db.add(
                    Skill(
                        id="skill-test-manual",
                        normalized_name="测试自建技能",
                        name="测试自建技能",
                        subject="行测",
                        module="资料分析",
                        source="manual",
                        status="approved",
                    )
                )
                db.add(
                    Skill(
                        id="skill-test-imported",
                        normalized_name="测试导入技能",
                        name="测试导入技能",
                        subject="行测",
                        module="判断推理",
                        source="huasheng13",
                        source_ref="demo.md",
                        status="approved",
                    )
                )
                db.add(
                    SkillMastery(
                        id="mastery-test-manual",
                        user_id="local-user",
                        skill_id="skill-test-manual",
                        skill_name="测试自建技能",
                    )
                )
                await db.commit()

        asyncio.run(seed())

        imported = client.get(
            "/api/knowledge/skill-map", params={"origin": "imported"}
        ).json()
        imported_names = {
            skill["name"]
            for group in imported["subjects"]
            for skill in group["skills"]
        }
        assert "测试导入技能" in imported_names
        assert "测试自建技能" not in imported_names
        imported_item = next(
            skill
            for group in imported["subjects"]
            for skill in group["skills"]
            if skill["id"] == "skill-test-imported"
        )
        assert imported_item["source_label"] == "花生十三体系"
        modules = {
            (item["subject"], item["module"]) for item in imported["modules"]
        }
        assert ("行测", "资料分析") in modules
        assert ("行测", "判断推理") in modules

        manual = client.get(
            "/api/knowledge/skill-map", params={"origin": "manual"}
        ).json()
        item = next(
            skill
            for group in manual["subjects"]
            for skill in group["skills"]
            if skill["id"] == "skill-test-manual"
        )
        assert item["origin"] == "manual"

        patched = client.patch(
            "/api/knowledge/skills/skill-test-manual",
            json={
                "name": "测试改名校验",
                "summary": "新摘要",
                "subject": "行测",
                "module": "判断推理",
            },
        ).json()
        assert patched["name"] == "测试改名校验"
        assert patched["summary"] == "新摘要"
        assert patched["module"] == "判断推理"
        assert patched["normalized_name"] == "测试改名校验"

        async def mastery_name() -> str | None:
            async with SessionLocal() as db:
                row = await db.get(SkillMastery, "mastery-test-manual")
                return row.skill_name if row else None

        assert asyncio.run(mastery_name()) == "测试改名校验"

        conflict = client.patch(
            "/api/knowledge/skills/skill-test-imported",
            json={"name": "测试改名校验"},
        )
        assert conflict.status_code == 400

        deleted = client.delete("/api/knowledge/skills/skill-test-manual")
        assert deleted.status_code == 200
        assert (
            client.get("/api/knowledge/skills/skill-test-manual").status_code
            == 404
        )

        async def mastery_gone() -> bool:
            async with SessionLocal() as db:
                return await db.get(SkillMastery, "mastery-test-manual") is None

        assert asyncio.run(mastery_gone()) is True
        client.delete("/api/knowledge/skills/skill-test-imported")


def test_knowledge_presentation_api() -> None:
    import asyncio

    from app.db.models import KnowledgeUnit
    from app.db.session import SessionLocal

    with TestClient(app) as client:
        created = client.post(
            "/api/knowledge/units",
            json={"title": "演示测试单元", "summary": "摘要"},
        ).json()
        assert created["has_presentation"] is False

        empty = client.get(
            f"/api/knowledge/units/{created['id']}/presentation"
        )
        assert empty.status_code == 200
        assert empty.json()["presentation"] is None

        empty_page = client.get(
            f"/api/knowledge/units/{created['id']}/presentation.html"
        )
        assert empty_page.status_code == 200
        assert "还没有生成演示" in empty_page.text

        async def save_deck() -> None:
            async with SessionLocal() as db:
                row = await db.get(KnowledgeUnit, created["id"])
                assert row is not None
                row.presentation_json = json.dumps(
                    {
                        "version": 1,
                        "model": "test-model",
                        "slides": [
                            {"layout": "cover", "title": "演示测试单元"},
                            {
                                "title": "核心公式",
                                "blocks": [
                                    {"type": "formula", "latex": "a+b=c"}
                                ],
                            },
                        ],
                    },
                    ensure_ascii=False,
                )
                await db.commit()

        asyncio.run(save_deck())

        page = client.get(
            f"/api/knowledge/units/{created['id']}/presentation.html"
        )
        assert page.status_code == 200
        assert "id='deck'" in page.text
        assert "知识演示" in page.text
        assert "default-src 'self'" in page.headers.get(
            "content-security-policy", ""
        )
        asset = client.get("/static/katex/katex.min.js")
        assert asset.status_code == 200

        listed = client.get(
            "/api/knowledge/units", params={"limit": 20}
        ).json()
        target = next(item for item in listed if item["id"] == created["id"])
        assert target["has_presentation"] is True

        fetched = client.get(
            f"/api/knowledge/units/{created['id']}/presentation"
        ).json()
        assert fetched["model"] == "test-model"
        assert len(fetched["presentation"]["slides"]) == 2

        # 改内容后旧演示失效，下次点演示会重新生成
        patched = client.patch(
            f"/api/knowledge/units/{created['id']}",
            json={"summary": "改过的摘要"},
        ).json()
        assert patched["has_presentation"] is False
        assert (
            client.get(
                f"/api/knowledge/units/{created['id']}/presentation"
            ).json()["presentation"]
            is None
        )


def test_reindex_clears_knowledge_units() -> None:
    with _auto_extraction(), TestClient(app) as client:
        material = _seed_sample(client)
        before = client.get(
            "/api/knowledge/units",
            params={"material_id": material["id"]},
        ).json()
        assert before

        response = client.post(f"/api/materials/{material['id']}/reindex")
        assert response.status_code == 200
        ready = _wait_until_ready(client, material["id"])
        assert ready.get("status") == "ready"
        after = client.get(
            "/api/knowledge/units",
            params={"material_id": material["id"]},
        ).json()
        assert after
        assert {unit["id"] for unit in after}.isdisjoint(
            {unit["id"] for unit in before}
        )





def test_deepseek_config_urls() -> None:
    from app.schemas.settings import LlmSettings
    from app.services.deepseek_tools import resolve_config

    config = resolve_config(
        LlmSettings(deepseek_api_base="https://api.deepseek.com", deepseek_api_key="k")
    )
    assert config.ready
    assert config.url("/tools/search") == "https://api.deepseek.com/v1/tools/search"

    versioned = resolve_config(
        LlmSettings(
            deepseek_api_base="https://api.deepseek.com/v1/",
            deepseek_api_key="k",
        )
    )
    assert versioned.url("/tools/ocr") == "https://api.deepseek.com/v1/tools/ocr"

    empty = resolve_config(LlmSettings())
    assert not empty.ready
    assert empty.api_base == "https://api.deepseek.com"


async def test_deepseek_settings_roundtrip() -> None:
    from app.db.session import SessionLocal
    from app.services.settings_service import load_llm_settings, save_llm_settings, to_public

    with TestClient(app):
        pass

    async with SessionLocal() as db:
        previous = await load_llm_settings(db)
        try:
            saved = await save_llm_settings(
                db,
                previous.model_copy(
                    update={
                        "deepseek_api_base": "https://api.deepseek.com",
                        "deepseek_api_key": "ds-test-key",
                    }
                ),
            )
            assert saved.deepseek_api_key == "ds-test-key"
            public = to_public(saved)
            assert public.deepseek_api_key_set is True
            assert "ds-test-key" not in public.deepseek_api_key
            assert "••••" in public.deepseek_api_key

            keep = await save_llm_settings(
                db,
                saved.model_copy(
                    update={"deepseek_api_base": "", "deepseek_api_key": ""}
                ),
            )
            assert keep.deepseek_api_base == "https://api.deepseek.com"
            assert keep.deepseek_api_key == "ds-test-key"
        finally:
            await save_llm_settings(db, previous)


def test_scanned_pdf_uses_deepseek_ocr(monkeypatch, tmp_path) -> None:
    import pymupdf

    from app.rag import parsers
    from app.services.deepseek_tools import DeepSeekConfig

    path = tmp_path / "scan.pdf"
    document = pymupdf.open()
    document.new_page()
    document.save(path)
    document.close()

    from app.services.deepseek_tools import OcrPage

    def fake_ocr(
        config, file_path, filename=None, purpose="text_recognition", start_page=0
    ):
        assert config.ready
        return [OcrPage(index=start_page + 1, text="扫描页识别出的增长率公式")]

    monkeypatch.setattr(parsers, "ocr_file_sync", fake_ocr)
    parsed = parsers.parse_file(
        path,
        "scan.pdf",
        "application/pdf",
        DeepSeekConfig("https://api.deepseek.com", "test-key"),
    )
    assert "扫描页识别出的增长率公式" in parsed.text
    assert "DeepSeek OCR" in parsed.warning


def test_scanned_pdf_detection_uses_char_density() -> None:
    from app.rag.parsers import _looks_scanned

    # 每页只有页码和水印，实际是扫描件
    sparse = [(1, "第 1 页"), (2, "第 2 页"), (3, "关注公众号")]
    assert _looks_scanned(sparse)

    dense = [(1, "增长率的计算公式是增长率等于增长量除以基期量" * 3)]
    assert not _looks_scanned(dense)


def test_ocr_batches_are_page_aligned(monkeypatch, tmp_path) -> None:
    import pymupdf

    from app.rag import parsers
    from app.services.deepseek_tools import DeepSeekConfig, OcrPage

    path = tmp_path / "multi.pdf"
    document = pymupdf.open()
    for _ in range(45):
        document.new_page()
    document.save(path)
    document.close()

    calls: list[int] = []

    def fake_ocr(config, file_path, filename=None, purpose="text_recognition", start_page=0):
        calls.append(start_page)
        # 每批返回 20 页，其中第 2 页标记为截断
        pages = [
            OcrPage(index=start_page + offset + 1, text=f"p{start_page + offset + 1}")
            for offset in range(20)
            if start_page + offset + 1 <= 45
        ]
        if pages:
            pages[1].truncated = True
        return pages

    monkeypatch.setattr(parsers, "ocr_file_sync", fake_ocr)
    pages, warnings, truncated = parsers._ocr_in_batches(
        DeepSeekConfig("https://api.deepseek.com", "test-key"),
        path,
        "multi.pdf",
        45,
    )
    assert calls == [0, 20, 40]
    assert [index for index, _ in pages][:3] == [1, 2, 3]
    assert pages[-1][0] == 45
    assert truncated == 3
    assert warnings == []


async def test_deepseek_asr_preferred(monkeypatch, tmp_path) -> None:
    from app.rag import asr
    from app.schemas.settings import LlmSettings
    from app.services.deepseek_tools import DeepSeekConfig

    path = tmp_path / "short.wav"
    path.write_bytes(b"RIFF")

    async def fake_transcribe(config, file_path, filename=None):
        return "这是语音转写结果", 12.5

    monkeypatch.setattr(asr, "transcribe_audio", fake_transcribe)
    result = await asr.transcribe_file(
        path,
        LlmSettings(),
        deepseek=DeepSeekConfig("https://api.deepseek.com", "test-key"),
    )
    assert result.provider == "deepseek"
    assert result.text == "这是语音转写结果"


def test_agent_instructions_include_today() -> None:
    from datetime import date

    from app.agents.factory import create_root_agent
    from app.schemas.settings import LlmSettings

    agent = create_root_agent(
        LlmSettings(api_base="https://example.com/v1", api_key="k", default_model="test")
    )
    today = date.today().isoformat()
    assert today in agent.instruction
    assert today in agent.sub_agents[0].instruction


def test_parse_timed_subtitles() -> None:
    from app.rag.video_slides import parse_timed_subtitles

    vtt = """WEBVTT

00:00:01.000 --> 00:00:04.000
第一句讲解

00:01:05.500 --> 00:01:08.000
第二句讲解
"""
    lines = parse_timed_subtitles(vtt)
    assert len(lines) == 2
    assert lines[0].start == 1.0
    assert lines[0].end == 4.0
    assert lines[0].text == "第一句讲解"
    assert lines[1].start == 65.5
    assert lines[1].text == "第二句讲解"


def test_video_slides_use_configured_deepseek_ocr(tmp_path, monkeypatch) -> None:
    import asyncio

    from PIL import Image, ImageDraw

    from app.rag import ocr, video_slides
    from app.schemas.settings import LlmSettings
    from app.services.deepseek_tools import OcrPage

    monkeypatch.setattr(video_slides, "DATA_DIR", tmp_path)
    frames: list[Path] = []
    texts = (
        "资料分析速算\n截位直除方法",
        "资料分析速算\n截位直除方法",
        "增长率公式\n增长率等于增长量除以基期量",
    )
    calls = []
    for index in range(len(texts)):
        path = tmp_path / f"frame-{index:05d}.jpg"
        image = Image.new("RGB", (200, 100), "white")
        ImageDraw.Draw(image).rectangle((20 if index < 2 else 100, 20, 150, 80), fill="black")
        image.save(path)
        frames.append(path)

    def deepseek_ocr(config, path, _filename, *, timeout):
        assert config.api_key == "fixture-key"
        assert config.api_base == "https://example.test"
        assert timeout == 30.0
        calls.append(path)
        return [OcrPage(index=1, text=texts[frames.index(path)])]

    async def no_subtitles(*_args):
        return [], ""

    monkeypatch.setattr(ocr, "ocr_image", lambda _path: ("BOR PTE", "英文回退"))
    monkeypatch.setattr(ocr, "ocr_file_sync", deepseek_ocr)
    monkeypatch.setattr(video_slides, "_extract_info", lambda _url: {"duration": 10})
    monkeypatch.setattr(video_slides, "_download_video", lambda _url, root: root / "video.mp4")
    monkeypatch.setattr(video_slides, "_extract_frames", lambda *_args: frames)
    monkeypatch.setattr(video_slides, "_transcript_lines", no_subtitles)

    result = asyncio.run(
        video_slides.analyze_video(
            "https://example.test/video", "pytest-video",
            LlmSettings(deepseek_api_base="https://example.test", deepseek_api_key="fixture-key"),
            max_bytes=1024,
        )
    )
    assert calls == [frames[0], frames[2]]
    assert result.ocr_pages == 2
    assert "DeepSeek OCR" in result.warning
    assert len(result.slides) == 2
    assert "截位直除" in result.slides[0].ocr_text
    assert "增长率" in result.slides[1].ocr_text
    assert result.slides[0].frame_path.startswith("frames/pytest-video/")
    assert result.slides[1].start == 4.0
    assert result.slides[1].end == 10.0


def test_slide_chunks_include_timestamps() -> None:
    from app.rag.video_slides import VideoAnalysis, VideoSlide, slide_chunks

    analysis = VideoAnalysis(
        title="资料分析课",
        duration=120,
        transcript="讲解",
        slides=[
            VideoSlide(
                index=1,
                start=10,
                end=40,
                ocr_text="截位直除",
                frame_path="frames/x/slide-001.jpg",
                transcript="先看选项差距",
                title="截位直除",
                summary="按选项差距决定截位",
                points=["先看选项"],
            )
        ],
    )
    chunks = slide_chunks(analysis)
    assert chunks[0]["time_start"] == 10
    assert chunks[0]["time_end"] == 40
    assert "截位直除" in chunks[0]["heading_path"]
    assert "先看选项差距" in chunks[0]["content"]


def test_skill_map_endpoint() -> None:
    with TestClient(app) as client:
        _seed_sample(client)
        response = client.get(
            "/api/knowledge/skill-map", params={"user_id": "pytest-user"}
        )
        assert response.status_code == 200
        body = response.json()
        assert "summary" in body
        assert body["summary"]["total"] >= 1
        assert body["subjects"]
        module = body["subjects"][0]
        assert module["skills"]
        assert "mastery_status" in module["skills"][0]
        assert "exam_patterns" in module["skills"][0]


async def test_create_point_from_unit_proposal() -> None:
    from sqlalchemy import select

    from app.db.models import KnowledgePoint, KnowledgeUnit
    from app.db.session import SessionLocal

    with _auto_extraction(), TestClient(app) as client:
        material_id = _seed_sample(client)["id"]

    name = "pytest 新考点候选"
    async with SessionLocal() as db:
        unit = (
            await db.execute(
                select(KnowledgeUnit)
                .where(KnowledgeUnit.material_id == material_id)
                .limit(1)
            )
        ).scalar_one()
        unit.proposed_knowledge_point = name
        unit.proposed_parent_id = "xingce-ziliao-susuan"
        unit.proposed_reason = "pytest"
        await db.commit()
        unit_id = unit.id

    with TestClient(app) as client:
        response = client.post(f"/api/knowledge/units/{unit_id}/create-point")
        assert response.status_code == 200
        body = response.json()
        assert body["knowledge_point"]["name"] == name
        assert body["unit"]["status"] == "approved"
        assert body["unit"]["proposed_knowledge_point"] == ""

    async with SessionLocal() as db:
        point = (
            await db.execute(
                select(KnowledgePoint).where(KnowledgePoint.name == name)
            )
        ).scalar_one()
        assert point.parent_id == "xingce-ziliao-susuan"


def test_deepseek_cost_catalog() -> None:
    from datetime import datetime

    from app.services.pricing import (
        BEIJING,
        deepseek_tier,
        is_peak,
        llm_cost,
        resolve_mode,
        service_cost,
    )

    assert deepseek_tier("deepseek-v4.1-flash") == "flash"
    assert deepseek_tier("openai/deepseek-v4-pro") == "pro"
    assert deepseek_tier("gpt-6-luna") is None

    peak = datetime(2026, 11, 18, 10, 0, tzinfo=BEIJING)
    idle = datetime(2026, 11, 21, 10, 0, tzinfo=BEIJING)
    assert is_peak(peak)
    assert not is_peak(idle)

    flash_peak = llm_cost(
        "deepseek",
        "deepseek-v4.1-flash",
        1_000_000,
        1_000_000,
        moment=peak,
    )
    assert flash_peak.cost == 10.0
    assert flash_peak.billing_mode == "payg"

    pro_idle = llm_cost(
        "deepseek", "deepseek-v4-pro", 1_000_000, 0, moment=idle
    )
    assert pro_idle.cost == 4.5

    monthly = resolve_mode("open-design.ai", {"default": "monthly"})
    assert monthly == "monthly"
    # DeepSeek 官方始终按量计费
    assert resolve_mode("deepseek", {"default": "monthly"}) == "payg"

    search = service_cost("deepseek", "search", 1000)
    assert search.cost == 5.0
    ocr = service_cost("deepseek", "ocr", 2000)
    assert ocr.cost == 3.0


def test_usage_summary_includes_provider_cost() -> None:
    with TestClient(app) as client:
        body = client.get(
            "/api/analytics/usage", params={"user_id": "pytest-cost", "days": 7}
        ).json()
        assert "by_provider" in body
        assert "by_service" in body
        assert body["totals"]["monthly_services"] == 0

        billing = client.get(
            "/api/analytics/billing", params={"user_id": "pytest-cost"}
        ).json()
        assert any(item["value"] == "monthly" for item in billing["modes"])
        assert "deepseek" in billing["price_catalog"]


async def test_save_skill_and_knowledge() -> None:
    from sqlalchemy import delete

    from app.db.models import KnowledgeUnit, Skill
    from app.db.session import SessionLocal
    from app.tools import library

    with TestClient(app):
        pass

    async with SessionLocal() as db:
        await db.execute(delete(Skill).where(Skill.id.like("skill-manual-%")))
        await db.commit()

    saved = await library.save_skill(
        name="测试专用截位法",
        module="资料分析",
        summary="按选项差距决定截几位。",
        steps=["看选项首位", "决定截 2 或 3 位"],
        signals=["选项首位不同"],
        pitfalls=["分子也截位导致误差"],
        exam_pattern="资料分析除法计算",
    )
    assert saved["status"] == "success"
    assert saved["skill"]["name"] == "测试专用截位法"
    assert saved["skill"]["module"] == "资料分析"
    assert saved["skill"]["status"] == "approved"

    knowledge = await library.save_knowledge(
        title="测试单题分析",
        summary="这道题考增长率比较。",
        steps=["先求增速", "再比较大小"],
        exam_pattern="增长率比较",
    )
    assert knowledge["status"] == "success"

    async with SessionLocal() as db:
        skill = await db.get(Skill, saved["skill"]["id"])
        assert skill is not None
        assert skill.status == "approved"
        unit = await db.get(KnowledgeUnit, knowledge["unit_id"])
        assert unit is not None
        assert unit.title == "测试单题分析"
        assert unit.status == "approved"

        # 清理
        await db.delete(skill)
        await db.delete(unit)
        await db.commit()


def test_tutor_agent_owns_save_tools() -> None:
    """答疑老师合并了原知识整理老师，保存类工具归到它名下。"""
    from app.agents.factory import create_root_agent
    from app.schemas.settings import LlmSettings

    agent = create_root_agent(
        LlmSettings(api_base="https://example.com/v1", api_key="k", default_model="t")
    )
    names = {a.name for a in agent.sub_agents}
    assert "knowledge" not in names
    assert "tutor" in names

    tutor = next(a for a in agent.sub_agents if a.name == "tutor")
    tool_names = {getattr(t, "__name__", "") for t in tutor.tools}
    assert "save_skill" in tool_names
    assert "save_knowledge" in tool_names
    assert "load_module_skills" in tool_names


def test_tutor_agent_registered() -> None:
    from app.agents.factory import create_root_agent
    from app.schemas.settings import ROLE_KEYS, LlmSettings

    assert "tutor" in ROLE_KEYS

    agent = create_root_agent(
        LlmSettings(api_base="https://example.com/v1", api_key="k", default_model="t")
    )
    names = {sub.name for sub in agent.sub_agents}
    assert "tutor" in names

    tutor = next(a for a in agent.sub_agents if a.name == "tutor")
    tool_names = {getattr(t, "__name__", "") for t in tutor.tools}
    assert {"list_skill_catalog", "find_skills", "load_module_skills"} <= tool_names


async def test_skill_catalog_and_module_load() -> None:
    from app.tools import library

    catalog = await library.list_skill_catalog()
    assert catalog["status"] == "success"
    assert catalog["total"] > 0
    modules = {item["module"] for item in catalog["modules"]}
    assert any("资料分析" in item for item in modules)

    loaded = await library.load_module_skills("资料分析")
    assert loaded["status"] == "success"
    assert loaded["count"] > 0
    assert all(skill["module"] == "资料分析" for skill in loaded["skills"])


def test_skill_sources_endpoint() -> None:
    with TestClient(app) as client:
        body = client.get("/api/knowledge/skill-sources").json()
        assert "sources" in body and "packs" in body
        assert any(pack["key"] == "huasheng13" for pack in body["packs"])
        assert any(pack["builtin"] for pack in body["packs"])


def test_builtin_skill_pack_import() -> None:
    with TestClient(app) as client:
        response = client.post(
            "/api/knowledge/skill-sources/import",
            json={"use_builtin": True},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["status"] == "success"
        assert body["total"] > 100

        sources = client.get("/api/knowledge/skill-sources").json()["sources"]
        entry = next(s for s in sources if s["source"] == "huasheng13")
        assert entry["count"] == body["total"]
        assert entry["file_count"] > 0


def test_skill_pack_rejects_bad_repo() -> None:
    with TestClient(app) as client:
        response = client.post(
            "/api/knowledge/skill-sources/import",
            json={"repo": "not-a-url"},
        )
        assert response.status_code == 400


def test_question_bank_endpoints() -> None:
    with TestClient(app) as client:
        rows = client.get("/api/questions", params={"limit": 5}).json()
        assert rows
        first = rows[0]
        assert "stem" in first and "tags" in first

        tags = client.get("/api/questions/tags").json()
        assert tags["total"] > 0
        assert tags["modules"]

        updated = client.patch(
            f"/api/questions/{first['id']}",
            json={"tags": ["牛吃草", "工程问题"], "difficulty": 4},
        )
        assert updated.status_code == 200
        body = updated.json()
        assert body["tags"] == ["牛吃草", "工程问题"]
        assert body["difficulty"] == 4

        filtered = client.get(
            "/api/questions", params={"tag": "牛吃草"}
        ).json()
        assert any(item["id"] == first["id"] for item in filtered)

        bad = client.patch(
            f"/api/questions/{first['id']}", json={"tags": []}
        )
        assert bad.status_code == 200
        client.patch(
            f"/api/questions/{first['id']}",
            json={"tags": first["tags"], "difficulty": first["difficulty"]},
        )


def test_question_bank_revision_preserves_exam_and_normalizes_multi_answers() -> None:
    import asyncio
    from uuid import uuid4

    from app.db.models import Exam, ExamQuestion, Material, Question
    from app.db.session import SessionLocal
    from app.exams.grading import _objective_correct
    from app.schemas.settings import LlmSettings
    from app.services.question_extraction import extract_questions

    key = uuid4().hex
    question_id, exam_id, material_id = f"q-{key}", key, key
    options = [{"key": label, "text": label} for label in "ABCD"]

    async def seed():
        async with SessionLocal() as db:
            db.add_all([
                Material(id=material_id, title="整改测试", filename="fixture.pdf"),
                Exam(id=exam_id, question_count=1),
                Question(
                    id=question_id, type="multiple", stem="检查重复识别保留试卷",
                    options_json=json.dumps(options), answer_json='{"value":"A、B"}',
                    tags_json='["长标签"]', source="material", material_id=material_id,
                ),
                Question(
                    id=f"review-{key}", stem="待复核",
                    material_id=material_id, quality_status="needs_review",
                ),
                Question(
                    id=f"original-{key}", stem="原卷", source="paper_set_original",
                    material_id=material_id, quality_status="source_only",
                ),
                ExamQuestion(id=key, exam_id=exam_id, question_id=question_id),
            ])
            await db.commit()
            result = await extract_questions(db, material_id, LlmSettings())
            assert result["questions"] == 0
            assert await db.get(Question, question_id) is not None

    async def verify_revision(replacement_id: str):
        async with SessionLocal() as db:
            old = await db.get(Question, question_id)
            new = await db.get(Question, replacement_id)
            assert old.quality_status == "archived"
            assert _objective_correct(old, ["A", "B"], "A、B")
            assert json.loads(new.answer_json) == {"value": ["B", "D"]}
            assert _objective_correct(new, ["D", "B"], ["B", "D"])

    with TestClient(app) as client:
        asyncio.run(seed())
        params = {"material_id": material_id, "limit": 1}
        assert client.get("/api/questions/page", params=params).json()["total"] == 1
        assert client.get("/api/questions/page", params={**params, "offset": 1}).json()["items"] == []
        assert client.get("/api/questions/page", params={**params, "tag": "标签"}).json()["total"] == 0
        for view in ("review", "original"):
            assert client.get("/api/questions/page", params={**params, "view": view}).json()["total"] == 1
        assert client.delete(f"/api/materials/{material_id}").status_code == 409
        assert client.patch(f"/api/questions/{question_id}", json={"options": [options[0]] * 2}).status_code == 422
        result = client.patch(f"/api/questions/{question_id}", json={"answer": "D、B"})
        assert result.status_code == 200, result.text
        replacement = result.json()
        assert replacement["id"] != question_id
        asyncio.run(verify_revision(replacement["id"]))
        assert client.delete(f"/api/questions/{replacement['id']}").status_code == 200
        assert client.get("/api/questions/page", params=params).json()["total"] == 0
        exam = client.get(f"/api/exams/{exam_id}").json()
        assert [item["id"] for item in exam["questions"]] == [question_id]


def test_question_identity_and_mixed_pdf_visual_review_pages() -> None:
    from app.db.models import Chunk
    from app.services.question_identity import text_fingerprint
    from app.services.vision_questions import visual_review_pages

    shared = "共用材料" * 30
    options = '[{"key":"A","text":"甲"},{"key":"B","text":"乙"}]'
    assert text_fingerprint(shared + "问去年销量", options) != text_fingerprint(shared + "问今年利润", options)
    assert text_fingerprint("1. 选出答案", options) == text_fingerprint("2、 选出答案", options)
    text = "这是一页内容完整的文字题，以下是经过识别和校验的题干正文及其文字选项。" * 4
    assert visual_review_pages(
        [Chunk(page=1, content=text), Chunk(page=2, content=text + "根据下表回答问题。")],
        complete_pages={1, 2}, incomplete_pages=set(), page_count=3,
    ) == [2, 3]


def test_exam_generate_filters_by_tag() -> None:
    with TestClient(app) as client:
        client.patch(
            "/api/questions/q-tag-test",
            json={},
        )  # 不存在时返回 404，忽略
        rows = client.get("/api/questions/page", params={"view": "ready"}).json()["items"]
        target = next(item for item in rows if not item["paper_set_id"])
        client.patch(
            f"/api/questions/{target['id']}", json={"tags": ["独特标签XYZ"]}
        )
        exam = client.post(
            "/api/exams/generate",
            json={
                "subject": target["subject"],
                "module": target["module"],
                "question_count": 3,
                "duration_minutes": 10,
                "difficulty": "mixed",
                "tags": ["独特标签XYZ"],
            },
        )
        assert exam.status_code == 200
        assert exam.json()["question_count"] >= 1
        client.patch(
            f"/api/questions/{target['id']}", json={"tags": target["tags"]}
        )


def test_exam_generation_does_not_cross_modules() -> None:
    import asyncio

    from app.db.models import Question
    from app.db.session import SessionLocal

    with TestClient(app) as client:
        missing = client.post(
            "/api/exams/generate",
            json={
                "subject": "行测",
                "module": "判断推理",
                "question_count": 5,
                "duration_minutes": 10,
                "difficulty": "medium",
                "tags": ["绝对没有的标签ZZZ"],
            },
        )
        assert missing.status_code == 400
        assert "没有" in missing.json()["detail"]

        async def seed() -> None:
            async with SessionLocal() as db:
                db.add(
                    Question(
                        id="q-test-figure",
                        type="single",
                        subject="行测",
                        module="判断推理",
                        knowledge_point_id="xingce-panduan-tuxing",
                        knowledge_point_name="图形推理",
                        stem="测试图形推理题：选出与题干规律相同的一项。",
                        options_json=json.dumps(
                            [
                                {"key": "A", "text": "甲"},
                                {"key": "B", "text": "乙"},
                                {"key": "C", "text": "丙"},
                                {"key": "D", "text": "丁"},
                            ],
                            ensure_ascii=False,
                        ),
                        answer_json=json.dumps({"value": "A"}),
                        difficulty=3,
                        quality_status="approved",
                        tags_json=json.dumps(
                            ["图形推理"], ensure_ascii=False
                        ),
                        source="test",
                    )
                )
                await db.commit()

        asyncio.run(seed())

        generated = client.post(
            "/api/exams/generate",
            json={
                "subject": "行测",
                "module": "判断推理",
                "question_count": 1,
                "duration_minutes": 10,
                "difficulty": "medium",
                "tags": ["图推"],
            },
        )
        assert generated.status_code == 200
        exam = generated.json()
        assert exam["module"] == "判断推理"
        take = client.get(f"/api/exams/{exam['id']}").json()
        assert any(
            "测试图形推理题" in question["stem"]
            for question in take["questions"]
        )

        alias = client.post(
            "/api/exams/generate",
            json={
                "subject": "行测",
                "module": "图形推理",
                "question_count": 1,
                "duration_minutes": 10,
                "difficulty": "medium",
            },
        )
        assert alias.status_code == 200
        assert alias.json()["module"] == "判断推理"

        short = client.post(
            "/api/exams/generate",
            json={
                "subject": "行测",
                "module": "判断推理",
                "question_count": 3,
                "duration_minutes": 10,
                "difficulty": "medium",
                "tags": ["图形推理"],
            },
        )
        assert short.status_code == 200
        assert short.json()["question_count"] == 1
        assert "不足" in short.json()["warning"]


def test_ai_exam_prompt_focuses_on_tags() -> None:
    from app.exams.ai_generator import _build_prompt

    prompt = _build_prompt(
        "行测",
        "判断推理",
        5,
        "medium",
        [{"id": "xingce-panduan-tuxing", "name": "图形推理"}],
        [
            {
                "title": "图形推理题库",
                "url": "https://example.com/tuxing",
                "date": "",
                "content": "图形推理题示例",
            }
        ],
        ["图形推理"],
    )
    assert "本次重点题型：图形推理" in prompt
    assert "只摘录文字描述完整的图形推理题" in prompt
    assert "不得自己编写" in prompt
    assert "source_index" in prompt


def test_ai_questions_must_be_grounded_in_web_sources() -> None:
    from app.exams.ai_generator import _extract_questions, _normalize_question

    sources = [
        {
            "title": "行测题库页",
            "url": "https://example.com/questions",
            "date": "",
            "content": (
                "1. 某地区2025年生产总值为1630亿元，同比增长9%。"
                "2024年生产总值约为多少？A. 1450亿元 B. 1495亿元 "
                "C. 1520亿元 D. 1540亿元 答案：B"
            ),
        }
    ]
    kp_options = [{"id": "xingce-ziliao", "name": "资料分析"}]
    raw = {
        "stem": "某地区2025年生产总值为1630亿元，同比增长9%。2024年生产总值约为多少？",
        "options": [
            {"key": "A", "text": "1450亿元"},
            {"key": "B", "text": "1495亿元"},
            {"key": "C", "text": "1520亿元"},
            {"key": "D", "text": "1540亿元"},
        ],
        "answer": "B",
        "source_index": 1,
        "knowledge_point_id": "xingce-ziliao",
    }
    question = _normalize_question(
        raw,
        subject="行测",
        module="资料分析",
        kp_options=kp_options,
        difficulty="medium",
        index=0,
        sources=sources,
    )
    assert question is not None
    assert question["source"] == "web"
    assert "example.com/questions" in question["explanation"]

    no_source = {**raw}
    no_source.pop("source_index")
    assert (
        _normalize_question(
            no_source,
            subject="行测",
            module="资料分析",
            kp_options=kp_options,
            difficulty="medium",
            index=0,
            sources=sources,
        )
        is None
    )

    invented = {**raw, "stem": "完全自己编的题目，资料里没有这句话。"}
    assert (
        _normalize_question(
            invented,
            subject="行测",
            module="资料分析",
            kp_options=kp_options,
            difficulty="medium",
            index=0,
            sources=sources,
        )
        is None
    )

    assert _extract_questions('{"questions": []}') == []


def test_rule_tags_are_fine_grained() -> None:
    from app.services.question_extraction import _rule_tags

    tags = _rule_tags("牧场上一片青草，每天牧草匀速生长，可供 10 头牛吃 20 天", "数量关系")
    assert "牛吃草" in tags

    tags = _rule_tags("某项工程，甲单独做 12 天，乙单独做 18 天，合作需要几天", "数量关系")
    assert "工程问题" in tags


def test_split_material_stitches_across_chunks() -> None:
    from app.services.question_extraction import split_material

    chunks = [
        ("c1", "1. 甲说今天去钓鱼，乙说如果甲去他就去。\n\nA. 甲去\nB. 乙去"),
        ("c2", "C. 丙去\nD. 三人都不去"),
        ("c3", "2. 第二题的题干足够长，可以构成一道题。\n\nA. 甲\nB. 乙\nC. 丙\nD. 丁"),
    ]
    pairs = split_material(chunks, limit=10)
    assert len(pairs) == 2
    assert all(len(block) >= 30 for _, block in pairs)
    assert "C. 丙去" in pairs[0][1]


def test_fill_missing_recovers_blocks_llm_skipped() -> None:
    from app.services.question_extraction import _fill_missing

    blocks = [
        "1. 这是第一道题的题干内容，选项完整。\nA. 甲\nB. 乙\nC. 丙\nD. 丁",
        "图表页乱码 | 1200 | 1205 | 1210 |",
        "2. 这是第二道题的题干内容，选项完整。\nA. 子\nB. 丑\nC. 寅\nD. 卯",
    ]
    items = [{"chunk_index": 0, "stem": "已识别", "options": [{"key": "A", "text": "甲"}]}]
    out = _fill_missing(blocks, items)
    assert [item["chunk_index"] for item in out] == [0, 2]


def test_answer_key_material_is_not_extracted() -> None:
    from app.services.question_extraction import _is_answer_key

    textbook = [
        (
            "1. 某牧场有牛若干，草量匀速生长，可供 10 头牛吃 20 天。\n"
            "A. 5 天\nB. 10 天\nC. 15 天\nD. 20 天\n"
            "2. 某项工程甲单独做 12 天完成。\nA. 1\nB. 2\nC. 3\nD. 4"
        )
    ]
    assert not _is_answer_key(textbook)

    answer_key = [
        "1. 某牧场有牛若干。\nA. 5\nB. 10\nC. 15\nD. 20\n【参考答案】A\n【题型分类】数量关系\n【实战解析】……"
    ] * 8
    assert _is_answer_key(answer_key)


def test_stem_fingerprint_ignores_numbering_and_punctuation() -> None:
    from app.services.question_extraction import _stem_fingerprint

    left = "12. 某知名跨国公司的总部员工中，所有懂英语的员工都不精通印尼语。"
    right = "某知名跨国公司的总部员工中 所有懂英语的员工都不精通印尼语"
    assert _stem_fingerprint(left) == _stem_fingerprint(right)
    assert _stem_fingerprint(left) != _stem_fingerprint("另一道完全不同的题目题干内容")


def test_answer_key_detector_ignores_graded_textbook() -> None:
    from app.services.material_classifier import detect_answer_key

    # 题本偶尔带一小节解析，但主体是题干和选项，不该被判成解析篇
    textbook = "\n".join(
        f"{i}. 题干第{i}题，选项如下：\nA. 甲\nB. 乙\nC. 丙\nD. 丁\n【解析】这里是简要说明。"
        for i in range(1, 40)
    )
    verdict = detect_answer_key([textbook])
    assert verdict.is_answer_key is False, verdict.hits


def test_answer_key_detector_flags_explanation_book() -> None:
    from app.services.material_classifier import detect_answer_key

    book = "\n".join(
        f"{i}. 题干第{i}题：\nA. 甲\nB. 乙\nC. 丙\nD. 丁\n"
        f"【参考答案】A\n【题型分类】削弱型\n【实战解析】A 选项，说明理由。综上，答案为 A 选项。"
        f"\n花生批注：注意这里的坑。"
        for i in range(1, 25)
    )
    verdict = detect_answer_key([book])
    assert verdict.is_answer_key is True
    assert "参考答案标记" in verdict.reason


def test_sqlite_uses_wal_and_busy_timeout() -> None:
    """WAL 让批量写入期间读请求照常返回；busy_timeout 防止请求无限挂起。"""
    import asyncio

    from sqlalchemy import text

    from app.db.session import engine

    async def read_pragmas() -> dict[str, str]:
        async with engine.connect() as conn:
            return {
                name: str((await conn.execute(text(f"PRAGMA {name}"))).scalar())
                for name in ("journal_mode", "busy_timeout")
            }

    pragmas = asyncio.run(read_pragmas())
    assert pragmas["journal_mode"].lower() == "wal"
    assert int(pragmas["busy_timeout"]) > 0


def test_db_busy_returns_readable_error() -> None:
    """写锁占满时给 503 和可读提示，而不是让请求挂到前端超时。"""
    import asyncio

    from sqlalchemy.exc import OperationalError

    from app.main import handle_db_busy

    exc = OperationalError("UPDATE", {}, Exception("database is locked"))
    response = asyncio.run(handle_db_busy(None, exc))
    assert response.status_code == 503
    assert "稍后重试" in response.body.decode()


def test_manual_knowledge_unit_without_material() -> None:
    """手动新增的知识条目没有来源资料，material_id / chunk_id 为空也要能存。"""
    with TestClient(app) as client:
        created = client.post(
            "/api/knowledge/units",
            json={
                "title": "牛吃草的三种变形",
                "summary": "草量增长、牛数变化、混合吃草",
                "steps": ["设原有草量", "求每天增长量", "代入求解"],
                "pitfalls": ["忽略草量增长"],
                "knowledge_point_name": "牛吃草",
            },
        )
        assert created.status_code == 200, created.text
        unit = created.json()
        assert unit["title"] == "牛吃草的三种变形"
        assert unit["material_id"] in (None, "")
        assert unit["steps"] == ["设原有草量", "求每天增长量", "代入求解"]
        assert unit["status"] == "draft"

        listed = client.get("/api/knowledge/units", params={"limit": 50}).json()
        assert any(item["id"] == unit["id"] for item in listed)

        empty = client.post("/api/knowledge/units", json={"title": "   "})
        assert empty.status_code == 400


def test_report_tool_reads_specific_attempt() -> None:
    """从报告页跳转时带着 attempt_id，改卷老师要读那一份而不是最近一份。"""
    import asyncio

    from app.db.session import SessionLocal
    from app.exams.service import get_latest_attempt_report

    async def run() -> None:
        async with SessionLocal() as db:
            missing = await get_latest_attempt_report(db, "pytest-user", "no-such-id")
            assert missing["status"] in ("empty", "success")

    asyncio.run(run())


def test_tool_prefers_active_attempt_from_state() -> None:
    import asyncio

    from app.tools.exam import get_latest_attempt_report

    class Ctx:
        def __init__(self, state):
            self.state = state

    captured = {}

    async def fake_report(db, user_id, attempt_id=""):
        captured["attempt_id"] = attempt_id
        return {"status": "empty", "report": None}

    import app.tools.exam as exam_tools

    original = exam_tools.latest_report
    exam_tools.latest_report = fake_report
    try:
        ctx = Ctx({"user_id": "u1", "active_attempt_id": "att-123"})
        asyncio.run(get_latest_attempt_report(ctx))
        assert captured["attempt_id"] == "att-123"

        ctx.state.pop("active_attempt_id")
        asyncio.run(get_latest_attempt_report(ctx))
        assert captured["attempt_id"] == ""
    finally:
        exam_tools.latest_report = original


def test_continue_with_skips_counselor() -> None:
    """续接指定老师时，本轮直接由 TA 回答，不再经辅导员转接。"""
    from app.agents.factory import create_root_agent
    from app.schemas.settings import LlmSettings

    llm = LlmSettings(api_base="https://example.com/v1", api_key="k", default_model="t")
    direct = create_root_agent(llm, continue_with="grader")
    assert direct.name == "grader"

    unknown = create_root_agent(llm, continue_with="nobody")
    assert unknown.name == "counselor"

    normal = create_root_agent(llm)
    assert normal.name == "counselor"


def test_question_validation_rejects_bad_questions() -> None:
    """方案任务一的验收用例：判不了分的题不能进可组卷池。"""
    from app.services.question_validation import check_question

    opts = '[{"key":"A","text":"甲"},{"key":"B","text":"乙"},{"key":"C","text":"丙"},{"key":"D","text":"丁"}]'

    # 无答案单选
    ok, reason = check_question(
        qtype="single", stem="这是一道正常的题目吗？",
        options_json=opts, answer_json="{}",
    )
    assert not ok and "答案缺失" in reason

    # 答案 E 但只有 A-D
    ok, reason = check_question(
        qtype="single", stem="这是一道正常的题目吗？",
        options_json=opts, answer_json='{"value":"E"}',
    )
    assert not ok and "不在选项中" in reason

    # 选项不足（图表题没识别出来）
    ok, reason = check_question(
        qtype="single", stem="根据下图回答问题",
        options_json='[{"key":"A","text":"甲"}]',
        answer_json='{"value":"A"}',
    )
    assert not ok and "选项不足" in reason

    # 合格
    ok, _ = check_question(
        qtype="single", stem="这是一道正常的题目吗？",
        options_json=opts, answer_json='{"value":"B"}',
    )
    assert ok

    # 主观题缺评分细则
    ok, reason = check_question(
        qtype="short", stem="请简述你的看法",
        options_json="[]", answer_json='{"reference":"要点"}', rubric_json="[]",
    )
    assert not ok and "细则" in reason


def test_unanswered_objective_is_not_correct() -> None:
    """未作答不能判对——原来是 str('') == str('') 白送分。"""
    from app.db.models import Question
    from app.exams.grading import _objective_correct

    q = Question(
        id="q1", type="single", subject="行测", module="资料分析",
        stem="题干", options_json='[{"key":"A","text":"甲"},{"key":"B","text":"乙"}]',
        answer_json="{}",
    )
    # 题库里没有答案的题，学生空着不能算对
    assert _objective_correct(q, "", None) is False
    assert _objective_correct(q, "", "") is False

    q.answer_json = '{"value":"A"}'
    assert _objective_correct(q, "", "A") is False   # 空作答
    assert _objective_correct(q, "A", "A") is True
    assert _objective_correct(q, "B", "A") is False


def test_scope_planning_covers_every_chunk() -> None:
    """范围清单必须覆盖全书，不能像原来那样只取前若干块。"""
    from app.db.models import Chunk
    from app.services.extract_scopes import plan_scopes

    chunks = [
        Chunk(
            id=f"c{i}", material_id="m1", chunk_index=i,
            content="x" * 400, content_hash="",
            heading_path=f"章节{i // 3}", page=i + 1,
        )
        for i in range(30)
    ]
    plans = plan_scopes(chunks)
    covered = {cid for plan in plans for cid in plan.chunk_ids}
    assert len(covered) == 30, "每个分块都要被某个范围覆盖"
    assert len(plans) >= 1
    # 范围之间不重叠
    assert sum(len(p.chunk_ids) for p in plans) == 30


def test_scope_splits_when_section_too_large() -> None:
    """章节过长时要按页段继续切，不能生成一个塞不进模型的范围。"""
    from app.db.models import Chunk
    from app.services.extract_scopes import SCOPE_CHARS, plan_scopes

    size = SCOPE_CHARS // 2
    chunks = [
        Chunk(
            id=f"c{i}", material_id="m1", chunk_index=i,
            content="y" * size, content_hash="",
            heading_path="同一个大章节", page=i + 1,
        )
        for i in range(6)
    ]
    plans = plan_scopes(chunks)
    assert len(plans) >= 3
    for plan in plans:
        assert len(plan.chunk_ids) * size <= SCOPE_CHARS + size


def test_evidence_check_catches_fabrication() -> None:
    """模型编的页码和原文短句要能被识别出来。"""
    from app.rag.evidence import check_evidence

    pages = {5: "截位直除时分母截前三位，分子按同比例截位，再直接相除。"}

    ok = check_evidence(
        {"page": 5, "quote": "分母截前三位"}, pages, allowed_pages={5}
    )
    assert ok.ok

    bad = check_evidence(
        {"page": 99, "quote": "分母截前三位"}, pages, allowed_pages={5}
    )
    assert not bad.ok and "范围" in bad.reason

    bad = check_evidence(
        {"page": 5, "quote": "这句原文里根本不存在"}, pages, allowed_pages={5}
    )
    assert not bad.ok and "找不到" in bad.reason

    bad = check_evidence({"page": 5, "quote": "截位"}, pages, allowed_pages={5})
    assert not bad.ok

    ok = check_evidence({"page": 0, "quote": ""}, pages)
    assert ok.ok

    assert not check_evidence(None, pages).ok


def test_evidence_accepts_wrong_page_but_real_quote() -> None:
    """页码标错但原文确实在资料里，应该保留而不是判死。"""
    from app.rag.evidence import check_evidence

    pages = {
        3: "附录一公式速查表",
        7: "截位直除时分母截前三位，分子按同比例截位，再直接相除。",
    }
    verdict = check_evidence(
        {"page": 3, "quote": "分母截前三位"}, pages, allowed_pages={3, 7}
    )
    assert verdict.ok
    assert "第 7 页" in verdict.reason

    # 原文哪一页都找不到，才是真编造
    bad = check_evidence(
        {"page": 3, "quote": "这句原文整份资料里都没有"}, pages, allowed_pages={3, 7}
    )
    assert not bad.ok


def _paper_vision_payload() -> dict:
    return {
        "page_warnings": [],
        "questions": [
            {
                "number": "1",
                "type": "single",
                "stem": "1+1 等于几？",
                "options": [
                    {"key": "A", "text": "1"},
                    {"key": "B", "text": "2"},
                ],
                "student_answer": {"value": "B", "confidence": 0.9},
                "correct_answer": {"value": "B"},
                "score": 3,
                "max_score": 3,
                "confidence": 0.95,
                "bbox": [0.1, 0.1, 0.9, 0.3],
                "comment": "回答正确。",
                "tags": ["算术"],
            },
            {
                "number": "2",
                "type": "short",
                "stem": "简述加法交换律。",
                "student_answer": {"text": "a+b=b+a"},
                "correct_answer": {"reference": "a+b=b+a"},
                "rubric": [
                    {"point": "写出交换律", "keywords": ["a+b"], "score": 8}
                ],
                "score": 6,
                "max_score": 8,
                "confidence": 0.8,
                "bbox": [0.1, 0.4, 0.9, 0.7],
                "comment": "要点基本完整。",
            },
        ],
    }


def test_paper_grading_flow(tmp_path, monkeypatch) -> None:
    from PIL import Image

    from app.services import paper_grading
    from app.services.vision import VisionResult

    async def fake_vision_json(*args, **kwargs):
        return VisionResult(payload=_paper_vision_payload(), model="mock-vision")

    monkeypatch.setattr(paper_grading, "vision_json", fake_vision_json)
    monkeypatch.setattr(paper_grading, "vision_configured", lambda llm: True)

    image_path = tmp_path / "paper.jpg"
    Image.new("RGB", (900, 1200), "white").save(image_path)

    user = "pytest-paper"
    with TestClient(app) as client:
        paper = client.post(
            "/api/paper-gradings",
            json={
                "user_id": user,
                "client_token": "paper-flow-token",
                "title": "纸卷测试",
                "subject": "行测",
                "module": "数量关系",
                "duration_minutes": 20,
            },
        ).json()
        repeated = client.post(
            "/api/paper-gradings",
            json={
                "user_id": user,
                "client_token": "paper-flow-token",
                "title": "纸卷测试",
                "subject": "行测",
                "module": "数量关系",
                "duration_minutes": 20,
            },
        )
        assert repeated.status_code == 200
        assert repeated.json()["id"] == paper["id"]
        duplicate = client.post(
            "/api/paper-gradings",
            json={
                "user_id": user,
                "title": " 纸卷测试 ",
                "subject": "行测",
                "module": "数量关系",
                "duration_minutes": 20,
            },
        )
        assert duplicate.status_code == 400
        assert "同名" in duplicate.json()["detail"]
        with image_path.open("rb") as handle:
            upload = client.post(
                f"/api/paper-gradings/{paper['id']}/pages",
                files={"file": ("paper.jpg", handle, "image/jpeg")},
                data={"order_index": "1"},
                params={"user_id": user},
            )
        assert upload.status_code == 200, upload.text
        page_payload = upload.json()
        for key in (
            "id",
            "order_index",
            "width",
            "height",
            "status",
            "error",
            "image_url",
        ):
            assert key in page_payload
        with image_path.open("rb") as handle:
            reupload = client.post(
                f"/api/paper-gradings/{paper['id']}/pages",
                files={"file": ("paper.jpg", handle, "image/jpeg")},
                data={"order_index": "1"},
                params={"user_id": user},
            )
        assert reupload.status_code == 200, reupload.text
        assert reupload.json()["id"] == page_payload["id"]
        assert (
            client.get(
                f"/api/paper-gradings/{paper['id']}",
                params={"user_id": user},
            ).json()["page_count"]
            == 1
        )
        assert client.post(
            f"/api/paper-gradings/{paper['id']}/process",
            params={"user_id": user},
        ).status_code == 200

        payload: dict = {}
        for _ in range(200):
            payload = client.get(
                f"/api/paper-gradings/{paper['id']}",
                params={"user_id": user},
            ).json()
            if payload.get("status") in {"needs_review", "failed"}:
                break
            time.sleep(0.2)
        assert payload.get("status") == "needs_review", payload
        questions = payload["questions"]
        assert len(questions) == 2
        assert questions[0]["crop_url"]

        for question in questions:
            response = client.patch(
                f"/api/paper-gradings/{paper['id']}/questions/{question['id']}",
                params={"user_id": user},
                json={"knowledge_point_id": "xingce-shuliang-yunsuan"},
            )
            assert response.status_code == 200, response.text
            assert response.json()["page_order"] == question["page_order"]

        commit = client.post(
            f"/api/paper-gradings/{paper['id']}/commit",
            params={"user_id": user},
        )
        assert commit.status_code == 200, commit.text
        for _ in range(200):
            payload = client.get(
                f"/api/paper-gradings/{paper['id']}",
                params={"user_id": user},
            ).json()
            if payload.get("status") in {"committed", "failed"}:
                break
            time.sleep(0.2)
        assert payload.get("status") == "committed", payload
        result = payload["result"]
        assert result["exam_id"] and result["attempt_id"]

        report = client.get(
            f"/api/attempts/{result['attempt_id']}/report"
        ).json()
        assert report["score"] == 9.0
        assert report["total_score"] == 11.0
        assert all(item["image_url"] for item in report["questions"])

        bank = client.get("/api/questions", params={"search": "1+1"}).json()
        assert any(
            item["source"] == "paper" and item["image_url"] for item in bank
        )

        removed = client.delete(
            f"/api/paper-gradings/{paper['id']}",
            params={"user_id": user},
        )
        assert removed.status_code == 200, removed.text
        assert (
            client.get(
                f"/api/paper-gradings/{paper['id']}",
                params={"user_id": user},
            ).status_code
            == 404
        )
        listed = client.get(
            "/api/paper-gradings", params={"user_id": user}
        ).json()
        assert all(item["id"] != paper["id"] for item in listed)
        assert client.get(f"/api/exams/{result['exam_id']}").status_code == 200

        overview = client.get(
            "/api/analytics/overview", params={"user_id": user}
        ).json()
        assert overview["stats"]["attempts"] >= 1


def test_answer_key_parser_and_title_matching() -> None:
    from app.services.answer_key import (
        load_set_answers,
        match_answer_sections,
        parse_answer_text,
    )

    sections = parse_answer_text(
        "套题训练1\n1-5 BBDCC\n6-10 CBCAD\n\n套题训练 2\n1-5 CDCBA\n"
    )
    assert sections["套题训练1"] == {
        1: "B",
        2: "B",
        3: "D",
        4: "C",
        5: "C",
        6: "C",
        7: "B",
        8: "C",
        9: "A",
        10: "D",
    }
    matched = match_answer_sections(
        sections, ["套题训练 1", "套题训练 2"]
    )
    assert matched["套题训练 1"] == sections["套题训练1"]
    assert matched["套题训练 2"] == sections["套题训练 2"]
    assert load_set_answers('{"1": "B", "2": "AC"}') == {
        1: "B",
        2: "AC",
    }


def test_numbered_practice_answer_sections_rejoin_without_mixing_suites():
    from app.services.answer_key import match_answer_sections, missing_answer_numbers

    matched = match_answer_sections({
        "练习题２９": {1: "A", 2: "B"},
        "练习题29套": {2: "C", 3: "D"},
        "练习题290": {1: "D"},
        "模拟题30": {1: "C"},
    }, ["练习题 29 套", "练习题 30 套"])
    assert matched == {"练习题 29 套": {1: "A", 3: "D"}}
    assert missing_answer_numbers(matched["练习题 29 套"]) == {2}


def test_paper_set_page_ranges() -> None:
    from app.services.paper_sets import DetectedSection, _build_ranges

    sections = [
        DetectedSection("考点刷题 1", 1),
        DetectedSection("套题训练 1", 54),
        DetectedSection("套题训练 2", 60),
    ]
    ranges = _build_ranges(sections, 2, 65)
    assert [
        (section.title, start, end) for section, start, end in ranges
    ] == [
        ("考点刷题 1", 3, 55),
        ("套题训练 1", 56, 61),
        ("套题训练 2", 62, 65),
    ]


def test_paper_set_payload_normalization() -> None:
    from app.services.paper_set_extraction import _parse_payload

    box = [0.1, 0.2, 0.9, 0.4]
    options = [{"key": key, "text": key} for key in "ABCD"]
    payload = {
        "materials": [
            {"index": 5, "regions": [{"pdf_page": 17, "bbox": box}]},
        ],
        "questions": [
            {
                "no": 10,
                "material_index": 5,
                "stem": "社会物流总额",
                "options": options,
                "regions": [{"pdf_page": 17, "bbox": box}],
            },
            {
                "no": 3,
                "stem": "服装出口",
                "options": options,
                "regions": [
                    {"pdf_page": 14, "bbox": box},
                    {"pdf_page": 15, "bbox": box},
                ],
            },
            {
                "no": 4,
                "stem": "数字经济",
                "options": options,
                "page": 13,  # 旧格式的印刷页码不能当作 PDF 页号。
                "bbox": box,
            },
            {
                "no": 5,
                "stem": "错误的跨页范围",
                "options": options,
                "regions": [
                    {"pdf_page": 15, "bbox": box},
                    {"pdf_page": 18, "bbox": box},
                ],
            },
        ],
    }
    materials, questions = _parse_payload(payload, {14, 15, 16, 17})
    assert materials[0]["regions"] == [{"pdf_page": 17, "bbox": box}]
    assert [item["no"] for item in questions] == [3, 4, 5, 10]
    assert [part["pdf_page"] for part in questions[0]["regions"]] == [14, 15]
    assert questions[0]["material_group"] == -1
    assert questions[1]["regions"] == questions[2]["regions"] == []
    assert questions[3]["material_group"] == 0
    assert questions[3]["regions"] == [{"pdf_page": 17, "bbox": box}]
    assert len(questions[3]["options"]) == 4


def test_crop_question_pages_stitches_only_requested_regions(tmp_path) -> None:
    from PIL import Image

    from app.services.paper_images import crop_question_pages

    first, second, result = (tmp_path / name for name in ("first.png", "second.png", "q.jpg"))
    for path, color in ((first, "red"), (second, "blue")):
        Image.new("RGB", (100, 100), color).save(path)

    assert crop_question_pages(
        [(first, [0.0, 0.8, 1.0, 1.0]), (second, [0.0, 0.0, 1.0, 0.3])],
        result,
    )
    with Image.open(result) as image:
        assert image.size == (100, 62)
        assert image.getpixel((50, 10))[0] > 240
        assert min(image.getpixel((50, 25))) > 240
        assert image.getpixel((50, 50))[2] > 240

    assert not crop_question_pages([(first, [0.1, 0.1, 0.1, 0.3])], result)
    with Image.open(result) as image:
        assert image.size == (100, 62)


def test_visual_crop_keeps_vertical_bounds_and_does_not_widen_columns() -> None:
    from app.services.paper_set_extraction import _widen_visual_regions

    wide = {"pdf_page": 29, "bbox": [0.13, 0.48, 0.83, 0.908]}
    column = {"pdf_page": 30, "bbox": [0.08, 0.12, 0.47, 0.48]}
    assert _widen_visual_regions([wide, column]) == [
        {"pdf_page": 29, "bbox": [0.045, 0.48, 0.955, 0.908]}, column,
    ]
    assert wide["bbox"][2] == 0.83


@pytest.mark.asyncio
async def test_paper_crop_verification_rejects_wrong_and_incomplete_crops(tmp_path, monkeypatch):
    from app.services import paper_set_verification as verification
    from app.services.vision import VisionResult

    options = {"A": "1.5个百分点", "B": "2.5个百分点", "C": "3.5个百分点", "D": "4.5个百分点"}
    question = {
        "no": 7,
        "stem": "问题：根据上述材料，下列推断正确的是：",
        "options": [{"key": key, "text": text} for key, text in options.items()],
        "needs_material": False,
    }
    match = {
        "slot": 0, "printed_no": 7, "stem": question["stem"], "options": options,
        "complete": True, "other_question": False, "self_contained": True,
    }
    response = match
    candidate = {"question": question, "image": tmp_path / "q7.jpg", "material": None}

    async def read_crop(*args, **kwargs):
        assert kwargs["image_paths"] == [candidate["image"]]
        assert question["stem"] not in kwargs["prompt"]
        return VisionResult(
            payload={"items": [response]}, model="test", prompt_tokens=1,
            completion_tokens=1, truncated=False, raw="",
        )

    monkeypatch.setattr(verification, "vision_json", read_crop)
    for response, expected in (
        (match, ""),
        ({**match, "printed_no": 1}, "裁图的印刷题号不符"),
        ({**match, "complete": False}, "裁图有缺失"),
        ({**match, "options": {**options, "A": "15个百分点"}}, "A 选项不符"),
        ({**match, "self_contained": False}, "缺少作答所需的材料"),
    ):
        errors, _, _ = await verification.verify_paper_crops(None, [candidate], "test")
        assert expected in errors[7] if expected else errors[7] == ""

    assert verification.verification_error(
        {**candidate, "material": tmp_path / "wrong-material.jpg"},
        {**match, "material_matches": False},
    ) == "题目材料缺失或与本题不匹配"

    material = "2025年新能源汽车产销量分别为1662.6万辆和1649万辆。"
    with_inline_material = {
        **candidate,
        "question": {**question, "stem": material + question["stem"]},
    }
    assert verification.verification_error(
        with_inline_material, {**match, "inline_material": material}
    ) == ""
    assert "题前材料缺失" in verification.verification_error(with_inline_material, match)
    assert "题前材料缺失" in verification.verification_error(
        with_inline_material, {**match, "inline_material": material.replace("1662.6", "16626")}
    )

    caption = "2020年7月～2021年6月我国原油进口量变动情况"
    with_chart = {
        **candidate,
        "question": {**question, "stem": f"{material}图 {caption}。{question['stem']}"},
    }
    chart_reading = {
        **match,
        "inline_material": material,
        "visual_caption": caption,
        "visual_complete": True,
    }
    assert verification.verification_error(with_chart, chart_reading) == ""
    assert "边界不完整" in verification.verification_error(
        with_chart, {**chart_reading, "visual_complete": False}
    )
    assert "图表标题" in verification.verification_error(
        with_chart, {**chart_reading, "visual_caption": caption.replace("2020", "2022")}
    )
    assert "题前材料缺失" in verification.verification_error(
        with_chart, {**chart_reading, "inline_material": material.replace("1662.6", "16626")}
    )


@pytest.mark.asyncio
async def test_paper_set_relocates_wrong_crop_before_publishing(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from uuid import uuid4

    from PIL import Image
    from sqlalchemy import select

    from app.api.paper_sets import _set_out
    from app.db.models import Material, PaperSet, Question
    from app.db.session import SessionLocal, init_db
    from app.schemas.settings import LlmSettings
    from app.services import paper_set_extraction as extraction
    from app.services import paper_set_verification as verification
    from app.services.vision import VisionResult

    await init_db()
    material_id = uuid4().hex
    set_id = f"ps-{uuid4().hex[:12]}"
    (tmp_path / "source.pdf").touch()
    monkeypatch.setattr(extraction, "DATA_DIR", tmp_path)
    monkeypatch.setattr(extraction, "UPLOAD_DIR", tmp_path)
    pages = []
    for page, color in ((14, "red"), (16, "blue")):
        path = tmp_path / f"page-{page}.png"
        Image.new("RGB", (100, 100), color).save(path)
        pages.append(SimpleNamespace(page=page, path=path))
    monkeypatch.setattr(extraction, "render_pages", lambda *args: pages)

    stem = "问题：根据上述材料，下列推断正确的是："
    choices = dict(zip("ABCD", ["上升", "下降", "不变", "无法判断"], strict=True))
    options = [{"key": key, "text": value} for key, value in choices.items()]
    def region(page):
        return [{"pdf_page": page, "bbox": [0.1, 0.1, 0.9, 0.9]}]

    def result(payload):
        return VisionResult(payload=payload, model="test", prompt_tokens=0,
                            completion_tokens=0, truncated=False, raw="")

    async def locate(*args, **kwargs):
        if "bbox:" in kwargs["session_hint"]:
            return result({"items": [{"no": 7, "regions": region(16)}]})
        return result({"questions": [
            {"no": 7, "stem": stem, "options": options, "regions": region(14)},
            {"no": 8, "stem": stem, "options": options, "regions": []},
        ]})

    async def read_actual_crop(*args, **kwargs):
        with Image.open(kwargs["image_paths"][0]) as image:
            red, _, blue = image.getpixel((10, 10))
        return result({"items": [{
            "slot": 0, "printed_no": 7 if blue > red else 1,
            "stem": stem, "options": choices, "complete": True,
            "other_question": False, "self_contained": True,
        }]})

    monkeypatch.setattr(extraction, "vision_json", locate)
    monkeypatch.setattr(verification, "vision_json", read_actual_crop)
    async with SessionLocal() as db:
        db.add(Material(id=material_id, title="题本", kind="file", file_path="source.pdf"))
        db.add(PaperSet(
            id=set_id, material_id=material_id, title="考点刷题", start_page=14,
            end_page=16, expected_count=2, answer_json='{"7":"A","8":"A"}',
        ))
        await db.commit()
        outcome = await extraction.extract_paper_set(db, set_id, LlmSettings())
        assert outcome["status"] == "partial"
        assert outcome["verified_questions"] == outcome["unverified_questions"] == 1
        rows = list((await db.scalars(
            select(Question).where(Question.paper_set_id == set_id).order_by(Question.question_no)
        )).all())
        assert rows[0].source_page == 16 and rows[0].quality_status == "approved"
        assert rows[1].quality_status == "needs_review" and not rows[1].image_path
        with Image.open(tmp_path / rows[0].image_path) as published:
            assert published.getpixel((10, 10))[2] > 240
        paper_set = await db.get(PaperSet, set_id)
        review = _set_out(paper_set).review_items
        assert [(item.question_no, item.suggested_page) for item in review] == [(8, None)]
        saved = json.loads(paper_set.raw_json)
        pending = next(item for item in saved["questions"] if item["no"] == 8)
        pending["regions"] = region(16)
        paper_set.raw_json = json.dumps(saved)
        assert _set_out(paper_set).review_items[0].suggested_page == 16
        pending["regions"] = region(17)
        paper_set.raw_json = json.dumps(saved)
        assert _set_out(paper_set).review_items[0].suggested_page is None


def test_exam_from_paper_set_and_pool_exclusion() -> None:
    import asyncio
    import uuid

    from app.db.models import Material, PaperSet, Question
    from app.db.session import SessionLocal

    material_id = f"paper-book-{uuid.uuid4().hex[:8]}"
    set_id = f"ps-{uuid.uuid4().hex[:12]}"
    set_question_ids = [
        f"q-set-{set_id[3:]}-{number:02d}" for number in (1, 2)
    ]
    regular_id = f"q-regular-{uuid.uuid4().hex[:8]}"
    options = json.dumps(
        [
            {"key": "A", "text": "1"},
            {"key": "B", "text": "2"},
            {"key": "C", "text": "3"},
            {"key": "D", "text": "4"},
        ],
        ensure_ascii=False,
    )

    async def seed() -> None:
        async with SessionLocal() as db:
            db.add(
                Material(
                    id=material_id,
                    title="测试题本",
                    kind="file",
                    status="ready",
                    doc_kind="paper_book",
                )
            )
            db.add(
                PaperSet(
                    id=set_id,
                    material_id=material_id,
                    title="套题训练 1",
                    order_index=0,
                    start_page=1,
                    end_page=2,
                    expected_count=35,
                    question_count=2,
                    answer_count=35,
                    status="ready",
                    answer_json=json.dumps({str(no): "B" if no == 1 else "C" for no in range(1, 36)}),
                )
            )
            for number, answer in ((1, "B"), (2, "C")):
                db.add(
                    Question(
                        id=set_question_ids[number - 1],
                        type="single",
                        subject="行测",
                        module="资料分析",
                        stem=f"套卷测试题 {number}",
                        options_json=options,
                        answer_json=json.dumps({"value": answer}),
                        source="paper_set",
                        material_id=material_id,
                        paper_set_id=set_id,
                        question_no=number,
                        quality_status="approved",
                    )
                )
            db.add(
                Question(
                    id=f"{set_id}-duplicate",
                    type="single",
                    stem="03、套卷测试题 2",
                    options_json=options,
                    answer_json='{"value":"C"}',
                    source="paper_set",
                    material_id=material_id,
                    paper_set_id=set_id,
                    question_no=3,
                    quality_status="approved",
                )
            )
            db.add(
                Question(
                    id=regular_id,
                    type="single",
                    subject="行测",
                    module="资料分析",
                    stem="普通题库测试题",
                    options_json=options,
                    answer_json=json.dumps({"value": "A"}),
                    source="material",
                    quality_status="approved",
                )
            )
            await db.commit()

    with TestClient(app) as client:
        asyncio.run(seed())
        assert client.get(f"/api/paper-sets/{set_id}").json()["needs_revalidation"]
        legacy = client.post("/api/exams/from-set", json={"set_id": set_id, "presentation": "hybrid"})
        assert legacy.status_code == 400 and "尚未复核" in legacy.json()["detail"]

        async def certify() -> None:
            from app.services.paper_set_verification import VERIFICATION_VERSION

            async with SessionLocal() as db:
                paper_set = await db.get(PaperSet, set_id)
                paper_set.raw_json = json.dumps({
                    "verification_version": VERIFICATION_VERSION,
                    "verified_question_ids": set_question_ids[:1],
                    "questions": [{"no": 2, "regions": [{"pdf_page": 2}]}],
                })
                await db.commit()

        asyncio.run(certify())
        assert client.get(f"/api/paper-sets/{set_id}").json()["verified_question_count"] == 1
        created = client.post(
            "/api/exams/from-set", json={"set_id": set_id, "presentation": "hybrid"}
        )
        assert created.status_code == 200, created.text
        exam = created.json()
        assert exam["source"] == "paper_set"
        assert exam["question_count"] == 35
        assert "34 道题使用 PDF 原页作答" in exam["warning"]
        take = client.get(f"/api/exams/{exam['id']}").json()
        questions = take["questions"]
        assert [item["question_no"] for item in questions] == list(range(1, 36))
        assert not questions[0]["use_original_pdf"]
        assert questions[1]["id"] != set_question_ids[1]
        assert questions[1]["use_original_pdf"] and questions[1]["suggested_pdf_page"] == 2
        assert all(item["use_original_pdf"] for item in questions[1:])
        assert take["source_pdf"] == {"material_id": material_id, "start_page": 1, "end_page": 2, "pdf_url": None}

        started = client.post(f"/api/exams/{exam['id']}/start", params={"user_id": set_id})
        assert started.status_code == 200, started.text
        attempt_id = started.json()["attempt_id"]
        submitted = client.post(f"/api/attempts/{attempt_id}/submit", json={
            "answers": [{"question_id": questions[1]["id"], "response": "C"}],
        })
        assert submitted.status_code == 200, submitted.text
        for _ in range(100):
            report = client.get(f"/api/attempts/{attempt_id}/report").json()
            if report.get("status") == "graded":
                break
            assert report.get("status") == "grading", report
            time.sleep(0.1)
        assert report.get("status") == "graded", report
        assert report["questions"][1]["is_correct"]
        assert report["questions"][1]["correct_answer"] == "C"
        assert report["total_score"] == 105

        again = client.post(
            "/api/exams/from-set", json={"set_id": set_id, "presentation": "hybrid"}
        )
        assert again.json()["id"] == exam["id"]

        generated = client.post(
            "/api/exams/generate",
            json={
                "subject": "行测",
                "module": "资料分析",
                "question_count": 1,
                "duration_minutes": 10,
                "difficulty": "medium",
            },
        )
        assert generated.status_code == 200, generated.text
        pool_take = client.get(
            f"/api/exams/{generated.json()['id']}"
        ).json()
        selected_ids = {item["id"] for item in pool_take["questions"]}
        assert not selected_ids & {item["id"] for item in questions}


def test_original_pdf_exam_uses_answer_key_without_extraction(tmp_path, monkeypatch):
    import asyncio
    from uuid import uuid4

    import pymupdf
    from sqlalchemy import select

    from app.db.models import Answer, Attempt, Material, PaperSet, Skill
    from app.db.session import SessionLocal
    from app.exams import reviews
    from app.services import paper_set_pdf
    from app.services.vision import VisionResult

    material_id, set_id = uuid4().hex, uuid4().hex
    skill_id = uuid4().hex
    skill_name = "原卷测试同比增速"
    model_calls = []
    transcript_calls = 0
    monkeypatch.setattr(paper_set_pdf, "DATA_DIR", tmp_path)
    monkeypatch.setattr(reviews, "_text_page", lambda *_args: None)

    async def review_pdf(_llm, *, prompt, image_paths, image_labels=None, **_kwargs):
        assert image_paths and all(path.is_file() for path in image_paths)
        nonlocal transcript_calls
        if prompt.startswith("逐字转录"):
            transcript_calls += 1
            assert "学生选择" not in prompt
            first_read = image_labels == ["原 PDF 第 3 页"]
            if not first_read:
                assert image_labels == ["原 PDF 第 2 页", "原 PDF 第 3 页"]
                assert "提取的却是金额或收入" in prompt
            cell = {
                "page": 3, "section": "邮政行业业务收入" if first_read else "邮政行业寄递业务量",
                "row": "邮政集团寄递业务", "unit": "亿元" if first_read else "万件",
            }
            cells = [
                {**cell, "column": column, "value": value} for column, value in zip(
                    ("2023年12月／累计", "2023年12月／当月", "同比／累计", "同比／当月"),
                    ("379.7", "34.4", "-1.0", "13.8") if first_read else
                    ("3041019.3", "291698.2", "6.6", "20.4"), strict=True,
                )
            ]
            return VisionResult({
                "number": 2, "page": 3, "complete": True, "kind": "table",
                "stem": "2023年1–11月，邮政集团寄递累计业务量比去年同期增长多少？",
                "options": {"A": "-2.3%", "B": "5.3%", "C": "7.8%", "D": "15.8%"},
                "cells": cells,
            }, "test-vision")

        assert "第 3 页开始的印刷题号 2" in prompt
        assert image_labels == ["原 PDF 第 2 页", "原 PDF 第 3 页"]
        assert "学生选择：A" in prompt
        assert all(value in prompt for value in ("3041019.3", "291698.2", "6.6", "20.4"))
        assert "379.7" not in prompt and "答案册" not in prompt
        assert "先核对累计与当月，再还原基期。" in prompt
        assert "没有适用技能" in prompt
        model_calls.append(prompt)
        if len(model_calls) == 5:
            raise TimeoutError
        skill_list = prompt.split("候选技能：")[-1].splitlines()
        skill_number = next(int(skill.split(".", 1)[0]) for skill in skill_list if skill.endswith(skill_name))
        return VisionResult(
            {"answer": "A" if len(model_calls) in {1, 3} else "B",
             "explanation": "用共用材料中的本期量除以基期量后减 1。",
             "choice_note": "A 把两个时期的量算反了。",
             "skill": skill_number if len(model_calls) != 4 else None,
             "skill_evidence": "用本期量除以基期量减 1，求同比增速。"},
            "test-vision",
        )

    monkeypatch.setattr(reviews, "vision_json", review_pdf)
    with pymupdf.open() as source:
        for text in ("Previous set", "1. Original question 1", "2. Original question 2", "Next set"):
            source.new_page().insert_text((30, 40), text)
        source.save(tmp_path / "book.pdf")

    async def seed():
        async with SessionLocal() as db:
            db.add(Material(
                id=material_id, title="题本", filename="book.pdf",
                file_path="book.pdf", pdf_page_count=4, kind="file",
            ))
            db.add(PaperSet(
                id=set_id, material_id=material_id, title="原卷", status="detected",
                start_page=2, end_page=3, expected_count=2,
                answer_count=2, answer_json='{"1":"C","2":"B"}',
                raw_json='{"questions":[{"no":2,"page":3}]}',
            ))
            db.add(Skill(
                id=skill_id, name=skill_name, normalized_name=skill_name,
                subject="行测", module="资料分析", status="approved",
                summary="在已知本期量和基期量时计算同比增速。",
                signals_json='["寄递累计业务量"]',
                steps_json='["先核对累计与当月，再还原基期。"]',
            ))
            await db.commit()

    async def make_legacy_report(attempt_id, wrong_question_id):
        async with SessionLocal() as db:
            attempt = await db.get(Attempt, attempt_id)
            snapshot = json.loads(attempt.report_json)
            stale_skills = [{"id": "stale", "name": "选项差距判断"}]
            for item in snapshot["questions"]:
                item["skills"] = stale_skills
            attempt.report_json = json.dumps(snapshot)
            answer = await db.scalar(select(Answer).where(
                Answer.attempt_id == attempt_id, Answer.question_id == wrong_question_id,
            ))
            feedback = json.loads(answer.feedback_json)
            feedback["skills"] = stale_skills
            for key in ("skills", "transcript_verified", "source_evidence"):
                feedback["review"].pop(key)
            answer.feedback_json = json.dumps(feedback)
            await db.commit()

    with TestClient(app) as client:
        asyncio.run(seed())
        created = client.post("/api/exams/from-set", json={"set_id": set_id})
        assert created.status_code == 200, created.text
        exam_id = created.json()["id"]
        started = client.post(f"/api/exams/{exam_id}/start", params={"user_id": set_id})
        assert started.status_code == 200, started.text
        attempt = started.json()
        questions = attempt["exam"]["questions"]
        assert [item["question_no"] for item in questions] == [1, 2]
        assert all(item["use_original_pdf"] and not item["image_url"] for item in questions)
        assert all("answer" not in item for item in questions)
        pdf = client.get(attempt["exam"]["source_pdf"]["pdf_url"])
        assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf"
        with pymupdf.open(stream=pdf.content, filetype="pdf") as doc:
            assert [page.get_text().strip() for page in doc] == [
                "1. Original question 1", "2. Original question 2",
            ]

        attempt_id = attempt["attempt_id"]
        submitted = client.post(f"/api/attempts/{attempt_id}/submit", json={
            "answers": [
                {"question_id": questions[0]["id"], "response": "C"},
                {"question_id": questions[1]["id"], "response": "A"},
            ],
        })
        assert submitted.status_code == 200, submitted.text
        for _ in range(100):
            report = client.get(f"/api/attempts/{attempt_id}/report").json()
            if report.get("status") == "graded":
                break
            assert report.get("status") == "grading", report
            time.sleep(0.1)
        assert report.get("status") == "graded", report
        assert report["score"] == 3 and report["total_score"] == 6
        assert [item["correct_answer"] for item in report["questions"]] == ["C", "B"]
        assert report["questions"][1]["explanation"] == ""
        assert all(item["use_original_pdf"] and item["skills"] == [] for item in report["questions"])
        assert report["questions"][1]["review"] == {"status": "idle"}
        assert not model_calls
        mistakes = client.get("/api/exam-mistakes", params={"user_id": set_id}).json()
        assert [(item["question_id"], item["times_wrong"]) for item in mistakes] == [(questions[1]["id"], 1)]
        assert client.get("/api/exam-mistakes", params={"user_id": uuid4().hex}).json() == []
        url = f"/api/attempts/{attempt_id}/questions/{questions[1]['id']}/review"
        assert client.post(url).status_code == 404

        def run_review(*, reread=False):
            assert client.post(url, params={"user_id": set_id, "reread": reread}).json()["status"] == "running"
            for _ in range(100):
                status = client.get(url, params={"user_id": set_id}).json()
                if status["status"] != "running":
                    return status
                time.sleep(0.05)
            pytest.fail("Review did not complete")

        rejected = run_review()
        assert rejected["status"] == "needs_review" and "skills" not in rejected
        assert "3041019.3" in rejected["source_evidence"][0]
        assert len(rejected["source_evidence"]) == 4
        assert rejected["draft_explanation"]
        result = run_review()
        assert result["status"] == "ready"
        assert result["transcript_verified"]
        assert result["source_evidence"] == rejected["source_evidence"]
        assert result["source_page"] == 3
        assert result["source_page_verified"]
        assert result["source_pdf_url"].endswith("/source.pdf#page=2")
        assert result["choice_note"] == "A 把两个时期的量算反了。"
        assert [skill["id"] for skill in result["skills"]] == [skill_id]
        assert result["skills"][0]["evidence"] == "用本期量除以基期量减 1，求同比增速。"
        assert client.post(url, params={"user_id": set_id}).json() == result
        assert len(model_calls) == 2
        assert transcript_calls == 2
        report = client.get(f"/api/attempts/{attempt_id}/report").json()
        assert report["score"] == 3
        assert report["questions"][1]["review"] == result
        assert report["questions"][1]["skills"] == result["skills"]
        assert client.get("/api/exam-mistakes", params={"user_id": set_id}).json()[0]["skill_names"] == [skill_name]

        asyncio.run(make_legacy_report(attempt_id, questions[1]["id"]))
        report = client.get(f"/api/attempts/{attempt_id}/report").json()
        assert all(item["skills"] == [] for item in report["questions"])
        assert client.get("/api/exam-mistakes", params={"user_id": set_id}).json()[0]["skill_names"] == []
        preserved = run_review()
        assert preserved["status"] == "ready" and preserved["explanation"] == result["explanation"]
        assert "答案册" in preserved["skill_message"] and "skills" not in preserved
        assert client.get(f"/api/attempts/{attempt_id}/report").json()["questions"][1]["review"] == preserved
        mistakes = client.get("/api/exam-mistakes", params={"user_id": set_id}).json()
        assert mistakes[0]["review"] == preserved
        unmatched = run_review()
        assert unmatched["status"] == "ready" and unmatched["skills"] == []
        assert client.post(url, params={"user_id": set_id}).json() == unmatched

        asyncio.run(make_legacy_report(attempt_id, questions[1]["id"]))
        timed_out = run_review()
        assert "推导答案超时" in timed_out["skill_message"]
        assert timed_out["explanation"] == result["explanation"]
        assert timed_out["source_evidence"] == result["source_evidence"]
        assert transcript_calls == 2
        refreshed = run_review(reread=True)
        assert refreshed["status"] == "ready"
        assert transcript_calls > 2

        contradictory = reviews._saved_review({"review": {
            "status": "ready", "transcript_verified": True, "skills": result["skills"],
            "explanation": "材料不足，无法从给出的取数推出题干所问指标。",
        }})
        assert contradictory["status"] == "needs_review"
        assert "skills" not in contradictory


@pytest.mark.asyncio
async def test_original_pdf_review_sends_known_cross_page_material_on_first_read(tmp_path, monkeypatch):
    import pymupdf

    from app.exams import reviews
    from app.schemas.settings import LlmSettings

    path = tmp_path / "paper.pdf"
    with pymupdf.open() as pdf:
        for _ in range(3):
            pdf.new_page()
        pdf.save(path)
    regions = reviews._review_regions({
        "questions": [{"no": 5, "page": 2, "material_group": 0, "bbox": [0.1, 0.2, 0.9, 0.4]}],
        "materials": [{"pages": [1], "bbox": [0.1, 0.1, 0.8, 0.6]}],
    }, 5)
    assert [page for page, _ in regions] == [2, 1]

    calls = []

    async def timeout(_llm, *, prompt, image_paths, image_labels, **_kwargs):
        assert "第 2 页起始的印刷题号 5" in prompt
        assert all(path.is_file() for path in image_paths)
        calls.append((image_labels, [path.suffix for path in image_paths]))
        raise TimeoutError

    monkeypatch.setattr(reviews, "vision_json", timeout)
    result = await reviews._review_pdf(path, 1, 3, 5, "material", regions, {}, LlmSettings(), [])
    assert calls == [
        (["原 PDF 第 1 页", "原 PDF 第 2 页"], [".jpg", ".jpg"]),
        (["原 PDF 第 1 页", "原 PDF 第 2 页"], [".png", ".png"]),
    ]
    assert result["status"] == "failed"
    assert result["source_page"] == 2
    assert result["message"] == "读取题干和材料超时，可以重试。"


@pytest.mark.asyncio
async def test_original_pdf_review_corrects_stale_pages_with_local_ocr(tmp_path, monkeypatch):
    import pymupdf

    from app.exams import reviews
    from app.schemas.settings import LlmSettings

    path = tmp_path / "paper.pdf"
    with pymupdf.open() as pdf:
        for _ in range(62):
            pdf.new_page()
        pdf.save(path)
    stem = "已知截至2024年2月广东公共充电桩数量同比增加17.2万台"
    lines = {
        "p0058": "11. 其他题和材料",
        "p0059": "19. 2023年上半年新上市公司募集资金占比",
        "p0060": "四、根据所给材料，回答16～20题。",
        "p0061": f"19．{stem}，则同期广东占比同比？",
    }
    monkeypatch.setattr(reviews, "ocr_image", lambda image: (lines.get(image.stem, ""), ""))

    async def capture(_llm, *, prompt, image_paths, image_labels, **_kwargs):
        assert image_labels == ["原 PDF 第 60 页", "原 PDF 第 61 页"]
        assert all(image.suffix == ".png" for image in image_paths)
        assert "第 61 页起始的印刷题号 19" in prompt
        raise TimeoutError

    monkeypatch.setattr(reviews, "vision_json", capture)
    result = await reviews._review_pdf(
        path, 56, 62, 19, "material", [(59, [0.1, 0.2, 0.8, 0.4]), (58, [0.1, 0.1, 0.9, 0.7])],
        {}, LlmSettings(), [], stem_hint=stem,
    )
    assert result["source_page"] == 61
    assert result["source_page_verified"]
    assert result["material_pages"] == [{"page": 60, "url": "/api/materials/material/page-images/60"}]
    assert result["status"] == "failed"


def test_exam_timer_persists_paused_time_and_resumes(monkeypatch):
    from datetime import UTC, datetime, timedelta
    from uuid import uuid4

    from app.exams import service

    now = datetime(2026, 12, 10, tzinfo=UTC)
    monkeypatch.setattr(service, "utcnow", lambda: now)
    user_id = uuid4().hex
    user = {"user_id": user_id}
    with TestClient(app) as client:
        generated = client.post(
            "/api/exams/generate", params=user,
            json={"subject": "行测", "module": "资料分析", "question_count": 5, "duration_minutes": 5},
        )
        assert generated.status_code == 200, generated.text
        start_path = f"/api/exams/{generated.json()['id']}/start"
        started = client.post(start_path, params=user).json()
        assert started["remaining_milliseconds"] == 300_000
        assert started["timer_paused"] is False
        attempt_id = started["attempt_id"]
        timer_path = f"/api/attempts/{attempt_id}/timer"

        now += timedelta(seconds=75.25)
        paused = client.put(timer_path, params=user, json={"paused": True}).json()
        assert paused == {
            "timer_paused": True, "remaining_seconds": 225, "remaining_milliseconds": 224_750,
        }
        now += timedelta(minutes=10)
        assert client.put(timer_path, params=user, json={"paused": True}).json() == paused
        assert client.put(timer_path, json={"paused": False}).status_code == 409
        reopened = client.post(start_path, params=user).json()
        assert reopened["attempt_id"] == attempt_id
        assert reopened["timer_paused"] is True
        assert reopened["remaining_milliseconds"] == paused["remaining_milliseconds"]
        assert reopened["started_at"] == started["started_at"]

        resumed = client.put(timer_path, params=user, json={"paused": False}).json()
        assert resumed == {**paused, "timer_paused": False}
        now += timedelta(seconds=30.25)
        resumed_again = client.put(timer_path, params=user, json={"paused": False}).json()
        assert resumed_again["remaining_milliseconds"] == 194_500
        current = client.get(f"/api/attempts/{attempt_id}").json()
        assert current["remaining_milliseconds"] == resumed_again["remaining_milliseconds"]

        now += timedelta(minutes=4)
        expired = client.put(timer_path, params=user, json={"paused": True}).json()
        assert expired["timer_paused"] is False
        assert expired["remaining_seconds"] == 0

        submitted = client.post(f"/api/attempts/{attempt_id}/submit", json={"answers": []})
        assert submitted.status_code == 200
        assert client.put(timer_path, params=user, json={"paused": True}).status_code == 409


def test_running_header_title_disambiguation() -> None:
    from app.services.paper_sets import _header_title

    titles = [f"考点刷题 {index}" for index in range(1, 5)] + [
        f"套题训练 {index}" for index in range(1, 21)
    ]
    # OCR 多识别了一个 1：仍然是套题训练 1，不能误判成套题训练 11
    title, index = _header_title(
        "四海公考 ｜ 海海刷2期 资料分析\n套题训练11",
        titles,
        "套题训练 1",
        4,
    )
    assert title == "套题训练 1"
    assert index == 4

    title, index = _header_title(
        "四海公考 ｜ 海海刷2期 资料分析\n套题训练2",
        titles,
        "套题训练 1",
        4,
    )
    assert title == "套题训练 2"
    assert index == 5


def test_bbox_items_accepts_bare_array() -> None:
    from app.services.paper_set_extraction import _raw_items

    bare = '[{"no": 1, "page": 54, "bbox": [0.1, 0.2, 0.9, 0.5]}]'
    assert _raw_items(bare)[0]["no"] == 1
    wrapped = '{"items": [{"no": 2, "bbox": [0.1, 0.2, 0.9, 0.5]}]}'
    assert _raw_items(wrapped)[0]["no"] == 2


def test_question_context_retains_shared_material_and_cross_page_question():
    from app.db.models import Chunk
    from app.services.question_context import SharedContext, context_gap, shared_contexts
    from app.services.question_extraction import _split_material_regions

    chunks = [
        Chunk(id="one", page=4, content="根据以下资料，回答第11～12题。\n某省前三季度的物流总额保持稳定增长。"),
        Chunk(id="two", page=5, content="其中外部流入货物同比增长较快。\n11. 根据上述材料，以下哪项正确？\nA. 甲"),
        Chunk(id="three", page=6, content="B. 乙\nC. 丙\nD. 丁\n12. 根据上述材料，下列判断正确的是？\nA. 是\nB. 否"),
    ]
    contexts = shared_contexts(chunks)
    assert contexts[11] == SharedContext(
        "某省前三季度的物流总额保持稳定增长。\n其中外部流入货物同比增长较快。", (4, 5),
    )
    assert contexts[12] is contexts[11]
    regions = _split_material_regions([(chunk.id, chunk.content) for chunk in chunks], limit=10)
    assert [chunk_ids for chunk_ids, _ in regions] == [("two", "three"), ("three",)]
    assert context_gap(regions[0][1], "[]") == "缺少题目引用的共用材料"
    assert not context_gap(regions[0][1], "[]", material_text=contexts[11].text)
    assert context_gap("11. 问题：表中软件业务收入最高的是？", "[]") == "缺少作答所需的原图或表格"
    assert not context_gap("11. 问题：表中软件业务收入最高的是？", "[]", has_visuals=True)


def test_question_context_recheck_preserves_old_exam_reference(monkeypatch, tmp_path):
    import asyncio
    from uuid import uuid4

    from app.db.models import Exam, ExamQuestion, Material, Question
    from app.db.session import SessionLocal
    from app.services import question_context_repair
    from app.services.question_context import SharedContext

    material_id, question_id, exam_id, link_id = (uuid4().hex for _ in range(4))
    intro = "12. 某市举办羽毛球邀请赛，每支队伍分别安排运动员参加比赛。据了解："
    prompt = "根据上述信息，下列哪项正确？"
    options = [{"key": "A", "text": "甲和乙比赛"}, {"key": "B", "text": "丙和丁比赛"}]
    conditions = "（1）甲和两位运动员比赛过\n（2）乙仅和丙比赛过"
    original = f"{intro}\n{conditions}\n{prompt}\nA. 甲和乙比赛\nB. 丙和丁比赛"
    monkeypatch.setattr(question_context_repair, "original_pdf_path", lambda _: tmp_path / "paper.pdf")

    def read_source(_path, question, _config):
        recover = question_context_repair.recover_numbered_conditions
        assert not recover(question, original.replace("12.", "13.", 1))
        assert not recover(question, original.replace("丙和丁比赛", "乙和丁比赛"))
        assert recover(question, original) == conditions
        return SharedContext(conditions, (7, 8))

    monkeypatch.setattr(question_context_repair, "_read_scope", read_source)

    async def seed():
        async with SessionLocal() as db:
            db.add_all([Material(id=material_id), Exam(id=exam_id), Question(
                id=question_id, source="material", material_id=material_id, source_page=7,
                question_no=12, stem=f"{intro}\n{prompt}", options_json=json.dumps(options),
                quality_status="needs_review",
            )])
            await db.flush()
            db.add(ExamQuestion(id=link_id, exam_id=exam_id, question_id=question_id))
            await db.commit()

    async def verify(new_id):
        async with SessionLocal() as db:
            old = await db.get(Question, question_id)
            new = await db.get(Question, new_id)
            link = await db.get(ExamQuestion, link_id)
            assert old.quality_status == "archived"
            assert link.question_id == old.id
            assert new.answer_json == old.answer_json == "{}"

    with TestClient(app) as client:
        asyncio.run(seed())
        response = client.post(f"/api/questions/{question_id}/context/recheck")
        assert response.status_code == 200, response.text
        revision = response.json()
        assert revision["id"] != question_id
        assert revision["quality_status"] == "needs_review"
        assert revision["context_text"] == conditions
        assert revision["source_pages"] == [7, 8]
        assert revision["context_review"] == ""
        asyncio.run(verify(revision["id"]))


def test_exam_history_reads_existing_attempt_without_starting_another() -> None:
    user = {"user_id": "pytest-read-exam-history"}
    with TestClient(app) as client:
        other_exam, _ = _generate_and_submit(client, user["user_id"], 5)
        exam, report = _generate_and_submit(client, user["user_id"], 5)
        attempt_id = report["attempt_id"]
        lookup = {**user, "exam_id": exam["id"]}
        assert other_exam["id"] != exam["id"]
        for _ in range(2):
            rows = client.get("/api/attempts", params=lookup).json()
            assert [(row["id"], row["status"]) for row in rows] == [(attempt_id, "graded")]
            state = client.get(f"/api/attempts/{attempt_id}", params=user)
            assert state.json()["status"] == "graded"
            assert state.json()["report"]["score"] == report["score"]
        assert client.get(f"/api/attempts/{attempt_id}", params={"user_id": "someone-else"}).status_code == 404
        restarted = client.post(f"/api/exams/{exam['id']}/start", params=user).json()
        assert restarted["attempt_id"] != attempt_id
        assert client.get(f"/api/attempts/{restarted['attempt_id']}", params=user).json()["status"] == "in_progress"


def test_question_skills_stay_in_question_module_and_old_reports_recover(monkeypatch) -> None:
    import asyncio
    from uuid import uuid4

    from sqlalchemy import select

    from app.db.models import Answer, Attempt, Exam, ExamQuestion, Question, Skill
    from app.db.session import SessionLocal
    from app.exams import reviews
    from app.exams.teaching import TeachingResult

    exam_id, question_id, wrong_id, right_id = (uuid4().hex for _ in range(4))
    user = {"user_id": "pytest-scoped-explanation"}
    wrong_skill = {"id": wrong_id, "name": "同比增速"}
    seen_skills: list[str] = []

    async def teaching(_question, skills, *_args, **_kwargs):
        seen_skills.extend(skill["id"] for skill in skills)
        return TeachingResult(explanation="先核对题干是否缺少必要前提。")

    monkeypatch.setattr(reviews, "generate_teaching", teaching)

    async def seed() -> None:
        async with SessionLocal() as db:
            db.add(Exam(id=exam_id, title="判断推理验收", module="判断推理", question_count=1))
            db.add(Question(
                id=question_id, module="判断推理", knowledge_point_id="xingce-ziliao-bizhong",
                stem="小组指出同比增速上升，要成立还缺少哪项必要前提？",
                skill_id=wrong_id, skill_name="同比增速",
                options_json='[{"key":"A","text":"无关条件"},{"key":"B","text":"必要前提"}]',
                answer_json='{"value":"B"}',
            ))
            db.add_all([
                Skill(id=wrong_id, subject="行测", module="资料分析", name="同比增速", normalized_name=wrong_id,
                      knowledge_point_id="xingce-ziliao-bizhong", status="approved"),
                Skill(id=right_id, subject="行测", module="判断推理", name="必要前提", normalized_name=right_id,
                      knowledge_point_id="xingce-panduan", status="approved", steps_json='["核对必要前提"]'),
            ])
            await db.flush()
            db.add(ExamQuestion(id=uuid4().hex, exam_id=exam_id, question_id=question_id))
            await db.commit()

    async def write_legacy_skill(attempt_id: str) -> None:
        async with SessionLocal() as db:
            attempt = await db.get(Attempt, attempt_id)
            payload = json.loads(attempt.report_json)
            payload["questions"][0]["skills"] = [wrong_skill]
            payload["questions"][0]["skill_usage"] = "计算同比增速"
            payload["skill_changes"] = [{"skill_id": wrong_id, "skill_name": "同比增速"}]
            attempt.report_json = json.dumps(payload)
            answer = await db.scalar(select(Answer).where(Answer.attempt_id == attempt_id))
            feedback = json.loads(answer.feedback_json)
            feedback["skills"] = [wrong_skill]
            feedback["review"] = {"status": "ready", "explanation": "用同比增速公式。"}
            answer.feedback_json = json.dumps(feedback)
            await db.commit()

    with TestClient(app) as client:
        asyncio.run(seed())
        started = client.post(f"/api/exams/{exam_id}/start", params=user)
        assert started.status_code == 200, started.text
        attempt_id = started.json()["attempt_id"]
        report_url = f"/api/attempts/{attempt_id}/report"
        review_url = f"/api/attempts/{attempt_id}/questions/{question_id}/review"
        client.post(f"/api/attempts/{attempt_id}/submit", json={
            "answers": [{"question_id": question_id, "response": "A"}],
        }).raise_for_status()
        for _ in range(100):
            graded = client.get(report_url).json()
            if graded.get("status") == "graded":
                break
            time.sleep(0.05)
        assert graded["status"] == "graded"
        assert right_id in {skill["id"] for skill in graded["questions"][0]["skills"]}
        assert {skill["module"] for skill in graded["questions"][0]["skills"]} == {"判断推理"}
        asyncio.run(write_legacy_skill(attempt_id))
        report = client.get(report_url).json()
        question = report["questions"][0]
        assert "skill_usage" not in question and not report["skill_changes"]
        assert right_id in {skill["id"] for skill in question["skills"]}
        assert wrong_id not in {skill["id"] for skill in question["skills"]}
        assert question["review"]["status"] == "needs_review"
        assert "同比增速" not in client.get("/api/exam-mistakes", params=user).json()[0]["skill_names"]
        assert client.post(review_url, params=user).json()["status"] == "running"
        for _ in range(100):
            review = client.get(review_url, params=user).json()
            if review["status"] != "running":
                break
            time.sleep(0.05)
        assert review["status"] == "ready"
        assert right_id in seen_skills and wrong_id not in seen_skills
        assert client.get(report_url).json()["questions"][0]["review"] == review


def test_pdf_ingestion_searches_beyond_a_thousand_chunks() -> None:
    import pymupdf

    with pymupdf.open() as document:
        for number in range(1, 1003):
            page = document.new_page()
            phrase = "Closing ledger 773891.25%" if number == 1002 else "Repeated study material"
            page.insert_text((72, 72), phrase)
        content = document.tobytes()

    with TestClient(app) as client:
        uploaded = client.post(
            "/api/materials/upload",
            files={"file": ("long.pdf", content, "application/pdf")},
            data={"extract_questions": "false"},
        )
        assert uploaded.status_code == 200, uploaded.text
        material_id = uploaded.json()["id"]
        material = _wait_until_ready(client, material_id)
        assert material["pdf_index_status"] == "complete", material
        assert material["chunk_count"] == 1002
        result = client.post("/api/search", json={"query": "773891.25%"})
        assert result.status_code == 200, result.text
        hit = result.json()["results"][0]
        assert hit["page"] == 1002
        assert hit["page_url"] == f"/api/materials/{material_id}/page-images/1002"
        assert hit["adjacent_pages"][0]["page"] == 1001


def test_pdf_retries_failed_page_and_keeps_published_index(monkeypatch) -> None:
    import pymupdf

    from app.services import pdf_ingestion
    from app.services.vision import VisionResult

    with pymupdf.open() as document:
        document.new_page().insert_text((72, 72), "Native source 930.12%")
        scan = document.new_page()
        for index in range(15):
            scan.draw_line((100, 100 + index * 14), (350, 100 + index * 14))
        document.new_page()
        content = document.tobytes()

    calls = []
    retry_working = False

    async def recognize(_llm, *, prompt, image_paths, **_kwargs):
        assert image_paths[0].is_file()
        calls.append(prompt)
        if "第 2 页" in prompt and not retry_working:
            raise RuntimeError("test simulated timeout")
        return VisionResult({"text": "Verified table value 824.99%"}, "mock-vision")

    monkeypatch.setattr(pdf_ingestion, "vision_json", recognize)
    with TestClient(app) as client:
        uploaded = client.post(
            "/api/materials/upload",
            files={"file": ("mixed.pdf", content, "application/pdf")},
            data={"pdf_mode": "vision", "extract_questions": "false"},
        )
        assert uploaded.status_code == 200, uploaded.text
        material_id = uploaded.json()["id"]
        coverage_url = f"/api/materials/{material_id}/coverage"
        reindex_url = f"/api/materials/{material_id}/reindex"
        assert _wait_until_ready(client, material_id)["pdf_index_status"] == "partial"
        coverage = client.get(coverage_url).json()
        assert [page["status"] for page in coverage["pages"]] == ["ready", "failed", "blank"]

        retry_working = True
        calls.clear()
        assert client.post(reindex_url, json={"pages": [2]}).status_code == 200
        assert _wait_until_ready(client, material_id)["pdf_index_status"] == "complete"
        assert len(calls) == 1 and "第 2 页" in calls[0]

        retry_working = False
        assert client.post(reindex_url, json={"pages": [2]}).status_code == 200
        material = _wait_until_ready(client, material_id)
        assert material["pdf_index_status"] == "complete"
        assert client.get(coverage_url).json()["job"]["status"] == "failed"
        result = client.post("/api/search", json={"query": "824.99%"}).json()
        assert any(hit["page"] == 2 and hit["material_id"] == material_id for hit in result["results"])


def test_paper_book_accepts_answers_later_without_reuploading_the_original(monkeypatch) -> None:
    import pymupdf

    from app.services import paper_sets

    async def detect_toc(*_args):
        return [paper_sets.DetectedSection("Practice 1", 1)], 0, "test"

    async def detect_offset(*_args):
        return 0

    monkeypatch.setattr(paper_sets, "_toc_sections", detect_toc)
    monkeypatch.setattr(paper_sets, "_detect_offset", detect_offset)

    def pdf(text):
        with pymupdf.open() as document:
            document.new_page().insert_text((72, 72), text)
            return document.tobytes()

    with TestClient(app) as client:
        uploaded = client.post(
            "/api/materials/upload",
            files={"file": ("paper.pdf", pdf("Practice 1"), "application/pdf")},
            data={"paper_book": "true"},
        )
        assert uploaded.status_code == 200, uploaded.text
        material_id = uploaded.json()["id"]
        assert _wait_until_ready(client, material_id)["detection_status"] == "ready"
        endpoint = f"/api/materials/{material_id}/paper-sets"
        material_url = f"/api/materials/{material_id}"
        assert client.get(material_url + "/answer-pdf").status_code == 404
        first = client.get(endpoint).json()[0]
        assert first["answer_count"] == 0

        response = client.post(
            f"/api/materials/{material_id}/answers",
            files={"file": ("answers.pdf", pdf("1. B"), "application/pdf")},
        )
        assert response.status_code == 200, response.text
        assert _wait_until_ready(client, material_id)["answer_status"] == "parsed"
        updated = client.get(endpoint).json()[0]
        assert updated["id"] == first["id"]
        assert updated["answers"] == {"1": "B"}
        assert client.get(material_url + "/answer-pdf").json() == {"page_count": 1}
        answer_page = client.get(material_url + "/answer-page-images/1")
        assert answer_page.status_code == 200
        assert answer_page.headers["content-type"] == "image/png"
        assert answer_page.content != client.get(material_url + "/page-images/1").content
        assert client.get(material_url + "/answer-page-images/2").status_code == 404

        response = client.post(
            f"/api/materials/{material_id}/reindex", json={"rematch_answers": True},
        )
        assert response.status_code == 200, response.text
        assert _wait_until_ready(client, material_id)["answer_status"] == "parsed"
        assert client.get(endpoint).json()[0]["answers"] == {"1": "B"}



def test_isolated_ocr_answer_does_not_expand_original_paper():
    from app.db.models import PaperSet
    from app.services.embedded_answers import EmbeddedAnswers
    from app.services.paper_sets import _apply_embedded_reading

    answers = dict.fromkeys(range(1, 11), "A")
    row = PaperSet()
    _apply_embedded_reading(row, EmbeddedAnswers(), {**answers, 18: "C"})
    assert row.answer_count == row.expected_count == 10
    assert json.loads(row.answer_issues_json) == {}
    _apply_embedded_reading(row, EmbeddedAnswers(expected_count=18), {**answers, 18: "C"})
    assert row.answer_count == 11
    assert sorted(map(int, json.loads(row.answer_issues_json))) == list(range(11, 18))



def test_isolated_annotation_number_does_not_expand_a_suite_with_an_answer_gap():
    from app.services.answer_key import exclude_unconfirmed_trailing_answer, missing_answer_numbers

    answer_key = dict.fromkeys((set(range(1, 20)) - {12}) | {38}, "D")
    filtered = exclude_unconfirmed_trailing_answer(answer_key)
    assert 38 not in filtered
    assert missing_answer_numbers(filtered) == {12}
    assert 38 in exclude_unconfirmed_trailing_answer(answer_key, {38})


def test_answer_page_location_uses_answer_book_page_numbers(tmp_path):
    import pymupdf

    from app.services.answer_key import find_answer_pdf_page

    path = tmp_path / "answers.pdf"
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((60, 60), "Suite 1\n1. A")
        pdf.new_page().insert_text((60, 60), "Suite 2\n1. B")
        pdf.new_page().insert_text((60, 60), "5. D\n7. B")
        pdf.save(path)
    titles = ["Suite 1", "Suite 2"]
    assert find_answer_pdf_page(path, "Suite 2", titles, 6) == 3
    assert find_answer_pdf_page(path, "Suite 2", titles, None) == 2
    assert find_answer_pdf_page(path, "Suite 3", titles, 1) is None


def test_pdf_auto_sends_only_visual_pages_to_layout_ocr(monkeypatch) -> None:
    import pymupdf

    from app.services import pdf_ingestion
    from app.services.deepseek_tools import DeepSeekConfig, OcrPage

    with pymupdf.open() as document:
        document.new_page().insert_text((72, 72), "Text layer 642.88%")
        visual = document.new_page()
        visual.insert_text((72, 72), "Table with a native text layer")
        for index in range(15):
            visual.draw_line((72, 100 + index * 14), (350, 100 + index * 14))
        document.new_page()
        content = document.tobytes()

    monkeypatch.setattr(pdf_ingestion, "resolve_config", lambda _: DeepSeekConfig("mock", "https://example.com"))
    calls = []

    async def ocr(_config, image, *, purpose):
        calls.append(purpose)
        assert image.is_file()
        return [OcrPage(1, "<table><tr><th>Growth</th><td>-263.48%</td></tr></table>")]

    monkeypatch.setattr(pdf_ingestion, "ocr_file", ocr)
    with TestClient(app) as client:
        response = client.post(
            "/api/materials/upload",
            files={"file": ("auto.pdf", content, "application/pdf")},
            data={"extract_questions": "false"},
        )
        assert response.status_code == 200, response.text
        material_id = response.json()["id"]
        assert _wait_until_ready(client, material_id)["pdf_index_status"] == "complete"
        assert calls == ["rich_layout_recognition"]
        coverage = client.get(f"/api/materials/{material_id}/coverage").json()
        assert coverage["indexed"] == 2
        assert [page["method"] for page in coverage["pages"]] == ["native", "deepseek", "native"]
        hit = client.post("/api/search", json={"query": "-263.48%"}).json()["results"][0]
        assert hit["page"] == 2 and "| Growth | -263.48% |" in hit["content"]


def test_embedded_answer_pdf_reuses_source_and_preserves_explanation_pages(monkeypatch):
    import pymupdf

    from app.services import paper_sets

    async def detect_toc(*_args):
        return [paper_sets.DetectedSection("Practice 1", 1)], 0, "test"

    async def detect_offset(*_args):
        return 0

    monkeypatch.setattr(paper_sets, "_toc_sections", detect_toc)
    monkeypatch.setattr(paper_sets, "_detect_offset", detect_offset)
    with pymupdf.open() as document:
        for body in [
            (
                "1. Example first question\nA. red B. green C. blue D. yellow\n"
                "2. Example second question\nA. up B. down C. left D. right"
            ),
            "参考答案\n1.【答案】B\n【解析】原文推导。\n2.【答案】A\n【解析】核对第二题。",
        ]:
            document.new_page().insert_text((60, 60), body, fontname="china-s")
        content = document.tobytes()

    with TestClient(app) as client:
        response = client.post(
            "/api/materials/upload",
            files={"file": ("combined.pdf", content, "application/pdf")},
            data={"extract_questions": "false"},
        )
        assert response.status_code == 200
        material_id = response.json()["id"]
        assert _wait_until_ready(client, material_id)["pdf_index_status"] == "complete"
        assert client.post(f"/api/materials/{material_id}/reindex", json={"detect_paper": True}).status_code == 200
        assert _wait_until_ready(client, material_id)["detection_status"] == "ready"
        paper = client.get(f"/api/materials/{material_id}/paper-sets").json()[0]
        assert paper["answers"] == {"1": "B", "2": "A"}, paper
        assert paper["embedded_answer_count"] == 2
        assert paper["end_page"] == 1

        created = client.post("/api/exams/from-set", json={"set_id": paper["id"]})
        assert created.status_code == 200, created.text
        exam_id = created.json()["id"]
        attempt = client.post(f"/api/exams/{exam_id}/start", params={"user_id": material_id}).json()
        attempt_id = attempt["attempt_id"]
        questions = attempt["exam"]["questions"]
        assert all("original_answer_source" not in item for item in questions)
        assert client.post(f"/api/attempts/{attempt_id}/submit", json={
            "answers": [{"question_id": questions[0]["id"], "response": "B"}],
        }).status_code == 200
        for _ in range(100):
            report = client.get(f"/api/attempts/{attempt_id}/report").json()
            if report.get("status") == "graded":
                break
            time.sleep(0.1)
        assert report["score"] == 3
        source = report["questions"][0]["original_answer_source"]
        assert source == {
            "page": 2, "has_explanation": True,
            "url": f"/api/materials/{material_id}/page-images/2",
        }
        assert client.get(source["url"]).status_code == 200


async def test_scanned_answer_book_batches_split_oversized_requests(tmp_path, monkeypatch):
    import pymupdf

    from app.schemas.settings import LlmSettings
    from app.services import vision
    from app.services.answer_key import parse_answer_pdf_vision

    source = tmp_path / "answer-book.pdf"
    with pymupdf.open() as document:
        for _ in range(7):
            document.new_page()
        document.save(source)

    calls = []

    async def recognize(_llm, *, image_labels, image_paths, **_kwargs):
        calls.append(len(image_paths))
        assert all(path.suffix == ".jpg" for path in image_paths)
        if len(image_paths) > 1:
            raise vision.VisionPayloadTooLarge("test gateway limit")
        number = int(image_labels[0].split()[3])
        return vision.VisionResult(
            {"sections": [{"title": "Practice 1" if number == 1 else "", "answers": {str(number): "C"}}]},
            "test",
        )

    monkeypatch.setattr(vision, "vision_json", recognize)
    answers = await parse_answer_pdf_vision(source, LlmSettings(), tmp_path / "pages")
    assert answers == {"Practice 1": {number: "C" for number in range(1, 8)}}
    assert max(calls) == 3


def test_embedded_answer_conflicts_and_numbered_annexes_are_isolated():
    from app.db.models import PaperSet
    from app.services.embedded_answers import parse_embedded_pages
    from app.services.paper_sets import (
        DetectedSection,
        _apply_embedded_reading,
        _split_answer_annexes,
    )

    sections = [
        (DetectedSection("套题训练 1", 1), 1, 2),
        (DetectedSection("套题训练 2", 3), 3, 4),
        (DetectedSection("套题训练 1 答案与解析", 5), 5, 5),
        (DetectedSection("套题训练 2 答案与解析", 6), 6, 6),
    ]
    active, annexes = _split_answer_annexes(sections, {}, {})
    assert active == sections[:2]
    assert annexes == {"套题训练1": [5], "套题训练2": [6]}

    row = PaperSet()
    reading = parse_embedded_pages([
        (1, "共3题\n1.【答案】B\n2. C【解析】第二题原文"),
        (5, "参考答案\n1. A"),
    ])
    _apply_embedded_reading(row, reading, {})
    assert json.loads(row.answer_json) == {"2": "C"}
    assert set(json.loads(row.answer_issues_json)) == {"1", "3"}
    assert json.loads(row.answer_evidence_json)["2"]["explanation_page"] == 1


async def test_vision_gateway_request_limit_bypasses_same_payload_retries(monkeypatch, tmp_path):
    from app.schemas.settings import LlmSettings
    from app.services import vision

    calls = 0

    async def reject(*_args):
        nonlocal calls
        calls += 1
        raise RuntimeError("Request bodies must be at most 64 MiB. Please reduce the length.")

    monkeypatch.setattr(vision, "_call_once", reject)
    with pytest.raises(vision.VisionPayloadTooLarge):
        await vision.vision_json(
            LlmSettings(vision_model="test-vision"), system="Read text", prompt="Read page 1",
            image_paths=[tmp_path / "page.jpg"],
        )
    assert calls == 1
