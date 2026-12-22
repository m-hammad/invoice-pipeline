"""The simulated ERP API (its own service in Docker Compose, port 8003 on the host).

POST /bills creates a bill, finding or creating its supplier first. A second bill with the same
supplier and invoice number is refused with 409, so the same invoice can't be paid twice even if
the pipeline is fooled. Every request needs the shared bearer token (ERP_API_TOKEN).
"""

import logging
import secrets
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Request, status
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


def create_app(settings: Settings | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        configure_logging(app.state.settings.log_level)
        if app.state.settings.erp_api_token in ("", "change-me"):
            log.warning("ERP_API_TOKEN is the example value: run `invoices init-env`.")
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
    def create_bill(bill: BillIn, session: SessionDep) -> ErpBill:
        supplier = find_or_create_supplier(session, bill)
        number_key = id_key(bill.invoice_number)
        existing = session.scalar(
            select(ErpBill).where(
                ErpBill.supplier_id == supplier.id, ErpBill.invoice_number_key == number_key
            )
        )
        if existing is not None:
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
        try:
            session.flush()
        except IntegrityError:  # two requests raced past the check above
            raise HTTPException(status.HTTP_409_CONFLICT, "duplicate bill") from None
        log.info(
            "bill %d created (supplier %d, %d lines, by %s)",
            record.id,
            supplier.id,
            len(bill.lines),
            bill.approved_by,
        )
        return record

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


def find_or_create_supplier(session: Session, bill: BillIn) -> ErpSupplier:
    s = bill.supplier
    supplier = None
    if s.ntn:
        supplier = session.scalar(select(ErpSupplier).where(ErpSupplier.ntn == s.ntn))
    if supplier is None:
        supplier = session.scalar(
            select(ErpSupplier).where(ErpSupplier.name_key == text_key(s.name))
        )
    if supplier is None:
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
