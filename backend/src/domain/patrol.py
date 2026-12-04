"""Patrol-only burr observations and interval lifetime estimation.

Burrs are only observed during patrols.  For each reed the lifetime evidence is
the interval from the last burr-free patrol to the first patrol that found a
burr; reeds without a burr are right-censored at their latest clean patrol.

Late patrol records and supplementary evidence can correct the frozen original
holdout of an approved model.  The approved model (coefficients and the train
scaler) stays frozen while the corrected holdout is rescored.
"""

import statistics
from copy import deepcopy

import numpy as np

from src.domain.algorithm import INPUTS, negative_likelihood, outcome
from src.domain.numeric import matrix, number


CLEAN = 0
BURR = 1


def _order_key(record):
    return (float(record["hours"]), int(record.get("patrol_no") or 0), int(record.get("_seq", 0)))


def derive_intervals(records):
    """Return per-reed patrol interval summaries.

    Each summary carries the last clean patrol hour, the first burr patrol hour
    and the estimated lifetime interval ``first_burr - last_clean``.
    """
    grouped: dict[str, list[dict]] = {}
    for index, record in enumerate(records):
        item = dict(record)
        item["_seq"] = index
        grouped.setdefault(item["reed_id"], []).append(item)

    summaries = []
    for reed_id, items in grouped.items():
        items.sort(key=_order_key)
        loom = next((item.get("loom") for item in items if item.get("loom")), None)
        clean = [item for item in items if int(item["burr_found"]) == CLEAN]
        events = [item for item in items if int(item["burr_found"]) == BURR]
        first_event = events[0] if events else None
        last_clean = clean[-1] if clean else None

        last_clean_hours = float(last_clean["hours"]) if last_clean is not None else None
        first_burr_hours = float(first_event["hours"]) if first_event is not None else None

        interval = None
        status = "censored"
        if first_event is not None:
            prior_clean = [item for item in clean if _order_key(item) < _order_key(first_event)]
            if prior_clean:
                anchor = prior_clean[-1]
                interval = round(float(first_event["hours"]) - float(anchor["hours"]), 6)
                last_clean_hours = float(anchor["hours"])
                status = "event_interval"
            else:
                # First recorded patrol already found a burr: the interval start
                # is unobserved; expose the endpoint and flag the gap.
                status = "event_without_prior_clean"
                last_clean_hours = None
        summaries.append({
            "reed_id": reed_id,
            "loom": loom,
            "patrol_count": len(items),
            "last_clean_hours": last_clean_hours,
            "first_burr_hours": first_burr_hours,
            "lifetime_interval_hours": interval,
            "status": status,
            # Materialised observation used when corrections feed the model:
            # the first-burr node for events, otherwise the last clean node.
            "sample_run_hours": first_burr_hours if first_burr_hours is not None else last_clean_hours,
            "sample_burr_found": 1 if first_event is not None else 0,
        })

    intervals = [s["lifetime_interval_hours"] for s in summaries if s["lifetime_interval_hours"] is not None]
    median_interval = round(statistics.median(intervals), 6) if intervals else None
    return {
        "reeds": summaries,
        "reed_count": len(summaries),
        "event_reed_count": sum(1 for s in summaries if s["status"] == "event_interval"),
        "censored_reed_count": sum(1 for s in summaries if s["status"] == "censored"),
        "median_lifetime_interval_hours": median_interval,
    }


def correction_map(records):
    """Map a corrected sample id to the materialised patrol-derived sample."""
    summary = derive_intervals(records)
    by_reed = {item["reed_id"]: item for item in summary["reeds"]}
    overrides = {}
    for record in records:
        target = record.get("correction_for") or record["reed_id"]
        derived = by_reed.get(record["reed_id"])
        if derived is None or derived["sample_run_hours"] is None:
            continue
        patch = {
            "run_hours": float(derived["sample_run_hours"]),
            "burr_found": int(derived["sample_burr_found"]),
        }
        for field in INPUTS:
            if record.get(field) is not None:
                patch[field] = float(record[field])
        if record.get("needs_by_hours") is not None:
            patch["needs_by_hours"] = float(record["needs_by_hours"])
        if record.get("loom"):
            patch["loom"] = record["loom"]
        # Later records in the batch win for the same target; derive_intervals
        # already aggregates the whole sequence, so the map is keyed by target.
        overrides[target] = patch
    return overrides, summary


def apply_corrections(original_rows, holdout_ids, records):
    """Return corrected copies of the frozen holdout rows plus applied ids."""
    overrides, summary = correction_map(records)
    holdout_set = set(holdout_ids)
    corrected = []
    applied = []
    for row in original_rows:
        if row["id"] not in holdout_set:
            continue
        item = deepcopy(row)
        patch = overrides.get(row["id"])
        if patch:
            item.update(patch)
            applied.append(row["id"])
        corrected.append(item)
    return corrected, applied, summary


def frozen_design(rows, artifact):
    raw = matrix(rows, INPUTS)
    mean = np.asarray(artifact["scaler_mean"], dtype=float)
    scale = np.asarray(artifact["scaler_scale"], dtype=float)
    values = (raw - mean) / scale
    return np.column_stack((np.ones(len(rows)), np.clip(values, -5, 5)))


def rescore_holdout(artifact, holdout_rows):
    """Score the frozen approved model and baseline on (corrected) holdout."""
    if not holdout_rows:
        raise ValueError("The frozen original holdout is empty.")
    times, events = outcome(holdout_rows)
    design = frozen_design(holdout_rows, artifact)
    coefficients = np.asarray(artifact["coefficients"], dtype=float)
    model_loss = negative_likelihood(coefficients, design, times, events)[0]
    baseline = np.asarray(artifact["baseline_coefficients"], dtype=float)
    base_loss = negative_likelihood(baseline, np.ones((len(holdout_rows), 1)), times, events)[0]
    gain = base_loss - model_loss
    return {
        "gain": number(gain),
        "holdout_censored_nll": number(model_loss),
        "holdout_baseline_nll": number(base_loss),
        "threshold": float(artifact.get("threshold", 0.12)),
        "passed": bool(number(gain) >= float(artifact.get("threshold", 0.12))),
        "holdout_rows": len(holdout_rows),
    }
