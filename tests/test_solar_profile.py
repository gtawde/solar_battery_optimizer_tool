import numpy as np
import pandas as pd
import pytest
import subprocess
import sys
from pathlib import Path

from generate_solar_profile import WALL_MONTHLY_KWH, daylight_weights, generate_profile, load_horizon
from solar_model import align_and_fill, load_generation

LOCATION = {"latitude": 52.3676, "longitude": 4.9041}


def test_monthly_energy_per_panel_and_complete_years():
    profile = generate_profile(**LOCATION)
    local = profile["timestamp"].dt.tz_convert("Europe/Amsterdam")
    totals = (profile["power"] / 1000).groupby(local.dt.strftime("%Y-%m")).sum()
    for year in (2025, 2026):
        for month, expected in enumerate(WALL_MONTHLY_KWH, 1):
            assert totals[f"{year}-{month:02}"] == pytest.approx(expected / 10, abs=1e-10)
    assert len(profile) == 365 * 24 * 2
    assert profile["timestamp"].is_unique
    assert (profile["power"] >= 0).all()


def test_night_is_zero_and_midday_is_positive():
    hours = pd.to_datetime(["2025-01-15T00:00Z", "2025-01-15T12:00Z",
                            "2025-06-15T00:00Z", "2025-06-15T12:00Z"], utc=True)
    weights = daylight_weights(hours, 52.3676, 4.9041)
    assert weights[0] == 0
    assert weights[2] == 0
    assert weights[1] > 0
    assert weights[3] > 0


def test_south_facing_direct_component_peaks_around_noon():
    hours = pd.to_datetime(["2025-03-20T08:00Z", "2025-03-20T12:00Z",
                            "2025-03-20T16:00Z"], utc=True)
    weights = daylight_weights(hours, 52.3676, 4.9041)
    assert weights[1] > weights[0]
    assert weights[1] > weights[2]


def test_opaque_horizon_blocks_direct_but_not_diffuse_and_keeps_monthly_loss():
    horizon = (np.array([0., 180.]), np.array([90., 90.]))
    baseline = generate_profile(2025, 2025, **LOCATION)
    shaded = generate_profile(2025, 2025, horizon=horizon, **LOCATION)
    assert (shaded.power <= baseline.power + 1e-10).all()
    assert shaded.power.sum() < baseline.power.sum()
    noon = shaded["timestamp"] == pd.Timestamp("2025-01-15T12:00Z")
    assert shaded.loc[noon, "power"].iloc[0] > 0
    local = shaded.timestamp.dt.tz_convert("Europe/Amsterdam")
    dec = local.dt.month == 12
    assert shaded.loc[dec, "power"].sum() / 1000 < 14.8
    assert baseline.loc[dec, "power"].sum() / 1000 == pytest.approx(14.8)


def test_horizon_azimuth_obstructs_correct_compass_direction():
    hours = pd.to_datetime(["2025-03-20T08:00Z", "2025-03-20T15:00Z"], utc=True)
    clear = daylight_weights(hours, 52.3676, 4.9041)
    # East through south is blocked; north and west are clear.
    horizon = (np.array([0., 90., 180., 190., 270.]), np.array([0., 90., 90., 0., 0.]))
    shaded = daylight_weights(hours, 52.3676, 4.9041, horizon)
    assert shaded[0] < clear[0]
    assert shaded[1] == pytest.approx(clear[1])


def test_horizon_file_validates_and_sorts(tmp_path):
    p = tmp_path / "horizon.csv"
    p.write_text("azimuth_deg,elevation_deg\n180,30\n0,10\n", encoding="utf-8")
    azimuth, elevation = load_horizon(p)
    assert azimuth.tolist() == [0, 180]
    assert elevation.tolist() == [10, 30]
    p.write_text("azimuth_deg,elevation_deg\n0,30\n0,10\n", encoding="utf-8")
    with pytest.raises(ValueError, match="unique"):
        load_horizon(p)
    p.write_text("azimuth_deg,elevation_deg\n0,30\n360,10\n", encoding="utf-8")
    with pytest.raises(ValueError, match="azimuths"):
        load_horizon(p)


def test_shading_cli_requires_confirmation_and_coordinates(tmp_path):
    horizon = tmp_path / "horizon.csv"
    horizon.write_text("azimuth_deg,elevation_deg\n0,10\n180,10\n", encoding="utf-8")
    output = tmp_path / "shaded.csv"
    script = Path(__file__).resolve().parents[1] / "source" / "generate_solar_profile.py"
    args = [sys.executable, str(script), "--horizon", str(horizon),
            "--output", str(output)]
    no_confirmation = subprocess.run(args + ["--latitude", "52.1", "--longitude", "5.1"],
                                     capture_output=True, text=True)
    assert no_confirmation.returncode != 0
    assert "--unshaded-baseline-confirmed" in no_confirmation.stderr
    no_location = subprocess.run(args + ["--unshaded-baseline-confirmed"],
                                 capture_output=True, text=True)
    assert no_location.returncode != 0
    assert "--latitude" in no_location.stderr and "--longitude" in no_location.stderr
    assert not output.exists()


def test_generator_default_output_is_in_resources(tmp_path):
    script = Path(__file__).resolve().parents[1] / "source" / "generate_solar_profile.py"
    (tmp_path / "resources").mkdir()
    args = [sys.executable, str(script), "--start-year", "2025", "--end-year", "2025",
            "--latitude", "52.1", "--longitude", "5.1"]
    result = subprocess.run(args, cwd=tmp_path, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    output = tmp_path / "resources" / "solar-generation.csv"
    assert len(pd.read_csv(output)) == 365 * 24
    repeated = subprocess.run(args, cwd=tmp_path, capture_output=True, text=True)
    assert repeated.returncode != 0
    assert "Output already exists" in repeated.stderr


def test_generator_requires_coordinates_without_shading(tmp_path):
    script = Path(__file__).resolve().parents[1] / "source" / "generate_solar_profile.py"
    result = subprocess.run([sys.executable, str(script), "--output", str(tmp_path / "solar.csv")],
                            capture_output=True, text=True)
    assert result.returncode != 0
    assert "--latitude" in result.stderr and "--longitude" in result.stderr
    assert not (tmp_path / "solar.csv").exists()


def test_csv_is_compatible_and_scaled(tmp_path):
    path = tmp_path / "solar.csv"
    generate_profile(2025, 2025, **LOCATION).to_csv(path, index=False, float_format="%.8f")
    generation = load_generation(path, panels=10)
    local = generation.index.tz_convert("Europe/Amsterdam")
    assert generation[local.month == 1].sum() == pytest.approx(172, abs=1e-7)
    aligned, report = align_and_fill(generation.rename("consumption"), generation)
    assert len(aligned) == 8760
    assert report["generation_filled_hours"] == 0


@pytest.mark.parametrize("latitude,longitude", [(91, 0), (0, 181), (float("nan"), 0)])
def test_invalid_location(latitude, longitude):
    with pytest.raises(ValueError):
        generate_profile(latitude=latitude, longitude=longitude)


@pytest.mark.parametrize("latitude,longitude", [(None, None), (52.1, None), (None, 5.1)])
def test_generate_profile_requires_coordinates(latitude, longitude):
    with pytest.raises(ValueError, match="Latitude and longitude are required"):
        generate_profile(latitude=latitude, longitude=longitude)
