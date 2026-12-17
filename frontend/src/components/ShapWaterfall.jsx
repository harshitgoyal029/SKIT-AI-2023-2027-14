import React, { useMemo } from "react";

const clamp = (value, minimum, maximum) => Math.min(maximum, Math.max(minimum, value));

const ShapWaterfall = ({ points = [], predictionScore = null }) => {
    const rows = useMemo(() => {
        if (!Array.isArray(points) || points.length < 2) return [];

        return points
            .filter((point) => Number.isFinite(Number(point?.running_score)))
            .map((point, index) => ({
                step: Number.isInteger(point.step) ? point.step : index,
                feature: String(point.feature || `Feature ${index}`),
                contribution: Number(point.contribution) || 0,
                runningScore: Number(point.running_score),
            }));
    }, [points]);

    const scale = useMemo(() => {
        const values = rows.map((row) => row.runningScore);
        if (Number.isFinite(Number(predictionScore))) values.push(Number(predictionScore));
        return { minimum: Math.min(0, ...values), maximum: Math.max(1, ...values) };
    }, [predictionScore, rows]);

    if (rows.length < 2) return null;

    const range = scale.maximum - scale.minimum || 1;
    const position = (value) => clamp(((value - scale.minimum) / range) * 100, 0, 100);

    return (
        <section className="shap-waterfall" aria-label="Cumulative feature attribution waterfall">
            <div className="shap-waterfall-heading">
                <div>
                    <h4>Attribution path</h4>
                    <p>Starting from the model baseline, signed feature values accumulate toward the prediction.</p>
                </div>
                {Number.isFinite(Number(predictionScore)) && (
                    <strong>Prediction {(Number(predictionScore) * 100).toFixed(1)}%</strong>
                )}
            </div>

            <div className="shap-waterfall-axis" aria-hidden="true">
                <span>{(scale.minimum * 100).toFixed(0)}%</span>
                <span>{((scale.minimum + scale.maximum) * 50).toFixed(0)}%</span>
                <span>{(scale.maximum * 100).toFixed(0)}%</span>
            </div>
            <ol className="shap-waterfall-rows">
                {rows.map((row, index) => {
                    const previous = index === 0 ? row.runningScore : rows[index - 1].runningScore;
                    const left = position(Math.min(previous, row.runningScore));
                    const right = position(Math.max(previous, row.runningScore));
                    const positive = row.contribution >= 0;
                    return (
                        <li className="shap-waterfall-row" key={`${row.step}-${row.feature}`}>
                            <span className="shap-waterfall-feature">{row.feature}</span>
                            <span className="shap-waterfall-track" aria-hidden="true">
                                <i
                                    className={`shap-waterfall-bar ${positive ? "positive" : "negative"}`}
                                    style={{ left: `${left}%`, width: `${Math.max(1, right - left)}%` }}
                                />
                            </span>
                            <span className={`shap-waterfall-value ${positive ? "positive" : "negative"}`}>
                                {index === 0 ? `${(row.runningScore * 100).toFixed(1)}% baseline` : `${positive ? "+" : "−"}${Math.abs(row.contribution).toFixed(3)}`}
                            </span>
                        </li>
                    );
                })}
            </ol>
            <p className="shap-waterfall-footnote">
                The cumulative attribution endpoint may differ slightly from the model prediction because attribution values are approximate.
            </p>
        </section>
    );
};

export default ShapWaterfall;
