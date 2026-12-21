import math

import pandas as pd
import pytest

from solar_finance import compare_costs, tariff_rates_from_cents
from solar_model import Battery


def year_data(year=2025):
    start = pd.Timestamp(year=year, month=1, day=1, tz="Europe/Amsterdam").tz_convert("UTC")
    end = pd.Timestamp(year=year + 1, month=1, day=1, tz="Europe/Amsterdam").tz_convert("UTC")
    index = pd.date_range(start, end, freq="h", inclusive="left")
    return pd.DataFrame({"consumption_kwh": 1.0, "generation_kwh": 0.0}, index=index)


def test_cents_components_are_converted_and_summed():
    purchase, export = tariff_rates_from_cents(20, 7, [3, 7], [1, 2])
    assert purchase == pytest.approx(.30)
    assert export == pytest.approx(.04)
    negative_export = tariff_rates_from_cents(30, 2, export_fees=[5])[1]
    assert negative_export == pytest.approx(-.03)
    annual, investment = compare_costs(
        year_data(), Battery(), 2025, "Europe/Amsterdam",
        purchase, export, 1000, 100, 10,
    )
    assert annual.loc["No solar", "annual_total_cost"] == pytest.approx(8760 * .30)


@pytest.mark.parametrize("price,credit,extras,fees", [
    (-1, 1, [], []), (1, float("nan"), [], []), (1, 1, [-1], []),
    (1, 1, [], [-1]), (1, 1, "2", []), (1, 1, [], [True]),
])
def test_invalid_tariff_components(price, credit, extras, fees):
    with pytest.raises(ValueError):
        tariff_rates_from_cents(price, credit, extras, fees)


def test_costs_use_incremental_battery_and_fixed_fees():
    data = year_data()
    data.iloc[0, data.columns.get_loc("generation_kwh")] = 3
    annual, investment = compare_costs(
        data, Battery(1, 5, 5, 1), 2025, "Europe/Amsterdam",
        0.30, 0.05, 1000, 100, 10, fixed_grid_cost=50,
        solar_annual_cost=10, battery_annual_cost=2,
    )
    assert annual.loc["No solar", "annual_total_cost"] == pytest.approx(8760 * .3 + 50)
    assert annual.loc["Solar only", "grid_export_kwh"] == 2
    assert annual.loc["Solar + battery", "grid_export_kwh"] == 1
    assert annual.loc["Solar + battery", "grid_import_kwh"] == 8758
    assert investment.loc["Battery vs solar only", "annual_saving"] == pytest.approx(-1.75)
    assert math.isnan(investment.loc["Battery vs solar only", "simple_payback_years"])
    assert investment.loc["Battery vs solar only", "total_net_savings_over_horizon"] == pytest.approx(-117.5)
    assert investment.loc["Battery vs solar only", "simple_roi_pct_over_horizon"] == pytest.approx(-117.5)


def test_positive_savings_payback_and_negative_export_rate():
    data = year_data()
    data.iloc[0, data.columns.get_loc("generation_kwh")] = 3
    annual, investment = compare_costs(
        data, Battery(1, 5, 5, 1), 2025, "Europe/Amsterdam",
        .3, -.05, 0, 100, 10,
    )
    saving = investment.loc["Battery vs solar only", "annual_saving"]
    assert saving == pytest.approx(.35)
    assert investment.loc["Battery vs solar only", "simple_payback_years"] == pytest.approx(100 / .35)
    assert math.isnan(investment.loc["Solar vs no solar", "simple_roi_pct_over_horizon"])


def test_complete_leap_year_and_missing_hour():
    data = year_data(2024)
    assert len(data) == 8784
    compare_costs(data, Battery(), 2024, "Europe/Amsterdam", .3, .05, 100, 100, 10)
    with pytest.raises(ValueError, match="complete"):
        compare_costs(data.iloc[:-1], Battery(), 2024, "Europe/Amsterdam", .3, .05, 100, 100, 10)


@pytest.mark.parametrize("changes", [
    {"import_rate": -1}, {"export_rate": float("nan")}, {"solar_cost": -1},
    {"battery_cost": -1}, {"horizon_years": 0}, {"horizon_years": 2.5},
    {"battery_annual_cost": -1}, {"year": 2025.0},
])
def test_invalid_financial_inputs(changes):
    args = dict(hourly=year_data(), battery=Battery(), year=2025, timezone="Europe/Amsterdam",
                import_rate=.3, export_rate=.05, solar_cost=100, battery_cost=100,
                horizon_years=10)
    args.update(changes)
    with pytest.raises(ValueError):
        compare_costs(**args)
