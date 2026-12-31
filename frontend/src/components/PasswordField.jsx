import React, { useState } from "react";

const PasswordField = ({ id, label = "Password", name, value, onChange, disabled, autoComplete, placeholder, error, maxLength = 128 }) => {
    const [visible, setVisible] = useState(false);
    const errorId = `${id}-error`;

    return (
        <div className="form-group">
            <label htmlFor={id}>{label}</label>
            <div className="password-field">
                <input
                    id={id}
                    type={visible ? "text" : "password"}
                    name={name}
                    value={value}
                    onChange={onChange}
                    disabled={disabled}
                    autoComplete={autoComplete}
                    placeholder={placeholder}
                    maxLength={maxLength}
                    aria-invalid={Boolean(error)}
                    aria-describedby={error ? errorId : undefined}
                />
                <button
                    type="button"
                    className="password-toggle"
                    onClick={() => setVisible((current) => !current)}
                    disabled={disabled}
                    aria-label={`${visible ? "Hide" : "Show"} ${label.toLowerCase()}`}
                    aria-pressed={visible}
                >
                    {visible ? "Hide" : "Show"}
                </button>
            </div>
            {error && <small className="field-error" id={errorId}>{error}</small>}
        </div>
    );
};

export default PasswordField;
