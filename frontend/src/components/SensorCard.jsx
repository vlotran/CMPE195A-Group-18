import React, { useEffect, useId, useRef, useState } from "react";
import { useTempUnit } from "../contexts/TempUnitContext.jsx";
import { formatTemp } from "../utils/units.js";
import { SENSOR_INFO } from "../utils/sensorInfo.js";
import infoIcon from "../assets/icons/info.png";

import "../styles/sensorCard.css";
/**
 * Sensor card will be use to display: 
 *  temp: C or F
 *  Humidity: %
 *  pH: double
 *  Air Pressure: hPa (BME680)
 *  Gas Resistance: kOhm (BME680, display only: higher = cleaner air)
 *  Water TDS: ppm (500 scale), Water Temp: C or F (TDS/EC sensor)
 *  status: Normal/Warning/Danger
 *
 *  Display-only cards (no min/max) show a neutral border and a `subtitle`
 *  line in place of the status pill. Status cards show `subtitle` (e.g. the
 *  EC under TDS) as a small line under the value.
 *
 *  The info icon (top right sensorCard) opens a panel over the card explaining the sensor,
 *  its unit and the status colors (text in utils/sensorInfo.js). It replaced the
 *  old hover hints. Closes with the icon again, Escape, or a click outside the card.
 */

// Must match TOLERANCE in backend/src/services/alert_evaluator.py
const TOLERANCE = {
    temperature: 2.0, humidity: 5.0, ph: 0.3, pressure: 10.0,
    tds_ppm: 100, water_temperature: 2.0,
};

// Suffix for non-temperature metrics; temperature comes from the context
const UNIT_LABEL = { humidity: " %", ph: "", pressure: " hPa", gas_resistance: " kΩ", tds_ppm: " ppm" };

// Metrics stored in Celsius and shown in the user's chosen unit
const TEMP_METRICS = new Set(["temperature", "water_temperature"]);

// "within 2 °C (3.6 °F)", "within 5 %", "within 0.3"
function toleranceText(metric, tol) {
    if (TEMP_METRICS.has(metric)) {
        return `${tol} °C (${Number((tol * 1.8).toFixed(1))} °F)`;
    }
    return `${tol}${UNIT_LABEL[metric] ?? ""}`;
}

// `sensorNote` (optional) replaces the info panel's Sensor line, e.g. which of
// the two air sensors this widget is showing right now
function SensorCard({ title, value, min, max, metric, subtitle, sensorNote }) {
    const { tempUnit } = useTempUnit();
    const [infoOpen, setInfoOpen] = useState(false);
    const cardRef = useRef(null);
    const infoButtonRef = useRef(null);
    const panelId = useId();

    const info = SENSOR_INFO[metric];
    const displayOnly = min == null || max == null;
    const tol = TOLERANCE[metric] ?? 0;

    // Close on Escape or a click outside the card; focus goes back to the icon on Escape
    useEffect(() => {
        if (!infoOpen) return undefined;
        const onKey = (e) => {
            if (e.key === "Escape") {
                setInfoOpen(false);
                infoButtonRef.current?.focus();
            }
        };
        const onPointer = (e) => {
            if (cardRef.current && !cardRef.current.contains(e.target)) setInfoOpen(false);
        };
        document.addEventListener("keydown", onKey);
        document.addEventListener("mousedown", onPointer);
        document.addEventListener("touchstart", onPointer);
        return () => {
            document.removeEventListener("keydown", onKey);
            document.removeEventListener("mousedown", onPointer);
            document.removeEventListener("touchstart", onPointer);
        };
    }, [infoOpen]);

    const hasValue = value !== null && value !== undefined && Number.isFinite(Number(value));
    const n = Number(value);

    // Convert only for display, as the last step
    // pressure rounded to 1 decimal so "1013.25 hPa" doesn't overflow the card
    const shown = metric === "pressure" ? Number(n.toFixed(1))
        : metric === "tds_ppm" || metric === "gas_resistance" ? Math.round(n)
        : n;
    const display = !hasValue ? "—"
        : TEMP_METRICS.has(metric) ? formatTemp(n, tempUnit)
        : `${shown}${UNIT_LABEL[metric] ?? ""}`;

    let status = null;   // null = no status pill (display only, or no reading yet)
    if (!displayOnly && hasValue) {
        const minVal = Number(min);
        const maxVal = Number(max);
        if (n >= minVal && n <= maxVal) {
            status = "normal";
        } else if (n >= minVal - tol && n <= maxVal + tol) {
            status = "warning";
        } else {
            status = "danger";
        }
    }

    let className = "sensor-card";
    let content;
    if (displayOnly) {
        // Display-only: no thresholds for this metric
        className += " info";
        content = (
            <>
                <p className="sensor-value">{display}</p>
                <p className="sensor-subtitle">{subtitle ?? "Monitoring"}</p>
            </>
        );
    } else if (!status) {
        // No reading yet (e.g. the DS18B20 isn't connected): don't guess a status
        className += " info";
        content = (
            <>
                <p className="sensor-value">—</p>
                <p className="sensor-subtitle">No reading</p>
            </>
        );
    } else {
        className += ` ${status}${subtitle ? " has-subtitle" : ""}`;
        content = (
            <>
                <p className="sensor-value">{display}</p>
                {subtitle && <p className="sensor-subtitle">{subtitle}</p>}
                <p className="sensor-status">{status.toUpperCase()}</p>
            </>
        );
    }
    if (infoOpen) className += " info-open";

    return (
        <div className={className} ref={cardRef}>
            {info && (
                <button
                    type="button"
                    ref={infoButtonRef}
                    className="sensor-info-button"
                    onClick={() => setInfoOpen((open) => !open)}
                    aria-label={`About ${title}`}
                    aria-expanded={infoOpen}
                    aria-controls={panelId}
                >
                    {/* icons.png drawn as a mask, so it takes the text color in both themes */}
                    <span
                        className="sensor-info-icon"
                        style={{ "--icon": `url(${infoIcon})` }}
                        aria-hidden="true"
                    />
                </button>
            )}

            <h3>{title}</h3>
            {content}

            {info && infoOpen && (
                <div className="sensor-info-panel" id={panelId} role="region" aria-label={`About ${title}`}>
                    <h4>{title}</h4>
                    <p>{info.measures}</p>
                    <dl>
                        <dt>Sensor</dt>
                        <dd>{sensorNote ?? info.sensor}</dd>
                        <dt>Unit</dt>
                        <dd>{info.unit}</dd>
                        {!displayOnly && (
                            <>
                                <dt>Status</dt>
                                <dd>
                                    Normal inside your profile's range; Warning within{" "}
                                    {toleranceText(metric, tol)} of it; Danger beyond that.
                                </dd>
                            </>
                        )}
                    </dl>
                    {info.notes.length > 0 && (
                        <ul>
                            {info.notes.map((note) => <li key={note}>{note}</li>)}
                        </ul>
                    )}
                </div>
            )}
        </div>
    );
}
export default SensorCard;