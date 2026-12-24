export const validateEmail = (value) => {
    const email = String(value || "").trim();
    if (!email) return "Please enter your email.";
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) return "Please enter a valid email address.";
    return "";
};
