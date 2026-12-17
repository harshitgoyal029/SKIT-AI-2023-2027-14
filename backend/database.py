import functools
import logging
import random
import time
from typing import Any, Callable, TypeVar

from pymongo import MongoClient
from pymongo.database import Database
from pymongo.errors import (
    AutoReconnect,
    ConfigurationError,
    ConnectionFailure,
    NetworkTimeout,
    ServerSelectionTimeoutError,
)

from config import settings

logger = logging.getLogger("hridaya_rakshak.database")

F = TypeVar("F", bound=Callable[..., Any])

RETRYABLE_EXCEPTIONS = (
    AutoReconnect,
    ConnectionFailure,
    ServerSelectionTimeoutError,
    NetworkTimeout,
)


def with_db_retry(
    max_retries: int = 3,
    base_delay: float = 0.25,
    backoff_factor: float = 2.0,
    exceptions: tuple = RETRYABLE_EXCEPTIONS,
) -> Callable[[F], F]:
    """Decorator to retry MongoDB operations upon transient network/server failures.

    Applies exponential backoff with random jitter to prevent thundering herd.
    """
    def decorator(func: F) -> F:
        @functools.wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            delay = base_delay
            last_err = None
            fn_name = getattr(func, "__name__", repr(func))
            for attempt in range(1, max_retries + 1):
                try:
                    return func(*args, **kwargs)
                except exceptions as exc:
                    last_err = exc
                    if attempt == max_retries:
                        logger.error(
                            "Database operation '%s' failed after %d attempts: %s",
                            fn_name,
                            attempt,
                            exc,
                        )
                        raise
                    jitter = random.uniform(0.8, 1.2)
                    sleep_time = delay * jitter
                    logger.warning(
                        "Transient DB error in '%s' (attempt %d/%d): %s. Retrying in %.2fs...",
                        fn_name,
                        attempt,
                        max_retries,
                        exc,
                        sleep_time,
                    )
                    time.sleep(sleep_time)
                    delay *= backoff_factor
            if last_err:
                raise last_err
        return wrapper  # type: ignore
    return decorator


def execute_with_retry(
    func: Callable[..., Any],
    *args: Any,
    max_retries: int = 3,
    base_delay: float = 0.25,
    **kwargs: Any,
) -> Any:
    """Execute a database callable with automatic retry on transient connection failures."""
    decorated = with_db_retry(max_retries=max_retries, base_delay=base_delay)(func)
    return decorated(*args, **kwargs)




import ssl

try:
    import certifi
    _ca_file = certifi.where()
except ImportError:
    _ca_file = None

_tls_context = ssl.create_default_context(cafile=_ca_file)
_tls_context.minimum_version = ssl.TLSVersion.TLSv1_2
_tls_context.check_hostname = True

client: MongoClient = MongoClient(
    settings.MONGODB_URI,
    serverSelectionTimeoutMS=5000,
    tls=True,
    tlsCAFile=_ca_file,
    connect=False,
)
database: Database = client[settings.MONGODB_DB_NAME]


def get_db() -> Database:
    """FastAPI dependency — returns the MongoDB database handle."""
    return database


def ping_db() -> dict:
    """Ping the MongoDB server and return connection status.

    Returns a dict with `connected` (bool), `database` name, and
    `latency_ms` on success or `error` message on failure.
    """
    import time

    try:
        start = time.perf_counter()
        client.admin.command("ping")
        latency = round((time.perf_counter() - start) * 1000, 2)
        return {
            "connected": True,
            "database": settings.MONGODB_DB_NAME,
            "latency_ms": latency,
        }
    except (ConfigurationError, ConnectionFailure, ServerSelectionTimeoutError) as exc:
        return {
            "connected": False,
            "database": settings.MONGODB_DB_NAME,
            "error": str(exc),
        }


def verify_connection() -> None:
    """Verify MongoDB is reachable. Called on startup — retries brief blips, fails on config errors."""
    try:
        execute_with_retry(
            lambda: client.admin.command("ping"),
            max_retries=2,
            base_delay=0.25,
        )
    except (ConfigurationError, ConnectionFailure, ServerSelectionTimeoutError) as exc:
        raise RuntimeError(
            f"Cannot connect to MongoDB at startup.\n"
            f"  URI: {settings.MONGODB_URI[:30]}...\n"
            f"  Error: {exc}\n"
            f"  → Check your .env file and network connection."
        ) from exc


def ping_db_resilient(max_retries: int = 2) -> dict:
    """Ping MongoDB with automatic retry on transient network glitch.

    Useful for healthcheck endpoints to prevent flapping during minor DNS/network blips.
    """
    def _ping():
        start = time.perf_counter()
        client.admin.command("ping")
        return round((time.perf_counter() - start) * 1000, 2)

    try:
        latency = execute_with_retry(_ping, max_retries=max_retries, base_delay=0.2)
        return {
            "connected": True,
            "database": settings.MONGODB_DB_NAME,
            "latency_ms": latency,
            "resilient": True,
        }
    except Exception as exc:
        return {
            "connected": False,
            "database": settings.MONGODB_DB_NAME,
            "error": str(exc),
            "resilient": True,
        }


def check_connection_health(db: Database | None = None) -> dict:
    """Run an end-to-end diagnostic check on the database connection and core collections.

    Returns overall status, latency, collection existence, and writable check.
    """
    target_db = db if db is not None else database
    active_client = getattr(target_db, "client", None) or client
    result = {
        "ok": False,
        "database": target_db.name,
        "collections": [],
        "latency_ms": None,
        "writable": False,
    }
    start = time.perf_counter()
    try:
        # Check command ping against the active database client
        active_client.admin.command("ping")
        result["latency_ms"] = round((time.perf_counter() - start) * 1000, 2)

        # Check collection listing
        colls = target_db.list_collection_names()
        result["collections"] = colls

        # Test dry write / read capability in temporary probe collection
        probe_coll = target_db["_connection_probe"]
        probe_id = probe_coll.insert_one({"probe": True, "ts": time.time()}).inserted_id
        probe_coll.delete_one({"_id": probe_id})
        result["writable"] = True
        result["ok"] = True
    except Exception as exc:
        result["error"] = str(exc)
        logger.warning("Connection healthcheck failed: %s", exc)

    return result



def init_indexes(db: Database | None = None) -> dict[str, list[str]]:
    """Create all indexes needed for correctness and Sprint 5 fast-search performance.

    Called once on application startup. Safe to call multiple times —
    MongoDB skips indexes that already exist.
    """
    target_db = db if db is not None else database
    created: dict[str, list[str]] = {}

    created["users"] = [
        target_db["users"].create_index("email", unique=True),
    ]
    created["patient_profiles"] = [
        target_db["patient_profiles"].create_index("user_id", unique=True),
    ]
    created["health_profiles"] = [
        target_db["health_profiles"].create_index("patient_id", unique=True),
    ]
    created["medical_documents"] = [
        target_db["medical_documents"].create_index("patient_id"),
        target_db["medical_documents"].create_index("stored_name", unique=True),
    ]
    created["clinical_records"] = [
        target_db["clinical_records"].create_index("patient_id"),
        target_db["clinical_records"].create_index([("patient_id", 1), ("recorded_at", -1)]),
        target_db["clinical_records"].create_index([("resting_bp", 1), ("cholesterol", 1)]),
    ]
    created["ecg_recordings"] = [
        target_db["ecg_recordings"].create_index("patient_id"),
        target_db["ecg_recordings"].create_index("stored_name", unique=True),
        target_db["ecg_recordings"].create_index([("patient_id", 1), ("uploaded_at", -1)]),
    ]
    created["prediction_results"] = [
        target_db["prediction_results"].create_index("patient_id"),
        target_db["prediction_results"].create_index([("patient_id", 1), ("created_at", -1)]),
        target_db["prediction_results"].create_index([("model_name", 1), ("created_at", -1)]),
        target_db["prediction_results"].create_index([("risk_level", 1), ("created_at", -1)]),
        target_db["prediction_results"].create_index([("modality", 1), ("created_at", -1)]),
    ]
    created["patients"] = [
        target_db["patients"].create_index("patientId", unique=True),
        target_db["patients"].create_index([("createdAt", -1)]),
        target_db["patients"].create_index("riskLevel"),
        target_db["patients"].create_index("name"),
        target_db["patients"].create_index("email"),
        target_db["patients"].create_index([("riskLevel", 1), ("createdAt", -1)]),
        target_db["patients"].create_index([("risk_level", 1), ("createdAt", -1)]),
    ]
    try:
        text_idx = target_db["patients"].create_index(
            [("name", "text"), ("patientId", "text")],
            name="patients_text_search",
        )
        created["patients"].append(text_idx)
    except Exception:
        pass

    created["medical_reports"] = [
        target_db["medical_reports"].create_index("patient_id"),
        target_db["medical_reports"].create_index([("patient_id", 1), ("created_at", -1)]),
        target_db["medical_reports"].create_index("risk_level"),
        target_db["medical_reports"].create_index([("audience", 1), ("created_at", -1)]),
    ]
    return created


def get_collection_stats(db: Database | None = None) -> dict:
    """Return document counts for each collection (useful for dashboards)."""
    target_db = db if db is not None else database
    collections = [
        "users", "patients", "patient_profiles", "health_profiles",
        "medical_documents", "clinical_records", "ecg_recordings",
        "prediction_results",
    ]
    stats = {}
    for name in collections:
        try:
            stats[name] = target_db[name].count_documents({})
        except Exception:
            stats[name] = 0
    return stats


def get_extended_collection_stats(db: Database | None = None) -> dict[str, int]:
    """Return document counts across all 9 project collections including AI medical reports."""
    target_db = db if db is not None else database
    collections = [
        "users", "patients", "patient_profiles", "health_profiles",
        "medical_documents", "clinical_records", "ecg_recordings",
        "prediction_results", "medical_reports",
    ]
    stats: dict[str, int] = {}
    for name in collections:
        try:
            stats[name] = target_db[name].count_documents({})
        except Exception:
            stats[name] = 0
    return stats


def get_patient_clinical_history(
    patient_id: str,
    limit: int = 10,
    db: Database | None = None,
) -> list:
    """Return a patient's most recent clinical records, newest first.

    Uses the (patient_id, recorded_at) compound index created in
    init_indexes() and resolves dual _id / patientId variants.
    """
    target_db = db if db is not None else database
    variants = resolve_patient_id_variants(patient_id, db=target_db)
    pid_filter = variants[0] if len(variants) == 1 else {"$in": variants}
    cursor = (
        target_db["clinical_records"]
        .find({"patient_id": pid_filter})
        .sort("recorded_at", -1)
        .limit(limit)
    )
    return list(cursor)


def get_patient_ecg_history(
    patient_id: str,
    limit: int = 10,
    db: Database | None = None,
) -> list:
    """Return a patient's most recent ECG recordings, newest first.

    Uses the (patient_id, uploaded_at) compound index created in
    init_indexes() and resolves dual _id / patientId variants.
    """
    target_db = db if db is not None else database
    variants = resolve_patient_id_variants(patient_id, db=target_db)
    pid_filter = variants[0] if len(variants) == 1 else {"$in": variants}
    cursor = (
        target_db["ecg_recordings"]
        .find({"patient_id": pid_filter})
        .sort("uploaded_at", -1)
        .limit(limit)
    )
    return list(cursor)


def get_patient_by_identifier(identifier: str, db: Database | None = None) -> dict | None:
    """Find a patient document by MongoDB _id (if valid ObjectId) or by clinical patientId."""
    from bson import ObjectId
    target_db = db if db is not None else database
    doc = None
    if ObjectId.is_valid(identifier):
        try:
            doc = target_db["patients"].find_one({"_id": ObjectId(identifier)})
        except Exception:
            doc = None
    if not doc:
        try:
            doc = target_db["patients"].find_one({"patientId": identifier})
        except Exception:
            doc = None
    return doc


def resolve_patient_id_variants(
    identifier_or_doc: str | dict,
    db: Database | None = None,
) -> list[str]:
    """Return all unique string identifiers (_id and institutional patientId) for a patient.

    Resolves the dual-ID mismatch where some collections store MongoDB ObjectId strings
    while others reference the human-readable `patientId` (e.g. 'CVD-101').
    """
    target_db = db if db is not None else database
    variants: list[str] = []

    def _add(val: Any) -> None:
        if val is not None:
            s = str(val).strip()
            if s and s not in variants:
                variants.append(s)

    if isinstance(identifier_or_doc, dict):
        _add(identifier_or_doc.get("_id"))
        _add(identifier_or_doc.get("patientId"))
        _add(identifier_or_doc.get("id"))
        return variants

    _add(identifier_or_doc)
    doc = get_patient_by_identifier(str(identifier_or_doc), db=target_db)
    if doc:
        _add(doc.get("_id"))
        _add(doc.get("patientId"))
    return variants


def cascade_delete_patient_records(
    patient: dict,
    db: Database | None = None,
) -> dict[str, int]:
    """Delete a patient and cascade-remove all linked child documents to prevent orphans.

    Matches both MongoDB string `_id` and institutional `patientId` across
    `prediction_results`, `clinical_records`, `ecg_recordings`, and `medical_documents`.
    """
    target_db = db if db is not None else database
    variants = resolve_patient_id_variants(patient, db=target_db)

    deleted_counts: dict[str, int] = {"patients": 0}
    if "_id" in patient:
        res = target_db["patients"].delete_one({"_id": patient["_id"]})
        deleted_counts["patients"] = getattr(res, "deleted_count", 0) or 0
    elif patient.get("patientId"):
        res = target_db["patients"].delete_one({"patientId": patient["patientId"]})
        deleted_counts["patients"] = getattr(res, "deleted_count", 0) or 0

    child_collections = (
        "prediction_results",
        "clinical_records",
        "ecg_recordings",
        "medical_documents",
        "medical_reports",
    )
    if not variants:
        for col in child_collections:
            deleted_counts[col] = 0
        return deleted_counts

    child_filter = (
        {"patient_id": variants[0]}
        if len(variants) == 1
        else {"patient_id": {"$in": variants}}
    )
    for col in child_collections:
        res = target_db[col].delete_many(child_filter)
        count = getattr(res, "deleted_count", 0)
        deleted_counts[col] = count if isinstance(count, int) else 0

    return deleted_counts


def get_patient_prediction_history(patient_id: str, limit: int = 10, db: Database | None = None) -> list:
    """Return a patient's most recent AI prediction results, newest first.

    Uses the (patient_id, created_at) compound index created in init_indexes() and
    resolves both MongoDB _id strings and institutional patientId values.
    """
    target_db = db if db is not None else database
    variants = resolve_patient_id_variants(patient_id, db=target_db)
    pid_filter = variants[0] if len(variants) == 1 else {"$in": variants}
    cursor = (
        target_db["prediction_results"]
        .find({"patient_id": pid_filter})
        .sort("created_at", -1)
        .limit(limit)
    )
    return list(cursor)


def get_training_cohort(db: Database | None = None, limit: int = 1000) -> list[dict]:
    """Retrieve verified clinical patient records structured for model training.

    Sprint 3 (Help Organize Training): Filters records with valid cardiovascular
    vitals and projects only the necessary fields for feature extraction.
    """
    target_db = db if db is not None else database
    query = {
        "age": {"$gte": 18, "$lte": 100},
        "resting_bp": {"$gte": 50, "$lte": 250},
        "cholesterol": {"$gte": 50, "$lte": 600},
    }
    cursor = target_db["clinical_records"].find(query).limit(limit)
    return list(cursor)


def get_multimodal_training_pairs(db: Database | None = None, limit: int = 500) -> list[dict]:
    """Retrieve matched pairs of clinical records and 12-lead ECG metadata.

    Sprint 3 (Help Organize Training): Enables Deepak's multimodal fusion model
    to train on synchronized clinical and ECG signal pairs.
    """
    target_db = db if db is not None else database
    clinical_col = target_db["clinical_records"]
    ecg_col = target_db["ecg_recordings"]

    pairs = []
    cursor = clinical_col.find().limit(limit)
    for cr in cursor:
        patient_id = cr.get("patient_id")
        if not patient_id:
            continue
        ecg = ecg_col.find_one({
            "patient_id": patient_id,
            "processing_status": {"$in": ["uploaded", "processed", "sample", "training_ready"]},
        })
        if ecg:
            pairs.append({
                "patient_id": patient_id,
                "clinical_record": cr,
                "ecg_recording": ecg,
            })
    return pairs



def save_prediction_explanation(
    patient_id: str,
    prediction_data: dict,
    db: Database | None = None
) -> dict:
    """Save an explainable AI prediction record with SHAP/LIME feature attributions.

    Sprint 3 (SHAP storage setup): Persists local feature contributions, waterfall
    data, and model confidence scores in MongoDB for instant dashboard visualization.
    """
    from datetime import datetime, timezone
    target_db = db if db is not None else database

    doc = {
        "patient_id": patient_id,
        "model_name": prediction_data.get("model_name", "multimodal_fusion"),
        "model_version": prediction_data.get("model_version", "1.0.0"),
        "modality": prediction_data.get("modality", "clinical"),
        "risk_score": float(prediction_data.get("risk_score", 0.0)),
        "risk_level": prediction_data.get("risk_level"),
        "predicted_label": prediction_data.get("predicted_label", "low_risk"),
        "confidence_score": prediction_data.get("confidence_score"),
        "base_value": prediction_data.get("base_value"),
        "explanation_method": prediction_data.get("explanation_method"),
        "expected_value": prediction_data.get("expected_value"),
        "shap_values": prediction_data.get("shap_values", {}),
        "lime_values": prediction_data.get("lime_values", {}),
        "feature_contributions": prediction_data.get("feature_contributions", []),
        "top_contributing_features": prediction_data.get("top_contributing_features", []),
        "waterfall_points": prediction_data.get("waterfall_points", []),
        "created_at": datetime.now(timezone.utc),
    }

    result = target_db["prediction_results"].insert_one(doc)
    doc["_id"] = result.inserted_id
    return doc


def get_patient_latest_explanation(
    patient_id: str,
    model_name: str | None = None,
    db: Database | None = None
) -> dict | None:
    """Retrieve the most recent SHAP explainability report for a patient.

    Resolves both MongoDB `_id` strings and institutional `patientId` values so
    dashboard explainability lookups succeed regardless of which ID saved the record.
    """
    target_db = db if db is not None else database
    variants = resolve_patient_id_variants(patient_id, db=target_db)
    pid_filter = variants[0] if len(variants) == 1 else {"$in": variants}
    query: dict[str, Any] = {"patient_id": pid_filter}
    if model_name:
        query["model_name"] = model_name

    return target_db["prediction_results"].find_one(
        query,
        sort=[("created_at", -1)]
    )


def get_global_feature_importance(
    model_name: str = "multimodal_fusion",
    limit: int = 10,
    db: Database | None = None
) -> list[dict]:
    """Aggregate feature attributions across predictions to return global SHAP feature importance."""
    target_db = db if db is not None else database
    records = list(target_db["prediction_results"].find(
        {"model_name": model_name, "shap_values": {"$exists": True, "$ne": {}}},
        {"shap_values": 1}
    ).limit(100))

    if not records:
        return []

    feature_sums = {}
    feature_counts = {}
    for r in records:
        shaps = r.get("shap_values") or {}
        for feat, val in shaps.items():
            feature_sums[feat] = feature_sums.get(feat, 0.0) + abs(float(val))
            feature_counts[feat] = feature_counts.get(feat, 0) + 1

    ranked = []
    for feat, total in feature_sums.items():
        count = feature_counts.get(feat, 1)
        mean_abs = round(total / count, 4)
        ranked.append({"feature": feat, "mean_abs_shap": mean_abs})

    ranked.sort(key=lambda x: x["mean_abs_shap"], reverse=True)
    for idx, item in enumerate(ranked[:limit], 1):
        item["importance_rank"] = idx

    return ranked[:limit]


def serialize_object_id(val: Any) -> Any:
    """Recursively convert BSON ObjectId and datetime to JSON-serializable primitives.

    Fixes FastAPI / Pydantic serialization errors when returning raw MongoDB documents.
    """
    from bson import ObjectId
    from datetime import datetime, date

    if isinstance(val, ObjectId):
        return str(val)
    elif isinstance(val, (datetime, date)):
        return val.isoformat()
    elif isinstance(val, dict):
        return {k: serialize_object_id(v) for k, v in val.items()}
    elif isinstance(val, (list, tuple, set)):
        return [serialize_object_id(item) for item in val]
    return val


def normalize_mongo_doc(
    doc: dict | None,
    id_field: str = "id",
    keep_raw_id: bool = False,
) -> dict | None:
    """Normalize a MongoDB document for API responses.

    Converts `_id` (ObjectId) to string `id` (or `id_field`), converts nested
    ObjectIds/datetimes to ISO strings, and optionally strips the leading underscore `_id`.
    """
    if doc is None:
        return None

    cleaned = serialize_object_id(doc)
    if "_id" in cleaned:
        raw_id_str = str(cleaned["_id"])
        if id_field:
            cleaned[id_field] = raw_id_str
        if not keep_raw_id and id_field != "_id":
            del cleaned["_id"]
    return cleaned


def normalize_mongo_cursor(
    cursor: Any,
    id_field: str = "id",
    keep_raw_id: bool = False,
) -> list[dict]:
    """Iterate and normalize all documents from a cursor or list."""
    return [
        normalize_mongo_doc(doc, id_field=id_field, keep_raw_id=keep_raw_id)
        for doc in cursor
        if doc is not None
    ]


def safe_find_one(
    collection_name: str,
    query: dict,
    projection: dict | None = None,
    normalize: bool = True,
    db: Database | None = None,
) -> dict | None:
    """Execute find_one with automatic retry on transient failure and optional doc normalization."""
    target_db = db if db is not None else database

    @with_db_retry(max_retries=3)
    def _run():
        return target_db[collection_name].find_one(query, projection)

    doc = _run()
    return normalize_mongo_doc(doc) if normalize else doc


def safe_find(
    collection_name: str,
    query: dict | None = None,
    projection: dict | None = None,
    limit: int = 0,
    sort: list | None = None,
    normalize: bool = True,
    db: Database | None = None,
) -> list[dict]:
    """Execute find with automatic retry and optional normalization."""
    target_db = db if db is not None else database
    q = query if query is not None else {}

    @with_db_retry(max_retries=3)
    def _run():
        cursor = target_db[collection_name].find(q, projection)
        if sort:
            cursor = cursor.sort(sort)
        if limit > 0:
            cursor = cursor.limit(limit)
        return list(cursor)

    docs = _run()
    return normalize_mongo_cursor(docs) if normalize else docs


# ── Sprint 4: Full Backend-Database Connection (AI Reports & Unified Records) ──


def save_medical_report(
    patient_id: str,
    report_doc: dict[str, Any],
    db: Database | None = None,
) -> tuple[str | None, str]:
    """Persist an AI-generated medical report to `medical_reports` with retry resilience.

    Returns `(report_id, created_at_iso)`.
    """
    from datetime import datetime, timezone

    target_db = db if db is not None else database
    created_at = report_doc.get("created_at") or datetime.now(timezone.utc)
    payload = dict(report_doc)
    payload["patient_id"] = patient_id
    payload["created_at"] = created_at

    @with_db_retry(max_retries=2, base_delay=0.15)
    def _insert():
        return target_db["medical_reports"].insert_one(payload)

    report_id: str | None = None
    try:
        res = _insert()
        report_id = str(res.inserted_id)
    except Exception as exc:
        logger.warning("Failed to persist medical report for '%s': %s", patient_id, exc)

    created_iso = (
        created_at.isoformat() if isinstance(created_at, datetime) else str(created_at)
    )
    return report_id, created_iso


def get_patient_report_history(
    patient_id: str,
    limit: int = 50,
    db: Database | None = None,
) -> list[dict[str, Any]]:
    """Retrieve stored AI medical reports for a patient using dual-ID resolution."""
    target_db = db if db is not None else database
    variants = resolve_patient_id_variants(patient_id, db=target_db)
    pid_filter = variants[0] if len(variants) == 1 else {"$in": variants}

    @with_db_retry(max_retries=2, base_delay=0.15)
    def _query():
        return list(
            target_db["medical_reports"]
            .find({"patient_id": pid_filter})
            .sort("created_at", -1)
            .limit(limit)
        )

    docs = _query()
    items: list[dict[str, Any]] = []
    for doc in docs:
        cleaned = serialize_object_id(doc)
        cleaned["report_id"] = cleaned.pop("_id", cleaned.get("report_id"))
        items.append(cleaned)
    return items


def get_medical_report_by_id(
    report_id: Any,
    db: Database | None = None,
) -> dict[str, Any] | None:
    """Fetch a single AI medical report document by MongoDB ObjectId."""
    from bson import ObjectId

    target_db = db if db is not None else database
    oid = ObjectId(report_id) if not isinstance(report_id, ObjectId) else report_id

    @with_db_retry(max_retries=2, base_delay=0.15)
    def _find():
        return target_db["medical_reports"].find_one({"_id": oid})

    return _find()


def get_patient_full_record(
    identifier: str,
    history_limit: int = 10,
    db: Database | None = None,
) -> dict[str, Any] | None:
    """Aggregate a patient's complete multi-modal record across all core MongoDB collections.

    Unifies:
      - `patients`: demographic & latest triage profile
      - `clinical_records`: chronological vital measurements
      - `ecg_recordings`: 12-lead ECG metadata
      - `prediction_results`: ML predictions & SHAP/LIME attributions
      - `medical_reports`: AI-generated clinical/patient summaries
    """
    target_db = db if db is not None else database
    patient = get_patient_by_identifier(identifier, db=target_db)
    if not patient:
        return None

    pid = patient.get("patientId") or str(patient["_id"])
    clinical_records = get_patient_clinical_history(pid, limit=history_limit, db=target_db)
    ecg_recordings = get_patient_ecg_history(pid, limit=history_limit, db=target_db)
    predictions = get_patient_prediction_history(pid, limit=history_limit, db=target_db)
    reports = get_patient_report_history(pid, limit=history_limit, db=target_db)

    return {
        "patient": normalize_mongo_doc(patient, keep_raw_id=True),
        "patientId": pid,
        "clinical_records": normalize_mongo_cursor(clinical_records),
        "ecg_recordings": normalize_mongo_cursor(ecg_recordings),
        "prediction_results": normalize_mongo_cursor(predictions),
        "medical_reports": reports,
        "counts": {
            "clinical_records": len(clinical_records),
            "ecg_recordings": len(ecg_recordings),
            "prediction_results": len(predictions),
            "medical_reports": len(reports),
        },
    }


# ── Sprint 5: Faster Search Setup & Indexed Query Helpers ────────


def fast_search_patients(
    search: str | None = None,
    risk_level: str | None = None,
    limit: int = 50,
    skip: int = 0,
    prefix_match: bool = False,
    db: Database | None = None,
) -> tuple[int, list[dict[str, Any]]]:
    """Search and paginate patients using Sprint 5 compound/prefix indexes.

    When `prefix_match=True`, regex patterns are left-anchored (`^...`) so
    MongoDB B-tree indexes on `name` and `patientId` can execute index range scans.
    """
    import re

    target_db = db if db is not None else database
    conditions: list[dict[str, Any]] = []

    if search and search.strip():
        safe_search = re.escape(search.strip())
        pattern = f"^{safe_search}" if prefix_match else safe_search
        conditions.append({
            "$or": [
                {"name": {"$regex": pattern, "$options": "i"}},
                {"patientId": {"$regex": pattern, "$options": "i"}},
            ]
        })

    if risk_level and risk_level.strip():
        rl = risk_level.strip()
        conditions.append({
            "$or": [
                {"riskLevel": rl},
                {"risk_level": rl},
            ]
        })

    if len(conditions) == 1:
        query: dict[str, Any] = conditions[0]
    elif len(conditions) > 1:
        query = {"$and": conditions}
    else:
        query = {}

    total = target_db["patients"].count_documents(query)
    cursor = (
        target_db["patients"]
        .find(query)
        .sort("createdAt", -1)
        .skip(skip)
        .limit(limit)
    )
    return total, list(cursor)


def search_predictions_by_risk(
    risk_level: str,
    model_name: str | None = None,
    limit: int = 50,
    db: Database | None = None,
) -> list[dict[str, Any]]:
    """Retrieve predictions filtered by risk_level using Sprint 5 `(risk_level, created_at)` index."""
    target_db = db if db is not None else database
    query: dict[str, Any] = {"risk_level": risk_level}
    if model_name:
        query["model_name"] = model_name

    cursor = (
        target_db["prediction_results"]
        .find(query)
        .sort("created_at", -1)
        .limit(limit)
    )
    return normalize_mongo_cursor(list(cursor))



