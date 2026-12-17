import React, { useEffect, useState } from "react";
import { fetchGlobalShapImportance } from "../services/dashboardService";

const GlobalShapImportance = () => {
    const [features, setFeatures] = useState([]);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState("");

    useEffect(() => {
        let active = true;
        fetchGlobalShapImportance({ modelName: "clinical_dnn", limit: 8 })
            .then((result) => {
                if (active) setFeatures(result.features);
            })
            .catch((requestError) => {
                if (active) setError(requestError.message || "Cohort feature importance could not be loaded.");
            })
            .finally(() => {
                if (active) setLoading(false);
            });

        return () => { active = false; };
    }, []);

    const maxImportance = Math.max(...features.map((feature) => Number(feature.mean_abs_shap)), 0.0001);

    return (
        <section className="global-shap-card" aria-labelledby="global-shap-title">
            <div className="global-shap-heading">
                <div>
                    <span className="welcome-label">COHORT EXPLAINABILITY</span>
                    <h3 id="global-shap-title">Global SHAP Feature Importance</h3>
                    <p>Mean absolute contribution across stored clinical model assessments.</p>
                </div>
                <span className="global-shap-model">clinical_dnn</span>
            </div>

            {loading && <p role="status">Loading cohort importance…</p>}
            {!loading && error && <p className="form-error" role="alert">{error}</p>}
            {!loading && !error && features.length === 0 && (
                <p className="global-shap-empty">No stored clinical model attributions are available yet.</p>
            )}
            {!loading && !error && features.length > 0 && (
                <ol className="global-shap-list">
                    {features.map((feature) => {
                        const value = Number(feature.mean_abs_shap);
                        const width = Math.max(2, (value / maxImportance) * 100);
                        return (
                            <li key={feature.feature}>
                                <span className="global-shap-name">{feature.feature}</span>
                                <span className="global-shap-track" aria-hidden="true">
                                    <i style={{ width: `${width}%` }} />
                                </span>
                                <span className="global-shap-value">{value.toFixed(4)}</span>
                            </li>
                        );
                    })}
                </ol>
            )}
            <p className="global-shap-note">Cohort averages describe model behavior across records; they do not explain an individual patient prediction.</p>
        </section>
    );
};

export default GlobalShapImportance;
