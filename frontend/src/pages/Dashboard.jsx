/**
 * Dashboard.jsx so that it can be used in both App.jsx and AppdDemo.jsx without duplication
 *
 * Displays sensor cards (Air Temperature, Air Humidity, Gas Resistance, Water pH,
 * Water TDS, Water Temp) and their historical charts. Gas resistance comes from
 * the BME680; TDS and water temperature from the TDS/EC sensor + DS18B20.
 * Extracted from App.jsx so each page has its own component
 */

import React from "react";
import SensorCard from "../components/SensorCard.jsx";
import SensorChart from "../components/SensorChart.jsx";
import ProfileIndicator from "../components/ProfileIndicator.jsx";
import CameraWidget from "../components/CameraWidget.jsx";
import AlertsButton from "../components/AlertsButton.jsx";   // NEW
import ActuatorControls from "../components/ActuatorControls.jsx";
import "../styles/dashboardEnter.css";   // NEW: fade-in / slide-up when the dashboard appears

// NEW props: profile (active threshold profile), onManageProfiles (opens Settings)
// NEW props: alertCount (unread warning/danger), onOpenAlerts (opens alert history)

function Dashboard({
    current,
    thresholds,
    charts,
    profile,
    onManageProfiles,
    alertCount,
    onOpenAlerts,
    actuatorState,
    actuatorError,
    actuatorBusy,
    onSetActuator,
    onSaveLightSchedule,
    onSetAutomatic,
}) {

    //"dashboard-enter" = fade-in / slide-up entrance (styles/dashboardEnter.css)
    return (
        <main className="dashboard dashboard-enter">
            {/* NEW: toolbar row: active profile on the left, alert history on the right */}
            <div className="dashboard-toolbar">
                <ProfileIndicator profile={profile} onManage={onManageProfiles} />
                {onOpenAlerts && <AlertsButton count={alertCount} onClick={onOpenAlerts} />}
            </div>

            <section className="camera-actuator-layout" aria-label="Camera and actuator controls">
                <CameraWidget />
                <ActuatorControls
                    state={actuatorState}
                    error={actuatorError}
                    busy={actuatorBusy}
                    onSetOutput={onSetActuator}
                    onSaveSchedule={onSaveLightSchedule}
                    onSetAutomatic={onSetAutomatic}
                />
            </section>

            {/* Sensor Cards: air on the first row, water chemistry on the second */}
            <section className="card-grid" aria-label="Air">
                <SensorCard
                    title="Air Temperature"
                    metric="temperature"
                    value={current?.temperature ?? 0}
                    min={thresholds?.temperature?.min ?? 0}
                    max={thresholds?.temperature?.max ?? 0}
                />
                <SensorCard
                    title="Air Humidity"
                    metric="humidity"
                    value={current?.humidity ?? 0}
                    min={thresholds?.humidity?.min ?? 0}
                    max={thresholds?.humidity?.max ?? 0}
                />
                {/* Raw BME680 gas resistance, display only (no min/max -> no status or alerts).
                    Replaces the old 1-4 "Air Quality" score, which came from uncalibrated
                    cutoffs; normal values differ from sensor to sensor. */}
                <SensorCard
                    title="Gas Resistance"
                    metric="gas_resistance"
                    value={current?.gas_resistance}
                    subtitle="Higher = cleaner air"
                    hint="Raw BME680 gas sensor reading. VOCs in the air lower the resistance, so a drop means more VOCs. Humidity also lowers it."
                />
            </section>

            <section className="card-grid card-grid-water" aria-label="Water chemistry">
                <SensorCard
                    title="Water pH"
                    metric="ph"
                    value={current?.ph ?? 0}
                    min={thresholds?.ph?.min ?? 0}
                    max={thresholds?.ph?.max ?? 0}
                />
                <SensorCard
                    title="Water TDS"
                    metric="tds_ppm"
                    value={current?.tds_ppm}
                    min={thresholds?.tds_ppm?.min ?? 0}
                    max={thresholds?.tds_ppm?.max ?? 0}
                    subtitle={current?.ec != null ? `EC ${Number(current.ec).toFixed(2)} mS/cm` : "EC —"}
                    hint="ppm on the 500 scale (ppm × 2 = µS/cm)"
                />
                <SensorCard
                    title="Water Temp"
                    metric="water_temperature"
                    value={current?.water_temperature}
                    min={thresholds?.water_temperature?.min ?? 0}
                    max={thresholds?.water_temperature?.max ?? 0}
                />
            </section>

            <section className="sensor-chart-grid" style={{ marginTop: "40px" }}>
                <SensorChart
                    title="Air Temperature Chart"
                    metric="temperature"
                    data={charts?.temperature?.data ?? []}
                    timestamps={charts?.temperature?.timestamps ?? []}
                />
                <SensorChart
                    title="Air Humidity Chart"
                    metric="humidity"
                    data={charts?.humidity?.data ?? []}
                    timestamps={charts?.humidity?.timestamps ?? []}
                />
                <SensorChart
                    title="Gas Resistance Chart (kΩ)"
                    metric="gas_resistance"
                    data={charts?.gas_resistance?.data ?? []}
                    timestamps={charts?.gas_resistance?.timestamps ?? []}
                />
                <SensorChart
                    title="Water pH Chart"
                    metric="ph"
                    data={charts?.ph?.data ?? []}
                    timestamps={charts?.ph?.timestamps ?? []}
                />
                <SensorChart
                    title="Water TDS Chart (ppm, 500 scale)"
                    metric="tds_ppm"
                    data={charts?.tds_ppm?.data ?? []}
                    timestamps={charts?.tds_ppm?.timestamps ?? []}
                />
                <SensorChart
                    title="Water Temperature Chart"
                    metric="water_temperature"
                    data={charts?.water_temperature?.data ?? []}
                    timestamps={charts?.water_temperature?.timestamps ?? []}
                />
            </section>
        </main>
    );
}

export default Dashboard;