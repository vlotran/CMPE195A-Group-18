"""
Application Settings
Loads configuration from environment variables
"""
import socket
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict
from typing import List, Optional

# Repo root = backend/src/config/settings.py -> up 3 levels
# Loading .env by absolute path fixes the bug where settings silently fell back
# to defaults when the backend was started from a different working directory
ENV_FILE = Path(__file__).resolve().parents[3] / ".env"


class Settings(BaseSettings):
    """Application settings loaded from .env file"""

    # Application
    app_name: str = "Smart Hydroponic System"
    debug: bool = True
    log_level: str = "INFO"

    # API Configuration
    api_host: str = "0.0.0.0"
    api_port: int = 8000

    # Database
    database_path: str = "./data/hydroponic.db"

    # Sensors
    use_mock_sensors: bool = False
    sensor_read_interval: int = 30  # seconds

    # TDS/EC sensor (ADS1115 + DS18B20). k value from calibration in
    # 1413 uS/cm (707 ppm) solution; recalibrate if the probe is replaced
    ec_k_value: float = 1.3028
    ec_ads_address: int = 0x48  # ADS1115 with ADDR tied to GND (72 decimal)

    # Actuator observation is opt-in per user profile. GPIO remains disabled
    # until explicitly enabled on the Raspberry Pi's repo-root .env
    actuator_profile_user_id: Optional[int] = None
    actuator_hardware_enabled: bool = False

    # Nutrient / pH dosing (ESP32 over MQTT). Off until set on the Pi's .env
    dosing_enabled: bool = False
    mqtt_host: str = "localhost"
    mqtt_port: int = 1883
    mqtt_username: str = ""
    mqtt_password: str = ""
    # One automatic step. pH Up/Down are diluted 1:10; nutrients are concentrate
    # and each step doses Base A, waits, then the same amount of Base B
    dosing_ph_step_ml: float = 1.0
    dosing_nutrient_step_ml: float = 2.0
    # Proportional size: once a few automatic doses have shown how much 1 mL
    # moves the reading, each dose aims to close this share of the gap to the
    # middle of the target range, between half a step and these largest sizes
    dosing_gap_fraction: float = 0.5
    dosing_ph_max_step_ml: float = 3.0
    dosing_nutrient_max_step_ml: float = 6.0
    # Wait after any dose before automatic dosing may act again (mixing time)
    dosing_mix_wait_minutes: float = 10.0
    # Readings in a row outside the range before automatic dosing acts
    dosing_confirm_readings: int = 3
    # Automatic-dosing limits per pump over 24 h. The ESP32 has its own limits too
    dosing_ph_daily_max_ml: float = 20.0
    dosing_nutrient_daily_max_ml: float = 30.0

    # Controller identity
    # Name shown in the frontend navbar. Override with CONTROLLER_NAME in .env;
    # otherwise falls back to the Pi's hostname (e.g. "raspberrypi")
    controller_name: str = socket.gethostname()

    # Sign-up: reject email domains that can't receive mail (DNS lookup)
    check_email_domain: bool = True

    # Email alerts. Leave smtp_username empty to turn email off
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 587
    
    smtp_username: str = ""
    smtp_password: str = ""  # Gmail: an App Password. Brevo: the SMTP key
    # Address alerts come from. Empty = smtp_username (right for Gmail; Brevo's
    # login is not an address people can reply to, so set this for Brevo)
    smtp_from: str = ""

    # Address of the web app, for the "View here" button in alert emails.
    # Empty = no button (the app has no public address yet)
    dashboard_url: str = ""

    # Dosing access (services/dosing_access.py). Comma-separated admin emails.
    # Admins can always use dosing; everyone else needs a code that "Get the
    # code" emails to these addresses. Empty = nobody can get a code.
    # Set on the Pi only, so the admin emails aren't in the public repo.
    admin_emails: str = ""

    @property
    def admin_emails_list(self) -> List[str]:
        """Lower-cased admin emails (account emails are compared case-insensitively)"""
        return [e.strip().lower() for e in self.admin_emails.split(",") if e.strip()]

    # Failed-login limit, per email (see services/login_limiter.py).
    # 10 wrong passwords in 15 minutes locks that email until the oldest one
    # is 15 minutes old. 0 = no limit
    login_max_failures: int = 10
    login_window_minutes: int = 15

    # CORS
    allowed_origins: str = "*"

    @property
    def allowed_origins_list(self) -> List[str]:
        """Convert comma-separated origins to list"""
        if self.allowed_origins.strip() == "*":
            return ["*"]
        # Browsers send the Origin header with no trailing slash
        # ("https://x.vercel.app"), so "https://x.vercel.app/" in .env would never
        # match. Strip slashes and skip empty entries (e.g. a trailing comma)
        return [o.strip().rstrip("/") for o in self.allowed_origins.split(",") if o.strip()]

    # Pydantic settings config
    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        case_sensitive=False,
    )


# Global settings instance
settings = Settings()