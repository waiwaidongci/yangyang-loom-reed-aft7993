"""Persistence for credential model versions and continuation credentials."""

from uuid import uuid4

from psycopg.types.json import Jsonb

from src.errors import Problem


CREDENTIAL_COLUMNS = (
    "id, code, run_id, dataset_id, reed_id, loom, scheduled_hours, state, "
    "original_estimate, evidence_batch_id, recheck, signing_basis, sign_note, "
    "issued_by, issued_at, signed_by, signed_at, return_reason, replacement_of, "
    "created_at, updated_at"
)


def upsert_version(conn, run, governance, threshold):
    """Create the frozen credential-model version when a run is approved."""
    return conn.execute(
        """INSERT INTO credential_versions(run_id, dataset_id, status, threshold,
               approved_gain, holdout_ids, model_artifact)
           VALUES (%s,%s,'active',%s,%s,%s,%s)
           ON CONFLICT (run_id) DO UPDATE SET
               dataset_id=EXCLUDED.dataset_id, threshold=EXCLUDED.threshold,
               approved_gain=EXCLUDED.approved_gain, holdout_ids=EXCLUDED.holdout_ids,
               model_artifact=EXCLUDED.model_artifact, updated_at=now()
           RETURNING run_id, status, threshold, approved_gain, holdout_ids, model_artifact,
                     rechecks, halt_batch_id, halt_gain, halted_at""",
        (run["id"], run["dataset_id"], threshold,
         run["report"]["metrics"]["holdout_censored_nll_gain"],
         Jsonb(governance["holdout_ids"]), Jsonb(governance)),
    ).fetchone()


def get_version(conn, run_id, *, lock=False):
    statement = "SELECT * FROM credential_versions WHERE run_id=%s"
    if lock:
        statement += " FOR UPDATE"
    return conn.execute(statement, (run_id,)).fetchone()


def list_versions(conn, limit, offset):
    return conn.execute(
        """SELECT v.run_id, v.dataset_id, v.status, v.threshold, v.approved_gain,
                  v.holdout_ids, v.rechecks, v.halt_batch_id, v.halt_gain, v.halt_reason,
                  v.halted_at, v.created_at, v.updated_at,
                  u.username AS approved_by
           FROM credential_versions v
           LEFT JOIN reviews r ON r.run_id=v.run_id
           LEFT JOIN users u ON u.id=r.reviewer_id
           ORDER BY v.created_at DESC, v.run_id DESC LIMIT %s OFFSET %s""",
        (limit, offset),
    ).fetchall()


def versions_touching_reeds(conn, reed_ids):
    """Versions whose frozen holdout contains any of the patrol reed ids."""
    return conn.execute(
        "SELECT * FROM credential_versions WHERE holdout_ids ?| %s ORDER BY created_at",
        (list(reed_ids),),
    ).fetchall()


def append_recheck(conn, run_id, result, batch_id, *, halt):
    conn.execute(
        """UPDATE credential_versions
           SET rechecks = rechecks || %s::jsonb,
               status = CASE WHEN %s THEN 'halted' ELSE status END,
               halt_batch_id = CASE WHEN %s THEN %s ELSE halt_batch_id END,
               halt_gain = CASE WHEN %s THEN %s ELSE halt_gain END,
               halt_reason = CASE WHEN %s THEN %s ELSE halt_reason END,
               halted_at = CASE WHEN %s THEN now() ELSE halted_at END,
               updated_at = now()
           WHERE run_id=%s""",
        (Jsonb([{"batch_id": str(batch_id), **result}]), halt,
         halt, batch_id, halt, result["gain"], halt,
         "Late patrol records pushed the approved model below the acceptance threshold on the original holdout.",
         halt, run_id),
    )


def mark_credentials_awaiting(conn, run_id, batch_id):
    """Only still-unsigned credentials move to recheck; signed ones are untouched."""
    return conn.execute(
        """UPDATE reed_credentials
           SET state='awaiting_recheck', evidence_batch_id=%s, updated_at=now()
           WHERE run_id=%s AND state='issued'
           RETURNING id""",
        (batch_id, run_id),
    ).fetchall()


def insert_credential(conn, *, run_id, dataset_id, reed_id, loom, scheduled_hours,
                      original_estimate, actor_id, code=None):
    return conn.execute(
        f"""INSERT INTO reed_credentials(id, code, run_id, dataset_id, reed_id, loom,
               scheduled_hours, state, original_estimate, issued_by)
            VALUES (%s,%s,%s,%s,%s,%s,%s,'issued',%s,%s)
            RETURNING {CREDENTIAL_COLUMNS}""",
        (uuid4(), code or f"CRD-{uuid4().hex[:12].upper()}", run_id, dataset_id, reed_id,
         loom, float(scheduled_hours), Jsonb(original_estimate), actor_id),
    ).fetchone()


def find_by_run_reed(conn, run_id, reed_id):
    return conn.execute(
        f"SELECT {CREDENTIAL_COLUMNS} FROM reed_credentials WHERE run_id=%s AND reed_id=%s",
        (run_id, reed_id),
    ).fetchone()


def get_for_update(conn, credential_id):
    record = conn.execute(
        f"SELECT {CREDENTIAL_COLUMNS} FROM reed_credentials WHERE id=%s FOR UPDATE",
        (credential_id,),
    ).fetchone()
    if record is None:
        raise Problem(404, "credential_missing", "Continuation credential was not found.")
    return record


def get(conn, credential_id):
    return conn.execute(
        f"SELECT {CREDENTIAL_COLUMNS} FROM reed_credentials WHERE id=%s",
        (credential_id,),
    ).fetchone()


def list_credentials(conn, state, run_id, reed_id, limit, offset):
    clauses = []
    args = []
    if state is not None:
        clauses.append("state=%s")
        args.append(state)
    if run_id is not None:
        clauses.append("run_id=%s")
        args.append(run_id)
    if reed_id is not None:
        clauses.append("reed_id=%s")
        args.append(reed_id)
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    return conn.execute(
        f"SELECT {CREDENTIAL_COLUMNS} FROM reed_credentials{where} "
        f"ORDER BY issued_at DESC, id DESC LIMIT %s OFFSET %s",
        (*args, limit, offset),
    ).fetchall()


def set_recheck(conn, credential_id, recheck):
    conn.execute(
        "UPDATE reed_credentials SET recheck=%s, updated_at=now() WHERE id=%s",
        (Jsonb(recheck), credential_id),
    )


def mark_signed(conn, credential_id, actor_id, basis, note):
    return conn.execute(
        f"""UPDATE reed_credentials
            SET state='signed', signing_basis=%s, sign_note=%s, signed_by=%s,
                signed_at=now(), updated_at=now()
            WHERE id=%s RETURNING {CREDENTIAL_COLUMNS}""",
        (Jsonb(basis), note, actor_id, credential_id),
    ).fetchone()


def mark_returned(conn, credential_id, reason, recheck):
    return conn.execute(
        f"""UPDATE reed_credentials
            SET state='returned', return_reason=%s, recheck=%s, updated_at=now()
            WHERE id=%s RETURNING {CREDENTIAL_COLUMNS}""",
        (reason[:600], Jsonb(recheck), credential_id),
    ).fetchone()


def insert_replacement(conn, original, actor_id, new_run_id, new_estimate, scheduled_hours):
    return conn.execute(
        f"""INSERT INTO reed_credentials(id, code, run_id, dataset_id, reed_id, loom,
               scheduled_hours, state, original_estimate, issued_by, replacement_of)
            VALUES (%s,%s,%s,%s,%s,%s,%s,'issued',%s,%s,%s)
            RETURNING {CREDENTIAL_COLUMNS}""",
        (uuid4(), f"CRD-{uuid4().hex[:12].upper()}", new_run_id, new_estimate["dataset_id"],
         original["reed_id"], original["loom"], float(scheduled_hours), Jsonb(new_estimate),
         actor_id, original["id"]),
    ).fetchone()
