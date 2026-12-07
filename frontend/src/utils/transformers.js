/**
 * this will convert backend data into format that react in frontend can read
 * Flow: Backend -> transformer.js -> UI
 */

export function mapSystemStatusToDevice(systemStatus) {
    return {
        // Controller name from /api/status (set via CONTROLLER_NAME or Pi hostname).
        // Replaces the old workaround that showed the active threshold profile name.
        name: systemStatus?.controller_name || "Smart Hydroponic System",   

        status: systemStatus?.status || "offline",
        lastUpdated: systemStatus?.timestamp || null,
        usingMock: systemStatus?.sensors?.using_mock ?? true,

        // Kept in case you want to show the profile elsewhere (e.g. Dashboard header)
        activeProfile: systemStatus?.active_configuration || null,
    };
}

export function mapActiveConfigToThresholds(config) {
    return {
        temperature: {
            min: config?.temp_min ?? 0,
            max: config?.temp_max ?? 0,
        },
        humidity: {
            min: config?.humidity_min ?? 0,
            max: config?.humidity_max ?? 0,
        },
        ph: {
            min: config?.ph_min ?? 0,
            max: config?.ph_max ?? 0,
        },
        // BME680 thresholds
        pressure: {
            min: config?.pressure_min ?? 0,
            max: config?.pressure_max ?? 0,
        },
        // Water: TDS (ppm, 500 scale) and water temperature (C)
        tds_ppm: {
            min: config?.tds_min ?? 0,
            max: config?.tds_max ?? 0,
        },
        water_temperature: {
            min: config?.water_temp_min ?? 0,
            max: config?.water_temp_max ?? 0,
        },
    };
}

export function mapLatestReadingsToCurrent(latestResponse) {
    const rows = latestResponse?.data || [];

    let temperature = null;
    let humidity = null;
    let ph = null;

    let pressure = null;    // NEW
    let gasResistance = null;   // BME680 raw gas resistance, kOhm (display only)

    // TDS/EC sensor (display only, no thresholds yet)
    let tdsPpm = null;
    let ec = null;
    let waterTemperature = null;
    
    let latestTimestamp = null;

    // Air temperature / humidity per sensor; the dashboard shows the one the
    // user picked on the Dashboard (contexts/AirSensorContext.jsx)
    const byAirSensor = {
        bme280: { temperature: null, humidity: null },
        bme680: { temperature: null, humidity: null },
    };

    rows.forEach((row) => {
        if (!latestTimestamp || (row.timestamp && row.timestamp > latestTimestamp)) {
            latestTimestamp = row.timestamp;
        }

        if (row.sensor_type === "bme280" || row.sensor_type === "bme680") {
            if (row.temperature !== null && row.temperature !== undefined) {
                temperature = row.temperature;
            }
            if (row.humidity !== null && row.humidity !== undefined) {
                humidity = row.humidity;
            }
            byAirSensor[row.sensor_type].temperature = row.temperature ?? null;
            byAirSensor[row.sensor_type].humidity = row.humidity ?? null;
        }

        // Pressure and gas resistance are taken from the BME680 only
        // (the BME280 also reports pressure; we ignore it on purpose)
        if (row.sensor_type === "bme680") {
            if (row.pressure !== null && row.pressure !== undefined) {
                pressure = row.pressure;
            }
            if (row.gas_resistance !== null && row.gas_resistance !== undefined) {
                gasResistance = ohmsToKohm(row.gas_resistance);
            }
        }

        if (row.sensor_type === "ec") {
            tdsPpm = row.tds_ppm ?? null;
            ec = row.ec ?? null;
            waterTemperature = row.water_temperature ?? null;
        }

        if (row.sensor_type === "ph") {
            if (row.ph !== null && row.ph !== undefined) {
                ph = row.ph;
            }
        }
    });

    return {
        temperature,
        humidity,
        ph,
        pressure,               // NEW
        gas_resistance: gasResistance,   // kOhm
        tds_ppm: tdsPpm,
        ec,
        water_temperature: waterTemperature,
        timestamp: latestTimestamp,
        byAirSensor,   // { bme280: {temperature, humidity}, bme680: {...} }
    };
}

// The BME680 reports gas resistance in ohms (e.g. 142350); the dashboard shows kOhm
export const ohmsToKohm = (ohms) => Number(ohms) / 1000;

// Gas resistance history in kOhm (same shape as mapHistoricalRowsToMetricChart)
export function mapGasResistanceChart(historicalResponse) {
    const chart = mapHistoricalRowsToMetricChart(historicalResponse, "gas_resistance");
    return { ...chart, data: chart.data.map(ohmsToKohm) };
}

// Air temperature + humidity history for each sensor (same shape as the other charts)
export function mapAirSensorCharts(bme280History, bme680History) {
    return {
        bme280: {
            temperature: mapHistoricalRowsToMetricChart(bme280History, "temperature"),
            humidity: mapHistoricalRowsToMetricChart(bme280History, "humidity"),
        },
        bme680: {
            temperature: mapHistoricalRowsToMetricChart(bme680History, "temperature"),
            humidity: mapHistoricalRowsToMetricChart(bme680History, "humidity"),
        },
    };
}

export function mapHistoricalRowsToMetricChart(historicalResponse, metricKey) {
    const rows = historicalResponse?.data || [];

    const dataPoints = rows
        .filter((row) => row[metricKey] !== null && row[metricKey] !== undefined)
        .map((row) => ({
            timestamp: row.timestamp,
            value: row[metricKey],
        }))
        .reverse();

    return {
        data: dataPoints.map(point => point.value),
        timestamps: dataPoints.map(point => point.timestamp)
    };
}

export function buildDashboardData({
    systemStatus,
    activeConfiguration,
    latestReadings,
    temperatureHistory,
    humidityHistory,
    phHistory,
    bme680History,   
    ecHistory,
}) {
    return {
        device: mapSystemStatusToDevice(systemStatus),
        thresholds: mapActiveConfigToThresholds(activeConfiguration),
        current: mapLatestReadingsToCurrent(latestReadings),
        charts: {
            temperature: mapHistoricalRowsToMetricChart(
                temperatureHistory,
                "temperature"
            ),
            humidity: mapHistoricalRowsToMetricChart(humidityHistory, "humidity"),
            ph: mapHistoricalRowsToMetricChart(phHistory, "ph"),

            pressure: mapHistoricalRowsToMetricChart(bme680History, "pressure"),     
            gas_resistance: mapGasResistanceChart(bme680History),   // kOhm
            tds_ppm: mapHistoricalRowsToMetricChart(ecHistory, "tds_ppm"),
            water_temperature: mapHistoricalRowsToMetricChart(ecHistory, "water_temperature"),

        },
    };
}