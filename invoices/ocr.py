"""Document text: the PDF's own text layer when it has one, otherwise Tesseract OCR.

Used by Phase 3 (does an extracted value appear in the document?) and by the local-model
extractor in Phase 5. Tesseract is installed in the Docker image; on Windows it is optional.
"""

from __future__ import annotations

import json
import shutil
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

from invoices.documents import SourceDocument

# Page segmentation mode 6: one uniform block of text. It keeps each table row on one line,
# which suits invoices better than automatic layout analysis (which splits table columns).
TESSERACT_CONFIG = "--psm 6 -c preserve_interword_spaces=1"


class OcrUnavailableError(RuntimeError):
    pass


@dataclass(frozen=True)
class DocumentText:
    text: str
    source: str  # "text_layer" or "ocr"


def tesseract_command(configured: str | None) -> str | None:
    return configured or shutil.which("tesseract")


def estimate_skew(gray: Image.Image) -> float:
    """The page's tilt in degrees, by the projection-profile method: rotate a small, binarized
    copy and keep the angle at which the rows of ink are sharpest (highest variance of the row
    sums). Coarse search, then a fine one around the best coarse angle."""
    small = gray.copy()
    small.thumbnail((900, 900))
    ink = (np.asarray(small, dtype=np.float32) < np.asarray(small).mean() * 0.75).astype(np.uint8)
    ink_image = Image.fromarray(ink * 255)

    def sharpness(angle: float) -> float:
        rotated = ink_image.rotate(angle, resample=Image.Resampling.NEAREST, expand=False)
        rows = np.asarray(rotated, dtype=np.float32).sum(axis=1)
        return float(np.var(rows))

    coarse = max(np.arange(-10, 10.5, 1.0), key=sharpness)
    return float(max(np.arange(coarse - 1, coarse + 1.05, 0.1), key=sharpness))


def prepare_for_ocr(image: Image.Image) -> Image.Image:
    """Greyscale, stretch the contrast, straighten, and enlarge small images."""
    gray = ImageOps.autocontrast(image.convert("L"), cutoff=1)
    angle = estimate_skew(gray)
    if abs(angle) >= 0.3:
        gray = gray.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True, fillcolor=255)
    if gray.width < 1600:
        scale = 1600 / gray.width
        gray = gray.resize((1600, round(gray.height * scale)), Image.Resampling.LANCZOS)
    return gray


def ocr_image(image: Image.Image, lang: str = "eng", command: str | None = None) -> str:
    import pytesseract

    cmd = tesseract_command(command)
    if cmd is None:
        raise OcrUnavailableError(
            "Tesseract is not installed. Run this inside Docker "
            "(docker compose run --rm tools ...) or install Tesseract."
        )
    pytesseract.pytesseract.tesseract_cmd = cmd
    return pytesseract.image_to_string(prepare_for_ocr(image), lang=lang, config=TESSERACT_CONFIG)


def document_text(
    doc: SourceDocument, *, lang: str = "eng", dpi: int = 300, command: str | None = None
) -> DocumentText:
    layer = doc.text_layer()
    if layer is not None:
        return DocumentText(layer, "text_layer")
    pages = [ocr_image(image, lang, command) for image in doc.page_images(dpi=dpi)]
    return DocumentText("\n".join(pages), "ocr")


def cached_document_text(
    doc: SourceDocument,
    cache_dir: Path,
    *,
    lang: str = "eng",
    dpi: int = 300,
    command: str | None = None,
) -> DocumentText:
    """document_text with OCR results cached by file hash. Only for evaluation documents
    (synthetic); the pipeline never caches the text of uploaded invoices."""
    path = cache_dir / f"{doc.sha256}.json"
    if path.exists():
        return DocumentText(**json.loads(path.read_text(encoding="utf-8")))
    text = document_text(doc, lang=lang, dpi=dpi, command=command)
    if text.source == "ocr":
        cache_dir.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(text)), encoding="utf-8")
    return text
