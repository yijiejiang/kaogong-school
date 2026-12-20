from datetime import datetime

from pydantic import BaseModel, ConfigDict


class FavoriteKnowledgeCreate(BaseModel):
    title: str = ""
    content: str
    source: str = "chat"
    author: str = ""
    session_id: str = ""
    message_id: str = ""
    user_id: str = "local-user"


class FavoriteKnowledgeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    content: str
    source: str = "chat"
    author: str = ""
    session_id: str = ""
    message_id: str = ""
    created_at: datetime
    updated_at: datetime
    duplicate: bool = False
