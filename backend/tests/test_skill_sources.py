import asyncio
import json

from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app.main import app

MATERIAL_ID = "mat-pytest-extract-source"
UNIT_ID = "unit-pytest-extract-source"
NORMALIZED = "xingce-ziliao-susuan:pytest截位"
LEGACY_ID = "skill-pytest-legacy-extract"


async def _cleanup() -> None:
    from app.db.models import KnowledgeUnit, Material, Skill
    from app.db.session import SessionLocal

    async with SessionLocal() as db:
        await db.execute(delete(Skill).where(Skill.normalized_name == NORMALIZED))
        await db.execute(delete(Skill).where(Skill.id == LEGACY_ID))
        await db.execute(delete(KnowledgeUnit).where(KnowledgeUnit.id == UNIT_ID))
        await db.execute(delete(Material).where(Material.id == MATERIAL_ID))
        await db.commit()


async def _seed() -> None:
    from app.db.models import KnowledgeUnit, Material, Skill
    from app.db.session import SessionLocal
    from app.rag.extraction import _upsert_skills

    async with SessionLocal() as db:
        db.add(
            Material(
                id=MATERIAL_ID,
                title="国省考行测 · 测速讲义",
                kind="pdf",
                status="ready",
            )
        )
        db.add(
            KnowledgeUnit(
                id=UNIT_ID,
                material_id=MATERIAL_ID,
                chunk_id="",
                chunk_type="summary",
                title="截位直除",
                summary="选项差距较大时保留前两位有效数字估算。",
                skill_id=NORMALIZED,
                skill_name="测试截位直除",
                steps_json=json.dumps(["看选项首位差距", "按相同位数截位"], ensure_ascii=False),
                status="draft",
            )
        )
        await db.flush()
        unit = await db.get(KnowledgeUnit, UNIT_ID)
        assert unit is not None
        await _upsert_skills(db, [unit])
        db.add(
            Skill(
                id=LEGACY_ID,
                normalized_name="legacy:pytest-extract",
                name="旧抽取技能",
                subject="行测",
                module="资料分析",
                source="manual",
                source_unit_ids_json=json.dumps([UNIT_ID]),
                status="draft",
            )
        )
        await db.commit()


def test_extracted_skills_use_material_source_and_backfill_legacy_rows() -> None:
    from app.db.models import Skill
    from app.db.session import SessionLocal
    from app.rag.extraction import backfill_extracted_skill_sources

    asyncio.run(_cleanup())
    asyncio.run(_seed())
    try:

        async def verify() -> None:
            async with SessionLocal() as db:
                changed = await backfill_extracted_skill_sources(db)
                assert changed >= 1
                row = (
                    await db.execute(
                        select(Skill).where(Skill.normalized_name == NORMALIZED)
                    )
                ).scalar_one()
                assert row.source == "extraction"
                assert row.source_ref == "国省考行测 · 测速讲义"
                legacy = await db.get(Skill, LEGACY_ID)
                assert legacy is not None
                assert legacy.source == "extraction"
                assert legacy.source_ref == "国省考行测 · 测速讲义"

        asyncio.run(verify())

        with TestClient(app) as client:
            extracted = client.get(
                "/api/knowledge/skill-map", params={"origin": "extracted"}
            ).json()
            items = [
                item
                for group in extracted["subjects"]
                for item in group["skills"]
            ]
            item = next(
                skill for skill in items if skill["name"] == "测试截位直除"
            )
            assert item["origin"] == "extracted"
            assert item["source_label"] == "国省考行测 · 测速讲义"

            manual = client.get(
                "/api/knowledge/skill-map", params={"origin": "manual"}
            ).json()
            manual_names = {
                skill["name"]
                for group in manual["subjects"]
                for skill in group["skills"]
            }
            assert "测试截位直除" not in manual_names
            assert "旧抽取技能" not in manual_names
    finally:
        asyncio.run(_cleanup())


def test_extracted_skill_without_units_falls_back_to_generic_label() -> None:
    from app.db.models import Skill
    from app.db.session import SessionLocal
    from app.rag.extraction import backfill_extracted_skill_sources

    async def verify() -> None:
        async with SessionLocal() as db:
            db.add(
                Skill(
                    id="skill-pytest-orphan-extract",
                    normalized_name="legacy:pytest-orphan",
                    name="孤立抽取技能",
                    subject="行测",
                    module="资料分析",
                    source="manual",
                    source_unit_ids_json=json.dumps(["missing-unit"]),
                    status="draft",
                )
            )
            await db.commit()
            await backfill_extracted_skill_sources(db)
            row = await db.get(Skill, "skill-pytest-orphan-extract")
            assert row is not None
            assert row.source == "extraction"
            assert row.source_ref == ""
            await db.execute(delete(Skill).where(Skill.id == row.id))
            await db.commit()

    asyncio.run(verify())
