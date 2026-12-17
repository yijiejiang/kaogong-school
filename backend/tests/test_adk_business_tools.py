import json
from types import SimpleNamespace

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
        "list_materials", "reindex_material", "wait_for_material_ingest",
        "get_material_overview", "list_review_questions", "lookup_question_answers",
        "review_questions_batch", "reverify_paper_set",
    } <= assistant_tools


async def test_session_context_callback_sets_page_and_material() -> None:
    from app.agents.assistant import create_study_assistant
    from app.agents.factory import create_root_agent
    from app.schemas.settings import LlmSettings

    llm = LlmSettings(api_base="https://example.com/v1", api_key="k", default_model="t")
    root = create_root_agent(
        llm, page="library", material_id="mat-1", exam_id="exam-1"
    )
    context = SimpleNamespace(state={})
    await root.before_agent_callback(context)
    assert context.state["active_page"] == "library"
    assert context.state["active_material_id"] == "mat-1"
    assert context.state["active_exam_id"] == "exam-1"

    assistant = create_study_assistant(
        llm, attempt_id="att-1", session_id="s",
        page="library", material_id="mat-2", exam_id="exam-2",
    )
    state = SimpleNamespace(state={})
    await assistant.before_agent_callback(state)
    assert state.state["active_material_id"] == "mat-2"
    assert state.state["active_attempt_id"] == "att-1"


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
