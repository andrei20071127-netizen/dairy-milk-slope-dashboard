from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd
import requests

CWA_STATION_ID = "C0AC7"
CWA_API_STATION_ID = "C0AC70"
CWA_FORECAST_DATASET = "F-D0047-091"
CWA_STATION_URL = (
    "https://www.cwa.gov.tw/V8/C/W/OBS_Station.html?ID=C0AC7"
)
CWA_BASE_URL = "https://opendata.cwa.gov.tw/api/v1/rest/datastore"
REQUEST_TIMEOUT_SECONDS = 8
CACHE_DIR = Path(__file__).resolve().parent / ".cache"


def _read_cache(name: str, max_age_hours: int) -> dict[str, Any] | None:
  path = CACHE_DIR / f"{name}.json"
  if not path.exists():
    return None
  cached = json.loads(path.read_text(encoding="utf-8"))
  saved_at = datetime.fromisoformat(cached["saved_at"])
  age_hours = (datetime.now(timezone.utc) - saved_at).total_seconds() / 3600
  cached["stale"] = age_hours > max_age_hours
  return cached


def _write_cache(name: str, payload: dict[str, Any]) -> None:
  CACHE_DIR.mkdir(parents=True, exist_ok=True)
  cache_payload = {
      "saved_at": datetime.now(timezone.utc).isoformat(),
      "payload": payload,
  }
  (CACHE_DIR / f"{name}.json").write_text(
      json.dumps(cache_payload, ensure_ascii=False), encoding="utf-8"
  )


def _api_key() -> str | None:
  return os.getenv("CWA_API_KEY") or None


def _safe_error_message(error: Exception) -> str:
  message = re.sub(
      r"(?i)(authorization=)[^&\s]+",
      r"\1[REDACTED]",
      str(error),
  )
  key = _api_key()
  return message.replace(key, "[REDACTED]") if key else message


def _fetch_json(dataset_id: str, params: dict[str, str]) -> dict[str, Any]:
  response = requests.get(
      f"{CWA_BASE_URL}/{dataset_id}",
      params=params,
      timeout=REQUEST_TIMEOUT_SECONDS,
  )
  response.raise_for_status()
  payload = response.json()
  if not isinstance(payload, dict) or "records" not in payload:
    raise ValueError(f"CWA dataset {dataset_id} returned an invalid response")
  return payload


def _station_observation(payload: dict[str, Any]) -> dict[str, Any] | None:
  records = payload["records"]
  stations = records.get("Station", [])
  station = next(
      (
          row for row in stations
          if row.get("StationId") in (CWA_STATION_ID, "C0AC70")
      ),
      None,
  )
  if station is None:
    return None
  weather = station.get("WeatherElement", {})
  geo = station.get("GeoInfo", {})
  return {
      "station_id": CWA_STATION_ID,
      "station_name": station.get("StationName"),
      "county": geo.get("CountyName"),
      "town": geo.get("TownName"),
      "observed_at": station.get("ObsTime", {}).get("DateTime"),
      "temperature_c": _number(weather.get("AirTemperature")),
      "relative_humidity_pct": _number(weather.get("RelativeHumidity")),
  }


def _number(value: Any) -> float | None:
  if isinstance(value, dict):
    value = value.get("value")
  try:
    number = float(value)
  except (TypeError, ValueError):
    return None
  return number if pd.notna(number) else None


def _forecast_rows(payload: dict[str, Any], location_name: str | None) -> list[dict[str, Any]]:
  locations = payload["records"].get("Locations", [])
  candidates = [
      location
      for group in locations
      for location in (group.get("Location") or group.get("location", []))
  ]
  if location_name:
    if not any(item.get("LocationName") == location_name for item in candidates):
      return []
    candidates.sort(
        key=lambda item: item.get("LocationName") != location_name
    )
  if not candidates:
    return []
  location = candidates[0]
  elements = {
      item.get("ElementName") or item.get("elementName"): (
          item.get("Time") or item.get("time", [])
      )
      for item in (
          location.get("WeatherElement")
          or location.get("weatherElement", [])
      )
  }
  temperature_times = next(
      (
          elements[key]
          for key in ("溫度", "平均溫度", "Temperature", "T")
          if key in elements
      ),
      [],
  )
  humidity_times = next(
      (
          elements[key]
          for key in ("相對濕度", "平均相對濕度", "RelativeHumidity", "RH")
          if key in elements
      ),
      [],
  )
  humidity_by_start = {
      item.get("DataTime") or item.get("StartTime") or item.get("startTime"): item
      for item in humidity_times
  }
  observations = []
  for item in temperature_times:
    start = item.get("DataTime") or item.get("StartTime") or item.get("startTime")
    humidity_item = humidity_by_start.get(start)
    if not start or not humidity_item:
      continue
    temp_values = item.get("ElementValue") or item.get("elementValue", [])
    rh_values = (
        humidity_item.get("ElementValue")
        or humidity_item.get("elementValue", [])
    )
    temp = (
        _number(temp_values[0].get("Temperature", temp_values[0].get("value")))
        if temp_values else None
    )
    rh = (
        _number(
            rh_values[0].get("RelativeHumidity", rh_values[0].get("value"))
        )
        if rh_values else None
    )
    if temp is None or rh is None:
      continue
    start_time = pd.to_datetime(start, errors="coerce")
    end = (
        item.get("EndTime") or item.get("endTime")
        or humidity_item.get("EndTime") or humidity_item.get("endTime")
    )
    end_time = pd.to_datetime(end, errors="coerce") if end else pd.NaT
    if pd.notna(start_time) and pd.notna(end_time) and end_time > start_time:
      cursor = start_time
      while cursor < end_time:
        midnight = cursor.normalize() + pd.Timedelta(days=1)
        segment_end = min(end_time, midnight)
        observations.append({
            "date": cursor.strftime("%Y-%m-%d"),
            "temperature_c": temp,
            "relative_humidity_pct": rh,
            "duration_hours": (
                segment_end - cursor
            ).total_seconds() / 3600.0,
        })
        cursor = segment_end
    elif pd.notna(start_time):
      observations.append({
          "date": start_time.strftime("%Y-%m-%d"),
          "temperature_c": temp,
          "relative_humidity_pct": rh,
          "duration_hours": 1.0,
      })
  if not observations:
    return []

  frame = pd.DataFrame(observations)
  daily_rows = []
  for forecast_date, rows in frame.groupby("date", sort=True):
    weights = rows["duration_hours"]
    daily_rows.append({
        "date": forecast_date,
        "temperature_c": float(
            (rows["temperature_c"] * weights).sum() / weights.sum()
        ),
        "relative_humidity_pct": float(
            (rows["relative_humidity_pct"] * weights).sum() / weights.sum()
        ),
        "coverage_hours": round(float(rows["duration_hours"].sum()), 1),
    })
  daily = pd.DataFrame(daily_rows)
  temp_f = 1.8 * daily["temperature_c"] + 32.0
  daily["thi"] = temp_f - (
      0.55 - 0.0055 * daily["relative_humidity_pct"]
  ) * (temp_f - 58.0)
  return [
      {
          "date": row.date,
          "temperature_c": round(float(row.temperature_c), 2),
          "relative_humidity_pct": round(float(row.relative_humidity_pct), 1),
          "thi": round(float(row.thi), 2),
          "coverage_hours": row.coverage_hours,
      }
      for row in daily.itertuples(index=False)
  ]


def _load_or_fetch(
    cache_name: str,
    dataset_id: str,
    params: dict[str, str],
    max_age_hours: int,
    parser,
) -> dict[str, Any]:
  cache = _read_cache(cache_name, max_age_hours)
  cached_payload = cache.get("payload") if cache else None
  has_cached_payload = cached_payload not in (None, [], {})
  if cache and not cache["stale"] and has_cached_payload:
    return {
        "data": cached_payload,
        "source": "local_cache",
        "stale": False,
        "warning": None,
    }

  key = _api_key()
  if not key:
    if cache and has_cached_payload:
      return {
          "data": cached_payload,
          "source": "local_cache",
          "stale": True,
          "warning": "未設定 CWA_API_KEY，使用過期快取；資料可能非最新。",
      }
    return {
        "data": None,
        "source": None,
        "stale": True,
        "warning": "未設定 CWA_API_KEY，且沒有可用本地快取。",
    }

  try:
    payload = _fetch_json(dataset_id, {"Authorization": key, **params})
  except (requests.RequestException, ValueError) as error:
    safe_error = _safe_error_message(error)
    if cache and has_cached_payload:
      return {
          "data": cached_payload,
          "source": "local_cache",
          "stale": True,
          "warning": f"CWA 連線失敗，已退回本地快取：{safe_error}",
      }
    return {
        "data": None,
        "source": None,
        "stale": True,
        "warning": f"CWA 連線失敗且無快取：{safe_error}",
    }

  parsed = parser(payload)
  _write_cache(cache_name, parsed)
  return {
      "data": parsed,
      "source": "cwa_open_data",
      "stale": False,
      "warning": None,
  }


def get_weather_bundle() -> dict[str, Any]:
  observation = _load_or_fetch(
      "cwa_station_c0ac70",
      "O-A0001-001",
      {"StationId": CWA_API_STATION_ID},
      1,
      _station_observation,
  )
  station = observation["data"] if isinstance(observation["data"], dict) else {}
  location = os.getenv("CWA_FORECAST_LOCATION") or station.get("county")
  forecast = (
      _load_or_fetch(
          "cwa_forecast_f_d0047_091_v2",
          CWA_FORECAST_DATASET,
          {"LocationName": location},
          6,
          lambda payload: _forecast_rows(payload, location),
      )
      if location
      else {
          "data": None,
          "source": None,
          "stale": True,
          "warning": (
              "無法由 C0AC7 觀測取得鄉鎮，請設定 CWA_FORECAST_LOCATION 指定 CWA 預報鄉鎮。"
          ),
      }
  )
  return {
      "station_id": CWA_STATION_ID,
      "station_url": CWA_STATION_URL,
      "api_key_configured": bool(_api_key()),
      "observation": observation,
      "forecast": forecast,
  }
