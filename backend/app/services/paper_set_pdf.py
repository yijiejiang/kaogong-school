"""Read the original PDF pages belonging to one detected suite."""

from pathlib import Path

import pymupdf

from app.config import DATA_DIR
from app.db.models import Material


def original_pdf_path(material: Material | None) -> Path | None:
    if material is None or not material.filename.lower().endswith(".pdf"):
        return None
    path = (DATA_DIR / material.file_path).resolve()
    return path if DATA_DIR.resolve() in path.parents and path.is_file() else None


def copy_pdf_pages(path: Path, first: int, last: int) -> bytes:
    with pymupdf.open(path) as source:
        if not 1 <= first <= last <= source.page_count:
            raise ValueError("套卷的 PDF 页范围无效。")
        with pymupdf.open() as result:
            result.insert_pdf(source, from_page=first - 1, to_page=last - 1)
            return result.tobytes(garbage=3, deflate=True)
