"""
Mock TDS/EC sensor for development
Simulates a nutrient solution around 700 ppm (500 scale) at about 20 C
"""

import random
from datetime import datetime
from typing import Dict, Any
from ..base_sensor import BaseSensor


class ECMock(BaseSensor):
    """Mock TDS/EC + water temperature sensor"""

    def __init__(self):
        super().__init__(sensor_id="ec", name="TDS/EC Sensor (MOCK)")
        self.base_tds = 700.0       # ppm, 500 scale
        self.tds_variation = 25.0
        self.base_water_temp = 20.0
        self.temp_variation = 0.5

    async def read(self) -> Dict[str, Any]:
        tds = max(0.0, self.base_tds + random.uniform(-self.tds_variation, self.tds_variation))
        water_temp = self.base_water_temp + random.uniform(-self.temp_variation, self.temp_variation)

        self.last_reading = {
            "tds_ppm": round(tds),
            "ec": round(tds * 2 / 1000, 3),    # mS/cm
            "water_temperature": round(water_temp, 2),
            "temperature_compensated": True,
        }
        self.last_reading_time = datetime.now().isoformat()
        return self.last_reading

    def set_tds(self, ppm: float):
        """Set base TDS for testing"""
        self.base_tds = max(0.0, ppm)
