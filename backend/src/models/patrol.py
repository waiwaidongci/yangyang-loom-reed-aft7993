"""Persistence for patrol/evidence batches and their normalized records."""

from uuid import uuid4

from psycopg.types.json import Jsonb


BATCH_SUMMARY = ("id, seq, name, kind, checksum, record_count, summary, created_by, "
                 "received_at, created_at")


def insert_batch(conn, name, kind, checksum, rows, summary, actor_id):
    return conn.execute(
        f"""INSERT INTO patrol_batches(id, name, kind, checksum, record_count, rows, summary, created_by)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(name) DO NOTHING
            RETURNING {BATCH_SUMMARY}""",
        (uuid4(), name, kind, checksum, len(rows), Jsonb(rows), Jsonb(summary), actor_id),
    ).fetchone()


def insert_records(conn, batch_id, records):
    with conn.cursor() as cursor:
        cursor.executemany(
            """INSERT INTO patrol_records(id, batch_id, seq_in_batch, reed_id, loom, hours,
                   patrol_no, burr_found, correction_for, fields, observed_at)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            [
                (uuid4(), batch_id, index, record["reed_id"], record.get("loom"), record["hours"],
                 record.get("patrol_no"), record["burr_found"], record.get("correction_for"),
                 Jsonb({k: v for k, v in record.items()
                        if k in ("density_teeth_cm", "abrasive_yarn_pct", "beatups_per_minute",
                                 "needs_by_hours", "note") and v is not None}),
                 record.get("observed_at"),
                 )
                for index, record in enumerate(records, start=1)
            ],
        )


def by_name(conn, name):
    return conn.execute(f"SELECT {BATCH_SUMMARY}, rows FROM patrol_batches WHERE name=%s", (name,)).fetchone()


def get(conn, batch_id):
    return conn.execute(
        f"SELECT {BATCH_SUMMARY}, rows FROM patrol_batches WHERE id=%s", (batch_id,)
    ).fetchone()


def list_batches(conn, limit, offset):
    return conn.execute(
        f"SELECT {BATCH_SUMMARY} FROM patrol_batches ORDER BY seq DESC, id DESC LIMIT %s OFFSET %s",
        (limit, offset),
    ).fetchall()


def records_for(conn, batch_id):
    return conn.execute(
        """SELECT seq_in_batch, reed_id, loom, hours, patrol_no, burr_found, correction_for,
                  fields, observed_at
           FROM patrol_records WHERE batch_id=%s ORDER BY seq_in_batch""",
        (batch_id,),
    ).fetchall()


def all_records_for_reeds(conn, reed_ids):
    if not reed_ids:
        return []
    return conn.execute(
        "SELECT reed_id, loom, hours, patrol_no, burr_found, correction_for, observed_at "
        "FROM patrol_records WHERE reed_id = ANY(%s) ORDER BY batch_id, seq_in_batch",
        (list(reed_ids),),
    ).fetchall()
