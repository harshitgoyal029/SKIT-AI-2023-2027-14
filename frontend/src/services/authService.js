import { apiRequest } from "./api";

const TOKEN_KEY = "cvd_xai_access_token";
const USER_KEY = "cvd_xai_user";
const EXPIRY_KEY = "cvd_xai_session_expires_at";

export const login = async (email, password) => {
    const controller = new AbortController();
    const timeoutId = window.setTimeout(() => controller.abort(), 20000);
    let data;
    try {
        data = await apiRequest("/api/auth/login", {
            method: "POST",
            body: { email: email.trim().toLowerCase(), password },
            notifyUnauthorized: false,
            signal: controller.signal,
        });
    } catch (error) {
        if (controller.signal.aborted) {
            const timeoutError = new Error("Sign-in took too long. Check your connection and try again.");
            timeoutError.name = "TimeoutError";
            throw timeoutError;
        }
        throw error;
    } finally {
        window.clearTimeout(timeoutId);
    }

    if (!data?.access_token || !data?.user) {
        throw new Error("The sign-in response was incomplete. Please try again.");
    }

    logout();
    localStorage.setItem(TOKEN_KEY, data.access_token);
    localStorage.setItem(USER_KEY, JSON.stringify(data.user));
    if (data.expires_at) localStorage.setItem(EXPIRY_KEY, data.expires_at);
    // Mirror storage keys for backward compatibility across components
    localStorage.setItem("cvd_token", data.access_token);
    localStorage.setItem("cvd_user", JSON.stringify(data.user));
    if (data.user?.role) {
        localStorage.setItem("cvd_role", data.user.role);
    }

    return data;
};

export const register = async ({ name, email, password }) =>
    apiRequest("/api/auth/register", {
        method: "POST",
        notifyUnauthorized: false,
        body: {
            full_name: name.trim(),
            email: email.trim().toLowerCase(),
            password,
        },
    });

export const getCurrentUser = async () => {
    if (!isAuthenticated()) {
        logout();
        return null;
    }

    try {
        const user = await apiRequest("/api/auth/me");
        localStorage.setItem(USER_KEY, JSON.stringify(user));
        return user;
    } catch (error) {
        if (error.status === 401) {
            logout();
            return null;
        }

        throw error;
    }
};

export const getStoredUser = () => {
    try {
        const value = localStorage.getItem(USER_KEY) || localStorage.getItem("cvd_user");
        return value ? JSON.parse(value) : null;
    } catch {
        return null;
    }
};

export const getAccessToken = () => localStorage.getItem(TOKEN_KEY) || localStorage.getItem("cvd_token");

export const getSessionExpiry = () => {
    const expiry = Date.parse(localStorage.getItem(EXPIRY_KEY) || "");
    return Number.isFinite(expiry) ? expiry : null;
};

export const isAuthenticated = () => {
    const expiry = getSessionExpiry();
    return Boolean(getAccessToken()) && (expiry === null || Date.now() < expiry);
};

export const logout = () => {
    localStorage.removeItem(TOKEN_KEY);
    localStorage.removeItem(USER_KEY);
    localStorage.removeItem(EXPIRY_KEY);
    localStorage.removeItem("cvd_token");
    localStorage.removeItem("cvd_user");
    localStorage.removeItem("cvd_role");
    sessionStorage.removeItem("cvd_xai_patient");
};
