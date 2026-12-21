"""Historical day-ahead price backtest; this is not a battery controller."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import json
import math
from urllib.error import URLError
from urllib.request import urlopen

import numpy as np
import pandas as pd
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import lil_matrix

from solar_model import Battery, simulate


API_ROOT = "https://indyjonesnl.github.io/frank-energie-price-history/api/v1/data"
ZONE = "Europe/Amsterdam"


def _download_day(day):
    url = f"{API_ROOT}/{day.year:04d}/{day.month:02d}/{day.day:02d}.json"
    try:
        with urlopen(url, timeout=30) as response:
            data = json.load(response)
        return data["data"]["marketPricesElectricity"]
    except (URLError, OSError, ValueError, KeyError) as exc:
        raise RuntimeError(f"Unable to load electricity prices for {day} from {url}: {exc}") from exc


def fetch_prices(start_day, end_day, import_adjustment_cents=0, export_adjustment_cents=0):
    """Fetch complete Amsterdam calendar days; endpoints are inclusive."""
    for label, value in (("import adjustment", import_adjustment_cents),
                         ("export adjustment", export_adjustment_cents)):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError(f"{label} must be a finite number of cents per kWh.")
    if not isinstance(start_day, date) or not isinstance(end_day, date) or start_day > end_day:
        raise ValueError("Provide valid start and end dates in chronological order.")
    days = [start_day + timedelta(days=i) for i in range((end_day - start_day).days + 1)]
    with ThreadPoolExecutor(max_workers=8) as executor:
        responses = list(executor.map(_download_day, days))
    records = []
    for day, entries in zip(days, responses):
        if not isinstance(entries, list):
            raise ValueError(f"Price response for {day} is not a list.")
        expected_start = pd.Timestamp(day, tz=ZONE).tz_convert("UTC")
        expected_end = pd.Timestamp(day + timedelta(days=1), tz=ZONE).tz_convert("UTC")
        day_records = []
        for item in entries:
            try:
                start = pd.Timestamp(item["from"])
                end = pd.Timestamp(item["till"])
                if pd.isna(start) or pd.isna(end) or start.tzinfo is None or end.tzinfo is None:
                    raise ValueError("timestamps must have UTC offsets")
                start, end = start.tz_convert("UTC"), end.tz_convert("UTC")
                if end - start != pd.Timedelta(hours=1) or start != start.floor("h"):
                    raise ValueError("expected hourly, UTC-aligned prices")
                values = [float(item[k]) for k in ("marketPrice", "marketPriceTax",
                                                    "sourcingMarkupPrice", "energyTaxPrice")]
                if not all(math.isfinite(value) for value in values):
                    raise ValueError("non-finite price")
                day_records.append((start, sum(values) + import_adjustment_cents / 100,
                                    values[0] + export_adjustment_cents / 100))
            except (KeyError, TypeError, ValueError, OverflowError) as exc:
                raise ValueError(f"Invalid price record for {day}: {exc}") from exc
        expected = pd.date_range(expected_start, expected_end, freq="h", inclusive="left")
        actual = pd.DatetimeIndex([r[0] for r in day_records])
        if not actual.equals(expected):
            raise ValueError(f"Price data for {day} is incomplete, duplicated, unordered, or not hourly.")
        records.extend(day_records)
    return pd.DataFrame(records, columns=["timestamp", "import_eur_per_kwh", "export_eur_per_kwh"]).set_index("timestamp")


def _optimize_day(day, battery, initial, terminal=None):
    """Minimize energy cost for one local day with strict solar priority."""
    n = len(day)
    load = day["consumption_kwh"].to_numpy(dtype=float)
    solar = day["generation_kwh"].to_numpy(dtype=float)
    buy = day["import_eur_per_kwh"].to_numpy(dtype=float)
    sell = day["export_eur_per_kwh"].to_numpy(dtype=float)
    if n == 0 or not np.isfinite(np.r_[load, solar, buy, sell]).all() or (load < 0).any() or (solar < 0).any():
        raise ValueError("Demand, solar and prices must be finite, and energy must be non-negative.")
    surplus = np.maximum(solar - load, 0)
    deficit = np.maximum(load - solar, 0)
    max_solar_charge = np.minimum(surplus, battery.charge_kw)
    eta = math.sqrt(battery.round_trip_efficiency)

    # Six variables per hour: solar charge, grid charge, discharge, SOC, mode, full.
    size = 6 * n
    c = np.zeros(size)
    lb = np.zeros(size)
    ub = np.zeros(size)
    integrality = np.zeros(size, dtype=int)
    matrix = lil_matrix((5 * n + (terminal is not None), size))
    lower = np.full(matrix.shape[0], -np.inf)
    upper = np.full(matrix.shape[0], np.inf)
    for t in range(n):
        s, g, d, state, mode, full = range(6 * t, 6 * t + 6)
        c[s], c[g], c[d] = -sell[t], buy[t], -buy[t]
        ub[s] = max_solar_charge[t]
        ub[g] = 0 if surplus[t] > 0 else battery.charge_kw
        ub[d] = min(deficit[t], battery.discharge_kw)
        ub[state], ub[mode], ub[full] = battery.capacity_kwh, 1, 1
        integrality[mode] = integrality[full] = 1
        row = 5 * t
        matrix[row, state] = 1
        matrix[row, s] = matrix[row, g] = -eta
        matrix[row, d] = 1 / eta
        if t:
            matrix[row, 6 * (t - 1) + 3] = -1
            lower[row] = upper[row] = 0
        else:
            lower[row] = upper[row] = initial
        matrix[row + 1, s] = matrix[row + 1, g] = 1
        upper[row + 1] = battery.charge_kw
        matrix[row + 2, d] = 1
        matrix[row + 2, mode] = -battery.discharge_kw
        upper[row + 2] = 0
        matrix[row + 3, g] = 1
        matrix[row + 3, mode] = battery.charge_kw
        upper[row + 3] = battery.charge_kw
        if surplus[t] > 0:
            # Either all available solar is charged or the battery becomes full.
            matrix[row + 4, s] = 1
            matrix[row + 4, full] = max_solar_charge[t]
            lower[row + 4] = max_solar_charge[t]
            # Extra implication is encoded separately below.
    rows = 5 * n + (terminal is not None)
    full_rows = lil_matrix((n, size))
    for t in range(n):
        if surplus[t] > 0:
            full_rows[t, 6 * t + 3] = 1
            full_rows[t, 6 * t + 5] = -battery.capacity_kwh
    if terminal is not None:
        matrix[rows - 1, 6 * (n - 1) + 3] = 1
        lower[rows - 1] = upper[rows - 1] = terminal
    from scipy.sparse import vstack
    matrix = vstack([matrix, full_rows], format="csr")
    lower = np.r_[lower, np.zeros(n)]
    upper = np.r_[upper, np.full(n, np.inf)]
    solution = milp(c, integrality=integrality, bounds=Bounds(lb, ub),
                    constraints=LinearConstraint(matrix, lower, upper),
                    options={"mip_rel_gap": 1e-9})
    if not solution.success:
        raise RuntimeError(f"Battery optimization failed for {day.index[0]}: {solution.message}")
    values = solution.x.reshape(n, 6)
    solar_charge, grid_charge, discharge, state = (np.maximum(values[:, i], 0) for i in range(4))
    return pd.DataFrame({
        "consumption_kwh": load, "generation_kwh": solar,
        "direct_solar_kwh": np.minimum(load, solar),
        "solar_charge_kwh": solar_charge, "grid_charge_kwh": grid_charge,
        "battery_discharge_kwh": discharge,
        "battery_loss_kwh": (solar_charge + grid_charge) * (1 - eta) + discharge * (1 / eta - 1),
        "grid_import_kwh": deficit - discharge + grid_charge,
        "grid_export_kwh": surplus - solar_charge,
        "battery_state_kwh": state,
    }, index=day.index)


def compare_dynamic(hourly, prices, start_day, end_day, batteries):
    """Compare actual historical costs against daily perfect-forecast optimization."""
    start = pd.Timestamp(start_day, tz=ZONE).tz_convert("UTC")
    end = pd.Timestamp(end_day + timedelta(days=1), tz=ZONE).tz_convert("UTC")
    expected = pd.date_range(start, end, freq="h", inclusive="left")
    data = hourly.reindex(expected)
    price = prices.reindex(expected)
    if data[["consumption_kwh", "generation_kwh"]].isna().any().any():
        raise ValueError("Consumption and solar must cover every hour in the selected date range.")
    if price[["import_eur_per_kwh", "export_eur_per_kwh"]].isna().any().any():
        raise ValueError("Price data must cover every hour in the selected date range.")
    data = data.join(price)
    results = {
        "No solar or battery": simulate(data, use_solar=False),
        "Solar only": simulate(data),
    }
    for name, battery in batteries.items():
        if not isinstance(battery, Battery) or battery.initial_kwh != 0:
            raise ValueError("Dynamic comparisons require Battery settings with zero initial charge.")
        state = 0.0
        groups = list(data.groupby(data.index.tz_convert(ZONE).date, sort=True))
        outputs = []
        for i, (_, group) in enumerate(groups):
            output = _optimize_day(group, battery, state, terminal=0 if i == len(groups) - 1 else None)
            state = float(output["battery_state_kwh"].iloc[-1])
            outputs.append(output)
        results[name] = pd.concat(outputs)
    summary = {}
    for name, flow in results.items():
        bill = (flow["grid_import_kwh"] * data["import_eur_per_kwh"]
                - flow["grid_export_kwh"] * data["export_eur_per_kwh"])
        summary[name] = {
            "grid_import_kwh": flow["grid_import_kwh"].sum(),
            "grid_export_kwh": flow["grid_export_kwh"].sum(),
            "solar_charge_kwh": flow["solar_charge_kwh"].sum() if "solar_charge_kwh" in flow else 0,
            "grid_charge_kwh": flow["grid_charge_kwh"].sum() if "grid_charge_kwh" in flow else 0,
            "battery_delivered_kwh": flow["battery_discharge_kwh"].sum(),
            "battery_loss_kwh": flow["battery_loss_kwh"].sum() if "battery_loss_kwh" in flow else 0,
            "electricity_bill_eur": bill.sum(),
        }
    table = pd.DataFrame.from_dict(summary, orient="index")
    table["saving_vs_no_solar_eur"] = table.loc["No solar or battery", "electricity_bill_eur"] - table["electricity_bill_eur"]
    table["saving_vs_solar_only_eur"] = table.loc["Solar only", "electricity_bill_eur"] - table["electricity_bill_eur"]
    return table, results
