"""
Hridaya Rakshak AI — Medical Report Generation API Router.

Sprint 4(A): Endpoints to autogenerate structured clinical cardiovascular
reports via the Gemini API (`gemini-4-hydrogen`) combining clinical vitals,
ML predictions, SHAP/LIME attributions, and 12-lead ECG findings.
"""

import logging
from pathlib import Path
from typing import Literal, Optional

from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from pymongo.database import Database

from auth import require_role
from config import settings
from database import get_db, get_patient_by_identifier, resolve_patient_id_variants, serialize_object_id
from ecg_engine import predict_ecg
from ml_engine import predict_patient
from models import UserRole, utcnow
from report_engine import (
    DEFAULT_GEMINI_MODEL,
    GeneratedMedicalReport,
    _get_gemini_api_key,
    generate_medical_report,
)

logger = logging.getLogger("hridaya_rakshak.report_api")

router = APIRouter(prefix="/api/reports", tags=["AI Reports"])


# ── Schemas ──────────────────────────────────────────────────────


class ReportGenerateRequest(BaseModel):
    """Input payload for generating an AI medical report."""

    patient_id: Optional[str] = Field(
        default=None,
        description="Patient ObjectId or institutional patientId (clinician/doctor override)",
    )
    patient_info: Optional[dict] = Field(
        default=None,
        description="Optional inline patient demographics/vitals",
    )
    clinical_data: Optional[dict] = Field(
        default=None,
        description="Optional raw clinical vitals to score via ClinicalDNN before report synthesis",
    )
    clinical_prediction: Optional[dict] = Field(default=None)
    ecg_prediction: Optional[dict] = Field(default=None)
    multimodal_prediction: Optional[dict] = Field(default=None)
    ecg_recording_id: Optional[str] = Field(
        default=None,
        description="Optional ObjectId of an ECG recording to include in the report",
    )
    audience: Literal["clinician", "patient"] = Field(default="clinician")


class ReportResponse(BaseModel):
    report_id: Optional[str] = None
    patient_id: str
    generation_source: str
    model_used: str
    interaction_id: Optional[str] = None
    report: GeneratedMedicalReport
    created_at: str


# ── Helpers ──────────────────────────────────────────────────────


def _oid(value: str) -> ObjectId:
    try:
        return ObjectId(value)
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid ObjectId format: '{value}'",
        )


def _persist_report(
    db: Database,
    patient_id: str,
    generated: dict,
    audience: str,
    clinical_prediction: Optional[dict],
    ecg_prediction: Optional[dict],
    multimodal_prediction: Optional[dict],
) -> tuple[Optional[str], str]:
    created_at = utcnow()
    doc = {
        "patient_id": patient_id,
        "audience": audience,
        "generation_source": generated["generation_source"],
        "model_used": generated["model_used"],
        "interaction_id": generated.get("interaction_id"),
        "report": generated["report"],
        "risk_score": (
            (multimodal_prediction or clinical_prediction or ecg_prediction or {}).get("risk_score")
        ),
        "risk_level": (
            (multimodal_prediction or clinical_prediction or ecg_prediction or {}).get("risk_level")
        ),
        "created_at": created_at,
    }
    report_id = None
    try:
        res = db["medical_reports"].insert_one(doc)
        report_id = str(res.inserted_id)
    except Exception as exc:
        logger.warning("Failed to persist medical report for '%s': %s", patient_id, exc)
    return report_id, created_at.isoformat()


def _load_patient_context_from_db(
    target_id: str,
    db: Database,
) -> tuple[dict, Optional[dict], Optional[dict], Optional[dict]]:
    """Fetch stored patient profile, latest clinical/ECG/multimodal predictions."""
    patient_doc = get_patient_by_identifier(target_id, db=db)
    variants = resolve_patient_id_variants(patient_doc or target_id, db=db)
    pid_filter = variants[0] if len(variants) == 1 else {"$in": variants}

    patient_info: dict = {}
    if patient_doc:
        patient_info = {
            "patientId": patient_doc.get("patientId"),
            "name": patient_doc.get("name"),
            "age": patient_doc.get("age"),
            "gender": patient_doc.get("gender"),
            "bloodPressure": patient_doc.get("bloodPressure"),
            "cholesterol": patient_doc.get("cholesterol"),
            "heartRate": patient_doc.get("heartRate"),
            "diabetes": patient_doc.get("diabetes"),
            "smoking": patient_doc.get("smoking"),
        }

    clinical_pred = None
    ecg_pred = None
    multimodal_pred = None
    try:
        preds = list(
            db["prediction_results"]
            .find({"patient_id": pid_filter})
            .sort("created_at", -1)
            .limit(15)
        )
        for p in preds:
            mname = p.get("model_name", "")
            if mname == "clinical_dnn" and clinical_pred is None:
                clinical_pred = serialize_object_id(p)
            elif mname == "ecg_cnn_bilstm" and ecg_pred is None:
                ecg_pred = serialize_object_id(p)
            elif mname == "multimodal_fusion" and multimodal_pred is None:
                multimodal_pred = serialize_object_id(p)
    except Exception:
        pass

    # If no cached ECG prediction exists, score the latest numeric ECG file if available
    if ecg_pred is None:
        try:
            rec = db["ecg_recordings"].find_one({"patient_id": pid_filter}, sort=[("uploaded_at", -1)])
            if rec and rec.get("storage_path"):
                path = Path(rec["storage_path"])
                if path.is_file():
                    ecg_pred = predict_ecg(
                        path,
                        filename=rec.get("original_name", "ecg.csv"),
                        fs=rec.get("sampling_rate_hz", 500),
                    )
        except ValueError:
            pass
        except Exception:
            pass

    return patient_info, clinical_pred, ecg_pred, multimodal_pred


# ── Routes ───────────────────────────────────────────────────────


@router.get("/health")
def report_health() -> dict:
    """Check Gemini AI report generation configuration and fallback readiness."""
    configured = bool(_get_gemini_api_key())
    return {
        "status": "ok",
        "gemini_configured": configured,
        "gemini_model": settings.GEMINI_MODEL or DEFAULT_GEMINI_MODEL,
        "fallback_available": True,
    }


@router.post("/generate", response_model=ReportResponse, status_code=status.HTTP_201_CREATED)
def generate_report_endpoint(
    body: ReportGenerateRequest,
    user: dict = Depends(
        require_role(
            UserRole.patient,
            UserRole.doctor,
            UserRole.clinician,
            UserRole.lab_technician,
            UserRole.admin,
        )
    ),
    db: Database = Depends(get_db),
) -> ReportResponse:
    """Generate and store a structured medical report from clinical, ECG, and fusion data."""
    caller_role = user.get("role")
    if body.patient_id and caller_role in (
        UserRole.doctor,
        UserRole.clinician,
        UserRole.lab_technician,
        UserRole.admin,
    ):
        target_patient_id = body.patient_id
    else:
        target_patient_id = str(user["_id"])

    db_patient_info, db_clinical_pred, db_ecg_pred, db_multimodal_pred = _load_patient_context_from_db(
        target_patient_id, db
    )
    patient_info = {**db_patient_info, **(body.patient_info or {})}
    if not patient_info.get("name") and user.get("full_name"):
        patient_info["name"] = user.get("full_name")

    clinical_pred = body.clinical_prediction or db_clinical_pred
    if clinical_pred is None and body.clinical_data:
        try:
            clinical_pred = predict_patient(body.clinical_data)
        except (ValueError, TypeError) as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Invalid clinical_data: {exc}",
            )
        if not patient_info:
            patient_info = dict(body.clinical_data)

    ecg_pred = body.ecg_prediction or db_ecg_pred
    if body.ecg_recording_id and body.ecg_prediction is None:
        rec = db["ecg_recordings"].find_one({"_id": _oid(body.ecg_recording_id)})
        if not rec:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"ECG recording '{body.ecg_recording_id}' not found.",
            )
        path = Path(rec["storage_path"])
        if path.is_file():
            try:
                ecg_pred = predict_ecg(
                    path,
                    filename=rec.get("original_name", "ecg.csv"),
                    fs=rec.get("sampling_rate_hz", 500),
                )
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=str(exc),
                )

    multimodal_pred = body.multimodal_prediction or db_multimodal_pred

    if not any((clinical_pred, ecg_pred, multimodal_pred, patient_info)):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Provide patient_id, clinical_data, or prediction results to generate a report.",
        )

    generated = generate_medical_report(
        patient_info=patient_info,
        clinical_prediction=clinical_pred,
        ecg_prediction=ecg_pred,
        multimodal_prediction=multimodal_pred,
        audience=body.audience,
    )

    report_id, created_at_iso = _persist_report(
        db=db,
        patient_id=target_patient_id,
        generated=generated,
        audience=body.audience,
        clinical_prediction=clinical_pred,
        ecg_prediction=ecg_pred,
        multimodal_prediction=multimodal_pred,
    )

    return ReportResponse(
        report_id=report_id,
        patient_id=target_patient_id,
        generation_source=generated["generation_source"],
        model_used=generated["model_used"],
        interaction_id=generated.get("interaction_id"),
        report=GeneratedMedicalReport(**generated["report"]),
        created_at=created_at_iso,
    )


@router.post("/patient/{identifier}", response_model=ReportResponse, status_code=status.HTTP_201_CREATED)
def generate_registered_patient_report(
    identifier: str,
    audience: Literal["clinician", "patient"] = "clinician",
    db: Database = Depends(get_db),
) -> ReportResponse:
    """Run/collect assessments for a registered patient and generate an AI medical report."""
    patient = get_patient_by_identifier(identifier, db=db)
    if not patient:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Patient '{identifier}' was not found.",
        )

    pid = patient.get("patientId") or str(patient["_id"])
    patient_info, _, ecg_pred, multimodal_pred = _load_patient_context_from_db(pid, db)
    clinical_pred = predict_patient(patient)

    generated = generate_medical_report(
        patient_info=patient_info or serialize_object_id(patient),
        clinical_prediction=clinical_pred,
        ecg_prediction=ecg_pred,
        multimodal_prediction=multimodal_pred,
        audience=audience,
    )

    report_id, created_at_iso = _persist_report(
        db=db,
        patient_id=pid,
        generated=generated,
        audience=audience,
        clinical_prediction=clinical_pred,
        ecg_prediction=ecg_pred,
        multimodal_prediction=multimodal_pred,
    )

    return ReportResponse(
        report_id=report_id,
        patient_id=pid,
        generation_source=generated["generation_source"],
        model_used=generated["model_used"],
        interaction_id=generated.get("interaction_id"),
        report=GeneratedMedicalReport(**generated["report"]),
        created_at=created_at_iso,
    )


@router.get("/history")
def report_history(
    patient_id: Optional[str] = None,
    user: dict = Depends(
        require_role(
            UserRole.patient,
            UserRole.doctor,
            UserRole.clinician,
            UserRole.lab_technician,
            UserRole.admin,
        )
    ),
    db: Database = Depends(get_db),
) -> list[dict]:
    """List AI-generated medical reports for the authenticated user or a specified patient."""
    if patient_id and user.get("role") in (
        UserRole.doctor,
        UserRole.clinician,
        UserRole.lab_technician,
        UserRole.admin,
    ):
        variants = resolve_patient_id_variants(patient_id.strip(), db=db)
        pid_filter = variants[0] if len(variants) == 1 else {"$in": variants}
    else:
        pid_filter = str(user["_id"])

    docs = (
        db["medical_reports"]
        .find({"patient_id": pid_filter})
        .sort("created_at", -1)
        .limit(50)
    )
    items = []
    for doc in docs:
        cleaned = serialize_object_id(doc)
        cleaned["report_id"] = cleaned.pop("_id", cleaned.get("report_id"))
        items.append(cleaned)
    return items


@router.get("/{report_id}")
def get_report_by_id(
    report_id: str,
    user: dict = Depends(
        require_role(UserRole.patient, UserRole.doctor, UserRole.clinician, UserRole.admin)
    ),
    db: Database = Depends(get_db),
) -> dict:
    """Retrieve a previously generated medical report by ID."""
    doc = db["medical_reports"].find_one({"_id": _oid(report_id)})
    if not doc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Medical report '{report_id}' not found.",
        )
    if user.get("role") == UserRole.patient and str(doc.get("patient_id")) != str(user["_id"]):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have access to this medical report.",
        )
    cleaned = serialize_object_id(doc)
    cleaned["report_id"] = cleaned.pop("_id", report_id)
    return cleaned
