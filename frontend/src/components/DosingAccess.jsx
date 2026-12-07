import { useEffect, useId, useRef, useState } from "react";
import infoIcon from "../assets/icons/info.png";
import lockIcon from "../assets/icons/lock.png";
import "../styles/dosingAccess.css";

/**
 * dosing access (used by DosingControls.jsx)
 *
 * Dosing is locked for everyone except admins and users who entered a code
 * from an admin. The backend decides (backend/src/services/dosing_access.py)
 * and sends `access` with every dosing state:
 *   { unlocked, is_admin, code_requested, resend_after_seconds, can_request }
 *
 *   DosingInfoButton  (i) at the top right of the panel: what the lock is,
 *                     why it's there, and how to unlock
 *   DosingLock        replaces the controls while locked:
 *                     instructions, [Get the code], code field, [Unlock]
 */

/**
 * lock.png drawn as a mask (like info.png), so it takes the CSS color.
 * Used in the lock box and the "Locked" label in the panel heading.
 */
export function LockIcon({ className = "" }) {
    return (
        <span
            className={`dosing-lock-mask ${className}`}
            style={{ "--icon": `url(${lockIcon})` }}
            aria-hidden="true"
        />
    );
}

const CODE_HOURS = 24;   // keep in sync with CODE_HOURS in dosing_access.py

export function DosingInfoButton({ access }) {
    const [open, setOpen] = useState(false);
    const wrapRef = useRef(null);
    const buttonRef = useRef(null);
    const panelId = useId();

    // Close on Escape (focus back to the icon) or a click outside, like SensorCard
    useEffect(() => {
        if (!open) return undefined;
        const onKey = (e) => {
            if (e.key === "Escape") {
                setOpen(false);
                buttonRef.current?.focus();
            }
        };
        const onPointer = (e) => {
            if (wrapRef.current && !wrapRef.current.contains(e.target)) setOpen(false);
        };
        document.addEventListener("keydown", onKey);
        document.addEventListener("mousedown", onPointer);
        document.addEventListener("touchstart", onPointer);
        return () => {
            document.removeEventListener("keydown", onKey);
            document.removeEventListener("mousedown", onPointer);
            document.removeEventListener("touchstart", onPointer);
        };
    }, [open]);

    const yourStatus = !access ? "Checking..."
        : access.is_admin ? "Unlocked (you are an admin)"
        : access.unlocked ? "Unlocked"
        : "Locked";

    return (
        <div className="dosing-info" ref={wrapRef}>
            <button
                type="button"
                ref={buttonRef}
                className="dosing-info-button"
                onClick={() => setOpen((was) => !was)}
                aria-label="About dosing access"
                aria-expanded={open}
                aria-controls={panelId}
            >
                {/* info.png drawn as a mask, so it takes the text color in both themes */}
                <span className="dosing-info-icon" style={{ "--icon": `url(${infoIcon})` }} aria-hidden="true" />
            </button>

            {open && (
                <div className="dosing-info-panel" id={panelId} role="region" aria-label="About dosing access">
                    <h4>Dosing access</h4>
                    <p>
                        Dosing adds pH Up, pH Down and nutrients to the reservoir. Too much
                        can harm the plants, and anyone can create an account, so dosing is
                        locked until an admin lets you in.
                    </p>
                    <dl>
                        <dt>Who can dose</dt>
                        <dd>Admins, and anyone who entered a code from an admin.</dd>
                        <dt>Your account</dt>
                        <dd className={access?.unlocked ? "unlocked" : "locked"}>{yourStatus}</dd>
                    </dl>
                    <h5>How to unlock</h5>
                    <ol>
                        <li>Click <strong>Get the code</strong>. The admins get an email with a 6-digit code and your name and email.</li>
                        <li>Ask an admin for the code.</li>
                        <li>Type it in and click <strong>Unlock</strong>.</li>
                    </ol>
                    <p className="dosing-info-small">
                        The code only works for your account and expires after {CODE_HOURS} hours.
                        Once unlocked, your account stays unlocked.
                    </p>
                </div>
            )}
        </div>
    );
}

/** "m:ss" for the resend countdown */
function clock(seconds) {
    return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

export function DosingLock({ access, busy, requestCode, verifyCode }) {
    const [code, setCode] = useState("");
    const [message, setMessage] = useState("");      // error or "sent" note
    const [isError, setIsError] = useState(false);

    // Resend countdown. The server sends how long to wait with every poll (3 s);
    // between polls a 1 s timer counts down from that value.

    // `tick.from` = the server value the timer started from. 
    const serverWait = access?.resend_after_seconds ?? 0;
    const [tick, setTick] = useState({ from: serverWait, left: serverWait });
    useEffect(() => {
        if (serverWait <= 0) return undefined;
        const deadline = Date.now() + serverWait * 1000;
        const id = setInterval(() => {
            const left = Math.max(0, Math.ceil((deadline - Date.now()) / 1000));
            setTick({ from: serverWait, left });
            if (left === 0) clearInterval(id);
        }, 1000);
        return () => clearInterval(id);
    }, [serverWait]);
    const waitLeft = tick.from === serverWait ? tick.left : serverWait;

    const canRequest = Boolean(access?.can_request);
    const requested = Boolean(access?.code_requested);
    const digits = code.replace(/\D/g, "");

    const onGetCode = async () => {
        const err = await requestCode();
        setIsError(Boolean(err));
        setMessage(err || "Code sent to the admins. Ask one of them for it, then enter it below.");
    };

    const onUnlock = async (event) => {
        event.preventDefault();
        const err = await verifyCode(digits);
        setIsError(Boolean(err));
        setMessage(err);
        if (err) setCode("");   // on success the panel switches to the controls
    };

    return (
        <div className="dosing-lock" role="region" aria-label="Dosing is locked">
            <div className="dosing-lock-head">
                <LockIcon className="dosing-lock-icon" />
                <div>
                    <strong>Dosing is locked for your account</strong>
                    <span>Get an access code from an admin to use pH and nutrient dosing.</span>
                </div>
            </div>

            {canRequest ? (
                <ol className="dosing-lock-steps">
                    <li>Click <strong>Get the code</strong>. We email a code to the admins.</li>
                    <li>Ask an admin for the code.</li>
                    <li>Enter it below and click <strong>Unlock</strong>.</li>
                </ol>
            ) : (
                <p className="dosing-note">
                    Access codes aren&apos;t set up on this system yet. Contact the team for access.
                </p>
            )}

            <div className="dosing-lock-actions">
                <button
                    type="button"
                    className="dosing-button"
                    disabled={busy || !canRequest || waitLeft > 0}
                    onClick={onGetCode}
                >
                    {requested ? "Get a new code" : "Get the code"}
                    {waitLeft > 0 && ` (${clock(waitLeft)})`}
                </button>

                {requested && (
                    <form className="dosing-lock-form" onSubmit={onUnlock}>
                        <input
                            type="text"
                            inputMode="numeric"
                            autoComplete="one-time-code"
                            maxLength={7}
                            placeholder="6-digit code"
                            aria-label="Access code from an admin"
                            value={code}
                            onChange={(e) => setCode(e.target.value)}
                        />
                        <button
                            type="submit"
                            className="dosing-button dosing-unlock"
                            disabled={busy || digits.length !== 6}
                        >
                            Unlock
                        </button>
                    </form>
                )}
            </div>

            {message && (
                <p className={`dosing-lock-message ${isError ? "error" : ""}`} role={isError ? "alert" : "status"}>
                    {message}
                </p>
            )}
        </div>
    );
}
