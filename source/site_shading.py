"""Approximate wall, hedge and gutter shading for the described installation."""

import numpy as np
import pandas as pd

from generate_solar_profile import daylight_weights, generate_profile, sun_direction


def sunlit_panel_fractions(east, south, up, x, wall_length, panel_bottom,
                           panel_height, hedge_height, hedge_west, hedge_east,
                           panel_offset, gutter_projection):
    """Direct-sun fraction of vertical panel sample strips for one sun direction."""
    shape = np.broadcast_shapes(np.shape(east), np.shape(x))
    if up <= 0 or south <= 0:
        return np.ones(shape)
    slope = (hedge_east - hedge_west) / wall_length
    denominator = south - slope * east
    bottom = np.full(shape, panel_bottom, dtype=float)
    top = np.full(shape, panel_bottom + panel_height, dtype=float)
    if denominator > 0:
        distance = (hedge_west - panel_offset + slope * x) / denominator
        intersection = x + distance * east
        hits = (distance >= 0) & (intersection >= 0) & (intersection <= wall_length)
        shadow_height = hedge_height - distance * up
        bottom = np.where(hits, np.maximum(bottom, shadow_height), bottom)
    overhang = max(gutter_projection - panel_offset, 0)
    distance = overhang / south
    intersection = x + distance * east
    hits = (intersection >= 0) & (intersection <= wall_length)
    top = np.where(hits, np.minimum(top, panel_bottom + panel_height - distance * up), top)
    return np.clip((top - bottom) / panel_height, 0, 1)


def site_profiles(panels, start_year=2025, end_year=2026, latitude=None, longitude=None,
                  panel_width=1.3, panel_height=1.7, panel_bottom=0.25,
                  wall_length=37.7, hedge_height=1.0, hedge_west=3.0, hedge_east=7.0,
                  panel_offset=0.23, gutter_projection=0.40, string_count=1):
    """Per-panel W for unshaded, area-proportional and grouped-string cases."""
    if isinstance(panels, bool) or not isinstance(panels, int) or panels < 1:
        raise ValueError("Panel count must be a positive whole number.")
    if (isinstance(string_count, bool) or not isinstance(string_count, int)
            or not 1 <= string_count <= panels):
        raise ValueError("String count must be a whole number between 1 and the panel count.")
    if latitude is None or longitude is None:
        raise ValueError("Latitude and longitude are required.")
    numbers = (latitude, longitude, panel_width, panel_height, panel_bottom, wall_length,
               hedge_height, hedge_west, hedge_east, panel_offset, gutter_projection)
    if not all(np.isfinite(v) for v in numbers):
        raise ValueError("Site settings must be finite numbers.")
    if (panel_width <= 0 or panel_height <= 0 or wall_length <= 0 or panel_bottom < 0
            or hedge_height < 0 or panel_offset < 0 or gutter_projection < 0):
        raise ValueError("Panel and wall sizes must be positive; heights and offsets cannot be negative.")
    if panels * panel_width > wall_length + 1e-9:
        raise ValueError("The chosen panels do not fit in the configured wall length.")
    if min(hedge_west, hedge_east) <= panel_offset:
        raise ValueError("Hedge distances from the wall must exceed the panel-face offset.")

    baseline = generate_profile(start_year, end_year, latitude, longitude)
    hours = pd.DatetimeIndex(baseline["timestamp"])
    baseline_weight = daylight_weights(hours, latitude, longitude)
    optimizer_weight = np.zeros(len(hours))
    string_weight = np.zeros(len(hours))
    left = (wall_length - panels * panel_width) / 2
    panel_centres = left + (np.arange(panels) + 0.5) * panel_width
    strip_offsets = (np.arange(5) + 0.5) * panel_width / 5 - panel_width / 2
    x = panel_centres[:, None] + strip_offsets
    string_sizes = np.full(string_count, panels // string_count, dtype=int)
    string_sizes[:panels % string_count] += 1
    string_starts = np.r_[0, np.cumsum(string_sizes)[:-1]]

    for minute in range(2, 60, 5):
        east, north, up = sun_direction(hours + pd.Timedelta(minutes=minute, seconds=30),
                                        latitude, longitude)
        for i in np.flatnonzero((up > 0) & (-north > 0)):
            south = -north[i]
            fraction = sunlit_panel_fractions(
                east[i], south, up[i], x, wall_length, panel_bottom, panel_height,
                hedge_height, hedge_west, hedge_east, panel_offset, gutter_projection,
            ).mean(axis=1)
            direct = south
            optimizer_weight[i] += direct * fraction.mean()
            string_minima = np.minimum.reduceat(fraction, string_starts)
            string_weight[i] += direct * np.dot(string_minima, string_sizes) / panels
        diffuse = np.where(up > 0, 0.3 * up, 0)
        optimizer_weight += diffuse
        string_weight += diffuse

    optimizer_weight /= 12
    string_weight /= 12
    baseline_power = baseline["power"].to_numpy()
    optimizer_power = np.divide(baseline_power * optimizer_weight, baseline_weight,
                                out=np.zeros_like(baseline_power), where=baseline_weight > 0)
    string_power = np.divide(baseline_power * string_weight, baseline_weight,
                             out=np.zeros_like(baseline_power), where=baseline_weight > 0)
    return pd.DataFrame({"timestamp": hours, "unshaded_power": baseline_power,
                         "optimizers_power": optimizer_power, "string_power": string_power})
