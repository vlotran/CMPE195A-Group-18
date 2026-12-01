/**
 * Which sensor the Air Temperature and Air Humidity cards (and their charts)
 * show: the BME280 or the BME680. Both measure temperature and humidity.
 *
 * Display preference only, saved in localStorage like the temperature unit.
 * Alerts are not affected: the backend still checks both sensors.
 */

import { createContext, useContext, useEffect, useState } from "react";
import { BME280, BME680 } from "../utils/airSensor.js";

const STORAGE_KEY = "airSensor";

const AirSensorContext = createContext({
    airSensor: BME280,
    setAirSensor: () => {},
});

export function AirSensorProvider({ children }) {
    const [airSensor, setAirSensor] = useState(() => {
        // read storage once on mount, not every render
        try {
            return localStorage.getItem(STORAGE_KEY) === BME680 ? BME680 : BME280;
        } catch {
            return BME280;
        }
    });

    useEffect(() => {
        try {
            localStorage.setItem(STORAGE_KEY, airSensor);
        } catch {
            // non-fatal
        }
    }, [airSensor]);

    return (
        <AirSensorContext.Provider value={{ airSensor, setAirSensor }}>
            {children}
        </AirSensorContext.Provider>
    );
}

// The hook lives next to its Provider on purpose (same as TempUnitContext).
// eslint-disable-next-line react-refresh/only-export-components
export function useAirSensor() {
    return useContext(AirSensorContext);
}