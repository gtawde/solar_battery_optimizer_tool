"""Simple flat-rate cost comparisons for a complete local calendar year."""

import math
from numbers import Real

import numpy as np
import pandas as pd

from solar_model import Battery, simulate, summarize


def _number(name, value, *, minimum=None):
    if isinstance(value, bool) or not isinstance(value, Real) or not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number.")
    if minimum is not None and value < minimum:
        raise ValueError(f"{name} must be at least {minimum}.")
    return float(value)


def tariff_rates_from_cents(import_price, export_credit, import_extras=(), export_fees=()):
    """Convert separately entered cents/kWh components to net currency/kWh."""
    import_price = _number("import_price_cents_per_kwh", import_price, minimum=0)
    export_credit = _number("export_credit_cents_per_kwh", export_credit)
    if not isinstance(import_extras, (list, tuple)) or not isinstance(export_fees, (list, tuple)):
        raise ValueError("Additional import components and export fees must be lists or tuples.")
    extras = [_number("import extra cents/kWh", value, minimum=0) for value in import_extras]
    fees = [_number("export fee cents/kWh", value, minimum=0) for value in export_fees]
    return (import_price + sum(extras)) / 100, (export_credit - sum(fees)) / 100


def compare_costs(
    hourly, battery, year, timezone, import_rate, export_rate,
    solar_cost, battery_cost, horizon_years,
    fixed_grid_cost=0, solar_annual_cost=0, battery_annual_cost=0,
):
    """Compare flat-rate annual energy costs and undiscounted simple returns.

    Installation costs are net upfront costs, and export_rate is the net
    credit per exported kWh (negative for a per-kWh export charge).
    """
    if isinstance(year, bool) or not isinstance(year, int):
        raise ValueError("year must be a calendar year, such as 2025.")
    if isinstance(horizon_years, bool) or not isinstance(horizon_years, int) or horizon_years < 1:
        raise ValueError("horizon_years must be a positive whole number.")
    import_rate = _number("import_rate", import_rate, minimum=0)
    export_rate = _number("export_rate", export_rate)
    solar_cost = _number("solar_cost", solar_cost, minimum=0)
    battery_cost = _number("battery_cost", battery_cost, minimum=0)
    fixed_grid_cost = _number("fixed_grid_cost", fixed_grid_cost, minimum=0)
    solar_annual_cost = _number("solar_annual_cost", solar_annual_cost, minimum=0)
    battery_annual_cost = _number("battery_annual_cost", battery_annual_cost, minimum=0)
    if not isinstance(hourly.index, pd.DatetimeIndex) or hourly.index.tz is None:
        raise ValueError("hourly must have a timezone-aware DatetimeIndex.")
    start = pd.Timestamp(year=year, month=1, day=1, tz=timezone).tz_convert("UTC")
    end = pd.Timestamp(year=year + 1, month=1, day=1, tz=timezone).tz_convert("UTC")
    expected = pd.date_range(start, end, freq="h", inclusive="left")
    year_data = hourly.loc[(hourly.index >= start) & (hourly.index < end)]
    if not year_data.index.equals(expected):
        raise ValueError(f"A complete, ordered local calendar year of hourly data is required for {year}.")

    flows = {
        "No solar": simulate(year_data, use_solar=False),
        "Solar only": simulate(year_data),
        "Solar + battery": simulate(year_data, battery),
    }
    results = {}
    for name, result in flows.items():
        energy = summarize(result, battery.initial_kwh if name == "Solar + battery" else 0)
        additional = (solar_annual_cost if name != "No solar" else 0)
        if name == "Solar + battery":
            additional += battery_annual_cost
        energy_cost = energy["grid_import_kwh"] * import_rate - energy["grid_export_kwh"] * export_rate
        results[name] = {
            "grid_import_kwh": energy["grid_import_kwh"],
            "grid_export_kwh": energy["grid_export_kwh"],
            "annual_grid_energy_cost": energy_cost,
            "annual_fixed_and_maintenance": fixed_grid_cost + additional,
            "annual_total_cost": energy_cost + fixed_grid_cost + additional,
        }
    annual = pd.DataFrame.from_dict(results, orient="index")
    annual["annual_saving_vs_no_solar"] = (
        annual.loc["No solar", "annual_total_cost"] - annual["annual_total_cost"]
    )
    investments = {}
    for name, cost, saving in (
        ("Solar vs no solar", solar_cost, annual.loc["Solar only", "annual_saving_vs_no_solar"]),
        ("Battery vs solar only", battery_cost,
         annual.loc["Solar only", "annual_total_cost"] - annual.loc["Solar + battery", "annual_total_cost"]),
        ("Solar + battery vs no solar", solar_cost + battery_cost,
         annual.loc["Solar + battery", "annual_saving_vs_no_solar"]),
    ):
        investments[name] = {
            "upfront_cost": cost,
            "annual_saving": saving,
            "simple_payback_years": cost / saving if saving > 0 else np.nan,
            "total_net_savings_over_horizon": saving * horizon_years - cost,
            "simple_roi_pct_over_horizon": (
                100 * (saving * horizon_years - cost) / cost if cost > 0 else np.nan
            ),
        }
    return annual, pd.DataFrame.from_dict(investments, orient="index")
