/**
 * Appearance Page
 *
 * Holds the display preferences that used to sit in the top-right corner
 * of the Navbar:
 *  - Dark / Light theme toggle
 *  - Temperature unit (°C | °F)
 *  - Air sensor (BME280 | BME680): which sensor the Air Temperature and
 *    Air Humidity cards and charts show (AirSensorContext)
 *
 * The unit and air sensor switches are ALSO in the Dashboard's Sensors
 * header (components/SensorDisplayToggles.jsx). Both places use the same
 * contexts, so changing one updates the other.
 *
 * Both settings come from context, so this page takes no props:
 *  - Theme: ThemeContext sets <html data-theme>, and styles/theme.css
 *    swaps every color variable (saved in localStorage)
 *  - Unit: TempUnitContext, so SensorCard and SensorChart update the
 *    moment the unit changes
 */
import React from "react";
import darkModeIcon from "../assets/icons/darkmode.png";
import lightModeIcon from "../assets/icons/lightmode.png";
import { useTempUnit } from "../contexts/TempUnitContext.jsx";
import { useAirSensor } from "../contexts/AirSensorContext.jsx";
import { BME280, BME680, AIR_SENSOR_LABEL } from "../utils/airSensor.js";
import { useTheme, DARK } from "../contexts/useTheme.js";
import { CELSIUS, FAHRENHEIT } from "../utils/units.js";
import "../styles/appearance.css";
import "../styles/dashboardEnter.css"; 

function Appearance() {
    const { tempUnit, setTempUnit } = useTempUnit();
    const { airSensor, setAirSensor } = useAirSensor();
    const { theme, toggleTheme } = useTheme();
    const darkMode = theme === DARK;

    return (
        <div className="appearance-page">
            <h2 className="appearance-title">Appearance</h2>

            {/* Row 1: Dark / Light Mode - button shows current theme */}
            <div className="appearance-row">
                <span className="appearance-label">Theme</span>
                <button type="button" className="theme-toggle" onClick={toggleTheme}>
                    <img src={darkMode ? darkModeIcon : lightModeIcon} alt="" />
                    <span>{darkMode ? "Dark" : "Light"}</span>
                </button>
            </div>

            {/* Row 2: Temperature unit, segmented C | F */}
            <div className="appearance-row">
                <span className="appearance-label">Temperature unit</span>
                <div className="unit-toggle" role="group" aria-label="Temperature unit">
                    <button
                        type="button"
                        className={tempUnit === CELSIUS ? "unit-option active" : "unit-option"}
                        onClick={() => setTempUnit(CELSIUS)}
                        aria-pressed={tempUnit === CELSIUS}
                    >
                        °C
                    </button>
                    <button
                        type="button"
                        className={tempUnit === FAHRENHEIT ? "unit-option active" : "unit-option"}
                        onClick={() => setTempUnit(FAHRENHEIT)}
                        aria-pressed={tempUnit === FAHRENHEIT}
                    >
                        °F
                    </button>
                </div>
            </div>

            {/* Row 3: Air sensor, segmented BME280 | BME680 */}
            <div className="appearance-row">
                <div className="appearance-label-group">
                    <span className="appearance-label">Air sensor</span>
                    <span className="appearance-hint">
                        Which sensor the sensor widgets and charts show
                    </span>
                </div>
                <div className="unit-toggle" role="group" aria-label="Air sensor">
                    {[BME280, BME680].map((sensor) => (
                        <button
                            key={sensor}
                            type="button"
                            className={airSensor === sensor ? "unit-option active" : "unit-option"}
                            onClick={() => setAirSensor(sensor)}
                            aria-pressed={airSensor === sensor}
                        >
                            {AIR_SENSOR_LABEL[sensor]}
                        </button>
                    ))}
                </div>
            </div>
        </div>
    );
}

export default Appearance;