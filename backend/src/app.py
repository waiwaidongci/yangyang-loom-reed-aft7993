from contextlib import asynccontextmanager
import logging

from typing import Annotated

from fastapi import Depends, FastAPI, Query

from src.cache import client
from src.config import settings
from src.database import migrate, pool
from src.domain import contract
from src.enums import Role
from src.errors import configure_errors
from src.middleware import limit_body, request_context
from src.models import audit
from src.routes import auth, credentials as credential_routes, datasets, patrols, reviews, runs
from src.security import require


@asynccontextmanager
async def lifespan(_app):
    settings.validate()
    pool.open(wait=True)
    try:
        migrate()
        if settings.seed_demo:
            from scripts.seed_demo import seed
            try:
                seed()
            except Exception:
                logging.getLogger(__name__).exception("Demo seed failed")
        yield
    finally:
        client.close()
        pool.close()


app = FastAPI(title=contract.TITLE, description=contract.WORKFLOW, version="1.1.0", lifespan=lifespan, docs_url=None, redoc_url=None)
configure_errors(app)
app.middleware("http")(limit_body)
app.middleware("http")(request_context)
for router in (auth.router, datasets.router, runs.router, reviews.router):
    app.include_router(router, prefix="/api")
# New workflow routers declare full /api paths (with vocabulary aliases).
app.include_router(patrols.router)
app.include_router(credential_routes.router)


@app.get("/healthz", tags=["Operations"])
def health():
    with pool.connection() as conn:
        conn.execute("SELECT 1").fetchone()
    client.ping()
    return {"status": "healthy", "project": contract.SLUG, "postgres": "ready", "redis": "ready"}


@app.get("/api/workflow", tags=["Operations"])
def workflow():
    return {
        "project": contract.SLUG, "title": contract.TITLE, "method": contract.METHOD,
        "team": contract.TEAM, "workflow": contract.WORKFLOW, "downstream": contract.DOWNSTREAM,
        "resource": f"/api/{contract.RESOURCE}", "sample_file": contract.SAMPLE_FILE,
        "observation": contract.Observation.model_json_schema(),
        "parameters": contract.Parameters.model_json_schema(),
        "handoff_rule": contract.RULE, "handoff_route": "/api/runs/{run_id}/release/reed-inspection-roster",
        "credential_workflow": {
            "patrol_records": [
                "POST /api/reed-inspection-records  (aliases: /api/reed-patrol-records, /api/patrol-records, /api/reed-patrols)",
                "POST /api/supplementary-evidence  (补证批次，kind=supplement)",
                "GET /api/reed-inspection-records/{batch_id}/intervals",
            ],
            "credentials": [
                "POST /api/continuation-credentials  {run_id, reed_id? | reed_ids? | all_reeds?}",
                "GET /api/continuation-credentials?state=&run_id=&reed_id=",
                "GET /api/continuation-credentials/{credential_id}",
                "POST /api/continuation-credentials/{credential_id}/sign  {note?, reestimate_run_id?}",
                "POST /api/continuation-credentials/{credential_id}/reestimate  {run_id}",
                "POST /api/continuation-credentials/{credential_id}/reopen  {run_id}",
                "GET /api/continuation-credentials/{credential_id}/original-estimate",
                "GET /api/continuation-credentials/{credential_id}/signing-basis",
                "GET /api/credential-versions/{run_id}",
            ],
            "rule": {
                "lifetime_interval": "last burr-free patrol hours -> first burr patrol hours",
                "issuance_basis": "conditional_median_hours_left of the approved model",
                "halt": "late/corrected records rescored on the frozen original holdout; gain < 0.12 suspends the version",
                "unsigned_after_evidence": "keep original scheduled hours; re-estimate with a new approved gate-passing model; sign only if new median >= scheduled; otherwise returned for reissue",
                "ordering": "sign commits first -> signed credential stands; evidence ledger first -> credential awaits recheck",
                "readback": "original_estimate and signing_basis are persisted and readable",
            },
        },
    }


@app.get("/api/audit", tags=["Operations"])
def recent_audit(
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    _user=Depends(require(Role.REVIEWER)),
):
    with pool.connection() as conn:
        return audit.recent(conn, limit)
