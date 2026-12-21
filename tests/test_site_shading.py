import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import site_shading
from site_shading import site_profiles, sunlit_panel_fractions

LOCATION = {"latitude": 52.1, "longitude": 5.1}


def fraction(**changes):
    args = dict(east=0., south=1., up=0.1, x=np.array([5.]),
                wall_length=10., panel_bottom=.25, panel_height=1.7,
                hedge_height=1., hedge_west=3., hedge_east=3.,
                panel_offset=.23, gutter_projection=.23)
    args.update(changes)
    return sunlit_panel_fractions(**args)[0]


def test_hedge_shadow_at_low_sun_and_no_hedge_shadow_at_high_sun():
    assert fraction(up=0.1) == pytest.approx((1.95 - (1 - 2.77 * .1)) / 1.7)
    assert fraction(up=0.5) == pytest.approx(1)
    assert fraction(hedge_height=.2) == pytest.approx(1)


def test_overhang_and_combined_shadows_do_not_double_count():
    assert fraction(up=1., hedge_height=0, gutter_projection=.40) == pytest.approx(1 - .17 / 1.7)
    assert fraction(up=.1, gutter_projection=.4) == pytest.approx((1.95 - .017 - (1 - .277)) / 1.7)


def test_finite_hedge_and_gutter_edges_and_rear_sun():
    assert fraction(east=1., south=.1, up=.01, x=np.array([9.]), hedge_height=3) == 1
    assert fraction(south=-.5, hedge_height=3, gutter_projection=1) == 1


def test_site_profiles_respect_area_string_and_unshaded_bounds():
    result = site_profiles(4, start_year=2025, end_year=2025, wall_length=5.2, **LOCATION)
    assert len(result) == 8760
    assert (result.string_power <= result.optimizers_power + 1e-10).all()
    assert (result.optimizers_power <= result.unshaded_power + 1e-10).all()
    assert result.string_power.sum() < result.optimizers_power.sum()
    assert result.optimizers_power.sum() < result.unshaded_power.sum()
    local = result.timestamp.dt.tz_convert("Europe/Amsterdam")
    assert result.loc[local.dt.month == 12, "unshaded_power"].sum() / 1000 == pytest.approx(14.8)
    assert result.loc[local.dt.month == 12, "optimizers_power"].sum() / 1000 < 14.8


def test_site_validates_count_and_spacing():
    with pytest.raises(ValueError, match="fit"):
        site_profiles(30, **LOCATION)
    with pytest.raises(ValueError, match="Hedge distances"):
        site_profiles(1, hedge_west=.2, **LOCATION)


def test_no_hedge_or_overhang_matches_unshaded_profile():
    result = site_profiles(2, 2025, 2025, wall_length=2.6, hedge_height=0,
                           gutter_projection=.23, **LOCATION)
    assert np.allclose(result.optimizers_power, result.unshaded_power, atol=1e-10)
    assert np.allclose(result.string_power, result.unshaded_power, atol=1e-10)


def test_three_uneven_strings_use_weighted_group_minima(monkeypatch):
    fractions = np.array([0., .9, .8, .7, 1.])

    def fixed_fractions(east, south, up, x, *args):
        return np.broadcast_to(fractions[:, None], x.shape)

    monkeypatch.setattr(site_shading, "sunlit_panel_fractions", fixed_fractions)
    one = site_profiles(5, 2025, 2025, wall_length=6.5, string_count=1, **LOCATION)
    three = site_profiles(5, 2025, 2025, wall_length=6.5, string_count=3, **LOCATION)
    one_per_panel = site_profiles(5, 2025, 2025, wall_length=6.5, string_count=5, **LOCATION)
    # Contiguous groups [0, .9], [.8, .7], [1] have weighted mean .48.
    expected_loss_ratio = (1 - .48) / (1 - fractions.mean())
    assert np.allclose(
        three.unshaded_power - three.string_power,
        expected_loss_ratio * (three.unshaded_power - three.optimizers_power),
    )
    assert (three.string_power >= one.string_power - 1e-10).all()
    assert np.allclose(one_per_panel.string_power, one_per_panel.optimizers_power)


@pytest.mark.parametrize("count", [0, -1, 4, 2.5, True])
def test_invalid_string_count(count):
    with pytest.raises(ValueError, match="String count"):
        site_profiles(3, string_count=count)


@pytest.mark.parametrize("latitude,longitude", [(None, None), (52.1, None), (None, 5.1)])
def test_site_profiles_requires_coordinates(latitude, longitude):
    with pytest.raises(ValueError, match="Latitude and longitude are required"):
        site_profiles(1, latitude=latitude, longitude=longitude)


@pytest.mark.parametrize("latitude,longitude,message", [
    (None, None, "Set latitude and longitude"),
    ("invalid", "5.1", "must be decimal numbers"),
])
def test_notebook_site_mode_requires_valid_environment(monkeypatch, tmp_path, latitude, longitude, message):
    monkeypatch.chdir(tmp_path)
    notebook = json.loads((Path(__file__).resolve().parents[1] / "Solar analysis.ipynb").read_text(encoding="utf-8"))
    cells = [cell for cell in notebook["cells"] if cell["cell_type"] == "code"]
    namespace = {}
    exec("".join(cells[0]["source"]), namespace)
    exec("".join(cells[1]["source"]), namespace)
    namespace["load_consumption"] = lambda *args: None
    for key, value in (("SOLAR_LATITUDE", latitude), ("SOLAR_LONGITUDE", longitude)):
        if value is None:
            monkeypatch.delenv(key, raising=False)
        else:
            monkeypatch.setenv(key, value)
    with pytest.raises(ValueError, match=message):
        exec("".join(cells[2]["source"]), namespace)


def test_site_coordinates_from_private_settings(monkeypatch, tmp_path):
    from local_settings import site_coordinates

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("SOLAR_LATITUDE", raising=False)
    monkeypatch.delenv("SOLAR_LONGITUDE", raising=False)
    (tmp_path / "private").mkdir()
    (tmp_path / "private" / "settings.json").write_text(
        '{"latitude": 52.1, "longitude": 5.1}', encoding="utf-8"
    )
    assert site_coordinates() == (52.1, 5.1)
    monkeypatch.setenv("SOLAR_LATITUDE", "53")
    with pytest.raises(ValueError, match="Set both"):
        site_coordinates()
    monkeypatch.setenv("SOLAR_LONGITUDE", "6")
    assert site_coordinates() == (53, 6)


def test_notebook_passes_environment_coordinates_to_site_model(monkeypatch):
    notebook = json.loads((Path(__file__).resolve().parents[1] / "Solar analysis.ipynb").read_text(encoding="utf-8"))
    cells = [cell for cell in notebook["cells"] if cell["cell_type"] == "code"]
    namespace = {}
    exec("".join(cells[0]["source"]), namespace)
    exec("".join(cells[1]["source"]), namespace)
    namespace["load_consumption"] = lambda *args: pd.Series([1], index=pd.DatetimeIndex(["2025-01-01T00:00:00Z"]))
    monkeypatch.setenv("SOLAR_LATITUDE", "52.1")
    monkeypatch.setenv("SOLAR_LONGITUDE", "5.1")

    def check_coordinates(*args, **kwargs):
        assert args[3:5] == (52.1, 5.1)
        raise RuntimeError("coordinates received")

    monkeypatch.setattr(site_shading, "site_profiles", check_coordinates)
    with pytest.raises(RuntimeError, match="coordinates received"):
        exec("".join(cells[2]["source"]), namespace)


def test_notebook_csv_mode_does_not_require_coordinates(monkeypatch):
    notebook = json.loads((Path(__file__).resolve().parents[1] / "Solar analysis.ipynb").read_text(encoding="utf-8"))
    cells = [cell for cell in notebook["cells"] if cell["cell_type"] == "code"]
    namespace = {}
    exec("".join(cells[0]["source"]), namespace)
    exec("".join(cells[1]["source"]), namespace)
    namespace["solar_profile_mode"] = "csv"
    namespace["load_consumption"] = lambda *args: None
    monkeypatch.delenv("SOLAR_LATITUDE", raising=False)
    monkeypatch.delenv("SOLAR_LONGITUDE", raising=False)

    def csv_selected(*args):
        raise RuntimeError("CSV mode reached")

    namespace["load_generation"] = csv_selected
    with pytest.raises(RuntimeError, match="CSV mode reached"):
        exec("".join(cells[2]["source"]), namespace)
