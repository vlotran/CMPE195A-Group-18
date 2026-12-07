"""
Database manager for SQLite operations
"""

import aiosqlite
from pathlib import Path
from typing import List, Dict, Optional, Any
from datetime import datetime, timedelta

from backend.src.config.settings import settings
from backend.src.utils.logger import logger


# columns added after the first release. `CREATE TABLE IF NOT EXISTS` skips
# tables that already exist, so a DB created before this change (e.g. on the Pi)
# would never get them. initialize() adds any that are missing
# (table, column, column definition)
ADDED_COLUMNS = [
    ("sensor_readings", "aqi_score", "INTEGER"),
    ("sensor_readings", "tds_ppm", "REAL"),
    ("sensor_readings", "ec", "REAL"),
    ("sensor_readings", "water_temperature", "REAL"),
    ("threshold_configurations", "pressure_min", "REAL NOT NULL DEFAULT 990"),
    ("threshold_configurations", "pressure_max", "REAL NOT NULL DEFAULT 1030"),
    ("threshold_configurations", "aqi_min", "REAL NOT NULL DEFAULT 1"),
    ("threshold_configurations", "aqi_max", "REAL NOT NULL DEFAULT 2"),
    ("threshold_configurations", "tds_min", "REAL NOT NULL DEFAULT 600"),
    ("threshold_configurations", "tds_max", "REAL NOT NULL DEFAULT 900"),
    ("threshold_configurations", "water_temp_min", "REAL NOT NULL DEFAULT 18"),
    ("threshold_configurations", "water_temp_max", "REAL NOT NULL DEFAULT 22"),
    ("alerts", "user_id", "INTEGER REFERENCES users(id) ON DELETE CASCADE"),
    # NEW: "deleting" an alert hides it from the user but keeps the row as history
    ("alerts", "is_dismissed", "BOOLEAN NOT NULL DEFAULT 0"),
    # NEW: dosing access. Existing users start locked (0)
    ("users", "dosing_unlocked", "BOOLEAN NOT NULL DEFAULT 0"),
    # NEW: board totals at send time, to settle doses whose result never arrived
    ("dose_log", "board_ml_before", "REAL"),
    ("dose_log", "board_uptime_before", "REAL"),
    # NEW: automatic fan/humidifier control is restored after a restart
    ("actuator_state", "automatic_user_id", "INTEGER"),
]

# Base A / Base B doses for get_nutrient_doses (see its docstring)
NUTRIENT_DOSES_SQL = """
    WITH win AS (
        SELECT MIN(id) AS first_id FROM dose_log
        WHERE pump IN ('nutrient_a', 'nutrient_b')
          AND created_at >= datetime('now', '-1 day')
    ),
    reach AS (
        SELECT MAX(d.id) AS a_id FROM dose_log d, win
        WHERE d.pump = 'nutrient_a'
          AND d.id < win.first_id
          AND d.created_at >= datetime('now', '-7 day')
          AND (SELECT pump FROM dose_log WHERE id = win.first_id) = 'nutrient_b'
    )
    SELECT * FROM dose_log
    WHERE pump IN ('nutrient_a', 'nutrient_b')
      AND id >= COALESCE((SELECT a_id FROM reach), (SELECT first_id FROM win))
    ORDER BY id DESC
"""

# login: the config table from before accounts existed is kept under this
# name instead of being deleted, so no profile anyone made is lost.
LEGACY_CONFIG_TABLE = "threshold_configurations_legacy"

# columns copied from a template into a new user's profile
PROFILE_COLUMNS = (
    "name, description, ph_min, ph_max, temp_min, temp_max, "
    "humidity_min, humidity_max, pressure_min, pressure_max, aqi_min, aqi_max, "
    "tds_min, tds_max, water_temp_min, water_temp_max, is_active"
)

# water thresholds added after users already had profiles
WATER_THRESHOLD_COLUMNS = ("tds_min", "tds_max", "water_temp_min", "water_temp_max")


class DatabaseManager:
    """Manages SQLite database operations"""

    def __init__(self):
        self.db_path = settings.database_path
        self._ensure_data_directory()

    def _ensure_data_directory(self):
        """Create data directory if it doesn't exist"""
        db_dir = Path(self.db_path).parent
        db_dir.mkdir(parents=True, exist_ok=True)
        logger.info(f"Database directory: {db_dir}")

    async def initialize(self):
        """Initialize database with schema"""
        try:
            schema_path = (
                Path(__file__).parent.parent / "config" / "database_schema.sql"
            )

            if not schema_path.exists():
                raise FileNotFoundError(f"Schema file not found: {schema_path}")

            async with aiosqlite.connect(self.db_path) as db:
                with open(schema_path, "r") as f:
                    schema_sql = f.read()

                # login: upgrade older DBs BEFORE running the schema.
                # The schema now creates indexes on user_id columns, which would
                # fail on an old table that doesn't have them yet.
                await self._migrate_configurations_per_user(db)  
                adding_water_thresholds = await self._lacks_column(
                    db, "threshold_configurations", "tds_min"
                )
                await self._add_missing_columns(db)

                await db.executescript(schema_sql)
                if adding_water_thresholds:
                    await self._fill_water_thresholds_from_templates(db)
                await self._migrate_alert_severity(db, schema_sql)
                await self._migrate_sensor_types(db, schema_sql)
                await db.commit()

            logger.success(f" Database initialized: {self.db_path}")

        except Exception as e:
            logger.error(f" Database initialization failed: {e}")
            raise

    async def get_actuator_state(self) -> Dict[str, Any]:
        """Get shared actuator state for this single-Pi installation."""
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute("SELECT * FROM actuator_state WHERE id = 1")
            row = await cursor.fetchone()
            if row is None:
                raise RuntimeError("Actuator state row is missing from the database")
            state = dict(row)
            for key in (
                "fan_on",
                "humidifier_on",
                "grow_light_on",
                "light_schedule_enabled",
            ):
                state[key] = bool(state[key])
            return state

    async def update_actuator_state(self, updates: Dict[str, Any]) -> None:
        """Update explicitly allowed shared actuator-state fields."""
        allowed = {
            "fan_on",
            "humidifier_on",
            "grow_light_on",
            "light_schedule_enabled",
            "light_start",
            "light_end",
            "automatic_user_id",
        }
        if not updates or not updates.keys() <= allowed:
            raise ValueError("Invalid or empty actuator-state update")

        fields = ", ".join(f"{field} = ?" for field in updates)
        values = [
            int(value) if isinstance(value, bool) else value
            for value in updates.values()
        ]
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                f"UPDATE actuator_state SET {fields}, "
                "updated_at = CURRENT_TIMESTAMP WHERE id = 1",
                values,
            )
            await db.commit()

    # DOSING (shared ESP32 dosing board)

    async def get_dosing_state(self) -> Dict[str, Any]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute("SELECT * FROM dosing_state WHERE id = 1")
            row = await cursor.fetchone()
            if row is None:
                raise RuntimeError("Dosing state row is missing from the database")
            state = dict(row)
            for key in ("auto_ph", "auto_nutrients", "shutoff"):
                state[key] = bool(state[key])
            return state

    async def update_dosing_state(self, updates: Dict[str, Any]) -> None:
        allowed = {
            "auto_ph", "auto_nutrients", "auto_user_id",
            "shutoff", "shutoff_reason", "shutoff_at",
        }
        if not updates or not updates.keys() <= allowed:
            raise ValueError("Invalid or empty dosing-state update")
        fields = ", ".join(f"{field} = ?" for field in updates)
        values = [int(v) if isinstance(v, bool) else v for v in updates.values()]
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                f"UPDATE dosing_state SET {fields}, "
                "updated_at = CURRENT_TIMESTAMP WHERE id = 1",
                values,
            )
            await db.commit()

    async def log_dose(self, dose: Dict[str, Any]) -> None:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                INSERT INTO dose_log
                (dose_id, pump, requested_ml, source, user_id, status, reason,
                    ph_before, tds_before, board_ml_before, board_uptime_before)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    dose["dose_id"], dose["pump"], dose["requested_ml"],
                    dose["source"], dose.get("user_id"), dose.get("status", "sent"),
                    dose.get("reason"), dose.get("ph_before"), dose.get("tds_before"),
                    dose.get("board_ml_before"), dose.get("board_uptime_before"),
                ),
            )
            await db.commit()

    async def update_dose(
        self, dose_id: str, status: str,
        delivered_ml: Optional[float] = None, reason: Optional[str] = None,
    ) -> None:
        finished = status in {"done", "stopped", "rejected", "no_reply"}
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                UPDATE dose_log
                SET status = ?,
                    delivered_ml = COALESCE(?, delivered_ml),
                    reason = COALESCE(?, reason),
                    finished_at = CASE WHEN ? THEN CURRENT_TIMESTAMP ELSE finished_at END
                WHERE dose_id = ?
                """,
                (status, delivered_ml, reason, int(finished), dose_id),
            )
            await db.commit()

    async def get_recent_doses(self, limit: int = 8) -> List[Dict]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                "SELECT * FROM dose_log ORDER BY id DESC LIMIT ?", (limit,)
            )
            return [dict(row) for row in await cursor.fetchall()]

    async def add_dose_response(self, action: str, ml: float, before: float, after: float) -> None:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "INSERT INTO dose_response (action, ml, before, after) VALUES (?, ?, ?, ?)",
                (action, ml, before, after),
            )
            await db.commit()

    async def get_dose_responses(self, action: str, limit: int = 5) -> List[Dict]:
        """The latest responses to this action from the last 14 days, newest first."""
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                "SELECT * FROM dose_response WHERE action = ? "
                "AND created_at >= datetime('now', '-14 day') ORDER BY id DESC LIMIT ?",
                (action, limit),
            )
            return [dict(row) for row in await cursor.fetchall()]

    async def get_doses_last_24h(self) -> List[Dict]:
        """Every dose from the last 24 h, newest first (the dashboard's dose list)."""
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                "SELECT * FROM dose_log WHERE created_at >= datetime('now', '-1 day') "
                "ORDER BY id DESC"
            )
            return [dict(row) for row in await cursor.fetchall()]

    async def get_nutrient_doses(self) -> List[Dict]:
        """Base A / Base B doses for keeping them even, newest first.

        The last 24 h, except when that window starts with Base B: then it
        reaches back to the last Base A before it (up to 7 days), so a pair
        split by the 24 h edge stays whole and a Base B whose Base A is older
        than a day still counts.
        """
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(NUTRIENT_DOSES_SQL)
            return [dict(row) for row in await cursor.fetchall()]

    async def confirm_doses_added(self, dose_ids: List[str]) -> None:
        """A user saw these doses go in although the board never confirmed them."""
        if not dose_ids:
            return
        marks = ", ".join("?" for _ in dose_ids)
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                f"""
                UPDATE dose_log
                SET status = 'done', delivered_ml = requested_ml,
                    reason = 'confirmed added by a user',
                    finished_at = CURRENT_TIMESTAMP
                WHERE dose_id IN ({marks}) AND status IN ('sent', 'running', 'no_reply')
                """,
                list(dose_ids),
            )
            await db.commit()

    async def get_daily_dose_totals(self, source: Optional[str] = None) -> Dict[str, float]:
        """mL per pump over the last 24 h. Unfinished doses count at their requested size."""
        query = """
            SELECT pump,
                   SUM(CASE WHEN status IN ('sent', 'running') THEN requested_ml
                            ELSE COALESCE(delivered_ml, 0) END)
            FROM dose_log
            WHERE created_at >= datetime('now', '-1 day')
              AND status IN ('sent', 'running', 'done', 'stopped')
        """
        params: list = []
        if source is not None:
            query += " AND source = ?"
            params.append(source)
        query += " GROUP BY pump"
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(query, params)
            return {pump: round(total or 0.0, 2) for pump, total in await cursor.fetchall()}

    async def _lacks_column(self, db, table: str, column: str) -> bool:
        """True when the table exists but doesn't have the column yet."""
        cursor = await db.execute(f"PRAGMA table_info({table})")
        existing = {row[1] for row in await cursor.fetchall()}
        return bool(existing) and column not in existing

    async def _fill_water_thresholds_from_templates(self, db):
        """
        NEW: profiles users already had got the column DEFAULTs (600-900 ppm,
        18-22 C) when the water columns were added. Give each one copied from a
        template (same name) that template's plant-specific values instead.
        Runs once, right after the columns are added; profiles users named
        themselves keep the defaults.
        """
        sets = ", ".join(
            f"{c} = (SELECT t.{c} FROM threshold_configurations t "
            f"WHERE t.user_id IS NULL AND t.name = threshold_configurations.name)"
            for c in WATER_THRESHOLD_COLUMNS
        )
        cursor = await db.execute(
            f"""
            UPDATE threshold_configurations SET {sets}
            WHERE user_id IS NOT NULL AND name IN (
                SELECT name FROM threshold_configurations WHERE user_id IS NULL
            )
            """
        )
        logger.info(f"Migrated: water TDS/temperature ranges set on {cursor.rowcount} profiles")

    async def _add_missing_columns(self, db):
        """
        NEW: add any ADDED_COLUMNS the existing tables don't have yet.
        Safe to run on every start: columns that already exist are skipped.
        Existing profile rows get the column DEFAULT (990-1030 hPa, AQ 1-2).
        """
        for table, column, definition in ADDED_COLUMNS:
            cursor = await db.execute(f"PRAGMA table_info({table})")
            existing = {row[1] for row in await cursor.fetchall()}
            # now runs before the schema, so on a brand-new DB the table
            # doesn't exist yet (empty result). The schema will create it complete.
            if not existing:
                continue
            if column not in existing:
                await db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
                logger.info(f"Migrated: added {table}.{column}")

    async def _migrate_configurations_per_user(self, db):
        """
        NEW (login): profiles used to be shared by everyone, with `name UNIQUE`
        and one global active profile. SQLite can't drop a UNIQUE constraint in
        place, so an older table is set aside instead:
            1. rename it to threshold_configurations_legacy (rows are kept)
            2. drop its trigger, so the schema can create the per-user version
        The schema then creates the new table and re-adds the presets as templates.
        Skipped when the table doesn't exist yet or already has user_id.
        """
        cursor = await db.execute("PRAGMA table_info(threshold_configurations)")
        columns = {row[1] for row in await cursor.fetchall()}
        if not columns or "user_id" in columns:
            return  # brand-new DB, or already migrated

        await db.execute(
            f"ALTER TABLE threshold_configurations RENAME TO {LEGACY_CONFIG_TABLE}"
        )
        await db.execute("DROP TRIGGER IF EXISTS one_active_configuration")
        logger.info(
            f"Migrated: shared profiles kept in {LEGACY_CONFIG_TABLE}; "
            "profiles are now per user"
        )

    async def _migrate_alert_severity(self, db, schema_sql: str):
        """
        NEW: alert severity was renamed info|warning|critical -> normal|warning|danger.
        SQLite can't change a CHECK constraint in place, so an older alerts table
        would reject every new 'danger' alert. Rebuild it once, keeping all rows:
            1. move the old table aside
            2. re-run the schema to create the new alerts table (+ its index)
            3. copy rows over, renaming info -> normal and critical -> danger
            4. drop the old table
        Skipped when the table already has the new constraint.
        """
        cursor = await db.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'alerts'"
        )
        row = await cursor.fetchone()
        if not row or "'danger'" in row[0]:
            return  # already has the new constraint (or the table doesn't exist)

        await db.execute("ALTER TABLE alerts RENAME TO alerts_old")

        # The index keeps its name on the renamed table; drop it so the schema
        # can create it again on the new table
        await db.execute("DROP INDEX IF EXISTS idx_alerts_unread")
        await db.execute("DROP INDEX IF EXISTS idx_alerts_user")  
        await db.executescript(schema_sql)
        await db.execute(
            """
            INSERT INTO alerts
                (id, alert_type, sensor_type, message, severity, reading_value,
                threshold_min, threshold_max, is_read, is_resolved, created_at, resolved_at)
            SELECT
                id, alert_type, sensor_type, message,
                CASE severity WHEN 'info' THEN 'normal'
                                WHEN 'critical' THEN 'danger'
                                ELSE severity END,
                reading_value, threshold_min, threshold_max,
                is_read, is_resolved, created_at, resolved_at
            FROM alerts_old
        """
        )
        await db.execute("DROP TABLE alerts_old")
        logger.info("Migrated: alert severity renamed to normal|warning|danger")

    async def _migrate_sensor_types(self, db, schema_sql: str):
        """
        NEW: the TDS/EC sensor stores rows as sensor_type 'ec'. The CHECK on an
        older sensor_readings table only allows bme280|bme680|ph, and SQLite
        can't change a CHECK in place, so rebuild the table once, keeping all rows
        (same steps as _migrate_alert_severity).
        Skipped when the table already allows 'ec'.
        """
        cursor = await db.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'sensor_readings'"
        )
        row = await cursor.fetchone()
        if not row or "'ec'" in row[0]:
            return

        await db.execute("ALTER TABLE sensor_readings RENAME TO sensor_readings_old")
        await db.execute("DROP INDEX IF EXISTS idx_sensor_readings_timestamp")
        await db.execute("DROP INDEX IF EXISTS idx_sensor_readings_type")
        await db.executescript(schema_sql)
        # _add_missing_columns already gave the old table every column listed here
        await db.execute(
            """
            INSERT INTO sensor_readings
                (id, sensor_type, temperature, humidity, pressure, gas_resistance,
                air_quality, aqi_score, ph, tds_ppm, ec, water_temperature, timestamp)
            SELECT
                id, sensor_type, temperature, humidity, pressure, gas_resistance,
                air_quality, aqi_score, ph, tds_ppm, ec, water_temperature, timestamp
            FROM sensor_readings_old
        """
        )
        await db.execute("DROP TABLE sensor_readings_old")
        logger.info("Migrated: sensor_readings now accepts the TDS/EC sensor")

    #  SENSOR READINGS 

    async def insert_sensor_reading(
        self, sensor_type: str, data: Dict[str, Any]
    ) -> int:
        """
        Insert sensor reading into database

        Args:
            sensor_type: Type of sensor (bme280, bme680, ph, ec)
            data: Sensor reading data

        Returns:
            ID of inserted row
        """
        try:
            async with aiosqlite.connect(self.db_path) as db:
                cursor = await db.execute(
                    """
                    INSERT INTO sensor_readings 
                    (sensor_type, temperature, humidity, pressure, 
                    gas_resistance, air_quality, aqi_score, ph,
                    tds_ppm, ec, water_temperature)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                    (
                        sensor_type,
                        data.get("temperature"),
                        data.get("humidity"),
                        data.get("pressure"),
                        data.get("gas_resistance"),
                        data.get("air_quality"),
                        data.get("aqi_score"),  # NEW: BME680 1-4 score (was computed, never saved)
                        data.get("ph"),
                        data.get("tds_ppm"),
                        data.get("ec"),
                        data.get("water_temperature"),
                    ),
                )
                await db.commit()
                return cursor.lastrowid

        except Exception as e:
            logger.error(f"Error inserting sensor reading: {e}")
            raise

    async def get_latest_readings(self) -> List[Dict]:
        """Get most recent reading from each sensor"""
        try:
            async with aiosqlite.connect(self.db_path) as db:
                db.row_factory = aiosqlite.Row

                cursor = await db.execute(
                    """
                    SELECT * FROM (SELECT * FROM sensor_readings WHERE sensor_type = 'bme280' ORDER BY timestamp DESC LIMIT 1)
                    UNION ALL
                    SELECT * FROM (SELECT * FROM sensor_readings WHERE sensor_type = 'bme680' ORDER BY timestamp DESC LIMIT 1)
                    UNION ALL
                    SELECT * FROM (SELECT * FROM sensor_readings WHERE sensor_type = 'ec'     ORDER BY timestamp DESC LIMIT 1)
                    UNION ALL
                    SELECT * FROM (SELECT * FROM sensor_readings WHERE sensor_type = 'ph'     ORDER BY timestamp DESC LIMIT 1)
                    """
                )

                rows = await cursor.fetchall()
                return [dict(row) for row in rows]

        except Exception as e:
            logger.error(f"Error getting latest readings: {e}")
            return []

    async def get_historical_data(
        self, hours: int = 24, limit: int = 1000, sensor_type: Optional[str] = None
    ) -> List[Dict]:
        """
        Get historical sensor data

        Args:
            hours: Number of hours to look back
            limit: Maximum number of records
            sensor_type: Filter by sensor type (optional)

        Returns:
            List of sensor readings
        """
        try:
            async with aiosqlite.connect(self.db_path) as db:
                db.row_factory = aiosqlite.Row

                if sensor_type:
                    cursor = await db.execute(
                        """
                        SELECT * FROM sensor_readings 
                        WHERE sensor_type = ?
                        AND timestamp >= datetime('now', '-' || ? || ' hours')
                        ORDER BY timestamp DESC
                        LIMIT ?
                    """,
                        (sensor_type, hours, limit),
                    )
                else:
                    cursor = await db.execute(
                        """
                        SELECT * FROM sensor_readings 
                        WHERE timestamp >= datetime('now', '-' || ? || ' hours')
                        ORDER BY timestamp DESC
                        LIMIT ?
                    """,
                        (hours, limit),
                    )

                rows = await cursor.fetchall()
                return [dict(row) for row in rows]

        except Exception as e:
            logger.error(f"Error getting historical data: {e}")
            return []

    async def delete_old_readings(self, days: int = 30) -> int:
        """
        Delete sensor readings older than specified days

        Args:
            days: Delete readings older than this many days

        Returns:
            Number of rows deleted
        """
        try:
            async with aiosqlite.connect(self.db_path) as db:
                cursor = await db.execute(
                    """
                    DELETE FROM sensor_readings 
                    WHERE timestamp < datetime('now', '-' || ? || ' days')
                """,
                    (days,),
                )
                await db.commit()
                deleted = cursor.rowcount

                if deleted > 0:
                    logger.info(f"Deleted {deleted} old sensor readings")

                return deleted

        except Exception as e:
            logger.error(f"Error deleting old readings: {e}")
            return 0

    # USERS & SESSIONS 

    async def create_user(self, name: str, email: str, password_hash: str) -> int:
        """
        Insert a new user. Raises aiosqlite.IntegrityError if the email is taken
        (the route turns that into a 409 "email already registered").
        """
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                "INSERT INTO users (name, email, password_hash) VALUES (?, ?, ?)",
                (name, email, password_hash),
            )
            await db.commit()
            logger.info(f"Created user ID: {cursor.lastrowid}")
            return cursor.lastrowid

    async def get_user_by_email(self, email: str) -> Optional[Dict]:
        """Look up a user for login (email match is case-insensitive)."""
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute("SELECT * FROM users WHERE email = ?", (email,))
            row = await cursor.fetchone()
            return dict(row) if row else None

    async def get_user_email(self, user_id: int) -> Optional[str]:
        """Where to send this user's alert emails. None if the user is gone."""
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute("SELECT email FROM users WHERE id = ?", (user_id,))
            row = await cursor.fetchone()
            return row[0] if row else None

    async def create_session(
        self, token_hash: str, user_id: int, ttl_hours: float
    ) -> None:
        """
        Store a new login that expires ttl_hours from now.
        Times use SQLite's datetime('now') (UTC) on both write and check,
        so the Pi's timezone never matters.
        Also clears out expired sessions while we're here.
        """
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("DELETE FROM sessions WHERE expires_at <= datetime('now')")
            await db.execute(
                """
                INSERT INTO sessions (token_hash, user_id, expires_at)
                VALUES (?, ?, datetime('now', ?))
                """,
                (token_hash, user_id, f"+{int(ttl_hours * 3600)} seconds"),
            )
            await db.commit()

    async def get_session_user(self, token_hash: str) -> Optional[Dict]:
        """
        Return the user for a session that exists and hasn't expired, else None.
        Never returns the password hash.
        """
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                """
                SELECT users.id, users.name, users.email, users.created_at
                FROM sessions JOIN users ON users.id = sessions.user_id
                WHERE sessions.token_hash = ? AND sessions.expires_at > datetime('now')
                """,
                (token_hash,),
            )
            row = await cursor.fetchone()
            return dict(row) if row else None

    async def delete_user(self, user_id: int) -> bool:
        """
        Delete an account and everything it owns, in one transaction:
        its alerts, threshold profiles and sessions, then the user row
        Shared data (sensor readings, actuator state, example profiles) stays.

        Rows are deleted explicitly instead of relying on ON DELETE CASCADE,
        because SQLite only enforces foreign keys when PRAGMA foreign_keys is on
        Returns False if the user didn't exist
        """
        async with aiosqlite.connect(self.db_path) as db:
            for table in ("alerts", "threshold_configurations", "sessions",
                            "password_reset_codes", "email_change_codes",
                            "dosing_access_codes"):
                await db.execute(f"DELETE FROM {table} WHERE user_id = ?", (user_id,))
            cursor = await db.execute("DELETE FROM users WHERE id = ?", (user_id,)) 

            await db.commit()  # all or nothing: nothing is removed if any step fails
            
            return cursor.rowcount > 0

    # PASSWORD RESET CODES (NEW)

    async def save_reset_code(self, user_id: int, code_hash: str, ttl_minutes: int) -> None:
        """Store a user's reset code, replacing any earlier one (only the newest works)."""
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                INSERT OR REPLACE INTO password_reset_codes
                    (user_id, code_hash, attempts, expires_at, created_at)
                VALUES (?, ?, 0, datetime('now', ?), datetime('now'))
                """,
                (user_id, code_hash, f"+{int(ttl_minutes * 60)} seconds"),
            )
            await db.commit()

    async def get_reset_code(self, user_id: int) -> Optional[Dict]:
        """
        The user's current code, or None. Adds:
          is_valid    - not expired yet
          age_seconds - how long ago it was sent (for the resend wait)
        Times use SQLite's clock (UTC), like sessions.
        """
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                """
                SELECT code_hash, attempts,
                       expires_at > datetime('now') AS is_valid,
                       (julianday('now') - julianday(created_at)) * 86400 AS age_seconds
                FROM password_reset_codes WHERE user_id = ?
                """,
                (user_id,),
            )
            row = await cursor.fetchone()
            return dict(row) if row else None

    async def add_reset_attempt(self, user_id: int) -> None:
        """Count one wrong guess."""
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "UPDATE password_reset_codes SET attempts = attempts + 1 WHERE user_id = ?",
                (user_id,),
            )
            await db.commit()

    async def delete_reset_code(self, user_id: int) -> None:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("DELETE FROM password_reset_codes WHERE user_id = ?", (user_id,))
            await db.commit()

    async def reset_password(self, user_id: int, password_hash: str) -> None:
        """
        Set a new password, in one transaction:
        - save the new hash
        - sign out every session (anyone using the old password is logged out)
        - use up the reset code
        """
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "UPDATE users SET password_hash = ? WHERE id = ?", (password_hash, user_id)
            )
            await db.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
            await db.execute("DELETE FROM password_reset_codes WHERE user_id = ?", (user_id,))
            await db.commit()

    # EMAIL CHANGE CODES (NEW)

    async def save_email_change_code(
        self, user_id: int, new_email: str, code_hash: str, ttl_minutes: int
    ) -> None:
        """Store a pending email change, replacing any earlier one."""
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                INSERT OR REPLACE INTO email_change_codes
                    (user_id, new_email, code_hash, attempts, expires_at, created_at)
                VALUES (?, ?, ?, 0, datetime('now', ?), datetime('now'))
                """,
                (user_id, new_email, code_hash, f"+{int(ttl_minutes * 60)} seconds"),
            )
            await db.commit()

    async def get_email_change_code(self, user_id: int) -> Optional[Dict]:
        """The pending change, or None. Adds is_valid and age_seconds (like reset codes)."""
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                """
                SELECT new_email, code_hash, attempts,
                       expires_at > datetime('now') AS is_valid,
                       (julianday('now') - julianday(created_at)) * 86400 AS age_seconds
                FROM email_change_codes WHERE user_id = ?
                """,
                (user_id,),
            )
            row = await cursor.fetchone()
            return dict(row) if row else None

    async def add_email_change_attempt(self, user_id: int) -> None:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "UPDATE email_change_codes SET attempts = attempts + 1 WHERE user_id = ?",
                (user_id,),
            )
            await db.commit()

    async def delete_email_change_code(self, user_id: int) -> None:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("DELETE FROM email_change_codes WHERE user_id = ?", (user_id,))
            await db.commit()

    async def change_email(self, user_id: int, new_email: str) -> bool:
        """
        Set the new email and use up the code, in one transaction.
        Returns False if another account took that email in the meantime
        (users.email is UNIQUE).
        """
        async with aiosqlite.connect(self.db_path) as db:
            try:
                await db.execute("UPDATE users SET email = ? WHERE id = ?", (new_email, user_id))
            except aiosqlite.IntegrityError:
                return False
            await db.execute("DELETE FROM email_change_codes WHERE user_id = ?", (user_id,))
            await db.commit()
            return True

    # DOSING ACCESS CODES

    async def save_dosing_code(self, user_id: int, code_hash: str, ttl_minutes: int) -> None:
        """Store the user's dosing code, replacing any earlier one (only the newest works)"""
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                INSERT OR REPLACE INTO dosing_access_codes
                    (user_id, code_hash, attempts, expires_at, created_at)
                VALUES (?, ?, 0, datetime('now', ?), datetime('now'))
                """,
                (user_id, code_hash, f"+{int(ttl_minutes * 60)} seconds"),
            )
            await db.commit()

    async def get_dosing_code(self, user_id: int) -> Optional[Dict]:
        """The user's current code, or None. Adds is_valid and age_seconds (like reset codes)."""
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                """
                SELECT code_hash, attempts,
                        expires_at > datetime('now') AS is_valid,
                       (julianday('now') - julianday(created_at)) * 86400 AS age_seconds
                FROM dosing_access_codes WHERE user_id = ?
                """,
                (user_id,),
            )
            row = await cursor.fetchone()
            return dict(row) if row else None

    async def add_dosing_code_attempt(self, user_id: int) -> None:
        """Count one wrong guess."""
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "UPDATE dosing_access_codes SET attempts = attempts + 1 WHERE user_id = ?",
                (user_id,),
            )
            await db.commit()

    async def delete_dosing_code(self, user_id: int) -> None:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("DELETE FROM dosing_access_codes WHERE user_id = ?", (user_id,))
            await db.commit()

    async def is_dosing_unlocked(self, user_id: int) -> bool:
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                "SELECT dosing_unlocked FROM users WHERE id = ?", (user_id,)
            )
            row = await cursor.fetchone()
            return bool(row and row[0])

    async def unlock_dosing(self, user_id: int) -> None:
        """Correct code: unlock the user and use up the code, in one transaction"""
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("UPDATE users SET dosing_unlocked = 1 WHERE id = ?", (user_id,))
            await db.execute("DELETE FROM dosing_access_codes WHERE user_id = ?", (user_id,))
            await db.commit()

    async def delete_session(self, token_hash: str) -> None:
        """Logout: the token stops working immediately"""
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))
            await db.commit()

    # THRESHOLD CONFIGURATIONS
    #login: every method takes the user_id it acts for, and only ever
    # touches that user's rows. A profile id from another account behaves exactly
    # like an id that doesn't exist (404), so users can't probe each other's data.

    async def seed_user_profiles(self, user_id: int) -> int:
        """
        NEW: copy every template (user_id IS NULL) into the new user's account.
        The template marked is_active = 1 becomes their starting active profile.

        Returns:
            Number of profiles created
        """
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                f"""
                INSERT INTO threshold_configurations (user_id, {PROFILE_COLUMNS})
                SELECT ?, {PROFILE_COLUMNS}
                FROM threshold_configurations
                WHERE user_id IS NULL
                """,
                (user_id,),
            )
            await db.commit()
            logger.info(f"Seeded {cursor.rowcount} example profiles for user {user_id}")
            return cursor.rowcount

    async def get_configurations(self, user_id: int) -> List[Dict]:
        """Get all of one user's threshold configurations"""
        try:
            async with aiosqlite.connect(self.db_path) as db:
                db.row_factory = aiosqlite.Row

                cursor = await db.execute(
                    """
                    SELECT * FROM threshold_configurations
                    WHERE user_id = ?
                    ORDER BY name
                """,
                    (user_id,),
                )

                rows = await cursor.fetchall()
                return [dict(row) for row in rows]

        except Exception as e:
            logger.error(f"Error getting configurations: {e}")
            return []

    async def get_configuration(self, config_id: int, user_id: int) -> Optional[Dict]:
        """Get one of this user's configurations by ID (None if not theirs)"""
        try:
            async with aiosqlite.connect(self.db_path) as db:
                db.row_factory = aiosqlite.Row

                cursor = await db.execute(
                    """
                    SELECT * FROM threshold_configurations
                    WHERE id = ? AND user_id = ?
                """,
                    (config_id, user_id),
                )

                row = await cursor.fetchone()
                return dict(row) if row else None

        except Exception as e:
            logger.error(f"Error getting configuration: {e}")
            return None

    async def get_active_configuration(self, user_id: int) -> Optional[Dict]:
        """Get this user's active threshold configuration"""
        try:
            async with aiosqlite.connect(self.db_path) as db:
                db.row_factory = aiosqlite.Row

                cursor = await db.execute(
                    """
                    SELECT * FROM threshold_configurations
                    WHERE user_id = ? AND is_active = 1
                    LIMIT 1
                """,
                    (user_id,),
                )

                row = await cursor.fetchone()
                return dict(row) if row else None

        except Exception as e:
            logger.error(f"Error getting active configuration: {e}")
            return None

    async def get_all_active_configurations(self) -> List[Dict]:
        """
        NEW: every user's active profile, one row per user.
        Used by the data collector to check each reading against each user.
        Templates (user_id IS NULL) are never included.
        """
        try:
            async with aiosqlite.connect(self.db_path) as db:
                db.row_factory = aiosqlite.Row
                cursor = await db.execute(
                    """
                    SELECT * FROM threshold_configurations
                    WHERE user_id IS NOT NULL AND is_active = 1
                """
                )
                return [dict(row) for row in await cursor.fetchall()]

        except Exception as e:
            logger.error(f"Error getting active configurations: {e}")
            return []

    async def create_configuration(self, config_data: Dict[str, Any], user_id: int) -> int:
        """
        Create new threshold configuration for this user

        Args:
            config_data: Configuration data
            user_id: Owner of the new profile

        Returns:
            ID of created configuration
        Raises:
            aiosqlite.IntegrityError if the user already has a profile with this name
        """
        try:
            async with aiosqlite.connect(self.db_path) as db:
                cursor = await db.execute(
                    """
                    INSERT INTO threshold_configurations
                    (user_id, name, description, ph_min, ph_max, temp_min, temp_max,
                        humidity_min, humidity_max,
                        pressure_min, pressure_max, aqi_min, aqi_max,
                        tds_min, tds_max, water_temp_min, water_temp_max)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                    (
                        user_id,
                        config_data["name"],
                        config_data.get("description"),
                        config_data["ph_min"],
                        config_data["ph_max"],
                        config_data["temp_min"],
                        config_data["temp_max"],
                        config_data["humidity_min"],
                        config_data["humidity_max"],

                        # BME680 thresholds (models.py supplies defaults if omitted)
                        config_data["pressure_min"],
                        config_data["pressure_max"],
                        config_data["aqi_min"],
                        config_data["aqi_max"],

                        # Water thresholds (models.py supplies defaults if omitted)
                        config_data["tds_min"],
                        config_data["tds_max"],
                        config_data["water_temp_min"],
                        config_data["water_temp_max"],
                    ),
                )
                await db.commit()

                config_id = cursor.lastrowid
                logger.info(
                    f"Created configuration: {config_data['name']} "
                    f"(ID: {config_id}, user: {user_id})"
                )
                return config_id

        except Exception as e:
            logger.error(f"Error creating configuration: {e}")
            raise

    async def update_configuration(
        self, config_id: int, config_data: Dict[str, Any], user_id: int
    ) -> bool:
        """
        Update one of this user's threshold configurations

        Args:
            config_id: ID of configuration to update
            config_data: Fields to update
            user_id: Owner (rows of other users are never touched)

        Returns:
            True if a row was updated
        Raises:
            aiosqlite.IntegrityError on a duplicate name
        """
        # Build dynamic UPDATE query based on provided fields.
        # Column names come from the Pydantic update model, never from raw input;
        # ownership and activation can't be changed through this method.
        fields = []
        values = []

        for key, value in config_data.items():
            if key not in ("id", "user_id", "is_active") and value is not None:
                fields.append(f"{key} = ?")
                values.append(value)

        if not fields:
            return False

        fields.append("updated_at = CURRENT_TIMESTAMP")
        values.extend([config_id, user_id])

        query = f"""
            UPDATE threshold_configurations
            SET {', '.join(fields)}
            WHERE id = ? AND user_id = ?
        """

        try:
            async with aiosqlite.connect(self.db_path) as db:
                cursor = await db.execute(query, values)
                await db.commit()

            logger.info(f"Updated configuration ID: {config_id}")
            return cursor.rowcount > 0

        except aiosqlite.IntegrityError:
            raise  # duplicate name: let the route return 409
        except Exception as e:
            logger.error(f"Error updating configuration: {e}")
            return False

    async def set_active_configuration(self, config_id: int, user_id: int) -> bool:
        """
        Make one of this user's profiles active (deactivates their others only)

        Returns:
            True if successful, False if the profile isn't this user's
        """
        try:
            async with aiosqlite.connect(self.db_path) as db:
                # CHANGED: check ownership first, so a wrong id can't leave the
                # user with no active profile
                cursor = await db.execute(
                    "SELECT 1 FROM threshold_configurations WHERE id = ? AND user_id = ?",
                    (config_id, user_id),
                )
                if not await cursor.fetchone():
                    logger.warning(f"Configuration ID {config_id} not found for user {user_id}")
                    return False

                # Deactivate this user's profiles (CHANGED: was every row)
                await db.execute(
                    "UPDATE threshold_configurations SET is_active = 0 WHERE user_id = ?",
                    (user_id,),
                )

                # Activate specified one
                await db.execute(
                    """
                    UPDATE threshold_configurations
                    SET is_active = 1, updated_at = CURRENT_TIMESTAMP
                    WHERE id = ? AND user_id = ?
                """,
                    (config_id, user_id),
                )

                await db.commit()
                logger.info(f"Activated configuration ID: {config_id} (user {user_id})")
                return True

        except Exception as e:
            logger.error(f"Error setting active configuration: {e}")
            return False

    async def delete_configuration(self, config_id: int, user_id: int) -> bool:
        """
        Delete one of this user's threshold configurations (not the active one)

        Returns:
            True if successful
        """
        try:
            async with aiosqlite.connect(self.db_path) as db:
                # Check if it's the active one
                cursor = await db.execute(
                    """
                    SELECT is_active FROM threshold_configurations
                    WHERE id = ? AND user_id = ?
                """,
                    (config_id, user_id),
                )
                row = await cursor.fetchone()

                if row and row[0] == 1:
                    logger.warning("Cannot delete active configuration")
                    return False

                # Delete it
                cursor = await db.execute(
                    """
                    DELETE FROM threshold_configurations
                    WHERE id = ? AND user_id = ?
                """,
                    (config_id, user_id),
                )
                await db.commit()

                if cursor.rowcount > 0:
                    logger.info(f"Deleted configuration ID: {config_id}")
                    return True
                return False

        except Exception as e:
            logger.error(f"Error deleting configuration: {e}")
            return False

    # ALERTS 
    # each alert belongs to the user whose profile triggered it

    async def create_alert(self, alert_data: Dict[str, Any]) -> int:
        """
        Create new alert

        Args:
            alert_data: Alert data, including user_id

        Returns:
            ID of created alert
        """
        try:
            async with aiosqlite.connect(self.db_path) as db:
                cursor = await db.execute(
                    """
                    INSERT INTO alerts
                    (user_id, alert_type, sensor_type, message, severity,
                        reading_value, threshold_min, threshold_max)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                    (
                        alert_data.get("user_id"),
                        alert_data["alert_type"],
                        alert_data.get("sensor_type"),
                        alert_data["message"],
                        alert_data.get("severity", "warning"),
                        alert_data.get("reading_value"),
                        alert_data.get("threshold_min"),
                        alert_data.get("threshold_max"),
                    ),
                )
                await db.commit()
                return cursor.lastrowid

        except Exception as e:
            logger.error(f"Error creating alert: {e}")
            raise

    async def get_alerts(
        self,
        user_id: int,
        unread_only: bool = False,
        limit: int = 50,
        severity: Optional[str] = None,
    ) -> List[Dict]:
        """
        Get one user's alerts, newest first

        Args:
            user_id: Whose alerts
            unread_only: Only return unread alerts
            limit: Maximum number of alerts
            severity: normal | warning | danger (NEW: filtered in SQL, so the
                limit applies to matching alerts only)

        Returns:
            List of alerts
        """
        # CHANGED: dismissed alerts stay in the table but are never returned
        query = "SELECT * FROM alerts WHERE user_id = ? AND is_dismissed = 0"
        params: List[Any] = [user_id]
        if unread_only:
            query += " AND is_read = 0"
        if severity:
            query += " AND severity = ?"
            params.append(severity)
        query += " ORDER BY created_at DESC, id DESC LIMIT ?"
        params.append(limit)

        try:
            async with aiosqlite.connect(self.db_path) as db:
                db.row_factory = aiosqlite.Row
                cursor = await db.execute(query, params)
                rows = await cursor.fetchall()
                return [dict(row) for row in rows]

        except Exception as e:
            logger.error(f"Error getting alerts: {e}")
            return []

    async def mark_alert_read(self, alert_id: int, user_id: int) -> bool:
        """Mark one of this user's alerts as read (False if not found/not theirs)"""
        try:
            async with aiosqlite.connect(self.db_path) as db:
                cursor = await db.execute(
                    """
                    UPDATE alerts
                    SET is_read = 1
                    WHERE id = ? AND user_id = ?
                """,
                    (alert_id, user_id),
                )
                await db.commit()
                # CHANGED: used to return True even when nothing matched
                return cursor.rowcount > 0

        except Exception as e:
            logger.error(f"Error marking alert as read: {e}")
            return False

    async def dismiss_alert(self, alert_id: int, user_id: int) -> bool:
        """
        NEW: hide one of this user's alerts (False if not found/not theirs).
        Errors are raised, so the route reports a 500 instead of a false 404.
        """
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                "UPDATE alerts SET is_dismissed = 1 WHERE id = ? AND user_id = ?",
                (alert_id, user_id),
            )
            await db.commit()
            return cursor.rowcount > 0

    async def dismiss_alerts(
        self,
        user_id: int,
        severity: Optional[str] = None,
        max_id: Optional[int] = None,
    ) -> int:
        """
        NEW: hide all of this user's alerts, for "Clear all".

        Args:
            user_id: Whose alerts
            severity: normal | warning | danger, to clear only that type
            max_id: Skip alerts newer than this, so an alert raised after the
                panel loaded can't be cleared before the user has seen it

        Returns:
            Number of alerts dismissed
        """
        query = "UPDATE alerts SET is_dismissed = 1 WHERE user_id = ? AND is_dismissed = 0"
        params: List[Any] = [user_id]
        if severity:
            query += " AND severity = ?"
            params.append(severity)
        if max_id is not None:
            query += " AND id <= ?"
            params.append(max_id)

        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(query, params)
            await db.commit()
            return cursor.rowcount