"""Continuation-of-use credentials (续用凭据) lifecycle.

Canonical resource: ``/api/continuation-credentials``.  Alias prefixes
``/api/reed-credentials``, ``/api/usage-credentials`` and ``/api/credentials``
expose the same workflow.  Credential versions (approved model governance
state) are read under ``/api/credential-versions``.
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse

from src.enums import CredentialState, Role
from src.jsonsafe import json_safe
from src.schemas.credentials import (
    CredentialIssueInput,
    CredentialSignInput,
    ReestimateInput,
)
from src.security import current_user, require, require_any
from src.services import credentials as service
from src.services import patrol_ingest as governance_service


router = APIRouter(tags=["Continuation credentials"])

CREDENTIAL_PREFIXES = (
    "/api/continuation-credentials",
    "/api/continuation-credential",
    "/api/reed-credentials",
    "/api/reed-continuation-credentials",
    "/api/usage-credentials",
    "/api/renewal-credentials",
    "/api/credentials",
    "/api/credential",
)

SIGN_ACTION_SUFFIXES = ("/sign", "/sign-off", "/accept", "/acknowledge", "/ack", "/confirm")


def _issue_response(result):
    if result.get("single"):
        body = result["items"][0]
        status = 200 if result.get("reused") else 201
    else:
        body = {
            "items": result["items"],
            "credentials": result["credentials"],
            "count": result["count"],
            "created": result["created"],
            "reused": result["reused"],
        }
        status = 200 if result.get("created") == 0 else 201
    return JSONResponse(status_code=status, content=json_safe(body))


def issue_collection(data: CredentialIssueInput, user=Depends(require_any(Role.ANALYST, Role.REVIEWER))):
    return _issue_response(service.issue_credentials(data, user["id"]))


def issue_for_run(run_id: UUID, data: CredentialIssueInput,
                  user=Depends(require_any(Role.ANALYST, Role.REVIEWER))):
    # The run id in the path is authoritative; the body may omit run_id.
    data.run_id = str(run_id)
    return _issue_response(service.issue_credentials(data, user["id"], run_id_from_path=run_id))


def list_credentials(
    state: CredentialState | None = None,
    run_id: UUID | None = None,
    reed_id: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
    _user=Depends(current_user),
):
    return service.list_credentials(state, run_id, reed_id, limit, offset)


def credential_detail(credential_id: UUID, _user=Depends(current_user)):
    return service.get_credential(credential_id)


def original_estimate(credential_id: UUID, _user=Depends(current_user)):
    return service.original_estimate(credential_id)


def signing_basis(credential_id: UUID, _user=Depends(current_user)):
    return service.signing_basis(credential_id)


def sign_credential(credential_id: UUID, data: CredentialSignInput,
                    user=Depends(require(Role.REVIEWER))):
    detail, outcome = service.sign_credential(
        credential_id, user["id"], note=data.note,
        reestimate_run_id=data.reestimate_run_id or data.reestimate,
    )
    return JSONResponse(status_code=200, content=json_safe({**detail, "outcome": outcome}))


def reestimate_credential(credential_id: UUID, data: ReestimateInput,
                          user=Depends(require_any(Role.REVIEWER, Role.ANALYST))):
    detail, recheck = service.reestimate(credential_id, data.run_id, user["id"])
    return {"credential": detail, "recheck": recheck}


def reopen_credential(credential_id: UUID, data: ReestimateInput,
                      user=Depends(require_any(Role.ANALYST, Role.REVIEWER))):
    result = service.reopen_credential(credential_id, data, user["id"])
    return JSONResponse(status_code=201, content=json_safe(result))


def list_versions(limit: Annotated[int, Query(ge=1, le=100)] = 30,
                  offset: Annotated[int, Query(ge=0)] = 0,
                  _user=Depends(current_user)):
    return governance_service.list_versions(limit, offset)


def version_detail(run_id: UUID, _user=Depends(current_user)):
    return governance_service.get_version(run_id)


# ---- Credential collection and item routes across vocabulary aliases ----
for prefix in CREDENTIAL_PREFIXES:
    router.add_api_route(prefix, issue_collection, methods=["POST"])
    router.add_api_route(prefix, list_credentials, methods=["GET"])
    router.add_api_route(prefix + "/{credential_id}", credential_detail, methods=["GET"])
    for suffix in SIGN_ACTION_SUFFIXES:
        router.add_api_route(prefix + "/{credential_id}" + suffix, sign_credential, methods=["POST"])
    # Review-style signing alias for clients mirroring the run review contract.
    router.add_api_route(prefix + "/{credential_id}/sign", sign_credential, methods=["PUT"])
    router.add_api_route(prefix + "/{credential_id}/review", sign_credential, methods=["PUT", "POST"])
    router.add_api_route(prefix + "/{credential_id}/reestimate", reestimate_credential, methods=["POST"])
    router.add_api_route(prefix + "/{credential_id}/re-evaluate", reestimate_credential, methods=["POST"])
    router.add_api_route(prefix + "/{credential_id}/reassess", reestimate_credential, methods=["POST"])
    router.add_api_route(prefix + "/{credential_id}/reopen", reopen_credential, methods=["POST"])
    router.add_api_route(prefix + "/{credential_id}/original-estimate", original_estimate, methods=["GET"])
    router.add_api_route(prefix + "/{credential_id}/estimate", original_estimate, methods=["GET"])
    router.add_api_route(prefix + "/{credential_id}/signing-basis", signing_basis, methods=["GET"])
    router.add_api_route(prefix + "/{credential_id}/basis", signing_basis, methods=["GET"])

# ---- Run-scoped issuance: POST /api/runs/{run_id}/continuation-credentials ----
router.add_api_route(
    "/api/runs/{run_id}/continuation-credentials", issue_for_run, methods=["POST"],
    tags=["Continuation credentials"],
)
router.add_api_route(
    "/api/runs/{run_id}/credentials", issue_for_run, methods=["POST"],
    tags=["Continuation credentials"],
)

# ---- Model version governance read-back ----
router.add_api_route("/api/credential-versions", list_versions, methods=["GET"])
router.add_api_route("/api/credential-versions/{run_id}", version_detail, methods=["GET"])
router.add_api_route("/api/credential-model-versions", list_versions, methods=["GET"])
router.add_api_route("/api/credential-model-versions/{run_id}", version_detail, methods=["GET"])
