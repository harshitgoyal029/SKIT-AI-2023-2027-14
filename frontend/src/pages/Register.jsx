import React, { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { register } from "../services/authService";
import { HridayaShieldIcon } from "../components/HridayaLogo";
import PasswordField from "../components/PasswordField";
import { validateEmail } from "../services/authFormValidation";

const Register = () => {
    const navigate = useNavigate();
    const [formData, setFormData] = useState({
        name: "",
        email: "",
        password: "",
        confirmPassword: "",
    });
    const [error, setError] = useState("");
    const [fieldErrors, setFieldErrors] = useState({});
    const [loading, setLoading] = useState(false);

    const handleChange = (event) => {
        const { name } = event.target;
        setFieldErrors((current) => ({ ...current, [name]: "", ...(name === "password" ? { confirmPassword: "" } : {}) }));
        setFormData((current) => ({
            ...current,
            [event.target.name]: event.target.value,
        }));
        setError("");
    };

    const handleSubmit = async (event) => {
        event.preventDefault();
        setError("");

        const errors = {
            name: formData.name.trim().length < 2 ? "Please enter your full name." : "",
            email: validateEmail(formData.email),
            password: formData.password.length < 8 ? "Password must contain at least 8 characters." : "",
            confirmPassword: !formData.confirmPassword || formData.password !== formData.confirmPassword ? "Passwords do not match." : "",
        };
        setFieldErrors(errors);
        if (Object.values(errors).some(Boolean)) return;

        setLoading(true);

        try {
            const response = await register(formData);
            navigate("/login", {
                replace: true,
                state: { message: response?.message || "Account created successfully. You can now sign in." },
            });
        } catch (requestError) {
            setError(requestError.message || "Unable to create the account.");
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
                    <h1>Create Account</h1>
                    <p>Register for Hridaya Rakshak AI clinical system</p>
                </div>

                {error && <div className="form-error" role="alert" aria-live="assertive">⚠ {error}</div>}

                <form onSubmit={handleSubmit} noValidate aria-busy={loading}>
                    <div className="form-group">
                        <label htmlFor="register-name">Full Name</label>
                        <input
                            id="register-name"
                            type="text"
                            maxLength={150}
                            name="name"
                            autoComplete="name"
                            placeholder="Enter your full name"
                            value={formData.name}
                            onChange={handleChange}
                            disabled={loading}
                            aria-invalid={Boolean(fieldErrors.name)}
                            aria-describedby={fieldErrors.name ? "register-name-error" : undefined}
                        />
                        {fieldErrors.name && <small className="field-error" id="register-name-error">{fieldErrors.name}</small>}
                    </div>

                    <div className="form-group">
                        <label htmlFor="register-email">Email</label>
                        <input
                            id="register-email"
                            type="email"
                            maxLength={254}
                            name="email"
                            autoComplete="email"
                            placeholder="Enter your email"
                            value={formData.email}
                            onChange={handleChange}
                            disabled={loading}
                            aria-invalid={Boolean(fieldErrors.email)}
                            aria-describedby={fieldErrors.email ? "register-email-error" : undefined}
                        />
                        {fieldErrors.email && <small className="field-error" id="register-email-error">{fieldErrors.email}</small>}
                    </div>

                    <PasswordField id="register-password" name="password" autoComplete="new-password"
                        placeholder="Minimum 8 characters" value={formData.password} onChange={handleChange}
                        disabled={loading} error={fieldErrors.password} />
                    <PasswordField id="register-confirm-password" label="Confirm Password" name="confirmPassword"
                        autoComplete="new-password" placeholder="Re-enter your password" value={formData.confirmPassword}
                        onChange={handleChange} disabled={loading} error={fieldErrors.confirmPassword} />

                    <button type="submit" className="primary-btn auth-btn" disabled={loading}>
                        {loading ? "Creating account..." : "Create Account"}
                    </button>
                </form>

                <div className="auth-footer">
                    <span>Already have an account?</span>
                    <Link to="/login">Sign In</Link>
                </div>
            </div>
        </div>
    );
};

export default Register;
