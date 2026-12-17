"""Read and checkpoint the physical pages of a PDF before building its index."""

import asyncio
import logging
import re
import tempfile
import unicodedata
from dataclasses import dataclass
from pathlib import Path

import pymupdf
from bs4 import BeautifulSoup
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Job, Material, MaterialPdfPage
from app.rag.ocr import ocr_image
from app.rag.page_images import is_sparse_page
from app.rag.parsers import ParsedDocument, ParseError
from app.schemas.settings import LlmSettings
from app.services.deepseek_tools import ocr_file, resolve_config
from app.services.vision import vision_configured, vision_json

logger = logging.getLogger(__name__)
VERSION = "1"
INCOMPLETE = {"failed", "partial", "truncated"}


@dataclass
class PageReading:
    native: str
    has_visual: bool
    layout_risk: bool
    image: Path | None


def _read_page(path: Path, number: int, mode: str, image: Path) -> PageReading:
    with pymupdf.open(path) as document:
        page = document[number - 1]
        native = page.get_text(sort=True).strip()
        # Tiny logos and watermarks alone do not warrant visual recognition.
        page_area = page.rect.get_area()
        drawings = [item for item in page.get_drawings() if not (
            item.get("fill") == (1.0, 1.0, 1.0) and item.get("color") is None
        )]
        images = page.get_image_info()
        vector_layout = len(drawings) >= 12 or any(
            item["rect"].get_area() >= page_area * 0.04 for item in drawings
        )
        has_visual = any(
            pymupdf.Rect(item["bbox"]).get_area() >= page_area * 0.04
            for item in images
        ) or vector_layout
        has_visual = has_visual or (
            is_sparse_page(native) and bool(drawings or images)
        )
        if not (native or drawings or images):
            return PageReading("", False, False, None)
        if mode != "auto" or has_visual or "\ufffd" in native:
            # Bound the render size for unusually large PDF pages.
            zoom = min(220 / 72, 3200 / max(page.rect.width, page.rect.height))
            page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False).save(image)
            return PageReading(native, has_visual, vector_layout or (has_visual and not is_sparse_page(native)), image)
        return PageReading(native, has_visual, False, None)


def _normalize(text: str) -> str:
    if re.search(r"<table\b", text, flags=re.IGNORECASE):
        soup = BeautifulSoup(text, "html.parser")
        for table in soup.find_all("table"):
            rows = []
            for row in table.find_all("tr"):
                cells = [" ".join(cell.stripped_strings) for cell in row.find_all(["th", "td"])]
                if cells:
                    rows.append("| " + " | ".join(cells) + " |")
            if rows:
                table.replace_with("\n" + "\n".join(rows) + "\n")
        text = soup.get_text()
    # Keep row breaks, pipe separators, numeric signs and unit symbols.
    return "\n".join(
        re.sub(r"[ \t\u3000]+", " ", line).strip()
        for line in unicodedata.normalize("NFC", text).splitlines()
    ).strip()


async def _recognize(
    reading: PageReading, page: MaterialPdfPage, material: Material, llm: LlmSettings
) -> int:
    page.native_text = reading.native
    page.recognized_text = ""
    page.index_text = _normalize(reading.native)
    page.warning = ""
    page.method = "native"
    page.status = "ready"
    if reading.image is None:
        page.status = "ready" if reading.native else "blank"
        return 0
    assert reading.image is not None

    deepseek = resolve_config(llm)
    methods = [material.ocr_engine if material.pdf_mode == "ocr" else material.pdf_mode]
    if material.pdf_mode == "auto":
        methods = (["deepseek"] if deepseek.ready else [])
        if vision_configured(llm):
            methods.append("vision")
        methods.append("local")

    warnings: list[str] = []
    ocr_calls = 0
    for method in methods:
        page.method = method
        try:
            truncated = False
            warning = ""
            if method == "deepseek":
                results = await ocr_file(
                    deepseek, reading.image, purpose="rich_layout_recognition"
                )
                ocr_calls += 1
                recognized = "\n".join(result.text for result in results)
                truncated = any(result.truncated for result in results)
            elif method == "vision":
                result = await vision_json(
                    llm,
                    system="你是 PDF 转录工具。只转录图中可见信息，保留数字、单位、题号，不补全或解题。",
                    prompt=(
                        f"转录 PDF 第 {page.page} 页。保持阅读顺序，表格用 Markdown "
                        "保留表头和单元格对应关系，图表记录标题、图例、坐标和可辨认数据。"
                        '输出 JSON {"text":"页面内容","blank":false}。完全空白时 blank 为 true。'
                    ),
                    image_paths=[reading.image],
                    max_tokens=8192,
                )
                raw = result.payload.get("text")
                recognized = raw.strip() if isinstance(raw, str) else ""
                truncated = result.truncated
                if result.payload.get("blank") is True and not recognized and not (
                    reading.native or reading.has_visual or truncated
                ):
                    page.status = "blank"
                    return ocr_calls
            else:
                recognized, warning = await asyncio.to_thread(ocr_image, reading.image)
                if not recognized:
                    raise ParseError(warning or "本机 OCR 未读到文字。")
            if not recognized.strip():
                raise ParseError("识别结果为空。")
            page.recognized_text = recognized
            # Preserve native evidence separately and retain it in search when
            # recognition differs. This also retains exact native numbers.
            normalized = _normalize(recognized)
            if page.index_text and page.index_text not in normalized:
                normalized = page.index_text + "\n\n" + normalized
            page.index_text = normalized
            if truncated:
                page.status = "truncated"
                page.warning = "识别输出已截断，可重试此页。"
            elif method == "local" and (reading.layout_risk or warning):
                page.status = "partial"
                page.warning = warning or "本机 OCR 已保留文字，图表结构尚未复核。"
            return ocr_calls
        except Exception as exc:  # noqa: BLE001 - isolate provider failures to this page
            logger.warning("PDF %s page %s %s failed: %s", material.id, page.page, method, type(exc).__name__)
            warnings.append(f"{method} 识别失败")
    page.status = "partial" if page.index_text else "failed"
    page.warning = "；".join(warnings) + "。请检查识别服务设置或重试此页。"
    return ocr_calls


async def read_pdf_for_index(
    db: AsyncSession, material: Material, job: Job, path: Path, llm: LlmSettings
) -> tuple[ParsedDocument, int, int]:
    with pymupdf.open(path) as document:
        if document.needs_pass:
            raise ParseError("PDF 已加密，请先解密再上传。")
        total = document.page_count

    material.pdf_page_count = total
    rows = {
        row.page: row for row in (await db.scalars(
            select(MaterialPdfPage).where(MaterialPdfPage.material_id == material.id)
        )).all()
    }
    ocr_calls = 0
    with tempfile.TemporaryDirectory(prefix="kaogong-pdf-") as temp:
        image = Path(temp) / "page.png"
        for number in range(1, total + 1):
            row = rows.get(number)
            if row is not None and row.version == VERSION:
                continue
            if row is None:
                row = rows[number] = MaterialPdfPage(material_id=material.id, page=number)
                db.add(row)
            try:
                reading = await asyncio.to_thread(_read_page, path, number, material.pdf_mode, image)
            except Exception:
                logger.warning("Could not read PDF page %s", number, exc_info=True)
                row.status = "failed"
                row.method = ""
                row.native_text = row.recognized_text = row.index_text = ""
                row.warning = "原页无法读取，可重试此页。"
            else:
                ocr_calls += await _recognize(reading, row, material, llm)
            row.version = VERSION
            job.progress = 0.05 + 0.24 * number / max(total, 1)
            job.message = f"识别 PDF 第 {number}/{total} 页"
            await db.commit()

    pages = [(number, rows[number].index_text) for number in range(1, total + 1)]
    incomplete = sum(rows[number].status in INCOMPLETE for number in range(1, total + 1))
    return ParsedDocument(
        title=material.title,
        text="\n\n".join(f"[PDF 第 {number} 页]\n{content}" for number, content in pages if content),
        pages=pages,
        kind="file",
        mime_type=material.mime_type,
        warning=f"{incomplete} 页识别不完整，可按页重试。" if incomplete else "",
    ), incomplete, ocr_calls
