import React, { useEffect, useState } from "react";
import { Navigate, useLocation } from "react-router-dom";
import { getCurrentUser, getSessionExpiry, isAuthenticated, logout } from "../services/authService";
import { HridayaShieldIcon } from "./HridayaLogo";

const ProtectedRoute = ({ children }) => {
    const location = useLocation();
    const [status, setStatus] = useState("checking");
    const [attempt, setAttempt] = useState(0);

    useEffect(() => {
        let active = true;
        setStatus("checking");

        const verifySession = async () => {
            if (!isAuthenticated()) {
                logout();
                if (active) setStatus("signed-out");
                return;
            }
            try {
                const user = await getCurrentUser();
                if (active) setStatus(user ? "verified" : "signed-out");
            } catch {
                if (active) setStatus("unavailable");
            }
        };

        verifySession();
        return () => { active = false; };
    }, [attempt]);

    useEffect(() => {
        const signOut = () => {
            logout();
            setStatus("signed-out");
        };
        const handleStorage = (event) => {
            if (event.key === null || ["cvd_xai_access_token", "cvd_token", "cvd_xai_session_expires_at"].includes(event.key)) {
                if (!isAuthenticated()) signOut();
                else setAttempt((value) => value + 1);
            }
        };
        window.addEventListener("cvd-xai:unauthorized", signOut);
        window.addEventListener("storage", handleStorage);
        return () => {
            window.removeEventListener("cvd-xai:unauthorized", signOut);
            window.removeEventListener("storage", handleStorage);
        };
    }, []);

    useEffect(() => {
        if (status !== "verified") return;
        const expiry = getSessionExpiry();
        if (expiry === null) return;
        let timer;
        const checkExpiry = () => {
            if (!isAuthenticated()) {
                logout();
                setStatus("signed-out");
            } else {
                timer = window.setTimeout(checkExpiry, Math.min(Math.max(expiry - Date.now(), 0), 2147483647));
            }
        };
        checkExpiry();
        return () => window.clearTimeout(timer);
    }, [status]);

    if (status === "checking" || status === "unavailable") {
        return (
            <div className="auth-page">
                <div className="auth-card auth-loading-card" role="status">
                    <div style={{ display: "flex", justifyContent: "center", marginBottom: "12px" }}>
                        <HridayaShieldIcon size={46} />
                    </div>
                    <h2>{status === "checking" ? "Checking secure session" : "Unable to verify session"}</h2>
                    <p>{status === "checking" ? "Please wait while your session is verified." : "Check your connection and try again."}</p>
                    {status === "unavailable" && (
                        <button className="primary-btn auth-btn" onClick={() => setAttempt((value) => value + 1)}>Retry</button>
                    )}
                </div>
            </div>
        );
    }

    if (status === "signed-out") {
        return <Navigate to="/login" replace state={{ from: location.pathname + location.search + location.hash }} />;
    }
    return children;
};

export default ProtectedRoute;
