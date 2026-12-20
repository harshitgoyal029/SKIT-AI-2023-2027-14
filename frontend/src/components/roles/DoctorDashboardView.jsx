import React, { useEffect, useMemo, useState } from "react";
import ShapChart from "../ShapChart";
import EcgAnalysis from "../EcgAnalysis";
import AIReport from "../AIReport";
import ShapWaterfall from "../ShapWaterfall";
import { apiRequest } from "../../services/api";

const DoctorDashboardView = ({ patient, currentUser }) => {
    const [doctorTab, setDoctorTab] = useState("diagnostic");

    // Real patients loaded from MongoDB (Point 4)
    const [realPatients, setRealPatients] = useState([]);
    const [selectedPatientId, setSelectedPatientId] = useState("");
    const [loadingPatients, setLoadingPatients] = useState(false);
    const [patientError, setPatientError] = useState("");
    const [explainability, setExplainability] = useState(null);
    const [explainMethod, setExplainMethod] = useState("SHAP");
    const [explainabilityLoading, setExplainabilityLoading] = useState(false);
    const [explainabilityError, setExplainabilityError] = useState("");
    const [latestEcg, setLatestEcg] = useState(null);
    const [multimodalLoading, setMultimodalLoading] = useState(false);
    const [assessmentLoading, setAssessmentLoading] = useState(false);
    const [assessmentError, setAssessmentError] = useState("");
    const [explanationRefresh, setExplanationRefresh] = useState(0);
    const [assessedCase, setAssessedCase] = useState(null);

    useEffect(() => {
        let active = true;
        const fetchCohort = async () => {
            setLoadingPatients(true);
            try {
                const data = await apiRequest("/api/patients?limit=50");
                if (!active) return;
                const patients = Array.isArray(data?.patients) ? data.patients : [];
                setRealPatients(patients);
                setSelectedPatientId((current) => current || patients[0]?.patientId || patients[0]?._id || patients[0]?.id || "");
            } catch (requestError) {
                if (active) setPatientError(requestError.message || "Patient cases could not be loaded.");
            } finally {
                if (active) setLoadingPatients(false);
            }
        };

        fetchCohort();
        return () => { active = false; };
    }, []);

    useEffect(() => {
        const patientId = patient?.patientId || patient?.patient_id || patient?._id || patient?.id;
        if (patientId) setSelectedPatientId((current) => current || patientId);
    }, [patient]);

    // Active patient resolution
    const activeCase = realPatients.find(
        (p) => (p.patientId || p.patient_id || p._id || p.id) === selectedPatientId
    ) || (assessedCase && (assessedCase.patientId || assessedCase.patient_id || assessedCase._id || assessedCase.id) === selectedPatientId
        ? assessedCase
        : patient);

    const activePatientId = activeCase?.patientId || activeCase?.patient_id || activeCase?._id || activeCase?.id;

    useEffect(() => {
        let active = true;
        setExplainability(null);
        setExplainabilityError("");
        if (!activePatientId) {
            setExplainabilityLoading(false);
            return () => { active = false; };
        }

        setExplainabilityLoading(true);
        apiRequest(`/api/patients/${encodeURIComponent(activePatientId)}/explainability?method=${explainMethod}`)
            .then((data) => {
                if (!Array.isArray(data?.features)) {
                    throw new Error("Explainability API returned an unexpected response.");
                }
                if (active) setExplainability(data);
            })
            .catch((error) => {
                if (!active) return;
                setExplainability(null);
                setExplainabilityError(error.message || "Explainability data could not be loaded.");
            })
            .finally(() => {
                if (active) setExplainabilityLoading(false);
            });
        return () => { active = false; };
    }, [activePatientId, explanationRefresh, explainMethod]);

    useEffect(() => {
        let active = true;
        setLatestEcg(null);
        if (!activePatientId) return () => { active = false; };
        apiRequest(`/api/predict/ecg/latest?patient_id=${encodeURIComponent(activePatientId)}`)
            .then((data) => { if (active) setLatestEcg(data); })
            .catch(() => { if (active) setLatestEcg(null); });
        return () => { active = false; };
    }, [activePatientId, explanationRefresh]);

    const handleAssessment = async () => {
        if (!activePatientId) return;
        setAssessmentLoading(true);
        setAssessmentError("");
        try {
            const result = await apiRequest(`/api/patients/${encodeURIComponent(activePatientId)}/assess`, { method: "POST" });
            setAssessedCase({ ...activeCase, ...result, riskLevel: result.risk_level, model_name: "clinical_dnn" });
            setRealPatients((current) => current.map((record) =>
                (record.patientId || record.patient_id || record._id || record.id) === activePatientId
                    ? { ...record, ...result, riskLevel: result.risk_level, model_name: "clinical_dnn" }
                    : record
            ));
            setExplanationRefresh((version) => version + 1);
        } catch (requestError) {
            setAssessmentError(requestError.message || "The model assessment could not be completed.");
        } finally {
            setAssessmentLoading(false);
        }
    };

    const handleMultimodalAssessment = async () => {
        if (!activePatientId || !latestEcg?.ecg_recording_id) return;
        setMultimodalLoading(true);
        setAssessmentError("");
        try {
            const result = await apiRequest("/api/predict/multimodal", {
                method: "POST",
                body: {
                    patient_id: activePatientId,
                    ecg_recording_id: latestEcg.ecg_recording_id,
                    clinical_data: {
                        age: activeCase?.age ?? 50,
                        gender: activeCase?.gender || activeCase?.sex || "Male",
                        bloodPressure: activeCase?.bloodPressure || activeCase?.blood_pressure || "120/80",
                        cholesterol: activeCase?.cholesterol ?? 200,
                        heartRate: activeCase?.heartRate ?? activeCase?.heart_rate ?? 75,
                        diabetes: activeCase?.diabetes || "No",
                        smoking: activeCase?.smoking || "No",
                    },
                },
            });
            setAssessedCase({ ...activeCase, ...result, riskLevel: result.risk_level, model_name: "multimodal_fusion" });
            setRealPatients((current) => current.map((record) =>
                (record.patientId || record.patient_id || record._id || record.id) === activePatientId
                    ? { ...record, ...result, riskLevel: result.risk_level, model_name: "multimodal_fusion" }
                    : record
            ));
        } catch (requestError) {
            setAssessmentError(requestError.message || "Multimodal fusion prediction could not be completed.");
        } finally {
            setMultimodalLoading(false);
        }
    };

    const doctorName = currentUser?.full_name || currentUser?.name || "Clinical team";
    const patientName = activeCase?.name || activeCase?.patientName || "No patient selected";
    const patientAge = activeCase?.age ?? "—";
    const patientGender = activeCase?.gender || activeCase?.sex || "—";
    const patientBp = activeCase?.bloodPressure || activeCase?.blood_pressure || "—";
    const patientChol = activeCase?.cholesterol ?? "—";
    const patientHr = activeCase?.heartRate ?? activeCase?.heart_rate ?? "—";

    // Real DNN risk score (Point 8)
    const riskScore = activeCase?.risk_score !== undefined && activeCase?.risk_score !== null
        ? Math.round(activeCase.risk_score * 100)
        : null;
    const hasRiskScore = riskScore !== null;

    const riskLevel = activeCase?.riskLevel || activeCase?.risk_level || "Pending assessment";
    const riskClass = riskLevel.toLowerCase().includes("high") ? "high"
        : riskLevel.toLowerCase().includes("moderate") ? "moderate"
            : riskLevel.toLowerCase().includes("low") ? "optimal" : "pending";
    const dashboardData = useMemo(() => ({
        assessment: {
            prediction: riskLevel,
            riskScore: riskScore ?? "--",
            model: activeCase?.model_name || "Cardiovascular Risk Model",
        },
        explainability: explainability ? {
            method: explainability.method || explainMethod,
            status: "Live",
            topFeatures: explainability.features || [],
        } : { method: explainMethod, status: "Unavailable", topFeatures: [] },
        ecg: latestEcg ? {
            status: latestEcg.risk_level || "Analyzed",
            heartRate: latestEcg.heart_rate_bpm,
            rhythm: latestEcg.rhythm_classification,
            signalQuality: "12-Lead Filtered",
            metrics: latestEcg.metrics,
            findings: latestEcg.clinical_findings,
        } : null,
    }), [activeCase?.model_name, explainability, explainMethod, latestEcg, riskLevel, riskScore]);

    return (
        <div className="doctor-dashboard-container">
            {/* Doctor Portal Header */}
            <div className="doctor-hero-card">
                <div className="doctor-hero-left">
                    <div className="doctor-icon-box">🩺</div>
                    <div>
                        <div className="doctor-badge-row">
                            <span className="doctor-portal-tag">Cardiology Decision Support</span>
            <span className="doctor-license-tag">Clinical decision support</span>
                        </div>
                        <h2>{doctorName}</h2>
                        <p className="doctor-hero-sub">
                            Active Case Evaluation • AI-assisted risk prediction and explainability engine
                        </p>
                    </div>
                </div>

                <div className="doctor-case-badge">
                    <span className="case-title">ACTIVE PATIENT CASE</span>
                    <strong>{patientName}</strong>
                    <small>{patientAge} yrs • {patientGender} • BP {patientBp}</small>
                </div>
            </div>

            <div className="doctor-case-selector">
                {loadingPatients ? <span role="status">Loading patient cases…</span> : null}
                {patientError ? <span role="alert">{patientError}</span> : null}
                {!loadingPatients && !patientError && realPatients.length === 0 ? <span>No patient records are available yet.</span> : null}
                {realPatients.length > 0 && (
                    <>
                    <label className="doctor-case-selector-label" htmlFor="doctor-patient-case">Select patient case</label>
                        <select
                            id="doctor-patient-case"
                            value={selectedPatientId}
                            onChange={(e) => setSelectedPatientId(e.target.value)}
                        >
                            {realPatients.map((p) => {
                                const pId = p.patientId || p.patient_id || p._id || p.id;
                                const pRisk = p.riskLevel || p.risk_level || "Pending";
                                return (
                                    <option key={pId} value={pId}>
                                        {p.name || p.patientId || pId} ({p.age ?? "—"}y, {p.gender || p.sex || "—"}) — {pRisk} {p.risk_score != null ? `(${Math.round(p.risk_score * 100)}%)` : ""}
                                    </option>
                                );
                            })}
                        </select>
                        <span>{realPatients.length} patient case{realPatients.length === 1 ? "" : "s"}</span>
                    </>
                )}
            </div>

            {/* Doctor Navigation Subtabs */}
            <div className="doctor-subtabs-bar">
                <button
                    type="button"
                    className={`doctor-tab-btn ${doctorTab === "diagnostic" ? "active" : ""}`}
                    onClick={() => setDoctorTab("diagnostic")}
                >
                    📊 Diagnostic Risk & ECG
                </button>
                <button
                    type="button"
                    className={`doctor-tab-btn ${doctorTab === "explainability" ? "active" : ""}`}
                    onClick={() => setDoctorTab("explainability")}
                >
                    🔬 SHAP &amp; LIME Explainability (XAI)
                </button>
                <button
                    type="button"
                    className={`doctor-tab-btn ${doctorTab === "report" ? "active" : ""}`}
                    onClick={() => setDoctorTab("report")}
                >
                    📄 Clinical Decision Report
                </button>
            </div>

            {/* Tab 1: Diagnostic Risk & ECG */}
            {doctorTab === "diagnostic" && (
                <div className="doctor-tab-content">
                    {/* Top Diagnostic Summary Grid */}
                    <div className="doctor-risk-grid">
                        <div className="doctor-card risk-gauge-card">
                            <span className="card-kicker">DNN PREDICTION ENGINE</span>
                            <h3>CVD Risk Stratification</h3>
                            <div className="gauge-display">
                                <div className="gauge-number">{hasRiskScore ? `${riskScore}%` : "—"}</div>
                                <div className="gauge-meta">
                                    <span className={`risk-level-badge ${riskClass}`}>
                                        ● {riskLevel}
                                    </span>
                                    <small>Model: {activeCase?.model_name || "not recorded"}</small>
                                </div>
                            </div>
                            {activeCase && (
                                <div style={{ display: "flex", gap: "10px", flexWrap: "wrap" }}>
                                    <button type="button" className="secondary-btn doctor-assess-btn" onClick={handleAssessment} disabled={assessmentLoading}>
                                        {assessmentLoading ? "Running assessment…" : "Run clinical assessment"}
                                    </button>
                                    {latestEcg?.ecg_recording_id && (
                                        <button type="button" className="primary-btn doctor-assess-btn" onClick={handleMultimodalAssessment} disabled={multimodalLoading}>
                                            {multimodalLoading ? "Fusing models…" : "⚡ Run Multimodal Fusion (Clinical + ECG)"}
                                        </button>
                                    )}
                                </div>
                            )}
                            {assessmentError && <p className="form-error" role="alert">{assessmentError}</p>}
                            <p className="gauge-explanation">
                                {hasRiskScore
                                    ? "Risk score from the stored patient assessment. Review source data and model details before clinical use."
                                    : "No model assessment is available for this patient yet."}
                            </p>
                        </div>

                        <div className="doctor-card clinical-vitals-card">
                            <span className="card-kicker">CLINICAL BIOMARKERS</span>
                            <h3>Baseline Laboratory Values</h3>
                            <div className="biomarkers-grid">
                                <div className="biomarker-item">
                                    <span className="bio-name">Systolic / Diastolic BP</span>
                                    <strong>{patientBp} mmHg</strong>
                                </div>

                                <div className="biomarker-item">
                                    <span className="bio-name">Total Cholesterol</span>
                                    <strong>{patientChol} mg/dL</strong>
                                </div>

                                <div className="biomarker-item">
                                    <span className="bio-name">Resting Heart Rate</span>
                                    <strong>{patientHr} BPM</strong>
                                </div>

                                <div className="biomarker-item">
                                    <span className="bio-name">Diabetes History</span>
                                    <strong>{activeCase?.diabetes ?? "—"}</strong>
                                </div>
                            </div>
                        </div>
                    </div>

                    {/* ECG Analysis Component */}
                    <div className="doctor-card" style={{ marginTop: "24px" }}>
                        <EcgAnalysis ecg={dashboardData.ecg || { status: "No ECG data" }} />
                        {latestEcg && (
                            <div style={{ marginTop: "14px", padding: "14px", background: "#f8fafc", borderRadius: "10px", border: "1px solid #e2e8f0" }}>
                                <div style={{ display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: "8px", marginBottom: "8px" }}>
                                    <strong style={{ fontSize: "13.5px", color: "#0f172a" }}>
                                        Automated ECG Biomarkers ({latestEcg.risk_level} &middot; {Math.round(latestEcg.risk_score * 100)}%)
                                    </strong>
                                    {latestEcg.metrics && (
                                        <span style={{ fontSize: "12px", color: "#475569" }}>
                                            QRS: {latestEcg.metrics.qrs_duration_ms} ms &middot; QTc: {latestEcg.metrics.qtc_interval_ms} ms &middot; HRV SDNN: {latestEcg.metrics.hrv_sdnn_ms} ms
                                        </span>
                                    )}
                                </div>
                                {Array.isArray(latestEcg.clinical_findings) && latestEcg.clinical_findings.length > 0 && (
                                    <ul style={{ margin: "4px 0 0 18px", fontSize: "13px", color: "#334155" }}>
                                        {latestEcg.clinical_findings.map((finding, idx) => (
                                            <li key={idx}>{finding}</li>
                                        ))}
                                    </ul>
                                )}
                            </div>
                        )}
                    </div>
                </div>
            )}

            {/* Tab 2: SHAP & LIME Explainability */}
            {doctorTab === "explainability" && (
                <div className="doctor-tab-content">
                    <div className="doctor-card">
<<<<<<< Updated upstream
                        <h3>SHAP (SHapley Additive exPlanations) Diagnostic Attribution</h3>
                        <p className="doctor-explainability-intro">
                            Stored, signed feature attributions for the selected patient assessment, when available.
                        </p>
                        {explainability?.method_detail && (
                            <p className="doctor-explainability-method">Attribution method: {explainability.method_detail}</p>
                        )}
=======
                        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: "12px" }}>
                            <div>
                                <h3>{explainMethod} Diagnostic Attribution</h3>
                                <p className="doctor-explainability-intro">
                                    Stored feature attributions for the selected patient assessment, when available.
                                </p>
                            </div>
                            <div style={{ display: "flex", gap: "8px" }}>
                                {["SHAP", "LIME"].map((m) => (
                                    <button
                                        key={m}
                                        type="button"
                                        className={explainMethod === m ? "primary-btn" : "secondary-btn"}
                                        style={{ padding: "6px 14px", fontSize: "12px" }}
                                        onClick={() => setExplainMethod(m)}
                                    >
                                        {m}
                                    </button>
                                ))}
                            </div>
                        </div>
>>>>>>> Stashed changes
                        {explainabilityLoading && <p role="status">Loading feature attributions…</p>}
                        {explainabilityError && <p className="form-error" role="alert">{explainabilityError}</p>}
                        {!explainabilityLoading && !explainabilityError && explainability?.features?.length === 0 && (
                            <p>No stored feature attributions are available for this patient yet.</p>
                        )}
                        <ShapChart features={dashboardData.explainability.topFeatures} method={dashboardData.explainability.method} />
                        <ShapWaterfall
                            points={explainability?.waterfall_points}
                            predictionScore={explainability?.risk_score}
                        />
                    </div>
                </div>
            )}

            {/* Tab 3: Clinical Decision Report */}
            {doctorTab === "report" && (
                <div className="doctor-tab-content">
                    <div className="doctor-card">
                        <AIReport patient={activeCase} testData={dashboardData} />
                    </div>
                </div>
            )}
        </div>
    );
};

export default DoctorDashboardView;
// CVD-XAI clinician dashboard integration update
