"""Read private site coordinates without storing them in the notebook."""

import json
import os
from pathlib import Path


def site_coordinates():
    path = Path("private") / "settings.json"
    settings = {}
    if path.exists():
        with path.open(encoding="utf-8") as file:
            settings = json.load(file)
        if not isinstance(settings, dict):
            raise ValueError(f"{path} must contain a JSON object.")

    env_latitude = os.environ.get("SOLAR_LATITUDE")
    env_longitude = os.environ.get("SOLAR_LONGITUDE")
    if (env_latitude is None) != (env_longitude is None):
        raise ValueError("Set both SOLAR_LATITUDE and SOLAR_LONGITUDE, or neither.")
    if env_latitude is not None:
        latitude, longitude = env_latitude, env_longitude
    else:
        latitude, longitude = settings.get("latitude"), settings.get("longitude")
    if latitude is None or longitude is None:
        raise ValueError(
            "Set latitude and longitude in private/settings.json, or set both "
            "SOLAR_LATITUDE and SOLAR_LONGITUDE environment variables."
        )
    try:
        return float(latitude), float(longitude)
    except (TypeError, ValueError) as exc:
        raise ValueError("Site latitude and longitude must be decimal numbers.") from exc
