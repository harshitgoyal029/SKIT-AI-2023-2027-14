"""test_full_db_and_search.py - Tests for Sprint 4 (Full Backend-DB Connection) and Sprint 5 (Faster Search Setup).

Covers:
  1. `save_medical_report`, `get_patient_report_history`, and `get_medical_report_by_id`
  2. `get_patient_full_record` aggregating all 5 patient collections with dual-ID resolution
  3. `/api/patients/{identifier}/full-record` REST endpoint
  4. `get_extended_collection_stats` (including `medical_reports`) and `/health/stats`
  5. `init_indexes(db=...)` creating all Sprint 4 & Sprint 5 fast-search indexes
  6. `fast_search_patients` (prefix vs substring mode, combined risk filter, pagination)
  7. `search_predictions_by_risk` cohort lookup & `/health/db/indexes` endpoint
"""

from datetime import datetime, timedelta, timezone

import mongomock
import pytest
from bson import ObjectId
from fastapi import FastAPI
from fastapi.testclient import TestClient

import main as main_module
from auth import get_current_user
from database import (
    fast_search_patients,
    get_db,
    get_extended_collection_stats,
    get_medical_report_by_id,
    get_patient_clinical_history,
    get_patient_ecg_history,
    get_patient_full_record,
    get_patient_report_history,
    init_indexes,
    save_medical_report,
    search_predictions_by_risk,
)
from patient_api import router as patient_router
from report_api import router as report_router


@pytest.fixture
def mock_mongo_db():
    return mongomock.MongoClient()["hridaya_rakshak_sprint4_5"]


@pytest.fixture
def patient_test_client(mock_mongo_db):
    app = FastAPI()
    app.include_router(patient_router)
    app.dependency_overrides[get_db] = lambda: mock_mongo_db
    return TestClient(app)


# =========================================================================
# 1. FULL BACKEND-DATABASE CONNECTION TESTS (SPRINT 4)
# =========================================================================

def test_medical_report_persistence_and_dual_id_history(mock_mongo_db):
    """Verify medical reports saved under _id or patientId are fetched together."""
    oid = ObjectId("676000000000000000000101")
    mock_mongo_db["patients"].insert_one({
        "_id": oid,
        "patientId": "CVD-RPT-101",
        "name": "Meera Nair",
        "age": 54,
        "gender": "Female",
    })

    r1_id, _ = save_medical_report(
        patient_id=str(oid),
        report_doc={
            "audience": "patient",
            "generation_source": "fallback",
            "model_used": "rule_based_fallback",
            "report": {"report_title": "Patient Summary"},
            "risk_score": 0.42,
            "risk_level": "Moderate Risk",
            "created_at": datetime(2026, 12, 10, tzinfo=timezone.utc),
        },
        db=mock_mongo_db,
    )
    r2_id, _ = save_medical_report(
        patient_id="CVD-RPT-101",
        report_doc={
            "audience": "clinician",
            "generation_source": "gemini",
            "model_used": "gemini-4-hydrogen",
            "report": {"report_title": "Clinician Cardiology Brief"},
            "risk_score": 0.78,
            "risk_level": "High Risk",
            "created_at": datetime(2026, 12, 16, tzinfo=timezone.utc),
        },
        db=mock_mongo_db,
    )

    assert r1_id is not None and r2_id is not None

    history = get_patient_report_history("CVD-RPT-101", db=mock_mongo_db)
    assert len(history) == 2
    assert history[0]["report_id"] == r2_id  # Newest first
    assert history[0]["report"]["report_title"] == "Clinician Cardiology Brief"

    single = get_medical_report_by_id(r1_id, db=mock_mongo_db)
    assert single is not None
    assert single["audience"] == "patient"


def test_patient_full_record_aggregation_and_api_endpoint(patient_test_client, mock_mongo_db):
    """Verify get_patient_full_record and GET /api/patients/{id}/full-record unify all 5 collections."""
    oid = ObjectId("676000000000000000000202")
    mock_mongo_db["patients"].insert_one({
        "_id": oid,
        "patientId": "CVD-FULL-202",
        "name": "Vikram Rao",
        "age": 63,
        "gender": "Male",
        "riskLevel": "High Risk",
    })
    mock_mongo_db["clinical_records"].insert_one({
        "patient_id": str(oid),
        "resting_bp": 158,
        "cholesterol": 255,
        "recorded_at": datetime(2026, 12, 15, tzinfo=timezone.utc),
    })
    mock_mongo_db["ecg_recordings"].insert_one({
        "patient_id": "CVD-FULL-202",
        "original_name": "lead12.csv",
        "stored_name": "uuid-lead12.csv",
        "size_bytes": 4096,
        "uploaded_at": datetime(2026, 12, 15, tzinfo=timezone.utc),
    })
    mock_mongo_db["prediction_results"].insert_one({
        "patient_id": str(oid),
        "model_name": "multimodal_fusion",
        "risk_score": 0.81,
        "risk_level": "High Risk",
        "created_at": datetime(2026, 12, 16, tzinfo=timezone.utc),
    })
    save_medical_report(
        patient_id="CVD-FULL-202",
        report_doc={
            "audience": "clinician",
            "generation_source": "gemini",
            "model_used": "gemini-4-hydrogen",
            "report": {"report_title": "Synthesis"},
        },
        db=mock_mongo_db,
    )

    assert len(get_patient_clinical_history("CVD-FULL-202", db=mock_mongo_db)) == 1
    assert len(get_patient_ecg_history("CVD-FULL-202", db=mock_mongo_db)) == 1

    unified = get_patient_full_record("CVD-FULL-202", db=mock_mongo_db)
    assert unified is not None
    assert unified["counts"] == {
        "clinical_records": 1,
        "ecg_recordings": 1,
        "prediction_results": 1,
        "medical_reports": 1,
    }

    resp = patient_test_client.get("/api/patients/CVD-FULL-202/full-record")
    assert resp.status_code == 200
    body = resp.json()
    assert body["patient"]["name"] == "Vikram Rao"
    assert body["counts"]["medical_reports"] == 1
    assert body["clinical_records"][0]["resting_bp"] == 158


def test_get_report_by_id_accepts_patient_variant_id(mock_mongo_db):
    """Patients can view reports stored against either their _id or mapped patientId."""
    user_oid = ObjectId("676000000000000000000303")
    rep_id, _ = save_medical_report(
        patient_id=str(user_oid),
        report_doc={
            "audience": "patient",
            "generation_source": "fallback",
            "model_used": "rule_based_fallback",
            "report": {"report_title": "My Heart Report"},
        },
        db=mock_mongo_db,
    )

    app = FastAPI()
    app.include_router(report_router)
    app.dependency_overrides[get_db] = lambda: mock_mongo_db
    app.dependency_overrides[get_current_user] = lambda: {"_id": user_oid, "role": "patient"}
    client = TestClient(app)

    r = client.get(f"/api/reports/{rep_id}")
    assert r.status_code == 200
    assert r.json()["report_id"] == rep_id


def test_extended_collection_stats_includes_medical_reports(mock_mongo_db):
    mock_mongo_db["medical_reports"].insert_one({"patient_id": "P-1"})
    stats = get_extended_collection_stats(db=mock_mongo_db)
    assert "medical_reports" in stats
    assert stats["medical_reports"] == 1


# =========================================================================
# 2. FASTER SEARCH SETUP & INDEXING TESTS (SPRINT 5)
# =========================================================================

def test_init_indexes_creates_sprint5_fast_search_indexes(mock_mongo_db):
    """Verify init_indexes creates compound search indexes on patients, predictions, and reports."""
    created = init_indexes(db=mock_mongo_db)
    assert "patients" in created
    assert "medical_reports" in created

    patient_idx_keys = [tuple(idx["key"].items()) for idx in mock_mongo_db["patients"].list_indexes()]
    assert (("patientId", 1),) in patient_idx_keys
    assert (("name", 1),) in patient_idx_keys
    assert (("riskLevel", 1), ("createdAt", -1)) in patient_idx_keys
    assert (("risk_level", 1), ("createdAt", -1)) in patient_idx_keys

    report_idx_keys = [tuple(idx["key"].items()) for idx in mock_mongo_db["medical_reports"].list_indexes()]
    assert (("patient_id", 1), ("created_at", -1)) in report_idx_keys
    assert (("risk_level", 1),) in report_idx_keys

    pred_idx_keys = [tuple(idx["key"].items()) for idx in mock_mongo_db["prediction_results"].list_indexes()]
    assert (("risk_level", 1), ("created_at", -1)) in pred_idx_keys


def test_fast_search_patients_prefix_and_compound_filter(patient_test_client, mock_mongo_db):
    """Verify prefix_match uses anchored lookup while preserving combined risk_level sorting."""
    init_indexes(db=mock_mongo_db)
    now = datetime(2026, 12, 17, tzinfo=timezone.utc)
    mock_mongo_db["patients"].insert_many([
        {"patientId": "CVD-101", "name": "Rohan Kapoor", "age": 50, "gender": "Male", "riskLevel": "High Risk", "createdAt": now - timedelta(days=2)},
        {"patientId": "NEW-CVD-202", "name": "Karan Mehta", "age": 46, "gender": "Male", "riskLevel": "High Risk", "createdAt": now - timedelta(days=1)},
        {"patientId": "CVD-103", "name": "Sneha Verma", "age": 34, "gender": "Female", "riskLevel": "Low Risk", "createdAt": now},
    ])

    # Prefix search for "CVD-" matches CVD-101 and CVD-103, excludes NEW-CVD-202
    total, docs = fast_search_patients(search="CVD-", prefix_match=True, db=mock_mongo_db)
    assert total == 2
    assert [d["patientId"] for d in docs] == ["CVD-103", "CVD-101"]

    # Combined prefix search + risk_level filter via HTTP endpoint
    resp = patient_test_client.get(
        "/api/patients",
        params={"search": "CVD-", "risk_level": "High Risk", "prefix_match": "true"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] == 1
    assert data["patients"][0]["patientId"] == "CVD-101"


def test_search_predictions_by_risk_uses_indexed_sort(mock_mongo_db):
    """Verify risk-level cohort search returns newest matching predictions first."""
    init_indexes(db=mock_mongo_db)
    mock_mongo_db["prediction_results"].insert_many([
        {"patient_id": "P-1", "model_name": "clinical_dnn", "risk_level": "High Risk", "risk_score": 0.72, "created_at": datetime(2026, 12, 10, tzinfo=timezone.utc)},
        {"patient_id": "P-2", "model_name": "clinical_dnn", "risk_level": "High Risk", "risk_score": 0.89, "created_at": datetime(2026, 12, 17, tzinfo=timezone.utc)},
        {"patient_id": "P-3", "model_name": "clinical_dnn", "risk_level": "Low Risk", "risk_score": 0.12, "created_at": datetime(2026, 12, 17, tzinfo=timezone.utc)},
    ])

    results = search_predictions_by_risk("High Risk", model_name="clinical_dnn", db=mock_mongo_db)
    assert len(results) == 2
    assert results[0]["patient_id"] == "P-2"


def test_health_db_indexes_endpoint(monkeypatch, mock_mongo_db):
    """Verify GET /health/db/indexes reports active indexes across collections."""
    import database as db_module

    init_indexes(db=mock_mongo_db)
    monkeypatch.setattr(db_module, "database", mock_mongo_db)

    client = TestClient(main_module.app)
    res = client.get("/health/db/indexes")
    assert res.status_code == 200
    payload = res.json()
    assert payload["status"] == "ok"
    assert "patients" in payload["indexes"]
    assert "medical_reports" in payload["indexes"]
