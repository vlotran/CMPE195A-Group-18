/**
 * What each sensor card measures, shown when the user clicks the card's info icon.
 * Replaces the old hover hints (the `title` attribute), which phones can't show.
 *
 * Fields:
 *   measures  what the reading is, in plain words
 *   sensor    the hardware it comes from
 *   unit      how the value is shown on the card
 *   notes     extra lines (how to read it, what affects it)
 *
 * The NORMAL / WARNING / DANGER line is added by SensorCard from its TOLERANCE,
 * so it can't drift out of sync with the real alert rules.
 */
export const SENSOR_INFO = {
    temperature: {
        measures: "Temperature of the air around the plants.",
        sensor: "BME280 or BME680, whichever is chosen above the cards or in Appearance",   // Dashboard passes the exact one
        unit: "°C or °F. Change it above the cards or in Appearance.",
        notes: [],
    },
    humidity: {
        measures: "Relative humidity: how much water vapor the air holds compared with the most it could hold at this temperature.",
        sensor: "BME280 or BME680, whichever is chosen above the cards or in Appearance",   // Dashboard passes the exact one
        unit: "% (0-100)",
        notes: [],
    },
    gas_resistance: {
        measures: "Raw reading from the BME680's heated gas sensor. VOCs in the air (fumes, odors, decaying plant matter) lower the resistance.",
        sensor: "BME680",
        unit: "kΩ (kilo-ohms). Higher = cleaner air.",
        notes: [
            "Watch the trend, not the number: normal values can differ from one sensor to another.",
            "This reading has no tolerant range and doesn't send alerts.",
        ],
    },
    ph: {
        measures: "How acidic or basic the nutrient water is. pH affects how well roots can take up nutrients.",
        sensor: "Atlas Scientific EZO-pH",
        unit: "pH, no unit (0–14). 7 is neutral; lower is more acidic.",
        notes: [],
    },
    tds_ppm: {
        measures: "Total dissolved solids: how much nutrient (dissolved salts) is in the water.",
        sensor: "Analog TDS/EC board (read through an ADS1115) and a DS18B20 water probe",
        unit: "ppm on the 500 scale. EC, in mS/cm, is shown under the value.",
        notes: ["ppm × 2 = µS/cm"],
    },
    water_temperature: {
        measures: "Temperature of the nutrient water around the roots.",
        sensor: "DS18B20 waterproof probe",
        unit: "°C or °F. Change it above the cards or in Appearance.",
        notes: [],
    },
};