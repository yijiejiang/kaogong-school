"""知识挖掘里的「收藏知识」：保存、列出、删除重要知识记录。"""

from __future__ import annotations

import hashlib
import logging
import re
import uuid

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import FavoriteKnowledge

logger = logging.getLogger(__name__)

MAX_CONTENT_LENGTH = 50000


class FavoriteKnowledgeError(ValueError):
    pass


def normalize_content(content: str) -> str:
    return str(content or "").strip()


def content_digest(content: str) -> str:
    compact = re.sub(r"\s+", " ", content).strip()
    return hashlib.sha256(compact.encode("utf-8")).hexdigest()


def derive_title(content: str, title: str = "") -> str:
    explicit = str(title or "").strip()
    if explicit:
        return explicit[:255]
    for line in content.splitlines():
        cleaned = re.sub(
            r"^\s{0,3}(?:#{1,6}\s+|[-*+]\s+|\d+[.)、]\s+|>\s*)",
            "",
            line,
        ).strip()
        cleaned = re.sub(r"[*_`~]+", "", cleaned).strip()
        if cleaned:
            return cleaned[:80]
    return "收藏知识"


async def save_favorite(
    db: AsyncSession,
    *,
    content: str,
    title: str = "",
    source: str = "chat",
    author: str = "",
    session_id: str = "",
    message_id: str = "",
    user_id: str = "local-user",
) -> tuple[FavoriteKnowledge, bool]:
    cleaned = normalize_content(content)
    if not cleaned:
        raise FavoriteKnowledgeError("收藏内容不能为空。")
    if len(cleaned) > MAX_CONTENT_LENGTH:
        raise FavoriteKnowledgeError(
            f"收藏内容过长（最多 {MAX_CONTENT_LENGTH} 字），请精简后再收藏。"
        )
    owner = str(user_id or "local-user").strip()[:64] or "local-user"
    digest = content_digest(cleaned)
    existing = await db.scalar(
        select(FavoriteKnowledge)
        .where(
            FavoriteKnowledge.user_id == owner,
            FavoriteKnowledge.content_hash == digest,
        )
        .limit(1)
    )
    if existing is not None:
        return existing, False
    row = FavoriteKnowledge(
        id=uuid.uuid4().hex,
        user_id=owner,
        title=derive_title(cleaned, title),
        content=cleaned,
        source=str(source or "chat").strip()[:32] or "chat",
        author=str(author or "").strip()[:64],
        session_id=str(session_id or "").strip()[:128],
        message_id=str(message_id or "").strip()[:128],
        content_hash=digest,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row, True


async def list_favorites(
    db: AsyncSession,
    *,
    user_id: str = "local-user",
    query: str = "",
    limit: int = 100,
) -> list[FavoriteKnowledge]:
    owner = str(user_id or "local-user").strip()[:64] or "local-user"
    statement = select(FavoriteKnowledge).where(
        FavoriteKnowledge.user_id == owner
    )
    keyword = str(query or "").strip()
    if keyword:
        statement = statement.where(
            or_(
                FavoriteKnowledge.title.contains(keyword),
                FavoriteKnowledge.content.contains(keyword),
            )
        )
    statement = (
        statement.order_by(FavoriteKnowledge.created_at.desc())
        .limit(max(1, min(int(limit or 100), 300)))
    )
    return list((await db.execute(statement)).scalars())


async def get_favorite(
    db: AsyncSession, favorite_id: str, *, user_id: str = "local-user"
) -> FavoriteKnowledge | None:
    owner = str(user_id or "local-user").strip()[:64] or "local-user"
    row = await db.get(FavoriteKnowledge, str(favorite_id or ""))
    if row is None or row.user_id != owner:
        return None
    return row


async def delete_favorite(
    db: AsyncSession, favorite_id: str, *, user_id: str = "local-user"
) -> bool:
    owner = str(user_id or "local-user").strip()[:64] or "local-user"
    row = await db.get(FavoriteKnowledge, str(favorite_id or ""))
    if row is None or row.user_id != owner:
        return False
    await db.delete(row)
    await db.commit()
    return True
