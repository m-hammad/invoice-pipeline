"""Docker Compose starts with no setup: init-secrets makes the secrets, the app reads them."""

import pytest
from sqlalchemy.engine import make_url
from typer.testing import CliRunner

from invoices.cli import app
from invoices.config import Settings, read_secrets


@pytest.fixture
def no_env(tmp_path, monkeypatch):
    """No .env and no secrets in the environment (the tests never read the real .env)."""
    monkeypatch.chdir(tmp_path)
    for name in ("POSTGRES_PASSWORD", "ERP_API_TOKEN", "SECRETS_DIR"):
        monkeypatch.delenv(name, raising=False)
    return tmp_path / "secrets"


def _make(folder):
    result = CliRunner().invoke(app, ["init-secrets", "--folder", str(folder)])
    assert result.exit_code == 0, result.output
    return result.output, {p.name: p.read_text(encoding="utf-8") for p in folder.iterdir()}


def test_secrets_are_made_once_and_never_printed(no_env):
    output, values = _make(no_env)
    assert set(values) == {"postgres_password", "erp_api_token"}
    assert all(len(value) >= 32 for value in values.values())
    assert not any(value in output for value in values.values())
    assert _make(no_env)[1] == values  # a restart keeps them (the database already uses one)


def test_an_older_env_keeps_its_password(no_env, monkeypatch):
    monkeypatch.setenv("POSTGRES_PASSWORD", "set-in-an-older-env")  # its database uses this
    output, values = _make(no_env)
    assert values["postgres_password"] == "set-in-an-older-env"
    assert values["erp_api_token"] != "change-me"
    assert "set-in-an-older-env" not in output


def test_the_app_reads_them_from_the_volume(no_env):
    values = _make(no_env)[1]
    settings = read_secrets(
        Settings(
            _env_file=None,
            secrets_dir=no_env,
            erp_api_token="old value from a .env",
            database_url="postgresql+psycopg://invoices@postgres:5432/invoices",
        )
    )
    assert settings.erp_api_token == values["erp_api_token"]  # the volume wins in Docker
    assert make_url(settings.database_url).password == values["postgres_password"]
