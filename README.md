# Solar and battery analysis

Compare household electricity consumption with solar panels and battery storage
using an hourly Jupyter notebook. The notebook offers a modeled site-shading
profile or a solar-generation CSV, plus an optional historical dynamic-price
backtest.

**Results are estimates, not measured bills or battery-control instructions.**
The included solar profiles are synthetic and do not contain actual weather.

## Requirements

- Python 3 and Git
- A household consumption CSV (not included)
- Internet access to install dependencies and, optionally, retrieve historical
  electricity prices

## Setup

Clone the repository and enter its folder:

```shell
git clone https://github.com/gtawde/solar_battery_optimizer_tool.git
cd solar_battery_optimizer_tool
```

Create a virtual environment and install the requirements:

**Windows PowerShell**

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m jupyter notebook
```

**macOS / Linux**

```shell
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m jupyter notebook
```

Alternatively, open the repository in VS Code with its Python and Jupyter
extensions, open `Solar analysis.ipynb`, and select the `.venv` kernel.
Run the notebook from the project root so relative paths resolve correctly.
After changing Python modules, restart the kernel and run the cells again.

## Configure and run

1. Provide your own household consumption CSV. Place it in the ignored
   `private` directory, for example `private/consumption.csv`. In the
   notebook's **Settings** cell, set
   `consumption_file = Path('private/consumption.csv')` and adjust the
   consumption column names and units. The default filename,
   `private/power-jan25-dec26.csv`, is not included in the repository.
2. Choose a solar profile:
   - **`site`** (the notebook default) models a vertical, south-facing panel
     row and approximate hedge and gutter shading. Create
     `private/settings.json` with your own coordinates in decimal degrees:

     ```json
     {"latitude": 52.1, "longitude": 5.1}
     ```

     These coordinates are examples; south and west are negative. Alternatively,
     set **both** `SOLAR_LATITUDE` and `SOLAR_LONGITUDE` environment variables
     before starting the notebook kernel. They override the file.
   - **`csv`** reads hourly generation from `generation_file` and needs no
     coordinates. Choose an included example or your own file covering the
     consumption period.
3. Adjust the panel count, battery capacity, charge/discharge limits, efficiency,
   time zone, and, for site mode, geometry and wiring in the **Settings** cell.
   The provided numbers are examples, not specifications for your system.
4. Run the cells in order. The final dynamic-price section is optional and
   requires internet access; set its inclusive dates to a period covered by
   your consumption, generation, and the price API. For a first run, you can
   skip that section.

## Input data

**Consumption:** supply household demand before solar, not net grid import
after solar. The defaults expect `last_changed` timestamps and `state` power in
W; change `consumption_time_column`, `consumption_power_column`, and
`consumption_unit` (`W` or `kW`) for your data. For example:

```csv
last_changed,state
2025-01-01T00:00:00Z,400
2025-01-01T01:00:00Z,350
```

Hour-aligned readings followed by a gap above `max_sample_gap_seconds` are
treated as average power for the starting hour. More frequent readings are
held until the next sample and time-weighted; only fully covered hours are
used. Preprocess data if its semantics differ.

**Solar CSV:** use chronologically ordered, unique timestamps marking the
start of UTC-aligned hours and the average power for each hour. For example:

```csv
timestamp,power
2025-01-01T00:00:00Z,0
2025-01-01T01:00:00Z,0
```

Set `generation_file`, its column names and units, and
`generation_reference_panels` to the number of panels represented by the
file. The notebook scales that profile to `panels`. The included
`resources/solar-generation.csv` models one 450 Wp panel;
`resources/solar-generation-470Wp.csv` scales it by 470/450. Both cover local
calendar years 2025 and 2026 and are **examples**, not measured generation.

Timestamp offsets such as `Z` are respected. Timestamps without offsets use
`naive_timestamp_timezone`, initially `Europe/Amsterdam`; ambiguous or
nonexistent daylight-saving times are rejected. `display_timezone` controls
monthly grouping and display.

## Solar modeling

Site mode uses coordinates for sun position, but its baseline is normalized to
fixed monthly estimates for one 450 Wp, south-facing vertical panel: 330 kWh
per year. It does **not** automatically recalculate annual yield for a
different panel rating, orientation, location, or climate. Use a suitable
measured or separately modeled CSV if those assumptions do not fit your site.

The site model assumes a single horizontal row of portrait panels, an opaque
straight hedge and a gutter overhang. Adjust the dimensions to your own
installation. `site_wiring = 'optimizers'` estimates direct output proportional
to unshaded panel area; `'string'` uses the worst panel within each contiguous
string, weighted by string size. Neither is an electrical model or a
guaranteed performance bound.

### Generate a profile

The generator distributes the same fixed 450 Wp monthly baseline over
modeled daylight hours for a supplied location. For example, from the project
root, with the appropriate virtual-environment Python executable:

```shell
python source/generate_solar_profile.py --latitude 52.1 --longitude 5.1 --start-year 2025 --end-year 2026 --output private/my-solar-profile.csv
```

Replace the example coordinates and choose a new output path. The generator
requires explicit coordinates, uses the `Europe/Amsterdam` calendar, and
refuses to overwrite existing files. The generated `timestamp,power` CSV
represents one panel in W; select it in the notebook's CSV mode.

For optional horizon shading, supply a CSV of `azimuth_deg,elevation_deg`
points, with azimuth clockwise from north and elevation from 0 to 90 degrees:

```csv
azimuth_deg,elevation_deg
0,0
90,10
180,25
270,5
```

Use measurements covering the entire horizon; these are illustrative values.
Pass `--horizon private/horizon.csv --unshaded-baseline-confirmed` only when
the fixed monthly baseline can reasonably be treated as unshaded. The model
removes blocked direct sunlight after normalization but does not model clouds,
diffuse-sky obstruction or electrical effects.

The included example CSVs were generated with an earlier solar-incidence
approximation. For consistent comparisons with newly generated shaded
profiles, generate a fresh unshaded profile as well.

## Interpreting results

- Calculations use overlapping complete UTC hours. Internal gaps are linearly
  interpolated, not extrapolated; check the reported gap lengths, because
  interpolation can be inaccurate and can invent solar generation at night.
- The solar-first comparison serves demand from solar, charges the battery
  with surplus, then exports; deficits draw from the battery before grid
  import. Round-trip efficiency is split between charging and discharging.
- Monthly tables average complete calendar months over available years. The
  representative year sums those 12 averages; it is not a continuous
  simulation. Missing months make annual totals unavailable.
- The optional dynamic-price backtest uses the public
  [Frank Energie price-history API](https://indyjonesnl.github.io/frank-energie-price-history/api/).
  It requests each day separately and requires complete hourly prices.
  Import prices combine the API's market price, market-price tax, sourcing
  markup, and energy tax; export credit uses the market price. Adjustments
  are in cents/kWh. These assumptions may not match your contract.
- Dynamic batteries can charge from the grid and start and end the selected
  period empty. Each day is optimized independently using perfect knowledge
  of that day's demand, solar, and prices, while state of charge carries
  between days. This optimistic historical simulation is not a live controller.
- Fixed fees, net metering, degradation, inverter clipping, within-hour peaks,
  actual weather, and many contract or equipment effects are not modeled.

## Privacy and tests

`private/` is ignored by Git and is a suitable place for your coordinates,
household data, reports, and generated personal profiles. Check Git status
before committing: files placed elsewhere may not be ignored. Notebook outputs
can contain personal results; clear them before sharing, for example:

```shell
python -m jupyter nbconvert --clear-output --inplace "Solar analysis.ipynb"
```

Use the virtual-environment Python executable for this command and to run the
test suite:

```shell
python -m pytest -q
```
