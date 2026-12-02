/**
 * ResetPasswordDialog Component (NEW)
 *
 * Reset a password with a 6-digit code sent by email. Used from:
 *  - Account page "Reset Password"  (email known: the code is sent right away)
 *  - Sign-in "Forgot password?"     (the user types their email first)
 *
 * Steps:
 *  1. "email" - type the email (sign-in page only) -> Send code
 *  2. "code"  - "We sent a code to *********asds@gmail.com", then the code,
 *               new password + confirm (Show/Hide password), Resend code
 *  3. "done"  - password changed; OK calls onDone()
 *
 * The backend signs out every session after the change, so both pages send
 * the user back to sign in with the new password.
 *
 * Props:
 *  - email:      pre-filled email ("" if unknown)
 *  - emailKnown: true on the Account page (skip step 1, send right away)
 *  - onClose():  Cancel / click outside
 *  - onDone(email): OK after the password was changed (email that was reset)
 */
import React, { useEffect, useRef, useState } from "react";
import { confirmPasswordReset, requestPasswordReset } from "../services/api.js";
import { maskEmail } from "../utils/maskEmail.js";
import "../styles/confirmDialog.css";        // .confirm-overlay, .confirm-box, ...
import "../styles/profileModal.css";         // .btn-cancel, .btn-save
import "../styles/deleteAccountDialog.css";  // password box + Show/Hide password
import "../styles/resetPasswordDialog.css";

const RESEND_SECONDS = 60;   // matches RESET_CODE_RESEND_SECONDS on the backend

function ResetPasswordDialog({ email: initialEmail = "", emailKnown = false, onClose, onDone }) {
    const [step, setStep] = useState(emailKnown ? "code" : "email");
    const [email, setEmail] = useState(initialEmail);
    const [code, setCode] = useState("");
    const [password, setPassword] = useState("");
    const [confirm, setConfirm] = useState("");
    const [showPassword, setShowPassword] = useState(false);
    const [error, setError] = useState("");
    const [busy, setBusy] = useState(false);
    const [resendIn, setResendIn] = useState(0);    // seconds until "Resend code" works
    const sentOnOpen = useRef(false);

    // Count down the resend wait, once a second
    useEffect(() => {
        if (resendIn <= 0) return undefined;
        const id = setTimeout(() => setResendIn((s) => s - 1), 1000);
        return () => clearTimeout(id);
    }, [resendIn]);

    const sendCode = async (address) => {
        setBusy(true);
        setError("");
        try {
            await requestPasswordReset(address);
            setStep("code");
            setResendIn(RESEND_SECONDS);
        } catch (err) {
            setError(err.message);
        } finally {
            setBusy(false);
        }
    };

    // Account page: the email is known, so send the code as soon as it opens
    // (the ref stops React's dev double-run from sending two emails)
    useEffect(() => {
        if (emailKnown && !sentOnOpen.current) {
            sentOnOpen.current = true;
            sendCode(initialEmail);
        }
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, []);

    const handleSendCode = (e) => {
        e.preventDefault();
        if (!busy && email.trim()) sendCode(email.trim());
    };

    const handleReset = async (e) => {
        e.preventDefault();
        if (busy) return;
        // Checked here so the user gets the message before anything is sent
        if (password.length < 8) {
            setError("The new password needs at least 8 characters.");
            return;
        }
        if (password !== confirm) {
            setError("Passwords do not match.");
            return;
        }
        setBusy(true);
        setError("");
        try {
            await confirmPasswordReset({ email: email.trim(), code, newPassword: password });
            setStep("done");
        } catch (err) {
            setError(err.message);     // e.g. "That code is incorrect or has expired..."
        } finally {
            setBusy(false);
        }
    };

    // No closing by clicking outside once the password changed: OK must be pressed
    const handleOverlayClick = () => {
        if (!busy && step !== "done") onClose();
    };

    const masked = maskEmail(email);

    return (
        <div className="confirm-overlay" onClick={handleOverlayClick}>
            <div
                className="confirm-box reset-box"
                onClick={(e) => e.stopPropagation()}
                role="dialog"
                aria-labelledby="reset-title"
            >
                {/* STEP 1: which email (sign-in page only) */}
                {step === "email" && (
                    <form onSubmit={handleSendCode}>
                        <h3 id="reset-title" className="confirm-title reset-title">Reset Password</h3>
                        <p className="confirm-message">
                            Enter your account email and we'll send you a 6-digit code.
                        </p>
                        <label htmlFor="reset-email" className="delete-account-label">Email</label>
                        <input
                            id="reset-email"
                            className="reset-input"
                            type="email"
                            value={email}
                            onChange={(e) => { setEmail(e.target.value); setError(""); }}
                            placeholder="Enter your email"
                            autoComplete="email"
                            required
                            autoFocus
                        />
                        {error && <p className="delete-account-error" role="alert">{error}</p>}
                        <div className="confirm-actions delete-account-actions">
                            <button type="button" className="btn-cancel" onClick={onClose} disabled={busy}>
                                Cancel
                            </button>
                            <button type="submit" className="btn-save" disabled={busy || !email.trim()}>
                                {busy ? "Sending..." : "Send code"}
                            </button>
                        </div>
                    </form>
                )}

                {/* STEP 2: code + new password */}
                {step === "code" && (
                    <form onSubmit={handleReset}>
                        <h3 id="reset-title" className="confirm-title reset-title">Check your email</h3>
                        <p className="confirm-message">
                            {/* From the sign-in page we don't say whether the email has an
                                account, so nobody can use this to check other people's emails */}
                            {emailKnown ? "We sent a 6-digit code to " : "If an account uses "}
                            <strong className="reset-masked">{masked}</strong>
                            {emailKnown ? "." : ", we sent a 6-digit code to it."}
                            {" "}It expires in 10 minutes. Check your spam folder too.
                        </p>

                        <label htmlFor="reset-code" className="delete-account-label">Code</label>
                        <input
                            id="reset-code"
                            className="reset-input reset-code-input"
                            value={code}
                            // digits only, at most 6
                            onChange={(e) => { setCode(e.target.value.replace(/\D/g, "").slice(0, 6)); setError(""); }}
                            inputMode="numeric"
                            autoComplete="one-time-code"
                            placeholder="123456"
                            autoFocus
                        />

                        <label htmlFor="reset-new-password" className="delete-account-label reset-gap">
                            New password
                        </label>
                        <div className="delete-account-password">
                            <input
                                id="reset-new-password"
                                type={showPassword ? "text" : "password"}
                                value={password}
                                onChange={(e) => { setPassword(e.target.value); setError(""); }}
                                placeholder="At least 8 characters"
                                autoComplete="new-password"
                            />
                            <button
                                type="button"
                                className="delete-account-toggle"
                                onClick={() => setShowPassword((s) => !s)}
                            >
                                {showPassword ? "Hide password" : "Show password"}
                            </button>
                        </div>

                        <label htmlFor="reset-confirm-password" className="delete-account-label reset-gap">
                            Confirm new password
                        </label>
                        <input
                            id="reset-confirm-password"
                            className="reset-input"
                            type={showPassword ? "text" : "password"}   // same toggle as above
                            value={confirm}
                            onChange={(e) => { setConfirm(e.target.value); setError(""); }}
                            placeholder="Type it again"
                            autoComplete="new-password"
                        />

                        {error && <p className="delete-account-error" role="alert">{error}</p>}

                        <p className="reset-resend">
                            Didn't get it?{" "}
                            <button
                                type="button"
                                className="reset-resend-btn"
                                onClick={() => sendCode(email.trim())}
                                disabled={busy || resendIn > 0}
                            >
                                {resendIn > 0 ? `Resend code in ${resendIn}s` : "Resend code"}
                            </button>
                        </p>

                        <div className="confirm-actions delete-account-actions">
                            <button type="button" className="btn-cancel" onClick={onClose} disabled={busy}>
                                Cancel
                            </button>
                            <button
                                type="submit"
                                className="btn-save"
                                disabled={busy || code.length !== 6 || !password || !confirm}
                            >
                                {busy ? "Saving..." : "Reset Password"}
                            </button>
                        </div>
                    </form>
                )}

                {/* STEP 3: done */}
                {step === "done" && (
                    <div className="reset-done">
                        <h3 id="reset-title" className="confirm-title account-deleted-title">
                            Password Updated
                        </h3>
                        <p className="confirm-message">
                            Your password has been changed and you've been signed out on all
                            devices. Sign in with your new password.
                        </p>
                        <div className="confirm-actions delete-account-actions">
                            <button type="button" className="btn-save" onClick={() => onDone(email.trim())} autoFocus>
                                OK
                            </button>
                        </div>
                    </div>
                )}
            </div>
        </div>
    );
}

export default ResetPasswordDialog;
