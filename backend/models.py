"""
MongoDB document models.

Each class represents the shape of a document in a MongoDB collection.
Pydantic handles validation; MongoDB stores the raw dicts.
"""

import enum
from datetime import datetime, timezone
from typing import Annotated, Any, Literal, Optional

from bson import ObjectId
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field


# ── ObjectId helper ──────────────────────────────────────────────


def _validate_object_id(value: Any) -> str:
    """Accept a BSON ObjectId or a valid ObjectId string → always return str."""
    if isinstance(value, ObjectId):
        return str(value)
    if isinstance(value, str) and ObjectId.is_valid(value):
        return value
    raise ValueError("Invalid ObjectId")


PyObjectId = Annotated[str, BeforeValidator(_validate_object_id)]


def utcnow() -> datetime:
    """Timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


# ── Enums ────────────────────────────────────────────────────────


class UserRole(str, enum.Enum):
    admin = "admin"
    doctor = "doctor"
    clinician = "clinician"
    patient = "patient"
    lab_technician = "lab_technician"


# ── User ─────────────────────────────────────────────────────────


class User(BaseModel):
    """Document shape for the `users` collection."""

    model_config = ConfigDict(populate_by_name=True, arbitrary_types_allowed=True, use_enum_values=True)

    id: Optional[PyObjectId] = Field(default=None, alias="_id")
    full_name: str
    email: str
    password_hash: str
    role: UserRole
    is_active: bool = True
    created_at: datetime = Field(default_factory=utcnow)


# ── Clinical Record ─────────────────────────────────────────────


class ClinicalRecord(BaseModel):
    """Tabular clinical/lab features used for heart disease prediction.

    Stored in the `clinical_records` collection. Each document represents
    one clinical observation for a patient.
    """

    model_config = ConfigDict(populate_by_name=True, arbitrary_types_allowed=True)

    id: Optional[PyObjectId] = Field(default=None, alias="_id")
    patient_id: PyObjectId

    # Demographics & vitals
    age: Optional[int] = Field(default=None, ge=1, le=150)
    sex: Optional[Literal["M", "F", "Male", "Female"]] = None
    chest_pain_type: Optional[Literal["TA", "ATA", "NAP", "ASY"]] = None
    resting_bp: Optional[int] = Field(default=None, ge=0, le=300)
    cholesterol: Optional[int] = Field(default=None, ge=0, le=1000)
    fasting_blood_sugar: Optional[bool] = Field(default=None, description="True if > 120 mg/dl")
    resting_ecg: Optional[Literal["Normal", "ST", "LVH"]] = None
    max_heart_rate: Optional[int] = Field(default=None, ge=0, le=300)
    exercise_angina: Optional[bool] = None
    st_depression: Optional[float] = Field(default=None, ge=-10, le=10)
    st_slope: Optional[Literal["Up", "Flat", "Down"]] = None

    recorded_at: datetime = Field(default_factory=utcnow)


# ── ECG Recording ───────────────────────────────────────────────


class ECGRecording(BaseModel):
    """Metadata for an uploaded ECG signal file.

    The raw waveform is stored on disk; this document tracks file
    location and signal properties. Stored in the `ecg_recordings` collection.
    """

    model_config = ConfigDict(populate_by_name=True, arbitrary_types_allowed=True)

    id: Optional[PyObjectId] = Field(default=None, alias="_id")
    patient_id: PyObjectId

    # File info
    original_name: str
    stored_name: str
    storage_path: str
    content_type: Optional[str] = None
    size_bytes: int

    # Signal properties
    sampling_rate_hz: int = 500
    lead_count: int = 12  # project's CNN-BiLSTM model expects 12-lead ECGs
    duration_seconds: Optional[float] = None

    # Processing
    processing_status: str = "uploaded"
    processing_message: Optional[str] = None

    uploaded_at: datetime = Field(default_factory=utcnow)


# ── Prediction Result ───────────────────────────────────────────


class PredictionResult(BaseModel):
    """A single model prediction plus its explainability output.

    Stored in the `prediction_results` collection. Built ahead of
    schedule (Sprint 3 task) so the fusion model's output has somewhere
    to land once it's ready — SHAP/LIME values are stored per-feature
    so the dashboard can render a bar chart without recomputing them.
    """

    model_config = ConfigDict(populate_by_name=True, arbitrary_types_allowed=True)

    id: Optional[PyObjectId] = Field(default=None, alias="_id")
    patient_id: PyObjectId
    clinical_record_id: Optional[PyObjectId] = None
    ecg_recording_id: Optional[PyObjectId] = None

    # Model output
    model_name: str = Field(description="e.g. 'fusion_v1', 'clinical_dnn', 'ecg_cnn_bilstm'")
    model_version: str = "1.0.0"
    modality: Optional[Literal["clinical", "ecg", "multimodal_fusion"]] = "clinical"
    risk_score: float = Field(ge=0.0, le=1.0, description="Predicted probability of disease")
    predicted_label: Literal["low_risk", "moderate_risk", "high_risk", "Normal", "Abnormal"]
    confidence_score: Optional[float] = Field(default=None, ge=0.0, le=1.0)

    # Explainability — one entry per input feature that influenced the score
    base_value: Optional[float] = Field(default=None, description="Model baseline prior probability")
    explanation_method: Optional[str] = None
    expected_value: Optional[float] = Field(default=None, description="Expected value for SHAP explainer")
    shap_values: Optional[dict[str, float]] = None
    lime_values: Optional[dict[str, float]] = None
    top_contributing_features: Optional[list[str]] = None
    waterfall_points: Optional[list[dict[str, Any]]] = None

    created_at: datetime = Field(default_factory=utcnow)


# ── Patient ─────────────────────────────────────────────────────


class Patient(BaseModel):
    """Document shape for the `patients` collection.

    Represents a patient registered through the clinician dashboard,
    containing baseline demographics, clinical vitals, and their latest
    AI risk assessment.
    """

    model_config = ConfigDict(populate_by_name=True, arbitrary_types_allowed=True)

    id: Optional[PyObjectId] = Field(default=None, alias="_id")
    patient_id: str = Field(alias="patientId", min_length=1, max_length=50)
    name: str = Field(min_length=1, max_length=150)
    age: int = Field(ge=1, le=120)
    gender: str
    phone: Optional[str] = ""
    email: Optional[str] = ""
    blood_pressure: Optional[str] = Field(default="", alias="bloodPressure")
    cholesterol: Optional[Any] = None
    heart_rate: Optional[Any] = Field(default=None, alias="heartRate")
    diabetes: Optional[str] = "No"
    smoking: Optional[str] = "No"
    family_history: Optional[str] = Field(default="No", alias="familyHistory")

    # Assessment outputs (computed via ML engine)
    risk_score: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    risk_level: Optional[str] = Field(default=None, alias="riskLevel")
    predicted_label: Optional[str] = None
    top_contributing_features: Optional[list[str]] = None

    created_at: datetime = Field(default_factory=utcnow, alias="createdAt")
    updated_at: Optional[datetime] = Field(default_factory=utcnow, alias="updatedAt")

