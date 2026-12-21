"""Generate estimated hourly panel production from the PDF's monthly totals."""

import argparse
from pathlib import Path

import numpy as np
import pandas as pd


# Rounded kWh for ten south-facing, vertical 450 Wp panels in zonnepanelen-2.pdf.
WALL_MONTHLY_KWH = (172, 226, 337, 366, 326, 296, 303, 320, 330, 286, 190, 148)
REFERENCE_PANELS = 10
LOCAL_TIMEZONE = "Europe/Amsterdam"


def load_horizon(path):
    """Load an opaque obstruction horizon: clockwise azimuth and elevation, in degrees."""
    data = pd.read_csv(path)
    if not {"azimuth_deg", "elevation_deg"}.issubset(data.columns):
        raise ValueError("Horizon CSV must contain azimuth_deg and elevation_deg columns.")
    if len(data) < 2:
        raise ValueError("Horizon CSV must contain at least two distinct azimuths.")
    try:
        azimuth = pd.to_numeric(data["azimuth_deg"], errors="raise").to_numpy(dtype=float)
        elevation = pd.to_numeric(data["elevation_deg"], errors="raise").to_numpy(dtype=float)
    except (ValueError, TypeError) as exc:
        raise ValueError(f"Invalid horizon values: {exc}") from exc
    if (not np.isfinite(azimuth).all() or not np.isfinite(elevation).all()
            or (azimuth < 0).any() or (azimuth >= 360).any()
            or (elevation < 0).any() or (elevation > 90).any()):
        raise ValueError("Horizon azimuths must be in [0, 360) and elevations in [0, 90] degrees.")
    if len(np.unique(azimuth)) != len(azimuth):
        raise ValueError("Horizon azimuths must be unique.")
    order = np.argsort(azimuth)
    return azimuth[order], elevation[order]


def sun_direction(samples, latitude, longitude):
    """Approximate solar direction as east, north, and up components."""
    latitude = np.radians(latitude)
    fractional_hour = samples.hour.to_numpy() + samples.minute.to_numpy() / 60 + samples.second.to_numpy() / 3600
    days = np.where(samples.is_leap_year, 366, 365)
    gamma = 2 * np.pi / days * (samples.day_of_year.to_numpy() - 1 + (fractional_hour - 12) / 24)
    declination = (
        0.006918 - 0.399912 * np.cos(gamma) + 0.070257 * np.sin(gamma)
        - 0.006758 * np.cos(2 * gamma) + 0.000907 * np.sin(2 * gamma)
        - 0.002697 * np.cos(3 * gamma) + 0.00148 * np.sin(3 * gamma)
    )
    equation_minutes = 229.18 * (
        0.000075 + 0.001868 * np.cos(gamma) - 0.032077 * np.sin(gamma)
        - 0.014615 * np.cos(2 * gamma) - 0.040849 * np.sin(2 * gamma)
    )
    hour_angle = np.radians((fractional_hour * 60 + equation_minutes + 4 * longitude) / 4 - 180)
    altitude = (np.sin(latitude) * np.sin(declination)
                + np.cos(latitude) * np.cos(declination) * np.cos(hour_angle))
    north = (np.cos(latitude) * np.sin(declination)
             - np.sin(latitude) * np.cos(declination) * np.cos(hour_angle))
    east = -np.cos(declination) * np.sin(hour_angle)
    return east, north, altitude


def daylight_weights(hour_starts, latitude, longitude, horizon=None):
    """Approximate daylight and south-facing incidence at 5-minute midpoints."""
    if not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
        raise ValueError("Latitude must be within [-90, 90] and longitude within [-180, 180].")
    weights = np.zeros(len(hour_starts))
    for minute in range(2, 60, 5):
        samples = hour_starts + pd.Timedelta(minutes=minute, seconds=30)
        east, north, altitude = sun_direction(samples, latitude, longitude)
        south = -north
        if horizon is not None:
            azimuths, elevations = horizon
            azimuth = np.degrees(np.arctan2(east, north)) % 360
            obstruction = np.interp(azimuth, azimuths, elevations, period=360)
            sun_elevation = np.degrees(np.arcsin(np.clip(altitude, -1, 1)))
            south = np.where(sun_elevation > obstruction, south, 0)
        # A diffuse component permits production when sun is up behind the wall.
        weights += np.where(altitude > 0, np.maximum(south, 0) + 0.3 * altitude, 0)
    return weights / 12


def generate_profile(start_year=2025, end_year=2026, latitude=None, longitude=None,
                     horizon=None):
    """Return per-panel W; horizon losses are applied after baseline normalization."""
    if latitude is None or longitude is None:
        raise ValueError("Latitude and longitude are required.")
    if start_year > end_year:
        raise ValueError("The start year must not be later than the end year.")
    start = pd.Timestamp(year=start_year, month=1, day=1, tz=LOCAL_TIMEZONE).tz_convert("UTC")
    end = pd.Timestamp(year=end_year + 1, month=1, day=1, tz=LOCAL_TIMEZONE).tz_convert("UTC")
    hours = pd.date_range(start, end, freq="h", inclusive="left")
    baseline_weights = daylight_weights(hours, latitude, longitude)
    weights = (baseline_weights if horizon is None
               else daylight_weights(hours, latitude, longitude, horizon))
    local = hours.tz_convert(LOCAL_TIMEZONE)
    periods = local.strftime("%Y-%m")
    monthly_targets = np.asarray(WALL_MONTHLY_KWH)[local.month.to_numpy() - 1] / REFERENCE_PANELS
    monthly_weight = pd.Series(baseline_weights).groupby(periods).transform("sum").to_numpy()
    if (monthly_weight <= 0).any():
        raise ValueError("A month has no modeled daylight; choose a different location.")
    # kWh per panel divided by a monthly weight, converted to average watts.
    power = weights * monthly_targets / monthly_weight * 1000
    return pd.DataFrame({"timestamp": hours, "power": power})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--latitude", type=float, required=True, help="latitude in degrees")
    parser.add_argument("--longitude", type=float, required=True, help="longitude in degrees")
    parser.add_argument("--start-year", type=int, default=2025)
    parser.add_argument("--end-year", type=int, default=2026)
    parser.add_argument("--output", type=Path, default=Path("resources") / "solar-generation.csv")
    parser.add_argument("--horizon", type=Path, help="CSV of azimuth_deg,elevation_deg obstruction points")
    parser.add_argument("--unshaded-baseline-confirmed", action="store_true",
                        help="confirm PDF monthly figures are an unshaded baseline")
    args = parser.parse_args()
    if args.output.exists():
        parser.error(f"Output already exists: {args.output}. Choose a new output path.")
    if args.horizon and not args.unshaded_baseline_confirmed:
        parser.error("Shading requires --unshaded-baseline-confirmed; otherwise losses could be counted twice.")
    horizon = load_horizon(args.horizon) if args.horizon else None
    latitude = args.latitude
    longitude = args.longitude
    profile = generate_profile(args.start_year, args.end_year, latitude, longitude, horizon)
    profile.to_csv(args.output, index=False, float_format="%.8f")
    print(f"Wrote {len(profile):,} estimated hourly records to {args.output}")
    print(f"Location: {latitude}, {longitude}; one panel, W; local calendar: {LOCAL_TIMEZONE}")
    if horizon is not None:
        print("Shading is an approximate opaque horizon; diffuse light is unchanged.")


if __name__ == "__main__":
    main()
