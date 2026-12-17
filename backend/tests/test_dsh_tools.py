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
        "list_materials", "get_material_overview", "read_answer_book_for_set",
        "save_paper_set_answers",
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
