from __future__ import annotations

import asyncio
import logging
import math
from collections import Counter
from email.utils import parsedate_to_datetime
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from statistics import median
from typing import Any, Iterable
from zoneinfo import ZoneInfo

import httpx

from config import Settings

logger = logging.getLogger(__name__)

TARGET_LEVELS_AGL_M = [100, 200, 250, 300, 350, 400, 500, 600, 700, 800, 900, 1000, 1100, 1200]

WMO_LABELS = {
    0: "Clear sky",
    1: "Mainly clear",
    2: "Partly cloudy",
    3: "Overcast",
    45: "Fog",
    48: "Rime fog",
    51: "Light drizzle",
    53: "Drizzle",
    55: "Dense drizzle",
    56: "Freezing drizzle",
    57: "Dense freezing drizzle",
    61: "Light rain",
    63: "Rain",
    65: "Heavy rain",
    66: "Light freezing rain",
    67: "Heavy freezing rain",
    71: "Light snow",
    73: "Snow",
    75: "Heavy snow",
    77: "Snow grains",
    80: "Rain showers",
    81: "Heavy rain showers",
    82: "Violent rain showers",
    85: "Snow showers",
    86: "Heavy snow showers",
    95: "Thunderstorm",
    96: "Thunderstorm with hail",
    99: "Severe thunderstorm with hail",
}


@dataclass(frozen=True, slots=True)
class SourceDefinition:
    key: str
    label: str
    endpoint: str
    fixed_levels_m: tuple[int, ...]
    pressure_levels_hpa: tuple[int, ...]
    supports_profile: bool = True


SOURCES: tuple[SourceDefinition, ...] = (
    SourceDefinition(
        key="ecmwf",
        label="ECMWF IFS",
        endpoint="https://api.open-meteo.com/v1/ecmwf",
        fixed_levels_m=(),
        pressure_levels_hpa=(1000, 925, 850),
        supports_profile=True,
    ),
    SourceDefinition(
        key="gfs",
        label="NOAA GFS",
        endpoint="https://api.open-meteo.com/v1/gfs",
        fixed_levels_m=(80,),
        pressure_levels_hpa=(975, 950, 925, 900, 850),
        supports_profile=True,
    ),
    SourceDefinition(
        key="icon",
        label="DWD ICON",
        endpoint="https://api.open-meteo.com/v1/dwd-icon",
        fixed_levels_m=(80, 120, 180),
        pressure_levels_hpa=(975, 950, 925, 900, 850),
        supports_profile=True,
    ),
    SourceDefinition(
        key="meteofrance",
        label="Meteo-France",
        endpoint="https://api.open-meteo.com/v1/meteofrance",
        fixed_levels_m=(100, 150, 200),
        pressure_levels_hpa=(950, 925, 900, 850),
        supports_profile=True,
    ),
    SourceDefinition(
        key="gem",
        label="GEM Canada",
        endpoint="https://api.open-meteo.com/v1/gem",
        fixed_levels_m=(80, 120),
        pressure_levels_hpa=(970, 950, 925, 900, 875, 850),
        supports_profile=True,
    ),
    SourceDefinition(
        key="ukmo",
        label="UK Met Office",
        endpoint="https://api.open-meteo.com/v1/ukmo",
        fixed_levels_m=(),
        pressure_levels_hpa=(975, 950, 925, 900, 850),
        supports_profile=True,
    ),
)


class WeatherService:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._cache_lock = asyncio.Lock()
        self._cache_data: dict[str, Any] | None = None
        self._cache_expires_at = datetime(1970, 1, 1, tzinfo=timezone.utc)
        self._source_semaphore = asyncio.Semaphore(2)
        self._request_attempts = 3

    async def get_weather(self, window_key: str) -> dict[str, Any]:
        dataset = await self._get_dataset()
        return self._build_window_payload(dataset, window_key)

    async def _get_dataset(self) -> dict[str, Any]:
        now_utc = datetime.now(timezone.utc)
        if self._cache_data and now_utc < self._cache_expires_at:
            return self._cache_data

        async with self._cache_lock:
            now_utc = datetime.now(timezone.utc)
            if self._cache_data and now_utc < self._cache_expires_at:
                return self._cache_data

            data = await self._fetch_all_sources()
            self._cache_data = data
            self._cache_expires_at = now_utc + timedelta(seconds=self.settings.cache_ttl_seconds)
            return data

    async def _fetch_all_sources(self) -> dict[str, Any]:
        headers = {
            "User-Agent": "TarasivkaWeatherMiniApp/1.1 (+https://t.me/)"
        }
        timeout = httpx.Timeout(self.settings.open_meteo_timeout_seconds)
        limits = httpx.Limits(max_keepalive_connections=4, max_connections=8)
        async with httpx.AsyncClient(timeout=timeout, headers=headers, limits=limits) as client:
            tasks = [self._fetch_source_with_gate(client, source) for source in SOURCES]
            raw_results = await asyncio.gather(*tasks, return_exceptions=True)

        results: list[dict[str, Any]] = []
        for source, item in zip(SOURCES, raw_results, strict=True):
            if isinstance(item, Exception):
                logger.exception("Source %s failed", source.label, exc_info=item)
                results.append(
                    {
                        "key": source.key,
                        "label": source.label,
                        "status": "error",
                        "error": str(item),
                        "error_display": friendly_error_message(item),
                        "supports_profile": False,
                        "profile_available": False,
                    }
                )
                continue
            results.append(item)

        return {
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "sources": results,
        }

    async def _fetch_source_with_gate(self, client: httpx.AsyncClient, source: SourceDefinition) -> dict[str, Any]:
        async with self._source_semaphore:
            return await self._fetch_source(client, source)

    async def _fetch_source(self, client: httpx.AsyncClient, source: SourceDefinition) -> dict[str, Any]:
        params = self._build_params(source, full=True)
        try:
            payload = await self._request_json(client, source, params)
            return self._normalize_source_payload(source, payload, fallback_surface_only=False)
        except Exception as full_error:
            logger.warning("Full profile request failed for %s: %s", source.label, full_error)
            surface_params = self._build_params(source, full=False)
            payload = await self._request_json(client, source, surface_params)
            result = self._normalize_source_payload(source, payload, fallback_surface_only=True)
            result["warning"] = profile_fallback_message(full_error)
            return result

    async def _request_json(
        self,
        client: httpx.AsyncClient,
        source: SourceDefinition,
        params: dict[str, Any],
    ) -> dict[str, Any]:
        delay_seconds = 1.0
        last_error: Exception | None = None

        for attempt in range(1, self._request_attempts + 1):
            try:
                response = await client.get(source.endpoint, params=params)
                if response.status_code == 429 and attempt < self._request_attempts:
                    retry_after = retry_after_seconds(response.headers.get("Retry-After"), delay_seconds)
                    logger.warning(
                        "Source %s was rate limited on attempt %s/%s. Retrying in %.1fs.",
                        source.label,
                        attempt,
                        self._request_attempts,
                        retry_after,
                    )
                    await asyncio.sleep(retry_after)
                    delay_seconds = min(delay_seconds * 2.0, 8.0)
                    continue
                if 500 <= response.status_code < 600 and attempt < self._request_attempts:
                    logger.warning(
                        "Source %s returned HTTP %s on attempt %s/%s. Retrying in %.1fs.",
                        source.label,
                        response.status_code,
                        attempt,
                        self._request_attempts,
                        delay_seconds,
                    )
                    await asyncio.sleep(delay_seconds)
                    delay_seconds = min(delay_seconds * 2.0, 8.0)
                    continue
                response.raise_for_status()
                return response.json()
            except (httpx.TimeoutException, httpx.NetworkError) as exc:
                last_error = exc
                if attempt >= self._request_attempts:
                    raise
                logger.warning(
                    "Source %s network/timeout failure on attempt %s/%s. Retrying in %.1fs.",
                    source.label,
                    attempt,
                    self._request_attempts,
                    delay_seconds,
                )
                await asyncio.sleep(delay_seconds)
                delay_seconds = min(delay_seconds * 2.0, 8.0)
            except httpx.HTTPStatusError as exc:
                last_error = exc
                raise

        if last_error is not None:
            raise last_error
        raise RuntimeError(f"Unable to fetch {source.label}")

    def _build_params(self, source: SourceDefinition, *, full: bool) -> dict[str, Any]:
        hourly = [
            "temperature_2m",
            "wind_speed_10m",
            "wind_direction_10m",
            "weather_code",
        ]
        if full and source.supports_profile:
            for level in source.fixed_levels_m:
                hourly.extend(
                    [
                        f"temperature_{level}m",
                        f"wind_speed_{level}m",
                        f"wind_direction_{level}m",
                    ]
                )
            for level in source.pressure_levels_hpa:
                hourly.extend(
                    [
                        f"temperature_{level}hPa",
                        f"wind_speed_{level}hPa",
                        f"wind_direction_{level}hPa",
                        f"geopotential_height_{level}hPa",
                    ]
                )

        return {
            "latitude": self.settings.latitude,
            "longitude": self.settings.longitude,
            "elevation": self.settings.elevation_m,
            "timezone": self.settings.timezone,
            "forecast_days": self.settings.forecast_days,
            "cell_selection": "land",
            "temperature_unit": "celsius",
            "wind_speed_unit": "ms",
            "hourly": ",".join(_unique(hourly)),
        }

    def _normalize_source_payload(
        self,
        source: SourceDefinition,
        payload: dict[str, Any],
        *,
        fallback_surface_only: bool,
    ) -> dict[str, Any]:
        hourly = payload.get("hourly", {})
        times = [
            datetime.fromisoformat(item).replace(tzinfo=ZoneInfo(self.settings.timezone))
            for item in hourly.get("time", [])
        ]
        available_keys = set(hourly.keys())
        profile_available = any(key.startswith("geopotential_height_") for key in available_keys)

        return {
            "key": source.key,
            "label": source.label,
            "status": "ok",
            "fallback_surface_only": fallback_surface_only,
            "supports_profile": source.supports_profile,
            "profile_available": bool(source.supports_profile and profile_available and not fallback_surface_only),
            "fixed_levels_m": list(source.fixed_levels_m),
            "pressure_levels_hpa": list(source.pressure_levels_hpa),
            "times": times,
            "hourly": hourly,
            "latitude": payload.get("latitude", self.settings.latitude),
            "longitude": payload.get("longitude", self.settings.longitude),
            "elevation": payload.get("elevation", self.settings.elevation_m),
        }

    def _build_window_payload(self, dataset: dict[str, Any], window_key: str) -> dict[str, Any]:
        tz = ZoneInfo(self.settings.timezone)
        window = self._resolve_window(window_key, tz)

        summarized_sources: list[dict[str, Any]] = []
        warnings: list[str] = []
        for source_data in dataset["sources"]:
            if source_data.get("status") != "ok":
                detail = source_data.get("error_display") or "unavailable right now."
                warnings.append(f"{source_data.get('label', 'Unknown source')}: {detail}")
                continue
            summary = self._summarize_source(source_data, window)
            if summary is None:
                warnings.append(f"{source_data['label']} has no data for {window['label']}.")
                continue
            if source_data.get("warning"):
                warnings.append(f"{source_data['label']}: {source_data['warning']}")
            summarized_sources.append(summary)

        if not summarized_sources:
            return {
                "city": self.settings.city_name,
                "coordinates": {
                    "latitude": self.settings.latitude,
                    "longitude": self.settings.longitude,
                    "elevation_m": self.settings.elevation_m,
                },
                "timeframe": window,
                "fetched_at": dataset["fetched_at"],
                "sources": [],
                "source_counts": {"expected": len(SOURCES), "surface_used": 0, "profile_used": 0},
                "warnings": warnings or ["No forecast data could be aggregated right now."],
                "merged": None,
            }

        merged = self._merge_sources(summarized_sources, window)
        return {
            "city": self.settings.city_name,
            "coordinates": {
                "latitude": self.settings.latitude,
                "longitude": self.settings.longitude,
                "elevation_m": self.settings.elevation_m,
            },
            "timeframe": window,
            "fetched_at": dataset["fetched_at"],
            "source_counts": {
                "expected": len(SOURCES),
                "surface_used": len([item for item in summarized_sources if item.get("ground")]),
                "profile_used": len([item for item in summarized_sources if item.get("profile")]),
            },
            "sources": summarized_sources,
            "warnings": warnings,
            "merged": merged,
        }

    def _resolve_window(self, window_key: str, tz: ZoneInfo) -> dict[str, Any]:
        now = datetime.now(tz)
        current_hour = now.replace(minute=0, second=0, microsecond=0)
        if now > current_hour:
            current_hour += timedelta(hours=1)

        if window_key == "next_8h":
            start = current_hour
            end = start + timedelta(hours=8)
            label = "Next 8 hours"
        elif window_key == "next_day":
            start = datetime.combine(now.date() + timedelta(days=1), time.min, tzinfo=tz)
            end = start + timedelta(days=1)
            label = "Next day"
        elif window_key == "after_tomorrow":
            start = datetime.combine(now.date() + timedelta(days=2), time.min, tzinfo=tz)
            end = start + timedelta(days=1)
            label = "After tomorrow"
        else:
            window_key = "next_4h"
            start = current_hour
            end = start + timedelta(hours=4)
            label = "Next 4 hours"

        return {
            "key": window_key,
            "label": label,
            "start_local": start.isoformat(),
            "end_local": end.isoformat(),
        }

    def _summarize_source(self, source_data: dict[str, Any], window: dict[str, Any]) -> dict[str, Any] | None:
        times: list[datetime] = source_data.get("times", [])
        if not times:
            return None

        start = datetime.fromisoformat(window["start_local"])
        end = datetime.fromisoformat(window["end_local"])
        idxs = [idx for idx, item in enumerate(times) if start <= item < end]
        if not idxs:
            return None

        hourly = source_data["hourly"]
        temp_series = _pick(hourly, "temperature_2m", idxs)
        wind_speed_series = _pick(hourly, "wind_speed_10m", idxs)
        wind_dir_series = _pick(hourly, "wind_direction_10m", idxs)
        weather_code_series = [int(round(v)) for v in _pick(hourly, "weather_code", idxs)]

        mean_u, mean_v = _vector_average(wind_speed_series, wind_dir_series)
        mean_speed = round(math.hypot(mean_u, mean_v), 1) if wind_speed_series else None
        mean_dir = _round_or_none(uv_to_direction(mean_u, mean_v), 0)
        dominant_code = _mode_int(weather_code_series)

        ground = {
            "temperature_c": _round_or_none(_safe_mean(temp_series), 1),
            "temperature_min_c": _round_or_none(min(temp_series) if temp_series else None, 1),
            "temperature_max_c": _round_or_none(max(temp_series) if temp_series else None, 1),
            "wind_speed_ms": mean_speed,
            "wind_speed_max_ms": _round_or_none(max(wind_speed_series) if wind_speed_series else None, 1),
            "wind_direction_deg": mean_dir,
            "wind_direction_label": compass_label(mean_dir),
            "weather_code": dominant_code,
            "weather_label": weather_label(dominant_code),
        }

        profile = self._summarize_profile(source_data, idxs)
        return {
            "key": source_data["key"],
            "label": source_data["label"],
            "fallback_surface_only": source_data.get("fallback_surface_only", False),
            "has_profile": bool(profile),
            "ground": ground,
            "profile": profile,
        }

    def _summarize_profile(self, source_data: dict[str, Any], idxs: list[int]) -> list[dict[str, Any]]:
        if not source_data.get("profile_available"):
            return []

        hourly = source_data["hourly"]
        ground_elev = float(source_data.get("elevation", self.settings.elevation_m))
        profile_buckets: dict[int, dict[str, list[float]]] = {
            level: {"temp": [], "u": [], "v": []} for level in TARGET_LEVELS_AGL_M
        }

        for idx in idxs:
            scalar_points = _build_scalar_points(hourly, idx, source_data, ground_elev)
            vector_points = _build_vector_points(hourly, idx, source_data, ground_elev)
            if not scalar_points or not vector_points:
                continue
            for level in TARGET_LEVELS_AGL_M:
                target_asl = ground_elev + level
                temp_val = interpolate_scalar(scalar_points, target_asl)
                vector_val = interpolate_vector(vector_points, target_asl)
                if temp_val is not None:
                    profile_buckets[level]["temp"].append(temp_val)
                if vector_val is not None:
                    u_val, v_val = vector_val
                    profile_buckets[level]["u"].append(u_val)
                    profile_buckets[level]["v"].append(v_val)

        rows: list[dict[str, Any]] = []
        for level in TARGET_LEVELS_AGL_M:
            bucket = profile_buckets[level]
            if not bucket["temp"] and not bucket["u"]:
                continue
            avg_u = _safe_mean(bucket["u"])
            avg_v = _safe_mean(bucket["v"])
            wind_speed = math.hypot(avg_u, avg_v) if avg_u is not None and avg_v is not None else None
            wind_dir = uv_to_direction(avg_u, avg_v) if avg_u is not None and avg_v is not None else None
            rows.append(
                {
                    "agl_m": level,
                    "temperature_c": _round_or_none(_safe_mean(bucket["temp"]), 1),
                    "wind_speed_ms": _round_or_none(wind_speed, 1),
                    "wind_direction_deg": _round_or_none(wind_dir, 0),
                    "wind_direction_label": compass_label(wind_dir),
                }
            )
        return rows

    def _merge_sources(self, sources: list[dict[str, Any]], window: dict[str, Any]) -> dict[str, Any]:
        ground_temps = [item["ground"]["temperature_c"] for item in sources if item["ground"]["temperature_c"] is not None]
        ground_temp_mins = [item["ground"]["temperature_min_c"] for item in sources if item["ground"]["temperature_min_c"] is not None]
        ground_temp_maxs = [item["ground"]["temperature_max_c"] for item in sources if item["ground"]["temperature_max_c"] is not None]
        ground_speeds = [item["ground"]["wind_speed_ms"] for item in sources if item["ground"]["wind_speed_ms"] is not None]
        ground_dirs = [item["ground"]["wind_direction_deg"] for item in sources if item["ground"]["wind_direction_deg"] is not None]
        ground_codes = [item["ground"]["weather_code"] for item in sources if item["ground"]["weather_code"] is not None]

        mean_u, mean_v = _vector_average(ground_speeds, ground_dirs)
        merged_ground_dir = uv_to_direction(mean_u, mean_v)
        dominant_code = _mode_int(ground_codes)

        merged_ground = {
            "temperature_c": _round_or_none(_safe_median(ground_temps), 1),
            "temperature_min_c": _round_or_none(min(ground_temp_mins) if ground_temp_mins else None, 1),
            "temperature_max_c": _round_or_none(max(ground_temp_maxs) if ground_temp_maxs else None, 1),
            "temperature_spread_c": _round_or_none((max(ground_temps) - min(ground_temps)) if len(ground_temps) >= 2 else 0.0 if ground_temps else None, 1),
            "wind_speed_ms": _round_or_none(_safe_median(ground_speeds), 1),
            "wind_speed_spread_ms": _round_or_none((max(ground_speeds) - min(ground_speeds)) if len(ground_speeds) >= 2 else 0.0 if ground_speeds else None, 1),
            "wind_direction_deg": _round_or_none(merged_ground_dir, 0),
            "wind_direction_label": compass_label(merged_ground_dir),
            "weather_code": dominant_code,
            "weather_label": weather_label(dominant_code),
            "source_count": len(sources),
        }

        merged_profile: list[dict[str, Any]] = []
        for level in TARGET_LEVELS_AGL_M:
            temp_values: list[float] = []
            speed_values: list[float] = []
            dir_values: list[float] = []
            source_count = 0
            for source in sources:
                row = next((entry for entry in source.get("profile", []) if entry["agl_m"] == level), None)
                if not row:
                    continue
                source_count += 1
                if row.get("temperature_c") is not None:
                    temp_values.append(row["temperature_c"])
                if row.get("wind_speed_ms") is not None and row.get("wind_direction_deg") is not None:
                    speed_values.append(row["wind_speed_ms"])
                    dir_values.append(row["wind_direction_deg"])
            if not temp_values and not speed_values:
                continue
            mean_u, mean_v = _vector_average(speed_values, dir_values)
            merged_dir = uv_to_direction(mean_u, mean_v)
            merged_profile.append(
                {
                    "agl_m": level,
                    "temperature_c": _round_or_none(_safe_median(temp_values), 1),
                    "temperature_spread_c": _round_or_none((max(temp_values) - min(temp_values)) if len(temp_values) >= 2 else 0.0 if temp_values else None, 1),
                    "wind_speed_ms": _round_or_none(_safe_median(speed_values), 1),
                    "wind_speed_spread_ms": _round_or_none((max(speed_values) - min(speed_values)) if len(speed_values) >= 2 else 0.0 if speed_values else None, 1),
                    "wind_direction_deg": _round_or_none(merged_dir, 0),
                    "wind_direction_label": compass_label(merged_dir),
                    "source_count": source_count,
                }
            )

        return {
            "ground": merged_ground,
            "profile": merged_profile,
            "window_label": window["label"],
        }


def _build_scalar_points(
    hourly: dict[str, list[Any]],
    idx: int,
    source_data: dict[str, Any],
    ground_elev: float,
) -> list[tuple[float, float]]:
    points: list[tuple[float, float]] = []
    ground_temp = _value_at(hourly, "temperature_2m", idx)
    if ground_temp is not None:
        points.append((ground_elev + 2.0, ground_temp))

    for level in source_data.get("fixed_levels_m", []):
        val = _value_at(hourly, f"temperature_{level}m", idx)
        if val is not None:
            points.append((ground_elev + float(level), val))

    for level in source_data.get("pressure_levels_hpa", []):
        temp = _value_at(hourly, f"temperature_{level}hPa", idx)
        geop = _value_at(hourly, f"geopotential_height_{level}hPa", idx)
        if temp is None or geop is None:
            continue
        if geop <= ground_elev + 1.0:
            continue
        points.append((float(geop), temp))

    return _dedupe_scalar(points)


def _build_vector_points(
    hourly: dict[str, list[Any]],
    idx: int,
    source_data: dict[str, Any],
    ground_elev: float,
) -> list[tuple[float, float, float]]:
    points: list[tuple[float, float, float]] = []

    ground_ws = _value_at(hourly, "wind_speed_10m", idx)
    ground_wd = _value_at(hourly, "wind_direction_10m", idx)
    if ground_ws is not None and ground_wd is not None:
        u_val, v_val = wind_to_uv(ground_ws, ground_wd)
        points.append((ground_elev + 10.0, u_val, v_val))

    for level in source_data.get("fixed_levels_m", []):
        ws = _value_at(hourly, f"wind_speed_{level}m", idx)
        wd = _value_at(hourly, f"wind_direction_{level}m", idx)
        if ws is None or wd is None:
            continue
        u_val, v_val = wind_to_uv(ws, wd)
        points.append((ground_elev + float(level), u_val, v_val))

    for level in source_data.get("pressure_levels_hpa", []):
        ws = _value_at(hourly, f"wind_speed_{level}hPa", idx)
        wd = _value_at(hourly, f"wind_direction_{level}hPa", idx)
        geop = _value_at(hourly, f"geopotential_height_{level}hPa", idx)
        if ws is None or wd is None or geop is None:
            continue
        if geop <= ground_elev + 1.0:
            continue
        u_val, v_val = wind_to_uv(ws, wd)
        points.append((float(geop), u_val, v_val))

    return _dedupe_vector(points)


def interpolate_scalar(points: list[tuple[float, float]], target_height: float) -> float | None:
    if not points:
        return None
    if target_height < points[0][0] or target_height > points[-1][0]:
        return None
    if len(points) == 1:
        return points[0][1] if math.isclose(target_height, points[0][0], abs_tol=0.5) else None

    for index in range(len(points) - 1):
        h1, v1 = points[index]
        h2, v2 = points[index + 1]
        if h1 <= target_height <= h2:
            if math.isclose(h1, h2):
                return v1
            fraction = (target_height - h1) / (h2 - h1)
            return v1 + (v2 - v1) * fraction
    return None


def interpolate_vector(points: list[tuple[float, float, float]], target_height: float) -> tuple[float, float] | None:
    if not points:
        return None
    if target_height < points[0][0] or target_height > points[-1][0]:
        return None
    if len(points) == 1:
        if math.isclose(target_height, points[0][0], abs_tol=0.5):
            return points[0][1], points[0][2]
        return None

    for index in range(len(points) - 1):
        h1, u1, v1 = points[index]
        h2, u2, v2 = points[index + 1]
        if h1 <= target_height <= h2:
            if math.isclose(h1, h2):
                return u1, v1
            fraction = (target_height - h1) / (h2 - h1)
            return (u1 + (u2 - u1) * fraction, v1 + (v2 - v1) * fraction)
    return None


def wind_to_uv(speed: float, direction_deg: float) -> tuple[float, float]:
    radians = math.radians(direction_deg)
    u_val = -speed * math.sin(radians)
    v_val = -speed * math.cos(radians)
    return u_val, v_val


def uv_to_direction(u_val: float | None, v_val: float | None) -> float | None:
    if u_val is None or v_val is None:
        return None
    if math.isclose(u_val, 0.0, abs_tol=1e-9) and math.isclose(v_val, 0.0, abs_tol=1e-9):
        return None
    return (math.degrees(math.atan2(-u_val, -v_val)) + 360.0) % 360.0


def compass_label(direction_deg: float | None) -> str | None:
    if direction_deg is None:
        return None
    labels = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"]
    idx = int((direction_deg + 11.25) // 22.5) % 16
    return labels[idx]


def weather_label(code: int | None) -> str | None:
    if code is None:
        return None
    return WMO_LABELS.get(code, f"WMO {code}")


def _value_at(hourly: dict[str, list[Any]], key: str, idx: int) -> float | None:
    values = hourly.get(key)
    if not values or idx >= len(values):
        return None
    value = values[idx]
    if value is None:
        return None
    return float(value)


def _pick(hourly: dict[str, list[Any]], key: str, idxs: Iterable[int]) -> list[float]:
    values = hourly.get(key, [])
    result: list[float] = []
    for idx in idxs:
        if idx >= len(values):
            continue
        value = values[idx]
        if value is None:
            continue
        result.append(float(value))
    return result


def _safe_mean(values: Iterable[float]) -> float | None:
    items = list(values)
    if not items:
        return None
    return sum(items) / len(items)


def _safe_median(values: Iterable[float]) -> float | None:
    items = list(values)
    if not items:
        return None
    return float(median(items))


def _round_or_none(value: float | None, digits: int) -> float | None:
    if value is None:
        return None
    return round(value, digits)


def _vector_average(speeds: list[float], directions: list[float]) -> tuple[float, float]:
    vectors = [wind_to_uv(speed, direction) for speed, direction in zip(speeds, directions, strict=False)]
    if not vectors:
        return 0.0, 0.0
    avg_u = sum(item[0] for item in vectors) / len(vectors)
    avg_v = sum(item[1] for item in vectors) / len(vectors)
    return avg_u, avg_v


def _mode_int(values: list[int]) -> int | None:
    if not values:
        return None
    return Counter(values).most_common(1)[0][0]


def _dedupe_scalar(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
    buckets: dict[float, list[float]] = {}
    for height, value in points:
        buckets.setdefault(round(height, 3), []).append(value)
    merged = [(height, sum(values) / len(values)) for height, values in buckets.items()]
    merged.sort(key=lambda item: item[0])
    return merged


def _dedupe_vector(points: list[tuple[float, float, float]]) -> list[tuple[float, float, float]]:
    buckets: dict[float, list[tuple[float, float]]] = {}
    for height, u_val, v_val in points:
        buckets.setdefault(round(height, 3), []).append((u_val, v_val))
    merged: list[tuple[float, float, float]] = []
    for height, vectors in buckets.items():
        avg_u = sum(item[0] for item in vectors) / len(vectors)
        avg_v = sum(item[1] for item in vectors) / len(vectors)
        merged.append((height, avg_u, avg_v))
    merged.sort(key=lambda item: item[0])
    return merged


def _unique(items: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item in seen:
            continue
        seen.add(item)
        result.append(item)
    return result


def retry_after_seconds(value: str | None, default: float) -> float:
    if not value:
        return default
    raw = value.strip()
    if raw.isdigit():
        return max(float(raw), 0.5)
    try:
        retry_at = parsedate_to_datetime(raw)
    except (TypeError, ValueError, IndexError):
        return default
    if retry_at.tzinfo is None:
        retry_at = retry_at.replace(tzinfo=timezone.utc)
    wait_seconds = (retry_at - datetime.now(timezone.utc)).total_seconds()
    return max(wait_seconds, 0.5)


def friendly_error_message(error: Exception) -> str:
    if isinstance(error, httpx.HTTPStatusError):
        status = error.response.status_code
        if status == 429:
            return "temporarily rate-limited by the upstream API (HTTP 429)."
        if status in {400, 404, 422}:
            return f"the upstream API rejected the request (HTTP {status})."
        if 500 <= status < 600:
            return f"the upstream API had a server error (HTTP {status})."
        return f"request failed with HTTP {status}."
    if isinstance(error, httpx.TimeoutException):
        return "request timed out."
    if isinstance(error, httpx.RequestError):
        return "network error while contacting the source."
    return "unavailable right now."


def profile_fallback_message(error: Exception) -> str:
    if isinstance(error, httpx.HTTPStatusError):
        status = error.response.status_code
        if status == 429:
            return "Upper-air profile was rate-limited by the upstream API (HTTP 429); surface data is still included."
        if status in {400, 422}:
            return "Upper-air profile variables were rejected by the upstream API; surface data is still included."
        if 500 <= status < 600:
            return f"Upper-air profile request hit an upstream server error (HTTP {status}); surface data is still included."
        return f"Upper-air profile request failed (HTTP {status}); surface data is still included."
    if isinstance(error, httpx.TimeoutException):
        return "Upper-air profile request timed out; surface data is still included."
    if isinstance(error, httpx.RequestError):
        return "Upper-air profile request hit a network error; surface data is still included."
    return "Upper-air profile request failed; surface data is still included."
