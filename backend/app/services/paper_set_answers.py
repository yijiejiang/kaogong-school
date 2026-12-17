"""Save reviewed paper-set answers and keep linked questions in sync."""

from __future__ import annotations

import json

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import PaperSet, Question
from app.services.paper_set_verification import verified_question_ids
from app.services.question_assets import PAPER_ORIGINAL_SOURCE
from app.services.question_identity import (
    question_is_referenced,
    revise_question,
)
from app.services.question_validation import answer_choices, answer_payload, check_question


class PaperAnswerError(ValueError):
    def __init__(self, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


def _evidence_entry(value: str, item: dict) -> dict | None:
    page = item.get("page")
    if type(page) is not int or page <= 0:
        return None
    explanation_page = item.get("explanation_page")
    return {
        "value": value,
        "page": page,
        "explanation_page": (
            explanation_page
            if type(explanation_page) is int and explanation_page > 0
            else None
        ),
        "authoritative": True,
    }


async def save_paper_set_answers(
    db: AsyncSession,
    set_id: str,
    answers: dict[str, str],
    *,
    evidence: dict[str, dict] | None = None,
) -> PaperSet:
    row = await db.get(PaperSet, set_id)
    if row is None:
        raise PaperAnswerError("套卷不存在。", status_code=404)
    cleaned: dict[int, str] = {}
    for key, value in answers.items():
        try:
            number = int(key)
        except (TypeError, ValueError) as exc:
            raise PaperAnswerError(f"题号不合法：{key}", status_code=400) from exc
        choices = answer_choices(value)
        if str(value).strip() and (
            not choices or any(choice not in "ABCD" for choice in choices)
        ):
            raise PaperAnswerError(
                f"第 {number} 题的答案格式不合法。", status_code=422
            )
        letter = "".join(choices)
        if number > 0 and letter:
            cleaned[number] = letter

    row.answer_json = json.dumps(
        {str(number): letter for number, letter in sorted(cleaned.items())},
        ensure_ascii=False,
    )
    previous_evidence = json.loads(row.answer_evidence_json or "{}")
    current_evidence: dict[str, dict] = {}
    for number, letter in cleaned.items():
        item = previous_evidence.get(str(number))
        if isinstance(item, dict) and item.get("value") == letter:
            current_evidence[str(number)] = item
    for key, item in (evidence or {}).items():
        try:
            number = int(key)
        except (TypeError, ValueError):
            continue
        if number not in cleaned or not isinstance(item, dict):
            continue
        entry = _evidence_entry(cleaned[number], item)
        if entry is not None:
            current_evidence[str(number)] = entry
    row.answer_evidence_json = json.dumps(current_evidence, ensure_ascii=False)

    previous_issues = json.loads(row.answer_issues_json or "{}")
    remaining_issues: dict[str, dict] = {}
    if isinstance(previous_issues, dict):
        for key, item in previous_issues.items():
            try:
                number = int(key)
            except (TypeError, ValueError):
                continue
            if number not in cleaned:
                remaining_issues[str(number)] = item
    row.answer_issues_json = json.dumps(remaining_issues, ensure_ascii=False)
    row.answer_count = len(cleaned)
    row.expected_count = max(row.expected_count, row.question_count, len(cleaned))

    questions = list(
        (
            await db.execute(
                select(Question).where(
                    Question.paper_set_id == set_id,
                    Question.source != PAPER_ORIGINAL_SOURCE,
                    Question.quality_status != "archived",
                )
            )
        ).scalars()
    )
    verified = verified_question_ids(row.raw_json) or set()
    for index, question in enumerate(questions):
        letter = cleaned.get(question.question_no, "")
        qtype = "multiple" if len(letter) > 1 else "single"
        canonical = json.dumps(answer_payload(qtype, letter), ensure_ascii=False)
        try:
            previous = json.loads(question.answer_json or "{}")
        except json.JSONDecodeError:
            previous = {}
        if isinstance(previous, dict):
            previous = previous.get("value")
        changed = qtype != question.type or answer_choices(previous) != answer_choices(letter)
        if changed and await question_is_referenced(db, question.id):
            was_verified = question.id in verified
            question = await revise_question(db, question)
            questions[index] = question
            if was_verified:
                verified.add(question.id)
        question.answer_json = canonical
        question.type = qtype
        ok, _ = check_question(
            qtype=question.type,
            stem=question.stem,
            options_json=question.options_json,
            answer_json=question.answer_json,
        )
        question.quality_status = (
            "approved" if ok and letter and question.id in verified else "needs_review"
        )

    if verified:
        raw = json.loads(row.raw_json)
        raw["verified_question_ids"] = sorted(verified)
        row.raw_json = json.dumps(raw, ensure_ascii=False)
    all_answered = bool(questions) and all(
        question.quality_status == "approved" for question in questions
    )
    if all_answered and row.question_count >= row.expected_count:
        row.status = "ready"
        row.error = ""
    elif questions:
        row.status = "partial"
    await db.commit()
    await db.refresh(row)
    return row
