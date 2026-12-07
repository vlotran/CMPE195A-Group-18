/**
 * SensorDisplayToggles: the two display switches for the Dashboard's
 * Sensors section (also still on the Appearance page; same settings).
 * 
 * Why changed to Dashboard: in usability testing, people looked for the unit switch on the
 * Dashboard, next to the readings, not on a separate page.
 * 
 */
import React from "react";
import { useTempUnit } from "../contexts/TempUnitContext.jsx";
import { useAirSensor } from "../contexts/AirSensorContext.jsx";
import { BME280, BME680, AIR_SENSOR_LABEL } from "../utils/airSensor.js";
import { CELSIUS, FAHRENHEIT } from "../utils/units.js";
import "../styles/sensorDisplayToggles.css";

/** One labeled segmented control: label + [ option | option ] */
function Segmented({ label, title, options, value, onChange }) {
    return (
        <div className="display-toggle" title={title}>
            <span className="display-toggle-label">{label}</span>
            <div className="display-toggle-options" role="group" aria-label={label}>
                {options.map((opt) => (
                    <button
                        key={opt.value}
                        type="button"
                        className={value === opt.value ? "display-toggle-option active" : "display-toggle-option"}
                        onClick={() => onChange(opt.value)}
                        aria-pressed={value === opt.value}
                    >
                        {opt.label}
                    </button>
                ))}
            </div>
        </div>
    );
}

function SensorDisplayToggles() {
    const { tempUnit, setTempUnit } = useTempUnit();
    const { airSensor, setAirSensor } = useAirSensor();

    return (
        <div className="display-toggles">
            <Segmented
                label="Unit"
                title="Temperature unit for the cards and charts"
                options={[
                    { value: CELSIUS, label: "°C" },
                    { value: FAHRENHEIT, label: "°F" },
                ]}
                value={tempUnit}
                onChange={setTempUnit}
            />
            <Segmented
                label="Air sensor"
                title="Which sensor the Air Temperature and Air Humidity cards and charts show"
                options={[BME280, BME680].map((s) => ({ value: s, label: AIR_SENSOR_LABEL[s] }))}
                value={airSensor}
                onChange={setAirSensor}
            />
        </div>
    );
}

export default SensorDisplayToggles;
