"""
Patient management router — registration, retrieval, updates, and automatic risk assessment.

Sprint 2(C): Full CRUD operations for clinical patients integrated with
the DNN prediction engine and MongoDB persistence.
"""

import logging
import re
from datetime import datetime, timezone
from typing import Any, List, Optional, Union

from bson import ObjectId
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, status
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from pymongo.database import Database
from pymongo.errors import DuplicateKeyError

from database import database as default_db, get_db, get_patient_by_identifier
from ml_engine import predict_patient
from models import Patient, PredictionResult, utcnow

logger = logging.getLogger("hridaya_rakshak.patient_api")

router = APIRouter(prefix="/api/patients", tags=["Patients"])


# ── Schemas ──────────────────────────────────────────────────────


class PatientCreate(BaseModel):
    """Input fields when registering a patient from the frontend form."""

    patientId: str = Field(min_length=1, max_length=50, description="Unique institutional patient identifier")
    name: str = Field(min_length=1, max_length=150, description="Full name of patient")
    age: int = Field(ge=1, le=120, description="Patient age in years")
    gender: str = Field(description="'Male' or 'Female'")
    phone: Optional[str] = Field(default="", max_length=30)
    email: Optional[str] = Field(default="", max_length=100)
    bloodPressure: Optional[str] = Field(default="120/80", description="Blood pressure in 'systolic/diastolic' format")
    cholesterol: Optional[Union[float, int, str]] = Field(default=None, description="Cholesterol level or mg/dL")
    heartRate: Optional[Union[float, int, str]] = Field(default=None, description="Resting heart rate in BPM")
    diabetes: Optional[str] = Field(default="No", description="'Yes' or 'No'")
    smoking: Optional[str] = Field(default="No", description="'Yes' or 'No'")
    familyHistory: Optional[str] = Field(default="No", description="'Yes' or 'No'")
    height: Optional[float] = Field(default=170.0, ge=50, le=250, description="Height in cm")
    weight: Optional[float] = Field(default=70.0, ge=20, le=300, description="Weight in kg")
    autoAssess: Optional[bool] = Field(default=True, description="Automatically calculate CVD risk on registration")


class PatientUpdate(BaseModel):
    """Fields that can be updated for an existing patient."""

    name: Optional[str] = Field(default=None, min_length=1, max_length=150)
    age: Optional[int] = Field(default=None, ge=1, le=120)
    gender: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[str] = None
    bloodPressure: Optional[str] = None
    cholesterol: Optional[Union[float, int, str]] = None
    heartRate: Optional[Union[float, int, str]] = None
    diabetes: Optional[str] = None
    smoking: Optional[str] = None
    familyHistory: Optional[str] = None
    height: Optional[float] = None
    weight: Optional[float] = None


class MessageResponse(BaseModel):
    message: str


# ── Helper functions ─────────────────────────────────────────────


def _contributions_to_shap_dict(contributions: Any) -> dict[str, float]:
    """Normalize feature contributions from either dict or list[dict] into {feature: float}."""
    if not contributions:
        return {}
    if isinstance(contributions, dict):
        result: dict[str, float] = {}
        for feat, val in contributions.items():
            try:
                result[str(feat)] = float(val)
            except (TypeError, ValueError):
                continue
        return result
    if isinstance(contributions, list):
        result = {}
        for item in contributions:
            if not isinstance(item, dict):
                continue
            feat = item.get("feature") or item.get("feature_name") or item.get("name")
            if not feat:
                continue
            raw_val = (
                item.get("shap_value")
                if item.get("shap_value") is not None
                else item.get("signedValue")
                if item.get("signedValue") is not None
                else item.get("importance")
                if item.get("importance") is not None
                else item.get("contribution", 0.0)
            )
            try:
                result[str(feat)] = float(raw_val)
            except (TypeError, ValueError):
                continue
        return result
    return {}


def _build_waterfall_points(base_value: float, contributions: dict[str, float]) -> list[dict]:
    """Build cumulative attribution steps from a baseline and signed feature values."""
    running_score = float(base_value)
    points = [{
        "step": 0,
        "feature": "Baseline",
        "contribution": 0.0,
        "running_score": round(running_score, 4),
    }]

    ranked = sorted(contributions.items(), key=lambda item: abs(item[1]), reverse=True)
    for index, (feature, contribution) in enumerate(ranked, start=1):
        running_score += contribution
        points.append({
            "step": index,
            "feature": feature,
            "contribution": round(contribution, 4),
            "running_score": round(running_score, 4),
        })

    return points


def _serialize_patient(doc: dict) -> dict:
    """Format a patient document for API consumers and frontend compatibility."""
    if not doc:
        return {}
    res = dict(doc)
    if "_id" in res:
        res["_id"] = str(res["_id"])
        res["id"] = res["_id"]
    if "createdAt" in res and isinstance(res["createdAt"], datetime):
        res["createdAt"] = res["createdAt"].isoformat()
    if "updatedAt" in res and isinstance(res["updatedAt"], datetime):
        res["updatedAt"] = res["updatedAt"].isoformat()
    return res


# ── Endpoints ────────────────────────────────────────────────────


@router.post("", status_code=status.HTTP_201_CREATED)
def create_patient(
    patient: PatientCreate,
    db: Database = Depends(get_db),
) -> dict:
    """Register a new patient and optionally run automatic cardiovascular risk assessment.

    When autoAssess is true (default), this endpoint leverages the clinical DNN
    model to estimate risk score, risk level ('Low Risk', 'Moderate Risk', 'High Risk'),
    and the top contributing XAI factors.
    """
    patient_id_clean = patient.patientId.strip()

    # Check for existing patient ID
    existing = db["patients"].find_one({"patientId": patient_id_clean})
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Patient ID '{patient_id_clean}' already exists in the system.",
        )

    patient_dict = patient.model_dump()
    patient_dict["patientId"] = patient_id_clean
    patient_dict["createdAt"] = utcnow()
    patient_dict["updatedAt"] = utcnow()

    # Calculate cardiovascular risk assessment
    assessment = None
    if patient.autoAssess:
        try:
            assessment = predict_patient(patient_dict)
            patient_dict["risk_score"] = assessment["risk_score"]
            patient_dict["riskLevel"] = assessment["risk_level"]
            patient_dict["risk_level"] = assessment["risk_level"]
            patient_dict["predicted_label"] = assessment["predicted_label"]
            patient_dict["top_contributing_features"] = assessment["top_contributing_features"]
            patient_dict["feature_contributions"] = assessment["feature_contributions"]
            patient_dict["explanation_method"] = assessment.get("explanation_method")
            patient_dict["explanations"] = assessment.get("explanations", [])
        except Exception as exc:
            # Prediction failure should not block patient creation
            patient_dict["risk_score"] = None
            patient_dict["riskLevel"] = "Pending"
            patient_dict["risk_level"] = "Pending"
            patient_dict["prediction_note"] = f"Assessment deferred: {exc}"

    # Insert into MongoDB (handle concurrent duplicate registration cleanly)
    try:
        insert_result = db["patients"].insert_one(patient_dict)
    except DuplicateKeyError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Patient ID '{patient_id_clean}' already exists in the system.",
        )
    patient_dict["_id"] = str(insert_result.inserted_id)
    patient_dict["id"] = patient_dict["_id"]

    # Also log prediction in prediction_results collection if assessment succeeded
    if assessment and assessment.get("risk_score") is not None:
        try:
            shap_dict = assessment.get("shap_values") or _contributions_to_shap_dict(
                assessment.get("feature_contributions")
            )
            lime_dict = assessment.get("lime_values") or {}
            pred_record = PredictionResult(
                patient_id=str(insert_result.inserted_id),
                model_name="clinical_dnn",
                model_version="1.0.0",
                risk_score=assessment["risk_score"],
                predicted_label=assessment["predicted_label"],
                shap_values=shap_dict or None,
                lime_values=lime_dict or None,
                explanation_method=assessment.get("explanation_method"),
                top_contributing_features=assessment.get("top_contributing_features", []),
            )
            pred_dict = pred_record.model_dump(by_alias=True, exclude={"id"})
            pred_dict["risk_level"] = assessment.get("risk_level")
            pred_dict["base_value"] = assessment.get("base_value")
            pred_dict["feature_contributions"] = assessment.get("feature_contributions", [])
            pred_dict["lime_contributions"] = assessment.get("lime_contributions", [])
            db["prediction_results"].insert_one(pred_dict)
        except Exception as exc:
            logger.warning("Failed to persist initial prediction for patient '%s': %s", patient_id_clean, exc)

    return _serialize_patient(patient_dict)


@router.get("")
def list_patients(
    search: Optional[str] = Query(default=None, description="Search by patient name or patientId"),
    risk_level: Optional[str] = Query(default=None, description="Filter by risk level (e.g. 'High Risk')"),
    limit: int = Query(default=50, ge=1, le=200),
    skip: int = Query(default=0, ge=0),
    db: Database = Depends(get_db),
) -> dict:
    """Retrieve all registered patients with optional filtering, search, and pagination."""
    conditions = []
    if search and search.strip():
        safe_search = re.escape(search.strip())
        conditions.append({
            "$or": [
                {"name": {"$regex": safe_search, "$options": "i"}},
                {"patientId": {"$regex": safe_search, "$options": "i"}},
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
        query = conditions[0]
    elif len(conditions) > 1:
        query = {"$and": conditions}
    else:
        query = {}

    total = db["patients"].count_documents(query)
    cursor = db["patients"].find(query).sort("createdAt", -1).skip(skip).limit(limit)
    patients = [_serialize_patient(doc) for doc in cursor]

    return {
        "total": total,
        "limit": limit,
        "skip": skip,
        "patients": patients,
    }


@router.get("/{identifier}")
def get_patient(
    identifier: str,
    db: Database = Depends(get_db),
) -> dict:
    """Fetch an individual patient by their MongoDB ObjectId or institutional patientId."""
    patient = get_patient_by_identifier(identifier, db=db)
    if not patient:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Patient '{identifier}' was not found.",
        )
    return _serialize_patient(patient)


@router.put("/{identifier}")
def update_patient(
    identifier: str,
    update_data: PatientUpdate,
    db: Database = Depends(get_db),
) -> dict:
    """Update patient vitals or demographics, and recalculate risk score if vitals changed."""
    patient = get_patient_by_identifier(identifier, db=db)
    if not patient:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Patient '{identifier}' was not found.",
        )

    updates = {k: v for k, v in update_data.model_dump().items() if v is not None}
    if not updates:
        return _serialize_patient(patient)

    updates["updatedAt"] = utcnow()
    merged = {**patient, **updates}

    # If key cardiovascular indicators changed, re-run risk assessment
    vitals_changed = any(
        k in updates for k in ("bloodPressure", "age", "cholesterol", "diabetes", "smoking", "gender", "height", "weight")
    )
    if vitals_changed:
        try:
            assessment = predict_patient(merged)
            updates["risk_score"] = assessment["risk_score"]
            updates["riskLevel"] = assessment["risk_level"]
            updates["risk_level"] = assessment["risk_level"]
            updates["predicted_label"] = assessment["predicted_label"]
            updates["top_contributing_features"] = assessment["top_contributing_features"]
            updates["feature_contributions"] = assessment["feature_contributions"]
            updates["explanations"] = assessment.get("explanations", [])
        except Exception:
            pass

    db["patients"].update_one({"_id": patient["_id"]}, {"$set": updates})
    updated_doc = db["patients"].find_one({"_id": patient["_id"]})
    return _serialize_patient(updated_doc)


@router.delete("/{identifier}", response_model=MessageResponse)
def delete_patient(
    identifier: str,
    db: Database = Depends(get_db),
) -> MessageResponse:
    """Delete a patient record and cascade-clean all linked predictions, vitals, and ECGs."""
    patient = get_patient_by_identifier(identifier, db=db)
    if not patient:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Patient '{identifier}' was not found.",
        )

    from database import cascade_delete_patient_records

    cascade_delete_patient_records(patient, db=db)
    return MessageResponse(message=f"Patient '{patient.get('patientId', identifier)}' deleted successfully.")


@router.post("/{identifier}/assess")
def assess_patient(
    identifier: str,
    db: Database = Depends(get_db),
) -> dict:
    """Manually trigger or refresh cardiovascular risk assessment for an existing patient."""
    patient = get_patient_by_identifier(identifier, db=db)
    if not patient:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Patient '{identifier}' was not found.",
        )

    assessment = predict_patient(patient)
    shap_dict = assessment.get("shap_values") or _contributions_to_shap_dict(
        assessment.get("feature_contributions")
    )
    lime_dict = assessment.get("lime_values") or {}
    base_value = float(assessment.get("base_value", 0.35))
    updates = {
        "risk_score": assessment["risk_score"],
        "riskLevel": assessment["risk_level"],
        "risk_level": assessment["risk_level"],
        "predicted_label": assessment["predicted_label"],
        "top_contributing_features": assessment["top_contributing_features"],
        "feature_contributions": assessment["feature_contributions"],
        "shap_values": shap_dict,
        "lime_values": lime_dict,
        "explanations": assessment.get("explanations", []),
        "updatedAt": utcnow(),
    }

    db["patients"].update_one({"_id": patient["_id"]}, {"$set": updates})

    # Save to prediction_results with granular SHAP and LIME attributions
    try:
        from database import save_prediction_explanation
        waterfall_list = _build_waterfall_points(base_value, shap_dict)
        pred_data = {
            "model_name": "clinical_dnn",
            "model_version": "1.0.0",
            "modality": "clinical",
            "risk_score": assessment["risk_score"],
            "risk_level": assessment["risk_level"],
            "predicted_label": assessment["predicted_label"],
            "confidence_score": 0.88,
            "base_value": base_value,
            "explanation_method": assessment.get("explanation_method"),
            "shap_values": shap_dict,
            "lime_values": lime_dict,
            "feature_contributions": assessment.get("feature_contributions", []),
            "top_contributing_features": assessment.get("top_contributing_features", []),
            "waterfall_points": waterfall_list,
        }
        save_prediction_explanation(
            patient_id=patient.get("patientId") or str(patient["_id"]),
            prediction_data=pred_data,
            db=db,
        )
    except Exception as exc:
        logger.warning("Failed to save SHAP/LIME explanation for patient '%s': %s", identifier, exc)

    return {
        "patientId": patient.get("patientId"),
        "name": patient.get("name"),
        "risk_score": assessment["risk_score"],
        "risk_level": assessment["risk_level"],
        "predicted_label": assessment["predicted_label"],
        "base_value": base_value,
        "explanation_method": assessment.get("explanation_method"),
        "feature_contributions": assessment["feature_contributions"],
        "top_contributing_features": assessment["top_contributing_features"],
        "shap_values": shap_dict,
        "lime_values": lime_dict,
        "lime_contributions": assessment.get("lime_contributions", []),
        "explanations": assessment.get("explanations", []),
    }




# ── Explainability Endpoints (Sprint 3) ──────────────────────────


@router.get("/explainability/global-importance", response_model=None)
def get_global_shap_importance_api(
    model_name: str = Query(default="multimodal_fusion", description="Model name to aggregate"),
    limit: int = Query(default=10, ge=1, le=50),
    db: Database = Depends(get_db),
):
    """Return cohort-level global SHAP feature importance aggregated from MongoDB."""
    from database import get_global_feature_importance
    rankings = get_global_feature_importance(model_name=model_name, limit=limit, db=db)
    return {
        "model_name": model_name,
        "features": rankings,
        "total_ranked": len(rankings),
    }


@router.get("/{identifier}/explainability", response_model=None)
def get_patient_explainability(
    identifier: str,
    method: str = "SHAP",
    db: Database = Depends(get_db),
):
    """Retrieve live SHAP or LIME feature attributions and waterfall steps for a patient.

    Formatted for direct consumption by frontend ShapChart.jsx.
    """
    patient = get_patient_by_identifier(identifier, db=db)
    if not patient:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Patient '{identifier}' was not found.",
        )

    pid = patient.get("patientId") or str(patient["_id"])
    from database import get_patient_latest_explanation
    explanation = get_patient_latest_explanation(pid, db=db)

    requested_method = (method or "SHAP").strip().upper()
    lime_available = False

    if not explanation:
        raw_lime = _contributions_to_shap_dict(patient.get("lime_values"))
        lime_available = bool(raw_lime)
        if requested_method == "LIME" and raw_lime:
            attr_values = raw_lime
            active_method = "LIME"
        else:
            attr_values = _contributions_to_shap_dict(
                patient.get("shap_values") or patient.get("feature_contributions")
            )
            active_method = "SHAP"
        waterfall = []
        base_value = 0.35
    else:
        raw_lime = _contributions_to_shap_dict(
            explanation.get("lime_values") or patient.get("lime_values")
        )
        lime_available = bool(raw_lime)
        if requested_method == "LIME" and raw_lime:
            attr_values = raw_lime
            active_method = "LIME"
        else:
            attr_values = _contributions_to_shap_dict(
                explanation.get("shap_values")
                or explanation.get("feature_contributions")
                or patient.get("feature_contributions")
            )
            active_method = "SHAP"
        waterfall = explanation.get("waterfall_points") or []
        base_value = explanation.get("base_value", 0.35)

    waterfall = _build_waterfall_points(float(base_value), attr_values)
    formatted_features = []
    for feat, val in attr_values.items():
        v = float(val)
        direction = "Positive impact" if v >= 0 else "Negative impact"
        formatted_features.append({
            "feature": feat,
            "contribution": abs(v),
            "shap_value": v,
            "direction": direction,
            "signedValue": v,
        })

    formatted_features.sort(key=lambda x: abs(x["signedValue"]), reverse=True)
    method_detail = (
        "LIME local surrogate coefficients"
        if active_method == "LIME"
        else (
            explanation.get("explanation_method") if explanation else None
        ) or patient.get("explanation_method") or "Attribution method unavailable"
    )

    return {
        "patientId": pid,
        "name": patient.get("name"),
        "risk_score": patient.get("risk_score"),
        "risk_level": patient.get("risk_level") or patient.get("riskLevel"),
        "method": active_method,
        "method_detail": method_detail,
        "lime_available": lime_available,
        "base_value": base_value,
        "features": formatted_features,
        "top_contributing_features": patient.get("top_contributing_features", []),
        "waterfall_points": waterfall,
    }


@router.get("/{identifier}/full-record", response_model=None)
def get_patient_full_record_api(
    identifier: str,
    history_limit: int = Query(default=10, ge=1, le=50),
    db: Database = Depends(get_db),
) -> dict:
    """Retrieve a unified patient profile with clinical, ECG, prediction, and AI report histories."""
    from database import get_patient_full_record

    record = get_patient_full_record(identifier, history_limit=history_limit, db=db)
    if not record:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Patient '{identifier}' was not found.",
        )
    return record


# ── Standalone App Fallback ──────────────────────────────────────
# Allows running directly via `uvicorn patient_api:app` if started independently.
app = FastAPI(title="Hridaya Rakshak AI Patient API")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(router)
