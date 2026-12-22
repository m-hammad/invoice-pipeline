from __future__ import annotations

from pathlib import Path

import pytest

from invoices.config import Settings
from invoices.synth.generate import generate_dataset


@pytest.fixture(scope="session")
def tiny_dataset(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Ten generated invoices (both splits, PDFs and photos) shared by the tests."""
    out = tmp_path_factory.mktemp("synthetic")
    generate_dataset(out, n=10, seed=7, dev_share=0.6, photo_share=0.4)
    return out


@pytest.fixture
def settings(tmp_path: Path, tiny_dataset: Path) -> Settings:
    return Settings(
        _env_file=None,
        dataset_dir=tiny_dataset,
        reports_dir=tmp_path / "reports",
        feedback_dir=tmp_path / "feedback",
        upload_dir=tmp_path / "uploads",
        calibration_path=tmp_path / "calibration.json",
        database_url=f"sqlite:///{(tmp_path / 'test.db').as_posix()}",
    )
