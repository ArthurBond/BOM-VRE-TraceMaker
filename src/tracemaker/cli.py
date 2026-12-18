"""tracemaker: wind and solar traces from BOM BARRA-C2, in AEMO's ISP trace layout.

    tracemaker wind  --lat -33.79 --lon 138.94 --years 2011-2025 --name Goyder_South
    tracemaker wind  --turbines turbines.csv --years 2011-2025 --name Goyder_South
    tracemaker solar --lat -33.5 --lon 139.0 --years 2011-2025 --name Burra_SAT --layout SAT
    tracemaker variables --out docs/VARIABLES.md
"""

from __future__ import annotations

import argparse
import csv
import logging
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import xarray as xr

from . import barra, solar, traces, wind


def parse_years(text: str) -> list[int]:
    """'2011-2025' or '2015' or '2011,2019' to a list of reference (financial) years."""
    out: list[int] = []
    for part in text.split(","):
        a, _, b = part.partition("-")
        out += range(int(a), int(b or a) + 1)
    return sorted(set(out))


def months_for(years: list[int]) -> list[tuple[int, int]]:
    """UTC months that cover the financial years in AEST (they start at 14:00 UTC on 30 June)."""
    return barra.months(f"{years[0] - 1}-06", f"{years[-1]}-06")


def read_points(args) -> tuple[list[float], list[float]]:
    if args.turbines:
        rows = list(csv.DictReader(open(args.turbines)))
        return [float(r["lat"]) for r in rows], [float(r["lon"]) for r in rows]
    if args.lat is None or args.lon is None:
        sys.exit("Give --lat and --lon, or --turbines with a CSV of lat,lon columns.")
    return [args.lat], [args.lon]


def cell_weights(lats, lons, box: barra.Box) -> xr.DataArray:
    """Share of the points in each grid cell of the box."""
    w = np.zeros((box.i1 - box.i0, box.j1 - box.j0))
    for la, lo in zip(lats, lons):
        i, j = barra.cell_index(la, lo)
        w[i - box.i0, j - box.j0] += 1
    return xr.DataArray(w / w.sum(), dims=("lat", "lon"))


def wind_series(lats, lons, month_list, cache: barra.Cache, turbine: wind.Turbine,
                losses: float, speed_scale: float, workers: int = 6) -> pd.Series:
    """Half-hourly AEST capacity factor for a wind farm at these points."""
    box = barra.Box.around(lats, lons)
    ds = barra.fetch(wind.variables(turbine.hub_height), "20min", month_list, box, cache, workers)
    orog = barra.static(box, cache)["orog"]
    cf = wind.capacity_factor(ds, orog, turbine, losses, speed_scale)
    return traces.half_hourly(traces.site_mean(cf, cell_weights(lats, lons, box)))


def solar_series(lat, lon, month_list, cache: barra.Cache, plant: solar.Plant,
                 workers: int = 6) -> pd.Series:
    box = barra.Box.around([lat], [lon], margin=0)
    ds = barra.fetch(solar.VARIABLES, "20min", month_list, box, cache, workers)
    w = ds.isel(lat=0, lon=0).to_dataframe()[solar.VARIABLES]
    alt = float(barra.static(box, cache)["orog"].isel(lat=0, lon=0))
    return traces.half_hourly(solar.capacity_factor(w, lat, lon, alt, plant))


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="tracemaker", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("wind", "solar"):
        p = sub.add_parser(name, help=f"make {name} traces")
        p.add_argument("--lat", type=float)
        p.add_argument("--lon", type=float)
        p.add_argument("--years", required=True, help="reference (financial) years, e.g. 2011-2025")
        p.add_argument("--name", required=True, help="file name stem, e.g. Goyder_South")
        p.add_argument("--out", default="traces", help="output folder (default: traces)")
        p.add_argument("--cache", default="~/.cache/tracemaker", help="BARRA-C2 download cache")
        p.add_argument("--workers", type=int, default=6, help="parallel downloads (default 6)")
        p.add_argument("--model-years", help="also lay each reference year onto these model "
                       "(financial) years, as AEMO's ISP files do, e.g. 2025-2051")
    w = sub.choices["wind"]
    w.add_argument("--turbines", help="CSV with lat,lon columns, one row per turbine")
    w.add_argument("--hub-height", type=float, default=150.0, help="m (default 150, as AEMO)")
    w.add_argument("--specific-power", type=float, default=280.0,
                   help="rated power per rotor area, W/m2 (default 280, a GE 5.5-158)")
    w.add_argument("--losses", type=float, default=0.10,
                   help="wake, electrical and availability losses, 0 to 1 (default 0.10)")
    w.add_argument("--speed-scale", type=float, default=1.0,
                   help="multiply hub-height wind speed (fit it with tracemaker-validate)")
    s = sub.choices["solar"]
    s.add_argument("--layout", choices=["SAT", "FFP"], default="SAT")
    s.add_argument("--dc-ac", type=float, default=1.3)
    v = sub.add_parser("variables", help="list every BARRA-C2 variable, height and frequency")
    v.add_argument("--out", default="docs/VARIABLES.md")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")

    if args.cmd == "variables":
        rows = barra.list_variables()
        barra.write_variables_md(rows, args.out)
        print(f"{len(rows)} variable-frequency pairs written to {args.out}")
        return

    years = parse_years(args.years)
    cache = barra.Cache(args.cache)
    if args.cmd == "wind":
        lats, lons = read_points(args)
        turbine = wind.Turbine(specific_power=args.specific_power, hub_height=args.hub_height)
        series = wind_series(lats, lons, months_for(years), cache, turbine,
                             args.losses, args.speed_scale, args.workers)
    else:
        if args.lat is None or args.lon is None:
            sys.exit("Give --lat and --lon.")
        plant = solar.Plant(layout=args.layout, dc_ac=args.dc_ac)
        series = solar_series(args.lat, args.lon, months_for(years), cache, plant, args.workers)
    model_years = parse_years(args.model_years) if args.model_years else None
    for p in traces.write_reference_years(series, args.name, years, args.out, model_years):
        print(p)
    print(f"Weather: {barra.LICENCE} Cite:\n{barra.CITATION}")


if __name__ == "__main__":
    main()
