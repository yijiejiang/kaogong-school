import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from app.main import app


async def _cleanup(material_ids: list[str], set_ids: list[str], question_ids: list[str]):
    from app.db.models import Job, Material, PaperSet, Question, QuestionContext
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
            await db.execute(
                delete(Job).where(Job.payload_json.contains(material_id))
            )
            await db.execute(delete(Material).where(Material.id == material_id))
        await db.commit()


def _options() -> str:
    return json.dumps(
        [{"key": key, "text": f"选项{key}"} for key in "ABCD"], ensure_ascii=False
    )


def test_agents_register_business_tools() -> None:
    from app.agents.assistant import create_study_assistant
    from app.agents.factory import create_root_agent
    from app.schemas.settings import LlmSettings

    llm = LlmSettings(api_base="https://example.com/v1", api_key="k", default_model="t")
    root = create_root_agent(llm)
    organizer = next(agent for agent in root.sub_agents if agent.name == "organizer")
    collector = next(agent for agent in root.sub_agents if agent.name == "collector")
    organizer_tools = {tool.__name__ for tool in organizer.tools}
    assert {
        "search_material_chunks",
        "list_materials", "reindex_material", "wait_for_material_ingest",
        "get_material_overview", "read_material_pages", "get_paper_set_detail",
        "read_answer_book_for_set", "save_paper_set_answers", "reverify_paper_set",
        "list_review_questions", "lookup_question_answers",
        "review_questions_batch", "recrop_question", "save_question_context",
    } <= organizer_tools
    collector_tools = {tool.__name__ for tool in collector.tools}
    assert {"get_material_overview", "read_material_pages"} <= collector_tools
    assert "web_search" not in organizer_tools

    assistant = create_study_assistant(
        llm, attempt_id="", session_id="s", write_key="w"
    )
    assistant_tools = {tool.__name__ for tool in assistant.tools}
    assert {
        "search_material_chunks",
        "list_materials", "reindex_material", "wait_for_material_ingest",
        "get_material_overview", "list_review_questions", "lookup_question_answers",
        "review_questions_batch", "reverify_paper_set",
    } <= assistant_tools


async def test_session_context_callback_sets_page_and_material() -> None:
    from app.agents.assistant import create_study_assistant
    from app.agents.factory import create_root_agent
    from app.schemas.settings import LlmSettings

    llm = LlmSettings(api_base="https://example.com/v1", api_key="k", default_model="t")
    mentioned = [{
        "material_id": "mat-mention-1", "title": "图推讲义", "status": "ready",
        "chunk_count": 12, "pdf_pages": 30,
    }]
    root = create_root_agent(
        llm, page="library", material_id="mat-1", exam_id="exam-1",
        mentioned_materials=mentioned,
    )
    context = SimpleNamespace(state={})
    await root.before_agent_callback(context)
    assert context.state["active_page"] == "library"
    assert context.state["active_material_id"] == "mat-1"
    assert context.state["active_exam_id"] == "exam-1"
    assert context.state["mentioned_material_ids"] == ["mat-mention-1"]
    assert context.state["mentioned_material_titles"] == ["图推讲义"]
    assert "《图推讲义》" in root.instruction
    assert "search_material_chunks" in root.instruction

    assistant = create_study_assistant(
        llm, attempt_id="att-1", session_id="s",
        page="library", material_id="mat-2", exam_id="exam-2",
        mentioned_materials=mentioned,
    )
    state = SimpleNamespace(state={})
    await assistant.before_agent_callback(state)
    assert state.state["active_material_id"] == "mat-2"
    assert state.state["active_attempt_id"] == "att-1"
    assert state.state["mentioned_material_ids"] == ["mat-mention-1"]
    assert "mat-mention-1" in assistant.instruction


async def test_mentions_scope_search_and_build_harness_context() -> None:
    from app.db.models import Chunk, Material
    from app.db.session import SessionLocal
    from app.services import dsh_tools
    from app.services.harness_context import build_harness_context
    from app.tools import business, library

    first_id = "adk-mention-a"
    second_id = "adk-mention-b"
    with TestClient(app):
        pass

    async def cleanup() -> None:
        async with SessionLocal() as db:
            await db.execute(delete(Chunk).where(Chunk.material_id.in_([first_id, second_id])))
            await db.execute(delete(Material).where(Material.id.in_([first_id, second_id])))
            await db.commit()

    await cleanup()
    async with SessionLocal() as db:
        db.add_all([
            Material(id=first_id, title="速算讲义", status="ready", chunk_count=1),
            Material(id=second_id, title="其他资料", status="ready", chunk_count=1),
        ])
        await db.flush()
        db.add_all([
            Chunk(
                id="adk-mention-chunk-a", material_id=first_id, chunk_index=0,
                content="资料分析速算技巧包括截位直除和假设分配。", content_hash="h-a",
                page=1, chunk_type="text",
            ),
            Chunk(
                id="adk-mention-chunk-b", material_id=second_id, chunk_index=0,
                content="资料分析速算技巧在另一份资料里也提到。", content_hash="h-b",
                page=2, chunk_type="text",
            ),
        ])
        await db.commit()
    try:
        ctx = SimpleNamespace(state={
            "mentioned_material_ids": [first_id], "active_material_id": second_id,
        })
        assert business.resolve_material_id(ctx) == first_id
        assert business.resolve_material_id(ctx, second_id) == second_id
        result = await business.search_material_chunks(ctx, "资料分析速算技巧")
        assert result["status"] == "success"
        assert result["chunks"]
        assert all(chunk["material_id"] == first_id for chunk in result["chunks"])
        assert "速算讲义" in result["citations"][0]
        scoped = await library.search_materials("资料分析速算技巧", ctx)
        assert scoped["status"] == "success"
        assert scoped["chunks"]
        assert all(chunk["material_id"] == first_id for chunk in scoped["chunks"])

        async with SessionLocal() as db:
            both = await dsh_tools.search_material_chunks(
                db, "资料分析速算技巧", material_ids=[first_id, second_id]
            )
            assert {chunk["material_id"] for chunk in both["chunks"]} == {
                first_id, second_id,
            }
            with pytest.raises(dsh_tools.DshToolError):
                await dsh_tools.search_material_chunks(db, "速算", material_id="missing-id")
            context = await build_harness_context(
                db, user_id="local-user", message="这份讲义的速算技巧有哪些？",
                previous_user_message="", page="", material_id="", exam_id="",
                attempt_id="", material_ids=[first_id],
            )
            assert context["mentioned_materials"][0]["material_id"] == first_id
            assert context["mentioned_materials"][0]["title"] == "速算讲义"
            assert context["mentioned_excerpts"]
            assert all(
                item["material_id"] == first_id
                for item in context["mentioned_excerpts"]
            )
            assert "search_material_chunks" in context["mention_note"]
    finally:
        await cleanup()


async def test_business_tools_wrap_material_and_question_review() -> None:
    from app.db.models import Material, PaperSet, Question
    from app.db.session import SessionLocal
    from app.tools import business, library

    material_id = "adk-biz-material"
    set_id = "adk-biz-set"
    question_id = "adk-biz-question"
    with TestClient(app):
        pass
    await _cleanup([material_id], [set_id], [question_id])
    async with SessionLocal() as db:
        db.add(Material(
            id=material_id, title="花生片段阅读600题-题本【下】", status="ready",
            doc_kind="paper_book", pdf_page_count=10, pdf_index_status="partial",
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
        db.add(Question(
            id=question_id, type="single", subject="行测", module="数量关系",
            stem="甲和乙同时出发，问甲的速度是多少？", options_json=_options(),
            answer_json="{}", source="vision", quality_status="needs_review",
            material_id=material_id, source_page=1, question_no=1,
            image_path="questions/biz.jpg",
            crop_bbox_json="[0.1,0.1,0.9,0.5]",
        ))
        await db.commit()
    ctx = SimpleNamespace(state={"active_material_id": material_id})
    try:
        listed = await library.list_materials(
            ctx, query="花生片段阅读 600 题-题本下"
        )
        assert listed["status"] == "success"
        assert listed["count"] == 1
        assert listed["materials"][0]["material_id"] == material_id
        assert listed["materials"][0]["pending_review_questions"] == 1

        overview = await business.get_material_overview(ctx)
        assert overview["status"] == "success"
        assert overview["material_id"] == material_id
        assert overview["page_status_counts"] == {}
        assert overview["pdf_index_status"] == "partial"
        assert overview["pending_review_questions"] == 1
        assert overview["paper_sets"][0]["set_id"] == set_id

        detail = await business.get_paper_set_detail(ctx, set_id)
        assert detail["status"] == "success"
        assert detail["title"] == "练习题 01 套"

        review_list = await business.list_review_questions(ctx)
        assert review_list["status"] == "success"
        assert review_list["total_matched"] == 1
        assert review_list["items"][0]["question_id"] == question_id
        assert review_list["items"][0]["review_reason"] == "答案缺失"

        looked = await business.lookup_question_answers(ctx, [question_id])
        assert looked["found_count"] == 1
        assert looked["results"][0]["answer"] == "D"

        dry = await business.review_questions_batch(
            ctx, [{"question_id": question_id, "answer": "D"}], dry_run=True
        )
        assert dry["succeeded"] == 1
        async with SessionLocal() as db:
            still_pending = await db.get(Question, question_id)
            assert still_pending is not None
            assert still_pending.quality_status == "needs_review"

        real = await business.review_questions_batch(
            ctx, [{"question_id": question_id, "answer": "D"}]
        )
        assert real["succeeded"] == 1
        approved = await business.get_question_detail(ctx, question_id)
        assert approved["quality_status"] == "approved"
        assert approved["answer"] == "D"

        missing = await business.get_question_detail(ctx, "not-found")
        assert missing["status"] == "error"
        assert "题目不存在" in missing["message"]
    finally:
        await _cleanup([material_id], [set_id], [question_id])


async def test_reindex_tool_passes_options_and_resolves_selected_material(monkeypatch) -> None:
    from app.db.models import Material
    from app.db.session import SessionLocal
    from app.tools import library

    material_id = "adk-biz-reindex"
    with TestClient(app):
        pass
    await _cleanup([material_id], [], [])
    async with SessionLocal() as db:
        db.add(Material(id=material_id, title="可重试资料", status="ready"))
        await db.commit()

    captured = {}

    async def fake_reindex(db, resolved, request):
        captured["material_id"] = resolved
        captured["request"] = request
        return await db.get(Material, resolved)

    monkeypatch.setattr(library, "reindex_service", fake_reindex)
    ctx = SimpleNamespace(state={"active_material_id": material_id})
    try:
        result = await library.reindex_material(
            ctx, pdf_mode="vision", pages=[2, 3], retry_incomplete=True
        )
        assert result["status"] == "success"
        assert captured["material_id"] == material_id
        assert captured["request"].pdf_mode == "vision"
        assert captured["request"].pages == [2, 3]
        assert captured["request"].retry_incomplete is True
        assert "第 2, 3 页" in result["message"]
    finally:
        await _cleanup([material_id], [], [])


def test_chat_request_context_reaches_single_assistant(monkeypatch) -> None:
    from app.api import chat

    recorded = {}
    original = chat.create_study_assistant

    def capture(llm, **kwargs):
        recorded.update(kwargs)
        return original(llm, **kwargs)

    monkeypatch.setattr(chat, "create_study_assistant", capture)
    with TestClient(app) as client:
        response = client.post("/api/chat/stream", json={
            "message": "看看这份资料",
            "user_id": "pytest-adk-context",
            "page": "library",
            "material_id": "mat-context-1",
            "exam_id": "exam-context-1",
        })
    assert response.status_code == 200
    assert recorded["page"] == "library"
    assert recorded["material_id"] == "mat-context-1"
    assert recorded["exam_id"] == "exam-context-1"


def test_chat_request_material_mentions_reach_single_assistant(monkeypatch) -> None:
    from app.api import chat
    from app.db.models import Material
    from app.db.session import SessionLocal

    material_id = "mat-mention-context"
    recorded = {}
    original = chat.create_study_assistant

    def capture(llm, **kwargs):
        recorded.update(kwargs)
        return original(llm, **kwargs)

    monkeypatch.setattr(chat, "create_study_assistant", capture)

    async def seed() -> None:
        async with SessionLocal() as db:
            await db.execute(delete(Material).where(Material.id == material_id))
            db.add(Material(id=material_id, title="图推讲义", status="ready"))
            await db.commit()

    async def cleanup() -> None:
        async with SessionLocal() as db:
            await db.execute(delete(Material).where(Material.id == material_id))
            await db.commit()

    with TestClient(app) as client:
        client.portal.call(seed)
        try:
            response = client.post("/api/chat/stream", json={
                "message": "@图推讲义 这一页讲了什么",
                "user_id": "pytest-adk-mentions",
                "material_ids": [material_id],
            })
        finally:
            client.portal.call(cleanup)
    assert response.status_code == 200
    assert recorded["mentioned_materials"] == [{
        "material_id": material_id,
        "title": "图推讲义",
        "status": "ready",
        "kind": "file",
        "doc_kind": "",
        "chunk_count": 0,
        "pdf_pages": 0,
        "subject": "",
        "module": "",
    }]


async def test_harness_context_collects_excerpts_from_every_mentioned_material() -> None:
    from app.db.models import Chunk, Material
    from app.db.session import SessionLocal
    from app.services.harness_context import build_harness_context

    ids = [f"ctx-four-{index}" for index in range(1, 5)]
    with TestClient(app):
        pass

    async def cleanup() -> None:
        async with SessionLocal() as db:
            await db.execute(delete(Chunk).where(Chunk.material_id.in_(ids)))
            await db.execute(delete(Material).where(Material.id.in_(ids)))
            await db.commit()

    await cleanup()
    try:
        async with SessionLocal() as db:
            for index, material_id in enumerate(ids, start=1):
                db.add(
                    Material(
                        id=material_id,
                        title=f"对比资料{index}",
                        status="ready",
                        chunk_count=1,
                    )
                )
            await db.flush()
            for index, material_id in enumerate(ids, start=1):
                db.add(
                    Chunk(
                        id=f"{material_id}-chunk",
                        material_id=material_id,
                        chunk_index=0,
                        content=(
                            f"第{index}篇资料分析速算技巧：截位直除与假设分配。"
                            + "这是用于验证长上下文片段的补充说明。" * 30
                            + f" 独特标记{index}。"
                        ),
                        content_hash=f"hash-{index}",
                        page=index,
                        chunk_type="text",
                    )
                )
            await db.commit()
            context = await build_harness_context(
                db,
                user_id="local-user",
                message="请对比这四篇资料分析速算技巧",
                previous_user_message="",
                page="",
                material_id="",
                exam_id="",
                attempt_id="",
                material_ids=ids,
            )
        excerpts = context["mentioned_excerpts"]
        assert {item["material_id"] for item in excerpts} == set(ids)
        assert any(len(item["content"]) > 500 for item in excerpts)
        assert "top_k" in context["mention_note"]
        assert "read_material_pages" in context["mention_note"]
    finally:
        await cleanup()
