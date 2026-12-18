# BOM-VRE-TraceMaker

Half-hourly wind and solar generation traces from the Bureau of Meteorology's **BARRA-C2** 4 km
reanalysis, written in the same file layout as AEMO's Integrated System Plan (ISP) traces.

Give it a location (or a list of turbine positions) and reference years. It downloads only the
grid cells it needs from NCI over OPeNDAP, turns weather into capacity factor, and writes one CSV
per reference year.

Results page: https://arthurbond.com/bom-traces/

## Install and run

Needs [uv](https://docs.astral.sh/uv/) (it installs Python and the packages).

```bash
git clone https://github.com/ArthurBond/BOM-VRE-TraceMaker
cd BOM-VRE-TraceMaker
uv run tracemaker wind  --lat -33.79 --lon 138.94 --years 2011-2025 --name Goyder_South
uv run tracemaker solar --lat -33.60 --lon 138.90 --years 2011-2025 --name Burra_SAT --layout SAT
```

Files go to `traces/`: `Goyder_South_RefYear2011.csv` and so on.

| Option | Meaning |
|---|---|
| `--years 2011-2025` | Reference years. A reference year is a financial year named by its end: 2011 is July 2010 to June 2011, as in AEMO's files |
| `--turbines file.csv` | Turbine positions (`lat,lon` columns). The trace is the mean over the grid cells they sit in, weighted by turbine count |
| `--hub-height 150` | Hub height in m. BARRA-C2 has wind at 50, 100, 150, 200 and 250 m; between levels the shear is a power law |
| `--specific-power 280` | Rated power per rotor area, W/m². A GE 5.5-158 is 5,500,000 / (π × 79²) = 280 |
| `--losses 0.10` | Wakes, electrical losses and availability, as one share |
| `--speed-scale 1.0` | Multiplies hub-height wind speed. Fit it to a farm's measured output (see Validation) |
| `--model-years 2025-2051` | Also lay each reference year onto later model years, in whole weeks, as AEMO's ISP files do |
| `--layout SAT` or `FFP` | Solar: single-axis tracking or fixed north-facing panels |
| `--cache ~/.cache/tracemaker` | Where downloads are kept. A second run makes no network request |

A wind farm for 15 reference years downloads about 760 variable-months, which takes about 30 to 40 minutes.

## What the files look like

The same layout as AEMO's ISP trace files: one row per day, columns `Year, Month, Day, 01 .. 48`,
capacity factor from 0 to 1 with 6 decimals. Times are NEM time (AEST, UTC+10, no daylight saving).
Column 01 is the half-hour from 00:00 to 00:30.

Without `--model-years`, each file holds its reference year on the real weather dates. With it,
the reference year is repeated over the model years. Each copy moves by the whole number of weeks
nearest the calendar gap, so weekdays stay put. Against AEMO's own 2024 ISP files this reproduces
about 92% of half-hours exactly; AEMO also moves some days by rules it does not publish (a test checks this).

## How it works

**Weather.** BARRA-C2 has a 20-minute set, the finest time step it offers, and the tool always
uses it. Wind uses `ua`, `va` and `ta` at the hub height (or the levels around it) and sea-level
pressure `psl`. Solar uses `rsdsdir` and `rsdsdif` (direct and diffuse sunlight on the horizontal),
`tas` and `uas`, `vas`. All 20-minute values are instantaneous at their UTC time stamp, radiation
included: averaged by the trapezoid rule, they match the hourly-mean `rsds` to within 0.6% over a
month (1 to 2% in a typical hour), measured near Burra in January and July 2024.
`docs/VARIABLES.md` lists every variable, height and frequency on the server (`tracemaker variables` remakes it).

**Wind.** Hub-height speed → air density at the hub from pressure, orography and temperature →
density-corrected speed (IEC 61400-12-1) → a turbine power curve built from its specific power
(power coefficient 0.45, cut-in 3 m/s, cut-out 25 m/s) → that curve smoothed with a Gaussian of
spread 0.6 + 0.2·u m/s for the spread of wind over a farm (as Renewables.ninja does, Staffell and
Pfenninger 2016) → losses. Power is computed every 20 minutes, then averaged: averaging wind speed
first would bias the result through the curved power curve.

**Solar.** pvlib: sun position, direct normal irradiance = `rsdsdir` / cos(zenith), Perez
transposition onto a backtracking single-axis tracker (or fixed panels), Faiman cell temperature,
−0.35%/K, 10% DC losses, DC/AC ratio 1.3, 98% inverter efficiency.

**Half-hours.** 20-minute instants are put on a 10-minute grid and averaged by the trapezoid rule
over each half-hour, which ends on the hour or half-hour (period-ending), then moved to AEST.

## Validation

`validation/goyder_south.py` checks the wind model at Goyder South Wind Farm, SA (75 GE 5.5-158
turbines, units GSWF1A and GSWF1B1), using public data only:

* **Measured output**: AEMO 5-minute unit SCADA, dispatch caps and turbines available (MMSDM
  `DISPATCH_UNIT_SCADA`, `DISPATCHLOAD`, `INTERMITTENT_GEN_SCADA`). Output is measured per available
  turbine, which removes the commissioning ramp and outages. Half-hours when dispatch capped the
  farm are left out, so curtailment does not count as a weather miss.
* **AEMO's trace** for Goyder South in the 2024 ISP (the 2026 ISP files can be dropped in when downloaded).
* **Turbine positions**: 52 of the 75 turbines are mapped in OpenStreetMap.

Speed scale and losses are fitted on August 2024 to June 2025 only. All scores are on July 2025 to
August 2026, which the fit never saw:

| Held-out, half-hourly | This trace (fitted) | This trace (defaults) |
|---|---|---|
| Correlation | 0.85 | 0.85 |
| Correlation of daily means | 0.93 | 0.92 |
| Bias in mean capacity factor | −1.3 points | +3.9 points |
| RMSE | 16.3% | 17.0% |

Against AEMO's 2024 ISP trace for Goyder South over the 13 reference years 2011 to 2023, the mean
half-hourly correlation is 0.84, and this trace's mean is about 5.6 points higher. AEMO's 2023
reference year stops following the weather in April to June 2023 (correlation about 0.1), so AEMO
probably filled those months from other data; they are left out of its score. In every year the
best timing match is with this trace moved half an hour earlier, so AEMO's half-hours are probably
stamped about 15 minutes earlier than these (inferred, not confirmed by AEMO).

Against AEMO's UIGF (its own estimate of what the farm could have produced, which exists for capped
half-hours too), the held-out correlation is 0.88 over 20,423 half-hours.

AEMO's 2025 IASR says its traces use "BoM BARRA2". It does not say which member (BARRA-R2 at 12 km or
BARRA-C2 at 4 km). The 2026 ISP files sit behind a browser check on aemo.com.au; when downloaded,
put them in `aemo-isp-2026/wind/` and the script compares them too. Full numbers are in
`validation/results/goyder_south.json`; `validation/page.py` builds the results page from them.

Known limits: the GE 5.5-158 power curve is not public, so the curve is generic for its specific
power. The fitted speed scale (0.89) also absorbs any error in hub height, which is taken as 150 m.
One wind farm is one test. Solar has a sanity check only (32% annual capacity factor for tracking panels near Burra in 2023-24) and is not yet validated against a measured solar farm.

## Tests

```bash
uv run pytest -m "not live"   # offline
uv run pytest -m live         # reads one month from NCI
```

## BARRA-C2 data: licence and citation

BARRA2 data are licensed under the [Creative Commons Attribution 4.0 International
licence](https://creativecommons.org/licenses/by/4.0/). If you publish traces made with this tool,
cite both:

> Bureau of Meteorology. (2023). Bureau of Meteorology Atmospheric high-resolution Regional
> Reanalysis for Australia - Version 2 (BARRA2) (Version 1). NCI Australia.
> https://doi.org/10.25914/1X6G-2V48

> Su C.-H., Torrance J., Rennie S., Howard E., Stassen C., Warren R., Smith A., Dharssi I.,
> Pepler A., Tian S., Lipson M., Steinle P., Franklin C., Le T., Wang C., Masoumi S., Le Marshall J.
> (2025) The Australian regional atmospheric reanalysis system, version 2 - BARRA2. Journal of
> Southern Hemisphere Earth Systems Science, 75, ES25032. https://doi.org/10.1071/ES25032

BOM calls BARRA2 a research product that has not been fully evaluated; see the
[README on NCI](https://thredds.nci.org.au/thredds/fileServer/ob53/BARRA2/README.txt).

## Licence

The code is MIT licensed (see `LICENSE`). `Create Traces/` holds the first version of this
project (hard-wired to WA sites); the `tracemaker` package replaces it.
