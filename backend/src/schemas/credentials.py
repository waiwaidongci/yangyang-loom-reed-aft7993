"""Request schemas for patrol evidence and continuation credentials.

The new workflow speaks the same domain language as the observation contract;
a few common field aliases are accepted so patrol batches can be supplied in
either patrol-log or observation-batch shape.
"""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


def _pick(data: dict, *keys, default=None):
    for key in keys:
        if key in data and data[key] is not None:
            return data[key]
    return default


class PatrolRecordInput(BaseModel):
    model_config = ConfigDict(extra="allow", str_strip_whitespace=True, allow_inf_nan=False)

    reed_id: str = Field(min_length=1, max_length=64)
    loom: str | None = Field(default=None, max_length=32)
    hours: float = Field(ge=0.1, le=5000)
    burr_found: int = Field(ge=0, le=1)
    patrol_no: int | None = Field(default=None, ge=1, le=9999)
    observed_at: datetime | None = None
    correction_for: str | None = Field(default=None, max_length=64)
    density_teeth_cm: float | None = Field(default=None, ge=4, le=100)
    abrasive_yarn_pct: float | None = Field(default=None, ge=0, le=100)
    beatups_per_minute: float | None = Field(default=None, ge=6, le=160)
    needs_by_hours: float | None = Field(default=None, ge=0, le=120)
    note: str | None = Field(default=None, max_length=300)

    @model_validator(mode="before")
    @classmethod
    def _aliases(cls, data: Any):
        if not isinstance(data, dict):
            return data
        normalized = dict(data)
        normalized["reed_id"] = _pick(
            data, "reed_id", "reed", "reed_code", "reedId", "reedNo", "id", "sample_id",
        )
        hours = _pick(data, "hours", "run_hours", "elapsed_hours", "inspected_hours",
                      "checked_hours", "patrol_hours", "at_hours", "cumulative_hours")
        if hours is not None:
            normalized["hours"] = hours
        burr = _pick(data, "burr_found", "burr", "has_burr", "burr_present", "found", "burrFlag")
        if burr is not None:
            normalized["burr_found"] = int(burr)
        when = _pick(data, "observed_at", "inspected_at", "checked_at", "patrol_at", "at", "time")
        if when is not None and "observed_at" not in data:
            normalized["observed_at"] = when
        no = _pick(data, "patrol_no", "patrol_seq", "seq", "sequence", "check_no")
        if no is not None:
            normalized["patrol_no"] = no
        target = _pick(data, "correction_for", "corrects", "corrected_id", "target_id")
        if target is not None:
            normalized["correction_for"] = target
        return normalized

    def canonical(self) -> dict:
        return {
            "reed_id": self.reed_id,
            "loom": self.loom,
            "hours": float(self.hours),
            "burr_found": int(self.burr_found),
            "patrol_no": self.patrol_no,
            "observed_at": self.observed_at.isoformat() if self.observed_at else None,
            "correction_for": self.correction_for,
            "density_teeth_cm": self.density_teeth_cm,
            "abrasive_yarn_pct": self.abrasive_yarn_pct,
            "beatups_per_minute": self.beatups_per_minute,
            "needs_by_hours": self.needs_by_hours,
            "note": self.note,
        }


class PatrolBatchInput(BaseModel):
    model_config = ConfigDict(extra="allow", str_strip_whitespace=True)

    name: str = Field(min_length=3, max_length=120, pattern=r"^[^/\\]+$")
    kind: Literal["patrol", "supplement", "correction"] = "patrol"
    records: list[PatrolRecordInput] = Field(min_length=1, max_length=5000)

    @model_validator(mode="before")
    @classmethod
    def _aliases(cls, data: Any):
        if not isinstance(data, dict):
            return data
        normalized = dict(data)
        name = _pick(data, "name", "batch_name", "batch", "title", "batch_id_name")
        if name is not None and "name" not in data:
            normalized["name"] = name
        if "records" not in data or data.get("records") is None:
            rows = _pick(data, "rows", "patrols", "items", "observations", "entries", "record_list")
            if rows is not None:
                normalized["records"] = rows
        kind = _pick(data, "kind", "batch_kind", "type")
        if kind is not None:
            kind_map = {"late": "patrol", "late_patrol": "patrol", "inspection": "patrol",
                        "patrol": "patrol", "supplement": "supplement", "evidence": "supplement",
                        "correction": "correction", "corrected": "correction"}
            normalized["kind"] = kind_map.get(str(kind).lower(), str(kind).lower())
        return normalized


class CredentialIssueInput(BaseModel):
    model_config = ConfigDict(extra="allow")

    run_id: Any = Field(default=None)
    reed_id: str | None = Field(default=None, max_length=64)
    reed_ids: list[str] | None = Field(default=None, max_length=5000)
    all_reeds: bool = Field(default=False)
    note: str | None = Field(default=None, max_length=300)

    @model_validator(mode="before")
    @classmethod
    def _aliases(cls, data: Any):
        if not isinstance(data, dict):
            return data
        normalized = dict(data)
        run = _pick(data, "run_id", "runId", "model_run_id", "model_run", "approved_run_id", "release_id")
        if run is not None:
            normalized["run_id"] = run
        reed = _pick(data, "reed_id", "reed", "reed_code", "target_reed_id")
        if reed is not None and "reed_id" not in data:
            normalized["reed_id"] = reed
        ids = _pick(data, "reed_ids", "reeds", "reed_codes", "targets", "ids")
        if ids is not None and "reed_ids" not in data:
            normalized["reed_ids"] = ids
        if _pick(data, "all", "all_reeds", "all_items", "every") is not None:
            normalized["all_reeds"] = bool(_pick(data, "all", "all_reeds", "all_items", "every"))
        return normalized

    def targets(self) -> tuple[str | None, list[str] | None, bool]:
        ids = list(self.reed_ids or [])
        if self.reed_id:
            ids.insert(0, self.reed_id)
        # de-duplicate preserving order
        seen = set()
        unique = [item for item in ids if not (item in seen or seen.add(item))]
        return (self.reed_id, unique or None, bool(self.all_reeds))


class CredentialSignInput(BaseModel):
    model_config = ConfigDict(extra="allow", str_strip_whitespace=True)

    note: str | None = Field(default=None, min_length=4, max_length=600)
    reestimate_run_id: Any = Field(default=None)
    reestimate: Any = Field(default=None)

    @model_validator(mode="before")
    @classmethod
    def _aliases(cls, data: Any):
        if not isinstance(data, dict):
            return data
        normalized = dict(data)
        run = _pick(data, "reestimate_run_id", "new_run_id", "model_run_id", "run_id", "reestimate_run")
        if run is not None:
            normalized["reestimate_run_id"] = run
        note = _pick(data, "note", "sign_note", "comment", "reason")
        if note is not None:
            normalized["note"] = note
        return normalized


class ReestimateInput(BaseModel):
    model_config = ConfigDict(extra="allow")

    run_id: Any = Field()

    @model_validator(mode="before")
    @classmethod
    def _aliases(cls, data: Any):
        if not isinstance(data, dict):
            return data
        normalized = dict(data)
        run = _pick(data, "run_id", "new_run_id", "model_run_id", "approved_run_id")
        if run is not None:
            normalized["run_id"] = run
        return normalized
