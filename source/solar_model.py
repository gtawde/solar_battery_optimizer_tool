"""Hourly solar and battery simulation for the accompanying notebook."""

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class Battery:
    capacity_kwh: float = 0.0
    charge_kw: float = 5.0
    discharge_kw: float = 5.0
    round_trip_efficiency: float = 0.9
    initial_kwh: float = 0.0

    def __post_init__(self):
        numbers = (
            self.capacity_kwh, self.charge_kw, self.discharge_kw,
            self.round_trip_efficiency, self.initial_kwh,
        )
        if not all(np.isfinite(value) for value in numbers):
            raise ValueError("Battery settings must be finite numbers.")
        if min(self.capacity_kwh, self.charge_kw, self.discharge_kw, self.initial_kwh) < 0:
            raise ValueError("Battery capacity, power limits and initial charge must be non-negative.")
        if not 0 < self.round_trip_efficiency <= 1:
            raise ValueError("Round-trip efficiency must be greater than 0 and at most 1.")
        if self.initial_kwh > self.capacity_kwh:
            raise ValueError("Initial battery charge cannot exceed its capacity.")


def _read_power(path, time_column, power_column, unit, naive_timezone):
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"Power CSV not found: {path}")
    frame = pd.read_csv(path)
    missing = {time_column, power_column} - set(frame.columns)
    if missing:
        raise ValueError(f"{path}: missing columns: {', '.join(sorted(missing))}")
    if frame.empty:
        raise ValueError(f"{path}: no data rows.")
    if unit not in ("W", "kW"):
        raise ValueError("Power unit must be 'W' or 'kW'.")
    try:
        # Parse independently so mixed UTC offsets around daylight saving remain valid.
        timestamps = []
        for value in frame[time_column]:
            stamp = pd.Timestamp(value)
            if pd.isna(stamp):
                raise ValueError("empty timestamp")
            if stamp.tzinfo is None:
                stamp = stamp.tz_localize(naive_timezone, ambiguous="raise", nonexistent="raise")
            timestamps.append(stamp.tz_convert("UTC"))
        index = pd.DatetimeIndex(timestamps)
        values = pd.to_numeric(frame[power_column], errors="raise").to_numpy(dtype=float)
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValueError(f"{path}: invalid timestamp or power: {exc}") from exc
    if not np.isfinite(values).all() or (values < 0).any():
        raise ValueError(f"{path}: power must contain finite, non-negative values.")
    if index.has_duplicates or not index.is_monotonic_increasing:
        raise ValueError(f"{path}: timestamps must be unique and strictly increasing.")
    return pd.Series(values / (1000.0 if unit == "W" else 1.0), index=index, name="power_kw")


def load_consumption(
    path, time_column="last_changed", power_column="state", unit="W",
    naive_timezone="Europe/Amsterdam", max_sample_gap_seconds=300,
):
    """Convert hourly averages and frequent instantaneous readings to full UTC hours.

    On-the-hour readings followed by a gap above the sample threshold are hourly
    averages. Shorter consecutive readings are held until the next sample.
    """
    power = _read_power(path, time_column, power_column, unit, naive_timezone)
    if not np.isfinite(max_sample_gap_seconds) or max_sample_gap_seconds <= 0:
        raise ValueError("The maximum sample gap must be a positive number of seconds.")
    if len(power) < 2:
        raise ValueError("Consumption data must contain at least two records.")
    times = power.index
    values = power.to_numpy()
    duration = (times[1:] - times[:-1]).total_seconds().to_numpy()
    hourly_sum = {}
    coverage = {}
    hourly_means = {}
    for i, seconds in enumerate(duration):
        start = times[i]
        if start == start.floor("h") and seconds > max_sample_gap_seconds:
            hourly_means[start] = values[i]
        elif seconds <= max_sample_gap_seconds:
            end = times[i + 1]
            cursor = start
            while cursor < end:
                hour = cursor.floor("h")
                stop = min(end, hour + pd.Timedelta(hours=1))
                part = (stop - cursor).total_seconds()
                hourly_sum[hour] = hourly_sum.get(hour, 0.0) + values[i] * part
                coverage[hour] = coverage.get(hour, 0.0) + part
                cursor = stop
    if times[-1] == times[-1].floor("h") and duration[-1] > max_sample_gap_seconds:
        hourly_means[times[-1]] = values[-1]
    complete = {
        hour: total / 3600.0
        for hour, total in hourly_sum.items()
        if abs(coverage[hour] - 3600.0) < 1e-5
    }
    complete.update(hourly_means)
    if not complete:
        raise ValueError("Consumption contains no complete hourly observations.")
    result = pd.Series(complete, dtype=float, name="consumption_kwh").sort_index()
    result.attrs["input_start"] = times[0]
    result.attrs["input_end"] = times[-1]
    result.attrs["partial_sample_hours"] = sum(
        0 < seconds < 3600 - 1e-5 and hour not in hourly_means
        for hour, seconds in coverage.items()
    )
    return result


def load_generation(
    path, time_column="timestamp", power_column="power", unit="W",
    naive_timezone="Europe/Amsterdam", reference_panels=1, panels=1,
):
    """Load hourly mean solar power, scaled from a reference panel count."""
    for name, value in (("reference_panels", reference_panels), ("panels", panels)):
        if not isinstance(value, int) or isinstance(value, bool) or value < (1 if name == "reference_panels" else 0):
            raise ValueError(f"{name} must be an integer {'greater than zero' if name == 'reference_panels' else 'at least zero'}.")
    power = _read_power(path, time_column, power_column, unit, naive_timezone)
    if not (power.index == power.index.floor("h")).all():
        raise ValueError("Solar timestamps must mark the start of UTC-aligned hourly averages.")
    result = power * (panels / reference_panels)
    result.name = "generation_kwh"
    result.attrs["input_start"] = power.index[0]
    result.attrs["input_end"] = power.index[-1] + pd.Timedelta(hours=1)
    return result


def align_and_fill(consumption, generation):
    """Align the common complete-hour period and interpolate internal gaps only."""
    if consumption.empty or generation.empty:
        raise ValueError("Both inputs must contain at least one complete hour.")
    start = max(consumption.index.min(), generation.index.min())
    end = min(consumption.index.max(), generation.index.max())
    if start > end:
        raise ValueError("Consumption and solar data have no overlapping complete hours.")
    hours = pd.date_range(start, end, freq="h")
    result = pd.DataFrame({
        "consumption_kwh": consumption.reindex(hours),
        "generation_kwh": generation.reindex(hours),
    })
    report = {
        "start_utc": start,
        "end_exclusive_utc": end + pd.Timedelta(hours=1),
        "hours": len(hours),
        "consumption_partial_sample_hours": consumption.attrs.get("partial_sample_hours", 0),
        "consumption_input_start_utc": consumption.attrs.get("input_start"),
        "consumption_input_end_utc": consumption.attrs.get("input_end"),
        "generation_input_start_utc": generation.attrs.get("input_start"),
        "generation_input_end_utc": generation.attrs.get("input_end"),
        "consumption_complete_hours_outside_overlap": int(((consumption.index < start) | (consumption.index > end)).sum()),
        "generation_complete_hours_outside_overlap": int(((generation.index < start) | (generation.index > end)).sum()),
    }
    for column, source in (
        ("consumption_kwh", consumption), ("generation_kwh", generation)
    ):
        missing = result[column].isna()
        result[column.replace("_kwh", "_estimated")] = missing
        report[column.replace("_kwh", "_filled_hours")] = int(missing.sum())
        groups = missing.ne(missing.shift()).cumsum()
        report[column.replace("_kwh", "_longest_gap_hours")] = (
            int(missing.groupby(groups).sum().max()) if missing.any() else 0
        )
        # Observations just outside the common period can bracket an edge gap.
        expanded = source.reindex(source.index.union(hours)).sort_index()
        result[column] = expanded.interpolate(method="linear", limit_area="inside").reindex(hours)
        if result[column].isna().any():
            raise ValueError(f"{column}: cannot interpolate at the edge of the overlap.")
    return result, report


def simulate(data, battery=Battery(), use_solar=True):
    """Return one row of AC energy flows and battery state per hour, in kWh."""
    if not {"consumption_kwh", "generation_kwh"}.issubset(data.columns):
        raise ValueError("Simulation data must contain consumption_kwh and generation_kwh.")
    demand = data["consumption_kwh"].to_numpy(dtype=float)
    generation = data["generation_kwh"].to_numpy(dtype=float)
    if not np.isfinite(demand).all() or not np.isfinite(generation).all() or (demand < 0).any() or (generation < 0).any():
        raise ValueError("Simulation energies must be finite and non-negative.")
    if not use_solar:
        generation = np.zeros_like(generation)
    efficiency = battery.round_trip_efficiency ** 0.5
    state = battery.initial_kwh
    rows = []
    for load, solar in zip(demand, generation):
        direct = min(load, solar)
        surplus = solar - direct
        deficit = load - direct
        charge = min(surplus, battery.charge_kw, (battery.capacity_kwh - state) / efficiency)
        state += charge * efficiency
        discharge = min(deficit, battery.discharge_kw, state * efficiency)
        state -= discharge / efficiency
        rows.append((load, solar, direct, charge, discharge, deficit - discharge,
                     surplus - charge, charge * (1 - efficiency),
                     discharge * (1 / efficiency - 1), state))
    columns = [
        "consumption_kwh", "generation_kwh", "direct_solar_kwh",
        "battery_charge_kwh", "battery_discharge_kwh", "grid_import_kwh",
        "grid_export_kwh", "charge_loss_kwh", "discharge_loss_kwh", "battery_state_kwh",
    ]
    return pd.DataFrame(rows, index=data.index, columns=columns)


def summarize(flows, initial_kwh=0.0):
    """Summarize flows; ratios are NaN where their denominator is zero."""
    totals = flows.drop(columns="battery_state_kwh").sum()
    demand = totals["consumption_kwh"]
    generation = totals["generation_kwh"]
    totals["battery_loss_kwh"] = totals["charge_loss_kwh"] + totals["discharge_loss_kwh"]
    totals["initial_battery_kwh"] = initial_kwh
    totals["final_battery_kwh"] = flows["battery_state_kwh"].iloc[-1] if len(flows) else initial_kwh
    totals["self_consumption_pct"] = (
        100 * (generation - totals["grid_export_kwh"]) / generation if generation else np.nan
    )
    totals["self_sufficiency_pct"] = (
        100 * (demand - totals["grid_import_kwh"]) / demand if demand else np.nan
    )
    return totals


def monthly_summary(flows, initial_kwh=0.0, timezone="Europe/Amsterdam"):
    """Summarize local calendar months while retaining battery state across months."""
    if flows.empty:
        raise ValueError("Cannot summarize an empty simulation.")
    local_month = flows.index.tz_convert(timezone).strftime("%Y-%m")
    summaries = {}
    start_state = initial_kwh
    for month, group in flows.groupby(local_month, sort=True):
        summaries[month] = summarize(group, start_state)
        start_state = group["battery_state_kwh"].iloc[-1]
    return pd.DataFrame.from_dict(summaries, orient="index").rename_axis("month")


def average_calendar_months(flows, hourly, initial_kwh=0.0, timezone="Europe/Amsterdam"):
    """Average full local calendar months; exclude partial months, not gap-filled hours."""
    if not flows.index.equals(hourly.index):
        raise ValueError("Simulation and input hours must have identical indexes.")
    if not {"consumption_estimated", "generation_estimated"}.issubset(hourly.columns):
        raise ValueError("Input hours must include consumption and generation estimate flags.")
    if not flows.index.is_unique or not flows.index.is_monotonic_increasing:
        raise ValueError("Simulation hours must be unique and ordered.")
    monthly = monthly_summary(flows, initial_kwh, timezone)
    local_periods = flows.index.tz_convert(timezone).strftime("%Y-%m")
    complete_months = []
    excluded = []
    for label in monthly.index:
        year, month = map(int, label.split("-"))
        start = pd.Timestamp(year=year, month=month, day=1, tz=timezone)
        end = start + pd.DateOffset(months=1)
        expected = pd.date_range(start.tz_convert("UTC"), end.tz_convert("UTC"),
                                 freq="h", inclusive="left")
        observed = flows.index[local_periods == label]
        if observed.equals(expected):
            complete_months.append(label)
        else:
            excluded.append(label)

    fields = list(monthly.columns)
    result = pd.DataFrame(index=pd.Index(range(1, 13), name="month"), columns=fields, dtype=float)
    result["complete_months"] = 0
    result["years"] = ""
    result["consumption_interpolated_pct"] = np.nan
    result["generation_interpolated_pct"] = np.nan
    for month in range(1, 13):
        labels = [label for label in complete_months if int(label[5:7]) == month]
        if not labels:
            continue
        result.loc[month, fields] = monthly.loc[labels].mean(axis=0)
        result.loc[month, "complete_months"] = len(labels)
        result.loc[month, "years"] = ", ".join(label[:4] for label in labels)
        selected = np.isin(local_periods, labels)
        result.loc[month, "consumption_interpolated_pct"] = 100 * hourly.loc[selected, "consumption_estimated"].mean()
        result.loc[month, "generation_interpolated_pct"] = 100 * hourly.loc[selected, "generation_estimated"].mean()
    return result, excluded


def representative_year_summary(monthly):
    """Sum monthly averages and derive ratios, without implying a continuous year."""
    energy_fields = [
        "consumption_kwh", "generation_kwh", "direct_solar_kwh",
        "battery_charge_kwh", "battery_discharge_kwh", "grid_import_kwh",
        "grid_export_kwh", "charge_loss_kwh", "discharge_loss_kwh", "battery_loss_kwh",
    ]
    required = set(energy_fields + ["complete_months"])
    if not required.issubset(monthly.columns) or not monthly.index.equals(pd.Index(range(1, 13), name="month")):
        raise ValueError("Expected twelve ordered calendar months with energy totals and sample counts.")
    if (monthly["complete_months"] <= 0).any() or monthly[energy_fields].isna().any().any():
        return pd.Series({name: np.nan for name in energy_fields + [
            "self_consumption_pct", "self_sufficiency_pct"
        ]}, dtype=float)
    totals = monthly[energy_fields].sum()
    demand = totals["consumption_kwh"]
    generation = totals["generation_kwh"]
    totals["self_consumption_pct"] = (
        100 * (generation - totals["grid_export_kwh"]) / generation if generation else np.nan
    )
    totals["self_sufficiency_pct"] = (
        100 * (demand - totals["grid_import_kwh"]) / demand if demand else np.nan
    )
    return totals
