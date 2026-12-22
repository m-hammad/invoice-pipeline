"""Command line: `uv run invoices --help` (or `docker compose run --rm tools invoices --help`)."""

from __future__ import annotations

import secrets
from pathlib import Path
from typing import Annotated

import typer

from invoices.config import PROJECT_ROOT, get_settings

app = typer.Typer(add_completion=False, no_args_is_help=True, help="Invoice extraction pipeline.")

SplitOpt = Annotated[str, typer.Option(help="dev, test or all.")]


def _echo_progress(label: str):
    def progress(done: int, total: int, cost: float = 0.0) -> None:
        if done == total or done % 10 == 0:
            extra = f", ${cost:.4f} so far" if cost else ""
            typer.echo(f"{label}: {done}/{total}{extra}")

    return progress


@app.callback()
def main(verbose: Annotated[bool, typer.Option("--verbose", "-v")] = False) -> None:
    from invoices.logging_setup import configure_logging

    configure_logging("INFO" if verbose else get_settings().log_level)


@app.command("init-env")
def init_env(force: bool = False) -> None:
    """Copy .env.example to .env, to change settings. Optional: every setting has a default, and
    Docker Compose makes the secrets itself (init-secrets)."""
    target, example = PROJECT_ROOT / ".env", PROJECT_ROOT / ".env.example"
    if target.exists() and not force:
        typer.echo(".env already exists (use --force to overwrite it).")
        raise typer.Exit(1)
    target.write_text(example.read_text(encoding="utf-8"), encoding="utf-8")
    typer.echo("Wrote .env.")


@app.command("init-secrets")
def init_secrets(
    folder: Annotated[Path, typer.Option(help="Where to keep them: a Docker volume.")] = Path(
        "/run/secrets"
    ),
) -> None:
    """Create each missing secret (database password, ERP token) as a file. Docker Compose runs
    this before anything else, so `docker compose up` needs no setup. A value an older .env still
    sets is kept, so a database made with it still accepts it; otherwise the value is random.
    Existing files are kept; values are never printed."""
    from invoices.config import SECRET_NAMES, Settings

    given = Settings().model_dump(include=set(SECRET_NAMES))
    folder.mkdir(parents=True, exist_ok=True)
    made = []
    for name in SECRET_NAMES:
        path = folder / name
        if path.is_file() and path.read_text(encoding="utf-8").strip():
            continue
        value = given.get(name)
        if value and value != Settings.model_fields[name].default:
            made.append(f"{name} (from .env)")
        else:
            value = secrets.token_urlsafe(24)
            made.append(name)
        path.write_text(value, encoding="utf-8")
        path.chmod(0o600)
    typer.echo(
        f"Secrets ready ({'made ' + ', '.join(made) if made else 'kept the existing ones'})."
    )


# --- Phase 1: data and evaluation -----------------------------------------------------------------


@app.command()
def generate(
    n: Annotated[int | None, typer.Option(help="Number of invoices.")] = None,
    seed: Annotated[int | None, typer.Option()] = None,
    out: Annotated[Path | None, typer.Option(help="Output folder.")] = None,
) -> None:
    """Generate the synthetic invoice data set (documents + ground truth)."""
    from invoices.synth.generate import generate_dataset

    s = get_settings()
    out_dir = out or s.dataset_dir
    records = generate_dataset(
        out_dir,
        n or s.n_documents,
        s.seed if seed is None else seed,
        s.dev_share,
        s.photo_share,
        progress=_echo_progress("rendered"),
    )
    typer.echo(f"Wrote {len(records)} documents to {out_dir}.")


@app.command("dataset-report")
def dataset_report(out: Path = PROJECT_ROOT / "reports" / "phase1") -> None:
    """Describe the data set (counts by split, kind, layout, edge case) and save sample images."""
    from invoices.evaluation.dataset_report import write_dataset_report

    path = write_dataset_report(get_settings().dataset_dir, out)
    typer.echo(f"Wrote {path}.")


def _guard_test_split(split: str, extractor: str, final: bool) -> None:
    from invoices.extractors import REFERENCE_EXTRACTORS

    # replay only repeats recorded answers: nothing can be tuned with it
    allowed = (*REFERENCE_EXTRACTORS, "replay")
    if split in ("test", "all") and extractor not in allowed and not final:
        typer.echo(
            "The test split is held out: run it once, at the end, with settings chosen on dev. "
            "Add --final to confirm this is that run."
        )
        raise typer.Exit(2)


@app.command()
def evaluate(
    extractor: Annotated[str, typer.Option(help="oracle, empty, claude, replay or ollama.")],
    split: SplitOpt = "dev",
    out: Annotated[
        Path | None, typer.Option(help="Run folder (default under reports/runs).")
    ] = None,
    limit: Annotated[int | None, typer.Option(help="Only the first N documents.")] = None,
    effort: Annotated[str | None, typer.Option(help="Claude effort level.")] = None,
    prompt_version: Annotated[str | None, typer.Option()] = None,
    model: Annotated[str | None, typer.Option(help="Model id (Claude or Ollama).")] = None,
    workers: Annotated[int, typer.Option(help="Documents processed in parallel.")] = 1,
    max_cost: Annotated[
        float | None, typer.Option(help="Stop when this many USD are spent.")
    ] = None,
    record: Annotated[bool, typer.Option(help="Save raw Claude responses for replay.")] = False,
    recordings_dir: Annotated[Path | None, typer.Option()] = None,
    resume: Annotated[bool, typer.Option(help="Continue an interrupted run.")] = True,
    final: Annotated[bool, typer.Option(help="Confirm a held-out test run.")] = False,
    yes: Annotated[bool, typer.Option(help="Skip the paid-call confirmation.")] = False,
) -> None:
    """Run an extractor over a split and write predictions, metrics and a report."""
    from invoices.evaluation.report import write_report
    from invoices.evaluation.runner import run_evaluation
    from invoices.extractors import PAID_EXTRACTORS, PLAN_EXTRACTORS, make_extractor
    from invoices.synth.generate import dataset_info, load_records

    s = get_settings()
    _guard_test_split(split, extractor, final)
    records = load_records(s.dataset_dir, split)
    if limit:
        records = records[:limit]
    overrides: dict = {}
    if extractor in ("claude", "claude-code"):
        overrides = {"effort": effort, "prompt_version": prompt_version, "model": model}
        if record and extractor == "claude":
            overrides["record_dir"] = recordings_dir or s.recordings_dir
    elif extractor == "ollama":
        overrides = {"prompt_version": prompt_version, "model": model}
    elif extractor == "replay" and recordings_dir:
        overrides = {"recordings_dir": recordings_dir}
    ex = make_extractor(extractor, s, records=records, **overrides)
    info = ex.info()
    if extractor in PAID_EXTRACTORS and not yes:
        typer.echo(f"This makes up to {len(records)} paid API calls with {info}.")
        typer.echo("Estimate the cost first with `invoices estimate`.")
        if max_cost is None:
            typer.echo("Set --max-cost to cap the spend.")
        typer.confirm("Continue?", abort=True)
    if extractor in PLAN_EXTRACTORS and not yes:
        typer.echo(f"This makes up to {len(records)} Claude Code calls with {info}.")
        typer.echo("They count against your Claude plan's usage limits (no API charges).")
        typer.confirm("Continue?", abort=True)
    name = "-".join(
        str(v)
        for v in (extractor, info.get("effort"), info.get("prompt_version"), split, limit)
        if v
    )
    out_dir = out or s.reports_dir / "runs" / name
    summary = run_evaluation(
        ex,
        records,
        s.dataset_dir,
        out_dir,
        run_info={
            "split": split,
            "limit": limit,
            "dataset_fingerprint": dataset_info(s.dataset_dir)["fingerprint"],
            "machine": _machine(),
        },
        workers=workers,
        resume=resume,
        max_cost_usd=max_cost,
        progress=_echo_progress("tried"),
    )
    metrics = write_report(out_dir, records)
    typer.echo(
        f"{summary['done']}/{summary['documents']} documents, ${summary['cost_usd']:.4f}. "
        f"Field accuracy {_pct(metrics['field_accuracy'])}, fully correct "
        f"{_pct(metrics['fully_correct_share'])}. Report: {out_dir / 'report.md'}"
    )
    if summary["stopped_for_cost"]:  # the limit covers the whole run, earlier spending included
        typer.echo(
            f"Stopped at the cost limit with {metrics['pending']} documents waiting; run the same "
            "command again with a higher --max-cost to finish."
        )
    elif metrics["pending"]:
        typer.echo(
            f"{metrics['pending']} documents are waiting after a temporary error; run the same "
            "command again to finish."
        )


def _machine() -> dict:
    """Where a run ran: latency numbers mean little without it."""
    import os
    import platform

    return {
        "platform": platform.platform(terse=True),
        "processor": platform.processor(),
        "cpus": os.cpu_count(),
    }


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value * 100:.1f}%"


@app.command()
def report(run_dir: Path, split: SplitOpt = "all") -> None:
    """Rebuild metrics.json, report.md and errors.md of a run folder."""
    from invoices.evaluation.report import write_report
    from invoices.synth.generate import load_records

    write_report(run_dir, load_records(get_settings().dataset_dir, split))
    typer.echo(f"Rebuilt {run_dir / 'report.md'}.")


# --- Phase 2: Claude ----------------------------------------------------------------------------


@app.command()
def estimate(
    split: SplitOpt = "dev",
    limit: Annotated[int | None, typer.Option()] = None,
    effort: Annotated[str | None, typer.Option()] = None,
    model: Annotated[str | None, typer.Option()] = None,
    from_run: Annotated[
        Path | None, typer.Option(help="Use the measured cost of a past run.")
    ] = None,
) -> None:
    """Estimate the calls and cost of a Claude run, without calling the API."""
    from invoices.extractors.estimate import estimate_run

    s = get_settings()
    result = estimate_run(
        s, split=split, limit=limit, effort=effort, model=model, from_run=from_run
    )
    for line in result.lines():
        typer.echo(line)


# --- Phase 3: validation, confidence and routing ---------------------------------------------


@app.command()
def calibrate(
    run: Annotated[Path, typer.Option(help="A dev run folder (predictions of one extractor).")],
    out: Path = PROJECT_ROOT / "reports" / "phase3",
) -> None:
    """Fit the confidence tables and choose the routing threshold on a dev run."""
    from invoices.evaluation.routing_eval import calibrate as run_calibration
    from invoices.evaluation.routing_eval import ocr_text_for
    from invoices.synth.generate import load_records

    s = get_settings()
    result = run_calibration(run, load_records(s.dataset_dir, "dev"), s, out, ocr_text_for(s))
    chosen = result["chosen"]
    if chosen:
        typer.echo(
            f"Threshold {chosen['threshold']:.4f}: {_pct(chosen['auto_share'])} "
            f"auto-approved on dev, field error rate {_pct(chosen['error_rate'])}."
        )
    else:
        typer.echo("No threshold met the target on dev: every invoice will go to review.")
    typer.echo(f"Wrote {out / 'calibration.json'} and {out / 'calibration.md'}.")


@app.command("route-report")
def route_report_cmd(
    run: Annotated[Path, typer.Option(help="A run folder (usually the final test run).")],
    split: SplitOpt = "test",
    out: Path = PROJECT_ROOT / "reports" / "phase3" / "test-routing.md",
) -> None:
    """Measure routing (auto-approve share, errors among auto-approved) with the dev calibration."""
    from invoices.evaluation.routing_eval import ocr_text_for, route_report
    from invoices.routing import Calibration
    from invoices.synth.generate import load_records

    s = get_settings()
    calibration = Calibration.load(s.calibration_path)
    if calibration is None:
        typer.echo(f"No calibration at {s.calibration_path}: run `invoices calibrate` first.")
        raise typer.Exit(1)
    stats = route_report(
        run, load_records(s.dataset_dir, split), s, calibration, out, ocr_text_for(s)
    )
    typer.echo(
        f"{_pct(stats['auto_share'])} auto-approved, field error rate "
        f"{_pct(stats['error_rate'])} among them. Wrote {out}."
    )


# --- Phase 4: the pipeline ---------------------------------------------------------------------


@app.command()
def migrate() -> None:
    """Create or upgrade the database tables (Alembic)."""
    from invoices.db.session import upgrade_database

    upgrade_database(get_settings().database_url)
    typer.echo("Database is up to date.")


@app.command("export-feedback")
def export_feedback_cmd(out: Path = PROJECT_ROOT / "data" / "feedback") -> None:
    """Turn reviewed documents and their corrections into test cases (git-ignored folder)."""
    from invoices.pipeline.feedback import export_feedback

    count = export_feedback(get_settings(), out)
    typer.echo(f"Exported {count} reviewed documents to {out}.")


@app.command("compare-runs")
def compare_runs_cmd(
    runs: Annotated[list[Path], typer.Argument(help="Run folders to compare.")],
    out: Annotated[Path, typer.Option(help="Markdown file to write.")],
    title: str = "Run comparison",
    note: Annotated[list[str] | None, typer.Option(help="A paragraph to add.")] = None,
) -> None:
    """Compare evaluation runs side by side (accuracy, failures, latency, cost)."""
    from invoices.evaluation.compare_runs import compare_runs

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(compare_runs(runs, title, note), encoding="utf-8")
    typer.echo(f"Wrote {out}.")


@app.command("compare-report")
def compare_report_cmd(
    claude: Annotated[Path, typer.Option(help="The Claude run folder.")],
    local: Annotated[Path, typer.Option(help="The local-model run folder (same split).")],
    out: Path = PROJECT_ROOT / "reports" / "phase5" / "comparison.md",
) -> None:
    """Phase 5: compare Claude and the local model on accuracy, cost, speed and privacy."""
    from invoices.evaluation.phase5 import comparison_report

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(comparison_report(claude, local), encoding="utf-8")
    typer.echo(f"Wrote {out}.")


@app.command("readme-results")
def readme_results() -> None:
    """Rebuild the README's results section from the files under reports/."""
    from invoices.evaluation.readme import update_readme

    update_readme(PROJECT_ROOT)
    typer.echo("README results updated.")


@app.command("mock-recordings")
def mock_recordings(
    dataset_dir: Path = PROJECT_ROOT / "tests" / "fixtures" / "dataset",
    recordings_dir: Path = PROJECT_ROOT / "tests" / "fixtures" / "recordings",
) -> None:
    """Write hand-made responses (marked mock) for the CI fixture data set."""
    from invoices.extractors.mock_recordings import write_mock_recordings

    for line in write_mock_recordings(dataset_dir, recordings_dir, get_settings().claude_model):
        typer.echo(line)


if __name__ == "__main__":
    app()
