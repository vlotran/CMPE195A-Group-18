import { useState } from "react";
import fanIcon from "../assets/icons/fan.png";
import humidifierIcon from "../assets/icons/humidifier.png";
import lightIcon from "../assets/icons/light.png";
import "../styles/dashboardSection.css";   
import "../styles/actuatorControls.css";

/**
 * Controls panel: one row per relay output, then automatic control.
 *
 *   [icon] Fan            (Auto)   Off  [switch]
 *   [icon] Humidifier              On   [switch]
 *   [icon] Grow light              Off  [switch]
 *          [ ] Daily schedule   Start --:--   End --:--
 *   Automatic control                     [switch]
 *   ● Fan on   ○ Humidifier off          (only while automatic control is on)
 *
 * Each device is ONE switch (was an ON/OFF badge plus ON and OFF buttons).
 * Dividers reuse .dashboard-section-divider so they match the section titles.
 *
 * Backend rules shown in the UI:
 *  - switching the fan or humidifier by hand turns automatic control off
 *  - switching the grow light by hand turns its daily schedule off
 */

const ACTUATORS = [
    { id: "fan", label: "Fan", icon: fanIcon },
    { id: "humidifier", label: "Humidifier", icon: humidifierIcon },
];

// Rows automatic control drives
const AUTOMATIC_IDS = new Set(["fan", "humidifier"]);

// The clock icon is hidden (actuatorControls.css), so open the browser's time
// picker when the field itself is clicked. Older browsers without showPicker()
// still let the user type the time.
function openTimePicker(event) {
    try {
        event.currentTarget.showPicker?.();
    } catch {
        // showPicker() throws if the input is disabled; typing still works
    }
}

function Divider() {
    return <div className="dashboard-section-divider actuator-divider" aria-hidden="true" />;
}

/** Accessible on/off switch: a button with role="switch" */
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

/** Icon, name, optional badge, On/Off text and the switch */
function DeviceRow({ label, icon, isOn, badge, disabled, onToggle }) {
    return (
        <div className={`actuator-row ${isOn ? "on" : ""}`}>
            <span className="actuator-icon" style={{ "--icon": `url(${icon})` }} aria-hidden="true" />
            <strong className="actuator-name">{label}</strong>
            {badge && <span className="actuator-badge">{badge}</span>}
            <span className="actuator-state" aria-hidden="true">{isOn ? "On" : "Off"}</span>
            <Switch
                checked={isOn}
                disabled={disabled}
                onChange={onToggle}
                label={label}
            />
        </div>
    );
}

function LightScheduleForm({
    state,
    hardwareEnabled,
    busy,
    onSetOutput,
    onSaveSchedule,
}) {
    const [start, setStart] = useState(state?.light_start || "");
    const [end, setEnd] = useState(state?.light_end || "");
    const [scheduleEnabled, setScheduleEnabled] = useState(
        Boolean(state?.light_schedule_enabled),
    );
    const growLightOn = Boolean(state?.grow_light_on);

    return (
        <div className="light-schedule">
            <DeviceRow
                label="Grow light"
                icon={lightIcon}
                isOn={growLightOn}
                badge={scheduleEnabled ? "Scheduled" : null}
                disabled={!hardwareEnabled || busy}
                onToggle={(on) => onSetOutput("grow_light", on)}
            />

            {/* Indented under the grow light; times stay editable so they can be
                set before the schedule is turned on */}
            <div className="light-schedule-options">
                <label className="light-schedule-toggle">
                    <input
                        type="checkbox"
                        checked={scheduleEnabled}
                        disabled={
                            !hardwareEnabled
                            || busy
                            || (!scheduleEnabled && (!start || !end))
                        }
                        onChange={(event) => {
                            const enabled = event.target.checked;
                            setScheduleEnabled(enabled);
                            onSaveSchedule({
                                enabled,
                                start: start || null,
                                end: end || null,
                            });
                        }}
                    />
                    Daily schedule
                </label>
                <label>
                    Start
                    <input
                        type="time"
                        onClick={openTimePicker}
                        value={start}
                        disabled={busy}
                        onChange={(event) => {
                            const nextStart = event.target.value;
                            const enabled = scheduleEnabled && Boolean(nextStart && end);
                            setStart(nextStart);
                            setScheduleEnabled(enabled);
                            onSaveSchedule({
                                enabled,
                                start: nextStart || null,
                                end: end || null,
                            });
                        }}
                    />
                </label>
                <label>
                    End
                    <input
                        type="time"
                        onClick={openTimePicker}
                        value={end}
                        disabled={busy}
                        onChange={(event) => {
                            const nextEnd = event.target.value;
                            const enabled = scheduleEnabled && Boolean(start && nextEnd);
                            setEnd(nextEnd);
                            setScheduleEnabled(enabled);
                            onSaveSchedule({
                                enabled,
                                start: start || null,
                                end: nextEnd || null,
                            });
                        }}
                    />
                </label>
            </div>
        </div>
    );
}

function ActuatorControls({
    state,
    error,
    busy,
    onSetOutput,
    onSaveSchedule,
    onSetAutomatic,
}) {
    const hardwareEnabled = Boolean(state?.hardware_enabled);
    const automaticOn = Boolean(state?.automatic_enabled);
    const automaticAvailable = Boolean(state?.automatic_available);

    return (
        <section className="actuator-panel" aria-label="Shared Raspberry Pi controls">
            <div className="actuator-panel-heading">
                <h2>Controls</h2>
                {error && (
                    <span className="actuator-error" role="alert">
                        Controls are unavailable right now. Please try again later.
                    </span>
                )}
            </div>

            <div className="actuator-list">
                {ACTUATORS.map(({ id, label, icon }) => (
                    <div key={id}>
                        <DeviceRow
                            label={label}
                            icon={icon}
                            isOn={Boolean(state?.[`${id}_on`])}
                            badge={automaticOn && AUTOMATIC_IDS.has(id) ? "Auto" : null}
                            disabled={!hardwareEnabled || busy}
                            onToggle={(on) => onSetOutput(id, on)}
                        />
                        <Divider />
                    </div>
                ))}

                <LightScheduleForm
                    key={`${state?.light_start || ""}|${state?.light_end || ""}|${Boolean(state?.light_schedule_enabled)}`}
                    state={state}
                    hardwareEnabled={hardwareEnabled}
                    busy={busy}
                    onSetOutput={onSetOutput}
                    onSaveSchedule={onSaveSchedule}
                />
                <Divider />

                <div className="automatic-control">
                    <div className="automatic-text">
                        <strong>Automatic control</strong>
                        <span>
                            {!automaticAvailable && state?.automatic_block_reason
                                ? state.automatic_block_reason
                                : automaticOn
                                    ? "Fan and humidifier follow your profile's temperature and humidity ranges. Switching either one by hand turns this off."
                                    : "Let the fan and humidifier follow your profile's temperature and humidity ranges."}
                        </span>
                        {/* NEW: what automatic control is doing right now */}
                        {automaticOn && (
                            <div className="automatic-status" aria-label="Automatic control status">
                                {ACTUATORS.map(({ id, label }) => {
                                    const on = Boolean(state?.[`${id}_on`]);
                                    return (
                                        <span key={id} className={`automatic-status-item ${on ? "on" : ""}`}>
                                            <span className="automatic-status-dot" aria-hidden="true" />
                                            {label} {on ? "on" : "off"}
                                        </span>
                                    );
                                })}
                            </div>
                        )}
                    </div>
                    <Switch
                        checked={automaticOn}
                        disabled={!automaticAvailable || busy}
                        onChange={(on) => onSetAutomatic(on)}
                        label="Automatic temperature and humidity control"
                    />
                </div>
            </div>
        </section>
    );
}

export default ActuatorControls;