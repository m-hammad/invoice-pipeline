"""Loading documents: file-type checks, page images, the PDF text layer, and the content blocks
sent to Claude."""

from __future__ import annotations

import base64
import hashlib
import io
import math
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf
from PIL import Image, ImageOps

MEDIA_TYPES = ("application/pdf", "image/jpeg", "image/png")
# A PDF page "has a text layer" when it holds at least this many characters of text.
MIN_TEXT_CHARS = 20


def sniff_media_type(data: bytes) -> str | None:
    """The real file type from its first bytes (never trust the file name or the browser)."""
    if data.startswith(b"%PDF-"):
        return "application/pdf"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    return None


class UnreadableDocumentError(ValueError):
    """The file can't be opened as a PDF or image (corrupt, encrypted or empty)."""


@dataclass
class SourceDocument:
    """A document to extract from. `doc_id` is the data set id (oracle and replay use it);
    pipeline documents use their database id. File names are never logged."""

    data: bytes
    media_type: str
    doc_id: str
    _pdf: pymupdf.Document | None = field(default=None, repr=False)

    @classmethod
    def from_path(cls, path: Path, doc_id: str | None = None) -> SourceDocument:
        data = path.read_bytes()
        media_type = sniff_media_type(data)
        if media_type is None:
            raise UnreadableDocumentError("not a PDF, JPEG or PNG file")
        return cls(data=data, media_type=media_type, doc_id=doc_id or path.stem)

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.data).hexdigest()

    @property
    def is_pdf(self) -> bool:
        return self.media_type == "application/pdf"

    def pdf(self) -> pymupdf.Document:
        if self._pdf is None:
            try:
                self._pdf = pymupdf.open("pdf", self.data)
            except Exception as exc:  # PyMuPDF raises several types for broken files
                raise UnreadableDocumentError("the PDF can't be opened") from exc
            if self._pdf.needs_pass:
                raise UnreadableDocumentError("the PDF is password-protected")
            if self._pdf.page_count == 0:
                raise UnreadableDocumentError("the PDF has no pages")
        return self._pdf

    def image(self) -> Image.Image:
        """The photo, turned upright according to its EXIF orientation."""
        try:
            with Image.open(io.BytesIO(self.data)) as img:
                img.load()
                return ImageOps.exif_transpose(img).convert("RGB")
        except Exception as exc:
            raise UnreadableDocumentError("the image can't be opened") from exc

    @property
    def page_count(self) -> int:
        return self.pdf().page_count if self.is_pdf else 1

    def page_images(self, dpi: int = 200) -> list[Image.Image]:
        if not self.is_pdf:
            return [self.image()]
        images = []
        for page in self.pdf():
            pix = page.get_pixmap(dpi=dpi)
            images.append(Image.frombytes("RGB", (pix.width, pix.height), pix.samples))
        return images

    def text_layer(self) -> str | None:
        """The PDF's own text when every page has some; None for photos and scanned PDFs."""
        if not self.is_pdf:
            return None
        texts = [page.get_text() for page in self.pdf()]
        if all(len(text.strip()) >= MIN_TEXT_CHARS for text in texts):
            return "\n".join(texts)
        return None


def _b64(data: bytes) -> str:
    return base64.standard_b64encode(data).decode("ascii")


def fit_image(image: Image.Image, max_edge: int) -> Image.Image:
    """Shrink so the long edge is at most `max_edge` pixels (never enlarge)."""
    scale = max_edge / max(image.size)
    if scale >= 1:
        return image
    size = (round(image.width * scale), round(image.height * scale))
    return image.resize(size, Image.Resampling.LANCZOS)


def prepared_image(doc: SourceDocument, max_edge: int) -> tuple[bytes, str]:
    """The photo as sent to a model: upright, resized, re-encoded (JPEG stays JPEG)."""
    image = fit_image(doc.image(), max_edge)
    buffer = io.BytesIO()
    if doc.media_type == "image/png":
        image.save(buffer, "PNG", optimize=True)
        return buffer.getvalue(), "image/png"
    image.save(buffer, "JPEG", quality=90)
    return buffer.getvalue(), "image/jpeg"


def claude_content(doc: SourceDocument, max_edge: int) -> list[dict]:
    """The document as Messages API content blocks: a PDF document block, or an image block."""
    if doc.is_pdf:
        doc.pdf()  # fail early on a broken PDF
        return [
            {
                "type": "document",
                "source": {
                    "type": "base64",
                    "media_type": "application/pdf",
                    "data": _b64(doc.data),
                },
            }
        ]
    data, media_type = prepared_image(doc, max_edge)
    return [
        {
            "type": "image",
            "source": {"type": "base64", "media_type": media_type, "data": _b64(data)},
        }
    ]


# --- Token estimates (for cost estimates before paid runs) ---------------------------------------

# Per Claude's vision docs: an image costs ceil(w/28) x ceil(h/28) visual tokens, up to 4,784 on
# the high-resolution tier (Claude Opus 4.7 and later); a PDF page image costs at most 1,568.
IMAGE_TOKEN_CAP = 4784
PDF_PAGE_IMAGE_TOKENS = 1568
CHARS_PER_TOKEN = 3.5


def image_tokens(width: int, height: int) -> int:
    return min(math.ceil(width / 28) * math.ceil(height / 28), IMAGE_TOKEN_CAP)


def estimate_document_tokens(doc: SourceDocument, max_edge: int) -> int:
    """Rough input tokens for one document as Claude sees it."""
    if doc.is_pdf:
        text = sum(len(page.get_text()) for page in doc.pdf())
        return doc.page_count * PDF_PAGE_IMAGE_TOKENS + math.ceil(text / CHARS_PER_TOKEN)
    image = fit_image(doc.image(), max_edge)
    return image_tokens(*image.size)
