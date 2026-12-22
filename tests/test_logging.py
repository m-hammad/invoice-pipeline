"""Logs never quote invoice data, not even when something fails unexpectedly."""

import logging

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from invoices.db.session import session_scope, upgrade_database
from invoices.logging_setup import configure_logging


def test_server_errors_are_logged_without_their_message(monkeypatch, capsys):
    """Uvicorn logs an unexpected error with its traceback; a database error's message quotes
    the row it refused."""
    root, server = logging.getLogger(), logging.getLogger("uvicorn")
    monkeypatch.setattr(root, "handlers", [])
    monkeypatch.setattr(root, "level", root.level)
    monkeypatch.setattr(server, "handlers", [logging.StreamHandler()])  # as uvicorn sets it up
    monkeypatch.setattr(server, "propagate", False)
    configure_logging("INFO")
    name = "Probe Traders"  # not written in the lines that raise: a traceback shows those
    try:
        try:
            raise ValueError(f"Key (name)=({name}) already exists")
        except ValueError as exc:
            raise RuntimeError(f"parameters: {name}") from exc
    except RuntimeError:
        logging.getLogger("uvicorn.error").exception("Exception in ASGI application")
    logged = capsys.readouterr().err
    assert name not in logged
    assert "Exception in ASGI application" in logged  # what is needed to find the bug stays
    assert "ValueError" in logged and "RuntimeError" in logged
    assert "test_server_errors_are_logged_without_their_message" in logged


def test_database_errors_do_not_list_the_values(settings):
    upgrade_database(settings.database_url)
    supplier = text("INSERT INTO erp_suppliers (name, name_key) VALUES (:name, NULL)")
    with (
        pytest.raises(IntegrityError) as error,
        session_scope(settings.database_url) as session,
    ):
        session.execute(supplier, {"name": "Probe Traders"})
    assert "Probe Traders" not in str(error.value)
