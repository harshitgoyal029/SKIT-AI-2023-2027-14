"""test_db_integration_fixes.py - Automated tests for Week 2 Sprint 4 database bug fixes.

Covers real integration bugs resolved while testing the database:
  1. Combined `search` + `risk_level` filtering in list_patients (previous $or overwrite bug)
  2. Regex-special characters inside `search` query without crashing MongoDB
  3. DuplicateKeyError handling on concurrent patient registration (409 instead of 500)
  4. Full cascade deletion across prediction_results, clinical_records, ecg_recordings,
     and medical_documents for both `_id` and `patientId` keys (eliminating orphans)
  5. Dual-ID lookup in `get_patient_latest_explanation` and `get_patient_prediction_history`
  6. Healthcheck diagnostics (`/health/db`, `/health/db/full`) and `check_connection_health` active client fix
"""

from datetime import datetime, timezone
from unittest.mock import MagicMock

import mongomock
import pytest
from bson import ObjectId
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pymongo.errors import DuplicateKeyError

import database as db_module
import main as main_module
from database import (
    cascade_delete_patient_records,
    check_connection_health,
    get_db,
    get_patient_latest_explanation,
    get_patient_prediction_history,
    resolve_patient_id_variants,
)
from patient_api import get_patient_explainability, router as patient_router


@pytest.fixture
def live_mock_db():
    client = mongomock.MongoClient()
    return client["cardioxai_integration_test"]


@pytest.fixture
def api_client(live_mock_db):
    test_app = FastAPI()
    test_app.include_router(patient_router)
    test_app.dependency_overrides[get_db] = lambda: live_mock_db
    return TestClient(test_app)


# =========================================================================
# 1. LIST PATIENTS FILTER OVERWRITE & REGEX SAFETY
# =========================================================================

def test_list_patients_combined_search_and_risk_level_filters(api_client, live_mock_db):
    """Ensure passing both `search` and `risk_level` narrows results using $and instead of dropping `search`."""
    live_mock_db["patients"].insert_many([
        {
            "patientId": "CVD-H1",
            "name": "Aarav Sharma",
            "age": 55,
            "gender": "Male",
            "riskLevel": "High Risk",
            "risk_level": "High Risk",
            "createdAt": datetime(2026, 12, 1, tzinfo=timezone.utc),
        },
        {
            "patientId": "CVD-H2",
            "name": "Priya Verma",
            "age": 60,
            "gender": "Female",
            "riskLevel": "High Risk",
            "risk_level": "High Risk",
            "createdAt": datetime(2026, 12, 2, tzinfo=timezone.utc),
        },
        {
            "patientId": "CVD-L1",
            "name": "Aarav Patel",
            "age": 30,
            "gender": "Male",
            "riskLevel": "Low Risk",
            "risk_level": "Low Risk",
            "createdAt": datetime(2026, 12, 3, tzinfo=timezone.utc),
        },
    ])

    # Searching "Aarav" + "High Risk" must only match Aarav Sharma (not Priya Verma or Aarav Patel)
    res = api_client.get("/api/patients", params={"search": "Aarav", "risk_level": "High Risk"})
    assert res.status_code == 200
    data = res.json()
    assert data["total"] == 1
    assert len(data["patients"]) == 1
    assert data["patients"][0]["patientId"] == "CVD-H1"


def test_list_patients_escapes_regex_special_characters(api_client, live_mock_db):
    """Ensure special regex characters in search query (e.g. parentheses/brackets) do not crash MongoDB."""
    live_mock_db["patients"].insert_one({
        "patientId": "CVD-(TEST)-[1]",
        "name": "Patient (Unit) [1]",
        "age": 48,
        "gender": "Male",
        "riskLevel": "Moderate Risk",
        "createdAt": datetime(2026, 12, 3, tzinfo=timezone.utc),
    })

    res = api_client.get("/api/patients", params={"search": "(Unit) ["})
    assert res.status_code == 200
    data = res.json()
    assert data["total"] == 1
    assert data["patients"][0]["patientId"] == "CVD-(TEST)-[1]"


def test_create_patient_handles_concurrent_duplicate_key_error():
    """Verify DuplicateKeyError raised by unique index race returns HTTP 409 instead of 500."""
    race_db = MagicMock()
    race_db["patients"].find_one.return_value = None  # Pre-check passes
    race_db["patients"].insert_one.side_effect = DuplicateKeyError("E11000 duplicate key error")

    test_app = FastAPI()
    test_app.include_router(patient_router)
    test_app.dependency_overrides[get_db] = lambda: race_db
    client = TestClient(test_app)

    res = client.post(
        "/api/patients",
        json={
            "patientId": "CVD-RACE-1",
            "name": "Race Condition",
            "age": 50,
            "gender": "Male",
            "autoAssess": False,
        },
    )
    assert res.status_code == 409
    assert "already exists" in res.json()["detail"]


# =========================================================================
# 2. CASCADE DELETE ORPHAN PREVENTION & DUAL-ID RESOLUTION
# =========================================================================

def test_cascade_delete_cleans_both_id_variants_across_collections(api_client, live_mock_db):
    """Deleting a patient must delete child records saved under BOTH str(_id) and patientId."""
    oid = ObjectId("674e00000000000000000101")
    patient_doc = {
        "_id": oid,
        "patientId": "CVD-CAS-101",
        "name": "Cascade Patient",
        "age": 58,
        "gender": "Male",
        "createdAt": datetime(2026, 12, 1, tzinfo=timezone.utc),
    }
    live_mock_db["patients"].insert_one(patient_doc)

    # Seed child records using mixed ID conventions
    live_mock_db["prediction_results"].insert_many([
        {"patient_id": str(oid), "risk_score": 0.4},
        {"patient_id": "CVD-CAS-101", "risk_score": 0.7},
        {"patient_id": "OTHER-PATIENT", "risk_score": 0.2},
    ])
    live_mock_db["clinical_records"].insert_many([
        {"patient_id": "CVD-CAS-101", "resting_bp": 140},
        {"patient_id": str(oid), "resting_bp": 142},
        {"patient_id": "OTHER-PATIENT", "resting_bp": 118},
    ])
    live_mock_db["ecg_recordings"].insert_one({"patient_id": str(oid), "original_name": "ecg.csv"})
    live_mock_db["medical_documents"].insert_one({"patient_id": "CVD-CAS-101", "stored_name": "doc.pdf"})

    res = api_client.delete("/api/patients/CVD-CAS-101")
    assert res.status_code == 200
    assert live_mock_db["patients"].count_documents({}) == 0
    # Only the unrelated OTHER-PATIENT child documents should remain
    assert live_mock_db["prediction_results"].count_documents({}) == 1
    assert live_mock_db["clinical_records"].count_documents({}) == 1
    assert live_mock_db["ecg_recordings"].count_documents({}) == 0
    assert live_mock_db["medical_documents"].count_documents({}) == 0


def test_dual_id_lookup_for_explainability_and_prediction_history(live_mock_db):
    """Explainability and history helpers find predictions stored under MongoDB _id when queried by patientId."""
    oid = ObjectId("674e00000000000000000202")
    live_mock_db["patients"].insert_one({
        "_id": oid,
        "patientId": "CVD-DUAL-202",
        "name": "Dual ID Patient",
        "age": 61,
        "gender": "Female",
        "risk_score": 0.68,
        "riskLevel": "High Risk",
    })
    # Stored via create_patient / predict_registered_patient using str(_id)
    live_mock_db["prediction_results"].insert_one({
        "patient_id": str(oid),
        "model_name": "clinical_dnn",
        "risk_score": 0.68,
        "base_value": 0.35,
        "shap_values": {"ap_hi": 0.21, "age_years": 0.12},
        "created_at": datetime.now(timezone.utc),
    })

    variants = resolve_patient_id_variants("CVD-DUAL-202", db=live_mock_db)
    assert "CVD-DUAL-202" in variants
    assert str(oid) in variants

    history = get_patient_prediction_history("CVD-DUAL-202", db=live_mock_db)
    assert len(history) == 1
    assert history[0]["risk_score"] == 0.68

    latest = get_patient_latest_explanation("CVD-DUAL-202", db=live_mock_db)
    assert latest is not None
    assert latest["shap_values"]["ap_hi"] == 0.21

    api_payload = get_patient_explainability("CVD-DUAL-202", db=live_mock_db)
    assert api_payload["patientId"] == "CVD-DUAL-202"
    assert len(api_payload["features"]) == 2


def test_check_connection_health_uses_target_db_client(live_mock_db):
    """Ensure check_connection_health pings the provided db.client instead of global Atlas client."""
    res = check_connection_health(db=live_mock_db)
    assert res["ok"] is True
    assert res["writable"] is True
    assert res["database"] == "cardioxai_integration_test"
    assert isinstance(res["latency_ms"], float)


def test_health_db_full_endpoint_uses_diagnostic(monkeypatch):
    """Verify /health/db and /health/db/full endpoints respond properly on healthy and failing DB."""
    monkeypatch.setattr(main_module, "ping_db_resilient", lambda: {"connected": True, "database": "cardioxai", "latency_ms": 12.4, "resilient": True})
    monkeypatch.setattr(main_module, "check_connection_health", lambda: {"ok": True, "database": "cardioxai", "collections": ["patients"], "latency_ms": 15.0, "writable": True})

    client = TestClient(main_module.app)
    r1 = client.get("/health/db")
    assert r1.status_code == 200
    assert r1.json()["resilient"] is True

    r2 = client.get("/health/db/full")
    assert r2.status_code == 200
    assert r2.json()["writable"] is True

    monkeypatch.setattr(main_module, "check_connection_health", lambda: {"ok": False, "database": "cardioxai", "error": "timeout"})
    r3 = client.get("/health/db/full")
    assert r3.status_code == 503
