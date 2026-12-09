from datetime import datetime

from pydantic import BaseModel, ConfigDict


class PaperSetOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    material_id: str
    title: str
    order_index: int = 0
    printed_start_page: int = 0
    start_page: int = 0
    end_page: int = 0
    expected_count: int = 0
    question_count: int = 0
    answer_count: int = 0
    status: str = "detected"
    exam_id: str = ""
    duration_minutes: int = 30
    error: str = ""
    answers: dict[str, str] = {}
    created_at: datetime
    updated_at: datetime


class PaperSetListItem(PaperSetOut):
    material_title: str = ""


class PaperSetExtractResult(BaseModel):
    paper_set_id: str
    status: str
    message: str = ""


class PaperSetAnswerUpdate(BaseModel):
    answers: dict[str, str] = {}


class ExamFromSetRequest(BaseModel):
    set_id: str
    duration_minutes: int | None = None
