from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"

load_dotenv(BASE_DIR / ".env")


def _env_str(name: str, default: str) -> str:
    return os.getenv(name, default).strip()


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return float(raw)


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return int(raw)


@dataclass(slots=True)
class Settings:
    app_host: str
    app_port: int
    city_name: str
    timezone: str
    latitude: float
    longitude: float
    elevation_m: float
    open_meteo_timeout_seconds: float
    cache_ttl_seconds: int
    forecast_days: int
    telegram_bot_token: str
    webapp_base_url: str
    button_text: str
    log_level: str

    @property
    def has_bot(self) -> bool:
        return bool(self.telegram_bot_token and self.webapp_base_url)

    @property
    def webapp_url(self) -> str:
        return self.webapp_base_url.rstrip("/") + "/"



def get_settings() -> Settings:
    return Settings(
        app_host=_env_str("APP_HOST", "0.0.0.0"),
        app_port=_env_int("APP_PORT", 8080),
        city_name=_env_str("CITY_NAME", "Tarasivka, Lviv Oblast, Ukraine"),
        timezone=_env_str("TIMEZONE", "Europe/Kyiv"),
        latitude=_env_float("CITY_LATITUDE", 49.800556),
        longitude=_env_float("CITY_LONGITUDE", 24.341389),
        elevation_m=_env_float("CITY_ELEVATION_M", 242.0),
        open_meteo_timeout_seconds=_env_float("OPEN_METEO_TIMEOUT_SECONDS", 20.0),
        cache_ttl_seconds=_env_int("CACHE_TTL_SECONDS", 300),
        forecast_days=_env_int("FORECAST_DAYS", 4),
        telegram_bot_token=_env_str("TELEGRAM_BOT_TOKEN", ""),
        webapp_base_url=_env_str("WEBAPP_BASE_URL", ""),
        button_text=_env_str("BUTTON_TEXT", "Give me fucking weather"),
        log_level=_env_str("LOG_LEVEL", "INFO"),
    )
