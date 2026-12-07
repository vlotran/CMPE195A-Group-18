/**
 * API Service Layer
 *
 * EXISTING endpoints are untouched.
 * the endpoints added at the bottom for configuration CRUD:
 *  - createConfiguration()
 *  - updateConfiguration()
 *  - deleteConfiguration()
 *  - activateConfiguration()
 */

// Backend URL comes from frontend/.env (see frontend/.env.example).
// Falls back to a local backend instead of a hardcoded public tunnel URL.
const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || "http://localhost:8000";
if (!import.meta.env.VITE_API_BASE_URL) {
    console.warn("[api] VITE_API_BASE_URL not set: using http://localhost:8000. Copy frontend/.env.example to frontend/.env.");
}

//  AUTH TOKEN 
// The token from /api/auth/login is kept in the browser and sent with every
// request as "Authorization: Bearer <token>".
//   "Remember me" checked   -> localStorage   (survives closing the browser;
//                                          the backend still ends it after 6 h)
//   "Remember me" unchecked -> sessionStorage (cleared when the browser closes)
// Storage access is wrapped in try/catch: it can throw in private windows.
const TOKEN_KEY = "hydrogarden_token";

export function getToken() {
    try {
        return localStorage.getItem(TOKEN_KEY) || sessionStorage.getItem(TOKEN_KEY);
    } catch {
        return null;
    }
}

function saveToken(token, remember) {
    clearToken();   // never keep one in both places
    try {
        (remember ? localStorage : sessionStorage).setItem(TOKEN_KEY, token);
    } catch {
        // storage blocked: login still works until the page is refreshed
    }
}

export function clearToken() {
    try {
        localStorage.removeItem(TOKEN_KEY);
        sessionStorage.removeItem(TOKEN_KEY);
    } catch {
        // ignore
    }
}

// App.jsx listens for this to send the user back to the landing page when the
// backend rejects the token (expired after 6 h, or logged out elsewhere)
export const AUTH_EXPIRED_EVENT = "auth:expired";

async function fetchJSON(endpoint, options = {}) {
    const token = getToken();
    // build headers last. Before, `...options` came after `headers`,
    // so passing options.headers silently dropped Content-Type
    const response = await fetch(`${API_BASE_URL}${endpoint}`, {
        ...options,
        headers: {
            "Content-Type": "application/json",
            ...(token ? { Authorization: `Bearer ${token}` } : {}), 
            ...(options.headers || {}),
        },
    });

    if (!response.ok) {
        let message = `Request failed with status ${response.status}`;
        try {
            const errorData = await response.json();
            if (typeof errorData?.detail === "string") {
                message = errorData.detail;
            } else if (Array.isArray(errorData?.detail)) {
                // FastAPI validation errors (422) arrive as a list
                message = errorData.detail
                    .map((d) => String(d.msg).replace(/^Value error, /, ""))
                    .join(". ");
            }
        } catch {
            // ignore JSON parse errors
        }

        // a rejected token means the session is over. Login itself also
        // returns 401 (wrong password), but there is no token yet in that case
        if (response.status === 401 && token) {
            clearToken();
            window.dispatchEvent(new Event(AUTH_EXPIRED_EVENT));
        }
        // NEW: callers can tell "login rejected" (401) from "Pi unreachable".
        // A network failure (Pi off or restarting) throws before this, with no status
        const error = new Error(message);
        error.status = response.status;
        throw error;
    }

    return response.json();
}

//  AUTH 
// Backend: backend/src/api/routes/auth.py

/** POST /api/auth/register: create an account (gets copies of the example profiles) */
export async function registerUser({ name, email, password }) {
    return fetchJSON("/api/auth/register", {
        method: "POST",
        body: JSON.stringify({ name, email, password }),
    });
}

/** POST /api/auth/login: on success the token is saved, returns the user */
export async function loginUser({ email, password, remember }) {
    const result = await fetchJSON("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({ email, password }),
    });
    saveToken(result.token, remember);
    return result.user;
}

/**
 * POST /api/auth/password-reset/request: email a 6-digit reset code.
 * The backend answers the same whether or not the email has an account.
 */
export async function requestPasswordReset(email) {
    return fetchJSON("/api/auth/password-reset/request", {
        method: "POST",
        body: JSON.stringify({ email }),
    });
}

/**
 * POST /api/auth/password-reset/confirm: check the code and set the new password.
 * The backend signs out every session of the account, so the saved token
 * (if signed in) is forgotten here too.
 */
export async function confirmPasswordReset({ email, code, newPassword }) {
    const result = await fetchJSON("/api/auth/password-reset/confirm", {
        method: "POST",
        body: JSON.stringify({ email, code, new_password: newPassword }),
    });
    clearToken();
    return result;
}

/**
 * POST /api/auth/email-change/request: check the password and email a 6-digit
 * code to the NEW address. Throws e.g. "Incorrect password" (403),
 * "An account with this email already exists." (409) or "Please wait 42s..." (429).
 */
export async function requestEmailChange({ newEmail, password }) {
    return fetchJSON("/api/auth/email-change/request", {
        method: "POST",
        body: JSON.stringify({ new_email: newEmail, password }),
    });
}

/**
 * POST /api/auth/email-change/confirm: check the code and switch the account
 * to the new email. Returns the updated user; the user stays signed in.
 */
export async function confirmEmailChange(code) {
    return fetchJSON("/api/auth/email-change/confirm", {
        method: "POST",
        body: JSON.stringify({ code }),
    });
}

/** POST /api/auth/logout: ends the session on the server, then forgets the token */
export async function logoutUser() {
    try {
        await fetchJSON("/api/auth/logout", { method: "POST" });
    } finally {
        clearToken();   // log out locally even if the backend can't be reached
    }
}

/**
 * DELETE /api/auth/me: delete this account and everything it owns.
 * Needs the account password again. A wrong password throws "Incorrect password"
 * (403) and the user stays logged in. The token is forgotten only after the
 * backend confirms the delete.
 */
export async function deleteAccount(password) {
    await fetchJSON("/api/auth/me", {
        method: "DELETE",
        body: JSON.stringify({ password }),
    });
    clearToken();
}

/** GET /api/auth/me: who is logged in (throws if the saved token is invalid) */
export async function fetchCurrentUser() {
    return fetchJSON("/api/auth/me");
}

// HEALTH & SYSTEM
export async function fetchHealth() {
    return fetchJSON("/api/health");
}

export async function fetchSystemStatus() {
    return fetchJSON("/api/status");
}

// SENSORS
export async function fetchCurrentReadings() {
    return fetchJSON("/api/sensors/current");
}

export async function fetchLatestReadings() {
    return fetchJSON("/api/sensors/latest");
}

export async function fetchHistoricalData({
    hours = 24,
    limit = 200,
    sensorType = null,
} = {}) {
    const params = new URLSearchParams();
    params.set("hours", String(hours));
    params.set("limit", String(limit));
    if (sensorType) {
        params.set("sensor_type", sensorType);
    }
    return fetchJSON(`/api/sensors/historical?${params.toString()}`);
}

export async function fetchSensorStatus() {
    return fetchJSON("/api/sensors/status");
}

// ACTUATORS (shared physical Raspberry Pi)
export async function fetchActuatorState() {
    return fetchJSON("/api/actuators/");
}

export async function setActuatorState(actuator, on) {
    return fetchJSON(`/api/actuators/${actuator}/state`, {
        method: "POST",
        body: JSON.stringify({ on }),
    });
}

export async function saveLightSchedule(schedule) {
    return fetchJSON("/api/actuators/light-schedule", {
        method: "PUT",
        body: JSON.stringify(schedule),
    });
}

export async function setAutomaticControl(enabled) {
    return fetchJSON(`/api/actuators/automatic?enabled=${enabled}`, {
        method: "POST",
    });
}

// DOSING (shared ESP32 dosing board). Backend: backend/src/api/routes/dosing.py
export async function fetchDosingState() {
    return fetchJSON("/api/dosing/");
}

/** pump: "ph_down" | "ph_up" | "nutrient_a" | "nutrient_b" | "nutrients" (A then B) */
export async function startDose(pump, ml) {
    return fetchJSON("/api/dosing/dose", {
        method: "POST",
        body: JSON.stringify({ pump, ml }),
    });
}

export async function stopDosing() {
    return fetchJSON("/api/dosing/stop", { method: "POST" });
}

export async function setAutomaticDosing({ ph, nutrients }) {
    return fetchJSON("/api/dosing/automatic", {
        method: "PUT",
        body: JSON.stringify({ ph, nutrients }),
    });
}

/** The user checked that Base A / Base B went in although the board never confirmed it */
export async function confirmNutrientAdded() {
    return fetchJSON("/api/dosing/nutrient-added", { method: "POST" });
}

/** Add whichever of Base A / Base B is behind; the Pi works out the amount */
export async function balanceNutrients() {
    return fetchJSON("/api/dosing/balance", { method: "POST" });
}

export async function resetDosingShutoff() {
    return fetchJSON("/api/dosing/reset", { method: "POST" });
}

// NEW: dosing access. Dosing is locked until an admin's code is entered.
// Both return the dosing state (with its "access" object), like the actions above.

/** "Get the code": the backend emails a 6-digit code to every admin */
export async function requestDosingCode() {
    return fetchJSON("/api/dosing/access/request", { method: "POST" });
}

/** The code an admin passed on; correct = dosing unlocked for this account */
export async function verifyDosingCode(code) {
    return fetchJSON("/api/dosing/access/verify", {
        method: "POST",
        body: JSON.stringify({ code }),
    });
}

// CAMERA
export async function fetchCameraStatus() {
    return fetchJSON("/api/camera/status");
}

export async function fetchCameraStreamToken() {
    return fetchJSON("/api/camera/stream-token", { method: "POST" });
}

export async function fetchAllConfigurations() {
    return fetchJSON("/api/configurations/");
}

export async function fetchActiveConfiguration() {
    return fetchJSON("/api/configurations/active");
}
/**
 * CONFIGURATIONS - CRUD
 * These call the backend endpoints in: backend/src/api/routes/configurations.py
 */

/**
 * Create a new threshold configuration profile
 * POST /api/configurations/
 *
 * @param {Object} configData - { name, description?, ph_min, ph_max, temp_min, temp_max, humidity_min, humidity_max }
 * @returns {Object} The created configuration with its new ID
 */
export async function createConfiguration(configData) {
    return fetchJSON("/api/configurations/", {
        method: "POST",
        body: JSON.stringify(configData),
    });
}

/**
 * Update an existing threshold configuration (partial update)
 * PATCH /api/configurations/{id}
 *
 * @param {number} configId - The ID of the configuration to update
 * @param {Object} updateData - Only the fields you want to change
 * @returns {Object} The updated configuration
 */
export async function updateConfiguration(configId, updateData) {
    return fetchJSON(`/api/configurations/${configId}`, {
        method: "PATCH",
        body: JSON.stringify(updateData),
    });
}

/**
 * Delete a threshold configuration profile
 * DELETE /api/configurations/{id}
 * NOTE: Backend rejects deletion of the active profile.
 *
 * @param {number} configId - The ID to delete
 */
export async function deleteConfiguration(configId) {
    return fetchJSON(`/api/configurations/${configId}`, {
        method: "DELETE",
    });
}

/**
 * Set a configuration as the active profile
 * POST /api/configurations/{id}/activate
 *
 * @param {number} configId - The ID to activate
 */
export async function activateConfiguration(configId) {
    return fetchJSON(`/api/configurations/${configId}/activate`, {
        method: "POST",
    });
}

export async function fetchDashboardBootstrap() {
    const [systemStatus, latestReadings, activeConfiguration] =
        await Promise.all([
            fetchSystemStatus(),
            fetchLatestReadings(),
            fetchActiveConfiguration(),
        ]);
    return { systemStatus, latestReadings, activeConfiguration };
}

// unreadOnly -> only alerts the user hasn't closed yet
export async function getAlerts({ severity, limit = 20, unreadOnly = false } = {}) {
    const params = new URLSearchParams({ limit: String(limit) });
    if (severity) params.set("severity", severity);
    if (unreadOnly) params.set("unread_only", "true");
    // goes through fetchJSON so the login token is sent (alerts are per user)
    return fetchJSON(`/api/alerts/?${params}`);
}

// mark one alert as read (backend: PATCH /api/alerts/{id}/read)
export async function markAlertRead(alertId) {
    return fetchJSON(`/api/alerts/${alertId}/read`, { method: "PATCH" });
}

// remove one alert from this user's list (backend keeps it as history)
export async function dismissAlert(alertId) {
    return fetchJSON(`/api/alerts/${alertId}/dismiss`, { method: "PATCH" });
}

//  "Clear all". severity -> only that type; maxId -> skip alerts newer than
// this, so one raised after the panel loaded isn't cleared unseen
export async function dismissAlerts({ severity, maxId } = {}) {
    const params = new URLSearchParams();
    if (severity) params.set("severity", severity);
    if (maxId != null) params.set("max_id", String(maxId));
    const query = params.toString();
    return fetchJSON(`/api/alerts/dismiss${query ? `?${query}` : ""}`, { method: "PATCH" });
}
