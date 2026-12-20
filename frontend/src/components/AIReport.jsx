import React, { useEffect, useMemo, useState } from "react";
import { printClinicalReport } from "../utils/printReport";
import { buildAiReportData } from "../utils/aiReport";
import { apiRequest } from "../services/api";
import ClinicalReportPrintDocument from "./ClinicalReportPrintDocument";

const AiReport = ({ patient, testData }) => {
    const report = useMemo(() => buildAiReportData(patient, testData), [patient, testData]);
    const [aiReport, setAiReport] = useState(null);
    const [generating, setGenerating] = useState(false);
    const [generateError, setGenerateError] = useState("");

    const activePatientId = patient?.patientId || patient?.patient_id || patient?._id || patient?.id || "";

    useEffect(() => {
        setAiReport(null);
        setGenerateError("");
    }, [activePatientId]);

    const handleGenerateGeminiReport = async () => {
        setGenerating(true);
        setGenerateError("");
        try {
            let result;
            if (activePatientId && activePatientId !== "—") {
                result = await apiRequest(`/api/reports/patient/${encodeURIComponent(activePatientId)}?audience=clinician`, {
                    method: "POST",
                });
            } else {
                result = await apiRequest("/api/reports/generate", {
                    method: "POST",
                    body: {
                        patient_info: {
                            name: report.patientName,
                            age: report.age === "—" ? null : report.age,
                            gender: report.sex === "—" ? null : report.sex,
                            bloodPressure: report.bloodPressure === "—" ? null : report.bloodPressure,
                            cholesterol: report.cholesterol === "—" ? null : report.cholesterol,
                            heartRate: report.heartRate === "—" ? null : report.heartRate,
                        },
                        clinical_prediction: {
                            risk_score: report.scorePercent === null ? 0.5 : report.scorePercent / 100,
                            risk_level: report.risk,
                            model_name: report.model,
                        },
                        audience: "clinician",
                    },
                });
            }
            setAiReport(result);
        } catch (err) {
            setGenerateError(err.message || "AI medical report could not be generated.");
        } finally {
            setGenerating(false);
        }
    };

    const score = report.scorePercent === null ? "—" : `${report.scorePercent}%`;
    const latestPrediction = {
        id: patient?.prediction_id || patient?.assessment_id,
        risk_score: report.scorePercent === null ? null : report.scorePercent / 100,
        risk_level: report.risk,
        model_name: report.model,
        feature_contributions: report.features
            .filter((feature) => feature.impact !== null)
            .map((feature) => ({ feature: feature.name, contribution: feature.impact })),
        top_contributing_features: report.features.map((feature) => feature.name),
    };

    return (
        <div className="dashboard-section ai-report-section">
            <div className="section-heading">
                <div>
                    <span className="welcome-label">AI REPORT</span>
                    <h2>Clinical Assessment Summary</h2>
                    <p>
                        Structured summary based on the assessment and clinical explanation data currently available in the dashboard.
                    </p>
                </div>
                <span className="ai-report-badge">CLINICAL SUMMARY</span>
            </div>

            <div className="ai-report-card">
                <div className="ai-report-header">
                    <div>
                        <span>Patient</span>
                        <strong>{report.patientName}</strong>
                    </div>
                    <div>
                        <span>Patient ID</span>
                        <strong>{report.patientId}</strong>
                    </div>
                    <div>
                        <span>Age / Sex</span>
                        <strong>{report.age} / {report.sex}</strong>
                    </div>
                    <div>
                        <span>Assessment</span>
                        <strong>{report.risk}</strong>
                    </div>
                    <div>
                        <span>Risk Score</span>
                        <strong>{score}</strong>
                    </div>
                    <div>
                        <span>Model</span>
                        <strong>{report.model}</strong>
                    </div>
                </div>

                <div className="ai-report-grid">
                    <section className="ai-report-block">
                        <h3>Clinical Summary</h3>
                        <p>
                            {score !== "—"
                                ? <>The stored model result is <strong>{report.risk}</strong> ({score}) from the {report.model}. Review it alongside the recorded measurements: heart rate <strong>{report.heartRate} BPM</strong>, cholesterol <strong>{report.cholesterol} mg/dL</strong>, and blood pressure <strong>{report.bloodPressure} mmHg</strong>.</>
                                : "No model assessment is stored for this patient. Complete an assessment and verify the source data before generating a clinical summary."}
                        </p>
                    </section>

                    <section className="ai-report-block">
                        <h3>Model Explanation</h3>
                        {report.features.length > 0 ? (
                            <ol className="ai-report-feature-list">
                                {report.features.slice(0, 5).map((feature, index) => (
                                    <li key={`${feature.name}-${index}`}>
                                        <strong>{feature.name}</strong>
                                        <span>
                                            {feature.impact === null
                                                ? feature.direction
                                                : `${feature.direction} (${feature.impact > 0 ? "+" : ""}${feature.impact.toFixed(3)})`}
                                        </span>
                                    </li>
                                ))}
                            </ol>
                        ) : (
                            <p>No stored feature attribution is available for this assessment.</p>
                        )}
                    </section>

                    <section className="ai-report-block">
                        <h3>ECG Summary</h3>
                        <p>
                            {report.rhythm !== "—"
                                ? <>The attached ECG result reports a rhythm of <strong>{report.rhythm}</strong>.</>
                                : report.ecgStatus}
                        </p>
                    </section>

                    <section className="ai-report-block">
                        <h3>Clinical Review</h3>
                        <p>
                            This summary supports clinician review only. Confirm the source data and model output before making clinical decisions; it is not a standalone diagnosis or treatment recommendation.
                        </p>
                    </section>
                </div>

                <div className="ai-report-footer">
                    <span>Review source data and confirm the model result before clinical use.</span>
                    <div style={{ display: "flex", gap: "10px", flexWrap: "wrap" }}>
                        <button
                            type="button"
                            className="primary-btn"
                            onClick={handleGenerateGeminiReport}
                            disabled={generating}
                        >
                            {generating ? "Generating Gemini Report…" : "✨ Generate Gemini AI Report"}
                        </button>
                        <button type="button" className="secondary-btn" onClick={() => printClinicalReport("clinical-report-printable-area")}>
                            Print Report
                        </button>
                    </div>
                </div>

                {generateError && (
                    <div className="form-error" role="alert" style={{ marginTop: "12px" }}>
                        ⚠ {generateError}
                    </div>
                )}

                {aiReport?.report && (
                    <div style={{ marginTop: "18px", padding: "18px", background: "#f8fafc", border: "1px solid #cbd5e1", borderRadius: "12px" }}>
                        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: "8px", marginBottom: "10px" }}>
                            <strong style={{ fontSize: "15px", color: "#0f172a" }}>{aiReport.report.report_title}</strong>
                            <span style={{ fontSize: "11px", fontWeight: 700, padding: "3px 10px", borderRadius: "999px", background: aiReport.generation_source === "gemini" ? "#dbeafe" : "#e2e8f0", color: aiReport.generation_source === "gemini" ? "#1d4ed8" : "#334155" }}>
                                {aiReport.generation_source === "gemini" ? `Gemini (${aiReport.model_used})` : "Clinical Synthesizer"}
                            </span>
                        </div>
                        <p style={{ margin: "0 0 10px", fontSize: "13.5px", color: "#1e293b", lineHeight: "1.6" }}>
                            <strong>Executive Summary:</strong> {aiReport.report.executive_summary}
                        </p>
                        <p style={{ margin: "0 0 10px", fontSize: "13.5px", color: "#334155", lineHeight: "1.6" }}>
                            <strong>Risk Assessment:</strong> {aiReport.report.cardiovascular_risk_assessment}
                        </p>
                        <p style={{ margin: "0 0 10px", fontSize: "13.5px", color: "#334155", lineHeight: "1.6" }}>
                            <strong>ECG Interpretation:</strong> {aiReport.report.ecg_interpretation}
                        </p>
                        {Array.isArray(aiReport.report.key_risk_drivers) && aiReport.report.key_risk_drivers.length > 0 && (
                            <div style={{ marginBottom: "10px" }}>
                                <strong style={{ fontSize: "13px", color: "#0f172a" }}>Key Risk Drivers (SHAP / LIME):</strong>
                                <ul style={{ margin: "4px 0 0 18px", fontSize: "13px", color: "#334155" }}>
                                    {aiReport.report.key_risk_drivers.map((d, idx) => (
                                        <li key={idx}>{d}</li>
                                    ))}
                                </ul>
                            </div>
                        )}
                        {Array.isArray(aiReport.report.clinical_recommendations) && aiReport.report.clinical_recommendations.length > 0 && (
                            <div style={{ marginBottom: "8px" }}>
                                <strong style={{ fontSize: "13px", color: "#0f172a" }}>Clinical Recommendations:</strong>
                                <ul style={{ margin: "4px 0 0 18px", fontSize: "13px", color: "#334155" }}>
                                    {aiReport.report.clinical_recommendations.map((rec, idx) => (
                                        <li key={idx}>{rec}</li>
                                    ))}
                                </ul>
                            </div>
                        )}
                    </div>
                )}
            </div>

            <div className="printable-clinical-report hidden-screen" aria-hidden="true">
                <ClinicalReportPrintDocument
                    patient={patient}
                    latestClinical={report.clinicalRecord}
                    latestPrediction={latestPrediction}
                    aiGeneratedReport={aiReport}
                />
            </div>
        </div>
    );
};

export default AiReport;
