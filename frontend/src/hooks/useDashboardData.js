/**
 * use this to call api.js then use transformer.js to feed data to UI
 * Flow: api.js -> transformer.js -> react state -> ui
 */
import { useCallback, useEffect, useState } from "react";
import {
    fetchSystemStatus,
    fetchLatestReadings,
    fetchActiveConfiguration,
    fetchHistoricalData,
} from "../services/api";

import {
    mapSystemStatusToDevice,
    mapActiveConfigToThresholds,
    mapLatestReadingsToCurrent,
    mapHistoricalRowsToMetricChart,
    mapGasResistanceChart,
    mapAirSensorCharts,
} from "../utils/transformers";

export default function useDashboardData() {
    const [device, setDevice] = useState(null);
    const [current, setCurrent] = useState(null);
    const [thresholds, setThresholds] = useState(null);

    // the active profile itself (name, description, all min/max), for ProfileIndicator
    const [activeProfile, setActiveProfile] = useState(null);
    const [charts, setCharts] = useState(null);

    const [loading, setLoading] = useState(true);
    const [error, setError] = useState(null);

    // Load everything once
    useEffect(() => {
        async function loadData() {
            try {
                setLoading(true);

                const [
                    systemStatus,
                    latestReadings,
                    activeConfig,
                    bme280History,   // air temperature + humidity
                    phHistory,
                    bme680History,   // pressure + gas resistance
                    ecHistory,       // TDS (ppm) + water temperature
                ] = await Promise.all([
                    fetchSystemStatus(),
                    fetchLatestReadings(),
                    fetchActiveConfiguration(),
                    // 24h at a 30s read interval = 2,880 rows; 3,000 leaves headroom.
                    // Chart AND the expanded-view average both use this same data.
                    // (one BME280 fetch feeds both air charts; was fetched twice)
                    fetchHistoricalData({ sensorType: "bme280", hours: 24, limit: 3000 }),
                    fetchHistoricalData({ sensorType: "ph",     hours: 24, limit: 3000 }),
                    // one BME680 fetch: gas resistance, pressure, and its own air temp + humidity
                    fetchHistoricalData({ sensorType: "bme680", hours: 24, limit: 3000 }),
                    fetchHistoricalData({ sensorType: "ec",     hours: 24, limit: 3000 }),
                ]);

                // Transform data
                setDevice(mapSystemStatusToDevice(systemStatus));
                setCurrent(mapLatestReadingsToCurrent(latestReadings));
                setThresholds(mapActiveConfigToThresholds(activeConfig));
                setActiveProfile(activeConfig);   

                setCharts({
                    temperature: mapHistoricalRowsToMetricChart(bme280History, "temperature"),
                    humidity: mapHistoricalRowsToMetricChart(bme280History, "humidity"),
                    
                    // both sensors' air charts; Dashboard shows the one picked on the Dashboard
                    byAirSensor: mapAirSensorCharts(bme280History, bme680History),
                    ph: mapHistoricalRowsToMetricChart(phHistory, "ph"),

                    // air pressure and gas resistance from BME680
                    pressure: mapHistoricalRowsToMetricChart(bme680History, "pressure"),
                    gas_resistance: mapGasResistanceChart(bme680History),   // kOhm
                    tds_ppm: mapHistoricalRowsToMetricChart(ecHistory, "tds_ppm"),
                    water_temperature: mapHistoricalRowsToMetricChart(ecHistory, "water_temperature"),
                });
            } catch (err) {
                console.error(err);
                setError(err.message);
            } finally {
                setLoading(false);
            }
        }

        loadData();
    }, []);

    // Poll latest values every 5 seconds
    useEffect(() => {
        const interval = setInterval(async () => {
            try {
                const latestReadings = await fetchLatestReadings();
                setCurrent(mapLatestReadingsToCurrent(latestReadings));
            } catch (err) {
                console.error("Polling error: ", err);
            }
        }, 5000);

        return () => clearInterval(interval);
    }, []);

    // re-read the active profile. The first load only happens once, so without
    // this the cards kept the OLD profile's thresholds after "Use" in Settings until
    // the page was reloaded. App calls this whenever the Dashboard tab is opened.
    const refreshProfile = useCallback(async () => {
        try {
            const activeConfig = await fetchActiveConfiguration();
            setActiveProfile(activeConfig);
            setThresholds(mapActiveConfigToThresholds(activeConfig));
        } catch (err) {
            // keep showing the last known profile rather than blanking the dashboard
            console.error("Profile refresh failed: ", err);
        }
    }, []);

    return { device, current, thresholds, charts, activeProfile, refreshProfile, loading, error, };
}