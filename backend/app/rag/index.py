"""Chunk storage and hybrid retrieval."""

import hashlib
import json
import re
import unicodedata
import uuid
from collections import Counter
from dataclasses import dataclass, field

from sqlalchemy import delete, func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    Chunk,
    KnowledgeCard,
    KnowledgePoint,
    KnowledgeUnit,
    Material,
)
from app.rag.embeddings import EmbeddingError, EmbeddingService, cosine_similarity
from app.rag.tagging import TagResult
from app.rag.text import keyword_score, truncate


@dataclass
class TaggedChunk:
    content: str
    heading: str
    heading_path: str
    page: int | None
    tag: TagResult
    time_start: float | None = None
    time_end: float | None = None
    frame_path: str = ""
    page_image_path: str = ""
    figure_paths: list[str] = field(default_factory=list)


async def replace_chunks(
    db: AsyncSession,
    material: Material,
    chunks: list[TaggedChunk],
    embeddings: list[list[float]],
    embedding_name: str,
) -> int:
    prior_ids = {
        (page, content_hash): chunk_id for page, content_hash, chunk_id
        in (await db.execute(select(Chunk.page, Chunk.content_hash, Chunk.id).where(
            Chunk.material_id == material.id
        ))).all()
    }
    units = (await db.scalars(select(KnowledgeUnit).where(
        KnowledgeUnit.material_id == material.id, KnowledgeUnit.chunk_id.is_not(None)
    ))).all()
    unit_sources = [(unit, unit.chunk_id) for unit in units]
    if units:
        for unit in units:
            unit.chunk_id = None
        await db.flush()
    await db.execute(delete(Chunk).where(Chunk.material_id == material.id))

    seen_hashes: set[tuple[int | None, str]] = set()
    kept_ids: set[str] = set()
    inserted = 0
    for chunk, vector in zip(chunks, embeddings, strict=True):
        content_hash = hashlib.sha256(chunk.content.encode("utf-8")).hexdigest()
        key = (chunk.page, content_hash)
        if key in seen_hashes:
            continue
        seen_hashes.add(key)
        chunk_id = prior_ids.get(key) or uuid.uuid4().hex
        kept_ids.add(chunk_id)
        db.add(
            Chunk(
                id=chunk_id,
                material_id=material.id,
                chunk_index=inserted,
                content=chunk.content,
                content_hash=content_hash,
                embedding_json=json.dumps([round(value, 6) for value in vector]),
                embedding_dim=len(vector),
                embedding_model=embedding_name,
                page=chunk.page,
                time_start=chunk.time_start,
                time_end=chunk.time_end,
                frame_path=chunk.frame_path,
                page_image_path=chunk.page_image_path,
                figure_paths_json=json.dumps(
                    chunk.figure_paths, ensure_ascii=False
                ),
                heading=chunk.heading,
                heading_path=chunk.heading_path,
                chunk_type=chunk.tag.chunk_type,
                subject=chunk.tag.subject,
                module=chunk.tag.module,
                knowledge_point_id=chunk.tag.knowledge_point_id,
                knowledge_point_name=chunk.tag.knowledge_point_name,
                tags_json=json.dumps(chunk.tag.tags, ensure_ascii=False),
                labels_json=chunk.tag.labels_json(),
            )
        )
        inserted += 1

    await db.flush()
    for unit, source in unit_sources:
        if source in kept_ids:
            unit.chunk_id = source

    subjects = Counter(chunk.tag.subject for chunk in chunks if chunk.tag.subject)
    modules = Counter(chunk.tag.module for chunk in chunks if chunk.tag.module)
    material.subject = subjects.most_common(1)[0][0] if subjects else ""
    material.module = modules.most_common(1)[0][0] if modules else ""
    material.chunk_count = inserted
    material.embedding_model = embedding_name
    await db.commit()
    return inserted


def _chunk_hit(
    chunk: Chunk, material: Material, score: float, *, content_limit: int = 500
) -> dict:
    try:
        tags = json.loads(chunk.tags_json or "[]")
    except json.JSONDecodeError:
        tags = []
    try:
        labels = json.loads(chunk.labels_json or "[]")
    except json.JSONDecodeError:
        labels = []
    return {
        "chunk_id": chunk.id,
        "material_id": chunk.material_id,
        "material_title": material.title,
        "page": chunk.page,
        "page_url": (
            f"/api/materials/{chunk.material_id}/page-images/{chunk.page}"
            if chunk.page and material.filename.lower().endswith(".pdf") else ""
        ),
        "time_start": chunk.time_start,
        "time_end": chunk.time_end,
        "frame_url": (
            f"/api/materials/{chunk.material_id}/frames/"
            f"{chunk.frame_path.rsplit('/', 1)[-1]}"
            if chunk.frame_path
            else ""
        ),
        "heading": chunk.heading,
        "heading_path": chunk.heading_path,
        "chunk_type": chunk.chunk_type,
        "content": truncate(chunk.content, content_limit),
        "score": round(score, 4),
        "subject": chunk.subject,
        "module": chunk.module,
        "knowledge_point_id": chunk.knowledge_point_id,
        "knowledge_point_name": chunk.knowledge_point_name,
        "tags": tags,
        "labels": labels,
    }


async def search_chunks(
    db: AsyncSession,
    query: str,
    embedder: EmbeddingService,
    subject: str = "",
    module: str = "",
    top_k: int = 8,
    material_id: str = "",
    material_ids: list[str] | None = None,
    content_limit: int = 500,
    query_vector: list[float] | None = None,
) -> list[dict]:
    if query_vector is None:
        try:
            vectors = await embedder.embed([query])
        except EmbeddingError:
            vectors = []
        query_vector = vectors[0] if vectors else []
    literal = unicodedata.normalize("NFKC", query).casefold().strip()
    number_pattern = r"[+−-]?\d[\d,]*(?:\.\d+)?%?"
    numbers = set(re.findall(number_pattern, literal))
    numeric_only = re.fullmatch(number_pattern, literal) is not None
    statement = (
        select(Chunk, Material)
        .join(Material, Chunk.material_id == Material.id)
    )
    if subject:
        statement = statement.where(Chunk.subject == subject)
    if module:
        statement = statement.where(Chunk.module == module)
    if material_id:
        statement = statement.where(Chunk.material_id == material_id)
    if material_ids:
        ids = [str(item).strip() for item in material_ids if str(item).strip()]
        if ids:
            statement = statement.where(Chunk.material_id.in_(ids))

    rows = (await db.execute(statement)).all()
    hits: list[tuple[float, Chunk, Material]] = []
    for chunk, material in rows:
        try:
            vector = json.loads(chunk.embedding_json or "[]")
        except json.JSONDecodeError:
            vector = []
        cosine = cosine_similarity(query_vector, vector) if (
            vector and len(query_vector) == len(vector) and chunk.embedding_model == embedder.name
        ) else 0.0
        content = unicodedata.normalize("NFKC", f"{chunk.heading}\n{chunk.content}").casefold()
        keyword = keyword_score(literal, content)
        matched_numbers = numbers.intersection(re.findall(number_pattern, content)) if numbers else set()
        exact = bool(literal and literal in content and not numeric_only)
        if numeric_only and not matched_numbers:
            continue
        score = 0.65 * max(cosine, 0.0) + 0.35 * keyword
        score += 0.6 * exact + (0.6 * len(matched_numbers) / len(numbers) if numbers else 0)
        if score <= 0:
            continue
        hits.append((score, chunk, material))

    hits.sort(key=lambda item: item[0], reverse=True)
    selected = hits[:top_k]
    neighbors = {
        (chunk.material_id, page)
        for _, chunk, material in selected
        if chunk.page and material.filename.lower().endswith(".pdf")
        for page in (chunk.page - 1, chunk.page + 1)
        if 1 <= page <= material.pdf_page_count
    }
    edges: dict[tuple[str, int], tuple[str, str]] = {}
    if neighbors:
        neighbor_chunks = (await db.scalars(select(Chunk).where(
            tuple_(Chunk.material_id, Chunk.page).in_(neighbors)
        ).order_by(Chunk.chunk_index))).all()
        for neighbor in neighbor_chunks:
            key = (neighbor.material_id, neighbor.page)
            head = edges.get(key, (neighbor.content[:350], ""))[0]
            edges[key] = (head, neighbor.content[-350:])

    results = []
    for score, chunk, material in selected:
        hit = _chunk_hit(chunk, material, score, content_limit=content_limit)
        hit["adjacent_pages"] = [
            {"page": page, "content": edges[(chunk.material_id, page)][edge],
             "page_url": f"/api/materials/{chunk.material_id}/page-images/{page}"}
            for page, edge in ((chunk.page - 1, 1), (chunk.page + 1, 0))
            if (chunk.material_id, page) in edges
        ] if hit["page_url"] and chunk.page else []
        results.append(hit)
    return results


async def search_knowledge(
    db: AsyncSession,
    query: str,
    embedder: EmbeddingService,
    top_k: int = 5,
    subject: str = "",
    module: str = "",
    material_ids: list[str] | None = None,
    content_limit: int = 500,
) -> dict:
    chunks = await search_chunks(
        db,
        query,
        embedder,
        subject=subject,
        module=module,
        top_k=top_k * 2,
        material_ids=material_ids,
        content_limit=content_limit,
    )
    chunk_point_ids: set[str] = set()
    for chunk in chunks:
        if chunk.get("knowledge_point_id"):
            chunk_point_ids.add(chunk["knowledge_point_id"])
        for label in chunk.get("labels") or []:
            label_id = label.get("knowledge_point_id")
            if label_id:
                chunk_point_ids.add(label_id)

    cards_result = await db.execute(select(KnowledgeCard))
    scored_cards: list[tuple[float, KnowledgeCard]] = []
    for card in cards_result.scalars():
        if not card.methods.strip() and not card.traps.strip():
            continue
        text = f"{card.title} {card.summary} {card.methods} {card.traps}"
        score = keyword_score(query, text)
        if card.title and card.title in query:
            score += 1.0
        if card.id in chunk_point_ids:
            score += 0.5
        if score >= 0.25:
            scored_cards.append((score, card))

    scored_cards.sort(key=lambda item: item[0], reverse=True)
    cards = [
        {
            "kp_id": card.id,
            "title": card.title,
            "summary": card.summary,
            "methods": card.methods,
            "traps": card.traps,
        }
        for _, card in scored_cards[:3]
    ]
    return {"cards": cards, "chunks": chunks[:top_k]}


async def get_knowledge_card(db: AsyncSession, kp_id: str) -> dict | None:
    card = await db.get(KnowledgeCard, kp_id)
    if card is None:
        return None

    result = await db.execute(
        select(Chunk, Material)
        .join(Material, Chunk.material_id == Material.id)
        .where(Chunk.knowledge_point_id == kp_id, Material.status == "ready")
        .limit(3)
    )
    chunks = [
        _chunk_hit(chunk, material, 1.0) for chunk, material in result.all()
    ]
    return {
        "kp_id": card.id,
        "title": card.title,
        "summary": card.summary,
        "methods": card.methods,
        "traps": card.traps,
        "source_chunks": chunks,
    }


async def list_knowledge_tree(db: AsyncSession) -> list[dict]:
    points = (
        await db.execute(
            select(KnowledgePoint).order_by(
                KnowledgePoint.sort_order, KnowledgePoint.id
            )
        )
    ).scalars().all()

    counts_result = await db.execute(
        select(Chunk.knowledge_point_id, func.count(Chunk.id))
        .join(Material, Chunk.material_id == Material.id)
        .where(Material.status == "ready")
        .group_by(Chunk.knowledge_point_id)
    )
    direct_counts = dict(counts_result.all())

    children: dict[str, list[str]] = {}
    for point in points:
        if point.parent_id:
            children.setdefault(point.parent_id, []).append(point.id)

    def aggregate(node_id: str) -> int:
        total = direct_counts.get(node_id, 0)
        for child_id in children.get(node_id, []):
            total += aggregate(child_id)
        return total

    tree: list[dict] = []
    for point in points:
        try:
            keywords = json.loads(point.keywords_json or "[]")
        except json.JSONDecodeError:
            keywords = []
        tree.append(
            {
                "id": point.id,
                "parent_id": point.parent_id,
                "name": point.name,
                "subject": point.subject,
                "module": point.module,
                "level": point.level,
                "description": point.description,
                "keywords": keywords,
                "chunk_count": aggregate(point.id),
            }
        )
    return tree
