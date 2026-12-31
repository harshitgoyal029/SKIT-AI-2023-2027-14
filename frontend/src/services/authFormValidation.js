export const validateEmail = (value) => {
    const email = String(value || "").trim();
    if (!email) return "Please enter your email.";
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) return "Please enter a valid email address.";
    return "";
};

const protectedPaths = new Set([
    "/",
    "/dashboard",
    "/prediction-results",
    "/patient-registration",
    "/data-upload",
]);

export const getSafeReturnPath = (value) => {
    if (typeof value !== "string" || !value.startsWith("/") || value.startsWith("//") || /[\\\u0000-\u001f]/.test(value)) {
        return "/dashboard";
    }
    const pathname = value.split(/[?#]/, 1)[0];
    return protectedPaths.has(pathname) ? value : "/dashboard";
};
