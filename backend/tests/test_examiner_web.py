from app.exams.ai_generator import _build_prompt, _normalize_question, needs_web

KP_OPTIONS = [{"id": "kp1", "name": "时政热点"}]
SOURCES = [
    {
        "title": "某政策发布",
        "url": "https://example.com/news",
        "date": "2026-11-30",
        "content": (
            "关于该政策，下列说法正确的是？A. 甲 B. 乙 C. 丙 D. 丁 "
            "答案：A。政策摘要。"
        ),
    }
]


def test_needs_web_for_current_affairs_modules():
    assert needs_web("行测", "常识判断", [])
    assert needs_web("申论", "文章写作", [])
    assert needs_web("行测", "言语理解与表达", [{"name": "时政新闻"}])
    assert not needs_web("行测", "资料分析", [{"name": "增长率"}])


def test_prompt_includes_sources():
    prompt = _build_prompt(
        "行测", "常识判断", 2, "medium", KP_OPTIONS, SOURCES
    )
    assert "[1] 某政策发布" in prompt
    assert "https://example.com/news" in prompt
    assert "source_index" in prompt


def test_prompt_without_sources_has_no_source_field():
    prompt = _build_prompt("行测", "资料分析", 2, "medium", KP_OPTIONS)
    assert "source_index" not in prompt
    assert "联网检索" not in prompt


def test_source_attached_to_explanation():
    raw = {
        "stem": "关于该政策，下列说法正确的是？",
        "options": [
            {"key": "A", "text": "甲"},
            {"key": "B", "text": "乙"},
            {"key": "C", "text": "丙"},
            {"key": "D", "text": "丁"},
        ],
        "answer": "A",
        "explanation": "解析",
        "knowledge_point_id": "kp1",
        "source_index": 1,
    }
    question = _normalize_question(
        raw,
        subject="行测",
        module="常识判断",
        kp_options=KP_OPTIONS,
        difficulty="medium",
        index=0,
        sources=SOURCES,
    )
    assert question is not None
    assert "来源：某政策发布" in question["explanation"]
    assert "https://example.com/news" in question["explanation"]


def test_invalid_source_index_is_rejected():
    raw = {
        "stem": "关于该政策，下列说法正确的是？",
        "options": [
            {"key": "A", "text": "甲"},
            {"key": "B", "text": "乙"},
            {"key": "C", "text": "丙"},
            {"key": "D", "text": "丁"},
        ],
        "answer": "A",
        "explanation": "解析",
        "knowledge_point_id": "kp1",
        "source_index": 9,
    }
    question = _normalize_question(
        raw,
        subject="行测",
        module="常识判断",
        kp_options=KP_OPTIONS,
        difficulty="medium",
        index=0,
        sources=SOURCES,
    )
    assert question is None


def test_web_tools_only_on_expected_agents():
    from app.agents.factory import create_root_agent
    from app.schemas.settings import LlmSettings

    root = create_root_agent(LlmSettings(default_model="gpt-4o"))
    agents = {agent.name: agent for agent in [root, *root.sub_agents]}

    def tool_names(agent) -> set[str]:
        return {getattr(tool, "__name__", "") for tool in (agent.tools or [])}

    for name in ("counselor", "tutor", "examiner", "collector"):
        assert {"web_search", "read_web_page"} <= tool_names(agents[name])

    for name in ("grader", "supervisor", "organizer"):
        assert "web_search" not in tool_names(agents[name])
