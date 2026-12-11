"""Image OCR: use local recognition first and the configured service as a fallback."""

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from app.rag.text import normalize_text
from app.services.deepseek_tools import DeepSeekConfig, DeepSeekError, ocr_file_sync


@lru_cache(maxsize=1)
def _tesseract_languages() -> set[str]:
    import pytesseract

    return set(pytesseract.get_languages())


def ocr_image(path: Path) -> tuple[str, str]:
    """Return recognized text and a warning. Never raises for OCR failures."""
    try:
        from ocrmac import ocrmac

        annotations = ocrmac.OCR(
            str(path), language_preference=["zh-Hans", "en-US"]
        ).recognize()
        text = "\n".join(
            str(item[0]) for item in annotations if str(item[0]).strip()
        )
        if text.strip():
            return normalize_text(text), ""
        vision_warning = "macOS Vision 没有识别出文字。"
    except Exception as exc:  # noqa: BLE001 - fall back to tesseract
        vision_warning = f"macOS Vision OCR 不可用：{exc}"

    try:
        import pytesseract
        from PIL import Image

        available = _tesseract_languages()
        chinese = [lang for lang in ("chi_sim", "chi_tra") if lang in available]
        languages = "+".join([*chinese, *(["eng"] if "eng" in available else [])]) or "eng"
        with Image.open(path) as image:
            text = pytesseract.image_to_string(image, lang=languages)
        if text.strip():
            warning = "" if chinese else "本次图片使用了英文 OCR，中文识别可能不完整。"
            return normalize_text(text), warning
    except Exception as exc:  # noqa: BLE001 - report a clear OCR failure
        return "", f"图片 OCR 失败：{vision_warning}；{exc}"

    return "", vision_warning


@dataclass(frozen=True)
class ImageOCR:
    text: str
    warning: str = ""
    deepseek_pages: int = 0
    deepseek_failed: bool = False


def recognize_image(
    path: Path, deepseek: DeepSeekConfig | None, *, filename: str | None = None, min_length: int = 1
) -> ImageOCR:
    text, warning = ocr_image(path)
    if (len(text.strip()) >= min_length and not warning) or not (deepseek and deepseek.ready):
        return ImageOCR(text, warning)

    try:
        pages = ocr_file_sync(deepseek, path, filename, timeout=30.0)
    except DeepSeekError:
        return ImageOCR(
            text, "DeepSeek OCR 暂未返回文字，已保留本机识别结果。", deepseek_failed=True,
        )
    recognized = normalize_text("\n\n".join(page.text for page in pages))
    if len(recognized) < min_length and len(text.strip()) > len(recognized):
        return ImageOCR(text, warning, deepseek_pages=len(pages))
    return ImageOCR(recognized, deepseek_pages=len(pages))
