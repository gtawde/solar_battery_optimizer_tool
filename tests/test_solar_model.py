import math

import numpy as np
import pandas as pd
import pytest

from solar_model import (
    Battery, align_and_fill, load_consumption, load_generation,
    monthly_summary, simulate, summarize,
)


def write_csv(tmp_path, name, rows):
    path = tmp_path / name
    pd.DataFrame(rows).to_csv(path, index=False)
    return path


def frame(load, solar):
    return pd.DataFrame(
        {"consumption_kwh": load, "generation_kwh": solar},
        index=pd.date_range("2025-01-01", periods=len(load), freq="h", tz="UTC"),
    )


def test_mixed_consumption_and_partial_hours(tmp_path):
    path = write_csv(tmp_path, "load.csv", {
        "time": ["2025-01-01T00:00:00Z", "2025-01-01T01:00:00Z",
                 "2025-01-01T01:30:00Z", "2025-01-01T02:00:00Z",
                 "2025-01-01T02:30:00Z", "2025-01-01T03:00:00Z",
                 "2025-01-01T03:30:00Z"],
        "power": [1000, 2000, 500, 3000, 1000, 3000, 4000],
    })
    result = load_consumption(path, "time", "power", max_sample_gap_seconds=1800)
    # 00:00 is an hourly average; 01:00 and 02:00 have half-hour samples.
    assert result.loc["2025-01-01T00:00Z"] == 1
    assert result.loc["2025-01-01T01:00Z"] == 1.25
    assert result.loc["2025-01-01T02:00Z"] == 2
    assert pd.Timestamp("2025-01-01T03:00Z") not in result.index
    assert result.attrs["partial_sample_hours"] == 1


def test_realistic_frequent_samples_are_time_weighted(tmp_path):
    path = write_csv(tmp_path, "load.csv", {
        "time": ["2025-01-01T00:00:00Z", "2025-01-01T00:15:00Z",
                 "2025-01-01T01:00:00Z", "2025-01-01T01:15:00Z"],
        "power": [1000, 3000, 500, 1000],
    })
    result = load_consumption(path, "time", "power", max_sample_gap_seconds=2700)
    assert result.iloc[0] == pytest.approx(2.5)
    assert len(result) == 1


def test_hourly_last_record_is_kept_and_gaps_are_interpolated(tmp_path):
    path = write_csv(tmp_path, "load.csv", {
        "time": ["2025-01-01T00:00Z", "2025-01-01T02:00Z"],
        "power": [1000, 3000],
    })
    load = load_consumption(path, "time", "power")
    solar = pd.Series([0., 0., 0.], index=pd.date_range(
        "2025-01-01", periods=3, freq="h", tz="UTC"))
    aligned, report = align_and_fill(load, solar)
    assert aligned["consumption_kwh"].tolist() == [1, 2, 3]
    assert aligned["consumption_estimated"].tolist() == [False, True, False]
    assert report["consumption_filled_hours"] == 1


def test_sample_intervals_cross_hour_boundaries(tmp_path):
    path = write_csv(tmp_path, "load.csv", {
        "time": ["2024-12-31T23:59:30Z", "2025-01-01T00:30:00Z",
                 "2025-01-01T01:00:30Z"],
        "power": [1000, 3000, 500],
    })
    result = load_consumption(path, "time", "power", max_sample_gap_seconds=2000)
    assert result.loc["2025-01-01T00:00Z"] == 2
    assert result.attrs["partial_sample_hours"] == 2


def test_generation_scaling_and_local_timestamp_conversion(tmp_path):
    path = write_csv(tmp_path, "solar.csv", {
        "time": ["2025-07-01 02:00:00", "2025-07-01 03:00:00"],
        "value": [500, 1000],
    })
    solar = load_generation(path, "time", "value", panels=4, reference_panels=2)
    assert solar.index[0] == pd.Timestamp("2025-07-01T00:00Z")
    assert solar.tolist() == [1, 2]


@pytest.mark.parametrize("timestamps", [
    ["2025-01-01T00:00Z", "2025-01-01T00:00Z"],
    ["2025-01-01T01:00Z", "2025-01-01T00:00Z"],
    ["2025-01-01T00:30Z", "2025-01-01T01:00Z"],
])
def test_invalid_generation_timestamps_fail(tmp_path, timestamps):
    path = write_csv(tmp_path, "solar.csv", {"timestamp": timestamps, "power": [1, 2]})
    with pytest.raises(ValueError):
        load_generation(path)


def test_interpolation_only_inside_overlap_and_gap_reporting():
    index = pd.date_range("2025-01-01", periods=6, freq="h", tz="UTC")
    consumption = pd.Series([1., 3., 5.], index=index[[0, 2, 4]])
    solar = pd.Series([2., 8.], index=index[[1, 4]])
    data, report = align_and_fill(consumption, solar)
    # Hours without coverage outside the intersection are not extrapolated.
    assert list(data.index) == list(index[1:5])
    assert data["consumption_kwh"].tolist() == [2, 3, 4, 5]
    assert data["generation_kwh"].tolist() == [2, 4, 6, 8]
    assert report["consumption_filled_hours"] == 2
    assert report["generation_filled_hours"] == 2
    assert report["generation_longest_gap_hours"] == 2
    assert report["consumption_complete_hours_outside_overlap"] == 1


def test_priority_limits_and_efficiency_conserve_energy():
    data = frame([1, 1, 4, 1], [4, 4, 0, 0])
    battery = Battery(capacity_kwh=3, charge_kw=2, discharge_kw=1,
                      round_trip_efficiency=0.81)
    flows = simulate(data, battery)
    assert flows["direct_solar_kwh"].tolist() == [1, 1, 0, 0]
    assert flows["battery_charge_kwh"].tolist() == pytest.approx([2, 4 / 3, 0, 0])
    assert flows["battery_discharge_kwh"].tolist() == [0, 0, 1, 1]
    assert flows["grid_import_kwh"].tolist() == [0, 0, 3, 0]
    assert flows["grid_export_kwh"].tolist() == pytest.approx([1, 5 / 3, 0, 0])
    assert flows["battery_state_kwh"].iloc[-1] == pytest.approx(3 - 2 / 0.9)
    assert np.allclose(flows["generation_kwh"], flows["direct_solar_kwh"] +
                       flows["battery_charge_kwh"] + flows["grid_export_kwh"])
    assert np.allclose(flows["consumption_kwh"], flows["direct_solar_kwh"] +
                       flows["battery_discharge_kwh"] + flows["grid_import_kwh"])
    assert flows["battery_state_kwh"].iloc[-1] == pytest.approx(
        battery.initial_kwh + flows["battery_charge_kwh"].sum()
        - flows["battery_discharge_kwh"].sum()
        - flows["charge_loss_kwh"].sum() - flows["discharge_loss_kwh"].sum()
    )


def test_scenario_comparison_and_undefined_ratios():
    data = frame([1, 1], [2, 0])
    baseline = simulate(data, use_solar=False)
    solar_only = simulate(data)
    with_battery = simulate(data, Battery(1, 5, 5, 1))
    assert baseline["grid_import_kwh"].sum() == 2
    assert solar_only["grid_import_kwh"].sum() == 1
    assert with_battery["grid_import_kwh"].sum() == 0
    assert with_battery["grid_export_kwh"].sum() == 0
    assert math.isnan(summarize(baseline)["self_consumption_pct"])
    empty_demand = summarize(simulate(frame([0], [1])))
    assert math.isnan(empty_demand["self_sufficiency_pct"])


def test_local_month_and_initial_state():
    data = pd.DataFrame(
        {"consumption_kwh": [0., 1.], "generation_kwh": [1., 0.]},
        index=pd.to_datetime(["2025-01-31T22:00Z", "2025-01-31T23:00Z"], utc=True),
    )
    battery = Battery(1, 5, 5, 1)
    monthly = monthly_summary(simulate(data, battery))
    assert list(monthly.index) == ["2025-01", "2025-02"]
    assert monthly.loc["2025-01", "final_battery_kwh"] == 1
    assert monthly.loc["2025-02", "initial_battery_kwh"] == 1
    assert monthly.loc["2025-02", "battery_discharge_kwh"] == 1


def test_initial_battery_energy_is_accounted_for():
    battery = Battery(2, 5, 5, 0.81, initial_kwh=2)
    flows = simulate(frame([1], [0]), battery)
    total = summarize(flows, battery.initial_kwh)
    assert total["grid_import_kwh"] == 0
    assert total["initial_battery_kwh"] == 2
    assert total["final_battery_kwh"] == pytest.approx(2 - 1 / 0.9)
    assert total["battery_loss_kwh"] == pytest.approx(1 / 0.9 - 1)


@pytest.mark.parametrize("settings", [
    {"capacity_kwh": -1}, {"round_trip_efficiency": 0},
    {"round_trip_efficiency": 1.1}, {"charge_kw": float("inf")},
    {"capacity_kwh": 1, "initial_kwh": 2},
])
def test_invalid_battery_settings(settings):
    with pytest.raises(ValueError):
        Battery(**settings)


def test_invalid_values_and_no_overlap(tmp_path):
    path = write_csv(tmp_path, "solar.csv", {
        "timestamp": ["2025-01-01T00:00Z"], "power": [-1],
    })
    with pytest.raises(ValueError, match="non-negative"):
        load_generation(path)
    with pytest.raises(ValueError, match="overlapping"):
        align_and_fill(
            pd.Series([1], index=pd.to_datetime(["2025-01-01T00:00Z"], utc=True)),
            pd.Series([1], index=pd.to_datetime(["2025-01-02T00:00Z"], utc=True)),
        )
