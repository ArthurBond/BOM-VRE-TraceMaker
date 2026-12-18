"""Read BOM BARRA-C2 point and small-box time series from the NCI THREDDS server (OPeNDAP).

BARRA-C2 (AUST-04) is a regular 0.04 degree latitude-longitude grid, stored as one
netCDF file per variable and month. We open a file over OPeNDAP with xarray and read
only the few grid cells a site needs, so a download is tens of kilobytes, never a field.

Each (variable, month, box) read is cached as a small netCDF file, so a re-run makes no
network request. netCDF-C serialises reads inside one process, so downloads run in
separate processes.
"""

from __future__ import annotations

import calendar
import logging
import os
import re
import tempfile
import time
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import xarray as xr

log = logging.getLogger(__name__)

THREDDS = "https://thredds.nci.org.au/thredds"
DATASET = "ob53/output/reanalysis/AUST-04/BOM/ERA5/historical/hres/BARRA-C2/v1"
FILE_STEM = "AUST-04_ERA5_historical_hres_BOM_BARRA-C2_v1"
FREQS = ("20min", "1hr", "3hr", "day", "mon", "fx")  # finest first

# AUST-04 grid, from the coordinate arrays of the files.
LAT0, LON0, STEP = -45.69, 108.02, 0.04
NLAT, NLON = 1018, 1298

CITATION = (
    "Bureau of Meteorology. (2023). Bureau of Meteorology Atmospheric high-resolution "
    "Regional Reanalysis for Australia - Version 2 (BARRA2) (Version 1). NCI Australia. "
    "https://doi.org/10.25914/1X6G-2V48\n"
    "Su C.-H., Torrance J., Rennie S., Howard E., Stassen C., Warren R., Smith A., Dharssi I., "
    "Pepler A., Tian S., Lipson M., Steinle P., Franklin C., Le T., Wang C., Masoumi S., "
    "Le Marshall J. (2025) The Australian regional atmospheric reanalysis system, version 2 - "
    "BARRA2. Journal of Southern Hemisphere Earth Systems Science, 75, ES25032. "
    "https://doi.org/10.1071/ES25032"
)
LICENCE = "BARRA2 data: Creative Commons Attribution 4.0 International (CC BY 4.0)."


def url(var: str, freq: str, year: int | None = None, month: int | None = None) -> str:
    if freq == "fx":
        return f"{THREDDS}/dodsC/{DATASET}/fx/{var}/latest/{var}_{FILE_STEM}.nc"
    ym = f"{year:04d}{month:02d}"
    return f"{THREDDS}/dodsC/{DATASET}/{freq}/{var}/latest/{var}_{FILE_STEM}_{freq}_{ym}-{ym}.nc"


def steps_in_month(freq: str, year: int, month: int) -> int:
    per_day = {"20min": 72, "1hr": 24, "3hr": 8, "day": 1}[freq]
    return calendar.monthrange(year, month)[1] * per_day


@dataclass(frozen=True)
class Box:
    """A rectangle of grid cells, by index (inclusive start, exclusive stop)."""

    i0: int
    i1: int
    j0: int
    j1: int

    @classmethod
    def around(cls, lats, lons, margin: int = 1) -> "Box":
        i = [cell_index(la, lo)[0] for la, lo in zip(lats, lons)]
        j = [cell_index(la, lo)[1] for la, lo in zip(lats, lons)]
        return cls(max(min(i) - margin, 0), min(max(i) + margin + 1, NLAT),
                   max(min(j) - margin, 0), min(max(j) + margin + 1, NLON))

    @property
    def key(self) -> str:
        return f"i{self.i0}-{self.i1}_j{self.j0}-{self.j1}"


def cell_index(lat: float, lon: float) -> tuple[int, int]:
    """Index of the grid cell whose centre is nearest (lat, lon)."""
    i, j = round((lat - LAT0) / STEP), round((lon - LON0) / STEP)
    if not (0 <= i < NLAT and 0 <= j < NLON):
        raise ValueError(f"({lat}, {lon}) is outside the BARRA-C2 domain "
                         f"(lat {LAT0} to {LAT0 + STEP * (NLAT - 1):.2f}, "
                         f"lon {LON0} to {LON0 + STEP * (NLON - 1):.2f}).")
    return i, j


def _read(var: str, freq: str, year: int | None, month: int | None, box: Box,
          retries: int = 5) -> xr.DataArray:
    """One OPeNDAP read of a box. Retries with back-off: the server drops connections now and then."""
    delay = 4.0
    for attempt in range(retries):
        try:
            with xr.open_dataset(url(var, freq, year, month)) as ds:
                da = ds[var].isel(lat=slice(box.i0, box.i1), lon=slice(box.j0, box.j1)).load()
            if freq != "fx" and da.sizes["time"] != steps_in_month(freq, year, month):
                raise RuntimeError(f"{var} {year}-{month:02d}: {da.sizes['time']} steps, "
                                   f"expected {steps_in_month(freq, year, month)}")
            return da.drop_vars([c for c in da.coords if c not in da.dims])
        except (OSError, RuntimeError) as exc:
            if attempt == retries - 1:
                raise
            log.warning("read failed (%s); retry in %.0f s", exc, delay)
            time.sleep(delay)
            delay *= 2
    raise AssertionError("unreachable")


class Cache:
    """One small netCDF file per (variable, frequency, month, box)."""

    def __init__(self, root: str | os.PathLike):
        self.root = Path(root).expanduser()

    def path(self, var: str, freq: str, year: int | None, month: int | None, box: Box) -> Path:
        name = f"{var}.nc" if freq == "fx" else f"{var}_{year:04d}{month:02d}.nc"
        return self.root / "barra-c2" / box.key / freq / name

    def get(self, var, freq, year, month, box) -> xr.DataArray:
        p = self.path(var, freq, year, month, box)
        if not p.exists():
            da = _read(var, freq, year, month, box)
            p.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=p.parent, suffix=".tmp")
            os.close(fd)
            da.to_netcdf(tmp)
            os.replace(tmp, p)  # a crash never leaves half a file
        with xr.open_dataarray(p) as da:
            return da.load()


def _fetch_one(args) -> str:
    root, var, freq, year, month, box = args
    Cache(root).get(var, freq, year, month, box)
    return var


def months(start: str, end: str) -> list[tuple[int, int]]:
    """Months from 'YYYY-MM' to 'YYYY-MM' inclusive."""
    (y0, m0), (y1, m1) = (map(int, s.split("-")) for s in (start, end))
    out, y, m = [], y0, m0
    while (y, m) <= (y1, m1):
        out.append((y, m))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def fetch(variables: list[str], freq: str, month_list: list[tuple[int, int]], box: Box,
          cache: Cache, workers: int = 6, progress: bool = True) -> xr.Dataset:
    """Download (or read from cache) each variable for each month, and join them in time."""
    todo = [(str(cache.root), v, freq, y, m, box) for v in variables for (y, m) in month_list
            if not cache.path(v, freq, y, m, box).exists()]
    if todo:
        t0 = time.time()
        with ProcessPoolExecutor(max_workers=workers) as ex:
            for n, _ in enumerate(ex.map(_fetch_one, todo), 1):
                if progress:
                    left = (time.time() - t0) / n * (len(todo) - n)
                    print(f"\r  BARRA-C2: {n}/{len(todo)} variable-months downloaded, "
                          f"about {left / 60:.0f} min left   ", end="", flush=True)
        if progress:
            print()
    return xr.Dataset({v: xr.concat([cache.get(v, freq, y, m, box) for (y, m) in month_list], "time")
                       for v in variables})


def static(box: Box, cache: Cache) -> xr.Dataset:
    """Surface altitude (orog, m) and land fraction (sftlf, %) of the box."""
    return xr.Dataset({v: cache.get(v, "fx", None, None, box) for v in ("orog", "sftlf")})


# --- What the server holds -------------------------------------------------------------

def _get(u: str, retries: int = 5) -> bytes:
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(u, timeout=60) as r:
                return r.read()
        except OSError:
            if attempt == retries - 1:
                raise
            time.sleep(3 * 2**attempt)
    raise AssertionError("unreachable")


def _catalog(path: str) -> ET.Element:
    return ET.fromstring(_get(f"{THREDDS}/catalog/{path}/catalog.xml"))


def _refs(cat: ET.Element) -> list[str]:
    return [e.get("{http://www.w3.org/1999/xlink}title") for e in cat.iter()
            if e.tag.endswith("catalogRef")]


def _attrs(u: str, var: str) -> dict:
    """long_name, units and cell_methods of one variable, from the file's DAS."""
    das = _get(u + ".das").decode()
    block = re.search(rf"\n\s+{re.escape(var)} \{{(.*?)\n\s+\}}", das, re.S)
    found = re.findall(r'String (long_name|units|cell_methods) "([^"]*)"', block.group(1) if block else "")
    return dict(found)


def _height(var: str) -> str:
    """Model level (m above ground) or pressure level (hPa) from names like ua150m or ta850."""
    m = re.fullmatch(r"(ua|va|wa|wap|ta|hus|zg)(\d{2,4})(m?)", var)
    if not m:
        return ""
    return f"{m.group(2)} m" if m.group(3) else f"{m.group(2)} hPa"


def list_variables(workers: int = 4) -> list[dict]:
    """Every variable and frequency on the server, with name, units, height and time span."""
    rows = []
    for freq in FREQS:
        for var in _refs(_catalog(f"{DATASET}/{freq}")):
            if var and not var.startswith(("NCI", "Licence", "Readme")):
                rows.append({"variable": var, "freq": freq})

    def describe(row):
        cat = _catalog(f"{DATASET}/{row['freq']}/{row['variable']}/latest")
        files = sorted(e.get("name") for e in cat.iter() if (e.get("name") or "").endswith(".nc"))
        row["first"], row["last"] = (files[0][-16:-10], files[-1][-9:-3]) if row["freq"] != "fx" else ("", "")
        first = files[0]
        u = f"{THREDDS}/dodsC/{DATASET}/{row['freq']}/{row['variable']}/latest/{first}"
        row.update({"long_name": "", "units": "", "cell_methods": ""} | _attrs(u, row["variable"]))
        row["height"] = _height(row["variable"])
        return row

    with ThreadPoolExecutor(workers) as ex:  # urllib, no netCDF: threads are fine here
        return list(ex.map(describe, rows))


def write_variables_md(rows: list[dict], path: str | os.PathLike) -> None:
    by_var: dict[str, dict] = {}
    for r in rows:
        by_var.setdefault(r["variable"], r | {"freqs": []})["freqs"].append(r["freq"])
    lines = [
        "# Variables in BARRA-C2 on NCI THREDDS",
        "",
        f"Generated by `tracemaker variables` from {THREDDS}/catalog/{DATASET}/catalog.html.",
        "Frequencies are listed finest first; the trace maker uses the finest one for each variable.",
        "In the 20-minute set every value is instantaneous at its time stamp (radiation included).",
        "Hourly radiation is a mean over the hour, stamped at the half hour. Times are UTC.",
        "",
        "| Variable | Description | Units | Height | Frequencies | First month | Last month |",
        "|---|---|---|---|---|---|---|",
    ]
    for v in sorted(by_var, key=str.lower):
        r = by_var[v]
        f = sorted(r["freqs"], key=FREQS.index)
        lines.append(f"| `{v}` | {r['long_name']} | {r['units']} | {r['height']} | {', '.join(f)} "
                     f"| {r['first']} | {r['last']} |")
    Path(path).write_text("\n".join(lines) + "\n")
