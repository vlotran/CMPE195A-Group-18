-- Smart Hydroponic System Database Schema
-- 
-- DESIGN CONCEPTS:
-- Threshold configurations are flexible and can represent:
--   1. Plant-specific profiles ("Lettuce", "Tomato")
--   2. System-specific settings ("My Greenhouse Setup")
--   3. Environmental presets ("Summer Configuration")
-- Users can use provided templates or create custom configurations.

-- SENSOR READINGS
CREATE TABLE IF NOT EXISTS sensor_readings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sensor_type TEXT NOT NULL,
    temperature REAL,
    humidity REAL,
    pressure REAL,
    gas_resistance INTEGER,
    air_quality TEXT,
    aqi_score INTEGER,     
    ph REAL,
    tds_ppm REAL,           -- TDS/EC sensor: ppm on the 500 scale
    ec REAL,                -- TDS/EC sensor: mS/cm
    water_temperature REAL, -- DS18B20 in the reservoir, C
    timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
    
    CHECK(sensor_type IN ('bme280', 'bme680', 'ph', 'ec'))
);

CREATE INDEX IF NOT EXISTS idx_sensor_readings_timestamp 
ON sensor_readings(timestamp DESC);

CREATE INDEX IF NOT EXISTS idx_sensor_readings_type 
ON sensor_readings(sensor_type, timestamp DESC);

-- USERS & SESSIONS
-- Passwords are never stored: only a salted scrypt hash (see services/auth.py).
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE COLLATE NOCASE,  -- case-insensitive: A@x.com == a@x.com
    password_hash TEXT NOT NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    -- NEW: 1 once the user typed a dosing access code from an admin
    -- (admins in ADMIN_EMAILS don't need it). Older DBs get it via ADDED_COLUMNS
    dosing_unlocked BOOLEAN NOT NULL DEFAULT 0
);

-- One row per signed-in browser. We store a SHA-256 of the token, not the token
-- itself, so a leaked database can't be used to sign in as anyone.
-- Deleting the row = logout.
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires_at DATETIME NOT NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);

--  password reset codes (emailed 6-digit codes). One active code / user
--  only a hash of the code is stored, like passwords
CREATE TABLE IF NOT EXISTS password_reset_codes (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    code_hash TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,   -- wrong guesses = 3 for now
    expires_at DATETIME NOT NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- NEW: dosing access codes. "Get the code" emails a 6-digit code to the
-- admins; the user types it in to unlock dosing. One active code per user,
-- tied to that user (a code can't unlock anyone else). Only a hash is stored
CREATE TABLE IF NOT EXISTS dosing_access_codes (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    code_hash TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,   -- wrong guesses so far
    expires_at DATETIME NOT NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- NEW: change-email codes. The 6-digit code is emailed to the NEW address and
-- only a hash of it is stored. One pending change per user.
CREATE TABLE IF NOT EXISTS email_change_codes (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    new_email TEXT NOT NULL,
    code_hash TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,   -- wrong guesses so far
    expires_at DATETIME NOT NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);


-- THRESHOLD CONFIGURATIONS
-- Flexible threshold profiles that can represent:
--   - Plant types (Lettuce, Tomato, Basil)
--   - Custom system setups (My Indoor Garden, Greenhouse A)
--   - Environmental presets (Summer, Winter, Optimal)
--   user_id IS NULL     -> template (the presets below). Never shown or used for
--                          alerts directly; copied into every new account.
--   user_id = <user>    -> that user's own profile. Each user has one active profile.
-- Names are unique per user (and among templates) - see the indexes below.
CREATE TABLE IF NOT EXISTS threshold_configurations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    description TEXT,  -- Optional: describe what this configuration is for
    
    -- pH thresholds
    ph_min REAL NOT NULL,
    ph_max REAL NOT NULL,
    
    -- Temperature thresholds (Celsius)
    temp_min REAL NOT NULL,
    temp_max REAL NOT NULL,
    
    -- Humidity thresholds (percentage)
    humidity_min REAL NOT NULL,
    humidity_max REAL NOT NULL,

    -- Air pressure thresholds (hPa, BME680). Defaults let older inserts still work
    pressure_min REAL NOT NULL DEFAULT 990,
    pressure_max REAL NOT NULL DEFAULT 1030,

    -- Air quality score thresholds (1-4, BME680; lower is better)
    aqi_min REAL NOT NULL DEFAULT 1,
    aqi_max REAL NOT NULL DEFAULT 2,

    -- Water TDS thresholds (ppm, 500 scale) and water temperature (Celsius),
    -- from the TDS/EC sensor + DS18B20
    tds_min REAL NOT NULL DEFAULT 600,
    tds_max REAL NOT NULL DEFAULT 900,
    water_temp_min REAL NOT NULL DEFAULT 18,
    water_temp_max REAL NOT NULL DEFAULT 22,
    
    -- Only one configuration is active at a time
    is_active BOOLEAN DEFAULT 0,
    
    -- Metadata
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    
    -- Validation constraints
    CHECK(ph_min >= 0 AND ph_min <= 14),
    CHECK(ph_max >= 0 AND ph_max <= 14),
    CHECK(ph_min <= ph_max),
    CHECK(temp_min <= temp_max),
    CHECK(humidity_min >= 0 AND humidity_min <= 100),
    CHECK(humidity_max >= 0 AND humidity_max <= 100),
    CHECK(humidity_min <= humidity_max),
    CHECK(pressure_min <= pressure_max),
    CHECK(aqi_min >= 1 AND aqi_min <= 4),
    CHECK(aqi_max >= 1 AND aqi_max <= 4),
    CHECK(aqi_min <= aqi_max)
);

--  name is unique per user, and unique among templates.
-- (A plain UNIQUE(user_id, name) wouldn't work for templates: SQLite treats
-- NULL user_ids as all different, so INSERT OR IGNORE would re-add presets.)
CREATE UNIQUE INDEX IF NOT EXISTS ux_config_user_name
ON threshold_configurations(user_id, name) WHERE user_id IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS ux_config_template_name
ON threshold_configurations(name) WHERE user_id IS NULL;

CREATE INDEX IF NOT EXISTS idx_config_user_active
ON threshold_configurations(user_id, is_active);

-- Ensure only one active configuration at a time PER USER
-- used to deactivate every other row in the table
CREATE TRIGGER IF NOT EXISTS one_active_configuration
BEFORE UPDATE OF is_active ON threshold_configurations
WHEN NEW.is_active = 1
BEGIN
    UPDATE threshold_configurations SET is_active = 0
    WHERE id != NEW.id AND user_id IS NEW.user_id;
END;


-- ALERTS
CREATE TABLE IF NOT EXISTS alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    -- whose active profile produced this alert. NULL = alerts from
    -- before accounts existed; they aren't shown to anyone.
    user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
    alert_type TEXT NOT NULL,
    sensor_type TEXT,
    message TEXT NOT NULL,
    severity TEXT NOT NULL DEFAULT 'warning',
    reading_value REAL,
    threshold_min REAL,
    threshold_max REAL,
    is_read BOOLEAN DEFAULT 0,
    is_resolved BOOLEAN DEFAULT 0,
    -- NEW: user removed it from their alert list. The row is kept as history.
    is_dismissed BOOLEAN NOT NULL DEFAULT 0,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    resolved_at DATETIME,

    -- matches the dashboard states (was info / warning / critical).
    -- db_manager rebuilds an older alerts table and renames its rows on startup.
    CHECK(severity IN ('normal', 'warning', 'danger'))
);

CREATE INDEX IF NOT EXISTS idx_alerts_unread 
ON alerts(is_read, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_alerts_user
ON alerts(user_id, created_at DESC);

-- SYSTEM SETTINGS
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    description TEXT,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- Shared physical Pi actuator state. GPIO outputs are fail-off on startup.
CREATE TABLE IF NOT EXISTS actuator_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    fan_on BOOLEAN NOT NULL DEFAULT 0,
    humidifier_on BOOLEAN NOT NULL DEFAULT 0,
    grow_light_on BOOLEAN NOT NULL DEFAULT 0,
    light_schedule_enabled BOOLEAN NOT NULL DEFAULT 0,
    light_start TEXT,
    light_end TEXT,
    -- user whose profile automatic fan/humidifier control follows (NULL = off).
    -- Saved so automatic control comes back on after a restart
    automatic_user_id INTEGER,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

INSERT OR IGNORE INTO actuator_state (id) VALUES (1);

-- Nutrient / pH dosing (ESP32 board). One shared row, like actuator_state.
-- shutoff is a latched fail-safe: it stays on, across restarts, until a user
-- resets it from the dashboard.
CREATE TABLE IF NOT EXISTS dosing_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    auto_ph BOOLEAN NOT NULL DEFAULT 0,
    auto_nutrients BOOLEAN NOT NULL DEFAULT 0,
    -- whose active profile sets the targets for automatic dosing
    auto_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    shutoff BOOLEAN NOT NULL DEFAULT 0,
    shutoff_reason TEXT,
    shutoff_at DATETIME,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

INSERT OR IGNORE INTO dosing_state (id) VALUES (1);

-- Every dose sent to the board and what happened to it
CREATE TABLE IF NOT EXISTS dose_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    dose_id TEXT NOT NULL UNIQUE,
    pump TEXT NOT NULL,
    requested_ml REAL NOT NULL,
    delivered_ml REAL,
    source TEXT NOT NULL,
    user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    -- sent -> running -> done | stopped; or rejected / no_reply
    status TEXT NOT NULL DEFAULT 'sent',
    reason TEXT,
    ph_before REAL,
    tds_before REAL,
    -- The board's own 24 h total for this pump, and its uptime, when the dose
    -- was sent. Settles a dose whose result never arrived (see board_outcome)
    board_ml_before REAL,
    board_uptime_before REAL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    finished_at DATETIME,

    CHECK(pump IN ('nutrient_a', 'nutrient_b', 'ph_down', 'ph_up')),
    CHECK(source IN ('auto', 'manual')),
    CHECK(status IN ('sent', 'running', 'done', 'stopped', 'rejected', 'no_reply'))
);

CREATE INDEX IF NOT EXISTS idx_dose_log_created
ON dose_log(created_at DESC);

-- What each automatic dose that worked did to the reading (after mixing),
-- so later doses can be sized to the gap. ml is per pump.
CREATE TABLE IF NOT EXISTS dose_response (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    action TEXT NOT NULL,
    ml REAL NOT NULL,
    before REAL NOT NULL,
    after REAL NOT NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,

    CHECK(action IN ('nutrients', 'ph_down', 'ph_up'))
);


-- DEFAULT CONFIGURATIONS (templates)
-- CHANGED (login): these rows have user_id NULL, so they are templates.
-- Every new account gets its own copy at sign-up (db_manager.seed_user_profiles);
-- is_active = 1 below marks which copy starts out active.
-- Pre-loaded configurations serve as examples and starting points.
-- Users can:
--   1. Use these as-is for common plants
--   2. Clone and modify them for their specific system
--   3. Create entirely custom configurations from scratch

-- CATEGORY: General Hydroponic Presets
-- Use these for typical hydroponic setups or as starting templates
INSERT OR IGNORE INTO threshold_configurations 
(name, description, ph_min, ph_max, temp_min, temp_max, humidity_min, humidity_max, is_active) 
VALUES
    ('Standard Hydroponic Range', 
        'Balanced settings suitable for most hydroponic systems and leafy greens', 
        5.8, 6.5, 20, 25, 55, 70, 1),
    
    ('Wide Tolerance Range', 
        'Broader ranges for mixed crops or experimental setups', 
        5.5, 7.0, 18, 28, 50, 80, 0),
    
    ('Precision Control', 
        'Narrow ranges for optimal, controlled growing conditions', 
        6.0, 6.5, 21, 24, 58, 68, 0);


-- CATEGORY: Climate-Based Presets
-- Use these based on your growing environment
INSERT OR IGNORE INTO threshold_configurations 
(name, description, ph_min, ph_max, temp_min, temp_max, humidity_min, humidity_max, is_active) 
VALUES
    ('Warm Climate / Summer', 
        'Optimized for warmer environments (greenhouses, summer months)', 
        5.5, 6.5, 22, 28, 60, 80, 0),
    
    ('Cool Climate / Winter', 
        'Optimized for cooler environments (basements, winter months)', 
        6.0, 6.8, 18, 23, 50, 65, 0);


-- CATEGORY: Plant-Specific Templates (Optional)
-- Use these if growing specific plant types
-- Feel free to customize these values for your specific system
INSERT OR IGNORE INTO threshold_configurations 
(name, description, ph_min, ph_max, temp_min, temp_max, humidity_min, humidity_max, is_active) 
VALUES
    ('Lettuce', 
        'Optimal ranges for lettuce and similar leafy greens', 
        5.5, 6.5, 18, 24, 50, 70, 0),
    
    ('Tomato', 
        'Optimal ranges for tomatoes and fruiting plants', 
        5.5, 6.5, 20, 27, 60, 80, 0),
    
    ('Basil', 
        'Optimal ranges for basil and culinary herbs', 
        5.5, 6.5, 20, 25, 40, 60, 0),
    
    ('Spinach', 
        'Optimal ranges for spinach', 
        6.0, 7.0, 15, 21, 50, 60, 0),
    
    ('Strawberry', 
        'Optimal ranges for strawberries', 
        5.5, 6.5, 18, 24, 60, 80, 0);


-- Water TDS (ppm, 500 scale = EC mS/cm x 500) and water temperature (C) for each
-- template. Plant EC ranges: Oklahoma State University Extension, "Electrical
-- Conductivity and pH Guide for Hydroponics". The sensor reads up to ~1000 ppm,
-- so Tomato and the top of Spinach/Strawberry are past what it can measure.
-- Runs on every start: templates belong to the system, so this keeps them current.
UPDATE threshold_configurations SET tds_min = 600,  tds_max = 900,  water_temp_min = 18, water_temp_max = 22
    WHERE user_id IS NULL AND name = 'Standard Hydroponic Range';
UPDATE threshold_configurations SET tds_min = 500,  tds_max = 1000, water_temp_min = 16, water_temp_max = 26
    WHERE user_id IS NULL AND name = 'Wide Tolerance Range';
UPDATE threshold_configurations SET tds_min = 650,  tds_max = 850,  water_temp_min = 19, water_temp_max = 21
    WHERE user_id IS NULL AND name = 'Precision Control';
UPDATE threshold_configurations SET tds_min = 500,  tds_max = 800,  water_temp_min = 20, water_temp_max = 24
    WHERE user_id IS NULL AND name = 'Warm Climate / Summer';
UPDATE threshold_configurations SET tds_min = 650,  tds_max = 950,  water_temp_min = 16, water_temp_max = 20
    WHERE user_id IS NULL AND name = 'Cool Climate / Winter';
UPDATE threshold_configurations SET tds_min = 600,  tds_max = 900,  water_temp_min = 18, water_temp_max = 22
    WHERE user_id IS NULL AND name = 'Lettuce';
UPDATE threshold_configurations SET tds_min = 1000, tds_max = 2000, water_temp_min = 20, water_temp_max = 24
    WHERE user_id IS NULL AND name = 'Tomato';
UPDATE threshold_configurations SET tds_min = 500,  tds_max = 800,  water_temp_min = 20, water_temp_max = 24
    WHERE user_id IS NULL AND name = 'Basil';
UPDATE threshold_configurations SET tds_min = 900,  tds_max = 1150, water_temp_min = 16, water_temp_max = 20
    WHERE user_id IS NULL AND name = 'Spinach';
UPDATE threshold_configurations SET tds_min = 900,  tds_max = 1100, water_temp_min = 18, water_temp_max = 22
    WHERE user_id IS NULL AND name = 'Strawberry';


-- SYSTEM SETTINGS
INSERT OR IGNORE INTO settings (key, value, description) VALUES
    ('sensor_read_interval', '60', 'How often to read sensors (seconds)'),
    ('alert_cooldown', '300', 'Minimum time between duplicate alerts (seconds)'),
    ('data_retention_days', '30', 'How long to keep sensor readings (days)'),
    ('system_name', 'My Hydroponic System', 'User-defined name for this system');



-- NOTES FOR DEVELOPERS
-- 
-- USING THRESHOLD CONFIGURATIONS:
-- 
-- Option 1 - Plant-Specific:
--   User growing lettuce activates "Lettuce" configuration
--   System alerts when readings fall outside lettuce's optimal ranges
-- 
-- Option 2 - System-Specific:
--   User creates "My Basement Setup" with custom ranges
--   System alerts based on their specific environment
-- 
-- Option 3 - Hybrid:
--   User starts with "Lettuce" template
--   Clones and modifies to "My Lettuce System" with custom tweaks
--   Both configurations remain in database for comparison
-- 
-- The active configuration (is_active = 1) determines alert thresholds
-- regardless of whether it's plant-based or system-based