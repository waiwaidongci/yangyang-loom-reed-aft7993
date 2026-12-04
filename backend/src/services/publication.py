"""Approve a run once and provide the resulting publication to consumers."""

import csv
import io

from src.database import pool
from src.domain import handoff
from src.domain.contract import RESOURCE, RULE
from src.enums import RunState, Verdict
from src.errors import Problem
from src.models import audit, credentials as credential_models, runs


def decide(run_id, actor_id, decision):
    with pool.connection() as conn:
        run = runs.require_run(conn, run_id, lock=True)
        review = runs.fetch_review(conn, run_id)
        if review is not None:
            if review["verdict"] == decision.verdict and review["note"] == decision.note:
                return review
            raise Problem(409, "review_finalized", "This run already has a final review.")
        if run["state"] != RunState.SUCCEEDED:
            raise Problem(409, "run_not_complete", "Review requires a successful run.")
        if decision.verdict == Verdict.APPROVE and not run["report"]["handoff"]["eligible"]:
            raise Problem(409, "gate_not_met", "The reported value did not meet the handoff rule.")
        runs.save_review(conn, run_id, actor_id, decision)
        audit.record(conn, actor_id, "review.finalized", run_id, {"verdict": decision.verdict.value})
        if decision.verdict == Verdict.APPROVE and run["report"].get("governance"):
            credential_models.upsert_version(
                conn, run, run["report"]["governance"], RULE["threshold"],
            )
            audit.record(conn, actor_id, "credential.version_opened", run_id, {
                "threshold": RULE["threshold"],
                "holdout_rows": len(run["report"]["governance"].get("holdout_ids", [])),
            })
        return runs.fetch_review(conn, run_id)


def publication(run_id):
    with pool.connection() as conn:
        run = runs.require_run(conn, run_id)
        review = runs.fetch_review(conn, run_id)
    if review is None or review["verdict"] != Verdict.APPROVE:
        raise Problem(409, "release_not_approved", "Publication requires reviewer approval.")
    report = run["report"]
    return {
        "release_id": run_id,
        "resource": RESOURCE,
        "dataset_id": run["dataset_id"],
        "dataset_sha256": report["dataset_sha256"],
        "handoff": report["handoff"],
        "artifact": report["artifact"],
        "review": review,
    }


def render_csv(release):
    artifact = release["artifact"]
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=artifact["columns"])
    writer.writeheader()
    for row in artifact["records"]:
        safe = {
            key: "'" + value if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")) else value
            for key, value in row.items()
        }
        writer.writerow(safe)
    return stream.getvalue()


def allocation(run_id, capacity):
    released = publication(run_id)
    return {
        **handoff.plan(released["artifact"]["records"], capacity),
        "capacity": capacity,
        "release_id": released["release_id"],
        "dataset_sha256": released["dataset_sha256"],
        "action": released["handoff"]["action"],
    }
