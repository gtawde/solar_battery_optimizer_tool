# Solar and battery analysis

This notebook compares grid consumption with no solar, solar only, and solar with a battery. It uses the supplied household CSV and by default generates a site-specific estimated solar profile based on the PDF's monthly figures. It can alternatively load a time-varying solar production CSV. Neither profile is measured generation.

## Setup on Windows

In PowerShell, run these commands from the project folder. They use the virtual
environment directly, so PowerShell activation and execution-policy changes are
not needed:

```powershell
Set-Location 'C:\path\to\solar-battery-optimizer'
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m jupyter notebook
```

If the virtual environment already exists, you can skip `python -m venv .venv`.
Wait for the installation command to finish successfully before starting Jupyter.
Open `Solar analysis.ipynb`, select the environment's Python kernel, edit the
settings cell, and run all cells. In VS Code, open the notebook and select the
`.venv` kernel. If a command fails, use the first error message in the terminal
to diagnose the problem; the commands are intended for PowerShell, not the
Python interactive prompt.

For site mode, create `private/settings.json` with your own coordinates in
decimal degrees (south and west are negative):

```json
{"latitude": 52.1, "longitude": 5.1}
```

The `private` folder is ignored by Git. Alternatively, set both `SOLAR_LATITUDE`
and `SOLAR_LONGITUDE` environment variables before starting Jupyter; they override
the file. CSV mode does not require coordinates.

Keep household data, reports, and saved notebook results private. The `private`
folder and the household consumption CSV are ignored by Git. Notebook outputs
can contain household results; before committing the notebook, clear its outputs
or run `.\.venv\Scripts\python.exe -m jupyter nbconvert --clear-output --inplace "Solar analysis.ipynb"`.
Review the changes and Git history before publishing.

After updating the notebook or its Python modules, restart the notebook kernel
and run all cells from the beginning. An existing kernel can retain older
imports and data even after files have changed.

## Inputs

- The included `power-jan25-dec26.csv` uses `last_changed` timestamps and `state` power in W. Consumption must be household demand, not net grid power after solar.
- With `solar_profile_mode = 'csv'`, the default `resources/solar-generation-470Wp.csv` is an estimated hourly profile for **one** 470 Wp panel, covering local calendar years 2025 and 2026. It scales `resources/solar-generation.csv`, the original 450 Wp panel estimate, by 470/450. Leave `generation_reference_panels` at 1 and set `panels` to the desired number. Each row represents **average generation power over the hour starting at its timestamp**. Rows must be chronologically ordered and timestamps unique. For example:

  ```csv
  timestamp,power
  2025-01-01T00:00:00Z,0
  2025-01-01T01:00:00Z,0
  2025-01-01T02:00:00Z,0
  ```

  The example rows above are illustrative only. To use another generation file, change `generation_file` and configure the column names, units, and reference panel count. Provide data that overlaps the household period, ideally including measured zero output at night.
- Timestamp offsets such as `Z` are respected. Timestamps without an offset are interpreted in the configured time zone, initially `Europe/Amsterdam`. Ambiguous or nonexistent local times during daylight-saving transitions are rejected; use timestamps with explicit offsets. Solar timestamps must align with UTC hour boundaries.
- Battery capacity and initial stored energy are in kWh. Charge and discharge limits are in kW. The example defaults (90% round-trip efficiency, 5 kW charge/discharge, empty initially) are adjustable assumptions, not a particular battery's specifications. Set capacity to 0 for no storage.

## Site-specific shading

The notebook defaults to `solar_profile_mode = 'site'`, using the coordinates
supplied in `private/settings.json`. It assumes one horizontal row of portrait panels, each
1.3 m wide and 1.7 m high, bottom 0.25 m above level ground, with the panel face
0.23 m from a south-facing vertical wall. The gutter projects 0.40 m from the
wall and is level with the panel tops, so it extends 0.17 m beyond the panel
faces. The assumed wall span is 37.7 m (29 panels at 1.3 m, without gaps);
change it to the measured span if different. Panels are centered in a single
row, with no gaps, when their number changes, and must fit within that span.

The model represents a continuous opaque 1 m hedge along a straight finite
line in front of the wall, 3 m from its west end and 7 m from its east end,
measured from the wall. West is taken as the right-hand side when looking
south from the panels. The wire fence is treated as transparent; the hedge does
not continue along the two short sides. Positions and wall span are assumptions
from the sketch, not a surveyed layout. You can edit all these dimensions and
the panel count in the notebook.

At five-minute sun-position samples, five strips across each panel estimate
the vertical fraction of direct sunlight blocked by the hedge and gutter.
Diffuse light remains unchanged. The notebook shows yearly solar generation
for an unshaded baseline, an `optimizers` case with direct output proportional
to each panel's unshaded area, and a `string` case that applies the worst
panel's direct-sun fraction within each string. The notebook defaults to
`string_count = 3`; change it to compare 1, 2, 4, or another number up to the
panel count. Panels are assigned to consecutive strings from west to east,
with sizes as equal as possible and any extra panels in the western strings.
For 29 panels and 3 strings, the groups are 10, 10, and 9 panels. Each group's
contribution is weighted by its panel count. This assumed arrangement may not
match the actual wiring.

Set `site_wiring = 'string'` to use the configured string case in the subsequent
battery and dynamic-bill calculations; use `'optimizers'` for the
area-proportional case. Rerun all cells after changing the settings. This
string calculation is a conservative sensitivity example, **not** an electrical
model or a guaranteed bound: actual string groupings, MPPT, bypass diodes, panel
shade response, optimizers, and inverters can change the result substantially.

The PDF monthly figures were confirmed as an unshaded baseline. Losses are
applied after normalizing to those values, so shading reduces energy rather
than redistributing the missing energy to other hours. This is still an
approximation: the existing synthetic profile has no real clouds, diffuse
sky obstruction, hedge porosity, seasonal foliage, terrain, other obstacles,
or measured inverter output. Neither wiring case predicts actual performance;
the dynamic battery optimizer also assumes perfect forecasts. `csv` mode
retains the previous file-based behavior.

## Estimated solar profile

The source is a **Wall system** report: 10 panels of 450 Wp, south-facing, tilted 90 degrees. The original report is private and is not included in the repository. Its displayed monthly kWh for the 10-panel system are:

| Month | Jan | Feb | Mar | Apr | May | Jun | Jul | Aug | Sep | Oct | Nov | Dec |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 10 panels | 172 | 226 | 337 | 366 | 326 | 296 | 303 | 320 | 330 | 286 | 190 | 148 |
| 1 panel | 17.2 | 22.6 | 33.7 | 36.6 | 32.6 | 29.6 | 30.3 | 32.0 | 33.0 | 28.6 | 19.0 | 14.8 |

The displayed monthly values sum to 3,300 kWh for 10 panels (330 kWh per panel), while the PDF displays a 3,301 kWh annual total. This 1 kWh discrepancy likely comes from rounding; the profile matches the displayed monthly values, not the annual total.

The PDF does not give a location or hourly production. The profile therefore **assumes Amsterdam** (52.3676 N, 4.9041 E) and uses an approximate sun-position model, a south-facing vertical orientation, and an illustrative diffuse-light component to distribute each monthly total across daylight hours. Each hour's value is an average; an hour that contains sunrise or sunset can be positive even though part of it is dark. Sunrise and sunset are approximated at five-minute resolution. There is no actual weather, shading, daily variability, inverter data, or measured hourly production. Each year repeats the PDF's same monthly totals. Consequently battery and grid estimates are illustrative, not predictions of actual performance.

To generate a profile for a different location or period, run the following and set `generation_file` in the notebook to the resulting file. Coordinates are decimal degrees; west and south are negative. The generator refuses to overwrite an existing file.

```powershell
.\.venv\Scripts\python.exe source\generate_solar_profile.py --latitude 52.1 --longitude 5.1 --start-year 2025 --end-year 2026 --output my-solar-profile.csv
```

The local calendar used for monthly totals is `Europe/Amsterdam`. The output is UTC-aligned and has columns `timestamp` and `power` (W per panel).
Without `--output`, the generator targets `resources/solar-generation.csv` and refuses to overwrite it.

### Optional horizon shading

The generator can estimate the loss of direct sunlight caused by an opaque
horizon around the panels. Provide the installation's actual latitude and
longitude and a CSV such as the following (these numbers are **illustrative**,
not measurements of your property):

```csv
azimuth_deg,elevation_deg
0,0
90,10
180,25
270,5
```

Azimuth is clockwise from true north: north 0, east 90, south 180 and west 270
degrees. Elevation is the angle above the horizontal horizon, from 0 to 90
degrees, as seen from the panels. Use at least two unique azimuths in `[0, 360)`;
the model linearly interpolates between points, including across north. Specify
points around the entire horizon, including clear directions and both edges of
each obstruction. The illustrative file is not appropriate for your installation.

Only if the PDF's figures are **unshaded**, generate a separate shaded CSV:

```powershell
.\.venv\Scripts\python.exe source\generate_solar_profile.py --latitude YOUR_LATITUDE --longitude YOUR_LONGITUDE --horizon my-horizon.csv --unshaded-baseline-confirmed --output shaded-solar.csv
```

Replace the placeholder coordinates and horizon file with actual measurements;
then set `generation_file` in the notebook to `Path('shaded-solar.csv')` and
rerun it. The confirmation flag is required to avoid silently double-counting
shading that might already be included in the PDF. If that is unknown, the
shaded totals cannot be interpreted reliably. The existing CSV is not changed.

For each 5-minute sample, the model compares sun elevation and compass azimuth
with the horizon. If blocked, it removes the modeled direct-sun component while
retaining the existing diffuse-light approximation. It normalizes the unshaded
profile to the PDF's monthly totals **before** applying the loss, so shading
reduces monthly production rather than being normalized away. This is a rough
whole-array, opaque-horizon approximation: it does not model cloudy weather,
partial panel shading, reduced diffuse sky view, transparent or seasonal trees,
inverter/string behavior, or panel-by-panel geometry.

The generator's south-facing incidence calculation has been corrected: newly
generated profiles use the southward solar component rather than the northward
component. The previously generated `resources/solar-generation.csv` is left untouched
and still uses the earlier approximation; regenerate an unshaded CSV with the
command above (without the horizon arguments) to compare it consistently with
a shaded profile. Both profiles remain estimates rather than measured data.

## Interpretation and limitations

### Dynamic pricing backtest

The notebook downloads daily historic hourly price records from the public
[Frank Energie price-history API](https://indyjonesnl.github.io/frank-energie-price-history/api/)
and compares no solar, solar only, and 10 kWh and 15 kWh batteries. The default
period is all of 2025, using the existing panel count, charge and discharge
limits, and battery efficiency. Downloading a year requires one request per
day and an internet connection. Set the inclusive local dates in the notebook
to a period covered by consumption, solar and the API. Missing, malformed,
non-hourly or unavailable prices cause an error rather than being filled.

The model assumes the import rate in EUR/kWh is the API's `marketPrice +
marketPriceTax + sourcingMarkupPrice + energyTaxPrice`, and the export credit
is `marketPrice`. Adjustable import and export rate offsets are in cents/kWh;
enter a negative export adjustment for an export charge. These API component
values and the export rule are illustrative, not necessarily your actual
contract. Negative prices and negative export credits are allowed. Fixed
charges, net metering, tiered or fixed export fees, battery wear, replacements,
and taxes not included in the given API components are not modeled.

The simulated electricity cost is the sum of hourly imports times the import
rate minus hourly exports times the export credit. The table reports savings
versus no solar and incremental battery savings versus solar without storage.
This is the bill's modeled variable energy component, not a complete bill.
The batteries begin empty and must end the selected period empty. They have
the same configured power limits and efficiency; energy is never exported
from the battery. During each hourly step solar serves load first and excess
solar charges the battery until full or rate-limited; only then is it exported.
When no solar surplus is available, the optimizer may charge from the grid or
discharge to meet demand, but cannot charge and discharge simultaneously.

Each local day is optimized independently using that day's prices and the
actual historical demand and estimated solar for the whole day as **perfect
forecasts**. State of charge carries into the next day, but the optimizer
cannot anticipate tomorrow at the day boundary. This is not a continuous
24-hour rolling forecast or a live control algorithm. It is an optimistic
historical simulation: the provided solar profile is smooth, assumes
Amsterdam and has no actual cloud cover or forecast uncertainty. It cannot
predict performance or guarantee savings. A larger battery is not guaranteed
to improve the result under the day-by-day strategy.

The notebook simulates the overlapping complete hours of the two sources. Historical hourly consumption values are assumed to be average W for the hour beginning at the timestamp. More frequent instantaneous readings are held constant until the next reading when separated by no more than `max_sample_gap_seconds` (default 300), and are time-weighted. Only fully covered sampled hours are used. Hour-aligned consumption records followed by a longer interval are interpreted as hourly averages. If your data follows a different convention, change or preprocess it; this heuristic cannot infer the data source's semantics.

Missing internal hourly values in both sources are linearly interpolated, using observations on either side. Values are not extrapolated outside source coverage, and incomplete edge hours are excluded. The notebook reports filled duration, percentage, longest gap, and individual estimated periods, as well as complete data outside the overlap. Long interpolated periods can be very inaccurate; solar interpolation can invent generation at night. Partial frequent-sample hours in the middle are treated as missing and interpolated. The final unbounded instantaneous sample is not projected into a full hour.

All calculations use UTC hours. Months and plots use the selected display time zone, default `Europe/Amsterdam`, including daylight-saving changes. kW averaged over one hour is numerically equal to kWh. Hourly modeling cannot capture short peaks, within-hour solar/load mismatch, inverter clipping, degradation, battery reserves, battery aging, or price changes within an hour. The current consumption file ends before the end of 2026; the analysis uses only available overlapping data.

Solar first serves load, then charges the battery, then is exported. A remaining load is served by battery discharge before grid import. The model splits round-trip efficiency equally between charge and discharge using its square root, and respects battery capacity and AC-side charge/discharge power limits. The output shows direct use, charging input, battery energy delivered, losses, imports, exports, and initial/final stored energy.

Self-consumption is `(solar generation - grid export) / solar generation`, including battery losses and energy still stored. Self-sufficiency is `(household consumption - grid import) / household consumption`. A nonzero initial battery can contribute to self-sufficiency even if that energy was not generated in the analyzed period. Ratios with zero denominators are undefined (`NaN`). Monthly ratios and ending state follow the same definitions, with battery state carried between months.

The scenario comparison presents a **representative year**, not the total of
the entire input period: it sums the 12 averaged calendar-month energy totals.
Its self-consumption and self-sufficiency percentages are calculated from those
summed totals. If any month has no complete sample, annual values are shown as
undefined rather than a partial annual total. Because the months can represent
different sets of years, this is a statistical summary rather than a continuous
battery simulation; a meaningful single annual starting or ending battery state
cannot be inferred and those states are omitted from this table.

The notebook's 12-month table and charts average each complete local calendar
month across available years. Partial months are excluded and listed; a missing
month appears as `NaN`. Years and sample counts are shown beside the battery
results. Percentages, including self-sufficiency, are arithmetic averages of the
individual monthly percentages, not ratios recomputed from average kWh. Initial
and final battery state are also averaged; battery state is simulated
continuously before aggregation. Interpolated percentages describe the fraction
of input hours filled within included months, not confidence in the results.
The dynamic price backtest separately uses its selected actual date range; it
is not calculated from these monthly averages.

Confidence in the solar and battery estimates is qualitatively low; an accuracy
or confidence percentage cannot be justified without measured hourly solar and
battery data for comparison. In particular, the modeled solar
profile is estimated for every hour, and the lack of actual weather, shading,
and validated location can materially change surplus and battery use. The
solar-first energy comparison charges only when generation exceeds demand
within an hour. Therefore,
even in a month when total consumption exceeds total production, individual
sunny hours may still charge the battery; when there is no surplus, no battery
charge occurs and deficits are supplied from stored energy or the grid.

## Tests

```powershell
python -m pytest -q tests
```
