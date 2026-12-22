"""The simulated ERP API (its own service in Docker Compose, port 8003 on the host).

POST /bills creates a bill, finding or creating its supplier first. A second bill with the same
supplier and invoice number is refused with 409, so the same invoice can't be paid twice even if
the pipeline is fooled. Posting the same document again (a retry after a lost reply) returns the
bill it already made, so retries are safe, even when one overlaps the first post. Every request
needs the shared bearer token (ERP_API_TOKEN).
"""

import logging
import secrets
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from invoices.config import Settings, get_settings
from invoices.db.models import ErpBill, ErpBillLine, ErpSupplier
from invoices.db.session import session_scope
from invoices.erp.schemas import BillIn, BillOut
from invoices.logging_setup import configure_logging
from invoices.normalize import id_key, text_key

log = logging.getLogger("invoices.erp")
RACE_RETRIES = 2  # another request can save the supplier first, and then the bill


def create_app(settings: Settings | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        configure_logging(app.state.settings.log_level)
        if app.state.settings.erp_api_token in ("", "change-me"):
            log.warning("ERP_API_TOKEN is the example value; Docker Compose generates one.")
        yield

    app = FastAPI(title="Simulated ERP", docs_url="/docs", lifespan=lifespan)
    app.state.settings = settings or get_settings()

    def authorized(request: Request, authorization: Annotated[str | None, Header()] = None) -> None:
        expected = f"Bearer {request.app.state.settings.erp_api_token}"
        if not authorization or not secrets.compare_digest(authorization, expected):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "missing or wrong token")

    def get_session(request: Request) -> Iterator[Session]:
        with session_scope(request.app.state.settings.database_url) as session:
            yield session

    # scope="function": commit before the response is sent, so a client that follows the
    # redirect (or uses the returned id) sees saved data, and a failed commit is an error.
    SessionDep = Annotated[Session, Depends(get_session, scope="function")]

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/bills", status_code=201, response_model=BillOut, dependencies=[Depends(authorized)])
    def create_bill(bill: BillIn, session: SessionDep, response: Response) -> ErpBill:
        for _ in range(RACE_RETRIES):
            try:
                return save_bill(session, bill, response)
            except IntegrityError:  # an overlapping request saved this supplier or bill first:
                session.rollback()  # look again, now that what it saved can be seen
        return save_bill(session, bill, response)

    @app.get("/bills", response_model=list[BillOut], dependencies=[Depends(authorized)])
    def list_bills(session: SessionDep, limit: int = 50) -> list[ErpBill]:
        query = select(ErpBill).order_by(ErpBill.id.desc()).limit(min(limit, 500))
        return list(session.scalars(query))

    @app.get("/bills/{bill_id}", response_model=BillOut, dependencies=[Depends(authorized)])
    def get_bill(bill_id: int, session: SessionDep) -> ErpBill:
        bill = session.get(ErpBill, bill_id)
        if bill is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no such bill")
        return bill

    return app


def save_bill(session: Session, bill: BillIn, response: Response) -> ErpBill:
    """The document's bill: a new one, or the one it already has. Raises IntegrityError if an
    overlapping request saves the same supplier or bill between the checks and the insert."""
    earlier = bill_for_document(session, bill.source_document_id)
    if earlier is not None:  # a retry, e.g. after a reply that was lost on the way
        return replay(session, earlier, bill, response)
    supplier = find_or_create_supplier(session, bill)
    number_key = id_key(bill.invoice_number)
    existing = session.scalar(
        select(ErpBill).where(
            ErpBill.supplier_id == supplier.id, ErpBill.invoice_number_key == number_key
        )
    )
    if existing is not None:
        document_id = bill.source_document_id
        if document_id is not None and existing.source_document_id == document_id:
            return replay(session, existing, bill, response)  # saved since the first check
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"bill {existing.id} already has this supplier and invoice number",
        )
    record = ErpBill(
        supplier_id=supplier.id,
        invoice_number=bill.invoice_number,
        invoice_number_key=number_key,
        invoice_date=bill.invoice_date,
        due_date=bill.due_date,
        currency=bill.currency,
        subtotal=bill.subtotal,
        tax=bill.tax,
        discount=bill.discount,
        total=bill.total,
        source_document_id=bill.source_document_id,
        approved_by=bill.approved_by,
        lines=[
            ErpBillLine(
                line_no=i,
                description=line.description,
                quantity=line.quantity,
                unit_price=line.unit_price,
                amount=line.amount,
            )
            for i, line in enumerate(bill.lines, start=1)
        ],
    )
    session.add(record)
    session.flush()
    log.info(
        "bill %d created (supplier %d, %d lines, by %s)",
        record.id,
        supplier.id,
        len(bill.lines),
        bill.approved_by,
    )
    return record


def bill_for_document(session: Session, document_id: int | None) -> ErpBill | None:
    if document_id is None:
        return None
    return session.scalar(select(ErpBill).where(ErpBill.source_document_id == document_id))


def same_bill(session: Session, earlier: ErpBill, bill: BillIn) -> bool:
    """Would `bill`, posted as a new one, be the bill `earlier` is? Who approved it doesn't
    matter. The supplier is compared as the ERP matches it, not by its text: the name or NTN on
    file can differ from the invoice's (another spelling, no NTN shown) for the same supplier."""
    supplier = find_supplier(session, bill)
    header = (
        earlier.supplier_id,
        earlier.invoice_number_key,
        earlier.invoice_date,
        earlier.due_date,
        earlier.currency,
        earlier.subtotal,
        earlier.tax,
        earlier.discount,
        earlier.total,
    )
    sent = (
        supplier.id if supplier else None,
        id_key(bill.invoice_number),
        bill.invoice_date,
        bill.due_date,
        bill.currency,
        bill.subtotal,
        bill.tax,
        bill.discount,
        bill.total,
    )
    lines = [(x.description, x.quantity, x.unit_price, x.amount) for x in earlier.lines]
    sent_lines = [(x.description, x.quantity, x.unit_price, x.amount) for x in bill.lines]
    return header == sent and lines == sent_lines


def replay(session: Session, earlier: ErpBill, bill: BillIn, response: Response) -> ErpBill:
    """The answer to a document posted again: its bill if nothing changed, else a 409."""
    if not same_bill(session, earlier, bill):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"document {bill.source_document_id} is already bill {earlier.id}, "
            "with different values",
        )
    response.status_code = status.HTTP_200_OK
    log.info("bill %d returned again for the same document", earlier.id)
    return earlier


def find_supplier(session: Session, bill: BillIn) -> ErpSupplier | None:
    """The supplier with the bill's NTN or, failing that, with its name. A name that belongs to
    a supplier with another NTN is refused (409): one of the two NTNs is wrong, often misread,
    and attaching the bill to either supplier could pay the wrong one. A person checks it."""
    s = bill.supplier
    if s.ntn:
        supplier = session.scalar(select(ErpSupplier).where(ErpSupplier.ntn == s.ntn))
        if supplier is not None:
            return supplier
    supplier = session.scalar(select(ErpSupplier).where(ErpSupplier.name_key == text_key(s.name)))
    if supplier is not None and s.ntn and supplier.ntn and id_key(supplier.ntn) != id_key(s.ntn):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"supplier {supplier.id} has this name but another NTN; check the NTN",
        )
    return supplier


def find_or_create_supplier(session: Session, bill: BillIn) -> ErpSupplier:
    supplier = find_supplier(session, bill)
    if supplier is not None:
        return supplier
    s = bill.supplier
    supplier = ErpSupplier(
        name=s.name,
        name_key=text_key(s.name),
        address=s.address,
        ntn=s.ntn,
        strn=s.strn,
        tax_id=s.tax_id,
    )
    session.add(supplier)
    session.flush()
    return supplier


app = create_app()
