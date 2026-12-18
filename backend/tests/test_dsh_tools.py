import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app


async def _cleanup(material_id: str, set_id: str) -> None:
    from sqlalchemy import delete

    from app.config import UPLOAD_DIR
    from app.db.models import Material, MaterialPdfPage, PaperSet
    from app.db.session import SessionLocal

    async with SessionLocal() as db:
        await db.execute(delete(PaperSet).where(PaperSet.id == set_id))
        await db.execute(delete(MaterialPdfPage).where(MaterialPdfPage.material_id == material_id))
        await db.execute(delete(Material).where(Material.id == material_id))
        await db.commit()
    shutil.rmtree(UPLOAD_DIR / material_id, ignore_errors=True)


async def test_dsh_save_answers_merges_and_clears_issues() -> None:
    from app.db.models import Material, PaperSet
    from app.db.session import SessionLocal
    from app.services import dsh_tools

    material_id = "dsh-test-material-save"
    set_id = "dsh-test-set-save"
    with TestClient(app):
        pass
    async with SessionLocal() as db:
        db.add(Material(id=material_id, title="测试题本", status="ready", doc_kind="paper_book"))
        await db.flush()
        db.add(PaperSet(
            id=set_id, material_id=material_id, title="练习题 19 套", order_index=0,
            start_page=21, end_page=26, expected_count=8, question_count=0,
            answer_count=7, answer_json=json.dumps({"1": "A", "2": "B", "4": "D"}),
            answer_issues_json=json.dumps({"3": {"reason": "尚未核对到答案。", "page": None}}),
            status="detected",
        ))
        await db.commit()
    try:
        async with SessionLocal() as db:
            detail = await dsh_tools.save_answers(
                db, set_id, {"3": "C"}, evidence={"3": {"page": 49}},
            )
            assert detail["answers"] == {"1": "A", "2": "B", "3": "C", "4": "D"}
            assert detail["pending_answer_numbers"] == []
            assert detail["answer_issues"] == []
            assert detail["answer_evidence"]["3"]["page"] == 49
            assert detail["answer_evidence"]["3"]["authoritative"] is True
            stored = await db.get(PaperSet, set_id)
            assert stored is not None
            assert json.loads(stored.answer_json) == {"1": "A", "2": "B", "3": "C", "4": "D"}
            assert json.loads(stored.answer_issues_json) == {}
        async with SessionLocal() as db:
            with pytest.raises(dsh_tools.DshToolError):
                await dsh_tools.save_answers(db, set_id, {"3": "Z"})
    finally:
        async with SessionLocal() as db:
            await _cleanup_in_session(db, material_id, set_id)


async def _cleanup_in_session(db, material_id: str, set_id: str) -> None:
    from sqlalchemy import delete

    from app.db.models import Material, MaterialPdfPage, PaperSet

    await db.execute(delete(PaperSet).where(PaperSet.id == set_id))
    await db.execute(delete(MaterialPdfPage).where(MaterialPdfPage.material_id == material_id))
    await db.execute(delete(Material).where(Material.id == material_id))
    await db.commit()


async def test_dsh_tools_find_material_read_pages_and_answer_book(tmp_path) -> None:
    import pymupdf

    from app.config import DATA_DIR, UPLOAD_DIR
    from app.db.models import Material, MaterialPdfPage, PaperSet
    from app.db.session import SessionLocal
    from app.services import dsh_tools

    material_id = "dsh-test-material-read"
    set_id = "dsh-test-set-read"
    with TestClient(app):
        pass
    folder = UPLOAD_DIR / material_id
    answer_path = folder / "answers" / "answers.pdf"
    answer_path.parent.mkdir(parents=True, exist_ok=True)
    with pymupdf.open() as document:
        document.new_page().insert_text(
            (60, 60), "练习题 19 套\n6. C\n", fontname="china-s"
        )
        document.save(answer_path)
    async with SessionLocal() as db:
        db.add(Material(
            id=material_id, title="花生片段阅读600题-题本【下】", status="ready",
            doc_kind="paper_book", pdf_page_count=92, answer_status="parsed",
            answer_section_count=15, answer_filename="answers.pdf",
            answer_file_path=str(answer_path.relative_to(DATA_DIR)),
            detection_status="ready",
        ))
        await db.flush()
        db.add_all([
            MaterialPdfPage(
                material_id=material_id, page=3, status="ready", method="deepseek",
                index_text=(
                    "<｜ref｜>header<｜/box｜>[[63,50,232,89]]</｜box｜> 四海公考\n"
                    "<｜ref｜>text<｜/ref｜> 6. 题目正文"
                ),
            ),
            PaperSet(
                id=set_id, material_id=material_id, title="练习题 19 套", order_index=0,
                start_page=21, end_page=26, expected_count=7, question_count=0,
                answer_count=1, answer_json=json.dumps({"1": "A", "2": "B"}),
                answer_issues_json=json.dumps({
                    "3": {"reason": "尚未核对到答案。", "page": None},
                    "4": {"reason": "原 PDF 的答案存在冲突，请核对。", "page": 22},
                }),
                status="detected",
            ),
        ])
        await db.commit()
    try:
        async with SessionLocal() as db:
            found = await dsh_tools.list_materials(db, query="花生片段阅读 600 题-题本下")
            assert found["count"] == 1
            assert found["materials"][0]["material_id"] == material_id
            assert found["materials"][0]["sets_with_answer_issues"] == 1
            assert found["materials"][0]["pending_answer_count"] == 2

            overview = await dsh_tools.get_material_overview(db, material_id)
            assert overview["paper_sets"][0]["pending_answer_numbers"] == [3, 4]
            assert overview["paper_sets"][0]["answers"] == {"1": "A", "2": "B"}

            detail = await dsh_tools.get_paper_set_detail(db, set_id)
            assert detail["pending_answer_numbers"] == [3, 4]
            assert detail["has_answer_pdf"] is True

            pages = await dsh_tools.read_material_pages(db, material_id, [3])
            text = pages["pages"][0]["text"]
            assert "四海公考" in text and "6. 题目正文" in text
            assert "<｜" not in text and "[[63" not in text

            located = await dsh_tools.locate_answer_book_pages(
                db, material_id, "练习题 19 套", [6],
            )
            assert located["found"] is True
            assert located["pages"] == [1]
            assert located["by_question"] == {"6": [1]}

            read = await dsh_tools.read_answer_book_for_set(
                db, material_id, "练习题 19 套", [6],
            )
            assert read["pages_read"] == [1]
            assert "6. C" in read["blocks"][0]["text"]

            with pytest.raises(dsh_tools.DshToolError):
                await dsh_tools.read_material_pages(db, material_id, [99])
    finally:
        await _cleanup(material_id, set_id)
        shutil.rmtree(folder, ignore_errors=True)
        _ = tmp_path


def test_dsh_mcp_server_protocol_lists_business_tools() -> None:
    with TestClient(app):
        pass
    requests = "\n".join([
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
        json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
        json.dumps({
            "jsonrpc": "2.0", "id": 3, "method": "tools/call",
            "params": {"name": "list_materials", "arguments": {"query": "不存在的资料标题"}},
        }),
    ]) + "\n"
    backend = Path(__file__).resolve().parents[1]
    completed = subprocess.run(
        [sys.executable, "-m", "app.services.dsh_mcp_server"],
        cwd=backend, input=requests, text=True, capture_output=True, timeout=60,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr[-1000:]
    responses = {
        item["id"]: item
        for line in completed.stdout.splitlines()
        if line.strip() and (item := json.loads(line)) and "id" in item
    }
    assert responses[1]["result"]["capabilities"] == {"tools": {}}
    names = {tool["name"] for tool in responses[2]["result"]["tools"]}
    assert {
        "search_material_chunks",
        "list_materials", "get_material_overview", "read_answer_book_for_set",
        "save_paper_set_answers", "list_review_questions", "get_question_detail",
        "lookup_question_answers", "review_question", "review_questions_batch",
        "repair_question_context", "save_question_context", "recrop_question",
        "inspect_question_image", "reverify_paper_set",
    } <= names
    assert responses[3]["result"]["isError"] is False
    payload = json.loads(responses[3]["result"]["content"][0]["text"])
    assert payload["materials"] == []


def test_harness_context_matches_title_ignoring_spaces_and_brackets() -> None:
    from app.db.models import Material
    from app.services.harness_context import _match_material

    material = Material(id="title-match", title="花生片段阅读600题-题本【下】")
    assert _match_material([material], "花生片段阅读 600 题-题本下") is material
    assert _match_material([material], "花生片段阅读 600 题-题本上") is None


def test_harness_tool_activity_ignores_resource_tools() -> None:
    from app.services.deepseek_harness_runner import _tool_activity

    events = [
        {"type": "tool/call", "data": {
            "callId": "r1", "name": "list_mcp_resources", "arguments": "{}",
        }},
        {"type": "tool/result", "data": {"message": {
            "toolCallId": "r1", "content": [{"type": "text", "text": "[]"}], "isError": False,
        }}},
        {"type": "tool/call", "data": {
            "callId": "c1", "name": "mcp__kaogong__list_materials",
            "arguments": "{\"query\": \"片段阅读\"}",
        }},
        {"type": "tool/result", "data": {"message": {
            "toolCallId": "c1",
            "content": [{"type": "text", "text": "{\"materials\": []}"}],
            "isError": False,
        }}},
    ]
    activity = _tool_activity(events)
    assert [(item["name"], item["status"]) for item in activity] == [("list_materials", "done")]
    assert activity[0]["summary"] == "{\"materials\": []}"


async def _cleanup_question_fixture(
    material_ids: list[str], set_ids: list[str], question_ids: list[str]
) -> None:
    from sqlalchemy import delete

    from app.db.models import Material, PaperSet, Question, QuestionContext
    from app.db.session import SessionLocal

    async with SessionLocal() as db:
        for question_id in question_ids:
            await db.execute(delete(Question).where(Question.id == question_id))
        for set_id in set_ids:
            await db.execute(delete(PaperSet).where(PaperSet.id == set_id))
        for material_id in material_ids:
            await db.execute(
                delete(QuestionContext).where(QuestionContext.material_id == material_id)
            )
            await db.execute(delete(Material).where(Material.id == material_id))
        await db.commit()


def _options_json() -> str:
    return json.dumps(
        [{"key": key, "text": f"选项{key}"} for key in "ABCD"], ensure_ascii=False
    )


async def test_dsh_question_review_tools_lookup_batch_and_dry_run() -> None:
    from app.db.models import Material, PaperSet, Question
    from app.db.session import SessionLocal
    from app.services import dsh_tools

    material_id = "dsh-qr-material"
    set_id = "dsh-qr-set"
    first_id = "dsh-qr-question-1"
    second_id = "dsh-qr-question-2"
    with TestClient(app):
        pass
    await _cleanup_question_fixture(
        [material_id], [set_id], [first_id, second_id]
    )
    async with SessionLocal() as db:
        db.add(Material(
            id=material_id, title="答案表测试题本", status="ready",
            doc_kind="paper_book", pdf_page_count=10,
            answer_status="parsed", answer_section_count=1,
            answer_map_json=json.dumps(
                {"练习题 01 套": {"1": "D"}}, ensure_ascii=False
            ),
        ))
        await db.flush()
        db.add(PaperSet(
            id=set_id, material_id=material_id, title="练习题 01 套",
            start_page=1, end_page=2, expected_count=1, status="detected",
        ))
        db.add_all([
            Question(
                id=first_id, type="single", subject="行测", module="数量关系",
                stem="甲和乙同时出发，问甲的速度是多少？", options_json=_options_json(),
                answer_json="{}", source="vision", quality_status="needs_review",
                material_id=material_id, source_page=1, question_no=1,
                image_path="questions/first.jpg",
                crop_bbox_json="[0.1,0.1,0.9,0.5]",
            ),
            Question(
                id=second_id, type="single", subject="行测", module="数量关系",
                stem="乙和丙同时出发，问乙的速度是多少？", options_json=_options_json(),
                answer_json="{}", source="vision", quality_status="needs_review",
                material_id=material_id, source_page=1, question_no=2,
                image_path="", crop_bbox_json="",
            ),
        ])
        await db.commit()
    try:
        async with SessionLocal() as db:
            listing = await dsh_tools.list_review_questions(
                db, material_id=material_id, reason="答案缺失"
            )
            assert listing["total_pending"] == 2
            assert listing["total_matched"] == 2
            assert listing["reason_counts"]["答案缺失"] == 2
            assert {item["question_id"] for item in listing["items"]} == {
                first_id, second_id,
            }
            looked = await dsh_tools.lookup_question_answers(db, [first_id])
            assert looked["found_count"] == 1
            assert looked["results"][0]["answer"] == "D"
            assert looked["results"][0]["set_title"] == "练习题 01 套"

            dry = await dsh_tools.review_questions_batch(
                db, [{"question_id": first_id, "answer": "D"}], dry_run=True,
            )
            assert dry["dry_run"] is True
            assert dry["succeeded"] == 1
            assert dry["results"][0]["quality_status"] == "approved"
        async with SessionLocal() as db:
            unchanged = await db.get(Question, first_id)
            assert unchanged is not None
            assert unchanged.quality_status == "needs_review"
            assert unchanged.answer_json == "{}"

            real = await dsh_tools.review_questions_batch(db, [
                {"question_id": first_id, "answer": "D"},
                {"question_id": second_id, "answer": "D"},
            ])
            assert real["succeeded"] == 1
            assert real["failed"] == 1
            assert real["results"][1]["ok"] is False
            assert "原图" in real["results"][1]["error"]
        async with SessionLocal() as db:
            approved = await db.get(Question, first_id)
            assert approved is not None
            assert approved.quality_status == "approved"
            assert json.loads(approved.answer_json) == {"value": "D"}
            assert approved.context_review == ""
            failed = await db.get(Question, second_id)
            assert failed is not None
            assert failed.quality_status == "needs_review"
            assert failed.answer_json == "{}"
            detail = await dsh_tools.get_question_detail(db, first_id)
            assert detail["quality_status"] == "approved"
            assert detail["answer"] == "D"
    finally:
        await _cleanup_question_fixture(
            [material_id], [set_id], [first_id, second_id]
        )


async def test_dsh_recrop_question_uses_normalized_bbox_and_unlocks_approval(
    tmp_path, monkeypatch,
) -> None:
    from app.db.models import Material, Question
    from app.db.session import SessionLocal
    from app.services import dsh_tools, question_review

    material_id = "dsh-qr-recrop-material"
    question_id = "dsh-qr-recrop-question"
    with TestClient(app):
        pass
    await _cleanup_question_fixture([material_id], [], [question_id])
    async with SessionLocal() as db:
        db.add(Material(
            id=material_id, title="重裁测试资料", status="ready", pdf_page_count=10,
        ))
        await db.flush()
        db.add(Question(
            id=question_id, type="single", subject="行测", module="数量关系",
            stem="有 3 男 4 女，选派 2 男 2 女，共有多少种选法？",
            options_json=_options_json(), answer_json="{}",
            source="vision", quality_status="needs_review",
            material_id=material_id, source_page=2, question_no=3,
            image_path="", crop_bbox_json="",
        ))
        await db.commit()

    async def fake_page_image(_db, _row):
        page = tmp_path / "page.png"
        page.write_bytes(b"page")
        return page

    def fake_crop(_page, target, bbox):
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(json.dumps(bbox).encode())
        return True

    async def fake_locate(_db, _row, _page):
        return question_review._normalize_bbox([76, 102, 918, 191])

    monkeypatch.setattr(question_review, "ensure_question_page_image", fake_page_image)
    monkeypatch.setattr(question_review, "crop_question", fake_crop)
    monkeypatch.setattr(question_review, "_locate_bbox_with_vision", fake_locate)
    monkeypatch.setattr(question_review, "UPLOAD_DIR", tmp_path)

    assert question_review._normalize_bbox([0.1, 0.2, 0.9, 0.5]) == [
        0.1, 0.2, 0.9, 0.5,
    ]
    assert question_review._normalize_bbox([76, 102, 918, 191]) == [
        0.076, 0.102, 0.918, 0.191,
    ]
    assert question_review._normalize_bbox([0.1, 0.2, 0.1, 0.2]) is None

    try:
        async with SessionLocal() as db:
            detail = await dsh_tools.recrop_question(db, question_id)
            assert detail["crop_bbox"] == [0.076, 0.102, 0.918, 0.191]
            assert detail["has_image"] is True
            reviewed = await dsh_tools.review_question(
                db, question_id, answer="C"
            )
            assert reviewed["quality_status"] == "approved"
            assert reviewed["answer"] == "C"
    finally:
        await _cleanup_question_fixture([material_id], [], [question_id])


async def test_dsh_save_question_context_resolves_shared_material_reason() -> None:
    from app.db.models import Material, Question
    from app.db.session import SessionLocal
    from app.services import dsh_tools

    material_id = "dsh-qr-context-material"
    question_id = "dsh-qr-context-question"
    with TestClient(app):
        pass
    await _cleanup_question_fixture([material_id], [], [question_id])
    async with SessionLocal() as db:
        db.add(Material(
            id=material_id, title="材料题测试资料", status="ready", pdf_page_count=10,
        ))
        await db.flush()
        db.add(Question(
            id=question_id, type="single", subject="行测", module="资料分析",
            stem="根据上述材料，下列说法正确的是：",
            options_json=_options_json(), answer_json=json.dumps({"value": "A"}),
            source="material", quality_status="needs_review",
            material_id=material_id, source_page=3, question_no=1,
        ))
        await db.commit()
    try:
        async with SessionLocal() as db:
            before = await dsh_tools.get_question_detail(db, question_id)
            assert before["review_reason"] == "缺少题目引用的共用材料"
            saved = await dsh_tools.save_question_context(
                db, question_id, "2024年某市完成地区生产总值 1200 亿元，同比增长 5%。", [3],
            )
            assert saved["review_reason"] == ""
            assert "生产总值" in saved["context_text"]
            reviewed = await dsh_tools.review_question(db, question_id)
            assert reviewed["quality_status"] == "approved"
    finally:
        await _cleanup_question_fixture([material_id], [], [question_id])


async def test_dsh_paper_set_detail_exposes_review_items() -> None:
    from app.db.models import Material, PaperSet
    from app.db.session import SessionLocal
    from app.services import dsh_tools

    material_id = "dsh-qr-paper-material"
    set_id = "dsh-qr-paper-set"
    with TestClient(app):
        pass
    await _cleanup_question_fixture([material_id], [set_id], [])
    async with SessionLocal() as db:
        db.add(Material(id=material_id, title="套卷复核资料", status="ready"))
        await db.flush()
        db.add(PaperSet(
            id=set_id, material_id=material_id, title="套题训练 2",
            start_page=62, end_page=67, expected_count=2, question_count=2,
            answer_count=2, answer_json=json.dumps({"1": "C", "2": "D"}),
            status="partial",
            raw_json=json.dumps({
                "verification_version": 2,
                "verified_question_ids": [],
                "verification_errors": {"1": "裁图的印刷题号不符"},
                "questions": [{
                    "no": 1, "regions": [{"pdf_page": 63, "bbox": [0.1, 0.1, 0.9, 0.5]}],
                }],
            }, ensure_ascii=False),
        ))
        await db.commit()
    try:
        async with SessionLocal() as db:
            detail = await dsh_tools.get_paper_set_detail(db, set_id)
            assert detail["review_items"] == [{
                "question_no": 1,
                "reason": "裁图的印刷题号不符",
                "suggested_page": 63,
            }]
            assert detail["verified_question_count"] == 0
    finally:
        await _cleanup_question_fixture([material_id], [set_id], [])


def test_harness_stream_item_maps_reasoning_and_tool_events() -> None:
    from app.services.deepseek_harness_runner import _harness_stream_item

    calls: dict[str, str] = {}
    reasoning = _harness_stream_item({
        "type": "assistant/message",
        "data": {"message": {"content": [
            {"type": "reasoning", "text": "先看题目"},
            {"type": "reasoning", "text": "再查答案"},
            {"type": "tool-call", "id": "c1", "name": "mcp__kaogong__list_materials"},
        ]}},
    }, calls)
    assert reasoning == {"type": "reasoning", "text": "先看题目\n\n再查答案"}
    assert _harness_stream_item({
        "type": "tool/call",
        "data": {"callId": "r0", "name": "list_mcp_resources", "arguments": "{}"},
    }, calls) is None
    call = _harness_stream_item({
        "type": "tool/call",
        "data": {
            "callId": "c1", "name": "mcp__kaogong__list_materials",
            "arguments": "{\"query\": \"片段阅读\"}",
        },
    }, calls)
    assert call == {
        "type": "tool_call", "call_id": "c1", "name": "list_materials",
        "detail": "{\"query\": \"片段阅读\"}",
    }
    result = _harness_stream_item({
        "type": "tool/result",
        "data": {"message": {
            "toolCallId": "c1",
            "content": [{"type": "text", "text": "找到 1 份资料"}],
            "isError": False,
        }},
    }, calls)
    assert result == {
        "type": "tool_result", "call_id": "c1", "name": "list_materials",
        "status": "done", "summary": "找到 1 份资料",
    }
    assert _harness_stream_item({
        "type": "tool/result",
        "data": {"message": {"toolCallId": "r0", "content": [], "isError": False}},
    }, calls) is None


def test_chat_harness_streams_reasoning_and_tool_events_live(monkeypatch) -> None:
    from app.api import chat
    from app.services.deepseek_harness_runner import HarnessReply
    from app.services.dsh_llm import DshLlmConfig

    async def run_harness(message, history, **kwargs):
        on_event = kwargs.get("on_event")
        if on_event is not None:
            on_event({"type": "reasoning", "text": "先列出待复核题。"})
            on_event({
                "type": "tool_call", "call_id": "c1",
                "name": "list_review_questions", "detail": "{}",
            })
            on_event({
                "type": "tool_result", "call_id": "c1",
                "name": "list_review_questions", "status": "done",
                "summary": "2 道",
            })
            on_event({"type": "reasoning", "text": "再写回答案。"})
        return HarnessReply("处理完成。", [{
            "call_id": "c1", "name": "list_review_questions",
            "detail": "{}", "status": "done", "summary": "2 道",
        }], usage={
            "input_tokens": 120, "output_tokens": 30,
            "cache_read_tokens": 80, "cache_write_tokens": 0,
            "total_tokens": 230,
        })

    monkeypatch.setattr(chat, "run_harness_chat", run_harness)
    monkeypatch.setattr(
        chat, "resolve_dsh_llm",
        lambda llm: DshLlmConfig(
            provider="deepseek-official", model="deepseek-flash",
            api_base="https://api.deepseek.com", api_key="test-key",
        ),
    )

    async def collect_usage():
        from sqlalchemy import delete, select

        from app.db.models import LlmUsage
        from app.db.session import SessionLocal

        async with SessionLocal() as db:
            rows = list((await db.scalars(select(LlmUsage).where(
                LlmUsage.user_id == "pytest-harness-stream",
                LlmUsage.role == "deepseek_harness",
            ))).all())
            result = [
                (row.prompt_tokens, row.completion_tokens, row.total_tokens, row.provider)
                for row in rows
            ]
            await db.execute(delete(LlmUsage).where(
                LlmUsage.user_id == "pytest-harness-stream",
            ))
            await db.commit()
            return result

    with TestClient(app) as client:
        response = client.post("/api/chat/stream", json={
            "message": "看看待复核题", "assistant_mode": "dsh",
            "user_id": "pytest-harness-stream",
        })
        recorded_usage = client.portal.call(collect_usage)
    assert response.status_code == 200
    events = [
        json.loads(line[6:])
        for line in response.text.splitlines()
        if line.startswith("data: ")
    ]
    done = next(event for event in events if event["type"] == "done")
    assert done["usage"] == {
        "prompt_tokens": 200, "completion_tokens": 30, "total_tokens": 230,
    }
    assert recorded_usage == [(200, 30, 230, "deepseek")]
    types = [event["type"] for event in events]
    assert types.count("reasoning") == 2
    assert types.index("reasoning") < types.index("tool_call")
    assert types.index("tool_call") < types.index("tool_result")
    assert types.index("tool_result") < types.index("message")
    assert types.count("tool_call") == 1
    assert types.count("tool_result") == 1
    assert [
        event["text"] for event in events if event["type"] == "reasoning"
    ] == ["先列出待复核题。", "再写回答案。"]
    assert any(
        event.get("type") == "message" and event.get("text") == "处理完成。"
        for event in events
    )


def test_harness_usage_totals_from_assistant_messages() -> None:
    from app.services.deepseek_harness_runner import _usage_totals

    events = [
        {"type": "assistant/message", "data": {"usage": {
            "inputTokens": 253, "outputTokens": 77,
            "cacheReadTokens": 384, "cacheWriteTokens": 0, "totalTokens": 714,
        }}},
        {"type": "tool/result"},
        {"type": "assistant/message", "data": {"usage": {
            "inputTokens": 220, "outputTokens": 53,
            "cacheReadTokens": 512, "cacheWriteTokens": 0, "totalTokens": 785,
        }}},
    ]
    assert _usage_totals(events) == {
        "input_tokens": 473,
        "output_tokens": 130,
        "cache_read_tokens": 896,
        "cache_write_tokens": 0,
        "total_tokens": 1499,
    }
