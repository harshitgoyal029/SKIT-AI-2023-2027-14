"""
test_patient_explainability_api.py

Unit tests for the live patient SHAP explainability API endpoints.
Validates function responses, schema formats matching ShapChart.jsx, and error handling.
"""

import pytest
import mongomock
from fastapi import HTTPException
from patient_api import (
    _build_waterfall_points,
    assess_patient,
    get_patient_explainability,
    get_global_shap_importance_api,
)


@pytest.fixture
def mock_db():
    db = mongomock.MongoClient()["cardioxai_test"]

    # Seed mock patient
    db["patients"].insert_one({
        "patientId": "CVD-TEST-99",
        "name": "Ramesh Kumar",
        "age": 52,
        "gender": "Male",
        "risk_score": 0.72,
        "riskLevel": "High Risk",
        "feature_contributions": {
            "ap_hi": 0.24,
            "cholesterol_3": 0.16,
            "active": -0.06,
        },
        "top_contributing_features": ["ap_hi", "cholesterol_3"],
    })

    # Seed mock prediction result
    db["prediction_results"].insert_one({
        "patient_id": "CVD-TEST-99",
        "model_name": "multimodal_fusion",
        "risk_score": 0.72,
        "base_value": 0.35,
        "shap_values": {
            "ap_hi": 0.24,
            "cholesterol_3": 0.16,
            "active": -0.06,
        },
        "waterfall_points": [
            {"step": 0, "feature": "Baseline", "contribution": 0.35},
            {"step": 1, "feature": "ap_hi", "contribution": 0.24},
        ],
    })

    return db


class TestPatientExplainabilityApi:
    def test_waterfall_accumulates_signed_values_from_baseline(self):
        points = _build_waterfall_points(0.3, {"age": 0.1, "activity": -0.05})

        assert points == [
            {"step": 0, "feature": "Baseline", "contribution": 0.0, "running_score": 0.3},
            {"step": 1, "feature": "age", "contribution": 0.1, "running_score": 0.4},
            {"step": 2, "feature": "activity", "contribution": -0.05, "running_score": 0.35},
        ]

    def test_get_explainability_success(self, mock_db):
        data = get_patient_explainability("CVD-TEST-99", db=mock_db)

        assert data["patientId"] == "CVD-TEST-99"
        assert data["method"] == "SHAP"
        assert "features" in data
        assert len(data["features"]) == 3

        # Check ShapChart.jsx compatible format
        top_feat = data["features"][0]
        assert "feature" in top_feat
        assert "contribution" in top_feat
        assert "direction" in top_feat
        assert "signedValue" in top_feat
        assert top_feat["direction"] == "Positive impact"
        assert top_feat["signedValue"] > 0

    def test_get_explainability_not_found(self, mock_db):
        with pytest.raises(HTTPException) as exc_info:
            get_patient_explainability("NONEXISTENT-ID", db=mock_db)
        assert exc_info.value.status_code == 404

    def test_get_global_importance_api(self, mock_db):
        data = get_global_shap_importance_api("multimodal_fusion", limit=5, db=mock_db)

        assert "features" in data
        assert len(data["features"]) > 0
        assert data["features"][0]["importance_rank"] == 1
        assert data["model_name"] == "multimodal_fusion"

    def test_get_explainability_handles_list_feature_contributions_fallback(self, mock_db):
        """Regression test: list-formatted feature_contributions fallback must not crash .items()."""
        mock_db["patients"].insert_one({
            "patientId": "CVD-LIST-01",
            "name": "List Fallback Patient",
            "age": 55,
            "gender": "Female",
            "risk_score": 0.65,
            "riskLevel": "High Risk",
            "feature_contributions": [
                {"feature": "ap_hi", "importance": 32.5},
                {"feature": "age_years", "importance": 24.0},
            ],
            "top_contributing_features": ["ap_hi", "age_years"],
        })

        data = get_patient_explainability("CVD-LIST-01", db=mock_db)
        assert data["patientId"] == "CVD-LIST-01"
        assert len(data["features"]) == 2
        assert data["features"][0]["feature"] == "ap_hi"
        assert data["features"][0]["contribution"] == 32.5

    def test_assess_patient_persists_shap_values_dict(self, mock_db):
        """Regression test: assess_patient must normalize list feature_contributions into shap_values dict."""
        mock_db["patients"].insert_one({
            "patientId": "CVD-ASSESS-SHAP",
            "name": "Assess SHAP Patient",
            "age": 61,
            "gender": "Male",
            "bloodPressure": "152/94",
            "cholesterol": 250,
            "smoking": "Yes",
            "diabetes": "No",
        })

        res = assess_patient("CVD-ASSESS-SHAP", db=mock_db)
        assert res["patientId"] == "CVD-ASSESS-SHAP"
        assert isinstance(res["feature_contributions"], list)

        saved_pred = mock_db["prediction_results"].find_one({"patient_id": "CVD-ASSESS-SHAP"})
        assert saved_pred is not None
        assert isinstance(saved_pred["shap_values"], dict)
        assert len(saved_pred["shap_values"]) > 0
        assert len(saved_pred["waterfall_points"]) > 0

        exp = get_patient_explainability("CVD-ASSESS-SHAP", db=mock_db)
        assert len(exp["features"]) > 0
        assert len(exp["waterfall_points"]) > 0
