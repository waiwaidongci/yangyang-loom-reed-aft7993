"""Ingest patrol records / supplementary evidence and re-check approved model
versions on their frozen original holdout samples.
"""

import hashlib
import json

from src.database import pool
from src.domain import patrol as patrol_domain
from src.errors import Problem
from src.models import audit, credentials as cred_model, datasets, patrol as patrol_model


def _checksum(records):
    payload = json.dumps(records, sort_keys=True, separators=(",", ":"),
                         ensure_ascii=False, allow_nan=False, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def serialize_batch(row, summary=None, governance=None, events=None, created=None):
    data = dict(row)
    for key in ("id", "created_by", "received_at", "created_at"):
        if key in data and data[key] is not None:
            value = data[key]
            data[key] = value.isoformat() if hasattr(value, "isoformat") else str(value)
    data["batch_id"] = data.get("id")
    data["name"] = data.get("name")
    data["kind"] = data.get("kind")
    data["record_count"] = data.get("record_count")
    data["checksum"] = data.get("checksum")
    data["summary"] = summary if summary is not None else data.get("summary")
    if governance is not None:
        data["governance"] = governance
    if events is not None:
        data["timeline"] = [
            {
                "id": event["id"], "action": event["action"], "details": event["details"],
                "actor": event["actor"],
                "created_at": event["created_at"].isoformat() if event["created_at"] else None,
            }
            for event in events
        ]
    if created is not None:
        data["created"] = created
    return data


def _rechecks_for_batch(conn, batch_id):
    """Collect stored recheck entries produced by this batch across versions."""
    rows = conn.execute(
        "SELECT run_id, status, rechecks FROM credential_versions"
    ).fetchall()
    out = []
    for row in rows:
        for entry in (row["rechecks"] or []):
            if str(entry.get("batch_id")) == str(batch_id):
                out.append({"run_id": str(row["run_id"]), "version_status": row["status"], **entry})
    return out


def ingest_batch(payload, actor_id, force_kind: str | None = None):
    records = [record.canonical() for record in payload.records]
    kind = force_kind or payload.kind
    if kind not in ("patrol", "supplement", "correction"):
        raise Problem(422, "invalid_batch_kind", f"Unknown patrol batch kind '{kind}'.")
    checksum = _checksum(records)
    summary = patrol_domain.derive_intervals(records)

    with pool.connection() as conn:
        existing = patrol_model.by_name(conn, payload.name)
        if existing is not None:
            if existing["checksum"] != checksum:
                raise Problem(409, "patrol_batch_name_conflict",
                               "That patrol batch name already identifies different records.")
            batch_id = existing["id"]
            events = audit.history(conn, str(batch_id))
            governance = _rechecks_for_batch(conn, batch_id)
            batch = patrol_model.get(conn, batch_id)
            return serialize_batch(batch, existing["summary"], governance, events, created=False)

        batch = patrol_model.insert_batch(
            conn, payload.name, kind, checksum, records, summary, actor_id,
        )
        batch_id = batch["id"]
        patrol_model.insert_records(conn, batch_id, records)
        audit.record(conn, actor_id, "patrol.batch_ingested", batch_id, {
            "name": payload.name, "kind": kind, "records": len(records),
            "reeds": summary["reed_count"],
            "median_lifetime_interval_hours": summary["median_lifetime_interval_hours"],
        })

        governance = []
        reed_ids = {record["reed_id"] for record in records}
        reed_ids.update(record["correction_for"] for record in records if record.get("correction_for"))
        reed_ids.discard(None)
        if reed_ids:
            versions = conn.execute(
                """SELECT * FROM credential_versions v
                   WHERE EXISTS (
                       SELECT 1 FROM jsonb_array_elements_text(v.holdout_ids) AS h
                       WHERE h = ANY(%s)
                   ) ORDER BY v.created_at, v.run_id""",
                (list(reed_ids),),
            ).fetchall()
            for version in versions:
                dataset = datasets.retrieve(conn, version["dataset_id"])
                corrected_rows, applied_ids, _interval_summary = patrol_domain.apply_corrections(
                    dataset["rows"], version["holdout_ids"], records,
                )
                if not applied_ids:
                    continue
                score = patrol_domain.rescore_holdout(version["model_artifact"], corrected_rows)
                halted = not score["passed"]
                cred_model.append_recheck(conn, version["run_id"], score, batch_id, halt=halted)
                awaiting = []
                # A gate break halts the version and parks its unsigned credentials.
                # A supplementary/correction batch entered first likewise sends
                # unsigned credentials to the recheck queue ("补证先入账就等复核").
                if halted or kind in ("supplement", "correction"):
                    awaiting = cred_model.mark_credentials_awaiting(conn, version["run_id"], batch_id)
                if halted:
                    audit.record(conn, actor_id, "credential.version_halted", version["run_id"], {
                        "batch_id": str(batch_id), "gain": score["gain"],
                        "threshold": score["threshold"], "applied_holdout_ids": applied_ids,
                        "credentials_awaiting": [str(item["id"]) for item in awaiting],
                    })
                else:
                    audit.record(conn, actor_id, "credential.holdout_rechecked", version["run_id"], {
                        "batch_id": str(batch_id), "gain": score["gain"],
                        "threshold": score["threshold"], "applied_holdout_ids": applied_ids,
                        "credentials_awaiting": [str(item["id"]) for item in awaiting],
                    })
                governance.append({
                    "run_id": str(version["run_id"]),
                    "status": "halted" if halted else "active",
                    "halted": halted,
                    **score,
                    "applied_holdout_ids": applied_ids,
                    "credentials_awaiting": [str(item["id"]) for item in awaiting],
                })

        events = audit.history(conn, str(batch_id))
        batch_full = patrol_model.get(conn, batch_id)
        return serialize_batch(batch_full, summary, governance, events, created=True)


def list_batches(limit, offset):
    with pool.connection() as conn:
        rows = patrol_model.list_batches(conn, limit, offset)
        return [serialize_batch(row) for row in rows]


def get_batch(batch_id):
    from uuid import UUID
    try:
        batch_uuid = UUID(str(batch_id))
    except (ValueError, TypeError):
        raise Problem(422, "invalid_batch_id", "Patrol batch id must be a UUID.") from None
    with pool.connection() as conn:
        row = patrol_model.get(conn, batch_uuid)
        if row is None:
            raise Problem(404, "patrol_batch_missing", "Patrol batch was not found.")
        record_rows = patrol_model.records_for(conn, batch_uuid)
        events = audit.history(conn, str(batch_uuid))
        governance = _rechecks_for_batch(conn, batch_uuid)
        batch = serialize_batch(row, row["summary"], governance, events)
        batch["records"] = [
            {
                "seq_in_batch": item["seq_in_batch"],
                "reed_id": item["reed_id"],
                "loom": item["loom"],
                "hours": float(item["hours"]),
                "patrol_no": item["patrol_no"],
                "burr_found": item["burr_found"],
                "correction_for": item["correction_for"],
                "fields": item["fields"],
                "observed_at": item["observed_at"].isoformat() if item["observed_at"] else None,
            }
            for item in record_rows
        ]
        return batch


def batch_intervals(batch_id):
    batch = get_batch(batch_id)
    return {
        "batch_id": batch["id"],
        "name": batch["name"],
        "kind": batch["kind"],
        "summary": batch["summary"],
        "intervals": batch["summary"]["reeds"],
    }


def list_versions(limit, offset):
    with pool.connection() as conn:
        rows = cred_model.list_versions(conn, limit, offset)
        result = []
        for row in rows:
            item = dict(row)
            item["run_id"] = str(item["run_id"])
            item["dataset_id"] = str(item["dataset_id"])
            if item.get("halt_batch_id") is not None:
                item["halt_batch_id"] = str(item["halt_batch_id"])
            for key in ("halted_at", "created_at", "updated_at"):
                if item.get(key) is not None and hasattr(item[key], "isoformat"):
                    item[key] = item[key].isoformat()
            result.append(item)
        return result


def get_version(run_id):
    from uuid import UUID
    try:
        run_uuid = UUID(str(run_id))
    except (ValueError, TypeError):
        raise Problem(422, "invalid_run_id", "Run id must be a UUID.") from None
    with pool.connection() as conn:
        row = cred_model.get_version(conn, run_uuid)
        if row is None:
            raise Problem(404, "credential_version_missing",
                           "No credential model version exists for this run (approve the run first).")
        item = dict(row)
        item["run_id"] = str(item["run_id"])
        item["dataset_id"] = str(item["dataset_id"])
        if item.get("halt_batch_id") is not None:
            item["halt_batch_id"] = str(item["halt_batch_id"])
        for key in ("halted_at", "created_at", "updated_at"):
            if item.get(key) is not None and hasattr(item[key], "isoformat"):
                item[key] = item[key].isoformat()
        return item
