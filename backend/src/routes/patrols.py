"""Patrol inspection records and supplementary-evidence intake.

Canonical collection: ``/api/reed-inspection-records``.  Several domain
aliases are registered for the same workflow so clients can use the patrol,
patrol-record or supplementary-evidence vocabulary.
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse

from src.enums import Role
from src.jsonsafe import json_safe
from src.schemas.credentials import PatrolBatchInput
from src.security import current_user, require
from src.services import patrol_ingest as service


router = APIRouter(tags=["Patrol inspections and evidence"])

BATCH_PATHS = (
    "/api/reed-inspection-records",
    "/api/reed-patrol-records",
    "/api/reed-patrols",
    "/api/reed-patrol-intervals",
    "/api/patrol-records",
    "/api/patrols",
    "/api/patrol-intervals",
    "/api/reed-inspections",
    "/api/reed-inspection-intervals",
    "/api/reed-lifetime-intervals",
    "/api/lifetime-intervals",
    "/api/inspection-records",
    "/api/inspections",
)
EVIDENCE_PATHS = (
    "/api/supplementary-evidence",
    "/api/evidence",
    "/api/reed-supplementary-evidence",
)
ITEM_SUFFIX = "/{batch_id}"
INTERVAL_SUFFIX = "/{batch_id}/intervals"


def _batch_list(user=Depends(current_user),
                limit: Annotated[int, Query(ge=1, le=100)] = 30,
                offset: Annotated[int, Query(ge=0)] = 0):
    return service.list_batches(limit, offset)


def _batch_detail(batch_id: UUID, _user=Depends(current_user)):
    return service.get_batch(batch_id)


def _batch_intervals(batch_id: UUID, _user=Depends(current_user)):
    return service.batch_intervals(batch_id)


def _create_batch(data: PatrolBatchInput, user=Depends(require(Role.ANALYST))):
    result = service.ingest_batch(data, user["id"])
    return JSONResponse(status_code=201 if result.get("created") else 200, content=json_safe(result))


def _create_evidence(data: PatrolBatchInput, user=Depends(require(Role.ANALYST))):
    result = service.ingest_batch(data, user["id"], force_kind="supplement")
    return JSONResponse(status_code=201 if result.get("created") else 200, content=json_safe(result))


# Canonical + alias collection routes.
for _path in BATCH_PATHS:
    router.add_api_route(_path, _batch_list, methods=["GET"])
    router.add_api_route(_path, _create_batch, methods=["POST"])
    router.add_api_route(_path + ITEM_SUFFIX, _batch_detail, methods=["GET"])
    router.add_api_route(_path + INTERVAL_SUFFIX, _batch_intervals, methods=["GET"])

for _path in EVIDENCE_PATHS:
    router.add_api_route(_path, _create_evidence, methods=["POST"])
    router.add_api_route(_path + ITEM_SUFFIX, _batch_detail, methods=["GET"])
