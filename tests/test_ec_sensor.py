"""Tests for the TDS/EC sensor: formula, DS18B20 parsing, mock, and the DB migration"""

import asyncio
import sqlite3

import pytest

from backend.src.sensors.hardware import ec as ec_module
from backend.src.sensors.hardware.ec import tds_from_voltage, read_water_temperature
from backend.src.sensors.mock.ec_mock import ECMock


def test_formula_matches_mega_calibration():
    # On the Mega: 1.2477 V at 18.87 C in 707 ppm solution gave kValue 1.3028
    assert tds_from_voltage(1.2477, 18.87, 1.3028) == pytest.approx(707, abs=1)


def test_pi_reading_from_bench_test():
    # Pi bench test: 1.2850 V at 19.88 C read ~713 ppm
    assert tds_from_voltage(1.2850, 19.88, 1.3028) == pytest.approx(713, abs=2)


def test_warmer_water_reads_lower_for_same_voltage():
    assert tds_from_voltage(1.25, 30.0, 1.0) < tds_from_voltage(1.25, 20.0, 1.0)


def test_never_negative():
    assert tds_from_voltage(-0.002, 25.0, 1.3) == 0.0


def _fake_w1(tmp_path, monkeypatch, content):
    dev = tmp_path / "28-000000000001"
    dev.mkdir()
    (dev / "w1_slave").write_text(content)
    monkeypatch.setattr(ec_module, "DS18B20_GLOB", str(tmp_path / "28-*" / "w1_slave"))


def test_ds18b20_good_reading(tmp_path, monkeypatch):
    _fake_w1(tmp_path, monkeypatch,
             "50 05 4b 46 7f ff 0c 10 1c : crc=1c YES\n50 05 4b 46 7f ff 0c 10 1c t=19875\n")
    assert read_water_temperature() == pytest.approx(19.875)


def test_ds18b20_bad_crc_is_ignored(tmp_path, monkeypatch):
    _fake_w1(tmp_path, monkeypatch,
             "50 05 4b 46 7f ff 0c 10 1c : crc=1c NO\n50 05 4b 46 7f ff 0c 10 1c t=19875\n")
    assert read_water_temperature() is None


def test_ds18b20_power_on_value_is_ignored(tmp_path, monkeypatch):
    _fake_w1(tmp_path, monkeypatch,
             "50 05 4b 46 7f ff 0c 10 1c : crc=1c YES\n50 05 4b 46 7f ff 0c 10 1c t=85000\n")
    assert read_water_temperature() is None


def test_ds18b20_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(ec_module, "DS18B20_GLOB", str(tmp_path / "28-*" / "w1_slave"))
    assert read_water_temperature() is None


def test_mock_reports_display_fields():
    reading = asyncio.run(ECMock().read())
    assert {"tds_ppm", "ec", "water_temperature"} <= reading.keys()
    assert reading["ec"] == pytest.approx(reading["tds_ppm"] * 2 / 1000, abs=0.002)
    # display-only: must not report metrics the alert evaluator checks
    assert "temperature" not in reading and "ph" not in reading


OLD_SENSOR_TABLE = """
CREATE TABLE sensor_readings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sensor_type TEXT NOT NULL,
    temperature REAL, humidity REAL, pressure REAL, gas_resistance INTEGER,
    air_quality TEXT, aqi_score INTEGER, ph REAL,
    timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
    CHECK(sensor_type IN ('bme280', 'bme680', 'ph'))
);
"""


def test_old_database_is_migrated_to_accept_ec(tmp_path, monkeypatch):
    aiosqlite = pytest.importorskip("aiosqlite")
    from backend.src.storage.db_manager import DatabaseManager

    db_path = tmp_path / "old.db"
    con = sqlite3.connect(db_path)
    con.executescript(OLD_SENSOR_TABLE)
    con.execute("INSERT INTO sensor_readings (sensor_type, ph) VALUES ('ph', 6.1)")
    con.commit()
    con.close()

    manager = DatabaseManager()
    manager.db_path = str(db_path)

    async def run():
        await manager.initialize()
        await manager.insert_sensor_reading(
            "ec", {"tds_ppm": 715, "ec": 1.43, "water_temperature": 19.9}
        )
        return await manager.get_latest_readings()

    rows = {r["sensor_type"]: r for r in asyncio.run(run())}
    assert rows["ph"]["ph"] == pytest.approx(6.1)          # old row kept
    assert rows["ec"]["tds_ppm"] == 715
    assert rows["ec"]["water_temperature"] == pytest.approx(19.9)
