"""The pipeline's web app (port 8002 on the host): upload, live status list, review screen.

Pages use Jinja2 templates and HTMX (vendored in static/). JSON endpoints under /api serve
scripts and tests. There is no login: the app is meant for a local demo and binds to
127.0.0.1 only (see the README's limitations).
"""

import io
import logging
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import urlparse

from fastapi import Depends, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import Session

from invoices.config import Settings, get_settings
from invoices.db.models import FAILED, NEEDS_REVIEW, Document
from invoices.db.session import session_scope
from invoices.documents import SourceDocument
from invoices.erp.client import ErpConflictError, ErpError
from invoices.logging_setup import configure_logging
from invoices.pipeline.queue import enqueue_processing, get_queue
from invoices.pipeline.review import approve, form_to_invoice, invoice_to_form, raw_form
from invoices.pipeline.uploads import UploadRejectedError, store_upload
from invoices.schema import HEADER_FIELDS, Invoice

log = logging.getLogger("invoices.web")
HERE = Path(__file__).parent
templates = Jinja2Templates(directory=HERE / "templates")
REVIEWABLE = (NEEDS_REVIEW, FAILED)  # statuses a reviewer can approve


def create_app(
    settings: Settings | None = None, queue: Any = None, erp_transport: Any = None
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        configure_logging(app.state.settings.log_level)
        yield

    app = FastAPI(title="Invoice pipeline", lifespan=lifespan)
    app.state.settings = settings or get_settings()
    app.state.queue = queue
    app.state.erp_transport = erp_transport  # tests route ERP calls in-process
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")

    @app.middleware("http")
    async def same_origin_posts(request: Request, call_next):
        """Refuse form posts from other sites (a basic CSRF guard for a login-free app)."""
        origin = request.headers.get("origin")
        if request.method == "POST" and origin and urlparse(origin).netloc != request.url.netloc:
            return JSONResponse({"detail": "cross-site request refused"}, status_code=403)
        return await call_next(request)

    def settings_dep(request: Request) -> Settings:
        return request.app.state.settings

    def session_dep(request: Request) -> Iterator[Session]:
        with session_scope(request.app.state.settings.database_url) as session:
            yield session

    SettingsDep = Annotated[Settings, Depends(settings_dep)]
    # scope="function": commit before the response is sent, so a client that follows the
    # redirect (or uses the returned id) sees saved data, and a failed commit is an error.
    SessionDep = Annotated[Session, Depends(session_dep, scope="function")]

    def queue_for(request: Request):
        if request.app.state.queue is None:
            request.app.state.queue = get_queue(request.app.state.settings)
        return request.app.state.queue

    def page(request: Request, name: str, context: dict[str, Any], status: int = 200):
        context = {"extractor": request.app.state.settings.extractor, **context}
        return templates.TemplateResponse(request, name, context, status_code=status)

    def recent(session: Session) -> list[Document]:
        return list(session.scalars(select(Document).order_by(Document.id.desc()).limit(100)))

    async def accept(
        request: Request, session: Session, settings: Settings, file: UploadFile
    ) -> tuple[Document, bool]:
        data = await file.read(settings.max_upload_bytes + 1)
        doc, created = store_upload(session, settings, file.filename, data)
        if created:
            session.commit()  # the worker must see the row before the job starts
            enqueue_processing(queue_for(request), doc.id, settings)
        return doc, created

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/", response_class=HTMLResponse)
    def index(request: Request, session: SessionDep, settings: SettingsDep):
        return page(
            request, "index.html", {"documents": recent(session), "max_mb": settings.max_upload_mb}
        )

    @app.get("/documents/table", response_class=HTMLResponse)
    def documents_table(request: Request, session: SessionDep):
        return page(request, "_documents.html", {"documents": recent(session)})

    @app.post("/documents", response_class=HTMLResponse)
    async def upload_form(
        request: Request,
        session: SessionDep,
        settings: SettingsDep,
        file: Annotated[UploadFile, File()],
    ):
        try:
            doc, created = await accept(request, session, settings, file)
        except UploadRejectedError as exc:
            return page(request, "_message.html", {"text": str(exc), "error": True})
        text = (
            "Uploaded: it is being processed."
            if created
            else "This exact file was uploaded before; it was not processed again."
        )
        return page(request, "_message.html", {"text": text, "doc_id": doc.id})

    @app.post("/api/documents")
    async def upload_api(
        request: Request,
        session: SessionDep,
        settings: SettingsDep,
        file: Annotated[UploadFile, File()],
    ):
        try:
            doc, created = await accept(request, session, settings, file)
        except UploadRejectedError as exc:
            raise HTTPException(400, str(exc)) from None
        return JSONResponse(
            {"id": doc.id, "status": doc.status, "duplicate": not created},
            status_code=201 if created else 200,
        )

    @app.get("/api/documents/{doc_id}")
    def document_api(doc_id: int, session: SessionDep) -> dict[str, Any]:
        doc = session.get(Document, doc_id)
        if doc is None:
            raise HTTPException(404, "no such document")
        return {
            "id": doc.id,
            "status": doc.status,
            "failure_reason": doc.failure_reason,
            "review_reasons": doc.review_reasons,
            "erp_bill_id": doc.erp_bill_id,
            "attempts": doc.attempts,
            "cost_usd": doc.cost_usd,
            "latency_s": doc.latency_s,
        }

    @app.get("/documents/{doc_id}/pages/{number}")
    def page_image(doc_id: int, number: int, session: SessionDep) -> Response:
        doc = session.get(Document, doc_id)
        if doc is None:
            raise HTTPException(404, "no such document")
        source = SourceDocument(
            data=Path(doc.storage_path).read_bytes(), media_type=doc.media_type, doc_id=str(doc.id)
        )
        if not 0 <= number < source.page_count:
            raise HTTPException(404, "no such page")
        image = source.pdf()[number].get_pixmap(dpi=110).tobytes("png") if source.is_pdf else None
        if image is None:
            buffer = io.BytesIO()
            img = source.image()
            img.thumbnail((1400, 1400))
            img.save(buffer, "PNG")
            image = buffer.getvalue()
        return Response(
            image, media_type="image/png", headers={"Cache-Control": "private, max-age=3600"}
        )

    def review_context(
        doc: Document,
        settings: Settings,
        form: dict[str, Any] | None = None,
        errors: list[str] | None = None,
    ) -> dict[str, Any]:
        from invoices.pipeline.jobs import load_calibration

        calibration = load_calibration(settings.calibration_path)
        source = SourceDocument(
            data=Path(doc.storage_path).read_bytes(), media_type=doc.media_type, doc_id=str(doc.id)
        )
        invoice = Invoice.model_validate(doc.invoice) if doc.invoice else Invoice()
        return {
            "doc": doc,
            "pages": source.page_count,
            "fields": HEADER_FIELDS,
            "form": form or invoice_to_form(invoice),
            "confidence": doc.confidence or {},
            "threshold": calibration.threshold if calibration else None,
            "readonly": doc.status not in REVIEWABLE,
            "errors": errors or [],
        }

    @app.get("/documents/{doc_id}", response_class=HTMLResponse)
    def review_page(request: Request, doc_id: int, session: SessionDep, settings: SettingsDep):
        doc = session.get(Document, doc_id)
        if doc is None:
            raise HTTPException(404, "no such document")
        return page(request, "review.html", review_context(doc, settings))

    @app.post("/documents/{doc_id}/approve", response_class=HTMLResponse)
    async def approve_page(
        request: Request, doc_id: int, session: SessionDep, settings: SettingsDep
    ):
        doc = session.get(Document, doc_id)
        if doc is None:
            raise HTTPException(404, "no such document")
        if doc.status not in REVIEWABLE:  # done, or still being processed
            return RedirectResponse(f"/documents/{doc_id}", status_code=303)
        form = {k: v for k, v in (await request.form()).items() if isinstance(v, str)}
        invoice, problems = form_to_invoice(form)
        if not problems:
            try:
                approve(session, doc, invoice, settings, request.app.state.erp_transport)
            except ErpConflictError as exc:  # the ERP's reason: ids and field names only
                problems = [f"The ERP refused the bill: {exc}."]
            except ErpError as exc:
                problems = [f"The ERP did not accept the bill ({type(exc).__name__}). Try again."]
        if problems:
            shown = raw_form(form)
            return page(
                request,
                "review.html",
                review_context(doc, settings, form=shown, errors=problems),
                status=422,
            )
        return RedirectResponse(f"/documents/{doc_id}", status_code=303)

    return app


app = create_app()
