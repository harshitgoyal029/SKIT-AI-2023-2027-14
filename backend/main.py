"""
Hridaya Rakshak AI — FastAPI Backend Server

Sprint 1(A): Basic server setup and project structure.
Sprint 1(B): JWT authentication and security.
Sprint 1(C): Clinical and ECG data upload APIs.
Sprint 2(A): Database connection verification, health checks, and seed data.
Sprint 2(B): Clinical prediction API (DNN inference).
"""
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware

from auth import router as auth_router
from config import settings
from database import (
    check_connection_health,
    get_collection_stats,
    get_extended_collection_stats,
    init_indexes,
    ping_db_resilient,
    verify_connection,
)
from upload import router as upload_router
from predict import router as predict_router
from patient_api import router as patient_router
from report_api import router as report_router
from ml_engine import clinical_model

UPLOADS_DIR = Path(__file__).resolve().parent / "uploads"


# ── Lifespan (startup / shutdown) ────────────────────────────────


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Runs on server startup and shutdown."""
    # — Startup —
    print(f"→ Starting {settings.APP_NAME} v{settings.APP_VERSION}...")
    verify_connection()
    print("  ✓ MongoDB connection verified")
    init_indexes()
    print("  ✓ Database indexes ready")
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    print("  ✓ Uploads directory ready")
    # ── Load ML model ──
    try:
        clinical_model.load()
        print(f"  ✓ Clinical DNN model loaded ({len(clinical_model.feature_names)} features)")
    except Exception as exc:
        print(f"  ✗ Clinical DNN model failed to load: {exc}")
        print("    Prediction endpoints will return 503 until model is available.")
    print(f"  ✓ Database: {settings.MONGODB_DB_NAME}")
    print(f"✓ {settings.APP_NAME} is running — docs at /docs\n")
    yield
    # — Shutdown —
    print("✗ Server shutting down")


# ── App ──────────────────────────────────────────────────────────


app = FastAPI(
    title=settings.APP_NAME,
    version=settings.APP_VERSION,
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── Routers ──────────────────────────────────────────────────────

app.include_router(auth_router)
app.include_router(upload_router)
app.include_router(predict_router)
app.include_router(patient_router)
app.include_router(report_router)


# ── System Endpoints ─────────────────────────────────────────────


@app.get("/", tags=["System"])
def root():
    """Root endpoint — API info."""
    return {
        "message": f"Welcome to {settings.APP_NAME}",
        "version": settings.APP_VERSION,
        "docs": "/docs",
    }


@app.get("/health", tags=["System"])
def health_check():
    """Basic health check — confirms the server is up."""
    return {
        "status": "ok",
        "app": settings.APP_NAME,
        "version": settings.APP_VERSION,
    }


@app.get("/health/db", tags=["System"])
def db_health_check():
    """Database health check — pings MongoDB with transient retry and returns connection status."""
    result = ping_db_resilient()
    if not result["connected"]:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=result,
        )
    return result


@app.get("/health/db/full", tags=["System"])
def db_full_health_check():
    """Deep database diagnostic — checks ping latency, active collections, and write probe."""
    result = check_connection_health()
    if not result.get("ok"):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=result,
        )
    return result


@app.get("/health/stats", tags=["System"])
def db_stats():
    """Return document counts for all collections including AI medical reports."""
    try:
        return {
            "status": "ok",
            "collections": get_extended_collection_stats(),
        }
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"status": "error", "error": str(exc)},
        )


@app.get("/health/db/indexes", tags=["System"])
def db_indexes_status():
    """Return active MongoDB index key definitions across all collections."""
    from database import database as active_db

    try:
        indexes: dict[str, list[dict]] = {}
        for coll_name in get_extended_collection_stats(db=active_db).keys():
            coll_indexes = []
            for idx in active_db[coll_name].list_indexes():
                coll_indexes.append({
                    "name": idx.get("name"),
                    "key": list(idx.get("key", {}).items()),
                    "unique": bool(idx.get("unique", False)),
                })
            indexes[coll_name] = coll_indexes
        return {"status": "ok", "database": active_db.name, "indexes": indexes}
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"status": "error", "error": str(exc)},
        )
