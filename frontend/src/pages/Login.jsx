import React, { useEffect, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { getStoredUser, isAuthenticated, login } from "../services/authService";
import { HridayaShieldIcon } from "../components/HridayaLogo";
import PasswordField from "../components/PasswordField";
import { getSafeReturnPath, validateEmail } from "../services/authFormValidation";

const Login = () => {
    const navigate = useNavigate();
    const location = useLocation();
    const [formData, setFormData] = useState({ email: "", password: "" });
    const [error, setError] = useState("");
    const [fieldErrors, setFieldErrors] = useState({});
    const [loading, setLoading] = useState(false);
    const [message, setMessage] = useState(location.state?.message || "");

    useEffect(() => {
        if (isAuthenticated() && getStoredUser()) {
            navigate(getSafeReturnPath(location.state?.from), { replace: true });
        }
    }, [navigate, location.state]);

    const handleChange = (event) => {
        setFieldErrors((current) => ({ ...current, [event.target.name]: "" }));
        setFormData((current) => ({
            ...current,
            [event.target.name]: event.target.value,
        }));
        setError("");
        setMessage("");
    };

    const handleSubmit = async (event) => {
        event.preventDefault();
        setError("");
        setMessage("");

        const errors = { email: validateEmail(formData.email), password: formData.password ? "" : "Please enter your password." };
        setFieldErrors(errors);
        if (Object.values(errors).some(Boolean)) return;

        setLoading(true);

        try {
            await login(formData.email, formData.password);
            navigate(getSafeReturnPath(location.state?.from), { replace: true });
        } catch (requestError) {
            setError(requestError.message || "Unable to sign in. Please try again.");
        } finally {
            setLoading(false);
        }
    };

    return (
        <div className="auth-page">
            <div className="auth-card">
                <div style={{ display: "flex", justifyContent: "center", marginBottom: "16px" }}>
                    <HridayaShieldIcon size={56} />
                </div>

                <div className="auth-header">
                    <h1>Hridaya Rakshak AI</h1>
                    <p>Sign in to your clinical account</p>
                </div>

                {message && <div className="form-success" role="status" aria-live="polite">✓ {message}</div>}
                {error && <div className="form-error" role="alert" aria-live="assertive">⚠ {error}</div>}

                <form onSubmit={handleSubmit} noValidate aria-busy={loading}>
                    <div className="form-group">
                        <label htmlFor="login-email">Email</label>
                        <input
                            id="login-email"
                            type="email"
                            maxLength={254}
                            name="email"
                            autoComplete="email"
                            placeholder="Enter your email"
                            value={formData.email}
                            onChange={handleChange}
                            disabled={loading}
                            aria-invalid={Boolean(fieldErrors.email)}
                            aria-describedby={fieldErrors.email ? "login-email-error" : undefined}
                        />
                        {fieldErrors.email && <small className="field-error" id="login-email-error">{fieldErrors.email}</small>}
                    </div>

                    <PasswordField id="login-password" name="password" autoComplete="current-password"
                        placeholder="Enter your password" value={formData.password} onChange={handleChange}
                        disabled={loading} error={fieldErrors.password} />

                    <button type="submit" className="primary-btn auth-btn" disabled={loading}>
                        {loading ? "Signing in..." : "Login"}
                    </button>
                </form>

                <div className="auth-footer">
                    <span>Don't have an account?</span>
                    <Link to="/register">Create Account</Link>
                </div>
            </div>
        </div>
    );
};

export default Login;
