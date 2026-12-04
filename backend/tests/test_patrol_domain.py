"""Deterministic domain checks for patrol intervals and holdout re-validation."""

from src.domain import patrol
from src.domain.contract import Parameters
from src.domain.fixture import sample_rows
from src.domain import algorithm


def _rec(reed_id, hours, burr, patrol_no=None):
    return {"reed_id": reed_id, "hours": hours, "burr_found": burr, "patrol_no": patrol_no}


def test_interval_is_last_clean_to_first_burr():
    records = [
        _rec("r-a", 100, 0),
        _rec("r-a", 200, 0, patrol_no=2),
        _rec("r-a", 260, 1, patrol_no=3),
        _rec("r-b", 50, 0),
        _rec("r-b", 150, 0),
        _rec("r-c", 900, 1),
    ]
    summary = patrol.derive_intervals(records)
    by_id = {item["reed_id"]: item for item in summary["reeds"]}

    a = by_id["r-a"]
    assert a["status"] == "event_interval"
    assert a["last_clean_hours"] == 200.0
    assert a["first_burr_hours"] == 260.0
    assert a["lifetime_interval_hours"] == 60.0
    assert a["sample_run_hours"] == 260.0
    assert a["sample_burr_found"] == 1

    b = by_id["r-b"]
    assert b["status"] == "censored"
    assert b["lifetime_interval_hours"] is None
    assert b["last_clean_hours"] == 150.0
    assert b["sample_run_hours"] == 150.0
    assert b["sample_burr_found"] == 0

    c = by_id["r-c"]
    assert c["status"] == "event_without_prior_clean"
    assert c["lifetime_interval_hours"] is None
    assert summary["median_lifetime_interval_hours"] == 60.0
    assert summary["reed_count"] == 3


def test_frozen_rescore_reproduces_approved_gain():
    rows = sample_rows()
    result = algorithm.evaluate(rows, Parameters())
    gov = result["governance"]
    by_id = {row["id"]: row for row in rows}
    holdout_rows = [by_id[i] for i in gov["holdout_ids"]]

    score = patrol.rescore_holdout(gov, holdout_rows)
    assert score["gain"] == result["metrics"]["holdout_censored_nll_gain"]
    assert score["passed"] is True
    assert score["holdout_rows"] == 38


def test_corrections_breaking_holdout_gate_are_detected():
    rows = sample_rows()
    result = algorithm.evaluate(rows, Parameters())
    gov = result["governance"]

    # Late records "correct" every original holdout sample to early censored
    # patrols; the frozen approved model must then fall under the 0.12 gate.
    records = [_rec(rid, 0.1, 0) for rid in gov["holdout_ids"]]
    corrected, applied, _ = patrol.apply_corrections(rows, gov["holdout_ids"], records)
    assert len(applied) == len(gov["holdout_ids"]) == 38
    assert all(row["run_hours"] == 0.1 and row["burr_found"] == 0 for row in corrected)

    score = patrol.rescore_holdout(gov, corrected)
    assert score["passed"] is False
    assert score["gain"] < gov["threshold"]


def test_correction_map_uses_patrol_sequence_endpoint():
    records = [
        _rec("reed-001", 100, 0),
        _rec("reed-001", 180, 0),
        _rec("reed-001", 210, 1),
    ]
    overrides, summary = patrol.correction_map(records)
    patch = overrides["reed-001"]
    # The corrected sample node is the first-burr patrol hour.
    assert patch["run_hours"] == 210.0
    assert patch["burr_found"] == 1
    assert summary["reeds"][0]["lifetime_interval_hours"] == 30.0
