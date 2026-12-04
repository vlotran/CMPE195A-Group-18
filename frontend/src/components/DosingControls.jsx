import { useState } from "react";
import useDosing from "../hooks/useDosing.js";
import ConfirmDialog from "./ConfirmDialog.jsx";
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
 *   status line                       | Base A+B  [2.0] mL [Dose]
 *   Recent doses
 *
 * Collapsible (NEW): click the "Dosing" title to hide or show the controls and
 * recent doses. The status pill, Stop button, shutoff warning and "Dosing ..."
 * line stay visible when collapsed, so a running dose can always be seen and
 * stopped. The choice is remembered in this browser.
 *
 * The backend holds every rule and limit; this panel only shows them and
 * sends requests. It fetches its own data (like CameraWidget), so the demo
 * app doesn't render it.
 */

const MANUAL = [
    { id: "ph_down", label: "pH Down", defaultMl: 1, pumps: ["ph_down"] },
    { id: "ph_up", label: "pH Up", defaultMl: 1, pumps: ["ph_up"] },
    { id: "nutrients", label: "Base A + B", defaultMl: 2, pumps: ["nutrient_a", "nutrient_b"] },
];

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

// Statuses where the board actually pumped (all or part of) the dose
const DELIVERED = new Set(["done", "stopped"]);

/**
 * Base A and Base B must go in equal amounts. Find the last pair that didn't
 * finish (Base A pumped, Base B failed or ran short) and how much Base B is
 * missing. Base A always goes first, so Base B is the only side that can be short.
 * `recent` is newest first.
 */
function unmatchedBaseB(recent) {
    const a = recent.find((d) => d.pump === "nutrient_a");
    if (!a || !DELIVERED.has(a.status)) return null;
    const delivered = (d) => (DELIVERED.has(d.status) ? (d.delivered_ml ?? d.requested_ml) : 0);
    // every Base B dose since that Base A counts toward matching it
    const matched = recent
        .filter((d) => d.pump === "nutrient_b" && d.id > a.id)
        .reduce((sum, d) => sum + delivered(d), 0);
    const missing = Math.round((delivered(a) - matched) * 10) / 10;
    return missing >= 0.1 ? missing : null;
}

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
    const value = Number(ml);
    const valid = Number.isFinite(value) && value >= 0.1 && value <= maxMl;

    return (
        <div className="dosing-manual-row">
            <span className="dosing-manual-name">
                <strong>{row.label}</strong>
                <small>{fmt(today)} mL in 24 h</small>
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
    const { state, error, busy, dose, stop, setAutomatic, reset, baseBAdded } = useDosing();
    const [confirm, setConfirm] = useState(null);   // { title, message, label, run }
    const [open, setOpen] = useState(loadOpen);    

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
    // Base B missing from the last pair (backend sends null while a pair is running)
    const shortB = state?.base_b_shortfall ?? null;

    const pill = !available ? ["Turned off", "off"] : online ? ["Online", "online"] : ["Offline", "offline"];

    const askDose = (row, ml) => {
        const what = row.id === "nutrients"
            ? `${ml} mL of Base A, then ${ml} mL of Base B a minute later`
            : `${ml} mL of ${row.label}`;
        setConfirm({
            title: "Dose the reservoir?",
            message: `This adds ${what} to the reservoir.`,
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
                {/* the title is the collapse button; arrow + hint sit right after it */}
                <h2>
                    <button
                        type="button"
                        className="dosing-toggle"
                        onClick={toggleOpen}
                        aria-expanded={open}
                        aria-controls="dosing-body"
                    >
                        Dosing
                        <span className="dosing-toggle-chip">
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
                </h2>
                <div className="dosing-heading-right">
                    <span className={`dosing-pill ${pill[1]}`}>{pill[0]}</span>
                    <button
                        type="button"
                        className="dosing-button dosing-stop"
                        disabled={!available || busy || !dosing}
                        onClick={stop}
                    >
                        Stop
                    </button>
                </div>
            </div>

            {error && <p className="dosing-error" role="alert">{error}</p>}

            {!available ? (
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

                    {/* collapsible part. inert = hidden content can't be tabbed into */}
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
<<<<<<< HEAD
                            {missingB !== null && (
                                <div className="dosing-match">
                                    <p className="dosing-note">
                                        The last Base B dose didn't complete ({missingB} mL short).
                                        Dose it to match Base A, unless you saw pump 1 run.
                                    </p>
                                    <ManualRow
                                        key={`nutrient_b-${missingB}`}
                                        row={{ id: "nutrient_b", label: "Base B", defaultMl: missingB, pumps: ["nutrient_b"] }}
                                        pumps={pumps}
                                        disabled={controlsDisabled}
                                        onDose={askDose}
                                    />
=======
                            {shortB && (
                                <div className="dosing-match" role="status">
                                    {shortB.certain ? (
                                        <p className="dosing-note">
                                            Base B came up {shortB.ml} mL short after the last Base A.
                                            {auto.nutrients
                                                ? " Automatic dosing will add it at its next check."
                                                : " Add it so the two stay equal."}
                                        </p>
                                    ) : (
                                        <p className="dosing-note">
                                            Base B may not have been added after the last Base A ({shortB.ml} mL).
                                            Did the Base B bottle go down?
                                            {auto.nutrients && " Automatic nutrients are paused until you choose."}
                                        </p>
                                    )}
                                    <div className="dosing-match-actions">
                                        {!shortB.certain && (
                                            <button
                                                type="button"
                                                className="dosing-button"
                                                disabled={busy || dosing}
                                                onClick={baseBAdded}
                                            >
                                                Base B was added
                                            </button>
                                        )}
                                        <button
                                            type="button"
                                            className="dosing-button"
                                            disabled={controlsDisabled}
                                            onClick={() => askDose(
                                                { id: "nutrient_b", label: "Base B" }, shortB.ml,
                                            )}
                                        >
                                            Add {shortB.ml} mL Base B now
                                        </button>
                                    </div>
>>>>>>> f6113f35ead54965afad96c72991bb99cbff6fff
                                </div>
                            )}
                            {!online && <p className="dosing-note">The dosing board is offline.</p>}
                        </div>
                    </div>

                    {state?.recent?.length > 0 && (
                        <div className="dosing-recent">
                            <h3>Recent doses</h3>
                            <ul>
                                {state.recent.slice(0, 5).map((d) => (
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
