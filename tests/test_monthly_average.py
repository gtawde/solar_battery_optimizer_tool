import numpy as np
import pandas as pd
import pytest

from solar_model import Battery, average_calendar_months, representative_year_summary, simulate


def test_complete_months_averaged_partial_excluded_and_data_quality():
    index = pd.date_range("2025-01-01", "2026-03-16", freq="h", tz="Europe/Amsterdam",
                          inclusive="left").tz_convert("UTC")
    local = index.tz_convert("Europe/Amsterdam")
    load = np.where(local.year == 2025, 1.0, 3.0)
    data = pd.DataFrame({"consumption_kwh": load, "generation_kwh": 0.0,
                         "consumption_estimated": False, "generation_estimated": False},
                        index=index)
    data.iloc[0, data.columns.get_loc("consumption_estimated")] = True
    result, excluded = average_calendar_months(simulate(data), data)
    assert result.loc[1, "consumption_kwh"] == pytest.approx((744 + 744 * 3) / 2)
    assert result.loc[1, "complete_months"] == 2
    assert result.loc[1, "years"] == "2025, 2026"
    assert result.loc[1, "consumption_interpolated_pct"] == pytest.approx(100 / (744 * 2))
    assert result.loc[3, "complete_months"] == 1
    assert result.loc[3, "years"] == "2025"
    assert "2026-03" in excluded
    assert len(result) == 12


def test_dst_and_leap_month_correctly_counted():
    start = pd.Timestamp("2024-02-01", tz="Europe/Amsterdam").tz_convert("UTC")
    end = pd.Timestamp("2024-04-01", tz="Europe/Amsterdam").tz_convert("UTC")
    index = pd.date_range(start, end, freq="h", inclusive="left")
    data = pd.DataFrame({"consumption_kwh": 1.0, "generation_kwh": 0.0,
                         "consumption_estimated": False, "generation_estimated": False},
                        index=index)
    result, excluded = average_calendar_months(simulate(data), data)
    assert result.loc[2, "consumption_kwh"] == 29 * 24
    assert result.loc[3, "consumption_kwh"] == 31 * 24 - 1
    assert excluded == []
    assert np.isnan(result.loc[1, "consumption_kwh"])


def test_battery_monthly_priority_and_surplus():
    index = pd.date_range("2025-12-01", "2026-01-01", freq="h",
                          tz="Europe/Amsterdam", inclusive="left").tz_convert("UTC")
    data = pd.DataFrame({"consumption_kwh": 1., "generation_kwh": 0.,
                         "consumption_estimated": False, "generation_estimated": False},
                        index=index)
    data.iloc[0, data.columns.get_loc("generation_kwh")] = 2.
    result, _ = average_calendar_months(simulate(data, Battery(1, 5, 5, 1)), data)
    assert result.loc[12, "battery_charge_kwh"] == 1
    assert result.loc[12, "battery_discharge_kwh"] == 1
    assert result.loc[12, "grid_import_kwh"] == len(index) - 2
    data.iloc[0, data.columns.get_loc("generation_kwh")] = .5
    result, _ = average_calendar_months(simulate(data, Battery(1, 5, 5, 1)), data)
    assert result.loc[12, "battery_charge_kwh"] == 0
    assert result.loc[12, "battery_discharge_kwh"] == 0
    assert result.loc[12, "grid_import_kwh"] == len(index) - .5


def test_scenario_representative_year_sums_monthly_averages():
    index = pd.date_range("2025-01-01", "2027-01-01", freq="h",
                          tz="Europe/Amsterdam", inclusive="left").tz_convert("UTC")
    local = index.tz_convert("Europe/Amsterdam")
    data = pd.DataFrame({
        "consumption_kwh": np.where(local.year == 2025, 1., 3.),
        "generation_kwh": np.where(local.hour == 12, 4., 0.),
        "consumption_estimated": False, "generation_estimated": False,
    }, index=index)
    data = data.loc[data.index < pd.Timestamp("2026-11-15", tz="Europe/Amsterdam").tz_convert("UTC")]
    flows = simulate(data, Battery(2, 5, 5, 1))
    monthly, excluded = average_calendar_months(flows, data)
    summary = representative_year_summary(monthly)
    assert excluded == ["2026-11"]
    assert monthly.loc[1, "consumption_kwh"] == pytest.approx((744 + 3 * 744) / 2)
    assert monthly.loc[11, "complete_months"] == 1
    assert monthly.loc[12, "complete_months"] == 1
    for column in ["consumption_kwh", "generation_kwh", "battery_discharge_kwh", "grid_import_kwh"]:
        assert summary[column] == pytest.approx(monthly[column].sum())
    assert summary["self_sufficiency_pct"] == pytest.approx(
        100 * (summary["consumption_kwh"] - summary["grid_import_kwh"]) / summary["consumption_kwh"]
    )
    assert "initial_battery_kwh" not in summary


def test_representative_year_missing_month_does_not_report_partial_total():
    index = pd.date_range("2025-01-01", "2025-03-01", freq="h",
                          tz="Europe/Amsterdam", inclusive="left").tz_convert("UTC")
    data = pd.DataFrame({"consumption_kwh": 1., "generation_kwh": 0.,
                         "consumption_estimated": False, "generation_estimated": False}, index=index)
    monthly, _ = average_calendar_months(simulate(data), data)
    assert representative_year_summary(monthly).isna().all()


def test_representative_year_zero_denominator_is_undefined():
    index = pd.date_range("2025-01-01", "2026-01-01", freq="h",
                          tz="Europe/Amsterdam", inclusive="left").tz_convert("UTC")
    data = pd.DataFrame({"consumption_kwh": 0., "generation_kwh": 0.,
                         "consumption_estimated": False, "generation_estimated": False}, index=index)
    monthly, _ = average_calendar_months(simulate(data), data)
    summary = representative_year_summary(monthly)
    assert summary["consumption_kwh"] == 0
    assert np.isnan(summary["self_sufficiency_pct"])
    assert np.isnan(summary["self_consumption_pct"])
