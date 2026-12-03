/**
 * ChangeEmailDialog Component 
 *
 * Change the account email from the Account page:
 *  1. "form" - new email + current password -> Send code
 *              (the backend checks the password, that the email is free and
 *               that its domain can receive mail)
 *  2. "code" - "We sent a 6-digit code to *********asds@gmail.com" (the NEW
 *              address), enter it -> Confirm. Resend code after 60 seconds.
 *  3. "done" - "Email Updated"; OK calls onDone(updatedUser)
 *
 * The account keeps its old email until the code is confirmed, and a notice is
 * emailed to the old address afterwards. The user stays signed in.
 *
 * Props:
 *  - currentEmail
 *  - onClose():          Cancel / click outside
 *  - onDone(user):       OK after the change ({ id, name, email })
 */
import React, { useEffect, useState } from "react";
import { confirmEmailChange, requestEmailChange } from "../services/api.js";
import { maskEmail } from "../utils/maskEmail.js";
import "../styles/confirmDialog.css";        // .confirm-overlay, .confirm-box, ...
import "../styles/profileModal.css";         // .btn-cancel, .btn-save
import "../styles/deleteAccountDialog.css";  // password box + Show/Hide password
import "../styles/resetPasswordDialog.css";  // inputs, code box, resend link

const RESEND_SECONDS = 60;   // matches the backend's wait between codes

function ChangeEmailDialog({ currentEmail, onClose, onDone }) {
    const [step, setStep] = useState("form");
    const [newEmail, setNewEmail] = useState("");
    const [password, setPassword] = useState("");
    const [showPassword, setShowPassword] = useState(false);
    const [code, setCode] = useState("");
    const [updatedUser, setUpdatedUser] = useState(null);
    const [error, setError] = useState("");
    const [busy, setBusy] = useState(false);
    const [resendIn, setResendIn] = useState(0);

    // Count down the resend wait, once a second
    useEffect(() => {
        if (resendIn <= 0) return undefined;
        const id = setTimeout(() => setResendIn((s) => s - 1), 1000);
        return () => clearTimeout(id);
    }, [resendIn]);

    // Used by "Send code" and "Resend code" (the password is kept for resending)
    const sendCode = async () => {
        setBusy(true);
        setError("");
        try {
            await requestEmailChange({ newEmail: newEmail.trim(), password });
            setStep("code");
            setCode("");
            setResendIn(RESEND_SECONDS);
        } catch (err) {
            setError(err.message);
        } finally {
            setBusy(false);
        }
    };

    const handleSendCode = (e) => {
        e.preventDefault();
        if (busy) return;
        if (newEmail.trim().toLowerCase() === currentEmail.toLowerCase()) {
            setError("That's already your email.");   // no need to ask the backend
            return;
        }
        sendCode();
    };

    const handleConfirm = async (e) => {
        e.preventDefault();
        if (busy || code.length !== 6) return;
        setBusy(true);
        setError("");
        try {
            setUpdatedUser(await confirmEmailChange(code));
            setStep("done");
        } catch (err) {
            setError(err.message);     // e.g. "That code is incorrect or has expired..."
        } finally {
            setBusy(false);
        }
    };

    // Once the email changed, OK must be pressed (so the page gets the new email)
    const handleOverlayClick = () => {
        if (!busy && step !== "done") onClose();
    };

    return (
        <div className="confirm-overlay" onClick={handleOverlayClick}>
            <div
                className="confirm-box reset-box"
                onClick={(e) => e.stopPropagation()}
                role="dialog"
                aria-labelledby="change-email-title"
            >
                {/* STEP 1: new email + current password */}
                {step === "form" && (
                    <form onSubmit={handleSendCode}>
                        <h3 id="change-email-title" className="confirm-title reset-title">Change Email</h3>
                        <p className="confirm-message">
                            Your current email is <strong className="reset-masked">{currentEmail}</strong>.
                            We'll send a code to the new address to make sure it's yours.
                        </p>

                        <label htmlFor="change-email-new" className="delete-account-label">New email</label>
                        <input
                            id="change-email-new"
                            className="reset-input"
                            type="email"
                            value={newEmail}
                            onChange={(e) => { setNewEmail(e.target.value); setError(""); }}
                            placeholder="Enter your new email"
                            autoComplete="email"
                            required
                            autoFocus
                        />

                        <label htmlFor="change-email-password" className="delete-account-label reset-gap">
                            Current password
                        </label>
                        <div className="delete-account-password">
                            <input
                                id="change-email-password"
                                type={showPassword ? "text" : "password"}
                                value={password}
                                onChange={(e) => { setPassword(e.target.value); setError(""); }}
                                placeholder="Password"
                                autoComplete="current-password"
                            />
                            <button
                                type="button"
                                className="delete-account-toggle"
                                onClick={() => setShowPassword((s) => !s)}
                            >
                                {showPassword ? "Hide password" : "Show password"}
                            </button>
                        </div>

                        {error && <p className="delete-account-error" role="alert">{error}</p>}

                        <div className="confirm-actions delete-account-actions">
                            <button type="button" className="btn-cancel" onClick={onClose} disabled={busy}>
                                Cancel
                            </button>
                            <button type="submit" className="btn-save" disabled={busy || !newEmail.trim() || !password}>
                                {busy ? "Sending..." : "Send code"}
                            </button>
                        </div>
                    </form>
                )}

                {/* STEP 2: code from the new inbox */}
                {step === "code" && (
                    <form onSubmit={handleConfirm}>
                        <h3 id="change-email-title" className="confirm-title reset-title">Check your new email</h3>
                        <p className="confirm-message">
                            We sent a 6-digit code to{" "}
                            <strong className="reset-masked">{maskEmail(newEmail)}</strong>.
                            {" "}It expires in 10 minutes. Check your spam folder too.
                        </p>

                        <label htmlFor="change-email-code" className="delete-account-label">Code</label>
                        <input
                            id="change-email-code"
                            className="reset-input reset-code-input"
                            value={code}
                            // digits only, at most 6
                            onChange={(e) => { setCode(e.target.value.replace(/\D/g, "").slice(0, 6)); setError(""); }}
                            inputMode="numeric"
                            autoComplete="one-time-code"
                            placeholder="123456"
                            autoFocus
                        />

                        {error && <p className="delete-account-error" role="alert">{error}</p>}

                        <p className="reset-resend">
                            Didn't get it?{" "}
                            <button
                                type="button"
                                className="reset-resend-btn"
                                onClick={sendCode}
                                disabled={busy || resendIn > 0}
                            >
                                {resendIn > 0 ? `Resend code in ${resendIn}s` : "Resend code"}
                            </button>
                        </p>

                        <div className="confirm-actions delete-account-actions">
                            <button type="button" className="btn-cancel" onClick={onClose} disabled={busy}>
                                Cancel
                            </button>
                            <button type="submit" className="btn-save" disabled={busy || code.length !== 6}>
                                {busy ? "Saving..." : "Confirm"}
                            </button>
                        </div>
                    </form>
                )}

                {/* STEP 3: done */}
                {step === "done" && (
                    <div className="reset-done">
                        <h3 id="change-email-title" className="confirm-title account-deleted-title">
                            Email Updated
                        </h3>
                        <p className="confirm-message">
                            Your account email is now{" "}
                            <strong className="reset-masked">{updatedUser.email}</strong>.
                            Use it to sign in from now on.
                        </p>
                        <div className="confirm-actions delete-account-actions">
                            <button type="button" className="btn-save" onClick={() => onDone(updatedUser)} autoFocus>
                                OK
                            </button>
                        </div>
                    </div>
                )}
            </div>
        </div>
    );
}

export default ChangeEmailDialog;
