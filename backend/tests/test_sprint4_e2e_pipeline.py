"""
Sprint 4 End-to-End Integration Tests:
  - Sprint 3 completion: Signed SHAP (Integrated Gradients) + Local Surrogate LIME explanations
  - Sprint 4(A): Gemini AI Medical Report Generation (`report_engine.py`, `report_api.py`)
  - Sprint 4(B): Full pipeline testing Clinical, ECG, Multimodal Fusion, SHAP/LIME, and Report APIs together
"""

import io
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import mongomock
import numpy as np
import pytest
from fastapi.testclient import TestClient

import main as main_module
import predict as predict_module
import report_engine
import upload as upload_module
from auth import get_current_user
from database import get_db
from ml_engine import clinical_model


def _make_ecg_csv_bytes(samples: int = 500, leads: int = 12, hr_bpm: float = 82.0) -> bytes:
    fs = 500
    t = np.arange(samples) / fs
    rr = 60.0 / hr_bpm
    sig = np.zeros((samples, leads), dtype=np.float32)
    for ch in range(leads):
        sig[:, ch] += 0.14 * np.sin(2 * np.pi * (1.0 / rr) * t + ch * 0.1)
    beat_len = int(rr * fs)
    for b in range(max(1, samples // beat_len)):
        idx = int((b + 0.5) * beat_len)
        if 5 <= idx < samples - 5:
            sig[idx - 4 : idx + 4, :] += 1.15
    buf = io.StringIO()
    for row in sig:
        buf.write(",".join(f"{v:.4f}" for v in row) + "\n")
    return buf.getvalue().encode("utf-8")


@pytest.fixture
def e2e_env(tmp_path, monkeypatch):
    """Full-app TestClient backed by mongomock + isolated uploads dir."""
    if not clinical_model.is_loaded:
        clinical_model.load()

    mock_client = mongomock.MongoClient()
    mock_db = mock_client["hridaya_rakshak_e2e"]

    monkeypatch.setattr(predict_module, "UPLOADS_DIR", tmp_path)
    monkeypatch.setattr(upload_module, "UPLOADS_DIR", tmp_path)
    monkeypatch.setattr(main_module, "ping_db_resilient", lambda: {"connected": True, "database": "hridaya_rakshak_e2e", "latency_ms": 2.1, "resilient": True})
    monkeypatch.setattr(main_module, "check_connection_health", lambda: {"ok": True, "database": "hridaya_rakshak_e2e", "collections": ["patients"], "latency_ms": 3.2, "writable": True})

    main_module.app.dependency_overrides[get_db] = lambda: mock_db
    client = TestClient(main_module.app)
    yield client, mock_db
    main_module.app.dependency_overrides.clear()


class TestShapAndLimeExplainability:
    def test_clinical_prediction_returns_shap_and_lime(self, e2e_env):
        client, mock_db = e2e_env
        # Register & login a patient
        reg = client.post(
            "/api/auth/register",
            json={
                "full_name": "E2E Patient",
                "email": "e2e_patient@example.com",
                "password": "Password123!",
                "role": "patient",
            },
        )
        assert reg.status_code == 201
        login = client.post(
            "/api/auth/login",
            json={"email": "e2e_patient@example.com", "password": "Password123!"},
        )
        assert login.status_code == 200
        token = login.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}

        # Run clinical prediction
        res = client.post(
            "/api/predict/clinical",
            headers=headers,
            json={
                "gender": 1,
                "height": 172.0,
                "weight": 88.0,
                "ap_hi": 158,
                "ap_lo": 96,
                "cholesterol": 3,
                "gluc": 2,
                "smoke": 1,
                "alco": 0,
                "active": 0,
                "age_years": 59.0,
            },
        )
        assert res.status_code == 200
        data = res.json()
        assert data["prediction_id"] is not None
        assert data["base_value"] is not None
        assert isinstance(data["shap_values"], dict)
        assert len(data["shap_values"]) == 16
        assert isinstance(data["lime_values"], dict)
        assert len(data["lime_values"]) == 16
        assert isinstance(data["lime_contributions"], list)
        assert len(data["lime_contributions"]) == 16

        # Verify persisted SHAP & LIME in MongoDB
        saved = mock_db["prediction_results"].find_one({"patient_id": login.json()["user"]["id"]})
        assert saved is not None
        assert len(saved["shap_values"]) == 16
        assert len(saved["lime_values"]) == 16

    def test_explain_endpoint_includes_shap_and_lime(self, e2e_env):
        client, _ = e2e_env
        res = client.post(
            "/api/predict/explain",
            json={
                "age": 63,
                "gender": "Male",
                "bloodPressure": "165/100",
                "cholesterol": 265,
                "smoking": "Yes",
                "diabetes": "Yes",
            },
        )
        assert res.status_code == 200
        body = res.json()
        assert isinstance(body["shap_values"], dict) and len(body["shap_values"]) == 16
        assert isinstance(body["lime_values"], dict) and len(body["lime_values"]) == 16
        assert len(body["lime_contributions"]) == 16
        assert "clinical_summary" in body


class TestGeminiReportAndFullPipeline:
    def test_report_health_endpoint(self, e2e_env):
        client, _ = e2e_env
        res = client.get("/api/reports/health")
        assert res.status_code == 200
        data = res.json()
        assert data["status"] == "ok"
        assert data["gemini_model"] == "gemini-4-hydrogen"
        assert data["fallback_available"] is True

    def test_gemini_live_interaction_path_with_mocked_sdk(self, e2e_env, monkeypatch):
        client, mock_db = e2e_env

        # Mock Gemini API key & Interactions API client
        monkeypatch.setattr(report_engine.settings, "GEMINI_API_KEY", "test-gemini-key")

        fake_report_payload = {
            "report_title": "Hridaya Rakshak AI — Cardiology Synthesis",
            "executive_summary": "Elevated cardiovascular risk driven by stage 2 hypertension and hypercholesterolemia.",
            "cardiovascular_risk_assessment": "High Risk (74.0%) across clinical and ECG modalities.",
            "key_risk_drivers": ["Systolic Blood Pressure (162 mmHg)", "Cholesterol (260 mg/dL)"],
            "ecg_interpretation": "Normal Sinus Rhythm at 82 BPM without acute ST elevation.",
            "clinical_recommendations": [
                "Initiate blood pressure monitoring and cardiology review.",
                "Repeat fasting lipid panel within 4 weeks.",
            ],
            "patient_friendly_summary": "Your blood pressure and cholesterol readings suggest you should review these numbers promptly with your doctor.",
            "disclaimer": "Clinical decision support only; not a standalone diagnosis.",
        }

        fake_interaction = SimpleNamespace(
            id="inter-test-123",
            output_text=json.dumps(fake_report_payload),
        )
        fake_client = MagicMock()
        fake_client.interactions.create.return_value = fake_interaction

        import google.genai as genai_mod
        monkeypatch.setattr(genai_mod, "Client", lambda api_key=None: fake_client)

        # Login as doctor
        doc_reg = client.post(
            "/api/auth/register",
            json={
                "full_name": "Dr. Test Clinician",
                "email": "dr_gemini@example.com",
                "password": "Password123!",
                "role": "doctor",
            },
        )
        assert doc_reg.status_code == 201
        doc_login = client.post(
            "/api/auth/login",
            json={"email": "dr_gemini@example.com", "password": "Password123!"},
        )
        headers = {"Authorization": f"Bearer {doc_login.json()['access_token']}"}

        # Register patient
        p_res = client.post(
            "/api/patients",
            json={
                "patientId": "HR-E2E-101",
                "name": "Meera Sharma",
                "age": 62,
                "gender": "Female",
                "bloodPressure": "162/98",
                "cholesterol": 260,
                "heartRate": 82,
                "smoking": "No",
                "diabetes": "Yes",
            },
        )
        assert p_res.status_code == 201

        # Generate report via Gemini Interactions API
        rep_res = client.post(
            "/api/reports/generate",
            headers=headers,
            json={
                "patient_id": "HR-E2E-101",
                "clinical_data": {
                    "age": 62,
                    "gender": "Female",
                    "bloodPressure": "162/98",
                    "cholesterol": 260,
                    "heartRate": 82,
                    "diabetes": "Yes",
                },
                "audience": "clinician",
            },
        )
        assert rep_res.status_code == 201
        rep_data = rep_res.json()
        assert rep_data["generation_source"] == "gemini"
        assert rep_data["model_used"] == "gemini-4-hydrogen"
        assert rep_data["interaction_id"] == "inter-test-123"
        assert rep_data["report"]["report_title"] == fake_report_payload["report_title"]
        assert rep_data["report_id"] is not None

        # Verify Interactions API was invoked with gemini-4-hydrogen
        call_kwargs = fake_client.interactions.create.call_args.kwargs
        assert call_kwargs["model"] == "gemini-4-hydrogen"

        # Fetch saved report by ID
        get_res = client.get(f"/api/reports/{rep_data['report_id']}", headers=headers)
        assert get_res.status_code == 200
        assert get_res.json()["report_id"] == rep_data["report_id"]

    def test_all_apis_together_e2e_clinical_ecg_fusion_shap_lime_report(self, e2e_env, monkeypatch):
        """Sprint 4 User Story 2: Execute Clinical, ECG, Multimodal Fusion, SHAP, LIME, and Report APIs together."""
        client, mock_db = e2e_env
        monkeypatch.setattr(report_engine.settings, "GEMINI_API_KEY", None)

        # 1. System & Engine Health Checks
        assert client.get("/health").status_code == 200
        assert client.get("/health/db/full").status_code == 200
        assert client.get("/api/predict/health").json()["ecg_engine_ready"] is True
        assert client.get("/api/reports/health").json()["fallback_available"] is True

        # 2. Register & authenticate clinician
        assert client.post(
            "/api/auth/register",
            json={
                "full_name": "Dr. Kanishk",
                "email": "kanishk_e2e@example.com",
                "password": "Password123!",
                "role": "doctor",
            },
        ).status_code == 201
        login_res = client.post(
            "/api/auth/login",
            json={"email": "kanishk_e2e@example.com", "password": "Password123!"},
        )
        assert login_res.status_code == 200
        headers = {"Authorization": f"Bearer {login_res.json()['access_token']}"}

        # 3. Register patient + run clinical assessment (SHAP + LIME)
        patient_res = client.post(
            "/api/patients",
            json={
                "patientId": "HR-FULL-01",
                "name": "Rajesh Verma",
                "age": 58,
                "gender": "Male",
                "bloodPressure": "154/94",
                "cholesterol": 245,
                "heartRate": 84,
                "smoking": "Yes",
                "diabetes": "No",
            },
        )
        assert patient_res.status_code == 201
        assert patient_res.json()["risk_score"] is not None

        assess_res = client.post("/api/patients/HR-FULL-01/assess")
        assert assess_res.status_code == 200
        assess_body = assess_res.json()
        assert len(assess_body["shap_values"]) == 16
        assert len(assess_body["lime_values"]) == 16

        # Query both SHAP and LIME explainability endpoints
        shap_view = client.get("/api/patients/HR-FULL-01/explainability?method=SHAP")
        lime_view = client.get("/api/patients/HR-FULL-01/explainability?method=LIME")
        assert shap_view.status_code == 200 and shap_view.json()["method"] == "SHAP"
        assert lime_view.status_code == 200 and lime_view.json()["method"] == "LIME"
        assert lime_view.json()["lime_available"] is True

        # 4. Upload ECG & run ECG prediction
        ecg_csv = _make_ecg_csv_bytes(samples=500, leads=12, hr_bpm=84.0)
        ecg_upload = client.post(
            "/api/predict/ecg/upload",
            headers=headers,
            files={"file": ("rajesh_ecg.csv", ecg_csv, "text/csv")},
            data={"sampling_rate_hz": 500, "lead_count": 12, "patient_id": "HR-FULL-01"},
        )
        assert ecg_upload.status_code == 201
        ecg_data = ecg_upload.json()
        ecg_rec_id = ecg_data["ecg_recording_id"]
        assert ecg_rec_id is not None

        # Retrieve cached ECG prediction by ID
        ecg_get = client.get(f"/api/predict/ecg/{ecg_rec_id}", headers=headers)
        assert ecg_get.status_code == 200

        # 5. Run Multimodal Fusion combining patient vitals + uploaded ECG recording
        fusion_res = client.post(
            "/api/predict/multimodal",
            headers=headers,
            json={
                "patient_id": "HR-FULL-01",
                "ecg_recording_id": ecg_rec_id,
                "clinical_data": {
                    "age": 58,
                    "gender": "Male",
                    "bloodPressure": "154/94",
                    "cholesterol": 245,
                    "heartRate": 84,
                    "smoking": "Yes",
                    "diabetes": "No",
                },
            },
        )
        assert fusion_res.status_code == 200
        fusion_data = fusion_res.json()
        assert fusion_data["model_name"] == "multimodal_fusion"
        assert 0.0 <= fusion_data["risk_score"] <= 1.0
        assert len(fusion_data["shap_values"]) > 0
        assert len(fusion_data["lime_values"]) == 16

        # 6. Autogenerate Medical Report combining Clinical + ECG + Multimodal + SHAP/LIME
        rep_res = client.post(
            "/api/reports/generate",
            headers=headers,
            json={
                "patient_id": "HR-FULL-01",
                "clinical_prediction": assess_body,
                "ecg_prediction": ecg_data,
                "multimodal_prediction": fusion_data,
                "audience": "clinician",
            },
        )
        assert rep_res.status_code == 201
        rep_body = rep_res.json()
        assert rep_body["generation_source"] == "deterministic_fallback"
        assert "Rajesh Verma" in rep_body["report"]["report_title"]
        assert len(rep_body["report"]["key_risk_drivers"]) > 0
        assert len(rep_body["report"]["clinical_recommendations"]) > 0
        assert mock_db["medical_reports"].count_documents({}) == 1

        # 6b. One-click registered-patient report endpoint + personal report history
        one_click = client.post("/api/reports/patient/HR-FULL-01?audience=patient")
        assert one_click.status_code == 201
        assert one_click.json()["patient_id"] == "HR-FULL-01"
        assert mock_db["medical_reports"].count_documents({}) == 2

        self_rep = client.post(
            "/api/reports/generate",
            headers=headers,
            json={
                "clinical_data": {
                    "age": 48,
                    "gender": "Female",
                    "bloodPressure": "124/80",
                    "cholesterol": 190,
                    "heartRate": 72,
                }
            },
        )
        assert self_rep.status_code == 201
        hist_res = client.get("/api/reports/history", headers=headers)
        assert hist_res.status_code == 200
        assert len(hist_res.json()) == 1

        # 6c. Clinician query overrides (?patient_id=...) on prediction history, latest ECG, and report history
        pred_hist = client.get("/api/predict/history?patient_id=HR-FULL-01", headers=headers)
        assert pred_hist.status_code == 200
        assert len(pred_hist.json()) >= 3  # clinical + ecg + multimodal

        latest_ecg = client.get("/api/predict/ecg/latest?patient_id=HR-FULL-01", headers=headers)
        assert latest_ecg.status_code == 200
        assert latest_ecg.json()["ecg_recording_id"] == ecg_rec_id

        patient_reports = client.get("/api/reports/history?patient_id=HR-FULL-01", headers=headers)
        assert patient_reports.status_code == 200
        assert len(patient_reports.json()) == 2

        # 6d. Graceful 422 validation on malformed ECG signal arrays and bad clinical types
        bad_ecg = client.post(
            "/api/predict/ecg",
            headers=headers,
            json={"signal_data": [[1.0, 2.0], [3.0]]},  # jagged rows
        )
        assert bad_ecg.status_code == 422

        bad_explain = client.post(
            "/api/predict/explain",
            json={"age": "not-a-number", "gender": "Male"},
        )
        assert bad_explain.status_code == 422

        # 7. Cascade delete patient cleans up predictions, ECGs, and medical reports
        del_res = client.delete("/api/patients/HR-FULL-01")
        assert del_res.status_code == 200
        assert mock_db["patients"].count_documents({}) == 0
        assert mock_db["ecg_recordings"].count_documents({}) == 0
        # Only the doctor's own self_rep remains; HR-FULL-01 reports were cascade-deleted
        assert mock_db["medical_reports"].count_documents({}) == 1
