"""Accepting an upload: size and type checks, duplicate files, safe storage."""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path, PurePath

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from invoices.config import Settings
from invoices.db.models import QUEUED, Document
from invoices.documents import SourceDocument, UnreadableDocumentError, sniff_media_type

log = logging.getLogger(__name__)
MAX_PAGES = 20
EXTENSIONS = {"application/pdf": "pdf", "image/jpeg": "jpg", "image/png": "png"}


class UploadRejectedError(ValueError):
    pass


def check_upload(data: bytes, max_bytes: int) -> tuple[str, int]:
    """(media type, pages) of an acceptable file; otherwise UploadRejectedError with a reason
    the uploader can act on. The type comes from the file's bytes, not its name."""
    if not data:
        raise UploadRejectedError("The file is empty.")
    if len(data) > max_bytes:
        raise UploadRejectedError(f"The file is larger than {max_bytes // (1024 * 1024)} MB.")
    media_type = sniff_media_type(data)
    if media_type is None:
        raise UploadRejectedError("Only PDF, JPEG and PNG files are accepted.")
    doc = SourceDocument(data=data, media_type=media_type, doc_id="upload")
    try:
        pages = doc.page_count
        if not doc.is_pdf:
            doc.image()
    except UnreadableDocumentError as exc:
        raise UploadRejectedError(f"The file can't be read: {exc}.") from exc
    if pages > MAX_PAGES:
        raise UploadRejectedError(f"The PDF has more than {MAX_PAGES} pages.")
    return media_type, pages


def display_name(filename: str | None) -> str:
    """The original name, for reviewers only: no folders, at most 255 characters."""
    name = PurePath((filename or "upload").replace("\\", "/")).name or "upload"
    return name[:255]


def store_upload(
    session: Session, settings: Settings, filename: str | None, data: bytes
) -> tuple[Document, bool]:
    """Save a new document (status queued) or return the one with the same bytes.
    Returns (document, created). Files are stored under their hash, never their name."""
    media_type, _ = check_upload(data, settings.max_upload_bytes)
    sha256 = hashlib.sha256(data).hexdigest()
    existing = session.scalar(select(Document).where(Document.sha256 == sha256))
    if existing is not None:
        log.info("upload matches document %d: not processed again", existing.id)
        return existing, False
    folder = Path(settings.upload_dir)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{sha256}.{EXTENSIONS[media_type]}"
    doc = Document(
        sha256=sha256,
        filename=display_name(filename),
        media_type=media_type,
        size_bytes=len(data),
        storage_path=str(path),
        status=QUEUED,
    )
    session.add(doc)
    try:
        session.flush()
    except IntegrityError:  # the same file, uploaded at the same moment
        session.rollback()
        existing = session.scalars(select(Document).where(Document.sha256 == sha256)).one()
        log.info("upload matches document %d: not processed again", existing.id)
        return existing, False
    path.write_bytes(data)  # only now: the worker may be reading a file stored earlier
    log.info("document %d stored (%s, %d bytes)", doc.id, media_type, len(data))
    return doc, True
