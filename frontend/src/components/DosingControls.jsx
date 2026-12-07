import { useState } from "react";
import useDosing from "../hooks/useDosing.js";
import ConfirmDialog from "./ConfirmDialog.jsx";
import { DosingInfoButton, DosingLock, LockIcon } from "./DosingAccess.jsx";   // NEW: dosing access
import { formatDateTime } from "../utils/time.js";
import "../styles/actuatorControls.css";
import "../styles/dosingControls.css";
import "../styles/profileIndicator.css";          // .profile-indicator-caret
import downArrowIcon from "../assets/icons/down-arrow.png";

const OPEN_KEY = "hydrogarden_dosing_open";

// Remembered open/closed state. localStorage can be blocked (private mode),
// so fall back to open.
function loadOpen() {
    try {
        return localStorage.getItem(OPEN_KEY) !== "false";
    } catch {
        return true;
    }
}

/**
 * Dosing panel for the ESP32 dosing board (4 pumps).
 *
 *   Dosing                                   [Online]  [Stop]
 *   ! Shut off: <reason>                               [Reset]
 *   Automatic                         | Manual dose
 *   [switch] pH          target ...   | pH Down   [1.0] mL [Dose]
 *   [switch] Nutrients   target ...   | pH Up     [1.0] mL [Dose]
 *   status line                       | Base A    [2.0] mL [Dose]
 *                                     | Base B    [2.0] mL [Dose]
 *   Recent doses
 *
 * Collapsible (NEW): click the "Dosing" title to hide or show the controls and
 * recent doses. The status pill, Stop button, shutoff warning and "Dosing ..."
 * line stay visible when collapsed, so a running dose can always be seen and
 * stopped. If Base A and Base B are uneven (the box that may pause automatic
 * nutrients), a notice also stays visible and opens the panel. The choice is remembered in
 * this browser.
 *
 * NEW (dosing access): while the account is locked (state.access.unlocked is
 * false), the controls are replaced by DosingLock ("Get the code" + code
 * field) and Stop is hidden. The (i) button at the top right explains the lock.
 *
 * The backend holds every rule and limit; this panel only shows them and
 * sends requests. It fetches its own data (like CameraWidget), so the demo
 * app doesn't render it.
 */

const MANUAL = [
    { id: "ph_down", label: "pH Down", defaultMl: 1, pumps: ["ph_down"] },
    { id: "ph_up", label: "pH Up", defaultMl: 1, pumps: ["ph_up"] },
    { id: "nutrient_a", label: "Base A", defaultMl: 2, pumps: ["nutrient_a"] },
    { id: "nutrient_b", label: "Base B", defaultMl: 2, pumps: ["nutrient_b"] },
];

// Shown under the Base A / Base B rows and in their confirm box
const NUTRIENT_NOTE =
    "Add Base A and Base B in equal amounts: Base A first, then Base B about a minute later.";

const STATUS_LABEL = {
    sent: "Sent",
    running: "Running",
    done: "Done",
    stopped: "Stopped",
    rejected: "Rejected",
    no_reply: "No reply",
};

const PUMP_LABEL = {
    ph_down: "pH Down",
    ph_up: "pH Up",
    nutrient_a: "Base A",
    nutrient_b: "Base B",
};

function Switch({ checked, disabled, onChange, label }) {
    return (
        <button
            type="button"
            role="switch"
            aria-checked={checked}
            aria-label={label}
            className={`actuator-switch ${checked ? "on" : ""}`}
            disabled={disabled}
            onClick={() => onChange(!checked)}
        >
            <span className="actuator-switch-thumb" aria-hidden="true" />
        </button>
    );
}

function fmt(value, digits = 1) {
    return typeof value === "number" ? value.toFixed(digits) : "--";
}

function ManualRow({ row, pumps, disabled, onDose }) {
    const [ml, setMl] = useState(String(row.defaultMl));
    const info = row.pumps.map((id) => pumps.find((p) => p.id === id)).filter(Boolean);
    const maxMl = info.length ? Math.min(...info.map((p) => p.max_dose_ml)) : 0;
    const today = info.reduce((sum, p) => sum + (p.daily_ml || 0), 0);
    // The board's own limits (manual and automatic doses both count)
    const dailyMax = info.length ? Math.min(...info.map((p) => p.daily_max_ml)) : 0;
    const value = Number(ml);
    const valid = Number.isFinite(value) && value >= 0.1 && value <= maxMl;

    return (
        <div className="dosing-manual-row">
            <span className="dosing-manual-name">
                <strong>{row.label}</strong>
                <small>{fmt(today)} / {fmt(dailyMax, 0)} mL in 24 h · up to {fmt(maxMl, 0)} mL a dose</small>
            </span>
            <label className="dosing-ml">
                <input
                    type="number"
                    min="0.1"
                    max={maxMl}
                    step="0.5"
                    value={ml}
                    disabled={disabled}
                    aria-label={`${row.label} amount in mL`}
                    onChange={(event) => setMl(event.target.value)}
                />
                mL
            </label>
            <button
                type="button"
                className="dosing-button"
                disabled={disabled || !valid}
                title={valid ? "" : `0.1-${maxMl} mL`}
                onClick={() => onDose(row, value)}
            >
                Dose
            </button>
        </div>
    );
}

function DosingControls() {
    const {
        state, error, busy, dose, stop, setAutomatic, reset, nutrientAdded, balance,
        requestCode, verifyCode,
    } = useDosing();
    const [confirm, setConfirm] = useState(null);   // { title, message, label, run }
    const [open, setOpen] = useState(loadOpen);     // NEW: collapsed or expanded

    const toggleOpen = () => {
        setOpen((was) => {
            try { localStorage.setItem(OPEN_KEY, String(!was)); } catch { /* not saved */ }
            return !was;
        });
    };

    const available = Boolean(state?.available);
    const online = Boolean(state?.online);
    const shutoff = state?.shutoff?.active;
    const dosing = Boolean(state?.busy || (state?.board?.pumping && state.board.pumping !== "none"));
    const auto = state?.auto ?? {};
    const targets = state?.targets;
    const pumps = state?.pumps ?? [];
    const autoOn = Boolean(auto.ph || auto.nutrients);
    const controlsDisabled = busy || !available || !online || shutoff || dosing;
    // Base A / Base B gap (backend sends null while a dose is running)
    const gap = state?.nutrient_imbalance ?? null;
    const gapOther = gap?.pump === "nutrient_a" ? "Base B" : "Base A";

    //locked until an admin's code is entered (admins are never locked)
    const access = state?.access;
    const locked = Boolean(access && !access.unlocked);

    const pill = !available ? ["Turned off", "off"] : online ? ["Online", "online"] : ["Offline", "offline"];

    const askDose = (row, ml) => {
        const what = `${ml} mL of ${row.label}`;
        setConfirm({
            title: "Dose the reservoir?",
            message: row.id.startsWith("nutrient")
                ? `This adds ${what} to the reservoir. ${NUTRIENT_NOTE}`
                : `This adds ${what} to the reservoir.`,
            label: "Dose",
            run: () => dose(row.id, ml),
        });
    };

    const askReset = () => setConfirm({
        title: "Reset the dosing shutoff?",
        message: "Only reset once the problem is fixed. Automatic dosing waits one mixing period before it acts again.",
        label: "Reset",
        run: reset,
    });

    return (
        <section className="actuator-panel dosing-panel" aria-label="Nutrient and pH dosing">
            <div className="actuator-panel-heading">
                {/* the title is the collapse button; the arrow flips when open.
                    NEW: plain title while locked (there is nothing to collapse) */}
                <h2>
                    {locked ? "Dosing" : (
                    <button
                        type="button"
                        className="dosing-toggle"
                        onClick={toggleOpen}
                        aria-expanded={open}
                        aria-controls="dosing-body"
                        title={open ? "Hide dosing controls" : "Show dosing controls"}
                    >
                        Dosing
                        {/* arrow + hint grouped together (no pill) */}
                        <span className="dosing-toggle-group">
                            <span
                                className={`profile-indicator-caret dosing-caret ${open ? "open" : ""}`}
                                style={{ "--icon": `url(${downArrowIcon})` }}
                                aria-hidden="true"
                            />
                            <span className="dosing-toggle-hint">
                                {open ? "Click to collapse" : "Click to expand"}
                            </span>
                        </span>
                    </button>
                    )}
                </h2>
                <div className="dosing-heading-right">
                    {locked
                        ? (
                            // NEW: padlock + "Locked" (no pill), amber like the lock box
                            <span className="dosing-locked-tag">
                                <LockIcon />
                                Locked
                            </span>
                        )
                        : <span className={`dosing-pill ${pill[1]}`}>{pill[0]}</span>}
                    {/* NEW: Stop is a dosing action too, so it's hidden while locked */}
                    {!locked && (
                        <button
                            type="button"
                            className="dosing-button dosing-stop"
                            disabled={!available || busy || !dosing}
                            onClick={stop}
                        >
                            Stop
                        </button>
                    )}
                    <DosingInfoButton access={access} />
                </div>
            </div>

            {error && <p className="dosing-error" role="alert">{error}</p>}

            {locked ? (
                <DosingLock
                    access={access}
                    busy={busy}
                    requestCode={requestCode}
                    verifyCode={verifyCode}
                />
            ) : !available ? (
                <p className="dosing-note">{state?.block_reason || "Checking the dosing board..."}</p>
            ) : (
                <>
                    {shutoff && (
                        <div className="dosing-shutoff" role="alert">
                            <div>
                                <strong>Dosing is shut off</strong>
                                <span>{state.shutoff.reason}</span>
                                {state.shutoff.at && <small>{formatDateTime(state.shutoff.at)}</small>}
                            </div>
                            <button type="button" className="dosing-button" disabled={busy} onClick={askReset}>
                                Reset
                            </button>
                        </div>
                    )}

                    {state?.current && (
                        <p className="dosing-now" aria-live="polite">
                            Dosing {fmt(state.current.ml)} mL {state.current.label}
                            {state.current.source === "auto" ? " (automatic)" : ""}...
                        </p>
                    )}

                    {/* Base A/B box is inside the collapsed part, but it can pause
                        automatic nutrients until answered, so say so here */}
                    {!open && gap && (
                        <button type="button" className="dosing-attention" onClick={toggleOpen}>
                            {gap.label} needs attention. Open Dosing to review.
                        </button>
                    )}

                    {/* NEW: collapsible part. inert = hidden content can't be tabbed into */}
                    <div id="dosing-body" className={`dosing-body ${open ? "open" : ""}`} inert={!open}>
                    <div className="dosing-body-inner">

                    <div className="dosing-columns">
                        <div className="dosing-auto">
                            <h3>Automatic</h3>
                            <div className="dosing-auto-row">
                                <div>
                                    <strong>pH</strong>
                                    <small>
                                        {targets ? `Keeps pH ${fmt(targets.ph_min)}-${fmt(targets.ph_max)}` : "No active profile"}
                                        {` · ${auto.ph_step_ml ?? "--"} mL steps`}
                                        {` · max ${auto.ph_daily_max_ml ?? "--"} mL per pump a day`}
                                    </small>
                                </div>
                                <Switch
                                    checked={Boolean(auto.ph)}
                                    disabled={busy || !auto.available || (shutoff && !auto.ph)}
                                    label="Automatic pH dosing"
                                    onChange={(on) => setAutomatic({ ph: on, nutrients: Boolean(auto.nutrients) })}
                                />
                            </div>
                            <div className="dosing-auto-row">
                                <div>
                                    <strong>Nutrients</strong>
                                    <small>
                                        {targets ? `Keeps TDS ${fmt(targets.tds_min, 0)}-${fmt(targets.tds_max, 0)} ppm` : "No active profile"}
                                        {` · ${auto.nutrient_step_ml ?? "--"} mL A + B`}
                                        {` · max ${auto.nutrient_daily_max_ml ?? "--"} mL of each a day`}
                                    </small>
                                </div>
                                <Switch
                                    checked={Boolean(auto.nutrients)}
                                    disabled={busy || !auto.available || (shutoff && !auto.nutrients)}
                                    label="Automatic nutrient dosing"
                                    onChange={(on) => setAutomatic({ ph: Boolean(auto.ph), nutrients: on })}
                                />
                            </div>
                            <p className="dosing-note">
                                {!auto.available && auto.block_reason
                                    ? auto.block_reason
                                    : autoOn && !auto.yours
                                        ? `Turned on by another user, using their profile. ${auto.status}`
                                        : auto.status}
                            </p>
                            <p className="dosing-water">
                                Now: pH {fmt(state?.water?.ph, 2)} · TDS {fmt(state?.water?.tds, 0)} ppm
                            </p>
                        </div>

                        <div className="dosing-manual">
                            <h3>Manual dose</h3>
                            {MANUAL.map((row) => (
                                <ManualRow
                                    key={row.id}
                                    row={row}
                                    pumps={pumps}
                                    disabled={controlsDisabled}
                                    onDose={askDose}
                                />
                            ))}
                            <p className="dosing-note">{NUTRIENT_NOTE}</p>
                            {gap && (
                                <div className="dosing-match" role="status">
                                    {gap.certain ? (
                                        <p className="dosing-note">
                                            {gap.label} is {gap.ml} mL behind {gapOther}.
                                            {auto.nutrients
                                                ? " Automatic dosing will even them out at its next check."
                                                : " Add it so the two stay equal."}
                                        </p>
                                    ) : (
                                        <p className="dosing-note">
                                            The dosing board didn't confirm the last {gap.label} dose,
                                            so {gap.label} may be {gap.ml} mL behind {gapOther}.
                                            {auto.nutrients && " Automatic nutrients are paused until you choose."}
                                        </p>
                                    )}
                                    <div className="dosing-match-actions">
                                        {!gap.certain && (
                                            <button
                                                type="button"
                                                className="dosing-button"
                                                disabled={busy || dosing}
                                                onClick={nutrientAdded}
                                            >
                                                {gap.label} was added
                                            </button>
                                        )}
                                        {/* The Pi works out the amount when the request arrives,
                                            so a second click can't add it twice */}
                                        <button
                                            type="button"
                                            className="dosing-button"
                                            disabled={controlsDisabled}
                                            onClick={balance}
                                        >
                                            Add {gap.ml} mL {gap.label} now
                                        </button>
                                    </div>
                                </div>
                            )}
                            {!online && <p className="dosing-note">The dosing board is offline.</p>}
                        </div>
                    </div>

                    {state?.recent?.length > 0 && (
                        <div className="dosing-recent">
                            <h3>Doses in the last 24 h</h3>
                            {/* 24 h totals per pump, from the same dose log */}
                            <p className="dosing-recent-totals">
                                {pumps.map((p) => `${p.label} ${fmt(p.daily_ml)} mL`).join(" · ")}
                            </p>
                            {/* About five rows show; the rest scroll inside the box */}
                            <ul className="dosing-recent-list" tabIndex={0} aria-label="Doses in the last 24 hours">
                                {state.recent.map((d) => (
                                    <li key={d.dose_id} className={`dose-${d.status}`}>
                                        <time dateTime={d.created_at}>{formatDateTime(d.created_at)}</time>
                                        <span>{PUMP_LABEL[d.pump] ?? d.pump}</span>
                                        <span>{fmt(d.delivered_ml ?? d.requested_ml)} mL</span>
                                        <span className="dose-source">{d.source}</span>
                                        <span className="dose-status" title={d.reason || ""}>
                                            {STATUS_LABEL[d.status] ?? d.status}
                                        </span>
                                    </li>
                                ))}
                            </ul>
                        </div>
                    )}
                    </div>
                    </div>
                </>
            )}

            {confirm && (
                <ConfirmDialog
                    title={confirm.title}
                    message={confirm.message}
                    confirmLabel={confirm.label}
                    onCancel={() => setConfirm(null)}
                    onConfirm={() => {
                        const { run } = confirm;
                        setConfirm(null);
                        run();
                    }}
                />
            )}
        </section>
    );
}

export default DosingControls;
