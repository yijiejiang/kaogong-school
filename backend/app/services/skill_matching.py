"""Map questions to reusable skills by knowledge point and text signals."""

import json
import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Question, Skill

# 这些模块的技能描述的是学习节奏和应试策略，不该拿来匹配具体题干
NON_QUESTION_MODULES = {"备考规划", "答题策略"}


def _json_list(value: str) -> list:
    try:
        parsed = json.loads(value or "[]")
    except json.JSONDecodeError:
        return []
    return parsed if isinstance(parsed, list) else []


def skill_payload(skill: Skill) -> dict:
    return {
        "id": skill.id,
        "name": skill.name,
        "subject": skill.subject,
        "module": skill.module,
        "knowledge_point_id": skill.knowledge_point_id,
        "knowledge_point_name": skill.knowledge_point_name,
        "summary": skill.summary,
        "exam_patterns": _json_list(skill.exam_patterns_json),
        "signals": _json_list(skill.signals_json),
        "steps": _json_list(skill.steps_json),
        "pitfalls": _json_list(skill.pitfalls_json),
        "variants": _json_list(skill.variants_json),
        "question_design": _json_list(skill.question_design_json),
        "confidence": skill.confidence,
        "status": skill.status,
    }


async def load_skill_index(db: AsyncSession) -> dict[str, list[dict]]:
    rows = list(
        (
            await db.execute(select(Skill).where(Skill.status != "rejected"))
        ).scalars()
    )
    index: dict[str, list[dict]] = {}
    for skill in rows:
        index.setdefault(skill.knowledge_point_id, []).append(
            skill_payload(skill)
        )
    return index


def skill_belongs_to_question(skill: dict, question: Question) -> bool:
    return (
        question.module not in NON_QUESTION_MODULES
        and skill.get("subject") == question.subject
        and skill.get("module") == question.module
    )


def match_question_skills(question: Question, index: dict[str, list[dict]], limit: int = 3) -> list[dict]:
    candidates = [
        skill for group in index.values() for skill in group
        if skill_belongs_to_question(skill, question)
    ]
    text = f"{question.stem}\n{question.explanation or ''}"
    preferred = next((skill for skill in candidates if skill["id"] == question.skill_id), None)
    same_point = [
        skill for skill in candidates
        if question.knowledge_point_id and skill["knowledge_point_id"] == question.knowledge_point_id
    ]
    scored: list[tuple[int, dict]] = []
    for skill in same_point:
        score = 0
        for token in [skill.get("name", ""), *skill.get("signals", [])]:
            token = str(token).strip()
            if len(token) >= 2 and token in text:
                score += len(token)
        if score:
            scored.append((score, skill))
    scored.sort(
        key=lambda item: (bool(item[1].get("steps")), item[0]), reverse=True
    )
    matches = [skill for _, skill in scored] if scored else _match_across(text, candidates)
    if preferred is not None:
        matches = [preferred, *(skill for skill in matches if skill["id"] != preferred["id"])]
    return matches[:limit]


def match_teaching_skills(text: str, candidates: list[dict], limit: int = 3) -> list[dict]:
    scored = []
    for skill in candidates:
        if not (skill.get("steps") or skill.get("summary")):
            continue
        name = skill["name"]
        tokens = {name, re.sub(r"(?:计算与比较|计算|比较|判断)$", "", name)}
        for signal in skill.get("signals") or []:
            tokens.update(re.split(r'["+、，；]+', signal))
        score = 0
        for token in tokens:
            token = token.strip()
            if len(token) < 2:
                continue
            if token in text:
                score += 2 * len(token)
            elif (partial := _partial_score(token, text)) >= 4:
                score += partial
        if score:
            scored.append((score, skill))
    scored.sort(key=lambda item: (item[0], bool(item[1].get("steps"))), reverse=True)
    return [skill for _, skill in scored[:limit]]


def _match_across(text: str, candidates: list[dict]) -> list[dict]:
    """知识点标签不准确时，在同科目、同模块的技能里匹配信号。"""
    scored: list[tuple[int, dict]] = []
    for skill in candidates:
        score = 0
        for token in [skill.get("name", ""), *skill.get("signals", [])]:
            token = str(token).strip()
            if len(token) < 2:
                continue
            score += len(token) if token in text else _partial_score(token, text)
        if score >= 2:
            scored.append((score, skill))
    # 有步骤的优先：像「加强削弱（3-4 题，重点）」这种只是分类标签，
    # 没有任何可执行步骤，拿它当技能依据讲不出东西来
    scored.sort(
        key=lambda item: (
            bool(item[1].get("steps")),
            item[0],
        ),
        reverse=True,
    )
    return [skill for _, skill in scored]


def _partial_score(token: str, text: str) -> int:
    """名称和题干的最长公共子串长度。

    技能名多是组合词（「增长率计算与比较」），题干只会出现其中一部分
    （「增长率」）。取最长公共子串比整词匹配实用。
    """
    token = re.sub(r"（[^）]*）|\([^)]*\)|示例\s*\d*|\d+\s*题", "", token)
    cleaned = "".join(ch for ch in token if "\u4e00" <= ch <= "\u9fff")
    if len(cleaned) < 2:
        return 0

    # 从长到短找能在题干里找到的子串
    for length in range(len(cleaned), 1, -1):
        for start in range(len(cleaned) - length + 1):
            piece = cleaned[start : start + length]
            if piece in text:
                return length
    return 0
