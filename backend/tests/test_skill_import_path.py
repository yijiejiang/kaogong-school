import asyncio
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app.main import app


def _reference_pack(root: Path) -> Path:
    refs = root / "references"
    refs.mkdir(parents=True)
    (refs / "ziliao-fenxi.md").write_text(
        "## 题型 1：截位直除\n"
        "**识别**：选项首位不同，差距较大。\n"
        "\n"
        "当选项差距较大时，可以只保留前两位有效数字进行计算，减少计算量。\n"
        "\n"
        "- 先看选项首位差异\n"
        "- 根据差距决定保留两位还是三位\n"
        "- 注意：分子分母要按相同位数截取\n",
        encoding="utf-8",
    )
    return root


def _skill_md(path: Path) -> Path:
    path.mkdir(parents=True)
    (path / "SKILL.md").write_text(
        "---\n"
        "name: 截位直除技巧\n"
        "description: >\n"
        "  选项差距大时只保留前两位有效数字计算，\n"
        "  适合资料分析中的除法估算。\n"
        "---\n"
        "\n"
        "## 使用步骤\n"
        "1. 先看选项首位差距\n"
        "2. 决定截两位还是三位\n"
        "- 注意：分子分母要同时截位\n",
        encoding="utf-8",
    )
    return path


async def _remove_source(source_key: str) -> None:
    from app.db.models import Skill
    from app.db.session import SessionLocal

    async with SessionLocal() as db:
        await db.execute(delete(Skill).where(Skill.source == source_key))
        await db.commit()


def test_import_skill_pack_from_local_references_path(tmp_path) -> None:
    root = _reference_pack(tmp_path / "my-skill-pack")
    source_key = "pytest-local-ref"
    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/knowledge/skill-sources/import",
                json={"path": str(root), "source_key": source_key},
            )
            assert response.status_code == 200, response.text
            body = response.json()
            assert body["status"] == "success"
            assert body["source"] == source_key
            assert body["total"] >= 1
            assert "截位直除" in body["skills"]

            sources = client.get("/api/knowledge/skill-sources").json()["sources"]
            source = next(item for item in sources if item["source"] == source_key)
            assert source["count"] == body["total"]
            assert "资料分析" in source["modules"]
    finally:
        asyncio.run(_remove_source(source_key))


def test_import_skill_md_from_local_path_with_module(tmp_path) -> None:
    folder = _skill_md(tmp_path / "cut-skill")
    source_key = "pytest-local-skill"
    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/knowledge/skill-sources/import",
                json={
                    "path": str(folder),
                    "module": "资料分析",
                    "source_key": source_key,
                },
            )
            assert response.status_code == 200, response.text
            body = response.json()
            assert body["total"] == 1
            assert body["skills"] == ["截位直除技巧"]

            skills = client.get(
                "/api/knowledge/skills",
                params={"limit": 300},
            ).json()
            imported = next(
                item for item in skills
                if item["name"] == "截位直除技巧" and item["source"] == source_key
            )
            assert imported["module"] == "资料分析"
            assert imported["subject"] == "行测"
            assert "适合资料分析" in imported["summary"]
            assert "先看选项首位差距" in imported["steps"]
            assert any("注意" in item for item in imported["pitfalls"])
    finally:
        asyncio.run(_remove_source(source_key))


def test_import_skill_pack_tool_accepts_local_path(tmp_path) -> None:
    from app.tools import library

    folder = _skill_md(tmp_path / "tool-skill")
    source_key = "pytest-local-tool"
    try:
        with TestClient(app):
            pass
        result = asyncio.run(
            library.import_skill_pack(
                path=str(folder),
                module="判断推理",
                source_name=source_key,
            )
        )
        assert result["status"] == "success"
        assert result["total"] == 1
        assert result["source"] == source_key
        assert "已导入 1 个技能" in result["message"]
    finally:
        asyncio.run(_remove_source(source_key))


def test_import_skill_pack_rejects_missing_path(tmp_path) -> None:
    with TestClient(app) as client:
        response = client.post(
            "/api/knowledge/skill-sources/import",
            json={"path": str(tmp_path / "does-not-exist")},
        )
        assert response.status_code == 400
        assert "路径不存在" in response.json()["detail"]


def _author_pack(root: Path) -> Path:
    root.mkdir(parents=True)
    files = {
        "01-白鹭-申论结构主义.md": (
            "# 白鹭 — 申论结构主义\n\n"
            "> 申论全科。框架先行，将每道题精确拆解为固定结构。\n\n"
            "## 概括归纳题\n"
            "1. 圈出题干关键词\n"
            "2. 回到材料合并同义要点\n"
        ),
        "03-花生十三-资料分析ABRX.md": (
            "# 花生十三 — 资料分析 ABRX\n\n"
            "> 资料分析 ABRX 字母化体系与速算。\n\n"
            "## 基期量计算\n"
            "1. 识别现期量与增长率\n"
            "2. 套用 ABRX 公式估算\n"
        ),
        "04-花生十三-言语判断结构.md": (
            "# 花生十三 — 言语理解 & 判断推理\n\n"
            "> 片段阅读 + 逻辑填空 + 语句表达 + 逻辑判断。\n\n"
            "## 中心理解题\n"
            "1. 划分文段结构\n"
            "2. 找主旨句对应选项\n"
        ),
        "07-小黑-政治理论框架.md": (
            "# 小黑 — 政治理论框架\n\n"
            "> 政治理论 + 常识判断。先搭框架再填内容。\n\n"
            "## 政治理论判断题\n"
            "1. 提取题干核心表述\n"
            "2. 用排除五原则筛选项\n"
        ),
        "09-龙飞-图推视觉识别.md": (
            "# 龙飞 — 图形推理视觉识别\n\n"
            "> 平面图形推理 + 空间类图形判断。图推是识别题。\n\n"
            "## 位置类图推\n"
            "1. 看元素组成是否相同\n"
            "2. 找平移或旋转规律\n"
        ),
        "README.md": "# 公考大佬 Skills\n\n> 十位名师方法论合集，README 不是技能。\n",
        "router.md": "# Router\n\n> 根据题型匹配老师，router 不是技能。\n",
    }
    for name, text in files.items():
        (root / name).write_text(text, encoding="utf-8")
    return root


async def _source_rows(source_key: str) -> list:
    from app.db.models import Skill
    from app.db.session import SessionLocal

    async with SessionLocal() as db:
        rows = await db.execute(select(Skill).where(Skill.source == source_key))
        return list(rows.scalars())


def test_smart_import_excludes_author_skips_non_skills_and_infers_modules(
    tmp_path,
) -> None:
    root = _author_pack(tmp_path / "公考大佬-skills")
    source_key = "pytest-smart-import"
    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/knowledge/skill-sources/import",
                json={
                    "path": str(root),
                    "source_key": source_key,
                    "exclude": "花生十三",
                },
            )
            assert response.status_code == 200, response.text
            body = response.json()
            assert body["total"] == 3
            assert body["excluded"] == 2
            assert sorted(body["excluded_skills"]) == [
                "03-花生十三-资料分析ABRX",
                "04-花生十三-言语判断结构",
            ]
            assert all("花生十三" not in name for name in body["skills"])
            assert "README" not in body["skills"]
            assert "router" not in body["skills"]

            rows = client.get(
                "/api/knowledge/skills", params={"limit": 300}
            ).json()
            imported = {
                row["name"]: row
                for row in rows
                if row["source"] == source_key
            }
            assert set(imported) == {
                "01-白鹭-申论结构主义",
                "07-小黑-政治理论框架",
                "09-龙飞-图推视觉识别",
            }
            assert imported["01-白鹭-申论结构主义"]["subject"] == "申论"
            assert imported["01-白鹭-申论结构主义"]["module"] == "申论"
            assert imported["07-小黑-政治理论框架"]["module"] == "常识判断"
            assert imported["09-龙飞-图推视觉识别"]["module"] == "判断推理"
            assert not imported["07-小黑-政治理论框架"]["summary"].startswith(">")
    finally:
        asyncio.run(_remove_source(source_key))


def test_reimport_without_source_name_reuses_and_replaces_source(tmp_path) -> None:
    root = _author_pack(tmp_path / "公考大佬—skills")
    fallback_key = "公考大佬—skills"
    try:
        with TestClient(app) as client:
            first = client.post(
                "/api/knowledge/skill-sources/import",
                json={"path": str(root)},
            ).json()
            assert first["total"] == 5
            assert first["source"] == fallback_key

            second = client.post(
                "/api/knowledge/skill-sources/import",
                json={"path": str(root), "exclude": "花生十三"},
            )
            assert second.status_code == 200, second.text
            body = second.json()
            assert body["source"] == fallback_key
            assert body["total"] == 3
            assert body["excluded"] == 2
            rows = asyncio.run(_source_rows(fallback_key))
            assert len(rows) == 3
            assert all("花生十三" not in row.name for row in rows)
            assert all(row.source_ref.lower() not in {"readme.md", "router.md"} for row in rows)
    finally:
        asyncio.run(_remove_source(fallback_key))


def test_import_skill_pack_tool_filters_excluded(tmp_path) -> None:
    from app.tools import library

    root = _author_pack(tmp_path / "tool-filter-pack")
    source_key = "pytest-tool-filter"
    try:
        with TestClient(app):
            pass
        result = asyncio.run(
            library.import_skill_pack(
                path=str(root),
                source_name=source_key,
                exclude="花生十三",
            )
        )
        assert result["status"] == "success"
        assert result["total"] == 3
        assert result["excluded"] == 2
        assert "过滤 2 个" in result["message"]
    finally:
        asyncio.run(_remove_source(source_key))


def test_import_skill_pack_tool_errors_when_all_filtered(tmp_path) -> None:
    from app.tools import library

    root = _author_pack(tmp_path / "tool-filter-all")
    try:
        with TestClient(app):
            pass
        result = asyncio.run(
            library.import_skill_pack(
                path=str(root),
                source_name="pytest-all-excluded",
                exclude="申论结构主义,政治理论,图推视觉识别,ABRX,言语判断",
            )
        )
        assert result["status"] == "error"
        assert "全部剔除" in result["message"]
    finally:
        asyncio.run(_remove_source("pytest-all-excluded"))


def test_delete_skill_and_source_tools(tmp_path) -> None:
    from app.tools import library

    root = _author_pack(tmp_path / "tool-delete-pack")
    source_key = "pytest-delete-pack"
    try:
        with TestClient(app):
            pass
        imported = asyncio.run(
            library.import_skill_pack(path=str(root), source_name=source_key)
        )
        assert imported["status"] == "success"
        assert imported["total"] == 5

        deleted = asyncio.run(
            library.delete_skill("01-白鹭-申论结构主义")
        )
        assert deleted["status"] == "success"
        assert deleted["deleted"]["name"] == "01-白鹭-申论结构主义"
        assert len(asyncio.run(_source_rows(source_key))) == 4

        listed = asyncio.run(library.list_skill_sources())
        assert any(item["source"] == source_key for item in listed["sources"])

        removed = asyncio.run(library.delete_skill_source(source_key))
        assert removed["status"] == "success"
        assert removed["deleted"] == 4
        assert asyncio.run(_source_rows(source_key)) == []
    finally:
        asyncio.run(_remove_source(source_key))


def test_imported_skill_source_label_comes_from_filename_author(tmp_path) -> None:
    from app.services.skill_packs import skill_source_label

    root = _author_pack(tmp_path / "公考大佬-作者包")
    source_key = "pytest-author-pack"
    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/knowledge/skill-sources/import",
                json={"path": str(root), "source_key": source_key},
            )
            assert response.status_code == 200, response.text
            assert response.json()["total"] == 5
            payload = client.get(
                "/api/knowledge/skill-map", params={"user_id": "local-user"}
            ).json()
            prefix = f"skill-{source_key}-"
            items = {
                item["name"]: item
                for group in payload["subjects"]
                for item in group["skills"]
                if item["id"].startswith(prefix)
            }
            assert items["01-白鹭-申论结构主义"]["source_label"] == "白鹭"
            assert items["07-小黑-政治理论框架"]["source_label"] == "小黑"
            assert items["09-龙飞-图推视觉识别"]["source_label"] == "龙飞"
            assert items["03-花生十三-资料分析ABRX"]["source_label"] == "花生十三"
            assert items["01-白鹭-申论结构主义"]["origin"] == "imported"
        assert skill_source_label("公考大佬", "ziliao-fenxi.md") == "公考大佬"
        assert skill_source_label("extraction", "资料A；资料B") == "资料A、资料B"
        assert skill_source_label("extraction", "") == "资料自动抽取"
    finally:
        asyncio.run(_remove_source(source_key))


def test_tutor_and_single_assistant_expose_skill_import_tool() -> None:
    from app.agents.assistant import create_study_assistant
    from app.agents.factory import create_root_agent
    from app.schemas.settings import LlmSettings

    llm = LlmSettings(
        api_base="https://example.com/v1", api_key="k", default_model="t"
    )
    root = create_root_agent(llm)
    tutor = next(agent for agent in root.sub_agents if agent.name == "tutor")
    expected = {
        "import_skill_pack",
        "list_skill_sources",
        "delete_skill",
        "delete_skill_source",
    }
    tutor_tools = {getattr(tool, "__name__", "") for tool in tutor.tools}
    assert expected <= tutor_tools
    assistant = create_study_assistant(llm, attempt_id="", session_id="s")
    assistant_tools = {getattr(tool, "__name__", "") for tool in assistant.tools}
    assert expected <= assistant_tools
