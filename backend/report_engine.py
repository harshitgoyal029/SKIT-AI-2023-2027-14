"""
Hridaya Rakshak AI — Gemini Medical Report Generation Engine.

Sprint 4(A): Connects to Google's Gemini API (Interactions API with `gemini-4-hydrogen`)
to autogenerate structured, clinician-ready cardiovascular assessment reports from:
  - Patient demographics & clinical vitals
  - Clinical DNN prediction + SHAP & LIME feature attributions
  - 12-lead ECG biomarkers & rhythm findings
  - Multimodal fusion scores

Includes a deterministic clinical synthesis fallback when `GEMINI_API_KEY` is not
configured or the upstream API is unreachable so downstream workflows stay resilient.
"""

import json
import logging
import os
from typing import Any, Optional

from pydantic import BaseModel, Field

from config import settings

logger = logging.getLogger("hridaya_rakshak.report_engine")

DEFAULT_GEMINI_MODEL = "gemini-4-hydrogen"
REPORT_DISCLAIMER = (
    "This AI-generated summary is intended for clinical decision support within "
    "Hridaya Rakshak AI and is not a standalone medical diagnosis or prescription. "
    "All findings must be reviewed and confirmed by a qualified physician."
)


class GeneratedMedicalReport(BaseModel):
    """Structured medical report schema enforced via Gemini Structured Output."""

    report_title: str = Field(description="Concise clinical report title")
    executive_summary: str = Field(description="2-4 sentence overview of overall cardiovascular status")
    cardiovascular_risk_assessment: str = Field(
        description="Interpretation of the clinical, ECG, or multimodal risk probability and tier"
    )
    key_risk_drivers: list[str] = Field(
        description="Top contributing clinical and electrophysiological factors from SHAP/LIME outputs"
    )
    ecg_interpretation: str = Field(
        description="Summary of ECG rhythm, intervals (HR, QRS, QTc), and ST segment status"
    )
    clinical_recommendations: list[str] = Field(
        description="Actionable clinical follow-up, lifestyle, and monitoring recommendations"
    )
    patient_friendly_summary: str = Field(
        description="Clear, reassuring plain-language summary for the patient"
    )
    disclaimer: str = Field(default=REPORT_DISCLAIMER)


def _get_gemini_api_key() -> str:
    return (settings.GEMINI_API_KEY or os.getenv("GEMINI_API_KEY") or "").strip()


def _extract_interaction_text(interaction: Any) -> str:
    """Extract text output from a Gemini Interactions API response object."""
    text = getattr(interaction, "output_text", None)
    if isinstance(text, str) and text.strip():
        return text.strip()

    steps = getattr(interaction, "steps", None) or []
    for step in reversed(steps):
        content = getattr(step, "content", None) or []
        for part in content:
            part_text = getattr(part, "text", None)
            if isinstance(part_text, str) and part_text.strip():
                return part_text.strip()
    raise ValueError("Gemini interaction returned no text output.")


def _build_prompt_context(
    patient_info: dict,
    clinical_prediction: Optional[dict],
    ecg_prediction: Optional[dict],
    multimodal_prediction: Optional[dict],
    audience: str,
) -> str:
    payload = {
        "target_audience": audience,
        "patient": patient_info or {},
        "clinical_prediction": clinical_prediction or None,
        "ecg_prediction": ecg_prediction or None,
        "multimodal_prediction": multimodal_prediction or None,
    }
    return (
        "Generate a structured cardiovascular assessment medical report based strictly on the "
        "verified patient measurements, model predictions, SHAP/LIME attributions, and ECG biomarkers "
        "provided below. Do not invent measurements that are missing.\n\n"
        f"INPUT DATA (JSON):\n{json.dumps(payload, default=str, indent=2)}"
    )


def _format_feature_label(name: str) -> str:
    labels = {
        "ap_hi": "Systolic Blood Pressure",
        "ap_lo": "Diastolic Blood Pressure",
        "pulse_pressure": "Pulse Pressure",
        "MAP": "Mean Arterial Pressure",
        "age_years": "Patient Age",
        "cholesterol_2": "Borderline Cholesterol",
        "cholesterol_3": "Elevated Cholesterol",
        "gluc_2": "Elevated Fasting Glucose",
        "gluc_3": "High Glucose / Diabetes Risk",
        "BMI": "Body Mass Index (BMI)",
        "smoke": "Smoking Status",
        "alco": "Alcohol Intake",
        "active": "Physical Activity",
    }
    return labels.get(name, name.replace("_", " ").title())


def _build_deterministic_report(
    patient_info: dict,
    clinical_prediction: Optional[dict],
    ecg_prediction: Optional[dict],
    multimodal_prediction: Optional[dict],
) -> GeneratedMedicalReport:
    """Synthesize a clean, accurate medical report without calling an external LLM."""
    patient_name = patient_info.get("name") or patient_info.get("patientId") or "Patient"
    age = patient_info.get("age")
    gender = patient_info.get("gender") or patient_info.get("sex")
    demo_bits = [str(x) for x in (f"{age} yrs" if age else None, gender) if x]
    demo_str = f" ({', '.join(demo_bits)})" if demo_bits else ""

    primary = multimodal_prediction or clinical_prediction or ecg_prediction or {}
    risk_score = primary.get("risk_score")
    risk_level = primary.get("risk_level") or "Pending Assessment"
    score_pct = f"{float(risk_score) * 100:.1f}%" if risk_score is not None else "N/A"
    model_used = primary.get("model_name") or (
        "multimodal_fusion" if multimodal_prediction else "clinical_dnn" if clinical_prediction else "ecg_cnn_bilstm"
    )

    # Gather top drivers from SHAP / LIME / ECG leads
    drivers: list[str] = []
    if clinical_prediction:
        shap_map = clinical_prediction.get("shap_values") or {}
        lime_map = clinical_prediction.get("lime_values") or {}
        contribs = clinical_prediction.get("feature_contributions") or []
        if contribs:
            for item in contribs[:4]:
                feat = item.get("feature")
                if not feat:
                    continue
                imp = item.get("importance")
                sv = shap_map.get(feat, item.get("shap_value"))
                lv = lime_map.get(feat)
                detail_parts = []
                if imp is not None:
                    detail_parts.append(f"importance {float(imp):.1f}%")
                if sv is not None:
                    detail_parts.append(f"SHAP {float(sv):+.3f}")
                if lv is not None:
                    detail_parts.append(f"LIME {float(lv):+.3f}")
                drivers.append(f"{_format_feature_label(feat)} ({', '.join(detail_parts)})")
        elif shap_map:
            ranked = sorted(shap_map.items(), key=lambda kv: abs(float(kv[1])), reverse=True)[:4]
            for feat, sv in ranked:
                drivers.append(f"{_format_feature_label(feat)} (SHAP {float(sv):+.3f})")

    if ecg_prediction:
        for rf in (ecg_prediction.get("risk_factors") or [])[:3]:
            drivers.append(str(rf))

    if not drivers:
        drivers.append("Baseline clinical vitals and demographic indicators assessed.")

    # ECG interpretation
    if ecg_prediction:
        metrics = ecg_prediction.get("metrics") or {}
        hr = ecg_prediction.get("heart_rate_bpm") or metrics.get("heart_rate_bpm")
        rhythm = ecg_prediction.get("rhythm_classification") or metrics.get("rhythm_classification") or "Sinus Rhythm"
        qrs = metrics.get("qrs_duration_ms")
        qtc = metrics.get("qtc_interval_ms")
        findings = ecg_prediction.get("clinical_findings") or []
        interval_parts = [f"Heart Rate: {hr} BPM" if hr is not None else None, f"QRS: {qrs} ms" if qrs is not None else None, f"QTc: {qtc} ms" if qtc is not None else None]
        intervals_text = ", ".join(p for p in interval_parts if p)
        findings_text = "; ".join(findings[:3]) if findings else "No acute waveform anomalies flagged."
        ecg_interpretation = f"{rhythm}" + (f" ({intervals_text})" if intervals_text else "") + f". {findings_text}"
    else:
        ecg_interpretation = "No 12-lead ECG recording was included in this assessment."

    # Clinical recommendations
    recommendations: list[str] = []
    if clinical_prediction:
        for exp in (clinical_prediction.get("explanations") or [])[:3]:
            rec = exp.get("recommendation")
            if rec and rec not in recommendations:
                recommendations.append(rec)

    is_high = "high" in str(risk_level).lower()
    is_mod = "moderate" in str(risk_level).lower()
    if is_high:
        recommendations.append("Prioritize prompt cardiology consultation and confirmatory diagnostic testing.")
    elif is_mod:
        recommendations.append("Schedule clinician follow-up to review modifiable blood pressure, lipid, and lifestyle factors.")
    else:
        recommendations.append("Continue preventive lifestyle habits and routine annual cardiovascular checkups.")

    if ecg_prediction and ecg_prediction.get("risk_factors"):
        recommendations.append("Correlate automated ECG findings with a clinician-overread 12-lead resting ECG trace.")

    executive_summary = (
        f"Cardiovascular assessment for {patient_name}{demo_str} via {model_used} indicates "
        f"{risk_level} (estimated risk score: {score_pct}). "
        f"Primary contributors include {drivers[0].split(' (')[0]}."
    )
    risk_assessment_text = (
        f"Overall Stratification: {risk_level} (Score: {score_pct}, Model: {model_used}). "
        + (
            f"Clinical Component: {float(clinical_prediction['risk_score']) * 100:.1f}% ({clinical_prediction.get('risk_level', '')}). "
            if clinical_prediction and clinical_prediction.get("risk_score") is not None
            else ""
        )
        + (
            f"ECG Component: {float(ecg_prediction['risk_score']) * 100:.1f}% ({ecg_prediction.get('risk_level', '')})."
            if ecg_prediction and ecg_prediction.get("risk_score") is not None
            else ""
        )
    ).strip()

    patient_friendly_summary = (
        f"Your current cardiovascular screening places your assessment in the '{risk_level}' category "
        f"(score {score_pct}). Please share this summary with your doctor so they can review your "
        f"measurements, ECG findings, and personalized next steps together with your medical history."
    )

    return GeneratedMedicalReport(
        report_title=f"Hridaya Rakshak AI — Cardiovascular Clinical Report ({patient_name})",
        executive_summary=executive_summary,
        cardiovascular_risk_assessment=risk_assessment_text,
        key_risk_drivers=drivers,
        ecg_interpretation=ecg_interpretation,
        clinical_recommendations=recommendations,
        patient_friendly_summary=patient_friendly_summary,
        disclaimer=REPORT_DISCLAIMER,
    )


def generate_medical_report(
    patient_info: Optional[dict] = None,
    clinical_prediction: Optional[dict] = None,
    ecg_prediction: Optional[dict] = None,
    multimodal_prediction: Optional[dict] = None,
    audience: str = "clinician",
) -> dict:
    """Generate a structured cardiovascular medical report via Gemini Interactions API.

    Uses `gemini-4-hydrogen` via `google-genai` when `GEMINI_API_KEY` is set;
    falls back cleanly to deterministic clinical synthesis if unconfigured or offline.
    """
    patient_info = patient_info or {}
    api_key = _get_gemini_api_key()
    model_name = (settings.GEMINI_MODEL or DEFAULT_GEMINI_MODEL).strip() or DEFAULT_GEMINI_MODEL

    if api_key:
        try:
            from google import genai

            client = genai.Client(api_key=api_key)
            system_instruction = (
                "You are a senior cardiology clinical decision support assistant for Hridaya Rakshak AI. "
                "Synthesize the patient's clinical vitals, SHAP/LIME feature attributions, and ECG biomarkers "
                "into an accurate, concise, structured medical report. Never fabricate measurements, and always "
                "include a clear decision-support disclaimer."
            )
            prompt = _build_prompt_context(
                patient_info=patient_info,
                clinical_prediction=clinical_prediction,
                ecg_prediction=ecg_prediction,
                multimodal_prediction=multimodal_prediction,
                audience=audience,
            )
            interaction = client.interactions.create(
                model=model_name,
                system_instruction=system_instruction,
                input=prompt,
                response_format=GeneratedMedicalReport.model_json_schema(),
            )
            raw_json = _extract_interaction_text(interaction)
            parsed = GeneratedMedicalReport.model_validate_json(raw_json)
            return {
                "report": parsed.model_dump(),
                "generation_source": "gemini",
                "model_used": model_name,
                "interaction_id": getattr(interaction, "id", None),
            }
        except Exception as exc:
            logger.warning("Gemini report generation unavailable (%s); using deterministic clinical fallback.", exc)

    fallback = _build_deterministic_report(
        patient_info=patient_info,
        clinical_prediction=clinical_prediction,
        ecg_prediction=ecg_prediction,
        multimodal_prediction=multimodal_prediction,
    )
    return {
        "report": fallback.model_dump(),
        "generation_source": "deterministic_fallback",
        "model_used": "clinical_rule_synthesizer",
        "interaction_id": None,
    }
