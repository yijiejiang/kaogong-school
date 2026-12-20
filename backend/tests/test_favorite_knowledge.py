import asyncio
import uuid
from types import SimpleNamespace

from fastapi.testclient import TestClient
from sqlalchemy import delete

from app.db.models import FavoriteKnowledge
from app.db.session import SessionLocal, init_db
from app.main import app
from app.services import dsh_tools
from app.tools import library as library_tools


def test_favorite_knowledge_api_crud_and_dedupe() -> None:
    user = f"pytest-fav-{uuid.uuid4().hex[:8]}"
    with TestClient(app) as client:
        content = "# 牛吃草问题\n\n核心是原有草量固定，草每天均匀生长。"
        created = client.post(
            "/api/knowledge/favorites",
            json={
                "user_id": user,
                "content": content,
                "source": "chat",
                "author": "tutor",
                "session_id": "s1",
                "message_id": "m1",
            },
        )
        assert created.status_code == 200, created.text
        item = created.json()
        assert item["title"] == "牛吃草问题"
        assert item["duplicate"] is False
        assert item["content"] == content

        duplicated = client.post(
            "/api/knowledge/favorites",
            json={"user_id": user, "content": f"  {content}  "},
        )
        assert duplicated.status_code == 200
        assert duplicated.json()["id"] == item["id"]
        assert duplicated.json()["duplicate"] is True

        listed = client.get(
            "/api/knowledge/favorites", params={"user_id": user}
        ).json()
        assert len(listed) == 1
        assert listed[0]["id"] == item["id"]

        detail = client.get(
            f"/api/knowledge/favorites/{item['id']}",
            params={"user_id": user},
        )
        assert detail.status_code == 200
        assert detail.json()["title"] == "牛吃草问题"
        assert detail.json()["content"] == content
        assert (
            client.get(
                f"/api/knowledge/favorites/{item['id']}",
                params={"user_id": f"{user}-other"},
            ).status_code
            == 404
        )

        filtered = client.get(
            "/api/knowledge/favorites",
            params={"user_id": user, "query": "原有草量"},
        ).json()
        assert len(filtered) == 1
        assert (
            client.get(
                "/api/knowledge/favorites", params={"user_id": user, "query": "不相关"}
            ).json()
            == []
        )
        assert (
            client.get(
                "/api/knowledge/favorites", params={"user_id": f"{user}-other"}
            ).json()
            == []
        )

        empty = client.post(
            "/api/knowledge/favorites", json={"user_id": user, "content": "   "}
        )
        assert empty.status_code == 400

        removed = client.delete(
            f"/api/knowledge/favorites/{item['id']}", params={"user_id": user}
        )
        assert removed.status_code == 200
        assert (
            client.get(
                "/api/knowledge/favorites", params={"user_id": user}
            ).json()
            == []
        )


def test_agent_tools_save_favorite_knowledge(monkeypatch) -> None:
    user = f"pytest-fav-tool-{uuid.uuid4().hex[:8]}"
    monkeypatch.setenv("KAOGONG_DSH_USER_ID", user)

    async def scenario():
        await init_db()
        async with SessionLocal() as db:
            adk_result = await library_tools.save_favorite_knowledge(
                content="# 资料分析截位直除\n\n选项差距大时截两位。",
                title="截位直除",
                tool_context=SimpleNamespace(state={"user_id": user}),
            )
            dsh_result = await dsh_tools.dispatch_tool(
                db,
                "save_favorite_knowledge",
                {
                    "content": "## 增长率比较\n\n现期与基期比较看倍数关系。",
                    "title": "",
                },
            )
        assert adk_result["status"] == "success"
        assert adk_result["title"] == "截位直除"
        assert dsh_result["status"] == "success"
        assert dsh_result["title"] == "增长率比较"
        assert "save_favorite_knowledge" in {
            item["name"] for item in dsh_tools.TOOL_SPECS
        }
        assert "save_favorite_knowledge" in dsh_tools.TOOL_HANDLERS
        try:
            async with SessionLocal() as db:
                rows = (
                    await db.execute(
                        __import__("sqlalchemy").select(FavoriteKnowledge).where(
                            FavoriteKnowledge.user_id == user
                        )
                    )
                ).scalars().all()
                assert {row.title for row in rows} == {
                    "截位直除",
                    "增长率比较",
                }
        finally:
            async with SessionLocal() as db:
                await db.execute(
                    delete(FavoriteKnowledge).where(
                        FavoriteKnowledge.user_id == user
                    )
                )
                await db.commit()

    asyncio.run(scenario())
