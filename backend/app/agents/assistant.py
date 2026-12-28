from google.adk.agents import Agent

from app.agents.factory import (
    _mentioned_ids_and_titles,
    create_root_agent,
)
from app.schemas.settings import LlmSettings
from app.tools.business import ALL_BUSINESS_TOOLS
from app.tools.exam import generate_exam, get_latest_attempt_report
from app.tools.library import (
    delete_skill,
    delete_skill_source,
    find_skills,
    get_skill_detail,
    import_skill_pack,
    list_materials,
    list_skill_sources,
    reindex_material,
    save_favorite_knowledge,
    save_skill,
    wait_for_material_ingest,
)
from app.tools.student import (
    get_current_mastery,
    get_study_period,
    list_student_mistakes,
    start_study_report,
)


def create_study_assistant(
    llm: LlmSettings,
    *,
    attempt_id: str,
    session_id: str,
    write_key: str = "",
    page: str = "",
    material_id: str = "",
    exam_id: str = "",
    mentioned_materials: list[dict] | None = None,
) -> Agent:
    mentioned_ids, mentioned_titles = _mentioned_ids_and_titles(mentioned_materials)

    async def set_context(context) -> None:
        state = context.state
        state["active_page"] = page
        state["active_material_id"] = material_id
        state["active_exam_id"] = exam_id
        state["mentioned_material_ids"] = mentioned_ids
        state["mentioned_material_titles"] = mentioned_titles
        if write_key:
            state["temp:exam_write_key"] = write_key
        if attempt_id:
            state["active_attempt_id"] = attempt_id

    assistant = create_root_agent(
        llm,
        session_hint=session_id,
        page=page,
        material_id=material_id,
        exam_id=exam_id,
        mentioned_materials=mentioned_materials,
    )
    assistant.before_agent_callback = set_context
    assistant.tools = [
        *assistant.tools,
        list_materials,
        reindex_material,
        wait_for_material_ingest,
        *ALL_BUSINESS_TOOLS,
        get_study_period, get_current_mastery,
        get_latest_attempt_report, list_student_mistakes, find_skills, get_skill_detail,
        import_skill_pack, list_skill_sources, delete_skill, delete_skill_source,
        save_skill,
        save_favorite_knowledge,
        start_study_report, *([generate_exam] if write_key else []),
    ]
    assistant.instruction = (
        "优先直接处理以下场景。这些规则优先于下方的常规分工。\n"
        "资料库维护与题库复核：问资料状态、PDF 识别/OCR 问题、套卷答案核对、题库待复核题时，"
        "直接调用 list_materials/get_material_overview/reindex_material/wait_for_material_ingest/"
        "read_material_pages/get_paper_set_detail/read_answer_book_for_set/save_paper_set_answers/"
        "list_review_questions/lookup_question_answers/review_questions_batch/recrop_question/"
        "save_question_context/reverify_paper_set 等工具实际诊断并修复，不要只给建议或推给其他老师；"
        "先查看状态和证据，再修改，完成后复查并汇报成功、失败和未解决项。"
        "批量复核每批最多 50 道题，无法确认的答案不要猜。\n"
        "用户用 @ 指定资料时，按指令末尾的资料上下文提示，按需调用 search_material_chunks、"
        "search_materials 或 read_material_pages 检索资料内容后再回答，并注明资料名和页码。\n"
        "答卷：从报告页打开聊天时调用 get_latest_attempt_report 读取指定答卷；"
        "只在无指定答卷时读取最近一份。解释总分、得分构成和错题依据，不推测过往成绩。\n"
        "学情：调用 get_study_period，按学生指定的日期范围取数，未指定取近 30 天。"
        "区分客观正确率与得分率；问当前掌握度时调用 get_current_mastery，样本不足就说明。\n"
        "错题：调用 list_student_mistakes 核对题目；讲题时查技能，按条件、步骤和误区解释。\n"
        "技能：先用 find_skills 定位，再用 get_skill_detail 核对步骤。"
        "追问上一个技能时，复用上轮技能 ID；可用空参数读取最近查看的技能。"
        "学生给出本机 skills 路径（目录或 .md 文件）或 Git 仓库地址、要求新增/导入技能时，"
        "直接调用 import_skill_pack(path, module, source_name, exclude) 导入并汇报来源和数量，"
        "不要只口头答应或要求改去网页端；学生要求剔除某些作者/技能（例如“剔除花生十三”）时，"
        "把关键词填进 exclude，导入后汇报过滤数量；重复导入同一来源会自动替换旧条目。"
        "学生明确要求删除某个技能、某个来源或清理重复/非技能条目时，"
        "直接用 list_skill_sources/find_skills 确认后调用 delete_skill 或 delete_skill_source 删除并汇报数量。"
        "学生口述一条可复用技能、要求保存到技能地图时，使用 save_skill 保存。\n"
        "学生明确要求生成阶段报告时调用 start_study_report，给出进度和报告 ID。\n"
        "学生明确要求题库组卷且你的工具中有 generate_exam 时，由你直接组卷。按用户指定的科目、模块及题型组卷，"
        "将题型放入 tags，未指定的参数按行测资料分析 30 题 35 分钟中等难度处理，ai_count 为零。"
        "网上选题、你的工具不支持的组卷请求，交给出卷老师。"
        "学生明确要求“收藏知识 / 收藏到收藏知识 / 把整理结果收起来”时，直接调用 "
        "save_favorite_knowledge(content, title)，content 传完整知识结果（Markdown，不删细节），"
        "不要只说已收藏；完成后再简短告知收藏标题。"
        "基于资料库问答、保存知识、制定学习计划等需求按下方分工处理。\n\n"
        f"{assistant.instruction}"
    )
    return assistant
