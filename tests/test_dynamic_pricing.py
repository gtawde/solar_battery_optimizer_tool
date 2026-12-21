from datetime import date

import numpy as np
import pandas as pd
import pytest

import dynamic_pricing as dp
from solar_model import Battery


def frame(load, solar, buy, sell=None):
    n = len(load)
    return pd.DataFrame({
        "consumption_kwh": load, "generation_kwh": solar,
        "import_eur_per_kwh": buy, "export_eur_per_kwh": sell if sell is not None else [0.] * n,
    }, index=pd.date_range("2025-01-01", periods=n, freq="h", tz="UTC"))


def test_grid_charges_at_low_price_and_discharges_at_high_price():
    day = frame([0, 0, 1], [0, 0, 0], [.1, .2, .5])
    flow = dp._optimize_day(day, Battery(1, 1, 1, 1), 0, terminal=0)
    assert flow["grid_charge_kwh"].tolist() == pytest.approx([1, 0, 0])
    assert flow["battery_discharge_kwh"].tolist() == pytest.approx([0, 0, 1])
    assert flow["grid_export_kwh"].sum() == 0


def test_solar_priority_even_if_export_is_lucrative():
    day = frame([0, 0, 1], [2, 0, 0], [.2, .2, .3], [1, 0, 0])
    flow = dp._optimize_day(day, Battery(1, 1, 1, 1), 0, terminal=0)
    assert flow["solar_charge_kwh"].iloc[0] == pytest.approx(1)
    assert flow["grid_export_kwh"].iloc[0] == pytest.approx(1)
    assert flow["battery_discharge_kwh"].iloc[-1] == pytest.approx(1)


def test_reserve_space_for_solar_and_charge_limits():
    day = frame([0, 0, 2], [0, 1, 0], [.05, .1, .5])
    flow = dp._optimize_day(day, Battery(2, 1, 1, 1), 0, terminal=0)
    assert flow["solar_charge_kwh"].iloc[1] == pytest.approx(1)
    assert flow["battery_discharge_kwh"].iloc[2] == pytest.approx(1)
    assert (flow["grid_charge_kwh"] + flow["solar_charge_kwh"] <= 1 + 1e-8).all()


def test_efficiency_and_never_charges_and_discharges_together():
    day = frame([1, 1, 1, 2], [0, 2, 0, 0], [.05, .1, .2, .8])
    b = Battery(1.5, 1, 1, .81)
    flow = dp._optimize_day(day, b, 0, terminal=0)
    assert not ((flow.grid_charge_kwh > 1e-8) & (flow.battery_discharge_kwh > 1e-8)).any()
    assert flow.battery_state_kwh.iloc[-1] == pytest.approx(0, abs=1e-8)
    assert (flow.battery_state_kwh <= b.capacity_kwh + 1e-8).all()
    assert ((flow.solar_charge_kwh.sum() + flow.grid_charge_kwh.sum()) * .9
            - flow.battery_discharge_kwh.sum() / .9) == pytest.approx(0, abs=1e-8)
    assert flow.battery_loss_kwh.sum() == pytest.approx(
        flow.solar_charge_kwh.sum() + flow.grid_charge_kwh.sum()
        - flow.battery_discharge_kwh.sum(), abs=1e-8)


def test_price_parsing_dst_and_component_sums(monkeypatch):
    day = date(2025, 3, 30)
    start = pd.Timestamp(day, tz=dp.ZONE).tz_convert("UTC")
    end = pd.Timestamp("2025-03-31", tz=dp.ZONE).tz_convert("UTC")
    idx = pd.date_range(start, end, freq="h", inclusive="left")
    entries = [{"from": str(t), "till": str(t + pd.Timedelta(hours=1)),
                "marketPrice": -.01, "marketPriceTax": -.0021,
                "sourcingMarkupPrice": .018, "energyTaxPrice": .1} for t in idx]
    monkeypatch.setattr(dp, "_download_day", lambda day: entries)
    p = dp.fetch_prices(day, day, 2, -1)
    assert len(p) == 23
    assert p.iloc[0].import_eur_per_kwh == pytest.approx(.1259)
    assert p.iloc[0].export_eur_per_kwh == pytest.approx(-.02)
    entries.pop()
    with pytest.raises(ValueError, match="incomplete"):
        dp.fetch_prices(day, day)


def test_compare_uses_complete_days_and_savings_relative_to_solar():
    day = date(2025, 1, 1)
    start = pd.Timestamp(day, tz=dp.ZONE).tz_convert("UTC")
    idx = pd.date_range(start, periods=24, freq="h")
    h = pd.DataFrame({"consumption_kwh": 1., "generation_kwh": 0.}, index=idx)
    prices = pd.DataFrame({"import_eur_per_kwh": np.r_[.05, [.4] * 23],
                           "export_eur_per_kwh": 0.}, index=idx)
    table, flows = dp.compare_dynamic(h, prices, day, day, {"10 kWh": Battery(10, 5, 5, 1)})
    assert table.loc["10 kWh", "saving_vs_solar_only_eur"] > 0
    assert flows["10 kWh"].battery_state_kwh.iloc[-1] == pytest.approx(0)
    with pytest.raises(ValueError, match="Price data"):
        dp.compare_dynamic(h, prices.iloc[:-1], day, day, {})
