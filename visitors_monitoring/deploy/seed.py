"""Idempotent data loading for the hackathon deployment.

    python deploy/seed.py public                 # runs shipped in Git (container start)
    python deploy/seed.py cafe --exports DIR     # derived café analytics (operator machine)

Uses DELEVER_VISITORS_DATABASE_URL (or DATABASE_URL). A run is imported only
when it is not already complete (same rule as frontend/scripts/stage6-stack.sh),
so rerunning is safe and staff actions and sessions are never touched.

`public` loads the scripted dining-hall run `demo1` (Otabek's sample table
events) and the clearly labelled synthetic café fixture `syn_cafe_sample`.

`cafe` loads the derived, anonymous café exports used by the Manager view,
heatmap and entrance summary. They are not in Git and not in the image: run
this once from the machine that holds them, against the deployed database
(its public URL). Only event, session, zone, queue and binned-position
records are read; recordings, images and model files are never touched.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import psycopg

PROJECT_DIR = Path(__file__).resolve().parents[1]  # visitors_monitoring/
REPO_DIR = PROJECT_DIR.parent


@dataclass(frozen=True)
class Run:
    run_id: str
    kind: str  # table | streams | streams+media | events
    events: Path
    extra: Path | None = None


def public_runs() -> list[Run]:
    return [
        Run(
            "demo1",
            "table",
            REPO_DIR / "unoccupied_tables/handoff/sample_table_events.jsonl",
            REPO_DIR / "unoccupied_tables/configs/sample_camera_hall.json",
        ),
        Run(
            "syn_cafe_sample",
            "streams",
            PROJECT_DIR / "frontend/fixtures/syn_cafe_sample/S901/events.jsonl",
        ),
    ]


def cafe_runs(exports: Path) -> list[Run]:
    ve = exports / "visitor_events"
    return [
        Run(
            "ve3_g421_cal_final_full",
            "streams+media",
            ve / "ve3_g421_cal_final_full/G421/events.jsonl",
            exports / "reports/g421_cal_trk_final_full/G421.json",
        ),
        Run("s4c_main_D_botsort_R", "streams", ve / "s4c_main_D_botsort_R/G421/events.jsonl"),
        Run(
            "ve3_g420_entr_final_0_60", "events", ve / "ve3_g420_entr_final_0_60/G420/events.jsonl"
        ),
    ]


def database_url() -> str:
    url = os.environ.get("DELEVER_VISITORS_DATABASE_URL") or os.environ.get("DATABASE_URL")
    if not url:
        sys.exit("seed: set DELEVER_VISITORS_DATABASE_URL (or DATABASE_URL)")
    return url


def libpq_url(url: str) -> str:
    return url.replace("postgresql+psycopg://", "postgresql://", 1)


def distinct_events(path: Path) -> int:
    ids = set()
    with path.open(encoding="utf-8-sig") as fh:
        for line in fh:
            if line.strip():
                ids.add(json.loads(line)["event_id"])
    return len(ids)


def scalar(conn: psycopg.Connection, sql: str, *args: object) -> int:
    row = conn.execute(sql, args).fetchone()
    return int(row[0]) if row else 0


def complete(conn: psycopg.Connection, run: Run) -> bool:
    if scalar(conn, "select count(*) from analysis_runs where run_id = %s", run.run_id) != 1:
        return False
    source = "table_pipeline" if run.kind == "table" else "visitor_pipeline"
    stored = scalar(
        conn,
        "select count(*) from operational_events where run_id = %s and source = %s",
        run.run_id,
        source,
    )
    if stored != distinct_events(run.events):
        return False
    if (
        run.kind.startswith("streams")
        and scalar(
            conn, "select count(*) from visitor_stream_imports where run_id = %s", run.run_id
        )
        < 1
    ):
        return False
    if (
        run.kind.endswith("media")
        and scalar(conn, "select count(*) from run_media where run_id = %s", run.run_id) < 1
    ):
        return False
    return True


def import_run(run: Run, env: dict[str, str]) -> None:
    py = [sys.executable, "-m"]
    if run.kind == "table":
        args = [
            "delever_visitors.cli.import_table_events",
            str(run.events),
            "--run-id",
            run.run_id,
            "--create-run",
            "--camera-config",
            str(run.extra),
        ]
    else:
        args = [
            "delever_visitors.cli.import_visitor_events",
            str(run.events),
            "--run-id",
            run.run_id,
            "--create-run",
        ]
        if run.kind.startswith("streams"):
            args.append("--with-streams")
        if run.kind.endswith("media"):
            args += ["--media-report", str(run.extra)]
    subprocess.run(py + args, cwd=PROJECT_DIR, env=env, check=True)


def check_inputs(runs: list[Run]) -> None:
    missing = []
    for run in runs:
        for path in (run.events, run.extra):
            if path is not None and not path.is_file():
                missing.append(f"{run.run_id}: {path}")
        if run.kind.startswith("streams") and not (run.events.parent / "report.json").is_file():
            missing.append(f"{run.run_id}: {run.events.parent / 'report.json'}")
    if missing:
        sys.exit("seed: missing inputs\n  " + "\n  ".join(missing))


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="set", required=True)
    sub.add_parser("public", help="runs shipped in Git")
    cafe = sub.add_parser("cafe", help="derived café exports from a local outputs/ folder")
    cafe.add_argument(
        "--exports", type=Path, required=True, help="visitors_monitoring/outputs folder"
    )
    ns = parser.parse_args()

    runs = public_runs() if ns.set == "public" else cafe_runs(ns.exports.resolve())
    check_inputs(runs)
    url = database_url()
    env = {**os.environ, "DELEVER_VISITORS_DATABASE_URL": url}
    with psycopg.connect(libpq_url(url), autocommit=True, connect_timeout=15) as conn:
        for run in runs:
            if complete(conn, run):
                print(f"seed: {run.run_id} already complete")
                continue
            print(f"seed: importing {run.run_id} ({run.kind})", flush=True)
            import_run(run, env)
            if not complete(conn, run):
                sys.exit(f"seed: {run.run_id} is still incomplete after import")
    print(f"seed: {ns.set} runs ready")


if __name__ == "__main__":
    main()
