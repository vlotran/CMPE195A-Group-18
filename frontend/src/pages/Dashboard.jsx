/**
 * Dashboard.jsx so that it can be used in both App.jsx and AppdDemo.jsx without duplication
 *
 * Displays sensor cards (Air Temperature, Air Humidity, Gas Resistance, Water pH,
 * Water TDS, Water Temp) and their historical charts. Gas resistance comes from
 * the BME680; TDS and water temperature from the TDS/EC sensor + DS18B20.
 * Extracted from App.jsx so each page has its own component
 *
 * Grouped into titled sections (components/DashboardSection.jsx):
 *   Camera & Controls, Nutrient & pH Dosing, Sensors (air row, then water row), Last 24 Hours
 *
 * The Sensors header holds the °C|°F and air sensor switches
 * (SensorDisplayToggles, moved here from the Appearance page).
 *
 * The active profile (ProfileIndicator) sits at the top of Sensors, because its
 * ranges decide each card's Normal / Warning / Danger status. Alerts stays in
 * the toolbar at the top of the page.
 */

import React from "react";
import SensorCard from "../components/SensorCard.jsx";
import SensorChart from "../components/SensorChart.jsx";
import ProfileIndicator from "../components/ProfileIndicator.jsx";
import CameraWidget from "../components/CameraWidget.jsx";
import AlertsButton from "../components/AlertsButton.jsx";   // NEW
import ActuatorControls from "../components/ActuatorControls.jsx";
import DosingControls from "../components/DosingControls.jsx";
import DashboardSection from "../components/DashboardSection.jsx";
import SensorDisplayToggles from "../components/SensorDisplayToggles.jsx";   // MOVED from Appearance
import { useAirSensor } from "../contexts/AirSensorContext.jsx";
import { AIR_SENSOR_LABEL, BME280, BME680 } from "../utils/airSensor.js";
import "../styles/dashboardEnter.css";   // fade-in / slide-up when the dashboard appears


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
    showDosing = false,   // the demo app has no backend, so it leaves this off
}) {
    // Air temperature / humidity come from the sensor picked with "Air sensor" in the Sensors header
    // The demo's mock data has no per-sensor values, so it is plain ones
    const { airSensor } = useAirSensor();
    const otherSensor = airSensor === BME280 ? BME680 : BME280;
    const airNow = current?.byAirSensor?.[airSensor]
        ?? { temperature: current?.temperature, humidity: current?.humidity };
    const airCharts = charts?.byAirSensor?.[airSensor]
        ?? { temperature: charts?.temperature, humidity: charts?.humidity };
    const sensorName = AIR_SENSOR_LABEL[airSensor];
    const airSourceNote = `${sensorName}, chosen above the cards or in Appearance (the ${AIR_SENSOR_LABEL[otherSensor]} measures this too)`;


    //"dashboard-enter" = fade-in / slide-up entrance (styles/dashboardEnter.css)
    return (
        <main className="dashboard dashboard-enter">
            {/* toolbar row: alert history on the right (the demo app has none) */}
            {onOpenAlerts && (
                <div className="dashboard-toolbar">
                    <AlertsButton count={alertCount} onClick={onOpenAlerts} />
                </div>
            )}

            <DashboardSection title="Camera & Controls" className="dashboard-section--controls">
                <div className="camera-actuator-layout">
                    <CameraWidget />
                    <ActuatorControls
                        state={actuatorState}
                        error={actuatorError}
                        busy={actuatorBusy}
                        onSetOutput={onSetActuator}
                        onSaveSchedule={onSaveLightSchedule}
                        onSetAutomatic={onSetAutomatic}
                    />
                </div>
            </DashboardSection>

            {showDosing && (
                <DashboardSection title="Nutrient & pH Dosing" className="dashboard-section--dosing">
                    <DosingControls />
                </DashboardSection>
            )}

            {/* Sensor cards: air on the first row, water chemistry on the second */}
            <DashboardSection
                title="Sensors"
                actions={<SensorDisplayToggles />}
                className="dashboard-section--sensors"
            >
                {/* MOVED here from the toolbar: the profile sets these cards' ranges */}
                <ProfileIndicator profile={profile} onManage={onManageProfiles} />

                <div className="card-grid">
                    <SensorCard
                        title="Air Temperature"
                        metric="temperature"
                        value={airNow.temperature}
                        sensorNote={airSourceNote}
                        min={thresholds?.temperature?.min ?? 0}
                        max={thresholds?.temperature?.max ?? 0}
                    />
                    <SensorCard
                        title="Air Humidity"
                        metric="humidity"
                        value={airNow.humidity}
                        sensorNote={airSourceNote}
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
                    />
                </div>
                <div className="card-grid card-grid-water">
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
                    />
                    <SensorCard
                        title="Water Temp"
                        metric="water_temperature"
                        value={current?.water_temperature}
                        min={thresholds?.water_temperature?.min ?? 0}
                        max={thresholds?.water_temperature?.max ?? 0}
                    />
                </div>
            </DashboardSection>

            <DashboardSection title="Charts (Last 24 hours)" className="dashboard-section--history">
                <div className="sensor-chart-grid">
                    <SensorChart
                        title={`Air Temperature Chart (${sensorName})`}
                        metric="temperature"
                        data={airCharts.temperature?.data ?? []}
                        timestamps={airCharts.temperature?.timestamps ?? []}
                    />
                    <SensorChart
                        title={`Air Humidity Chart (${sensorName})`}
                        metric="humidity"
                        data={airCharts.humidity?.data ?? []}
                        timestamps={airCharts.humidity?.timestamps ?? []}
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
                </div>
            </DashboardSection>
        </main>
    );
}

export default Dashboard;