"""
Real TDS/EC sensor for Raspberry Pi
Analog TDS board (DFRobot SEN0244 compatible) read through an ADS1115 ADC,
temperature-compensated with a DS18B20 water probe on 1-Wire (GPIO4).

Calibrated on the Arduino Mega in 1413 uS/cm (707 ppm) solution: see EC_K_VALUE.
"""
import asyncio
import glob
import statistics
import time
from datetime import datetime
from typing import Any, Dict, Optional

from ..base_sensor import BaseSensor
from ...config.settings import settings
from ...utils.logger import logger

try:
    import smbus2
    SMBUS_AVAILABLE = True
except ImportError:
    SMBUS_AVAILABLE = False
    logger.warning("smbus2 not available - install with: pip install smbus2")

# ADS1115: single-shot conversion of AIN0 vs GND, +/-4.096 V range, 128 SPS,
# comparator off. The TDS board outputs 0-2.3 V, just over the +/-2.048 V range.
ADS_REG_CONVERSION = 0x00
ADS_REG_CONFIG = 0x01
ADS_CONFIG = [0xC3, 0x83]
ADS_VOLTS_PER_STEP = 4.096 / 32768
SAMPLES = 30                          # median of 30, like the Mega sketch
DS18B20_GLOB = "/sys/bus/w1/devices/28-*/w1_slave"
DEFAULT_WATER_TEMP_C = 25.0           # used if the DS18B20 can't be read


def tds_from_voltage(voltage: float, temp_c: float, k_value: float) -> float:
    """
    TDS (ppm, 500 scale) from the board's output voltage.
    Same formula as the DFRobot reference code and our Mega calibration sketch.
    """
    compensated = voltage / (1.0 + 0.02 * (temp_c - 25.0))
    raw = (133.42 * compensated**3 - 255.86 * compensated**2 + 857.39 * compensated) * 0.5
    return max(raw * k_value, 0.0)


def read_water_temperature() -> Optional[float]:
    """DS18B20 temperature in C from the kernel 1-Wire driver, or None."""
    devices = glob.glob(DS18B20_GLOB)
    if not devices:
        return None
    try:
        with open(devices[0]) as f:
            lines = f.read().splitlines()
    except OSError:
        return None
    if len(lines) < 2 or not lines[0].endswith("YES"):      # CRC check failed
        return None
    try:
        temp = int(lines[1].split("t=")[1]) / 1000.0
    except (IndexError, ValueError):
        return None
    # 85.0 is the DS18B20's power-on value, not a real reading
    return temp if -20 < temp < 60 and temp != 85.0 else None


class ECReal(BaseSensor):
    """Real TDS/EC sensor via ADS1115 + DS18B20"""

    def __init__(self):
        super().__init__("ec", "TDS/EC Sensor (ADS1115) + DS18B20")
        self.address = settings.ec_ads_address
        self.k_value = settings.ec_k_value

        if not SMBUS_AVAILABLE:
            logger.error("smbus2 not installed")
            self.is_initialized = False
            return

        try:
            self.bus = smbus2.SMBus(1)
            self._read_voltage_once()          # raises if the ADS1115 isn't there
            self.is_initialized = True
            if read_water_temperature() is None:
                logger.warning(
                    "DS18B20 not found - TDS will be compensated at 25 C "
                    "(enable 1-Wire: dtoverlay=w1-gpio,gpiopin=4)"
                )
            logger.info(f"TDS/EC sensor initialized (ADS1115 at 0x{self.address:02x})")
        except Exception as e:
            logger.error(f"Failed to initialize TDS/EC sensor: {e}")
            self.is_initialized = False

    def _read_voltage_once(self) -> float:
        self.bus.write_i2c_block_data(self.address, ADS_REG_CONFIG, ADS_CONFIG)
        time.sleep(0.01)                       # one conversion takes ~8 ms at 128 SPS
        hi, lo = self.bus.read_i2c_block_data(self.address, ADS_REG_CONVERSION, 2)
        raw = (hi << 8) | lo
        if raw & 0x8000:                       # two's complement
            raw -= 1 << 16
        return raw * ADS_VOLTS_PER_STEP

    def _blocking_read(self) -> Dict[str, Any]:
        voltage = statistics.median(self._read_voltage_once() for _ in range(SAMPLES))
        water_temp = read_water_temperature()
        temp_for_comp = water_temp if water_temp is not None else DEFAULT_WATER_TEMP_C

        tds = tds_from_voltage(voltage, temp_for_comp, self.k_value)
        return {
            "tds_ppm": round(tds),
            "ec": round(tds * 2 / 1000, 3),    # mS/cm (500 scale: ppm x 2 = uS/cm)
            "water_temperature": round(water_temp, 2) if water_temp is not None else None,
            "voltage": round(voltage, 4),
            "temperature_compensated": water_temp is not None,
        }

    async def read(self) -> Dict[str, Any]:
        if not self.is_initialized:
            raise RuntimeError("TDS/EC sensor not initialized")

        loop = asyncio.get_event_loop()
        self.last_reading = await loop.run_in_executor(None, self._blocking_read)
        self.last_reading_time = datetime.now().isoformat()
        logger.debug(f"TDS/EC reading: {self.last_reading}")
        return self.last_reading


if __name__ == "__main__":
    async def test():
        sensor = ECReal()
        print(await sensor.read())

    asyncio.run(test())
