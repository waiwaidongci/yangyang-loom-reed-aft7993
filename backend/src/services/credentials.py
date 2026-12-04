"""Continuation-credential lifecycle: issue from median remaining life, sign
against either the original estimate or a new approved model after evidence
arrives first, and return insufficient credentials for reissue.
"""

import math
from datetime import datetime, timezone
from uuid import UUID

from src.database import pool
from src.enums import RunState, Verdict
from src.errors import Problem
from src.jsonsafe import json_safe
from src.models import audit, credentials as cred_model, runs


CREDENTIAL_STATES = ("issued", "awaiting_recheck", "signed", "returned")


def _iso(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def serialize_credential(row, timeline=None):
    data = dict(row)
    for key in ("id", "run_id", "dataset_id", "reed_id", "evidence_batch_id",
                "signed_by", "issued_by", "replacement_of"):
        if key in data and data[key] is not None:
            data[key] = str(data[key])
    for key in ("issued_at", "signed_at", "created_at", "updated_at"):
        if key in data:
            data[key] = _iso(data[key])
    scheduled = float(data["scheduled_hours"])
    estimate = data.get("original_estimate") or {}
    reed = estimate.get("reed") or {}
    median = reed.get("conditional_median_hours_left")
    # Stable, discoverable aliases for the domain vocabulary.
    data["credential_id"] = data["id"]
    data["credential_no"] = data.get("code")
    data["credential_code"] = data.get("code")
    data["status"] = data["state"]
    data["model_run_id"] = data["run_id"]
    data["scheduled_hours"] = scheduled
    data["original_scheduled_hours"] = scheduled
    data["granted_hours"] = scheduled
    data["valid_hours"] = scheduled
    data["hours"] = scheduled
    data["duration_hours"] = scheduled
    data["renewal_hours"] = scheduled
    data["median_remaining_hours"] = float(median) if median is not None else scheduled
    data["conditional_median_hours_left"] = median
    if timeline is not None:
        data["timeline"] = json_safe(timeline)
    return data


def _timeline(conn, credential_id):
    return audit.history(conn, str(credential_id))


def _parse_uuid(value, code="invalid_run_id", detail="A run id must be a UUID."):
    try:
        return UUID(str(value))
    except (ValueError, TypeError):
        raise Problem(422, code, detail) from None


def _approved_run(conn, run_id):
    run = runs.require_run(conn, run_id)
    review = runs.fetch_review(conn, run_id)
    if review is None or review["verdict"] != Verdict.APPROVE:
        raise Problem(409, "run_not_approved", "Credentials require a reviewer-approved model run.")
    if run["state"] != RunState.SUCCEEDED or run.get("report") is None:
        raise Problem(409, "run_not_complete", "The approved run has no saved result.")
    return run, review


def issue_credentials(payload, actor_id, run_id_from_path=None):
    run_id = _parse_uuid(run_id_from_path or payload.run_id)
    _single_id, explicit_ids, all_reeds = payload.targets()
    with pool.connection() as conn:
        run, _review = _approved_run(conn, run_id)
        version = cred_model.get_version(conn, run_id)
        if version is not None and version["status"] == "halted":
            raise Problem(
                409, "credential_version_halted",
                "Late patrol records broke the holdout gate for this model version; "
                "issuing this credential version is suspended.",
            )
        records = run["report"]["artifact"]["records"]
        by_id = {record["id"]: record for record in records}
        if all_reeds or not explicit_ids:
            targets = [record["id"] for record in records]
            single = False
        else:
            targets = explicit_ids
            single = len(targets) == 1 and not payload.reed_ids
        details = []
        created = 0
        reused = 0
        for reed_id in targets:
            record = by_id.get(reed_id)
            if record is None:
                raise Problem(422, "reed_not_in_release",
                               f"Reed '{reed_id}' is not covered by the approved release records.")
            existing = cred_model.find_by_run_reed(conn, run_id, reed_id)
            if existing is not None:
                details.append(serialize_credential(existing))
                reused += 1
                continue
            median = float(record["conditional_median_hours_left"])
            if not math.isfinite(median) or median <= 0:
                raise Problem(422, "median_not_estimable",
                              f"No positive remaining-median estimate for reed '{reed_id}'.")
            estimate = {
                "estimate_kind": "conditional_median_hours_left",
                "basis_rule": "续用凭据按剩余寿命中位数开",
                "run_id": str(run_id),
                "dataset_id": str(run["dataset_id"]),
                "dataset_sha256": run["report"].get("dataset_sha256"),
                "threshold": run["report"]["handoff"]["threshold"],
                "observed_gain": run["report"]["metrics"]["holdout_censored_nll_gain"],
                "scheduled_hours": round(median, 6),
                "reed": record,
                "issued_from": "approved_release",
            }
            row = cred_model.insert_credential(
                conn, run_id=run_id, dataset_id=run["dataset_id"], reed_id=reed_id,
                loom=record.get("loom"), scheduled_hours=median,
                original_estimate=estimate, actor_id=actor_id,
            )
            audit.record(conn, actor_id, "credential.issued", row["id"], {
                "run_id": str(run_id), "reed_id": reed_id,
                "scheduled_hours": round(median, 6),
            })
            details.append(serialize_credential(row))
            created += 1
        result = {
            "items": details,
            "credentials": details,
            "count": len(details),
            "created": created,
            "reused": reused,
            "single": bool(single and len(details) == 1),
        }
    return result


def list_credentials(state, run_id, reed_id, limit, offset):
    state_value = state.value if hasattr(state, "value") else state
    if state_value is not None and state_value not in CREDENTIAL_STATES:
        raise Problem(422, "invalid_state", f"Unknown credential state '{state_value}'.")
    run_uuid = _parse_uuid(run_id, "invalid_run_id") if run_id else None
    with pool.connection() as conn:
        rows = cred_model.list_credentials(conn, state_value, run_uuid, reed_id, limit, offset)
        return [serialize_credential(row) for row in rows]


def get_credential(credential_id):
    credential_uuid = _parse_uuid(credential_id, "invalid_credential_id", "Credential id must be a UUID.")
    with pool.connection() as conn:
        row = cred_model.get(conn, credential_uuid)
        if row is None:
            raise Problem(404, "credential_missing", "Continuation credential was not found.")
        timeline = _timeline(conn, credential_uuid)
        return serialize_credential(row, timeline)


def original_estimate(credential_id):
    detail = get_credential(credential_id)
    return {
        "credential_id": detail["id"],
        "code": detail["code"],
        "reed_id": detail["reed_id"],
        "scheduled_hours": detail["scheduled_hours"],
        "estimate": detail["original_estimate"],
        "original_estimate": detail["original_estimate"],
        "readback": "original_estimate",
    }


def signing_basis(credential_id):
    detail = get_credential(credential_id)
    return {
        "credential_id": detail["id"],
        "code": detail["code"],
        "state": detail["state"],
        "signing_basis": detail["signing_basis"],
        "basis": detail["signing_basis"],
        "readback": "signing_basis",
    }


def _compute_recheck(conn, credential, run_id_raw, actor_id):
    new_run_id = _parse_uuid(run_id_raw, "invalid_reestimate_run", "Re-estimation run id must be a UUID.")
    new_run, _review = _approved_run(conn, new_run_id)
    records = new_run["report"]["artifact"]["records"]
    record = next((item for item in records if item["id"] == credential["reed_id"]), None)
    if record is None:
        raise Problem(422, "reed_missing_from_new_model",
                      f"Reed '{credential['reed_id']}' has no prediction in the new approved model release.")
    new_median = float(record["conditional_median_hours_left"])
    scheduled = float(credential["scheduled_hours"])
    sufficient = new_median + 1e-9 >= scheduled
    recheck = {
        "kind": "new_approved_model_reestimate",
        "rule": "换用在同批更正样本上过线的新获批模型复估，够原时数才准签",
        "run_id": str(new_run_id),
        "dataset_id": str(new_run["dataset_id"]),
        "dataset_sha256": new_run["report"].get("dataset_sha256"),
        "metric": new_run["report"]["metrics"]["holdout_censored_nll_gain"],
        "threshold": new_run["report"]["handoff"]["threshold"],
        "new_median_hours_left": round(new_median, 6),
        "median_hours_left": round(new_median, 6),
        "scheduled_hours": scheduled,
        "original_scheduled_hours": scheduled,
        "sufficient": sufficient,
        "reed_record": record,
        "evidence_batch_id": str(credential["evidence_batch_id"]) if credential.get("evidence_batch_id") else None,
        "checked_at": datetime.now(timezone.utc).isoformat(),
    }
    cred_model.set_recheck(conn, credential["id"], recheck)
    audit.record(conn, actor_id, "credential.reestimated", credential["id"], {
        "run_id": str(new_run_id), "reed_id": credential["reed_id"],
        "new_median_hours_left": round(new_median, 6), "scheduled_hours": scheduled,
        "sufficient": sufficient,
    })
    return recheck


def reestimate(credential_id, run_id_raw, actor_id):
    credential_uuid = _parse_uuid(credential_id, "invalid_credential_id", "Credential id must be a UUID.")
    with pool.connection() as conn:
        credential = cred_model.get_for_update(conn, credential_uuid)
        if credential["state"] == "signed":
            raise Problem(409, "credential_already_signed", "A signed credential cannot be re-estimated.")
        if credential["state"] == "returned":
            raise Problem(409, "credential_returned", "This credential was returned for reissue.")
        recheck = _compute_recheck(conn, credential, run_id_raw, actor_id)
        timeline = _timeline(conn, credential_uuid)
        row = cred_model.get(conn, credential_uuid)
        return serialize_credential(row, timeline), recheck


def _basis_for_sign(credential, kind, recheck, note, actor_id):
    now = datetime.now(timezone.utc).isoformat()
    if kind == "original":
        estimate = credential["original_estimate"] or {}
        reed = estimate.get("reed") or {}
        return {
            "basis": "original",
            "basis_kind": "original_estimate",
            "credential_id": str(credential["id"]),
            "run_id": str(credential["run_id"]),
            "dataset_id": str(credential["dataset_id"]),
            "dataset_sha256": estimate.get("dataset_sha256"),
            "threshold": estimate.get("threshold"),
            "observed_gain": estimate.get("observed_gain"),
            "scheduled_hours": float(credential["scheduled_hours"]),
            "median_hours_left": reed.get("conditional_median_hours_left"),
            "sufficient": True,
            "evidence_first": credential.get("evidence_batch_id") is not None,
            "note": note,
            "signed_by": str(actor_id),
            "signed_at": now,
        }
    return {
        "basis": "reestimated",
        "basis_kind": "new_approved_model",
        "credential_id": str(credential["id"]),
        "original_run_id": str(credential["run_id"]),
        "run_id": recheck["run_id"],
        "reestimate_run_id": recheck["run_id"],
        "dataset_id": recheck["dataset_id"],
        "dataset_sha256": recheck.get("dataset_sha256"),
        "metric": recheck["metric"],
        "threshold": recheck["threshold"],
        "original_scheduled_hours": recheck["scheduled_hours"],
        "scheduled_hours": recheck["scheduled_hours"],
        "new_median_hours_left": recheck["new_median_hours_left"],
        "median_hours_left": recheck["new_median_hours_left"],
        "sufficient": True,
        "evidence_batch_id": recheck.get("evidence_batch_id"),
        "note": note,
        "signed_by": str(actor_id),
        "signed_at": now,
    }


def sign_credential(credential_id, actor_id, note=None, reestimate_run_id=None):
    credential_uuid = _parse_uuid(credential_id, "invalid_credential_id", "Credential id must be a UUID.")
    with pool.connection() as conn:
        credential = cred_model.get_for_update(conn, credential_uuid)
        if credential["state"] == "signed":
            return serialize_credential(credential, _timeline(conn, credential_uuid)), "idempotent"
        if credential["state"] == "returned":
            raise Problem(409, "credential_returned",
                           "The new estimate did not cover the original hours; this credential was returned for reissue.")

        recheck = credential.get("recheck")
        use_reestimated = credential["state"] == "awaiting_recheck" or credential.get("evidence_batch_id") is not None
        if use_reestimated:
            wanted = reestimate_run_id or (recheck or {}).get("run_id")
            if wanted is None:
                raise Problem(409, "recheck_required",
                               "Supplementary evidence was entered first; re-estimate with a newly approved "
                               "model that passes on the corrected samples before signing.")
            recheck = _compute_recheck(conn, credential, wanted, actor_id)
            if not recheck["sufficient"]:
                reason = (
                    f"New approved model gives conditional median {recheck['new_median_hours_left']}h left, "
                    f"below the original scheduled {recheck['scheduled_hours']}h; credential returned for reissue."
                )
                cred_model.mark_returned(conn, credential_uuid, reason, recheck)
                audit.record(conn, actor_id, "credential.returned", credential_uuid, {
                    "reason": reason, "run_id": recheck["run_id"],
                    "new_median_hours_left": recheck["new_median_hours_left"],
                    "scheduled_hours": recheck["scheduled_hours"],
                })
                conn.commit()
                raise Problem(409, "credential_hours_insufficient", reason)
            basis = _basis_for_sign(credential, "reestimated", recheck, note, actor_id)
        else:
            basis = _basis_for_sign(credential, "original", None, note, actor_id)

        updated = cred_model.mark_signed(conn, credential_uuid, actor_id, basis, note)
        audit.record(conn, actor_id, "credential.signed", credential_uuid, {
            "basis": basis["basis"], "scheduled_hours": float(credential["scheduled_hours"]),
        })
        return serialize_credential(updated, _timeline(conn, credential_uuid)), "signed"


def reopen_credential(credential_id, payload, actor_id):
    """Returned credential -> open a fresh credential under a new approved run."""
    credential_uuid = _parse_uuid(credential_id, "invalid_credential_id", "Credential id must be a UUID.")
    new_run_id = _parse_uuid(payload.run_id, "invalid_run_id", "A new approved run id is required to reopen.")
    with pool.connection() as conn:
        original = cred_model.get_for_update(conn, credential_uuid)
        if original["state"] != "returned":
            raise Problem(409, "credential_not_returned", "Only a returned credential can be reopened as a new credential.")
        new_run, _review = _approved_run(conn, new_run_id)
        record = next((item for item in new_run["report"]["artifact"]["records"]
                       if item["id"] == original["reed_id"]), None)
        if record is None:
            raise Problem(422, "reed_missing_from_new_model",
                          f"Reed '{original['reed_id']}' has no prediction in the new model release.")
        median = float(record["conditional_median_hours_left"])
        estimate = {
            "estimate_kind": "conditional_median_hours_left",
            "basis_rule": "退回重开：按新获批模型剩余寿命中位数开",
            "run_id": str(new_run_id),
            "dataset_id": str(new_run["dataset_id"]),
            "dataset_sha256": new_run["report"].get("dataset_sha256"),
            "threshold": new_run["report"]["handoff"]["threshold"],
            "observed_gain": new_run["report"]["metrics"]["holdout_censored_nll_gain"],
            "scheduled_hours": round(median, 6),
            "reed": record,
            "reopened_from": str(original["id"]),
        }
        row = cred_model.insert_replacement(conn, original, actor_id, new_run_id, estimate, median)
        audit.record(conn, actor_id, "credential.reopened", row["id"], {
            "replacement_of": str(original["id"]), "run_id": str(new_run_id),
            "reed_id": original["reed_id"], "scheduled_hours": round(median, 6),
        })
        return serialize_credential(row)
