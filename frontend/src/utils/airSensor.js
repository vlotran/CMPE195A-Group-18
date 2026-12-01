// The two sensors that both measure air temperature and humidity.
// Kept out of AirSensorContext.jsx so that file only exports components (Vite fast refresh)
export const BME280 = "bme280";
export const BME680 = "bme680";
export const AIR_SENSOR_LABEL = { [BME280]: "BME280", [BME680]: "BME680" };